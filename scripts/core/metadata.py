"""
Helpers for writing metadata to QCoDeS datasets.

QCoDeS stores each metadata key as its own column in the `runs` table of the .db file, so keys
can be used directly for filtering (e.g. in SQL or plottr). Values must be numbers or strings.
"""

import logging

import numpy as np


def clean_value(value):
    """
    Make a value suitable (and tidy) for QCoDeS metadata:
      - booleans -> "True" / "False" (SQLite has no boolean type, so they would come back as 1/0)
      - floats   -> rounded to 12 significant figures, so 0.030000000000000002 is stored as 0.03
      - numpy integers -> plain int
    """
    if isinstance(value, (bool, np.bool_)):
        return str(bool(value))
    if isinstance(value, np.integer):
        return int(value)
    if isinstance(value, (float, np.floating)):
        return float(f"{float(value):.12g}")
    return value


def add_metadata(dataset, metadata: dict) -> None:
    """
    Add every entry of `metadata` to a QCoDeS dataset (values cleaned by clean_value).
    Entries that are None are skipped: QCoDeS refuses None (it would stop the run), and leaving the
    entry out gives an empty cell in the runs table, so e.g. `field > 0.1` only matches real values.
    """
    for key, value in metadata.items():
        if value is None:
            continue
        dataset.add_metadata(key, clean_value(value))


def format_metadata(metadata: dict) -> str:
    """The metadata as text, one entry per line (as stored; None = not stored). For the log file."""
    lines = []
    for key, value in metadata.items():
        lines.append(f"    {key}: None (not stored)" if value is None else f"    {key}: {clean_value(value)}")
    return "\n".join(lines)


def print_metadata(metadata: dict) -> None:
    """Print the metadata to the console, one entry per line. Long entries (the config JSON) are summarised.
    (Used by the original scripts in measurements/; the sweep engine writes it to the log file instead.)"""
    print("\nMetadata:\n")
    for key, value in metadata.items():
        if value is None:
            print(f"    {key}: None (not stored)")
            continue
        value = clean_value(value)
        if isinstance(value, str) and len(value) > 120:
            value = f"<stored in the dataset, {len(value)} characters>"
        print(f"    {key}: {value}")
    print()


def sweep_metadata(name: str, values) -> dict:
    """Min, max and number of points of a swept axis, e.g. sweep_metadata("V_g", gate_array)."""
    values = np.asarray(values, dtype=float)
    return {f"{name}_min": float(np.min(values)),
            f"{name}_max": float(np.max(values)),
            f"{name}_points": int(values.size)}


def ramp_metadata(voltage_steps: dict) -> dict:
    """The ramp settings used to move the outputs (bias_increment in V at the device, gate_increment in V)."""
    keys = ("bias_increment", "bias_pause", "gate_increment", "gate_pause")
    return {k: float(voltage_steps[k]) for k in keys if k in voltage_steps}


def config_metadata(config, *instruments: str) -> dict:
    """
    The instrument configuration(s) used, each as one compact JSON string, e.g.
    config_metadata(config, "mfli") -> {"config_mfli": '{"oscillator":{"frequency":79.0},...}'}
    Read back with json.loads(dataset.metadata["config_mfli"]).
    """
    meta = {}
    for name in instruments:
        instrument_config = getattr(config, name, None)
        if instrument_config is not None:
            meta[f"config_{name}"] = instrument_config.model_dump_json()
    return meta


def optional_station_metadata(station) -> dict:
    """
    Extra context read from instruments that MAY be in the station. Anything that isn't loaded,
    or doesn't answer, is simply left out: this must never stop a measurement.
      - field_at_start (T): only if the Mercury iPS ("mips") is in the station and responds.
    """
    meta = {}
    components = getattr(station, "components", {}) or {}
    mips = components.get("mips")
    if mips is not None:
        try:
            meta["field_at_start"] = float(mips.GRPZ.field())
        except Exception as e:
            logging.debug(f"Could not read the field for the metadata ({type(e).__name__}: {e}); leaving it out.")
    return meta
