"""
Sweeping a pulse's settings: pulses/settings.py, pulses/swept.py, and pulse.<setting> axes in a measurement's
description and its pre-flight check. No instruments needed.

Run from the scripts folder:      python tests/test_pulse_settings.py

Checked:
  - each kind of pulse has the settings written in it, with their units; Samples and OnAWG have none;
  - a changed pulse is checked like a new one, and the original is left as it was;
  - every value (every combination, with two) is worked out; mistakes name the value; one channel amplitude
    for the whole sweep, with the resolution warning redone at that amplitude;
  - the gate limits count every pulse and the step when one replaces the next (two switching margins);
  - in the description and the pre-flight: the dataset name, the time for each change (outer and inner
    axis), the confirmation line, mistakes; until the engine sweeps them, such measurements are refused.
"""

import numpy as np

import helpers  # noqa: F401  (sets up the import path)
from helpers import LIMITS, fixed_config, refused, run_tests

from config.settings import resolve_settings  # noqa: E402
from config.user_config import UserConfig  # noqa: E402
from config.wiring import resolve_wiring  # noqa: E402
from core.utils import lin  # noqa: E402
from engine.confirmation import confirmation_text  # noqa: E402
from engine.preflight import NOT_SWEPT_YET, preflight  # noqa: E402
from engine.sweep import Axis, Sweep, run_sweep  # noqa: E402
from pulses.settings import changed, names  # noqa: E402
from pulses.shapes import FGen, Levels, OnAWG, Samples, ThreeLevel, TwoLevel  # noqa: E402
from pulses.swept import plan_swept_pulse  # noqa: E402

SQUARE = TwoLevel(low=0.0, high=5e-3, t_low=50e-6, t_high=50e-6, sample_rate=10e6)
PULSES = {"square": SQUARE, "sine": FGen(shape="sine", frequency=100e3, vpp=2e-3),
          "own": OnAWG(waveform="mine")}
LINES = {1: {"gate": "V_g", "tee_tau": 1.1e-3, "cable": {"attenuation_dB": 13}}}
WIRING = resolve_wiring("standard", {"sigout": 1000}, 1e-7)
STEPS = {"gate_increment": 0.05, "gate_pause": 0.0, "bias_increment": 1e-3, "bias_pause": 0.0}


def test_each_kind_of_pulse_has_its_own_settings():
    assert names(SQUARE) == {"low": "V", "high": "V", "t_low": "s", "t_high": "s"}
    three = ThreeLevel(empty=(0.0, 1e-4), load=(8e-3, 2e-4), read=(4e-3, 1e-4), sample_rate=1e6)
    assert names(three)["read.level"] == "V" and names(three)["load.duration"] == "s" and len(names(three)) == 6
    ramped = Levels(steps=[("up", "ramp", 0.0, 5e-3, 20e-6), ("top", 5e-3, 50e-6)], sample_rate=1e6)
    assert list(names(ramped)) == ["up.start", "up.stop", "up.duration", "top.level", "top.duration"]
    assert names(FGen(shape="sine", frequency=1e5, vpp=1e-3)) == {"frequency": "Hz", "vpp": "V", "phase": "deg"}
    assert names(OnAWG(waveform="w")) == {} and names(Samples(volts=[0.0, 1e-3], sample_rate=1e6)) == {}


