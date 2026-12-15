"""
The sweep engine: run a measurement from a short DESCRIPTION instead of a script of its own.

    from engine.sweep import Sweep, Axis, run_sweep

    gate_trace = Sweep(
        name="gate_trace",
        axes=[Axis(control="V_g", values=lin(0.4, 0.6, 201))],   # what is swept
        hold={"V_sd": 5e-6},                                   # what is held fixed during the sweep
        end={"V_g": 0.4},                                      # where the gate is left afterwards
    )
    run_sweep(station, exp, gate_trace, voltage_steps=voltage_steps, device_limits=device_limits,
              extra_metadata=extra_metadata, config=config, wiring=active_wiring)

The description says WHAT to measure. The engine does everything else, the same way every time:
checks every value before anything moves, brings the outputs up in the safe order, sweeps, saves the
data and metadata, and returns the outputs to a safe state however the run ends (see core/safety.py).

CONTROLS (the things a description can sweep or hold), so far:
    "V_sd"   source-drain bias, in volts AT THE DEVICE (the divider from the wiring is applied)
    "V_g"    gate voltage, in volts at the gate's output
    "field_z"   magnetic field (z), in tesla: held, or the outer axis (or the only one), see THE MAGNET below
    "T_mc"   the mixing chamber's setpoint, in K; "P_mc" its heater power, in W. See THE FRIDGE below
    "time"   time, in s: an axis only, see TIME below
    "pulse.<setting>"   a setting of the measurement's pulse, see PULSES below
    "lockin.amplitude"  the lock-in's AC amplitude (V peak at the device), as an axis only. Each value checked first
                        (the output limits from the largest), a step between points, dI/dV divided by the amplitude
                        at each point
    "lockin.frequency"  the lock-in's frequency (Hz, above 0), as an axis only: a step between points; the pre-flight's
                        warnings for every frequency
    "lockin.time_constant", "lockin.order", "lockin.settle"   the demodulator's filter (s; 1 to 8; the wait per
                        point in time constants), as axes only, with Demod(): a step between points, and the wait per
                        point (time constant x settle + 5 ms; x4 before a line's first point) follows the values in
                        force, in the run and in the estimate. The order doesn't change the wait.
                        (docs/design_controls.md, stage 3)
Which outputs V_sd and V_g are comes from the wiring in my_setup/device.py (see instruments/outputs.py).

WHAT IS ACQUIRED at each point: acquire=[...] (engine/acquire.py). Left out: [Demod()], the lock-in's
demodulator (I or dI/dV, X, Y, R, phase), as always. E.g. acquire=[Demod(), Temperature("T_mc")] adds the
fridge's mixing chamber temperature. A measurement that uses neither V_sd nor V_g (nor a pulse) and doesn't
acquire Demod() doesn't use the MFLI at all: the bias and gate are left exactly as they are, and it needn't say
anything about them, e.g. Sweep(name="heating", axes=[Axis(control="time", every=1.0, duration=1800)],
acquire=[Temperature("T_mc")]).

TIME. Axis(control="time", every=1.0, duration=600): a point every `every` s, at 0, every, 2 every, ... up to
`duration` (planned from the axis's start). Nothing is set along it: the engine waits for each point's time,
with no settling wait (the usual 4x settling still comes first, when the axis starts). What is saved as `time`
is the REAL time of each reading, from the axis's start; a point that is late (an instrument was slow) is saved
when it really happened, and the next follows as soon as it can (no catch-up burst). The only axis, the inner
one (a trace against time at each outer value, each starting at t = 0) or the outer one (the inner sweep
repeated every `every` s; if a line takes longer, the next starts straight away). Not hysteretic or zigzag.

    events=[At(30.0, set={"V_sd": 50e-6}), At(300.0, set={"V_sd": 0.0})]
        (time as the only axis) at 30 s, set V_sd to 50 uV, by its usual ramp; at 300 s back to 0. The controls
        an event sets (V_sd, V_g, the outputs in more_outputs, T_mc) must be in `hold` (their value before the
        first event); every value is checked against the limits before anything moves. T_mc: the setpoint is
        sent, with NO wait for the fridge to be stable there (only the held value is waited for, before the axis
        starts), so the data shows the fridge following it. An event due at the time of a point happens just
        before that point is read. The control is then also saved at every point (a V_sd column), and each
        event's actual start and end times go in the metadata.

ONE OR TWO AXES. With two, the first axis is the OUTER (slow) one and the second the INNER (fast) one:

    charge_stability = Sweep(
        name="charge_stability",
        axes=[Axis(control="V_g", values=lin(0.4, 0.6, 201)),             # outer: one step per line
              Axis(control="V_sd", values=lin(-1e-3, 1e-3, 21))],         # inner: swept at every gate value
        end={"V_g": 0.0},
        plot_x="V_g",                                                  # the control plottr shows on the x axis
    )

    plot_x        which of the two controls plottr shows on the x axis by default (plottr puts the LAST
                  registered setpoint on x, so this one is registered last). Default: the inner axis.
    zigzag=True   (inner axis only) sweep every other line backwards, so the control never flies back to its
                  first value between lines. Faster, but any hysteresis shows up as stripes.
    hysteretic=True   sweep an axis there and back.

A ONE-OFF READING: axes=[] reads every acquisition once. The held controls are set as usual (in the same safe order)
and left at their end values; the point is read after the usual settling (4x, as before a line's first point). The
data has no setpoints: one value per column. E.g. the fridge's state, or the lock-in at one gate and bias:

    Sweep(name="fridge_state", axes=[], acquire=[Temperature("T_mc")])
    Sweep(name="lockin_once", axes=[], hold={"V_g": 0.5, "V_sd": 1e-3}, end={"V_g": 0.5})

THE MAGNET. "field_z" held, or as the outer axis (or the only one):

    gate_trace_vs_field = Sweep(
        name="gate_trace_vs_field",
        axes=[Axis(control="field_z", values=lin(-0.1, 0.1, 41), pause=5, first_wait=0),   # outer
              Axis(control="V_g", values=lin(0.4, 0.6, 201))],                             # inner
        hold={"V_sd": 5e-6},
        end={"V_g": 0.4, "field_z": 0.0},
        plot_x="V_g",
    )
    Sweep(name="iv_at_1T", axes=[Axis(control="V_sd", values=lin(-1e-3, 1e-3, 201))],
          hold={"V_g": 0.5, "field_z": 1.0}, end={"V_g": 0.5, "field_z": 0.0})          # a held field

    pause        seconds to wait after every field step (e.g. for the fridge to recover from the heating)
    first_wait   extra seconds to wait after the ramp to the FIRST field value, before anything else moves
    - The field comes FIRST: ramped to its first (or held) value before anything else moves, the fridge included.
    - Every field step goes through instruments/mips.py: limit check, ramp, wait for the iPS to
      report HOLD, field check. The field read back at each step is saved as "Field_measured" (a held field:
      field_z_measured in the metadata).
    - With T_mc held, the engine waits for the mixing chamber to be stable again after every field step (a
      ramp heats it), after the pause.
    - end is required. The field only ramps to its end value if the run COMPLETES. On Ctrl+C or any error the
      magnet is set to HOLD where it is, and you decide what to do next. That final ramp can itself be stopped
      with Ctrl+C.

THE FRIDGE. The mixing chamber's setpoint ("T_mc", K: DECS holds it with its own PID loop) or a fixed heater power
("P_mc", W), held or as the outer axis (or the only one); the details are in instruments/temperature.py:

    Sweep(name="iv_at_100mK", axes=[Axis(control="V_sd", values=lin(-1e-3, 1e-3, 201))],
          hold={"V_g": 0.5, "T_mc": 0.1}, end={"V_g": 0.5, "T_mc": "off"})
    Sweep(name="gate_trace_vs_T", axes=[Axis(control="T_mc", values=[0.02, 0.05, 0.1]),
                                        Axis(control="V_g", values=lin(0.4, 0.6, 501))],
          hold={"V_sd": 5e-6}, end={"V_g": 0.4, "T_mc": 0.02})

    - Every value (and the end value) is checked first: T_mc within device_limits["T_mc"] (default 0 to 1.5 K)
      and never above 1.5 K; P_mc within device_limits["P_mc"], which must be set.
    - After each new T_mc, the engine waits until the temperature is stable there (my_setup/device.py's
      temperature_settle; a measurement can change it: temperature_settle={"stable_for": 60}); after each new
      P_mc, power_wait s. Then the axis's pause, if any. A question if it isn't stable within the timeout.
    - end is required: a value, or "off" (the heater off). It is only applied if the run COMPLETES: after a stop,
      the heater is left as it is (DECS keeps holding it: safe).
    - The setpoint (or power) is saved as T_mc_setpoint (or P_mc), and the measured T_mc at every point (a
      Temperature("T_mc") acquisition is added if the measurement doesn't list one).
    - The first value is set (and waited for) after the field (if any) and before the gate and bias move.
    - On a time axis, T_mc can also be changed by events: At(1200, set={"T_mc": 0.1}) sends the new setpoint at
      1200 s and goes straight on (no stability wait), so the measured T_mc and the data are recorded throughout,
      e.g. a thermometer's response against the mixing chamber's. T_mc must be held (its first value, waited for).

PULSES. Any measurement can play a pulse from my_setup/pulses.py on its gate, whatever is swept:

    Sweep(name="IV_pulsed", axes=[Axis(control="V_sd", values=lin(-2e-3, 2e-3, 201))],
          hold={"V_g": 0.5}, end={"V_g": 0.5}, pulse="square")

    - The pulse plays only during that measurement: one without `pulse` has the AWG output off.
    - The channel is the one awg_lines in my_setup/device.py connects to the gate.
    - The pre-flight check works out what the AWG plays (pulses/for_awg.py) and checks it, including the
      gate limits with the pulse on: V_g plus the pulse's highest and lowest points.
    - V_g in the data is the value written here. With the pulse's dc_shift on, the auxout is at V_g plus
      the shift (in the metadata, with everything needed to make the pulse again).
    - The AWG output is switched only while the bias is at 0 V and off (see the order of events below), and
      it must be off when the measurement starts. The AWG side is pulses/player.py.
    - A pulse's settings can be swept like any control: Axis(control="pulse.high", values=...), with the names
      written in the pulse (pulses/settings.py). Every value is worked out and checked first. At each new
      value the pulse is replaced while it plays (the bias stays on: the step is within the checked gate
      limits), the auxout follows the DC shift if it is on, and the tee settles for 10 tau. The setting is a
      data column (pulse_high, pulse_read_level...); with the DC shift, so is the auxout's shift.

For gate traces, IV sweeps, charge stability and field sweeps, the engine gives the same instrument commands
and data as the original scripts did (removed in November 2026; tests/test_engine_matches_old_scripts.py
compares the engine with a recording of them). The design: docs/design.md; what is still to do:
docs/roadmap.md.

Order of events in a run (the gate is always 'outside' the bias, and a pulse is between the two):
    1. checks: every bias value fits the output range; every gate value (and the end value) is within
       the gate limits; the gate isn't already outside them; every field value is within the magnet's
       limits; (with a pulse: everything the pre-flight checks, and the AWG output is off). Nothing has
       moved yet.
    2. (pulse uploaded, output still off; every bias in more_outputs it uses at 0 V) -> (field to its first or held
       value, then first_wait) -> (the fridge to its first value, and stable) -> gate to its first value (+ the DC
       shift), then each gate in more_outputs it uses -> (AWG running, its output on, 10 tau for the tee to settle)
       -> bias output on at 0 V -> bias to its first value, then each bias in more_outputs it uses
    3. the sweep: set, wait the settling time (4x before the first point of each line), read, save
       (along a time axis: wait for each point's time, then read, save; events in between)
    4. always: (hold the magnet, if the run didn't complete) -> bias to 0 -> bias output off -> each bias in
       more_outputs it uses to 0 -> (AWG output off, AWG stopped) -> gate to its end value, then each gate in
       more_outputs it uses (only once every bias is at 0 and the AWG output is known to be off) -> (if the run
       completed: the fridge to its end value, then the field to its end value)
    (A measurement that doesn't use the MFLI skips everything about the gate, pulse and bias.)
"""

