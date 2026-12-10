"""
Lock-in settings as axes (docs/design_controls.md, stage 3): lockin.amplitude, frequency, time_constant, order and
settle. No instruments needed.

Run from the scripts folder:      python tests/test_lockin_axes.py

Checked:
  - the output limits come from the LARGEST amplitude of the axis, not the first: the AC takes the most room in the
    sigout then (|V_DC| + V_pk within its range), so a bias that fits at the first amplitude but not at the
    largest is refused before anything moves (in the pre-flight, and by the run itself);
  - an amplitude axis on the simulated MFLI (a resistor): the amplitude is set by a step between points (and to its
    first value before anything is switched on), dI/dV is divided by the amplitude at each point (so it is the
    same at every amplitude), the switching rules hold, and the metadata doesn't give the amplitude as one value;
  - the estimate counts no time for the step itself, and the panel and the console say "swept ... to ... uV";
  - a frequency axis: set by a step (first before anything is switched on), always above 0; the pre-flight's
    warnings that depend on the frequency are worked out at every frequency; with one, the measurement is a lock-in
    one whatever lockin= says, and the check and the panel say so;
  - the time constant, order and settle: the time constant and order sent by a step (settle is only the wait), the
    wait at each point from the values in force, and the estimate's waits EXACTLY the run's own (six ways the wait
    can change); every value checked before anything moves; the warnings at every value and every combination
    (word for word as before when nothing is swept); the panel and the console say "swept ... to ...".
"""

import numpy as np

import helpers  # noqa: F401  (sets up the import path)
from helpers import (LIMITS, STEPS, NoSleep, fixed_config, no_waiting, refused, run_tests, saved_data,
                     temporary_experiment)

from qcodes.dataset import load_by_id  # noqa: E402
from qcodes.station import Station  # noqa: E402

from config.settings import format_settings, panel_group, resolve_settings  # noqa: E402
from config.wiring import resolve_wiring  # noqa: E402
from core.utils import lin  # noqa: E402
from engine.check import check_queue  # noqa: E402
import engine.sweep as eng  # noqa: E402
from engine.sweep import Axis, Sweep, run_sweep  # noqa: E402
import measurements.instrument_helpers.mfli as mfli_mod  # noqa: E402
from measurements.instrument_helpers.mfli import MFLIReadout  # noqa: E402
from measurements.instrument_helpers.outputs import MFLIOutputs  # noqa: E402
from simulated.mfli import R_DEVICE, FakeMFLI, check_rules  # noqa: E402
from test_estimates import SETTINGS  # noqa: E402  (my_setup/'s settings, fixed: the standard wiring, 1000:1, 10 V range)

no_waiting(eng, mfli_mod)
WIRING = resolve_wiring("standard", {"sigout": 1000}, 1e-7)
AMPLITUDE = "sigout0.amplitudes[0]"            # the simulated MFLI's command that sets the AC amplitude (at the output)


def amplitude_sweep(amplitudes, bias=lin(-8e-3, 8e-3, 5)):
    return Sweep(name="iv_vs_amplitude", axes=[Axis(control="lockin.amplitude", values=amplitudes),
                                               Axis(control="V_sd", values=bias)],
                 hold={"V_g": 0.5}, end={"V_g": 0.5}, lockin="dIdV")


def problems_of(sweep) -> list[str]:
    return check_queue(queue=[sweep], **SETTINGS).reports[0].problems


def run(sweep, checked=None):
    """`sweep` on a fresh simulated MFLI. Its MFLI (with every command in .events) and its dataset. With the fixed
    settings (the amplitude 30 uV, TC 0.01 s, settle 1: not the axis's first value), or `checked` (check_queue's)
    ones: what the queue would run it with."""
    cfg, wiring = (fixed_config(), WIRING) if checked is None else (checked.configs[0], checked.wiring)
    station = Station()
    station.mfli = FakeMFLI(cfg.mfli)
    run_id = run_sweep(station, temporary_experiment("lockin_axes"), sweep, voltage_steps=STEPS, extra_metadata={},
                       config=cfg, device_limits=LIMITS, wiring=wiring)
    return station.mfli, load_by_id(run_id)


