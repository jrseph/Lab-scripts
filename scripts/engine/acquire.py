"""
What a measurement ACQUIRES (reads and saves) at each point:   Sweep(..., acquire=[...])
Leaving `acquire` out means [Demod()]: the lock-in's demodulator, exactly as before.

    Demod()               demodulator 0 of the MFLI: I (DC) or dI/dV (lock-in), with demod_X, demod_Y, demod_R and
                          demod_phase, all from ONE sample. It uses the measurement's lock-in settings (lockin=...),
                          and waits for the filter to settle after anything changes (time constant x settle; 4x
                          before the first point of a line).
    Temperature("T_mc")   the Proteox's mixing chamber temperature, in K, as last read in the background (core/fridge.py,
                          instruments/proteox.py; DECS gives a new reading about every 5 s, sometimes ~10 s): a point
                          never waits for the fridge. With a time axis, also T_mc_time: when that reading was taken,
                          in s on the time axis's clock (so time - T_mc_time is the reading's age, usually under 10 s).

    acquire=[Demod(), Temperature("T_mc")]      both, at every point
    acquire_always = [Temperature("T_mc")]      (main.py) added to what every measurement acquires

Two rules keep this safe:
  - An acquisition only READS: it never moves an output, so the safe order of the gate, pulse and bias
    (docs/safety.md) is untouched by anything here.
  - What a failed reading does is the acquisition's own rule:
      Demod: an error stops the measurement (its cleanup runs, as always);
      Temperature: no reading in the last 30 s (or no fridge connected) saves NaN for that point (plottr leaves a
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
A new acquisition (e.g. an aux input, a VNA trace) is one more class like these; the engine doesn't change.
"""

import logging
import math
from typing import Annotated, ClassVar, Literal, Optional, Union

from pydantic import BaseModel, ConfigDict, Field, field_validator
from qcodes.parameters import Parameter

from instruments.proteox import READINGS
from measurements.instrument_helpers.mfli import MFLIReadout

TEMPERATURES = ("T_mc",)      # the temperatures the background reader reads (core/fridge.py)


# ======================================================================
#     The lock-in's demodulator
# ======================================================================

class Demod(BaseModel):
    """Demodulator 0 of the MFLI, as every measurement has always read it (see the module docstring)."""
    model_config = ConfigDict(extra="forbid", frozen=True)
    kind: Literal["demod"] = "demod"
    instruments: ClassVar[tuple] = ("mfli",)

    def describe(self) -> str:
        return "Demod()"

    def start(self, *, station, config, wiring, fridge=None, timing=None) -> "DemodReading":
        return DemodReading(MFLIReadout(station.mfli, config.mfli, wiring.amp_sensitivity))


class DemodReading:
    """Demod() during one measurement: instrument_helpers/mfli.py's MFLIReadout, unchanged."""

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


# ======================================================================
#     A fridge temperature
# ======================================================================

class Temperature(BaseModel):
    """A fridge temperature, from the background reader (see the module docstring). Temperature("T_mc"): the
    mixing chamber (the only one so far)."""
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


# What `acquire` may contain (each is told apart by its `kind`)
Acquisition = Annotated[Union[Demod, Temperature], Field(discriminator="kind")]
