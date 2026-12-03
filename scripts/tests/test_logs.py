"""
What the console shows and what the log file keeps (core/logs.py), including a whole measurement.
No instruments needed.

Run from the scripts folder:      python tests/test_logs.py

Checked:
  - console: "HH:MM:SS  message", warnings and errors labelled; our INFO and up; libraries' warnings only;
  - log file: next to the database, with our DEBUG detail and the libraries' INFO;
  - show_debug puts the detail on the console; old log files are deleted after keep_logs_days;
  - a message during a sweep starts its own line above the progress bar (and the console's filter still applies);
  - an error that stops the run is logged with its traceback;
  - a measurement shows a few lines (settings, gate, done) and no QCoDeS chatter; its metadata is in the file.
"""

import io
import logging
import os
import re
import sys
import tempfile
import time

import helpers  # noqa: F401  (sets up the import path)
from helpers import LIMITS, STEPS, fixed_config, no_waiting, run_tests

from core.logs import delete_old_logs, log_folder, setup_logging  # noqa: E402

TIME = r"\d\d:\d\d:\d\d  "


def logging_to(database_path, **options):
    """Set up logging with the console going to a string. Returns (console text getter, log file path)."""
    console = io.StringIO()
    stderr, sys.stderr = sys.stderr, console
    try:
        path = setup_logging(database_path, **options)
    finally:
        sys.stderr = stderr
    return console.getvalue, path


def test_console_and_file():
    db = os.path.join(tempfile.mkdtemp(), "meas.db")
    console, path = logging_to(db)
    logging.info("ours, info")
    logging.debug("ours, debug")
    logging.warning("ours, warning")
    logging.getLogger("qcodes.dataset").info("library, info")
    logging.getLogger("qcodes.dataset").warning("library, warning")
    shown = console().splitlines()
    assert re.fullmatch(TIME + "ours, info", shown[0]), shown
    assert re.fullmatch(TIME + "WARNING  ours, warning", shown[1]), shown
    assert re.fullmatch(TIME + "WARNING  library, warning", shown[2]) and len(shown) == 3, shown
    assert os.path.dirname(path) == log_folder(db) == os.path.join(os.path.dirname(db), "meas_logs")
    for handler in logging.getLogger().handlers:
        handler.flush()
    written = open(path, encoding="utf-8").read()
    for expected in ("ours, info", "ours, debug", "ours, warning", "library, info", "library, warning"):
        assert expected in written, f"{expected!r} missing from the log file"


def test_show_debug_puts_the_detail_on_the_console():
    console, _ = logging_to(None, show_debug=True)
    logging.debug("ours, debug")
    logging.getLogger("qcodes").debug("library, debug")
    shown = console()
    assert "ours, debug" in shown and "library, debug" in shown


def test_a_message_during_a_sweep_is_written_above_the_progress_bar():
    from tqdm import tqdm
    console, _ = logging_to(None)
    stream = logging.getLogger().handlers[0].stream       # the console (a string here)
    for i in tqdm(range(3), file=stream, desc="Sweeping", mininterval=0):
        if i == 1:
            logging.info("in the middle")
            logging.debug("ours, debug")
            logging.getLogger("qcodes").info("library, info")
    shown = console()
    assert re.search(r"[\r\n]" + TIME + r"in the middle\n", shown), \
        f"the message should start its own line, not follow the bar: {shown!r}"
    assert "ours, debug" not in shown and "library, info" not in shown, "the console's filter still applies"


def test_old_logs_are_deleted():
    folder = tempfile.mkdtemp()
    old, new, other = (os.path.join(folder, n) for n in ("old.log", "new.log", "notes.txt"))
    for path in (old, new, other):
        open(path, "w").write("x")
    long_ago = time.time() - 200 * 86400
    os.utime(old, (long_ago, long_ago))
    os.utime(other, (long_ago, long_ago))
    assert delete_old_logs(folder, 180) == 1
    assert not os.path.exists(old) and os.path.exists(new) and os.path.exists(other), "only old .log files go"
    assert delete_old_logs(folder, None) == 0


def test_an_error_that_stops_the_run_is_logged():
    db = os.path.join(tempfile.mkdtemp(), "meas.db")
    console, path = logging_to(db)
    try:
        raise ConnectionError("simulated: MFLI connection lost")
    except ConnectionError:
        sys.excepthook(*sys.exc_info())
    for handler in logging.getLogger().handlers:
        handler.flush()
    written = open(path, encoding="utf-8").read()
    assert "ERROR    Stopped by an error: ConnectionError: simulated: MFLI connection lost" in console()
    assert "Traceback" in written and "ConnectionError" in written


def test_a_measurement_on_the_console():
    from qcodes.station import Station
    from qcodes.dataset import initialise_or_create_database_at, load_or_create_experiment
    from config.wiring import resolve_wiring
    from core.utils import lin
    import engine.sweep as eng
    import measurements.instrument_helpers.mfli as mfli_mod
    from engine.sweep import Axis, Sweep, run_sweep
    from simulated.mfli import FakeMFLI
    no_waiting(eng, mfli_mod)
    eng.tqdm = lambda iterable, **kwargs: iterable
    db = os.path.join(tempfile.mkdtemp(), "meas.db")
    console, path = logging_to(db)
    initialise_or_create_database_at(db)
    exp = load_or_create_experiment("logs", sample_name="simulated")
    cfg = fixed_config()
    station = Station()
    station.mfli = FakeMFLI(cfg.mfli)
    run_sweep(station, exp, Sweep(name="IV_sweep", axes=[Axis(control="V_sd", values=lin(-2e-3, 2e-3, 5))],
                                  hold={"V_g": 0.5}, end={"V_g": 0.0}),
              voltage_steps=STEPS, extra_metadata={"note": "x"}, config=cfg, device_limits=LIMITS,
              wiring=resolve_wiring("standard", {"sigout": 1000}, 1e-7))
    shown = [line for line in console().splitlines() if line.strip()]
    print("   " + "\n   ".join(shown))
    assert len(shown) == 3, shown
    assert re.fullmatch(TIME + r"Lock-in: 79 Hz, 30 uV at the device, TC 0\.01 s, order 4 -> .* per point .*", shown[0]), shown[0]
    assert re.fullmatch(TIME + r"Gate to 0\.5 V, bias output on", shown[1]), shown[1]
    assert re.fullmatch(TIME + r"Done: run id \d+, 5 points saved\. Bias at 0 V and off, gate at 0 V\.", shown[2]), shown[2]
    for handler in logging.getLogger().handlers:
        handler.flush()
    written = open(path, encoding="utf-8").read()
    assert "Metadata of this run:" in written and "measurement_type: IV_sweep" in written
    assert "done: Ramp bias to 0 V" in written and "Registered" in written, "the detail is kept in the file"


if __name__ == "__main__":
    run_tests(globals())
