"""
The sweep engine (engine/sweep.py) against what the original measurement scripts did (measurements/*.py, removed
2026-11-23 once the engine had been checked on hardware).

Run from the scripts folder:      python tests/test_engine_matches_old_scripts.py
(or all the tests at once:        python tests/run_all.py)

Every scenario runs through the engine on a fresh SIMULATED lock-in (simulated/mfli.py) and, for field sweeps,
a simulated magnet (simulated/mips.py), and is compared with what the original script did in the same scenario,
recorded in tests/recordings/original_scripts.json just before the scripts were removed (the recording was
checked: the scripts gave exactly the same on a second run, and the engine matched it). Everything observable
is compared:
    every command sent to the lock-in and the magnet, in order; the total settling time; the saved data;
    which axis is stored first; the metadata; the dataset name; how the run ended; the final output state.
The scenarios include Ctrl+C, refusals before anything moves, a gate starting outside its limits, a failed
cleanup and the auxout DC-bias wirings. A final test breaks the engine on purpose and checks that the
comparison notices.

The only differences allowed are the ones made on purpose, listed in ALLOWED below. A change to the engine that
alters what it does in these scenarios fails here: if the change is intended, this test is where to say so.

Uses fixed settings (fixed_config), so the result never depends on what was last run.
"""

import builtins
import json
import logging
import os
import signal
import sys
import tempfile

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))   # the scripts folder
sys.path.insert(0, HERE)                    # the simulated instruments
logging.basicConfig(level=logging.CRITICAL)

from qcodes.station import Station  # noqa: E402
from qcodes.dataset import initialise_or_create_database_at, load_or_create_experiment, load_by_id  # noqa: E402

from config.wiring import resolve_wiring  # noqa: E402
from core.utils import lin  # noqa: E402
import engine.sweep as eng  # noqa: E402
from engine.sweep import Axis, Sweep, run_sweep  # noqa: E402
import measurements.instrument_helpers.mfli as mfli_mod  # noqa: E402
import measurements.instrument_helpers.mips as mips_mod  # noqa: E402
from simulated.mfli import FakeMFLI, check_rules  # noqa: E402
from simulated.mips import FakeGRPZ, FakeMiPS, clock  # noqa: E402
from helpers import LIMITS, NoSleep, STEPS, fixed_config, no_waiting, saved_data  # noqa: E402


# ---------------------------------------------------------------- no real waiting, no progress bars

no_waiting(mfli_mod, eng)       # the waits are added up in NoSleep.total instead (they are compared too)
mips_mod.time = clock

with open(os.path.join(HERE, "recordings", "original_scripts.json"), encoding="utf-8") as _f:
    RECORDED = json.load(_f)["recordings"]      # "<test>: <scenario>" -> what the original script did

_answers = []
builtins.input = lambda prompt="": (_answers.pop(0) if _answers else "a")

initialise_or_create_database_at(os.path.join(tempfile.mkdtemp(), "engine_vs_old.db"))
EXP = load_or_create_experiment("engine_vs_old", sample_name="simulated")

W_STD = resolve_wiring("standard", {"sigout": 1000}, 1e-7)
W_EXT = resolve_wiring({"V_sd": "aux2", "V_ac": "sigout", "V_g": "aux3"}, {"sigout": 1e5, "aux2": 1}, 1e-7)
W_ADD = resolve_wiring({"V_sd": "aux2+add", "V_ac": "sigout", "V_g": "aux3"}, {"sigout": 1000}, 1e-7)

# Differences made on purpose: metadata the engine adds, and old metadata names it renamed
ALLOWED = {"added": {"V_g_hysteretic", "V_sd_hysteretic", "V_sd_zigzag", "V_g_zigzag",
                     "V_sd_limit_low", "V_sd_limit_high"},          # V_sd's limits: decision 21, 2026-12-09
           "renamed": {"gate_hysteretic": "V_g_hysteretic", "field_hysteretic": "field_z_hysteretic"},
           # settings removed from the saved instrument settings since the recording: (metadata key, section, name)
           "removed settings": [("config_mfli", "sigout", "add")],   # SigoutConfig.add: unused, removed 2026-12-01
           # messages reworded since the recording: (old text, new text) in how a run ended
           "reworded": [("(device_limits in main.py)", "(device_limits in my_setup/device.py)")]}   # 2026-12-02


def simulated_mfli(cfg, wiring):
    if wiring is W_EXT:
        return FakeMFLI(cfg.mfli, divider=1e5, route=("aux", 2, 1.0), add_gated=False, gate_aux=3)
    if wiring is W_ADD:
        mfli = FakeMFLI(cfg.mfli, divider=1000, route=("aux_add", 2), add_gated=False, gate_aux=3)
        mfli.sigouts[0]._add = True
        return mfli
    return FakeMFLI(cfg.mfli)


