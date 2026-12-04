"""
The order the instruments are moved in at the start and the end of a measurement, compared with a recording, so
that a change to how that order is written (docs/design_controls.md, stage 2) can be shown to change nothing.
No instruments needed.

Run from the scripts folder:      python tests/test_safe_order.py
Record again (ONLY when a change of order is intended, and checked):      python tests/test_safe_order.py --record

Each scenario runs on simulated instruments that write into one timeline: every command to the MFLI (with its
outputs' state after it), the AWG, the magnet and the fridge; the engine's waits; and the engine's own log
messages (the cleanup's steps included). It must match tests/recordings/safe_order.json, recorded on 2026-12-04
from the engine as it was before stage 2 (recorded twice: identical; recorded again during stage 2 for one
deliberate change, "keeps the 1 point measured", was "1 points"). The scenarios combine what the other tests
check one instrument at a time:
  - the field and T_mc held, a bias sweep, a pulse that shifts the gate (DC shift): completed; stopped with Ctrl+C
    mid-line; stopped by an error (the lock-in stops answering);
  - the field as the outer axis (first_wait, pause), T_mc held, a gate sweep with a pulse: completed; Ctrl+C in
    the pause after the second field step;
  - the fridge alone (a heater power, a one-off reading of the temperature): the MFLI isn't touched;
  - the queue making everything safe again after a lost connection (engine/queue.py), for the first scenario.
"""

import json
import logging
import os
import sys
from contextlib import contextmanager

import helpers  # noqa: F401  (sets up the import path)
from helpers import HERE, LIMITS, SCRIPTS, NoSleep, fixed_config, no_waiting, run_tests, temporary_experiment

from qcodes.station import Station  # noqa: E402

from config.wiring import resolve_wiring  # noqa: E402
from core.utils import lin  # noqa: E402
from engine.acquire import Temperature  # noqa: E402
import engine.queue as queue_mod  # noqa: E402
import engine.safe_order as safe_order  # noqa: E402
import engine.sweep as eng  # noqa: E402
from engine.sweep import Axis, Sweep, run_sweep  # noqa: E402
import measurements.instrument_helpers.mfli as mfli_mod  # noqa: E402
import measurements.instrument_helpers.mips as mips_mod  # noqa: E402
import measurements.instrument_helpers.temperature as temp_mod  # noqa: E402
from pulses.shapes import TwoLevel  # noqa: E402
from simulated.awg import FakeAWG  # noqa: E402
from simulated.mfli import FakeMFLI  # noqa: E402
from simulated.mips import FakeGRPZ, FakeMiPS, clock  # noqa: E402

no_waiting(mfli_mod, temp_mod)
eng.tqdm = lambda iterable, **kwargs: iterable      # (no progress bars; the engine's waits: Clock below)
mips_mod.time = clock                               # the magnet's ramps on a clock of their own
RECORDING = os.path.join(HERE, "recordings", "safe_order.json")
STEPS = {"gate_increment": 0.05, "gate_pause": 0.05, "bias_increment": 1e-3, "bias_pause": 0.02}
WIRING = resolve_wiring("standard", {"sigout": 1000}, 1e-7)
DEVICE_LIMITS = {**LIMITS, "T_mc": (0.0, 1.5), "P_mc": (0.0, 1e-4)}
SETTLE = {"stable_for": 10, "timeout": 100, "power_wait": 20}
LINES = {1: {"gate": "V_g", "tee_tau": 1.1e-3, "cable": {"attenuation_dB": 13}}}
PULSES = {"square": TwoLevel(low=0.0, high=5e-3, t_low=50e-6, t_high=50e-6),
          "shifted": TwoLevel(low=0.0, high=5e-3, t_low=50e-6, t_high=50e-6, dc_shift=True)}

EVERYTHING_HELD = Sweep(name="iv_held", axes=[Axis(control="V_sd", values=lin(-1e-3, 1e-3, 3))],
                        hold={"V_g": 0.3, "field_z": 2e-3, "T_mc": 0.1},
                        end={"V_g": 0.4, "field_z": 0.0, "T_mc": "off"}, pulse="shifted")
FIELD_AXIS = Sweep(name="gt_vs_B", axes=[Axis(control="field_z", values=[1e-3, 2e-3], first_wait=2, pause=4),
                                         Axis(control="V_g", values=[0.2, 0.3])],
                   hold={"V_sd": 1e-3, "T_mc": 0.05}, end={"V_g": 0.2, "field_z": 0.0, "T_mc": 0.02}, pulse="square")
FRIDGE_ONLY = Sweep(name="power", axes=[], hold={"P_mc": 1e-6}, end={"P_mc": "off"}, acquire=[Temperature()])


