"""
Tests for pulses/lines.py (bias-tee compensation). No instruments needed.

Run from the scripts folder:      python tests/test_pulse_lines.py
(pytest also finds these tests, if it is installed.)

How the compensation is checked: against `tee_sim` below, a step-by-step simulation of the capacitor
and resistor of a bias tee. It shares no maths with lines.py (which works with Fourier transforms),
so agreement between the two is real evidence. One test also checks that lines.py gives the same
waveform as broadbean's own compensation function: re-run it after updating broadbean.
"""

import os
import sys

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))   # the scripts folder

from pulses.lines import Line, Stage  # noqa: E402

TAU = 1.1e-3   # s, QBoard bias tee: 50 kOhm x 22 nF
SR = 1e6       # Sa/s
A = 5e-3       # V, pulse height at the gate
TOL = 3e-3     # 0.3 % of the pulse height (the simulation and lines.py treat the samples slightly differently)


def tee_sim(awg_wave, tau, gain=1.0):
    """What comes out of a capacitor + resistor high-pass when `awg_wave` is played in a loop (settled)."""
    periods = max(3, int(np.ceil(20 * tau * SR / awg_wave.size)) + 1)   # 20 time constants to settle
    a = np.exp(-1 / (SR * tau))
    y, prev, out = 0.0, awg_wave[-1], np.empty(awg_wave.size)
    for _ in range(periods):
        for i, x in enumerate(awg_wave):
            y = a * y + (x - prev)
            prev = x
            out[i] = y
    return gain * out


def square(height, t_on, t_off):
    wave = np.zeros(int(round((t_on + t_off) * SR)))
    wave[:int(round(t_on * SR))] = height
    return wave


TEE = Line.with_bias_tee(TAU, open_end=False)


def test_uncompensated_pulse_sags_as_expected():
    """Without compensation a 1 ms pulse loses 1 - exp(-1/1.1) = 59.7 % of its height; at_gate() agrees."""
    wave = square(A, 1e-3, 1e-3)
    sim = tee_sim(wave, TAU)
    sag = 1 - sim[999] / sim[0]
    assert abs(sag - (1 - np.exp(-1e-3 / TAU))) < 2e-3, f"sag {sag:.4f}"
    assert np.max(np.abs(TEE.at_gate(wave, SR) - sim)) < TOL * A


def test_compensated_pulses_arrive_flat():
    """Compensated pulses of 0.1 to 5 ms, played through the simulated tee, arrive within 0.3 %."""
    for t_on, t_off in ((100e-6, 100e-6), (1e-3, 1e-3), (5e-3, 5e-3), (5e-3, 45e-3)):
        wave = square(A, t_on, t_off)
        c = TEE.compensate(wave, SR)
        gate = tee_sim(c.awg_wave, TAU) + c.dc_shift
        top = gate[:int(round(t_on * SR))]
        assert np.max(np.abs(gate - wave)) < TOL * A, f"{t_on} s on / {t_off} s off: wrong shape"
        assert np.ptp(top) < TOL * A, f"{t_on} s on / {t_off} s off: top not flat"
        assert c.capped == 0 and c.max_error < 1e-9 * A
        assert abs(c.dc_shift - wave.mean()) < 1e-15, "the DC shift must be the average of the waveform"


def test_awg_amplitude_matches_hand_calculation():
    """A square wave of half-period T needs (1 + T / (2 tau)) times the pulse height: 3.27 x for 5 ms."""
    c = TEE.compensate(square(A, 5e-3, 5e-3), SR)
    assert abs(c.awg_vpp / A - (1 + 5e-3 / (2 * TAU))) < 0.02, f"{c.awg_vpp / A:.3f} x"


