"""
The engine playing a pulse (engine/sweep.py with pulses/player.py), on a simulated MFLI and AWG that log every
command in one timeline. No instruments needed.

Run from the scripts folder:      python tests/test_pulse_engine.py

Checked:
  - the order: pulse uploaded (output off) -> gate to its first value -> AWG running, output on -> 10 tau
    -> bias on ... bias to 0, off -> AWG output off, stopped -> gate to its end value; and the MFLI's own
    switching rules still hold; for a bias sweep, a gate sweep and a two-axis map;
  - the DC shift: the auxout is moved by the pulse's average while it plays, V_g is saved as written, the
    end value has no shift; the metadata holds the pulse's settings;
  - Ctrl+C mid-sweep: the same safe order;
  - an error during the upload: the AWG output and the bias are never switched on;
  - if the AWG output can't be switched off, the gate is left where it is and the run stops;
  - refused before anything moves: the AWG output already on, a pulse the AWG can't play, the gate limits
    with the pulse on, no AWG connected;
  - function generator mode and the AWG's own waveforms.
"""

import json
from types import SimpleNamespace

import numpy as np

import helpers  # noqa: F401  (sets up the import path)
from helpers import LIMITS, fixed_config, keyboard, no_waiting, run_tests, temporary_experiment

import qcodes as qc  # noqa: E402
from qcodes.dataset import load_by_id  # noqa: E402

from config.wiring import resolve_wiring  # noqa: E402
from core.utils import lin  # noqa: E402
import engine.sweep as eng  # noqa: E402
from engine.sweep import Axis, Sweep, run_sweep  # noqa: E402
import measurements.instrument_helpers.mfli as mfli_mod  # noqa: E402
from pulses.shapes import FGen, OnAWG, TwoLevel  # noqa: E402
from simulated.awg import FakeAWG  # noqa: E402
from simulated.mfli import FakeMFLI, check_rules  # noqa: E402

no_waiting(eng, mfli_mod)
EXP = temporary_experiment("pulses")
STEPS = {"gate_increment": 0.05, "gate_pause": 0.0, "bias_increment": 1e-3, "bias_pause": 0.0}
WIRING = resolve_wiring("standard", {"sigout": 1000}, 1e-7)
LINES = {1: {"gate": "V_g", "tee_tau": 1.1e-3, "cable": {"attenuation_dB": 13}}}
PULSES = {"square": TwoLevel(low=0.0, high=5e-3, t_low=50e-6, t_high=50e-6),
          "shifted": TwoLevel(low=0.0, high=5e-3, t_low=50e-6, t_high=50e-6, dc_shift=True),
          "huge": TwoLevel(low=0.0, high=1.0, t_low=50e-6, t_high=50e-6),       # 1 V at the gate: more than the AWG has
          "sine": FGen(shape="sine", frequency=100e3, vpp=2e-3),
          "own": OnAWG(waveform="mine")}
SETTLE = 10 * 1.1e-3


def bias_sweep(pulse="square", gate=0.3):
    return Sweep(name="iv", axes=[Axis(control="V_sd", values=lin(-2e-3, 2e-3, 5))], hold={"V_g": gate},
                 end={"V_g": 0.5}, pulse=pulse)


GATE_SWEEP = Sweep(name="gt", axes=[Axis(control="V_g", values=[0.2, 0.3, 0.4])], hold={"V_sd": 1e-3},
                   end={"V_g": 0.5}, pulse="square")
MAP = Sweep(name="cs", axes=[Axis(control="V_g", values=[0.2, 0.3]), Axis(control="V_sd", values=lin(-1e-3, 1e-3, 3))],
            end={"V_g": 0.5}, pulse="square")


class Clock:
    """The engine's waits, logged in the timeline; optionally Ctrl+C at the n-th wait."""
    def __init__(self, events, interrupt_at=None):
        self.events, self.count, self.interrupt_at = events, 0, interrupt_at

    def sleep(self, seconds):
        self.count += 1
        self.events.append(("sleep", seconds))
        if self.count == self.interrupt_at:
            raise KeyboardInterrupt

    @staticmethod
    def perf_counter():
        return 0.0


