"""
python main.py --simulate (engine/run.py, simulated/lab.py): the queue and settings as written, run by the real code
on simulated instruments. No instruments needed.

Run from the scripts folder:      python tests/test_simulate.py

Checked:
  - a queue runs into the simulated lab's own database (not database_path), every log line says [SIMULATED], and
    every run's metadata says simulated; the data is the simulated device's (a resistor: I = V/R, dI/dV = 1/R);
  - fast: the waits are skipped (an hour against time takes seconds), and every module that waits is made fast;
  - every example (examples/*.py, the large axes thinned) runs, simulated, with no question but the usual two;
  - a wiring with more outputs (a heater's bias and gate in more_outputs): a measurement that switches the heater
    on and off runs, and one that doesn't use it doesn't move it, warns if it was left on, and records where it was;
  - the real lab is left alone: the real wiring record is never read or written, and afterwards (also after an
    error) every module has its real clock back and the environment is as it was;
  - --real-time only goes with --simulate.
"""

import ast
import builtins
import contextlib
import glob
import importlib
import inspect
import io
import json
import os
import re
import tempfile
import time

import numpy as np

import helpers  # noqa: F401  (sets up the import path)
from helpers import SCRIPTS, refused, run_tests, saved_data

from qcodes.dataset import load_by_id  # noqa: E402

import main  # noqa: E402
import simulated.lab as lab_mod  # noqa: E402
from engine.acquire import Demod  # noqa: E402
from engine.run import parse_command_line, run_main  # noqa: E402
from engine.sweep import At, Axis, Sweep  # noqa: E402
from simulated.mfli import R_DEVICE  # noqa: E402

lab_mod.FOLDER = tempfile.mkdtemp(prefix="test_simulate_")
REAL_STATE = os.path.join(lab_mod.FOLDER, "real_wiring_record")     # stands in for the real record's folder
os.environ["LAB_SCRIPTS_STATE_DIR"] = REAL_STATE
SETTINGS = {name: getattr(main, name) for name in inspect.signature(run_main).parameters if name != "command_line"}
USUAL = ("Choose c / r / a: ", "Press Enter to start, or type q to quit: ")   # the wiring (first run only), start


def simulate(queue, *options, start="", **changes):
    """run_main on `queue` with main.py's settings (and `changes`), simulated. Returns (exit code, the prompts
    asked, everything shown, the run ids in the summary)."""
    asked = []

    def answer(prompt=""):
        asked.append(prompt)
        if prompt.startswith("Choose c / r / a"):
            return "c"                                    # the cables match (asked once: the record is kept)
        if prompt.startswith("Press Enter to start"):
            return start
        return "a"

    shown, original = io.StringIO(), builtins.input
    builtins.input = answer
    try:
        with contextlib.redirect_stdout(shown), contextlib.redirect_stderr(shown):
            code = run_main(**{**SETTINGS, **changes, "queue": queue}, command_line=["--simulate", *options])
    finally:
        builtins.input = original
    text = shown.getvalue()
    summary = re.findall(r"^ +\d+\. completed +run id (\d+)", text, flags=re.MULTILINE)    # the QUEUE SUMMARY's lines
    return code, asked, text, [int(n) for n in summary]