def observe(call, wiring=W_STD, freq=79.0, prepare=None, inputs=(), magnet=None):
    """Run `call(station, config)` on fresh simulated instruments and return everything observable."""
    cfg = fixed_config(freq)
    clock.t = 0.0
    station = Station()
    station.mfli = simulated_mfli(cfg, wiring)
    station.mips = FakeMiPS(FakeGRPZ(**(magnet or {})))
    if prepare:
        prepare(station)
    _answers[:] = list(inputs)
    NoSleep.total = 0.0
    n_before = len(EXP.data_sets())
    try:
        call(station, cfg)
        outcome = "completed"
    except BaseException as e:            # Ctrl+C and refusals are outcomes to compare too
        outcome = f"{type(e).__name__}: {str(e)[:300]}"
    grpz = station.mips.GRPZ
    seen = {"outcome": outcome, "slept": round(NoSleep.total, 9), "magnet clock": round(clock.t, 6),
            "commands": [(c, round(v, 12) if isinstance(v, float) else v) for c, v, *_ in station.mfli.events],
            "magnet commands": list(grpz.log), "magnet end": (grpz.ramp_status(), grpz.field()),
            "final": (station.mfli.sigouts[0]._on, station.mfli.sigouts[0]._offset,
                      [a._offset for a in station.mfli.auxouts])}
    if len(EXP.data_sets()) > n_before:
        ds = load_by_id(EXP.last_data_set().run_id)
        data = saved_data(ds)
        seen["data"] = {dep: {p: np.round(np.asarray(v, float), 12).tolist() for p, v in sorted(cols.items())}
                        for dep, cols in sorted(data.items())}
        seen["stored order"] = {name: spec.depends_on for name, spec in sorted(ds.paramspecs.items())}
        metadata = dict(ds.metadata)
        if "measurement_exception" in metadata:   # a traceback: file names and line numbers differ, the error doesn't
            metadata["measurement_exception"] = metadata["measurement_exception"].strip().splitlines()[-1]
        seen.update(metadata=metadata, name=ds.name, rows=ds.number_of_results, completed=ds.completed)
    return seen, station


def differences(old: dict, new: dict, name_may_differ: bool = False) -> list[str]:
    """What differs between two observations, apart from the differences made on purpose (ALLOWED)."""
    old, new = dict(old), dict(new)
    for was, now in ALLOWED["reworded"]:
        old["outcome"] = old["outcome"].replace(was, now)
    if "metadata" in old and "metadata" in new:
        old["metadata"] = {ALLOWED["renamed"].get(k, k): v for k, v in old["metadata"].items()}
        new["metadata"] = {k: v for k, v in new["metadata"].items()
                           if not (k in ALLOWED["added"] and k not in old["metadata"])}
        for key, section, name in ALLOWED["removed settings"]:     # compared as settings, not as JSON text
            if key in old["metadata"] and key in new["metadata"]:
                recorded = json.loads(old["metadata"][key])
                recorded.get(section, {}).pop(name, None)
                old["metadata"][key], new["metadata"][key] = recorded, json.loads(new["metadata"][key])
    if name_may_differ:
        new["name"] = old.get("name")
    found = [key for key in sorted(set(old) | set(new)) if old.get(key) != new.get(key)]
    if "metadata" in found:
        keys = sorted(k for k in set(old["metadata"]) | set(new["metadata"])
                      if old["metadata"].get(k) != new["metadata"].get(k))
        found[found.index("metadata")] = f"metadata{keys}"
    return found


def compare(key, new_call, **observe_options) -> list[str]:
    """The engine in one scenario against the recording of the original script ("<test>: <scenario>")."""
    name_may_differ = observe_options.pop("name_may_differ", False)
    old = RECORDED[key]
    seen, _ = observe(new_call, **observe_options)
    new = json.loads(json.dumps(seen))           # in the form the recording was stored in
    found = differences(old, new, name_may_differ)
    rows = f"{old['rows']} rows" if "rows" in old else "no dataset"
    label = key.split(": ", 1)[1]
    print(f"   [{'SAME' if not found else 'DIFFERENT'}] {label:50s} {len(old['commands']):3d} commands, {rows}, "
          f"{old['outcome'][:34]}" + (f"   <-- differs in: {found}" if found else ""))
    return found


# ---------------------------------------------------------------- situations to start from

