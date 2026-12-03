"""
What the Plan tab shows, worked out from the check's data (gui/plan_check.py, engine/check.py's check_data), in
plain Python: gui/window.py only puts it on screen. (So it can be tested without a window.)

    watched_files()               main.py and my_setup/*.py: the files the Plan follows
    summary(data, now)            one line: measurements, duration, finish time, instruments, problems
    rows(data)                    the table: one Row per measurement
    setup_lines(data)             the setup to check before starting: wiring, dividers, the preamp's sensitivity
    read_result(...)              what a finished check gave: its data, or why it failed
    banner(holder_info, mtimes)   the line shown while a run is going (None: no run)
"""

import datetime
import glob
import json
import os
from dataclasses import dataclass, field

from core.utils import duration_text

SCRIPTS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

COLUMNS = ["#", "measurement", "sweeps", "holds", "acquires", "points", "duration", "frequency", "excitation",
           "time constant", "filter order", "settling", "pulse", "ends at", "check"]
HEADERS = {"sweeps": "sweeps\n(outer x inner)", "holds": "holds", "acquires": "acquires\n(at each point)",
           "frequency": "lock-in\nfrequency", "excitation": "lock-in excitation\n(at the device)",
           "time constant": "lock-in filter\ntime constant", "filter order": "lock-in filter\norder",
           "settling": "lock-in settling\nper point"}
# The lock-in setting behind each lock-in column (a changed one is marked *, as on the confirmation screen)
SETTING_OF = {"frequency": "frequency", "excitation": "amplitude", "time constant": "time_constant",
              "filter order": "order", "settling": "settle"}


def watched_files() -> list[str]:
    """main.py and every .py in my_setup/ (looked for again each time, so a new file is followed too)."""
    return [os.path.join(SCRIPTS, "main.py")] + sorted(glob.glob(os.path.join(SCRIPTS, "my_setup", "*.py")))


@dataclass
class Row:
    cells: dict                                   # column -> text
    changed: set = field(default_factory=set)     # the columns whose setting changed from the measurement before
    tips: dict = field(default_factory=dict)      # column -> more, shown under hover
    problems: list = field(default_factory=list)
    warnings: list = field(default_factory=list)


def _check_cell(problems: list, warnings: list) -> str:
    parts = []
    if problems:
        parts.append(f"{len(problems)} problem{'s' if len(problems) != 1 else ''}")
    if warnings:
        parts.append(f"{len(warnings)} warning{'s' if len(warnings) != 1 else ''}")
    return ", ".join(parts) or "OK"


