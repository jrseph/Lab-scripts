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

Or a measurement sweeps a lock-in setting as an axis (SWEEPABLE below; docs/design_controls.md, stage 3):
    Sweep(..., axes=[Axis(control="lockin.amplitude", values=[10e-6, 20e-6, 50e-6]), Axis(control="V_sd", ...)])
It starts at the axis's first value. The setting can't also be written in that measurement's lockin=, and the
axis's values don't carry forward: the next measurement gets the settings as written.

Every value is checked (unknown names, wrong types, values out of range) before anything runs, with a
message that names the setting. A measurement may change anything except float_inputs (the input
grounding), which is set once in `lockin` for the whole run.
"""

import difflib
from dataclasses import dataclass, field
from typing import Optional

import numpy as np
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

# The lock-in settings a measurement can sweep as an axis, Axis(control="lockin.amplitude", ...), with their units
LOCKIN_PREFIX = "lockin."
SWEEPABLE = {"amplitude": "V", "frequency": "Hz", "time_constant": "s", "order": "", "settle": ""}
# ...of which these are the demodulator's filter: swept only by a measurement that reads the demodulator (Demod()).
# The wait per point follows the time constant and settle (MFLIReadout.settling_for); the order doesn't change it.
FILTER = ("time_constant", "order", "settle")
# ...and why the others can't be
NOT_SWEPT = {
    "harmonic": "at another harmonic the lock-in measures something else (at the 2nd, R isn't dI/dV), so what is "
                "measured would change in the middle of the dataset",
    "sinc": "it is on or off",
    "rate": "each point reads one sample, so the rate doesn't change the data",
    **{name: "it is part of how the inputs and outputs are set up, not a condition at the device" for name in SETUP},
}


def is_lockin_setting(control: str) -> bool:
    return control.startswith(LOCKIN_PREFIX)


def lockin_setting_of(control: str) -> str:
    """"lockin.amplitude" -> "amplitude"."""
    return control[len(LOCKIN_PREFIX):]


def check_sweepable(control: str) -> None:
    """ValueError, saying why, if `control` (lockin.<setting>) isn't a lock-in setting that can be swept."""
    setting = lockin_setting_of(control)
    if setting in NOT_SWEPT:
        raise ValueError(f"{control} can't be swept: {NOT_SWEPT[setting]}. The lock-in settings that can be: "
                         f"{', '.join(LOCKIN_PREFIX + name for name in SWEEPABLE)}.")
    if setting not in SWEEPABLE:
        close = difflib.get_close_matches(setting, list(SWEEPABLE), n=1)
        hint = f" Did you mean '{LOCKIN_PREFIX}{close[0]}'?" if close else ""
        raise ValueError(f"{control}: no lock-in setting '{setting}'.{hint} The lock-in settings that can be swept: "
                         f"{', '.join(LOCKIN_PREFIX + name for name in SWEEPABLE)}.")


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


def at_values(config: MFLIConfig, values: dict, where: str = "lock-in settings") -> MFLIConfig:
    """`config` with these lock-in settings changed ({name in `lockin`: value}, e.g. a swept setting at one point): a
    new MFLIConfig, checked like settings written in lockin= (ValueError naming the setting if a value isn't allowed).
    `config` itself is never changed. The run (MFLIReadout.set_filter), the estimate's wait per point and the
    pre-flight's warnings at each value all work out the settings at a value with this."""
    written = {name: getattr(config if section is None else getattr(config, section), key)
               for name, (section, key) in ALL_NAMES.items()}
    return mfli_settings({**written, **values}, where)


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
    values: dict                         # every setting, by its name in `lockin`, as written (what carries forward)
    config: MFLIConfig                   # as the measurement starts: a swept setting at its axis's first value
    changed: set = field(default_factory=set)    # names that differ from the measurement before (none for the first)
    preset: Optional[str] = None
    swept: dict = field(default_factory=dict)    # the settings it sweeps as axes: {name: every value, in order}


def _starting_config(values: dict, axes: dict, where: str) -> MFLIConfig:
    """The settings a measurement starts with, each swept setting at its axis's first value. Every value of every axis
    is checked first, like a value written in lockin=; the amplitude and the frequency are swept only with the AC
    lock-in (at DC the lock-in measures the current, not dI/dV)."""
    for name, points in axes.items():
        check_sweepable(LOCKIN_PREFIX + name)
        for value in points:
            mfli_settings({**values, name: value}, f"{where}, the axis {LOCKIN_PREFIX}{name}")
    if "frequency" in axes and any(np.isclose(f, 0.0) for f in axes["frequency"]):
        raise ValueError(f"{where}: {LOCKIN_PREFIX}frequency must be above 0 at every point. At 0 (DC) the lock-in "
                         f"measures the current, not dI/dV: what is measured would change in the middle of the dataset.")
    if "amplitude" in axes:
        if "frequency" not in axes and np.isclose(values["frequency"], 0.0):
            raise ValueError(f"{where} sweeps {LOCKIN_PREFIX}amplitude, but its lock-in is at DC (frequency 0): the "
                             f"amplitude is the AC excitation's. Use the AC lock-in (a frequency above 0).")
        if any(np.isclose(a, 0.0) for a in axes["amplitude"]):
            raise ValueError(f"{where}: {LOCKIN_PREFIX}amplitude must be above 0 at every point (it is the AC "
                             f"excitation, V peak at the device).")
    return mfli_settings({**values, **{name: points[0] for name, points in axes.items()}}, where)


