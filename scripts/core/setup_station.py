"""
Everything that needs to happen once at startup.

Initialise the instruments asked for by
"""

import os
import logging
import qcodes as qc
from qcodes.station import Station

# Absolute path to the station_config.yaml file
_CURR_DIR = os.path.dirname(os.path.abspath(__file__))
STATION_CONFIG_PATH = os.path.join(_CURR_DIR, "../config/station_config.yaml")


def initialise_station(required_instruments: list[str]) -> Station:
    """
    Initialises a QCoDeS Station and connects ONLY to the instruments 
    specified in required_instruments. Applies settings from lockin_config.
    """
    # Instantiate the station configuration shell (does not open any connections)
    station = Station(config_file=STATION_CONFIG_PATH)
    logging.info("QCoDeS station skeleton parsed from YAML file.")

    # Iteratively lazy-load only the required instruments
    for inst_name in required_instruments:
        logging.info(f"Attempting connection to instrument: {inst_name}")
        try:
            station.load_instrument(inst_name)
            logging.info(f"Successfully connected to instrument: {inst_name}")
        except Exception as e:
            logging.error(f"Failed to connect to instrument {inst_name}: {e}")
            raise RuntimeError(f"Could not connect to {inst_name}") from e
    
    return station
    