def run(sweep, awg=None, interrupt_at=None, connect_awg=True):
    """Run `sweep` on a fresh simulated MFLI and AWG. Returns (outcome, run_id or None, mfli, awg)."""
    cfg = fixed_config()
    mfli = FakeMFLI(cfg.mfli)
    awg = awg or FakeAWG()
    awg.events = mfli.events
    station = qc.Station()
    station.mfli = mfli
    if connect_awg:
        station.awg = awg
    eng.time = Clock(mfli.events, interrupt_at)
    try:
        run_id = run_sweep(station, EXP, sweep, voltage_steps=STEPS, extra_metadata={}, config=cfg,
                           device_limits=LIMITS, wiring=WIRING, pulses=PULSES, awg_lines=LINES)
        return "completed", run_id, mfli, awg
    except BaseException as e:      # (KeyboardInterrupt too)
        return f"{type(e).__name__}: {e}", None, mfli, awg


def mfli_only(mfli):
    """The MFLI's own events, for its switching rules (check_rules)."""
    return SimpleNamespace(events=[e for e in mfli.events if len(e) == 6], sigouts=mfli.sigouts)


def _found(events, name, value):
    found = [i for i, e in enumerate(events) if e[0] == name and (value is None or e[1] == value)]
    assert found, f"never happened: {name}" + ("" if value is None else f" {value}")
    return found


def first(events, name, value=None):
    return _found(events, name, value)[0]


def last(events, name, value=None):
    return _found(events, name, value)[-1]


def gate_at(events, index):
    """The gate's auxout at events[index] (from the last MFLI event before it; 0 V, as it starts, if none)."""
    return next((e[5] for e in reversed(events[:index + 1]) if len(e) == 6), 0.0)


def test_the_order_of_events_for_any_sweep():
    for sweep, gate_start in ((bias_sweep(), 0.3), (GATE_SWEEP, 0.2), (MAP, 0.2)):
        outcome, _, mfli, awg = run(sweep)
        ev = mfli.events
        assert outcome == "completed", outcome
        order = [first(ev, "awg: load"), first(ev, "awg: play"), first(ev, "awg: output on"),
                 first(ev, "sleep", SETTLE), first(ev, "sigout0.on", True), last(ev, "sigout0.on", False),
                 first(ev, "awg: output off"), first(ev, "awg: stop"), last(ev, "auxout0.offset")]
        assert order == sorted(order), f"{sweep.name}: out of order: {order}"
        assert abs(gate_at(ev, first(ev, "awg: output on")) - gate_start) < 1e-12, "AWG on before the gate was there"
        assert first(ev, "awg: load") < first(ev, "auxout0.offset"), "uploaded before anything moved"
        assert check_rules(mfli_only(mfli), gate_start, 0.5, 1e-3) == [], sweep.name
        assert awg.submodules["ch1"].on == 0 and not awg.running


def test_what_is_logged():
    with keyboard() as (_, shown):
        outcome, _, _, _ = run(bias_sweep())
    assert outcome == "completed"
    assert any(line.startswith("AWG channel 1: 'lab_square', 250000 samples at 2.5 GSa/s") for line in shown), shown
    assert "Gate to 0.3 V, pulse 'square' on (AWG channel 1), bias output on" in shown, shown
    assert any("Bias at 0 V and off, AWG output off, gate at 0.5 V." in line for line in shown), shown


def test_the_dc_shift():
    """The auxout is at V_g + 2.5 mV while the pulse plays; V_g is saved as written; the end has no shift."""
    sweep = Sweep(name="gt", axes=[Axis(control="V_g", values=[0.2, 0.3, 0.4])], hold={"V_sd": 1e-3},
                  end={"V_g": 0.5}, pulse="shifted")
    outcome, run_id, mfli, _ = run(sweep)
    ev = mfli.events
    assert outcome == "completed", outcome
    assert abs(gate_at(ev, first(ev, "awg: output on")) - 0.2025) < 1e-12
    assert abs(gate_at(ev, last(ev, "sigout0.on", False)) - 0.4025) < 1e-12, "the last V_g, shifted"
    assert check_rules(mfli_only(mfli), 0.2025, 0.5, 1e-3) == []
    dataset = load_by_id(run_id)
    saved = next(iter(dataset.get_parameter_data().values()))["V_g"]
    assert np.allclose(sorted(set(np.round(saved, 12))), [0.2, 0.3, 0.4]), saved
    meta = dataset.metadata
    assert meta["pulse"] == "shifted" and abs(meta["pulse_dc_shift"] - 2.5e-3) < 1e-12
    assert json.loads(meta["pulse_settings"])["high"] == 5e-3 and meta["pulse_awg_waveform"] == "lab_shifted"
    assert json.loads(meta["pulse_line_settings"])["tee_tau"] == 1.1e-3 and meta["pulse_kind"] == "two_level"


