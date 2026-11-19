"""
A pulse's settings as controls: sweep them like any other control, as pulse.<setting> in a measurement's
axes, with the pulse named in the measurement (pulse="square"):

    Axis(control="pulse.high", values=lin(0, 10e-3, 11))

The names are the ones written in the pulse itself:
    TwoLevel     low, high (V), t_low, t_high (s)
    ThreeLevel   empty.level, empty.duration, load.level, load.duration, read.level, read.duration
    Levels       <step>.level and <step>.duration for a flat step; <step>.start, <step>.stop and
                 <step>.duration for a ramp (the step's own name, e.g. "top.level")
    FGen         frequency (Hz), vpp (V), phase (degrees)
    Samples and OnAWG have none.

    names(shape)                       the settings it has, with their units
    changed(shape, {"high": 8e-3})     a copy with those settings changed, checked like any new shape
"""

import re
from typing import Union

from pydantic import ValidationError

from pulses.shapes import FGen, Levels, ThreeLevel, TwoLevel

PREFIX = "pulse."


def unit_of(name: str) -> str:
    """The unit of a setting, from its name."""
    if name.startswith("t_") or name.endswith(".duration"):
        return "s"
    return {"frequency": "Hz", "phase": "deg"}.get(name, "V")


def names(shape) -> dict[str, str]:
    """The settings of this shape that can be swept: {name: unit}."""
    if isinstance(shape, TwoLevel):
        found = ["low", "high", "t_low", "t_high"]
    elif isinstance(shape, ThreeLevel):
        found = [f"{step}.{what}" for step in ("empty", "load", "read") for what in ("level", "duration")]
    elif isinstance(shape, Levels):
        found = []
        for step in shape.steps:
            found += ([f"{step.name}.start", f"{step.name}.stop"] if step.start != step.stop
                      else [f"{step.name}.level"]) + [f"{step.name}.duration"]
    elif isinstance(shape, FGen):
        found = ["frequency", "vpp", "phase"]
    else:                                  # Samples, OnAWG: nothing to change
        found = []
    return {name: unit_of(name) for name in found}


def changed(shape: Union[Levels, TwoLevel, ThreeLevel, FGen], values: dict[str, float]):
    """
    A copy of `shape` with these settings changed ({name: value}), checked like a newly made shape:
    ValueError (with the setting and value) if a name isn't one of its settings or a value isn't allowed.
    """
    available = names(shape)
    for name in values:
        if name not in available:
            kind = type(shape).__name__
            raise ValueError(f"{PREFIX}{name}: a {kind} has no setting '{name}'"
                             + (f". Its settings are: {', '.join(available)}." if available
                                else " (its settings can't be swept)."))
    settings = shape.model_dump()
    for name, value in values.items():
        value = float(value)
        if isinstance(shape, ThreeLevel):
            step, what = name.split(".")
            level, duration = settings[step]
            settings[step] = (value, duration) if what == "level" else (level, value)
        elif isinstance(shape, Levels):
            step_name, what = name.rsplit(".", 1)
            step = next(s for s in settings["steps"] if s["name"] == step_name)
            if what == "level":
                step["start"] = step["stop"] = value
            else:
                step[what] = value
        else:
            settings[name] = value
    try:
        return type(shape).model_validate(settings)
    except ValidationError as e:
        reason = "; ".join(str(error.get("msg", "")).removeprefix("Value error, ") for error in e.errors())
        shown = ", ".join(f"{PREFIX}{n} = {v:g} {unit_of(n)}" for n, v in values.items())
        raise ValueError(f"{shown}: {reason}") from None


def is_pulse_setting(control: str) -> bool:
    return control.startswith(PREFIX)


def setting_of(control: str) -> str:
    """"pulse.high" -> "high"."""
    return control[len(PREFIX):]


def column_of(control: str) -> str:
    """Its name in the data and the metadata, which must be a Python identifier: "pulse.read.level" ->
    "pulse_read_level". Other controls keep their names."""
    return re.sub(r"\W", "_", control) if is_pulse_setting(control) else control
