"""
Answering a run's questions from the panel as well as the console (core/ask.py, core/keyboard.py, core/status.py,
gui/run_view.py, gui/window.py). No instruments needed; the window is built off-screen.

Run from the scripts folder:      python tests/test_panel_answers.py

Checked:
  - during a run, a question read key by key: the panel's answer is taken (printed in the console, logged, kept as
    who answered); the console first: a later panel answer is refused; a wrong option refused; the confirmation
    screen only in the console; Ctrl+C at a question; Stop now during a question;
  - not during a run, or with input() replaced (the tests' own): input(), as always;
  - the panel: the answers offered (with what each does, from the question's words), "are you sure?" for all but
    the safe one, what is sent;
  - python main.py --simulate --real-time in a HIDDEN console of its own (so it reads keys, as in the lab): the
    wiring question and "the gate is outside its limits" answered with the window's buttons, the confirmation
    screen with Enter typed into that console (tests/console_input.py).
"""

import builtins
import contextlib
import io
import json
import logging
import os
import signal
import subprocess
import sys
import tempfile
import threading
import time

import helpers  # noqa: F401  (sets up the import path, and a state folder of the tests' own)
from helpers import SCRIPTS, refused, run_tests

os.environ["QT_QPA_PLATFORM"] = "offscreen"          # the window is built, never shown

from PyQt5 import QtWidgets  # noqa: E402

from core import ask, status  # noqa: E402
from core.ask import ConsoleAsker, Question  # noqa: E402
from core.status import COMMAND_FILE, STATUS_FILE, publishing  # noqa: E402
from gui import run_view  # noqa: E402
from gui.window import MainWindow  # noqa: E402

APP = QtWidgets.QApplication.instance() or QtWidgets.QApplication(sys.argv)
GATE = ("\n[WARNING] The gate (auxout 0) is currently at 0 V, OUTSIDE your gate limits (0.4, 0.6) V.\n"
        "  [r] ramp the gate to the nearest limit, 0.4 V (steps of 0.05 V, bias must be at 0)\n"
        "  [m] I'll fix it myself (LabOne, by hand...), then re-check\n  [a] abort the run")


class Keys:
    """A stand-in console keyboard (core/keyboard.read_line): `script` gives the keys pressed at each look."""

    def __init__(self, script=()):
        self.buffer, self.script = [], list(script)

    def available(self):
        if not self.buffer and self.script:
            self.buffer.extend(self.script.pop(0))
        return bool(self.buffer)

    def read(self):
        return self.buffer.pop(0)

    def write(self, text):
        pass

    def discard_typeahead(self):
        self.buffer.clear()


@contextlib.contextmanager
def a_run(keys):
    """A run publishing (in a folder of its own), its questions read from `keys`. Yields (publisher, folder)."""
    folder = tempfile.mkdtemp()
    ConsoleAsker.keys = keys
    try:
        with publishing(program="python main.py", folder=folder) as publisher:
            yield publisher, folder
    finally:
        ConsoleAsker.keys = None


def answer_from_the_panel(folder, value, after=0.3):
    """In a moment, as the panel would: read the status, send `value` for the question waiting then."""
    def send():
        for _ in range(100):
            data = status.read_status(folder)
            if data and data.get("question"):
                status.send_command(folder, data, "answer", serial=data["question"]["serial"], value=value)
                return
            threading.Event().wait(0.05)
    timer = threading.Timer(after, send)
    timer.start()
    return timer


def acknowledgements(publisher):
    return [c["done"] for c in publisher._snapshot()["commands"]]


def test_the_panels_answer_is_taken_and_said():
    warned = []
    handler = logging.Handler()
    handler.emit = lambda record: warned.append(record.getMessage())
    root, level = logging.getLogger(), logging.getLogger().level
    root.addHandler(handler)
    root.setLevel(logging.WARNING)
    try:
        with a_run(Keys()) as (publisher, folder):
            timer = answer_from_the_panel(folder, "R")
            shown = io.StringIO()
            with contextlib.redirect_stdout(shown):
                reply = ask.choose("gate_outside_limits", GATE, options=("r", "m", "a"), prompt="Choose r / m / a: ",
                                   safe="a")
            timer.join()
            assert reply == "r", reply
            assert "Answered from the panel: r" in shown.getvalue()
            data = publisher._snapshot()
            assert data["question"] is None and data["last_answer"]["by"] == "the panel"
            assert data["last_answer"]["id"] == "gate_outside_limits" and data["last_answer"]["value"] == "r"
            assert acknowledgements(publisher) == ["answered: r"]
    finally:
        root.removeHandler(handler)
        root.setLevel(level)
    assert "Answer from the panel to 'gate_outside_limits': r" in warned, warned


