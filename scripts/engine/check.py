"""
Checking a queue WITHOUT connecting anything: step 1 of  python main.py, and all of  python main.py --check.

    checked = check_queue(queue=..., wiring=..., ...)   # the settings as written; ValueError if one can't be understood
    checked.ok, checked.reports, checked.settings ...   # the pre-flight reports (engine/preflight.py), the lock-in settings
    check_text(checked, ...)                            # what  python main.py --check  prints
    check_data(checked, ...)                            # the same, as data: python main.py --check --json FILE (the
                                                        # panel's Plan tab shows this)

--check needs no database_path, takes no lock (core/run_lock.py: a queue can be checked while another runs), writes
no log file and connects nothing. Its durations assume the gate and the field start at 0 V and 0 T: a real run
works them out again from where they are, once connected.

check_data follows the parts of a description, not particular instruments, so the panel shows any kind of
measurement the same way: for each measurement, what it sweeps, holds, acquires, what plays during it (a pulse),
where it leaves its controls, its points and duration; then each instrument's settings as a group of columns
("groups", only for the instruments it uses: so far the lock-in's, config/settings.panel_group); and for the queue,
the setup to check before starting ("setup", lines for the instruments it uses: so far the MFLI's wiring). A new
instrument adds its group and its setup lines here; the panel needs nothing new.
"""

import datetime
import json
import os
from dataclasses import dataclass

from config.settings import magnet_settings, panel_group, resolve_settings
from config.user_config import UserConfig
from config.wiring import check_output_settings, resolve_wiring
from config.wiring_state import load_record, same_cabling
from core import ask
from engine.acquire import Demod, Temperature
from engine.confirmation import confirmation_text
from engine.controls import CONTROLS, TIME, declared
from engine.preflight import preflight_queue
from engine.sweep import acquire_in_every

CHECK_VERSION = 4          # check_data's layout: raised whenever it changes, so a reader can tell


@dataclass
class Checked:
    queue: list            # the measurements, each also acquiring acquire_always
    wiring: object         # config/wiring.py's Wiring
    settings: list         # config/settings.py's Settings, one per measurement
    magnet: object         # config/mips_config.py's MiPSConfig
    configs: list          # UserConfig, one per measurement
    reports: list          # engine/preflight.py's Preflight, one per measurement

    @property
    def ok(self) -> bool:
        return all(report.ok for report in self.reports)


def check_queue(*, queue, acquire_always, wiring, dividers, amp_sensitivity, lockin, lockin_presets, magnet_setup,
                unattended_answers, voltage_steps, device_limits, pulses, awg_lines, temperature_settle,
                more_outputs=None, start=None) -> Checked:
    """Everything written in main.py and my_setup/, checked; nothing is connected. ValueError for a setting that can't
    be understood (e.g. an unknown preset). more_outputs: the outputs by name in my_setup/device.py (None: none, as
    from a main.py older than them). start: where the gate and field are, e.g. {"V_g": 0.3} (default 0)."""
    queue = acquire_in_every(queue, acquire_always)
    active_wiring = resolve_wiring(wiring, dividers, amp_sensitivity, more_outputs)
    check_output_settings(active_wiring, voltage_steps, device_limits)     # (the steps and limits given by name)
    settings = resolve_settings([sweep.lockin for sweep in queue], lockin=lockin, lockin_presets=lockin_presets,
                                swept=[sweep.lockin_axes() for sweep in queue])   # (each starts at its axes' first values)
    magnet = magnet_settings(magnet_setup)
    ask.check_answers(unattended_answers)
    configs = [UserConfig(mfli=s.config, mips=magnet) for s in settings]
    reports = preflight_queue(queue, wiring=active_wiring, config=configs, voltage_steps=voltage_steps,
                              device_limits=device_limits, start=start, pulses=pulses, awg_lines=awg_lines,
                              temperature_settle=temperature_settle)
    return Checked(queue, active_wiring, settings, magnet, configs, reports)


