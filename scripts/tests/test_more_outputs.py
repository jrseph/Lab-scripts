"""
The outputs in more_outputs (my_setup/device.py), moved by a run (docs/design_controls.md, stage 4, step 3): a
heater's bias V_h (aux2) and its gate V_hg (aux3), next to V_sd (the Signal Output) and V_g (aux0). Checked on the
simulated MFLI, from every command it was sent:
  - the safe order: every gate at its first value before any bias leaves 0 V; every gate moves only with every
    bias at 0 V; at the end, every bias to 0 V and every gate to its end value;
  - each in its own steps; events change them; the values saved; the metadata;
  - a stop: the same end; a bias that can't be brought to 0: no gate moves;
  - at the start: a bias it uses, found on, is brought to 0 V before any gate moves; a gate found outside its
    limits is moved back only with every bias at 0 V;
  - the pre-flight's estimate equals the run's own waits;
  - a name that isn't in the wiring, or a gate without its end value, is refused before anything moves;
  - after a lost connection, the queue makes them safe the same way;
  - the run reads where every gate is, for the confirmation's estimate.
No instruments needed.

Run from the scripts folder:      python tests/test_more_outputs.py
"""

import signal

import numpy as np

import helpers  # noqa: F401  (sets up the import path)
from helpers import NoSleep, fixed_config, keyboard, no_waiting, run_tests, saved_data, temporary_experiment

from qcodes.dataset import load_by_id  # noqa: E402
from qcodes.station import Station  # noqa: E402

from config.user_config import UserConfig  # noqa: E402
from config.wiring import resolve_wiring  # noqa: E402
import engine.queue as queue_mod  # noqa: E402
import engine.sweep as eng  # noqa: E402
from engine.preflight import preflight  # noqa: E402
from engine.run import gates_now  # noqa: E402
from engine.sweep import At, Axis, Sweep, run_sweep  # noqa: E402
import measurements.instrument_helpers.mfli as mfli_mod  # noqa: E402
from simulated.mfli import FakeMFLI, check_rules  # noqa: E402

no_waiting(eng, mfli_mod)
EXP = temporary_experiment("more_outputs")
HEATER = resolve_wiring("standard", {"sigout": 1000, "aux2": 1}, 1e-7,
                        more_outputs={"V_h": {"kind": "bias", "output": "aux2"}, "V_hg": {"kind": "gate", "output": "aux3"}})
# V_h in its own steps (10 mV at the device, 0.1 s); V_hg in the gates' (50 mV, 0.05 s). Pauses NOT 0.
STEPS = {"gate_increment": 0.05, "gate_pause": 0.05, "bias_increment": 1e-3, "bias_pause": 0.02,
         "V_h_increment": 0.01, "V_h_pause": 0.1}
LIMITS = {"V_g": (-6.0, 6.0), "V_hg": (-2.0, 2.0)}
V_G, V_HG, V_H = "auxout0.offset", "auxout3.offset", "auxout2.offset"     # (the commands, as the MFLI logs them)


def heating(**changes) -> Sweep:
    """10 s along a time axis: V_h from 20.5 mV up to 95.5 mV at 2 s and to 0 at 6 s; V_hg held at 0.98 V."""
    written = dict(name="heater", axes=[Axis(control="time", every=1.0, duration=10.0)],
                   hold={"V_sd": 1e-3, "V_g": 0.3, "V_h": 0.0205, "V_hg": 0.98}, end={"V_g": 0.2, "V_hg": 0.1},
                   events=[At(2.0, set={"V_h": 0.0955}), At(6.0, set={"V_h": 0.0})])
    return Sweep(**{**written, **changes})


