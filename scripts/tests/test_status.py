"""
What a running queue publishes for the panel (core/status.py). No instruments needed.

Run from the scripts folder:      python tests/test_status.py

Checked:
  - the file is written at the start (which program, which process), then rewritten by its own thread, and a last
    time at the end, however the run ends (normally, an error, Ctrl+C); the thread stops;
  - the values saved (set and read, with units and times; NaN as no reading), the points done, each measurement's
    status, a question while the console waits;
  - nothing in it reaches the run: a reader holding the file open, or writes that keep failing (said once);
  - a whole simulated run: at its confirmation screen, then at the end.
"""

import builtins
import contextlib
import inspect
import io
import json
import logging
import os
import tempfile

import numpy as np

import helpers  # noqa: F401  (sets up the import path, and a state folder of the tests' own)
from helpers import refused, run_tests

from qcodes.parameters import Parameter  # noqa: E402

import main  # noqa: E402
from core import ask, status  # noqa: E402
from core.status import STATUS_VERSION, publishing  # noqa: E402
from engine.queue import Result  # noqa: E402
from engine.run import run_main  # noqa: E402

V_SD, V_G = Parameter("V_sd", unit="V"), Parameter("V_g", unit="V")
DIDV, T_MC = Parameter("dIdV", unit="S"), Parameter("T_mc", unit="K")


def read(path) -> dict:
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def test_written_at_the_start_and_a_last_time_at_the_end():
    folder = tempfile.mkdtemp()
    with publishing(program="python main.py", operator="Jo", folder=folder) as publisher:
        first = read(publisher.path)
        assert first["version"] == STATUS_VERSION and first["process"] == os.getpid() and first["operator"] == "Jo"
        assert first["stage"] == "starting" and first["ended"] is None
        status.stage("running", log_file="x.log")
        assert publisher.write() and read(publisher.path)["stage"] == "running"
    last = read(publisher.path)
    assert last["stage"] == "ended" and last["ended_how"] == "normally" and last["ended"], last
    assert not publisher._thread.is_alive(), "the writer stopped"
    status.stage("after")                                   # nothing publishing now: nothing happens
    assert read(publisher.path)["stage"] == "ended"


def test_an_error_or_ctrl_c_is_recorded_and_carries_on():
    for error, how in ((ValueError("bad"), "ValueError: bad"), (KeyboardInterrupt(), "Ctrl+C")):
        folder = tempfile.mkdtemp()

        def run():
            with publishing(program="python main.py", folder=folder):
                raise error
        refused(run, str(error), type(error))
        last = read(os.path.join(folder, status.STATUS_FILE))
        assert last["stage"] == "ended" and last["ended_how"] == how, last


def test_values_points_measurements_and_questions():
    with publishing(program="python main.py", folder=tempfile.mkdtemp()) as publisher:
        status.plan({"measurements": [{"number": n, "title": f"m{n}", "name": f"m{n} | x", "points": 3, "seconds": 3.0}
                                      for n in (1, 2, 3)]})
        status.measurement(1, "running")
        for v in (0.1, 0.2):
            status.saved("point", [(V_G, np.float64(v))], [(DIDV, 1e-6), (T_MC, float("nan"))])
        data = publisher._snapshot()
        assert data["values"]["V_g"]["value"] == 0.2 and data["values"]["V_g"]["kind"] == "set"
        assert data["values"]["dIdV"] == {**data["values"]["dIdV"], "value": 1e-6, "unit": "S", "kind": "read"}
        assert data["values"]["T_mc"]["value"] is None, "NaN: no reading"
        assert [e["status"] for e in data["queue"]] == ["running", "waiting", "waiting"]
        assert data["queue"][0]["points_done"] == 2 and data["current"] == 1
        results = [Result(name=f"m{n}", status="skipped") for n in (1, 2, 3)]
        results[0].status, results[0].run_id = "completed", 7
        status.results(results, upto=1)
        status.measurement(2, "running")
        results[1].status = "stopped (Ctrl+C)"
        status.results(results, upto=2)
        status.results(results)
        data = publisher._snapshot()
        assert [(e["status"], e["run_id"]) for e in data["queue"]] == \
            [("completed", 7), ("stopped (Ctrl+C)", None), ("skipped", None)], data["queue"]
        assert data["queue"][0]["points_done"] == 2 and data["queue"][1]["points_done"] == 0
        # a question, while the console waits for it (and cleared after, also by Ctrl+C)
        seen = []
        original = builtins.input

        def typed(prompt=""):
            seen.append(publisher._snapshot()["question"])
            return "y"
        builtins.input = typed
        try:
            with contextlib.redirect_stdout(io.StringIO()):
                assert ask.choose("switch_heater_off", "The heater reads OFF.", options=("y", "n"), prompt="y/n: ",
                                  safe="n") == "y"
        finally:
            builtins.input = original
        assert seen[0]["id"] == "switch_heater_off" and seen[0]["options"] == ["y", "n"], seen
        assert publisher._snapshot()["question"] is None


