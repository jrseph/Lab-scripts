"""
Bench check of streaming from the MFLI: subscribe, then poll() every so often. Does every sample arrive, at which
rates, and what does a sample look like? (docs/design_time_resolved.md, "Continuous streaming": before building it.)

    python tools/stream_check.py                     (from the scripts folder; about 4 minutes)
    python tools/stream_check.py --seconds 30 --demod-rates 1e3 1e4 --averaging 8 4 0 --poll 0.5 2 5
    python tools/stream_check.py --demods 0 1 2 3 --demod-rates 837 13393 --averaging    (4 demodulators together)

Two sources, each at a few rates, each polled at a few intervals (a sleep, then one poll for what has arrived):
  - demodulator 0:  /devN/demods/0/sample, at its rate (--demod-rates, Sa/s; the MFLI rounds them); with
    --demods 0 1 2 3, those demodulators streamed together (one subscription, as Stream("demods", ...) does), each
    one counted, and how far each one's first timestamp is from demodulator 0's, in samples (a whole number: their
    samples are on one grid, the same moments on the MFLI's clock);
  - the aux inputs: /devN/auxins/0/sample, at 937.5 kSa/s / 2^averaging, at most 234,375 Sa/s (--averaging, 0 to
    16; measured 2026-12-14, aux_rate() in instruments/mfli_stream.py).
For each: the rate measured from the MFLI's timestamps, the samples received, the samples LOST (gaps in the
timestamps), what poll() itself said about a loss, and how long each poll() took. First, a sample of each source
printed in full (its fields), to write the real code against.

Before running it: close LabOne's plotting and scope tabs in the browser (they share the MFLI's network link, so
they lower the rates kept up with), and nothing else may be using the instruments.

It only READS. Nothing is output: the signal outputs and aux outputs are not touched. It changes these settings
while it runs, and puts them back at the end however it ends: the rate and enable of each demodulator streamed
(demodulator 0, or those of --demods), and the aux inputs' averaging. It holds the run lock (no measurement can run meanwhile). Nothing is saved.
"""

import argparse
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))   # the scripts folder (core, my_setup, ...)

import numpy as np
import yaml

from core import run_lock
from instruments.mfli_stream import aux_rate

DETECT = 0x0008              # poll() flag: detect data-loss holes (zhinst.core's poll docstring)
MAX_PER_POLL = 10e6          # samples: a longer interval at a high rate would need GBs in one poll


def mfli_entry() -> dict:
    """The MFLI's serial, host and port, from my_setup/station_config.yaml."""
    from core.setup_station import STATION_CONFIG_PATH, missing_station_config
    if missing_station_config():
        raise SystemExit(missing_station_config())
    with open(STATION_CONFIG_PATH, encoding="utf-8") as f:
        entry = (yaml.safe_load(f).get("instruments") or {}).get("mfli") or {}
    init = entry.get("init") or {}
    if not init.get("serial") or not init.get("host"):
        raise SystemExit("my_setup/station_config.yaml has no mfli entry with a serial and a host.")
    return {"serial": str(init["serial"]).lower(), "host": init["host"], "port": int(init.get("port", 8004))}


def connect(host: str, port: int):
    """The MFLI's data server (zhinst.core, API level 6): the tests replace this with a fake."""
    import zhinst.core
    return zhinst.core.ziDAQServer(host, port, 6)


def describe_sample(value) -> list[str]:
    """One line per field of a polled sample: its name, type, length and first value (the real format)."""
    if not isinstance(value, dict):
        return [f"   (not a dict: {type(value).__name__}: {value!r:.200})"]
    lines = []
    for key, field in value.items():
        if isinstance(field, np.ndarray):
            first = field.flat[0] if field.size else "(empty)"
            lines.append(f"   {key:<14} array {field.dtype}, {field.size} values, first {first!r}")
        elif isinstance(field, dict):
            lines.append(f"   {key:<14} dict: {', '.join(map(str, field.keys()))}")
        else:
            lines.append(f"   {key:<14} {type(field).__name__}: {field!r:.120}")
    return lines


