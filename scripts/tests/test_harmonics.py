"""
Higher harmonics on the MFLI's other demodulators: acquire=[Demod(), Demod(1, harmonic=2), ...] (engine/acquire.py).
Simulated instruments: no instruments needed. (The simulated device is a resistor: it has no harmonics, so a
demodulator reads what demodulator 0 reads at harmonic 1, and 0 at any other.)

Run from the scripts folder:      python tests/test_harmonics.py

Checked:
  - the descriptions: Demod() as before; each mistake refused with a reason, before anything is connected;
  - a harmonic's demodulator is set up like demodulator 0 (the same input, oscillator 0 set, the same filter, then
    enabled), and nothing else is sent: no output, no sigout enable or amplitude (which would add an excitation);
  - a run saves every demodulator's raw columns next to dI/dV, with their harmonics and phase shifts in the
    metadata, in the same safe order as always;
  - a lock-in time constant axis reaches every demodulator, and an amplitude axis only demodulator 0's dI/dV,
    whatever the order in acquire=;
  - a DC measurement has no harmonics: refused by the pre-flight, and by the run;
  - a demodulator above the MFLI's 500 kHz (harmonic x frequency): a warning, at every frequency of an axis;
  - a harmonic at or near a harmonic of the mains: a warning, with the nearest frequency clear of them all (the
    lock-in frequency's own warning unchanged);
  - the confirmation says what each demodulator reads.
"""

import re

import numpy as np

import helpers  # noqa: F401  (sets up the import path)
from helpers import LIMITS, STEPS, fixed_config, no_waiting, refused, run_tests, saved_data, temporary_experiment

from qcodes.dataset import load_by_id  # noqa: E402
from qcodes.station import Station  # noqa: E402

from config.wiring import resolve_wiring  # noqa: E402
from engine.acquire import Demod, HarmonicReading, Temperature  # noqa: E402
from engine.check import check_data, check_queue  # noqa: E402
from engine.preflight import preflight  # noqa: E402
import engine.sweep as eng  # noqa: E402
from engine.sweep import Axis, Sweep, run_sweep  # noqa: E402
import measurements.instrument_helpers.mfli as mfli_mod  # noqa: E402
from simulated.mfli import R_DEVICE, FakeMFLI, check_rules  # noqa: E402
from test_estimates import SETTINGS  # noqa: E402  (my_setup/'s settings, fixed: the standard wiring, 1000:1)

no_waiting(eng, mfli_mod)
WIRING = resolve_wiring("standard", {"sigout": 1000}, 1e-7)
EXCITATION = re.compile(r"sigout0\.(enables|amplitudes)\[[123]\]")   # what would add an excitation at a harmonic
ALL_FOUR = [Demod(), Demod(1, harmonic=1), Demod(2, harmonic=2), Demod(3, harmonic=3)]


def iv(acquire, *axes, lockin="dIdV"):
    """An IV (3 points), after any `axes`, at V_g = 0.5 V, acquiring `acquire`."""
    return Sweep(name="iv_harmonics", axes=[*axes, Axis(control="V_sd", values=[0.0, 1e-3, 2e-3])],
                 hold={"V_g": 0.5}, end={"V_g": 0.5}, lockin=lockin, acquire=acquire)


def run(sweep, config=None):
    """`sweep` on a fresh simulated MFLI: the MFLI (every command in .events) and the dataset."""
    cfg = config or fixed_config()
    station = Station()
    station.mfli = FakeMFLI(cfg.mfli)
    run_id = run_sweep(station, temporary_experiment("harmonics"), sweep, voltage_steps=STEPS, extra_metadata={},
                       config=cfg, device_limits=LIMITS, wiring=WIRING)
    return station.mfli, load_by_id(run_id)


def sent(mfli, command) -> list:
    return [value for name, value, *_ in mfli.events if name == command]


# ---------------------------------------------------------------- the descriptions

