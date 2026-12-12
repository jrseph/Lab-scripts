"""
What a running queue is doing, for the panel's Run and Log tabs: a small file, run_status.json, in this PC's own
folder (config/wiring_state.state_folder(): a simulated run's is the simulated lab's), rewritten at most every
WRITE_EVERY_S by a thread of its own. The run never waits for it, and nothing that goes wrong in it reaches the run.

    with publishing(program="python main.py", operator="Jo", simulated=False):   # engine/run.py, after the lock
        stage("checking"); follow_log(); plan(check_data(...))                   # what the run does overall
        measurement(2, "running"); results(results, upto=2)                      # engine/queue.py
        saved("point", setpoints, readings)                                      # engine/sweep.py, each saved point
        question(q) ... question(None)                                           # core/ask.py, while it waits

Every function here does nothing when no run is publishing (e.g. in the tests). Per saved point the engine only
stores a reference: the writer turns it into numbers. The values are the ones SAVED, with when: what was last set
and read at a point, not what an output is doing between points (e.g. during a ramp).

The file stays after the run: with the run lock free (core/run_lock.py) and "stage" not "ended", the run ended
without finishing (a crash, its window closed), and this is its last known state.

COMMANDS from the panel (gui/run_view.send_command): a small file, COMMAND_FILE, next to the status, naming the run
(its process and start time) and sent less than COMMAND_MAX_AGE_S ago; the writer's thread looks for it each time,
acts on it once, says what it did in the status ("commands"), logs it, and removes it:
    stop               as Ctrl+C: SIGINT raised in this process (the same handler, cleanup and guards as Ctrl+C;
                       it wakes a wait at once), and only while a measurement is running (engine/queue.py says when)
    stop_after         the queue stops once the running measurement has ended (the rest skipped)
    cancel_stop_after  go on after all
    answer             the answer to the question waiting now (its "serial", and the "value"): only if it is still
                       that question, it may be answered from the panel, and the value is one of its options
                       (core/ask.py takes it, as if typed; who answered is kept in "last_answer")
"""

import datetime
import json
import logging
import math
import os
import signal
import threading
import time
from contextlib import contextmanager
from typing import Optional

from core import safety

STATUS_FILE = "run_status.json"
STATUS_VERSION = 2             # the file's layout: raised whenever it changes, so the panel can tell
COMMAND_FILE = "run_command.json"    # a command from the panel (stop, stop after this measurement), next to it
COMMAND_MAX_AGE_S = 30.0       # an older command is ignored (e.g. one left from before)
WRITE_EVERY_S = 0.5
QUIET_FAILURES = 20            # failed writes in a row (e.g. the panel reading at that instant) before saying so


def status_path(folder: Optional[str] = None) -> str:
    from config.wiring_state import state_folder
    return os.path.join(folder or state_folder(), STATUS_FILE)


# ---------------------------------------------------------------- for those looking at a run (the panel, tools/stop_after.py)