class EngineWaits(NoSleep):
    """engine/sweep.py's own waits, each recorded: the settling before each point, and a time axis's waits for each
    point's time. (The voltage ramps wait in instrument_helpers/: not recorded.)"""
    waits: list = []

    @staticmethod
    def sleep(dt):
        EngineWaits.waits.append(dt)
        NoSleep.sleep(dt)


def run_recording_waits(sweep, checked=None):
    """run(), and the engine's waits, in order."""
    EngineWaits.waits = []
    eng.time = EngineWaits
    try:
        mfli, dataset = run(sweep, checked)
    finally:
        eng.time = NoSleep
    return mfli, dataset, list(EngineWaits.waits)


def commands(mfli, command) -> list:
    return [value for name, value, *_ in mfli.events if name == command]


def test_the_limits_come_from_the_largest_amplitude():
    # +/-8 mV fits beside 10 uV of AC (9.99 V of the 10 V range left, at 1000:1), not beside 5 mV (5 V left)
    assert problems_of(amplitude_sweep([10e-6])) == [], "8 mV fits at 10 uV"
    found = problems_of(amplitude_sweep([10e-6, 5e-3]))
    assert any("V_sd" in p or "bias" in p.lower() for p in found), f"8 mV doesn't fit at 5 mV: {found}"
    assert problems_of(amplitude_sweep([5e-3, 10e-6])) == found, "whichever comes first"
    # An amplitude that doesn't fit in the sigout range on its own (20 mV x 1000 = 20 V > 10 V)
    found = problems_of(amplitude_sweep([10e-6, 20e-3], bias=[0.0]))
    assert any("exceeds the sigout range" in p for p in found), found


def test_the_run_itself_refuses_before_anything_moves():
    station = Station()
    station.mfli = FakeMFLI(fixed_config().mfli)
    refused(lambda: run_sweep(station, temporary_experiment("lockin_axes"), amplitude_sweep([10e-6, 5e-3]),
                              voltage_steps=STEPS, extra_metadata={}, config=fixed_config(), device_limits=LIMITS,
                              wiring=WIRING), "outside the allowed range of ±0.005 V")
    assert station.mfli.events == [], "nothing was sent"


def test_an_amplitude_axis_on_a_resistor():
    amplitudes = [10e-6, 20e-6, 50e-6]
    mfli, dataset = run(amplitude_sweep(amplitudes, bias=[0.0, 1e-3]))
    sent = [(i, value) for i, (command, value, *_) in enumerate(mfli.events) if command == AMPLITUDE]
    switched_on = next(i for i, (command, value, *_) in enumerate(mfli.events) if command == "sigout0.on" and value)
    assert np.isclose(sent[0][1], 10e-6 * 1000) and sent[0][0] < switched_on, \
        "the first amplitude is set before the bias output is switched on (the settings said 30 uV)"
    assert np.allclose([value for _, value in sent], [a * 1000 for a in [10e-6, *amplitudes]]), \
        "then once per line, at the output (x the 1000:1 divider)"
    assert check_rules(mfli, gate_start=0.5, gate_end=0.5, bias_step_device=1e-3) == []

    data = saved_data(dataset, "dIdV", "demod_R")
    assert np.allclose(data["dIdV"]["lockin_amplitude"], np.repeat(amplitudes, 2)), "saved at every point"
    assert np.allclose(data["dIdV"]["dIdV"], 1 / R_DEVICE, rtol=1e-9), \
        "the same dI/dV at every amplitude: each divided by its own amplitude"
    r = data["demod_R"]["demod_R"]
    assert np.allclose(r[::2] / r[0], [1, 2, 5]), "the simulated current follows the amplitude set"

    meta = dataset.metadata
    assert "oscillator_amplitude_device" not in meta and "oscillator_amplitude_output" not in meta, \
        "a swept amplitude isn't recorded as one value"
    assert (float(meta["lockin_amplitude_min"]), float(meta["lockin_amplitude_max"]),
            int(meta["lockin_amplitude_points"])) == (10e-6, 50e-6, 3)
    assert float(meta["oscillator_frequency"]) == 79.0, "the rest as always"


