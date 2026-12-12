"""
Tests for instruments/proteox.py (the Proteox through decs_visa), against a simulated decs_visa (fake_decs_visa.py):
a real TCP server, in a thread or as a process started the way decs_visa is. No fridge needed.

Run from the scripts folder:      python tests/test_proteox.py

Checked:
  - a reading, *IDN?, and that a snapshot never asks DECS;
  - a reply that isn't a valid number (error text, NaN, <= 0) is retried, then given up with the replies;
  - a timeout drops the connection, so a late reply is never taken for the next answer;
  - SHUTDOWN (decs_visa ended its session) restarts decs_visa; a dropped connection reconnects without restarting;
    a decs_visa that stops answering is stopped and started again;
  - at most N reconnections per window, then "unavailable" (fast failures), and tried again after the window;
  - decs_visa refusing control at the start: the reason from its log;
  - decs_visa is stopped at the end only if this code started it (now, or in an earlier run);
  - the quick one-try read and try_read never raise; the background reader, losing the fridge and getting it back;
  - the set-up checks (decs_visa_folder, .env), and a real process: started, read, stopped, adopted, restarted.
"""

import logging
import os
import sys
import tempfile
import time
from contextlib import contextmanager

import helpers  # noqa: F401  (sets up the import path)
from helpers import refused, run_tests

from fake_decs_visa import ERROR_REPLY, REFUSED_LOG, FakeServer, free_port  # noqa: E402
from instruments.proteox import (MARKER, BackgroundReader, DecsVisaServer, FridgeUnavailable,  # noqa: E402
                                 Proteox, port_open)

FAST = dict(timeout=0.3, start_timeout=3.0, retry_wait=0.01, exit_wait=0.3, connect_timeout=0.3)
GOOD_ENV = ('WAMP_USER="API_Controller_1"\nWAMP_USER_SECRET="secret"\nWAMP_REALM="ucss"\n'
            'WAMP_ROUTER_URL="ws://10.0.0.5:8080/ws"\nBIND_SERVER_TO_INTERFACE="localhost"\nSERVER_PORT="{port}"\n')
HERE = os.path.dirname(os.path.abspath(__file__))


def fridge(server, **changes) -> Proteox:
    return Proteox("proteox", server=server, host=server.host, port=server.port, **(FAST | changes))


class _Records(logging.Handler):
    def __init__(self):
        super().__init__(logging.DEBUG)
        self.records = []

    def emit(self, record):
        self.records.append(record)

    def messages(self, level):
        return [r.getMessage() for r in self.records if r.levelno == level]


@contextmanager
def logged():
    """Every log message while inside, for checking what is reported (and how often)."""
    handler, root = _Records(), logging.getLogger()
    previous = root.level
    root.addHandler(handler)
    root.setLevel(logging.DEBUG)
    try:
        yield handler
    finally:
        root.removeHandler(handler)
        root.setLevel(previous)


def wait_for(condition, timeout=3.0):
    deadline = time.monotonic() + timeout
    while not condition():
        if time.monotonic() > deadline:
            return False
        time.sleep(0.01)
    return True


# ---------------------------------------------------------------- reading, and the replies

def test_reads_the_mixing_chamber():
    server = FakeServer()
    f = fridge(server)
    try:
        assert f.T_mc() == 0.0112 and f.decs_version == "1.7.2.9015"
        assert f.get_idn() == {"vendor": "QD - Oxford", "model": "DECS", "serial": "decs-test", "firmware": "1.7.2.9015"}
        assert server.fake.commands == ["*IDN?", "get_MC_T"] and server.starts == 1
        f.snapshot(update=True)
        assert server.fake.commands == ["*IDN?", "get_MC_T"], "a snapshot must never ask DECS"
    finally:
        f.close()
    assert server.fake.commands[-1] == "SHUTDOWN" and not server.fake.process_alive, "started here: stopped at the end"


def test_a_reply_that_is_not_a_number_is_retried():
    server = FakeServer(faults=[["error"]])
    with logged() as log:
        f = fridge(server)
        try:
            assert f.T_mc() == 0.0112
        finally:
            f.close()
    assert server.fake.commands.count("get_MC_T") == 2
    assert any(ERROR_REPLY in m for m in log.messages(logging.WARNING)), log.messages(logging.WARNING)


