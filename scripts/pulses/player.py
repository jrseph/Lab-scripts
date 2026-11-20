"""
Playing a pulse on the AWG during a measurement: the AWG's part of the engine's safe order.

    player = PulsePlayer(station.awg, plan, swept)  # plan: from pulses/for_awg.py; swept: if settings are swept
    player.check_off()       # before anything moves: refuses if the channel's output is already on
    player.load()            # upload, function generator settings, or assign the AWG's own waveform; output OFF
    ... gate to its first value (plus the DC shift) ...
    player.switch_on()       # the AWG runs, then its output is switched on
    time.sleep(player.settle_s)                    # the tee settles
    ... bias on, the measurement, bias to 0 and off ...
    player.switch_off()      # output off, then the AWG stopped (a cleanup step)
    player.require_off()     # the gate only goes to its end value once the output is known to be off

    player.change(new_plan)  # a swept pulse setting: replace the pulse while it plays (the output stays on)

Switching the output while the waveform is already running means the AWG's stopped level never reaches
the gate. If switching it off fails (e.g. the AWG stops answering), the gate is left where it is: its
limits were checked with the pulse on, but its end value only without.

Our waveforms go into the AWG's list as "lab_<pulse name>", so they never replace a waveform of your own.
A swept pulse uploads EVERY value before the AWG starts, as "lab_<name>_1", "lab_<name>_2", ...: replacing
a waveform in the list stops the AWG, so nothing is uploaded or deleted while it plays. A change of value
only assigns the next one, then checks that the AWG is still running at the right sample rate and amplitude.
"""

import json
import logging
import re
from typing import Optional

from core.utils import si
from instruments.awg5204 import (RUNNING, assign_waveform, check_playing_as_asked, load_waveform, set_mode,
                                 upload_waveform)
from pulses.for_awg import SETTLE_TAUS, AwgPlan
from pulses.shapes import FGen, OnAWG, Samples
from pulses.swept import SweptPulse

WAVEFORM_PREFIX = "lab_"
FGEN_PATH = "DC High BW"       # the function generator's output path (its 0.75 Vpp is what for_awg assumes)


