"""
python main.py --check (engine/check.py): the queue checked, and what would run shown, with nothing connected.
No instruments needed.

Run from the scripts folder:      python tests/test_check.py

Checked:
  - the text printed and the data written (--json) come from the same check, and that check is the one a real run
    does first (the same reports);
  - --check connects nothing, needs no database_path, writes no log or database, and works while another program
    holds the run lock (core/run_lock.py);
  - a problem (exit code 1, listed in the text and the data); a setting that can't be understood (the error in both);
  - the wiring is compared with the one last confirmed on this PC;
  - --json only with --check; --check not with --simulate.
"""

import contextlib
import importlib
import inspect
import io
import json
import os
import subprocess
import sys
import tempfile

import helpers  # noqa: F401  (sets up the import path, and a state folder of the tests' own)
from helpers import SCRIPTS, STEPS, refused, run_tests

import main  # noqa: E402
import engine.run as run_mod  # noqa: E402
from config.wiring import resolve_wiring  # noqa: E402
from config.wiring_state import save_record  # noqa: E402
from core.run_lock import held  # noqa: E402
from engine.check import CHECK_VERSION, check_queue  # noqa: E402
from engine.run import parse_command_line, run_main  # noqa: E402
from engine.sweep import At, Axis, Sweep  # noqa: E402

SETTINGS = {name: getattr(main, name) for name in inspect.signature(run_main).parameters if name != "command_line"}
CHECK_ARGS = ("queue", "acquire_always", "wiring", "dividers", "amp_sensitivity", "lockin", "lockin_presets",
              "magnet_setup", "unattended_answers", "voltage_steps", "device_limits", "pulses", "awg_lines",
              "temperature_settle")


def check(queue=None, **changes):
    """python main.py --check --json, on main.py's settings (with `changes`). Returns (exit code, text, data).
    Anything that tries to connect an instrument fails the test."""
    path = os.path.join(tempfile.mkdtemp(), "check.json")

    def never(required_instruments):
        raise AssertionError(f"--check connected {required_instruments}")
    original, run_mod.initialise_station = run_mod.initialise_station, never
    shown = io.StringIO()
    try:
        with contextlib.redirect_stdout(shown):
            code = run_main(**{**SETTINGS, **changes, **({"queue": queue} if queue is not None else {})},
                            command_line=["--check", "--json", path])
    finally:
        run_mod.initialise_station = original
    with open(path, encoding="utf-8") as f:
        return code, shown.getvalue(), json.load(f)


def test_the_text_and_the_data_come_from_the_check_a_real_run_does_first():
    sweeps = list(importlib.import_module("examples.pulses").EXAMPLES)
    code, text, data = check(sweeps)
    assert code == 0 and data["ok"] and data["error"] is None and data["version"] == CHECK_VERSION, text
    assert data["text"].strip() in text, "the data's text is what was printed"
    assert "QUEUE CHECK (nothing connected)" in text and "READY TO START" not in text
    checked = check_queue(**{**{name: SETTINGS[name] for name in CHECK_ARGS}, "queue": sweeps})
    assert len(data["measurements"]) == len(checked.reports) == len(sweeps)
    for row, report in zip(data["measurements"], checked.reports):
        assert row["name"] == report.sweep.dataset_name() and row["name"] in text
        assert row["points"] == report.points and abs(row["seconds"] - report.total_seconds) < 1e-9
        (pulse,) = row["during"]                                       # every pulse example's pulse, in both
        assert pulse["text"].startswith("pulse ") and pulse["text"][len("pulse "):] in text, pulse["text"]
        assert row["groups"][0]["name"] == "lock-in" and row["ends"], "its lock-in settings and where it ends"
    assert abs(data["total_seconds"] - sum(r.total_seconds for r in checked.reports)) < 1e-6
    assert data["instruments"] == ["awg", "mfli"]


def test_check_connects_nothing_and_works_while_another_program_uses_the_instruments():
    folder = tempfile.mkdtemp()
    database = os.path.join(folder, "never.db")
    with held("python main.py", operator="Sam"):                   # a run in progress
        code, text, data = check(database_path=database)
        assert code == 0 and data["ok"], text
        code, _, _ = check(database_path="")                       # no database_path needed either
        assert code == 0
    assert os.listdir(folder) == [], f"--check wrote {os.listdir(folder)}"