def ctrl_c_at_sample(n):
    def prepare(station):
        original, count = station.mfli.demods[0].sample, [0]
        def sample():
            count[0] += 1
            if count[0] == n:
                signal.raise_signal(signal.SIGINT)
            return original()
        station.mfli.demods[0].sample = sample
    return prepare


def bias_already_on(station):
    station.mfli.sigouts[0]._on, station.mfli.sigouts[0]._offset = True, 2.0


def gate_outside_limits(station):
    station.mfli.auxouts[0]._offset = 7.5


def leftover_dc_on_aux2(station):
    station.mfli.auxouts[2]._offset = 3.0


def cleanup_fails_after_sample(n):
    def prepare(station):
        failing = {"now": False}
        original, count = station.mfli.demods[0].sample, [0]
        def sample():
            count[0] += 1
            if count[0] == n:
                failing["now"] = True
            return original()
        station.mfli.demods[0].sample = sample
        station.mfli.sigouts[0].fail_offset_when = lambda v: failing["now"]
    return prepare


# ---------------------------------------------------------------- the measurements, through the engine
# (the same descriptions the original scripts were compared with; their side is the recording)

def gate_trace(gate, bias, end, hysteretic, wiring=W_STD):
    return lambda st, c: run_sweep(st, EXP, Sweep(name="gate_trace", axes=[Axis(control="V_g", values=gate, hysteretic=hysteretic)],
                                                  hold={"V_sd": bias}, end={"V_g": end}),
                                   voltage_steps=STEPS, extra_metadata={"note": "x"}, config=c, device_limits=LIMITS, wiring=wiring)


def iv_sweep(bias, gate, end, hysteretic, wiring=W_STD):
    return lambda st, c: run_sweep(st, EXP, Sweep(name="IV_sweep", axes=[Axis(control="V_sd", values=bias, hysteretic=hysteretic)],
                                                  hold={"V_g": gate}, end={"V_g": end}),
                                   voltage_steps=STEPS, extra_metadata={"note": "x"}, config=c, device_limits=LIMITS, wiring=wiring)


def charge_stability(bias, gate, end, wiring=W_STD, **inner_options):
    sweep = lambda: Sweep(name="charge_stability", axes=[Axis(control="V_g", values=gate),
                                                         Axis(control="V_sd", values=bias, **inner_options)],
                          end={"V_g": end}, plot_x="V_g")      # the original script: (V_sd, V_g) -> gate on x
    return lambda st, c: run_sweep(st, EXP, sweep(), voltage_steps=STEPS, extra_metadata={"note": "x"}, config=c,
                                   device_limits=LIMITS, wiring=wiring)


GATES_FIELD = lin(0.2, 0.3, 3)


def field_sweep(fields, end_field, pause, field_hysteretic, gate_hysteretic, first_wait=0):
    sweep = lambda: Sweep(name="gate_trace_vs_field",
                          axes=[Axis(control="field_z", values=fields, hysteretic=field_hysteretic, pause=pause, first_wait=first_wait),
                                Axis(control="V_g", values=GATES_FIELD, hysteretic=gate_hysteretic)],
                          hold={"V_sd": 2e-3}, end={"V_g": 0.1, "field_z": end_field}, plot_x="V_g")   # original: (B_z, V_g)
    return lambda st, c: run_sweep(st, EXP, sweep(), voltage_steps=STEPS, extra_metadata={"note": "x"}, config=c,
                                   device_limits=LIMITS, wiring=W_STD)


G, B = lin(0.2, 0.3, 5), lin(-2e-3, 2e-3, 5)
G4 = lin(0.2, 0.3, 4)
F = [0.0, 1e-3, 2e-3]


# ---------------------------------------------------------------- the tests

