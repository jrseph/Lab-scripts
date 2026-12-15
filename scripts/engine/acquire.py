"""
What a measurement ACQUIRES (reads and saves) at each point:   Sweep(..., acquire=[...])
Leaving `acquire` out means [Demod()]: the lock-in's demodulator, exactly as before.

    Demod()               demodulator 0 of the MFLI: I (DC) or dI/dV (lock-in), with demod_X, demod_Y, demod_R and
                          demod_phase, all from ONE sample. It uses the measurement's lock-in settings (lockin=...),
                          and waits for the filter to settle after anything changes (time constant x settle; 4x
                          before the first point of a line).
    Demod(1, harmonic=2)  demodulator 1 (or 2, 3) at 2 (or any whole number) times the lock-in frequency, raw:
                          demod1_X, demod1_Y, demod1_R, demod1_phase (RMS, in V on sigin or A on currin, as read: no
                          dI/dV). It is set up like demodulator 0 (the same input, oscillator 0, the same filter, which
                          a lock-in time constant or order axis changes for every demodulator), and only in a lock-in
                          measurement (at 0 Hz there are no harmonics). Each demodulator is read in turn at each point
                          (a few ms apart, all settled). Its harmonic and phase shift go in the metadata
                          (demod1_harmonic, demod1_phaseshift, and demodulator 0's: demod0_phaseshift).
    Temperature("T_mc")   the Proteox's mixing chamber temperature, in K, as last read in the background (core/fridge.py,
                          instruments/proteox.py; DECS gives a new reading about every 5 s, sometimes ~10 s): a point
                          never waits for the fridge. With a time axis, also T_mc_time: when that reading was taken,
                          in s on the time axis's clock (so time - T_mc_time is the reading's age, usually under 10 s).
    Temperature("T_still")  the other stages the same way: "T_still", "T_cp" (cold plate), "T_pt2", "T_pt1" (the PT2
                          and PT1 plates). The background reader reads them only during a measurement that acquires
                          them, in turn with T_mc: DECS takes about 5 s per reading, so with n readings each one (T_mc
                          too) is new about every n x 5 s. The measurement waits for the first reading of each before
                          it starts (about 5 s each).

    acquire=[Demod(), Temperature("T_mc")]      both, at every point
    acquire=[Demod(), Temperature("T_mc"), Temperature("T_still")]
    acquire=[Demod(), Demod(1, harmonic=2), Demod(2, harmonic=3), Demod(3, harmonic=4)]
                                                dI/dV, and the 2nd, 3rd and 4th harmonics
    acquire_always = [Temperature("T_mc")]      (main.py) added to what every measurement acquires

Two rules keep this safe:
  - An acquisition only READS: it never moves an output, so the safe order of the gate, pulse and bias
    (docs/safety.md) is untouched by anything here. (Demod(n, harmonic=k) sets up its own demodulator, never the
    sigout's per-demodulator enables or amplitudes, so it adds no excitation.)
  - What a failed reading does is the acquisition's own rule:
      Demod: an error stops the measurement (its cleanup runs, as always);
      Temperature: no reading in the last 30 s (+10 s per other reading; or no fridge connected) saves NaN for that point (plottr leaves a
      gap); the number of such points goes in the metadata (T_mc_missing), and the measurement goes on.

For the engine (engine/sweep.py), each acquisition has:
    instruments                 what must be connected ("mfli", "proteox")
    describe()                  e.g. "Temperature(T_mc)", for the pre-flight check and the metadata
    start(...)                  as its measurement starts: a reading object for that measurement, with
        settle_s                    how long to wait after a control changes, before reading (asked again at
                                    each point: it may change during a measurement)
        parameters                  the columns it saves
        read()                      its values at this point, as (parameter, value) pairs
        metadata(), end_metadata()  once at the start, and once at the end
    trace(config)               for an acquisition that saves a trace (an array) at every point: its Trace (samples,
                                fields, rate), for the pre-flight check's size and limit; None otherwise
    seconds_per_point(config)   its own time at each point (e.g. a stream's duration), for the pre-flight estimate
A trace is saved as a QCoDeS ParameterWithSetpoints in `parameters` (its own time axis as its setpoint, the SAME
array at every point, so the data grids), one array per point; read() gives it and its time axis as two pairs.
A new acquisition (e.g. an aux input, a VNA trace) is one more class like these; the engine doesn't change.
"""

