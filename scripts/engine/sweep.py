"""
The sweep engine: run a measurement from a short DESCRIPTION instead of a script of its own.

    from engine.sweep import Sweep, Axis, run_sweep

    gate_trace = Sweep(
        name="gate_trace",
        axes=[Axis(control="V_g", values=lin(2.8, 2.9, 201))],   # what is swept
        hold={"V_sd": 5e-6},                                   # what is held fixed during the sweep
        end={"V_g": 2.8},                                      # where the gate is left afterwards
    )
    run_sweep(station, exp, gate_trace, voltage_steps=voltage_steps, device_limits=device_limits,
              extra_metadata=extra_metadata, config=config, wiring=active_wiring)

The description says WHAT to measure. The engine does everything else, the same way every time:
checks every value before anything moves, brings the outputs up in the safe order, sweeps, saves the
data and metadata, and returns the outputs to a safe state however the run ends (see core/safety.py).

CONTROLS (the things a description can sweep or hold), so far:
    "V_sd"   source-drain bias, in volts AT THE DEVICE (the divider from the wiring is applied)
    "V_g"    gate voltage, in volts at the gate's output
Which outputs these are comes from the wiring in main.py (see instrument_helpers/outputs.py).

ONE OR TWO AXES. With two, the first axis is the OUTER (slow) one and the second the INNER (fast) one:

    charge_stability = Sweep(
        name="charge_stability",
        axes=[Axis(control="V_g", values=lin(2.8, 2.9, 201)),             # outer: one step per line
              Axis(control="V_sd", values=lin(-1e-3, 1e-3, 21))],         # inner: swept at every gate value
        end={"V_g": 0.0},
        plot_x="V_sd",                                                 # the control plottr shows on the x axis
    )

    plot_x        which of the two controls is stored first, i.e. shown on the x axis by default in plottr.
                  Default: the inner axis.
    zigzag=True   (inner axis only) sweep every other line backwards, so the control never flies back to its
                  first value between lines. Faster, but any hysteresis shows up as stripes.
    hysteretic=True   sweep an axis there and back.

SO FAR these give the same instrument commands and data as measurements/gate_trace.py, IV_sweep.py and
charge_stability.py, which are kept until the engine has been checked on hardware. The plan for the
rest is in docs/design_sweep_engine.md.

Order of events in a run (the gate is always 'outside' the bias):
    1. checks: every bias value fits the output range; every gate value (and the end value) is within
       the gate limits; the gate isn't already outside them. Nothing has moved yet.
    2. gate to its first value -> bias output on at 0 V -> bias to its first value
    3. the sweep: set, wait the settling time (4x before the first point of each line), read, save
    4. always: bias to 0 -> bias output off -> gate to its end value
"""

import logging
import time

import numpy as np
from pydantic import BaseModel, field_validator, model_validator
from qcodes.dataset import Measurement
from tqdm import tqdm

from config.user_config import UserConfig
from config.wiring import Wiring
from core.metadata import (add_metadata, print_metadata, sweep_metadata, ramp_metadata,
                           config_metadata, optional_station_metadata)
from core.safety import run_cleanup, ctrl_c_guard
from measurements.instrument_helpers.mfli import MFLIReadout
from measurements.instrument_helpers.outputs import MFLIOutputs

# The controls a description can use, with the words used for each in progress bars and messages
CONTROLS = {"V_sd": "bias voltage", "V_g": "gate voltage"}


# ======================================================================
#     The description
# ======================================================================

class Axis(BaseModel):
    """One swept control and the values it takes, in order."""
    control: str
    values: list[float]
    hysteretic: bool = False   # True: sweep there and back (the values, then the same values reversed)
    zigzag: bool = False       # True (inner axis of two only): every other line is swept backwards

    @field_validator("values", mode="before")
    @classmethod
    def _accept_arrays(cls, values):
        return [float(v) for v in np.asarray(values, dtype=float).ravel()]

    def points(self) -> np.ndarray:
        """Every value the control is set to, in order (including the way back, if hysteretic)."""
        values = np.asarray(self.values, dtype=float)
        return np.concatenate((values, values[::-1])) if self.hysteretic else values