def rows(data: dict) -> list[Row]:
    table = []
    for m in data.get("measurements", []):
        v, changed = m["lockin"], set(m["changed"])
        cells = {"#": str(m["number"]), "measurement": m["title"], "sweeps": " x ".join(m["sweeps"]),
                 "holds": ", ".join(m["holds"]) + (f" (+{len(m['events'])} event{'s' if len(m['events']) != 1 else ''})"
                                                   if m["events"] else ""),
                 "acquires": "; ".join(m["acquires"]), "points": str(m["points"]),
                 "duration": duration_text(m["seconds"]) if m["seconds"] is not None else "not estimated"}
        if m["uses_lockin"]:
            dc = v["frequency"] == 0
            cells.update({"frequency": "DC" if dc else f"{v['frequency']:g} Hz",
                          "excitation": "-" if dc else f"{v['amplitude'] * 1e6:g} uV",
                          "time constant": f"{v['time_constant']:g} s", "filter order": str(v["order"]),
                          "settling": f"{v['settle']:g} tc ({m['settled']})"})
        else:
            cells.update({column: "-" for column in SETTING_OF})
        cells["pulse"] = m["pulse"] or ""
        cells["ends at"] = m.get("ends") or "-"
        cells["check"] = _check_cell(m["problems"], m["warnings"])
        row = Row(cells=cells, problems=list(m["problems"]), warnings=list(m["warnings"]),
                  changed={column for column, setting in SETTING_OF.items() if setting in changed and m["uses_lockin"]})
        row.tips["measurement"] = f"Dataset name: {m['name']}"
        row.tips["sweeps"] = "\n".join(m["sweeps"])
        if m["events"]:
            row.tips["holds"] = "Events (on the time axis): " + "; ".join(m["events"])
        if not m["uses_lockin"]:
            row.tips.update({column: "This measurement doesn't use the lock-in (its settings carry on to the next)"
                             for column in SETTING_OF})
        others = sorted(set(m["changed"]) - set(SETTING_OF.values()))
        if others:
            row.tips["settling"] = "Also changed: " + ", ".join(f"{name} {v[name]!r}" for name in others)
        if m["preset"]:
            row.tips["frequency"] = f"preset {m['preset']}"
        if m["pulse"]:
            row.tips["pulse"] = m.get("pulse_detail") or m["pulse"]
        if not m.get("ends"):
            row.tips["ends at"] = "end gives nothing: the controls are left as they are"
        if m["seconds_by"]:
            row.tips["duration"] = "\n".join(f"{name}: {duration_text(seconds)}"
                                             for name, seconds in m["seconds_by"].items() if seconds >= 0.5)
        if row.problems or row.warnings:
            row.tips["check"] = "\n".join([f"PROBLEM: {p}" for p in row.problems] + [f"WARNING: {w}" for w in row.warnings])
        table.append(row)
    return table


def summary(data: dict, now: datetime.datetime) -> str:
    """e.g. "3 measurements, about 2 h 10 min (finishing around Thu 03:10 at the earliest); instruments: mfli. No
    problems." """
    if data.get("error"):
        return f"The settings can't be used: {data['error']}"
    n = len(data["measurements"])
    if not n:
        return "The queue is empty."
    total = data["total_seconds"]
    finish = (now + datetime.timedelta(seconds=total)).strftime("%a %H:%M")
    duration = (f"about {duration_text(total)} (finishing around {finish} at the earliest, if started now)"
                if data["all_estimated"] else f"about {duration_text(total)}, not counting those with problems")
    problems = data["problems"]
    verdict = ("No problems." if not problems else
               f"{problems} problem{'s' if problems != 1 else ''}: nothing will run until "
               f"{'it is' if problems == 1 else 'they are'} fixed.")
    return (f"{n} measurement{'s' if n != 1 else ''}, {data['points']} points, {duration}. Instruments: "
            f"{', '.join(data['instruments']) or 'none'}. {verdict}")


def setup_lines(data: dict) -> list[tuple[str, str, bool]]:
    """The setup to check before starting, as (label, text, whether it is worth a second look): the wiring, the
    dividers, the current preamp's sensitivity (a wrong one scales the data wrongly), the wiring record."""
    setup = data.get("setup")
    if not setup:
        return []
    roles = ", ".join(f"{role} = {output}" for role, output in setup["roles"].items())
    roles += f"   (preset '{setup['preset']}')" if setup["preset"] else "   (written out in my_setup/device.py)"
    dividers = ", ".join(f"{output} {divider:g}" for output, divider in setup["dividers"].items())
    readers = setup["reads_sigin"]
    if readers:
        which = (f"measurement{'s' if len(readers) != 1 else ''} {', '.join(map(str, readers))} read{'s' if len(readers) == 1 else ''} "
                 f"the current through it (sigin)")
        sensitivity = (f"{setup['amp_sensitivity']:g} A/V" if setup["amp_sensitivity"] is not None else "NOT SET")
        preamp = (f"{sensitivity}   ({which}: it must match the gain set on the preamp, or every current and "
                  f"dI/dV is scaled wrongly. amp_sensitivity in my_setup/device.py)")
    else:
        preamp = "not used: no measurement reads sigin (the lock-in reads its current input, currin)"
    return [("Wiring", roles, True),
            ("Dividers", f"{dividers}   (V at the output / V at the device)", True),
            ("Current preamp", preamp, bool(readers)),
            ("On this PC", data["wiring_record"], data["wiring_record"].startswith("CHANGED"))]