def wiring_record_text(wiring) -> str:
    """Whether `wiring` matches the wiring last confirmed on this PC (config/wiring_state.py)."""
    record, reason = load_record()
    if record is None:
        return f"{reason}: you will be asked to confirm it when the queue starts"
    if same_cabling(record.wiring, wiring):
        return f"matches the wiring confirmed on this PC on {record.confirmed}"
    return (f"CHANGED since the wiring confirmed on {record.confirmed} ({record.wiring.describe()}): when the queue "
            f"starts, the outputs involved are made safe and you are asked to re-cable")


START_NOTE = "  Durations assume the gate and field start at 0 V and 0 T (a real run works them out from where they are)."


def check_text(checked: Checked, *, unattended: bool, unattended_answers: dict) -> str:
    """What  python main.py --check  prints: the confirmation screen, without connecting anything."""
    names = [sweep.dataset_name() for sweep in checked.queue]
    return confirmation_text(wiring=checked.wiring, magnet=checked.magnet, names=names, settings=checked.settings,
                             reports=checked.reports, unattended=unattended, unattended_answers=unattended_answers,
                             title="QUEUE CHECK (nothing connected)",
                             extra=[f"  Wiring on this PC: {wiring_record_text(checked.wiring)}"]) + "\n" + START_NOTE


def _axis_text(axis) -> str:
    """What one axis sweeps, e.g. "V_g 0.4 to 0.6 V (101 values)", "t 0 to 600 s, every 2 s"."""
    control = declared(axis.control)
    name, unit = control.short, f" {control.unit}" if control.unit else ""     # (e.g. lockin.order has no unit)
    if axis.control == TIME:
        return f"{name} 0 to {axis.points()[-1]:g} s, every {axis.every:g} s"
    values = list(axis.values)
    text = (f"{name} {values[0]:g} to {values[-1]:g}{unit} ({len(values)} values)" if len(values) > 1 else
            f"{name} = {values[0]:g}{unit}")
    return text + (", there and back" if axis.hysteretic else "") + (", zigzag" if axis.zigzag else "")


def _acquires(sweep, frequency: float) -> list[str]:
    """What is saved at each point, e.g. ["lock-in: dI/dV, X, Y, R, phase", "T_mc (fridge)"]. frequency: the lock-in's,
    as the measurement starts (0: DC, the current)."""
    found = []
    for acquisition in sweep.acquisitions():
        if isinstance(acquisition, Demod):
            found.append(f"lock-in: {'I' if frequency == 0 else 'dI/dV'}, X, Y, R, phase")
        elif isinstance(acquisition, Temperature):
            found.append(f"{acquisition.reading} (fridge)")
        else:
            found.append(acquisition.describe())
    if sweep.field_axis() is not None:
        found.append("B as read back")
    return found


def _pulse_detail(pulse) -> str:
    """Everything worked out for a pulse, in a few lines (its shape step by step, the line, what the AWG plays):
    AwgPlan.describe(). A swept pulse: what is swept, then the first value's plan."""
    if hasattr(pulse, "describe"):
        return pulse.describe()
    plans = list(getattr(pulse, "plans", {}).values())
    return (f"Swept: {pulse.ranges()}. The first value:\n" + plans[0].describe()) if plans else pulse.summary()


def _during(report) -> list[dict]:
    """What plays during the measurement besides the sweep, each as one line ("text") and in full ("detail"). So far
    its AWG pulse, if it has one."""
    pulse = report.swept or report.pulse
    return [] if pulse is None else [{"text": f"pulse {pulse.summary()}", "detail": _pulse_detail(pulse)}]


def _groups(sweep, settings) -> list[dict]:
    """The settings of each instrument this measurement uses, as the Plan tab's columns (one group per instrument; see
    config/settings.panel_group for the layout). So far the lock-in's, whenever the MFLI is used."""
    return [panel_group(settings)] if sweep.uses_mfli() else []


