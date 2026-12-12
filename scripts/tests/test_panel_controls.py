"""
The panel's controls: Stop now (as Ctrl+C) and Stop after this measurement (core/status.py's commands, gui/run_view.py,
gui/window.py). No instruments needed; the window is built off-screen.

Run from the scripts folder:      python tests/test_panel_controls.py

Checked:
  - the run acts on a command once, only if it is meant for it (its process AND start time) and recent; says what it
    did in its status, logs it, and removes the file; stop only while a measurement runs and no question waits (then
    as Ctrl+C: SIGINT in its own process); stop after this measurement, and its cancel;
  - the panel: when Stop now can be used (and why not), sending a command, the run's answer;
  - python main.py --simulate --real-time in a process of its own, with the window's buttons pressed: Stop now in the
    middle of a measurement (it stops as with Ctrl+C: cleanup completed, the lock free, how it ended said), and Stop
    after this measurement in a queue of two (the first completed, the second skipped).
"""

import json
import logging
import os
import signal
import subprocess
import sys
import tempfile
import time

import helpers  # noqa: F401  (sets up the import path, and a state folder of the tests' own)
from helpers import SCRIPTS, run_tests

os.environ["QT_QPA_PLATFORM"] = "offscreen"          # the window is built, never shown

from PyQt5 import QtWidgets  # noqa: E402

from core import run_lock, safety, status  # noqa: E402
from core.status import COMMAND_FILE, publishing  # noqa: E402
from gui import run_view  # noqa: E402
from gui.window import MainWindow  # noqa: E402

APP = QtWidgets.QApplication.instance() or QtWidgets.QApplication(sys.argv)


def leave(folder: str, publisher, command: str, ident: str, **changes) -> None:
    data = {"id": ident, "command": command, "process": os.getpid(), "started_unix": publisher.data["started_unix"],
            "sent_unix": time.time(), **changes}
    with open(os.path.join(folder, COMMAND_FILE), "w", encoding="utf-8") as f:
        json.dump(data, f)


def test_the_run_acts_on_a_command_once_only_if_it_is_for_it_and_says_what_it_did():
    folder = tempfile.mkdtemp()
    raised = []
    original = signal.signal(signal.SIGINT, lambda signum, frame: raised.append(signum))
    warned = []
    handler = logging.Handler()
    handler.emit = lambda record: warned.append(record.getMessage())
    root, level = logging.getLogger(), logging.getLogger().level
    root.addHandler(handler)
    root.setLevel(logging.WARNING)
    try:
        with publishing(program="python main.py", folder=folder) as publisher:
            def act(command, ident, **changes):
                leave(folder, publisher, command, ident, **changes)
                publisher.check_commands()
                assert not os.path.exists(os.path.join(folder, COMMAND_FILE)), "the file is removed"
                return publisher.data["commands"][-1]["done"] if publisher.data["commands"][-1]["id"] == ident else None
            assert act("stop", "a").startswith("not done: no measurement is running") and not raised
            status.stoppable(True)
            from core.ask import Question
            status.ask(Question("x", "", "?", None, None, "wait"), answerable=False)   # (typed at the console only)
            assert act("stop", "b").startswith("not done: a question is waiting") and not raised
            status.question(None)
            assert act("stop", "c", process=os.getpid() + 1).startswith("ignored: it was meant for another run")
            assert act("stop", "d", started_unix=1.0).startswith("ignored: it was meant for another run")
            assert act("stop", "e", sent_unix=time.time() - 60).startswith("ignored: it was sent more than 30 s ago")
            assert not raised
            assert act("stop", "f") == "stopping, as with Ctrl+C" and raised == [signal.SIGINT]
            assert status.stopped_from_panel() and publisher._snapshot()["stopping"]
            assert act("stop", "f2").startswith("not done: already stopping") and raised == [signal.SIGINT], \
                "a second stop would be a second Ctrl+C (e.g. cut the magnet's last ramp short): refused"
            answered = len(publisher.data["commands"])
            leave(folder, publisher, "stop", "f")                     # the same command again
            publisher.check_commands()
            assert len(publisher.data["commands"]) == answered and raised == [signal.SIGINT], "handled once"
            assert not os.path.exists(os.path.join(folder, COMMAND_FILE))
            assert act("stop_after", "g") == "will stop once this measurement has ended" and status.stop_after_asked()
            assert publisher._snapshot()["stop_after"]["asked"]
            assert act("cancel_stop_after", "h") == "will go on with the queue" and not status.stop_after_asked()
            assert act("dance", "i") == "ignored: unknown command 'dance'"
            assert [c["id"] for c in publisher._snapshot()["commands"]][-3:] == list("ghi")
        # Ctrl+C already pressed in the console: a stop from the panel would be a second one
        with publishing(program="python main.py", folder=folder) as publisher:
            status.stoppable(True)
            safety.reset_run_record()
            safety._ctrl_c["pressed"] = True              # (as the Ctrl+C handler records a press)
            try:
                leave(folder, publisher, "stop", "j")
                publisher.check_commands()
                assert publisher.data["commands"][-1]["done"].startswith("not done: already stopping")
                assert raised == [signal.SIGINT] and publisher._snapshot()["stopping"]
            finally:
                safety.reset_run_record()
    finally:
        signal.signal(signal.SIGINT, original)
        root.removeHandler(handler)
        root.setLevel(level)
    assert any(w.startswith("Stop asked from the panel") for w in warned), warned
    assert any("stop once this measurement has ended" in w for w in warned), warned
    assert any(w.startswith("A 'stop' from the panel was not acted on: not done: already stopping") for w in warned)
    assert any("not acted on: ignored: it was meant for another run" in w for w in warned), "refusals logged too"