def test_the_amplitude_never_goes_beyond_what_was_checked():
    cfg = fixed_config().mfli                         # 30 uV: the limits are worked out for up to that
    outputs = MFLIOutputs(FakeMFLI(cfg), WIRING, cfg, STEPS, LIMITS)
    refused(lambda: outputs.set_amplitude(31e-6), "the limits were worked out for up to 3e-05 V")
    refused(lambda: outputs.set_amplitude(0.0), "must be above 0")
    outputs.set_amplitude(30e-6)
    dc = fixed_config(freq=0.0).mfli
    refused(lambda: MFLIReadout(FakeMFLI(dc), dc, 1e-7).set_excitation(1e-5), "for a DC readout")


def test_the_estimate_counts_no_time_for_the_step():
    checked = check_queue(queue=[amplitude_sweep([10e-6, 20e-6, 50e-6], bias=[0.0, 1e-3])], **SETTINGS)
    assert checked.configs[0].mfli.sigout.amplitude_device == 10e-6, "the queue starts it at the first value"
    seconds = checked.reports[0].seconds
    per_point = 5e-3 + 0.1 * 10                       # the dIdV preset: TC 0.1 s x settle 10, + 5 ms
    assert abs(seconds["settling"] - 3 * (4 + 1) * per_point) < 1e-9, seconds
    assert seconds["magnet ramps"] == 0.0 and seconds["magnet pauses"] == 0.0, seconds


def test_a_frequency_axis_on_a_resistor():
    frequencies = [79.0, 137.0, 229.0]
    sweep = Sweep(name="iv_vs_frequency", axes=[Axis(control="lockin.frequency", values=frequencies),
                                                Axis(control="V_sd", values=[0.0, 1e-3])],
                  hold={"V_g": 0.5}, end={"V_g": 0.5}, lockin="dIdV")
    mfli, dataset = run(sweep)
    sent = [(i, value) for i, (command, value, *_) in enumerate(mfli.events) if command == "oscs0.freq"]
    switched_on = next(i for i, (command, value, *_) in enumerate(mfli.events) if command == "sigout0.on" and value)
    assert sent[0][0] < switched_on and [value for _, value in sent] == [79.0, *frequencies], \
        "the first frequency before the bias output is switched on, then once per line"
    assert check_rules(mfli, gate_start=0.5, gate_end=0.5, bias_step_device=1e-3) == []
    data = saved_data(dataset, "dIdV")["dIdV"]
    assert np.allclose(data["lockin_frequency"], np.repeat(frequencies, 2)), "saved at every point"
    assert np.allclose(data["dIdV"], 1 / R_DEVICE, rtol=1e-9)
    meta = dataset.metadata
    assert "oscillator_frequency" not in meta, "a swept frequency isn't recorded as one value"
    assert (float(meta["lockin_frequency_min"]), float(meta["lockin_frequency_max"])) == (79.0, 229.0)
    assert float(meta["oscillator_amplitude_device"]) == 30e-6, "the amplitude, not swept, as always"


def test_the_frequency_never_leaves_the_lock_in():
    cfg = fixed_config().mfli
    outputs = MFLIOutputs(FakeMFLI(cfg), WIRING, cfg, STEPS, LIMITS)
    refused(lambda: outputs.set_frequency(0.0), "must stay above 0")
    dc = fixed_config(freq=0.0).mfli
    refused(lambda: MFLIOutputs(FakeMFLI(dc), WIRING, dc, STEPS, LIMITS).set_frequency(79.0),
            "only a lock-in (AC) measurement's frequency changes")


