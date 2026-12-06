"""
Settings written in main.py (config/settings.py) and the confirmation screen (engine/confirmation.py).
No instruments needed.

Run from the scripts folder:      python tests/test_settings.py

Checked:
  - every main.py name ends up in the right instrument setting;
  - the carry-forward rules: nothing = the same as before; a preset = the starting settings + the preset;
    a dict = the one before + the changes; changes carry on to later measurements; a loop gives one each;
  - mistakes are refused with a message naming the measurement and the setting;
  - the pre-flight check uses each measurement's own settings;
  - the confirmation screen shows the changes, and only Enter starts.
"""

import helpers  # noqa: F401  (sets up the import path)
from helpers import LIMITS, STEPS, keyboard, refused, run_tests

from config.settings import (format_settings, magnet_settings, mfli_settings, resolve_settings,  # noqa: E402
                             settled_percent)
from config.user_config import UserConfig  # noqa: E402
from config.wiring import resolve_wiring  # noqa: E402
from core import ask  # noqa: E402
from core.utils import lin  # noqa: E402
from engine.confirmation import ask_to_start, confirmation_text  # noqa: E402
from engine.preflight import preflight_queue  # noqa: E402
from engine.sweep import Axis, Sweep  # noqa: E402

SETUP = {"input": "sigin", "sigin_range": 0.03, "sigin_coupling": "ac", "sigin_differential": False,
         "sigin_50ohm": False, "sigin_scaling": 1.0, "currin_range": 1e-5, "currin_scaling": 1.0,
         "sigout_range": 10.0, "sigout_differential": False, "sigout_50ohm": False, "float_inputs": False}
LOCKIN = {"frequency": 79.0, "amplitude": 30e-6, "time_constant": 0.5, "order": 8, "settle": 16, "rate": 2000,
          "harmonic": 1, "sinc": True}
PRESETS = {"current": {"frequency": 0, "time_constant": 0.1, "settle": 5},
           "dIdV": {"frequency": 79.0, "time_constant": 0.5, "settle": 16}}
STANDARD = resolve_wiring("standard", {"sigout": 1000}, 1e-7)


def resolve(*requests, **overrides):
    kwargs = {"lockin": {**SETUP, **LOCKIN}, "lockin_presets": PRESETS, **overrides}
    return resolve_settings(list(requests), **kwargs)


def test_every_name_reaches_the_right_instrument_setting():
    c = mfli_settings({**SETUP, **LOCKIN})
    assert (c.oscillator.frequency, c.sigout.amplitude_device) == (79.0, 30e-6)
    assert (c.demod.filter_time_constant, c.demod.filter_order, c.demod.filter_settling_tc_multiple) == (0.5, 8, 16)
    assert (c.demod.rate, c.demod.harmonic, c.demod.sinc, c.demod.input_type) == (2000, 1, True, "sigin")
    assert (c.sigin.range, c.sigin.coupling, c.sigin.diff, c.sigin.imp50, c.sigin.scaling) == (0.03, "ac", False, False, 1.0)
    assert (c.currin.range, c.currin.scaling) == (1e-5, 1.0)
    assert (c.sigout.range, c.sigout.diff, c.sigout.imp50, c.inputs_float) == (10.0, False, False, False)
    m = magnet_settings({"ramp_rate": 0.2, "max_field": 5.0})
    assert (m.ramp_rate, m.max_field_z) == (0.2, 5.0)


def test_carry_forward_rules():
    s = resolve(None, "current", None, {"amplitude": 50e-6}, "dIdV", {"preset": "current", "settle": 8}, None)
    freq = [x.values["frequency"] for x in s]
    assert freq == [79.0, 0, 0, 0, 79.0, 0, 0], freq
    assert s[0].values == {**SETUP, **LOCKIN} and not s[0].changed, "nothing given: the starting settings"
    assert s[2].values == s[1].values and not s[2].changed, "nothing given: the same as the one before"
    assert s[3].values["time_constant"] == 0.1 and s[3].changed == {"amplitude"}, "a dict: the one before + the change"
    assert s[4].values["amplitude"] == 30e-6, "a preset starts from the starting settings, not from the one before"
    assert s[5].values["settle"] == 8 and s[5].values["time_constant"] == 0.1 and s[5].preset == "current"
    assert s[6].values["settle"] == 8, "changes carry on to later measurements"
    ranges = resolve(None, {"currin_range": 1e-6}, "dIdV", {"preset": "dIdV", "sigin_range": 0.3})
    assert ranges[1].config.currin.range == 1e-6 and ranges[1].changed == {"currin_range"}, "inputs change like the rest"
    assert ranges[2].config.currin.range == 1e-5, "a preset starts from `lockin` again"
    assert ranges[3].config.sigin.range == 0.3


