"""
What the Run and Log tabs show, worked out in plain Python from a run's status file (core/status.py) and the run
lock (core/run_lock.py): gui/window.py only puts it on screen. (So it can be tested without a window.)

    sources()                     where runs are looked for: this PC's own folder, and the simulated lab's
    look(sources)                 what is going on: a Situation (the run to show, and what to say about it)
    queue_rows(status), value_rows(status, now)     the Run tab's two tables
    LogReader(path)               the Log tab: only the new lines each time, filtered as the console is

Which run: a status belongs to the program holding the lock only if its process is that program's. So:
  - the lock held by the run that wrote the status: it is running;
  - the lock held by another program (e.g. make_safe.py, which writes no status): that program is using the
    instruments, and no queue is shown as running;
  - the lock still held by the run that wrote the status, but the status "ended": the run has just finished and is
    freeing the lock: it is shown as ended (not as "another program", which lost the answer to a command sent just
    before the end);
  - the lock free, and the status not "ended": that run ended WITHOUT finishing (a crash, its window closed): its
    last known state is shown, with a warning;
  - the lock free, the status "ended": the last run, as it ended.
A real run is shown before a simulated one; otherwise the more recent.
"""

import datetime
import os
import re
from dataclasses import dataclass
from typing import Optional

from core import status as status_module
from core.status import STATUS_VERSION
from core.utils import duration_text

STALE_S = 15.0         # a running run that hasn't rewritten its status for this long is said to be quiet


def sources() -> list[tuple[str, str]]:
    """(label, folder): this PC's own folder, and the simulated lab's (python main.py --simulate)."""
    from config.wiring_state import state_folder
    from simulated.lab import FOLDER
    return [("real", state_folder()), ("simulated", FOLDER)]


read_status = status_module.read_status          # (core/status.py: tools/stop_after.py reads it too)


@dataclass
class Situation:
    kind: str                         # "running", "other program", "ended abnormally", "ended", "none", "version"
    title: str                        # the line at the top
    detail: str = ""                  # a second line (what to do, or what it is doing)
    status: Optional[dict] = None     # the run to show (None: nothing to show)
    simulated: bool = False
    source: str = ""                  # the label of the source it came from (commands go to that folder)


def _who(info: dict) -> str:
    by = f" by {info['operator']}" if info.get("operator") else ""
    return f"{info.get('program', 'a program')}, started {info.get('started', '?')}{by}"


def judge(holder: Optional[dict], status: Optional[dict], now_unix: float) -> Situation:
    """What one folder's lock and status say (see the module docstring)."""
    if status is not None and status.get("version") != STATUS_VERSION:
        return Situation("version", "The run's status is from a different version of the code: restart the panel.")
    simulated = bool(status and status.get("simulated"))
    ours = holder is not None and status is not None and str(status.get("process")) == str(holder.get("process"))
    if holder is not None and holder.get("state") == "running":
        if ours and status.get("stage") != "ended":
            quiet = now_unix - status.get("updated_unix", now_unix)
            detail = f"Its status hasn't changed for {duration_text(quiet)} (busy? stopped?)." if quiet > STALE_S else ""
            return Situation("running", f"RUNNING: {_who(status)}", detail, status, simulated)
        if not ours:
            return Situation("other program", f"{_who(holder)} is using the instruments.",
                             "It shows no status here (only python main.py does).", None, simulated)
        # (ours, and "ended": the run has finished and is about to free the lock: shown as ended, below)
    if status is None:
        return Situation("none", "No run on this PC yet.")
    if status.get("stage") != "ended":
        last = datetime.datetime.fromtimestamp(status.get("updated_unix", 0)).strftime("%Y-%m-%d %H:%M:%S")
        return Situation("ended abnormally", f"The last run ended WITHOUT finishing: {_who(status)}.",
                         f"Its last update was at {last}: below is its last known state. Outputs may have been left "
                         f"live: check them (python make_safe.py) before touching any cables.", status, simulated)
    return Situation("ended", f"Last run: {_who(status)}, ended {status.get('ended', '?')} "
                              f"({status.get('ended_how', '?')}).", "", status, simulated)


def look(found: list[tuple[str, Optional[dict], Optional[dict]]], now_unix: float) -> Situation:
    """found: (label, lock holder, status) for each source. The situation to show (see the module docstring)."""
    judged = [(label, judge(holder, status, now_unix)) for label, holder, status in found]
    for label, situation in judged:
        situation.source = label
    for wanted in ("running", "other program", "version", "ended abnormally"):
        for label, situation in judged:                    # (the real folder first)
            if situation.kind == wanted:
                return situation
    ended = [s for _, s in judged if s.kind == "ended"]
    if ended:
        return max(ended, key=lambda s: s.status.get("updated_unix", 0))
    return Situation("none", "No run on this PC yet.")


# ---------------------------------------------------------------- the panel's controls (commands to the run)

