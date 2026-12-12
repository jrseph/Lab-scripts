"""
The control panel's Run and Log tabs (gui/run_view.py, gui/window.py). No instruments needed; the window is built
off-screen.

Run from the scripts folder:      python tests/test_panel_run.py

Checked:
  - which run is shown, and what is said: running (the lock held by the run that wrote the status); another program
    using the instruments (the lock held by one that writes no status, e.g. make_safe.py); ended WITHOUT finishing
    (the lock free, the status not ended); ended; nothing yet; a status from another version; a real run before a
    simulated one;
  - the queue and the values from a real simulated run's status; the question while one waits;
  - the log: what the console shows by default (ours from INFO, the libraries' from WARNING, a traceback with its
    message), everything with "full detail"; only the new lines each time, a line not finished kept until it is;
  - the window: a live run (the lock held, publishing), then the same run ended.
"""

import builtins
import contextlib
import inspect
import io
import os
import sys
import tempfile
import time

import helpers  # noqa: F401  (sets up the import path, and a state folder of the tests' own)
from helpers import run_tests

os.environ["QT_QPA_PLATFORM"] = "offscreen"          # the window is built, never shown

from PyQt5 import QtWidgets  # noqa: E402

import main  # noqa: E402
from core import run_lock, status  # noqa: E402
from core.status import STATUS_VERSION  # noqa: E402
from engine.run import run_main  # noqa: E402
from gui import run_view  # noqa: E402
from gui.window import MainWindow  # noqa: E402

APP = QtWidgets.QApplication.instance() or QtWidgets.QApplication(sys.argv)
NOW = 1.8e9


def a_status(**changes) -> dict:
    base = {"version": STATUS_VERSION, "program": "python main.py", "operator": "Jo", "simulated": False,
            "process": 1234, "started": "2026-12-02 14:00:00", "updated_unix": NOW - 1, "stage": "running",
            "ended": None, "ended_how": None, "queue": [], "values": {}, "now": None, "question": None,
            "log_file": None}
    return {**base, **changes}


RUNNING_LOCK = {"state": "running", "program": "python main.py", "started": "2026-12-02 14:00:00", "operator": "Jo",
                "process": "1234"}


def test_which_run_and_what_is_said():
    s = run_view.judge(RUNNING_LOCK, a_status(), NOW)
    assert s.kind == "running" and s.title == "RUNNING: python main.py, started 2026-12-02 14:00:00 by Jo" and not s.detail
    s = run_view.judge(RUNNING_LOCK, a_status(updated_unix=NOW - 60), NOW)
    assert s.kind == "running" and "hasn't changed for 1 min 00 s" in s.detail
    other = {**RUNNING_LOCK, "program": "python make_safe.py", "process": "999"}
    for left in (a_status(stage="ended"), a_status(stage="running")):    # (the second: left by a run that crashed)
        s = run_view.judge(other, left, NOW)
        assert s.kind == "other program" and s.title.startswith("python make_safe.py, started") and s.status is None, \
            (left["stage"], s.kind)
    s = run_view.judge(None, a_status(stage="running", updated_unix=NOW - 3600), NOW)
    assert s.kind == "ended abnormally" and "WITHOUT finishing" in s.title and "make_safe.py" in s.detail
    s = run_view.judge(None, a_status(stage="ended", ended="2026-12-02 15:00:00", ended_how="Ctrl+C"), NOW)
    assert s.kind == "ended" and s.title.endswith("ended 2026-12-02 15:00:00 (Ctrl+C).")
    finished = a_status(stage="ended", ended="2026-12-02 15:00:00", ended_how="Ctrl+C")
    s = run_view.judge(RUNNING_LOCK, finished, NOW)      # its last status written, the lock not freed yet
    assert s.kind == "ended" and s.status is finished, \
        "the run's own lock, a moment before it is freed: ended (with its status, so a command's answer isn't lost)"
    assert run_view.judge(None, None, NOW).kind == "none"
    assert run_view.judge(None, a_status(version=STATUS_VERSION + 1), NOW).kind == "version"
    # a real run before a simulated one; otherwise the more recent
    simulated = a_status(simulated=True, process=55)
    s = run_view.look([("real", RUNNING_LOCK, a_status()), ("simulated", {**RUNNING_LOCK, "process": "55"}, simulated)], NOW)
    assert s.kind == "running" and not s.simulated
    s = run_view.look([("real", None, a_status(stage="ended", updated_unix=NOW - 100)),
                       ("simulated", None, a_status(stage="ended", simulated=True, updated_unix=NOW - 10))], NOW)
    assert s.kind == "ended" and s.simulated, "the more recent"


