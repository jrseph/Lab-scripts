"""
Tests for pulses/shapes.py: the pulse shapes, before any line or AWG. No instruments needed.

Run from the scripts folder:      python tests/test_pulse_shapes.py

Checked:
  - TwoLevel, ThreeLevel and Levels give the samples expected, step by step and in order; ramps too;
  - durations are rounded to whole samples and shown as played; under 20 samples, a warning; under half
    a sample, refused; a very large pattern gets a warning;
  - markers: high during the named step, rising early by the lead (wrapping round on the first step);
  - Samples from an array, a .npy file, a .csv file and a broadbean element;
  - FGen's frequency range, OnAWG; mistakes (misspelt settings, repeated names...) are refused with a reason;
  - any shape can be made again from its plain settings (for saved settings or a future GUI form).
"""

import os
import tempfile

import numpy as np

import helpers  # noqa: F401  (sets up the import path)
from helpers import refused, run_tests

import pulses.shapes as shapes  # noqa: E402
from pulses.shapes import FGen, Levels, OnAWG, Pulse, Samples, ThreeLevel, TwoLevel  # noqa: E402

SR = 1e6   # Sa/s: one sample every 1 us, so a duration in us is its number of samples


def test_two_level():
    """Low first, then high, each for its whole duration; one period is the two together."""
    p = TwoLevel(low=-1e-3, high=5e-3, t_low=50e-6, t_high=30e-6, sample_rate=SR).build()
    assert p.samples == 80 and abs(p.period - 80e-6) < 1e-15
    assert np.all(p.gate_wave[:50] == -1e-3) and np.all(p.gate_wave[50:] == 5e-3)
    assert [(s.name, s.first, s.samples) for s in p.segments] == [("low", 0, 50), ("high", 50, 30)]
    assert p.warnings == [] and not p.marker1.any() and not p.marker2.any()


def test_three_level_is_levels():
    """ThreeLevel is Levels with three steps called empty, load and read."""
    three = ThreeLevel(empty=(0.0, 100e-6), load=(8e-3, 200e-6), read=(4e-3, 100e-6), sample_rate=SR)
    same = Levels(steps=[("empty", 0.0, 100e-6), ("load", 8e-3, 200e-6), ("read", 4e-3, 100e-6)],
                  sample_rate=SR)
    assert three.as_levels().steps == same.steps
    assert np.array_equal(three.build().gate_wave, same.build().gate_wave)


def test_ramps():
    """A ramp goes from start to stop over its duration; the next step starts where it ends."""
    p = Levels(steps=[("up", "ramp", 0.0, 5e-3, 50e-6), ("top", 5e-3, 50e-6),
                      ("down", "ramp", 5e-3, 0.0, 50e-6), ("rest", 0.0, 50e-6)], sample_rate=SR).build()
    up, top, down = p.gate_wave[:50], p.gate_wave[50:100], p.gate_wave[100:150]
    assert np.allclose(up, np.linspace(0, 5e-3, 50, endpoint=False), rtol=0, atol=1e-15)
    assert np.all(np.diff(up) > 0) and np.all(top == 5e-3)
    assert np.allclose(down, np.linspace(5e-3, 0, 50, endpoint=False), rtol=0, atol=1e-15)
    assert "0 V -> 5 mV" in p.describe(), p.describe()


def test_durations_are_rounded_to_whole_samples():
    """Shown as played, with what was asked for; under 20 samples: a warning; under half a sample: refused."""
    p = Levels(steps=[("short", 1e-3, 10.4e-6), ("long", 0.0, 100e-6)], sample_rate=SR).build()
    assert [s.samples for s in p.segments] == [10, 100]
    assert abs(p.segments[0].duration - 10e-6) < 1e-15 and p.segments[0].asked == 10.4e-6
    assert len(p.warnings) == 1 and "Step 'short' is only 10 samples" in p.warnings[0], p.warnings
    text = p.describe()
    print("   " + text.replace("\n", "\n   "))
    assert "10 us (asked 10.4 us)" in text and "WARNING  Step 'short'" in text, text
    refused(lambda: Levels(steps=[("tiny", 1e-3, 0.4e-6), ("rest", 0.0, 10e-6)], sample_rate=SR).build(),
            "Shorter than half a sample")


