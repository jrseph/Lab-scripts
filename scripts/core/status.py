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
"""

import datetime
import json
import logging
import math
import os
import threading
import time
from contextlib import contextmanager
from typing import Optional

STATUS_FILE = "run_status.json"
STATUS_VERSION = 1             # the file's layout: raised whenever it changes, so the panel can tell
WRITE_EVERY_S = 0.5
QUIET_FAILURES = 20            # failed writes in a row (e.g. the panel reading at that instant) before saying so


def status_path(folder: Optional[str] = None) -> str:
    from config.wiring_state import state_folder
    return os.path.join(folder or state_folder(), STATUS_FILE)


def _stamp(unix: float) -> str:
    return datetime.datetime.fromtimestamp(unix).strftime("%Y-%m-%d %H:%M:%S")


def _plain(value):
    """A value as plain JSON: numpy numbers as Python ones, NaN and infinities as None (no reading)."""
    if value is None or isinstance(value, (bool, str)):
        return value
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
                     "stage": "starting", "log_file": None, "plan": None, "queue": [], "current": None,
                     "now": None, "question": None, "values": {}, "ended": None, "ended_how": None,
                     "outcome": None}
        self._saved = {}               # slot -> (setpoints, readings, unix time): the latest, for the writer
        self._points = 0               # points saved in the current measurement
        self._values = {}              # (the writer's own) name -> {"value", "unit", "kind", "unix"}
        self._failures = 0
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._loop, name="run status", daemon=True)

    # ---------------------------------------------------------------- from the run (cheap: no conversion here)

    def update(self, **fields) -> None:
        with self.lock:
            self.data.update(fields)

    def saved(self, slot: str, setpoints, readings) -> None:
        with self.lock:
            self._saved[slot] = (setpoints, readings, time.time())
            if slot == "point":
                self._points += 1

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
            self._saved.clear()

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
        with self.lock:
            data = json.loads(json.dumps(self.data, default=str))       # a copy the run can't change under us
            saved, points = list(self._saved.values()), self._points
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

    def _loop(self) -> None:
        while not self._stop.wait(WRITE_EVERY_S):     # (Event.wait, not time.sleep: real time, even when simulated)
            self.write()

    def start(self) -> None:
        self.write()
        self._thread.start()

    def finish(self, how: str) -> None:
        """The run has ended (`how`: from an exception, e.g. "Ctrl+C"; or "normally", and then the outcome the run
        gave, e.g. "quit at the confirmation screen"): the last write, and the thread stops. Measurements that never
        started are "not started"."""
        self._stop.set()
        self._thread.join(timeout=5)
        with self.lock:
            how = self.data.get("outcome") or how if how == "normally" else how
            for entry in self.data["queue"]:
                if entry["status"] == "waiting":
                    entry["status"] = "not started"
        self.update(stage="ended", ended=_stamp(time.time()), ended_how=how, current=None, question=None)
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


def saved(slot: str, setpoints, readings) -> None:
    """A point (or a line's value, e.g. the field read back) saved: [(parameter, value), ...] set, and read."""
    if _current is not None:
        _current.saved(slot, setpoints, readings)


def question(asked) -> None:
    """A question waiting at the keyboard (core/ask.py's Question), or None once answered."""
    if _current is not None:
        _current.update(question=None if asked is None else {
            "id": asked.id, "message": asked.message, "prompt": asked.prompt,
            "options": list(asked.options) if asked.options else None, "since": _stamp(time.time())[11:]})