def run(sweep, prepare=None, answers=()):
    """Run `sweep` on the simulated MFLI with the heater's wiring. Returns (outcome, the engine's waits in s, the
    dataset or None, the MFLI, every line shown)."""
    cfg = fixed_config()
    station = Station()
    mfli = FakeMFLI(cfg.mfli)
    station.mfli = mfli
    if prepare:
        prepare(mfli)
    NoSleep.total = 0.0
    before = len(EXP.data_sets())
    with keyboard(*answers) as (_, shown):
        try:
            run_sweep(station, EXP, sweep, voltage_steps=STEPS, extra_metadata={}, config=cfg, device_limits=LIMITS,
                      wiring=HEATER)
            outcome = "completed"
        except BaseException as e:      # (KeyboardInterrupt too)
            outcome = f"{type(e).__name__}: {e}"
    dataset = load_by_id(EXP.last_data_set().run_id) if len(EXP.data_sets()) > before else None
    return outcome, NoSleep.total, dataset, mfli, shown


def order_problems(mfli) -> list[str]:
    """Every gate command (V_g's, V_hg's) made with every bias at 0 V: the Signal Output's DC at the device, and
    V_h. (In these measurements no gate is swept, so a gate moves only at the start and the end.)"""
    problems, v_h = [], 0.0
    for command, value, _, device_dc, *_ in mfli.events:
        if command == V_H:
            v_h = value
        elif command in (V_G, V_HG) and (abs(device_dc) > 1e-15 or abs(v_h) > 1e-15):
            problems.append(f"{command} = {value:g} V with V_sd at {device_dc:g} V and V_h at {v_h:g} V")
    return problems


def steps_of(mfli, index):
    """The largest step an auxout made."""
    history = [0.0] + mfli.auxouts[index].history
    return max(abs(b - a) for a, b in zip(history, history[1:]))


def interrupt_at_sample(n):
    """Ctrl+C at the n-th demodulator sample."""
    def prepare(mfli):
        original, count = mfli.demods[0].sample, [0]

        def sample():
            count[0] += 1
            if count[0] == n:
                signal.raise_signal(signal.SIGINT)
            return original()
        mfli.demods[0].sample = sample
    return prepare


def test_a_heater_run_keeps_every_gate_outside_every_bias():
    outcome, _, dataset, mfli, _ = run(heating())
    assert outcome == "completed", outcome
    assert not order_problems(mfli), order_problems(mfli)
    assert check_rules(mfli, 0.3, 0.2, STEPS["bias_increment"]) == [], check_rules(mfli, 0.3, 0.2, STEPS["bias_increment"])
    events = [command for command, *_ in mfli.events]
    first_on = events.index("sigout0.on")
    v_h_up = next(i for i, e in enumerate(mfli.events) if e[0] == V_H and e[1] > 0)
    assert max(i for i, c in enumerate(events) if c == V_HG and i < v_h_up) < first_on < v_h_up, \
        "V_hg at its first value, then V_sd on, then V_h up: every gate before every bias, V_sd's before V_h"
    # Left: every bias at 0 V, every gate at its end value
    assert (mfli.auxouts[2].offset(), mfli.auxouts[3].offset(), mfli.auxouts[0].offset()) == (0.0, 0.1, 0.2)
    assert not mfli.sigouts[0].on() and mfli.sigouts[0].offset() == 0.0
    # Each in its own steps: V_h 10 mV at the device (divider 1), V_hg 50 mV
    assert steps_of(mfli, 2) <= 0.01 + 1e-12 and steps_of(mfli, 3) <= 0.05 + 1e-12, (steps_of(mfli, 2), steps_of(mfli, 3))
    # V_h as set, at every point (an event column), and the metadata
    v_h = np.round(saved_data(dataset)["V_h"]["V_h"], 9)
    assert list(v_h) == [0.0205] * 2 + [0.0955] * 4 + [0.0] * 5, list(v_h)
    meta = dataset.metadata
    assert (float(meta["V_h"]), float(meta["V_hg"]), float(meta["V_hg_end"])) == (0.0205, 0.98, 0.1), meta
    assert "V_h_at_start" not in meta and "V_hg_at_start" not in meta, "both are used: not read as left alone"