def test_a_large_pattern_gets_a_warning():
    original = shapes.LARGE_PATTERN
    shapes.LARGE_PATTERN = 1000          # instead of making 10 million samples
    try:
        p = TwoLevel(low=0.0, high=1e-3, t_low=1e-3, t_high=1e-3, sample_rate=SR).build()
    finally:
        shapes.LARGE_PATTERN = original
    assert len(p.warnings) == 1 and "2,000 samples" in p.warnings[0], p.warnings


def test_marker_on_a_step_with_a_lead():
    """High during the named step, from `lead` before it; marker 2 independently."""
    p = ThreeLevel(empty=(0.0, 100e-6), load=(8e-3, 200e-6), read=(4e-3, 100e-6),
                   marker_on="read", marker_lead=10e-6, marker2_on="load", sample_rate=SR).build()
    assert np.array_equal(np.flatnonzero(p.marker1), np.arange(290, 400))
    assert np.array_equal(np.flatnonzero(p.marker2), np.arange(100, 300))
    assert set(np.unique(p.marker1)) == {0.0, 1.0}
    text = p.describe()
    print("   " + text.replace("\n", "\n   "))
    assert "Marker 1: rises at 290 us, falls at 400 us" in text, text
    assert "Marker 2: rises at 100 us, falls at 300 us" in text, text


def test_a_lead_on_the_first_step_wraps_round():
    """The marker rises at the end of the period before."""
    p = TwoLevel(low=0.0, high=5e-3, t_low=50e-6, t_high=50e-6, marker_on="low", marker_lead=5e-6,
                 sample_rate=SR).build()
    assert np.array_equal(np.flatnonzero(p.marker1), np.r_[0:50, 95:100])
    assert "rises at 95 us, falls at 50 us (in the next period)" in p.describe(), p.describe()


def test_marker_mistakes_are_refused():
    refused(lambda: TwoLevel(low=0.0, high=1e-3, t_low=10e-6, t_high=10e-6, marker_on="read", sample_rate=SR),
            "there is no step called 'read'. The steps are: low, high")
    refused(lambda: Levels(steps=[("a", 0.0, 50e-6), ("b", 1e-3, 50e-6)], marker_on="b", marker_lead=50e-6,
                           sample_rate=SR).build(), "the marker would never go low")


def test_other_mistakes_are_refused():
    """Misspelt settings, repeated names, malformed steps and impossible values: refused, with the reason."""
    refused(lambda: TwoLevel(low=0.0, high=1e-3, t_low=10e-6, t_hihg=10e-6, sample_rate=SR), "t_hihg")
    refused(lambda: Levels(steps=[("a", 0.0, 10e-6), ("a", 1e-3, 10e-6)], sample_rate=SR), "repeated: a")
    refused(lambda: Levels(steps=[("a", 0.0, 10e-6, 10e-6)], sample_rate=SR), "is not a step")
    refused(lambda: Levels(steps=[("a", 0.0, -10e-6)], sample_rate=SR), "greater than 0")
    refused(lambda: Levels(steps=[("a", float("nan"), 10e-6)], sample_rate=SR), "finite number")
    refused(lambda: Levels(steps=[], sample_rate=SR), "at least 1 item")
    refused(lambda: ThreeLevel(empty=(0.0, 10e-6), load=(1e-3, 0.0), read=(0.0, 10e-6), sample_rate=SR),
            "load: the duration")
    refused(lambda: TwoLevel(low=0.0, high=1e-3, t_low=10e-6, t_high=10e-6, sample_rate=0), "greater than 0")


def test_samples_from_an_array_and_from_files():
    volts = 1e-3 * np.sin(np.linspace(0, 2 * np.pi, 100, endpoint=False))
    marker = (np.arange(100) < 10).astype(int)
    p = Samples(volts=list(volts), sample_rate=SR, marker1=marker).build()
    assert np.array_equal(p.gate_wave, volts) and np.array_equal(p.marker1, marker) and not p.marker2.any()
    assert "Your samples (an array): from -1 mV to 1 mV" in p.describe(), p.describe()
    folder = tempfile.mkdtemp()
    np.save(os.path.join(folder, "wave.npy"), volts)
    np.savetxt(os.path.join(folder, "wave.csv"), volts, delimiter=",", header="volts at the gate")
    for name in ("wave.npy", "wave.csv"):
        s = Samples.from_file(os.path.join(folder, name), sample_rate=SR)
        assert np.allclose(s.volts, volts, rtol=0, atol=1e-15) and name in s.source, name
    refused(lambda: Samples(volts=volts, sample_rate=SR, marker1=marker[:50]), "one per sample")
    refused(lambda: Samples(volts=volts, sample_rate=SR, marker2=2 * marker), "0s and 1s")
    refused(lambda: Samples(volts=np.ones((100, 2)), sample_rate=SR), "one column")
    refused(lambda: Samples(volts=[0.0, np.inf], sample_rate=SR), "NaN or infinite")


