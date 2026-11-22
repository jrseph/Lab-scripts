"""
Tests for pulses/for_awg.py: from a pulse shape to what the AWG plays, with the checks. No instruments needed.

Run from the scripts folder:      python tests/test_for_awg.py

Checked:
  - a waveform: the compensated AWG waveform played through the line gives the pulse at the gate; the
    period is repeated to the AWG's 2400 samples, markers too; the channel amplitude is just enough, from 25 mVpp;
  - the DC shift: off, the pulse arrives centred on V_g; on, the levels as written, with the auxout moved;
  - problems (sample rate, too short a step, more than 0.75 Vpp, the gate limits) and warnings (capped
    compensation, the AWG's resolution, a slow FGen square, OnAWG), each with its reason;
  - FGen: the AWG amplitude from the line's gain at that frequency;
  - awg_lines: main.py's is valid; mistakes are all listed at once.
"""

import numpy as np

import helpers  # noqa: F401  (sets up the import path)
from helpers import refused, run_tests

from pulses.for_awg import for_awg, read_awg_lines  # noqa: E402
from pulses.lines import Cable, Line  # noqa: E402
from pulses.shapes import FGen, Levels, OnAWG, TwoLevel  # noqa: E402

TAU = 1.1e-3                                                 # s, QBoard bias tee
LINE = Line(cable=Cable(attenuation_dB=13), tee_tau=TAU)     # gain to the gate 2 x 10^(-13/20) = 0.448
SR = 2.5e9                                                   # Sa/s: the AWG's fixed rate


def square(**changes):
    """5 mV for 50 us, 0 for 50 us: 250,000 samples at 2.5 GSa/s."""
    settings = dict(low=0.0, high=5e-3, t_low=50e-6, t_high=50e-6) | changes
    return TwoLevel(**settings)


def test_a_waveform_arrives_as_asked():
    """The AWG waveform, played through the line, gives the pulse at the gate; repeated to 2400 samples."""
    plan = for_awg(square(marker_on="high", dc_shift=True), LINE, channel=1)
    assert plan.ok and plan.mode == "awg" and plan.warnings == [], (plan.problems, plan.warnings)
    assert plan.repeats == 1 and plan.awg_wave.size == 250_000 and plan.marker1.sum() == 125_000
    at_gate = LINE.at_gate(plan.awg_wave, SR) + plan.dc_shift
    assert np.max(np.abs(at_gate - plan.pattern.gate_wave)) < 1e-9, "the gate doesn't see the pulse asked for"
    assert plan.amplitude_vpp == 0.025, "11 mVpp needed: the channel amplitude is the smallest allowed, 25 mVpp"
    bigger = for_awg(square(high=30e-3), LINE, channel=1)
    assert abs(bigger.amplitude_vpp - bigger.compensated.awg_vpp) < 1e-15 and bigger.amplitude_vpp > 0.025, \
        "above 25 mVpp: exactly what the waveform needs, so it uses the whole range"
    assert abs(plan.compensated.awg_vpp - 2 * np.max(np.abs(plan.awg_wave))) < 1e-15
    short = for_awg(square(t_low=0.4e-6, t_high=0.4e-6, marker_on="high"), LINE, channel=1)   # 2000 samples
    assert short.repeats == 2 and short.awg_wave.size == 4000 and np.array_equal(short.awg_wave[:2000], short.awg_wave[2000:])
    assert short.marker1.size == 4000 and short.marker1.sum() == 2000 and not short.marker2.any()


def test_the_dc_shift():
    """Off: the pulse arrives centred on V_g. On: the levels as written, with the auxout moved by the average."""
    off = for_awg(square(), LINE, channel=1)
    on = for_awg(square(dc_shift=True), LINE, channel=1)
    assert off.dc_shift == 0 and abs(off.gate_low + 2.5e-3) < 1e-9 and abs(off.gate_high - 2.5e-3) < 1e-9
    assert abs(on.dc_shift - 2.5e-3) < 1e-12 and abs(on.gate_low) < 1e-9 and abs(on.gate_high - 5e-3) < 1e-9
    assert np.array_equal(off.awg_wave, on.awg_wave), "the AWG plays the same either way"
    assert "centred on V_g" in off.describe() and "the auxout is set to V_g + 2.5 mV" in on.describe()
    no_tee = for_awg(square(dc_shift=True), Line(cable=Cable(attenuation_dB=13)), channel=1)
    assert no_tee.dc_shift == 0 and abs(no_tee.gate_high - 5e-3) < 1e-9, "without a tee the average arrives anyway"
    assert "no bias tee, so nothing to shift" in no_tee.describe()
    assert any("dc_shift=True does nothing here" in w for w in no_tee.warnings), "warned: it has no effect"
    assert not any("dc_shift" in w for w in on.warnings + off.warnings)