class Sweep(BaseModel):
    """A measurement: what is swept, what is held fixed, and where things are left afterwards."""
    name: str                     # stored as measurement_type, and starts the dataset's name
    axes: list[Axis]              # the swept controls: one, or two as [outer, inner]
    hold: dict[str, float] = {}   # control -> value held during the sweep
    end: dict[str, float] = {}    # control -> value it is left at afterwards (the bias always ends at 0, off)
    plot_x: str | None = None     # two axes: the control stored first (plottr's x axis). Default: the inner axis

    @model_validator(mode="after")
    def _check(self) -> "Sweep":
        if len(self.axes) not in (1, 2):
            raise ValueError("A sweep has one axis, or two as [outer, inner].")
        swept = [axis.control for axis in self.axes]
        if self.plot_x is not None and self.plot_x not in swept:
            raise ValueError(f"plot_x must be one of the swept controls ({', '.join(swept)}), not '{self.plot_x}'.")
        for axis in self.axes[:-1] if len(self.axes) == 2 else self.axes:
            if axis.zigzag:
                raise ValueError(f"zigzag only applies to the inner axis of a two-axis sweep, not to {axis.control}.")
        if self.axes[-1].zigzag and self.axes[-1].hysteretic:
            raise ValueError(f"{self.axes[-1].control}: choose zigzag or hysteretic, not both (a there-and-back line "
                             f"already ends where it started).")
        for control in [*swept, *self.hold, *self.end]:
            if control not in CONTROLS:
                raise ValueError(f"Unknown control '{control}'. The controls are: {', '.join(CONTROLS)}.")
        for axis in self.axes:
            if not axis.values:
                raise ValueError(f"The axis for {axis.control} has no values.")
        for control in CONTROLS:
            uses = swept.count(control) + (control in self.hold)
            if uses == 0:
                raise ValueError(f"{control} is neither swept nor held. If it should stay fixed, add it to hold, "
                                 f"e.g. hold={{'{control}': 0.0}}.")
            if uses > 1:
                raise ValueError(f"{control} appears more than once: a control is either swept (one axis) or held.")
        if "V_sd" in self.end:
            raise ValueError("The bias always ends at 0 V with its output off, so it can't be given in end.")
        if "V_g" not in self.end:
            raise ValueError("Say where the gate should be left afterwards: end={'V_g': ...}.")
        return self

    def values_of(self, control: str) -> np.ndarray:
        """Every value this control takes during the sweep (one value, if it is held)."""
        for axis in self.axes:
            if axis.control == control:
                return axis.points()
        return np.array([self.hold[control]], dtype=float)

    def stored_order(self) -> list[str]:
        """The swept controls in the order they are stored: plot_x (default: the inner axis) first."""
        first = self.plot_x or self.axes[-1].control
        return [first] + [axis.control for axis in self.axes if axis.control != first]

    def dataset_name(self) -> str:
        """e.g. "gate_trace | V_sd = 5e-06 V", or with two axes
        "charge_stability | V_g = 2.8 to 2.9 V, V_sd = -0.001 to 0.001 V"."""
        parts = []
        if len(self.axes) == 2:
            parts += [f"{axis.control} = {axis.values[0]:g} to {axis.values[-1]:g} V" for axis in self.axes]
        parts += [f"{control} = {value:g} V" for control, value in self.hold.items()]
        return f"{self.name} | {', '.join(parts)}"


# ======================================================================
#     The engine
# ======================================================================