class PulsePlayer:
    """Plays one AwgPlan on its AWG channel, or every value of a SweptPulse (see the module docstring)."""

    def __init__(self, awg, plan: AwgPlan, swept: Optional[SweptPulse] = None):
        self.awg, self.plan, self.swept = awg, plan, swept
        self.channel = awg.submodules[f"ch{plan.channel}"]
        self.waveform = WAVEFORM_PREFIX + re.sub(r"[^A-Za-z0-9_]", "_", plan.name or "pulse")
        # A swept pulse in AWG mode: one waveform per value, {id(plan): name}, in the order of swept.plans
        self.names: dict[int, str] = {}
        if swept is not None and plan.mode == "awg":
            self.names = {id(p): f"{self.waveform}_{i}" for i, p in enumerate(swept.plans.values(), start=1)}
        self.playing: Optional[str] = None     # AWG mode: the name of the waveform the channel plays
        self.is_off = True          # False from the moment it is switched on until it is known to be off again

    @property
    def settle_s(self) -> float:
        """s to wait after switching the output on, before the bias goes on: the tee settling."""
        return SETTLE_TAUS * (self.plan.line.tee_tau or 0.0)

    def check_off(self) -> None:
        """Before anything moves: the channel's output must be off (it is switched on only in the safe order)."""
        if int(self.channel.state()) != 0:
            raise RuntimeError(f"AWG channel {self.plan.channel}'s output is already on. Switch it off (on the AWG, "
                               f"or with python make_safe.py), then run again. Nothing has been moved.")

    def load(self) -> None:
        """Put the pulse on the AWG, with the channel's output still off."""
        plan, shape = self.plan, self.plan.shape
        if plan.mode == "awg" and self.names:
            self._load_every_value()
        elif plan.mode == "awg":
            assert plan.awg_wave is not None and plan.sample_rate is not None
            upload_waveform(self.awg, plan.channel, plan.awg_wave, plan.sample_rate, marker1=plan.marker1,
                            marker2=plan.marker2, name=self.waveform, amplitude=plan.amplitude_vpp)
            self.playing = self.waveform
        elif isinstance(shape, FGen):
            set_mode(self.awg, "FGEN")
            self.channel.fgen_signalpath(FGEN_PATH)
            self.channel.fgen_type(shape.shape.upper())
            self.channel.fgen_frequency(shape.frequency)
            self.channel.fgen_amplitude(plan.amplitude_vpp)
            self.channel.fgen_offset(0.0)
            self.channel.fgen_phase(shape.phase)
            logging.info(f"AWG channel {plan.channel}: function generator, {shape.shape} {si(shape.frequency, 'Hz')}, "
                         f"{si(plan.amplitude_vpp or 0.0, 'Vpp')}")
        elif isinstance(shape, OnAWG):
            set_mode(self.awg, "AWG")
            self.channel.setWaveform(shape.waveform)
            logging.info(f"AWG channel {plan.channel}: the AWG's own waveform '{shape.waveform}', as it is")

    def _load_every_value(self) -> None:
        """A swept pulse: upload every value (the AWG not yet playing), then assign the first."""
        assert self.swept is not None
        plans = list(self.swept.plans.values())
        set_mode(self.awg, "AWG")
        logging.info(f"Pulse '{self.plan.name}': uploading {len(plans)} waveforms, one per value "
                     f"({self.swept.ranges()})...")
        sent = 0.0
        for plan in plans:
            assert plan.awg_wave is not None and plan.amplitude_vpp is not None
            _, send_s, load_s = load_waveform(self.awg, plan.awg_wave, marker1=plan.marker1, marker2=plan.marker2,
                                              name=self.names[id(plan)], amplitude=plan.amplitude_vpp,
                                              sample_rate=plan.sample_rate)
            sent += send_s + load_s
        first = self.names[id(self.plan)]
        assert self.plan.sample_rate is not None and self.plan.amplitude_vpp is not None
        assign_waveform(self.awg, self.plan.channel, first, self.plan.sample_rate, self.plan.amplitude_vpp)
        self.playing = first
        logging.info(f"AWG channel {self.plan.channel}: {self.names[id(plans[0])]} to {self.names[id(plans[-1])]} "
                     f"uploaded in {sent:.1f} s, at {si(self.plan.sample_rate, 'Sa/s')}, "
                     f"{self.plan.amplitude_vpp:.4g} Vpp throughout")

    def change(self, plan: AwgPlan) -> None:
        """
        Replace the pulse while it plays, the output staying on (a swept pulse setting). AWG mode: the channel
        is assigned the value's waveform, uploaded before the run (see the module docstring), and the AWG is
        checked to be still running at the same sample rate and amplitude (one for the whole sweep).
        Function generator: the new values are set.
        """
        if plan.mode == "awg":
            assert plan.sample_rate is not None and plan.amplitude_vpp is not None
            name = self.names.get(id(plan))
            if name is None:
                raise RuntimeError(f"Pulse '{plan.name}': this value wasn't uploaded before the run.")
            self.channel.setWaveform(name)
            self.playing = name
            check_playing_as_asked(self.awg, plan.channel, plan.sample_rate, plan.amplitude_vpp)
            state = self.awg.run_state()
            if state not in RUNNING:
                raise RuntimeError(f"The AWG stopped ('{state}') when pulse '{plan.name}' changed to the next value, "
                                   f"so the data from here on would have no pulse. Stopped.")
        elif isinstance(plan.shape, FGen):
            self.channel.fgen_frequency(plan.shape.frequency)
            self.channel.fgen_amplitude(plan.amplitude_vpp)
            self.channel.fgen_phase(plan.shape.phase)
        self.plan = plan

    def switch_on(self) -> None:
        """Start the AWG, then switch the channel's output on."""
        self.is_off = False          # from here on, assume it may be on until switch_off has succeeded
        self.awg.play()
        self.channel.state(1)

    def switch_off(self) -> None:
        """Switch the channel's output off, then stop the AWG."""
        self.channel.state(0)
        self.is_off = True
        self.awg.stop()

    def require_off(self) -> None:
        """Raise unless the output is known to be off (so the gate isn't moved with the pulse still on top)."""
        if not self.is_off:
            raise RuntimeError(f"AWG channel {self.plan.channel}'s output may still be on, so the gate was left where "
                               f"it is (within its limits with the pulse on). Switch the AWG output off, then ramp "
                               f"the gate by hand.")

    def metadata(self, swept: Optional[SweptPulse] = None) -> dict:
        """
        What was played, enough to make it again: the pulse's settings, the line, and what was worked out.
        With swept settings: the pulse as written, which settings were swept (their values are data columns),
        and the gate's range over every value.
        """
        plan = self.plan
        shape = swept.base if swept is not None else plan.shape
        if isinstance(shape, Samples):
            settings = {**shape.model_dump(mode="json", exclude={"volts", "marker1", "marker2"}),
                        "samples": int(shape.volts.size)}
        else:
            settings = shape.model_dump(mode="json")
        meta = {
            "pulse": plan.name,
            "pulse_kind": shape.kind,
            "pulse_settings": json.dumps(settings),
            "pulse_awg_channel": plan.channel,
            "pulse_awg_mode": plan.mode,
            "pulse_awg_waveform": self.waveform if plan.mode == "awg" else getattr(shape, "waveform", None),
            "pulse_amplitude_vpp": plan.amplitude_vpp,          # the channel amplitude, Vpp into 50 ohm
            "pulse_sample_rate": plan.sample_rate,
            "pulse_dc_shift": plan.dc_shift,                    # V added to the auxout while the pulse played
            "pulse_gate_low": plan.gate_low,                    # V relative to V_g, as predicted
            "pulse_gate_high": plan.gate_high,
            "pulse_line": plan.line.describe(),
            "pulse_line_settings": json.dumps(plan.line.model_dump(mode="json")),
        }
        if swept is not None:
            known = [p for p in swept.plans.values() if p.gate_low is not None and p.gate_high is not None]
            meta.update({
                "pulse_swept": ", ".join(swept.settings),       # their values: the pulse_<setting> data columns
                "pulse_dc_shift": None,                         # it changes with the pulse: the auxout_shift column
                "pulse_gate_low": min(p.gate_low for p in known) if known else None,
                "pulse_gate_high": max(p.gate_high for p in known) if known else None,
            })
            if self.names:
                names = list(self.names.values())
                meta["pulse_awg_waveform"] = names[0] if len(names) == 1 else f"{names[0]} to {names[-1]}"
        return meta