def test_the_warnings_are_given_for_every_frequency():
    """The pre-flight's warnings that depend on the frequency, at every frequency of the axis: each kind once, saying
    where it applies. (Without an axis, word for word as before: tests/test_estimates.py.)"""
    sweep = Sweep(name="iv_vs_frequency", axes=[Axis(control="lockin.frequency", values=[7.0, 49.0, 137.0, 151.0]),
                                                Axis(control="V_sd", values=[0.0, 1e-3])],
                  hold={"V_g": 0.5}, end={"V_g": 0.5}, lockin="dIdV")
    warnings = check_queue(queue=[sweep], **SETTINGS).reports[0].warnings
    mains = [w for w in warnings if "harmonic of the 50 Hz mains" in w]
    assert len(mains) == 1 and mains[0].startswith("The lock-in frequency, 49 Hz, is at or near 50 Hz"), warnings
    assert mains[0].endswith("(lockin.frequency: this applies at 49, 151 Hz of the axis's 4 frequencies.)"), mains
    ripple = [w for w in warnings if "shorter than one period" in w]      # the dIdV preset's 0.1 s: too short at 7 Hz
    assert len(ripple) == 1 and "(1/7 Hz" in ripple[0] and "this applies at 7 Hz of the" in ripple[0], ripple


def test_a_frequency_axis_makes_a_lock_in_measurement():
    """With a frequency axis, the measurement is a lock-in one whatever lockin= says (here the DC preset): what the
    check says it acquires and the panel's columns follow the frequency it starts at."""
    from engine.check import check_data
    sweep = Sweep(name="iv_vs_frequency", axes=[Axis(control="lockin.frequency", values=[79.0, 137.0]),
                                                Axis(control="V_sd", values=[0.0, 1e-3])],
                  hold={"V_g": 0.5}, end={"V_g": 0.5}, lockin="current")
    checked = check_queue(queue=[sweep], **SETTINGS)
    assert checked.ok and checked.configs[0].mfli.oscillator.frequency == 79.0, checked.reports[0].problems
    shown = check_data(checked, unattended=False, unattended_answers={})["measurements"][0]
    assert shown["acquires"] == ["lock-in: dI/dV, X, Y, R, phase"], shown["acquires"]
    columns = {c["key"]: c["text"] for c in shown["groups"][0]["columns"]}
    assert (columns["frequency"], columns["amplitude"]) == ("swept 79 to 137 Hz", "30 uV"), columns
    assert "swept 79 to 137 Hz" in format_settings(["iv_vs_frequency"], checked.settings)


def iv_against(control, values, **axis):
    """An IV (3 points) at each value of a lock-in axis, with the dIdV preset (TC 0.1 s, settle 10)."""
    return Sweep(name="iv_against", axes=[Axis(control=control, values=values, **axis),
                                          Axis(control="V_sd", values=[0.0, 1e-3, 2e-3])],
                 hold={"V_g": 0.5}, end={"V_g": 0.5}, lockin="dIdV")


def test_a_time_constant_axis_on_a_resistor():
    """The time constant is set by a step (first before anything is switched on), and the wait at each point is
    worked out from the time constant in force: x4 before each line's first point, as always."""
    time_constants = [0.003, 0.01, 0.03]
    mfli, dataset, waits = run_recording_waits(iv_against("lockin.time_constant", time_constants))   # (settle 1)
    sent = [(i, value) for i, (command, value, *_) in enumerate(mfli.events) if command == "demods0.timeconstant"]
    switched_on = next(i for i, (command, value, *_) in enumerate(mfli.events) if command == "sigout0.on" and value)
    assert sent[0][0] < switched_on and [value for _, value in sent] == [0.003, *time_constants], sent
    expected = [wait for tc in time_constants for wait in (4 * (5e-3 + tc), 5e-3 + tc, 5e-3 + tc)]
    assert np.allclose(waits, expected, rtol=1e-12), (waits, expected)
    assert check_rules(mfli, gate_start=0.5, gate_end=0.5, bias_step_device=1e-3) == []
    data = saved_data(dataset, "dIdV")["dIdV"]
    assert np.allclose(data["lockin_time_constant"], np.repeat(time_constants, 3)), "saved at every point"
    assert np.allclose(data["dIdV"], 1 / R_DEVICE, rtol=1e-9)
    meta = dataset.metadata
    assert "filter_time_constant" not in meta and "settling_time_s" not in meta, "neither is one value"
    assert (float(meta["lockin_time_constant_min"]), float(meta["lockin_time_constant_max"])) == (0.003, 0.03)
    assert int(meta["filter_order"]) == 4 and float(meta["filter_settling_tc_multiple"]) == 1.0, "the rest as always"


