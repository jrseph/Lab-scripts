"""
The panel's Start buttons (Plan tab): python main.py (or --simulate) opened in a console window of its own
(gui/plan_view.why_no_start, gui/window.py). No instruments needed; the window is built off-screen and never opens a
console (the launch is replaced), except where said.

Run from the scripts folder:      python tests/test_panel_start.py

Checked:
  - when each button can be used, and why not (Windows only; not while that lock is held; not while checking, or
    with problems, or an empty queue; not twice before the run has started; never for a main.py that doesn't pass
    its command line on to run_main, read from its code: an old one would ignore --simulate);
  - the real one asks first, the simulated one doesn't; asked again after the question; what the panel says;
  - a run the panel opened counts as started once its status is newer, or after START_WAIT_S (said so);
  - how it is opened (cmd /k in a console window of its own, the panel's environment), and that cmd passes the command
    line on intact (run with /c and --help: nothing starts);
  - a run started with --from-panel says so in its log.
"""

import json
import os
import subprocess
import sys
import tempfile
import time

import helpers  # noqa: F401  (sets up the import path, and a state folder of the tests' own)
from helpers import SCRIPTS, run_tests

os.environ["QT_QPA_PLATFORM"] = "offscreen"          # the window is built, never shown

from PyQt5 import QtWidgets  # noqa: E402

from core import run_lock  # noqa: E402
from gui import plan_view  # noqa: E402
from gui import window as window_mod  # noqa: E402
from gui.window import MainWindow  # noqa: E402

APP = QtWidgets.QApplication.instance() or QtWidgets.QApplication(sys.argv)

GOOD = {"error": None, "problems": 0, "measurements": [{"number": 1}], "passes_command_line": True}


def test_when_a_start_button_can_be_used():
    why = plan_view.why_no_start
    assert why(False, None, False, GOOD, True) is None and why(True, None, False, GOOD, True) is None
    assert why(False, None, False, GOOD, False).startswith("This panel can only open a console window on Windows: "
                                                           "run  python main.py  in a terminal")
    assert "python main.py --simulate  in a terminal" in why(True, None, False, GOOD, False)
    held = {"state": "running", "program": "make_safe.py"}
    assert why(False, held, False, GOOD, True) == "Not while make_safe.py is using the instruments."
    assert why(True, {**held, "program": "python main.py --simulate"}, False, GOOD, True) == \
        "Not while python main.py --simulate is using the simulated instruments."
    assert why(False, {"state": "free"}, False, GOOD, True) is None, "only a lock held by a running program counts"
    assert why(False, None, False, GOOD, True, opened_at="10:31:02") == \
        "python main.py was opened at 10:31:02: it shows in the Run tab once it has started."
    assert why(False, None, True, GOOD, True) == "Wait for the check of your latest save."
    assert why(False, None, False, None, True).startswith("The files can't be checked")
    assert why(False, None, False, {**GOOD, "problems": 2}, True).startswith("The check found problems")
    assert why(False, None, False, {**GOOD, "error": "bad wiring", "measurements": []}, True).startswith(
        "The check found problems")
    assert why(False, None, False, {**GOOD, "measurements": []}, True) == "The queue is empty."
    for old in ({**GOOD, "passes_command_line": False}, {k: v for k, v in GOOD.items() if k != "passes_command_line"}):
        for simulated in (False, True):          # (an old main.py would ignore --simulate: a REAL run)
            assert why(simulated, None, False, old, True).startswith("This main.py is older than the code")


OLD_STYLE = {
    "the repository's": None,                                   # (scripts/main.py itself)
    "run_main without command_line": "from engine.run import run_main\nif __name__ == '__main__':\n"
                                     "    sys.exit(run_main(**settings))\n",
    "its own execution block": "if __name__ == '__main__':\n    station = initialise_station()\n    run(queue)\n",
    "a syntax error": "queue = [\n",
}


