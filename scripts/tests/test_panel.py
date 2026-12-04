"""
The control panel (python panel.py; gui/): its Plan tab. No instruments needed; the window is built off-screen.

Run from the scripts folder:      python tests/test_panel.py

Checked:
  - what the Plan shows, from the check's data (gui/plan_view.py): a row per measurement, changed lock-in settings
    marked, problems and warnings, the summary with the finish time; the banner while a run is going, and which
    files changed since it started;
  - only the instruments a queue uses: no lock-in columns or MFLI setup for a queue that doesn't use the MFLI
    (in the window too), "-" (and why) for a measurement that doesn't use an instrument the others do;
  - a finished check's result: read once, then gone (an old one is never shown as new); a wrong version refused;
  - the window, with real checks in a process of their own: main.py's queue; a typo in the files (the table is
    cleared, the error shown); a check that hangs (stopped at the time limit); a save during a check (checked again
    after it); the banner from the run lock.
"""

import datetime
import importlib
import inspect
import json
import os
import sys
import tempfile
import time

import helpers  # noqa: F401  (sets up the import path, and a state folder of the tests' own)
from helpers import SCRIPTS, run_tests

os.environ["QT_QPA_PLATFORM"] = "offscreen"          # the window is built, never shown

from PyQt5 import QtTest, QtWidgets  # noqa: E402

import main  # noqa: E402
from core import run_lock  # noqa: E402
from engine.check import CHECK_VERSION, check_data, check_queue  # noqa: E402
from engine.sweep import Axis, Sweep  # noqa: E402
from gui import plan_view  # noqa: E402
from gui.window import MainWindow, PlanTab  # noqa: E402

APP = QtWidgets.QApplication.instance() or QtWidgets.QApplication(sys.argv)
NAMES = [name for name in inspect.signature(check_queue).parameters if name != "start"]


def data_for(queue) -> dict:
    """check_data for `queue`, with main.py's settings (as gui/plan_check.py writes it)."""
    settings = {name: getattr(main, name) for name in NAMES}
    return check_data(check_queue(**{**settings, "queue": queue}), unattended=False, unattended_answers={})


def examples(name):
    return list(importlib.import_module(f"examples.{name}").EXAMPLES)


def a_main_py(addition: str) -> str:
    """A copy of main.py's settings, with `addition` after them (no execution block). Returns its path."""
    with open(os.path.join(SCRIPTS, "main.py"), encoding="utf-8") as f:
        settings = f.read().split("# =======================\n#     Execution block")[0]
    path = os.path.join(tempfile.mkdtemp(), "main.py")
    with open(path, "w", encoding="utf-8") as f:
        f.write(settings + "\n" + addition + "\n")
    return path


def wait_for(tab, checks: int, seconds: float = 120) -> None:
    start = time.perf_counter()
    while tab.checks_done < checks and time.perf_counter() - start < seconds:
        QtTest.QTest.qWait(50)
    assert tab.checks_done >= checks, f"only {tab.checks_done} of {checks} checks finished in {seconds} s"


# ---------------------------------------------------------------- what the Plan shows (no window)

def test_a_row_per_measurement_with_the_changed_settings_marked():
    data = data_for(examples("maps"))
    rows = plan_view.rows(data)
    keys = [column.key for column in plan_view.columns(data)]
    assert len(rows) == len(data["measurements"]) == len(examples("maps"))
    assert [row.cells["measurement"] for row in rows] == [m["title"] for m in data["measurements"]]
    marked = [(row.cells["#"], sorted(row.changed)) for row in rows if row.changed]
    assert marked, "the maps examples change the lock-in between measurements"
    for row, m in zip(rows, data["measurements"]):
        group = next(group for group in m["groups"] if group["name"] == "lock-in")
        assert row.changed == {f"lock-in/{item['key']}" for item in group["columns"] if item["changed"]}
        assert set(keys) <= set(row.cells), "every column filled"
    pulsed = plan_view.rows(data_for(examples("pulses")))
    assert all(row.cells["during"].startswith("pulse '") for row in pulsed), [row.cells["during"] for row in pulsed]
    assert all(row.tips["during"].startswith(("Pulse '", "Pulse on", "Swept: ")) and "\n" in row.tips["during"]
               for row in pulsed), "under hover: the pulse's full description, over several lines"


