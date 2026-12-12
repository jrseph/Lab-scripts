"""
Notes added to a run after it was taken (core/notes.py, python tools/note.py, the panel's "Add a note..."). No instruments
needed; the window is built off-screen.

Run from the scripts folder:      python tests/test_notes.py

Checked:
  - a note is appended to the run's metadata "notes_after_run", one line with the time; the notes written before the
    run ("notes") and the data are untouched; line breaks become " / "; an empty note, a wrong path (the database is
    never created), a missing run, or (from the panel) another run's name: refused, nothing added;
  - python tools/note.py: adds, and shows the notes before and after the run;
  - the panel: the button needs a selected measurement with a run id, and the run's database; what it says;
  - a simulated queue running in another process: notes added to its first measurement (finished) and to the one
    running at the time, and the queue goes on and finishes normally.
"""

import datetime
import os
import subprocess
import sys
import tempfile
import time

import helpers  # noqa: F401  (sets up the import path, and a state folder of the tests' own)
from helpers import SCRIPTS, run_tests

os.environ["QT_QPA_PLATFORM"] = "offscreen"          # the window is built, never shown

from PyQt5 import QtWidgets  # noqa: E402
from qcodes.dataset import Measurement, initialise_or_create_database_at, load_by_id, load_or_create_experiment  # noqa
from qcodes.parameters import Parameter  # noqa: E402

from core import notes  # noqa: E402
from gui import run_view  # noqa: E402
from gui.window import MainWindow  # noqa: E402

APP = QtWidgets.QApplication.instance() or QtWidgets.QApplication(sys.argv)
WHEN = datetime.datetime(2026, 12, 3, 16, 52, 30)


def a_finished_run(name: str = "iv", before: str = "gate excitation: 25 kHz") -> tuple[str, int]:
    """A database with one completed run (notes written before it: `before`). Returns (its path, the run id)."""
    db = os.path.join(tempfile.mkdtemp(prefix="test_notes_"), "notes.db")
    initialise_or_create_database_at(db)
    exp = load_or_create_experiment("notes", sample_name="none")
    x, y = Parameter("V_sd", set_cmd=None), Parameter("I", get_cmd=None)
    meas = Measurement(exp=exp, name=name)
    meas.register_parameter(x)
    meas.register_parameter(y, setpoints=(x,))
    with meas.run() as saver:
        for v in range(4):
            saver.add_result((x, v), (y, 2.0 * v))
        if before:
            saver.dataset.add_metadata("notes", before)
        run_id = saver.run_id
    return db, run_id


def test_a_note_is_appended_with_the_time():
    db, run_id = a_finished_run()
    assert notes.add_note(db, run_id, "gate jumped near point 120", now=WHEN) == "2026-12-03 16:52  gate jumped near point 120"
    assert notes.add_note(db, run_id, "  re-measure:\n\n  same range  ", now=WHEN + datetime.timedelta(minutes=13)) == \
        "2026-12-03 17:05  re-measure: / same range"
    found = notes.read_notes(db, run_id)
    assert found.name == "iv" and found.completed and found.before == "gate excitation: 25 kHz"
    assert found.after == "2026-12-03 16:52  gate jumped near point 120\n2026-12-03 17:05  re-measure: / same range"
    assert load_by_id(run_id).metadata["notes"] == "gate excitation: 25 kHz", "the notes before the run untouched"
    assert load_by_id(run_id).get_parameter_data()["I"]["I"].tolist() == [0.0, 2.0, 4.0, 6.0], "the data untouched"