import logging
import time
from datetime import datetime
from functools import partial
from typing import Optional

import numpy as np
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from qcodes.parameters import Parameter, ParameterWithSetpoints
from qcodes.dataset import Measurement
from tqdm import tqdm

from config.settings import (FILTER, LOCKIN_PREFIX, at_largest_amplitude, at_values, check_sweepable,
                             is_lockin_setting, lockin_setting_of)
from config.user_config import UserConfig
from config.wiring import Wiring, limits_of
from core.metadata import (add_metadata, format_metadata, sweep_metadata, ramp_metadata,
                           config_metadata, optional_station_metadata)
from core import status
from core.reconnect import DROPOUTS
from core.safety import run_cleanup, ctrl_c_guard, mark_moving
from engine.acquire import Acquisition, Demod, DemodReading, HarmonicReading, Stream, StreamReading, Temperature
from engine.controls import CONTROLS, FRIDGE_CONTROLS, TIME, declared, is_wiring_name, names_with
from engine.safe_order import Leaving, Starting, end_steps, mfli_leaving, start
from instruments.mips import make_field_parameter, hold_field
from instruments.temperature import (COLUMNS as FRIDGE_COLUMNS, CONTROLS as FRIDGE,
                                                         OFF, TemperatureControl, limit_problems, resolve_settle)
from instruments.outputs import MFLIOutputs
from pulses.for_awg import plan_pulse
from pulses.player import PulsePlayer
from pulses.settings import column_of, is_pulse_setting, setting_of, unit_of
from pulses.swept import plan_swept_pulse

# The controls a description can use, and what each is (its kind, names, unit, where it may be written):
# engine/controls.py

# The metadata that gives a lock-in setting as one value (instruments/mfli.py's MFLIReadout and outputs.py's
# MFLIOutputs): left out when that setting is swept, rather than recording only one of its values. (The wait per
# point, settling_time_s, follows the time constant and settle, not the order.)
ONE_VALUE_METADATA = {"amplitude": ("oscillator_amplitude_device", "oscillator_amplitude_output"),
                      "frequency": ("oscillator_frequency",),
                      "time_constant": ("filter_time_constant", "settling_time_s"),
                      "order": ("filter_order",),
                      "settle": ("filter_settling_tc_multiple", "settling_time_s")}


def _either(names: list[str]) -> str:
    """For messages: "field_z", or "field_z, T_mc or P_mc"."""
    return names[0] if len(names) == 1 else f"{', '.join(names[:-1])} or {names[-1]}"


# ======================================================================
#     The description
# ======================================================================

class Axis(BaseModel):
    """One swept control and the values it takes, in order. A time axis: control="time", every=, duration=."""
    model_config = ConfigDict(arbitrary_types_allowed=True)
    control: str
    values: list[float] | np.ndarray = Field(default_factory=list)   # e.g. lin(...); always stored as a list of floats
    hysteretic: bool = False   # True: sweep there and back (the values, then the same values reversed)
    zigzag: bool = False       # True (inner axis of two only): every other line is swept backwards
    pause: float = Field(default=0.0, ge=0)        # s (field, T_mc or P_mc axis only): wait after every step
    first_wait: float = Field(default=0.0, ge=0)   # s (field axis only): extra wait after the ramp to the first value
    every: float | None = Field(default=None, gt=0)      # s (time axis only): from one point to the next
    duration: float | None = Field(default=None, ge=0)   # s (time axis only): from the first point to the last

    @field_validator("values", mode="before")
    @classmethod
    def _accept_arrays(cls, values):
        return [float(v) for v in np.asarray(values, dtype=float).ravel()]

    @model_validator(mode="after")
    def _time_axis(self) -> "Axis":
        if self.control == TIME:
            if self.every is None or self.duration is None:
                raise ValueError("A time axis needs every= (s from one point to the next) and duration= (s), e.g. "
                                 "Axis(control='time', every=1.0, duration=600).")
            if self.values:
                raise ValueError("A time axis takes every= and duration=, not values.")
            if self.hysteretic or self.zigzag:
                raise ValueError("A time axis can't be hysteretic or zigzag: time only goes one way.")
        elif self.every is not None or self.duration is not None:
            raise ValueError(f"every and duration are for a time axis (control='time'), not for {self.control}.")
        return self

    def points(self) -> np.ndarray:
        """Every value the control is set to, in order (including the way back, if hysteretic). A time axis: the
        planned times, 0, every, 2 every, ... up to duration."""
        if self.control == TIME:
            assert self.every is not None and self.duration is not None
            return self.every * np.arange(int(np.floor(self.duration / self.every + 1e-9)) + 1)
        values = np.asarray(self.values, dtype=float)
        return np.concatenate((values, values[::-1])) if self.hysteretic else values


class At(BaseModel):
    """An event on a time axis: At(30.0, set={"V_sd": 50e-6}) sets V_sd to 50 uV 30 s after the axis starts."""
    model_config = ConfigDict(extra="forbid")
    time: float = Field(ge=0)          # s from the start of the time axis
    set: dict[str, float]              # control -> value (V_sd, V_g, more_outputs: by their usual rules; T_mc: sent)

    def __init__(self, time: Optional[float] = None, /, **settings):
        if time is not None:
            settings["time"] = time
        super().__init__(**settings)

    @field_validator("set")
    @classmethod
    def _what(cls, values: dict) -> dict:
        if not values:
            raise ValueError("this event sets nothing: e.g. At(30.0, set={'V_sd': 50e-6}).")
        changeable = [name for name, control in CONTROLS.items() if control.in_events]
        others = [control for control in values if control not in changeable and not is_wiring_name(control)]
        if others:
            raise ValueError(f"an event can't change {', '.join(others)}: only {', '.join(changeable)} and the "
                             f"outputs in more_outputs (my_setup/device.py).")
        return values

    def describe(self) -> str:
        return f"at {self.time:g} s " + ", ".join(f"{control} = {value:g} {declared(control).unit}"
                                                  for control, value in self.set.items())


