"""
One program at a time uses the instruments (core/run_lock.py). No instruments needed.

Run from the scripts folder:      python tests/test_run_lock.py

Checked:
  - held: the lock is taken and released (also after an error); while held, the file says who holds it, and a
    second program is refused with that; holder() reads it without changing anything;
  - across processes: while another process holds it, python main.py and make_safe.py refuse before connecting
    anything; when that process is killed (as when its window is closed), the lock is free again at once, and the
    next program is told the last one didn't end normally;
  - every tool that uses the instruments holds it (make_safe.py, tools/awg_check.py, tools/proteox_check.py,
    tools/proteox_set_check.py, tools/stream_check.py), and main.py's operator is shown;
  - a simulated run has a lock of its own: a real run doesn't block it.
"""

import builtins
import contextlib
import importlib
import inspect
import io
import os
import subprocess
import sys
import tempfile

import helpers  # noqa: F401  (sets up the import path, and a state folder of the tests' own)
from helpers import SCRIPTS, refused, run_tests

import main  # noqa: E402
from core import run_lock  # noqa: E402
from core.run_lock import RunInProgress, held, holder  # noqa: E402
from engine.run import run_main  # noqa: E402

SETTINGS = {name: getattr(main, name) for name in inspect.signature(run_main).parameters if name != "command_line"}
TOOLS = ("make_safe", "tools.awg_check", "tools.proteox_check", "tools.proteox_set_check", "tools.stream_check")


def read_file() -> str:
    with open(run_lock.lock_path(), encoding="utf-8") as f:
        return f.read()


def test_the_lock_is_held_inside_and_released_after():
    assert holder() is None
    with held("python main.py", operator="Jo") as lock:
        now = holder()
        assert now is not None and now["state"] == "running" and now["program"] == "python main.py", now
        assert now["operator"] == "Jo" and now["process"] == str(os.getpid()) and lock.unfinished is None
        refused(lambda: held("python make_safe.py").__enter__(),
                f"Another program is using the instruments: python main.py, started {now['started']} by Jo "
                f"(process {os.getpid()})", RunInProgress)
        assert holder() is not None, "a refused program doesn't release the holder's lock"
    assert holder() is None
    text = read_file()
    assert "state: ended" in text and "program: python main.py" in text, text
    assert holder() is None and read_file() == text, "holder() changes nothing"


def test_the_lock_is_released_after_an_error():
    def fails():
        with held("python main.py"):
            raise ValueError("simulated error")
    refused(fails, "simulated error")
    assert holder() is None and "state: ended" in read_file()


HOLD = ("import sys; sys.path.insert(0, '.'); from core.run_lock import held\n"
        "with held('python main.py', operator='Sam'):\n"
        "    print('held', flush=True); sys.stdin.readline()\n")


def test_another_process_blocks_everything_until_it_ends_even_by_a_crash():
    other = subprocess.Popen([sys.executable, "-c", HOLD], cwd=SCRIPTS, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                             text=True)
    try:
        assert other.stdout.readline().strip() == "held"
        now = holder()
        assert now is not None and now["process"] == str(other.pid) and now["operator"] == "Sam", now
        # python main.py, then make_safe.py: each refused before anything is connected (if either tried, it would
        # fail here, never reach a real instrument)
        import engine.run as run_mod
        import make_safe

        def never(required_instruments):
            raise AssertionError(f"connected {required_instruments} while another program held the lock")
        originals = run_mod.initialise_station, make_safe.initialise_station
        run_mod.initialise_station = make_safe.initialise_station = never
        try:
            shown = io.StringIO()
            with contextlib.redirect_stdout(shown):
                code = run_main(**{**SETTINGS, "database_path": os.path.join(tempfile.mkdtemp(), "never.db")})
            assert code == 1 and "Another program is using the instruments: python main.py" in shown.getvalue(), \
                shown.getvalue()
            assert "by Sam" in shown.getvalue() and "Nothing has been connected or changed." in shown.getvalue()
            with contextlib.redirect_stderr(io.StringIO()):
                assert make_safe.main() == 1
        finally:
            run_mod.initialise_station, make_safe.initialise_station = originals
        other.kill()                     # as when its window is closed: no chance to say it ended
        other.wait(timeout=30)
    finally:
        if other.poll() is None:
            other.kill()
            other.wait(timeout=30)
    assert holder() is None, "the operating system released the lock"
    with held("python main.py") as lock:
        assert lock.unfinished is not None and f"(process {other.pid})" in lock.unfinished, lock.unfinished
        assert "did not end normally" in lock.unfinished and "make_safe.py" in lock.unfinished
    with held("python main.py") as lock:
        assert lock.unfinished is None, "a normal end is not reported"


def test_a_program_only_looking_never_makes_one_starting_refuse():
    """holder() (the panel, every few seconds) takes the lock for an instant: a program starting at that instant
    must still start (it tries again before refusing)."""
    import threading
    looking, stop = [0], threading.Event()

    def look():
        while not stop.is_set():
            holder()
            looking[0] += 1
    thread = threading.Thread(target=look, daemon=True)
    thread.start()
    try:
        for _ in range(200):
            with held("python main.py"):
                pass
    finally:
        stop.set()
        thread.join(timeout=10)
    assert looking[0] > 200, f"holder() looked only {looking[0]} times: not a real test of the race"


def test_every_tool_that_uses_the_instruments_holds_the_lock():
    for name in TOOLS:
        module = importlib.import_module(name)
        assert hasattr(module.main, "__wrapped__"), f"{name}.py: main() isn't wrapped in run_lock.exclusive"
        with held("python main.py"):
            with contextlib.redirect_stderr(io.StringIO()):
                assert module.main() == 1, f"{name}.py ran while the lock was held"
        assert holder() is None


def test_a_simulated_run_has_a_lock_of_its_own():
    import simulated.lab as lab_mod
    lab_mod.FOLDER = tempfile.mkdtemp(prefix="test_run_lock_sim_")
    original = builtins.input
    builtins.input = lambda prompt="": "c" if prompt.startswith("Choose") else ""
    from engine.sweep import Axis, Sweep
    iv = Sweep(name="iv", axes=[Axis(control="V_sd", values=[-1e-3, 0.0, 1e-3])], hold={"V_g": 0.5}, end={"V_g": 0.5})
    shown = io.StringIO()
    try:
        with held("python main.py", operator="Jo"):              # a real run in progress
            with contextlib.redirect_stdout(shown), contextlib.redirect_stderr(shown):
                code = run_main(**{**SETTINGS, "queue": [iv]}, command_line=["--simulate"])
            assert holder()["program"] == "python main.py", "the real run's lock is untouched"
    finally:
        builtins.input = original
    assert code == 0 and "1 of 1 completed." in shown.getvalue(), shown.getvalue()[-2000:]
    with open(os.path.join(lab_mod.FOLDER, run_lock.LOCK_FILE), encoding="utf-8") as f:
        simulated = f.read()
    assert "program: python main.py --simulate" in simulated and "state: ended" in simulated, simulated


if __name__ == "__main__":
    run_tests(globals())
