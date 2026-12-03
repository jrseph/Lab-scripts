"""
Instrument settings as written (no prompts), and how each queued measurement gets its own.

In my_setup/lockin.py:
    lockin         = {...}   EVERY lock-in setting, as the first measurement uses them
                             (excitation and filter: LOCKIN below; inputs, outputs, grounding: SETUP below)
    lockin_presets = {"current": {...}, "dIdV": {...}}   named groups of changes
In my_setup/device.py:
    magnet_setup   = {"ramp_rate": 0.1, "max_field": 8.0}

Each measurement in the queue may say (Sweep(..., lockin=...)):
    nothing                                 -> the same settings as the measurement before
    lockin="dIdV"                           -> the starting settings + the "dIdV" preset (the same wherever it appears)
    lockin={"amplitude": 50e-6}             -> the measurement before, with just this changed
    lockin={"preset": "dIdV", "amplitude": 50e-6}   -> the starting settings + the preset + this change
Changes carry forward to the measurements after it.

A loop in the queue gives one measurement per value:
    *[Sweep(name=f"dIdV_map_{a * 1e6:g}uV", ..., lockin={"preset": "dIdV", "amplitude": a}) for a in (10e-6, 20e-6)]

Every value is checked (unknown names, wrong types, values out of range) before anything runs, with a
message that names the setting. A measurement may change anything except float_inputs (the input
grounding), which is set once in `lockin` for the whole run.
"""

import difflib
from dataclasses import dataclass, field
from typing import Optional

from pydantic import ValidationError

from config.mfli_config import MFLIConfig
from config.mips_config import MiPSConfig

# name in `lockin` -> (section of MFLIConfig, field), with the unit / meaning
LOCKIN = {
    "frequency":     ("oscillator", "frequency"),                  # Hz; 0 = DC
    "amplitude":     ("sigout", "amplitude_device"),               # V peak AT THE DEVICE
    "time_constant": ("demod", "filter_time_constant"),            # s
    "order":         ("demod", "filter_order"),                    # filter order 1-8
    "settle":        ("demod", "filter_settling_tc_multiple"),     # wait per point, in time constants
    "rate":          ("demod", "rate"),                            # Sa/s
    "harmonic":      ("demod", "harmonic"),
    "sinc":          ("demod", "sinc"),                            # True / False
}
SETUP = {
    "input":               ("demod", "input_type"),                # "sigin" or "currin"
    "sigin_range":         ("sigin", "range"),                     # V
    "sigin_coupling":      ("sigin", "coupling"),                  # "ac" or "dc"
    "sigin_differential":  ("sigin", "diff"),
    "sigin_50ohm":         ("sigin", "imp50"),
    "sigin_scaling":       ("sigin", "scaling"),
    "currin_range":        ("currin", "range"),                    # A
    "currin_scaling":      ("currin", "scaling"),
    "sigout_range":        ("sigout", "range"),                    # V
    "sigout_differential": ("sigout", "diff"),
    "sigout_50ohm":        ("sigout", "imp50"),
    "float_inputs":        (None, "inputs_float"),                 # both input shields (linked inside the MFLI)
}
ALL_NAMES = {**LOCKIN, **SETUP}
SETUP_ONLY = {"float_inputs"}
PER_MEASUREMENT = [name for name in ALL_NAMES if name not in SETUP_ONLY]
MAGNET = {"ramp_rate": "ramp_rate", "max_field": "max_field_z"}    # T/min, T
_REVERSE = {where: name for name, where in ALL_NAMES.items()}


def _check_names(where: str, given: dict, allowed, required=()) -> None:
    for name in given:
        if name not in allowed:
            close = difflib.get_close_matches(name, list(allowed), n=1)
            hint = f" Did you mean '{close[0]}'?" if close else f" The names are: {', '.join(allowed)}."
            if name in SETUP_ONLY:
                hint = f" '{name}' is set once, in `lockin`, for the whole run: it can't be changed per measurement."
            raise ValueError(f"{where}: unknown setting '{name}'.{hint}")
    missing = [name for name in required if name not in given]
    if missing:
        raise ValueError(f"{where} is missing: {', '.join(missing)}.")


