"""
Tests for tools/stream_check.py (the bench check of streaming from the MFLI), against a fake data server. No MFLI.

Run from the scripts folder:      python tests/test_stream_check.py

Checked:
  - the counting: samples received, the rate from the timestamps, and gaps found (also across two polls);
  - a loss flag from poll() is reported only when it isn't zero; samples without a timestamp each are counted
    and said to be unchecked;
  - a whole run: both sources streamed, each sample's format printed once, a summary; the three settings it
    changes are put back as they were; the outputs are never touched;
  - an error in one test is reported and the next tests go on; a source that sends nothing says so.
"""

import contextlib
import io

import numpy as np

import helpers  # noqa: F401  (sets up the import path, and a state folder of the tests' own)
from helpers import run_tests

from tools import stream_check  # noqa: E402
from tools.stream_check import Tally, find_losses, samples_in  # noqa: E402

DEV = "dev4324"
CLOCK = 60e6


class FakeDAQ:
    """Hands out demodulator / aux samples with consecutive timestamps; `drop` samples go missing at poll `gap_at`."""

    def __init__(self, per_poll=100, gap_at=None, drop=0, fail_at=None, silent=None):
        self.values = {f"/{DEV}/clockbase": CLOCK, f"/{DEV}/demods/0/rate": 1717.0, f"/{DEV}/demods/0/enable": 0,
                       f"/{DEV}/auxins/0/averaging": 7}
        self.sets = []
        self.subscribed = set()
        self.per_poll, self.gap_at, self.drop, self.fail_at, self.silent = per_poll, gap_at, drop, fail_at, silent
        self.polls = 0
        self.tick = 0

    def getDouble(self, path):
        return float(self.values[path])

    def getInt(self, path):
        return int(self.values[path])

    def setDouble(self, path, value):
        self.sets.append(path)
        self.values[path] = float(value)

    def setInt(self, path, value):
        self.sets.append(path)
        self.values[path] = int(value)

    def sync(self):
        pass

    def subscribe(self, path):
        self.subscribed.add(path)

    def unsubscribe(self, path):
        self.subscribed = set() if path == "*" else self.subscribed - {path}

    def poll(self, recording_time, timeout_ms, flags=0, flat=False):
        assert flat and flags & stream_check.DETECT
        self.polls += 1
        if self.fail_at == self.polls:
            raise RuntimeError("the data server went away")
        (path,) = self.subscribed
        if self.silent and self.silent in path:
            return {}
        if path.endswith("demods/0/sample"):
            step = round(CLOCK / self.values[f"/{DEV}/demods/0/rate"])
        else:
            step = 2 ** self.values[f"/{DEV}/auxins/0/averaging"] * 4      # (15 MSa/s ADC, 60 MHz clock)
        if self.polls == self.gap_at:
            self.tick += self.drop * step
        stamps = self.tick + step * np.arange(self.per_poll, dtype=np.uint64)
        self.tick = int(stamps[-1]) + step
        if path.endswith("demods/0/sample"):
            sample = {"timestamp": stamps, "x": np.zeros(self.per_poll), "y": np.zeros(self.per_poll),
                      "auxin0": np.zeros(self.per_poll), "dataloss": np.zeros(self.per_poll, dtype=bool)}
        else:
            sample = {"timestamp": stamps, "ch0": np.zeros(self.per_poll), "ch1": np.zeros(self.per_poll)}
        return {path: sample}


def run(daq, *args) -> tuple[int, str]:
    stream_check.connect = lambda host, port: daq
    stream_check.mfli_entry = lambda: {"serial": DEV, "host": "192.0.2.1", "port": 8004}
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        code = stream_check.main(["--seconds", "0.2", "--poll", "0.01", *args])
    return code, out.getvalue()


def test_samples_are_counted_and_gaps_found_also_across_polls():
    tally = Tally(CLOCK)
    tally.add(np.arange(0, 1000, 10))                  # 100 samples, every 10 ticks
    tally.add(np.arange(1000 + 5 * 10, 2000, 10))      # 5 missing between the two polls
    tally.add(np.r_[2000:2100:10, 2200:2300:10])       # 10 missing inside one poll (and 2000 itself: none missing)
    assert tally.received == 95 + 100 + 20, tally.received
    assert tally.lost == 5 + 10 and tally.gaps == 2 and tally.largest_gap == 10, (tally.lost, tally.gaps)
    assert tally.rate() == CLOCK / 10


def test_a_loss_flag_counts_only_when_set_and_unstamped_samples_are_said_to_be_unchecked():
    assert find_losses({"dataloss": np.zeros(5, dtype=bool), "x": np.ones(5)}) == []
    assert find_losses({"dataloss": np.array([0, 1, 0]), "x": np.ones(3)}) == ["dataloss"]
    stamps, count = samples_in({"timestamp": np.array([7]), "ch0": np.ones(50)})
    assert stamps is None and count == 50, "one timestamp for 50 values: not one per sample"
    stamps, count = samples_in({"timestamp": np.arange(50), "ch0": np.ones(50), "dataloss": np.zeros(80)})
    assert stamps is not None and count == 50
    tally = Tally(CLOCK)
    tally.add_unstamped(50)
    line = stream_check.result_line("aux", "averaging 0", 1, {"tally": tally, "poll_times": [0.01]})
    assert "50 samples had no timestamp each: not checked" in line, line


def test_a_run_streams_both_sources_prints_each_format_once_and_puts_the_settings_back():
    daq = FakeDAQ(gap_at=3, drop=7)
    code, out = run(daq, "--demod-rates", "1e4", "--averaging", "6")
    assert code == 0, out
    assert out.count("A sample of") == 2 and "ch0" in out and "auxin0" in out, out
    assert "SUMMARY" in out and "demod  rate 10,000" in out and "aux    averaging 6" in out, out
    assert "lost: 7 in 1 gaps (largest 7)" in out, out
    assert daq.values[f"/{DEV}/demods/0/rate"] == 1717.0 and daq.values[f"/{DEV}/demods/0/enable"] == 0
    assert daq.values[f"/{DEV}/auxins/0/averaging"] == 7 and "Settings put back" in out
    assert all("/sigouts/" not in p and "/auxouts/" not in p for p in daq.sets), daq.sets
    assert not daq.subscribed


def test_an_error_is_reported_the_next_tests_go_on_and_the_settings_are_put_back():
    daq = FakeDAQ(fail_at=2)
    code, out = run(daq, "--demod-rates", "1e5", "--averaging", "6")
    assert "!! ERROR: RuntimeError: the data server went away" in out, out
    assert "aux    averaging 6" in out and "received" in out.split("aux    averaging 6")[-1], out
    assert daq.values[f"/{DEV}/demods/0/rate"] == 1717.0 and daq.values[f"/{DEV}/demods/0/enable"] == 0
    assert daq.values[f"/{DEV}/auxins/0/averaging"] == 7 and not daq.subscribed



def test_a_source_that_sends_nothing_says_so():
    daq = FakeDAQ(silent="auxins")
    code, out = run(daq, "--demod-rates", "--averaging", "6")
    assert "aux    averaging 6" in out and "!! NOTHING arrived" in out, out


if __name__ == "__main__":
    run_tests(globals())