def run_simulated(answer_hook=None) -> str:
    """A simulated run of main.py's queue (in its own simulated folder). Returns that folder."""
    import simulated.lab as lab_mod
    lab_mod.FOLDER = tempfile.mkdtemp(prefix="test_panel_run_")

    def answer(prompt=""):
        if prompt.startswith("Choose"):
            return "c"
        if answer_hook is not None:
            answer_hook()
        return ""
    settings = {name: getattr(main, name) for name in inspect.signature(run_main).parameters if name != "command_line"}
    original = builtins.input
    builtins.input = answer
    try:
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            assert run_main(**settings, command_line=["--simulate"]) == 0
    finally:
        builtins.input = original
    return lab_mod.FOLDER


def test_the_queue_and_the_values_from_a_simulated_run():
    folder = run_simulated()
    data = run_view.read_status(folder)
    rows = run_view.queue_rows(data)
    assert len(rows) == len(main.queue) and rows[0]["status"] == "completed" and rows[0]["run id"]
    points = main.queue[0].axes[0].points()
    assert rows[0]["progress"] == f"{len(points)} / {len(points)} points (100%)", rows[0]
    values = run_view.value_rows(data, data["updated_unix"] + 5)
    assert values[0]["name"] == "V_sd" and values[0][""] == "set" and values[0]["value"].endswith(" V")
    dIdV = next(v for v in values if v["name"] == "dIdV")
    assert dIdV[""] == "read" and dIdV["value"] == "1e-06 S" and dIdV["age"].endswith("s ago"), dIdV
    s = run_view.look([("simulated", run_lock.holder(folder), data)], data["updated_unix"] + 5)
    n = len(main.queue)
    assert s.kind == "ended" and s.simulated and s.title.endswith(f"(finished: {n} of {n} completed)."), s.title


def test_held_controls_and_the_values_events_set():
    plan = {"measurements": [{"number": 1, "holds": ["V_g = 0.5 V", "V_sd = 0 V"]}]}
    values = {"V_sd": {"value": 1e-4, "unit": "V", "kind": "set", "unix": NOW, "at": "14:00:00"},
              "I": {"value": 1e-10, "unit": "A", "kind": "read", "unix": NOW, "at": "14:00:00"}}
    rows = run_view.value_rows(a_status(current=1, plan=plan, values=values), NOW + 2)
    assert [(r["name"], r[""], r["value"]) for r in rows] == \
        [("V_g", "held", "0.5 V"), ("V_sd", "set", "0.0001 V"), ("I", "read", "1e-10 A")], rows
    assert rows[1]["age"] == "2 s ago", "V_sd (an event changes it) shown once, as set"
    assert [r["name"] for r in run_view.value_rows(a_status(current=None, plan=plan, values=values), NOW)] == \
        ["V_sd", "I"], "nothing held once no measurement is running"


def test_a_long_log_is_followed_from_its_end():
    path = os.path.join(tempfile.mkdtemp(), "run.log")
    with open(path, "w", encoding="utf-8") as f:
        f.write(LOG * 50)
    original = run_view.TAIL_BYTES
    run_view.TAIL_BYTES = 400
    try:
        lines = run_view.LogReader(path).read_new()
    finally:
        run_view.TAIL_BYTES = original
    assert lines[0].startswith("(The first ") and "are in the file" in lines[0], lines[:2]
    assert lines[-1] == "ValueError: bad" and all(not line.startswith("ue: bad") for line in lines), lines


