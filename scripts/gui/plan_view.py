"""
What the Plan tab shows, worked out from the check's data (gui/plan_check.py, engine/check.py's check_data), in
plain Python: gui/window.py only puts it on screen. (So it can be tested without a window.)

    watched_files()               main.py and my_setup/*.py: the files the Plan follows
    summary(data, now)            one line: measurements, duration, finish time, instruments, problems
    columns(data)                 the table's columns for this check
    rows(data)                    the table: one Row per measurement
    setup_lines(data)             the setup to check before starting (e.g. the MFLI's wiring, the preamp's sensitivity)
    read_result(...)              what a finished check gave: its data, or why it failed
    banner(holder_info, mtimes)   the line shown while a run is going (None: no run)

Nothing here names an instrument. The table's columns are the parts of a description (what a measurement sweeps,
holds, acquires, what plays during it, where it leaves its controls...), plus a group of columns for each
instrument whose settings the check gives (engine/check.py: "groups", e.g. the lock-in's), only when the queue uses
it. So a queue that doesn't use the lock-in shows no lock-in columns, and a new instrument needs nothing new here.
"""

import datetime
import glob
import json
import os
from dataclasses import dataclass, field

from core.utils import duration_text

SCRIPTS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


@dataclass(frozen=True)
class Column:
    key: str            # a part of the description (e.g. "sweeps"), or "<instrument group>/<setting>" (e.g. "lock-in/order")
    header: str
    tip: str = ""       # under hover on the header


# The parts of a description, before and after the instruments' own columns
BEFORE = [
    Column("#", "#"),
    Column("measurement", "measurement", "Its name in the queue. Hover a cell for its full dataset name."),
    Column("sweeps", "sweeps\n(outer x inner)", "The controls swept, outer axis first, with their range and number of "
                                                "values. None: a one-off reading (everything acquired once)."),
    Column("holds", "holds", "The controls held at one value for the whole measurement (events on a time axis change "
                             "them)."),
    Column("acquires", "acquires\n(at each point)", "What is read and saved at each point."),
    Column("points", "points"),
    Column("duration", "duration", "Only the predictable waits: lock-in settling, voltage and magnet ramps, pauses, the "
                                   "AWG, and the minimum stable time at each temperature. NOT the time the fridge takes "
                                   "to reach each temperature, nor talking to the instruments. Hover a cell for where "
                                   "the time goes."),
]
AFTER = [
    Column("during", "during\n(e.g. a pulse)", "What plays during this measurement besides the sweep, only during it: so "
                                               "far an AWG pulse. Hover a cell for all of it (a pulse: its shape step by "
                                               "step, the line, what the AWG plays)."),
    Column("ends at", "ends at", "Where the measurement leaves its controls (its end). The gate goes there however it "
                                 "ends; the field and the fridge only if it completes (after a stop, the magnet holds "
                                 "where it is and the heater is left as it is). The bias always ends at 0 V with its "
                                 "output off."),
    Column("check", "check", "Problems stop the queue from starting; warnings don't. Hover a cell for them; the full "
                             "check is below."),
]


def watched_files() -> list[str]:
    """main.py and every .py in my_setup/ (looked for again each time, so a new file is followed too)."""
    return [os.path.join(SCRIPTS, "main.py")] + sorted(glob.glob(os.path.join(SCRIPTS, "my_setup", "*.py")))


def _instrument_columns(data: dict) -> dict[str, list[Column]]:
    """{group name: its columns}, for every instrument group any measurement has, in the order they first appear."""
    found: dict[str, list[Column]] = {}
    for m in data.get("measurements", []):
        for group in m.get("groups", []):
            known = found.setdefault(group["name"], [])
            for item in group["columns"]:
                key = f"{group['name']}/{item['key']}"
                if all(column.key != key for column in known):
                    known.append(Column(key, item["header"], item.get("header_tip", "")))
    return found


def columns(data: dict) -> list[Column]:
    """The table's columns: the description's parts, with each instrument's group between the duration and what plays
    during the measurement."""
    return BEFORE + [column for group in _instrument_columns(data).values() for column in group] + AFTER


@dataclass
class Row:
    cells: dict                                   # column key -> text
    changed: set = field(default_factory=set)     # the columns whose setting changed from the measurement before
    tips: dict = field(default_factory=dict)      # column key -> more, shown under hover
    problems: list = field(default_factory=list)
    warnings: list = field(default_factory=list)


def _check_cell(problems: list, warnings: list) -> str:
    parts = []
    if problems:
        parts.append(f"{len(problems)} problem{'s' if len(problems) != 1 else ''}")
    if warnings:
        parts.append(f"{len(warnings)} warning{'s' if len(warnings) != 1 else ''}")
    return ", ".join(parts) or "OK"


def _fill_groups(row: Row, m: dict, groups: dict[str, list[Column]], absent: dict[str, str]) -> None:
    """The instrument groups' cells of one row: its own settings, or "-" for an instrument it doesn't use."""
    present = {group["name"]: {item["key"]: item for item in group["columns"]} for group in m.get("groups", [])}
    for name, group_columns in groups.items():
        items = present.get(name)
        for column in group_columns:
            item = items.get(column.key.split("/", 1)[1]) if items is not None else None
            if item is None:
                row.cells[column.key] = "-"
                row.tips[column.key] = absent.get(name) or f"This measurement doesn't use the {name}."
                continue
            row.cells[column.key] = item["text"]
            if item.get("changed"):
                row.changed.add(column.key)
            if item.get("tip"):
                row.tips[column.key] = item["tip"]


def rows(data: dict) -> list[Row]:
    groups = _instrument_columns(data)
    absent = {group["name"]: group.get("absent", "") for m in data.get("measurements", [])
              for group in m.get("groups", [])}
    table = []
    for m in data.get("measurements", []):
        events = len(m["events"])
        during = m.get("during", [])
        row = Row(cells={"#": str(m["number"]), "measurement": m["title"],
                         "sweeps": " x ".join(m["sweeps"]) or "none (a one-off reading)",
                         "holds": ", ".join(m["holds"]) + (f" (+{events} event{'s' if events != 1 else ''})"
                                                           if events else ""),
                         "acquires": "; ".join(m["acquires"]), "points": str(m["points"]),
                         "duration": duration_text(m["seconds"]) if m["seconds"] is not None else "not estimated",
                         "during": "; ".join(item["text"] for item in during),
                         "ends at": m.get("ends") or "-",
                         "check": _check_cell(m["problems"], m["warnings"])},
                  problems=list(m["problems"]), warnings=list(m["warnings"]))
        _fill_groups(row, m, groups, absent)
        row.tips["measurement"] = f"Dataset name: {m['name']}"
        row.tips["sweeps"] = "\n".join(m["sweeps"])
        if events:
            row.tips["holds"] = "Events (on the time axis): " + "; ".join(m["events"])
        if during:
            row.tips["during"] = "\n\n".join(item.get("detail") or item["text"] for item in during)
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
    """The setup to check before starting, as (label, text, whether it is worth a second look), for the instruments
    the queue uses (engine/check.py: "setup"; e.g. the MFLI's wiring, dividers and the preamp's sensitivity)."""
    return [(line["label"], line["text"], bool(line["important"])) for line in data.get("setup", [])]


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