def test_replies_that_are_never_valid_give_up_with_the_replies():
    for reply in ("nan", "-0.01", "0", ERROR_REPLY):
        server = FakeServer(values={"get_MC_T": reply})
        f = fridge(server)
        try:
            refused(lambda: f.T_mc(), f"No valid T_mc from the Proteox after 3 attempts: get_MC_T -> {reply!r}",
                    error=FridgeUnavailable)
            assert server.fake.commands.count("get_MC_T") == 3 and server.starts == 1, reply
            assert f.try_read("T_mc") is None
        finally:
            f.close()


def test_a_late_reply_is_never_taken_for_the_next_answer():
    """No reply in time: the connection is dropped; the reply that comes later (0.999) must never be read."""
    server = FakeServer(faults=[["late"]])
    f = fridge(server)
    try:
        assert f.T_mc() == 0.0112
        assert server.starts == 1 and server.fake.connections == 2, "a new connection, no restart"
    finally:
        f.close()


# ---------------------------------------------------------------- losing decs_visa

def test_shutdown_restarts_decs_visa():
    """SHUTDOWN: decs_visa ended its DECS session (and exited). It is started again; the reading is repeated."""
    server = FakeServer(faults=[["shutdown"]])
    with logged() as log:
        f = fridge(server)
        try:
            assert f.T_mc() == 0.0112
            assert server.starts == 2 and server.kills == 0
        finally:
            f.close()
    assert any("reconnecting to decs_visa" in m for m in log.messages(logging.WARNING))
    assert any("ended its DECS session" in m for m in log.messages(logging.WARNING))
    assert not any("not a valid reading" in m for m in log.messages(logging.WARNING)), \
        "SHUTDOWN is recognised at once, not retried as if it were a bad reply"


def test_a_dropped_connection_reconnects_without_restarting():
    server = FakeServer(faults=[["drop"]])
    f = fridge(server)
    try:
        assert f.T_mc() == 0.0112
        assert server.starts == 1 and server.fake.connections == 2
    finally:
        f.close()


def test_a_decs_visa_that_stops_answering_is_restarted():
    """Its socket thread died: the port closes, the process stays. Started here, so it is stopped and started again."""
    server = FakeServer(faults=[["hang"]])
    f = fridge(server)
    try:
        assert f.T_mc() == 0.0112
        assert server.kills == 1 and server.starts == 2
    finally:
        f.close()


def test_reconnections_are_limited_then_unavailable_until_allowed_again():
    server = FakeServer(faults_every_start=["shutdown"])     # every decs_visa ends its session at the first reading
    f = fridge(server, reconnects=2, reconnect_window=600.0)
    offset = [0.0]
    f._now = lambda: time.monotonic() + offset[0]
    try:
        refused(lambda: f.T_mc(), "No valid T_mc from the Proteox after 3 attempts", error=FridgeUnavailable)
        assert server.starts == 3, "two reconnections, each with a new decs_visa"
        refused(lambda: f.T_mc(), "2 reconnections in the last 10 min", error=FridgeUnavailable)
        assert f.unavailable and server.starts == 3
        started = time.monotonic()
        refused(lambda: f.T_mc(), "tried again in", error=FridgeUnavailable)
        assert time.monotonic() - started < 0.1 and server.starts == 3, "unavailable: fails at once, starts nothing"
        offset[0] = 601.0                                    # the window has passed
        assert not f.unavailable
        # tried again: two more reconnections (the first attempt needs one too), then the limit again
        refused(lambda: f.T_mc(), "2 reconnections in the last 10 min", error=FridgeUnavailable)
        assert server.starts == 5, server.starts
    finally:
        f.close()


def test_decs_visa_refusing_control_at_the_start_says_why():
    server = FakeServer(claims=["refused"])
    refused(lambda: fridge(server), REFUSED_LOG, error=FridgeUnavailable)
    assert not server.fake.process_alive and not server.ours
    f = fridge(FakeServer())          # the name "proteox" is free again: the failed one was closed
    f.close()