def test_the_console_first_then_the_panel_too_late():
    with a_run(Keys(["a\r"])) as (publisher, folder):
        with contextlib.redirect_stdout(io.StringIO()):
            assert ask.choose("gate_outside_limits", GATE, options=("r", "m", "a"), prompt="?", safe="a") == "a"
        last = publisher._snapshot()["last_answer"]
        assert last["by"] == "the console" and last["value"] == "a"
        status.send_command(folder, {"process": os.getpid(), "started_unix": publisher.data["started_unix"]},
                            "answer", serial=last["serial"], value="r")
        publisher.check_commands()
        assert acknowledgements(publisher)[-1].startswith("not done: that question isn't waiting any more")
    # An answer meant for the FIRST question, arriving while the next one waits: refused, never taken for it
    with a_run(Keys(["" for _ in range(60)] + ["a\r"])) as (publisher, folder):
        first = status.ask(Question("gate_outside_limits", GATE, "?", ("r", "m", "a"), "a"), answerable=True)
        status.answered(first, "the console", "a")

        def late():
            threading.Event().wait(0.3)
            status.send_command(folder, {"process": os.getpid(), "started_unix": publisher.data["started_unix"]},
                                "answer", serial=first, value="r")
        sender = threading.Thread(target=late)
        sender.start()
        with contextlib.redirect_stdout(io.StringIO()):
            assert ask.choose("gate_outside_limits", GATE, options=("r", "m", "a"), prompt="?", safe="a") == "a"
        sender.join()
        assert acknowledgements(publisher)[-1].startswith("not done: that question isn't waiting any more")
        assert publisher._snapshot()["last_answer"]["by"] == "the console"


def test_a_wrong_option_and_the_confirmation_screen_are_refused():
    looks = ["" for _ in range(60)] + ["\r"]                   # Enter typed after about 3 s
    with a_run(Keys(looks)) as (publisher, folder):
        timer = answer_from_the_panel(folder, "")
        with contextlib.redirect_stdout(io.StringIO()):
            assert ask.choose("start_queue", "READY", options=("", "q"), prompt="Press Enter: ", safe="q") == ""
        timer.join()
        assert acknowledgements(publisher)[-1] == "not done: this question can only be answered in the run's console"
        assert publisher._snapshot()["last_answer"]["by"] == "the console"
    looks = ["" for _ in range(60)] + ["a\r"]
    with a_run(Keys(looks)) as (publisher, folder):
        timer = answer_from_the_panel(folder, "x")
        with contextlib.redirect_stdout(io.StringIO()):
            assert ask.choose("gate_outside_limits", GATE, options=("r", "m", "a"), prompt="?", safe="a") == "a"
        timer.join()
        assert acknowledgements(publisher)[-1] == "not done: 'x' isn't one of the options (r, m, a)"


def test_typed_as_always_when_not_a_run_or_input_is_replaced():
    original, typed = builtins.input, []
    builtins.input = lambda prompt="": typed.append(prompt) or "m"
    try:
        with contextlib.redirect_stdout(io.StringIO()):
            assert ask.choose("gate_outside_limits", GATE, options=("r", "m", "a"), prompt="P1: ", safe="a") == "m"
            with a_run(Keys(["a\r"])) as (publisher, folder):           # a run, but input() is the tests' own
                assert ask.choose("gate_outside_limits", GATE, options=("r", "m", "a"), prompt="P2: ", safe="a") == "m"
                assert publisher._snapshot()["last_answer"]["by"] == "the console"
                assert not publisher.data.get("question"), "and not answerable from the panel meanwhile"
    finally:
        builtins.input = original
    assert typed == ["P1: ", "P2: "]


def test_the_way_back_to_plain_typing():
    """LAB_SCRIPTS_PLAIN_INPUT=1 (in the run's console): questions typed with input(), as before."""
    asker = ConsoleAsker()
    with a_run(Keys()):
        try:
            for value, reads_keys in (("", True), ("0", True), ("1", False), ("yes", False)):
                os.environ[ask.PLAIN_INPUT] = value
                assert asker._reads_keys() is reads_keys, (value, reads_keys)
        finally:
            os.environ.pop(ask.PLAIN_INPUT, None)
        assert asker._reads_keys()


