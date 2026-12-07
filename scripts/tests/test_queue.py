"""
The queue (engine/queue.py) and the new main.py, on simulated instruments. No instruments needed.

Run from the scripts folder:      python tests/test_queue.py

Checked:
  - a queue runs in order, each measurement with its own lock-in settings, applied with the bias off;
  - attended, Ctrl+C or an error stops the whole queue (the rest are skipped) and the summary says so;
  - unattended, a question gets its safe answer: that measurement stops with nothing moved, and the queue goes
    on; an error with the cleanup completed: the queue goes on; the cleanup NOT completed, a field sweep that
    had started, or Ctrl+C: the whole queue stops;
  - a measurement that doesn't use the lock-in doesn't get its settings applied (nor touch the MFLI at all);
  - after a measurement that sweeps lock-in settings, the next starts with its own settings on the MFLI, not the
    axes' last values (the amplitude, time constant, frequency and order, as sent);
  - main.py's queue and settings pass every check without connecting anything, and the low-settling
    warning appears (without stopping anything) when it should.
"""

import contextlib
import io
import json
import signal

import helpers  # noqa: F401  (sets up the import path)
from helpers import LIMITS, STEPS, keyboard, no_waiting, run_tests, saved_data, temporary_experiment

from qcodes.station import Station  # noqa: E402
from qcodes.dataset import load_by_id  # noqa: E402

from config.settings import magnet_settings, resolve_settings  # noqa: E402
from config.user_config import UserConfig  # noqa: E402
from config.wiring import resolve_wiring  # noqa: E402
import core.setup_mfli as setup_mod  # noqa: E402
from core.utils import lin  # noqa: E402
from engine.acquire import Temperature  # noqa: E402
import engine.sweep as eng  # noqa: E402
from engine.preflight import format_preflight, preflight, preflight_queue  # noqa: E402
from engine.queue import run_queue  # noqa: E402
from engine.sweep import Axis, Sweep  # noqa: E402
import measurements.instrument_helpers.mfli as mfli_mod  # noqa: E402
import measurements.instrument_helpers.mips as mips_mod  # noqa: E402
from simulated.mfli import FakeMFLI  # noqa: E402
from simulated.mips import FakeGRPZ, FakeMiPS, clock  # noqa: E402

no_waiting(eng, mfli_mod)
mips_mod.time = clock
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


class _Demodulator:
    """The simulated demodulator's filter (logged in the MFLI's events), a recorder for its other nodes."""
    def __init__(self, fake):
        self._fake = fake
    def __getattr__(self, name):
        return getattr(self._fake, name) if name in ("timeconstant", "order") else _Recorder(name)


class _LockinWithFilter(_Lockin):
    """_Lockin, with the oscillator and the demodulator's filter on the simulated MFLI too: what the set-up sends
    them is logged, like the outputs."""
    def __getattr__(self, name):
        if name == "oscs":
            return self._fake.oscs
        if name == "demods":
            return [_Demodulator(self._fake.demods[0])]
        return super().__getattr__(name)


def run(queue=QUEUE, prepare=None, unattended=False, answers=None, magnet=None):
    """Run a queue on a simulated MFLI (and magnet). Returns (outcome, results, the MFLI, what each set-up saw);
    results is None if the queue raised (the summary was still shown)."""
    settings = resolve_settings([s.lockin for s in queue], lockin={**SETUP, **LOCKIN}, lockin_presets=PRESETS)
    station = Station()
    station.mfli = FakeMFLI(settings[0].config)
    station.mips = FakeMiPS(FakeGRPZ(**(magnet or {})))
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

    with keyboard() as (_, printed):
        try:
            results = run_queue(station, EXP, queue, settings, wiring=STANDARD, magnet=MAGNET, voltage_steps=STEPS,
                                device_limits=LIMITS, extra_metadata={"note": "queue test"}, unattended=unattended,
                                answers=answers, apply_settings=apply_settings)
            return "completed", results, station.mfli, applied
        except BaseException as e:
            return type(e).__name__, None, station.mfli, applied
        finally:
            SUMMARY[:] = [line.split()[1] for line in printed if line[:5].strip().rstrip(".").isdigit()]


SUMMARY = []      # the first word of each measurement's status in the last queue's summary (completed / stopped / skipped)