def test_the_estimate_equals_the_runs_own_waits():
    """Including events that go on past the last point: 0.0205 -> 0.0955 V from 9.5 s (8 steps of 0.1 s, to 10.3 s),
    then the one due at 10 s from 10.3 s (10 steps, to 11.3 s), before the last point is read."""
    for name, sweep in (("events within the axis", heating()),
                        ("events past the last point", heating(events=[At(9.5, set={"V_h": 0.0955}),
                                                                       At(10.0, set={"V_h": 0.0})])),
                        ("V_h left on by its last event", heating(events=[At(2.0, set={"V_h": 0.0955})]))):
        report = preflight(sweep, wiring=HEATER, config=fixed_config(), voltage_steps=STEPS, device_limits=LIMITS)
        outcome, waited, _, _, _ = run(sweep)
        assert outcome == "completed" and report.ok, (name, outcome, report.problems)
        assert abs(report.total_seconds - waited) < 1e-9, (name, report.seconds, waited)


def test_a_stop_takes_every_bias_to_0_then_every_gate_to_its_end():
    outcome, _, _, mfli, _ = run(heating(), prepare=interrupt_at_sample(4))     # (3 s in: V_h at 95.5 mV)
    assert outcome.startswith("KeyboardInterrupt"), outcome
    assert not order_problems(mfli), order_problems(mfli)
    assert (mfli.auxouts[2].offset(), mfli.auxouts[3].offset(), mfli.auxouts[0].offset()) == (0.0, 0.1, 0.2)
    assert not mfli.sigouts[0].on()


def test_a_bias_that_cannot_be_brought_to_0_keeps_every_gate_where_it_is():
    def fails_in_the_cleanup(mfli):
        original, count, failing = mfli.demods[0].sample, [0], {"now": False}

        def sample():
            count[0] += 1
            failing["now"] = count[0] >= 11             # after the last point: the cleanup's ramp of V_h fails
            return original()
        mfli.demods[0].sample = sample
        mfli.auxouts[2].fail_offset_when = lambda v: failing["now"] and abs(v) < 0.05
    outcome, _, _, mfli, shown = run(heating(events=[At(2.0, set={"V_h": 0.0955})]), prepare=fails_in_the_cleanup)
    assert outcome.startswith("RuntimeError"), outcome
    assert mfli.auxouts[2].offset() > 0.05, "V_h stopped where its ramp failed"
    assert (mfli.auxouts[3].offset(), mfli.auxouts[0].offset()) == (0.98, 0.3), "neither gate moved"
    assert not mfli.sigouts[0].on() and mfli.sigouts[0].offset() == 0.0, "V_sd still made safe"
    assert any("Ramp V_hg to its end value" in line and "FAILED" in line for line in shown), shown[-12:]


def test_a_bias_found_on_is_brought_to_0_before_any_gate_moves():
    def left_on(mfli):
        mfli.auxouts[2]._offset = 0.05            # V_h left at 50 mV
    outcome, _, _, mfli, shown = run(heating(), prepare=left_on)
    assert outcome == "completed", outcome
    first_gate = next(i for i, e in enumerate(mfli.events) if e[0] in (V_G, V_HG))
    v_h_before = [e[1] for e in mfli.events[:first_gate] if e[0] == V_H]
    assert v_h_before and v_h_before[-1] == 0.0, f"V_h at 0 before any gate moved: {v_h_before}"
    assert not order_problems(mfli), order_problems(mfli)
    assert any("V_h (Aux Out 3 (aux2)) is at 0.05 V at the device, not 0. Ramping it to 0 V before any gate "
               "moves." in line for line in shown), shown[:12]