def test_stop_after_from_the_console():
    """python tools/stop_after.py: the same as the panel's button, from another console (nothing only in the panel)."""
    import contextlib
    import io
    from tools import stop_after
    folder = tempfile.mkdtemp()
    original = os.environ.get("LAB_SCRIPTS_STATE_DIR")
    os.environ["LAB_SCRIPTS_STATE_DIR"] = folder
    shown = io.StringIO()
    try:
        with contextlib.redirect_stdout(shown):
            assert stop_after.main([]) == 1                         # nothing running
        assert shown.getvalue().startswith("No run is going on this PC")
        with run_lock.held("python main.py"), publishing(program="python main.py") as publisher:
            status.stage("waiting to start")
            publisher.write()                                       # (as the run does every half second)
            with contextlib.redirect_stdout(io.StringIO()) as said:
                assert stop_after.main([]) == 1
            assert said.getvalue().startswith("The queue hasn't started yet (stage: waiting to start)")
            status.stage("running")
            publisher.write()
            with contextlib.redirect_stdout(io.StringIO()) as said:
                assert stop_after.main([]) == 0, said.getvalue()
            assert "will stop once this measurement has ended" in said.getvalue() and status.stop_after_asked()
            with contextlib.redirect_stdout(io.StringIO()) as said:
                assert stop_after.main(["--cancel"]) == 0
            assert "will go on with the queue" in said.getvalue() and not status.stop_after_asked()
            assert publisher.data["commands"][-1]["command"] == "cancel_stop_after"
        with run_lock.held("python make_safe.py"):
            with contextlib.redirect_stdout(io.StringIO()) as said:
                assert stop_after.main([]) == 1
            assert said.getvalue().startswith("python make_safe.py is using the instruments; it takes no commands")
    finally:
        if original is None:
            os.environ.pop("LAB_SCRIPTS_STATE_DIR", None)
        else:
            os.environ["LAB_SCRIPTS_STATE_DIR"] = original


