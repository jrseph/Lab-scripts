"""
The fridge (Proteox) for a run of main.py: connected once at the start, then read in the background for the
whole queue (asked again as soon as each reading comes: DECS gives a new one about every 5 s, sometimes ~10 s).

    fridge = connect_fridge(station)     # a Fridge, or None if it can't be connected (logged; never an error)
    fridge.fresh("T_mc")                 # (K, unix time) of the latest reading, or None if none in the last 30 s
    fridge.metadata()                    # added to every run's metadata: fridge_T_mc_start, decs_version
    fridge.status()                      # one line for the confirmation screen
    fridge.set_problem()                 # why setting would be refused (None: it can be set)
    fridge.set("T_mc", 0.1)              # the setpoint (or "P_mc", W); read back. Only the temperature control
    fridge.heater_off()                  #   (measurements/instrument_helpers/temperature.py) calls these
    fridge.close()                       # at the end (stops decs_visa if this code started it)

The connection is the "proteox" entry of my_setup/station_config.yaml (instruments/proteox.py). While it is
connected, decs_visa holds control of DECS, so the DECS GUI can't take control until the run ends.
"""

import logging
from typing import Optional

from instruments.proteox import BackgroundReader


class Fridge:
    def __init__(self, proteox, reader: BackgroundReader):
        self.proteox, self.reader = proteox, reader

    def fresh(self, name: str) -> Optional[tuple[float, float]]:
        return self.reader.fresh(name)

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
