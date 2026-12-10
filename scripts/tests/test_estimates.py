"""
The pre-flight's time estimates (engine/preflight.py), against a recording: every number of every estimate (and its
warnings and problems) for every measurement in scripts/examples/, each file as one queue, checked as a real run
checks it (engine/check.py's check_queue). No instruments needed.

Recorded on 2026-12-06, before lock-in settings became axes (docs/design_controls.md, stage 3): that work changes how
the estimate counts the wait per point, and a measurement with no lock-in axis must keep exactly the same estimate.
The settings are fixed here (a copy of my_setup/'s on that day), so editing your own settings changes nothing.

Run from the scripts folder:      python tests/test_estimates.py
Record again:                     python tests/test_estimates.py --record
--record only ADDS measurements (an example added) and drops those gone (an example removed): it refuses if any
measurement already recorded has a different estimate, so a change can't slip into the recording along with a new
example. For a deliberate change to an estimate, check what differs (the test lists it), then delete
tests/recordings/estimates.json and record it again.
"""

import glob
import importlib
import json
import math
import os
import sys

import helpers  # noqa: F401  (sets up the import path)
from helpers import HERE, SCRIPTS, run_tests

from engine.check import check_queue  # noqa: E402
from pulses.shapes import FGen, Levels, ThreeLevel, TwoLevel  # noqa: E402

RECORDING = os.path.join(HERE, "recordings", "estimates.json")
EXAMPLES = sorted(os.path.splitext(os.path.basename(path))[0]
                  for path in glob.glob(os.path.join(SCRIPTS, "examples", "*.py")) if not path.endswith("__init__.py"))

# my_setup/ as it was on 2026-12-06
SETTINGS = dict(
    acquire_always=[], wiring="standard", dividers={"sigout": 1000}, amp_sensitivity=1e-7, unattended_answers={},
    lockin={"frequency": 229.0, "amplitude": 30e-6, "time_constant": 0.1, "order": 4, "settle": 10, "rate": 2000,
            "harmonic": 1, "sinc": False, "input": "sigin", "sigin_range": 0.03, "sigin_coupling": "dc",
            "sigin_differential": False, "sigin_50ohm": False, "sigin_scaling": 1.0, "currin_range": 1e-5,
            "currin_scaling": 1.0, "sigout_range": 10.0, "sigout_differential": False, "sigout_50ohm": False,
            "float_inputs": False},
    lockin_presets={"current": {"frequency": 0, "time_constant": 0.1, "order": 4, "settle": 10},
                    "dIdV": {"frequency": 223.0, "time_constant": 0.1, "order": 4, "settle": 10}},
    magnet_setup={"ramp_rate": 0.1, "max_field": 8.0},
    voltage_steps={"gate_increment": 50e-3, "gate_pause": 50e-3, "bias_increment": 1e-3, "bias_pause": 50e-3},
    device_limits={"V_g": (-6.0, 6.0), "T_mc": (0.0, 1.5), "P_mc": (0.0, 1e-4)},
    awg_lines={1: {"gate": "V_g", "tee_tau": 1.1e-3, "cable": {"attenuation_dB": 13}}},
    pulses={"square": TwoLevel(low=0.0, high=5e-3, t_low=50e-6, t_high=50e-6),
            "elzerman": ThreeLevel(empty=(0.0, 1e-3), load=(8e-3, 2e-3), read=(4e-3, 1e-3),
                                   marker_on="read", marker_lead=10e-6, dc_shift=True),
            "ramped": Levels(steps=[("up", "ramp", 0.0, 5e-3, 20e-6), ("top", 5e-3, 200e-6),
                                    ("down", "ramp", 5e-3, 0.0, 20e-6), ("rest", 0.0, 200e-6)]),
            "sine": FGen(shape="sine", frequency=100e3, vpp=2e-3)},
    temperature_settle={"tolerance_percent": 2.0, "tolerance_K": 0.5e-3, "stable_for": 60, "timeout": 3600,
                        "power_wait": 300},
)


def estimates() -> dict:
    """{"<example file> <n>: <dataset name>": {points, seconds, warnings, problems}} for every example measurement."""
    found = {}
    for name in EXAMPLES:
        module = importlib.import_module(f"examples.{name}")
        checked = check_queue(queue=module.EXAMPLES, **{**SETTINGS, **getattr(module, "SETUP", {})})   # (heater.py)
        for number, (sweep, report) in enumerate(zip(checked.queue, checked.reports), start=1):
            found[f"{name} {number}: {sweep.dataset_name()}"] = {
                "points": report.points, "seconds": report.seconds,
                "warnings": report.warnings, "problems": report.problems}
    return json.loads(json.dumps(found))          # (as it reads back from the file)


def differences(before, after, where: str = "") -> list[str]:
    """Every place `after` differs from `before`: numbers to 12 significant digits, everything else exactly."""
    if isinstance(before, dict) and isinstance(after, dict):
        found = []
        for key in [*before, *[k for k in after if k not in before]]:
            if key not in after:
                found.append(f"{where}{key}: gone")
            elif key not in before:
                found.append(f"{where}{key}: new")
            else:
                found += differences(before[key], after[key], f"{where}{key} / ")
        return found
    numbers = (int, float)
    if isinstance(before, numbers) and isinstance(after, numbers) and not isinstance(before, bool):
        same = math.isclose(before, after, rel_tol=1e-12, abs_tol=1e-12)
    else:
        same = before == after
    return [] if same else [f"{where.removesuffix(' / ')}: {before!r} -> {after!r}"]


def recorded() -> dict:
    with open(RECORDING, encoding="utf-8") as f:
        return json.load(f)


def test_the_estimates_are_as_recorded():
    found = differences(recorded(), estimates())
    assert not found, (f"{len(found)} difference(s) from the recording (tests/recordings/estimates.json):\n  "
                       + "\n  ".join(found[:30]))
    print(f"   {len(recorded())} measurements, every number as recorded")


def test_the_comparison_notices_a_change():
    before = recorded()
    after = json.loads(json.dumps(before))
    one = next(measurement for measurement in after.values() if measurement["seconds"].get("settling"))
    one["seconds"]["settling"] *= 1 + 1e-9
    one["warnings"].append("a new warning")
    assert len(differences(before, after)) == 2, differences(before, after)
    del after[next(iter(after))]
    assert differences(before, after)[0].endswith(": gone")


if __name__ == "__main__":
    if "--record" in sys.argv:
        found = estimates()
        if found != estimates():
            raise SystemExit("Two runs gave different estimates: not recorded.")
        if os.path.exists(RECORDING):
            before = recorded()
            changed = [d for name in before if name in found for d in differences(before[name], found[name], f"{name} / ")]
            if changed:
                raise SystemExit("Not recorded: estimates already recorded have changed (if that is deliberate, "
                                 "delete tests/recordings/estimates.json and record again):\n  " + "\n  ".join(changed))
        os.makedirs(os.path.dirname(RECORDING), exist_ok=True)
        with open(RECORDING, "w", encoding="utf-8") as f:
            json.dump(found, f, indent=1)
        print(f"Recorded {len(found)} measurements in {RECORDING}")
    else:
        run_tests(globals())
