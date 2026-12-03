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
"""

import datetime
import json
import os
from dataclasses import dataclass

from config.settings import magnet_settings, resolve_settings, settled_percent
from config.user_config import UserConfig
from config.wiring import resolve_wiring
from config.wiring_state import load_record, same_cabling
from core import ask
from engine.acquire import Demod, Temperature
from engine.confirmation import confirmation_text
from engine.preflight import preflight_queue
from engine.sweep import SHORT, TIME, UNITS, acquire_in_every
from pulses.settings import setting_of, unit_of

CHECK_VERSION = 3          # check_data's layout: raised whenever it changes, so a reader can tell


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
                start=None) -> Checked:
    """Everything written in main.py and my_setup/, checked; nothing is connected. ValueError for a setting that can't
    be understood (e.g. an unknown preset). start: where the gate and field are, e.g. {"V_g": 0.3} (default 0)."""
    queue = acquire_in_every(queue, acquire_always)
    active_wiring = resolve_wiring(wiring, dividers, amp_sensitivity)
    settings = resolve_settings([sweep.lockin for sweep in queue], lockin=lockin, lockin_presets=lockin_presets)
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


def _plain(value):
    """A value as plain JSON (numpy numbers as Python ones)."""
    return value.item() if hasattr(value, "item") else value


def _axis_text(axis) -> str:
    """What one axis sweeps, e.g. "V_g 0.4 to 0.6 V (101 values)", "t 0 to 600 s, every 2 s"."""
    name = SHORT.get(axis.control, axis.control)
    if axis.control == TIME:
        return f"{name} 0 to {axis.points()[-1]:g} s, every {axis.every:g} s"
    unit = UNITS.get(axis.control) or unit_of(setting_of(axis.control))
    values = list(axis.values)
    text = (f"{name} {values[0]:g} to {values[-1]:g} {unit} ({len(values)} values)" if len(values) > 1 else
            f"{name} = {values[0]:g} {unit}")
    return text + (", there and back" if axis.hysteretic else "") + (", zigzag" if axis.zigzag else "")


def _acquires(sweep, lockin: dict) -> list[str]:
    """What is saved at each point, e.g. ["lock-in: dI/dV, X, Y, R, phase", "T_mc (fridge)"]."""
    found = []
    for acquisition in sweep.acquisitions():
        if isinstance(acquisition, Demod):
            found.append(f"lock-in: {'I' if lockin['frequency'] == 0 else 'dI/dV'}, X, Y, R, phase")
        elif isinstance(acquisition, Temperature):
            found.append(f"{acquisition.reading} (fridge)")
        else:
            found.append(acquisition.describe())
    if sweep.field_axis() is not None:
        found.append("B as read back")
    return found


def _pulse_detail(pulse) -> str | None:
    """Everything worked out for a measurement's pulse, in a few lines (its shape step by step, the line, what the AWG
    plays): AwgPlan.describe(). A swept pulse: what is swept, then the first value's plan."""
    if pulse is None:
        return None
    if hasattr(pulse, "describe"):
        return pulse.describe()
    plans = list(getattr(pulse, "plans", {}).values())
    return f"Swept: {pulse.ranges()}. The first value:\n" + plans[0].describe() if plans else pulse.summary()


def check_data(checked: Checked, *, unattended: bool, unattended_answers: dict) -> dict:
    """The check as data (JSON-ready), from the same objects as check_text: what the panel's Plan tab shows."""
    measurements = []
    for number, (sweep, s, report) in enumerate(zip(checked.queue, checked.settings, checked.reports), start=1):
        pulse = report.swept or report.pulse
        values = s.values
        measurements.append({
            "number": number,
            "title": sweep.name,
            "name": sweep.dataset_name(),
            "sweeps": [_axis_text(axis) for axis in sweep.axes],                 # outer first
            "holds": [f"{SHORT[control]} = {value:g} {UNITS[control]}" for control, value in sweep.hold.items()],
            "events": [event.describe() for event in sorted(sweep.events, key=lambda e: e.time)],
            "acquires": _acquires(sweep, values),
            "points": int(report.points),
            "seconds": None if report.total_seconds is None else float(report.total_seconds),
            "seconds_by": {name: float(seconds) for name, seconds in report.seconds.items()},
            "instruments": sorted(report.instruments),
            "uses_lockin": bool(sweep.uses_mfli()),
            "lockin": {name: _plain(value) for name, value in values.items()},
            "changed": sorted(s.changed),
            "preset": s.preset,
            "settled": settled_percent(values["order"], values["settle"]),
            "pulse": pulse.summary() if pulse is not None else None,
            "pulse_detail": _pulse_detail(pulse),
            "ends": sweep.end_text(),
            "problems": list(report.problems),
            "warnings": list(report.warnings),
        })
    known = [m["seconds"] for m in measurements if m["seconds"] is not None]
    wiring = checked.wiring
    return {
        "version": CHECK_VERSION,
        "checked_at": datetime.datetime.now().isoformat(timespec="seconds"),
        "ok": checked.ok,
        "error": None,
        "wiring": wiring.describe(),
        "wiring_record": wiring_record_text(wiring),
        "setup": {"roles": {role: getattr(wiring, role).label for role in ("V_sd", "V_ac", "V_g")
                            if getattr(wiring, role) is not None},
                  "preset": wiring.preset,
                  "dividers": {output: float(divider) for output, divider in wiring.dividers.items()},
                  "amp_sensitivity": wiring.amp_sensitivity,
                  "reads_sigin": [m["number"] for m in measurements                 # (the preamp's sensitivity
                                  if m["uses_lockin"] and m["lockin"].get("input") == "sigin"]},  # scales their data)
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