import logging
import math
from dataclasses import dataclass
from typing import Annotated, ClassVar, Literal, Optional, Union

import numpy as np
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from qcodes.parameters import Parameter, ParameterWithSetpoints
from qcodes.validators import Arrays

from config.settings import FILTER, at_values
from instruments.proteox import READINGS
from instruments.mfli import MFLIReadout
from instruments.mfli_stream import MFLIStream, aux_rate

TEMPERATURES = ("T_mc", "T_still", "T_cp", "T_pt2", "T_pt1")     # the fridge's stages (instruments/proteox.py)
DEMODULATORS = 4              # the MFLI's (with the MD option): 0 is the lock-in's own; 1 to 3 for harmonics
MAX_HARMONIC = 1023           # the largest the MFLI's demodulators take


# ======================================================================
#     The lock-in's demodulator
# ======================================================================

@dataclass(frozen=True)
class Trace:
    """What an acquisition saves at every point, if it saves a trace: for the pre-flight check."""
    samples: int          # in each trace
    fields: int           # traces saved per point, besides the time axis (e.g. X and Y: 2). QCoDeS saves each in
                          # an SQLite row of its own, with its own copy of the time axis
    rate: float           # samples per second (for the longest duration allowed)


class Demod(BaseModel):
    """A demodulator of the MFLI (see the module docstring). Demod(): demodulator 0, as every measurement has always
    read it. Demod(n, harmonic=k), n = 1 to 3: demodulator n at k times the lock-in frequency, raw."""
    model_config = ConfigDict(extra="forbid", frozen=True)
    kind: Literal["demod"] = "demod"
    number: int = 0
    harmonic: Optional[int] = None
    instruments: ClassVar[tuple] = ("mfli",)

    def __init__(self, number: Optional[int] = None, /, **settings):
        if number is not None:
            settings["number"] = number
        super().__init__(**settings)

    @model_validator(mode="after")
    def _which(self) -> "Demod":
        if not 0 <= self.number < DEMODULATORS:
            raise ValueError(f"Demod({self.number}): the MFLI's demodulators are 0 to {DEMODULATORS - 1}.")
        if self.number == 0 and self.harmonic is not None:
            raise ValueError(f"Demod(0, harmonic={self.harmonic}): demodulator 0 is the lock-in's own (I or dI/dV), "
                             f"at lockin.harmonic. For a harmonic, use demodulator 1, 2 or 3, e.g. "
                             f"Demod(1, harmonic={self.harmonic}).")
        if self.number > 0 and self.harmonic is None:
            raise ValueError(f"Demod({self.number}) needs its harmonic, e.g. Demod({self.number}, harmonic=2) (at "
                             f"harmonic=1 it reads what demodulator 0 reads).")
        if self.harmonic is not None and not 1 <= self.harmonic <= MAX_HARMONIC:
            raise ValueError(f"Demod({self.number}, harmonic={self.harmonic}): the harmonic is a whole number from 1 "
                             f"to {MAX_HARMONIC}.")
        return self

    def trace(self, config=None) -> Optional[Trace]:
        return None                       # (one value per column at each point)

    def seconds_per_point(self, config=None) -> float:
        return 0.0

    def describe(self) -> str:
        return "Demod()" if self.number == 0 else f"Demod({self.number}, harmonic={self.harmonic})"

    def start(self, *, station, config, wiring, fridge=None, timing=None) -> "DemodReading | HarmonicReading":
        if self.number == 0:
            return DemodReading(MFLIReadout(station.mfli, config.mfli, wiring.amp_sensitivity))
        return HarmonicReading(station.mfli, config.mfli, self.number, self.harmonic)