def test_which_main_py_passes_its_command_line_on():
    """gui/plan_check.passes_command_line reads main.py's code, never runs it: only one that hands what was typed on
    to run_main (command_line=...) may be started by the panel."""
    from gui.plan_check import passes_command_line
    folder = tempfile.mkdtemp(prefix="test_old_main_")
    for label, text in OLD_STYLE.items():
        if text is None:
            path = os.path.join(SCRIPTS, "main.py")
        else:
            path = os.path.join(folder, f"{len(os.listdir(folder))}.py")
            with open(path, "w", encoding="utf-8") as f:
                f.write("import sys\n" + text)
        assert passes_command_line(path) == (text is None), label
    assert not passes_command_line(os.path.join(folder, "missing.py"))


def test_the_plan_check_says_whether_main_py_passes_it_on():
    """The Plan tab's check (python -m gui.plan_check, as the panel runs it) on the repository's main.py."""
    out = os.path.join(tempfile.mkdtemp(), "check.json")
    run = subprocess.run([sys.executable, "-X", "utf8", "-m", "gui.plan_check", out], cwd=SCRIPTS,
                         capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=300)
    assert run.returncode == 0, run.stderr
    with open(out, encoding="utf-8") as f:
        assert json.load(f)["passes_command_line"] is True


def make_window():
    """A window with nothing polled, a good check shown, and a launch that only records what it was asked."""
    window = MainWindow(poll=False, sources=[("real", tempfile.mkdtemp()), ("simulated", tempfile.mkdtemp())])
    plan = window.plan
    plan.can_open_console = True
    plan.last_data = GOOD
    asked, launched = [], []
    plan.confirm = lambda text: asked.append(text) or plan.answer_yes
    plan.answer_yes = True
    window.launch_run = lambda simulated: launched.append(simulated)
    plan.show_start()
    return window, plan, asked, launched


def test_the_start_buttons():
    window, plan, asked, launched = make_window()
    assert plan.start_real.isEnabled() and plan.start_simulated.isEnabled()
    assert plan.start_real.toolTip().startswith("Opens  python main.py  in a console window of its own")

    plan.answer_yes = False                                       # the real one: asked first; "No": nothing opened
    plan.ask_start("real")
    assert len(asked) == 1 and asked[0].startswith("Start the queue on the REAL instruments?") and not launched
    plan.answer_yes = True
    plan.ask_start("real")
    assert launched == [False] and len(asked) == 2
    assert plan.start_feedback.text().startswith("python main.py opened in a window of its own at ")
    assert "answer them in the Run tab (or in its window)" in plan.start_feedback.text()
    assert "Nothing moves before the confirmation screen is answered" in plan.start_feedback.text()
    assert not plan.start_real.isEnabled() and "was opened at" in plan.start_real.toolTip(), "not twice"
    assert plan.start_simulated.isEnabled(), "the simulated lab is separate"
    plan.ask_start("real")                                        # (even if clicked: not opened again)
    assert launched == [False] and "not opened" in plan.start_feedback.text()

    plan.ask_start("simulated")                                   # no question for the simulated one
    assert launched == [False, True] and len(asked) == 2, asked
    assert "connects the simulated instruments" in plan.start_feedback.text()

    # Once its status is newer than the moment it was opened: started (then its lock says whether it may start again)
    opened_real = plan.opened["real"][0]
    plan.runs_seen([("real", {"state": "running", "program": "python main.py"}, {"started_unix": opened_real + 2}),
                    ("simulated", None, {"started_unix": opened_real - 100})], time.time())
    assert plan.opened["real"] is None and plan.opened["simulated"] is not None
    assert not plan.start_real.isEnabled() and plan.start_real.toolTip() == \
        "Not while python main.py is using the instruments."
    plan.runs_seen([("real", None, {"started_unix": opened_real + 2})], time.time())
    assert plan.start_real.isEnabled(), "the run ended: it may be started again"

    # One that never starts: after START_WAIT_S, said so, and the button can be used again
    plan.runs_seen([("simulated", None, None)], time.time() + window_mod.START_WAIT_S + 1)
    assert plan.opened["simulated"] is None and plan.start_simulated.isEnabled()
    assert "hasn't started after" in plan.start_feedback.text() and "look in its window" in plan.start_feedback.text()