def read_status(folder: str) -> Optional[dict]:
    """The status file in `folder` (None if there is none, or it can't be read right now: try again later)."""
    try:
        with open(os.path.join(folder, STATUS_FILE), encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def send_command(folder: str, status: dict, command: str, sender: str = "the panel", **fields) -> tuple[bool, str]:
    """Leave `command` for the run whose status this is (it acts on it: Publisher.check_commands). (True, its id)
    once it is there; (False, why) if it couldn't be written (then nothing was sent). fields: e.g. for "answer", the
    question's serial and the value."""
    import uuid
    ident = uuid.uuid4().hex
    data = {"id": ident, "command": command, "process": status.get("process"),
            "started_unix": status.get("started_unix"), "sent_unix": time.time(), "from": sender, **fields}
    path = os.path.join(folder, COMMAND_FILE)
    try:
        with open(path + ".part", "w", encoding="utf-8") as f:
            json.dump(data, f)
    except OSError as e:
        return False, f"it couldn't be written ({e})"
    pause = threading.Event()
    for _ in range(25):                                 # (the run reading the file this instant: again, briefly)
        try:
            os.replace(path + ".part", path)
            return True, ident
        except PermissionError:
            pause.wait(0.02)
        except OSError as e:
            return False, f"it couldn't be written ({e})"
    return False, "the file was busy: try again"


def acknowledgement(status: dict, ident: str) -> Optional[dict]:
    """What the run said it did with the command `ident` (None: not received yet)."""
    return next((c for c in status.get("commands", []) if c.get("id") == ident), None)


def _stamp(unix: float) -> str:
    return datetime.datetime.fromtimestamp(unix).strftime("%Y-%m-%d %H:%M:%S")


def _plain(value):
    """A value as plain JSON: numpy numbers as Python ones, NaN and infinities as None (no reading)."""
    if value is None or isinstance(value, (bool, str)):
        return value
    if getattr(value, "ndim", 0) > 0:       # a trace (numpy array): never the whole of it (maybe millions of values)
        return f"a trace of {value.size:,} values"
    try:
        number = float(value)
    except (TypeError, ValueError):
        return str(value)
    if math.isnan(number) or math.isinf(number):
        return None
    return int(value) if isinstance(value, int) else number


class Publisher:
    def __init__(self, path: str, *, program: str, operator: str, simulated: bool):
        self.path = path
        self.lock = threading.Lock()
        now = time.time()
        self.data = {"version": STATUS_VERSION, "program": program, "operator": operator, "simulated": simulated,
                     "process": os.getpid(), "started": _stamp(now), "started_unix": now, "updated_unix": now,
                     "stage": "starting", "log_file": None, "database": None, "plan": None, "queue": [],
                     "current": None,
                     "now": None, "question": None, "values": {}, "ended": None, "ended_how": None,
                     "outcome": None, "stoppable": False, "stop_after": None, "commands": [], "last_answer": None}
        # The latest point (and line) saved, for the writer: each set by ONE assignment (no lock on this path, which
        # runs at every point and could be interrupted at any moment by a stop)
        self._last_point = self._last_line = None       # (setpoints, readings, unix time)
        self._points = 0               # points saved in the current measurement
        self._values = {}              # (the writer's own) name -> {"value", "unit", "kind", "unix"}
        self._failures = 0
        self._handled = set()          # the ids of the commands already handled
        self.stoppable = False         # a measurement is running: "stop" may act now (engine/queue.py sets it)
        self.stop_after = None         # {"asked": "hh:mm:ss"}: stop once the running measurement has ended
        self.stopped_from_panel = False
        self._questions = 0            # each question published gets the next number (an answer must name it)
        self._panel_answer = None      # (question number, answer) from the panel, until core/ask.py takes it
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._loop, name="run status", daemon=True)

    # ---------------------------------------------------------------- from the run (cheap: no conversion here)

    def update(self, **fields) -> None:
        with self.lock:
            self.data.update(fields)

    def saved(self, slot: str, setpoints, readings) -> None:
        saved = (setpoints, readings, time.time())
        if slot == "point":
            self._last_point = saved
            self._points += 1
        else:
            self._last_line = saved

    def plan(self, data: dict) -> None:
        with self.lock:
            self.data["plan"] = data
            self.data["queue"] = [{"number": m["number"], "title": m["title"], "name": m["name"],
                                   "points": m["points"], "estimated_seconds": m["seconds"], "status": "waiting",
                                   "run_id": None, "points_done": 0, "started": None, "ended": None}
                                  for m in data.get("measurements", [])]

    def measurement(self, number: int, status: str) -> None:
        """Measurement `number` (from 1) starts (status "running")."""
        with self.lock:
            entry = self._entry(number)
            if entry is not None:
                entry.update(status=status, started=_stamp(time.time()))
            self.data["current"] = number
            self._points = 0
            self._last_point = self._last_line = None

    def results(self, results: list, upto: Optional[int] = None) -> None:
        """Each measurement's status as engine/queue.py's results say (the first `upto` of them; None: all)."""
        with self.lock:
            for number, result in enumerate(results[:upto], start=1):
                entry = self._entry(number)
                if entry is None or entry["status"] not in ("waiting", "running"):
                    continue
                entry.update(status=result.status, run_id=result.run_id)
                if entry["started"] is not None:
                    entry.update(ended=_stamp(time.time()), points_done=self._points if number == self.data["current"]
                                 else entry["points_done"])

    def _entry(self, number: int) -> Optional[dict]:
        queue = self.data["queue"]
        return queue[number - 1] if 0 < number <= len(queue) else None

    # ---------------------------------------------------------------- the writer (its own thread)

    def _snapshot(self) -> dict:
        if not self.lock.acquire(timeout=2):
            raise TimeoutError("the status is busy")                     # (written next time)
        try:
            data = json.loads(json.dumps(self.data, default=str))       # a copy the run can't change under us
        finally:
            self.lock.release()
        saved = [s for s in (self._last_line, self._last_point) if s is not None]
        data.update(stoppable=self.stoppable, stop_after=self.stop_after,
                    stopping=bool(self.stoppable and (self.stopped_from_panel or safety.stopping())))
        points = self._points
        for setpoints, readings, unix in saved:
            for kind, pairs in (("set", setpoints), ("read", readings)):
                for parameter, value in pairs:
                    self._values[parameter.name] = {"value": _plain(value), "unit": getattr(parameter, "unit", ""),
                                                    "kind": kind, "unix": unix, "at": _stamp(unix)[11:]}
        data["values"] = dict(self._values)
        entry = data["queue"][data["current"] - 1] if data["current"] and data["current"] <= len(data["queue"]) else None
        if entry is not None and entry["status"] == "running":
            entry["points_done"] = points
        data["updated_unix"] = time.time()
        return data

    def write(self) -> bool:
        """Write the file now, whole (a reader never sees half of it). False if it couldn't be (tried again later)."""
        try:
            data = self._snapshot()
            part = self.path + ".part"
            with open(part, "w", encoding="utf-8") as f:
                json.dump(data, f, default=str)
            os.replace(part, self.path)         # (refused while the panel has it open for an instant: next time)
            self._failures = 0
            return True
        except Exception as e:
            self._failures += 1
            if self._failures == QUIET_FAILURES:
                logging.warning(f"The run's status for the panel can't be written ({type(e).__name__}: {e}); the run "
                                f"goes on, and it is tried again every {WRITE_EVERY_S:g} s.")
            return False

    # ---------------------------------------------------------------- commands from the panel (the writer's thread)

    def check_commands(self) -> None:
        """Act on a command the panel left in COMMAND_FILE (gui/run_view.send_command), once, if it is meant for this
        run and recent; say what was done in the status ("commands"), and remove the file."""
        path = os.path.join(os.path.dirname(self.path), COMMAND_FILE)
        try:
            with open(path, encoding="utf-8") as f:
                command = json.load(f)
        except (OSError, ValueError):
            return                                     # (none, or being written right now: next time)
        ident = command.get("id")
        if ident not in self._handled:
            self._handled.add(ident)
            now = time.time()
            if str(command.get("process")) != str(os.getpid()) or \
                    abs(float(command.get("started_unix", 0)) - self.data["started_unix"]) > 1e-3:
                done = "ignored: it was meant for another run"
            elif now - float(command.get("sent_unix", 0)) > COMMAND_MAX_AGE_S:
                done = f"ignored: it was sent more than {COMMAND_MAX_AGE_S:g} s ago"
            else:
                done = self._act(command if command.get("command") == "answer" else command.get("command"))
            if done.startswith(("not done", "ignored")):      # (the ones acted on are logged as they are)
                logging.warning(f"A '{command.get('command')}' from {command.get('from', 'the panel')} was not acted "
                                f"on: {done}.")
            with self.lock:
                self.data["commands"] = (self.data["commands"] + [{"id": ident, "command": command.get("command"),
                                                                   "received": _stamp(now)[11:], "done": done}])[-10:]
        try:
            os.remove(path)
        except OSError:
            pass                                       # (the panel reading it this instant: next time)

    # ---------------------------------------------------------------- questions (core/ask.py)

    def ask(self, asked, answerable: bool) -> int:
        """A question now waits for an answer (core/ask.py's Question); answerable: also from the panel. Its number."""
        with self.lock:
            self._questions += 1
            self._panel_answer = None
            self.data["question"] = {
                "serial": self._questions, "id": asked.id, "kind": asked.kind, "message": asked.message,
                "prompt": asked.prompt, "options": list(asked.options) if asked.options else None, "safe": asked.safe,
                "answerable_from_panel": bool(answerable), "since": _stamp(time.time())[11:]}
            return self._questions

    def take_panel_answer(self, serial: int) -> Optional[str]:
        """The panel's answer to question `serial`, if one has come (once)."""
        answer = self._panel_answer
        if answer is not None and answer[0] == serial:
            self._panel_answer = None
            return answer[1]
        return None

    def answered(self, serial: int, by: str, value: str) -> None:
        with self.lock:
            question = self.data.get("question") or {}
            self.data["question"] = None
            self.data["last_answer"] = {"serial": serial, "id": question.get("id"), "by": by, "value": value,
                                        "at": _stamp(time.time())[11:]}

    def _answer(self, command: dict) -> str:
        question = self.data.get("question")
        if question is None or question.get("serial") != command.get("serial"):
            return "not done: that question isn't waiting any more (answered in the console?)"
        if not question.get("answerable_from_panel"):
            return "not done: this question can only be answered in the run's console"
        value = str(command.get("value", "")).strip()
        if question.get("options") is not None:
            value = value.lower()
            if value not in question["options"]:
                return f"not done: {value!r} isn't one of the options ({', '.join(question['options'])})"
        if question["id"] == "start_queue":
            what = "start the queue" if value == "" else "quit"
            logging.warning(f"The confirmation screen answered from the panel: {what}.")
            self._panel_answer = (question["serial"], value)
            return f"answered: {what}"
        logging.warning(f"Answer from the panel to '{question['id']}': {value or '(Enter)'}")
        self._panel_answer = (question["serial"], value)
        return f"answered: {value or '(Enter)'}"

    def _act(self, command) -> str:
        """Carry out one command; what was done, in words. Every request is logged before it is acted on."""
        if isinstance(command, dict):                  # (an answer comes with its question's number and value)
            return self._answer(command)
        if command == "stop":
            if not self.stoppable:
                return "not done: no measurement is running (to stop now, press Ctrl+C in the run's console)"
            if self.stopped_from_panel or safety.stopping():
                # A second stop would be a second Ctrl+C: during the cleanup it can cut a long step short (e.g. hold
                # the magnet where it is), which a click from someone impatient must never do
                return "not done: already stopping (the measurement is returning everything to a safe state)"
            question = self.data.get("question")
            if question is not None and not question.get("answerable_from_panel"):
                # (that console waits for a typed line, which a signal can't end; one read key by key can)
                return "not done: a question is waiting in the console: answer it there, or press Ctrl+C there"
            logging.warning("Stop asked from the panel: stopping as with Ctrl+C (the measurement returns everything "
                            "to a safe state, then the queue stops).")
            if self.stoppable:                         # (checked again just before: never once the queue has ended)
                self.stopped_from_panel = True
                signal.raise_signal(signal.SIGINT)     # the same handler as Ctrl+C, in the run's own process only
                return "stopping, as with Ctrl+C"
            return "not done: the measurement had just ended"
        if command == "stop_after":
            logging.warning("Asked from the panel: stop once this measurement has ended (the rest of the queue is "
                            "skipped).")
            self.stop_after = {"asked": _stamp(time.time())[11:]}
            return "will stop once this measurement has ended"
        if command == "cancel_stop_after":
            logging.warning("Asked from the panel: don't stop after this measurement after all.")
            self.stop_after = None
            return "will go on with the queue"
        return f"ignored: unknown command {command!r}"

    def _loop(self) -> None:
        while not self._stop.wait(WRITE_EVERY_S):     # (Event.wait, not time.sleep: real time, even when simulated)
            try:
                self.check_commands()
            except Exception as e:                     # (never reaches the run)
                logging.warning(f"A command from the panel couldn't be read ({type(e).__name__}: {e}).")
            self.write()

    def start(self) -> None:
        self.write()
        self._thread.start()

    def finish(self, how: str) -> None:
        """The run has ended (`how`: from an exception, e.g. "Ctrl+C"; or "normally", and then the outcome the run
        gave, e.g. "quit at the confirmation screen"): the last write, and the thread stops. Measurements that never
        started are "not started". Never hangs: a busy status is written as it is."""
        self.stoppable = False
        self._stop.set()
        self._thread.join(timeout=5)
        got = self.lock.acquire(timeout=2)
        try:
            how = (self.data.get("outcome") or how) if how == "normally" else how
            for entry in self.data["queue"]:
                if entry["status"] == "waiting":
                    entry["status"] = "not started"
            self.data.update(stage="ended", ended=_stamp(time.time()), ended_how=how, current=None, question=None)
        finally:
            if got:
                self.lock.release()
        pause = threading.Event()
        for _ in range(20):                    # the last state matters: try for a second if the panel is reading
            if self.write():
                break
            pause.wait(0.05)