def test_what_each_measurement_sweeps_holds_and_acquires():
    rows = plan_view.rows(data_for(examples("magnet")))
    field_map = rows[0].cells                       # gate traces at a series of fields (examples/magnet.py)
    assert field_map["sweeps"] == "B -0.1 to 0.1 T (401 values) x V_g 0.4 to 0.6 V (2001 values)", field_map["sweeps"]
    assert field_map["holds"] == "V_sd = 5e-06 V"
    assert field_map["acquires"] == "lock-in: dI/dV, X, Y, R, phase; B as read back", field_map["acquires"]
    assert field_map["ends at"].startswith("V_g ") and "; if it completes: B " in field_map["ends at"], \
        field_map["ends at"]
    assert rows[1].cells["sweeps"].endswith("(3 values), there and back x V_sd -0.002 to 0.002 V (81 values)")
    timed = plan_view.rows(data_for(examples("against_time")))
    assert timed[0].cells["sweeps"] == "t 0 to 1800 s, every 1 s" and timed[0].cells["acquires"] == "T_mc (fridge)"
    assert timed[2].cells["holds"] == "V_g = 0.5 V, V_sd = 0 V (+2 events)", timed[2].cells["holds"]
    assert timed[2].tips["holds"].startswith("Events (on the time axis): at ")
    once = plan_view.rows(data_for([Sweep(name="once", axes=[], hold={"V_g": 0.5, "V_sd": 1e-3}, end={"V_g": 0.5})]))
    assert once[0].cells["sweeps"] == "none (a one-off reading)" and once[0].cells["points"] == "1", once[0].cells
    current = plan_view.rows(data_for([s for s in examples("basic_sweeps") if s.lockin == "current"]))
    assert current[0].cells["acquires"].startswith("lock-in: I, ") and current[0].cells["lock-in/frequency"] == "DC"
    lockin = [column for column in plan_view.columns(data_for(main.queue)) if column.key.startswith("lock-in/")]
    assert [column.key for column in lockin] == ["lock-in/frequency", "lock-in/amplitude", "lock-in/time_constant",
                                                 "lock-in/order", "lock-in/settle"], lockin
    assert all(column.header.startswith("lock-in") and column.tip for column in lockin), lockin


def test_only_the_instruments_a_queue_uses():
    """A queue that doesn't use the MFLI (the fridge's temperature against time): no lock-in columns, no setup to
    check, nothing about the wiring or the lock-in in the check. With one that does: the lock-in's columns, "-" for
    the other (saying why), and the MFLI's setup."""
    heating = [sweep for sweep in examples("against_time") if not sweep.uses_mfli()][:1]
    assert heating, "examples/against_time.py has a measurement that doesn't use the MFLI"
    data = data_for(heating)
    assert [column.key for column in plan_view.columns(data)] == \
        [column.key for column in plan_view.BEFORE + plan_view.AFTER], "only the description's parts"
    assert plan_view.setup_lines(data) == [] and data["measurements"][0]["groups"] == []
    assert "Lock-in" not in data["text"] and "Wiring" not in data["text"], data["text"]
    mixed = data_for(heating + [main.queue[0]])
    rows = plan_view.rows(mixed)
    lockin = [column.key for column in plan_view.columns(mixed) if column.key.startswith("lock-in/")]
    assert len(lockin) == 5
    assert all(rows[0].cells[key] == "-" and rows[0].tips[key].startswith("This measurement doesn't use the lock-in")
               for key in lockin), rows[0].cells
    assert rows[1].cells["lock-in/frequency"] != "-" and "Lock-in settings for each measurement" in mixed["text"]
    assert [label for label, _, _ in plan_view.setup_lines(mixed)] == ["Wiring", "Dividers", "Current preamp",
                                                                      "On this PC"]
    tab = PlanTab(poll=False)                                    # the window's table follows: columns, Setup box
    tab.show_data(data)
    assert tab.table.columnCount() == len(plan_view.BEFORE + plan_view.AFTER) and tab.setup.isHidden()
    tab.show_data(mixed)
    assert tab.table.columnCount() == len(plan_view.BEFORE + plan_view.AFTER) + 5 and not tab.setup.isHidden()
    header = [column.key for column in tab.columns].index("lock-in/order")
    assert tab.table.horizontalHeaderItem(header).text() == "lock-in filter\norder"
    assert tab.table.horizontalHeaderItem(header).toolTip().startswith("The order of the lock-in's low-pass filter")


def test_the_setup_shows_the_preamp_sensitivity_and_who_uses_it():
    lines = {label: (text, important) for label, text, important in plan_view.setup_lines(data_for(main.queue))}
    assert list(lines) == ["Wiring", "Dividers", "Current preamp", "On this PC"]
    text, important = lines["Current preamp"]
    assert important and text.startswith(f"{main.amp_sensitivity:g} A/V") and "measurement 1 reads" in text, text
    assert lines["Dividers"][0].startswith("sigout 1000")
    on_currin = data_for([Sweep(name="iv", axes=[Axis(control="V_sd", values=[-1e-3, 1e-3])], hold={"V_g": 0.5},
                                end={"V_g": 0.5}, lockin={"input": "currin"})])
    text, important = {label: (t, i) for label, t, i in plan_view.setup_lines(on_currin)}["Current preamp"]
    assert not important and text.startswith("not used"), text


