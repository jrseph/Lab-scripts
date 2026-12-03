"""
The output rules, judged by what the DEVICE sees, for every wiring, mode and kind of sweep (through the
sweep engine, on a simulated lock-in and magnet). No instruments needed.

Run from the scripts folder:      python tests/test_switching_rules.py

The rules:
  1. the DC at the device never jumps by more than one bias step;
  2. the gate is 'outside' the bias: it moves to its first value before any DC reaches the device, and to
     its end value only after the DC is back at 0;
  3. at the end nothing reaches the device (no DC, no AC) and the sigout is off;
  4. with the DC bias on an auxout, the sigout carries no DC of its own;
  5. the data is right (the simulated device is a 1 MOhm resistor).
Plus: gate limits (refusals and the r / m / a choices), a leftover auxout DC, a failed cleanup, and
refusals of a bias output that is already on in a state that would clip or be unsafe.
"""

import signal

import numpy as np

import helpers  # noqa: F401  (sets up the import path)
from helpers import LIMITS, STEPS, fixed_config, keyboard, no_waiting, refused, run_tests, saved_data, temporary_experiment

from qcodes.station import Station  # noqa: E402
from qcodes.dataset import load_by_id  # noqa: E402

from config.wiring import resolve_wiring  # noqa: E402
from core.safety import UserAbort  # noqa: E402
from core.utils import lin  # noqa: E402
import engine.sweep as eng  # noqa: E402
from engine.sweep import Axis, Sweep, run_sweep  # noqa: E402
import measurements.instrument_helpers.mfli as mfli_mod  # noqa: E402
import measurements.instrument_helpers.mips as mips_mod  # noqa: E402
from measurements.instrument_helpers.outputs import MFLIOutputs  # noqa: E402
from simulated.mfli import FakeMFLI, R_DEVICE  # noqa: E402
from simulated.mips import FakeGRPZ, FakeMiPS, clock  # noqa: E402

no_waiting(eng, mfli_mod)
mips_mod.time = clock
EXP = temporary_experiment("switching_rules")
BIAS_STEP = STEPS["bias_increment"]   # V at the device

# wiring name -> (wiring, how the simulated MFLI routes the DC to the device)
WIRINGS = {
    "standard (sigout /1000, gate aux0)": (resolve_wiring("standard", {"sigout": 1000}, 1e-7),
                                           dict(divider=1000, route=("sigout",), gate_aux=0)),
    "external summing (aux0 /2, sigout /1e5, gate aux1)": (resolve_wiring("aux_dc_external", {"sigout": 1e5, "aux0": 2}, 1e-7),
                                                           dict(divider=1e5, route=("aux", 0, 2.0), gate_aux=1)),
    "add, adder cut when the sigout is off": (resolve_wiring("aux_dc_add", {"sigout": 1000}, 1e-7),
                                              dict(divider=1000, route=("aux_add", 0), add_gated=True, gate_aux=1)),
    "add, adder NOT cut by the sigout": (resolve_wiring("aux_dc_add", {"sigout": 1000}, 1e-7),
                                         dict(divider=1000, route=("aux_add", 0), add_gated=False, gate_aux=1)),
    "external, other auxes (DC aux2, gate aux3)": (resolve_wiring({"V_sd": "aux2", "V_ac": "sigout", "V_g": "aux3"},
                                                                  {"sigout": 1e5, "aux2": 1}, 1e-7),
                                                   dict(divider=1e5, route=("aux", 2, 1.0), gate_aux=3)),
}

G = lin(0.2, 0.3, 3)
BIAS_HELD = 2e-3
SWEEPS = {
    "gate trace": lambda: Sweep(name="gate_trace", axes=[Axis(control="V_g", values=G)], hold={"V_sd": BIAS_HELD}, end={"V_g": 0.1}),
    "IV sweep": lambda: Sweep(name="IV_sweep", axes=[Axis(control="V_sd", values=lin(-3e-3, 3e-3, 7))], hold={"V_g": 0.25}, end={"V_g": 0.1}),
    "charge stability": lambda: Sweep(name="cs", axes=[Axis(control="V_g", values=G), Axis(control="V_sd", values=lin(-1e-3, 1e-3, 3))],
                                      end={"V_g": 0.1}),
    "charge stability, zigzag": lambda: Sweep(name="cs", axes=[Axis(control="V_g", values=G),
                                                               Axis(control="V_sd", values=lin(-1e-3, 1e-3, 3), zigzag=True)],
                                              end={"V_g": 0.1}),
    "gate trace vs field": lambda: Sweep(name="gtf", axes=[Axis(control="field_z", values=[0.0, 1e-3]), Axis(control="V_g", values=G)],
                                         hold={"V_sd": BIAS_HELD}, end={"V_g": 0.1, "field_z": 0.0}),
}