def test_a_loop_over_the_excitation_amplitude():
    amplitudes = (10e-6, 20e-6, 50e-6)
    queue = [Sweep(name="iv", axes=[Axis(control="V_sd", values=[0, 1e-3])], hold={"V_g": 0.2}, end={"V_g": 0},
                   lockin="current"),
             *[Sweep(name=f"dIdV_map_{a * 1e6:g}uV", axes=[Axis(control="V_g", values=[0.2, 0.3]),
                                                          Axis(control="V_sd", values=[0, 1e-3])],
                     end={"V_g": 0}, lockin={"preset": "dIdV", "amplitude": a}) for a in amplitudes],
             Sweep(name="after_the_loop", axes=[Axis(control="V_g", values=[0.2, 0.3])], hold={"V_sd": 1e-3}, end={"V_g": 0})]
    s = resolve(*[sweep.lockin for sweep in queue])
    assert [x.values["amplitude"] for x in s[1:4]] == list(amplitudes) and all(x.values["frequency"] == 79.0 for x in s[1:4])
    assert s[4].values["amplitude"] == 50e-6, "after the loop: the last value carries on"
    assert [sweep.name for sweep in queue[1:4]] == ["dIdV_map_10uV", "dIdV_map_20uV", "dIdV_map_50uV"]


def test_mistakes_are_refused_with_the_measurement_and_the_setting():
    refused(lambda: resolve({"amplitud": 1e-5}), "measurement 1, lockin: unknown setting 'amplitud'. Did you mean 'amplitude'?")
    refused(lambda: resolve(None, "dIDV"), "measurement 2: no lock-in preset called 'dIDV'")
    refused(lambda: resolve({"float_inputs": True}), "can't be changed per measurement")
    refused(lambda: resolve({"sigin_coupling": "both"}), "measurement 1: 'sigin_coupling' = 'both' is not allowed")
    refused(lambda: resolve({"amplitude": -1e-6}), "'amplitude' = -1e-06 is not allowed")
    refused(lambda: resolve(42), "lockin= must be a preset name, a dict of changes")
    refused(lambda: resolve(None, lockin={**SETUP, **{k: v for k, v in LOCKIN.items() if k != "rate"}}), "lockin is missing: rate")
    refused(lambda: resolve(None, lockin={**SETUP, **LOCKIN, "sigin_50Ohm": True}), "Did you mean 'sigin_50ohm'?")
    refused(lambda: resolve(None, lockin_presets={"bad": {"freq": 0}}), "lockin_presets['bad']: unknown setting 'freq'")
    refused(lambda: magnet_settings({"ramp_rate": 0.1, "max_field": 9.0}), "'max_field' = 9.0 is not allowed")
    refused(lambda: resolve({"order": 9}), "measurement 1: 'order' = 9 is not allowed")     # the MFLI's orders: 1 to 8
    refused(lambda: resolve({"time_constant": 0}), "'time_constant' = 0 is not allowed")
    refused(lambda: resolve({"settle": 0}), "'settle' = 0 is not allowed")
    refused(lambda: resolve({"frequency": -79.0}), "'frequency' = -79.0 is not allowed")


def test_a_swept_lockin_setting_starts_at_its_first_value():
    """Lock-in settings as axes (docs/design_controls.md, stage 3): the measurement starts at each axis's first value;
    what it carries forward is its settings as written, not the axis's values."""
    s = resolve(None, "dIdV", None, swept=[{}, {"amplitude": [10e-6, 20e-6, 50e-6], "time_constant": [0.3, 0.03]}, {}])
    assert s[1].config.sigout.amplitude_device == 10e-6 and s[1].config.demod.filter_time_constant == 0.3
    assert s[1].values["amplitude"] == 30e-6 and s[1].values["time_constant"] == 0.5, "its settings as written"
    assert s[1].swept == {"amplitude": [10e-6, 20e-6, 50e-6], "time_constant": [0.3, 0.03]}
    assert (s[2].config.sigout.amplitude_device, s[2].config.demod.filter_time_constant) == (30e-6, 0.5), \
        "the axis's values don't carry forward"
    assert not s[2].swept and not s[2].changed
    assert not s[0].swept and s[0].config == resolve(None)[0].config, "no axes: as before"
    order = resolve(None, swept=[{"order": [1.0, 2.0, 4.0]}])[0].config.demod.filter_order
    assert order == 1 and isinstance(order, int), "an axis's values are numbers: the order is taken as a whole number"
    both = resolve("current", swept=[{"amplitude": [1e-5, 2e-5], "frequency": [79.0, 137.0]}])[0].config
    assert (both.oscillator.frequency, both.sigout.amplitude_device) == (79.0, 1e-5), "the AC from the frequency axis"