def read_result(code: int, out_path: str, errors: str, timed_out: bool, timeout_s: float, version: int):
    """What a finished check (gui/plan_check.py) gave: ("data", the check's data) or ("failure", why, as text).
    Its file is read once and deleted, so an old result can never be shown as a new one."""
    data = None
    if code == 0 and os.path.exists(out_path):
        try:
            with open(out_path, encoding="utf-8") as f:
                data = json.load(f)
        except (OSError, ValueError) as e:
            errors += f"\nThe check's result couldn't be read: {e}"
    try:
        os.remove(out_path)
    except OSError:
        pass
    if timed_out:
        return "failure", f"The check took more than {timeout_s:g} s and was stopped.\n\n{errors}".strip()
    if data is None:
        return "failure", errors.strip() or f"The check stopped (exit code {code}) without saying why."
    if data.get("version") != version:
        return "failure", (f"The check's result is from a different version of the code ({data.get('version')}; "
                           f"this panel reads {version}): restart the panel.")
    return "data", data


def banner(holder_info, mtimes: dict) -> str | None:
    """While a run is going (holder_info: core/run_lock.holder()), the line above the Plan; None if none is.
    mtimes: {file: modification time} of the watched files."""
    if not holder_info or holder_info.get("state") != "running":
        return None
    by = f" by {holder_info['operator']}" if holder_info.get("operator") else ""
    text = (f"A run is in progress: {holder_info.get('program', 'a program')}, started {holder_info.get('started', '?')}"
            f"{by}. This tab shows your files as they are now, NOT what it is running.")
    try:
        started = datetime.datetime.strptime(holder_info.get("started", ""), "%Y-%m-%d %H:%M:%S").timestamp()
    except ValueError:
        return text
    inside = os.path.normcase(SCRIPTS) + os.sep          # (the project's files: not e.g. the wiring record)
    changed = sorted(os.path.relpath(path, SCRIPTS) for path, mtime in mtimes.items()
                     if mtime is not None and mtime > started and os.path.normcase(path).startswith(inside))
    if changed:
        text += f" Changed since it started: {', '.join(changed)}."
    return text


def why_no_start(simulated: bool, holder_info, checking: bool, data, can_open_console: bool,
                 opened_at: str | None = None) -> str | None:
    """Why a Start button (python main.py, or with --simulate) can't be used now; None: it can.
    holder_info: the lock of the instruments it would use (core/run_lock.holder(): the real ones, or the simulated
    lab's); checking: a check is running, or a file was saved since the last one; data: the last check's data (None:
    it failed, or there is none yet); opened_at: "hh:mm:ss" if this panel opened that run and it hasn't started yet.
    The run checks everything again itself, and refuses if the instruments are in use."""
    command = "python main.py" + (" --simulate" if simulated else "")
    if not can_open_console:
        return f"This panel can only open a console window on Windows: run  {command}  in a terminal."
    if holder_info is not None and holder_info.get("state") == "running":
        return (f"Not while {holder_info.get('program', 'another program')} is using the "
                f"{'simulated ' if simulated else ''}instruments.")
    if opened_at is not None:
        return f"{command} was opened at {opened_at}: it shows in the Run tab once it has started."
    if checking:
        return "Wait for the check of your latest save."
    if data is None:
        return "The files can't be checked (see above): fix them first."
    if not data.get("passes_command_line"):          # (gui/plan_check.passes_command_line)
        return ("This main.py is older than the code: its last line doesn't pass on what is typed after python main.py "
                "(command_line=sys.argv[1:], as in the repository's main.py), so it would ignore --simulate. Start it "
                "in a terminal, or bring main.py up to date.")
    if data.get("error") or data.get("problems"):
        return "The check found problems: nothing would run until they are fixed."
    if not data.get("measurements"):
        return "The queue is empty."
    return None
