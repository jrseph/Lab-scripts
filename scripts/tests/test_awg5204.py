"""
Tests for instruments/awg5204.py without an AWG: a simulated AWG records what upload_waveform() does.

Run from the scripts folder:      python tests/test_awg5204.py
(pytest also finds these tests, if it is installed.)

The key check: the waveform file is decoded, and file value x channel amplitude / 2 must give back the
volts that were asked for. That is what the AWG will play (see "HOW THE AWG SCALES A WAVEFORM" in
instruments/awg5204.py). Whether the real AWG agrees is checked on a scope with tools/awg_check.py.
"""

import os
import re
import sys

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))   # the scripts folder
sys.path.insert(0, HERE)                    # this folder (fake_awg.py)

from qcodes.instrument_drivers.tektronix.AWG70000A import TektronixAWG70000Base  # noqa: E402
from fake_awg import FakeAWG  # noqa: E402
from instruments.awg5204 import (MAX_VPP, MIN_VPP, MIN_SAMPLES, as_5208, choose_amplitude,  # noqa: E402
                                 upload_waveform)


def played_volts(awg, channel=1):
    """What the AWG would output: decode the file assigned to the channel, x the channel's amplitude / 2."""
    ch = awg.submodules[f"ch{channel}"]
    data = awg.files[f"{ch.waveform}.wfmx"]
    header_length = int(re.search(rb'offset="(\d{9})"', data).group(1))
    n = int(re.search(rb"<NumberSamples>(\d+)</NumberSamples>", data).group(1))
    body = data[header_length:]
    values = np.frombuffer(body[:4 * n], dtype="<f4").astype(float)
    markers = np.frombuffer(body[4 * n:], dtype=np.uint8)
    return values * ch.amplitude / 2, values, markers


def _refused(make, expected):
    try:
        make()
    except ValueError as e:
        assert expected in str(e), f"refused, but with an unhelpful message: {e}"
    else:
        raise AssertionError(f"accepted, but should have been refused ({expected!r})")


