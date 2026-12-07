"""
The wiring last CONFIRMED on this PC (how the MFLI outputs were actually cabled).

Kept outside the project folder, in the Windows user folder of the PC:
    %LOCALAPPDATA%\\lab_scripts_fridge\\last_wiring.yaml
so copying the project folder (e.g. as a zip from a laptop) can never carry another computer's record
across. It is also tagged with the computer's name: a record made elsewhere is treated as "unknown".

It is written by the program after the cabling has been confirmed. Nobody should need to edit it.
(Set the environment variable LAB_SCRIPTS_STATE_DIR to keep it somewhere else, e.g. for testing.)
"""

import datetime
import logging
import os
import socket
from typing import Optional

import yaml

from config.wiring import OUTPUT_NAMES, Wiring, resolve_wiring


def state_folder() -> str:
    """This PC's own folder for what the code keeps between runs (the wiring record, core/run_lock.py's lock file):
    %LOCALAPPDATA%\\lab_scripts_fridge, never the project folder; LAB_SCRIPTS_STATE_DIR to keep it elsewhere."""
    return os.environ.get("LAB_SCRIPTS_STATE_DIR") or os.path.join(
        os.environ.get("LOCALAPPDATA") or os.path.expanduser("~"), "lab_scripts_fridge")


def state_file() -> str:
    return os.path.join(state_folder(), "last_wiring.yaml")


def this_computer() -> str:
    return socket.gethostname()


class WiringRecord:
    """The last confirmed wiring on this PC, with the ramp settings in use at the time."""

    def __init__(self, wiring: Wiring, voltage_steps: dict, confirmed: str, computer: str):
        self.wiring, self.voltage_steps, self.confirmed, self.computer = wiring, voltage_steps, confirmed, computer


def load_record() -> tuple[Optional[WiringRecord], str]:
    """
    Returns (record, reason). record is None if there is no usable record for THIS computer, and
    `reason` then says why (no file yet / made on another computer / unreadable).
    """
    path = state_file()
    if not os.path.exists(path):
        return None, "no record of the wiring on this PC yet"
    try:
        with open(path, "r") as f:
            data = yaml.safe_load(f) or {}
        if data.get("computer") != this_computer():
            return None, f"the saved record was made on another computer ({data.get('computer')!r})"
        # (a record written before more_outputs existed has none)
        wiring = resolve_wiring(data["roles"], data["dividers"], more_outputs=data.get("more_outputs"))
        wiring.preset = data.get("preset")
        return WiringRecord(wiring, data.get("voltage_steps") or {}, str(data.get("confirmed", "?")),
                            data["computer"]), ""
    except Exception as e:
        logging.warning(f"Could not read the wiring record {path} ({type(e).__name__}: {e}).")
        return None, "the saved record could not be read"


def save_record(wiring: Wiring, voltage_steps: dict, confirmed: Optional[str] = None) -> None:
    """Save `wiring` as the confirmed wiring on this PC. `confirmed` defaults to now."""
    path = state_file()
    os.makedirs(os.path.dirname(path), exist_ok=True)
    data = {
        "computer": this_computer(),
        "confirmed": confirmed or datetime.datetime.now().strftime("%Y-%m-%d %H:%M"),
        "roles": {r: getattr(wiring, r).label for r in ("V_sd", "V_ac", "V_g") if getattr(wiring, r) is not None},
        "more_outputs": {name: {"kind": out.kind, "output": out.route.label}       # (in the wiring's order)
                         for name, out in wiring.more_outputs.items()},
        "dividers": dict(wiring.dividers),
        "preset": wiring.preset,
        "voltage_steps": {k: float(v) for k, v in voltage_steps.items()},
    }
    with open(path, "w") as f:
        f.write("# Written by lab_scripts_fridge: the MFLI wiring last confirmed on this PC. Do not edit.\n")
        yaml.safe_dump(data, f, default_flow_style=False, sort_keys=False)


def output_roles(wiring: Optional[Wiring]) -> dict[str, list[str]]:
    """Which roles and named outputs each MFLI output carries, e.g. {"sigout": ["V_sd", "V_ac"], "aux0": ["V_g"],
    "aux2": ["V_h"], ...}."""
    roles = {name: [] for name in OUTPUT_NAMES}
    if wiring is None:
        return roles
    for role in ("V_sd", "V_ac", "V_g"):
        route = getattr(wiring, role)
        if route is not None:
            for out in route.driven_outputs:
                roles[out].append(role)
    for name, named in wiring.more_outputs.items():
        for out in named.route.driven_outputs:
            roles[out].append(name)
    return roles


def output_kinds(wiring: Optional[Wiring]) -> dict[str, set]:
    """What each MFLI output carries, by kind: {"sigout": {"bias"}, "aux0": {"gate"}, "aux2": {"bias"}, ...}. (V_ac,
    the excitation, has no kind: a Signal Output carrying only the AC has none.)"""
    kinds = {name: set() for name in OUTPUT_NAMES}
    if wiring is None:
        return kinds
    for out, names in output_roles(wiring).items():
        kinds[out] = {wiring.kind_of(name) for name in names} - {None}
    return kinds


def same_cabling(a: Optional[Wiring], b: Optional[Wiring]) -> bool:
    """True if both wirings put the same roles and named outputs on the same outputs, each of the same kind, with the
    same dividers where it matters. (The order of more_outputs alone isn't a re-cable.)"""
    if a is None or b is None:
        return False
    if output_roles(a) != output_roles(b):
        return False
    for role in ("V_sd", "V_ac", "V_g"):
        ra, rb = getattr(a, role), getattr(b, role)
        if (ra is None) != (rb is None):
            return False
        if ra is not None and (ra.label != rb.label or a.divider(role) != b.divider(role)):
            return False
    for name, named in a.more_outputs.items():          # (the same names on the same outputs: output_roles)
        if named.kind != b.more_outputs[name].kind or a.divider(name) != b.divider(name):
            return False
    return True
