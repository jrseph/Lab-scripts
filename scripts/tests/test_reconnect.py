"""
Riding out a lost connection (core/reconnect.py, and the queue's part in engine/queue.py). Simulated instruments
and a simulated clock: no instruments needed, no real waiting.

Run from the scripts folder:      python tests/test_reconnect.py

Checked:
  - what counts as a lost connection (timeouts, dropped connections, VISA and zhinst errors), and what doesn't
    (our own checks, zhinst's "no such node");
  - a command that fails is tried again until it works, within 3 minutes, then the instrument counts as lost and
    every later command fails at once; a VISA connection is reopened before each new attempt (with its timeout
    and line endings kept); every parameter of a QCoDeS instrument (the MFLI's nodes) is covered;
  - between measurements: an instrument that doesn't answer is connected again;
  - in a queue: a short drop is ridden out (the measurement completes, the gap is in its metadata); a lost MFLI
    stops the measurement, is connected again, the outputs are made safe on the new connection, and an unattended
    queue goes on; if it can't be reached, the queue stops.
"""

import helpers  # noqa: F401  (sets up the import path)
from helpers import LIMITS, NoSleep, keyboard, no_waiting, refused, run_tests, saved_data, temporary_experiment

from qcodes.station import Station  # noqa: E402
from qcodes.dataset import load_by_id  # noqa: E402
from qcodes.instrument import ChannelList, Instrument, InstrumentChannel  # noqa: E402
import zhinst.core.errors as zi_errors  # noqa: E402

from config.settings import magnet_settings, resolve_settings  # noqa: E402
from config.wiring import resolve_wiring  # noqa: E402
import core.reconnect as reconnect  # noqa: E402
from core.reconnect import (DROPOUTS, InstrumentLost, Link, Reconnector, RETRY_FOR_S, _keep_trying,  # noqa: E402
                            is_connection_error, protect)
from core.utils import lin  # noqa: E402
import engine.sweep as eng  # noqa: E402
from engine.queue import run_queue  # noqa: E402
from engine.sweep import Axis, Sweep  # noqa: E402
import measurements.instrument_helpers.mfli as mfli_mod  # noqa: E402
from simulated.mfli import FakeMFLI  # noqa: E402

no_waiting(eng, mfli_mod, reconnect)
EXP = temporary_experiment("reconnect")
STEPS = {"gate_increment": 0.05, "gate_pause": 0.0, "bias_increment": 1e-3, "bias_pause": 0.0}
STANDARD = resolve_wiring("standard", {"sigout": 1000}, 1e-7)
SETUP = {"input": "sigin", "sigin_range": 0.03, "sigin_coupling": "ac", "sigin_differential": False,
         "sigin_50ohm": False, "sigin_scaling": 1.0, "currin_range": 1e-5, "currin_scaling": 1.0,
         "sigout_range": 10.0, "sigout_differential": False, "sigout_50ohm": False, "float_inputs": False}
LOCKIN = {"frequency": 0.0, "amplitude": 30e-6, "time_constant": 0.01, "order": 4, "settle": 10, "rate": 2000,
          "harmonic": 1, "sinc": False}
MAGNET = magnet_settings({"ramp_rate": 0.1, "max_field": 8.0})


class VisaIOError(Exception):
    """Stands in for pyvisa's (recognised by its name)."""


# ---------------------------------------------------------------- what counts as a lost connection

def test_what_counts_as_a_lost_connection():
    lost = [TimeoutError("t"), ConnectionError("c"), ConnectionResetError("r"), VisaIOError("VI_ERROR_TMO"),
            zi_errors.TimeoutError("zi"), zi_errors.ConnectionError("zi"), zi_errors.CoreError("server gone")]
    not_lost = [ValueError("limits"), RuntimeError("the bias is not at 0"), zi_errors.NotFoundError("no such node"),
                zi_errors.ReadOnlyError("read only"), KeyError("x")]
    assert all(is_connection_error(e) for e in lost), [e for e in lost if not is_connection_error(e)]
    assert not any(is_connection_error(e) for e in not_lost), [e for e in not_lost if is_connection_error(e)]