class _NowHandler(logging.Handler):
    """Copies the run's latest message (INFO and above, ours) into the status as "now": the phases with nothing
    saved for a while (a field ramp, waiting for the fridge) are then visible too."""

    def __init__(self, publisher: Publisher):
        super().__init__(logging.INFO)
        self.publisher = publisher

    def emit(self, record: logging.LogRecord) -> None:
        if record.name == "root":
            try:
                first = next((line for line in record.getMessage().splitlines() if line.strip()), "")
                self.publisher.update(now={"text": first.strip(), "at": _stamp(record.created)[11:],
                                           "level": record.levelname})
            except Exception:
                pass


_current: Optional[Publisher] = None
_handler: Optional[_NowHandler] = None


@contextmanager
def publishing(*, program: str, operator: str = "", simulated: bool = False, folder: Optional[str] = None):
    """Publish the run's status while inside (see the module docstring). Always ends with a last write."""
    global _current, _handler
    publisher = Publisher(status_path(folder), program=program, operator=operator, simulated=simulated)
    os.makedirs(os.path.dirname(publisher.path), exist_ok=True)
    _current = publisher
    publisher.start()
    how = "normally"
    try:
        yield publisher
    except KeyboardInterrupt:
        how = "Ctrl+C"
        raise
    except BaseException as e:
        how = f"{type(e).__name__}: {e}"
        raise
    finally:
        if _handler is not None:
            logging.getLogger().removeHandler(_handler)
        _current = _handler = None
        publisher.finish(how)