def failing_sample(at, error=ConnectionError("simulated: MFLI connection lost"), then_cleanup_fails=False):
    """The `at`-th demodulator sample of the queue raises `error` (optionally, the bias can't be set after that)."""
    def prepare(mfli):
        original, count, failing = mfli.demods[0].sample, [0], {"now": False}
        def sample():
            count[0] += 1
            if count[0] == at:
                failing["now"] = then_cleanup_fails
                raise error
            return original()
        mfli.demods[0].sample = sample
        if then_cleanup_fails:
            mfli.sigouts[0].fail_offset_when = lambda v: failing["now"]
    return prepare


def test_a_queue_runs_in_order_each_with_its_own_settings():
    outcome, results, mfli, applied = run()
    assert outcome == "completed" and [r.status for r in results] == ["completed"] * 4, (outcome, results)
    assert [a["frequency"] for a in applied] == [0, 79.0, 79.0, 79.0]
    assert not any(a["bias_on"] for a in applied), "settings are only applied with the bias output off"
    datasets = [load_by_id(r.run_id) for r in results]
    modes = [ds.metadata["mfli_mode"] for ds in datasets]
    amplitudes = [json.loads(ds.metadata["config_mfli"])["sigout"]["amplitude_device"] for ds in datasets]
    assert modes == ["DC", "AC", "AC", "AC"] and amplitudes == [30e-6, 30e-6, 10e-6, 20e-6], (modes, amplitudes)
    assert "I" in saved_data(datasets[0]) and "dIdV" in saved_data(datasets[1]), \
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


def test_unattended_a_question_stops_that_measurement_with_nothing_moved_and_the_queue_goes_on():
    def gate_outside_limits(mfli):
        mfli.auxouts[0]._offset = 7.5
        mfli.events.clear()
    outcome, results, mfli, applied = run(prepare=gate_outside_limits, unattended=True)
    moved = [e for e in mfli.events if e[0].endswith(".offset") or e[0].endswith(".on")]
    assert outcome == "completed" and len(applied) == 4 and not moved, (outcome, moved[:3])
    assert all(r.status.startswith("stopped (UserAbort") for r in results), [r.status for r in results]
    # with the answer set in advance, the gate is ramped to its limit once, and every measurement then runs
    outcome, results, _, _ = run(prepare=gate_outside_limits, unattended=True, answers={"gate_outside_limits": "r"})
    assert outcome == "completed" and [r.status for r in results] == ["completed"] * 4, [r.status for r in results]


def test_unattended_an_error_with_the_cleanup_done_and_the_queue_goes_on():
    outcome, results, mfli, applied = run(prepare=failing_sample(2), unattended=True)
    statuses = [r.status for r in results]
    assert outcome == "completed" and len(applied) == 4, (outcome, statuses)
    assert statuses[0] == "stopped (ConnectionError: simulated: MFLI connection lost)" and statuses[1:] == ["completed"] * 3
    assert results[0].run_id is None and all(r.run_id is not None for r in results[1:])
    assert mfli.sigouts[0]._offset == 0.0 and not mfli.sigouts[0]._on and mfli.auxouts[0]._offset == 0.1


def test_unattended_the_queue_still_stops_when_it_must():
    # the cleanup did not complete (the bias can't be ramped to 0): the rest are skipped
    outcome, _, mfli, applied = run(prepare=failing_sample(2, then_cleanup_fails=True), unattended=True)
    assert outcome == "ConnectionError" and len(applied) == 1 and SUMMARY == ["stopped", "skipped", "skipped", "skipped"], \
        (outcome, SUMMARY)
    # Ctrl+C
    def ctrl_c(mfli):
        original = mfli.demods[0].sample
        def sample():
            signal.raise_signal(signal.SIGINT)
            return original()
        mfli.demods[0].sample = sample
    outcome, _, _, applied = run(prepare=ctrl_c, unattended=True)
    assert outcome == "KeyboardInterrupt" and len(applied) == 1 and SUMMARY[1:] == ["skipped"] * 3, (outcome, SUMMARY)
    # a field sweep that had started: the magnet is left holding, so the queue stops
    field = Sweep(name="gate_vs_field", axes=[Axis(control="field_z", values=[0.0, 1e-3, 2e-3]),
                                             Axis(control="V_g", values=lin(0.2, 0.3, 3))],
                  hold={"V_sd": 1e-3}, end={"V_g": 0.1, "field_z": 0.0}, lockin="dIdV")
    outcome, _, _, applied = run(queue=[field, QUEUE[0]], unattended=True, magnet={"clamp_on_target": 1e-3})
    assert outcome == "RuntimeError" and SUMMARY == ["stopped", "skipped"], (outcome, SUMMARY)
    # ...but a field sweep refused before anything moved doesn't stop it
    beyond = Sweep(name="too_far", axes=[Axis(control="field_z", values=[0.0, 9.5]), Axis(control="V_g", values=[0.2])],
                   hold={"V_sd": 1e-3}, end={"V_g": 0.1, "field_z": 0.0}, lockin="dIdV")
    outcome, results, _, _ = run(queue=[beyond, QUEUE[0]], unattended=True)
    assert outcome == "completed" and [r.status.split()[0] for r in results] == ["stopped", "completed"], results


