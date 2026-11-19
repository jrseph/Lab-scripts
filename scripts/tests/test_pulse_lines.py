"""
Tests for pulses/lines.py (what the gate sees, and the bias-tee compensation). No instruments needed.

Run from the scripts folder:      python tests/test_pulse_lines.py
(pytest also finds these tests, if it is installed.)

How the compensation is checked: against `tee_sim` and `rc_sim` below, step-by-step simulations of the
capacitor and resistor of a bias tee and of a low-pass. They share no maths with lines.py (which works
with Fourier transforms), so agreement between the two is real evidence. One test also checks that
lines.py gives the same waveform as broadbean's own compensation function: re-run it after updating
broadbean. A measured cable is checked with a Bode file of a cable whose response is known.
"""

import os
import tempfile

import numpy as np

import helpers  # noqa: F401  (sets up the import path)
from helpers import refused, run_tests

from pulses.lines import Cable, Line, _minimum_phase, load_gain_table  # noqa: E402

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


def rc_sim(wave, tau):
    """What comes out of a resistor + capacitor low-pass when `wave` is played in a loop (settled)."""
    a = np.exp(-1 / (SR * tau))
    y, out = 0.0, np.empty(wave.size)
    for _ in range(3):
        for i, x in enumerate(wave):
            y = a * y + (1 - a) * x
            out[i] = y
    return out


def square(height, t_on, t_off):
    wave = np.zeros(int(round((t_on + t_off) * SR)))
    wave[:int(round(t_on * SR))] = height
    return wave


def write_bode_file(path, freqs, gain_db, extra_rows=()):
    """A file like the Bode-plot scripts save; the phase column is deliberately meaningless."""
    phase = np.random.default_rng(0).uniform(-180, 180, len(freqs))
    with open(path, "w") as file:
        file.write("freq_hz,vpp_ref,vpp_dut,gain_db,phase_deg\n")
        for f, g, p in zip(freqs, gain_db, phase):
            file.write(f"{f:.17g},0.1,{0.1 * 10 ** (g / 20):.17g},{g:.17g},{p:.17g}\n")
        for row in extra_rows:
            file.write(row + "\n")


TEE = Line(tee_tau=TAU, open_end=False)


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
    line = Line(cable=Cable(attenuation_dB=13), tee_tau=TAU)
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
    line = Line(cable=Cable(attenuation_dB=13), tee_tau=TAU)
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
    wrong = Line(tee_tau=TAU * 1.02, open_end=False)
    tilt = {}
    for t_on in (100e-6, 1e-3, 5e-3, 20e-3):
        c = wrong.compensate(square(A, t_on, t_on), SR)
        top = (tee_sim(c.awg_wave, TAU) + c.dc_shift)[:int(round(t_on * SR))]
        tilt[t_on] = np.ptp(top) / A
    assert max(tilt.values()) < 0.021, tilt
    assert tilt[100e-6] < 0.002, "short pulses should barely notice"


def test_boost_cap_for_very_long_periods():
    """A 1 s period: undoing the tee at 1 Hz needs a boost of 145 x. Capped at 100, the error left is reported."""
    sr = 1e4
    wave = np.zeros(10000)
    wave[:5000] = A
    capped = Line(tee_tau=TAU, open_end=False).compensate(wave, sr)
    exact = Line(tee_tau=TAU, open_end=False, max_boost=1000).compensate(wave, sr)
    assert capped.capped == 2 and capped.max_error > 0.1 * A, (capped.capped, capped.max_error / A)
    assert exact.capped == 0 and exact.max_error < 1e-9 * A
    assert np.max(np.abs(capped.awg_wave)) < np.max(np.abs(exact.awg_wave))


def test_line_without_a_tee_passes_the_average():
    """No bias tee: nothing is removed, so there is no DC shift and the AWG plays pulse / gain."""
    line = Line(cable=Cable(attenuation_dB=6), open_end=False)
    wave = square(A, 1e-3, 1e-3)
    c = line.compensate(wave, SR)
    assert c.dc_shift == 0 and np.allclose(c.awg_wave, wave / line.gain)


def test_a_cable_roll_off_is_predicted_not_compensated():
    """f_3dB: the AWG plays the pulse as asked; the gate sees its edges rounded like a low-pass of
    tau = 1/(2 pi f_3dB): 10-90 % in ln(9) tau, nothing before the edge, settled soon after."""
    sr, fc = 1e9, 50e6
    tau_c = 1 / (2 * np.pi * fc)
    wave = np.zeros(4000)
    wave[1000:3000] = A
    c = Line(cable=Cable(f_3dB=fc), open_end=False).compensate(wave, sr)
    assert np.allclose(c.awg_wave, wave, rtol=0, atol=1e-15), "the cable's shape must not be compensated"
    edge = c.predicted[1000:1100] / A
    rise = (np.argmax(edge >= 0.9) - np.argmax(edge >= 0.1)) / sr
    assert abs(rise - np.log(9) * tau_c) <= 1 / sr, f"10-90 % rise {rise * 1e9:.2f} ns, not {np.log(9) * tau_c * 1e9:.2f}"
    assert np.max(np.abs(c.predicted[:1000])) < 1e-3 * A, "something arrived before the edge"
    assert np.max(np.abs(c.predicted[1100:3000] / A - 1)) < 1e-3, "not settled 100 ns after the edge"
    assert c.max_error < 1e-9 * A


