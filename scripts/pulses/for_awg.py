"""
From a pulse shape to what the AWG plays, with every check, before anything is connected.

    lines = read_awg_lines(awg_lines)                    # awg_lines from my_setup/device.py, checked
    plan = for_awg(pulses["elzerman"], lines[1], channel=1, name="elzerman")
    plan.problems          # why it can't be played: all of them at once (empty: it can)
    plan.warnings          # worth knowing before a run, but it can be played
    print(plan.describe())
    plan.gate_problems(gate_values, device_limits["V_g"])   # the gate, DC plus pulse, within its limits?

Nothing here talks to the AWG: uploading and switching outputs come with pulses in measurements.

WHAT for_awg DOES, FOR EACH KIND OF SHAPE
  Levels, TwoLevel, ThreeLevel, Samples  ->  AWG mode, a waveform to upload:
    1. one period at the gate, with its markers (shapes.py);
    2. what the AWG must play for the gate to see it: the line's attenuation and open end, and the
       bias tee's compensation (lines.py). The cable's edge rounding is predicted, not undone;
    3. the period is repeated within one waveform until it has the AWG's minimum of 2400 samples;
    4. the channel amplitude: just enough for the waveform (so its full range is used), at least 25 mVpp.
  FGen   ->  function generator mode, nothing uploaded: the AWG amplitude that gives `vpp` at the
             gate, from the line's gain at that frequency. Not compensated for the tee.
  OnAWG  ->  played as it is: nothing to work out.

THE DC SHIFT (a setting of the shape: dc_shift, off by default)
  Through a bias tee the average of a waveform never arrives. E.g. TwoLevel(low=0, high=5e-3) with
  equal times has an average of 2.5 mV:
    dc_shift=False   the gate sees V_g - 2.5 mV and V_g + 2.5 mV: centred on V_g, the auxout untouched;
    dc_shift=True    the auxout is set to V_g + 2.5 mV (plan.dc_shift), so the gate sees V_g and
                     V_g + 5 mV: the levels as written.
  Without a tee the average arrives anyway, so there is nothing to shift.

THE CHECKS
  Problems (it can't be played):
    - a step shorter than half a sample, or a marker that would never go low (shapes.py);
    - a sample rate other than the AWG's fixed 2.5 GSa/s;
    - more than the AWG's 0.75 Vpp needed (the compensated waveform, or the FGen amplitude);
    - from gate_problems(): the gate, DC plus pulse, outside its limits. That includes the switching
      margin: when the AWG output is switched on or off, the gate steps by what the AWG plays at that
      moment and the tee takes a few tau to settle, so for a few ms it can go beyond the steady pattern.
  Warnings (it can be played, but look first):
    - steps under 20 samples; a very large waveform (shapes.py);
    - the tee's compensation was capped (very long periods), with the error it leaves;
    - a pulse small compared with the AWG's resolution: steps of more than 1 % of the pulse;
    - an FGen square slow enough for the tee to tilt its flat parts by more than 1 %;
    - dc_shift=True on a line without a bias tee (it has no effect);
    - OnAWG: its amplitude isn't known here, so the gate limits can't be checked.
"""

import math
from dataclasses import dataclass, field
from typing import Literal, Optional, Union

import numpy as np
from pydantic import ValidationError

from core.utils import si
from instruments.awg5204 import CHANNELS, MAX_VPP, MIN_SAMPLES, MIN_VPP, RESOLUTION, SAMPLE_RATE
from pulses.lines import Compensated, Line
from pulses.shapes import FGen, Levels, OnAWG, Pattern, Samples, ThreeLevel, TwoLevel

Shape = Union[Levels, TwoLevel, ThreeLevel, Samples, OnAWG, FGen]
FINE_ENOUGH = 0.01      # 1 %: the flatness and the resolution the warnings look for
SETTLE_TAUS = 10        # after the AWG output is switched on, wait this many tee time constants before the bias goes on
UPLOAD_S = 0.1          # s, and s per sample: a rough upload time (on this AWG over Ethernet: 0.1-0.6 s for up to
UPLOAD_S_PER_SAMPLE = 0.5e-6    # a million samples)

_MODES = {"awg": "AWG mode: uploaded as a waveform", "fgen": "function generator mode: nothing uploaded",
          "on_awg": "the AWG's own waveform, played as it is"}


# ---------------------------------------------------------------------------------------------------
# awg_lines in my_setup/device.py
# ---------------------------------------------------------------------------------------------------