def test_problems_are_reported_with_the_reason():
    other_rate = for_awg(square(sample_rate=10e6), LINE, channel=1)
    assert other_rate.problems == ["Sample rate 10 MSa/s: this AWG only plays at 2.5 GSa/s (its clock can't be "
                                   "changed). Leave sample_rate out."], other_rate.problems
    too_short = for_awg(Levels(steps=[("a", 1e-3, 0.1e-9), ("b", 0.0, 10e-6)]), LINE, channel=1)
    assert len(too_short.problems) == 1 and "Shorter than half a sample" in too_short.problems[0]
    too_big = for_awg(square(high=1.0), LINE, channel=1)
    assert len(too_big.problems) == 1 and "more than the 0.75 Vpp" in too_big.problems[0], too_big.problems
    assert too_big.awg_wave is None and too_big.amplitude_vpp is None, "nothing to upload when it can't be played"


def test_the_gate_limits_include_the_pulse():
    plan = for_awg(square(), LINE, channel=1)                       # V_g - 2.5 mV to V_g + 2.5 mV
    assert plan.gate_problems(np.linspace(-1, 1, 11), (-6.0, 6.0)) == []
    problems = plan.gate_problems([-5.999, 0.5], (-6.0, 6.0))
    lowest = -5.999 + plan.gate_low - plan.switching_margin
    assert len(problems) == 1 and f"goes from {lowest:.6g} V" in problems[0], problems
    assert "limits of -6 to 6 V" in problems[0] and "each time the AWG output is switched" in problems[0]


def test_the_switching_margin_covers_switching_at_any_moment():
    """Simulated step by step: the output switched on at every point of the pattern (the tee starting from
    rest), then off again. The gate never goes beyond the steady pattern by more than the margin. (A fast tee,
    tau = 2 us, with a 4 us period: as heavily compensated as 2 ms through the QBoard's 1.1 ms, but small.)"""
    from scipy.signal import lfilter
    tau = 2e-6
    line = Line(cable=Cable(attenuation_dB=13), tee_tau=tau)
    plan = for_awg(square(t_low=2e-6, t_high=2e-6), line, channel=1)       # heavily compensated
    played = line.gain * plan.compensated.awg_wave
    a = np.exp(-1 / (SR * tau))
    low, high, worst = plan.gate_low - plan.switching_margin, plan.gate_high + plan.switching_margin, 0.0
    for start in range(0, played.size, 100):
        x = np.roll(played, -start)                       # switched on here, then 20 tau of playing
        x = np.concatenate([np.tile(x, 10), np.zeros(int(10 * tau * SR))])  # ...then switched off
        ys = lfilter([1.0, -1.0], [1.0, -a], x)           # the tee: y[n] = a y[n-1] + x[n] - x[n-1]
        worst = max(worst, ys.max() - high, low - ys.min())
    assert worst < 3e-3 * 5e-3, f"beyond the margin by {worst * 1e6:.1f} uV"
    assert plan.switching_margin > 1e-3, "this pulse needs a large correction, so switching moves the gate a lot"
    assert for_awg(square(), Line(cable=Cable(attenuation_dB=13)), channel=1).switching_margin == 0, "no tee"


def test_summary_and_time_to_start():
    plan = for_awg(square(dc_shift=True), LINE, channel=1, name="square")
    assert plan.summary() == ("'square', AWG channel 1 -> the gate: V_g to V_g + 5 mV, period 100 us, dc_shift on; "
                              "AWG 11.42 mVpp at 2.5 GSa/s"), plan.summary()
    assert abs(plan.seconds_to_start - (0.1 + 0.5e-6 * 250_000 + 10 * TAU)) < 1e-12
    sine = for_awg(FGen(shape="sine", frequency=100e3, vpp=2e-3), LINE, channel=1, name="sine")
    assert sine.summary() == "'sine', AWG channel 1 -> the gate: sine 100 kHz, V_g - 1 mV to V_g + 1 mV; AWG 4.467 mVpp " \
                             "(function generator)", sine.summary()


