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

    check_awg_at_start(station, awg_lines)   # engine/run.py, before the queue: no AWG output on a gate line may be on

Switching the output while the waveform is already running means the AWG's stopped level never reaches
the gate. If switching it off fails (e.g. the AWG stops answering), the gate is left where it is: its
limits were checked with the pulse on, but its end value only without.

Our waveforms go into the AWG's list as "lab_<pulse name>", so they never replace a waveform of your own.
A swept pulse alternates between "lab_<name>" and "lab_<name>_2", so the list stays short: the next value
replaces the one that isn't playing, then the channel switches to it. Replacing a waveform (a delete) stops
the AWG, so after each change it is started again if needed; the engine then waits 10 tau before the next
point, so it is always running and settled while data is taken. If the change switched the channel's OUTPUT
off, the run stops (the output is only ever switched with the bias off).
"""

import json
import logging
import re
from typing import Optional

from core import ask
from core.safety import UserAbort
from core.utils import si
from instruments.awg5204 import (RUNNING, check_playing_as_asked, load_waveform, outputs_on, set_mode,
                                 switch_outputs_off, upload_waveform)
from pulses.for_awg import SETTLE_TAUS, AwgPlan
from pulses.shapes import FGen, OnAWG, Samples
from pulses.swept import SweptPulse

WAVEFORM_PREFIX = "lab_"
FGEN_PATH = "DC High BW"       # the function generator's output path (its 0.75 Vpp is what for_awg assumes)


def check_awg_at_start(station, awg_lines: Optional[dict], connect=None) -> None:
    """
    Before a queue starts (engine/run.py): an AWG output that is already on would pulse its gate during EVERY
    measurement, including those without a pulse. So if awg_lines connects any AWG channel to a gate, the AWG is
    checked, even when no measurement in the queue uses it (it is connected for this if it isn't already).
    Any of those channels on: the question "awg_output_on" (o switch them off / q quit). If the AWG can't be
    reached, it is taken to be off (a line in the log file only).
    connect: how to connect the AWG if the station hasn't (default: the station's "awg" entry).
    """
    channels = sorted(int(channel) for channel, line in (awg_lines or {}).items() if (line or {}).get("gate"))
    if not channels:
        return
    awg = getattr(station, "awg", None)
    try:
        if awg is None:
            awg = (connect or (lambda: station.load_instrument("awg")))()
        on = [n for n in outputs_on(awg) if n in channels]
    except Exception as e:
        logging.debug(f"The AWG couldn't be reached to check its outputs ({type(e).__name__}: {e}): taken to be off.")
        return
    if not on:
        logging.debug(f"AWG outputs on the gate lines (channel{'s' if len(channels) > 1 else ''} "
                      f"{', '.join(map(str, channels))}): off")
        return
    names = ", ".join(f"{n} ({awg_lines[n]['gate']})" for n in on)
    reply = ask.choose(
        "awg_output_on",
        f"AWG output ON on channel{'s' if len(on) > 1 else ''} {names}: it would pulse the gate during every "
        f"measurement, including those without a pulse. Switching it off with the bias on puts a step on the gate "
        f"through the bias tee: check the bias is at 0 V first (LabOne), or quit and run python make_safe.py, which "
        f"does it in the safe order.",
        options=("o", "q"), prompt="Type o to switch the AWG output off now, or q to quit: ", safe="q")
    if reply != "o":
        raise UserAbort("an AWG output was on before the queue started")
    switch_outputs_off(awg, on)
    logging.info(f"AWG output{'s' if len(on) > 1 else ''} {', '.join(map(str, on))} switched off, and the AWG stopped.")


class PulsePlayer:
    """Plays one AwgPlan on its AWG channel; with `swept`, its values one after another (see the module docstring)."""

    def __init__(self, awg, plan: AwgPlan, swept: Optional[SweptPulse] = None):
        self.awg, self.plan, self.swept = awg, plan, swept
        self.channel = awg.submodules[f"ch{plan.channel}"]
        self.waveform = WAVEFORM_PREFIX + re.sub(r"[^A-Za-z0-9_]", "_", plan.name or "pulse")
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
        if plan.mode == "awg":
            assert plan.awg_wave is not None
            set_mode(self.awg, "AWG")
            self._delete_old_copies()
            upload_waveform(self.awg, plan.channel, plan.awg_wave, marker1=plan.marker1, marker2=plan.marker2,
                            name=self.waveform, amplitude=plan.amplitude_vpp)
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

    def _delete_old_copies(self) -> None:
        """Before anything plays: remove this pulse's numbered copies ("lab_<name>_2", or "_1", "_2"... left by an
        earlier version), so the list stays short. (A delete stops the AWG: harmless here, its output is off.)"""
        old = [name for name in self.awg.waveformList if re.fullmatch(re.escape(self.waveform) + r"_\d+", name)]
        for name in old:
            self.awg.write(f'WLISt:WAVeform:DELete "{name}"')
        if old:
            logging.debug(f"AWG: deleted {len(old)} old copies of '{self.waveform}'")

    def change(self, plan: AwgPlan) -> None:
        """
        Replace the pulse while it plays (a swept pulse setting). AWG mode: the new value replaces the waveform
        that isn't playing, the channel switches to it, the sample rate and the sweep's one amplitude are
        checked, and the AWG is started again if the replacement stopped it. (The caller then waits 10 tau.)
        Raises if the channel's output was switched off: switching it on again needs the bias off.
        Function generator: the new values are set.
        """
        if plan.mode == "awg":
            assert plan.awg_wave is not None and plan.amplitude_vpp is not None
            name = f"{self.waveform}_2" if self.playing == self.waveform else self.waveform
            load_waveform(self.awg, plan.awg_wave, marker1=plan.marker1, marker2=plan.marker2, name=name,
                          amplitude=plan.amplitude_vpp)
            self.channel.setWaveform(name)
            self.playing = name
            check_playing_as_asked(self.awg, plan.channel, plan.amplitude_vpp)
            if int(self.channel.state()) == 0:
                raise RuntimeError(f"AWG channel {plan.channel}'s output was switched off when pulse '{plan.name}' "
                                   f"changed to the next value (replacing a waveform can do that). Switching it on "
                                   f"again needs the bias off, so the run stopped.")
            state = self.awg.run_state()
            if state not in RUNNING:
                logging.debug(f"AWG stopped ('{state}') by the change of pulse: started again")
                self.awg.play()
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
            if plan.mode == "awg":
                meta["pulse_awg_waveform"] = f"{self.waveform}, {self.waveform}_2"
        return meta
