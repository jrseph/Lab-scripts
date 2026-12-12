"""
The lab PC's start-up: tools/lab_status.py (read only) and lab_start.bat (checked with --dry-run: it opens nothing).

Run from the scripts folder:      python tests/test_lab_start.py

Checked:
  - tools/lab_status.py says what needs a look (!!): database_path not set, its folder missing, in a synced folder; a program
    using the instruments; the last run ended without finishing (check the outputs with make_safe.py); and what is
    fine; LabOne's address from station_config.yaml; it connects nothing (the lock is only looked at);
  - lab_start.bat --dry-run: finds the environment, would open the panel, plottr-inspectr with no database, the
    browser pages (the DECS GUI by its address, LabOne), prints the status, and returns without waiting.
"""

import datetime
import json
import os
import subprocess
import tempfile

import helpers  # noqa: F401  (sets up the import path, and a state folder of the tests' own)
from helpers import SCRIPTS, run_tests

from tools import lab_status  # noqa: E402
from core import run_lock  # noqa: E402
from core.setup_station import address_in  # noqa: E402
from core.status import STATUS_FILE, STATUS_VERSION  # noqa: E402


def test_where_the_data_goes():
    assert lab_status.data_lines("") == ["!! Data: database_path isn't set (my_setup/device.py): a run stops until "
                                         "it is."]
    missing = os.path.join(tempfile.mkdtemp(), "no_such_folder", "data.db")
    assert lab_status.data_lines(missing)[0].endswith("its folder doesn't exist (a run can't create the database "
                                                      "there).")
    fine = lab_status.data_lines(os.path.join(tempfile.mkdtemp(), "data.db"))
    assert fine[0].endswith("(a new database: made by the first run)") and not any(l.startswith("!!") for l in fine), fine
    synced = os.path.join(tempfile.mkdtemp(), "OneDrive - Some University", "data.db")
    os.makedirs(os.path.dirname(synced))
    lines = lab_status.data_lines(synced)
    assert any(line.startswith("!! It is in a synced folder (onedrive)") for line in lines), lines


def test_the_instruments_in_use_or_the_last_run_unfinished():
    from config.wiring_state import state_folder
    folder = state_folder()                                       # (the tests' own: helpers.py)
    path = os.path.join(folder, STATUS_FILE)
    if os.path.exists(path):
        os.remove(path)
    now = datetime.datetime.now().timestamp()
    assert lab_status.run_lines(now) == ["Instruments: free. No run on this PC yet."]
    with run_lock.held("make_safe.py", operator="Sam"):
        (line,) = lab_status.run_lines(now)
        assert line.startswith("!! In use: make_safe.py, started ") and "by Sam" in line, line
    with open(path, "w", encoding="utf-8") as f:                 # a run that never said it ended (a crash)
        json.dump({"version": STATUS_VERSION, "program": "python main.py", "started": "2026-12-04 08:00:00",
                   "stage": "running", "updated_unix": now - 60, "process": 1}, f)
    lines = lab_status.run_lines(now)
    assert lines[0].startswith("!! The last run ended WITHOUT finishing") and "make_safe.py" in lines[1], lines
    os.remove(path)


def test_labone_the_addresses_and_the_whole_status():
    assert lab_status.labone_url({"instruments": {"mfli": {"init": {"host": "10.1.2.3", "port": 8004}}}}) == \
        "http://10.1.2.3"
    assert lab_status.labone_url({"instruments": {}}) == ""
    config = lab_status.station_config()
    assert lab_status.labone_url(config) == f"http://{config['instruments']['mfli']['init']['host']}"
    assert address_in({"instruments": {"x": {"init": {"host": "h", "port": 1}}}}, "x") == "h:1"
    assert address_in({"instruments": {"x": {"init": {"address": "TCPIP0::a::INSTR"}}}}, "x") == "TCPIP0::a::INSTR"
    assert address_in({"instruments": {}}, "x") == ""
    text = lab_status.status_text(os.path.join(tempfile.mkdtemp(), "data.db"), datetime.datetime(2026, 12, 4, 9, 0))
    assert text.startswith("LAB STATUS (2026-12-04 09:00), read only: nothing is connected"), text
    for part in ("Environment: ", "Code: ", "Instruments: ", "Data: ", "Wiring", "Addresses (my_setup/station_config"):
        assert part in text, (part, text)


def test_lab_start_dry_run():
    """lab_start.bat --dry-run: what it would open (nothing is opened), then the status; it doesn't wait."""
    if os.name != "nt":
        return
    run = subprocess.run(["cmd", "/c", os.path.join(SCRIPTS, "lab_start.bat"), "--dry-run"], cwd=SCRIPTS,
                         capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=300)
    said = run.stdout + run.stderr
    if "wasn't found (looked for anaconda3" in said:
        return                                                    # (this PC has the environment under another name)
    assert run.returncode == 0, said
    opened = [line for line in said.splitlines() if line.startswith("would start:")]
    assert any("python panel.py" in line for line in opened), opened
    inspectr = next(line for line in opened if "plottr.apps.inspectr" in line)
    assert "--dbpath" not in inspectr, "plottr-inspectr opens with no database"
    assert any("http://192.168.1.254" in line for line in opened), "the DECS GUI, by its address"
    assert "LAB STATUS (" in said and "read only" in said, said


if __name__ == "__main__":
    run_tests(globals())
