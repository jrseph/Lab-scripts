"""
Pulse shapes: the waveform a GATE should see from the AWG, in volts at the gate and seconds.

    square   = TwoLevel(low=0.0, high=5e-3, t_low=50e-6, t_high=50e-6)
    elzerman = ThreeLevel(empty=(0.0, 1e-3), load=(8e-3, 2e-3), read=(4e-3, 1e-3),
                          marker_on="read", marker_lead=10e-6)
    ramped   = Levels(steps=[("up", "ramp", 0.0, 5e-3, 20e-6), ("top", 5e-3, 200e-6),
                             ("down", "ramp", 5e-3, 0.0, 20e-6), ("rest", 0.0, 200e-6)])
    mine     = Samples(volts=my_array)          # one sample every 0.4 ns; or Samples.from_file(...), .from_broadbean(...)
    stored   = OnAWG(waveform="my_waveform")                # already on the AWG
    sine     = FGen(shape="sine", frequency=100e3, vpp=2e-3)

    pattern = elzerman.build()       # one period, sampled: .gate_wave, .marker1, .marker2, .segments, .warnings
    print(pattern.describe())        # each step as it will be played, the markers, any warnings

THE SHAPES
  Levels      named steps, each flat ("name", level, duration) or a ramp ("name", "ramp", start, stop,
              duration). The general form: TwoLevel and ThreeLevel are built on it (.as_levels()).
  TwoLevel    low, then high: e.g. pulsing on and off a Coulomb peak.
  ThreeLevel  empty, load, read, each (level, duration): Elzerman readout. Other names: use Levels.
  Samples     your own samples: an array, a .npy or .csv file, or a broadbean element.
  OnAWG       a waveform already in the AWG's waveform list (e.g. made with its equation editor),
              played as it is: its amplitude is whatever the AWG is set to, and it isn't compensated.
  FGen        the AWG's function generator mode: sine, square or triangle, from 25 kHz. Nothing to
              upload, so changes are instant; but the AWG makes the waveform itself, so it can't be
              compensated for the bias tee. Fine for sines; a square's flat parts tilt by about
              (half its period / tau) of its height: 2 % at 25 kHz with the QBoard's tau = 1.1 ms.
              vpp is peak-to-peak at the gate: on a Coulomb peak, a square of height vpp gives two
              peaks vpp apart in gate voltage, a sine two maxima about vpp apart.

WHAT THE NUMBERS MEAN
  - Volts AT THE GATE, ON TOP OF its DC voltage V_g (the auxout, through the bias tee's resistor).
    Through the tee the AVERAGE of a waveform never arrives, so by default (dc_shift=False) the pulse
    arrives centred on V_g. dc_shift=True moves the auxout by that average instead, so the gate sees
    the levels as written, on top of V_g (see pulses/for_awg.py). What the AWG must play for the gate
    to see this (attenuation, the open end, the tee's compensation) is worked out from the line, not
    here: a shape knows nothing about the line.
  - A pattern REPEATS continuously: the steps in order, then back to the first.
  - The sample rate is the AWG's, 2.5 GSa/s, which can't be changed: leave sample_rate out. (It is a
    setting only so a shape can be built at another rate, e.g. in tests; the AWG refuses any other.)
    Every step starts and ends on a sample, 0.4 ns apart, and one period is period x 2.5 GSa/s samples:
    1 ms is 2.5 million. Each step's duration is rounded to whole samples: describe() shows the durations
    as played, and a step shorter than 20 samples (8 ns) gets a warning.
  - A ramp goes from start to stop over its duration; the next step starts where it ends.

MARKERS: digital outputs played in step with the waveform, for triggering (e.g. the MFLI's trigger
input, for Elzerman readout). Time-averaged measurements don't need them.
  marker_on="read"     marker 1 is high during the step "read", low otherwise: it rises as the step
                       starts and falls as it ends.
  marker_lead=10e-6    ...and rises 10 us early (for a trigger delay). On the first step, the early
                       part wraps round to the end of the period.
  marker2_on, marker2_lead: the same for marker 2.

Each shape is a pydantic model: a misspelt or impossible setting is refused, with the reason, as soon
as the shape is made, and a future GUI can build a form from its fields.
"""