def test_when_stop_now_can_be_used_and_sending():
    running = {"stage": "running", "stoppable": True, "question": None, "process": 12, "started_unix": 3.5}
    Situation = run_view.Situation
    assert run_view.why_no_stop(Situation("running", "", status=running)) is None
    assert run_view.why_no_stop(Situation("ended", "", status=running)) == run_view.STOP_REASONS["not running"]
    assert run_view.why_no_stop(Situation("running", "", status={**running, "stage": "waiting to start"})) == \
        run_view.STOP_REASONS["not started"]
    assert run_view.why_no_stop(Situation("running", "", status={**running, "question": {"id": "q"}})) == \
        run_view.STOP_REASONS["question"]
    assert run_view.why_no_stop(Situation("running", "", status={**running, "stopping": True})) == \
        run_view.STOP_REASONS["stopping"], "already stopping: a second click would be a second Ctrl+C"
    assert run_view.why_no_stop(Situation("running", "", status={**running, "stoppable": False})) == \
        run_view.STOP_REASONS["between"]
    folder = tempfile.mkdtemp()
    ok, ident = run_view.send_command(folder, running, "stop_after")
    with open(os.path.join(folder, COMMAND_FILE), encoding="utf-8") as f:
        sent = json.load(f)
    assert ok and sent["id"] == ident and sent["command"] == "stop_after" and sent["process"] == 12 and \
        sent["started_unix"] == 3.5 and abs(sent["sent_unix"] - time.time()) < 5
    assert run_view.acknowledgement({"commands": [{"id": ident, "done": "x"}]}, ident) == {"id": ident, "done": "x"}
    assert run_view.acknowledgement({"commands": []}, ident) is None


# ---------------------------------------------------------------- with a real run in a process of its own

QUEUE = """
queue = [Sweep(name="{name}", axes=[Axis(control="V_sd", values=lin(-1e-3, 1e-3, {points}))], hold={{"V_g": 0.5}},
               end={{"V_g": 0.5}}, lockin={{"time_constant": 0.01, "settle": 10}}) for _ in range({count})]
"""


def start_run(points: int, count: int):
    """python main.py --simulate --real-time on a queue of `count` IVs of `points` points (~0.1 s each), in a process
    of its own; its answers come from stdin. Returns (the process, its simulated folder, a window looking at it)."""
    with open(os.path.join(SCRIPTS, "main.py"), encoding="utf-8") as f:
        settings, block = f.read().split("# =======================\n#     Execution block")
    path = os.path.join(tempfile.mkdtemp(prefix="test_controls_main_"), "main.py")
    with open(path, "w", encoding="utf-8") as f:
        f.write(settings + QUEUE.format(name="iv", points=points, count=count)
                + "\n# =======================\n#     Execution block" + block)
    folder = tempfile.mkdtemp(prefix="test_controls_sim_")
    run = subprocess.Popen([sys.executable, "-X", "utf8", path, "--simulate", "--real-time"], cwd=SCRIPTS,
                           env={**os.environ, "LAB_SCRIPTS_SIMULATED_DIR": folder, "PYTHONPATH": SCRIPTS},
                           stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, text=True)
    run.stdin.write("c\n")                               # the wiring: the cables match
    run.stdin.flush()
    window = MainWindow(poll=False, sources=[("simulated", folder)])
    window.run.confirm = lambda text: True              # (the dialog, answered yes)
    return run, folder, window


def follow(run, window, until, seconds: float = 120) -> None:
    """Look (as the panel does) until until(window) is true; start the queue when it waits at its confirmation."""
    started = time.perf_counter()
    while time.perf_counter() - started < seconds:
        window.poll_status()
        s = window.situation
        if s.kind == "running" and (s.status or {}).get("stage") == "waiting to start" and not run.stdin.closed:
            assert not window.run.stop_now.isEnabled() and not window.run.stop_after.isEnabled(), \
                "nothing to stop at the confirmation screen (type q there)"
            run.stdin.write("\n")
            run.stdin.close()
        if until(window):
            return
        APP.processEvents()
        time.sleep(0.1)
    raise AssertionError(f"not seen within {seconds} s: {window.situation.title} / {window.run.feedback.text()}")


