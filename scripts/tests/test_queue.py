"""
The queue (engine/queue.py) and the new main.py, on simulated instruments. No instruments needed.

Run from the scripts folder:      python tests/test_queue.py

Checked:
  - a queue runs in order, each measurement with its own lock-in settings, applied with the bias off;
  - Ctrl+C or an error stops the whole queue (the rest are skipped) and the summary says so;
  - unattended, a question gets its safe answer and the queue stops with nothing moved;
  - main.py's queue and settings pass every check without connecting anything, and the low-settling
    warning appears (without stopping anything) when it should.
"""

import json
import signal

import helpers  # noqa: F401  (sets up the import path)
from helpers import LIMITS, STEPS, keyboard, no_waiting, run_tests, temporary_experiment

import qcodes as qc  # noqa: E402
from qcodes.dataset import load_by_id  # noqa: E402

from config.settings import magnet_settings, resolve_settings  # noqa: E402
from config.user_config import UserConfig  # noqa: E402
from config.wiring import resolve_wiring  # noqa: E402
import core.setup_mfli as setup_mod  # noqa: E402
from core.safety import UserAbort  # noqa: E402
from core.utils import lin  # noqa: E402
import engine.sweep as eng  # noqa: E402
from engine.preflight import format_preflight, preflight, preflight_queue  # noqa: E402
from engine.queue import run_queue  # noqa: E402
from engine.sweep import Axis, Sweep  # noqa: E402
import measurements.instrument_helpers.mfli as mfli_mod  # noqa: E402
from fake_mfli import FakeMFLI  # noqa: E402

no_waiting(eng, mfli_mod)
EXP = temporary_experiment("queue")
STANDARD = resolve_wiring("standard", {"sigout": 1000}, 1e-7)
SETUP = {"input": "sigin", "sigin_range": 0.03, "sigin_coupling": "ac", "sigin_differential": False,
         "sigin_50ohm": False, "sigin_scaling": 1.0, "currin_range": 1e-5, "currin_scaling": 1.0,
         "sigout_range": 10.0, "sigout_differential": False, "sigout_50ohm": False, "float_inputs": False}
LOCKIN = {"frequency": 79.0, "amplitude": 30e-6, "time_constant": 0.01, "order": 4, "settle": 10, "rate": 2000,
          "harmonic": 1, "sinc": False}
PRESETS = {"current": {"frequency": 0}, "dIdV": {"frequency": 79.0}}
MAGNET = magnet_settings({"ramp_rate": 0.1, "max_field": 8.0})
CS_AXES = [Axis(control="V_g", values=lin(0.2, 0.3, 3)), Axis(control="V_sd", values=lin(-1e-3, 1e-3, 3))]
QUEUE = [Sweep(name="IV_sweep", axes=[Axis(control="V_sd", values=lin(-2e-3, 2e-3, 5))], hold={"V_g": 0.25},
               end={"V_g": 0.3}, lockin="current"),
         Sweep(name="dIdV_map", axes=CS_AXES, end={"V_g": 0.1}, plot_x="V_sd", lockin="dIdV"),
         *[Sweep(name=f"dIdV_map_{a * 1e6:g}uV", axes=CS_AXES, end={"V_g": 0.1}, plot_x="V_sd",
                 lockin={"preset": "dIdV", "amplitude": a}) for a in (10e-6, 20e-6)]]


class _Recorder:
    def __init__(self, path=""):
        self._path = path
    def __getattr__(self, name):
        return _Recorder(f"{self._path}.{name}")
    def __getitem__(self, i):
        return _Recorder(f"{self._path}[{i}]")
    def __call__(self, *args):
        return 0


class _Lockin:
    """The simulated MFLI for the outputs, a recorder for every other node the set-up touches."""
    def __init__(self, fake):
        self._fake = fake
    def __getattr__(self, name):
        return getattr(self._fake, name) if name in ("sigouts", "auxouts") else _Recorder(name)


def run(queue=QUEUE, prepare=None, unattended=False, answers=None):
    """Run a queue on a simulated MFLI. Returns (outcome, results or None, the MFLI, what each set-up saw)."""
    settings = resolve_settings([s.lockin for s in queue], lockin={**SETUP, **LOCKIN}, lockin_presets=PRESETS)
    station = qc.Station()
    station.mfli = FakeMFLI(settings[0].config)
    if prepare:
        prepare(station.mfli)
    applied = []

    def apply_settings(st, config, wiring):
        """The real lock-in set-up (on the simulated outputs), and the simulated readout follows the new settings."""
        applied.append({"bias_on": st.mfli.sigouts[0]._on, "frequency": config.mfli.oscillator.frequency})
        stand_in = type("Station", (), {})()
        stand_in.mfli = _Lockin(st.mfli)
        stand_in.components = {"mfli": stand_in.mfli}
        setup_mod.apply_lockin_config(stand_in, config, wiring)
        st.mfli.demods[0].cfg = config.mfli

    with keyboard():
        try:
            results = run_queue(station, EXP, queue, settings, wiring=STANDARD, magnet=MAGNET, voltage_steps=STEPS,
                                device_limits=LIMITS, extra_metadata={"note": "queue test"}, unattended=unattended,
                                answers=answers, apply_settings=apply_settings)
            return "completed", results, station.mfli, applied
        except BaseException as e:
            return type(e).__name__, None, station.mfli, applied


