"""
The controls a measurement can set, declared in one place (docs/design_controls.md, stage 1).

Each control says what it is called (in the queue, in the data, in dataset names and messages), its unit, the
instrument it needs, its KIND (its safety class), and where it may be written in a description (an axis, held, an
event; whether it needs an end value). The description's checks (engine/sweep.py's Sweep) and what is shown about
it (the check, the panel) read these. Moving an instrument is still the engine's own code (stage 2 makes its order
follow the kinds).

    CONTROLS["V_g"].kind == "gate"    CONTROLS["field_z"].short == "B"    declared("pulse.high").unit == "V"
    declared("lockin.amplitude").kind == "free"

THE KINDS, and where each is left at the end of a measurement:
    bias    an output switched on and off only at 0 V; always ends at 0 V with its output off (end can't say otherwise)
    gate    outside every bias: at its first value before any bias is switched on, and parked at its end value only
            once every bias is off, however the measurement ends (end must say where). Steps freely in between.
    slow    the magnet, the fridge: set first (the field, then the fridge), each step slow; goes to its end value only
            if the measurement completes (end must say where; after a stop it is held where it is)
    time    an axis only: nothing is set
    pulse   a setting of the measurement's pulse (pulse.<setting>, pulses/settings.py): an axis only
    free    no place in the order: a lock-in setting (lockin.<setting>, config/settings.py's SWEEPABLE), an axis
            only, changed by a step between points. Nothing to leave: switching the bias off turns the AC off, and
            the next measurement's settings are applied afresh.

NAMES FROM THE WIRING (more_outputs in my_setup/device.py, docs/design_controls.md stage 4): a bias or a gate under
a name of your own, starting with V_. A measurement is checked when it is written, without the wiring, so it takes
any V_ name it doesn't know as one of these (is_wiring_name); the queue's check then looks it up in the wiring
(engine/preflight.py). Until then its declaration has kind UNRESOLVED, which has no place in the safe order: nothing
can move it before the wiring has said what it is. declared(name, wiring) gives the declaration by its kind.
"""

from dataclasses import dataclass
from typing import Optional

from config.settings import SWEEPABLE, is_lockin_setting, lockin_setting_of
from config.wiring import ROLES
from instruments.temperature import COLUMNS as FRIDGE_COLUMNS, CONTROLS as FRIDGE
from pulses.settings import column_of, is_pulse_setting, setting_of, unit_of

TIME = "time"
KINDS = ("bias", "gate", "slow", "time", "pulse", "free")


@dataclass(frozen=True)
class Control:
    name: str                  # as written in the queue, e.g. "V_g"
    words: str                 # in progress bars and messages, e.g. "gate voltage"
    what: str                  # in messages about it, e.g. "the gate"
    unit: str
    short: str                 # in dataset names, e.g. "B" for field_z
    column: str                # in the metadata (V_g_min, V_g_end...), e.g. "T_mc_setpoint": T_mc is the measured
                               # temperature. (In the data the field's column is "Field": instruments/mips.py)
    kind: str                  # its safety class: one of KINDS (see the module docstring)
    instrument: Optional[str] = None     # what must be connected to set it (None: nothing, e.g. time)
    outer_only: bool = False   # as an axis, only the outer of two or the only one (each step is slow)
    end_off: bool = False      # end may also be "off" (the fridge's heater off)
    in_events: bool = False    # an event on a time axis may change it
    needed_with_mfli: bool = False       # whenever the MFLI is used, it must be swept or held (the bias, the gate)
    waits: tuple = ()          # the axis waits it may take: "pause" (after every step), "first_wait" (after the first)

    @property
    def holdable(self) -> bool:
        """May be held (time, the pulse's settings and the lock-in's: only an axis)."""
        return self.kind not in ("time", "pulse", "free")

    @property
    def needs_end(self) -> bool:
        """end must say where it is left (and may only give a value for it if it is used)."""
        return self.kind in ("gate", "slow")


CONTROLS = {control.name: control for control in (
    Control("V_sd", words="bias voltage", what="the bias", unit="V", short="V_sd", column="V_sd", kind="bias",
            instrument="mfli", in_events=True, needed_with_mfli=True),
    Control("V_g", words="gate voltage", what="the gate", unit="V", short="V_g", column="V_g", kind="gate",
            instrument="mfli", in_events=True, needed_with_mfli=True),
    Control("field_z", words="field", what="the field", unit="T", short="B", column="field_z", kind="slow",
            instrument="mips", outer_only=True, waits=("pause", "first_wait")),
    Control(TIME, words="time", what="time", unit="s", short="t", column="time", kind="time"),
    *(Control(name, words=words, what="the fridge", unit=FRIDGE[name][0], short=name, column=FRIDGE_COLUMNS[name],
              kind="slow", instrument="proteox", outer_only=True, end_off=True, waits=("pause",),
              in_events=(name == "T_mc"))      # (an event sends the setpoint, with no wait: instruments/temperature.py)
      for name, words in (("T_mc", "mixing chamber temperature"), ("P_mc", "mixing chamber heater power"))),
)}

FRIDGE_CONTROLS = tuple(FRIDGE)          # T_mc, P_mc: only one of them in a measurement (instruments/temperature.py)
UNRESOLVED = "not yet looked up in the wiring"     # the kind of a name from the wiring before the wiring is known


def is_wiring_name(name) -> bool:
    """A name a measurement may use for an output in more_outputs (my_setup/device.py): it starts with V_ and isn't
    one of CONTROLS or the wiring's roles (V_ac: the lock-in's amplitude). Whether the wiring has it is checked by
    the queue's check (engine/preflight.py)."""
    return (isinstance(name, str) and name.startswith("V_") and len(name) > 2 and name not in CONTROLS
            and name not in ROLES)


def _from_the_wiring(name: str, kind: str) -> Control:
    """The declaration of an output in more_outputs: a bias or a gate, like V_sd or V_g, in volts (at the device for
    a bias, at its output for a gate). kind: UNRESOLVED until the wiring has been looked up."""
    return Control(name, words=name, what=name, unit="V", short=name, column=name, kind=kind, instrument="mfli",
                   in_events=True)


def declared(name: str, wiring=None) -> Control:
    """The declaration of a control by its name in the queue: one of CONTROLS, a setting of the measurement's
    pulse (pulse.<setting>), a lock-in setting that can be swept (lockin.<setting>), or a name from the wiring
    (is_wiring_name: by its kind if `wiring`, config/wiring.py's Wiring, has it; kind UNRESOLVED otherwise).
    KeyError for anything else (Sweep's checks say so first, with the list)."""
    if is_wiring_name(name):
        kind = wiring.kind_of(name) if wiring is not None and name in wiring.more_outputs else UNRESOLVED
        return _from_the_wiring(name, kind)
    if is_pulse_setting(name):
        setting = setting_of(name)
        return Control(name, words=f"the pulse's {setting}", what=f"the pulse's {setting}", unit=unit_of(setting),
                       short=name, column=column_of(name), kind="pulse", instrument="awg")
    if is_lockin_setting(name):
        setting = lockin_setting_of(name)
        words = f"the lock-in's {setting.replace('_', ' ')}"
        return Control(name, words=words, what=words, unit=SWEEPABLE[setting], short=name,
                       column=name.replace(".", "_"), kind="free", instrument="mfli")
    return CONTROLS[name]


def names_with(wait: str) -> list[str]:
    """The controls whose axis may take this wait ("pause" or "first_wait"), for messages."""
    return [name for name, control in CONTROLS.items() if wait in control.waits]