import os
from dataclasses import dataclass
from typing import TYPE_CHECKING, Annotated, Any, Literal, Optional, Sequence, Union

import numpy as np
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from core.utils import si

AWG_SAMPLE_RATE = 2.5e9          # Sa/s: the AWG's fixed sample rate (instruments/awg5204.py: SAMPLE_RATE)
MIN_SAMPLES_PER_STEP = 20        # fewer: a warning (rounding to whole samples then changes a step by > 2.5 %)
LARGE_PATTERN = 10_000_000       # samples in one period (4 ms); more: a warning (slow to upload and to compensate)
FGEN_MIN_FREQUENCY = 25e3        # Hz: the AWG5204's function generator starts at 25 kHz
FGEN_MAX_FREQUENCY = {"sine": 2.5e9, "square": 2.5e9, "triangle": 1.25e9}   # Hz, as found on the AWG5204
ROUNDING = 1e-9                  # relative: a value this close outside a limit is taken as the limit (float rounding)

_STRICT = ConfigDict(extra="forbid", allow_inf_nan=False)   # misspelt settings, NaN and inf are refused


# ---------------------------------------------------------------------------------------------------
# What a shape gives when it is built: one period, sampled
# ---------------------------------------------------------------------------------------------------

@dataclass
class Segment:
    """One step of a built pattern, as it will be played."""
    name: str
    first: int          # index of its first sample
    samples: int
    start: float        # V at the gate, at the start of the step
    stop: float         # V at the gate, at its end (= start for a flat step)
    duration: float     # s, as played: a whole number of samples
    asked: float        # s, the duration asked for


@dataclass
class Pattern:
    """One period of a shape, sampled: what the gate should see, on top of its DC voltage."""
    gate_wave: np.ndarray       # V at the gate, one period
    sample_rate: float          # Sa/s
    marker1: np.ndarray         # 0 or 1 at each sample
    marker2: np.ndarray
    segments: list[Segment]     # the steps, in order (none for Samples)
    warnings: list[str]
    source: str = ""            # for Samples: where they came from

    @property
    def samples(self) -> int:
        return int(self.gate_wave.size)

    @property
    def period(self) -> float:
        """s, one period."""
        return self.samples / self.sample_rate

    @property
    def times(self) -> np.ndarray:
        """s, the time of each sample from the start of the period (e.g. for plotting)."""
        return np.arange(self.samples) / self.sample_rate

    def describe(self, show_warnings: bool = True) -> str:
        """The pattern as it will be played: each step's level and duration, the markers, any warnings."""
        sr = self.sample_rate
        lines = [f"One period: {si(self.period, 's')} = {self.samples:,} samples at {si(sr, 'Sa/s')} "
                 f"(one sample every {si(1 / sr, 's')})"]
        if self.segments:
            rows = [("step", "level at the gate", "duration")]
            for s in self.segments:
                level = si(s.start, "V") if s.start == s.stop else f"{si(s.start, 'V')} -> {si(s.stop, 'V')}"
                duration = si(s.duration, "s", 6)
                if abs(s.duration - s.asked) > 1e-9 * s.asked:
                    duration += f" (asked {si(s.asked, 's', 6)})"
                rows.append((s.name, level, duration))
            name_width, level_width = (max(len(row[i]) for row in rows) for i in (0, 1))
            lines += [f"  {a:<{name_width}}  {b:<{level_width}}  {c}" for a, b, c in rows]
        else:
            lines.append(f"Your samples ({self.source}): from {si(float(self.gate_wave.min()), 'V')} to "
                         f"{si(float(self.gate_wave.max()), 'V')} at the gate")
        lines.append(f"Marker 1: {_marker_text(self.marker1, sr)}")
        lines.append(f"Marker 2: {_marker_text(self.marker2, sr)}")
        if show_warnings:
            lines += [f"WARNING  {w}" for w in self.warnings]
        return "\n".join(lines)