def run(wiring_name, sweep, freq=79.0, prepare=None, inputs=(), limits=LIMITS):
    """Run a sweep on fresh simulated instruments. Returns (outcome, mfli, dataset or None, DC at the device at the start)."""
    wiring, routing = WIRINGS[wiring_name]
    cfg = fixed_config(freq)
    clock.t = 0.0
    station = Station()
    station.mfli = FakeMFLI(cfg.mfli, **routing)
    station.mfli.sigouts[0]._add = wiring.V_sd.kind == "aux_add"     # as the lock-in setup sets it
    station.mips = FakeMiPS(FakeGRPZ())
    if prepare:
        prepare(station.mfli)
    dc_at_start = station.mfli.device_dc()
    station.mfli.events.clear()
    n_before = len(EXP.data_sets())
    with keyboard(*inputs):
        try:
            run_sweep(station, EXP, sweep, voltage_steps=STEPS, extra_metadata={}, config=cfg,
                      device_limits=limits, wiring=wiring)
            outcome = "completed"
        except BaseException as e:
            outcome = type(e).__name__
    dataset = load_by_id(EXP.last_data_set().run_id) if len(EXP.data_sets()) > n_before else None
    return outcome, station.mfli, dataset, dc_at_start


def broken_rules(mfli, wiring_name, dc_at_start=0.0):
    """Rules 1-4 (see the module docstring). Returns the broken ones (empty = all kept)."""
    events, problems = mfli.events, []
    dc = np.array([dc_at_start] + [e[3] for e in events])
    if len(dc) > 1 and np.abs(np.diff(dc)).max() > BIAS_STEP + 1e-12:
        problems.append(f"DC at the device jumped by {np.abs(np.diff(dc)).max() * 1e3:.3g} mV")
    gate_moves = [e for e in events if e[0] == f"auxout{mfli.gate_aux}.offset"]
    if gate_moves and (abs(gate_moves[0][3]) > 1e-12 or abs(gate_moves[-1][3]) > 1e-12):
        problems.append("the gate moved to its first or end value with DC at the device")
    if abs(mfli.device_dc()) > 1e-12:
        problems.append(f"{mfli.device_dc()} V DC left at the device")
    if mfli.sigouts[0]._on:
        problems.append("sigout left on")
    if mfli.sigouts[0].enables[0]._v:
        problems.append("AC excitation left enabled")
    if not wiring_name.startswith("standard") and any(e[0] == "sigout0.offset" and abs(e[1]) > 1e-12 for e in events):
        problems.append("the sigout carried DC in an auxout-bias wiring")
    return problems


def data_is_right(dataset, freq, sweep_name):
    data = saved_data(dataset)
    if freq:
        return np.allclose(data["dIdV"]["dIdV"], 1 / R_DEVICE, rtol=1e-9, atol=0)
    current = np.asarray(data["I"]["I"])
    if "V_sd" in data["I"]:
        return np.allclose(current, np.asarray(data["I"]["V_sd"]) / R_DEVICE, rtol=1e-9, atol=1e-30)
    return np.allclose(current, BIAS_HELD / R_DEVICE, rtol=1e-9, atol=0)


def ctrl_c_at_sample(n):
    def prepare(mfli):
        original, count = mfli.demods[0].sample, [0]
        def sample():
            count[0] += 1
            if count[0] == n:
                signal.raise_signal(signal.SIGINT)
            return original()
        mfli.demods[0].sample = sample
    return prepare


# ---------------------------------------------------------------- every wiring x every sweep x every mode

def test_rules_and_data_for_every_wiring_sweep_and_mode():
    failures = []
    for wiring_name in WIRINGS:
        for sweep_name, make in SWEEPS.items():
            for mode, options, expected in (("lock-in", {}, "completed"), ("DC", {"freq": 0.0}, "completed"),
                                            ("Ctrl+C", {"prepare": ctrl_c_at_sample(2)}, "KeyboardInterrupt")):
                outcome, mfli, dataset, dc0 = run(wiring_name, make(), **options)
                problems = broken_rules(mfli, wiring_name, dc0)
                if outcome != expected:
                    problems.append(f"ended with {outcome}, expected {expected}")
                if outcome == "completed" and not data_is_right(dataset, options.get("freq", 79.0), sweep_name):
                    problems.append("wrong data")
                if problems:
                    failures.append(f"{wiring_name} | {sweep_name} | {mode}: {problems}")
    count = len(WIRINGS) * len(SWEEPS) * 3
    print(f"   {count - len(failures)}/{count} combinations keep every rule")
    assert not failures, "\n   ".join(failures)