def test_ctrl_c_at_a_question_and_stop_now_during_one():
    def ctrl_c(signum, frame):
        raise KeyboardInterrupt
    original = signal.signal(signal.SIGINT, ctrl_c)
    try:
        with a_run(Keys(["", "\x03"])) as (publisher, folder):
            with contextlib.redirect_stdout(io.StringIO()):
                refused(lambda: ask.choose("gate_outside_limits", GATE, options=("r", "m", "a"), prompt="?", safe="a"),
                        "", KeyboardInterrupt)
            assert publisher._snapshot()["question"] is None, "no question waits any more"
            # Stop now while a question read key by key waits: allowed (its wait ends at once)
            raised = []
            signal.signal(signal.SIGINT, lambda signum, frame: raised.append(signum))
            status.stoppable(True)
            status.ask(Question("gate_outside_limits", GATE, "?", ("r", "m", "a"), "a"), answerable=True)
            with open(os.path.join(folder, COMMAND_FILE), "w", encoding="utf-8") as f:
                json.dump({"id": "s", "command": "stop", "process": os.getpid(),
                           "started_unix": publisher.data["started_unix"], "sent_unix": time.time()}, f)
            publisher.check_commands()
            assert acknowledgements(publisher)[-1] == "stopping, as with Ctrl+C" and raised == [signal.SIGINT]
            status.stoppable(False)
    finally:
        signal.signal(signal.SIGINT, original)


# ---------------------------------------------------------------- the panel's side

def test_the_answers_the_panel_offers():
    gate = {"kind": "choose", "message": GATE, "prompt": "Choose r / m / a: ", "options": ["r", "m", "a"], "safe": "a"}
    offered = run_view.choices(gate)
    assert [(c.value, c.confirm) for c in offered] == [("r", True), ("m", True), ("a", False)]
    assert offered[0].label == "r: ramp the gate to the nearest limit, 0.4 V (steps of 0.05 V, bias must be at 0)"
    temperature = {"kind": "choose", "message": "", "options": ["w", "g", "a"], "safe": "a",
                   "prompt": "Type w to wait another 1 h 00 min, g to go on anyway, or a to stop this measurement "
                             "(the heater is left as it is): "}
    assert [c.label for c in run_view.choices(temperature)] == [
        "w: wait another 1 h 00 min", "g: go on anyway", "a: stop this measurement (the heater is left as it is)"]
    heater = {"kind": "choose", "message": "", "prompt": "Continue anyway? (y/n): ", "options": ["y", "n"], "safe": "n"}
    assert [(c.label, c.confirm) for c in run_view.choices(heater)] == [("y: yes", True), ("n: no", False)]
    assert [c.label for c in run_view.choices({"kind": "wait", "options": None})] == ["Done (as Enter)"]
    running = {"stage": "running", "question": {**gate, "serial": 3, "id": "gate_outside_limits",
                                                "answerable_from_panel": True}}
    assert run_view.why_no_answer(run_view.Situation("running", "", status=running)) is None
    console_only = {**running, "question": {**running["question"], "answerable_from_panel": False}}
    assert run_view.why_no_answer(run_view.Situation("running", "", status=console_only)).startswith("Answer it in")
    start = {**running, "question": {**running["question"], "id": "start_queue"}}
    assert run_view.why_no_answer(run_view.Situation("running", "", status=start)).startswith("The confirmation")


def test_the_window_offers_the_answers_and_asks_first():
    gate = {"kind": "choose", "message": GATE, "prompt": "Choose r / m / a: ", "options": ["r", "m", "a"], "safe": "a",
            "serial": 7, "id": "gate_outside_limits", "answerable_from_panel": True, "since": "14:00:00"}
    window = MainWindow(poll=False, sources=[("real", tempfile.mkdtemp())])
    sent, asked = [], []
    window.run.send = lambda command, **fields: sent.append((command, fields)) or (True, "id1")
    window.run.confirm = lambda text: asked.append(text) or True
    situation = run_view.Situation("running", "RUNNING", status={"stage": "running", "question": gate, "queue": [],
                                                                  "values": {}, "stoppable": True})
    window.run.show_situation(situation, time.time())
    labels = [button.text() for button in window.run.answer_buttons]
    assert labels[0].startswith("r: ramp the gate") and labels[2] == "a: abort the run", labels
    assert "answer it here (below) or in the run's console" in window.run.question.text()
    window.run.answer_buttons[2].click()                             # a: the safe answer, not asked
    assert not asked and sent[-1] == ("answer", {"serial": 7, "value": "a"})
    window.run.answer_buttons[0].click()                             # r: asked first
    assert asked and "r: ramp the gate" in asked[0] and sent[-1] == ("answer", {"serial": 7, "value": "r"})
    assert window.run.stop_now.isEnabled(), "Stop now works during a question read key by key"