def test_a_queue_runs_in_order_each_with_its_own_settings():
    outcome, results, mfli, applied = run()
    assert outcome == "completed" and [r.status for r in results] == ["completed"] * 4, (outcome, results)
    assert [a["frequency"] for a in applied] == [0, 79.0, 79.0, 79.0]
    assert not any(a["bias_on"] for a in applied), "settings are only applied with the bias output off"
    datasets = [load_by_id(r.run_id) for r in results]
    modes = [ds.metadata["mfli_mode"] for ds in datasets]
    amplitudes = [json.loads(ds.metadata["config_mfli"])["sigout"]["amplitude_device"] for ds in datasets]
    assert modes == ["DC", "AC", "AC", "AC"] and amplitudes == [30e-6, 30e-6, 10e-6, 20e-6], (modes, amplitudes)
    assert "I" in datasets[0].get_parameter_data() and "dIdV" in datasets[1].get_parameter_data(), \
        "a current map first, then dI/dV maps"
    assert [ds.name.split(" |")[0] for ds in datasets] == ["IV_sweep", "dIdV_map", "dIdV_map_10uV", "dIdV_map_20uV"]
    assert mfli.sigouts[0]._offset == 0.0 and not mfli.sigouts[0]._on and mfli.auxouts[0]._offset == 0.1


def test_ctrl_c_stops_the_whole_queue():
    def ctrl_c_in_the_second(mfli):
        original, count = mfli.demods[0].sample, [0]
        def sample():
            count[0] += 1
            if count[0] == 5 + 4:            # 5 points in the first measurement, then the 4th of the second
                signal.raise_signal(signal.SIGINT)
            return original()
        mfli.demods[0].sample = sample
    outcome, _, mfli, applied = run(prepare=ctrl_c_in_the_second)
    assert outcome == "KeyboardInterrupt" and len(applied) == 2, (outcome, len(applied))
    assert mfli.sigouts[0]._offset == 0.0 and not mfli.sigouts[0]._on, "the running measurement made everything safe"


def test_an_error_stops_the_whole_queue():
    def error_in_the_first(mfli):
        original, count = mfli.demods[0].sample, [0]
        def sample():
            count[0] += 1
            if count[0] == 2:
                raise ConnectionError("simulated: MFLI connection lost")
            return original()
        mfli.demods[0].sample = sample
    outcome, _, mfli, applied = run(prepare=error_in_the_first)
    assert outcome == "ConnectionError" and len(applied) == 1, (outcome, len(applied))


def test_unattended_a_question_stops_the_queue_with_nothing_moved():
    def gate_outside_limits(mfli):
        mfli.auxouts[0]._offset = 7.5
        mfli.events.clear()
    outcome, _, mfli, applied = run(prepare=gate_outside_limits, unattended=True)
    moved = [e for e in mfli.events if e[0].endswith(".offset") or e[0].endswith(".on")]
    assert outcome == "UserAbort" and len(applied) == 1 and not moved, (outcome, moved[:3])


def test_main_py_passes_every_check_without_connecting_anything():
    import main
    settings = resolve_settings([s.lockin for s in main.queue], lockin=main.lockin,
                                lockin_presets=main.lockin_presets)
    magnet = magnet_settings(main.magnet_setup)
    wiring = resolve_wiring(main.wiring, main.dividers, main.amp_sensitivity)
    reports = preflight_queue(main.queue, wiring=wiring, config=[UserConfig(mfli=s.config, mips=magnet) for s in settings],
                              voltage_steps=main.voltage_steps, device_limits=main.device_limits,
                              pulses=main.pulses, awg_lines=main.awg_lines)
    # Problems would stop the run; warnings are shown but you decide (your queue may have some on purpose)
    assert all(r.ok for r in reports), format_preflight(reports)
    for name, changes in main.lockin_presets.items():                 # the presets settle properly too
        s = resolve_settings([name], lockin=main.lockin, lockin_presets=main.lockin_presets)
        r = preflight(main.queue[0], wiring=wiring, config=UserConfig(mfli=s[0].config, mips=magnet),
                      voltage_steps=main.voltage_steps, device_limits=main.device_limits,
                      pulses=main.pulses, awg_lines=main.awg_lines)
        unsettled = [w for w in r.warnings if "only settled" in w]
        assert r.ok and not unsettled, f"preset {name}: {r.problems + unsettled}"
    import py_compile
    for script in ("main.py", "main_classic.py"):
        py_compile.compile(script, doraise=True)


def test_a_low_settling_warning_is_shown_but_does_not_stop_anything():
    sweep = QUEUE[0]
    low = resolve_settings([{"order": 8, "settle": 5}], lockin={**SETUP, **LOCKIN}, lockin_presets=PRESETS)[0]
    ok = resolve_settings([{"order": 8, "settle": 16}], lockin={**SETUP, **LOCKIN}, lockin_presets=PRESETS)[0]
    warned = preflight(sweep, wiring=STANDARD, config=UserConfig(mfli=low.config), voltage_steps=STEPS, device_limits=LIMITS)
    fine = preflight(sweep, wiring=STANDARD, config=UserConfig(mfli=ok.config), voltage_steps=STEPS, device_limits=LIMITS)
    assert warned.ok and warned.warnings and "only settled to <50%" in warned.warnings[0] and "99% needs 16" in warned.warnings[0]
    assert fine.ok and not [w for w in fine.warnings if "settled" in w]
    assert "WARNING: Each point is read after 5 time constants" in format_preflight([warned])


if __name__ == "__main__":
    run_tests(globals())