# ---------------------------------------------------------------- special situations

def test_leftover_dc_on_the_add_auxout_is_ramped_away_first():
    """aux0 left at 1 V with the sigout off (add mode): whether or not the adder reaches the device, no jump."""
    for wiring_name in ("add, adder cut when the sigout is off", "add, adder NOT cut by the sigout"):
        def leftover(mfli):
            mfli.auxouts[0]._offset = 1.0
        outcome, mfli, _, dc0 = run(wiring_name, SWEEPS["IV sweep"](), prepare=leftover)
        problems = broken_rules(mfli, wiring_name, dc0)
        assert outcome == "completed" and not problems, f"{wiring_name}: {outcome}, {problems}"


def test_failed_auxout_bias_ramp_stops_the_run_and_leaves_the_gate():
    """If the DC-bias auxout can't be brought to 0, the run stops with an error and the gate is NOT moved."""
    for wiring_name in ("external summing (aux0 /2, sigout /1e5, gate aux1)", "add, adder NOT cut by the sigout"):
        def prepare(mfli):
            original, count, failing = mfli.demods[0].sample, [0], {"now": False}
            def sample():
                count[0] += 1
                failing["now"] = count[0] >= 3
                return original()
            mfli.demods[0].sample = sample
            mfli.auxouts[0].fail_offset_when = lambda v: failing["now"] and abs(v) < 1e-9
        outcome, mfli, _, _ = run(wiring_name, SWEEPS["gate trace"](), prepare=prepare)
        assert outcome == "RuntimeError", f"{wiring_name}: {outcome}"
        assert mfli.auxouts[1]._offset == G[-1], f"{wiring_name}: the gate moved with the bias not at 0"


def test_external_summing_refuses_a_sigout_carrying_dc():
    def prepare(mfli):
        mfli.sigouts[0]._on, mfli.sigouts[0]._offset = True, 0.5
    outcome, mfli, dataset, _ = run("external summing (aux0 /2, sigout /1e5, gate aux1)", SWEEPS["IV sweep"](), prepare=prepare)
    assert outcome == "RuntimeError" and dataset is None and not mfli.events, (outcome, mfli.events[:3])


def test_external_summing_keeps_the_sigout_on_at_0_V_in_dc_mode():
    """So the summing network (and the DC divider) is the same in DC and lock-in runs."""
    wiring_name = "external, other auxes (DC aux2, gate aux3)"
    def watch(mfli):
        original = mfli.auxouts[2].offset
        mfli.sigout_on_at_each_dc_step = []
        def offset(v=None):
            if v is not None and abs(v) > 1e-12:
                mfli.sigout_on_at_each_dc_step.append(mfli.sigouts[0]._on)
            return original(v) if v is not None else original()
        mfli.auxouts[2].offset = offset
    outcome, mfli, _, _ = run(wiring_name, SWEEPS["IV sweep"](), freq=0.0, prepare=watch)
    assert outcome == "completed" and mfli.sigout_on_at_each_dc_step and all(mfli.sigout_on_at_each_dc_step)
    assert not any(e[4] for e in mfli.events), "no AC in DC mode"


def test_bias_already_on_with_no_room_for_the_ac_is_refused():
    """Already ON with a DC that leaves no room for the AC excitation: it would clip, so refused, nothing moved."""
    cfg = fixed_config(79.0)
    cfg.mfli.sigout.range, cfg.mfli.sigout.amplitude_device = 1.0, 1e-4          # 0.1 Vpp at the sigout
    for offset, refuse in ((0.95, True), (0.5, False)):
        mfli = FakeMFLI(cfg.mfli)
        mfli.sigouts[0]._on, mfli.sigouts[0]._offset = True, offset
        outputs = MFLIOutputs(mfli, WIRINGS["standard (sigout /1000, gate aux0)"][0], cfg.mfli, STEPS, LIMITS)
        if refuse:
            refused(outputs.prepare, "would clip", RuntimeError)
        else:
            outputs.prepare()
        assert mfli.sigouts[0]._offset == offset and not mfli.events, "nothing may move"