# ---------------------------------------------------------------------------------------------------
# Shapes made of steps: Levels, and TwoLevel and ThreeLevel built on it
# ---------------------------------------------------------------------------------------------------

class Step(BaseModel):
    """One step of a Levels pattern: flat (start == stop), or a ramp from start to stop."""
    model_config = _STRICT
    name: str = Field(min_length=1)
    start: float                    # V at the gate, at the start of the step
    stop: float                     # V at the gate, at its end (= start for a flat step)
    duration: float = Field(gt=0)   # s


def _step(item):
    """("name", level, duration) or ("name", "ramp", start, stop, duration) -> a Step's settings."""
    if not isinstance(item, (tuple, list)):
        return item                                  # a Step, or a dict of its settings: pydantic checks it
    if len(item) == 3:
        name, level, duration = item
        return {"name": name, "start": level, "stop": level, "duration": duration}
    if len(item) == 5 and item[1] == "ramp":
        name, _, start, stop, duration = item
        return {"name": name, "start": start, "stop": stop, "duration": duration}
    raise ValueError(f"{tuple(item)!r} is not a step: write (name, level, duration) for a flat step, "
                     f"or (name, \"ramp\", start, stop, duration) for a ramp")


class _Steps(BaseModel):
    """What Levels, TwoLevel and ThreeLevel share: the sample rate and the markers."""
    model_config = _STRICT
    sample_rate: float = Field(default=AWG_SAMPLE_RATE, gt=0)   # Sa/s: leave it out (the AWG's fixed rate)
    marker_on: Optional[str] = None             # the step during which marker 1 is high (None: always low)
    marker_lead: float = Field(default=0.0, ge=0)   # s: marker 1 rises this long BEFORE that step starts
    marker2_on: Optional[str] = None            # the same for marker 2
    marker2_lead: float = Field(default=0.0, ge=0)
    dc_shift: bool = False                      # True: move the gate's DC by the average (see the module docstring)

    def step_names(self) -> list[str]:
        raise NotImplementedError

    def as_levels(self) -> "Levels":
        raise NotImplementedError

    @model_validator(mode="after")
    def _markers_on_known_steps(self):
        names = self.step_names()
        for label in ("marker_on", "marker2_on"):
            on = getattr(self, label)
            if on is not None and on not in names:
                raise ValueError(f"{label}={on!r}: there is no step called {on!r}. The steps are: "
                                 f"{', '.join(names)}.")
        return self

    def _shared(self) -> dict:
        return dict(sample_rate=self.sample_rate, marker_on=self.marker_on, marker_lead=self.marker_lead,
                    marker2_on=self.marker2_on, marker2_lead=self.marker2_lead, dc_shift=self.dc_shift)

    def build(self) -> Pattern:
        """One period, sampled. Raises ValueError if a step is shorter than half a sample."""
        levels = self.as_levels()
        sr = levels.sample_rate
        counts = [int(round(step.duration * sr)) for step in levels.steps]
        empty = [f"'{step.name}' ({si(step.duration, 's')})" for step, n in zip(levels.steps, counts) if n == 0]
        if empty:
            raise ValueError(f"Shorter than half a sample at {si(sr, 'Sa/s')} (one sample every "
                             f"{si(1 / sr, 's')}): {', '.join(empty)}. Use a higher sample rate.")

        wave, segments, first = np.empty(sum(counts)), [], 0
        for step, n in zip(levels.steps, counts):
            wave[first:first + n] = step.start + (step.stop - step.start) * np.arange(n) / n
            segments.append(Segment(name=step.name, first=first, samples=n, start=step.start, stop=step.stop,
                                    duration=n / sr, asked=step.duration))
            first += n

        warnings = [f"Step '{s.name}' is only {s.samples} samples ({si(s.duration, 's')} at {si(sr, 'Sa/s')}): "
                    f"rounding to whole samples can change its duration by up to {50 / s.samples:.2g} %. "
                    f"A higher sample rate gives finer timing."
                    for s in segments if s.samples < MIN_SAMPLES_PER_STEP]
        warnings += _size_warnings(wave.size, sr)
        return Pattern(gate_wave=wave, sample_rate=sr, segments=segments, warnings=warnings,
                       marker1=_marker(segments, wave.size, sr, levels.marker_on, levels.marker_lead, "marker_on"),
                       marker2=_marker(segments, wave.size, sr, levels.marker2_on, levels.marker2_lead, "marker2_on"))