def test_every_value_of_a_swept_lockin_setting_is_checked():
    refused(lambda: resolve(None, swept=[{"order": [4.0, 9.0]}]),
            "measurement 1, the axis lockin.order: 'order' = 9.0 is not allowed")
    refused(lambda: resolve(None, swept=[{"order": [2.5]}]), "'order' = 2.5 is not allowed")
    refused(lambda: resolve(None, swept=[{"time_constant": [0.1, 0.0]}]), "'time_constant' = 0.0 is not allowed")
    refused(lambda: resolve(None, swept=[{"settle": [5.0, -1.0]}]), "'settle' = -1.0 is not allowed")
    refused(lambda: resolve(None, swept=[{"frequency": [79.0, 0.0]}]),
            "measurement 1: lockin.frequency must be above 0 at every point")
    refused(lambda: resolve(None, "current", swept=[{}, {"amplitude": [1e-5, 2e-5]}]),
            "measurement 2 sweeps lockin.amplitude, but its lock-in is at DC (frequency 0)")
    refused(lambda: resolve(None, swept=[{"amplitude": [0.0, 1e-5]}]), "lockin.amplitude must be above 0 at every point")
    refused(lambda: resolve(None, swept=[{"amplitude": [-1e-5]}]), "'amplitude' = -1e-05 is not allowed")
    refused(lambda: resolve(None, swept=[{"harmonic": [1.0, 2.0]}]), "lockin.harmonic can't be swept")


def test_settling_percentages():
    assert settled_percent(8, 16) == "99%" and settled_percent(4, 5) == "63%" and settled_percent(1, 0.5) == "<50%"


def test_preflight_uses_each_measurements_own_settings():
    queue = [Sweep(name="dc", axes=[Axis(control="V_sd", values=lin(-1e-3, 1e-3, 3))], hold={"V_g": 0.2}, end={"V_g": 0.2},
                   lockin="current"),
             Sweep(name="ac", axes=[Axis(control="V_sd", values=lin(-1e-3, 1e-3, 3))], hold={"V_g": 0.2}, end={"V_g": 0.2},
                   lockin="dIdV")]
    s = resolve(*[q.lockin for q in queue])
    configs = [UserConfig(mfli=x.config) for x in s]
    reports = preflight_queue(queue, wiring=STANDARD, config=configs, voltage_steps=STEPS, device_limits=LIMITS)
    per_point = [(0.005 + 0.1 * 5), (0.005 + 0.5 * 16)]                 # settling: 5 ms + TC x settle
    for report, wait in zip(reports, per_point):
        assert abs(report.seconds["settling"] - wait * (4 + 2)) < 1e-9, (report.seconds, wait)


def test_the_confirmation_screen():
    queue_names = ["IV_sweep", "charge_stability", "dIdV_map_10uV"]
    s = resolve("current", "dIdV", {"amplitude": 10e-6})
    sweeps = [Sweep(name=n, axes=[Axis(control="V_sd", values=[0, 1e-3])], hold={"V_g": 0.2}, end={"V_g": 0.2})
              for n in queue_names]
    reports = preflight_queue(sweeps, wiring=STANDARD, config=[UserConfig(mfli=x.config) for x in s],
                              voltage_steps=STEPS, device_limits=LIMITS)
    text = confirmation_text(wiring=STANDARD, magnet=None, names=queue_names, settings=s,
                             reports=reports)
    table = format_settings(queue_names, s)
    rows = table.splitlines()
    print("   " + table.replace("\n", "\n   "))
    assert "DC " in rows[1] and "*" not in rows[1] and "[preset current]" in rows[1], \
        "the first has no measurement before it: nothing marked (lab, 2026-11-30)"
    assert "79 Hz*" in rows[2] and "99%" in rows[2], rows[2]
    assert "10 uV*" in rows[3] and "79 Hz " in rows[3], "only the amplitude changed in the third"
    assert "READY TO START" in text and "PRE-FLIGHT CHECK: 3 measurements" in text and "MAGNET" not in text
    with keyboard("") as (prompts, _):
        assert ask_to_start(text) is True
    with keyboard("x", "q") as (prompts, _):
        assert ask_to_start(text) is False and len(prompts) == 2, "anything else is asked again"
    with ask.unattended():
        assert ask_to_start(text) is False, "nobody there: it never starts on its own"


if __name__ == "__main__":
    run_tests(globals())