def test_add_mode_refuses_dc_plus_ac_beyond_10_V():
    cfg = fixed_config(79.0)
    cfg.mfli.sigout.amplitude_device = 1e-3                                      # 1 Vpk at the sigout
    sweep = lambda top: Sweep(name="IV_sweep", axes=[Axis(control="V_sd", values=lin(-top, top, 3))], hold={"V_g": 0.2}, end={"V_g": 0.1})
    wiring, routing = WIRINGS["add, adder NOT cut by the sigout"]
    for top, ok in ((9e-3, True), (9.5e-3, False)):                              # 9 V + 1 V fits; 9.5 V + 1 V doesn't
        station = Station()
        station.mfli = FakeMFLI(cfg.mfli, **routing)
        station.mfli.sigouts[0]._add = True
        call = lambda: run_sweep(station, EXP, sweep(top), voltage_steps=STEPS, extra_metadata={}, config=cfg,
                                 device_limits=LIMITS, wiring=wiring)
        if ok:
            call()
        else:
            refused(call, "|V_DC| + V_pk <= 10 V")
            assert not station.mfli.events, "nothing may move before the refusal"


# ---------------------------------------------------------------- gate limits

def test_gate_limits_refuse_before_anything_moves():
    for label, make in (("a gate value of 7 V", lambda: Sweep(name="gt", axes=[Axis(control="V_g", values=[1.0, 7.0])],
                                                              hold={"V_sd": 2e-3}, end={"V_g": 0.5})),
                        ("an end value of 7 V", lambda: Sweep(name="gt", axes=[Axis(control="V_g", values=[1.0, 2.0])],
                                                              hold={"V_sd": 2e-3}, end={"V_g": 7.0}))):
        outcome, mfli, dataset, _ = run("standard (sigout /1000, gate aux0)", make())
        assert outcome == "ValueError" and dataset is None and not mfli.events, f"{label}: {outcome}"


def test_gate_already_outside_its_limits():
    std = "standard (sigout /1000, gate aux0)"
    make = lambda: Sweep(name="gt", axes=[Axis(control="V_g", values=[1.0, 2.0])], hold={"V_sd": 2e-3}, end={"V_g": 0.5})

    def gate_at(volts, bias_on=None):
        def prepare(mfli):
            mfli.auxouts[0]._offset = volts
            if bias_on is not None:
                mfli.sigouts[0]._on, mfli.sigouts[0]._offset = True, bias_on
            run.mfli = mfli
        return prepare

    # [a]bort: nothing moves
    outcome, mfli, _, _ = run(std, make(), prepare=gate_at(7.5), inputs=["a"])
    assert outcome == "UserAbort" and not mfli.events, outcome
    # [r]amp to the nearest limit, then the run goes ahead normally
    outcome, mfli, _, _ = run(std, make(), prepare=gate_at(7.5), inputs=["r"])
    first_moves = [e[1] for e in mfli.events if e[0] == "auxout0.offset"][:3]
    assert outcome == "completed" and abs(first_moves[0] - 7.45) < 1e-9 and not broken_rules(mfli, std), (outcome, first_moves)
    # [m]: the user fixes it by hand (to 3 V), presses Enter; the code didn't move it towards the limit
    outcome, mfli, _, _ = run(std, make(), prepare=gate_at(7.5),
                              inputs=["m", lambda: setattr(run.mfli.auxouts[0], "_offset", 3.0) or ""])
    first = next(e[1] for e in mfli.events if e[0] == "auxout0.offset")
    assert outcome == "completed" and first < 3.0, (outcome, first)
    # bias ON: [r] is refused (the gate only moves with the bias at 0), then [a]: nothing moves
    outcome, mfli, _, _ = run(std, make(), prepare=gate_at(7.5, bias_on=2.0), inputs=["r", "a"])
    assert outcome == "UserAbort" and not mfli.events, outcome
    # a typo, then [r]: ramped up to -6 V
    outcome, mfli, _, _ = run(std, make(), prepare=gate_at(-8.0), inputs=["x", "r"])
    first_moves = [e[1] for e in mfli.events if e[0] == "auxout0.offset"]
    assert outcome == "completed" and abs(first_moves[0] - (-7.95)) < 1e-9 and -6.0 in [round(v, 9) for v in first_moves]


def test_gate_ramped_to_the_limit_with_read_back_rounding():
    """After [r] the gate is at 6 V, but the MFLI reads back 6.0000002 V: that counts as at the limit, so it
    must not ask again (one [r] is enough)."""
    def rounding_read_back(mfli):
        mfli.auxouts[0]._offset = 7.5
        original = mfli.auxouts[0].offset
        def offset(v=None):
            return original(v) if v is not None else original() + 2e-7
        mfli.auxouts[0].offset = offset
    outcome, mfli, _, _ = run("standard (sigout /1000, gate aux0)",
                              Sweep(name="gt", axes=[Axis(control="V_g", values=[1.0, 2.0])], hold={"V_sd": 2e-3}, end={"V_g": 0.5}),
                              prepare=rounding_read_back, inputs=["r"])
    assert outcome == "completed", f"{outcome}: it asked again after ramping to the limit"


if __name__ == "__main__":
    run_tests(globals())