def test_the_estimate_waits_as_the_run_does():
    """For each way a lock-in axis can change the wait, the estimate's settling (and waiting, along a time axis) is
    exactly what the run waits, with the settings the queue gives it. Each case changes the time constant at a
    different place: between lines, at every point, on a zigzag (every other line backwards, so its x4 wait comes at
    the LAST time constant), before a time axis's lines; settle is the wait itself; the order doesn't change it."""
    time_constants = [0.01, 0.003, 0.03]
    cases = {
        "between lines": iv_against("lockin.time_constant", time_constants),
        "at every point": Sweep(name="tc_inner", axes=[Axis(control="V_g", values=[0.4, 0.5]),
                                                       Axis(control="lockin.time_constant", values=time_constants)],
                                hold={"V_sd": 0.0}, end={"V_g": 0.5}, lockin="dIdV"),
        "zigzag": Sweep(name="tc_zigzag", axes=[Axis(control="V_g", values=[0.4, 0.5]),
                                                Axis(control="lockin.time_constant", values=time_constants,
                                                     zigzag=True)],
                        hold={"V_sd": 0.0}, end={"V_g": 0.5}, lockin="dIdV"),
        "time axis": Sweep(name="tc_time", axes=[Axis(control="lockin.time_constant", values=time_constants),
                                                 Axis(control="time", every=1.0, duration=3.0)],
                           hold={"V_g": 0.5, "V_sd": 0.0}, end={"V_g": 0.5}, lockin="dIdV"),
        "settle": iv_against("lockin.settle", [1.0, 3.0, 20.0]),
        "order": iv_against("lockin.order", [1, 8]),
    }
    for case, sweep in cases.items():
        checked = check_queue(queue=[sweep], **SETTINGS)
        assert checked.ok, (case, checked.reports[0].problems)
        seconds = checked.reports[0].seconds
        estimate = seconds["settling"] + seconds.get("waiting", 0.0)
        _, _, waits = run_recording_waits(sweep, checked)
        assert abs(sum(waits) - estimate) < 1e-9, (case, sum(waits), seconds)
    # (each case changes the total if the wait follows the wrong value: e.g. the zigzag's second line starts at
    # 0.03 s, not 0.01 s)
    _, _, waits = run_recording_waits(cases["zigzag"], check_queue(queue=[cases["zigzag"]], **SETTINGS))
    per_point = [5e-3 + tc * 10 for tc in time_constants]       # the dIdV preset: settle 10
    assert np.allclose(waits, [4 * per_point[0], per_point[1], per_point[2],
                               4 * per_point[2], per_point[1], per_point[0]], rtol=1e-12), waits
    _, _, waits = run_recording_waits(cases["order"], check_queue(queue=[cases["order"]], **SETTINGS))
    assert np.allclose(waits, [4 * 1.005, 1.005, 1.005] * 2, rtol=1e-12), "the order doesn't change the wait"


def test_an_order_axis_and_a_settle_axis():
    """(Run with the fixed settings: TC 0.01 s, settle 1, order 4.)"""
    mfli, dataset = run(iv_against("lockin.order", [1, 8]))
    sent = commands(mfli, "demods0.order")
    assert sent == [1, 1, 8] and all(type(order) is int for order in sent), "whole numbers, as the MFLI takes them"
    meta = dataset.metadata
    assert "filter_order" not in meta and np.isclose(float(meta["settling_time_s"]), 0.015), "the wait: one value"
    refused(lambda: check_queue(queue=[iv_against("lockin.order", [1, 2.5])], **SETTINGS),
            "the axis lockin.order: 'order' = 2.5 is not allowed (Input should be a valid integer")

    mfli, dataset = run(iv_against("lockin.settle", [1.0, 3.0]))
    assert not [command for command, *_ in mfli.events if command.startswith("demods0")], \
        "settle is only the wait: nothing is sent"
    meta = dataset.metadata
    assert "filter_settling_tc_multiple" not in meta and "settling_time_s" not in meta
    assert float(meta["filter_time_constant"]) == 0.01