class Clock:
    """The engine's `time`: each wait goes in the timeline (and moves NoSleep's clock); Ctrl+C at the n-th."""
    def __init__(self, timeline, interrupt_at=None):
        self.timeline, self.count, self.interrupt_at = timeline, 0, interrupt_at

    def sleep(self, seconds):
        self.count += 1
        self.timeline.append(("wait", seconds))
        NoSleep.sleep(seconds)
        if self.count == self.interrupt_at:
            raise KeyboardInterrupt

    perf_counter, monotonic, time = NoSleep.perf_counter, NoSleep.monotonic, NoSleep.time


class Into(list):
    """A simulated instrument's own log that also writes into the timeline."""
    def __init__(self, timeline, source):
        super().__init__()
        self.timeline, self.source = timeline, source

    def append(self, item):
        super().append(item)
        self.timeline.append((self.source, item))


class Fridge:
    """Stands in for core/fridge.py's Fridge: settable, and at its setpoint at once (each reading 0.4 s old)."""
    def __init__(self, timeline):
        self.timeline, self.target = timeline, 0.012

    def set_problem(self):
        return None

    def set(self, name, value):
        self.timeline.append(("fridge", f"set {name}", value))
        if name == "T_mc":
            self.target = value
        return value

    def heater_off(self):
        self.timeline.append(("fridge", "heater off"))

    def fresh(self, name):
        return self.target, NoSleep.time() - 0.4

    def metadata(self):
        return {"fridge_T_mc_start": 0.012}


class EngineLog(logging.Handler):
    """The log messages from this project's own code (not QCoDeS's), into the timeline."""
    def __init__(self, timeline):
        super().__init__(logging.DEBUG)
        self.timeline = timeline

    def emit(self, record):
        path = os.path.abspath(record.pathname)
        if not path.startswith(SCRIPTS) or path.startswith(HERE):
            return
        message = record.getMessage()
        if not message.startswith("Metadata of this run"):          # (its own test: the metadata)
            self.timeline.append(("log", record.levelname, message))


@contextmanager
def logged_into(timeline):
    """Every log message (DEBUG and up) of this project's code into `timeline`; nothing on the screen."""
    root, handler = logging.getLogger(), EngineLog(timeline)
    level, quiet = root.level, [(h, h.level) for h in root.handlers]
    for other, _ in quiet:
        other.setLevel(logging.CRITICAL)
    root.addHandler(handler)
    root.setLevel(logging.DEBUG)
    try:
        yield
    finally:
        root.removeHandler(handler)
        root.setLevel(level)
        for other, other_level in quiet:
            other.setLevel(other_level)


def instruments(timeline):
    """A station with a fresh simulated MFLI, AWG and magnet, all writing into `timeline`."""
    cfg = fixed_config()
    station = Station()
    station.mfli = FakeMFLI(cfg.mfli)
    station.mfli.events = timeline
    station.awg = FakeAWG(events=timeline)
    clock.t = 0.0
    grpz = FakeGRPZ()
    grpz.log = Into(timeline, "magnet")
    station.mips = FakeMiPS(grpz)
    return station, cfg


def recorded(timeline) -> list:
    """The timeline as JSON-able lists, the numbers rounded (to 1e-12)."""
    def plain(item):
        if isinstance(item, float):
            return round(item, 12)
        if isinstance(item, (list, tuple)):
            return [plain(i) for i in item]
        return item
    return [plain(event) for event in timeline]


def scenario(sweep, interrupt_at=None, fail_at_sample=None) -> dict:
    """Run `sweep` on the simulated instruments; its timeline and how it ended."""
    timeline = []
    station, cfg = instruments(timeline)
    if fail_at_sample is not None:
        demod, count = station.mfli.demods[0], [0]
        original = demod.sample

        def sample():
            count[0] += 1
            if count[0] >= fail_at_sample:
                raise TimeoutError("the MFLI stopped answering")
            return original()
        demod.sample = sample
    eng.time = Clock(timeline, interrupt_at)
    exp = temporary_experiment("safe_order")          # (a new database each time: the run id is always 1)
    with logged_into(timeline):
        try:
            run_sweep(station, exp, sweep, voltage_steps=STEPS, extra_metadata={}, config=cfg,
                      device_limits=DEVICE_LIMITS, wiring=WIRING, pulses=PULSES, awg_lines=LINES,
                      fridge=Fridge(timeline), temperature_settle=SETTLE)
            outcome = "completed"
        except BaseException as e:      # (KeyboardInterrupt too)
            outcome = f"{type(e).__name__}: {e}"
    return {"outcome": outcome, "timeline": recorded(timeline)}


