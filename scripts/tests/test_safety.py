"""
Ctrl+C, errors and cleanup (core/safety.py), with REAL Ctrl+C signals (signal.raise_signal), on a
simulated lock-in through the sweep engine. No instruments needed.

Run from the scripts folder:      python tests/test_safety.py

The rules checked:
  - the cleanup always runs, whatever stops the measurement, and leaves the bias at 0 V and off, and the
    gate at its end value;
  - the first Ctrl+C stops the measurement; further presses are ignored until the cleanup is done, so a
    panicked double press can't leave the device half-ramped (or lose the data being saved);
  - a step that fails is reported, and the remaining steps still run; the gate is NOT moved if the bias
    could not be brought to 0;
  - afterwards, Ctrl+C works normally again.
"""

import signal

import numpy as np

import helpers  # noqa: F401  (sets up the import path)
from helpers import STEPS, LIMITS, fixed_config, no_waiting, run_tests, temporary_experiment

import qcodes as qc  # noqa: E402
import qcodes.dataset.measurements as qc_measurements  # noqa: E402
from qcodes.dataset import load_by_id  # noqa: E402

from config.wiring import resolve_wiring  # noqa: E402
from core.safety import run_cleanup  # noqa: E402
from core.utils import lin  # noqa: E402
import engine.sweep as eng  # noqa: E402
from engine.sweep import Axis, Sweep, run_sweep  # noqa: E402
import measurements.instrument_helpers.mfli as mfli_mod  # noqa: E402
from fake_mfli import FakeMFLI  # noqa: E402

no_waiting(eng, mfli_mod)
EXP = temporary_experiment("safety")
WIRING = resolve_wiring("standard", {"sigout": 1000}, 1e-7)
END_GATE = 0.1


def ctrl_c():
    """Imitate pressing Ctrl+C in the console."""
    signal.raise_signal(signal.SIGINT)


def iv_sweep(prepare=None):
    """An IV sweep through the engine. Returns (outcome, simulated MFLI, the dataset or None)."""
    cfg = fixed_config()
    station = qc.Station()
    station.mfli = FakeMFLI(cfg.mfli)
    if prepare:
        prepare(station.mfli)
    sweep = Sweep(name="IV_sweep", axes=[Axis(control="V_sd", values=lin(-3e-3, 3e-3, 7))],
                  hold={"V_g": 0.2}, end={"V_g": END_GATE})
    n_before = len(EXP.data_sets())
    try:
        run_sweep(station, EXP, sweep, voltage_steps=STEPS, extra_metadata={}, config=cfg,
                  device_limits=LIMITS, wiring=WIRING)
        outcome = "completed"
    except BaseException as e:
        outcome = type(e).__name__
    dataset = load_by_id(EXP.last_data_set().run_id) if len(EXP.data_sets()) > n_before else None
    return outcome, station.mfli, dataset


def assert_safe(mfli, label):
    sigout = mfli.sigouts[0]
    assert sigout._offset == 0.0 and not sigout._on, f"{label}: bias left at {sigout._offset} V, output on={sigout._on}"
    assert not sigout.enables[0]._v, f"{label}: AC excitation left enabled"
    assert mfli.auxouts[0]._offset == END_GATE, f"{label}: gate at {mfli.auxouts[0]._offset} V, not its end value"


def on_sample(n, action):
    def prepare(mfli):
        original, count = mfli.demods[0].sample, [0]
        def sample():
            count[0] += 1
            if count[0] == n:
                action()
            return original()
        mfli.demods[0].sample = sample
    return prepare


# ---------------------------------------------------------------- run_cleanup on its own

def test_cleanup_steps_all_run_even_when_one_fails():
    ran = []
    def boom():
        raise ConnectionError("simulated VISA timeout")
    not_done = run_cleanup([("step A", lambda: ran.append("A")), ("step B", boom), ("step C", lambda: ran.append("C"))])
    assert ran == ["A", "C"] and len(not_done) == 1 and "step B" in not_done[0], (ran, not_done)
    assert run_cleanup([("step A", lambda: None)]) == []


def test_ctrl_c_during_a_cleanup_step_is_ignored():
    ran = []
    def step_a():
        ctrl_c()
        ran.append("A finished")
    not_done = run_cleanup([("step A", step_a), ("step B", lambda: ran.append("B"))])
    assert ran == ["A finished", "B"] and not_done == [], (ran, not_done)


def test_ctrl_c_during_an_interruptible_step_runs_its_stop_action():
    """E.g. the final magnet ramp: Ctrl+C stops that step (the magnet is held), later steps still run."""
    ran = []
    def long_ramp():
        ctrl_c()
        ran.append("ramp finished (should have been stopped)")
    not_done = run_cleanup([("long ramp", long_ramp, lambda: ran.append("HOLD")), ("step B", lambda: ran.append("B"))])
    assert ran == ["HOLD", "B"] and len(not_done) == 1 and "stopped with Ctrl+C" in not_done[0], (ran, not_done)