class DemodReading:
    """Demod() during one measurement: instruments/mfli.py's MFLIReadout, unchanged."""

    def __init__(self, readout: MFLIReadout):
        self.readout = readout
        self.parameters = readout.parameters

    @property
    def settle_s(self) -> float:
        """The wait with the filter in force now: a lock-in time constant or settle axis changes it between points."""
        return self.readout.settling_time

    def read(self) -> list:
        return self.readout.read()

    def metadata(self) -> dict:
        return self.readout.metadata()

    def end_metadata(self) -> dict:
        return {}


def ordinal(n: int) -> str:
    """2 -> "2nd", 3 -> "3rd", 11 -> "11th"."""
    return f"{n}{'th' if 10 <= n % 100 <= 20 else {1: 'st', 2: 'nd', 3: 'rd'}.get(n % 10, 'th')}"


def set_up_harmonic(mfli, mfli_config, number: int, harmonic: int, here: str):
    """Demodulator `number` at `harmonic` x the lock-in frequency, set up like demodulator 0 (core/setup_mfli.py): the
    same input, oscillator 0 (set, not assumed: with 4 oscillators another could be selected), the same filter and
    rate, then enabled. Nothing else is sent: no output, and not the sigout's enable or amplitude for this demodulator
    (on the MFLI those would add an excitation). For Demod(n, harmonic=k) and Stream("demods", ...); `here` says
    which, in the errors. Returns the demodulator."""
    if mfli_config.oscillator.frequency == 0:
        raise ValueError(f"{here} reads a harmonic of the lock-in frequency, but this measurement is DC (0 Hz): there "
                         f"are none. Take it out of acquire=, or give the lock-in a frequency.")
    if number >= len(mfli.demods):
        raise ValueError(f"{here}: this MFLI has {len(mfli.demods)} demodulator{'s' if len(mfli.demods) != 1 else ''} "
                         f"(the MD option gives 4).")
    demod, d = mfli.demods[number], mfli_config.demod
    demod.adcselect(f"{d.input_type}0")       # sigin0 or currin0, as demodulator 0
    demod.oscselect(0)                        # the lock-in's oscillator
    demod.harmonic(harmonic)
    demod.order(d.filter_order)
    demod.timeconstant(d.filter_time_constant)
    demod.sinc(d.sinc)
    demod.rate(d.rate)
    demod.trigger("continuous")
    demod.enable(True)
    session = getattr(mfli, "session", None)
    if session is not None:
        session.sync()                        # (all of it applied before the first point)
    return demod


class HarmonicReading:
    """Demod(n, harmonic=k) during one measurement. Demodulator n is set up as it starts, like demodulator 0
    (set_up_harmonic, above)."""

    def __init__(self, mfli, mfli_config, number: int, harmonic: int, here: Optional[str] = None):
        self.number, self.harmonic = number, harmonic
        self._demod = set_up_harmonic(mfli, mfli_config, number, harmonic,
                                      here or f"Demod({number}, harmonic={harmonic})")
        self._reference = mfli.demods[0]
        self._cfg = mfli_config
        d = mfli_config.demod
        unit, name, nth = ("V" if d.input_type == "sigin" else "A"), f"demod{number}", ordinal(harmonic)
        self.X = Parameter(f"{name}_X", label=f"Demod {number} X (RMS, {nth} harmonic)", unit=unit)
        self.Y = Parameter(f"{name}_Y", label=f"Demod {number} Y (RMS, {nth} harmonic)", unit=unit)
        self.R = Parameter(f"{name}_R", label=f"Demod {number} R (RMS, {nth} harmonic)", unit=unit)
        self.phase = Parameter(f"{name}_phase", label=f"Demod {number} phase atan2(Y, X), {nth} harmonic", unit="deg")
        self.parameters = [self.X, self.Y, self.R, self.phase]

    @property
    def settle_s(self) -> float:
        """The same wait as demodulator 0's, with the filter in force now."""
        return MFLIReadout.settling_for(self._cfg)

    def set_filter(self, setting: str, value: float) -> None:
        """A lock-in time constant, order or settle axis: as MFLIReadout.set_filter, for this demodulator."""
        if setting not in FILTER:
            raise ValueError(f"lockin.{setting} isn't a setting of the demodulator's filter ({', '.join(FILTER)}).")
        self._cfg = at_values(self._cfg, {setting: value}, f"lockin.{setting}")
        if setting == "time_constant":
            self._demod.timeconstant(self._cfg.demod.filter_time_constant)
        elif setting == "order":
            self._demod.order(self._cfg.demod.filter_order)

    def read(self) -> list:
        sample = self._demod.sample()
        x, y = float(sample["x"][0]), float(sample["y"][0])
        return [(self.X, x), (self.Y, y), (self.R, float(np.hypot(x, y))),
                (self.phase, float(np.degrees(np.arctan2(y, x))))]

    def metadata(self) -> dict:
        """The harmonic, and the phase shifts (read, not set) the analysis needs to compare the harmonics' X and Y."""
        name = f"demod{self.number}"
        return {f"{name}_harmonic": int(self.harmonic), f"{name}_phaseshift": float(self._demod.phaseshift()),
                "demod0_phaseshift": float(self._reference.phaseshift())}

    def end_metadata(self) -> dict:
        return {}