def test_problems_warnings_and_the_summary():
    too_high = Sweep(name="gate_too_high", axes=[Axis(control="V_g", values=[0.0, 9.0])], hold={"V_sd": 5e-6},
                     end={"V_g": 0.0})
    data = data_for([main.queue[0], too_high])
    rows = plan_view.rows(data)
    assert rows[0].cells["check"] == "OK" or "warning" in rows[0].cells["check"]
    assert rows[1].cells["check"].startswith("1 problem") and rows[1].tips["check"].startswith("PROBLEM: ")
    now = datetime.datetime(2026, 12, 2, 23, 0)
    text = plan_view.summary(data, now)
    assert "2 measurements" in text and "1 problem: nothing will run until it is fixed." in text, text
    assert "not counting those with problems" in text, "a measurement with a problem isn't estimated"
    ok = data_for(main.queue)
    text = plan_view.summary(ok, now)
    finish = (now + datetime.timedelta(seconds=ok["total_seconds"])).strftime("%a %H:%M")
    assert text.endswith("No problems.") and f"finishing around {finish} at the earliest" in text, text
    assert plan_view.summary({"error": "Unknown wiring preset 'x'"}, now) == \
        "The settings can't be used: Unknown wiring preset 'x'"
    assert plan_view.summary({**ok, "measurements": []}, now) == "The queue is empty."


def test_the_banner_while_a_run_is_going():
    assert plan_view.banner(None, {}) is None
    assert plan_view.banner({"state": "ended", "program": "python main.py"}, {}) is None
    info = {"state": "running", "program": "python main.py", "started": "2026-12-02 14:00:00", "operator": "Jo"}
    started = datetime.datetime(2026, 12, 2, 14, 0).timestamp()
    device, lockin = (os.path.join(SCRIPTS, "my_setup", name) for name in ("device.py", "lockin.py"))
    text = plan_view.banner(info, {device: started - 60, lockin: started - 60})
    assert text.startswith("A run is in progress: python main.py, started 2026-12-02 14:00:00 by Jo.") and \
        "NOT what it is running" in text and "Changed since" not in text, text
    text = plan_view.banner(info, {device: started + 60, lockin: started - 60})
    assert text.endswith(f"Changed since it started: {os.path.join('my_setup', 'device.py')}."), text


def test_a_finished_checks_result_is_read_once_and_its_version_checked():
    folder = tempfile.mkdtemp()
    path = os.path.join(folder, "plan.json")
    with open(path, "w", encoding="utf-8") as f:
        json.dump({"version": CHECK_VERSION, "ok": True}, f)
    assert plan_view.read_result(0, path, "", False, 180, CHECK_VERSION) == ("data", {"version": CHECK_VERSION, "ok": True})
    assert not os.path.exists(path), "read once, then deleted"
    kind, text = plan_view.read_result(0, path, "", False, 180, CHECK_VERSION)
    assert kind == "failure" and "without saying why" in text
    kind, text = plan_view.read_result(1, path, "Traceback ...\nSyntaxError: invalid syntax", False, 180, CHECK_VERSION)
    assert kind == "failure" and text.endswith("SyntaxError: invalid syntax")
    with open(path, "w", encoding="utf-8") as f:
        json.dump({"version": CHECK_VERSION + 1}, f)
    kind, text = plan_view.read_result(0, path, "", False, 180, CHECK_VERSION)
    assert kind == "failure" and "different version" in text
    kind, text = plan_view.read_result(-1, path, "", True, 3, CHECK_VERSION)
    assert kind == "failure" and text.startswith("The check took more than 3 s and was stopped.")


# ---------------------------------------------------------------- the window (off-screen), with real checks

def test_the_plan_tab_shows_main_pys_queue():
    window = MainWindow(poll=False)
    assert [window.tabs.tabText(i) for i in range(window.tabs.count())] == ["Plan", "Pulses", "Run", "Log"]
    tab = window.plan
    tab.start_check()
    wait_for(tab, 1)
    assert tab.status.text().startswith("Checked at"), tab.status.text()
    assert tab.table.rowCount() == len(main.queue), tab.details.toPlainText()[-1500:]
    measurement = [column.key for column in tab.columns].index("measurement")
    assert tab.table.item(0, measurement).text() == main.queue[0].name
    assert "QUEUE CHECK (nothing connected)" in tab.details.toPlainText()
    assert tab.setup_labels["Wiring"].text().startswith("V_sd = ") and not tab.setup.isHidden()


