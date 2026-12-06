"""
Lock-in settings as axes (docs/design_controls.md, stage 3): lockin.amplitude and lockin.frequency so far. No
instruments needed.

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
    one whatever lockin= says, and the check and the panel say so.
"""

import numpy as np

import helpers  # noqa: F401  (sets up the import path)
from helpers import LIMITS, STEPS, fixed_config, no_waiting, refused, run_tests, saved_data, temporary_experiment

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


def run(sweep):
    """`sweep` on a fresh simulated MFLI (the settings' amplitude: 30 uV, not the axis's first value). Its MFLI (with
    every command in .events) and its dataset."""
    cfg = fixed_config()
    station = Station()
    station.mfli = FakeMFLI(cfg.mfli)
    run_id = run_sweep(station, temporary_experiment("lockin_axes"), sweep, voltage_steps=STEPS, extra_metadata={},
                       config=cfg, device_limits=LIMITS, wiring=WIRING)
    return station.mfli, load_by_id(run_id)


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