def test_attended_an_error_stops_the_queue_and_the_summary_says_so():
    outcome, _, _, applied = run(prepare=failing_sample(2))
    assert outcome == "ConnectionError" and len(applied) == 1 and SUMMARY == ["stopped", "skipped", "skipped", "skipped"]


def test_a_measurement_without_the_lock_in_gets_no_settings_and_leaves_the_outputs():
    class Fridge:
        def fresh(self, name):
            return (0.0125, 1.8e9)
        def metadata(self):
            return {"fridge_T_mc_start": 0.0125}
    heating = Sweep(name="heating", axes=[Axis(control="time", every=1.0, duration=5)], acquire=[Temperature("T_mc")])
    settings = resolve_settings([None, None], lockin={**SETUP, **LOCKIN}, lockin_presets=PRESETS)
    station = Station()
    station.mfli = FakeMFLI(settings[0].config)
    station.mfli.auxouts[0]._offset = 0.4
    commands_when_applied = []         # how many MFLI commands had been sent when settings were applied
    with keyboard():
        results = run_queue(station, EXP, [heating, QUEUE[0]], settings, wiring=STANDARD, magnet=MAGNET,
                            voltage_steps=STEPS, device_limits=LIMITS, extra_metadata={}, fridge=Fridge(),
                            apply_settings=lambda st, config, wiring: commands_when_applied.append(len(st.mfli.events)))
    assert [r.status for r in results] == ["completed", "completed"], [r.status for r in results]
    assert commands_when_applied == [0], "settings only for the second; the first sent nothing to the MFLI"
    first = load_by_id(results[0].run_id)
    assert first.metadata["fridge_T_mc_start"] == 0.0125 and sorted(saved_data(first)) == ["T_mc", "T_mc_time"]
    assert "config_mfli" not in first.metadata and "V_g_end" not in first.metadata


def test_main_py_passes_every_check_without_connecting_anything():
    import main
    settings = resolve_settings([s.lockin for s in main.queue], lockin=main.lockin,
                                lockin_presets=main.lockin_presets, swept=[s.lockin_axes() for s in main.queue])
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
    py_compile.compile("main.py", doraise=True)


def test_main_py_gives_run_main_every_setting():
    import ast
    import inspect
    import main
    from engine.run import run_main
    takes = list(inspect.signature(run_main).parameters)
    calls = [node for node in ast.walk(ast.parse(open("main.py", encoding="utf-8").read()))
             if isinstance(node, ast.Call) and getattr(node.func, "id", None) == "run_main"]
    assert len(calls) == 1, "main.py should call run_main once"
    given = {k.arg: ast.unparse(k.value) for k in calls[0].keywords}    # main.py's call is read, never run
    assert sorted(given) == sorted(takes), f"missing: {set(takes) - set(given)}, unknown: {set(given) - set(takes)}"
    assert given.pop("command_line") == "sys.argv[1:]", "what was typed after python main.py (e.g. --simulate)"
    assert all(name == value for name, value in given.items()), "each setting passed under its own name"
    takes.remove("command_line")
    missing = [name for name in takes if not hasattr(main, name)]
    assert not missing, f"main.py has no {missing}"
    settings = {name: getattr(main, name) for name in takes}
    shown = io.StringIO()
    with contextlib.redirect_stdout(shown):
        code = run_main(**{**settings, "database_path": ""})       # stops before anything (no log, no instrument)
    assert code == 1 and "Set database_path" in shown.getvalue()