# ======================================================================
#     A fridge temperature
# ======================================================================

class Temperature(BaseModel):
    """A fridge temperature, from the background reader (see the module docstring). Temperature("T_mc"): the
    mixing chamber; "T_still", "T_cp", "T_pt2", "T_pt1": the other stages."""
    model_config = ConfigDict(extra="forbid", frozen=True)
    kind: Literal["temperature"] = "temperature"
    reading: str = "T_mc"
    instruments: ClassVar[tuple] = ("proteox",)

    def __init__(self, reading: Optional[str] = None, /, **settings):
        if reading is not None:
            settings["reading"] = reading
        super().__init__(**settings)

    @field_validator("reading")
    @classmethod
    def _known(cls, reading: str) -> str:
        if reading not in TEMPERATURES:
            raise ValueError(f"Temperature({reading!r}): the fridge readings are: {', '.join(TEMPERATURES)}.")
        return reading

    def trace(self, config=None) -> Optional[Trace]:
        return None                       # (one value per column at each point)

    def seconds_per_point(self, config=None) -> float:
        return 0.0

    def describe(self) -> str:
        return f"Temperature({self.reading})"

    def start(self, *, station=None, config=None, wiring=None, fridge=None, timing=None) -> "TemperatureReading":
        return TemperatureReading(self.reading, fridge, timing)


class TemperatureReading:
    """Temperature(...) during one measurement. fridge: core/fridge.py's Fridge (None: not connected, every point
    NaN). timing: {"origin_unix": ...}, kept up to date by the engine, if the measurement has a time axis."""
    settle_s = 0.0

    def __init__(self, name: str, fridge, timing: Optional[dict]):
        reading = READINGS[name]
        self.name, self.fridge, self.timing = name, fridge, timing
        self.value = Parameter(name, label=reading.label, unit=reading.unit)
        self.when = (Parameter(f"{name}_time", label=f"When {name} was read (time axis clock)", unit="s")
                     if timing is not None else None)
        self.parameters = [self.value] + ([self.when] if self.when is not None else [])
        self.points = self.missing = 0

    def read(self) -> list:
        self.points += 1
        found = self.fridge.fresh(self.name) if self.fridge is not None else None
        if found is None:
            self.missing += 1
        pairs = [(self.value, math.nan if found is None else float(found[0]))]
        if self.when is not None:
            origin = self.timing.get("origin_unix") if self.timing else None
            pairs.append((self.when, math.nan if found is None or origin is None else float(found[1] - origin)))
        return pairs

    def metadata(self) -> dict:
        return {}

    def end_metadata(self) -> dict:
        if self.missing:
            logging.warning(f"{self.name}: {self.missing} of {self.points} points had no fridge reading (saved as NaN).")
        return {f"{self.name}_missing": self.missing}