def test_ctrl_c_mid_sweep_uses_the_same_safe_order():
    outcome, _, mfli, awg = run(bias_sweep(), interrupt_at=4)       # 1: the tee settling; then the points
    ev = mfli.events
    assert outcome.startswith("KeyboardInterrupt"), outcome
    assert last(ev, "sigout0.on", False) < first(ev, "awg: output off") < last(ev, "auxout0.offset")
    assert check_rules(mfli_only(mfli), 0.3, 0.5, 1e-3) == [] and awg.submodules["ch1"].on == 0


def test_an_error_during_the_upload_switches_nothing_on():
    outcome, _, mfli, _ = run(bias_sweep(), awg=FakeAWG(fail={"load"}))
    names = [e[0] for e in mfli.events]
    assert outcome.startswith("ConnectionError"), outcome
    assert "awg: output on" not in names and ("sigout0.on", True) not in [e[:2] for e in mfli.events]


def test_if_the_awg_output_cannot_be_switched_off_the_gate_stays():
    outcome, _, mfli, _ = run(GATE_SWEEP, awg=FakeAWG(fail={"output off"}))
    ev = mfli.events
    assert outcome.startswith("RuntimeError: Cleanup did not complete"), outcome
    assert "may still be on" in outcome and "Switch AWG output off" in outcome
    assert abs(gate_at(ev, len(ev) - 1) - 0.4) < 1e-12, "the gate stays at its last value, with the pulse on"
    assert not mfli.sigouts[0]._on, "the bias is still made safe"


def test_refused_before_anything_moves():
    already_on = FakeAWG()
    already_on.submodules["ch1"].on = 1
    cases = [(run(bias_sweep(), awg=already_on), "output is already on"),
             (run(bias_sweep(pulse="huge")), "more than the 0.75 Vpp"),
             (run(bias_sweep(gate=5.999)), "with it on, the gate goes from"),
             (run(bias_sweep(pulse="nope")), "There is no pulse called 'nope'"),
             (run(bias_sweep(), connect_awg=False), "the AWG isn't connected")]
    for (outcome, _, mfli, _), expected in cases:
        assert expected in outcome, f"{expected!r} not in {outcome!r}"
        moved = [e for e in mfli.events if e[0] != "sleep"]
        assert not moved, f"{expected}: something moved: {moved[:3]}"


def test_an_awg_output_on_is_caught_before_the_queue_starts():
    from core.safety import UserAbort
    from helpers import refused
    from pulses.player import check_awg_at_start
    lines = {1: {"gate": "V_g", "tee_tau": 1.1e-3}, 3: {"tee_tau": None}}       # channel 3: not to a gate
    awg = FakeAWG()
    awg.submodules["ch1"].on = awg.submodules["ch3"].on = 1
    station = qc.Station()                                       # the queue doesn't use the AWG: connected to check
    with keyboard("q") as (prompts, printed):
        refused(lambda: check_awg_at_start(station, lines, connect=lambda: awg), "AWG output was on", UserAbort)
    assert any("AWG output ON on channel 1 (V_g)" in line for line in printed) and awg.submodules["ch1"].on == 1
    with keyboard("o"):
        check_awg_at_start(station, lines, connect=lambda: awg)
    assert awg.submodules["ch1"].on == 0 and awg.log[-2:] == [("output off", 1), ("stop", None)]
    assert awg.submodules["ch3"].on == 1, "a channel that isn't connected to a gate is left alone"
    with keyboard() as (prompts, _):
        station.awg = awg                                        # connected already (the queue uses it): all off
        check_awg_at_start(station, lines, connect=lambda: 1 / 0)
    assert not prompts, "no question when the gate lines are off"

    def unreachable():
        raise TimeoutError("VISA timeout")
    with keyboard() as (prompts, printed):
        check_awg_at_start(qc.Station(), lines, connect=unreachable)
    assert not prompts and not [line for line in printed if line.strip()], "unreachable: taken to be off, silently"
    asked = []
    check_awg_at_start(qc.Station(), {}, connect=lambda: asked.append(1))
    assert not asked, "no AWG line to a gate: not even connected"