def test_the_descriptions():
    assert Demod() == Demod(0) and Demod().describe() == "Demod()", "demodulator 0, as before"
    assert Demod(1, harmonic=2).describe() == "Demod(1, harmonic=2)"
    assert Demod(3, harmonic=4) == Demod(number=3, harmonic=4)
    refused(lambda: Demod(4, harmonic=2), "Demod(4): the MFLI's demodulators are 0 to 3.")
    refused(lambda: Demod(0, harmonic=2), "demodulator 0 is the lock-in's own (I or dI/dV), at lockin.harmonic")
    refused(lambda: Demod(1), "Demod(1) needs its harmonic, e.g. Demod(1, harmonic=2)")
    refused(lambda: Demod(2, harmonic=0), "Demod(2, harmonic=0): the harmonic is a whole number from 1 to 1023.")
    refused(lambda: Demod(2, harmonic=1024), "from 1 to 1023")
    refused(lambda: iv([Demod(), Demod(1, harmonic=2), Demod(1, harmonic=3)]),
            "acquire reads demodulator 1 more than once (Demod(1, harmonic=2), Demod(1, harmonic=3)): a "
            "demodulator reads one harmonic at a time.")
    refused(lambda: iv([Demod(1, harmonic=2), Demod(1, harmonic=2)]),
            "acquire lists Demod(1, harmonic=2) more than once.")
    assert iv(ALL_FOUR + [Temperature("T_mc")]).acquisitions()[1:4] == ALL_FOUR[1:], "all four, as written"


# ---------------------------------------------------------------- setting up a demodulator

def test_a_harmonic_is_set_up_like_demodulator_0_and_nothing_else_is_sent():
    cfg = fixed_config()
    mfli = FakeMFLI(cfg.mfli)
    try:                                                                  # (as the simulated MFLI starts)
        mfli.demods[2].sample()
        raise AssertionError("a demodulator not enabled gave a sample")
    except RuntimeError as e:
        assert "demods2: not enabled" in str(e), e
    reading = Demod(2, harmonic=3).start(station=type("S", (), {"mfli": mfli}), config=cfg, wiring=WIRING)
    assert isinstance(reading, HarmonicReading)
    d = cfg.mfli.demod
    assert [(name, value) for name, value, *_ in mfli.events] == [
        ("demods2.adcselect", "sigin0"), ("demods2.oscselect", 0), ("demods2.harmonic", 3),
        ("demods2.order", d.filter_order), ("demods2.timeconstant", d.filter_time_constant),
        ("demods2.sinc", d.sinc), ("demods2.rate", d.rate), ("demods2.trigger", "continuous"),
        ("demods2.enable", True)], mfli.events
    assert [p.name for p in reading.parameters] == ["demod2_X", "demod2_Y", "demod2_R", "demod2_phase"]
    assert reading.X.unit == "V" and reading.X.label == "Demod 2 X (RMS, 3rd harmonic)", reading.X.label
    assert reading.settle_s == mfli_mod.MFLIReadout.settling_for(cfg.mfli), "the same wait as demodulator 0"
    assert [value for _, value in reading.read()] == [0.0, 0.0, 0.0, 0.0], "a resistor has no 3rd harmonic"
    assert reading.metadata() == {"demod2_harmonic": 3, "demod2_phaseshift": 0.0, "demod0_phaseshift": 0.0}

    first = Demod(1, harmonic=1).start(station=type("S", (), {"mfli": mfli}), config=cfg, wiring=WIRING)
    x0, y0 = (float(mfli.demods[0].sample()[k][0]) for k in ("x", "y"))
    assert x0 > 0 and [value for _, value in first.read()][:2] == [x0, y0], "at harmonic 1: what demodulator 0 reads"

    currin = fixed_config()
    currin.mfli.demod.input_type = "currin"
    on_currin = Demod(3, harmonic=2).start(station=type("S", (), {"mfli": FakeMFLI(currin.mfli)}), config=currin,
                                           wiring=WIRING)
    assert on_currin._demod.adcselect() == "currin0" and on_currin.X.unit == "A", "the same input as demodulator 0"