class Stream(BaseModel):
    """A trace streamed from the MFLI at every point (see the module docstring): Stream("demod0", duration=10),
    Stream("demods", harmonics={1: 2, 2: 3}, duration=10) or Stream("auxin", inputs=[0], averaging=6, duration=10)."""
    model_config = ConfigDict(extra="forbid", frozen=True)
    kind: Literal["stream"] = "stream"
    source: Literal["demod0", "demods", "auxin"]
    duration: float                       # s of each trace
    rate: Optional[float] = None          # demod0, demods: Sa/s (left out: the lock-in settings' rate)
    harmonics: Optional[tuple[tuple[int, int], ...]] = None   # demods: {demodulator: harmonic}, 1 to 3; required
    averaging: Optional[int] = None       # auxin: 0 to 16 (937.5 kSa/s / 2^averaging, at most 234 kSa/s); required
    inputs: Optional[tuple[int, ...]] = None    # auxin: which to save, 0 (Aux In 1) and/or 1 (Aux In 2); required
    instruments: ClassVar[tuple] = ("mfli",)

    def __init__(self, source: Optional[str] = None, /, **settings):
        if source is not None:
            settings["source"] = source
        if isinstance(settings.get("inputs"), list):
            settings["inputs"] = tuple(settings["inputs"])
        harmonics = settings.get("harmonics")
        if isinstance(harmonics, dict):
            settings["harmonics"] = tuple(sorted(harmonics.items()))     # (kept as pairs: a Stream is frozen)
        elif harmonics is not None and not (isinstance(harmonics, (list, tuple))
                                            and all(isinstance(p, (list, tuple)) and len(p) == 2 for p in harmonics)):
            raise ValueError(f"Stream(\"demods\", harmonics={harmonics!r}): harmonics is {{demodulator: harmonic}}, "
                             f"e.g. harmonics={{1: 2, 2: 3, 3: 5}}: demodulators 1, 2 and 3 at the 2nd, 3rd and 5th "
                             f"harmonics (demodulator 0, the lock-in's own, is always streamed, at lockin.harmonic).")
        super().__init__(**settings)

    @model_validator(mode="after")
    def _valid(self) -> "Stream":
        here = self.describe()
        if not self.duration > 0:
            raise ValueError(f"{here}: the duration (s of each trace) must be more than 0.")
        if self.source != "demods" and self.harmonics is not None:
            raise ValueError(f"{here}: harmonics is for Stream(\"demods\", harmonics={{1: 2, ...}}, ...): demodulator "
                             f"0 and the harmonics on demodulators 1 to 3, streamed together.")
        if self.source in ("demod0", "demods"):
            if self.averaging is not None or self.inputs is not None:
                raise ValueError(f"{here}: averaging and inputs are for Stream(\"auxin\", ...); a demodulator streams "
                                 f"at its rate (rate=, Sa/s; left out: the lock-in settings' rate).")
            if self.rate is not None and not self.rate > 0:
                raise ValueError(f"{here}: the rate must be more than 0 Sa/s.")
            if self.source == "demods":
                self._check_harmonics(here)
            return self
        if self.rate is not None:
            raise ValueError(f"{here}: the aux inputs' rate is set by averaging (937.5 kSa/s / 2^averaging, at most "
                             f"234,375 Sa/s), not rate=.")
        if self.averaging is None or not 0 <= self.averaging <= 16:
            choices = ", ".join(f"{n}: {aux_rate(n):,.0f}" for n in (0, 2, 4, 6, 8, 10, 16))
            raise ValueError(f"{here}: averaging is required, 0 to 16: the rate is 937.5 kSa/s / 2^averaging, at most "
                             f"234,375 Sa/s, e.g. "
                             f"(averaging: Sa/s) {choices}.")
        if not self.inputs or len(set(self.inputs)) != len(self.inputs) or not set(self.inputs) <= {0, 1}:
            raise ValueError(f"{here}: inputs is required: which aux inputs to save, [0] (Aux In 1), [1] (Aux In 2) "
                             f"or [0, 1].")
        return self

    def _check_harmonics(self, here: str) -> None:
        if not self.harmonics:
            raise ValueError(f"{here}: harmonics is required: {{demodulator: harmonic}}, e.g. harmonics={{1: 2, 2: 3, "
                             f"3: 5}} (demodulator 0, the lock-in's own, is always streamed, at lockin.harmonic). For "
                             f"demodulator 0 alone: Stream(\"demod0\", ...).")
        numbers = [n for n, _ in self.harmonics]
        if len(set(numbers)) != len(numbers):
            raise ValueError(f"{here}: a demodulator is given twice: a demodulator reads one harmonic at a time.")
        for number, harmonic in self.harmonics:
            if not 1 <= number < DEMODULATORS:
                raise ValueError(f"{here}: demodulator {number}: the harmonics go on demodulators 1 to "
                                 f"{DEMODULATORS - 1} (0 is the lock-in's own, streamed at lockin.harmonic).")
            if not 1 <= harmonic <= MAX_HARMONIC:
                raise ValueError(f"{here}: demodulator {number} at harmonic {harmonic}: the harmonic is a whole number "
                                 f"from 1 to {MAX_HARMONIC}.")

    def demodulators(self) -> dict:
        """{demodulator: harmonic} streamed (demodulator 0: None, at lockin.harmonic); {} for the aux inputs."""
        if self.source == "auxin":
            return {}
        return {0: None, **dict(self.harmonics or ())}

    def describe(self) -> str:
        parts = [f'"{self.source}"']
        if self.harmonics is not None:
            parts.append("harmonics={" + ", ".join(f"{n}: {k}" for n, k in self.harmonics) + "}")
        if self.inputs is not None:
            parts.append(f"inputs={list(self.inputs)}")
        for name in ("averaging", "rate"):
            if getattr(self, name) is not None:
                parts.append(f"{name}={getattr(self, name):g}")
        parts.append(f"duration={self.duration:g}")
        return f"Stream({', '.join(parts)})"

    def stream_rate(self, config=None) -> Optional[float]:
        """Sa/s, as the pre-flight check works it out (the MFLI may round a demodulator's rate a little)."""
        if self.source == "auxin":
            return aux_rate(self.averaging)
        if self.rate is not None:
            return float(self.rate)
        mfli = getattr(config, "mfli", None)
        return float(mfli.demod.rate) if mfli is not None else None

    def fields(self) -> list[str]:
        """The names of the arrays saved (besides the time axis)."""
        if self.source == "auxin":
            return [f"auxin{i}" for i in self.inputs]
        return [f"demod{n}_{name}" for n in self.demodulators() for name in ("X", "Y")]

    def trace(self, config=None) -> Optional[Trace]:
        rate = self.stream_rate(config)
        if rate is None:
            return None
        return Trace(samples=max(1, int(round(self.duration * rate))), fields=len(self.fields()), rate=rate)

    def seconds_per_point(self, config=None) -> float:
        return float(self.duration)

    def start(self, *, station, config, wiring=None, fridge=None, timing=None) -> "StreamReading":
        harmonics = [HarmonicReading(station.mfli, config.mfli, n, k, here=self.describe())      # (set up first)
                     for n, k in (self.harmonics or ())]
        demods = list(self.demodulators()) if self.source == "demods" else None
        return StreamReading(self, MFLIStream(station.mfli, self.source, self.duration, rate=self.rate,
                                              averaging=self.averaging, inputs=self.inputs, demods=demods),
                             config, harmonics)