def test_function_generator_and_the_awgs_own_waveform():
    outcome, _, mfli, awg = run(bias_sweep(pulse="sine"))
    log = dict(awg.log)
    assert outcome == "completed" and log["mode"] == "FGEN" and log["fgen_type"] == "SINE"
    assert log["fgen_frequency"] == 100e3 and abs(log["fgen_amplitude"] - 2e-3 / (2 * 10 ** (-13 / 20))) < 1e-8
    assert first(mfli.events, "awg: fgen_phase") < first(mfli.events, "awg: output on")
    own = FakeAWG()
    own.loaded.add("mine")
    outcome, _, mfli, own = run(bias_sweep(pulse="own"), awg=own)
    assert outcome == "completed" and own.submodules["ch1"].waveform == "mine"
    outcome, _, mfli, _ = run(bias_sweep(pulse="own"))               # not on this AWG
    assert "No such waveform" in outcome and "awg: output on" not in [e[0] for e in mfli.events]


# ---------------------------------------------------------------- sweeping a pulse's settings

def swept_sweep(pulse="square", setting="pulse.high", values=(1e-3, 2e-3, 3e-3), outer=True, gate=(0.2, 0.3)):
    pulse_axis, gate_axis = Axis(control=setting, values=list(values)), Axis(control="V_g", values=list(gate))
    return Sweep(name="swept", axes=[pulse_axis, gate_axis] if outer else [gate_axis, pulse_axis],
                 hold={"V_sd": 1e-3}, end={"V_g": 0.5}, pulse=pulse)


def running_at(events, index) -> bool:
    """Whether the simulated AWG was running at events[index]: play starts it; stop, or a delete, stops it."""
    running = False
    for e in events[:index + 1]:
        if e[0] == "awg: play":
            running = True
        elif e[0] == "awg: stop" or (e[0] == "awg: write" and "DELete" in str(e[1])):
            running = False
    return running


def test_a_swept_setting_replaces_the_pulse_while_it_plays():
    """Outer axis: at each new value, the waveform that isn't playing is replaced and the channel switches to it,
    the output and the bias staying on; if the replacement stopped the AWG it is started again, BEFORE the 10 tau
    wait, so it runs whenever data is taken. Two names only; old numbered copies are deleted before anything plays.
    One channel amplitude; what is played is the plan for that value."""
    from test_awg5204 import played_volts
    from pulses.swept import plan_swept_pulse
    old = FakeAWG()
    old.loaded.update({"lab_square_7", "lab_squared_1", "mine"})       # an earlier version's, another pulse, the user's
    outcome, run_id, mfli, awg = run(swept_sweep(), awg=old)
    ev = mfli.events
    assert outcome == "completed", outcome
    assigned = [e[1] for e in ev if e[0] == "awg: setWaveform"]
    assert assigned == ["lab_square", "lab_square_2", "lab_square"], assigned
    deletes = [ev[i][1] for i, e in enumerate(ev) if e[0] == "awg: write" and "DELete" in e[1]]
    assert deletes[0] == 'WLISt:WAVeform:DELete "lab_square_7"' and 'DELete "lab_squared_1"' not in str(deletes)
    assert set(awg.waveformList) == {"lab_square", "lab_square_2", "lab_squared_1", "mine"}, awg.waveformList
    assert [e[0] for e in ev].count("awg: play") == 2, "started, then again after the replacement that stopped it"
    assert [e[0] for e in ev].count("awg: output on") == 1 and [e[0] for e in ev].count("awg: awg_amplitude") == 1
    bias_on, bias_off = first(ev, "sigout0.on", True), last(ev, "sigout0.on", False)
    changes = [i for i, e in enumerate(ev) if e[0] == "awg: setWaveform"][1:]      # (the first: the upload)
    assert len(changes) == 2
    for i in changes:
        wait = next(j for j in range(i, len(ev)) if ev[j][0] == "sleep")
        assert bias_on < i < bias_off and ev[wait] == ("sleep", SETTLE), "a change: with the bias on, then 10 tau"
        assert running_at(ev, wait), "running again before the wait, so before any data"
    assert check_rules(mfli_only(mfli), 0.2, 0.5, 1e-3) == []
    swept, _, _ = plan_swept_pulse("square", PULSES, LINES, {"high": [1e-3, 2e-3, 3e-3]})
    played, _, _ = played_volts(awg)                               # the last value: 3 mV
    assert np.allclose(played, swept.plan_for({"high": 3e-3}).awg_wave, rtol=0, atol=1e-6)
    dataset = load_by_id(run_id)
    data = next(iter(dataset.get_parameter_data().values()))
    assert sorted(set(np.round(data["pulse_high"], 12))) == [1e-3, 2e-3, 3e-3] and len(data["pulse_high"]) == 6
    meta = dataset.metadata
    assert meta["pulse_swept"] == "high" and meta["pulse_high_min"] == 1e-3 and meta["pulse_high_points"] == 3
    assert "pulse_dc_shift" not in meta and meta["pulse_awg_waveform"] == "lab_square, lab_square_2"