def test_a_filter_value_is_refused_before_anything_moves():
    station = Station()
    station.mfli = FakeMFLI(fixed_config().mfli)
    refused(lambda: run_sweep(station, temporary_experiment("lockin_axes"),
                              iv_against("lockin.time_constant", [0.01, -1.0]), voltage_steps=STEPS,
                              extra_metadata={}, config=fixed_config(), device_limits=LIMITS, wiring=WIRING),
            "iv_against: the axis lockin.time_constant: 'time_constant' = -1.0 is not allowed")
    assert station.mfli.events == [], "nothing was sent"
    cfg = fixed_config().mfli
    readout = MFLIReadout(FakeMFLI(cfg), cfg, 1e-7)
    refused(lambda: readout.set_filter("frequency", 79.0), "lockin.frequency isn't a setting of the demodulator's filter")
    refused(lambda: readout.set_filter("order", 0), "'order' = 0 is not allowed")
    readout.set_filter("time_constant", 0.1)
    assert readout.settling_time == 5e-3 + 0.1 and cfg.demod.filter_time_constant == 0.01, \
        "the wait follows; the settings it was given are left as they are"


def warnings_of(sweep) -> list[str]:
    return check_queue(queue=[sweep], **SETTINGS).reports[0].warnings


def test_the_warnings_are_given_for_every_combination():
    """The warnings that depend on the filter, at every value of its axes, and at every combination when two settings
    they depend on are swept (the shortest time constant at the lowest frequency)."""
    both = Sweep(name="tc_and_f", axes=[Axis(control="lockin.time_constant", values=[0.003, 0.1]),
                                        Axis(control="lockin.frequency", values=[7.0, 137.0])],
                 hold={"V_g": 0.5, "V_sd": 0.0}, end={"V_g": 0.5}, lockin="dIdV")
    ripple = [w for w in warnings_of(both) if "shorter than one period" in w]
    assert len(ripple) == 1 and ripple[0].startswith("The time constant (0.003 s) is shorter than one period of the "
                                                     "lock-in frequency (1/7 Hz"), ripple
    assert ripple[0].endswith("(lockin.time_constant and lockin.frequency: this applies at 0.003 s with 7 Hz, 0.003 s "
                              "with 137 Hz, 0.1 s with 7 Hz (3 of the 4 combinations).)"), ripple
    # The settling: from the order and settle (the dIdV preset: order 4, settle 10, 99%)
    settled = [w for w in warnings_of(iv_against("lockin.settle", [1.0, 3.0, 20.0])) if "has only settled" in w]
    assert settled == ["Each point is read after 1 time constants: with filter order 4 the signal has only settled to "
                       "<50% (99% needs 10). Raise 'settle' if that isn't intended. (lockin.settle: this applies at 1, "
                       "3 of the axis's 3 settle values.)"], settled
    settled = [w for w in warnings_of(iv_against("lockin.order", [1, 8])) if "has only settled" in w]
    assert len(settled) == 1 and settled[0].endswith("(lockin.order: this applies at 8 of the axis's 2 orders.)")
    # A time axis faster than the settling, at the time constants where it is
    trace = Sweep(name="tc_time", axes=[Axis(control="lockin.time_constant", values=[0.01, 0.3]),
                                        Axis(control="time", every=1.0, duration=3.0)],
                  hold={"V_g": 0.5, "V_sd": 0.0}, end={"V_g": 0.5}, lockin="dIdV")
    slow = [w for w in warnings_of(trace) if "to settle (time constant x settle)" in w]
    assert len(slow) == 1 and slow[0].startswith("Time axis: a point every 1 s, but the lock-in takes 3"), slow
    assert slow[0].endswith("(lockin.time_constant: this applies at 0.3 s of the axis's 2 time constants.)"), slow
    # A long list of combinations is cut short
    from engine.preflight import _where
    axes = {"order": list(range(1, 9)), "settle": [1.0, 2.0]}
    at = [{"order": o, "settle": 1.0} for o in range(1, 9)] + [{"order": o, "settle": 2.0} for o in range(1, 5)]
    assert _where(axes, at, 16) == ("lockin.order and lockin.settle: this applies at order 1 with settle 1, order 2 "
                                    "with settle 1, order 3 with settle 1, order 4 with settle 1, order 5 with settle "
                                    "1, order 6 with settle 1, order 7 with settle 1, order 8 with settle 1, and 4 more "
                                    "(12 of the 16 combinations).")