def mfli_settings(flat: dict, where: str = "lock-in settings") -> MFLIConfig:
    """The lock-in settings by their names in `lockin` -> an MFLIConfig (checked, with readable errors)."""
    data = {"oscillator": {}, "demod": {}, "sigout": {}, "sigin": {}, "currin": {}}
    for name, value in flat.items():
        section, key = ALL_NAMES[name]
        (data if section is None else data[section])[key] = value
    try:
        return MFLIConfig(**data)
    except ValidationError as e:
        error = e.errors()[0]
        location = tuple(str(part) for part in error["loc"])
        name = _REVERSE.get((location[0], location[1]) if len(location) > 1 else (None, location[0]), ".".join(location))
        raise ValueError(f"{where}: '{name}' = {flat.get(name)!r} is not allowed ({error['msg']}).") from None


def magnet_settings(magnet_setup: dict) -> MiPSConfig:
    _check_names("magnet_setup", magnet_setup, MAGNET, required=MAGNET)
    try:
        return MiPSConfig(**{MAGNET[name]: value for name, value in magnet_setup.items()})
    except ValidationError as e:
        error = e.errors()[0]
        name = next((n for n, key in MAGNET.items() if key == error["loc"][0]), error["loc"][0])
        raise ValueError(f"magnet_setup: '{name}' = {magnet_setup.get(name)!r} is not allowed ({error['msg']}).") from None


@dataclass
class Settings:
    """One measurement's lock-in settings, worked out from `lockin`, the presets and the queue."""
    values: dict                         # every setting, by its name in `lockin`
    config: MFLIConfig
    changed: set = field(default_factory=set)    # names that differ from the measurement before (none for the first)
    preset: Optional[str] = None


def resolve_settings(requests: list, *, lockin: dict, lockin_presets: dict) -> list[Settings]:
    """
    The settings for each measurement of a queue, from what each one asks for (`requests`: each None, a
    preset name, or a dict of changes, optionally with "preset"). `lockin`: every setting, as the first
    measurement uses them. See the module docstring for the rules.
    Raises ValueError, naming the measurement and the setting, if anything is wrong.
    """
    _check_names("lockin", lockin, ALL_NAMES, required=ALL_NAMES)
    for preset, changes in lockin_presets.items():
        if not isinstance(changes, dict):
            raise ValueError(f"lockin_presets['{preset}'] must be a dict of settings, e.g. {{'frequency': 0}}.")
        _check_names(f"lockin_presets['{preset}']", changes, PER_MEASUREMENT)
    start = dict(lockin)
    mfli_settings(start, "lockin")

    resolved, previous = [], start
    for number, request in enumerate(requests, start=1):
        where = f"measurement {number}"
        preset, changes = None, {}
        if isinstance(request, str):
            preset = request
        elif isinstance(request, dict):
            changes = dict(request)
            preset = changes.pop("preset", None)
        elif request is not None:
            raise ValueError(f"{where}: lockin= must be a preset name, a dict of changes, or left out (got {request!r}).")
        if preset is not None and preset not in lockin_presets:
            raise ValueError(f"{where}: no lock-in preset called '{preset}'. The presets are: "
                             f"{', '.join(lockin_presets) or '(none defined)'}.")
        _check_names(f"{where}, lockin", changes, PER_MEASUREMENT)
        base = {**start, **lockin_presets[preset]} if preset is not None else previous
        values = {**base, **changes}
        config = mfli_settings(values, where)
        # (the first has no measurement before it: nothing is marked, its preset tag says where it comes from)
        changed = set() if number == 1 else {name for name in values if values[name] != previous[name]}
        resolved.append(Settings(values=values, config=config, preset=preset, changed=changed))
        previous = values
    return resolved


def settled_percent(order: int, settle: float) -> str:
    """How far the filter has settled after `settle` time constants (MFLI table, reference/), e.g. '99%'."""
    from reference.MFLI_demod_filter_settling import settling_df
    row = settling_df.loc[int(order)]
    reached = [column for column, multiple in row.items() if settle >= multiple]
    return reached[-1] if reached else "<50%"