def test_decs_visa_is_stopped_at_the_end_only_if_this_code_started_it():
    by_hand = FakeServer(running=True)
    f = fridge(by_hand)
    f.close()
    assert by_hand.starts == 0 and "SHUTDOWN" not in by_hand.fake.commands and by_hand.fake.process_alive
    by_hand.fake.stop()
    with logged() as log:
        earlier = FakeServer(running=True, ours=True)    # left running by an earlier run that didn't end cleanly
        f = fridge(earlier)
        f.close()
    assert earlier.starts == 0 and earlier.fake.commands[-1] == "SHUTDOWN" and not earlier.fake.process_alive
    assert any("started by an earlier run" in m for m in log.messages(logging.INFO))


def test_the_quick_read_and_try_read_never_wait_or_raise():
    server = FakeServer()
    f = fridge(server)
    try:
        server.fake.stop()                               # decs_visa gone
        started = time.monotonic()
        assert f.try_read("T_mc", attempts=1, reconnect=False) is None
        assert f.try_read("T_mc", attempts=1, reconnect=False) is None
        assert time.monotonic() - started < 1.0 and server.starts == 1, "one try, no reconnection"
        assert f.T_mc() == 0.0112 and server.starts == 2, "an ordinary read reconnects"
    finally:
        f.close()


def test_a_slow_reply_is_waited_for_and_timed():
    import inspect
    assert inspect.signature(Proteox.__init__).parameters["timeout"].default == 60.0, "DECS can take over 10 s"
    server = FakeServer()
    f = fridge(server, timeout=2.0)
    try:
        server.fake.late_s = 0.5
        server.fake.faults += ["late"]                       # the reply comes after 0.5 s: within the timeout
        assert f.T_mc() == 0.999 and server.starts == 1, "waited for, not restarted"
        f.T_mc()
        summary = f.reply_summary()
        assert summary.startswith("2 replies: median") and "slowest 0.5" in summary, summary
    finally:
        f.close()


def test_closing_lets_a_reading_in_progress_end_without_retrying_or_reconnecting():
    import threading
    server = FakeServer()
    f = fridge(server, timeout=0.5)
    outcome = []

    def read():
        try:
            outcome.append(f.T_mc())
        except FridgeUnavailable as e:
            outcome.append(str(e))
    server.fake.faults += ["silent"]                         # this reading never gets its reply
    reader = threading.Thread(target=read)
    with logged() as log:
        reader.start()
        assert wait_for(lambda: server.fake.commands[-1:] == ["get_MC_T"])
        f.close()
        reader.join(3.0)
    assert outcome and "closing" in outcome[0], outcome
    assert server.starts == 1 and server.fake.commands.count("*IDN?") == 1, "no reconnection while closing"
    assert any("Waiting for the fridge reading in progress" in m for m in log.messages(logging.INFO))
    assert not any("reconnecting" in m for m in log.messages(logging.WARNING))


# ---------------------------------------------------------------- the background reader

def test_the_background_reader_keeps_the_latest_and_survives_losing_the_fridge():
    server = FakeServer(running=True)                    # started by hand: never restarted by the code
    f = Proteox("proteox", host=server.host, port=server.port, reconnects=1000, **FAST)
    try:
        with logged() as log:
            with BackgroundReader(f, ["T_mc"], interval=0.05, stale_after=0.5) as reader:
                assert wait_for(lambda: reader.value("T_mc") == 0.0112)
                server.fake.values["get_MC_T"] = "0.0200"
                assert wait_for(lambda: reader.value("T_mc") == 0.02)
                server.fake.stop()                       # the fridge is gone...
                assert wait_for(lambda: reader.value("T_mc") is None, timeout=5.0), "stale readings aren't values"
                assert reader.latest("T_mc")[0] == 0.02, "the last reading (with its time) is still there"
                # (gone for longer than one reading's retries: only then is it reported as lost)
                assert wait_for(lambda: any("no T_mc readings for now" in m for m in log.messages(logging.WARNING)),
                                timeout=10.0)
                server._new()                            # ...and back
                assert wait_for(lambda: reader.value("T_mc") == 0.0112, timeout=5.0)
        assert sum("no T_mc readings for now" in m for m in log.messages(logging.WARNING)) == 1, "lost: said once"
        assert sum("readings are back" in m for m in log.messages(logging.INFO)) == 1, "back: said once"
        refused(lambda: BackgroundReader(f, ["T_xx"]), "Unknown reading(s) T_xx")
    finally:
        f.close()
        server.fake.stop()