def test_a_swept_setting_on_the_inner_axis():
    outcome, _, mfli, awg = run(swept_sweep(values=(1e-3, 2e-3), outer=False))
    names = [e[0] for e in mfli.events]
    assert outcome == "completed" and names.count("awg: load") == 4, "the first, then 3 changes (1 + 2 lines)"
    assert names.count("awg: setWaveform") == 4 and set(awg.waveformList) == {"lab_square", "lab_square_2"}


class Misbehaving(FakeAWG):
    """At the n-th assignment of a waveform: the channel's output goes off, or the clock reads something else."""
    def __init__(self, at, what):
        super().__init__()
        channel, self.count, self.wrong_clock = self.submodules["ch1"], 0, False
        assign = channel.setWaveform

        def set_waveform(name):
            self.count += 1
            if self.count == at and what == "output off":
                channel.on = 0
            if self.count == at and what == "clock":
                self.wrong_clock = True
            assign(name)
        channel.setWaveform = set_waveform

    def sample_rate(self, v=None):
        return 10e6 if v is None and self.wrong_clock else super().sample_rate(v)


def test_the_output_going_off_or_a_wrong_rate_at_a_change_stops_the_run():
    """Data without the pulse (or at the wrong rate) is never recorded, and the output is never switched on again
    with the bias on: the run stops, in the safe order."""
    for what, expected in (("output off", "output was switched off when pulse 'square' changed"),
                           ("clock", "its sample rate is 10 MSa/s, not the 2.5 GSa/s")):
        outcome, _, mfli, awg = run(swept_sweep(), awg=Misbehaving(at=2, what=what))
        ev = mfli.events
        assert expected in outcome, f"{what}: {outcome}"
        assert last(ev, "sigout0.on", False) < first(ev, "awg: output off") < last(ev, "auxout0.offset")
        assert check_rules(mfli_only(mfli), 0.2, 0.5, 1e-3) == [] and awg.submodules["ch1"].on == 0


def test_the_dc_shift_follows_a_swept_pulse():
    """dc_shift on: the auxout moves with each pulse's average; V_g is saved as written, the shift as a column."""
    sweep = Sweep(name="swept", axes=[Axis(control="pulse.high", values=[2e-3, 4e-3])], hold={"V_g": 0.3, "V_sd": 1e-3},
                  end={"V_g": 0.5}, pulse="shifted")
    outcome, run_id, mfli, _ = run(sweep)
    ev = mfli.events
    assert outcome == "completed", outcome
    assert abs(gate_at(ev, first(ev, "awg: output on")) - 0.301) < 1e-12
    assert abs(gate_at(ev, last(ev, "sigout0.on", False)) - 0.302) < 1e-12, "moved with the second pulse"
    data = next(iter(load_by_id(run_id).get_parameter_data().values()))
    assert np.allclose(data["auxout_shift"], [1e-3, 2e-3]) and np.allclose(data["pulse_high"], [2e-3, 4e-3])


def test_function_generator_settings_are_set_directly():
    outcome, _, mfli, awg = run(swept_sweep(pulse="sine", setting="pulse.frequency", values=(1e5, 1e6)))
    frequencies = [e[1] for e in mfli.events if e[0] == "awg: fgen_frequency"]
    assert outcome == "completed" and frequencies == [1e5, 1e6] and "awg: load" not in [e[0] for e in mfli.events]


def test_stopping_during_a_swept_pulse():
    """Ctrl+C, or the AWG failing during a change: the same safe order."""
    outcome, _, mfli, awg = run(swept_sweep(), interrupt_at=5)
    ev = mfli.events
    assert outcome.startswith("KeyboardInterrupt"), outcome
    assert last(ev, "sigout0.on", False) < first(ev, "awg: output off") < last(ev, "auxout0.offset")
    outcome, _, mfli, awg = run(swept_sweep(), awg=FakeAWG(fail_at={"setWaveform": 2}))
    ev = mfli.events
    assert outcome.startswith("ConnectionError"), outcome
    assert last(ev, "sigout0.on", False) < first(ev, "awg: output off") < last(ev, "auxout0.offset")
    assert check_rules(mfli_only(mfli), 0.2, 0.5, 1e-3) == [] and awg.submodules["ch1"].on == 0


if __name__ == "__main__":
    run_tests(globals())