class Levels(_Steps):
    """
    Any number of named steps, repeated: each flat ("name", level, duration) or a ramp
    ("name", "ramp", start, stop, duration). Volts at the gate, seconds. Names must differ.
    """
    kind: Literal["levels"] = "levels"
    steps: list[Step] = Field(min_length=1)

    if TYPE_CHECKING:   # for the editor only: steps may be written as tuples (read by _read_steps below)
        def __init__(self, *, steps: Sequence[Union[Step, tuple, dict]], **settings: Any) -> None: ...

    @field_validator("steps", mode="before")
    @classmethod
    def _read_steps(cls, steps):
        return [_step(item) for item in steps] if isinstance(steps, (list, tuple)) else steps

    @field_validator("steps")
    @classmethod
    def _names_differ(cls, steps):
        names = [step.name for step in steps]
        repeated = sorted({name for name in names if names.count(name) > 1})
        if repeated:
            raise ValueError(f"each step needs its own name (markers refer to steps by name); "
                             f"repeated: {', '.join(repeated)}")
        return steps

    def step_names(self) -> list[str]:
        return [step.name for step in self.steps]

    def as_levels(self) -> "Levels":
        return self


class TwoLevel(_Steps):
    """Low, then high, repeated: e.g. pulsing on and off a Coulomb peak. Steps "low" and "high"."""
    kind: Literal["two_level"] = "two_level"
    low: float                      # V at the gate
    high: float                     # V at the gate
    t_low: float = Field(gt=0)      # s
    t_high: float = Field(gt=0)     # s

    def step_names(self) -> list[str]:
        return ["low", "high"]

    def as_levels(self) -> Levels:
        return Levels(steps=[("low", self.low, self.t_low), ("high", self.high, self.t_high)], **self._shared())


class ThreeLevel(_Steps):
    """Empty, load, read, repeated: Elzerman readout. Each is (level in V at the gate, duration in s)."""
    kind: Literal["three_level"] = "three_level"
    empty: tuple[float, float]
    load: tuple[float, float]
    read: tuple[float, float]

    @field_validator("empty", "load", "read")
    @classmethod
    def _positive_duration(cls, value, info):
        if value[1] <= 0:
            raise ValueError(f"{info.field_name}: the duration (the second number) must be more than 0 s, "
                             f"not {value[1]:g}")
        return value

    def step_names(self) -> list[str]:
        return ["empty", "load", "read"]

    def as_levels(self) -> Levels:
        return Levels(steps=[(name, *getattr(self, name)) for name in self.step_names()], **self._shared())


# ---------------------------------------------------------------------------------------------------
# Your own samples
# ---------------------------------------------------------------------------------------------------

