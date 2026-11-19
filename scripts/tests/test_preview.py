"""
Tests for the pulse preview (pulses/preview.py and preview_pulse.py). No instruments, and no window.

Run from the scripts folder:      python tests/test_preview.py

Checked:
  - the curves: what should arrive, what is predicted, what would arrive without compensation, the AWG's;
  - the explanation goes through the chain with the numbers (sag, correction, line, DC shift, AWG, edges);
  - pictures are drawn and saved for each kind of shape that has one; OnAWG and a broken pulse say why not;
  - long curves are thinned for drawing without losing their peaks;
  - preview_pulse.py lists main.py's pulses, saves a picture of one, and refuses an unknown name.
"""

import contextlib
import io
import os
import tempfile

import matplotlib
matplotlib.use("Agg")             # no window

import numpy as np  # noqa: E402

import helpers  # noqa: F401,E402  (sets up the import path)
from helpers import refused, run_tests  # noqa: E402

from pulses.for_awg import for_awg  # noqa: E402
from pulses.lines import Cable, Line  # noqa: E402
from pulses.preview import _thin, draw, traces_for, why  # noqa: E402
from pulses.shapes import FGen, OnAWG, ThreeLevel, TwoLevel  # noqa: E402

TAU = 1.1e-3
LINE = Line(cable=Cable(attenuation_dB=13), tee_tau=TAU)
ROUNDED = Line(cable=Cable(attenuation_dB=13, f_3dB=300e6), tee_tau=TAU)
ELZERMAN = ThreeLevel(empty=(0.0, 1e-3), load=(8e-3, 2e-3), read=(4e-3, 1e-3), marker_on="read", sample_rate=1e6)


def test_the_curves():
    """dc_shift off: the pulse should arrive centred on V_g; a flat cable delivers exactly that."""
    plan = for_awg(ELZERMAN, LINE, channel=1)
    traces = traces_for(plan)
    centred = plan.pattern.gate_wave - np.mean(plan.pattern.gate_wave)
    assert np.allclose(traces.target, centred, rtol=0, atol=1e-15)
    assert np.max(np.abs(traces.predicted - traces.target)) < 1e-9
    sag = np.max(np.abs(traces.uncompensated - traces.target))
    assert 0.3 * 8e-3 < sag < 0.5 * 8e-3, f"without compensation the 2 ms step should sag: {sag * 1e3:.2f} mV"
    assert np.allclose(traces.awg_plain, traces.target / LINE.gain, rtol=0, atol=1e-15)
    assert np.array_equal(traces.awg, plan.compensated.awg_wave) and traces.marker1.sum() == 1000


def test_the_explanation():
    text = "\n".join(why(for_awg(ELZERMAN, ROUNDED, channel=1)))
    print("   " + text.replace("\n", "\n   "))
    for expected in ("Over the longest step ('load', 2 ms) it would sag 84 % of the way to the average",
                     "So the AWG adds a correction that cancels the sag",
                     "So the gate sees 0.448 x what the AWG plays, and the AWG plays 2.23 x the gate voltage",
                     "dc_shift off: the average (5 mV) doesn't arrive", "of its 0.75 Vpp",
                     "Edges: through the cable a step rises 10-90 % in 1.1"):
        assert expected in text, f"{expected!r} not in the explanation"
    exact = "\n".join(why(for_awg(ELZERMAN, LINE, channel=1)))
    assert "to better than 0.01 % of the pulse" in exact and "no rounding is predicted" in exact


def test_pictures_are_drawn_and_saved():
    folder = tempfile.mkdtemp()
    square = TwoLevel(low=0.0, high=5e-3, t_low=50e-6, t_high=50e-6, sample_rate=100e6)
    for name, shape, line in (("elzerman", ELZERMAN, LINE), ("square", square, ROUNDED),
                              ("fgen", FGen(shape="square", frequency=30e3, vpp=2e-3), ROUNDED)):
        figure = draw(for_awg(shape, line, channel=1, name=name))
        titles = [ax.get_title(loc="left") for ax in figure.axes]
        assert titles == ["At the gate", "The AWG plays (into 50 ohm)", "One edge, zoomed: a step through the cable",
                          "Why"], titles
        path = os.path.join(folder, f"{name}.png")
        figure.savefig(path, dpi=60)
        assert os.path.getsize(path) > 10_000, name
    refused(lambda: draw(for_awg(OnAWG(waveform="w"), LINE, channel=1)), "Nothing to draw")
    too_slow = for_awg(TwoLevel(low=0.0, high=5e-3, t_low=1e-3, t_high=1e-3, sample_rate=1e3), LINE, channel=1)
    refused(lambda: draw(too_slow), "Nothing to draw: Sample rate")


def test_thinning_keeps_the_peaks():
    y = np.zeros(1_000_000)
    y[123_457], y[765_432] = 1.0, -1.0
    _, kept = _thin(np.arange(y.size, dtype=float), y)
    assert kept.size <= 40_000 and kept.max() == 1.0 and kept.min() == -1.0


def test_the_preview_script():
    import preview_pulse
    shown = io.StringIO()
    with contextlib.redirect_stdout(shown):
        assert preview_pulse.run([]) == 0
        assert preview_pulse.run(["no_such_pulse"]) == 1
    assert "Pulses in main.py: " in shown.getvalue() and "elzerman" in shown.getvalue()
    assert "There is no pulse called 'no_such_pulse'" in shown.getvalue()
    path = os.path.join(tempfile.mkdtemp(), "square.png")
    with contextlib.redirect_stdout(io.StringIO()):
        assert preview_pulse.run(["square", "--save", path, "--no-window"]) == 0
    assert os.path.getsize(path) > 10_000


def test_the_preview_with_a_setting_changed():
    """--set: one value of a sweep, with the same names as pulse.<setting>; mistakes are refused with the reason."""
    import preview_pulse
    shown = io.StringIO()
    with contextlib.redirect_stdout(shown):
        assert preview_pulse.run(["square", "--set", "high=8e-3", "--set", "pulse.t_high=1e-4", "--no-window"]) == 0
    assert "Pulse 'square with high = 8 mV, t_high = 100 us'" in shown.getvalue(), shown.getvalue()[:300]
    assert "high  8 mV" in shown.getvalue() and "100 us" in shown.getvalue(), shown.getvalue()
    for wrong, expected in ((["--set", "hihg=1e-3"], "has no setting 'hihg'"),
                            (["--set", "high"], "write it as setting=value"),
                            (["--set", "t_high=0"], "pulse.t_high = 0 s: Input should be greater than 0")):
        shown = io.StringIO()
        with contextlib.redirect_stdout(shown):
            assert preview_pulse.run(["square", *wrong, "--no-window"]) == 1
        assert expected in shown.getvalue(), shown.getvalue()


if __name__ == "__main__":
    run_tests(globals())