# ---------------------------------------------------------------- every command

class Flaky:
    """A call that fails `failures` times (or for ever, with None), then answers."""
    def __init__(self, failures, error=TimeoutError):
        self.failures, self.error, self.calls = failures, error, 0
    def __call__(self, *args):
        self.calls += 1
        if self.failures is None or self.calls <= self.failures:
            raise self.error("simulated: not answering")
        return f"answer to {args}"


def test_a_command_is_tried_again_until_it_works():
    NoSleep.total, before = 0.0, len(DROPOUTS)
    flaky, link = Flaky(3), Link("awg")
    assert _keep_trying(link, flaky)("*IDN?") == "answer to ('*IDN?',)" and flaky.calls == 4
    assert NoSleep.total == 1 + 2 + 5, f"waits 1, 2, 5 s between attempts: {NoSleep.total}"
    assert len(DROPOUTS) == before + 1 and DROPOUTS[-1].startswith("awg back after 8.0 s"), DROPOUTS[-1:]
    assert not link.lost and link.down_since is None


def test_after_a_minute_the_instrument_is_lost_and_later_commands_fail_at_once():
    NoSleep.total = 0.0
    flaky, link = Flaky(None), Link("mfli")
    refused(lambda: _keep_trying(link, flaky)(), "simulated", TimeoutError)
    assert link.lost and abs(NoSleep.total - RETRY_FOR_S) < 1e-9, f"gave up after {NoSleep.total} s"
    calls, waited = flaky.calls, NoSleep.total
    refused(lambda: _keep_trying(link, flaky)(), "will be connected again", InstrumentLost)
    assert flaky.calls == calls and NoSleep.total == waited, "a lost instrument isn't even tried: no waiting"


def test_our_own_refusals_are_never_tried_again():
    flaky = Flaky(1, error=ValueError)
    refused(lambda: _keep_trying(Link("mfli"), flaky)(), "simulated", ValueError)
    assert flaky.calls == 1


class FakeHandle:
    opened = 0
    def __init__(self):
        FakeHandle.opened += 1
        self.timeout, self.read_termination, self.write_termination, self.closed = 2000, "\r\n", "\r\n", False
    def close(self):
        self.closed = True


class FakeVisaInstrument:
    """Like a QCoDeS VisaInstrument: ask_raw/write_raw through visa_handle; set_address opens a new one (with the
    default timeout and line endings, as QCoDeS does)."""
    def __init__(self, failures):
        self._address, self.visa_handle, self.flaky, self.handles = "TCPIP0::1.2.3.4::7020::SOCKET", None, Flaky(failures, VisaIOError), []
        self.set_address(self._address)
        self.visa_handle.timeout, self.visa_handle.read_termination = 30000, "\n"
    def set_address(self, address):
        self._address, self.visa_handle = address, FakeHandle()
        self.handles.append(self.visa_handle)
    def ask_raw(self, cmd):
        return f"{self.flaky(cmd)} on handle {self.handles.index(self.visa_handle)}"
    def write_raw(self, cmd):
        self.flaky(cmd)
    def ask(self, cmd):
        return self.ask_raw(cmd)


def test_a_visa_connection_is_reopened_before_each_new_attempt():
    NoSleep.total = 0.0
    ips = FakeVisaInstrument(failures=2)
    protect(ips, "mips")
    assert ips.ask("READ:DEV:GRPZ:PSU:SIG:FLD") == "answer to ('READ:DEV:GRPZ:PSU:SIG:FLD',) on handle 2"
    assert len(ips.handles) == 3 and ips.handles[0].closed and ips.handles[1].closed, "a fresh connection each time"
    assert ips.visa_handle.timeout == 30000 and ips.visa_handle.read_termination == "\n", \
        "the timeout and line endings are kept"