class Sweep(BaseModel):
    """A measurement: what is swept, what is held fixed, and where things are left afterwards."""
    name: str                     # stored as measurement_type, and starts the dataset's name
    axes: list[Axis]              # the swept controls: one, two as [outer, inner], or none (a one-off reading)
    hold: dict[str, float] = {}   # control -> value held during the sweep
    end: dict[str, float | str] = {}   # control -> value it is left at afterwards (the bias always ends at 0, off;
                                       # T_mc or P_mc can also end "off": the heater off)
    plot_x: str | None = None     # two axes: the control plottr shows on x (registered last). Default: the inner axis
    lockin: str | dict | None = None   # in a queue: lock-in settings for this measurement (see config/settings.py);
                                       # left out = the same as the measurement before
    pulse: str | None = None      # a pulse from my_setup/pulses.py, played on the gate during THIS measurement only
                                  # (left out: the AWG output is off). See PULSES above.
    acquire: list[Acquisition] | None = None   # what is read at each point (engine/acquire.py). Left out: [Demod()]
    events: list[At] = []         # time as the only axis: controls changed at given times. See TIME above.
    temperature_settle: dict | None = None   # with T_mc or P_mc: changes to my_setup/device.py's temperature_settle for THIS
                                             # measurement, e.g. {"stable_for": 60}. See THE FRIDGE above.

    @model_validator(mode="after")
    def _check(self) -> "Sweep":
        if len(self.axes) > 2:
            raise ValueError("A sweep has no axis (axes=[]: a one-off reading), one, or two as [outer, inner].")
        swept = [axis.control for axis in self.axes]
        if self.plot_x is not None and self.plot_x not in swept:
            raise ValueError(f"plot_x must be one of the swept controls ({', '.join(swept)}), not '{self.plot_x}'.")
        for axis in self.axes[:-1] if len(self.axes) == 2 else self.axes:
            if axis.zigzag:
                raise ValueError(f"zigzag only applies to the inner axis of a two-axis sweep, not to {axis.control}.")
        if self.axes and self.axes[-1].zigzag and self.axes[-1].hysteretic:
            raise ValueError(f"{self.axes[-1].control}: choose zigzag or hysteretic, not both (a there-and-back line "
                             f"already ends where it started).")
        for control in [*swept, *self.hold, *self.end]:
            if is_pulse_setting(control):
                if control in self.hold or control in self.end:
                    raise ValueError(f"{control}: a pulse setting can only be swept. To fix it at one value, write "
                                     f"that value in the pulse itself (my_setup/pulses.py).")
                if self.pulse is None:
                    raise ValueError(f"{control} is a pulse setting, but this measurement has no pulse: add "
                                     f"pulse=\"...\".")
                if swept.count(control) > 1:
                    raise ValueError(f"{control} appears more than once.")
            elif is_lockin_setting(control):
                setting = lockin_setting_of(control)
                if control in self.hold or control in self.end:
                    raise ValueError(f"{control}: a lock-in setting can only be swept. To fix it at one value, write "
                                     f"it in lockin=, e.g. lockin={{'{setting}': ...}}.")
                check_sweepable(control)
                if swept.count(control) > 1:
                    raise ValueError(f"{control} appears more than once.")
                if isinstance(self.lockin, dict) and setting in self.lockin:
                    raise ValueError(f"{control} is swept, and '{setting}' is also written in this measurement's "
                                     f"lockin=: which one is meant? Take it out of lockin= (the measurement starts at "
                                     f"the axis's first value).")
                if setting in FILTER and not any(isinstance(a, Demod) for a in self.acquisitions()):
                    raise ValueError(f"{control} is a setting of the lock-in's demodulator filter, but this "
                                     f"measurement doesn't read the demodulator (no Demod() in acquire=): add "
                                     f"Demod() to acquire=, or take the axis out.")
            elif control not in CONTROLS and not is_wiring_name(control):
                if control == "V_ac":
                    raise ValueError("V_ac is the lock-in's AC excitation, set by its amplitude: to sweep it, use "
                                     "Axis(control='lockin.amplitude', ...); to fix it, write amplitude in lockin=.")
                raise ValueError(f"Unknown control '{control}'. The controls are: {', '.join(CONTROLS)}, the "
                                 f"outputs in more_outputs (my_setup/device.py, each starting with V_), the pulse's "
                                 f"settings as pulse.<setting>, and the lock-in's as lockin.<setting>.")
            elif not declared(control).holdable and (control in self.hold or control in self.end):
                raise ValueError(f"{control} can only be an axis"
                                 + (": Axis(control='time', every=..., duration=...)." if control == TIME else "."))
        for axis in self.axes:
            if declared(axis.control).kind != "time" and not axis.values:
                raise ValueError(f"The axis for {axis.control} has no values.")
        if self.acquire is not None:
            if not self.acquire:
                raise ValueError("acquire is empty: leave it out for the lock-in (Demod()), or list what to acquire, "
                                 "e.g. acquire=[Temperature('T_mc')].")
            described = [acquisition.describe() for acquisition in self.acquire]
            repeated = sorted({d for d in described if described.count(d) > 1})
            if repeated:
                raise ValueError(f"acquire lists {', '.join(repeated)} more than once.")
            def harmonic_demods(a) -> list:       # the demodulators 1 to 3 an acquisition sets to a harmonic
                if isinstance(a, Demod):
                    return [a.number] if a.number > 0 else []
                return [n for n in a.demodulators() if n > 0] if isinstance(a, Stream) else []
            numbers = [a.number for a in self.acquire if isinstance(a, Demod) and a.number == 0]
            numbers += [n for a in self.acquire for n in harmonic_demods(a)]
            twice = sorted({n for n in numbers if numbers.count(n) > 1})
            if twice:
                using = [a.describe() for a in self.acquire
                         if twice[0] in harmonic_demods(a) or (isinstance(a, Demod) and a.number == twice[0])]
                raise ValueError(f"acquire reads demodulator {twice[0]} more than once ({', '.join(using)}): a "
                                 f"demodulator reads one harmonic at a time. Use another for each harmonic (1 to "
                                 f"3; 0 is the lock-in's own).")
        uses_mfli = self.uses_mfli()
        for name in [*CONTROLS, *self.wiring_names()]:
            control = declared(name)
            uses = swept.count(name) + (name in self.hold)
            if uses == 0 and control.needed_with_mfli and uses_mfli:
                raise ValueError(f"{name} is neither swept nor held. If it should stay fixed, add it to hold, "
                                 f"e.g. hold={{'{name}': 0.0}}.")
            if uses > 1:
                raise ValueError(f"{name} appears more than once: a control is either swept (one axis) or held.")
        self._check_events(swept)
        self._check_fridge(swept)
        self._check_slow_axes_and_ends(swept)
        for axis in self.axes:
            for wait in ("first_wait", "pause"):
                allowed = names_with(wait)
                if getattr(axis, wait) and axis.control not in allowed:
                    raise ValueError(f"{wait} is for {'a' if len(allowed) > 1 else 'the'} {_either(allowed)} axis, "
                                     f"not for {axis.control}.")
        if self.pulse is not None and not self.pulse.strip():
            raise ValueError("pulse is empty: give the name of a pulse in my_setup/pulses.py, or leave it out.")
        return self

    def _check_slow_axes_and_ends(self, swept: list) -> None:
        """A slow control (the magnet, the fridge) is held, or the outer (or only) axis. end: a value for each gate and
        slow control used (and only for those), never for the bias (it always ends at 0 V, off); a number, or "off"
        for the fridge's heater."""
        for name in swept:
            control = CONTROLS.get(name)
            if control is not None and control.outer_only and self.axes[0].control != name:
                raise ValueError(f"{name} can only be the OUTER axis of two (or the only axis): each step is slow. E.g. "
                                 f"axes=[Axis(control='{name}', ...), Axis(...)]. (Or hold it: hold={{'{name}': ...}}.)")
        used = set(swept) | set(self.hold)
        for name, value in self.end.items():
            if is_wiring_name(name):    # (its kind's rules once the wiring is known: engine/preflight.py)
                if isinstance(value, str):
                    raise ValueError(f"end['{name}'] = {value!r}: give a number.")
                if name not in used:
                    raise ValueError(f"end gives a value for {name}, but it is neither swept nor held.")
                continue
            control = CONTROLS[name]                      # (unknown names and the pulse's settings: refused before)
            if control.kind == "bias":
                raise ValueError(f"{control.what.capitalize()} always ends at 0 V with its output off, so it can't be "
                                 f"given in end.")
            if isinstance(value, str) and not (control.end_off and value == OFF):
                raise ValueError(f"end['{name}'] = {value!r}: give a number"
                                 + (f", or '{OFF}' (the heater off)." if control.end_off else "."))
            if name not in used:
                raise ValueError(f"end gives a value for {name}, but {control.what} is neither swept nor held.")
        for name, control in CONTROLS.items():
            if control.needs_end and name in used and name not in self.end:
                raise ValueError(f"Say where {control.what} should be left afterwards: end={{..., '{name}': ...}}"
                                 + (f", a value or '{OFF}' (the heater off)." if control.end_off else "."))

    def _check_fridge(self, swept: list) -> None:
        """T_mc or P_mc, not both; temperature_settle only with one of them."""
        used = [control for control in FRIDGE_CONTROLS if control in swept or control in self.hold]
        if len(used) > 1:
            raise ValueError("T_mc and P_mc can't both be used: either a setpoint (T_mc, held by DECS's loop) or a "
                             "fixed heater power (P_mc).")
        if self.temperature_settle is not None:
            if not used:
                raise ValueError("temperature_settle is for a measurement that sets T_mc or P_mc.")
            resolve_settle(self.temperature_settle)

    def fridge_control(self) -> str | None:
        """"T_mc" or "P_mc" if this measurement sets the fridge, else None."""
        return next((control for control in FRIDGE_CONTROLS
                     if control in self.hold or any(axis.control == control for axis in self.axes)), None)

    def _check_events(self, swept: list) -> None:
        if not self.events:
            return
        if swept != [TIME]:
            raise ValueError("events need time as the only axis: axes=[Axis(control='time', every=..., duration=...)].")
        last = float(self.axes[0].points()[-1])
        for event in self.events:
            if event.time > last + 1e-9:
                raise ValueError(f"The event {event.describe()} comes after the last point of the time axis "
                                 f"({last:g} s).")
            for control in event.set:
                if control not in self.hold:
                    raise ValueError(f"The event {event.describe()} changes {control}, so {control} must be in hold "
                                     f"(its value before the first event), e.g. hold={{'{control}': 0.0}}.")

    def wiring_outputs(self, wiring) -> list[str]:
        """The outputs in more_outputs this measurement uses, in the wiring's order (the order each kind is moved in).
        (A name that isn't in the wiring: wiring_name_problems says so.)"""
        return [name for name in wiring.more_outputs if name in self.wiring_names()]

    def wiring_names(self) -> list[str]:
        """The names from the wiring (more_outputs in my_setup/device.py) this measurement uses, in the order met."""
        named = [*(axis.control for axis in self.axes), *self.hold, *self.end,
                 *(control for event in self.events for control in event.set)]
        return list(dict.fromkeys(name for name in named if is_wiring_name(name)))

    def acquisitions(self) -> list:
        """What is read at each point, in order (left out: [Demod()]). A measurement that sets the fridge also
        reads its temperature (Temperature("T_mc") is added if it isn't listed)."""
        chosen = list(self.acquire) if self.acquire is not None else [Demod()]
        if self.fridge_control() is not None and Temperature("T_mc") not in chosen:
            chosen.append(Temperature("T_mc"))
        return chosen

    def uses_mfli(self) -> bool:
        """Whether this measurement uses the MFLI: its outputs (V_sd, V_g, a pulse on the gate), its demodulator, or a stream.
        One that doesn't leaves the bias and gate exactly as they are, and doesn't need the MFLI connected."""
        named = ({axis.control for axis in self.axes} | set(self.hold) | set(self.end)
                 | {control for event in self.events for control in event.set})
        return (any(declared(name).instrument == "mfli" for name in named)    # (every name checked by then)
                or self.pulse is not None or any("mfli" in a.instruments for a in self.acquisitions()))

    def uses_field(self) -> bool:
        """Whether this measurement moves the magnet: the field swept or held."""
        return "field_z" in self.hold or self.field_axis() is not None

    def field_axis(self) -> Axis | None:
        return next((axis for axis in self.axes if axis.control == "field_z"), None)

    def time_axis(self) -> Axis | None:
        return next((axis for axis in self.axes if axis.control == TIME), None)

    def instruments(self) -> set:
        """What must be connected for this measurement."""
        needed = {"mfli"} if self.uses_mfli() else set()
        needed |= {name for acquisition in self.acquisitions() for name in acquisition.instruments}
        if self.uses_field():
            needed.add("mips")
        if self.pulse is not None:
            needed.add("awg")
        return needed

    def lockin_axes(self) -> dict[str, list[float]]:
        """The lock-in settings this measurement sweeps, {setting: every value, in order}: config/settings.py's
        resolve_settings checks them and starts the measurement at each one's first value."""
        return {lockin_setting_of(axis.control): [float(v) for v in axis.points()]
                for axis in self.axes if is_lockin_setting(axis.control)}

    def values_of(self, control: str) -> np.ndarray:
        """Every value this control takes during the sweep (if it is held: its value, then any events' values)."""
        for axis in self.axes:
            if axis.control == control:
                return axis.points()
        changes = [event.set[control] for event in sorted(self.events, key=lambda e: e.time) if control in event.set]
        return np.array([self.hold[control], *changes], dtype=float)

    def stored_order(self) -> list[str]:
        """The swept controls in the order they are registered. plottr shows the LAST one on the x axis
        (checked in the lab), so plot_x (default: the inner axis) goes last. A one-off reading: none."""
        if not self.axes:
            return []
        on_x = self.plot_x or self.axes[-1].control
        return [axis.control for axis in self.axes if axis.control != on_x] + [on_x]

    def dataset_name(self) -> str:
        """e.g. "gate_trace | V_sd = 5e-06 V", or with two axes
        "charge_stability | V_g = 0.4 to 0.6 V, V_sd = -0.001 to 0.001 V", and ", pulse square" if it has one.
        A time axis shows its range too ("t = 0 to 1800 s")."""
        def span(axis):
            values = axis.points() if axis.control == TIME else axis.values
            control = declared(axis.control)
            unit = f" {control.unit}" if control.unit else ""          # (e.g. lockin.order has none)
            return f"{control.short} = {values[0]:g} to {values[-1]:g}{unit}"
        parts = []
        if len(self.axes) == 2:
            parts += [span(axis) for axis in self.axes]
        elif self.axes and self.axes[0].control == TIME:
            parts.append(span(self.axes[0]))
        parts += [f"{declared(name).short} = {value:g} {declared(name).unit}" for name, value in self.hold.items()]
        if self.pulse is not None:
            parts.append(f"pulse {self.pulse}")
        return f"{self.name} | {', '.join(parts)}" if parts else self.name

    def end_text(self) -> str:
        """Where this measurement leaves its controls, e.g. "V_g 0.4 V; if it completes: B 0 T, heater off". The gate
        goes to its end value however the measurement ends; the field and the fridge only if it completes (after a
        stop the magnet holds where it is and the heater is left as it is). The bias always ends at 0 V with its
        output off, so it isn't listed. "" if `end` gives nothing (the controls are left as they are)."""
        def text(name, value):
            return "heater off" if value == OFF else f"{declared(name).short} {value:g} {declared(name).unit}"
        always = [text(name, value) for name, value in self.end.items() if declared(name).kind != "slow"]
        completed = [text(name, value) for name, value in self.end.items() if declared(name).kind == "slow"]
        parts = [", ".join(always)] if always else []
        if completed:
            parts.append("if it completes: " + ", ".join(completed))
        return "; ".join(parts)