def at_largest_amplitude(config: MFLIConfig, swept: dict) -> MFLIConfig:
    """`config` with the amplitude at the largest value of an amplitude axis (`swept`: {setting: values}, e.g.
    Sweep.lockin_axes()), or `config` itself if there is none. The output limits are worked out from this: the AC
    takes the most room in the sigout at the largest amplitude (|V_DC| + V_pk within its range), so a bias that
    fits there fits at every amplitude. (Only for the limits: the measurement starts at the axis's first value.)"""
    if "amplitude" not in swept:
        return config
    largest = config.model_copy(deep=True)
    largest.sigout.amplitude_device = max(swept["amplitude"])
    return largest


def resolve_settings(requests: list, *, lockin: dict, lockin_presets: dict,
                     swept: Optional[list] = None) -> list[Settings]:
    """
    The settings for each measurement of a queue, from what each one asks for (`requests`: each None, a
    preset name, or a dict of changes, optionally with "preset"). `lockin`: every setting, as the first
    measurement uses them. swept: for each measurement, the lock-in settings it sweeps as axes, {name: every
    value, in order} (engine/sweep.py's Sweep.lockin_axes(); left out: none). See the module docstring for the rules.
    Raises ValueError, naming the measurement and the setting, if anything is wrong.
    """
    swept = [{}] * len(requests) if swept is None else swept
    assert len(swept) == len(requests), "one `swept` per measurement"
    _check_names("lockin", lockin, ALL_NAMES, required=ALL_NAMES)
    for preset, changes in lockin_presets.items():
        if not isinstance(changes, dict):
            raise ValueError(f"lockin_presets['{preset}'] must be a dict of settings, e.g. {{'frequency': 0}}.")
        _check_names(f"lockin_presets['{preset}']", changes, PER_MEASUREMENT)
    start = dict(lockin)
    mfli_settings(start, "lockin")

    resolved, previous = [], start
    for number, (request, axes) in enumerate(zip(requests, swept), start=1):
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
        if axes:
            config = _starting_config(values, axes, where)
        # (the first has no measurement before it: nothing is marked, its preset tag says where it comes from)
        changed = set() if number == 1 else {name for name in values if values[name] != previous[name]}
        resolved.append(Settings(values=values, config=config, preset=preset, changed=changed,
                                 swept={name: list(points) for name, points in axes.items()}))
        previous = values                              # as written: an axis's values don't carry forward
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


def _is_dc(s: Settings) -> bool:
    """Whether the measurement measures the current (DC), from the frequency it starts at (with a frequency axis, it
    is a lock-in measurement whatever the frequency written in lockin=)."""
    return s.config.oscillator.frequency == 0


def _frequency_text(s: Settings) -> str:
    """e.g. "79 Hz", "swept 17 to 237 Hz" (a frequency axis), "DC"."""
    if "frequency" in s.swept:
        return f"swept {min(s.swept['frequency']):g} to {max(s.swept['frequency']):g} Hz"
    return "DC" if _is_dc(s) else f"{s.values['frequency']:g} Hz"


def _amplitude_text(s: Settings) -> str:
    """e.g. "30 uV", "swept 10 to 100 uV" (an amplitude axis), "-" (DC)."""
    if "amplitude" in s.swept:
        return f"swept {min(s.swept['amplitude']) * 1e6:g} to {max(s.swept['amplitude']) * 1e6:g} uV"
    return "-" if _is_dc(s) else f"{s.values['amplitude'] * 1e6:g} uV"


def _swept_or_written(s: Settings, name: str, unit: str = "") -> str:
    """e.g. "0.1 s", "swept 0.003 to 0.03 s" (an axis), "4", "swept 1 to 8"."""
    if name in s.swept:
        return f"swept {min(s.swept[name]):g} to {max(s.swept[name]):g}{unit}"
    return f"{s.values[name]:g}{unit}"


def _settle_text(s: Settings) -> str:
    """e.g. "10 tc (99%)"; with a settle or order axis, the range: "swept 1 to 20 tc (<50% to 99%)" (how far the
    filter has settled: from the order and settle, at every combination of their values)."""
    from reference.MFLI_demod_filter_settling import settling_df
    levels = ["<50%", *settling_df.columns]
    reached = sorted({settled_percent(order, settle) for order in s.swept.get("order", [s.values["order"]])
                      for settle in s.swept.get("settle", [s.values["settle"]])}, key=levels.index)
    percent = reached[0] if len(reached) == 1 else f"{reached[0]} to {reached[-1]}"
    return f"{_swept_or_written(s, 'settle', ' tc')} ({percent})"


def panel_group(s: Settings) -> dict:
    """One measurement's lock-in settings as the panel's Plan tab shows them: a group of columns (engine/check.py's
    check_data), each with its text, whether it changed from the measurement before, and more under hover."""
    v = s.values
    texts = {"frequency": _frequency_text(s),
             "amplitude": _amplitude_text(s),
             "time_constant": _swept_or_written(s, "time_constant", " s"),
             "order": _swept_or_written(s, "order"),
             "settle": _settle_text(s)}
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
        frequency = _frequency_text(s)
        amplitude = _amplitude_text(s)
        time_constant = _swept_or_written(s, "time_constant", " s")
        settle = _settle_text(s)
        others = sorted(n for n in s.changed if n not in ("frequency", "amplitude", "time_constant", "order", "settle"))
        extra = ("   also: " + ", ".join(f"{n} {v[n]!r}" for n in others)) if others else ""
        rows.append(f"  {number:>2}  {name[:28]:28s} {mark(s, 'frequency', frequency):>12s} {mark(s, 'amplitude', amplitude):>12s} "
                    f"{mark(s, 'time_constant', time_constant):>13s} {mark(s, 'order', _swept_or_written(s, 'order')):>7s}  "
                    f"{mark(s, 'settle', settle)}" + (f"  [preset {s.preset}]" if s.preset else "") + extra)
    rows.append("  (* = changed from the measurement before)")
    return "\n".join(rows)