def test_samples_from_broadbean():
    """A broadbean element gives the same samples and marker as the equivalent TwoLevel."""
    import broadbean as bb
    blueprint = bb.BluePrint()
    blueprint.setSR(SR)
    blueprint.insertSegment(0, bb.PulseAtoms.ramp, (0, 0), name="low", dur=100e-6)
    blueprint.insertSegment(1, bb.PulseAtoms.ramp, (5e-3, 5e-3), name="high", dur=50e-6)
    blueprint.marker1 = [(100e-6, 50e-6)]
    element = bb.Element()
    element.addBluePrint(1, blueprint)
    p = Samples.from_broadbean(element).build()
    same = TwoLevel(low=0.0, high=5e-3, t_low=100e-6, t_high=50e-6, marker_on="high", sample_rate=SR).build()
    assert p.sample_rate == SR and np.array_equal(p.gate_wave, same.gate_wave)
    assert np.array_equal(p.marker1, same.marker1) and not p.marker2.any()
    refused(lambda: Samples.from_broadbean(element, channel=2), "no channel 2")


def test_fgen_and_on_awg():
    FGen(shape="sine", frequency=100e3, vpp=2e-3)
    refused(lambda: FGen(shape="sine", frequency=10e3, vpp=2e-3), "from 25 kHz to 2.5 GHz, not 10000 Hz")
    refused(lambda: FGen(shape="triangle", frequency=2e9, vpp=2e-3), "to 1.25 GHz, not 2000000000 Hz")
    # The limits themselves are allowed, also when a value is off them only by rounding (np.logspace from 25 kHz)
    assert FGen(shape="sine", frequency=25e3, vpp=2e-3).frequency == 25e3
    assert FGen(shape="sine", frequency=np.logspace(np.log10(25e3), 5, 4)[0], vpp=2e-3).frequency == 25e3
    assert FGen(shape="triangle", frequency=1.25e9 * (1 + 1e-12), vpp=2e-3).frequency == 1.25e9
    refused(lambda: FGen(shape="sine", frequency=24.99e3, vpp=2e-3), "not 24990 Hz")
    assert FGen(shape="sine", frequency=1e6, vpp=0.0).vpp == 0.0, "0 Vpp is allowed (e.g. a sweep of vpp from 0)"
    refused(lambda: FGen(shape="sine", frequency=1e6, vpp=-1e-3), "greater than or equal to 0")
    refused(lambda: FGen(shape="gaussian", frequency=1e6, vpp=2e-3), "'sine', 'square' or 'triangle'")
    refused(lambda: FGen(shape="sine", frequency=1e6, vpp=2e-3, phase=270), "less than or equal to 180")
    assert "2 mV peak-to-peak at the gate" in FGen(shape="sine", frequency=1e6, vpp=2e-3).describe()
    assert "'my_waveform'" in OnAWG(waveform="my_waveform").describe()
    refused(lambda: OnAWG(waveform=""), "at least 1 character")


def test_any_shape_from_its_plain_settings():
    """E.g. from saved settings, or one day a GUI form: the `kind` says which shape."""
    from pydantic import TypeAdapter
    pulse = TypeAdapter(Pulse)
    for shape in (TwoLevel(low=0.0, high=5e-3, t_low=50e-6, t_high=50e-6, sample_rate=SR),
                  ThreeLevel(empty=(0.0, 1e-4), load=(8e-3, 2e-4), read=(4e-3, 1e-4), marker_on="read",
                             sample_rate=SR),
                  Levels(steps=[("up", "ramp", 0.0, 5e-3, 20e-6), ("top", 5e-3, 50e-6)], sample_rate=SR),
                  FGen(shape="square", frequency=50e3, vpp=1e-3), OnAWG(waveform="w")):
        again = pulse.validate_python(shape.model_dump())
        assert type(again) is type(shape) and again == shape, shape


if __name__ == "__main__":
    run_tests(globals())