class Samples(BaseModel):
    """
    Your own waveform: one period of samples, in volts at the gate (like every shape here), repeated.

        Samples(volts=array, marker1=None, marker2=None)    # one sample every 0.4 ns (2.5 GSa/s)
        Samples.from_file("pulse.npy")                     # .npy; or .csv/.txt, one number per line
        Samples.from_broadbean(element, channel=1)          # design the element in volts AT THE GATE, at 2.5 GSa/s
    """
    model_config = ConfigDict(extra="forbid", arbitrary_types_allowed=True)
    kind: Literal["samples"] = "samples"
    volts: np.ndarray                       # V at the gate, one period
    sample_rate: float = Field(default=AWG_SAMPLE_RATE, gt=0)   # Sa/s: leave it out (the AWG's fixed rate)
    marker1: Optional[np.ndarray] = None    # 0 or 1 for each sample (None: always low)
    marker2: Optional[np.ndarray] = None
    source: str = "an array"                # where the samples came from (shown by describe())
    dc_shift: bool = False                  # True: move the gate's DC by the average (see the module docstring)

    @field_validator("volts", mode="before")
    @classmethod
    def _volts(cls, volts):
        volts = np.asarray(volts, dtype=float)
        if volts.ndim != 1 or volts.size == 0:
            raise ValueError(f"volts must be one period as a list of numbers (one column in a file), "
                             f"not an array of shape {volts.shape}")
        if not np.all(np.isfinite(volts)):
            raise ValueError("volts contains NaN or infinite values")
        return volts

    @field_validator("marker1", "marker2", mode="before")
    @classmethod
    def _markers(cls, marker, info):
        if marker is None:
            return None
        marker = np.asarray(marker, dtype=float)
        if marker.ndim != 1 or not np.all(np.isin(marker, (0, 1))):
            raise ValueError(f"{info.field_name} must be a list of 0s and 1s, one per sample")
        return marker

    @model_validator(mode="after")
    def _one_marker_value_per_sample(self):
        for label in ("marker1", "marker2"):
            marker = getattr(self, label)
            if marker is not None and marker.size != self.volts.size:
                raise ValueError(f"{label} has {marker.size} values but volts has {self.volts.size}: "
                                 f"there must be one per sample")
        return self

    @classmethod
    def from_file(cls, path: str, sample_rate: float = AWG_SAMPLE_RATE, marker1=None, marker2=None) -> "Samples":
        """One period of volts at the gate from a .npy file, or a .csv/.txt file with one number per line
        (lines starting with # are skipped)."""
        extension = os.path.splitext(path)[1].lower()
        if extension == ".npy":
            volts = np.load(path)
        elif extension in (".csv", ".txt"):
            volts = np.loadtxt(path, delimiter=",", comments="#", ndmin=1)
        else:
            raise ValueError(f"{path}: use a .npy, .csv or .txt file")
        return cls(volts=volts, sample_rate=sample_rate, marker1=marker1, marker2=marker2, source=f"file {path}")

    @classmethod
    def from_broadbean(cls, element, channel: int = 1) -> "Samples":
        """One channel of a broadbean Element, designed in volts AT THE GATE. Its sample rate and its
        markers 1 and 2 come with it."""
        arrays = element.getArrays()
        if channel not in arrays:
            raise ValueError(f"The broadbean element has no channel {channel}; it has {sorted(arrays)}.")
        wave = arrays[channel]
        return cls(volts=wave["wfm"], sample_rate=element.SR, marker1=wave.get("m1"), marker2=wave.get("m2"),
                   source=f"a broadbean element, channel {channel}")

    def build(self) -> Pattern:
        """One period, as given."""
        n = self.volts.size
        return Pattern(gate_wave=self.volts.copy(), sample_rate=self.sample_rate, segments=[],
                       marker1=np.zeros(n) if self.marker1 is None else self.marker1.copy(),
                       marker2=np.zeros(n) if self.marker2 is None else self.marker2.copy(),
                       warnings=_size_warnings(n, self.sample_rate), source=self.source)


# ---------------------------------------------------------------------------------------------------
# Played by the AWG itself: nothing is sampled or uploaded here
# ---------------------------------------------------------------------------------------------------

class OnAWG(BaseModel):
    """A waveform already in the AWG's waveform list, played as it is (see the module docstring)."""
    model_config = _STRICT
    kind: Literal["on_awg"] = "on_awg"
    waveform: str = Field(min_length=1)     # its name in the AWG's waveform list

    def describe(self) -> str:
        return (f"The AWG's own waveform '{self.waveform}', played as it is: its amplitude is whatever the "
                f"AWG is set to, and it is not compensated for the line.")