def test_what_is_refused():
    db, run_id = a_finished_run(before="")
    for args, said in (((db, run_id, " \n "), "The note is empty"),
                       ((db, run_id + 5, "x"), f"There is no run {run_id + 5} in"),
                       ((os.path.join(tempfile.mkdtemp(), "nowhere.db"), 1, "x"), "There is no database at"),
                       (("", 1, "x"), "There is no database at (no path)")):
        try:
            notes.add_note(*args)
        except ValueError as e:
            assert str(e).startswith(said), str(e)
        else:
            raise AssertionError(f"not refused: {args}")
    assert not os.path.exists(os.path.join(os.path.dirname(db), "nowhere.db"))
    try:
        notes.add_note(db, run_id, "x", expected_name="gate_map")
    except ValueError as e:
        assert str(e) == f"Run {run_id} in {db} is 'iv', not 'gate_map': nothing was added.", str(e)
    else:
        raise AssertionError("another run's name: not refused")
    found = notes.read_notes(db, run_id)
    assert found.after == "" and found.before == "", "nothing was added"


def test_note_py():
    db, run_id = a_finished_run()

    def note(*args):
        run = subprocess.run([sys.executable, "-X", "utf8", "tools/note.py", *args], cwd=SCRIPTS, capture_output=True,
                             text=True, encoding="utf-8", timeout=120)
        return run.returncode, run.stdout + run.stderr
    code, said = note(str(run_id), "the gate jumped", "--db", db)
    assert code == 0 and said.startswith(f"Added to run {run_id} (iv), in {db}:\n  20") and "the gate jumped" in said, said
    code, said = note(str(run_id), "--db", db)
    assert code == 0 and f"Run {run_id}: iv" in said and "Before the run (notes): gate excitation: 25 kHz" in said, said
    assert "After the run (notes_after_run):\n    20" in said and said.rstrip().endswith("the gate jumped"), said
    code, said = note(str(run_id + 1), "--db", db)
    assert code == 1 and f"There is no run {run_id + 1}" in said, said


def window_with(status: dict):
    window = MainWindow(poll=False, sources=[("real", tempfile.mkdtemp())])
    texts = []
    window.run.ask_text = lambda label: (texts.append(label) or (window.run.note_text, True))
    window.run.show_situation(run_view.Situation("ended", "Last run", status=status), time.time())
    return window, texts


def test_the_panels_note_button():
    db, run_id = a_finished_run(name="IV_sweep")
    queue = [{"number": 1, "title": "IV", "name": "IV_sweep", "points": 4, "estimated_seconds": 1, "status": "completed",
              "run_id": run_id, "points_done": 4, "started": None, "ended": None},
             {"number": 2, "title": "map", "name": "map", "points": 9, "estimated_seconds": 1, "status": "not started",
              "run_id": None, "points_done": 0, "started": None, "ended": None}]
    status = {"stage": "ended", "queue": queue, "values": {}, "database": db}
    window, texts = window_with(status)
    run = window.run
    assert not run.add_note.isEnabled() and run.add_note.toolTip().startswith("Select a measurement")
    run.queue.selectRow(1)
    assert not run.add_note.isEnabled() and "has no run id" in run.add_note.toolTip()
    run.queue.selectRow(0)
    assert run.add_note.isEnabled() and run.add_note.toolTip().startswith(f"Adds a note to run {run_id}")
    run.note_text = "the gate jumped\nnear point 120"
    run.add_note.click()
    assert texts and texts[0].startswith(f"Run {run_id}: IV_sweep"), texts
    assert run.feedback.text().startswith(f"Note added to run {run_id}: 20") and \
        run.feedback.text().endswith("the gate jumped / near point 120"), run.feedback.text()
    assert notes.read_notes(db, run_id).after.endswith("  the gate jumped / near point 120")
    run.note_text = "   "                                              # (an empty note: nothing done)
    run.add_note.click()
    assert notes.read_notes(db, run_id).after.count("\n") == 0
    # A database that has changed under the run (another run with that id): refused, said so
    other_db, _ = a_finished_run(name="something_else")
    window, texts = window_with({**status, "database": other_db})
    window.run.queue.selectRow(0)
    window.run.note_text = "x"
    window.run.add_note.click()
    assert window.run.feedback.text().startswith("Add a note: NOT added. Run ") and "not 'IV_sweep'" in \
        window.run.feedback.text(), window.run.feedback.text()
    window, texts = window_with({**status, "database": None})        # (a status from before the database was in it)
    window.run.queue.selectRow(0)
    assert not window.run.add_note.isEnabled() and "python tools/note.py" in window.run.add_note.toolTip()


