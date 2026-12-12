"""
Connecting the instruments, once at start-up: only the ones asked for (main.py asks for those the queue needs),
from my_setup/station_config.yaml (this PC's instrument addresses, kept with its other settings). Each is protected
against a lost connection (core/reconnect.py).
"""

import os
import logging
from qcodes.station import Station

from core.reconnect import protect

# This PC's instrument addresses: in my_setup/, with its other settings, so a new copy of the code never replaces them
STATION_CONFIG_PATH = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "my_setup",
                                                    "station_config.yaml"))


def missing_station_config() -> str:
    """What to do if my_setup/station_config.yaml isn't there ("" if it is)."""
    if os.path.exists(STATION_CONFIG_PATH):
        return ""
    return (f"{STATION_CONFIG_PATH} not found. It holds this PC's instrument addresses: copy it in from the old "
            f"copy of the code (config/station_config.yaml before 2026-12-12, my_setup/station_config.yaml after).")


def initialise_station(required_instruments: list[str]) -> Station:
    """A QCoDeS Station connected to ONLY the instruments in required_instruments (no settings are applied here)."""
    if missing_station_config():
        raise FileNotFoundError(missing_station_config())
    # Instantiate the station configuration shell (does not open any connections)
    station = Station(config_file=STATION_CONFIG_PATH)
    logging.debug("QCoDeS station skeleton parsed from YAML file.")

    # Iteratively lazy-load only the required instruments
    for inst_name in required_instruments:
        where = address_of(station, inst_name)
        # Said BEFORE trying, so a wrong address is visible straight away rather than after the time-out
        logging.info(f"Connecting to {inst_name}" + (f" at {where}" if where else "") + "...")
        try:
            protect(station.load_instrument(inst_name), inst_name)
            logging.info(f"Connected: {inst_name}")
        except Exception as e:
            logging.error(f"Failed to connect to instrument {inst_name}" + (f" at {where}" if where else "")
                          + f": {e}. Is it on, and is that still its address? (my_setup/station_config.yaml)")
            raise RuntimeError(f"Could not connect to {inst_name}") from e

    return station


def address_of(station: Station, name: str) -> str:
    """The address an instrument is reached at, from my_setup/station_config.yaml (e.g. "169.254.130.18:8004")."""
    return address_in(station.config or {}, name)


def address_in(config: dict, name: str) -> str:
    """The same, from the station configuration as read from the file (tools/lab_status.py: nothing connected)."""
    init = ((config.get("instruments") or {}).get(name) or {}).get("init") or {}
    if "address" in init:
        return str(init["address"])
    if "host" in init:
        return f"{init['host']}:{init['port']}" if "port" in init else str(init["host"])
    return ""