class _Channel(InstrumentChannel):
    def __init__(self, parent, name, node):
        super().__init__(parent, name)
        self.add_parameter("offset", get_cmd=node, set_cmd=node)


class FakeZI(Instrument):
    """A QCoDeS instrument with channels, like the MFLI's driver: every node goes through `node`."""
    def __init__(self, node):
        super().__init__("fake_zi")
        channels = ChannelList(self, "sigouts", _Channel)
        channels.append(_Channel(self, "sigout0", node))
        self.add_submodule("sigouts", channels)
        self.add_parameter("clockbase", get_cmd=node)


def test_every_parameter_of_an_instrument_is_covered():
    NoSleep.total = 0.0
    node = Flaky(2, error=zi_errors.TimeoutError)
    zi = FakeZI(node)
    try:
        protect(zi, "mfli")
        assert zi.sigouts[0].offset() == "answer to ()" and node.calls == 3, "a channel's node"
        node.calls, node.failures = 0, 1
        zi.sigouts[0].offset(0.5)
        assert node.calls == 2, "a set, too"
        node.calls = 0
        assert zi.clockbase() == "answer to ()" and node.calls == 2, "the instrument's own parameters"
    finally:
        zi.close()


# ---------------------------------------------------------------- between measurements

class _Station:
    def __init__(self, **instruments):
        self.components = {}
        for name, instrument in instruments.items():
            setattr(self, name, instrument)


def test_an_instrument_that_does_not_answer_is_connected_again():
    old = FakeMFLI(resolve_settings([None], lockin={**SETUP, **LOCKIN}, lockin_presets={})[0].config)
    old.lab_link = Link("mfli", lost=True)
    station, connected = _Station(mfli=old), []

    def connect(st, name):
        connected.append(name)
        st.mfli = FakeMFLI(old.cfg)
    Reconnector(station, connect=connect).check({"mfli"})
    assert connected == ["mfli"] and station.mfli is not old
    Reconnector(station, connect=connect).check({"mfli"})
    assert connected == ["mfli"], "answering: left alone"

    def cannot(st, name):
        raise TimeoutError("simulated: still unreachable")
    station.mfli.lab_link = Link("mfli", lost=True)
    refused(lambda: Reconnector(station, connect=cannot).check({"mfli"}), "Nothing has been moved", ConnectionError)


# ---------------------------------------------------------------- in a queue

class Network:
    """The simulated MFLI's connection: while down, every node raises a timeout (the MFLI keeps its outputs)."""
    def __init__(self):
        self.down_for = 0            # how many more calls fail (None: down until reconnected)
    def check(self):
        if self.down_for is None:
            raise zi_errors.TimeoutError("simulated: no reply from the MFLI")
        if self.down_for:
            self.down_for -= 1
            raise zi_errors.TimeoutError("simulated: no reply from the MFLI")


def connected_mfli(config, network, link=None, outputs_from=None):
    """A simulated MFLI whose sample, offsets and output switches go through `network`, protected as the real one
    is. outputs_from: an earlier connection to the same instrument (its outputs kept their values)."""
    mfli = FakeMFLI(config)
    if outputs_from is not None:
        for new, old in zip([*mfli.sigouts, *mfli.auxouts], [*outputs_from.sigouts, *outputs_from.auxouts]):
            new._offset, new._on = old._offset, old._on
        mfli.events = outputs_from.events
    link = link or Link("mfli")
    for node, method in [(mfli.demods[0], "sample"), *[(o, m) for o in [*mfli.sigouts, *mfli.auxouts] for m in ("offset", "on")]]:
        original = getattr(node, method)
        def through(*args, _original=original):
            network.check()
            return _original(*args)
        setattr(node, method, _keep_trying(link, through))
    mfli.lab_link = link
    return mfli


