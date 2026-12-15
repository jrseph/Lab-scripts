"""
Streaming from the MFLI: subscribe, then poll() for what has arrived, into one trace of a fixed length. For
Stream(...) (engine/acquire.py); the plan: docs/design_time_resolved.md, "Continuous streaming".

    stream = MFLIStream(mfli, "demod0", duration=10)                       # demodulator 0, at its rate in force
    stream = MFLIStream(mfli, "demods", duration=10, demods=[0, 1, 2])     # several demodulators, at demodulator 0's
    stream = MFLIStream(mfli, "auxin", duration=10, averaging=6, inputs=[0])  # the aux inputs directly
    stream.rate, stream.samples, stream.times     # Sa/s (as the MFLI has it), samples per trace, the time axis (s)
    taken = stream.take()                         # one trace: taken.traces {name: array}, .start_unix, .lost, .flagged

Each take(): subscribe (to every demodulator's node, for "demods": all in one subscription, so each poll gives
all of them); every POLL_EVERY_S, poll() for every sample since the last poll, until the MFLI's timestamps cover
the duration for every node (or EXTRA_WAIT_S after it: the rest is then lost); unsubscribe, however it ends (Ctrl+C
or an error included: the trace is then not kept). Each sample goes in its slot by its timestamp: slot k is
(timestamp - the start) / the step between samples. The start is the first timestamp, or with several nodes the
latest of their first timestamps (the moment all of them are streaming), so every demodulator shares one time
axis: their slots are the same moments on the MFLI's clock. (A node that never streams is waited for until the
end, then saved as NaN, with a warning; the others are kept, from their own latest first timestamp.) A slot no
sample came for stays NaN: lost, and counted for each node (taken.lost_each). The time axis is the same at every take (k / rate), so QCoDeS grids the data
(traces at every point of a sweep). (Samples lost BEFORE the first one that comes can't be seen in the
timestamps: the trace then starts that much later. poll()'s own report of a loss, `flagged`, still says so.)

It only READS: nothing is output. It sets the aux inputs' averaging (auxin), or the demodulators' rate when asked
(rate=; "demods" without it: demodulator 0's rate in force, on every one), for this measurement: the next
measurement's lock-in settings set the rate again. Several demodulators must stream at one rate (one time axis):
if the MFLI rounds their rates differently, it stops before subscribing. ("demods" streams the demodulators as
they are: setting up their harmonics is engine/acquire.py's, before.)

THE FORMAT of a polled sample (poll(..., flat=True)[path]): a dict of arrays, one value per sample, with
"timestamp" (in ticks of /devN/clockbase), the fields read (DEMOD_FIELDS, AUX_FIELDS below), and a dict "time"
whose "dataloss" and "blockloss" say if the data server lost samples (LOSS_FLAGS). Seen on dev4324 with
python tools/stream_check.py (2026-12-14).
"""

import logging
import math
import time
from dataclasses import dataclass

import numpy as np

AUX_BASE_RATE = 937_500.0      # Sa/s: the aux inputs' stream at averaging 0, before the cap (aux_rate)
AUX_MAX_RATE = 234_375.0       # Sa/s: the most the MFLI streams the aux inputs at
POLL_EVERY_S = 0.5             # s between polls (the MFLI keeps every sample meanwhile)
EXTRA_WAIT_S = 10.0            # s after the duration to wait for the last samples
DETECT = 0x0008                # poll() flag: detect data loss (the sample's time.dataloss)
DEMOD_FIELDS = {"X": "x", "Y": "y"}           # what is saved (as read: RMS) -> the sample's field
AUX_FIELDS = {0: "auxin0", 1: "auxin1"}       # Aux In 1 and 2 -> the sample's field
LOSS_FLAGS = ("dataloss", "blockloss")        # in the sample's "time" dict: non-zero if samples were lost


def _loss_flagged(chunk) -> bool:
    """Whether the data server says it lost samples in this chunk (its time.dataloss or time.blockloss)."""
    flags = chunk.get("time") or {}
    return any(np.any(np.asarray(flags.get(name, 0)) != 0) for name in LOSS_FLAGS)


def aux_rate(averaging: int) -> float:
    """Sa/s of /devN/auxins/0/sample at this averaging: 937.5 kSa/s / 2^averaging, at most 234,375 Sa/s. Measured on
    dev4324 with python tools/stream_check.py (2026-12-14, averaging 0, 3, 6 and 10): the stream is slower than the
    aux ADC's quoted 15 MSa/s. (take() stops if the timestamps disagree.)"""
    return min(AUX_BASE_RATE / 2 ** int(averaging), AUX_MAX_RATE)


@dataclass
class Taken:
    traces: dict           # name -> array of `samples` values (NaN where none came)
    start_unix: float      # when the trace started (the PC's clock, as it subscribed)
    lost: int              # samples that didn't come (every node's added up)
    flagged: bool          # poll() itself reported a loss
    lost_each: dict        # each node's ("demod0", "demod1", ... or "auxin") -> samples that didn't come