def test_ctrl_c_is_normal_after_a_cleanup():
    run_cleanup([("step A", lambda: None)])
    try:
        ctrl_c()
    except KeyboardInterrupt:
        return
    raise AssertionError("Ctrl+C was swallowed after the cleanup")


# ---------------------------------------------------------------- whole measurements through the engine

def test_normal_run_ends_safe():
    outcome, mfli, dataset = iv_sweep()
    assert outcome == "completed" and dataset.completed and dataset.number_of_results == 7 * 5
    assert_safe(mfli, "normal run")


def test_ctrl_c_mid_sweep():
    outcome, mfli, dataset = iv_sweep(on_sample(3, ctrl_c))
    assert outcome == "KeyboardInterrupt", outcome
    assert dataset is not None and dataset.completed and dataset.number_of_results == 2 * 5, \
        "the points measured before Ctrl+C must be saved"
    assert_safe(mfli, "Ctrl+C mid-sweep")


def test_ctrl_c_during_the_first_gate_ramp():
    def prepare(mfli):
        gate, original, fired = mfli.auxouts[0], mfli.auxouts[0].offset, {"done": False}
        def offset(v=None):
            if v is not None and not fired["done"]:
                fired["done"] = True
                ctrl_c()
            return original(v)
        gate.offset = offset
    outcome, mfli, dataset = iv_sweep(prepare)
    assert outcome == "KeyboardInterrupt" and dataset is None, (outcome, dataset)
    assert_safe(mfli, "Ctrl+C during the first gate ramp")


def test_double_ctrl_c_second_during_the_cleanup_ramp():
    def prepare(mfli):
        state = {"first": False, "second": False}
        def first():
            state["first"] = True
            ctrl_c()
        on_sample(5, first)(mfli)
        sigout, original = mfli.sigouts[0], mfli.sigouts[0].offset
        def offset(v=None):
            if v is not None and state["first"] and not state["second"]:
                state["second"] = True
                ctrl_c()
            return original(v)
        sigout.offset = offset
    outcome, mfli, _ = iv_sweep(prepare)
    assert outcome == "KeyboardInterrupt", outcome
    assert_safe(mfli, "second Ctrl+C during the cleanup")


def test_second_ctrl_c_while_the_dataset_is_being_closed():
    """The gap between the first Ctrl+C and the cleanup starting: the data must still be saved."""
    armed = {"now": False}
    original_exit = qc_measurements.Runner.__exit__
    def runner_exit(self, *args):
        if armed["now"]:
            armed["now"] = False
            ctrl_c()
        return original_exit(self, *args)
    def first():
        armed["now"] = True
        ctrl_c()
    qc_measurements.Runner.__exit__ = runner_exit
    try:
        outcome, mfli, dataset = iv_sweep(on_sample(3, first))
    finally:
        qc_measurements.Runner.__exit__ = original_exit
    assert outcome == "KeyboardInterrupt", outcome
    assert dataset is not None and dataset.completed and dataset.number_of_results == 2 * 5, "data lost"
    assert_safe(mfli, "second Ctrl+C while closing the dataset")


def test_error_mid_sweep():
    def comms_error():
        raise ConnectionError("simulated: MFLI connection lost")
    outcome, mfli, dataset = iv_sweep(on_sample(4, comms_error))
    assert outcome == "ConnectionError", outcome
    assert dataset is not None and dataset.number_of_results == 3 * 5
    assert_safe(mfli, "error mid-sweep")


def test_failed_bias_ramp_leaves_the_gate_where_it_is():
    """If the bias can't be brought to 0, the gate must NOT move, and the run must stop with an error."""
    def prepare(mfli):
        failing = {"now": False}
        on_sample(7, lambda: failing.update(now=True))(mfli)     # from the last point on: only the cleanup is hit
        mfli.sigouts[0].fail_offset_when = lambda v: failing["now"]
    outcome, mfli, _ = iv_sweep(prepare)
    assert outcome == "RuntimeError", outcome                    # "Cleanup did not complete": the run stops
    assert mfli.auxouts[0]._offset == 0.2, f"the gate moved to {mfli.auxouts[0]._offset} V with the bias not at 0"
    assert mfli.sigouts[0]._on, "the output must stay ON when its DC could not be brought to 0 (switching off is a step)"


def test_ctrl_c_is_normal_after_a_measurement():
    iv_sweep()
    try:
        ctrl_c()
    except KeyboardInterrupt:
        return
    raise AssertionError("Ctrl+C was swallowed after the measurement")


if __name__ == "__main__":
    run_tests(globals())