def test_without_an_axis_the_warnings_are_as_before():
    """Word for word, nothing added (the examples' warnings are recorded in tests/test_estimates.py, but none of them
    has these)."""
    iv = Sweep(name="iv", axes=[Axis(control="V_sd", values=[0.0, 1e-3])], hold={"V_g": 0.5}, end={"V_g": 0.5},
               lockin={"preset": "dIdV", "settle": 2})
    assert [w for w in warnings_of(iv) if "settled" in w] == [
        "Each point is read after 2 time constants: with filter order 4 the signal has only settled to <50% (99% "
        "needs 10). Raise 'settle' if that isn't intended."]
    trace = Sweep(name="trace", axes=[Axis(control="time", every=0.5, duration=2.0)], hold={"V_g": 0.5, "V_sd": 0.0},
                  end={"V_g": 0.5}, lockin="dIdV")
    assert [w for w in warnings_of(trace) if "to settle" in w] == [
        "Time axis: a point every 0.5 s, but the lock-in takes 1.005 s to settle (time constant x settle): "
        "neighbouring points are not independent. That's fine for a smooth trace; for independent points, make "
        "`every` at least 1.005 s."]
    every_1 = Sweep(name="trace", axes=[Axis(control="time", every=1.0, duration=2.0)], hold={"V_g": 0.5, "V_sd": 0.0},
                    end={"V_g": 0.5}, lockin="dIdV")         # (TC 0.1 s x settle 10 + 5 ms: shown to the ms, not as "1")
    found = [w for w in warnings_of(every_1) if "to settle" in w]
    assert len(found) == 1 and found[0].startswith("Time axis: a point every 1 s, but the lock-in takes 1.005 s to "
                                                   "settle") and found[0].endswith("at least 1.005 s."), found


def test_the_panel_and_the_console_say_the_filter_is_swept():
    s = resolve_settings(["dIdV", "dIdV"], lockin=SETTINGS["lockin"], lockin_presets=SETTINGS["lockin_presets"],
                         swept=[{"time_constant": [0.03, 0.003], "order": [1, 8]}, {"settle": [1.0, 20.0]}])
    first, second = ({c["key"]: c["text"] for c in panel_group(one)["columns"]} for one in s)
    assert (first["time_constant"], first["order"], first["settle"]) == \
           ("swept 0.003 to 0.03 s", "swept 1 to 8", "10 tc (63% to 99%)"), first
    assert (second["time_constant"], second["order"], second["settle"]) == \
           ("0.1 s", "4", "swept 1 to 20 tc (<50% to 99%)"), second
    rows = format_settings(["tc_and_order", "settle"], s).splitlines()
    assert "swept 0.003 to 0.03 s" in rows[1] and "swept 1 to 8" in rows[1] and "10 tc (63% to 99%)" in rows[1], rows
    assert "swept 1 to 20 tc (<50% to 99%)" in rows[2] and "0.1 s" in rows[2], rows


def test_the_panel_and_the_console_say_it_is_swept():
    s = resolve_settings(["dIdV", None], lockin=SETTINGS["lockin"], lockin_presets=SETTINGS["lockin_presets"],
                         swept=[{"amplitude": [10e-6, 100e-6, 50e-6]}, {}])
    column = {c["key"]: c["text"] for c in panel_group(s[0])["columns"]}
    assert column["amplitude"] == "swept 10 to 100 uV" and column["frequency"] == "223 Hz", column
    assert {c["key"]: c["text"] for c in panel_group(s[1])["columns"]}["amplitude"] == "30 uV", "not carried forward"
    rows = format_settings(["iv_vs_amplitude", "after"], s).splitlines()
    assert "swept 10 to 100 uV" in rows[1] and "30 uV" in rows[2], rows


if __name__ == "__main__":
    run_tests(globals())