# ---------------------------------------------------------------- what the run calls (nothing if not publishing)

def follow_log() -> None:
    """Copy the run's messages into the status as "now". Call after core/logs.setup_logging (which removes every
    handler there was)."""
    global _handler
    if _current is not None and _handler is None:
        _handler = _NowHandler(_current)
        logging.getLogger().addHandler(_handler)


def stage(name: str, **fields) -> None:
    if _current is not None:
        _current.update(stage=name, **fields)


def plan(data: dict) -> None:
    if _current is not None:
        _current.plan(data)


def outcome(text: str) -> None:
    """How the run ended, said by the run itself (e.g. "stopped by Ctrl+C", "quit at the confirmation screen:
    nothing changed"): the run catches those and returns, so publishing() alone would call them "normally"."""
    if _current is not None:
        _current.update(outcome=text)


def measurement(number: int, status: str) -> None:
    if _current is not None:
        _current.measurement(number, status)


def results(results: list, upto: Optional[int] = None) -> None:
    if _current is not None:
        _current.results(results, upto)


def stoppable(running: bool) -> None:
    """engine/queue.py: True while a measurement runs (only then may a stop from the panel act), False after it."""
    if _current is not None:
        _current.stoppable = running


def stop_after_asked() -> bool:
    """Whether the panel asked to stop once the running measurement has ended (engine/queue.py looks before each)."""
    return _current is not None and _current.stop_after is not None