STOP_REASONS = {"not running": "No queue is running.",
                "not started": "Not started yet: to stop it before it starts, quit at its confirmation screen (here, "
                               "or q in its console), or press Ctrl+C in its console.",
                "stopping": "Stopping: the measurement is returning everything to a safe state.",
                "question": "A question is waiting in the run's console: answer it there, or press Ctrl+C there.",
                "between": "Between two measurements: try again in a moment, or press Ctrl+C in the run's console."}


def why_no_stop(situation: Situation) -> Optional[str]:
    """Why "Stop now" can't be used at the moment (None: it can). The run checks again when the stop arrives."""
    status = situation.status or {}
    if situation.kind != "running":
        return STOP_REASONS["not running"]
    if status.get("stage") != "running":
        return STOP_REASONS["not started"]
    if status.get("stopping"):                           # (a second stop would be a second Ctrl+C)
        return STOP_REASONS["stopping"]
    question = status.get("question")
    if question and not question.get("answerable_from_panel"):    # (that console waits for a typed line)
        return STOP_REASONS["question"]
    if not status.get("stoppable"):
        return STOP_REASONS["between"]
    return None


send_command, acknowledgement = status_module.send_command, status_module.acknowledgement   # (core/status.py)


@dataclass
class Choice:
    value: str          # what is sent (as if typed): an option, "" for Enter, or the text typed in the panel
    label: str          # the button: the option and what it does, e.g. "r: ramp the gate to the nearest limit, 0.4 V"
    confirm: bool       # asked "are you sure?" first: every answer except the question's safe one


_BRACKETED = re.compile(r"^\s*\[(\w)\]\s*(.+?)\s*$", re.MULTILINE)          # "  [r] ramp the gate to ..."
_TYPE = re.compile(r"(?:^|,|\bor)\s*(?:Type\s+)?(\w) to (.+?)(?=,|\s+or\s+\w to |:\s*$|$)")   # "Type w to wait..., g to"
_PLAIN = {"y": "yes", "n": "no", "q": "quit", "a": "abort", "c": "continue"}


def why_no_answer(situation: Situation) -> Optional[str]:
    """Why the question shown can't be answered from the panel (None: it can)."""
    question = (situation.status or {}).get("question")
    if situation.kind != "running" or not question:
        return "No question is waiting."
    if not question.get("answerable_from_panel"):
        return ("Answer it in the run's console (it takes answers from the panel only when it runs in a real Windows "
                "console, e.g. the Anaconda Prompt or VS Code's terminal, without LAB_SCRIPTS_PLAIN_INPUT set).")
    return None


def choices(question: dict) -> list[Choice]:
    """The answers the panel offers for a question (core/status.py's): one per option, each with what it does (from
    the question's own words); "Done" for one that waits for Enter; for free text, none (the panel asks for it)."""
    safe = question.get("safe")
    if question.get("id") == "start_queue":            # the confirmation screen: Enter starts, q quits
        return [Choice("", "Start the queue (as Enter)", confirm=True),
                Choice("q", "q: quit (nothing is changed)", confirm=False)]
    if question.get("kind") == "wait":
        return [Choice("", "Done (as Enter)", confirm=True)]
    options = question.get("options")
    if not options:
        return []
    said = {key.lower(): text for key, text in _BRACKETED.findall(question.get("message") or "")}
    for key, text in _TYPE.findall(question.get("prompt") or ""):
        said.setdefault(key.lower(), text.strip().rstrip(":").strip())
    found = []
    for option in options:
        what = said.get(option) or _PLAIN.get(option) or ("Enter" if option == "" else "")
        found.append(Choice(option, f"{option}: {what}" if what and option else (what or option), confirm=option != safe))
    return found


def why_no_make_safe(real_holder: Optional[dict], still_open: bool, can_open_console: bool) -> Optional[str]:
    """Why the panel can't open make_safe.py now (None: it can). It works on the REAL instruments, so what counts
    is this PC's own lock (real_holder: core/run_lock.holder()), whatever the Run tab shows (e.g. a simulated run).
    make_safe.py checks the lock itself too, and asks before moving anything."""
    if not can_open_console:
        return "This panel can only open a console window on Windows: run  python make_safe.py  in a terminal."
    if still_open:
        return "make_safe.py is still open (its window waits for Enter before it closes)."
    if real_holder is not None and real_holder.get("state") == "running":
        return (f"Not while {real_holder.get('program', 'another program')} is using the instruments: stop it first "
                f"(make_safe.py would refuse anyway).")
    return None


def note_target(situation: Situation, row: Optional[int]) -> tuple[Optional[dict], Optional[str]]:
    """The queue entry (core/status.py's) a note from the panel would go to, the one in the selected `row` of the
    queue table, or why there is none: (entry, None) or (None, why). The note goes into the database the run used
    (its status says which), checked against the dataset's name (core/notes.add_note)."""
    status = situation.status or {}
    queue = status.get("queue") or []
    if not queue:
        return None, "No run to add a note to. (Any run: python tools/note.py RUN_ID \"text\".)"
    if not status.get("database"):
        return None, "This run's status doesn't say which database it used: use  python tools/note.py RUN_ID \"text\"."
    if row is None or not 0 <= row < len(queue):
        return None, "Select a measurement in the queue below (one with a run id)."
    entry = queue[row]
    if entry.get("run_id") is None:
        if entry.get("status") == "running":
            return None, f"Measurement {entry.get('number')} is running: a note can be added here once it has ended."
        return None, f"Measurement {entry.get('number')} has no run id: it hasn't started."
    return entry, None


