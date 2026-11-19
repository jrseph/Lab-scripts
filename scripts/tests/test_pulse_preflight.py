"""
Pulses in the pre-flight check and on the confirmation screen (pulse= on a Sweep; engine/preflight.py and
engine/confirmation.py). No instruments needed.

Run from the scripts folder:      python tests/test_pulse_preflight.py

Checked:
  - a pulse works with any sweep (gate, bias, both): the AWG is needed, what it plays is in the report, its
    upload and settling time are in the duration, and the dataset's name says which pulse;
  - the gate limits count the pulse and the switching margin at every V_g, but not at the end value
    (the pulse is off by then);
  - mistakes (an unknown pulse, no line to the gate, a broken line, a pulse the AWG can't play) are
    reported together with everything else;
  - the confirmation screen has one line per pulse.
(The engine playing the pulse: tests/test_pulse_engine.py.)
"""

import helpers  # noqa: F401  (sets up the import path)
from helpers import LIMITS, fixed_config, run_tests

from config.settings import resolve_settings  # noqa: E402
from config.user_config import UserConfig  # noqa: E402
from config.wiring import resolve_wiring  # noqa: E402
from core.utils import lin  # noqa: E402
from engine.confirmation import confirmation_text  # noqa: E402
from engine.preflight import preflight, preflight_queue  # noqa: E402
from engine.sweep import Axis, Sweep  # noqa: E402
from pulses.shapes import FGen, TwoLevel  # noqa: E402

STANDARD = resolve_wiring("standard", {"sigout": 1000}, 1e-7)
STEPS = {"gate_increment": 0.05, "gate_pause": 0.0, "bias_increment": 1e-3, "bias_pause": 0.0}
PULSES = {"square": TwoLevel(low=0.0, high=5e-3, t_low=50e-6, t_high=50e-6, sample_rate=10e6),
          "huge": TwoLevel(low=0.0, high=10e-3, t_low=100e-3, t_high=100e-3, sample_rate=1e4),
          "sine": FGen(shape="sine", frequency=100e3, vpp=2e-3)}
AWG_LINES = {1: {"gate": "V_g", "tee_tau": 1.1e-3, "cable": {"attenuation_dB": 13}}}
BIAS = lin(-2e-3, 2e-3, 5)


def check(sweep, pulses=PULSES, awg_lines=AWG_LINES):
    return preflight(sweep, wiring=STANDARD, config=fixed_config(), voltage_steps=STEPS, device_limits=LIMITS,
                     pulses=pulses, awg_lines=awg_lines)


def bias_sweep(gate=0.3, pulse="square", end=0.3):
    return Sweep(name="iv", axes=[Axis(control="V_sd", values=BIAS)], hold={"V_g": gate}, end={"V_g": end}, pulse=pulse)


def test_a_pulse_works_with_any_sweep():
    gate_sweep = Sweep(name="gt", axes=[Axis(control="V_g", values=lin(0.2, 0.4, 5))], hold={"V_sd": 1e-3},
                       end={"V_g": 0.3}, pulse="square")
    both = Sweep(name="cs", axes=[Axis(control="V_g", values=lin(0.2, 0.4, 3)), Axis(control="V_sd", values=BIAS)],
                 end={"V_g": 0.3}, pulse="square")
    for sweep in (gate_sweep, bias_sweep(), both):
        report = check(sweep)
        assert report.problems == [], report.problems
        assert "awg" in report.instruments and report.pulse is not None and report.pulse.channel == 1
        assert report.seconds["AWG"] > 10 * 1.1e-3, "the upload, and 10 tau of settling"
        assert sweep.dataset_name().endswith(", pulse square"), sweep.dataset_name()
    plain = check(Sweep(name="iv", axes=[Axis(control="V_sd", values=BIAS)], hold={"V_g": 0.3}, end={"V_g": 0.3}))
    assert plain.ok and "awg" not in plain.instruments and plain.pulse is None and "AWG" not in plain.seconds
    fgen = check(bias_sweep(pulse="sine"))
    assert fgen.problems == [] and fgen.pulse.mode == "fgen"


