"""
The fridge (Proteox) for a run of main.py: connected once at the start, then read in the background for the
whole queue (asked again as soon as each reading comes: DECS gives a new one about every 5 s, sometimes ~10 s).

    fridge = connect_fridge(station)     # a Fridge, or None if it can't be connected (logged; never an error)
    fridge.fresh("T_mc")                 # (K, unix time) of the latest reading, or None if none in the last 30 s
    fridge.read_also(["T_still"])        # also read these in the background (in turn with T_mc), until read_also([])
    fridge.metadata()                    # added to every run's metadata: fridge_T_mc_start, decs_version
    fridge.status()                      # one line for the confirmation screen
    fridge.set_problem()                 # why setting would be refused (None: it can be set)
    fridge.set("T_mc", 0.1)              # the setpoint (or "P_mc", W); read back. Only the temperature control
    fridge.heater_off()                  #   (instruments/temperature.py) calls these
    fridge.close()                       # at the end (stops decs_visa if this code started it)

The connection is the "proteox" entry of my_setup/station_config.yaml (instruments/proteox.py). While it is
connected, decs_visa holds control of DECS, so the DECS GUI can't take control until the run ends.
"""

import logging
import time
from typing import Optional

from instruments.proteox import READINGS, BackgroundReader

STALE_S = 30.0                  # a reading older than this is no reading...
STALE_PER_READING_S = 10.0      # ...plus this for each reading read besides T_mc (each takes about 5 s, up to ~11 s)


class Fridge:
    def __init__(self, proteox, reader: BackgroundReader):
        self.proteox, self.reader = proteox, reader

    def fresh(self, name: str) -> Optional[tuple[float, float]]:
        return self.reader.fresh(name)

    def read_also(self, names, wait_s: float = 60.0) -> None:
        """The background reader reads these too (in turn with T_mc), e.g. during a measurement that acquires them;
        read_also([]) goes back to T_mc alone. Waits (up to wait_s) for the first reading of each new one."""
        names = [name for name in dict.fromkeys(names) if name != "T_mc"]
        unknown = [name for name in names if name not in READINGS]
        if unknown:
            raise ValueError(f"Unknown fridge reading(s) {', '.join(unknown)}: the readings are {', '.join(READINGS)}.")
        new = [name for name in names if name not in self.reader.names]
        self.reader.stale_after = STALE_S + STALE_PER_READING_S * len(names)
        self.reader.names = ["T_mc", *names]
        if not new:
            return
        logging.info(f"Fridge: reading {', '.join(new)} too, during this measurement (about 5 s each, in turn with "
                     f"T_mc); waiting for the first reading{'s' if len(new) > 1 else ''}...")
        deadline = time.monotonic() + wait_s
        while any(self.fresh(name) is None for name in new) and time.monotonic() < deadline:
            time.sleep(0.2)
        missing = [name for name in new if self.fresh(name) is None]
        if missing:
            logging.warning(f"Fridge: no {', '.join(missing)} reading after {wait_s:g} s: going on (NaN until one comes).")

    def metadata(self) -> dict:
        """The fridge at the start of a run (attempted, never required: a missing reading is left out)."""
        found = self.fresh("T_mc")
        if found is None:
            logging.info("No recent fridge reading: fridge_T_mc_start is left out of this run's metadata.")
        return {"fridge_T_mc_start": None if found is None else float(found[0]),
                "decs_version": self.proteox.decs_version}

    def status(self) -> str:
        found = self.fresh("T_mc")
        reading = f"T_mc {found[0] * 1e3:.4g} mK" if found is not None else "no reading yet"
        return (f"connected (DECS {self.proteox.decs_version}), {reading}; read in the background (a new reading about "
                f"every 5 s), and in each run's metadata")

    def set_problem(self) -> Optional[str]:
        return self.proteox.set_problem()

    def set(self, name: str, value: float) -> float:
        return self.proteox.set(name, value)

    def heater_off(self) -> None:
        self.proteox.heater_off()

    def close(self) -> None:
        try:
            self.reader.stop(timeout=5.0)
        finally:
            self.proteox.close()


def connect_fridge(station) -> Optional[Fridge]:
    """The Proteox from the station's config, with its background reader started; None (with the reason in the
    log) if it can't be connected."""
    try:
        proteox = station.load_instrument("proteox")
    except Exception as e:
        logging.warning(f"The fridge (Proteox) is not connected: {type(e).__name__}: {e}")
        return None
    return Fridge(proteox, BackgroundReader(proteox, ["T_mc"], interval=1.0).start())