class FGen(BaseModel):
    """The AWG's function generator mode (see the module docstring). Not compensated for the bias tee."""
    model_config = _STRICT
    kind: Literal["fgen"] = "fgen"
    shape: Literal["sine", "square", "triangle"]
    frequency: float = Field(gt=0)                      # Hz: from 25 kHz (checked below, with rounding allowed)
    vpp: float = Field(ge=0)                            # V peak-to-peak AT THE GATE (0: nothing, e.g. in a sweep)
    phase: float = Field(default=0.0, ge=-180, le=180)  # degrees

    @model_validator(mode="after")
    def _within_the_range(self):
        """25 kHz up to the shape's maximum. A value off a limit only by rounding (e.g. np.logspace starting at
        25 kHz gives 24999.999999999993) is taken as the limit itself."""
        low, top = FGEN_MIN_FREQUENCY, FGEN_MAX_FREQUENCY[self.shape]
        if low * (1 - ROUNDING) <= self.frequency < low:
            self.frequency = low
        elif top < self.frequency <= top * (1 + ROUNDING):
            self.frequency = top
        if not low <= self.frequency <= top:
            raise ValueError(f"The AWG's function generator makes a {self.shape} from {si(low, 'Hz')} to "
                             f"{si(top, 'Hz')}, not {self.frequency:.10g} Hz")
        return self

    def describe(self) -> str:
        return (f"Function generator: {self.shape}, {si(self.frequency, 'Hz')}, {si(self.vpp, 'V')} "
                f"peak-to-peak at the gate, phase {self.phase:g} deg. Not compensated for the bias tee.")


# Any of the shapes, told apart by `kind` (e.g. to make one from saved settings or a GUI form:
# pydantic.TypeAdapter(Pulse).validate_python({"kind": "two_level", ...}))
Pulse = Annotated[Union[Levels, TwoLevel, ThreeLevel, Samples, OnAWG, FGen], Field(discriminator="kind")]


# ---------------------------------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------------------------------

def _marker(segments: list[Segment], total: int, sample_rate: float, on: Optional[str], lead: float,
            label: str) -> np.ndarray:
    """0/1 for each sample: high during the step `on`, from `lead` seconds before it (wrapping round)."""
    marker = np.zeros(total)
    if on is None:
        return marker
    step = next(s for s in segments if s.name == on)       # the name was checked when the shape was made
    early = int(round(lead * sample_rate))
    if early + step.samples >= total:
        raise ValueError(f"{label}: step '{on}' with a lead of {si(lead, 's')} covers the whole period, so the "
                         f"marker would never go low and there would be no edge to trigger on. Use a shorter lead.")
    marker[np.arange(step.first - early, step.first + step.samples) % total] = 1
    return marker


def _marker_text(marker: np.ndarray, sample_rate: float) -> str:
    """When a marker rises and falls within the period, e.g. "rises at 290 us, falls at 400 us"."""
    if not marker.any():
        return "not used"
    if marker.all():
        return "high all the time (no edge to trigger on)"
    high = marker > 0
    rises = np.flatnonzero(high & ~np.roll(high, 1))
    falls = np.flatnonzero(~high & np.roll(high, 1))
    parts = []
    for rise in rises:
        later = falls[falls > rise]
        if later.size:
            fall = si(later[0] / sample_rate, "s")
        elif falls[0] == 0:
            fall = si(marker.size / sample_rate, "s")            # at the end of the period
        else:
            fall = f"{si(falls[0] / sample_rate, 's')} (in the next period)"
        parts.append(f"rises at {si(rise / sample_rate, 's')}, falls at {fall}")
    return "; ".join(parts)


def _size_warnings(samples: int, sample_rate: float) -> list[str]:
    if samples <= LARGE_PATTERN:
        return []
    return [f"One period is {samples:,} samples ({si(samples / sample_rate, 's')} at {si(sample_rate, 'Sa/s')}): "
            f"large waveforms are slower to upload (on this AWG: under 1 s for a million samples) and to "
            f"compensate. A shorter period makes it smaller."]