def test_the_tee_is_still_undone_behind_a_slow_cable():
    """Tee + attenuation + a roll-off slow enough to see at 1 MSa/s (8 us): once the cable's edge has
    settled, the tops are flat, in the step-by-step simulation and in `predicted`."""
    tau_c = 8e-6
    line = Line(cable=Cable(attenuation_dB=6, f_3dB=1 / (2 * np.pi * tau_c)), tee_tau=TAU)
    wave = square(A, 1e-3, 1e-3)
    c = line.compensate(wave, SR)
    assert c.capped == 0 and c.max_error < 1e-9 * A
    gate = tee_sim(rc_sim(c.awg_wave, tau_c), TAU, gain=line.gain) + c.dc_shift
    settled = np.r_[100:1000, 1100:2000]              # from 100 us (12 cable time constants) after each edge
    assert np.max(np.abs(gate[settled] - wave[settled])) < TOL * A
    assert np.max(np.abs(c.predicted[settled] - wave[settled])) < TOL * A


def test_minimum_phase_is_exact_for_an_echo():
    """An echo weaker than the direct signal (30 %, 20 ns later) is rebuilt exactly from the gain alone."""
    h = np.zeros(4096)
    h[0], h[20] = 1.0, 0.3
    rebuilt = np.real(np.fft.ifft(_minimum_phase(np.abs(np.fft.fft(h)))))
    assert np.max(np.abs(rebuilt - h)) < 1e-9


def test_a_measured_cable_file():
    """A Bode file of a known cable (13 dB and one pole at 50 MHz), in two parts that overlap, with a row
    the scope had no reading for and a meaningless phase: the same as Cable(attenuation_dB=13, f_3dB=50e6)."""
    fc = 50e6
    freqs = np.logspace(6, 9, 301)                           # 1 MHz to 1 GHz, 100 points per decade
    gain_db = -13 - 10 * np.log10(1 + (freqs / fc) ** 2)
    folder = tempfile.mkdtemp()
    low, high = os.path.join(folder, "low.csv"), os.path.join(folder, "high.csv")
    write_bode_file(low, freqs[:101], gain_db[:101], extra_rows=["5e7,9.91e37,0.01,-3.0,0"])
    write_bode_file(high, freqs[100:], gain_db[100:])        # 10 MHz is in both files
    table_f, _ = load_gain_table([low, high])
    assert table_f.size == 301, "the no-reading row is dropped and the repeated frequency appears once"
    measured, model = Cable(file=[low, high]), Cable(attenuation_dB=13, f_3dB=fc)
    assert abs(20 * np.log10(measured.gain) + 13) < 0.01
    for sr in (500e6, 1e9):
        a, b = measured.response(1 << 14, sr), model.response(1 << 14, sr)
        assert np.max(np.abs(a - b)) < 1e-3 * model.gain, f"{sr:g} Sa/s: {np.max(np.abs(a - b)) / model.gain:.2g}"


def test_the_edge_of_a_cable():
    """A one-pole cable: 10-90 % in ln(9) tau, no overshoot, within 1 % after ln(100) tau. A flat one: None."""
    fc = 300e6
    tau_c = 1 / (2 * np.pi * fc)
    edge = Cable(attenuation_dB=13, f_3dB=fc).edge()
    assert abs(edge.rise_time / (np.log(9) * tau_c) - 1) < 0.01, f"{edge.rise_time * 1e9:.3f} ns"
    assert edge.overshoot < 1e-3 and abs(edge.settled - np.log(100) * tau_c) < 0.2 * tau_c
    assert np.max(np.abs(edge.response[edge.times < 0])) < 1e-3, "nothing arrives before the step"
    assert Cable(attenuation_dB=13).edge() is None


def test_cable_mistakes_are_refused():
    folder = tempfile.mkdtemp()
    good = os.path.join(folder, "good.csv")
    write_bode_file(good, [1e6, 1e7], [-13.0, -13.1])
    refused(lambda: Cable(file=good, attenuation_dB=13), "not both")
    refused(lambda: Cable(file=os.path.join(folder, "missing.csv")), "not found")
    wrong = os.path.join(folder, "wrong.csv")
    with open(wrong, "w") as file:
        file.write("frequency,gain\n1e6,-13\n2e6,-13\n")
    refused(lambda: Cable(file=wrong), "needs the columns freq_hz and gain_db")
    refused(lambda: Cable(attenuaton_dB=13), "attenuaton_dB")
    refused(lambda: Line(tee_tau=0), "greater than 0")


if __name__ == "__main__":
    run_tests(globals())