def test_a_problem_and_a_setting_that_cant_be_understood():
    too_high = Sweep(name="gate_too_high", axes=[Axis(control="V_g", values=[0.0, 9.0])], hold={"V_sd": 5e-6},
                     end={"V_g": 0.0})
    code, text, data = check([too_high])
    assert code == 1 and not data["ok"] and data["problems"] >= 1, text
    problem = data["measurements"][0]["problems"][0]
    assert "PROBLEM: " + problem in text and "9" in problem, problem
    code, text, data = check(wiring="no_such_preset")
    assert code == 1 and not data["ok"] and "Unknown wiring preset 'no_such_preset'" in data["error"], data
    assert data["error"] in text and data["measurements"] == []


def test_the_wiring_is_compared_with_the_one_confirmed_on_this_pc():
    def on_this_pc(data):
        return {line["label"]: line for line in data["setup"]}["On this PC"]
    _, text, data = check()
    record = on_this_pc(data)
    assert record["text"].startswith("no record of the wiring on this PC yet") and not record["important"], record
    save_record(resolve_wiring("standard", {"sigout": 1000}), STEPS, confirmed="2026-12-01 10:00")
    _, text, data = check()
    record = on_this_pc(data)
    assert record["text"] == "matches the wiring confirmed on this PC on 2026-12-01 10:00", record
    assert f"Wiring on this PC: {record['text']}" in text
    _, _, data = check(wiring="aux_dc_add", dividers={"sigout": 1000})
    record = on_this_pc(data)
    assert record["text"].startswith("CHANGED since the wiring confirmed on 2026-12-01 10:00") and record["important"]


def a_main_py(execution_block: str, settings_changes: str = "") -> str:
    """A copy of main.py (its settings, then `settings_changes`) with its execution block replaced. Returns its path."""
    with open(os.path.join(SCRIPTS, "main.py"), encoding="utf-8") as f:
        settings = f.read().split("# =======================\n#     Execution block")[0]
    path = os.path.join(tempfile.mkdtemp(), "main.py")
    with open(path, "w", encoding="utf-8") as f:
        f.write(settings + settings_changes + "\n" + execution_block)
    return path


def plan_check(main_path: str):
    """python -m gui.plan_check OUT --main main_path, as the panel runs it. Returns (exit code, stderr, data or None)."""
    out = os.path.join(tempfile.mkdtemp(), "plan.json")
    run = subprocess.run([sys.executable, "-X", "utf8", "-m", "gui.plan_check", out, "--main", main_path], cwd=SCRIPTS,
                         stdin=subprocess.DEVNULL, capture_output=True, text=True, encoding="utf-8", timeout=300)
    data = None
    if os.path.exists(out):
        with open(out, encoding="utf-8") as f:
            data = json.load(f)
    return run.returncode, run.stderr, data


def test_the_panels_check_reads_main_py_and_never_runs_it():
    """Even an older main.py, whose last lines would start a real run whatever was typed: only its settings are read."""
    marker = os.path.join(tempfile.mkdtemp(), "it_ran")
    old = a_main_py(f'if __name__ == "__main__":\n    open({marker!r}, "w").write("ran")\n')
    code, stderr, data = plan_check(old)
    assert code == 0 and data is not None and data["ok"] and data["version"] == CHECK_VERSION, stderr[-2000:]
    assert not os.path.exists(marker), "main.py's execution block ran"
    assert [m["name"] for m in data["measurements"]] == [s.dataset_name() for s in main.queue]


def test_the_panels_check_with_a_typo_and_with_a_setting_it_cant_understand():
    typo = a_main_py("", settings_changes="\nqueue = [Sweep(name='broken', axes=[Axis(control='V_g', values=[0.1]]\n")
    code, stderr, data = plan_check(typo)
    assert code != 0 and data is None, "a typo: no data (so the panel never shows an old result as new)"
    assert "SyntaxError" in stderr and "main.py" in stderr and "line" in stderr, stderr[-1500:]
    unknown = a_main_py("", settings_changes="\nwiring = 'no_such_preset'\n")
    code, stderr, data = plan_check(unknown)
    assert code == 0 and not data["ok"] and "Unknown wiring preset 'no_such_preset'" in data["error"], (stderr, data)