QUEUE = [Sweep(name=f"iv_{n}", axes=[Axis(control="V_sd", values=lin(-2e-3, 2e-3, 5))], hold={"V_g": 0.25},
               end={"V_g": 0.3}) for n in (1, 2, 3)]


def run(network, unattended=True, can_reconnect=True, prepare=None):
    settings = resolve_settings([s.lockin for s in QUEUE], lockin={**SETUP, **LOCKIN}, lockin_presets={})
    station = Station()
    station.mfli = connected_mfli(settings[0].config, network)
    if prepare:
        prepare(station.mfli)
    reconnections = []

    def connect(st, name):
        if not can_reconnect:
            raise TimeoutError("simulated: the MFLI can't be reached")
        reconnections.append(name)
        network.down_for = 0                          # the network is back
        st.mfli = connected_mfli(settings[0].config, network, outputs_from=st.mfli)
    NoSleep.total = 0.0
    with keyboard():
        try:
            results = run_queue(station, EXP, QUEUE, settings, wiring=STANDARD, magnet=MAGNET, voltage_steps=STEPS,
                                device_limits=LIMITS, extra_metadata={}, unattended=unattended,
                                apply_settings=lambda *args: None, reconnector=Reconnector(station, connect=connect))
            return "completed", results, station.mfli, reconnections
        except BaseException as e:
            return type(e).__name__, None, station.mfli, reconnections


def drop_at_sample(network, at, calls):
    """The network goes down at the `at`-th demodulator sample, for `calls` calls (None: until reconnected)."""
    def prepare(mfli):
        original, count = mfli.demods[0].sample, [0]
        def sample():
            count[0] += 1
            if count[0] == at:
                network.down_for = calls
            return original()
        mfli.demods[0].sample = sample
    return prepare


def test_a_short_drop_is_ridden_out():
    network = Network()
    outcome, results, mfli, reconnections = run(network, prepare=drop_at_sample(network, 3, 2))
    assert outcome == "completed" and [r.status for r in results] == ["completed"] * 3 and not reconnections, \
        (outcome, results)
    current = saved_data(load_by_id(results[0].run_id))["I"]["I"]
    assert len(current) == 5, f"every point measured, none lost: {len(current)}"
    dropouts = load_by_id(results[0].run_id).metadata.get("instrument_dropouts", "")
    assert dropouts.startswith("mfli back after 3.0 s"), dropouts
    assert "instrument_dropouts" not in load_by_id(results[1].run_id).metadata


def test_a_lost_mfli_is_connected_again_and_made_safe_then_the_queue_goes_on():
    network = Network()
    outcome, results, mfli, reconnections = run(network, prepare=drop_at_sample(network, 3, None))
    statuses = [r.status for r in results]
    assert outcome == "completed" and statuses[0].startswith("stopped (TimeoutError") and statuses[1:] == ["completed"] * 2, \
        (outcome, statuses)
    assert reconnections == ["mfli"], "connected again once, to make everything safe; then it answers"
    assert mfli.sigouts[0]._offset == 0.0 and not mfli.sigouts[0]._on and mfli.auxouts[0]._offset == 0.3


def test_attended_a_lost_mfli_is_still_made_safe_and_the_queue_stops():
    network = Network()
    outcome, _, mfli, reconnections = run(network, unattended=False, prepare=drop_at_sample(network, 3, None))
    assert outcome == "TimeoutError" and reconnections == ["mfli"], (outcome, reconnections)
    assert mfli.sigouts[0]._offset == 0.0 and not mfli.sigouts[0]._on, "made safe on the new connection"


def test_an_mfli_that_cannot_be_reached_stops_the_queue():
    network = Network()
    outcome, _, mfli, reconnections = run(network, can_reconnect=False, prepare=drop_at_sample(network, 3, None))
    assert outcome == "TimeoutError" and not reconnections, (outcome, reconnections)
    assert mfli.sigouts[0]._on, "nothing could reach it: it was left as it was (the log says to check by hand)"


if __name__ == "__main__":
    run_tests(globals())