def wiring_name_problems(sweep: Sweep, wiring: Wiring) -> list[str]:
    """The names from the wiring this measurement uses (Sweep.wiring_names), looked up in the wiring: each must be
    in more_outputs; a gate needs its end value, as V_g does; a bias always ends at 0 V, as V_sd does. (The
    pre-flight and run_sweep both check this.)"""
    problems = []
    for name in sweep.wiring_names():
        if name not in wiring.more_outputs:
            known = [n for n in wiring.names() if n != "V_ac"]
            problems.append(f"{name} isn't in the wiring ({', '.join(known)}).")
        elif wiring.kind_of(name) == "gate" and name not in sweep.end:
            problems.append(f"Say where {name} should be left afterwards: end={{..., '{name}': ...}}.")
        elif wiring.kind_of(name) == "bias" and name in sweep.end:
            problems.append(f"{name} is a bias: it always ends at 0 V, so it can't be given in end.")
    return problems


def acquire_in_every(queue: list, acquire_always: list) -> list:
    """The measurements of `queue`, each also acquiring what is in `acquire_always` (main.py), after its own
    acquisitions (or after the default Demod()), once each."""
    if not acquire_always:
        return list(queue)
    extended = []
    for sweep in queue:
        acquire = sweep.acquisitions()
        acquire += [a for a in acquire_always if a.describe() not in {b.describe() for b in acquire}]
        settings = {name: getattr(sweep, name) for name in type(sweep).model_fields}
        extended.append(type(sweep)(**{**settings, "acquire": acquire}))
    return extended


# ======================================================================
#     The engine
# ======================================================================