def test_more_outputs_are_checked_and_an_older_main_py_needs_none():
    """more_outputs (my_setup/device.py) are part of the check's wiring, and the steps and limits given by name are
    checked with them: one for a name that isn't in the wiring is refused. A main.py written before them, which
    neither imports nor passes more_outputs, still checks (run_main and the panel's check use none)."""
    heater = {"V_h": {"kind": "bias", "output": "aux2"}, "V_hg": {"kind": "gate", "output": "aux3"}}
    changes = {"more_outputs": heater, "dividers": {**SETTINGS["dividers"], "aux2": 1},
               "voltage_steps": {**SETTINGS["voltage_steps"], "V_h_increment": 1.0},
               "device_limits": {**SETTINGS["device_limits"], "V_hg": (-2.0, 2.0)}}
    checked = check_queue(**{**{name: SETTINGS[name] for name in CHECK_ARGS}, **changes})
    assert list(checked.wiring.more_outputs) == ["V_h", "V_hg"] and checked.ok
    code, text, data = check(**changes)
    assert code == 0 and data["ok"], text
    assert ("MFLI Aux Out 3 (aux2)  output: V_h (a bias) · divider 1 · steps 1 V / 50 ms, limits -500 mV to 500 mV "
            "(default), at the device") in text, text
    assert "MFLI Aux Out 4 (aux3)  output: V_hg (a gate) · steps 50 mV / 50 ms, limits -2 V to 2 V, at the output" \
        in text, text
    code, text, data = check(**{**changes, "more_outputs": {"V_hg": heater["V_hg"]}})     # V_h's step, but no V_h
    assert code == 1 and "voltage_steps['V_h_increment']: there is no V_h in the wiring" in data["error"], data
    # A main.py from before more_outputs: run_main without it, and the panel's check of a main.py that has none
    path = os.path.join(tempfile.mkdtemp(), "check.json")
    older = {name: value for name, value in SETTINGS.items() if name != "more_outputs"}
    with contextlib.redirect_stdout(io.StringIO()):
        assert run_main(**older, command_line=["--check", "--json", path]) == 0
    code, stderr, data = plan_check(a_main_py("", settings_changes="\ndel more_outputs\n"))
    assert code == 0 and data is not None and data["ok"] and data["error"] is None, (stderr[-2000:], data)


def test_names_from_the_wiring_are_looked_up_by_the_check():
    """A measurement using a name from more_outputs (stage 4, step 2a): the check looks it up in the wiring. It must
    be there; a gate needs its end value, and a bias can't have one. (Running it is refused for now: step 3.)"""
    heater = {"V_h": {"kind": "bias", "output": "aux2"}, "V_hg": {"kind": "gate", "output": "aux3"}}
    changes = {"more_outputs": heater, "dividers": {**SETTINGS["dividers"], "aux2": 1}}

    def measurement(**settings):
        return Sweep(name="heater", axes=[Axis(control="V_g", values=[0.2, 0.3])],
                     **{"hold": {"V_sd": 1e-3, "V_h": 0.0, "V_hg": 1.0}, "end": {"V_g": 0.0, "V_hg": 0.0}, **settings})
    events = Sweep(name="heater_pulse", axes=[Axis(control="time", every=1.0, duration=20)],
                   hold={"V_sd": 1e-3, "V_g": 0.0, "V_h": 0.0, "V_hg": 1.0}, end={"V_g": 0.0, "V_hg": 0.0},
                   events=[At(5.0, set={"V_h": 2e-3}), At(15.0, set={"V_h": 0.0})])
    gate_axis = Sweep(name="heater_gate", axes=[Axis(control="V_hg", values=[0.0, 0.5, 1.0])],
                      hold={"V_sd": 1e-3, "V_g": 0.0, "V_h": 0.0}, end={"V_g": 0.0, "V_hg": 0.0})
    code, text, data = check([measurement(), events, gate_axis], **changes)
    assert code == 0 and data["ok"], text
    held, timed, swept = data["measurements"]
    assert "V_h = 0 V" in held["holds"] and "V_hg = 1 V" in held["holds"], held
    assert timed["events"] == ["at 5 s V_h = 0.002 V", "at 15 s V_h = 0 V"], timed
    assert len(swept["sweeps"]) == 1 and "V_hg" in str(swept["sweeps"][0]) and "V_hg 0 V" in swept["ends"], swept
    for settings, problem in (({}, "V_h isn't in the wiring (V_sd, V_g)."),
                              ({"end": {"V_g": 0.0}}, "Say where V_hg should be left afterwards: end={..., 'V_hg': ...}."),
                              ({"end": {"V_g": 0.0, "V_hg": 0.0, "V_h": 0.0}},
                               "V_h is a bias: it always ends at 0 V, so it can't be given in end.")):
        wiring = {} if not settings else changes          # (the first: main.py's wiring, with no more_outputs)
        code, text, data = check([measurement(**settings)], **wiring)
        assert code == 1 and problem in data["measurements"][0]["problems"], (problem, data["measurements"][0])
        assert "PROBLEM: " + problem in text, text