# ---------------------------------------------------------------- the real decs_visa process

def decs_visa_folder(port: int, extra: str = "") -> str:
    """A folder set up like decs_visa's src: a decs_visa.py (here: the simulated one) and a .env."""
    folder = tempfile.mkdtemp()
    with open(os.path.join(folder, "decs_visa.py"), "w", encoding="utf-8") as f:
        f.write(f"import sys\nsys.path.insert(0, {HERE!r})\nimport fake_decs_visa\nfake_decs_visa.main()\n")
    with open(os.path.join(folder, ".env"), "w", encoding="utf-8") as f:
        f.write(GOOD_ENV.format(port=port) + extra)
    return folder


def test_the_set_up_is_checked_before_starting():
    folder = tempfile.mkdtemp()
    server = DecsVisaServer(folder, python=sys.executable, port=12345)
    refused(server.check, "There is no decs_visa.py in")
    refused(server.check, ".env doesn't exist: copy .env_dummy")
    refused(lambda: DecsVisaServer(folder, python=os.path.join(folder, "nope.exe")).check(), "doesn't exist (the `python`")
    with open(os.path.join(folder, "decs_visa.py"), "w") as f:
        f.write("")
    with open(os.path.join(folder, ".env"), "w") as f:     # decs_visa's own .env_dummy, unchanged
        f.write('WAMP_USER="API_Controller_1"\nWAMP_USER_SECRET="******"\nWAMP_REALM="ucss"\n'
                'WAMP_ROUTER_URL="ws://www.xxx.yyy.zzz:8080/ws"\nBIND_SERVER_TO_INTERFACE="localhost"\n'
                'SERVER_PORT="33576"\n')
    for expected in ("WAMP_USER_SECRET is still the placeholder", "WAMP_ROUTER_URL is still the placeholder",
                     "has SERVER_PORT 33576, but this code connects to port 12345"):
        refused(server.check, expected)
    with open(os.path.join(folder, ".env"), "w") as f:
        f.write(GOOD_ENV.format(port=12345).replace('"localhost"', '""'))
    warnings = server.check()
    assert len(warnings) == 1 and "anyone on it could control the fridge" in warnings[0], warnings


def test_a_real_decs_visa_process_is_started_read_and_stopped():
    port = free_port()
    folder = decs_visa_folder(port)
    f = Proteox("proteox", decs_visa_folder=folder, python=sys.executable, port=port, timeout=2.0,
                start_timeout=15.0, retry_wait=0.01)
    process = f._server.process
    try:
        assert f.T_mc() == 0.0112 and os.path.isfile(os.path.join(folder, MARKER))
        assert process.poll() is None
    finally:
        f.close()
    assert process.wait(10) == 0, "SHUTDOWN: it exits by itself"
    assert not os.path.isfile(os.path.join(folder, MARKER)) and not port_open("127.0.0.1", port)
    log = open(os.path.join(folder, "decs_visa.log"), encoding="utf-8").read()
    assert "WAMP shutdown request" in log, log
    assert "fake decs_visa running" in open(os.path.join(folder, "decs_visa_console.log"), encoding="utf-8").read()


def test_a_real_leftover_from_an_earlier_run_is_adopted_and_stopped():
    port = free_port()
    folder = decs_visa_folder(port)
    earlier = DecsVisaServer(folder, python=sys.executable, port=port)
    earlier.start()                                       # an earlier run that never stopped it
    earlier.wait_until_listening(15.0)
    f = Proteox("proteox", decs_visa_folder=folder, python=sys.executable, port=port, timeout=2.0, start_timeout=15.0)
    assert f._server.process is None and f._server.ours, "adopted: ours, though not started by this object"
    f.close()
    assert earlier.process.wait(10) == 0 and not os.path.isfile(os.path.join(folder, MARKER))