class StreamReading:
    """Stream(...) during one measurement: instruments/mfli_stream.py's MFLIStream, one trace at every point.
    harmonics: for Stream("demods", ...), a HarmonicReading for each of demodulators 1 to 3 (set up as Demod(n,
    harmonic=k) is; their filter follows a lock-in time constant or order axis, as Demod(n)'s does)."""
    settle_s = 0.0                        # (the trace itself shows any settling)

    def __init__(self, acquisition: Stream, stream: MFLIStream, config, harmonics=()):
        self.acquisition, self.stream, self.harmonics = acquisition, stream, list(harmonics)
        prefix = acquisition.source
        unit = "V"
        if acquisition.source != "auxin" and getattr(config, "mfli", None) is not None:
            unit = "V" if config.mfli.demod.input_type == "sigin" else "A"
        n = stream.samples
        self.t = Parameter(f"{prefix}_t", label=f"Time in each trace ({prefix})", unit="s",
                           get_cmd=lambda: stream.times, vals=Arrays(shape=(n,)))
        self.traces = {name: ParameterWithSetpoints(name, label=self._label(name), unit=unit, setpoints=(self.t,),
                                                    vals=Arrays(shape=(n,)))
                       for name in stream.fields}
        self.start_time = Parameter(f"{prefix}_start", label=f"When each trace started ({prefix}, unix time)", unit="s")
        self.parameters = [*self.traces.values(), self.start_time]
        self.lost = self.points_with_loss = self.flagged = 0
        self.lost_each = {}

    def _label(self, name: str) -> str:
        """auxin0 -> "Aux In 1 (streamed)"; demod2_X -> "Demod 2 X (RMS, 3rd harmonic, streamed)" (demodulator 0:
        "Demod 0 X (RMS, streamed)", at lockin.harmonic)."""
        if name.startswith("auxin"):
            return f"Aux In {int(name[len('auxin'):]) + 1} (streamed)"
        number, part = name[len("demod"):].split("_")
        harmonic = self.acquisition.demodulators().get(int(number))
        return f"Demod {number} {part} (RMS{f', {ordinal(harmonic)} harmonic' if harmonic else ''}, streamed)"

    def set_filter(self, setting: str, value: float) -> None:
        """A lock-in time constant, order or settle axis: for the harmonics' demodulators (demodulator 0's: Demod())."""
        for harmonic in self.harmonics:
            harmonic.set_filter(setting, value)

    def read(self) -> list:
        taken = self.stream.take()
        if taken.lost:
            self.lost += taken.lost
            self.points_with_loss += 1
        self.flagged += int(taken.flagged)
        for node, lost in taken.lost_each.items():
            self.lost_each[node] = self.lost_each.get(node, 0) + lost
        return [*((self.traces[name], values) for name, values in taken.traces.items()), (self.t, self.stream.times),
                (self.start_time, taken.start_unix)]

    def metadata(self) -> dict:
        prefix = self.acquisition.source
        meta = {f"{prefix}_stream": self.acquisition.describe(), f"{prefix}_rate": self.stream.rate,
                f"{prefix}_samples": self.stream.samples,
                f"{prefix}_saved": ", ".join(self.stream.fields)}
        if self.acquisition.source != "auxin":
            meta[f"{prefix}_saved"] += " (as read, RMS; R, phase and I or dI/dV can be computed from them)"
        for harmonic in self.harmonics:   # each one's harmonic and phase shift (and demodulator 0's), as Demod(n)'s
            meta.update(harmonic.metadata())
        return meta

    def end_metadata(self) -> dict:
        prefix = self.acquisition.source
        if self.lost:
            logging.warning(f"{self.acquisition.describe()}: {self.lost:,} samples lost in {self.points_with_loss} "
                            f"trace{'s' if self.points_with_loss != 1 else ''} (saved as NaN).")
        meta = {f"{prefix}_lost": self.lost, f"{prefix}_traces_with_loss": self.points_with_loss,
                f"{prefix}_loss_reported": self.flagged}
        if len(self.lost_each) > 1:       # (several demodulators: each one's too)
            meta.update({f"{prefix}_lost_{node}": lost for node, lost in self.lost_each.items()})
        return meta


# What `acquire` may contain (each is told apart by its `kind`)
Acquisition = Annotated[Union[Demod, Temperature, Stream], Field(discriminator="kind")]