def thinned(sweep, most=21):
    """The same measurement with at most about `most` values per axis (the first and last kept)."""
    def thin(values):
        values = list(values)
        if len(values) <= most:
            return values
        step = -(-len(values) // most)
        return values[::step] + ([values[-1]] if (len(values) - 1) % step else [])
    axes = [axis if axis.control == "time" else axis.model_copy(update={"values": thin(axis.values)})
            for axis in sweep.axes]
    return sweep.model_copy(update={"axes": axes})


def on_the_simulated_clock() -> list[str]:
    """The FAST_MODULES whose `time` isn't the time module (should be none, outside a simulated run)."""
    return [name for name in lab_mod.FAST_MODULES if importlib.import_module(name).time is not time]


IV_DC = Sweep(name="IV_dc", axes=[Axis(control="V_sd", values=[-1e-3, -5e-4, 0.0, 5e-4, 1e-3])],
              hold={"V_g": 0.5}, end={"V_g": 0.5}, lockin="current")
GATE_AC = Sweep(name="gate_ac", axes=[Axis(control="V_g", values=[0.4, 0.5, 0.6])], hold={"V_sd": 5e-6},
                end={"V_g": 0.4}, lockin="dIdV")


def test_every_module_that_waits_is_made_fast():
    """(First, so a module left out fails here at once, rather than making the runs below wait in real time.)"""
    not_used = {"instruments.proteox": "the real fridge: replaced by the simulated one",
                "core.run_lock": "a wait of at most a second before refusing, at the start: nothing to simulate"}
    waiting = set()
    for path in glob.glob(os.path.join(SCRIPTS, "**", "*.py"), recursive=True):
        relative = os.path.relpath(path, SCRIPTS)
        if os.sep not in relative or relative.split(os.sep)[0] in ("tests", "simulated", "reference", "tools"):
            continue                       # the scripts at the top and in tools/, the tests, the simulation itself
        with open(path, encoding="utf-8") as f:
            tree = ast.parse(f.read())
        if any(isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "sleep"
               and isinstance(node.func.value, ast.Name) and node.func.value.id == "time" for node in ast.walk(tree)):
            waiting.add(relative[:-3].replace(os.sep, "."))             # it calls time.sleep(...) (not just says it)
    missing = waiting - set(lab_mod.FAST_MODULES) - set(not_used)
    assert not missing, f"these modules wait but are not in FAST_MODULES (simulated/lab.py): {sorted(missing)}"
    assert set(lab_mod.FAST_MODULES) >= waiting - set(not_used) and "engine.sweep" in waiting, sorted(waiting)


def test_a_queue_runs_into_its_own_database_marked_simulated():
    elsewhere = os.path.join(tempfile.mkdtemp(), "must_not_be_created.db")
    code, asked, text, runs = simulate([IV_DC, GATE_AC], database_path=elsewhere)
    assert code == 0 and len(runs) == 2 and "2 of 2 completed." in text, text[-2000:]
    assert set(asked) <= set(USUAL), asked
    assert not os.path.exists(elsewhere), "database_path is not used by a simulated run"
    assert os.path.exists(os.path.join(lab_mod.FOLDER, "simulated.db")), "the simulated lab's own database"
    screen = text[text.rindex("SIMULATED RUN"):]
    assert "READY TO START" in screen, "the confirmation screen starts by saying it is simulated"
    log_lines = [line for line in text.splitlines() if re.match(r"\d\d:\d\d:\d\d  ", line)]
    assert log_lines and all("[SIMULATED] " in line for line in log_lines), [l for l in log_lines if "[SIM" not in l]
    for run_id in runs:
        dataset = load_by_id(run_id)
        assert os.path.samefile(dataset.path_to_db, os.path.join(lab_mod.FOLDER, "simulated.db"))
        assert dataset.metadata["simulated"] == "True"
    current = saved_data(load_by_id(runs[0]), "I")["I"]          # the resistor: I = V/R
    assert len(current["I"]) == 5, current
    for v, i in zip(current["V_sd"], current["I"]):
        assert abs(i - v / R_DEVICE) <= 1e-12 * abs(v / R_DEVICE) + 1e-18, (v, i)
    conductance = saved_data(load_by_id(runs[1]), "dIdV")["dIdV"]["dIdV"]
    assert len(conductance) == 3 and all(abs(g * R_DEVICE - 1) < 1e-9 for g in conductance), conductance


def test_a_lockin_amplitude_axis_runs_simulated():
    """The whole path (docs/design_controls.md, stage 3): the queue starts the measurement at the axis's first
    amplitude (config/settings.py), the run steps it between lines, and the simulated lock-in measures the amplitude
    actually set on its sigout: the same dI/dV at every amplitude, the current in proportion to it."""
    sweep = Sweep(name="iv_vs_amplitude", axes=[Axis(control="lockin.amplitude", values=[10e-6, 20e-6, 50e-6]),
                                                Axis(control="V_sd", values=[0.0, 1e-3])],
                  hold={"V_g": 0.5}, end={"V_g": 0.5}, lockin="dIdV")
    code, _, text, runs = simulate([sweep])
    assert code == 0 and len(runs) == 1, text[-2000:]
    data = saved_data(load_by_id(runs[0]), "dIdV", "demod_X")
    assert all(abs(g * R_DEVICE - 1) < 1e-9 for g in data["dIdV"]["dIdV"]), data["dIdV"]
    x = data["demod_X"]["demod_X"]
    assert abs(x[2] / x[0] - 2) < 1e-9 and abs(x[4] / x[0] - 5) < 1e-9, x
    assert "amplitude swept 10 to 50 uV at the device" in text, "the run's log says so"


def test_a_lockin_frequency_axis_runs_simulated():
    """The same for the frequency, written with the DC preset: the axis makes it a lock-in measurement from the start
    (the simulated lock-in measures dI/dV only when its frequency is above 0), at every frequency."""
    sweep = Sweep(name="iv_vs_frequency", axes=[Axis(control="lockin.frequency", values=[79.0, 137.0]),
                                                Axis(control="V_sd", values=[0.0, 1e-3])],
                  hold={"V_g": 0.5}, end={"V_g": 0.5}, lockin="current")
    code, _, text, runs = simulate([sweep])
    assert code == 0 and len(runs) == 1, text[-2000:]
    data = saved_data(load_by_id(runs[0]), "dIdV")["dIdV"]
    assert list(data["lockin_frequency"]) == [79.0, 79.0, 137.0, 137.0], data
    assert all(abs(g * R_DEVICE - 1) < 1e-9 for g in data["dIdV"]), data
    assert "frequency swept 79 to 137 Hz" in text, "the run's log says so"


def test_a_lockin_time_constant_axis_runs_simulated():
    """The same for the time constant: the queue, the run, and the wait per point that follows it (the log gives
    its range, worked out from the axis)."""
    sweep = Sweep(name="iv_vs_tc", axes=[Axis(control="lockin.time_constant", values=[0.03, 0.003]),
                                         Axis(control="V_sd", values=[0.0, 1e-3])],
                  hold={"V_g": 0.5}, end={"V_g": 0.5}, lockin="dIdV")
    code, _, text, runs = simulate([sweep])
    assert code == 0 and len(runs) == 1, text[-2000:]
    data = saved_data(load_by_id(runs[0]), "dIdV")["dIdV"]
    assert list(data["lockin_time_constant"]) == [0.03, 0.03, 0.003, 0.003], data
    assert all(abs(g * R_DEVICE - 1) < 1e-9 for g in data["dIdV"]), data
    assert "TC swept 0.003 to 0.03 s" in text and "per point, as the axis sets it" in text, "the run's log says so"


def test_harmonics_run_simulated():
    """Demodulators 1 to 3 at harmonics (engine/acquire.py), the whole path: the queue, the pre-flight, the run. The
    simulated lab's resistor reads at harmonic 1 what demodulator 0 reads, and nothing at the 2nd."""
    sweep = Sweep(name="iv_harmonics", axes=[Axis(control="V_sd", values=[0.0, 1e-3])], hold={"V_g": 0.5},
                  end={"V_g": 0.5}, lockin="dIdV", acquire=[Demod(), Demod(1, harmonic=1), Demod(2, harmonic=2)])
    code, _, text, runs = simulate([sweep])
    assert code == 0 and len(runs) == 1, text[-2000:]
    data = saved_data(load_by_id(runs[0]))
    assert all(abs(g * R_DEVICE - 1) < 1e-9 for g in data["dIdV"]["dIdV"]), data["dIdV"]
    assert list(data["demod1_X"]["demod1_X"]) == list(data["demod_X"]["demod_X"]), "harmonic 1"
    assert all(r == 0.0 for r in data["demod2_R"]["demod2_R"]), "a resistor: no 2nd harmonic"
    assert "Acquiring: Demod(), Demod(1, harmonic=1), Demod(2, harmonic=2)" in text, "the run's log says so"


def test_qcodes_is_given_the_shape_of_each_measurement():
    field_map = Sweep(name="field_map", axes=[Axis(control="field_z", values=[0.0, 0.01]),
                                              Axis(control="V_g", values=[0.4, 0.5, 0.6])],
                      hold={"V_sd": 5e-6}, end={"V_g": 0.4, "field_z": 0.0}, lockin="dIdV")
    code, _, text, runs = simulate([field_map])
    assert code == 0 and len(runs) == 1, text[-2000:]
    dataset = load_by_id(runs[0])
    shapes = dataset.description.shapes
    assert shapes["dIdV"] == (2, 3) and shapes["demod_X"] == (2, 3), shapes
    assert shapes["Field_measured"] == (2,), "the measured field: one per field step"
    grid = dataset.get_parameter_data("dIdV")["dIdV"]          # a completed map comes back as a grid
    assert grid["dIdV"].shape == (2, 3) and list(grid["V_g"][1]) == [0.4, 0.5, 0.6], grid


def test_the_waits_are_skipped():
    hour = Sweep(name="an_hour", axes=[Axis(control="time", every=10.0, duration=3600.0)],
                 hold={"V_g": 0.5, "V_sd": 1e-4}, end={"V_g": 0.5}, lockin="current")
    start = time.perf_counter()
    code, _, text, runs = simulate([hour])
    assert code == 0 and len(runs) == 1, text[-2000:]
    assert time.perf_counter() - start < 60, "an hour against time should take seconds when simulated"
    times = saved_data(load_by_id(runs[0]), "I")["I"]["time"]
    assert len(times) == 361 and abs(times[-1] - 3600.0) < 1e-6, (len(times), times[-1])


def test_every_example_runs_simulated():
    for path in sorted(glob.glob(os.path.join(SCRIPTS, "examples", "*.py"))):
        name = os.path.splitext(os.path.basename(path))[0]
        module = importlib.import_module(f"examples.{name}")
        sweeps = [thinned(sweep) for sweep in module.EXAMPLES]
        setup = getattr(module, "SETUP", {})         # (a setup of its own, e.g. examples/heater.py: in a lab of its own)
        original = lab_mod.FOLDER
        if setup:
            lab_mod.FOLDER = tempfile.mkdtemp(prefix=f"test_simulate_{name}_")
        try:
            code, asked, text, runs = simulate(sweeps, **setup)
        finally:
            lab_mod.FOLDER = original
        assert code == 0, f"examples/{name}.py:\n{text[-3000:]}"
        assert f"{len(sweeps)} of {len(sweeps)} completed." in text, f"examples/{name}.py:\n{text[-3000:]}"
        assert set(asked) <= set(USUAL), f"examples/{name}.py asked {asked}"
        assert all(load_by_id(run_id).metadata["simulated"] == "True" for run_id in runs)
        print(f"   examples/{name}.py: {len(sweeps)} measurements, all completed (simulated)")


def test_the_real_lab_is_left_alone_even_after_an_error():
    simulate([IV_DC])
    assert not os.path.exists(REAL_STATE), "the real wiring record is never read or written"
    assert os.path.exists(os.path.join(lab_mod.FOLDER, "last_wiring.yaml")), "the simulated one is kept instead"
    assert os.environ["LAB_SCRIPTS_STATE_DIR"] == REAL_STATE and not on_the_simulated_clock()
    code, _, text, runs = simulate([IV_DC], start="q")                   # quit at the confirmation screen
    assert code == 0 and not runs and not on_the_simulated_clock()
    original = lab_mod.SimulatedLab.station

    def broken(self, required, wiring):
        assert on_the_simulated_clock() == list(lab_mod.FAST_MODULES), "inside a fast run, every module has the clock"
        raise RuntimeError("simulated failure")
    lab_mod.SimulatedLab.station = broken
    try:
        refused(lambda: simulate([IV_DC]), "simulated failure", RuntimeError)
    finally:
        lab_mod.SimulatedLab.station = original
    assert not on_the_simulated_clock(), "the real clocks are back after an error"
    assert os.environ["LAB_SCRIPTS_STATE_DIR"] == REAL_STATE and not os.path.exists(REAL_STATE)


def test_the_simulated_fridge_settles_at_its_setpoint():
    clock = lab_mod.SimClock(fast=True)
    fridge = lab_mod.SimulatedFridge(clock)
    assert abs(fridge.fresh("T_mc")[0] - fridge.BASE_K) < 1e-12 and fridge.fresh("P_mc") is None
    fridge.set("T_mc", 0.1)
    clock.sleep(12.0)
    value, read_at = fridge.fresh("T_mc")
    assert abs(read_at - (clock.time() - 2.0)) < 1e-6, "read every 5 s: the latest reading is 2 s old"
    assert 0.012 < value < 0.1
    clock.sleep(600.0)
    assert abs(fridge.fresh("T_mc")[0] - 0.1) < 1e-6
    fridge.heater_off()
    clock.sleep(600.0)
    assert abs(fridge.fresh("T_mc")[0] - fridge.BASE_K) < 1e-6


def test_a_queue_runs_with_more_outputs_in_the_wiring():
    """The thermometry setup: the thermometer on "aux_dc_add", and a heater's bias and gate in more_outputs. A queue
    with a measurement that doesn't use them and one that switches the heater on and off runs (the first run on a lab
    of its own: the usual wiring question); the metadata says where they are."""
    heater = {"V_h": {"kind": "bias", "output": "aux2"}, "V_hg": {"kind": "gate", "output": "aux3"}}
    heating = Sweep(name="heater", axes=[Axis(control="time", every=1.0, duration=10)],
                    hold={"V_sd": 0.0, "V_g": 0.0, "V_h": 0.0, "V_hg": 0.5}, end={"V_g": 0.0, "V_hg": 0.0},
                    events=[At(3.0, set={"V_h": 0.01}), At(6.0, set={"V_h": 0.0})])
    original = lab_mod.FOLDER
    lab_mod.FOLDER = tempfile.mkdtemp(prefix="test_simulate_heater_")       # (a simulated lab of its own)
    try:
        code, asked, text, runs = simulate([IV_DC, heating], wiring="aux_dc_add", more_outputs=heater,
                                           dividers={"sigout": 1000, "aux2": 1})
        # Again, with the heater left on (its bias at 0.2 V, its gate at 0.3 V): a measurement that doesn't mention
        # them doesn't move them, says the bias is on, and its metadata says where they were
        stations, make_station = [], lab_mod.SimulatedLab.station

        def heater_left_on(self, required, wiring):
            station = make_station(self, required, wiring)
            station.mfli.auxouts[2].offset(0.2)
            station.mfli.auxouts[3].offset(0.3)
            stations.append(station)
            return station
        lab_mod.SimulatedLab.station = heater_left_on
        try:
            left_on = simulate([IV_DC], wiring="aux_dc_add", more_outputs=heater, dividers={"sigout": 1000, "aux2": 1})
        finally:
            lab_mod.SimulatedLab.station = make_station
    finally:
        lab_mod.FOLDER = original
    assert code == 0 and len(runs) == 2 and set(asked) <= set(USUAL), (asked, text[-2000:])
    assert ("MFLI Aux Out 3 (aux2)  output: V_h (a bias) · divider 1 · steps 1 mV / 50 ms, limits -500 mV to 500 mV "
            "(default), at the device") in text, \
        "the heater's bias, on the confirmation screen"
    meta = load_by_id(runs[0]).metadata
    assert meta["V_h_output"] == "aux2" and meta["V_hg_output"] == "aux3" and float(meta["V_h_divider"]) == 1.0, meta
    assert "V_hg_divider" not in meta and json.loads(meta["wiring_json"])["more_outputs"] == heater, meta
    assert (meta["V_h_kind"], meta["V_hg_kind"]) == ("bias", "gate"), meta
    # The steps and limits each is held to: the bias's and the gate's own kind's (none of their own here)
    assert [float(meta[f"V_h_{key}"]) for key in ("increment", "pause", "limit_low", "limit_high")] == \
        [1e-3, 50e-3, -0.5, 0.5], meta
    assert [float(meta[f"V_hg_{key}"]) for key in ("increment", "pause", "limit_low", "limit_high")] == \
        [50e-3, 50e-3, -10.0, 10.0], meta
    assert float(meta["V_h_at_start"]) == 0.0 and float(meta["V_hg_at_start"]) == 0.0, meta
    assert "V_hg_end" not in meta, "the measurement doesn't mention V_hg: it isn't left anywhere"
    # The heating: V_h as set at every point (on at 3 s, off at 6 s), V_hg held and left at its end value
    heated = load_by_id(runs[1])
    assert list(np.round(saved_data(heated)["V_h"]["V_h"], 9)) == [0.0] * 3 + [0.01] * 3 + [0.0] * 5, \
        saved_data(heated)["V_h"]["V_h"]
    assert (float(heated.metadata["V_hg"]), float(heated.metadata["V_hg_end"])) == (0.5, 0.0), heated.metadata
    assert "V_h_at_start" not in heated.metadata, "it uses both"
    code, asked, text, runs = left_on
    assert code == 0 and len(runs) == 1, text[-2000:]
    assert ("V_h (Aux Out 3 (aux2)) is at 0.2 V at the device, not 0. IV_dc doesn't use V_h, so it stays on while "
            "the gates move (to bring it to 0 V first, use it: hold={..., 'V_h': 0.0}).") in text, text[-3000:]
    meta = load_by_id(runs[0]).metadata
    assert float(meta["V_h_at_start"]) == 0.2 and float(meta["V_hg_at_start"]) == 0.3, meta
    mfli = stations[-1].mfli
    assert (mfli.auxouts[2].offset(), mfli.auxouts[3].offset()) == (0.2, 0.3), "never moved"


def test_real_time_only_goes_with_simulate():
    assert not parse_command_line(None).simulate and not parse_command_line([]).simulate
    options = parse_command_line(["--simulate", "--real-time"])
    assert options.simulate and options.real_time
    with contextlib.redirect_stderr(io.StringIO()):
        refused(lambda: parse_command_line(["--real-time"]), "2", SystemExit)
        refused(lambda: parse_command_line(["--fast"]), "2", SystemExit)


if __name__ == "__main__":
    run_tests(globals())