@ctrl_c_guard()   # 1st Ctrl+C stops the measurement; further presses are ignored until cleanup is done
def run_sweep(station, exp, sweep: Sweep, *,
              voltage_steps: dict,
              extra_metadata: dict,
              config: UserConfig,
              device_limits: dict | None = None,
              wiring: Wiring,
              pulses: dict | None = None,
              awg_lines: dict | None = None,
              fridge=None,
              temperature_settle: dict | None = None):
    """
    Run one Sweep (see the module docstring).

    voltage_steps, device_limits, extra_metadata, config, wiring, pulses, awg_lines, temperature_settle: as in
    my_setup/, the same for every measurement (pulses and awg_lines are only needed if the sweep has a pulse,
    temperature_settle if it sets T_mc or P_mc).
    fridge: the Proteox (core/fridge.py's Fridge), or None if it isn't connected: its temperature goes in the
    metadata, Temperature(...) reads it, and T_mc or P_mc set it.
    """
    problems = wiring_name_problems(sweep, wiring)     # the names from the wiring: each in it, a gate with its end
    if problems:
        raise ValueError(f"{sweep.name}: " + " ".join(problems) + " Nothing has been moved.")
    used = sweep.wiring_outputs(wiring)      # the outputs in more_outputs it moves, in the wiring's order
    uses_mfli = sweep.uses_mfli()
    if uses_mfli:
        assert config.mfli is not None, "MFLI configuration is required in the UserConfig for this measurement."

    inner = sweep.axes[-1] if sweep.axes else None            # the fast axis, or the only one (None: a one-off reading)
    outer = sweep.axes[0] if len(sweep.axes) == 2 else None       # the slow axis, if there are two
    end_gate_value = sweep.end.get("V_g")                     # (None: the measurement doesn't use the MFLI)
    time_axis = sweep.time_axis()

    uses_field = sweep.uses_field()                           # the field swept or held
    field_axis = sweep.field_axis()                           # the field swept (the outer axis, or the only one)

    meas = Measurement(exp=exp, station=station, name=sweep.dataset_name())
    controls = {}

    # --- The magnet (z only, via the iPS's GRPZ supply; see instruments/mips.py) ---
    grpz = field_measured = None
    field_read = {}                                           # a held field, as read back once there (metadata)
    if uses_field:
        assert config.mips is not None, "MiPS configuration is required in the UserConfig for this measurement."
        grpz = station.mips.GRPZ
        controls["field_z"] = make_field_parameter(station.mips, config.mips)   # named "Field"
        # Check the whole field sweep (and the end value) is within the limits BEFORE anything moves
        for field in (np.min(sweep.values_of("field_z")), np.max(sweep.values_of("field_z")), sweep.end["field_z"]):
            controls["field_z"].validate(float(field))
        if field_axis is not None:
            # Field as read back from the iPS once it is holding at each step (one value per field step)
            field_measured = Parameter(name="Field_measured", label="Measured field (z)", unit="T")

    # --- Bias (device volts, range-checked) and gate (within the device limits), from the wiring. With an amplitude
    #     axis, the limits come from its largest amplitude (config/settings.py's at_largest_amplitude) ---
    outputs = None
    lockin_axes = sweep.lockin_axes()                         # {setting: values}: lock-in settings swept as axes
    if uses_mfli:
        assert config.mfli is not None
        for setting, values in lockin_axes.items():           # each value, as a lock-in setting (the queue's check
            for value in sorted(set(values)):                  # does this too), before anything moves
                at_values(config.mfli, {setting: value}, f"{sweep.name}: the axis {LOCKIN_PREFIX}{setting}")
        outputs = MFLIOutputs(station.mfli, wiring, at_largest_amplitude(config.mfli, lockin_axes),
                              voltage_steps, device_limits)
        controls.update({"V_sd": outputs.V_sd, "V_g": outputs.V_g})
        controls.update({name: outputs.named[name] for name in used})     # (each in its own steps, by its kind)

        # --- Checks, BEFORE anything moves (every value, including the events') ---
        bias_values = sweep.values_of("V_sd")
        outputs.V_sd.validate(float(np.min(bias_values)))
        outputs.V_sd.validate(float(np.max(bias_values)))
        for name in used:          # within its limits and its output's range (a gate's end value too)
            outputs.check_values(name, [*sweep.values_of(name), *([sweep.end[name]] if name in sweep.end else [])])

    # --- A pulse: worked out and checked as in the pre-flight (every value, if its settings are swept); the AWG's
    #     output must be off ---
    player = swept = shift_column = None
    if sweep.pulse is not None:
        assert outputs is not None
        pulse_axes = [axis.control for axis in sweep.axes if is_pulse_setting(axis.control)]
        pulse_now = {setting_of(control): float(sweep.values_of(control)[0]) for control in pulse_axes}
        if pulse_axes:
            swept, problems, _ = plan_swept_pulse(sweep.pulse, pulses, awg_lines,
                                                  {setting_of(c): list(sweep.values_of(c)) for c in pulse_axes})
            plan = swept.plans.get(swept.plan_key(pulse_now)) if swept is not None else None
            if swept is not None:
                problems += swept.gate_problems(sweep.values_of("V_g"), outputs.V_g.limits)
        else:
            plan, problems = plan_pulse(sweep.pulse, pulses, awg_lines)
            if plan is not None:
                problems += plan.gate_problems(sweep.values_of("V_g"), outputs.V_g.limits)
        if problems:
            raise ValueError("\n".join(problems) + "\nNothing has been moved.")
        assert plan is not None
        awg = getattr(station, "awg", None)
        if awg is None:
            raise RuntimeError(f"{sweep.name} plays pulse '{sweep.pulse}', but the AWG isn't connected.")
        player = PulsePlayer(awg, plan, swept)
        player.check_off()

        shifts = any(p.dc_shift for p in (swept.plans.values() if swept is not None else [plan]))
        gate_now = {"value": None, "shift": plan.dc_shift}      # V_g as written, and the DC shift of the pulse playing
        if shifts:
            # The auxout is set to V_g + shift; V_g as written is what is saved
            gate = outputs.V_g

            def set_gate(value):
                gate_now["value"] = value
                gate(value + gate_now["shift"])
            controls["V_g"] = Parameter(name="V_g", label="Gate voltage", unit="V", set_cmd=set_gate,
                                        get_cmd=lambda: gate() - gate_now["shift"])

        if swept is not None:
            # Each pulse setting is a control: a new value replaces the pulse while it plays (the bias stays on;
            # the step is within the checked gate limits), moves the auxout if the shift changes, then waits for
            # the tee to settle
            def set_pulse(setting, value):
                pulse_now[setting] = float(value)
                new = swept.plan_for(pulse_now)
                if new is player.plan:
                    return
                player.change(new)
                if shifts:
                    gate_now["shift"] = new.dc_shift
                    if gate_now["value"] is not None:
                        outputs.V_g(gate_now["value"] + new.dc_shift)
                logging.debug(f"Pulse '{sweep.pulse}': " + ", ".join(f"{s} = {v:g}" for s, v in pulse_now.items()))
                time.sleep(player.settle_s)
            for control in pulse_axes:
                setting = setting_of(control)
                controls[control] = Parameter(name=column_of(control), label=f"Pulse {setting}", unit=unit_of(setting),
                                              set_cmd=partial(set_pulse, setting))
            if shifts:      # it changes with the pulse: saved at every point
                shift_column = Parameter(name="auxout_shift", label="Auxout shift (the pulse's DC shift)", unit="V")

    # --- The fridge (T_mc or P_mc): every value within the limits, and the fridge connected and settable, BEFORE
    #     anything moves ---
    temperature = None
    fridge_control = sweep.fridge_control()
    if fridge_control is not None:
        unit, what = FRIDGE[fridge_control]
        problems = limit_problems(fridge_control, sweep.values_of(fridge_control), sweep.end[fridge_control],
                                  device_limits)
        if problems:
            raise ValueError("\n".join(problems) + "\nNothing has been moved.")
        if fridge is None:
            raise RuntimeError(f"{sweep.name} sets the {what} ({fridge_control}), but the fridge (Proteox) isn't "
                               f"connected. Nothing has been moved.")
        problem = fridge.set_problem()
        if problem is not None:
            raise RuntimeError(f"{sweep.name} can't set the fridge: {problem}\nNothing has been moved.")
        pause = next((axis.pause for axis in sweep.axes if axis.control == fridge_control), 0.0)
        temperature = TemperatureControl(fridge, fridge_control,
                                         resolve_settle(temperature_settle, sweep.temperature_settle), pause=pause)
        controls[fridge_control] = Parameter(name=FRIDGE_COLUMNS[fridge_control], label=what.capitalize(), unit=unit,
                                             set_cmd=temperature.go_to)

    if outputs is not None:        # no gate already outside its limits (one is moved back only with every bias at 0)
        outputs.check_gate_before_start([*sweep.values_of("V_g"), end_gate_value], used=used)
        for name in used:
            if wiring.kind_of(name) == "gate":
                outputs.check_gate_before_start([*sweep.values_of(name), sweep.end[name]], name=name, used=used)

    # --- What is acquired at each point (engine/acquire.py; by default the demodulator: X, Y, R, phase and I or
    #     dI/dV, all from one sample) ---
    timing = {"origin_unix": None} if time_axis is not None else None    # the time axis's start, for T_mc_time
    readings = [acquisition.start(station=station, config=config, wiring=wiring, fridge=fridge, timing=timing)
                for acquisition in sweep.acquisitions()]
    demod = next((reading for reading in readings if isinstance(reading, DemodReading)), None)   # demodulator 0
    # Fridge readings besides T_mc (e.g. Temperature("T_still")): the background reader reads them during this
    # measurement only (back to T_mc alone at the end)
    fridge_also = [a.reading for a in sweep.acquisitions() if isinstance(a, Temperature) and a.reading != "T_mc"]
    if fridge is not None and fridge_also:
        fridge.read_also(fridge_also)
    harmonics = [reading for reading in readings if isinstance(reading, HarmonicReading)]       # 1 to 3
    harmonics += [stream for stream in readings if isinstance(stream, StreamReading) and stream.harmonics]   # (theirs)

    def settling_time() -> float:
        """The wait before reading a point (the longest any acquisition needs), with the settings in force now: a
        lock-in time constant or settle axis changes it between points."""
        return max((reading.settle_s for reading in readings), default=0.0)

    # --- Lock-in settings swept as axes (lockin.<setting>; docs/design_controls.md, stage 3): each changed by a step,
    #     between points (and to its first value before anything is switched on). Every value was checked first
    #     (config/settings.py; the output limits from the largest amplitude, above). dI/dV is divided by the
    #     amplitude in force at each point; the wait per point follows the filter in force ---
    def set_lockin(setting: str, value: float) -> None:
        assert outputs is not None
        if setting == "amplitude":
            outputs.set_amplitude(float(value))
            if demod is not None:
                demod.readout.set_excitation(float(value))
        elif setting == "frequency":      # (dI/dV doesn't depend on it: the readout is unchanged)
            outputs.set_frequency(float(value))
        elif setting in FILTER:           # every demodulator read (Sweep refuses these without a Demod)
            assert demod is not None or harmonics
            if demod is not None:
                demod.readout.set_filter(setting, float(value))
            for harmonic in harmonics:
                harmonic.set_filter(setting, float(value))
        else:
            raise ValueError(f"lockin.{setting}: no way to set it during a run.")
        logging.debug(f"Lock-in: {setting} = {float(value):g} {declared(LOCKIN_PREFIX + setting).unit}")
    for setting in lockin_axes:
        control = declared(LOCKIN_PREFIX + setting)
        controls[control.name] = Parameter(name=control.column, label=f"Lock-in {setting.replace('_', ' ')}"
                                           + (" (at the device)" if setting == "amplitude" else ""),
                                           unit=control.unit, set_cmd=partial(set_lockin, setting))

    # --- Time, and the controls that events change (saved at every point) ---
    if time_axis is not None:
        controls[TIME] = Parameter(name=TIME, label="Time (from the start of the time axis)", unit="s")
    event_columns = {}
    for event in sweep.events:
        for control in event.set:
            words = FRIDGE[control][1] if control in FRIDGE else declared(control).words
            event_columns.setdefault(control, Parameter(name=declared(control).column, label=f"{words.capitalize()} "
                                                        f"(as set; changed by events)", unit=declared(control).unit))
    # How an event sets each control: as the sweep would, except T_mc: the setpoint sent, not waited for
    event_setters = {"T_mc": temperature.send} if temperature is not None and fridge_control == "T_mc" else {}

    # Swept controls, in the order they are registered (the LAST is plottr's x axis)
    stored = tuple(controls[control] for control in sweep.stored_order())
    for parameter in stored:
        meas.register_parameter(parameter)
    for reading in readings:
        for parameter in reading.parameters:
            # A trace (engine/acquire.py): one array per point, with its own time axis (registered with it)
            meas.register_parameter(parameter, setpoints=stored,
                                    **({"paramtype": "array"} if isinstance(parameter, ParameterWithSetpoints) else {}))
    if field_measured is not None:
        meas.register_parameter(field_measured, setpoints=(controls["field_z"],))
    if shift_column is not None:
        meas.register_parameter(shift_column, setpoints=stored)
    for parameter in event_columns.values():
        meas.register_parameter(parameter, setpoints=stored)
    # The shape of what is saved (QCoDeS's own set_shapes, as its dond does): QCoDeS then keeps the data in arrays
    # made once at the start, instead of copying them all at every point (which slows a large map down as it grows).
    # Everything saved at each point: one value per point of the axes, (outer, inner) or (inner,); the measured field
    # with a field axis: one per field step. (A one-off reading: one value per column, no shape to give.)
    if sweep.axes:
        shape = tuple(len(axis.points()) for axis in sweep.axes)
        per_point = [parameter for reading in readings for parameter in reading.parameters]
        per_point += [shift_column] if shift_column is not None else []
        per_point += list(event_columns.values())
        shapes = {parameter.register_name: shape + _trace_shape(parameter) for parameter in per_point}
        if field_measured is not None:
            shapes[field_measured.register_name] = (len(field_axis.points()),)
        meas.set_shapes(shapes)

    if inner is None:
        how_swept = {}
    elif outer is None:
        how_swept = {"hysteretic": inner.hysteretic}
    else:
        how_swept = {f"{declared(outer.control).column}_hysteretic": outer.hysteretic,
                     f"{declared(inner.control).column}_hysteretic": inner.hysteretic,
                     f"{declared(inner.control).column}_zigzag": inner.zigzag}
    if uses_field:
        how_swept["field_z_end"] = float(sweep.end["field_z"])
        if field_axis is not None:
            how_swept.update({"field_pause": float(field_axis.pause),
                              "extra_initial_wait_s": float(field_axis.first_wait)})
    gate_and_ramps = {}
    if outputs is not None:
        bias_low, bias_high, _ = limits_of(outputs.wiring, "V_sd", device_limits)   # (its own, or a bias's default)
        gate_and_ramps = {"V_g_end": float(end_gate_value), "V_g_limit_low": outputs.V_g.limits[0],
                          "V_g_limit_high": outputs.V_g.limits[1], "V_sd_limit_low": float(bias_low),
                          "V_sd_limit_high": float(bias_high), **ramp_metadata(voltage_steps)}
        gate_and_ramps.update({f"{name}_end": float(sweep.end[name]) for name in used if name in sweep.end})
        # An output in more_outputs this measurement doesn't mention isn't moved: where it is, read now, before
        # anything moves (e.g. a heater left on), in its own units (a bias: V at the device). A bias left on: a
        # warning, as the gates will move with it on
        gate_and_ramps.update({f"{name}_at_start": float(outputs.named[name]())
                               for name in outputs.wiring.more_outputs if name not in used})
        for name in outputs.wiring.more_outputs:
            if name not in used and outputs.wiring.kind_of(name) == "bias":
                try:
                    outputs.require_named_zero(name)
                except RuntimeError as e:
                    logging.warning(f"{e} {sweep.name} doesn't use {name}, so it stays on while the gates move (to "
                                    f"bring it to 0 V first, use it: hold={{..., '{name}': 0.0}}).")
    added = {}                                   # (only for what the original scripts couldn't do)
    if sweep.acquisitions() != [Demod()]:
        added["acquire"] = ", ".join(acquisition.describe() for acquisition in sweep.acquisitions())
    if time_axis is not None:
        added.update(time_every=float(time_axis.every), time_duration=float(time_axis.duration))
    if sweep.events:
        added["events"] = "; ".join(event.describe() for event in sorted(sweep.events, key=lambda e: e.time))
    full_metadata = {
        "measurement_type": sweep.name,
        **{declared(control).column: float(value) for control, value in sweep.hold.items()},
        **{key: value for axis in sweep.axes
           for key, value in sweep_metadata(declared(axis.control).column, axis.points()).items()},   # e.g. V_g_min, V_g_max, V_g_points
        **how_swept,
        **gate_and_ramps,
        **(temperature.metadata(sweep.end[fridge_control]) if temperature is not None else {}),
        **{key: value for reading in readings for key, value in reading.metadata().items()},
        **(outputs.metadata() if outputs is not None else {}),    # wiring, dividers, output amplitude
        **optional_station_metadata(station),    # e.g. field_at_start (the field BEFORE any ramp), if the iPS is connected
        **config_metadata(config, *(["mfli"] if uses_mfli else []), *(["mips"] if uses_field else [])),
        **(player.metadata(swept) if player is not None else {}),
        **added,
        **(fridge.metadata() if fridge is not None else {}),     # e.g. fridge_T_mc_start, if it can be read
        **extra_metadata,
    }
    for setting in lockin_axes:      # a swept lock-in setting isn't one value (its axis's min, max, points: above)
        for key in ONE_VALUE_METADATA[setting]:
            full_metadata.pop(key, None)

    if demod is not None:
        mfli_cfg = config.mfli
        amplitude = (f"amplitude swept {min(lockin_axes['amplitude']) * 1e6:g} to "
                     f"{max(lockin_axes['amplitude']) * 1e6:g} uV" if "amplitude" in lockin_axes else
                     f"{mfli_cfg.sigout.amplitude_device * 1e6:g} uV")
        frequency = (f"frequency swept {min(lockin_axes['frequency']):g} to {max(lockin_axes['frequency']):g} Hz"
                     if "frequency" in lockin_axes else f"{mfli_cfg.oscillator.frequency:g} Hz")
        excitation = ("DC" if np.isclose(mfli_cfg.oscillator.frequency, 0.0) else
                      f"{frequency}, {amplitude} at the device")
        first = f"before the first{'' if outer is None else ' of each line'}"
        if any(setting in lockin_axes for setting in FILTER):
            # (from the axes' values: the readout is set to their first values only once the run starts)
            def swept(setting: str, one, unit: str = "") -> str:
                values = lockin_axes.get(setting)
                return f"{one:g}{unit}" if values is None else f"swept {min(values):g} to {max(values):g}{unit}"
            waits = [demod.readout.settling_for(at_values(mfli_cfg, {"time_constant": tc, "settle": settle}))
                     for tc in set(lockin_axes.get("time_constant", [mfli_cfg.demod.filter_time_constant]))
                     for settle in set(lockin_axes.get("settle", [mfli_cfg.demod.filter_settling_tc_multiple]))]
            wait = (f"{waits[0]:.3g} s per point (x4 {first})" if len(waits) == 1 else
                    f"{min(waits):.3g} to {max(waits):.3g} s per point, as the axis sets it (x4 {first})")
            logging.info(f"Lock-in: {excitation}, TC {swept('time_constant', mfli_cfg.demod.filter_time_constant, ' s')}"
                         f", order {swept('order', mfli_cfg.demod.filter_order)}, settle "
                         f"{swept('settle', mfli_cfg.demod.filter_settling_tc_multiple, ' tc')} -> {wait}")
        else:
            logging.info(f"Lock-in: {excitation}, TC {mfli_cfg.demod.filter_time_constant:g} s, order "
                         f"{mfli_cfg.demod.filter_order} -> {demod.settle_s:.3g} s per point ({4 * demod.settle_s:.3g} s "
                         f"{first})")
    if "acquire" in added:
        logging.info(f"Acquiring: {added['acquire']}")
    if time_axis is not None:
        logging.info(f"Time axis: a point every {time_axis.every:g} s for {time_axis.duration:g} s "
                     f"({len(time_axis.points())} points)" + (f"; events: {added['events']}" if sweep.events else ""))

    # How each control used will be left; engine/safe_order.py puts them in the safe order (the magnet's HOLD first
    # after a stop; every bias to 0 and off; the pulse off; every gate to its end value; then, only if the run
    # completed, the fridge and the field to their end values). The bias and gate, if not used: left as they are.
    # Made here, before anything moves, so that a mistake in it stops the run before it starts, never mid-cleanup.
    leaving = []
    if grpz is not None:
        # The iPS keeps ramping on its own after Python stops, so after a stop it is told to HOLD. Its ramp to the
        # end value can take minutes, so it is the one interruptible step: Ctrl+C holds it where it has got to.
        end_field = sweep.end["field_z"]
        leaving.append(Leaving("slow", steps=[(f"Ramp field to end value {end_field} T",
                                               lambda: controls["field_z"](end_field), lambda: hold_field(grpz))],
                               if_stopped=[("Hold magnet at its current field", lambda: hold_field(grpz))]))
    fridge_end = sweep.end.get(fridge_control) if temperature is not None else None
    if temperature is not None:
        # To its end value (no wait), or the heater off. After a stop: as it is (DECS keeps holding the last
        # setpoint or power: safe for the fridge).
        leaving.append(Leaving("slow", steps=[("Mixing chamber heater off" if fridge_end == OFF else
                                               f"Fridge to its end value ({fridge_control} = {fridge_end:g} "
                                               f"{FRIDGE[fridge_control][0]})",
                                               lambda: temperature.finish(fridge_end))]))
    if outputs is not None:
        leaving += mfli_leaving(outputs, end_gate_value, {name: sweep.end.get(name) for name in used})
    pulse_off = [("Switch AWG output off and stop the AWG", player.switch_off)] if player is not None else []

    # Everything that moves an instrument is inside the try, so the cleanup in `finally` always runs.
    # Ctrl+C is NOT caught here: the cleanup runs, then main.py stops the whole run.
    completed = False
    run_id = dataset = None
    points_saved = 0
    clock = {"late": 0, "started": None, "events": []}   # the time axis: points read late, its start, events' times
    dropouts_before = len(DROPOUTS)                       # instruments that stop answering and come back (core/reconnect.py)
    try:
        mark_moving()
        if player is not None:
            player.load()   # the pulse onto the AWG, its output still off
        if outputs is not None:
            outputs.prepare(used)   # e.g. clears a leftover aux DC first; every bias in more_outputs it uses to 0 V
        for setting, values in lockin_axes.items():   # each swept lock-in setting at its first value (the queue has
            set_lockin(setting, values[0])             # applied it already), before anything is switched on

        # How each control used gets to its first value; engine/safe_order.py's start() does it in the safe order:
        # the field, then the fridge -> the gate -> the pulse on (the tee settled) -> the bias on (at 0 V DC) and up
        starting = []
        field_now = {"value": None}                       # the field the magnet was last ramped to
        if uses_field:
            def field_to_first():
                """Ramp to its first (or held) value, then first_wait if asked for."""
                first_field = float(sweep.values_of("field_z")[0])
                wait = field_axis.first_wait if field_axis is not None else 0.0
                logging.info(f"Field to {first_field:g} T" + (f", then waiting {wait:g} s" if wait else ""))
                controls["field_z"](first_field)
                field_now["value"] = first_field
                if field_axis is None:                    # held: its value as read back, for the metadata
                    field_read["field_z_measured"] = float(grpz.field())
                if wait:
                    time.sleep(wait)
            starting.append(Starting("slow", field_to_first))
        if temperature is not None:
            def fridge_to_first():
                """Its first value, then wait until it is stable there (after the field's ramp, so that the ramp's
                heating has passed too)."""
                first = float(sweep.values_of(fridge_control)[0])
                logging.info(f"Fridge: {FRIDGE[fridge_control][1]} to {first:g} {FRIDGE[fridge_control][0]}, "
                             f"before the gate and bias move")
                controls[fridge_control](first)
            starting.append(Starting("slow", fridge_to_first))
        if outputs is not None:
            first_gate = sweep.values_of("V_g")[0]
            starting.append(Starting("gate", lambda: controls["V_g"](first_gate)))   # (with a DC shift: shifted)

            def bias_on_and_up():
                outputs.bias_on()
                outputs.V_sd(sweep.values_of("V_sd")[0])
            starting.append(Starting("bias", bias_on_and_up))

            # Each output in more_outputs it uses, by its kind: a gate with the gates, a bias (at 0 V, no switch)
            # with the biases; within a kind after V_g's or V_sd's, in the wiring's order
            for name in used:
                def to_first(name=name, first=float(sweep.values_of(name)[0])):
                    logging.info(f"{name} ({wiring.kind_of(name)}) to {first:g} V")
                    controls[name](first)
                starting.append(Starting(wiring.kind_of(name), to_first))

        def pulse_on():
            player.switch_on()
            time.sleep(player.settle_s)
        start(starting, pulse_on if player is not None else None)
        if outputs is not None:
            if player is None:
                logging.info(f"Gate to {first_gate:g} V, bias output on")
            else:
                shifted = f" (auxout {first_gate + player.plan.dc_shift:.6g} V)" if player.plan.dc_shift else ""
                logging.info(f"Gate to {first_gate:g} V{shifted}, pulse '{sweep.pulse}' on (AWG channel "
                             f"{player.plan.channel}), bias output on")

        def after_field_step(value: float) -> None:
            """A field axis: the pause, then (T_mc held) wait for the mixing chamber to be stable again, if the field
            really changed (a ramp heats it)."""
            time.sleep(field_axis.pause)          # extra pause, e.g. for the fridge to recover from the heating
            if temperature is not None and value != field_now["value"]:
                temperature.wait_again(f"the field step to {value:g} T")
            field_now["value"] = value

        # With traces: QCoDeS doesn't keep the whole dataset in memory as well (it could be GBs; nothing reads it)
        has_traces = any(isinstance(p, ParameterWithSetpoints) for reading in readings for p in reading.parameters)
        with meas.run(**({"in_memory_cache": False} if has_traces else {})) as datasaver:
            run_id = datasaver.run_id
            dataset = datasaver.dataset
            add_metadata(dataset, full_metadata)

            if inner is None:
                # A one-off reading: nothing is swept. The usual settling (4x, as before a line's first point), then
                # every acquisition once
                time.sleep(settling_time() * 4)
                read = [pair for reading in readings for pair in reading.read()]
                as_set = [(shift_column, gate_now["shift"])] if shift_column is not None else []
                datasaver.add_result(*read, *as_set)
                status.saved("point", as_set, read)
                points_saved += 1

            # One line = one pass of the inner axis. With one axis there is a single line; with two, one
            # line per value of the outer axis. Progress bars: with two axes, the outer axis's on the first
            # line and the current inner line's below it (cleared at the end of each line); with one, just one.
            set_inner = None if inner is None else controls[inner.control]
            set_outer = None if outer is None else controls[outer.control]
            def described(control):
                return declared(control).words
            if inner is None:
                lines = []                                   # (the one-off reading is done above)
            elif outer is None:
                lines = [(None, inner.points())]
            else:
                lines = ((value, inner.points()) for value in tqdm(outer.points(), position=0,
                                                                    desc=f"Sweeping {described(outer.control)}"))

            held = dict(sweep.hold)                                  # the held controls, as events change them
            pending = sorted(sweep.events, key=lambda e: e.time)     # (same time: in the order written)
            outer_origin = None
            for line_number, (outer_value, line) in enumerate(lines):
                if set_outer is not None:
                    if outer is not None and outer.control == TIME:
                        # The inner sweep repeated every `every` s: wait for this line's time (none if late)
                        if outer_origin is None:
                            outer_origin = _start_clock(clock, timing)
                        outer_value = _wait_for(outer_origin, outer_value, outer.every, clock)
                    else:
                        set_outer(outer_value)           # (the field: limit check, ramp, wait for HOLD, field check)
                    if outer is field_axis and grpz is not None and field_measured is not None:
                        after_field_step(outer_value)
                        read_back = (field_measured, grpz.field())
                        datasaver.add_result((set_outer, outer_value), read_back)
                        status.saved("line", [(set_outer, outer_value)], [read_back])   # (the panel: core/status.py)
                    if inner.zigzag and line_number % 2 == 1:
                        line = line[::-1]            # every other line backwards: no fly-back between lines
                # (made here, once the outer value has been reached, so its clock covers only this line)
                nested = outer is not None
                line = tqdm(line, desc=("  " if nested else "") + f"Sweeping {described(inner.control)}",
                            position=1 if nested else 0, leave=not nested)
                origin = None
                for i, value in enumerate(line):
                    if inner.control == TIME:
                        # Nothing is set along a time axis: the usual settling once, then each point at its time
                        if i == 0:
                            time.sleep(settling_time() * 4)
                            origin = _start_clock(clock, timing)
                        assert origin is not None
                        while pending and pending[0].time <= value:       # events due before this point
                            event = pending.pop(0)
                            _wait_until(origin + event.time)
                            began = time.monotonic() - origin
                            for control, target in event.set.items():
                                event_setters.get(control, controls[control])(target)
                                held[control] = target
                            clock["events"].append((began, time.monotonic() - origin))
                            logging.info(f"Event {event.describe()}: done at {clock['events'][-1][1]:.3f} s")
                        value = _wait_for(origin, value, inner.every, clock)
                    else:
                        set_inner(value)
                        if inner is field_axis:          # the field as the only axis
                            after_field_step(value)
                        # An extra conservative wait before the first point of a line, the standard settling time after
                        # that (with the filter in force at this point)
                        time.sleep(settling_time() * 4 if i == 0 else settling_time())
                    # Each acquisition, in the order written (by default one demod sample -> I or dI/dV, X, Y, R, phase)
                    setpoints = [(set_inner, value)]
                    if set_outer is not None:
                        setpoints.append((set_outer, outer_value))
                    if shift_column is not None:
                        setpoints.append((shift_column, gate_now["shift"]))
                    read = [pair for reading in readings for pair in reading.read()]
                    as_set = [(column, held[control]) for control, column in event_columns.items()]  # (by events)
                    values = read + as_set
                    if inner is field_axis and field_measured is not None:
                        read_back = (field_measured, grpz.field())
                        values.append(read_back)
                        read = read + [read_back]
                    datasaver.add_result(*setpoints, *values)
                    # (the panel, core/status.py: only references, never waited for; the events' values are set ones)
                    status.saved("point", setpoints + as_set if as_set else setpoints, read)
                    points_saved += 1

        completed = True

    finally:
        not_done = run_cleanup(end_steps(leaving, completed, pulse_off,
                                         player.require_off if player is not None else None))

        if grpz is not None and not completed:
            logging.warning("Run did not complete: the magnet has been left HOLDING at its current field. "
                            "Ramp it manually when you are ready.")
        if temperature is not None and not completed and temperature.sent_any:
            logging.warning(f"Run did not complete: the mixing chamber heater has been left as it is (the "
                            f"{FRIDGE[fridge_control][1]} last sent stays: DECS keeps holding it). Change it in the "
                            f"DECS GUI, or with the next measurement, when you are ready.")
        if not not_done:      # (anything not done has just been reported as an ERROR by run_cleanup)
            if outputs is not None:
                state = f"Bias at 0 V and off, {'AWG output off, ' if player is not None else ''}gate at {end_gate_value:g} V"
                state += "".join(f", {name} at {sweep.end.get(name, 0.0):g} V" for name in used)
            else:
                state = "The bias and gate weren't used (left as they were)"
            if temperature is not None and completed:
                state += (", mixing chamber heater off" if fridge_end == OFF else
                          f", {fridge_control} at {fridge_end:g} {FRIDGE[fridge_control][0]}")
            if grpz is not None and completed:
                state += f", field at {sweep.end['field_z']:g} T"
            if completed:
                logging.info(f"Done: run id {run_id}, {points_saved} point{'s' if points_saved != 1 else ''} saved. "
                             f"{state}.")
            elif run_id is not None:
                logging.info(f"Stopped: run id {run_id} keeps the {points_saved} point{'s' if points_saved != 1 else ''} "
                             f"measured. {state}.")
            else:
                logging.info(f"Stopped before any data was taken. {state}.")
        if fridge is not None and fridge_also:
            try:
                fridge.read_also([])
            except Exception as e:
                logging.warning(f"The fridge's background reader couldn't go back to T_mc alone ({type(e).__name__}: {e})")
        # What is only known at the end (e.g. fridge readings missing, the time axis's start): after the cleanup
        end_metadata = _end_metadata(readings, time_axis, clock, DROPOUTS[dropouts_before:])
        if temperature is not None:
            end_metadata.update(temperature.end_metadata())
        end_metadata.update(field_read)
        if dataset is not None and end_metadata:
            try:
                add_metadata(dataset, end_metadata)
            except Exception as e:
                logging.warning(f"Could not add the end-of-run metadata ({type(e).__name__}: {e}): {end_metadata}")
        logging.debug("Metadata of this run:\n" + format_metadata({**full_metadata, **end_metadata}))
    return run_id          # the dataset's run id (only reached if the run completed)