def points_done(window) -> int:
    return ((window.situation.status or {}).get("queue") or [{}])[0].get("points_done", 0)


def test_stop_now_in_the_middle_of_a_measurement():
    run, folder, window = start_run(points=200, count=1)
    try:
        follow(run, window, lambda w: w.situation.kind == "running" and points_done(w) >= 5 and w.run.stop_now.isEnabled())
        window.run.ask_stop_now()                        # the button, its dialog answered yes
        assert window.run.feedback.text().startswith("Stop now: sent at")
        follow(run, window, lambda w: w.situation.kind == "ended" and "Stop now: stopping" in w.run.feedback.text())
        assert run.wait(timeout=60) == 1
    finally:
        if run.poll() is None:
            run.kill()
    data = window.situation.status
    entry = data["queue"][0]
    assert entry["status"] == "stopped (Stop from the panel, as Ctrl+C)" and 5 <= entry["points_done"] < 200, entry
    assert data["ended_how"] == "stopped from the panel (as Ctrl+C): the remaining measurements were skipped"
    assert window.run.feedback.text().startswith("Stop now: stopping, as with Ctrl+C (received ")
    assert run_lock.holder(folder) is None, "the lock is free"
    with open(data["log_file"], encoding="utf-8") as f:
        log = f.read()
    assert "Stop asked from the panel" in log and "Ctrl+C: stopping the measurement" not in log  # (printed, not logged)
    assert "NOT completed" not in log and "Cleanup did not complete" not in log, "everything returned to a safe state"


def test_stop_after_this_measurement():
    run, folder, window = start_run(points=40, count=2)
    try:
        follow(run, window, lambda w: w.situation.kind == "running" and (w.situation.status or {}).get("current") == 1
               and points_done(w) >= 3)
        window.run.ask_stop_after()
        follow(run, window, lambda w: (w.situation.status or {}).get("stop_after") is not None)
        assert window.run.stop_after.text() == "Don't stop after this measurement"
        assert window.run.feedback.text().startswith("Stop after this measurement: will stop once this measurement")
        follow(run, window, lambda w: w.situation.kind == "ended")
        assert run.wait(timeout=60) == 0
    finally:
        if run.poll() is None:
            run.kill()
    data = window.situation.status
    assert [e["status"] for e in data["queue"]] == ["completed", "skipped"], data["queue"]
    assert data["ended_how"] == "stopped after measurement 1, as asked from the panel: 1 of 2 completed, the rest " \
                               "skipped", data["ended_how"]


# ---------------------------------------------------------------- Make safe (5b)

class FakeProcess:
    """Stands in for the make_safe.py window the panel opens (the tests never open one)."""
    def __init__(self):
        self.ended = None

    def poll(self):
        return self.ended


def test_when_make_safe_can_be_opened():
    assert run_view.why_no_make_safe(None, False, True) is None
    assert run_view.why_no_make_safe({"state": "running", "program": "python main.py"}, False, True).startswith(
        "Not while python main.py is using the instruments")
    assert run_view.why_no_make_safe(None, True, True).startswith("make_safe.py is still open")
    assert run_view.why_no_make_safe(None, False, False).startswith("This panel can only open a console window on "
                                                                     "Windows")