class AwgLine(Line):
    """One entry of awg_lines in my_setup/device.py: the line from an AWG channel to a gate (see pulses/lines.py)."""
    gate: Literal["V_g"]         # the gate the AWG adds onto (its DC comes from that gate's auxout)


def read_awg_lines(awg_lines: dict) -> dict[int, AwgLine]:
    """awg_lines from my_setup/device.py, checked: {channel: AwgLine}. Raises ValueError listing every mistake."""
    lines, problems = {}, []
    for channel, entry in awg_lines.items():
        if channel not in range(1, CHANNELS + 1):
            problems.append(f"awg_lines: there is no channel {channel!r}: the AWG has channels 1 to {CHANNELS}")
        elif not isinstance(entry, dict):
            problems.append(f"awg_lines, channel {channel}: write it as a dict, e.g. "
                            f"{{\"gate\": \"V_g\", \"tee_tau\": 1.1e-3, \"cable\": {{\"attenuation_dB\": 13}}}}")
        else:
            try:
                lines[channel] = AwgLine(**entry)
            except ValidationError as e:
                problems += [f"awg_lines, channel {channel}: {_readable(error)}" for error in e.errors()]
    if problems:
        raise ValueError("\n".join(problems))
    return lines


def _readable(error) -> str:
    """One pydantic error as "where: what", e.g. "cable.attenuaton_dB: Extra inputs are not permitted"."""
    where = ".".join(str(part) for part in error.get("loc", ()))
    message = str(error.get("msg", "")).removeprefix("Value error, ")
    return f"{where}: {message}" if where else message


# ---------------------------------------------------------------------------------------------------
# The plan
# ---------------------------------------------------------------------------------------------------