QUEUE = """
queue = [Sweep(name="iv", axes=[Axis(control="V_sd", values=lin(-1e-3, 1e-3, {points}))], hold={{"V_g": 0.5}},
               end={{"V_g": 0.5}}, lockin={{"time_constant": 0.01, "settle": 10}}) for _ in range(2)]
"""


def test_notes_while_a_queue_runs():
    """python main.py --simulate --real-time (two IVs) in a process of its own: a note to the first once it has
    finished (from the panel), and one to the second while it runs; the queue finishes normally."""
    with open(os.path.join(SCRIPTS, "main.py"), encoding="utf-8") as f:
        settings, block = f.read().split("# =======================\n#     Execution block")
    path = os.path.join(tempfile.mkdtemp(prefix="test_notes_main_"), "main.py")
    with open(path, "w", encoding="utf-8") as f:
        f.write(settings + QUEUE.format(points=60) + "\n# =======================\n#     Execution block" + block)
    folder = tempfile.mkdtemp(prefix="test_notes_sim_")
    run = subprocess.Popen([sys.executable, "-X", "utf8", path, "--simulate", "--real-time"], cwd=SCRIPTS,
                           env={**os.environ, "LAB_SCRIPTS_SIMULATED_DIR": folder, "PYTHONPATH": SCRIPTS},
                           stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, text=True)
    run.stdin.write("c\n")                                          # the wiring: the cables match
    run.stdin.flush()
    window = MainWindow(poll=False, sources=[("simulated", folder)])
    window.run.ask_text = lambda label: ("noted from the panel", True)
    noted = {}
    try:
        started = time.perf_counter()
        while time.perf_counter() - started < 180:
            window.poll_status()
            s = window.situation
            data = s.status or {}
            if s.kind == "running" and data.get("stage") == "waiting to start" and not run.stdin.closed:
                run.stdin.write("\n")
                run.stdin.close()
            queue = data.get("queue") or []
            if s.kind == "running" and len(queue) == 2 and queue[1].get("status") == "running" and \
                    (queue[1].get("points_done") or 0) >= 3 and not noted:
                window.run.queue.selectRow(1)                       # the running one: not from the panel (yet)
                assert not window.run.add_note.isEnabled() and "is running" in window.run.add_note.toolTip()
                window.run.queue.selectRow(0)                       # the first, finished: from the panel
                window.run.add_note.click()
                noted["first"] = (queue[0]["run_id"], window.run.feedback.text())
                running_id = queue[0]["run_id"] + 1                 # (the next run in this new database)
                noted["second"] = (running_id,                      # the one running now: as tools/note.py would
                                   notes.add_note(data["database"], running_id, "noted while it ran"))
            if s.kind == "ended":
                break
            APP.processEvents()
            time.sleep(0.1)
        assert run.wait(timeout=60) == 0
    finally:
        if run.poll() is None:
            run.kill()
    assert noted, "the second measurement was never seen running"
    data = window.situation.status
    assert data["ended_how"] == "finished: 2 of 2 completed", data["ended_how"]
    assert noted["first"][1].startswith(f"Note added to run {noted['first'][0]}: 20"), noted["first"]
    first, second = (notes.read_notes(data["database"], noted[k][0]) for k in ("first", "second"))
    assert first.after.endswith("  noted from the panel") and second.after.endswith("  noted while it ran")
    assert first.completed and second.completed
    with open(data["log_file"], encoding="utf-8") as f:
        log = f.read()
    assert "Done: run id" in log and "NOT completed" not in log


if __name__ == "__main__":
    run_tests(globals())