def _setup(checked: Checked) -> list[dict]:
    """The setup to check before starting (the Plan tab's Setup box), as lines {"label", "text", "important"}, for the
    instruments the queue uses. So far the MFLI's: what each of its outputs is, the dividers, the current preamp's
    sensitivity (a wrong one scales every current wrongly), and the wiring record on this PC."""
    uses = [report.sweep.uses_mfli() for report in checked.reports]
    if not any(uses):
        return []
    wiring = checked.wiring
    roles = ", ".join(f"{role} = {getattr(wiring, role).label}" for role in ("V_sd", "V_ac", "V_g")
                      if getattr(wiring, role) is not None)
    roles += f"   (preset '{wiring.preset}')" if wiring.preset else "   (written out in my_setup/device.py)"
    dividers = ", ".join(f"{output} {float(divider):g}" for output, divider in wiring.dividers.items())
    readers = [number for number, (s, used) in enumerate(zip(checked.settings, uses), start=1)
               if used and s.values.get("input") == "sigin"]
    if readers:
        which = (f"measurement{'s' if len(readers) != 1 else ''} {', '.join(map(str, readers))} "
                 f"read{'s' if len(readers) == 1 else ''} the current through it (sigin)")
        sensitivity = f"{wiring.amp_sensitivity:g} A/V" if wiring.amp_sensitivity is not None else "NOT SET"
        preamp = (f"{sensitivity}   ({which}: it must match the gain set on the preamp, or every current and dI/dV is "
                  f"scaled wrongly. amp_sensitivity in my_setup/device.py)")
    else:
        preamp = "not used: no measurement reads sigin (the lock-in reads its current input, currin)"
    record = wiring_record_text(wiring)
    return [{"label": "Wiring", "text": roles, "important": True},
            {"label": "Dividers", "text": f"{dividers}   (V at the output / V at the device)", "important": True},
            {"label": "Current preamp", "text": preamp, "important": bool(readers)},
            {"label": "On this PC", "text": record, "important": record.startswith("CHANGED")}]


def check_data(checked: Checked, *, unattended: bool, unattended_answers: dict) -> dict:
    """The check as data (JSON-ready), from the same objects as check_text: what the panel's Plan tab shows (see the
    module docstring for its layout)."""
    measurements = []
    for number, (sweep, s, report) in enumerate(zip(checked.queue, checked.settings, checked.reports), start=1):
        measurements.append({
            "number": number,
            "title": sweep.name,
            "name": sweep.dataset_name(),
            "sweeps": [_axis_text(axis) for axis in sweep.axes],                 # outer first
            "holds": [f"{CONTROLS[name].short} = {value:g} {CONTROLS[name].unit}" for name, value in sweep.hold.items()],
            "events": [event.describe() for event in sorted(sweep.events, key=lambda e: e.time)],
            "acquires": _acquires(sweep, s.config.oscillator.frequency),
            "during": _during(report),
            "ends": sweep.end_text(),
            "points": int(report.points),
            "seconds": None if report.total_seconds is None else float(report.total_seconds),
            "seconds_by": {name: float(seconds) for name, seconds in report.seconds.items()},
            "instruments": sorted(report.instruments),
            "groups": _groups(sweep, s),
            "problems": list(report.problems),
            "warnings": list(report.warnings),
        })
    known = [m["seconds"] for m in measurements if m["seconds"] is not None]
    return {
        "version": CHECK_VERSION,
        "checked_at": datetime.datetime.now().isoformat(timespec="seconds"),
        "ok": checked.ok,
        "error": None,
        "setup": _setup(checked),
        "unattended": bool(unattended),
        "unattended_answers": dict(unattended_answers or {}),
        "total_seconds": float(sum(known)),
        "all_estimated": len(known) == len(measurements),
        "points": sum(m["points"] for m in measurements),
        "instruments": sorted(set().union(*(report.instruments for report in checked.reports))),
        "problems": sum(len(m["problems"]) for m in measurements),
        "warnings": sum(len(m["warnings"]) for m in measurements),
        "measurements": measurements,
        "text": check_text(checked, unattended=unattended, unattended_answers=unattended_answers),
    }


def error_data(message: str) -> dict:
    """check_data's layout when the settings couldn't be understood."""
    return {"version": CHECK_VERSION, "checked_at": datetime.datetime.now().isoformat(timespec="seconds"),
            "ok": False, "error": message, "measurements": [], "text": message}


def write_json(path, data: dict) -> None:
    """Write `data` to `path`, whole or not at all (a reader never sees half a file). Nothing if path is None."""
    if not path:
        return
    with open(path + ".part", "w", encoding="utf-8") as f:
        json.dump(data, f, indent=1)
    os.replace(path + ".part", path)