def square(low, high, n=10_000):
    wave = np.full(n, float(low)); wave[: n // 2] = high
    return wave


def test_awg5204_is_reported_to_the_driver_as_5208():
    assert as_5208({"vendor": "TEKTRONIX", "model": "AWG5204", "serial": "B0"})["model"] == "AWG5208"
    assert as_5208({"model": "AWG5208"})["model"] == "AWG5208"
    assert as_5208({"model": "AWG70002A"})["model"] == "AWG70002A"


def test_played_volts_equal_the_volts_asked_for():
    """For small and large waveforms, centred or not: file scaling x channel amplitude = the volts asked for."""
    for low, high in ((-0.1, 0.1), (0.0, 0.1), (-0.3, 0.35), (0.002, 0.012)):
        awg = FakeAWG()
        wave = square(low, high)
        result = upload_waveform(awg, 1, wave)
        played, values, _ = played_volts(awg)
        assert np.allclose(played, wave, rtol=1e-6, atol=1e-9), f"{low}..{high} V"
        assert np.max(np.abs(values)) <= 1 + 1e-7, "file values must stay within -1..+1"
        assert result.amplitude_vpp == awg.submodules["ch1"].amplitude, "file and channel must use the same amplitude"


def test_amplitude_is_just_enough_and_never_below_the_minimum():
    assert choose_amplitude(square(-0.2, 0.3)) == 0.6                     # 2 x the largest |value|
    assert choose_amplitude(square(0.0, 0.01)) == MIN_VPP                 # small waveforms: the minimum
    _refused(lambda: choose_amplitude(square(0.0, 0.4)), f"more than its {MAX_VPP:g} Vpp")


def test_a_chosen_amplitude_gives_the_same_volts():
    """Forcing 0.25 or 0.75 Vpp changes the file, not what is played: the scaling quirk handled."""
    wave = square(0.0, 0.1)
    for amplitude in (0.25, 0.5, 0.75):
        awg = FakeAWG()
        upload_waveform(awg, 2, wave, amplitude=amplitude)
        played, values, _ = played_volts(awg, 2)
        assert np.allclose(played, wave, rtol=1e-6, atol=1e-9) and abs(values.max() - 0.1 / (amplitude / 2)) < 1e-6


def test_markers_are_stored():
    awg = FakeAWG()
    m1 = np.zeros(10_000); m1[:100] = 1
    m2 = np.zeros(10_000); m2[5000:5100] = 1
    upload_waveform(awg, 1, square(0, 0.1), marker1=m1, marker2=m2)
    _, _, markers = played_volts(awg)
    assert np.array_equal(markers, (m1 + 2 * m2).astype(np.uint8))


def test_order_of_commands_and_timeout_restored():
    awg = FakeAWG()
    upload_waveform(awg, 3, square(0, 0.1), name="pulse_a", timeout=300)
    steps = [step for step, _ in awg.log]
    assert steps == ["timeout", "folder", "send", "*OPC?", "load", "timeout", "resolution",
                     "setWaveform", "awg_amplitude"], steps
    assert "sample_rate" not in steps, "the clock is fixed: never set"
    assert awg.log[0] == ("timeout", 300) and awg._timeout == 10.0
    assert awg.submodules["ch3"].res == 14 and awg.submodules["ch3"].waveform == "pulse_a"
    failing = FakeAWG(fail_send=True)
    try:
        upload_waveform(failing, 1, square(0, 0.1), timeout=300)
    except TimeoutError:
        pass
    assert failing._timeout == 10.0, "the VISA timeout must be put back even when the upload fails"
    assert "awg_amplitude" not in [s for s, _ in failing.log], "nothing is set on the channel after a failed upload"


def test_uploading_again_replaces_the_old_copy():
    awg = FakeAWG()
    upload_waveform(awg, 1, square(0, 0.1), name="lab_square")
    upload_waveform(awg, 1, square(0, 0.2), name="lab_square")
    assert ("write", 'WLISt:WAVeform:DELete "lab_square"') in awg.log
    deleted = awg.log.index(("write", 'WLISt:WAVeform:DELete "lab_square"'))
    assert [s for s, _ in awg.log[deleted:]][:2] == ["write", "load"], "deleted just before loading the new one"
    assert awg.waveformList == ["lab_square"] and np.allclose(played_volts(awg)[0], square(0, 0.2), atol=1e-9)


class OtherClockAWG(FakeAWG):
    """An AWG whose clock is not at the 2.5 GSa/s the waveforms are written for."""
    def sample_rate(self, v=None):
        return 10e6


def test_a_wrong_sample_rate_or_amplitude_is_refused():
    awg = OtherClockAWG()
    try:
        upload_waveform(awg, 1, square(0, 0.1))
        raise AssertionError("played at the wrong sample rate without complaint")
    except RuntimeError as e:
        assert "sample rate is 10 MSa/s, not the 2.5 GSa/s every waveform is written for" in str(e), e
    assert ("output on", 1) not in awg.log

    awg = FakeAWG()
    awg.submodules["ch1"].awg_amplitude = lambda v=None: 0.5      # ignores what it is told
    try:
        upload_waveform(awg, 1, square(0, 0.1), amplitude=0.25)
        raise AssertionError("a wrong channel amplitude passed")
    except RuntimeError as e:
        assert "amplitude is 0.5 Vpp, not the 0.25 Vpp" in str(e), e


def test_the_channel_is_put_on_the_dc_high_bw_path():
    """MAX_VPP / MIN_VPP are for DC High BW: a channel left on another path (e.g. AC Direct) is set to it, before
    the waveform is assigned; one already on it gets no command; one that won't change stops the upload."""
    awg = FakeAWG()
    awg.paths[2] = "ACD"
    upload_waveform(awg, 2, square(0, 0.1))
    assert awg.paths[2] == "DCHB"
    steps = [entry for entry in awg.log if entry[0] in ("write", "setWaveform")]
    assert steps[0] == ("write", "OUTPut2:PATH DCHB") and steps[-1][0] == "setWaveform", steps

    already = FakeAWG()
    upload_waveform(already, 1, square(0, 0.1))
    assert not [c for s, c in already.log if s == "write" and ":PATH" in str(c)], "already DC High BW: nothing sent"

    stuck = FakeAWG()
    stuck.paths[1] = "DCHV"
    stuck.output_path = lambda channel: "DCHV"          # ignores the command
    try:
        upload_waveform(stuck, 1, square(0, 0.1))
        raise AssertionError("assigned on the wrong output path without complaint")
    except RuntimeError as e:
        assert "couldn't be set to DC High BW" in str(e), e
    assert "setWaveform" not in [s for s, _ in stuck.log]


def test_a_mode_switch_is_waited_for_and_only_made_when_needed():
    awg = FakeAWG(mode="FGEN")
    upload_waveform(awg, 1, square(0, 0.1))
    assert awg.log[:3] == [("timeout", 300.0), ("mode", "AWG"), ("*OPC?", None)], awg.log[:3]
    assert awg.log[3] == ("timeout", 10.0) and awg.mode() == "AWG"
    again = FakeAWG(mode="AWG")
    upload_waveform(again, 1, square(0, 0.1))
    assert "mode" not in [s for s, _ in again.log], "already in AWG mode: nothing sent"


def test_mistakes_are_refused_with_a_reason():
    awg = FakeAWG()
    _refused(lambda: upload_waveform(awg, 1, np.zeros(MIN_SAMPLES - 1)), f"at least {MIN_SAMPLES}")
    _refused(lambda: upload_waveform(awg, 1, square(0, 0.5)), "Make the waveform smaller")
    _refused(lambda: upload_waveform(awg, 1, square(0, 0.2), amplitude=0.3), "would be clipped")
    _refused(lambda: upload_waveform(awg, 1, square(0, 0.1), amplitude=1.0), "outside 0.025 to 0.75 Vpp")
    _refused(lambda: upload_waveform(awg, 1, np.full(MIN_SAMPLES, np.nan)), "NaN")
    _refused(lambda: upload_waveform(awg, 1, square(0, 0.1), marker1=np.zeros(5)), "marker1 must be")
    _refused(lambda: upload_waveform(awg, 1, square(0, 0.1), marker2=np.full(10_000, 0.5)), "marker2 must be")
    assert awg.log == [], "nothing may be sent when the waveform is refused"


def test_class_works_on_the_unmodified_driver():
    """On QCoDeS's simulated AWG answering *IDN? as AWG5204 (tests/sim_awg5204.yaml): the plain driver refuses
    it, the project class accepts it with 4 channels and the 0.75 Vpp limit. Skipped without pyvisa-sim."""
    try:
        import pyvisa_sim  # noqa: F401
    except ImportError:
        print("   (skipped: the pyvisa-sim package is not installed)")
        return
    from qcodes.instrument import Instrument
    from instruments.awg5204 import AWG5204
    sim = os.path.join(os.path.dirname(os.path.abspath(__file__)), "sim_awg5204.yaml") + "@sim"
    try:
        try:
            TektronixAWG70000Base("plain_driver", "GPIB::1::INSTR", num_channels=4, visalib=sim)
            raise AssertionError("the plain QCoDeS driver accepted an AWG5204: the workaround may no longer be needed")
        except ValueError as e:
            assert "Unknown model type" in str(e), e
        Instrument.close_all()
        awg = AWG5204("sim_awg", "GPIB::1::INSTR", visalib=sim)
        assert awg.true_model == "AWG5204" and awg.model == "5208"
        assert [f"ch{n}" in awg.submodules for n in range(1, 6)] == [True] * 4 + [False]
        for n in range(1, 5):
            assert awg.submodules[f"ch{n}"].awg_amplitude.vals._max_value == MAX_VPP
        _refused(lambda: awg.ch1.awg_amplitude(1.0), "must be between 0.025 and 0.75")
    finally:
        Instrument.close_all()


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