def test_a_gate_found_outside_its_limits_is_moved_back_only_with_every_bias_at_0():
    def outside(mfli, v_h=0.0):
        mfli.auxouts[3]._offset = 3.0              # V_hg beyond its limits, (-2, 2) V
        mfli.auxouts[2]._offset = v_h
    # V_h on: "r" is refused, then "a" (the default answer) stops the run before anything moves
    outcome, _, dataset, mfli, shown = run(heating(), prepare=lambda m: outside(m, 0.05), answers=("r",))
    assert outcome.startswith("UserAbort: V_hg at 3 V is outside its limits (-2, 2) V"), outcome
    assert any("V_hg (auxout 3) is currently at 3 V, OUTSIDE its limits (-2, 2) V" in line for line in shown), shown
    assert any("Can't ramp V_hg now: V_h (Aux Out 3 (aux2)) is at 0.05 V at the device, not 0. V_hg is only "
               "moved with every bias at 0." in line for line in shown), shown
    assert dataset is None and not mfli.events, "nothing moved"
    # Every bias at 0: "r" ramps V_hg to its nearest limit, and the run goes on from there
    outcome, _, _, mfli, _ = run(heating(), prepare=outside, answers=("r",))
    assert outcome == "completed" and mfli.events[0][:2] == (V_HG, 2.95), (outcome, mfli.events[:2])
    assert not order_problems(mfli), order_problems(mfli)


def test_a_name_not_in_the_wiring_and_a_gate_without_its_end_are_refused():
    for sweep, expected in (
            (heating(hold={"V_sd": 0.0, "V_g": 0.3, "V_hh": 0.1}, end={"V_g": 0.3, "V_hh": 0.0}, events=[]),
             "ValueError: heater: V_hh isn't in the wiring (V_sd, V_g, V_h, V_hg). Nothing has been moved."),
            (heating(end={"V_g": 0.2}),
             "ValueError: heater: Say where V_hg should be left afterwards: end={..., 'V_hg': ...}. Nothing has been "
             "moved."),
            (heating(hold={"V_sd": 0.0, "V_g": 0.3, "V_h": 0.6, "V_hg": 0.98}, events=[]),
             "ValueError: V_h = 0.6 V at the device is outside a bias's default limits (-0.5, 0.5) V")):
        outcome, waited, dataset, mfli, _ = run(sweep)
        assert outcome.startswith(expected), outcome
        assert dataset is None and not mfli.events and waited == 0.0


def test_after_a_lost_connection_the_queue_makes_them_safe_in_the_same_order():
    """engine/queue.py's _make_safe_again, as after a cleanup that failed with the MFLI lost: V_sd on at 1 mV, V_h at
    95.5 mV, V_hg and V_g at their held values."""
    cfg = fixed_config()
    station = Station()
    mfli = FakeMFLI(cfg.mfli)
    station.mfli = mfli
    mfli.sigouts[0]._on, mfli.sigouts[0]._offset = True, 1.0
    mfli.auxouts[2]._offset, mfli.auxouts[3]._offset, mfli.auxouts[0]._offset = 0.0955, 0.98, 0.3

    class Reconnector:
        def lost(self):
            return ["mfli"]

        def reconnect(self, name):
            pass
    with keyboard():
        safe = queue_mod._make_safe_again(station, heating(), UserConfig(mfli=cfg.mfli), HEATER, STEPS, LIMITS, None,
                                          Reconnector(), 1)
    assert safe, "made safe"
    gates = [i for i, e in enumerate(mfli.events) if e[0] in (V_G, V_HG)]
    biases_at_0 = max(i for i, e in enumerate(mfli.events) if e[0] in (V_H, "sigout0.on"))
    assert gates and min(gates) > biases_at_0, "every gate after every bias"
    assert (mfli.auxouts[2].offset(), mfli.auxouts[3].offset(), mfli.auxouts[0].offset()) == (0.0, 0.1, 0.2)
    assert not mfli.sigouts[0].on()


def test_the_run_reads_where_every_gate_is_for_its_estimate():
    """engine/run.py's gates_now: V_g and each gate in more_outputs, read from the MFLI, nothing set (a bias isn't
    read: the estimate starts every bias at 0 V)."""
    mfli = FakeMFLI(fixed_config().mfli)
    mfli.auxouts[0]._offset, mfli.auxouts[2]._offset, mfli.auxouts[3]._offset = 0.25, 0.05, 0.3
    assert gates_now(mfli, HEATER) == {"V_g": 0.25, "V_hg": 0.3}, gates_now(mfli, HEATER)
    assert not mfli.events, "only read"


if __name__ == "__main__":
    run_tests(globals())