def test_the_panel_opens_make_safe_only_when_the_real_instruments_are_free():
    from config.wiring_state import state_folder
    real, simulated = state_folder(), tempfile.mkdtemp()
    window = MainWindow(poll=False, sources=[("real", real), ("simulated", simulated)])
    opened = []
    window.launch = lambda: opened.append(FakeProcess()) or opened[-1]
    window.poll_status()
    assert window.run.make_safe.isEnabled(), window.run.make_safe.toolTip()
    with run_lock.held("python main.py", operator="Jo"):            # a real run: no
        window.poll_status()
        assert not window.run.make_safe.isEnabled() and "python main.py is using" in window.run.make_safe.toolTip()
        window.run.ask_make_safe()                                   # (even if clicked: refused, nothing opened)
        assert not opened and "couldn't be opened" in window.run.feedback.text()
    os.environ["LAB_SCRIPTS_STATE_DIR"], kept = simulated, os.environ["LAB_SCRIPTS_STATE_DIR"]
    try:
        with run_lock.held("python main.py --simulate"):             # a simulated run: the real instruments are free
            os.environ["LAB_SCRIPTS_STATE_DIR"] = kept
            window.poll_status()
            assert window.run.make_safe.isEnabled()
    finally:
        os.environ["LAB_SCRIPTS_STATE_DIR"] = kept
    window.run.ask_make_safe()
    assert len(opened) == 1 and window.run.feedback.text().startswith("make_safe.py opened in a window of its own")
    window.poll_status()
    assert not window.run.make_safe.isEnabled() and "still open" in window.run.make_safe.toolTip()
    opened[0].ended = 0                                              # its window closed
    window.poll_status()
    assert window.run.make_safe.isEnabled()


def test_how_make_safe_is_opened():
    import gui.window as window_mod
    seen = {}
    original = subprocess.Popen

    def popen(args, **kwargs):
        seen.update(args=args, **kwargs)
        return FakeProcess()
    subprocess.Popen = popen
    try:
        window_mod.launch_make_safe()
    finally:
        subprocess.Popen = original
    assert seen["args"] == [sys.executable, "-X", "utf8", "make_safe.py", "--keep-open"], seen["args"]
    assert seen["cwd"] == SCRIPTS and seen["creationflags"] == subprocess.CREATE_NEW_CONSOLE
    assert "env" not in seen, "the panel's environment passed on as it is"


def test_make_safe_keep_open_waits_however_it_ends():
    import contextlib
    import io
    import make_safe
    for outcome, expected in ((lambda: None, 0), (lambda: 1, 1), (lambda: 1 / 0, 1)):
        waited = []
        with contextlib.redirect_stdout(io.StringIO()) as said, contextlib.redirect_stderr(io.StringIO()) as errors:
            code = make_safe.run_keeping_open(outcome, wait=lambda prompt: waited.append(prompt))
        assert code == expected and waited == ["\nPress Enter to close this window. "], (code, waited)
    assert "ZeroDivisionError" in errors.getvalue() and "check the outputs by hand" in said.getvalue()

    def ctrl_c():
        raise KeyboardInterrupt
    waited = []
    assert make_safe.run_keeping_open(ctrl_c, wait=lambda prompt: waited.append(prompt)) == 1 and waited

    def closed(prompt):
        raise EOFError
    assert make_safe.run_keeping_open(lambda: None, wait=closed) == 0


def test_make_safe_keep_open_refused_while_the_instruments_are_in_use():
    """python make_safe.py --keep-open, as the panel opens it (here without a window of its own), while another
    program holds the lock: refused before connecting anything, then it waits for Enter."""
    folder = tempfile.mkdtemp()
    kept = os.environ["LAB_SCRIPTS_STATE_DIR"]
    os.environ["LAB_SCRIPTS_STATE_DIR"] = folder
    try:
        with run_lock.held("python main.py", operator="Sam"):
            run = subprocess.run([sys.executable, "-X", "utf8", "make_safe.py", "--keep-open"], cwd=SCRIPTS,
                                 input="\n", capture_output=True, text=True, encoding="utf-8", timeout=120)
    finally:
        os.environ["LAB_SCRIPTS_STATE_DIR"] = kept
    said = run.stdout + run.stderr
    assert run.returncode == 1, said
    assert "Another program is using the instruments: python main.py" in said and "by Sam" in said, said
    assert "Press Enter to close this window" in said and "Connecting to" not in said, said


if __name__ == "__main__":
    run_tests(globals())