# The lock-in settings the panel's Plan tab shows as columns: (name in `lockin`, the column's header, its hover text)
PANEL_COLUMNS = [
    ("frequency", "lock-in\nfrequency", "The lock-in's oscillator frequency (DC: the current is measured directly). * "
                                        "marks a lock-in setting that changed from the measurement before."),
    ("amplitude", "lock-in excitation\n(at the device)", "The lock-in's AC excitation amplitude (peak), at the device: the "
                                                        "divider is applied for you."),
    ("time_constant", "lock-in filter\ntime constant", "The time constant of the lock-in's low-pass filter."),
    ("order", "lock-in filter\norder", "The order of the lock-in's low-pass filter (1 to 8)."),
    ("settle", "lock-in settling\nper point", "How long each point waits, in filter time constants, and how far the "
                                              "filter has settled by then."),
]


def panel_group(s: Settings) -> dict:
    """One measurement's lock-in settings as the panel's Plan tab shows them: a group of columns (engine/check.py's
    check_data), each with its text, whether it changed from the measurement before, and more under hover."""
    v = s.values
    dc = v["frequency"] == 0
    texts = {"frequency": "DC" if dc else f"{v['frequency']:g} Hz",
             "amplitude": "-" if dc else f"{v['amplitude'] * 1e6:g} uV",
             "time_constant": f"{v['time_constant']:g} s",
             "order": str(v["order"]),
             "settle": f"{v['settle']:g} tc ({settled_percent(v['order'], v['settle'])})"}
    tips = {}
    if s.preset:
        tips["frequency"] = f"preset {s.preset}"
    others = sorted(set(s.changed) - set(texts))
    if others:
        tips["settle"] = "Also changed: " + ", ".join(f"{name} {v[name]!r}" for name in others)
    return {"name": "lock-in",
            "absent": "This measurement doesn't use the lock-in (its settings carry on to the next).",
            "values": {name: value.item() if hasattr(value, "item") else value for name, value in v.items()},
            "columns": [{"key": key, "header": header, "header_tip": header_tip, "text": texts[key],
                         "changed": key in s.changed, "tip": tips.get(key)}
                        for key, header, header_tip in PANEL_COLUMNS]}


def format_settings(names: list[str], settings: list[Settings], used: Optional[list[bool]] = None) -> str:
    """One row per measurement; * marks a value that changed from the measurement before. used: whether each
    measurement uses the lock-in (one that doesn't is listed as such; its settings still carry forward)."""
    def mark(s, name, text):
        return f"{text}{'*' if name in s.changed else ' '}"

    header = f"  {'#':>2}  {'measurement':28s} {'frequency':>11s} {'amplitude':>11s} {'time const.':>12s} {'order':>6s}  settle"
    rows = [header]
    for number, (name, s) in enumerate(zip(names, settings), start=1):
        if used is not None and not used[number - 1]:
            rows.append(f"  {number:>2}  {name[:28]:28s} (doesn't use the lock-in)")
            continue
        v = s.values
        frequency = "DC" if v["frequency"] == 0 else f"{v['frequency']:g} Hz"
        amplitude = "-" if v["frequency"] == 0 else f"{v['amplitude'] * 1e6:g} uV"
        time_constant = f"{v['time_constant']:g} s"
        settle = f"{v['settle']:g} tc ({settled_percent(v['order'], v['settle'])})"
        others = sorted(n for n in s.changed if n not in ("frequency", "amplitude", "time_constant", "order", "settle"))
        extra = ("   also: " + ", ".join(f"{n} {v[n]!r}" for n in others)) if others else ""
        rows.append(f"  {number:>2}  {name[:28]:28s} {mark(s, 'frequency', frequency):>12s} {mark(s, 'amplitude', amplitude):>12s} "
                    f"{mark(s, 'time_constant', time_constant):>13s} {mark(s, 'order', str(v['order'])):>7s}  "
                    f"{mark(s, 'settle', settle)}" + (f"  [preset {s.preset}]" if s.preset else "") + extra)
    rows.append("  (* = changed from the measurement before)")
    return "\n".join(rows)