LOG = """2026-12-02 14:00:00,001 INFO    root: Measurement 1 of 1: IV
2026-12-02 14:00:00,002 DEBUG   root: Applying settings
2026-12-02 14:00:00,003 INFO    qcodes.dataset.measurements: Starting experimental run
2026-12-02 14:00:01,004 WARNING qcodes.instrument: slow answer
2026-12-02 14:00:02,005 ERROR   root: Stopped by an error: ValueError: bad
Traceback (most recent call last):
  File "x.py", line 1
ValueError: bad
2026-12-02 14:00:03,006 DEBUG   root: cleanup step
  more of the debug message
"""


def test_the_log_as_the_console_shows_it_or_everything():
    path = os.path.join(tempfile.mkdtemp(), "run.log")
    with open(path, "w", encoding="utf-8") as f:
        f.write(LOG[:45])                                       # the file so far: half of its first line
    reader = run_view.LogReader(path)
    assert reader.read_new() == [], "a line not finished yet: kept until it is"
    with open(path, "w", encoding="utf-8") as f:
        f.write(LOG)
    rest = reader.read_new()
    assert rest == ["14:00:00  Measurement 1 of 1: IV", "14:00:01  WARNING  slow answer",
                    "14:00:02  ERROR    Stopped by an error: ValueError: bad",
                    "Traceback (most recent call last):", '  File "x.py", line 1', "ValueError: bad"], rest
    assert reader.read_new() == [], "nothing new"
    everything = run_view.LogReader(path, full=True).read_new()
    assert len(everything) == len(LOG.strip().splitlines()) and everything[1].endswith("DEBUG   root: Applying settings")


def test_the_window_shows_a_live_run_then_the_same_run_ended():
    folder = tempfile.mkdtemp()
    window = MainWindow(poll=False, sources=[("real", folder)])
    window.poll_status()
    assert window.run.title.text() == "No run on this PC yet."
    original = os.environ.get("LAB_SCRIPTS_STATE_DIR")
    os.environ["LAB_SCRIPTS_STATE_DIR"] = folder
    log = os.path.join(folder, "run.log")
    with open(log, "w", encoding="utf-8") as f:
        f.write("2026-12-02 14:00:00,001 INFO    root: Measurement 1 of 1: IV\n")
    try:
        with run_lock.held("python main.py", operator="Jo"), \
                status.publishing(program="python main.py", operator="Jo") as publisher:
            status.stage("running", log_file=log)
            status.plan({"measurements": [{"number": 1, "title": "IV", "name": "IV | V_g = 0.5 V", "points": 10,
                                           "seconds": 10.0}]})
            status.measurement(1, "running")
            from qcodes.parameters import Parameter
            status.saved("point", [(Parameter("V_sd", unit="V"), 1e-3)], [(Parameter("I", unit="A"), 1e-9)])
            publisher.write()
            window.poll_status()
            assert window.situation.kind == "running" and window.run.title.text().startswith("RUNNING: python main.py")
            assert window.run.queue.item(0, 2).text() == "running" and window.run.queue.item(0, 3).text() == \
                "1 / 10 points (10%)"
            assert window.run.values.rowCount() == 2 and window.run.values.item(0, 0).text() == "V_sd"
            assert window.log.text.toPlainText() == "14:00:00  Measurement 1 of 1: IV"
        window.poll_status()
        assert window.situation.kind == "ended" and window.run.title.text().endswith("(normally).")
    finally:
        if original is None:
            os.environ.pop("LAB_SCRIPTS_STATE_DIR", None)
        else:
            os.environ["LAB_SCRIPTS_STATE_DIR"] = original