@dataclass
class AwgPlan:
    """What for_awg() worked out (see the module docstring). At the AWG: V into 50 ohm. At the gate: V
    relative to V_g, the gate's DC value."""
    shape: Shape
    line: Line
    channel: int
    name: str = ""
    mode: Literal["awg", "fgen", "on_awg"] = "awg"
    problems: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    dc_shift: float = 0.0                       # V: added to the gate's auxout (0 unless the shape asks for it)
    gate_low: Optional[float] = None            # V relative to V_g: the lowest the gate goes with the pulse on,
    gate_high: Optional[float] = None           #   and the highest (None: not known, for OnAWG)
    switching_margin: float = 0.0               # V: how much further it can go for a few tau after the AWG output is
                                                #   switched on or off, while the tee settles (see gate_problems)
    amplitude_vpp: Optional[float] = None       # the channel amplitude to set, Vpp into 50 ohm (AWG and FGen modes)
    # AWG mode only:
    sample_rate: Optional[float] = None
    pattern: Optional[Pattern] = None           # one period, as asked for at the gate
    compensated: Optional[Compensated] = None   # one period: what the AWG plays, and what the gate sees
    awg_wave: Optional[np.ndarray] = None       # V into 50 ohm: the whole waveform to upload
    marker1: Optional[np.ndarray] = None
    marker2: Optional[np.ndarray] = None
    repeats: int = 1                            # periods in the uploaded waveform

    @property
    def ok(self) -> bool:
        return not self.problems

    @property
    def gate_wave(self) -> Optional[np.ndarray]:
        """One period: what the gate sees, V relative to V_g, including the cable's edges (AWG mode)."""
        if self.compensated is None:
            return None
        return self.compensated.predicted - (self.compensated.dc_shift - self.dc_shift)

    @property
    def seconds_to_start(self) -> float:
        """s, roughly: uploading the waveform, then letting the tee settle after the output is switched on."""
        upload = UPLOAD_S + UPLOAD_S_PER_SAMPLE * self.awg_wave.size if self.awg_wave is not None else 0.0
        return upload + SETTLE_TAUS * (self.line.tee_tau or 0.0)

    def gate_problems(self, gate_values, limits: tuple[float, float]) -> list[str]:
        """
        With the pulse on, does the gate stay within `limits` (V) at every V_g in `gate_values`? Counts the
        pulse's extremes (including the cable's overshoot) and the switching margin: the output is switched
        off wherever the gate is when a run stops, so that can happen at any V_g. Returns the problems.
        """
        if self.gate_low is None or self.gate_high is None:
            return []                     # OnAWG: not known (a warning says so)
        return gate_limit_problems(f"Pulse '{self.name}'" if self.name else "The pulse", gate_values, self.gate_low,
                                   self.gate_high, self.switching_margin, limits,
                                   "each time the AWG output is switched")

    def summary(self) -> str:
        """One line, e.g. for the confirmation screen."""
        title = f"'{self.name}'" if self.name else "Pulse"
        where = f"AWG channel {self.channel} -> {getattr(self.line, 'gate', 'the gate')}"
        if isinstance(self.shape, OnAWG):
            return f"{title}, {where}: the AWG's own waveform '{self.shape.waveform}', as it is"
        gate = ("" if self.gate_low is None or self.gate_high is None
                else f"{_offset(self.gate_low)} to {_offset(self.gate_high)}")
        if isinstance(self.shape, FGen):
            amplitude = "" if self.amplitude_vpp is None else f"; AWG {si(self.amplitude_vpp, 'Vpp')} (function generator)"
            return f"{title}, {where}: {self.shape.shape} {si(self.shape.frequency, 'Hz')}, {gate}{amplitude}"
        details = [gate] if gate else []
        if self.pattern is not None:
            details.append(f"period {si(self.pattern.period, 's')}")
        details.append(f"dc_shift {'on' if getattr(self.shape, 'dc_shift', False) else 'off'}")
        awg = ("" if self.compensated is None or self.sample_rate is None
               else f"; AWG {si(self.compensated.awg_vpp, 'Vpp')} at {si(self.sample_rate, 'Sa/s')}")
        return f"{title}, {where}: {', '.join(details)}{awg}"

    def describe(self) -> str:
        """Everything worked out, in a few lines: for the pre-flight check and the preview."""
        title = f"Pulse '{self.name}'" if self.name else "Pulse"
        out = [f"{title} on AWG channel {self.channel} ({_MODES[self.mode]})"]
        if self.pattern is not None:
            out += ["  " + line for line in self.pattern.describe(show_warnings=False).splitlines()]
        elif isinstance(self.shape, (FGen, OnAWG)):
            out.append("  " + self.shape.describe())
        out.append(f"  Line: {self.line.describe()}")
        if isinstance(self.shape, FGen) and self.amplitude_vpp is not None:
            out.append(f"  Gain at {si(self.shape.frequency, 'Hz')}: {self.line.gain_at(self.shape.frequency):.4g} V/V, "
                       f"so the AWG plays {si(self.amplitude_vpp, 'Vpp')} (into 50 ohm)")
        if self.compensated is not None:
            tee = ", compensated for the bias tee" if self.line.blocks_dc else ""
            out.append(f"  The AWG plays {si(self.compensated.awg_vpp, 'Vpp')} (into 50 ohm){tee}")
        if self.awg_wave is not None and self.amplitude_vpp is not None:
            periods = f"{self.repeats} period{'s' if self.repeats > 1 else ''}"
            out.append(f"  Channel amplitude {self.amplitude_vpp:.4g} Vpp (at most {MAX_VPP:g}); uploaded: {periods}, "
                       f"{self.awg_wave.size:,} samples")
        if self.gate_low is not None and self.gate_high is not None:
            out.append(f"  At the gate: {_offset(self.gate_low)} to {_offset(self.gate_high)}{self._dc_text()}")
        out += [f"PROBLEM  {p}" for p in self.problems]
        out += [f"WARNING  {w}" for w in self.warnings]
        return "\n".join(out)

    def _dc_text(self) -> str:
        if self.mode != "awg" or self.compensated is None:
            return ""
        if not self.line.blocks_dc:
            return ", as written (no bias tee, so nothing to shift)"
        if getattr(self.shape, "dc_shift", False):
            return f", as written: the auxout is set to {_offset(self.dc_shift)} (dc_shift on)"
        return (f", centred on V_g (dc_shift off: the pulse's average, {si(self.compensated.dc_shift, 'V')}, "
                f"doesn't arrive through the tee)")


def _offset(volts: float) -> str:
    """A voltage relative to the gate's DC, e.g. "V_g + 5 mV"."""
    if abs(volts) < 1e-9:
        return "V_g"
    return f"V_g {'+' if volts > 0 else '-'} {si(abs(volts), 'V')}"