def test_one_axis_gate_trace_and_iv_sweep():
    found = []
    for label, pair, options in [
        ("gate trace, lock-in, there and back", gate_trace(G, 2e-3, 0.1, True), {}),
        ("gate trace, DC", gate_trace(G, 2e-3, 0.1, False), {"freq": 0.0}),
        ("IV, lock-in", iv_sweep(B, 0.25, 0.1, False), {}),
        ("IV, DC, there and back", iv_sweep(B, 0.25, 0.1, True), {"freq": 0.0}),
        ("IV, Ctrl+C at the 3rd point", iv_sweep(B, 0.25, 0.1, False), {"prepare": ctrl_c_at_sample(3)}),
        ("IV, bias output already on at 2 V", iv_sweep(B, 0.25, 0.1, False), {"prepare": bias_already_on}),
        ("gate trace, gate starts outside limits, 'r'", gate_trace(G, 2e-3, 0.1, False), {"prepare": gate_outside_limits, "inputs": ["r"]}),
        ("gate trace, gate starts outside limits, abort", gate_trace(G, 2e-3, 0.1, False), {"prepare": gate_outside_limits, "inputs": ["a"]}),
        ("gate trace, cleanup fails", gate_trace(G, 2e-3, 0.1, False), {"prepare": cleanup_fails_after_sample(4)}),
        ("gate trace, bias too large: refused", gate_trace(G, 20e-3, 0.1, False), {}),
        ("gate trace, gate beyond limits: refused", gate_trace(lin(5, 7, 5), 2e-3, 0.1, False), {}),
        ("IV, end gate beyond limits: refused", iv_sweep(B, 0.25, 9.0, False), {}),
        ("gate trace, DC bias on aux2 (external), lock-in", gate_trace(G, 2e-3, 0.1, False, W_EXT), {"wiring": W_EXT}),
        ("gate trace, DC bias on aux2 (external), DC", gate_trace(G, 2e-3, 0.1, False, W_EXT), {"wiring": W_EXT, "freq": 0.0}),
        ("IV, DC bias on aux2 + add, lock-in", iv_sweep(B, 0.25, 0.1, False, W_ADD), {"wiring": W_ADD}),
        ("IV, aux2 + add with 3 V left on aux2", iv_sweep(B, 0.25, 0.1, False, W_ADD), {"wiring": W_ADD, "prepare": leftover_dc_on_aux2}),
    ]:
        found += compare(f"test_one_axis_gate_trace_and_iv_sweep: {label}", pair, **options)
    assert not found, f"the engine differs from gate_trace.py / IV_sweep.py: {found}"


def test_two_axes_charge_stability():
    found = []
    for label, pair, options in [
        ("charge stability, lock-in", charge_stability(B, G4, 0.1), {}),
        ("charge stability, DC", charge_stability(B, G4, 0.1), {"freq": 0.0}),
        ("Ctrl+C at the 7th point", charge_stability(B, G4, 0.1), {"prepare": ctrl_c_at_sample(7)}),
        ("bias output already on at 2 V", charge_stability(B, G4, 0.1), {"prepare": bias_already_on}),
        ("gate starts outside limits, 'r'", charge_stability(B, G4, 0.1), {"prepare": gate_outside_limits, "inputs": ["r"]}),
        ("cleanup fails", charge_stability(B, G4, 0.1), {"prepare": cleanup_fails_after_sample(5)}),
        ("bias too large: refused", charge_stability(lin(-20e-3, 20e-3, 5), G4, 0.1), {}),
        ("gate beyond limits: refused", charge_stability(B, lin(5, 7, 4), 0.1), {}),
        ("DC bias on aux2 (external), lock-in", charge_stability(B, G4, 0.1, W_EXT), {"wiring": W_EXT}),
        ("DC bias on aux2 + add, DC", charge_stability(B, G4, 0.1, W_ADD), {"wiring": W_ADD, "freq": 0.0}),
    ]:
        found += compare(f"test_two_axes_charge_stability: {label}", pair, **options)
    assert not found, f"the engine differs from charge_stability.py: {found}"


def test_two_axis_options_plot_x_and_zigzag():
    """Options the original scripts didn't have: which axis is stored first, and zigzag lines."""
    def stored_first(plot_x):
        sweep = Sweep(name="cs", axes=[Axis(control="V_g", values=G4), Axis(control="V_sd", values=B)],
                      end={"V_g": 0.1}, plot_x=plot_x)
        seen, _ = observe(lambda st, c: run_sweep(st, EXP, sweep, voltage_steps=STEPS, extra_metadata={}, config=c,
                                                  device_limits=LIMITS, wiring=W_STD))
        return seen["stored order"]["dIdV"]
    assert stored_first("V_sd") == "V_g, V_sd" and stored_first("V_g") == "V_sd, V_g" and stored_first(None) == "V_g, V_sd"

    plain, _ = observe(charge_stability(B, G4, 0.1))
    zig, station = observe(charge_stability(B, G4, 0.1, zigzag=True))
    points = lambda seen: sorted(zip(seen["data"]["dIdV"]["V_g"], seen["data"]["dIdV"]["V_sd"]))
    order = [round(v * 1e3, 6) for v in zig["data"]["dIdV"]["V_sd"]]
    assert points(plain) == points(zig), "zigzag must measure exactly the same points, once each"
    assert order[:10] == [-2, -1, 0, 1, 2, 2, 1, 0, -1, -2], f"every other line backwards: {order[:10]}"
    assert len(zig["commands"]) < len(plain["commands"]), "zigzag avoids the fly-back between lines"
    assert zig["metadata"]["V_sd_zigzag"] == "True"
    problems = check_rules(station.mfli, G4[0], 0.1, 1e-3, expect_gate_end=True)
    assert not problems, problems
    print("   [PASS] plot_x registers the chosen axis last (plottr's x); zigzag: same points, fewer steps, switching rules hold")