def find_losses(value) -> list[str]:
    """Any field whose name speaks of a loss (e.g. a 'dataloss' flag) and which is not zero, by name."""
    found = []
    if isinstance(value, dict):
        for key, field in value.items():
            if "loss" in str(key).lower() and not isinstance(field, dict):
                try:
                    if np.any(np.asarray(field) != 0):
                        found.append(str(key))
                except (TypeError, ValueError):
                    found.append(str(key))
            found += find_losses(field)
    return found


def samples_in(chunk: dict) -> tuple[np.ndarray | None, int]:
    """(the timestamps, if there is one per sample, else None; the number of samples) of one polled chunk."""
    lengths = [np.size(field) for key, field in chunk.items()
               if isinstance(field, np.ndarray) and "loss" not in str(key).lower()]
    count = max(lengths, default=0)
    stamps = chunk.get("timestamp")
    if stamps is not None and np.size(stamps) == count and count > 0:
        return np.asarray(stamps), count
    return None, count


class Tally:
    """Counts the samples of one test as the polls come in (nothing is kept but the counts)."""

    def __init__(self, clockbase: float):
        self.clockbase = clockbase
        self.received = 0
        self.first = self.last = None
        self.step = None               # ticks between samples (the most common difference, from the first poll)
        self.lost = 0
        self.gaps = 0
        self.largest_gap = 0           # samples missing in one gap
        self.loss_flags = []           # what poll() said about a loss, if anything
        self.unstamped = 0             # samples counted without a timestamp each (no gap check possible)

    def add_unstamped(self, count: int) -> None:
        self.received += count
        self.unstamped += count

    def add(self, timestamps: np.ndarray) -> None:
        stamps = np.asarray(timestamps, dtype=np.int64).ravel()
        if stamps.size == 0:
            return
        if self.step is None and stamps.size > 1:
            values, counts = np.unique(np.diff(stamps), return_counts=True)
            self.step = int(values[np.argmax(counts)])
        if self.last is not None:
            stamps_with_last = np.concatenate([[self.last], stamps])
        else:
            stamps_with_last = stamps
            self.first = int(stamps[0])
        self.received += stamps.size
        self.last = int(stamps[-1])
        if self.step and stamps_with_last.size > 1:
            missing = np.rint(np.diff(stamps_with_last) / self.step).astype(np.int64) - 1
            missing = missing[missing > 0]
            self.lost += int(missing.sum())
            self.gaps += int(missing.size)
            if missing.size:
                self.largest_gap = max(self.largest_gap, int(missing.max()))

    def rate(self) -> float:
        """Sa/s measured from the timestamps."""
        if self.step:
            return self.clockbase / self.step
        return float("nan")


def stream(daq, paths, seconds: float, interval: float, clockbase: float, show_format: bool) -> dict:
    """Subscribe to `paths` (one, or several together), poll every `interval` s for `seconds`, and count what arrived
    from each: {"tally": the first path's, "tallies": {path: Tally}, "poll_times": [...]}."""
    paths = [paths] if isinstance(paths, str) else list(paths)
    tallies = {path: Tally(clockbase) for path in paths}
    poll_times = []
    daq.unsubscribe("*")
    daq.sync()
    for path in paths:
        daq.subscribe(path)
    try:
        start = time.monotonic()
        while time.monotonic() - start < seconds:
            time.sleep(interval)
            before = time.perf_counter()
            data = daq.poll(0.05, 500, flags=DETECT, flat=True)
            poll_times.append(time.perf_counter() - before)
            found = {str(k).lower(): v for k, v in data.items()}
            if not any(path.lower() in found for path in paths):
                if data and show_format:
                    print(f"  (poll returned other paths: {', '.join(map(str, data))})")
                continue
            for path in paths:
                value = found.get(path.lower())
                if value is None:
                    continue
                chunks = value if isinstance(value, list) else [value]
                if show_format:
                    print(f"\n  A sample of {path}, as poll(..., flat=True) returns it"
                          f"{f' (a list of {len(chunks)} chunks; the first)' if isinstance(value, list) else ''}:")
                    print("\n".join(describe_sample(chunks[0])))
                    show_format = False
                for chunk in chunks:
                    tallies[path].loss_flags += find_losses(chunk)
                    if isinstance(chunk, dict):
                        stamps, count = samples_in(chunk)
                        if stamps is not None:
                            tallies[path].add(stamps)
                        else:
                            tallies[path].add_unstamped(count)
    finally:
        for path in paths:
            daq.unsubscribe(path)
    return {"tally": tallies[paths[0]], "tallies": tallies, "poll_times": poll_times}