def gate_limit_problems(title: str, gate_values, low: float, high: float, margin: float,
                        limits: tuple[float, float], when: str) -> list[str]:
    """
    Does the gate stay within `limits` at every V_g in `gate_values`, with a pulse that takes it from V_g + low
    to V_g + high, plus `margin` for a few ms `when` (e.g. "each time the AWG output is switched")?
    """
    values = np.asarray(gate_values, dtype=float).ravel()
    lowest, highest = float(values.min()) + low - margin, float(values.max()) + high + margin
    if limits[0] <= lowest and highest <= limits[1]:
        return []
    extra = f", and up to {si(margin, 'V')} more for a few ms {when}" if margin >= 1e-6 else ""
    return [f"{title}: with it on, the gate goes from {lowest:.6g} V to {highest:.6g} V (V_g from {values.min():g} to "
            f"{values.max():g} V, the pulse from {_offset(low)} to {_offset(high)}{extra}), outside its limits of "
            f"{limits[0]:g} to {limits[1]:g} V."]


def resolution_warning(size: float, amplitude_vpp: float, gain: float) -> Optional[str]:
    """A warning if one step of the AWG's output, at this channel amplitude, is more than 1 % of a pulse of `size`
    (V peak-to-peak at the gate); None if it is fine."""
    step = amplitude_vpp / 2 ** RESOLUTION * gain       # one AWG level, in V at the gate
    if size <= 0 or step <= FINE_ENOUGH * size:
        return None
    return (f"The pulse is {si(size, 'V')} at the gate, but at a channel amplitude of {amplitude_vpp:.3g} Vpp one step "
            f"of the AWG's {RESOLUTION}-bit output is {si(step, 'V')} there: steps of {100 * step / size:.2g} % of the "
            f"pulse. A bigger pulse, or more attenuation in the line (so the AWG plays a bigger waveform), gives finer "
            f"steps.")


# ---------------------------------------------------------------------------------------------------
# Working it out
# ---------------------------------------------------------------------------------------------------

def find_pulse(name: str, pulses: Optional[dict], awg_lines: Optional[dict],
               gate: str = "V_g") -> tuple[Optional[tuple], list[str]]:
    """
    The pulse `name` from my_setup/pulses.py, and the AWG line awg_lines connects to `gate`. Returns
    ((shape, line, channel), []) or (None, problems).
    """
    if not pulses or name not in pulses:
        return None, [f"There is no pulse called '{name}' in my_setup/pulses.py "
                      f"(it has: {', '.join(pulses or {}) or 'none'})."]
    if not isinstance(pulses[name], (Levels, TwoLevel, ThreeLevel, Samples, OnAWG, FGen)):
        return None, [f"pulses['{name}'] in my_setup/pulses.py: not a pulse shape ({type(pulses[name]).__name__})."]
    try:
        lines = read_awg_lines(awg_lines or {})
    except ValueError as e:
        return None, [str(e)]
    channels = [channel for channel, line in lines.items() if line.gate == gate]
    if len(channels) != 1:
        return None, [f"awg_lines in my_setup/device.py has no AWG channel connected to {gate}." if not channels else
                      f"awg_lines connects channels {', '.join(map(str, channels))} to {gate}: only one can play a "
                      f"pulse on it, for now."]
    return (pulses[name], lines[channels[0]], channels[0]), []


def plan_pulse(name: str, pulses: Optional[dict], awg_lines: Optional[dict],
               gate: str = "V_g") -> tuple[Optional[AwgPlan], list[str]]:
    """
    The pulse `name` from my_setup/pulses.py, worked out for the AWG channel that awg_lines connects to
    `gate`. Used by the pre-flight check and the engine alike. Returns (plan, problems): problems include
    the plan's own (e.g. more than the AWG's 0.75 Vpp); plan is None if it can't be worked out at all.
    """
    found, problems = find_pulse(name, pulses, awg_lines, gate)
    if found is None:
        return None, problems
    shape, line, channel = found
    plan = for_awg(shape, line, channel=channel, name=name)
    return plan, [f"Pulse '{name}': {problem}" for problem in plan.problems]


def for_awg(shape: Shape, line: Line, *, channel: int, name: str = "") -> AwgPlan:
    """What the AWG must do on `channel` for the gate at the end of `line` to see `shape`, and the checks."""
    plan = AwgPlan(shape=shape, line=line, channel=channel, name=name)
    if isinstance(shape, FGen):
        _function_generator(plan, shape)
    elif isinstance(shape, OnAWG):
        plan.mode = "on_awg"
        plan.warnings.append(f"'{shape.waveform}' is the AWG's own waveform: its amplitude, and so what the gate "
                             f"sees, isn't known here, so the gate limits can't be checked. Check it on a scope.")
    elif isinstance(shape, (Levels, TwoLevel, ThreeLevel, Samples)):
        _waveform(plan, shape)
    else:
        raise TypeError(f"Not a pulse shape: {shape!r}")
    return plan