def test_a_typed_answer_and_done_from_the_window():
    """wiring_rewired (type 'rewired') and the press-Enter questions (e.g. gate_fix_by_hand)."""
    window = MainWindow(poll=False, sources=[("real", tempfile.mkdtemp())])
    sent, asked = [], []
    window.run.send = lambda command, **fields: sent.append((command, fields)) or (True, "id")
    window.run.confirm = lambda text: asked.append(text) or True
    rewired = {"kind": "text", "message": "Re-cable, then type rewired.", "prompt": "Type rewired: ", "options": None,
               "safe": "", "serial": 4, "id": "wiring_rewired", "answerable_from_panel": True, "since": "14:00:00"}
    running = {"stage": "running", "queue": [], "values": {}, "stoppable": True}
    window.run.show_situation(run_view.Situation("running", "", status={**running, "question": rewired}), time.time())
    assert not window.run.answer_text.isHidden() and not window.run.answer_buttons
    window.run.answer_text.setText(" rewired ")
    window.run.answer_send.click()
    assert sent[-1] == ("answer", {"serial": 4, "value": "rewired"}) and "Re-cable" in asked[-1]
    fix = {"kind": "wait", "message": "", "prompt": "Fix the gate, then press Enter to re-check: ", "options": None,
           "safe": None, "serial": 5, "id": "gate_fix_by_hand", "answerable_from_panel": True, "since": "14:01:00"}
    window.run.show_situation(run_view.Situation("running", "", status={**running, "question": fix}), time.time())
    assert [b.text() for b in window.run.answer_buttons] == ["Done (as Enter)"] and window.run.answer_text.isHidden()
    window.run.answer_buttons[0].click()
    assert sent[-1] == ("answer", {"serial": 5, "value": ""}) and len(asked) == 2, "Done: asked first, sent as Enter"


# ---------------------------------------------------------------- a real run, in a hidden console of its own

QUEUE = """
device_limits = {**device_limits, "V_g": (0.4, 0.6)}      # the simulated gate starts at 0 V: outside
queue = [Sweep(name="iv", axes=[Axis(control="V_sd", values=lin(-1e-3, 1e-3, 11))], hold={"V_g": 0.5},
               end={"V_g": 0.5}, lockin={"time_constant": 0.01, "settle": 10})]
"""


def type_into(process_id: int, keys: str) -> None:
    assert subprocess.run([sys.executable, os.path.join(SCRIPTS, "tests", "console_input.py"), str(process_id), keys],
                          timeout=30).returncode == 0


def test_a_real_run_answered_from_the_panel_and_its_console():
    with open(os.path.join(SCRIPTS, "main.py"), encoding="utf-8") as f:
        settings, block = f.read().split("# =======================\n#     Execution block")
    path = os.path.join(tempfile.mkdtemp(prefix="test_answers_main_"), "main.py")
    with open(path, "w", encoding="utf-8") as f:
        f.write(settings + QUEUE + "\n# =======================\n#     Execution block" + block)
    folder = tempfile.mkdtemp(prefix="test_answers_sim_")
    hidden = subprocess.STARTUPINFO()
    hidden.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    hidden.wShowWindow = 0                                            # SW_HIDE
    run = subprocess.Popen([sys.executable, "-X", "utf8", path, "--simulate", "--real-time"], cwd=SCRIPTS,
                           env={**os.environ, "LAB_SCRIPTS_SIMULATED_DIR": folder, "PYTHONPATH": SCRIPTS},
                           creationflags=subprocess.CREATE_NEW_CONSOLE, startupinfo=hidden)
    window = MainWindow(poll=False, sources=[("simulated", folder)])
    window.run.confirm = lambda text: True
    answered = []
    try:
        started = time.perf_counter()
        while time.perf_counter() - started < 120:
            window.poll_status()
            s = window.situation
            asked = (s.status or {}).get("question") if s.kind == "running" else None
            if asked and asked["serial"] not in [a[0] for a in answered]:
                if asked["id"] == "start_queue":
                    assert not window.run.answer_buttons, "the confirmation screen: the console only"
                    type_into(run.pid, "\\r")                         # Enter, typed in its console
                    answered.append((asked["serial"], "start_queue", "console"))
                elif asked["id"] in ("wiring_unknown", "gate_outside_limits"):
                    assert asked["answerable_from_panel"], asked
                    want = {"wiring_unknown": "c", "gate_outside_limits": "r"}[asked["id"]]
                    button = next(b for b in window.run.answer_buttons if b.text().startswith(f"{want}:"))
                    button.click()
                    answered.append((asked["serial"], asked["id"], "panel"))
            if s.kind == "ended":
                break
            APP.processEvents()
            time.sleep(0.1)
        assert run.wait(timeout=60) == 0
    finally:
        if run.poll() is None:
            run.kill()
    assert [a[1] for a in answered] == ["wiring_unknown", "start_queue", "gate_outside_limits"], answered
    data = window.situation.status
    assert data["ended_how"] == "finished: 1 of 1 completed", data["ended_how"]
    assert data["last_answer"]["id"] == "gate_outside_limits" and data["last_answer"]["by"] == "the panel"
    with open(data["log_file"], encoding="utf-8") as f:
        log = f.read()
    assert "Answer from the panel to 'wiring_unknown': c" in log and \
        "Answer from the panel to 'gate_outside_limits': r" in log and "Ramping the gate from 0 V to 0.4 V" in log


if __name__ == "__main__":
    run_tests(globals())