def test_the_limits_of_names_from_the_wiring_and_of_the_bias():
    """Stage 4, step 2b: every value a name from the wiring takes is checked against its limits (device_limits by
    name; else a bias's default, +/-0.5 V at the device, and a gate's auxout's +/-10 V) and its output's range (for a
    bias, +/-10 V / divider at the device), with the engine's own parameters. V_sd's limits too (2026-12-09)."""
    heater = {"V_h": {"kind": "bias", "output": "aux2"}, "V_hg": {"kind": "gate", "output": "aux3"}}
    limits = {**SETTINGS["device_limits"], "V_hg": (-2.0, 2.0)}
    changes = {"more_outputs": heater, "dividers": {**SETTINGS["dividers"], "aux2": 1}, "device_limits": limits}

    def heater_pulse(V_h=2e-3, V_hg=1.0, end_V_hg=0.0):
        return Sweep(name="heater_pulse", axes=[Axis(control="time", every=1.0, duration=20)],
                     hold={"V_sd": 1e-3, "V_g": 0.0, "V_h": 0.0, "V_hg": V_hg}, end={"V_g": 0.0, "V_hg": end_V_hg},
                     events=[At(5.0, set={"V_h": V_h}), At(15.0, set={"V_h": 0.0})])
    code, text, data = check([heater_pulse()], **changes)
    assert code == 0 and data["ok"], text
    for measurement, more, problem in (
            (heater_pulse(V_h=0.6), {}, "V_h = 0.6 V at the device is outside a bias's default limits (-0.5, 0.5) V "
                                        "(to set your own: device_limits['V_h'] in my_setup/device.py)."),
            (heater_pulse(V_h=0.1), {"device_limits": {**limits, "V_h": (0.0, 0.05)}},
             "V_h = 0.1 V at the device is outside your limits (0, 0.05) V (device_limits['V_h'] in "
             "my_setup/device.py)."),
            (heater_pulse(V_h=0.2), {"dividers": {**SETTINGS["dividers"], "aux2": 100}},
             "V_h = 0.2 V at the device is outside the allowed range of ±0.1 V. Why: Aux Out 3 (aux2) can output at "
             "most ±10 V and its divider is 100."),
            (heater_pulse(end_V_hg=3.0), {}, "This run would set V_hg to 3 V, outside V_hg's limits (-2, 2) V "
                                             "(device_limits in my_setup/device.py)."),
            (heater_pulse(V_hg=-2.5), {}, "This run would set V_hg to -2.5 V")):
        code, text, data = check([measurement], **{**changes, **more})
        problems = data["measurements"][0]["problems"]
        assert code == 1 and any(problem in p for p in problems), (problem, problems)
    # V_sd: within its limits as well as its output's range. With the Signal Output's divider of 1000 the range
    # (about +/-10 mV at the device) is the tighter; with a divider of 1, the default limits (+/-0.5 V)
    iv = Sweep(name="iv", axes=[Axis(control="V_sd", values=[-0.6, 0.6])], hold={"V_g": 0.0}, end={"V_g": 0.0})
    without = {name: value for name, value in SETTINGS["device_limits"].items() if name != "V_sd"}
    for dividers, problem in (({"sigout": 1000}, "V_sd = -0.6 V at the device is outside the allowed range of ±"),
                              ({"sigout": 1}, "V_sd = -0.6 V at the device is outside a bias's default limits "
                                              "(-0.5, 0.5) V")):
        code, text, data = check([iv], dividers=dividers, device_limits=without)
        problems = data["measurements"][0]["problems"]
        assert code == 1 and any(problem in p for p in problems), (problem, problems)
    code, text, data = check([iv], dividers={"sigout": 1}, device_limits={**SETTINGS["device_limits"],
                                                                          "V_sd": (-1.0, 1.0)})
    assert code == 0 and data["ok"], text


def test_an_older_main_py_that_drops_what_was_typed_is_refused():
    """main.py's last line before 2026-12-02 didn't pass command_line: python main.py --check would have run."""
    original = sys.argv
    sys.argv = [os.path.join(SCRIPTS, "main.py"), "--check"]
    shown = io.StringIO()
    try:
        with contextlib.redirect_stdout(shown):
            code = run_main(**SETTINGS)                 # (no command_line, as an older main.py calls it)
    finally:
        sys.argv = original
    assert code == 1 and "this main.py doesn't pass that on" in shown.getvalue() and "Nothing has been run" in \
        shown.getvalue(), shown.getvalue()


def test_json_only_with_check_and_check_not_with_simulate():
    assert parse_command_line(["--check"]).check and parse_command_line(["--check", "--json", "x.json"]).json == "x.json"
    with contextlib.redirect_stderr(io.StringIO()):
        refused(lambda: parse_command_line(["--json", "x.json"]), "2", SystemExit)
        refused(lambda: parse_command_line(["--check", "--simulate"]), "2", SystemExit)


if __name__ == "__main__":
    run_tests(globals())