@ctrl_c_guard()   # 1st Ctrl+C stops the measurement; further presses are ignored until cleanup is done
def run_sweep(station, exp, sweep: Sweep, *,
              voltage_steps: dict,
              extra_metadata: dict,
              config: UserConfig,
              device_limits: dict | None = None,
              wiring: Wiring):
    """
    Run one Sweep (see the module docstring).

    voltage_steps, device_limits, extra_metadata, config, wiring: as in main.py, the same for every measurement.
    """
    assert config.mfli is not None, "MFLI configuration is required in the UserConfig for this measurement."

    inner = sweep.axes[-1]                                        # the fast axis (the only one, if there is one)
    outer = sweep.axes[0] if len(sweep.axes) == 2 else None       # the slow axis, if there are two
    end_gate_value = sweep.end["V_g"]

    meas = Measurement(exp=exp, station=station, name=sweep.dataset_name())
    mfli = station.mfli

    # --- Bias (device volts, range-checked) and gate (within the device limits), from the wiring ---
    outputs = MFLIOutputs(mfli, wiring, config.mfli, voltage_steps, device_limits)
    controls = {"V_sd": outputs.V_sd, "V_g": outputs.V_g}

    # --- Checks, BEFORE anything moves ---
    bias_values = sweep.values_of("V_sd")
    outputs.V_sd.validate(float(np.min(bias_values)))
    outputs.V_sd.validate(float(np.max(bias_values)))
    outputs.check_gate_before_start([*sweep.values_of("V_g"), end_gate_value])

    # --- Demodulated signal: X, Y, R, phase and I or dI/dV, all from one sample ---
    readout = MFLIReadout(mfli, config.mfli, wiring.amp_sensitivity)
    settling_time = readout.settling_time

    # Swept controls, in the order they are stored (the first is plottr's x axis)
    stored = tuple(controls[control] for control in sweep.stored_order())
    for parameter in stored:
        meas.register_parameter(parameter)
    readout.register(meas, setpoints=stored)

    if outer is None:
        how_swept = {"hysteretic": inner.hysteretic}
    else:
        how_swept = {f"{outer.control}_hysteretic": outer.hysteretic, f"{inner.control}_hysteretic": inner.hysteretic,
                     f"{inner.control}_zigzag": inner.zigzag}
    full_metadata = {
        "measurement_type": sweep.name,
        **{control: float(value) for control, value in sweep.hold.items()},
        **{key: value for axis in sweep.axes
           for key, value in sweep_metadata(axis.control, axis.points()).items()},   # e.g. V_g_min, V_g_max, V_g_points
        **how_swept,
        "V_g_end": float(end_gate_value),
        "V_g_limit_low": outputs.V_g.limits[0],
        "V_g_limit_high": outputs.V_g.limits[1],
        **ramp_metadata(voltage_steps),
        **readout.metadata(),
        **outputs.metadata(),                    # wiring, dividers, output amplitude
        **optional_station_metadata(station),    # e.g. field_at_start, only if that instrument is connected
        **config_metadata(config, "mfli"),
        **extra_metadata,
    }

    # Everything that moves an instrument is inside the try, so the cleanup in `finally` always runs.
    # Ctrl+C is NOT caught here: the cleanup runs, then main.py stops the whole run.
    try:
        outputs.prepare()   # e.g. clears a leftover aux DC first, for wirings where that's needed

        # The gate is always 'outside' the bias: gate first, then bias on (at 0 V DC) and up
        outputs.V_g(sweep.values_of("V_g")[0])
        outputs.bias_on()
        outputs.V_sd(sweep.values_of("V_sd")[0])

        with meas.run() as datasaver:
            logging.debug(f"Adding metadata to the dataset: {full_metadata}")
            add_metadata(datasaver.dataset, full_metadata)

            # Logged before the loop, so it doesn't break up the progress bar
            logging.info(f"Settling {settling_time:.3f} s per point ({4*settling_time:.3f} s before the first point"
                         f"{'' if outer is None else ' of each line'}).")

            # One line = one pass of the inner axis. With one axis there is a single line; with two, one
            # line per value of the outer axis. The progress bar follows the outermost axis.
            set_inner = controls[inner.control]
            set_outer = None if outer is None else controls[outer.control]
            if outer is None:
                lines = [(None, tqdm(inner.points(), desc=f"Sweeping {CONTROLS[inner.control]}"))]
            else:
                lines = ((value, inner.points()) for value in tqdm(outer.points(), desc=f"Sweeping {CONTROLS[outer.control]}"))

            for line_number, (outer_value, line) in enumerate(lines):
                if set_outer is not None:
                    set_outer(outer_value)
                    if inner.zigzag and line_number % 2 == 1:
                        line = line[::-1]            # every other line backwards: no fly-back between lines
                for i, value in enumerate(line):
                    set_inner(value)
                    # An extra conservative wait before the first point of a line, the standard settling time after that
                    time.sleep(settling_time * 4 if i == 0 else settling_time)
                    # One demod sample -> I or dI/dV, X, Y, R, phase
                    setpoints = [(set_inner, value)]
                    if set_outer is not None:
                        setpoints.append((set_outer, outer_value))
                    datasaver.add_result(*setpoints, *readout.read())

    finally:
        # Bias to 0 -> bias output off -> gate to its end value (only once the bias is at 0)
        run_cleanup(outputs.safe_exit_steps(end_gate_value))
        print_metadata(full_metadata)