def offset_line(name: str, tally: Tally, reference: Tally) -> str:
    """How far this demodulator's first timestamp is from the reference's (demodulator 0's), in samples."""
    if tally.first is None or reference.first is None or not reference.step:
        return f"  {name:<23} offset from demodulator 0: - (no samples to compare)"
    ticks = tally.first - reference.first
    samples = ticks / reference.step
    grid = "on one grid" if abs(samples - round(samples)) < 0.01 else "NOT on one grid"
    return f"  {name:<23} offset from demodulator 0: {ticks:+,} ticks = {samples:+.3f} samples ({grid})"


def result_line(source: str, setting: str, interval: float, outcome: dict) -> str:
    tally, poll_times = outcome["tally"], outcome["poll_times"]
    start = f"  {source:<6} {setting:<16} every {interval:>4g} s   "
    if tally.received == 0:
        return start + f"!! NOTHING arrived ({len(poll_times)} polls)"
    expected = tally.received + tally.lost
    times = f"{1e3 * np.mean(poll_times):.0f}/{1e3 * max(poll_times):.0f} ms" if poll_times else "-"
    lost = f"{tally.lost:,} in {tally.gaps} gaps (largest {tally.largest_gap:,})" if tally.lost else "none"
    if tally.unstamped:
        lost += f" (but {tally.unstamped:,} samples had no timestamp each: not checked)"
    flags = f"; poll flagged: {', '.join(sorted(set(tally.loss_flags)))[:80]}" if tally.loss_flags else ""
    return (start + f"{tally.rate():>11,.0f} Sa/s   "
            f"received {tally.received:>11,} of {expected:>11,}   lost: {lost}   poll {times}{flags}")