def test_a_reader_holding_the_file_or_failing_writes_never_reach_the_run():
    with publishing(program="python main.py", folder=tempfile.mkdtemp()) as publisher:
        with open(publisher.path, encoding="utf-8") as reader:        # the panel, reading at that instant
            wrote = publisher.write()
            if os.name == "nt":
                assert not wrote, "Windows refuses to replace a file that is open (so it is tried again)"
        assert publisher.write(), "written again once the reader has closed it"
        warned = []
        handler = logging.Handler()
        handler.emit = lambda record: warned.append(record.getMessage())
        root, level = logging.getLogger(), logging.getLogger().level
        root.addHandler(handler)
        root.setLevel(logging.WARNING)                  # (the tests' default is CRITICAL)
        original, publisher._snapshot = publisher._snapshot, lambda: 1 / 0
        try:
            for _ in range(status.QUIET_FAILURES + 5):
                assert publisher.write() is False
        finally:
            publisher._snapshot = original
            root.removeHandler(handler)
            root.setLevel(level)
        said = [w for w in warned if "can't be written" in w]
        assert len(said) == 1 and "ZeroDivisionError" in said[0], warned


def test_a_simulated_run_publishes_what_it_does():
    import simulated.lab as lab_mod
    lab_mod.FOLDER = tempfile.mkdtemp(prefix="test_status_sim_")
    path = os.path.join(lab_mod.FOLDER, status.STATUS_FILE)
    at_start = []

    def answer(prompt=""):
        if prompt.startswith("Choose"):
            return "c"
        if prompt.startswith("Press Enter"):
            status._current.write()
            at_start.append(read(path))
        return ""
    settings = {name: getattr(main, name) for name in inspect.signature(run_main).parameters if name != "command_line"}
    original = builtins.input
    builtins.input = answer
    shown = io.StringIO()
    try:
        with contextlib.redirect_stdout(shown), contextlib.redirect_stderr(shown):
            code = run_main(**settings, command_line=["--simulate"])
    finally:
        builtins.input = original
    assert code == 0, shown.getvalue()[-2000:]
    before = at_start[0]
    assert before["stage"] == "waiting to start" and before["question"]["id"] == "start_queue", before["stage"]
    assert before["simulated"] and before["program"] == "python main.py --simulate"
    assert [e["status"] for e in before["queue"]] == ["waiting"] * len(main.queue)
    assert before["log_file"] and os.path.exists(before["log_file"]) and before["plan"]["ok"]
    after = read(path)
    n = len(main.queue)
    assert after["stage"] == "ended" and after["ended_how"] == f"finished: {n} of {n} completed", after["ended_how"]
    assert after["question"] is None
    assert [e["status"] for e in after["queue"]] == ["completed"] * len(main.queue)
    run_ids = [int(n) for n in __import__("re").findall(r"completed +run id (\d+)", shown.getvalue())]
    assert [e["run_id"] for e in after["queue"]] == run_ids
    assert after["queue"][0]["points_done"] == after["queue"][0]["points"]
    assert {"V_sd", "dIdV"} <= set(after["values"]) and after["values"]["V_sd"]["kind"] == "set"
    assert after["now"]["text"].startswith("Done: run id"), after["now"]


def simulate_ending(queue, start_answer="", prepare=None) -> dict:
    """run_main --simulate on `queue` (q at the confirmation screen if start_answer is "q"); its last status."""
    import simulated.lab as lab_mod
    lab_mod.FOLDER = tempfile.mkdtemp(prefix="test_status_end_")
    settings = {name: getattr(main, name) for name in inspect.signature(run_main).parameters if name != "command_line"}
    original = builtins.input
    builtins.input = lambda prompt="": "c" if prompt.startswith("Choose") else start_answer
    try:
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            try:
                run_main(**{**settings, "queue": queue}, command_line=["--simulate"])
            except KeyboardInterrupt:
                pass
    finally:
        builtins.input = original
    return read(os.path.join(lab_mod.FOLDER, status.STATUS_FILE))


def test_how_a_run_ended_is_said_whichever_way_it_ends():
    from engine.sweep import Axis, Sweep
    import engine.queue as queue_mod
    two = [main.queue[0], Sweep(name="second", axes=[Axis(control="V_g", values=[0.1, 0.2])], hold={"V_sd": 5e-6},
                                end={"V_g": 0.1})]
    quit = simulate_ending(two, start_answer="q")
    assert quit["ended_how"] == "quit at the confirmation screen: nothing was changed", quit["ended_how"]
    assert [e["status"] for e in quit["queue"]] == ["not started", "not started"]
    too_high = Sweep(name="too_high", axes=[Axis(control="V_g", values=[0.0, 9.0])], hold={"V_sd": 5e-6},
                     end={"V_g": 0.0})
    problems = simulate_ending([too_high])
    assert problems["ended_how"] == "the pre-flight check found problems: nothing was run", problems["ended_how"]
    original = queue_mod.run_sweep
    calls = []

    def ctrl_c_in_the_second(*args, **kwargs):
        calls.append(1)
        if len(calls) == 2:
            raise KeyboardInterrupt
        return original(*args, **kwargs)
    queue_mod.run_sweep = ctrl_c_in_the_second
    try:
        stopped = simulate_ending(two + [two[1]])
    finally:
        queue_mod.run_sweep = original
    assert stopped["ended_how"] == "stopped by Ctrl+C: the remaining measurements were skipped", stopped["ended_how"]
    assert [e["status"] for e in stopped["queue"]] == ["completed", "stopped (Ctrl+C)", "skipped"], stopped["queue"]


if __name__ == "__main__":
    run_tests(globals())