def test_the_gate_limits_count_the_pulse_while_it_is_on():
    plan = check(bias_sweep()).pulse                            # V_g -/+ 2.5 mV, and a little when switched
    top = LIMITS["V_g"][1] - plan.gate_high - plan.switching_margin        # the highest V_g that fits
    assert check(bias_sweep(gate=top - 1e-6)).problems == []
    too_high = check(bias_sweep(gate=top + 1e-4))
    assert len(too_high.problems) == 1 and "Pulse 'square': with it on, the gate goes from" in too_high.problems[0]
    assert check(bias_sweep(end=LIMITS["V_g"][1])).problems == [], "the end value is reached with it off"


def test_pulse_mistakes_are_reported_with_everything_else():
    unknown = check(bias_sweep(pulse="nope"))
    assert unknown.problems == ["There is no pulse called 'nope' in main.py's `pulses` (it has: square, huge, sine)."]
    assert check(bias_sweep(), awg_lines={}).problems == ["awg_lines in main.py has no AWG channel connected to V_g."]
    broken = check(bias_sweep(), awg_lines={1: {"gate": "V_g", "cable": {"attenuaton_dB": 13}}})
    assert len(broken.problems) == 1 and "cable.attenuaton_dB" in broken.problems[0], broken.problems
    too_big = check(bias_sweep(pulse="huge"))
    assert any(p.startswith("Pulse 'huge': ") and "more than the 0.75 Vpp" in p for p in too_big.problems)
    several = Sweep(name="iv", axes=[Axis(control="V_sd", values=lin(-20, 20, 3))], hold={"V_g": 0.3},
                    end={"V_g": 0.3}, pulse="nope")
    problems = check(several).problems
    assert len(problems) >= 2 and any("no pulse called 'nope'" in p for p in problems), problems


def test_the_confirmation_screen_shows_each_pulse():
    import main
    queue = [Sweep(name="iv", axes=[Axis(control="V_sd", values=BIAS)], hold={"V_g": 0.3}, end={"V_g": 0.3}),
             bias_sweep()]
    settings = resolve_settings([s.lockin for s in queue], lockin=main.lockin, lockin_presets=main.lockin_presets)
    reports = preflight_queue(queue, wiring=STANDARD, config=[UserConfig(mfli=s.config) for s in settings],
                              voltage_steps=STEPS, device_limits=LIMITS, pulses=PULSES, awg_lines=AWG_LINES)
    text = confirmation_text(wiring=STANDARD, magnet=None, names=[s.dataset_name() for s in queue],
                             settings=settings, reports=reports)
    start = text.index("  Pulses")
    print("   " + text[start:text.index("PRE-FLIGHT")].strip().replace("\n", "\n   "))
    assert ("  Pulses (each only during its own measurement; the others have the AWG output off):\n"
            "    2. 'square', AWG channel 1 -> V_g: V_g - 2.5 mV to V_g + 2.5 mV, period 100 us, dc_shift off; "
            "AWG 11.42 mVpp at 10 MSa/s") in text



def test_the_pulse_examples_in_main_py_are_valid():
    """The commented pulse examples in main.py can be copied as they are: they pass the pre-flight check."""
    import os
    import re
    import main
    from config.settings import magnet_settings
    text = open(os.path.join(helpers.SCRIPTS, "main.py"), encoding="utf-8").read()
    block = text[text.index("# PULSES: any measurement"):text.index("#     Execution block")]
    code = "\n".join(line[6:] if line.startswith("#     ") else "" for line in block.splitlines())
    sweeps = [eval(example.strip().rstrip(","), vars(main)) for example in re.split(r"\n\s*\n", code) if example.strip()]
    assert [s.name for s in sweeps] == ["peak_split", "IV_pulsed", "charge_stability_pulsed", "split_vs_height",
                                        "line_gain"], [s.name for s in sweeps]
    settings = resolve_settings([s.lockin for s in sweeps], lockin=main.lockin, lockin_presets=main.lockin_presets)
    reports = preflight_queue(sweeps, wiring=resolve_wiring(main.wiring, main.dividers, main.amp_sensitivity),
                              config=[UserConfig(mfli=s.config, mips=magnet_settings(main.magnet_setup)) for s in settings],
                              voltage_steps=main.voltage_steps, device_limits=main.device_limits,
                              pulses=main.pulses, awg_lines=main.awg_lines)
    assert all(r.ok and r.pulse is not None for r in reports), [r.problems for r in reports]
    assert [r.swept is not None for r in reports] == [False, False, False, True, True]


if __name__ == "__main__":
    run_tests(globals())