def test_changed_settings_bold_and_problems_coloured_in_the_window():
    tab = PlanTab(poll=False)
    too_high = Sweep(name="gate_too_high", axes=[Axis(control="V_g", values=[0.0, 9.0])], hold={"V_sd": 5e-6},
                     end={"V_g": 0.0})
    data = data_for(examples("maps") + [too_high])
    tab.show_data(data)
    rows = plan_view.rows(data)
    keys = [column.key for column in tab.columns]
    assert tab.table.rowCount() == len(rows) and keys == [column.key for column in plan_view.columns(data)]
    for r, row in enumerate(rows):
        for key in row.changed:
            item = tab.table.item(r, keys.index(key))
            assert item.font().bold() and item.text().endswith(" *"), (r, key, item.text())
    check = tab.table.item(len(rows) - 1, keys.index("check"))
    assert check.text().startswith("1 problem") and check.foreground().color().red() > 100
    assert check.toolTip().startswith("PROBLEM: ")


def test_a_typo_clears_the_table_and_shows_the_error():
    typo = a_main_py("queue = [Sweep(name='broken', axes=[Axis(control='V_g', values=[0.1]]")
    tab = PlanTab(poll=False, main_path=typo)
    tab.show_data(data_for(main.queue))                     # an earlier, good result on screen...
    assert tab.table.rowCount() == 1
    tab.start_check()
    wait_for(tab, 1)
    assert tab.table.rowCount() == 0, "...cleared, so it can't be taken for the current files"
    assert "the files can't be read" in tab.status.text()
    assert "SyntaxError" in tab.summary.text() and "SyntaxError" in tab.details.toPlainText()
    assert "main.py" in tab.details.toPlainText() and "line" in tab.details.toPlainText()


def test_a_check_that_hangs_is_stopped_at_the_time_limit():
    hangs = a_main_py("while True:\n    pass")
    tab = PlanTab(poll=False, main_path=hangs, timeout_ms=3000)
    started = time.perf_counter()
    tab.start_check()
    wait_for(tab, 1, seconds=60)
    assert time.perf_counter() - started < 30 and tab.process is None
    assert tab.details.toPlainText().startswith("The check took more than 3 s and was stopped."), \
        tab.details.toPlainText()[:300]


def test_a_save_during_a_check_is_checked_after_it():
    tab = PlanTab(poll=False)
    tab.request_check()
    tab.request_check()                                     # a save while the first check runs
    assert tab.pending and tab.process is not None
    wait_for(tab, 2)
    assert tab.checks_done == 2 and not tab.pending and tab.table.rowCount() == len(main.queue)


def test_any_file_the_check_read_is_watched_too():
    """Not only main.py and my_setup/: a file the queue imports, the wiring presets, the wiring record."""
    main_path = a_main_py("from queue_helper import EXTRA\nqueue = queue + EXTRA")
    helper = os.path.join(os.path.dirname(main_path), "queue_helper.py")
    with open(helper, "w", encoding="utf-8") as f:
        f.write("EXTRA = []\n")
    tab = PlanTab(poll=False, main_path=main_path)
    tab.poll_files()                                        # the first look: a check
    wait_for(tab, 1)
    assert tab.table.rowCount() == len(main.queue), tab.details.toPlainText()[-1000:]
    watched = {os.path.normcase(path) for path in tab.also_watched}
    assert os.path.normcase(helper) in watched and \
        os.path.normcase(os.path.join(SCRIPTS, "config", "wiring_presets.py")) in watched, sorted(watched)
    tab.poll_files()
    assert tab.process is None, "nothing changed: no new check"
    with open(helper, "w", encoding="utf-8") as f:          # the imported file saved
        f.write("from engine.sweep import Axis, Sweep\n"
                "EXTRA = [Sweep(name='extra', axes=[Axis(control='V_g', values=[0.1, 0.2])], hold={'V_sd': 5e-6},"
                " end={'V_g': 0.1})]\n")
    os.utime(helper, (time.time() + 5, time.time() + 5))
    tab.poll_files()
    wait_for(tab, 2)
    assert tab.table.rowCount() == len(main.queue) + 1 and tab.table.item(len(main.queue), 1).text().startswith("extra")
    from config.wiring import resolve_wiring
    from config.wiring_state import save_record
    save_record(resolve_wiring(main.wiring, main.dividers), main.voltage_steps, confirmed="2026-12-02 20:00")
    tab.poll_files()                                        # the wiring record written (e.g. by a run)
    wait_for(tab, 3)
    assert tab.setup_labels["On this PC"].text() == "matches the wiring confirmed on this PC on 2026-12-02 20:00"


def test_the_banner_follows_the_run_lock():
    tab = PlanTab(poll=False)
    tab.poll_run()
    assert tab.banner.isHidden()
    with run_lock.held("python main.py", operator="Sam"):
        tab.poll_run()
        assert not tab.banner.isHidden() and "A run is in progress: python main.py" in tab.banner.text()
        assert "by Sam" in tab.banner.text()
    tab.poll_run()
    assert tab.banner.isHidden()


if __name__ == "__main__":
    run_tests(globals())