def test_a_changed_pulse_is_checked_like_a_new_one():
    assert changed(SQUARE, {"high": 8e-3}).high == 8e-3 and SQUARE.high == 5e-3, "a copy; the original stays"
    three = ThreeLevel(empty=(0.0, 1e-4), load=(8e-3, 2e-4), read=(4e-3, 1e-4), sample_rate=1e6)
    assert changed(three, {"read.level": 6e-3, "load.duration": 3e-4}).read == (6e-3, 1e-4)
    ramped = Levels(steps=[("up", "ramp", 0.0, 5e-3, 20e-6), ("top", 5e-3, 50e-6)], sample_rate=1e6)
    top = changed(ramped, {"top.level": 7e-3, "up.stop": 7e-3}).steps
    assert (top[1].start, top[1].stop, top[0].stop) == (7e-3, 7e-3, 7e-3)
    assert changed(FGen(shape="sine", frequency=1e5, vpp=1e-3), {"frequency": 2e6}).frequency == 2e6
    refused(lambda: changed(SQUARE, {"hihg": 1e-3}), "a TwoLevel has no setting 'hihg'. Its settings are: low, high")
    refused(lambda: changed(ramped, {"up.level": 1e-3}), "no setting 'up.level'")
    refused(lambda: changed(SQUARE, {"t_high": -1e-6}), "pulse.t_high = -1e-06 s: Input should be greater than 0")
    refused(lambda: changed(FGen(shape="sine", frequency=1e5, vpp=1e-3), {"frequency": 1e3}), "25000")
    refused(lambda: changed(OnAWG(waveform="w"), {"vpp": 1e-3}), "its settings can't be swept")


def test_every_value_is_worked_out_with_one_channel_amplitude():
    swept, problems, warnings = plan_swept_pulse("square", PULSES, LINES, {"high": [1e-3, 5e-3, 0.3]})
    assert problems == [] and len(swept.plans) == 3
    biggest = swept.plan_for({"high": 0.3})
    assert swept.amplitude_vpp == biggest.compensated.awg_vpp > 0.25, swept.amplitude_vpp
    assert all(plan.amplitude_vpp == swept.amplitude_vpp for plan in swept.plans.values())
    # 1 mV is fine on its own (0.25 Vpp: 0.7 % steps) but coarse at the common amplitude (about 1.9 %)
    assert len(warnings) == 1 and "with pulse.high = 1 mV" in warnings[0] and "steps of 1.9 %" in warnings[0], warnings


def test_two_swept_settings_give_every_combination():
    swept, problems, _ = plan_swept_pulse("square", PULSES, LINES, {"high": [1e-3, 2e-3], "t_high": [50e-6, 1e-4]})
    assert problems == [] and len(swept.plans) == 4
    plan = swept.plan_for({"high": 2e-3, "t_high": 1e-4})
    assert plan.shape.high == 2e-3 and plan.shape.t_high == 1e-4 and plan.pattern.samples == 1500


def test_mistakes_name_the_value():
    _, problems, _ = plan_swept_pulse("square", PULSES, LINES, {"t_high": [50e-6, 0.0]})
    assert problems == ["Pulse 'square': pulse.t_high = 0 s: Input should be greater than 0"], problems
    _, problems, _ = plan_swept_pulse("square", PULSES, LINES, {"high": [5e-3, 0.5], "t_high": [100e-3]})
    assert len(problems) == 1 and problems[0].startswith("Pulse 'square' with pulse.high = 500 mV, pulse.t_high = 100 ms:")
    assert "more than the 0.75 Vpp" in problems[0]
    swept, problems, _ = plan_swept_pulse("square", PULSES, LINES, {"hihg": [1e-3]})
    assert swept is None and problems == ["pulse.hihg: pulse 'square' (TwoLevel) has no setting 'hihg'. Its settings "
                                          "are: low, high, t_low, t_high."], problems
    _, problems, _ = plan_swept_pulse("own", PULSES, LINES, {"vpp": [1e-3]})
    assert "It has none that can be swept" in problems[0]


def test_the_gate_limits_count_the_step_when_the_pulse_changes():
    swept, _, _ = plan_swept_pulse("square", PULSES, LINES, {"high": [0.0, 5e-3]})
    margin = max(plan.switching_margin for plan in swept.plans.values())
    highest = max(plan.gate_high for plan in swept.plans.values())
    top = LIMITS["V_g"][1] - highest - 2 * margin                       # the highest V_g that fits
    assert swept.gate_problems([top - 1e-6], LIMITS["V_g"]) == []
    problems = swept.gate_problems([top + 1e-5], LIMITS["V_g"])
    assert len(problems) == 1 and "each time the pulse changes" in problems[0] and "high from 0 V to 5 mV" in problems[0]