def test_warnings():
    """Capped compensation (a period 1000 x tau); a pulse too small for the AWG's resolution."""
    capped = for_awg(square(high=1e-3, t_low=0.5e-3, t_high=0.5e-3), Line(tee_tau=1e-6, open_end=False), channel=1)
    assert capped.ok and any("compensation was capped" in w for w in capped.warnings), capped.warnings
    tiny = for_awg(square(high=0.03e-3), LINE, channel=1)             # one AWG step is 0.68 uV at the gate
    assert tiny.ok and len(tiny.warnings) == 1 and "steps of 2.3 % of the pulse" in tiny.warnings[0], tiny.warnings


def test_function_generator():
    """The AWG amplitude comes from the line's gain at that frequency; a slow square gets a warning."""
    sine = for_awg(FGen(shape="sine", frequency=100e3, vpp=2e-3), LINE, channel=1)
    assert sine.ok and sine.mode == "fgen" and sine.warnings == [] and sine.awg_wave is None
    assert abs(sine.amplitude_vpp - 2e-3 / LINE.gain) < 1e-8 and (sine.gate_low, sine.gate_high) == (-1e-3, 1e-3)
    rolled_off = Line(cable=Cable(attenuation_dB=13, f_3dB=300e6), tee_tau=TAU)
    fast = for_awg(FGen(shape="sine", frequency=300e6, vpp=2e-3), rolled_off, channel=1)
    assert abs(fast.amplitude_vpp - np.sqrt(2) * 2e-3 / LINE.gain) < 1e-8, "3 dB down at f_3dB: sqrt(2) x more"
    slow = for_awg(FGen(shape="square", frequency=30e3, vpp=2e-3), LINE, channel=1)
    assert slow.ok and len(slow.warnings) == 1 and "tilt by about 1.5 %" in slow.warnings[0], slow.warnings
    assert for_awg(FGen(shape="square", frequency=100e3, vpp=2e-3), LINE, channel=1).warnings == []
    big = for_awg(FGen(shape="sine", frequency=100e3, vpp=0.5), LINE, channel=1)
    assert len(big.problems) == 1 and "more than its 0.75 Vpp" in big.problems[0]


def test_on_awg():
    plan = for_awg(OnAWG(waveform="mine"), LINE, channel=1)
    assert plan.ok and plan.mode == "on_awg" and "gate limits can't be checked" in plan.warnings[0]
    assert plan.gate_problems([0.0], (-6.0, 6.0)) == []


def test_describe():
    plan = for_awg(square(marker_on="high", dc_shift=True), LINE, channel=1, name="square")
    text = plan.describe()
    print("   " + text.replace("\n", "\n   "))
    for expected in ("Pulse 'square' on AWG channel 1 (AWG mode: uploaded as a waveform)",
                     "Line: cable 13 dB, flat; open end (x2); bias tee tau = 1.1 ms. Gain to the gate 0.4477 V/V",
                     "compensated for the bias tee", "Channel amplitude 0.025 Vpp (at most 0.75); uploaded: 1 period",
                     "Marker 1: rises at 50 us, falls at 100 us"):
        assert expected in text, f"{expected!r} not in:\n{text}"


def test_awg_lines():
    """main.py's awg_lines is valid; mistakes are all listed at once, each with its channel."""
    import main
    lines = read_awg_lines(main.awg_lines)
    assert set(lines) == {1} and lines[1].gate == "V_g" and isinstance(lines[1], Line)
    try:
        read_awg_lines({5: {"gate": "V_g"},
                        2: {"gate": "V_x", "cable": {"attenuaton_dB": 13}},
                        3: "V_g",
                        4: {"gate": "V_g", "cable": {"file": "no_such_file.csv"}}})
    except ValueError as e:
        message = str(e)
    else:
        raise AssertionError("mistakes in awg_lines were accepted")
    for expected in ("there is no channel 5", "channel 2: gate: Input should be 'V_g'",
                     "channel 2: cable.attenuaton_dB: Extra inputs are not permitted",
                     "channel 3: write it as a dict", "channel 4: cable: Cable file not found"):
        assert expected in message, f"{expected!r} not in:\n{message}"
    refused(lambda: for_awg("square", LINE, channel=1), "Not a pulse shape", error=TypeError)


if __name__ == "__main__":
    run_tests(globals())