def made_safe_again(sweep) -> dict:
    """engine/queue.py's _make_safe_again for `sweep`, as after its cleanup failed with the MFLI lost: the bias on
    at 1 mV, the gate at 0.3 V, the AWG playing."""
    timeline = []
    station, cfg = instruments(timeline)
    station.mfli.sigouts[0]._on, station.mfli.sigouts[0]._offset = True, 1.0
    station.mfli.auxouts[station.mfli.gate_aux]._offset = 0.3

    class Reconnector:
        def lost(self):
            return ["mfli"]

        def reconnect(self, name):
            timeline.append(("connected again", name))

    with logged_into(timeline):
        safe = queue_mod._make_safe_again(station, sweep, cfg, WIRING, STEPS, DEVICE_LIMITS, LINES, Reconnector(), 1)
    return {"outcome": f"safe: {safe}", "timeline": recorded(timeline)}


SCENARIOS = {
    "everything held, completed": lambda: scenario(EVERYTHING_HELD),
    "everything held, Ctrl+C mid-line": lambda: scenario(EVERYTHING_HELD, interrupt_at=3),
    "everything held, the lock-in stops answering": lambda: scenario(EVERYTHING_HELD, fail_at_sample=2),
    "field axis, completed": lambda: scenario(FIELD_AXIS),
    "field axis, Ctrl+C after the second field step": lambda: scenario(FIELD_AXIS, interrupt_at=5),
    "the fridge alone, completed": lambda: scenario(FRIDGE_ONLY),
    "made safe again after a lost connection": lambda: made_safe_again(EVERYTHING_HELD),
}


def compare(name: str) -> None:
    with open(RECORDING, encoding="utf-8") as f:
        expected = json.load(f)[name]
    got = json.loads(json.dumps(SCENARIOS[name]()))
    assert got["outcome"] == expected["outcome"], f"{name}: ended '{got['outcome']}', recorded '{expected['outcome']}'"
    for i, (now, then) in enumerate(zip(got["timeline"], expected["timeline"])):
        assert now == then, f"{name}, event {i}: now {now}, recorded {then}"
    assert len(got["timeline"]) == len(expected["timeline"]), \
        f"{name}: {len(got['timeline'])} events, recorded {len(expected['timeline'])}"


def test_everything_held():
    for name in ("everything held, completed", "everything held, Ctrl+C mid-line",
                 "everything held, the lock-in stops answering"):
        compare(name)


def test_a_field_axis():
    compare("field axis, completed")
    compare("field axis, Ctrl+C after the second field step")


def test_the_fridge_alone():
    compare("the fridge alone, completed")


def test_made_safe_again_after_a_lost_connection():
    compare("made safe again after a lost connection")


def test_a_control_of_unknown_kind_is_refused():
    """A kind with no place in the order (a typo, or the pulse's settings) is refused when it is declared: it would
    otherwise never be set at the start, or never be made safe at the end."""
    for make in (lambda: safe_order.Starting("gates", lambda: None), lambda: safe_order.Leaving("bais", steps=[]),
                 lambda: safe_order.Leaving("pulse", steps=[])):
        try:
            make()
        except ValueError as e:
            assert "no place in the safe order" in str(e), e
        else:
            raise AssertionError("a control of unknown kind was accepted")


def test_the_comparison_notices_a_changed_order():
    """The cleanup's steps run in reverse (the field and the gate before the bias), or the start in reverse (the
    bias on before the gate moves): the comparison must fail."""
    def noticed(what):
        try:
            compare("everything held, Ctrl+C mid-line")
        except AssertionError as e:
            assert "event" in str(e), e
        else:
            raise AssertionError(f"the comparison didn't notice {what}")

    original = eng.run_cleanup
    eng.run_cleanup = lambda steps: original(list(reversed(steps)))
    try:
        noticed("the cleanup running in reverse")
    finally:
        eng.run_cleanup = original
    original_order = safe_order.START
    safe_order.START = tuple(reversed(original_order))
    try:
        noticed("the start running in reverse")
    finally:
        safe_order.START = original_order


def record() -> None:
    """Record every scenario twice; save only if both are identical."""
    first = {name: json.loads(json.dumps(run())) for name, run in SCENARIOS.items()}
    second = {name: json.loads(json.dumps(run())) for name, run in SCENARIOS.items()}
    different = [name for name in SCENARIOS if first[name] != second[name]]
    if different:
        sys.exit(f"Not saved: two recordings differ ({', '.join(different)})")
    with open(RECORDING, "w", encoding="utf-8", newline="\n") as f:
        json.dump(first, f, indent=1)
        f.write("\n")
    for name, result in first.items():
        print(f"{name}: {result['outcome']} ({len(result['timeline'])} events)")
    print(f"Saved: {RECORDING}")


if __name__ == "__main__":
    if "--record" in sys.argv[1:]:
        record()
    else:
        run_tests(globals())