def test_field_sweeps():
    found = []
    for label, pair, options in [
        ("field sweep, ends at 0 T", field_sweep(F, 0.0, 0, False, False), {}),
        ("field sweep, pause 5 s, ends at 1 mT", field_sweep(F, 1e-3, 5, False, False), {}),
        ("extra wait of 30 s after the first ramp", field_sweep([1e-3, 2e-3], 0.0, 0, False, False, first_wait=30), {}),
        ("field and gate both there and back", field_sweep(F, 0.0, 0, True, True), {"name_may_differ": True}),
        ("Ctrl+C during a gate sweep", field_sweep(F, 0.0, 0, False, False), {"prepare": ctrl_c_at_sample(5)}),
        ("Ctrl+C while the field ramps to 2 mT", field_sweep(F, 0.0, 0, False, False), {"magnet": {"ctrl_c_while_ramping_to": 2e-3}}),
        ("Ctrl+C during the final ramp to the end field", field_sweep(F, 5e-3, 0, False, False), {"magnet": {"ctrl_c_while_ramping_to": 5e-3}}),
        ("magnet goes to CLAMP at 1 mT (error)", field_sweep(F, 0.0, 0, False, False), {"magnet": {"clamp_on_target": 1e-3}}),
        ("field beyond the magnet's limit: refused", field_sweep([0.0, 9.5], 0.0, 0, False, False), {}),
        ("end field beyond the limit: refused", field_sweep(F, 9.5, 0, False, False), {}),
        ("gate starts outside limits, abort", field_sweep(F, 0.0, 0, False, False), {"prepare": gate_outside_limits, "inputs": ["a"]}),
    ]:
        found += compare(f"test_field_sweeps: {label}", pair, **options)
    assert not found, f"the engine differs from gate_trace_as_function_of_field.py: {found}"


def test_the_comparison_notices_a_broken_engine():
    """Break the engine on purpose in four ways; each must show up as a difference."""
    faults = {}

    class HalfSleep:
        @staticmethod
        def sleep(dt):
            NoSleep.total += dt / 2
    faults["waits half the settling time"] = (lambda: setattr(eng, "time", HalfSleep), lambda: setattr(eng, "time", NoSleep),
                                             gate_trace(G, 2e-3, 0.1, False), {})
    original_ramp = eng.ramp_metadata
    faults["forgets the ramp settings in the metadata"] = (lambda: setattr(eng, "ramp_metadata", lambda s: {}),
                                                         lambda: setattr(eng, "ramp_metadata", original_ramp),
                                                         iv_sweep(B, 0.25, 0.1, False), {})
    original_outputs = eng.MFLIOutputs

    class BiasBeforeGate(original_outputs):
        def prepare(self, used=()):
            super().prepare(used)
            self.bias_on()
            self.V_sd(1e-3)
    faults["switches the bias on before the gate moves"] = (lambda: setattr(eng, "MFLIOutputs", BiasBeforeGate),
                                                           lambda: setattr(eng, "MFLIOutputs", original_outputs),
                                                           charge_stability(B, G4, 0.1), {})
    original_hold = eng.hold_field
    faults["doesn't hold the magnet when stopped"] = (lambda: setattr(eng, "hold_field", lambda grpz: None),
                                                     lambda: setattr(eng, "hold_field", original_hold),
                                                     field_sweep(F, 0.0, 0, False, False),
                                                     {"prepare": ctrl_c_at_sample(5)})
    missed = []
    for fault, (break_it, mend_it, pair, options) in faults.items():
        break_it()
        try:
            found = compare(f"test_the_comparison_notices_a_broken_engine: engine {fault}", pair, **dict(options))
        finally:
            mend_it()
        if not found:
            missed.append(fault)
    assert not missed, f"the comparison did NOT notice: {missed}"
    print("   (each DIFFERENT above is expected: the engine was broken on purpose, and the comparison noticed)")


if __name__ == "__main__":
    tests = [(n, f) for n, f in globals().items() if n.startswith("test_") and callable(f)]
    failed = 0
    for name, fn in tests:
        print(f"{name}:")
        try:
            fn()
            print(f"[PASS] {name}\n")
        except AssertionError as e:
            failed += 1
            print(f"[FAIL] {name}: {e}\n")
    print(f"{len(tests) - failed}/{len(tests)} passed")
    sys.exit(1 if failed else 0)