# ======================================================================
#     The time axis
# ======================================================================

LATE_FRACTION = 0.1          # a point is "late" if read more than this fraction of `every` after its planned time


def _start_clock(clock: dict, timing: dict | None) -> float:
    """The start of a time axis (each line of an inner time axis has its own). Returns its monotonic time."""
    now, unix = time.monotonic(), time.time()
    if timing is not None:
        timing["origin_unix"] = unix
    if clock["started"] is None:
        clock["started"] = datetime.fromtimestamp(unix).strftime("%Y-%m-%d %H:%M:%S")
    return now


def _wait_until(target: float) -> None:
    """Wait until the monotonic clock reaches `target` (no wait if it already has)."""
    remaining = target - time.monotonic()
    if remaining > 0:
        time.sleep(remaining)


def _wait_for(origin: float, planned: float, every: float, clock: dict) -> float:
    """Wait for a point planned at `planned` s after `origin` (none if it is already late); returns the time it is
    really read at, from origin."""
    _wait_until(origin + planned)
    elapsed = time.monotonic() - origin
    if elapsed - planned > LATE_FRACTION * every:
        clock["late"] += 1
    return elapsed


def _trace_shape(parameter) -> tuple:
    """A trace's own shape, after the axes' (e.g. (samples,)); () for one value per point."""
    if isinstance(parameter, ParameterWithSetpoints):
        return tuple(int(n) for n in parameter.vals.shape)
    return ()


def _end_metadata(readings: list, time_axis: Axis | None, clock: dict, dropouts: list) -> dict:
    meta = {}
    for reading in readings:
        meta.update(reading.end_metadata())
    if dropouts:                     # e.g. "mfli back after 12.3 s (14:02:11)"
        meta["instrument_dropouts"] = "; ".join(dropouts)
    if time_axis is not None:
        meta.update(time_axis_started=clock["started"], time_points_late=clock["late"])
        if clock["late"]:
            logging.warning(f"Time axis: {clock['late']} point(s) were read more than {LATE_FRACTION:.0%} of "
                            f"{time_axis.every:g} s late (saved at the time they were really read).")
    for number, (began, done) in enumerate(clock["events"], start=1):
        meta[f"event_{number}_started_s"] = round(began, 6)
        meta[f"event_{number}_done_s"] = round(done, 6)
    return meta