def _waveform(plan: AwgPlan, shape: Union[Levels, TwoLevel, ThreeLevel, Samples]) -> None:
    line, sr = plan.line, shape.sample_rate
    if abs(sr - SAMPLE_RATE) > 1e-6 * SAMPLE_RATE:
        plan.problems.append(f"Sample rate {si(sr, 'Sa/s')}: this AWG only plays at {si(SAMPLE_RATE, 'Sa/s')} (its "
                             f"clock can't be changed). Leave sample_rate out.")
        return
    try:
        pattern = shape.build()
    except ValueError as e:
        plan.problems.append(str(e))
        return
    plan.pattern, plan.sample_rate = pattern, sr
    plan.warnings += pattern.warnings

    compensated = line.compensate(pattern.gate_wave, sr)
    plan.compensated = compensated
    plan.dc_shift = compensated.dc_shift if shape.dc_shift else 0.0
    if shape.dc_shift and not line.blocks_dc:
        plan.warnings.append(f"dc_shift=True does nothing here: awg_lines gives channel {plan.channel} no bias tee "
                             f"(tee_tau None), so the code expects the pulse's average to arrive anyway. If there IS a "
                             f"tee, set its tee_tau.")
    gate = plan.gate_wave
    assert gate is not None
    plan.gate_low, plan.gate_high = float(gate.min()), float(gate.max())
    if line.blocks_dc:
        # Switching the output on (or off) at some point in the pattern steps the gate by what the AWG plays
        # there, and the tee then takes a few tau to settle back to the steady pattern: the gate can briefly
        # be off the steady pattern by up to the largest difference between the two
        steady = compensated.predicted - compensated.dc_shift        # what the tee passes, around the auxout
        plan.switching_margin = float(np.max(np.abs(line.gain * compensated.awg_wave - steady)))
    if compensated.capped:
        plan.warnings.append(
            f"The bias tee's compensation was capped at {line.max_boost:g} x at its {compensated.capped} lowest "
            f"frequencies: the period ({si(pattern.period, 's')}) is very long compared with tau "
            f"({si(line.tee_tau or 0, 's')}). The gate sees up to {si(compensated.max_error, 'V')} different from "
            f"the pulse asked for. A shorter period avoids it.")
    try:
        compensated.check_fits(MAX_VPP)
    except ValueError as e:
        plan.problems.append(str(e))
        return

    plan.amplitude_vpp = max(compensated.awg_vpp, MIN_VPP)
    plan.repeats = max(1, math.ceil(MIN_SAMPLES / pattern.samples))
    plan.awg_wave = np.tile(compensated.awg_wave, plan.repeats)
    plan.marker1, plan.marker2 = np.tile(pattern.marker1, plan.repeats), np.tile(pattern.marker2, plan.repeats)

    warning = resolution_warning(float(np.ptp(pattern.gate_wave)), plan.amplitude_vpp, line.gain)
    if warning:
        plan.warnings.append(warning)


def _function_generator(plan: AwgPlan, shape: FGen) -> None:
    plan.mode = "fgen"
    line, f = plan.line, shape.frequency
    gain = line.gain_at(f)
    plan.amplitude_vpp = shape.vpp / gain
    plan.gate_low, plan.gate_high = -shape.vpp / 2, shape.vpp / 2
    if plan.amplitude_vpp > MAX_VPP:
        plan.problems.append(
            f"{si(shape.vpp, 'Vpp')} at the gate needs {si(plan.amplitude_vpp, 'Vpp')} from the AWG (the line's gain at "
            f"{si(f, 'Hz')} is {gain:.4g}), more than its {MAX_VPP:g} Vpp. A smaller vpp, or less attenuation.")
    if shape.shape == "square" and line.tee_tau is not None:
        tilt = 1 / (2 * f * line.tee_tau)           # half a period / tau
        if tilt > FINE_ENOUGH:
            plan.warnings.append(
                f"A {si(f, 'Hz')} square through the bias tee (tau = {si(line.tee_tau, 's')}): its flat parts tilt by "
                f"about {100 * tilt:.2g} % of its height (half a period / tau), and the function generator can't "
                f"compensate. Above {si(1 / (2 * FINE_ENOUGH * line.tee_tau), 'Hz')} it is under 1 %; for slower "
                f"squares use TwoLevel, which is compensated.")