def stopped_from_panel() -> bool:
    """Whether a stop (as Ctrl+C) came from the panel (for how the run ended)."""
    return _current is not None and _current.stopped_from_panel


def saved(slot: str, setpoints, readings) -> None:
    """A point (or a line's value, e.g. the field read back) saved: [(parameter, value), ...] set, and read."""
    if _current is not None:
        _current.saved(slot, setpoints, readings)


def publishing_now() -> bool:
    return _current is not None


def ask(asked, answerable: bool) -> Optional[int]:
    """A question waiting at the keyboard (core/ask.py's Question), published with its number (returned; None: not
    publishing). answerable: the panel may answer it too."""
    return _current.ask(asked, answerable) if _current is not None else None


def take_panel_answer(serial: Optional[int]) -> Optional[str]:
    """The panel's answer to question `serial`, once, if one has come (None: none yet)."""
    return _current.take_panel_answer(serial) if _current is not None and serial is not None else None


def answered(serial: Optional[int], by: str, value: str) -> None:
    """Question `serial` was answered (by "the console" or "the panel"): no question waits now; who answered, kept."""
    if _current is not None and serial is not None:
        _current.answered(serial, by, value)


def question(asked) -> None:
    """No question waits any more (asked: None), e.g. after Ctrl+C at one. (Publishing one: ask().)"""
    if _current is not None and asked is None:
        _current.update(question=None)