def test_function_generator_settings():
    swept, problems, _ = plan_swept_pulse("sine", PULSES, LINES, {"frequency": [1e5, 1e6, 1e7]})
    assert problems == [] and swept.amplitude_vpp is None, "nothing to share: each is the AWG's own amplitude"
    assert swept.summary().startswith("'sine', AWG channel 1 -> V_g: frequency from 100 kHz to 10 MHz (3 values)")
    assert all(plan.seconds_to_start < 0.02 for plan in swept.plans.values()), "nothing to upload: only the settling"


# ---------------------------------------------------------------- in a measurement

def check(sweep):
    return preflight(sweep, wiring=WIRING, config=fixed_config(), voltage_steps=STEPS, device_limits=LIMITS,
                     pulses=PULSES, awg_lines=LINES)


def test_in_the_pre_flight_check():
    outer = Sweep(name="split", axes=[Axis(control="pulse.high", values=lin(0, 10e-3, 3)),
                                      Axis(control="V_g", values=lin(0.2, 0.4, 5))],
                  hold={"V_sd": 1e-3}, end={"V_g": 0.2}, pulse="square", plot_x="V_g")
    report = check(outer)
    assert report.problems == [NOT_SWEPT_YET], report.problems
    assert report.pulse.shape.high == 0.0, "the first value is what is played first"
    assert outer.dataset_name() == "split | pulse.high = 0 to 0.01 V, V_g = 0.2 to 0.4 V, V_sd = 0.001 V, pulse square"
    each = report.swept.plan_for({"high": 0.0}).seconds_to_start
    assert abs(report.seconds["AWG"] - 3 * each) < 1e-9, "the first upload and two changes"
    inner = Sweep(name="split", axes=[Axis(control="V_g", values=[0.2, 0.3]),
                                      Axis(control="pulse.high", values=lin(0, 10e-3, 3))],
                  hold={"V_sd": 1e-3}, end={"V_g": 0.2}, pulse="square")
    assert abs(check(inner).seconds["AWG"] - 6 * each) < 1e-9, "inner: the first, then 2 + 3 changes"
    import main
    settings = resolve_settings([None], lockin=main.lockin, lockin_presets=main.lockin_presets)
    text = confirmation_text(wiring=WIRING, magnet=None, names=[outer.dataset_name()], settings=settings,
                             reports=[report])
    assert "    1. 'square', AWG channel 1 -> V_g: high from 0 V to 10 mV (3 values); the gate from" in text, text


def test_mistakes_in_the_description():
    refused(lambda: Sweep(name="x", axes=[Axis(control="pulse.high", values=[1e-3])], hold={"V_g": 0.3, "V_sd": 0.0},
                          end={"V_g": 0.3}), "this measurement has no pulse")
    refused(lambda: Sweep(name="x", axes=[Axis(control="V_g", values=[0.3])], hold={"V_sd": 0.0, "pulse.high": 1e-3},
                          end={"V_g": 0.3}, pulse="square"), "a pulse setting can only be swept")
    unknown = check(Sweep(name="x", axes=[Axis(control="pulse.hihg", values=[1e-3])], hold={"V_g": 0.3, "V_sd": 0.0},
                          end={"V_g": 0.3}, pulse="square"))
    assert unknown.problems[0].startswith("pulse.hihg: pulse 'square' (TwoLevel) has no setting 'hihg'"), unknown.problems


def test_until_the_engine_sweeps_them_it_refuses():
    sweep = Sweep(name="x", axes=[Axis(control="pulse.high", values=[1e-3, 2e-3])], hold={"V_g": 0.3, "V_sd": 0.0},
                  end={"V_g": 0.3}, pulse="square")
    try:
        run_sweep(None, None, sweep, voltage_steps=STEPS, extra_metadata={}, config=fixed_config(), wiring=WIRING)
    except NotImplementedError as e:
        assert "sweeping pulse settings isn't built yet" in str(e)
    else:
        raise AssertionError("a measurement sweeping a pulse setting ran without sweeping it")


if __name__ == "__main__":
    run_tests(globals())