def test_a_question_waiting_in_the_console_is_shown():
    seen = []

    def at_the_confirmation_screen():
        status._current.write()
        window = MainWindow(poll=False)                         # (looks in the real and the simulated folders)
        window.poll_status()
        seen.append((window.situation.kind, window.situation.simulated, window.run.question.isHidden(),
                     window.run.question.text(), window.run.screen.isHidden(), window.run.screen.toPlainText()))
    run_simulated(at_the_confirmation_screen)
    kind, simulated, hidden, text, screen_hidden, screen = seen[0]
    assert kind == "running" and simulated and not hidden, seen[0][:3]
    # (here its questions are typed with input(), not read key by key: the console only)
    assert text.startswith("The confirmation screen is waiting (since ") and \
        "answer it IN THE RUN'S CONSOLE (Press Enter to start, or type q to quit)" in text, text
    assert not screen_hidden and "READY TO START" in screen, "the screen in full, below"


SHORT_QUEUE = """
queue = [Sweep(name="smoke", axes=[Axis(control="V_sd", values=lin(-1e-3, 1e-3, 21))], hold={"V_g": 0.5},
               end={"V_g": 0.5}, lockin={"time_constant": 0.01, "settle": 10})]
"""


def test_the_panel_follows_a_real_time_run_in_another_process():
    """python main.py --simulate --real-time in a process of its own, as you would run it, while the window looks:
    waiting at the confirmation screen, running with the progress going up, then ended."""
    import subprocess
    from helpers import SCRIPTS
    with open(os.path.join(SCRIPTS, "main.py"), encoding="utf-8") as f:
        text = f.read()
    settings, block = text.split("# =======================\n#     Execution block")
    folder = tempfile.mkdtemp(prefix="test_panel_run_main_")
    path = os.path.join(folder, "main.py")
    with open(path, "w", encoding="utf-8") as f:
        f.write(settings + SHORT_QUEUE + "\n# =======================\n#     Execution block" + block)
    simulated_dir = tempfile.mkdtemp(prefix="test_panel_run_sim_")
    env = {**os.environ, "LAB_SCRIPTS_SIMULATED_DIR": simulated_dir, "PYTHONPATH": SCRIPTS}
    run = subprocess.Popen([sys.executable, "-X", "utf8", path, "--simulate", "--real-time"], cwd=SCRIPTS, env=env,
                           stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, text=True)
    window = MainWindow(poll=False, sources=[("simulated", simulated_dir)])
    seen = []
    try:
        run.stdin.write("c\n")                          # the wiring: the cables match
        run.stdin.flush()
        started = time.perf_counter()
        while time.perf_counter() - started < 120:
            window.poll_status()
            s = window.situation
            status_now = s.status or {}
            entry = (status_now.get("queue") or [{}])[0]
            seen.append((s.kind, status_now.get("stage"), entry.get("points_done", 0), bool(status_now.get("question"))))
            if s.kind == "running" and status_now.get("stage") == "waiting to start" and not run.stdin.closed:
                assert not window.run.question.isHidden() and "Press Enter" in window.run.question.text()
                run.stdin.write("\n")                   # start
                run.stdin.close()
            if s.kind == "ended":
                break
            APP.processEvents()
            time.sleep(0.1)
        run.wait(timeout=60)
    finally:
        if run.poll() is None:
            run.kill()
    kinds = [k for k, *_ in seen]
    assert kinds[-1] == "ended" and window.situation.simulated, seen[-3:]
    waiting = [x for x in seen if x[0] == "running" and x[1] == "waiting to start" and x[3]]
    running = [x[2] for x in seen if x[0] == "running" and x[1] == "running"]
    assert waiting, "seen waiting at the confirmation screen, with its question"
    assert len(running) >= 2 and running == sorted(running) and running[-1] > running[0], running
    assert window.run.queue.item(0, 2).text() == "completed" and window.run.queue.item(0, 3).text() == \
        "21 / 21 points (100%)"
    assert window.situation.title.endswith("(finished: 1 of 1 completed).") and run.returncode == 0
    assert "Done: run id" in window.log.text.toPlainText()


if __name__ == "__main__":
    run_tests(globals())