QUEUE_COLUMNS = ["#", "measurement", "status", "progress", "run id", "started", "ended"]


def queue_rows(status: dict) -> list[dict]:
    rows = []
    for entry in status.get("queue", []):
        done, total = entry.get("points_done") or 0, entry.get("points") or 0
        progress = "" if entry["status"] == "waiting" else (
            f"{done} / {total} points" + (f" ({100 * done / total:.0f}%)" if total else ""))
        rows.append({"#": str(entry["number"]), "measurement": entry["title"], "status": entry["status"],
                     "progress": progress, "run id": "" if entry.get("run_id") is None else str(entry["run_id"]),
                     "started": (entry.get("started") or "")[11:], "ended": (entry.get("ended") or "")[11:],
                     "tip": entry.get("name", "")})
    return rows


VALUE_COLUMNS = ["name", "", "value", "saved at", "age"]


def _value_text(value, unit: str) -> str:
    if value is None:
        return "no reading"
    if isinstance(value, float):
        return f"{value:.6g} {unit}".strip()
    return f"{value} {unit}".strip()


def value_rows(status: dict, now_unix: float) -> list[dict]:
    """The controls the measurement running now holds (from its plan), then the values last SAVED (set, then read),
    with when: not what an output does between points."""
    values = status.get("values", {})
    rows = []
    current = status.get("current")
    measurements = (status.get("plan") or {}).get("measurements", [])
    if current and 0 < current <= len(measurements):
        for text in measurements[current - 1].get("holds", []):
            name, _, value = text.partition(" = ")
            if name not in values:                       # (one an event changes is shown as set, below)
                rows.append({"name": name, "": "held", "value": value, "saved at": "whole measurement", "age": "",
                             "tip": "Held at this value for the whole measurement (as written in the queue)"})
    for name, v in sorted(values.items(), key=lambda item: (item[1].get("kind") != "set", item[0])):
        age = max(0.0, now_unix - v.get("unix", now_unix))
        rows.append({"name": name, "": v.get("kind", ""), "value": _value_text(v.get("value"), v.get("unit", "")),
                     "saved at": v.get("at", ""), "age": f"{duration_text(age)} ago"})
    return rows


# ---------------------------------------------------------------- the Log tab

_RECORD = re.compile(r"^(\d{4}-\d\d-\d\d (\d\d:\d\d:\d\d)),\d{3} (\w+)\s+(\S+): (.*)$")
_LEVELS = {"DEBUG": 10, "INFO": 20, "WARNING": 30, "ERROR": 40, "CRITICAL": 50}


TAIL_BYTES = 2_000_000     # a log opened part-way: only its last this-many bytes are shown (the rest is in the file)
READ_AT_MOST = 2_000_000   # read at most this much at a time (the window never waits long for a big log)


class LogReader:
    """Reads a run's log file (core/logs.py) a little at a time: only what is new since the last read, a line not
    finished yet kept until it is. full=False: what the console shows (ours from INFO, the libraries' from WARNING);
    True: everything in the file. A long log is followed from its last TAIL_BYTES."""

    def __init__(self, path: Optional[str], full: bool = False):
        self.path, self.full = path, full
        self.offset, self.partial, self.showing = None, "", True

    def read_new(self) -> list[str]:
        if not self.path:
            return []
        shown = []
        try:
            with open(self.path, "rb") as f:
                if self.offset is None:                  # the first look: from the start, or its last TAIL_BYTES
                    size = f.seek(0, os.SEEK_END)
                    self.offset = max(0, size - TAIL_BYTES)
                    if self.offset:
                        f.seek(self.offset)
                        self.offset += len(f.readline())  # (from the next whole line)
                        shown.append(f"(The first {self.offset / 1e6:.0f} MB of this log are not shown here: they "
                                     f"are in the file.)")
                f.seek(self.offset)
                chunk = f.read(READ_AT_MOST)
        except OSError:
            return shown
        self.offset += len(chunk)
        text = self.partial + chunk.decode("utf-8", errors="replace")
        lines = text.split("\n")
        self.partial = lines.pop()                       # (after the last newline: not finished yet)
        for line in lines:
            line = line.rstrip("\r")
            record = _RECORD.match(line)
            if record:                                   # a new message: shown or not, by its level and source
                _, clock, level, name, message = record.groups()
                rank = _LEVELS.get(level, 20)
                self.showing = self.full or rank >= (20 if name == "root" else 30)
                if self.showing:
                    label = f"{level:<8} " if rank >= 30 else ""
                    shown.append(line if self.full else f"{clock}  {label}{message}")
            elif self.showing and line:                  # a message's further lines (e.g. a traceback)
                shown.append(line)
        return shown