def test_attenuation_and_open_end():
    """13 dB into an open-ended gate: gain 2 x 10^(-13/20) = 0.448, and the pulse still arrives right."""
    line = Line.with_bias_tee(TAU, attenuation_dB=13)
    assert abs(line.gain - 2 * 10 ** (-13 / 20)) < 1e-12
    wave = square(A, 1e-3, 1e-3)
    c = line.compensate(wave, SR)
    gate = tee_sim(c.awg_wave, TAU, gain=line.gain) + c.dc_shift
    assert np.max(np.abs(gate - wave)) < TOL * A


def test_same_as_broadbean():
    """Identical to broadbean's applyInverseRCFilter, which keeps the average in the waveform (ours returns
    it as dc_shift). broadbean's "f_cut" is 1 / tau."""
    from broadbean.ripasso import applyInverseRCFilter
    wave = square(A, 1e-3, 1e-3)
    theirs = applyInverseRCFilter(wave, SR, "HP", f_cut=1 / TAU, order=1, DCgain=1)
    ours = TEE.compensate(wave, SR)
    assert np.allclose(theirs - wave.mean(), ours.awg_wave, rtol=0, atol=1e-12)


def test_awg_range_check():
    """A waveform the AWG can't play is refused with the reason; one that fits is accepted."""
    line = Line.with_bias_tee(TAU, attenuation_dB=13)
    line.compensate(square(10e-3, 5e-3, 5e-3), SR).check_fits(0.75)        # 73 mVpp: fine
    line.compensate(square(10e-3, 50e-3, 50e-3), SR).check_fits(0.75)      # 530 mVpp: fine
    try:
        line.compensate(square(10e-3, 100e-3, 100e-3), SR).check_fits(0.75)
    except ValueError as e:
        assert "more than the 0.75 Vpp" in str(e) and "Why:" in str(e)
    else:
        raise AssertionError("a waveform needing more than 0.75 Vpp was accepted")


def test_wrong_tau_tilts_by_at_most_the_same_fraction():
    """tau wrong by 2 %: the flat top tilts by no more than ~2 % of the pulse, however long the pulse."""
    wrong = Line.with_bias_tee(TAU * 1.02, open_end=False)
    tilt = {}
    for t_on in (100e-6, 1e-3, 5e-3, 20e-3):
        c = wrong.compensate(square(A, t_on, t_on), SR)
        top = (tee_sim(c.awg_wave, TAU) + c.dc_shift)[:int(round(t_on * SR))]
        tilt[t_on] = np.ptp(top) / A
    assert max(tilt.values()) < 0.021, tilt
    assert tilt[100e-6] < 0.002, "short pulses should barely notice"


def test_low_pass_stage_and_boost_cap():
    """A tee plus a low-pass is undone exactly; if the cap is reached, that is reported with the error left."""
    stages = [Stage(kind="HP", tau=TAU), Stage(kind="LP", tau=2e-6)]
    wave = square(A, 1e-3, 1e-3)
    exact = Line(open_end=False, stages=stages).compensate(wave, SR)
    assert exact.capped == 0 and exact.max_error < 1e-9 * A
    capped = Line(open_end=False, stages=stages, max_boost=3).compensate(wave, SR)
    assert capped.capped > 0 and capped.max_error > 1e-3 * A
    assert np.max(np.abs(capped.awg_wave)) < np.max(np.abs(exact.awg_wave))


def test_line_without_a_tee_passes_the_average():
    """No bias tee: nothing is removed, so there is no DC shift and the AWG plays pulse / gain."""
    line = Line(attenuation_dB=6, open_end=False)
    wave = square(A, 1e-3, 1e-3)
    c = line.compensate(wave, SR)
    assert c.dc_shift == 0 and np.allclose(c.awg_wave, wave / line.gain)


if __name__ == "__main__":
    tests = [(n, f) for n, f in sorted(globals().items()) if n.startswith("test_") and callable(f)]
    failed = 0
    for name, fn in tests:
        try:
            fn()
            print(f"[PASS] {name}")
        except AssertionError as e:
            failed += 1
            print(f"[FAIL] {name}: {e}")
    print(f"\n{len(tests) - failed}/{len(tests)} passed")
    sys.exit(1 if failed else 0)
