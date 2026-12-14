"""
The examples in scripts/examples/ are valid as written: every measurement in every example file passes the
pre-flight check with the settings in my_setup/ (wiring, lock-in settings and presets, limits, magnet, pulses
and the AWG line), as main.py imports them. No instruments needed.

Run from the scripts folder:      python tests/test_examples.py

If one of these fails after changing my_setup/ (e.g. a preset or a pulse was renamed, or a limit tightened),
update the example to match.
"""

import glob
import importlib
import os

import helpers  # noqa: F401  (sets up the import path)
from helpers import SCRIPTS, run_tests

from config.settings import magnet_settings, resolve_settings  # noqa: E402
from config.user_config import UserConfig  # noqa: E402
from config.wiring import resolve_wiring  # noqa: E402
from engine.preflight import format_preflight, preflight_queue  # noqa: E402

FILES = sorted(os.path.splitext(os.path.basename(path))[0]
               for path in glob.glob(os.path.join(SCRIPTS, "examples", "*.py")) if not path.endswith("__init__.py"))


def check(module_name: str):
    import main
    module = importlib.import_module(f"examples.{module_name}")
    sweeps = module.EXAMPLES
    setup = {"wiring": main.wiring, "dividers": main.dividers, "more_outputs": main.more_outputs,
             **getattr(module, "SETUP", {})}     # (an example that needs a setup of its own says so: examples/heater.py)
    settings = resolve_settings([s.lockin for s in sweeps], lockin=main.lockin, lockin_presets=main.lockin_presets,
                                swept=[s.lockin_axes() for s in sweeps])     # (as the queue's check: every axis value)
    reports = preflight_queue(sweeps, wiring=resolve_wiring(setup["wiring"], setup["dividers"], main.amp_sensitivity,
                                                            setup["more_outputs"]),
                              config=[UserConfig(mfli=s.config, mips=magnet_settings(main.magnet_setup))
                                      for s in settings],
                              voltage_steps=main.voltage_steps, device_limits=main.device_limits,
                              pulses=main.pulses, awg_lines=main.awg_lines, temperature_settle=main.temperature_settle)
    return sweeps, reports


def test_there_are_examples_of_each_kind():
    assert FILES == ["against_time", "basic_sweeps", "harmonics", "heater", "lockin_axes", "magnet", "maps", "pulses",
                     "streams", "temperature"], FILES


def test_every_example_passes_the_pre_flight_check():
    for name in FILES:
        sweeps, reports = check(name)
        assert sweeps, f"examples/{name}.py has no EXAMPLES"
        assert all(r.ok for r in reports), f"examples/{name}.py:\n{format_preflight(reports)}"
        print(f"   examples/{name}.py: {len(sweeps)} measurements, all valid")


def test_the_examples_use_what_they_say():
    _, magnet = check("magnet")
    assert all("mips" in r.instruments for r in magnet), "the magnet examples sweep the field"
    _, pulses = check("pulses")
    assert all("awg" in r.instruments for r in pulses) and [r.swept is not None for r in pulses][-2:] == [True, True]
    _, timed = check("against_time")
    assert [sorted(r.instruments) for r in timed] == [["proteox"], ["mfli", "proteox"], ["mfli", "proteox"], ["mfli"],
                                                      ["proteox"], ["mfli"]]
    assert [r.points for r in timed[-2:]] == [1, 1], "the last two are one-off readings"
    sweeps, fridge = check("temperature")
    assert [s.fridge_control() for s in sweeps] == ["T_mc", "T_mc", "T_mc", "P_mc"]
    assert [sorted(r.instruments) for r in fridge] == [["mfli", "proteox"]] * 3 + [["proteox"]]
    assert all(r.seconds.get("fridge", 0) > 0 for r in fridge), "each counts its stability waits"
    sweeps, lockin = check("lockin_axes")
    assert [list(s.lockin_axes()) for s in sweeps] == [["amplitude"], ["frequency"], ["time_constant"], ["settle"]]
    assert [r.instruments for r in lockin] == [{"mfli"}] * 4
    sweeps, harmonics = check("harmonics")
    assert [[a.describe() for a in s.acquisitions() if a.describe() != "Temperature(T_mc)"] for s in sweeps] == [
        ["Demod()", "Demod(1, harmonic=1)"]] + [["Demod()", "Demod(1, harmonic=2)", "Demod(2, harmonic=3)",
                                                  "Demod(3, harmonic=4)"]] * 2
    assert not [w for r in harmonics for w in r.warnings if "mains" in w or "MFLI's" in w], "clear of the mains"
    sweeps, heater = check("heater")
    assert [s.wiring_names() for s in sweeps] == [["V_hg", "V_h"], ["V_h", "V_hg"], ["V_hg", "V_h"], ["V_hg", "V_h"]]
    assert [sorted(r.instruments) for r in heater] == [["mfli", "proteox"]] * 2 + [["mfli"]] * 2


if __name__ == "__main__":
    run_tests(globals())