def test_a_dc_measurement_has_no_harmonics_and_an_mfli_without_the_md_option_has_one_demodulator():
    dc = fixed_config(freq=0.0)
    refused(lambda: Demod(1, harmonic=2).start(station=type("S", (), {"mfli": FakeMFLI(dc.mfli)}), config=dc,
                                               wiring=WIRING),
            "Demod(1, harmonic=2) reads a harmonic of the lock-in frequency, but this measurement is DC (0 Hz): "
            "there are none.")
    report = preflight(iv([Demod(), Demod(1, harmonic=2), Demod(2, harmonic=3)], lockin="current"), wiring=WIRING,
                       config=dc, voltage_steps=STEPS, device_limits=LIMITS)
    assert report.problems == ["Demod(1, harmonic=2), Demod(2, harmonic=3) read a harmonic of the lock-in frequency, "
                               "but this measurement is DC (0 Hz): there are none. Take them out of acquire=, or "
                               "give the lock-in a frequency."], report.problems
    without_md = FakeMFLI(fixed_config().mfli)
    without_md.demods = without_md.demods[:1]
    refused(lambda: Demod(1, harmonic=2).start(station=type("S", (), {"mfli": without_md}), config=fixed_config(),
                                               wiring=WIRING),
            "Demod(1, harmonic=2): this MFLI has 1 demodulator (the MD option gives 4).")
    ac = preflight(iv([Demod(), Demod(1, harmonic=2)]), wiring=WIRING, config=fixed_config(), voltage_steps=STEPS,
                   device_limits=LIMITS)
    assert ac.ok, ac.problems


def warned(sweep, frequency, starting) -> list[str]:
    """The pre-flight's warnings for `sweep` at this lock-in frequency that start with `starting`."""
    report = preflight(sweep, wiring=WIRING, config=fixed_config(freq=frequency), voltage_steps=STEPS,
                       device_limits=LIMITS)
    assert report.ok, report.problems
    return [w for w in report.warnings if w.startswith(starting)]


def test_above_the_mflis_range_is_a_warning():
    def above(sweep, frequency):
        return warned(sweep, frequency, "Above the MFLI's")
    tail = ". It can't measure there: lower the frequency or the harmonic. (With the MF-5M option the MFLI reaches " \
           "5 MHz: then this is fine.)"
    assert above(iv(ALL_FOUR), 1e3) == [], "at 1 kHz the 4th harmonic is at 4 kHz"
    assert above(iv([Demod(), Demod(1, harmonic=2), Demod(3, harmonic=4)]), 150e3) == [
        "Above the MFLI's 500 kHz: demodulator 3 at 4 x 150 kHz = 600 kHz" + tail]
    swept = iv([Demod(), Demod(2, harmonic=3)], Axis(control="lockin.frequency", values=[100e3, 200e3]))
    assert above(swept, 100e3) == ["Above the MFLI's 500 kHz: demodulator 2 at 3 x 200 kHz = 600 kHz" + tail +
                                   " (lockin.frequency: this applies at 200000 Hz of the axis's 2 frequencies.)"]
    assert above(iv([Demod()]), 600e3) == ["Above the MFLI's 500 kHz: demodulator 0 at 1 x 600 kHz = 600 kHz" + tail]


def test_a_harmonic_near_the_mains_is_a_warning():
    def mains(sweep, frequency):
        return warned(sweep, frequency, "At or near a harmonic of the 50 Hz mains")
    fundamental = "The lock-in frequency, "
    assert mains(iv(ALL_FOUR), 229.0) == [] and warned(iv(ALL_FOUR), 229.0, fundamental) == [], "229 Hz: all clear"
    assert mains(iv([Demod(), Demod(3, harmonic=4)]), 137.0) == [
        "At or near a harmonic of the 50 Hz mains, where pickup is strongest: demodulator 3 at 4 x 137 Hz = 548 Hz "
        "(near 550 Hz). At 136 Hz the lock-in frequency and every harmonic read are clear of them."]
    assert warned(iv([Demod(), Demod(3, harmonic=4)]), 137.0, fundamental) == [], "137 Hz itself is clear"
    assert mains(iv([Demod(), Demod(1, harmonic=1)]), 49.0) == [], "harmonic 1: the lock-in frequency's own warning"
    assert len(warned(iv([Demod(), Demod(1, harmonic=1)]), 49.0, fundamental)) == 1, "(unchanged)"
    assert mains(iv([Demod(), Demod(1, harmonic=2), Demod(2, harmonic=3)]), 1000.0) == [
        "At or near a harmonic of the 50 Hz mains, where pickup is strongest: demodulator 1 at 2 x 1000 Hz = 2000 Hz "
        "(near 2000 Hz), demodulator 2 at 3 x 1000 Hz = 3000 Hz (near 3000 Hz). At 1003 Hz the lock-in frequency and "
        "every harmonic read are clear of them."]
    swept = iv([Demod(), Demod(3, harmonic=4)], Axis(control="lockin.frequency", values=[229.0, 137.0]))
    found = mains(swept, 229.0)
    assert len(found) == 1 and found[0].endswith(
        "At 136 Hz the lock-in frequency and every harmonic read are clear of them. (lockin.frequency: this applies "
        "at 137 Hz of the axis's 2 frequencies.)"), found