def test_the_start_buttons_follow_the_check():
    window, plan, asked, launched = make_window()
    plan.pending = True                                           # a save while a check runs
    plan.show_start()
    assert not plan.start_real.isEnabled() and plan.start_real.toolTip() == "Wait for the check of your latest save."
    plan.pending = False
    plan.last_data = {**GOOD, "problems": 1}
    plan.show_start()
    assert not plan.start_simulated.isEnabled() and plan.start_simulated.toolTip().startswith("The check found problems")
    plan.show_failure("SyntaxError: invalid syntax (main.py, line 12)")
    assert plan.last_data is None and not plan.start_real.isEnabled()
    plan.ask_start("simulated")                                   # (even if clicked: not opened)
    assert not launched and plan.start_feedback.text().startswith("python main.py --simulate: not opened. The files")

    def refused(simulated):
        raise OSError("no console")
    plan.last_data = GOOD
    window.launch_run = refused
    plan.ask_start("simulated")
    assert plan.start_feedback.text() == "python main.py --simulate couldn't be opened (no console): run it in a terminal."
    assert plan.opened["simulated"] is None and plan.start_simulated.isEnabled()


def test_how_a_run_is_opened():
    seen = {}
    original = subprocess.Popen

    def popen(args, **kwargs):
        seen.update(args=args, **kwargs)
    subprocess.Popen = popen
    try:
        window_mod.launch_main(True)
    finally:
        subprocess.Popen = original
    assert seen["args"] == window_mod.main_command(True), seen["args"]
    assert seen["cwd"] == SCRIPTS and seen["creationflags"] == subprocess.CREATE_NEW_CONSOLE
    assert "env" not in seen, "the panel's environment passed on as it is"
    for simulated in (False, True):
        command = window_mod.main_command(simulated)
        assert f'"{sys.executable}" -X utf8 main.py{" --simulate" if simulated else ""} --from-panel"' in command
        assert ' /s /k "title python main.py' in command, "kept open when the run ends"


def test_cmd_passes_the_command_line_on_intact():
    """The same command line, with /c and --help: python main.py prints its usage and nothing starts."""
    if os.name != "nt":
        return
    for simulated in (False, True):
        command = window_mod.main_command(simulated, keep_open=False).replace('--from-panel"', '--from-panel --help"')
        run = subprocess.run(command, cwd=SCRIPTS, capture_output=True, text=True, encoding="utf-8",
                             errors="replace", timeout=180)
        said = run.stdout + run.stderr
        assert run.returncode == 0 and "usage: python main.py" in said and "--from-panel" in said, said


QUEUE = """
queue = [Sweep(name="iv", axes=[Axis(control="V_sd", values=lin(-1e-3, 1e-3, 5))], hold={"V_g": 0.5},
               end={"V_g": 0.5}, lockin={"time_constant": 0.01, "settle": 10})]
"""


def test_a_run_started_from_the_panel_says_so_in_its_log():
    with open(os.path.join(SCRIPTS, "main.py"), encoding="utf-8") as f:
        settings, block = f.read().split("# =======================\n#     Execution block")
    path = os.path.join(tempfile.mkdtemp(prefix="test_start_main_"), "main.py")
    with open(path, "w", encoding="utf-8") as f:
        f.write(settings + QUEUE + "\n# =======================\n#     Execution block" + block)
    folder = tempfile.mkdtemp(prefix="test_start_sim_")
    run = subprocess.run([sys.executable, "-X", "utf8", path, "--simulate", "--from-panel"], cwd=SCRIPTS,
                         env={**os.environ, "LAB_SCRIPTS_SIMULATED_DIR": folder, "PYTHONPATH": SCRIPTS},
                         input="c\nq\n", capture_output=True, text=True, encoding="utf-8", timeout=300)
    assert run.returncode == 0, run.stdout + run.stderr                  # (quit at the confirmation screen)
    with open(os.path.join(folder, "run_status.json"), encoding="utf-8") as f:
        status = json.load(f)
    assert status["ended_how"] == "quit at the confirmation screen: nothing was changed", status["ended_how"]
    with open(status["log_file"], encoding="utf-8") as f:
        assert "Started with the panel's Start button" in f.read()
    assert run_lock.holder(folder) is None


if __name__ == "__main__":
    run_tests(globals())