@run_lock.exclusive("python tools/stream_check.py")
def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--seconds", type=float, default=15.0, help="s of streaming per test (default 15)")
    parser.add_argument("--demod-rates", type=float, nargs="*", default=[1e3, 1e4, 1e5],
                        help="demodulator 0's rates to try, Sa/s (default 1e3 1e4 1e5; none: skip)")
    parser.add_argument("--averaging", type=int, nargs="*", default=[10, 6, 3, 0],
                        help="aux input averaging values to try, 0-16 (default 10 6 3 0; none: skip)")
    parser.add_argument("--poll", type=float, nargs="+", default=[0.5, 2.0],
                        help="the intervals between polls to try, s (default 0.5 2)")
    parser.add_argument("--demods", type=int, nargs="+", default=[0],
                        help="the demodulators streamed together at each rate, 0-3 (default 0)")
    args = parser.parse_args(argv)
    if any(not 0 <= n <= 16 for n in args.averaging):
        parser.error("--averaging values must be 0 to 16")
    if any(not 0 <= n <= 3 for n in args.demods) or len(set(args.demods)) != len(args.demods):
        parser.error("--demods: each of 0 to 3, once")

    entry = mfli_entry()
    dev = entry["serial"]
    print(f"Connecting to the MFLI {dev} at {entry['host']}:{entry['port']}...")
    daq = connect(entry["host"], entry["port"])
    clockbase = float(daq.getDouble(f"/{dev}/clockbase"))
    print(f"Connected. Its clock: {clockbase / 1e6:g} MHz (the timestamps count it).")

    demods = args.demods
    saved = {"rate": {n: daq.getDouble(f"/{dev}/demods/{n}/rate") for n in demods},
             "enable": {n: daq.getInt(f"/{dev}/demods/{n}/enable") for n in demods},
             "averaging": daq.getInt(f"/{dev}/auxins/0/averaging")}
    now = "; ".join(f"demodulator {n} rate {saved['rate'][n]:,.0f} Sa/s, enable {saved['enable'][n]}" for n in demods)
    print(f"Settings now (put back at the end): {now}; aux input averaging {saved['averaging']}.")
    lines = []
    shown = set()

    def case(source: str, setting: str, interval: float, paths) -> None:
        """One test, its result lines printed and kept (several demodulators: one each, and their offsets); an
        error is reported and the next test goes on."""
        paths = [paths] if isinstance(paths, str) else list(paths)
        new = []
        try:
            outcome = stream(daq, paths, args.seconds, interval, clockbase, show_format=source not in shown)
            shown.add(source)
            tallies = outcome["tallies"]
            if len(paths) == 1:
                new.append(result_line(source, setting, interval, outcome))
            else:
                names = {path: f"demod{path.split('/demods/')[1].split('/')[0]}" for path in paths}
                for path in paths:
                    new.append(result_line(names[path], setting, interval,
                                           {"tally": tallies[path], "poll_times": outcome["poll_times"]}))
                for path in paths[1:]:
                    new.append(offset_line(names[path], tallies[path], tallies[paths[0]]))
        except Exception as e:
            new.append(f"  {source:<6} {setting:<16} every {interval:>4g} s   !! ERROR: {type(e).__name__}: {e}")
        lines.extend(new)
        print("\n".join(new))

    try:
        if args.demod_rates:
            for n in demods:
                daq.setInt(f"/{dev}/demods/{n}/enable", 1)
        which = f"Demodulator {demods[0]}" if len(demods) == 1 else f"Demodulators {', '.join(map(str, demods))}"
        for rate in args.demod_rates:
            for n in demods:
                daq.setDouble(f"/{dev}/demods/{n}/rate", rate)
            daq.sync()
            actual = daq.getDouble(f"/{dev}/demods/{demods[0]}/rate")
            others = {n: daq.getDouble(f"/{dev}/demods/{n}/rate") for n in demods[1:]}
            if any(r != actual for r in others.values()):
                print(f"  (the MFLI gave them different rates: "
                      f"{', '.join(f'{n}: {r:,.6g}' for n, r in {demods[0]: actual, **others}.items())} Sa/s)")
            for interval in args.poll:
                interval = min(interval, MAX_PER_POLL / (actual * len(demods)))
                print(f"\n{which} at {actual:,.0f} Sa/s (asked {rate:,.0f}), a poll every {interval:g} s, "
                      f"{args.seconds:g} s...")
                case("demod", f"rate {actual:,.0f}", interval, [f"/{dev}/demods/{n}/sample" for n in demods])
        for n in args.averaging:
            daq.setInt(f"/{dev}/auxins/0/averaging", n)
            daq.sync()
            nominal = aux_rate(n)
            for interval in args.poll:
                interval = min(interval, MAX_PER_POLL / nominal)
                print(f"\nAux inputs at averaging {n} ({nominal:,.0f} Sa/s expected), a poll every {interval:g} s, "
                      f"{args.seconds:g} s...")
                case("aux", f"averaging {n}", interval, f"/{dev}/auxins/0/sample")
    except KeyboardInterrupt:
        print("\nStopped (Ctrl+C).")
    finally:
        try:
            daq.unsubscribe("*")
            for n in demods:
                daq.setDouble(f"/{dev}/demods/{n}/rate", saved["rate"][n])
                daq.setInt(f"/{dev}/demods/{n}/enable", saved["enable"][n])
            daq.setInt(f"/{dev}/auxins/0/averaging", saved["averaging"])
            daq.sync()
            print("\nSettings put back as they were.")
        except Exception as e:                       # (the summary is still printed)
            print(f"\n!! The settings could NOT all be put back ({e}): check the rate and enable of demodulator"
                  f"{'s' if len(demods) > 1 else ''} {', '.join(map(str, demods))}, and the aux input averaging, in "
                  f"LabOne.")
    print("\nSUMMARY (rate: measured from the timestamps; poll: mean/longest time of one poll() call)")
    print("\n".join(lines) if lines else "  (nothing measured)")
    print("Send this summary (and the sample formats above) back.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