class MFLIStream:
    def __init__(self, mfli, source: str, duration: float, *, rate=None, averaging=None, inputs=None, demods=None):
        self.daq = mfli.session.daq_server
        dev = str(mfli.serial).lower()
        self.clockbase = float(self.daq.getDouble(f"/{dev}/clockbase"))
        if source in ("demod0", "demods"):
            numbers = [0] if source == "demod0" else list(demods or ())
            if not numbers:
                raise ValueError("A stream of demodulators needs which ones (demods=[0, 1, ...]).")
            rate_node = {n: f"/{dev}/demods/{n}/rate" for n in numbers}
            if rate is None and len(numbers) > 1:
                rate = self.daq.getDouble(rate_node[numbers[0]])     # (the others at the first's rate in force)
            if rate is not None:
                for n in numbers:
                    self.daq.setDouble(rate_node[n], float(rate))
                self.daq.sync()
            rates = {n: float(self.daq.getDouble(rate_node[n])) for n in numbers}   # (the MFLI rounds what it is given)
            if any(not math.isclose(r, rates[numbers[0]], rel_tol=1e-9) for r in rates.values()):
                each = ", ".join(f"demodulator {n} at {r:,.6g} Sa/s" for n, r in rates.items())
                raise ValueError(f"The demodulators to stream don't have one rate ({each}): they share one time axis. "
                                 f"Give the stream a rate (rate=) the MFLI keeps for every one.")
            self.rate = rates[numbers[0]]
            self.nodes = {f"/{dev}/demods/{n}/sample": (f"demod{n}", {f"demod{n}_{name}": field
                                                                       for name, field in DEMOD_FIELDS.items()})
                          for n in numbers}
        elif source == "auxin":
            self.daq.setInt(f"/{dev}/auxins/0/averaging", int(averaging))
            self.daq.sync()
            self.rate = aux_rate(averaging)
            self.nodes = {f"/{dev}/auxins/0/sample": ("auxin", {f"auxin{i}": AUX_FIELDS[i] for i in inputs})}
        else:
            raise ValueError(f"Unknown stream source {source!r}: 'demod0', 'demods' or 'auxin'.")
        if not self.rate > 0:
            raise ValueError(f"The MFLI gives a rate of {self.rate!r} Sa/s for {source}: nothing to stream.")
        self.fields = {name: field for _, fields in self.nodes.values() for name, field in fields.items()}
        self.step = self.clockbase / self.rate             # ticks between samples
        self.duration = float(duration)
        self.samples = max(1, int(round(self.duration * self.rate)))
        self.times = np.arange(self.samples) / self.rate

    def take(self) -> Taken:
        traces = {name: np.full(self.samples, np.nan) for name in self.fields}
        filled = {path: np.zeros(self.samples, dtype=bool) for path in self.nodes}
        reached, waiting = set(), []          # nodes whose samples reach the end; chunks until every node streams
        first, flagged = None, False
        subscribed = []
        start_unix = time.time()

        def place(waiting) -> None:           # each chunk's samples in their slots, from `first`
            for path, stamps, chunk in waiting:
                slots = np.rint((stamps - first) / self.step).astype(np.int64)
                keep = (slots >= 0) & (slots < self.samples)
                for name, field in self.nodes[path][1].items():
                    traces[name][slots[keep]] = np.asarray(chunk[field], dtype=float)[keep]
                filled[path][slots[keep]] = True
                if slots[-1] >= self.samples - 1:
                    reached.add(path)

        try:
            for path in self.nodes:
                self.daq.subscribe(path)
                subscribed.append(path)
            deadline = time.monotonic() + self.duration + EXTRA_WAIT_S
            while len(reached) < len(self.nodes) and time.monotonic() < deadline:
                time.sleep(POLL_EVERY_S)
                data = self.daq.poll(0.01, 100, flags=DETECT, flat=True)
                found = {str(k).lower(): v for k, v in data.items()}
                for path in self.nodes:
                    value = found.get(path)
                    for chunk in (value if isinstance(value, list) else [value] if value is not None else []):
                        stamps = np.asarray(chunk["timestamp"], dtype=np.int64)
                        if stamps.size == 0:
                            continue
                        self._check_step(path, stamps)
                        flagged = flagged or _loss_flagged(chunk)
                        waiting.append((path, stamps, chunk))
                if first is None and {path for path, _, _ in waiting} == set(self.nodes):
                    first = max(next(int(stamps[0]) for p, stamps, _ in waiting if p == path) for path in self.nodes)
                if first is not None:
                    place(waiting)
                    waiting = []
            if first is None and waiting:     # a node never streamed: the others' samples are kept, from their start
                first = max(next(int(stamps[0]) for p, stamps, _ in waiting if p == path)
                            for path in {path for path, _, _ in waiting})
                place(waiting)
        finally:
            for path in subscribed:
                self.daq.unsubscribe(path)
        lost_each = {self.nodes[path][0]: int(self.samples - np.count_nonzero(filled[path])) for path in self.nodes}
        for path in self.nodes:
            lost = lost_each[self.nodes[path][0]]
            if lost == self.samples:
                logging.warning(f"Stream {path}: no samples came in this trace (saved as NaN). Is it enabled?")
            elif lost:
                logging.warning(f"Stream {path}: {lost:,} of {self.samples:,} samples lost in this trace (saved as NaN)"
                                + (" (the MFLI's data server reported a loss)" if flagged else ""))
        return Taken(traces, start_unix, sum(lost_each.values()), flagged, lost_each)

    def _check_step(self, path: str, stamps) -> None:
        """Stops if the samples don't come at the rate expected: their slots (and the time axis) would be wrong."""
        if stamps.size < 2:
            return
        step = float(np.median(np.diff(stamps)))      # (a loss within the chunk doesn't move the median)
        if abs(step - self.step) > 0.01 * self.step:
            raise RuntimeError(f"Stream {path}: the MFLI's samples come every {step:,.0f} clock ticks "
                               f"({self.clockbase / step:,.0f} Sa/s), not every {self.step:,.0f} ({self.rate:,.0f} Sa/s) "
                               f"as expected, so the trace would be wrong: stopped. (The aux inputs' rate: aux_rate() "
                               f"in instruments/mfli_stream.py.)")