# ---------------------------------------------------------------- a run

def test_a_run_saves_every_demodulator_next_to_dIdV():
    mfli, dataset = run(iv(ALL_FOUR))
    data = saved_data(dataset)
    assert np.allclose(data["dIdV"]["dIdV"], 1 / R_DEVICE, rtol=1e-9), "dI/dV as always"
    assert np.allclose(data["demod1_X"]["demod1_X"], data["demod_X"]["demod_X"], rtol=1e-12), "harmonic 1"
    for n in (2, 3):
        assert np.all(data[f"demod{n}_R"][f"demod{n}_R"] == 0.0), f"a resistor: no harmonic {n}"
        assert len(data[f"demod{n}_X"]["V_sd"]) == 3, "one value per point"
    meta = dataset.metadata
    assert [int(meta[f"demod{n}_harmonic"]) for n in (1, 2, 3)] == [1, 2, 3], meta
    assert float(meta["demod0_phaseshift"]) == 0.0 and "demod3_phaseshift" in meta, meta
    assert meta["acquire"] == ("Demod(), Demod(1, harmonic=1), Demod(2, harmonic=2), Demod(3, harmonic=3)")
    assert not [name for name, *_ in mfli.events if EXCITATION.match(name)], "no excitation at a harmonic"
    assert [name for name, *_ in mfli.events if name.startswith("demods")
            and not name.startswith(("demods1.", "demods2.", "demods3."))] == [], "demodulator 0 untouched"
    assert check_rules(mfli, gate_start=0.5, gate_end=0.5, bias_step_device=1e-3) == [], "the safe order as always"


def test_a_time_constant_axis_reaches_every_demodulator():
    """Whatever the order in acquire=: the time constant goes to every demodulator read (each set up at the
    settings' own first), and the amplitude only divides demodulator 0's dI/dV."""
    time_constants = [0.003, 0.03]
    mfli, dataset = run(iv([Demod(1, harmonic=2), Demod(), Demod(3, harmonic=4)],
                           Axis(control="lockin.time_constant", values=time_constants)))
    first = fixed_config().mfli.demod.filter_time_constant
    to_0 = sent(mfli, "demods0.timeconstant")
    assert to_0 == [0.003, *time_constants], to_0
    assert sent(mfli, "demods1.timeconstant") == sent(mfli, "demods3.timeconstant") == [first, *to_0]
    assert sent(mfli, "demods2.timeconstant") == [], "not read: not touched"

    only = run(iv([Demod(1, harmonic=2)], Axis(control="lockin.order", values=[2, 8])))[0]
    assert sent(only, "demods1.order")[1:] == [2, 2, 8] and sent(only, "demods0.order") == [], \
        "a harmonic on its own: its filter follows the axis"

    amplitudes = [10e-6, 50e-6]
    _, dataset = run(iv([Demod(1, harmonic=1), Demod()], Axis(control="lockin.amplitude", values=amplitudes)))
    data = saved_data(dataset)
    assert np.allclose(data["dIdV"]["dIdV"], 1 / R_DEVICE, rtol=1e-9), "dI/dV divided by the amplitude in force"
    x1 = data["demod1_X"]["demod1_X"]
    assert abs(x1[3] / x1[0] - 5) < 1e-9, "raw: in proportion to the amplitude, not divided by it"


def test_the_confirmation_says_what_each_demodulator_reads():
    checked = check_queue(queue=[iv([Demod(), Demod(2, harmonic=3)])], **SETTINGS)
    assert checked.reports[0].problems == [], checked.reports[0].problems
    shown = check_data(checked, unattended=False, unattended_answers={})["measurements"][0]
    assert shown["acquires"] == ["lock-in: dI/dV, X, Y, R, phase", "demodulator 2 at harmonic 3: X, Y, R, phase"], \
        shown["acquires"]


if __name__ == "__main__":
    run_tests(globals())