def test_a_low_settling_warning_is_shown_but_does_not_stop_anything():
    sweep = QUEUE[0]
    low = resolve_settings([{"order": 8, "settle": 5}], lockin={**SETUP, **LOCKIN}, lockin_presets=PRESETS)[0]
    ok = resolve_settings([{"order": 8, "settle": 16}], lockin={**SETUP, **LOCKIN}, lockin_presets=PRESETS)[0]
    warned = preflight(sweep, wiring=STANDARD, config=UserConfig(mfli=low.config), voltage_steps=STEPS, device_limits=LIMITS)
    fine = preflight(sweep, wiring=STANDARD, config=UserConfig(mfli=ok.config), voltage_steps=STEPS, device_limits=LIMITS)
    assert warned.ok and warned.warnings and "only settled to <50%" in warned.warnings[0] and "99% needs 16" in warned.warnings[0]
    assert fine.ok and not [w for w in fine.warnings if "settled" in w]
    assert "WARNING: Each point is read after 5 time constants" in format_preflight([warned])


def test_a_lockin_axis_leaves_nothing_in_force_for_the_next_measurement():
    """After a measurement that sweeps lock-in settings, the next one starts with its OWN settings on the MFLI, not
    the axis's last values: the queue applies every setting before each measurement that uses the lock-in. (The
    amplitude, time constant, frequency and order, as sent; settle is only the wait, worked out afresh each time.)"""
    hold, end = {"V_g": 0.25, "V_sd": 0.0}, {"V_g": 0.25}
    queue = [Sweep(name="amplitude_and_tc", axes=[Axis(control="lockin.amplitude", values=[10e-6, 50e-6]),
                                                  Axis(control="lockin.time_constant", values=[0.03, 0.003])],
                   hold=hold, end=end, lockin="dIdV"),
             Sweep(name="frequency_and_order", axes=[Axis(control="lockin.frequency", values=[137.0, 229.0]),
                                                     Axis(control="lockin.order", values=[1, 8])],
                   hold=hold, end=end, lockin="dIdV"),
             Sweep(name="iv", axes=[Axis(control="V_sd", values=[0.0, 1e-3])], hold={"V_g": 0.25}, end=end,
                   lockin="dIdV")]
    settings = resolve_settings([s.lockin for s in queue], lockin={**SETUP, **LOCKIN}, lockin_presets=PRESETS,
                                swept=[s.lockin_axes() for s in queue])
    station = Station()
    station.mfli = FakeMFLI(settings[0].config)
    applied = []

    def apply_settings(st, config, wiring):
        """The real set-up, with what it sends the oscillator and the demodulator's filter logged too."""
        applied.append(len(st.mfli.events))
        stand_in = type("Station", (), {})()
        stand_in.mfli = _LockinWithFilter(st.mfli)
        stand_in.components = {"mfli": stand_in.mfli}
        setup_mod.apply_lockin_config(stand_in, config, wiring)
        st.mfli.demods[0].cfg = config.mfli

    with keyboard():
        results = run_queue(station, EXP, queue, settings, wiring=STANDARD, magnet=MAGNET, voltage_steps=STEPS,
                            device_limits=LIMITS, extra_metadata={}, apply_settings=apply_settings)
    assert [result.status for result in results] == ["completed"] * 3, results
    events = station.mfli.events

    def in_force(at: int) -> dict:
        """The last value sent of each command before events[at]."""
        found = {}
        for command, value, *_ in events[:at]:
            found[command] = value
        return found

    def switched_on(number: int) -> int:
        return next(i for i in range(applied[number], len(events)) if events[i][:2] == ("sigout0.on", True))
    amplitude, tc, frequency, order = "sigout0.amplitudes[0]", "demods0.timeconstant", "oscs0.freq", "demods0.order"
    left = in_force(applied[1])                      # as the first measurement left them: its axes' last values
    assert (left[amplitude], left[tc]) == (50e-6 * 1000, 0.003), left
    second = in_force(switched_on(1))
    assert (second[amplitude], second[tc]) == (30e-6 * 1000, 0.01), "its own amplitude and time constant"
    assert (second[frequency], second[order]) == (137.0, 1), "its axes' first values"
    left = in_force(applied[2])
    assert (left[frequency], left[order]) == (229.0, 8), left
    third = in_force(switched_on(2))
    assert (third[amplitude], third[tc], third[frequency], third[order]) == (30e-6 * 1000, 0.01, 79.0, 4), third


if __name__ == "__main__":
    run_tests(globals())