def test_a_real_decs_visa_that_stops_answering_is_killed_and_restarted():
    port = free_port()
    folder = decs_visa_folder(port, extra='FAKE_FAULTS="hang"\n')
    f = Proteox("proteox", decs_visa_folder=folder, python=sys.executable, port=port, timeout=2.0,
                start_timeout=15.0, retry_wait=0.01, exit_wait=0.5)
    first = f._server.process
    with open(os.path.join(folder, ".env"), "w", encoding="utf-8") as env:   # the next one will answer
        env.write(GOOD_ENV.format(port=port))
    try:
        assert f.T_mc() == 0.0112
        assert first.poll() is not None, "the stuck one was stopped"
        assert f._server.process is not first and f._server.process.poll() is None
    finally:
        f.close()


def test_the_station_entry_matches_the_class():
    """my_setup/station_config.yaml's "proteox" entry: the class, and only settings the class has."""
    import inspect
    import yaml
    from core.setup_station import STATION_CONFIG_PATH
    with open(STATION_CONFIG_PATH, encoding="utf-8") as f:
        entry = yaml.safe_load(f)["instruments"]["proteox"]
    assert entry["type"] == "instruments.proteox.Proteox"
    accepted = set(inspect.signature(Proteox.__init__).parameters)
    assert set(entry["init"]) <= accepted, set(entry["init"]) - accepted
    assert entry["init"]["port"] == 33576


def test_a_folder_starting_with_tilde_is_the_users_own():
    """decs_visa_folder as station_config.yaml gives it ('~\\Documents\\decs_visa\\src'): the user folder of whoever
    runs the code, so the same line works on any PC, and no one's user name is in the repository."""
    import yaml
    from pathlib import Path
    from core.setup_station import STATION_CONFIG_PATH
    with open(STATION_CONFIG_PATH, encoding="utf-8") as f:
        written = yaml.safe_load(f)["instruments"]["proteox"]["init"]["decs_visa_folder"]
    assert written.startswith("~"), written
    server = DecsVisaServer(written, python="~/envs/decs/python.exe")
    assert server.folder == Path.home() / "Documents" / "decs_visa" / "src", server.folder
    assert server.env_file == server.folder / ".env"
    assert server.python == str(Path.home() / "envs" / "decs" / "python.exe"), server.python
    assert DecsVisaServer(server.folder).folder == server.folder, "a full path is kept as it is"


def test_proteox_check_runs_and_keep_leaves_decs_visa_for_the_next_run():
    import contextlib
    import io
    from tools import proteox_check
    port = free_port()
    folder = decs_visa_folder(port)
    station = os.path.join(tempfile.mkdtemp(), "station.yaml")
    with open(station, "w", encoding="utf-8") as f:
        f.write(f"instruments:\n  proteox:\n    type: instruments.proteox.Proteox\n    init:\n"
                f"      decs_visa_folder: '{folder}'\n      python: '{sys.executable}'\n      port: {port}\n")
    proteox_check.STATION_CONFIG_PATH = station
    shown = io.StringIO()
    for argv in (["--readings", "2", "--background", "1", "--keep"], ["--readings", "1", "--background", "1"]):
        sys.argv = ["tools/proteox_check.py", *argv]
        with contextlib.redirect_stdout(shown):
            assert proteox_check.main() == 0, shown.getvalue()
        if "--keep" in argv:
            assert port_open("127.0.0.1", port) and os.path.isfile(os.path.join(folder, MARKER)), "kept running"
    text = shown.getvalue()
    assert "T_mc, 2 readings 1 s apart: 11.2 mK, 11.2 mK" in text and "decs_visa left running (--keep)" in text, text
    assert "background reader, 1 s: 1 of 1 checks had a reading" in text, text
    assert wait_for(lambda: not port_open("127.0.0.1", port, timeout=0.2), timeout=10.0), "the second run stopped it"
    assert not os.path.isfile(os.path.join(folder, MARKER))


if __name__ == "__main__":
    run_tests(globals())
