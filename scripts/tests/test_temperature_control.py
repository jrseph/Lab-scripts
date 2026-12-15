"""
Setting the fridge's mixing chamber: T_mc (a setpoint) and P_mc (a heater power) as controls in a measurement
(engine/sweep.py, instruments/temperature.py), and setting it through decs_visa
(instruments/proteox.py, against the simulated decs_visa of fake_decs_visa.py). No instruments needed.

Run from the scripts folder:      python tests/test_temperature_control.py

Checked:
  - the descriptions: held, or the outer (or only) axis; an end value or "off"; not both T_mc and P_mc; the
    measured temperature is always acquired; mistakes refused with a reason;
  - the limits: device_limits, never above 1.5 K, P_mc only with limits of its own; checked before anything moves,
    by the engine and the pre-flight check alike;
  - the engine: the first value set (and waited for) before the bias or gate move; each step waits until the
    temperature is stable (readings from before the setpoint don't count; a reading out of tolerance starts the
    count again); the question when it isn't stable in time (wait on / go on / stop), attended and unattended;
    the end value only if the run completes (after a stop, the heater is left as it is); the data and metadata;
    on a time axis, T_mc changed by events: sent with no wait (the data shows the fridge following it), every
    value checked first;
    no fridge, or one that can't be set: stopped before anything moves; the pre-flight time equals the engine's;
  - the Proteox: set and read back, heater off; a setting that takes a while to show (read back until it does,
    then sent again, 3 times in all); DECS refusing a setting (not sent again, readings go on); a timeout (sent
    again); decs_visa's command list against the DECS version.
"""

import logging
import math
import os
import tempfile
from contextlib import contextmanager

import numpy as np

import helpers  # noqa: F401  (sets up the import path)
from helpers import LIMITS, NoSleep, fixed_config, keyboard, no_waiting, refused, run_tests, saved_data, temporary_experiment

from qcodes.station import Station  # noqa: E402
from qcodes.dataset import load_by_id  # noqa: E402

from config.wiring import resolve_wiring  # noqa: E402
from core import ask  # noqa: E402
from engine.acquire import Demod, Temperature  # noqa: E402
import engine.sweep as eng  # noqa: E402
from engine.preflight import format_preflight, preflight  # noqa: E402
from engine.sweep import At, Axis, Sweep, run_sweep  # noqa: E402
from fake_decs_visa import FakeServer  # noqa: E402
from simulated.mfli import FakeMFLI  # noqa: E402
from simulated.mips import FakeGRPZ, FakeMiPS, clock  # noqa: E402
import instruments.mips as mips_mod  # noqa: E402
from instruments.proteox import (COMMAND_LIST_NEW, COMMAND_LIST_OLD, DecsVisaServer, FridgeNotSet,  # noqa: E402
                                 Proteox, command_list_for)
import instruments.mfli as mfli_mod  # noqa: E402
import instruments.temperature as temp_mod  # noqa: E402
from instruments.temperature import limit_problems, resolve_settle  # noqa: E402

no_waiting(eng, mfli_mod, temp_mod)
mips_mod.time = clock               # the magnet's ramps on a clock of their own
EXP = temporary_experiment("temperature_control")
STEPS = {"gate_increment": 0.05, "gate_pause": 0.05, "bias_increment": 1e-3, "bias_pause": 0.02}
STANDARD = resolve_wiring("standard", {"sigout": 1000}, 1e-7)
FRIDGE_LIMITS = {**LIMITS, "T_mc": (0.0, 1.5), "P_mc": (0.0, 1e-4)}
QUICK = {"stable_for": 10, "timeout": 100, "power_wait": 20}       # (instead of main.py's minutes)
FAST = dict(timeout=0.3, start_timeout=3.0, retry_wait=0.01, exit_wait=0.3, connect_timeout=0.3)


class ControlFridge:
    """Stands in for core/fridge.py's Fridge, with setting. After a setpoint is sent, T_mc is approach(target, s
    since it was sent) (None: no recent reading); each reading is AGE s old. Every set is recorded with what the MFLI
    had moved by then."""
    AGE = 0.4

    def __init__(self, approach=None, problem=None):
        self.approach = approach or (lambda target, since: target)
        self.problem = problem
        self.target, self.set_at, self.sent, self.mfli = 0.012, None, [], None
        self.grpz, self.field_at_set = None, []        # the simulated magnet, and its field at each set

    def set_problem(self):
        return self.problem

    def set(self, name, value):
        self.field_at_set.append(None if self.grpz is None else self.grpz.field())
        self.sent.append((name, value, self._moved()))
        if name == "T_mc":
            self.target, self.set_at = value, NoSleep.time()
        return value

    def heater_off(self):
        self.sent.append(("off", 0.0, self._moved()))

    def fresh(self, name):
        now = NoSleep.time()
        value = self.target if self.set_at is None else self.approach(self.target, now - self.set_at)
        return None if value is None else (value, now - self.AGE)

    def metadata(self):
        return {"fridge_T_mc_start": 0.012, "decs_version": "0.5.1.1312"}

    def _moved(self):
        return [e for e in (self.mfli.events if self.mfli else []) if e[0].endswith(".offset") or e[0].endswith(".on")]


def simulate(sweep, fridge=None, settle=QUICK, limits=FRIDGE_LIMITS, answers=(), unattended=None):
    """Run a sweep on simulated instruments. Returns (outcome, engine's waits in s, dataset or None, the MFLI).
    answers: typed at the keyboard; unattended: a dict of answers set in advance (then nobody is at the keyboard).
    A simulated iPS too (its ramps on their own clock); fridge.grpz is set to it."""
    cfg = fixed_config()
    station = Station()
    station.mfli = lockin = FakeMFLI(cfg.mfli)
    station.mips = FakeMiPS(FakeGRPZ())
    if fridge is not None:
        fridge.grpz = station.mips.GRPZ
    if fridge is not None:
        fridge.mfli = lockin
    NoSleep.total = 0.0
    before = len(EXP.data_sets())
    with keyboard(*answers):
        try:
            if unattended is not None:
                with ask.unattended(unattended):
                    run_sweep(station, EXP, sweep, voltage_steps=STEPS, extra_metadata={}, config=cfg,
                              device_limits=limits, wiring=STANDARD, fridge=fridge, temperature_settle=settle)
            else:
                run_sweep(station, EXP, sweep, voltage_steps=STEPS, extra_metadata={}, config=cfg,
                          device_limits=limits, wiring=STANDARD, fridge=fridge, temperature_settle=settle)
            outcome = "completed"
        except BaseException as e:
            outcome = f"{type(e).__name__}: {e}"
    dataset = load_by_id(EXP.last_data_set().run_id) if len(EXP.data_sets()) > before else None
    return outcome, NoSleep.total, dataset, lockin


def column(dataset, name, axis=None):
    data = saved_data(dataset)[name]
    return list(np.round(np.asarray(data[axis or name], float), 9))


def report_for(sweep, settle=QUICK, limits=FRIDGE_LIMITS):
    return preflight(sweep, wiring=STANDARD, config=fixed_config(), voltage_steps=STEPS, device_limits=limits,
                     temperature_settle=settle)


def iv_at(temperature, end="off", **changes):
    return Sweep(name="iv", axes=[Axis(control="V_sd", values=[0.0, 1e-3])], hold={"V_g": 0.3, "T_mc": temperature},
                 end={"V_g": 0.3, "T_mc": end}, **changes)


def gate_vs_T(values, end=0.02, **changes):
    return Sweep(name="gt_vs_T", axes=[Axis(control="T_mc", values=values), Axis(control="V_g", values=[0.2, 0.3])],
                 hold={"V_sd": 1e-3}, end={"V_g": 0.2, "T_mc": end}, **changes)


# ---------------------------------------------------------------- the descriptions

def test_descriptions():
    held = iv_at(0.1)
    assert held.fridge_control() == "T_mc" and held.instruments() == {"mfli", "proteox"}
    assert [a.describe() for a in held.acquisitions()] == ["Demod()", "Temperature(T_mc)"], "the measured T_mc too"
    assert held.dataset_name() == "iv | V_g = 0.3 V, T_mc = 0.1 K"
    listed = iv_at(0.1, acquire=[Temperature(), Demod()])
    assert [a.describe() for a in listed.acquisitions()] == ["Temperature(T_mc)", "Demod()"], "not added twice"
    only = Sweep(name="heat", axes=[Axis(control="P_mc", values=[0, 1e-6])], end={"P_mc": "off"},
                 acquire=[Temperature()])
    assert only.fridge_control() == "P_mc" and not only.uses_mfli() and only.instruments() == {"proteox"}
    assert gate_vs_T([0.02, 0.05]).dataset_name() == "gt_vs_T | T_mc = 0.02 to 0.05 K, V_g = 0.2 to 0.3 V, V_sd = 0.001 V"

    gate = Axis(control="V_g", values=[0.2, 0.3])
    refused(lambda: Sweep(name="x", axes=[gate], hold={"V_sd": 0, "T_mc": 0.1}, end={"V_g": 0}),
            "Say where the fridge should be left afterwards")
    refused(lambda: Sweep(name="x", axes=[gate], hold={"V_sd": 0}, end={"V_g": 0, "T_mc": 0.1}),
            "but the fridge is neither swept nor held")
    refused(lambda: Sweep(name="x", axes=[gate], hold={"V_sd": 0, "T_mc": 0.1}, end={"V_g": 0, "T_mc": "of"}),
            "give a number, or 'off'")
    refused(lambda: Sweep(name="x", axes=[gate], hold={"V_sd": 0}, end={"V_g": "off"}), "end['V_g'] = 'off'")
    refused(lambda: Sweep(name="x", axes=[gate], hold={"V_sd": 0, "T_mc": 0.1, "P_mc": 0.0},
                          end={"V_g": 0, "T_mc": "off", "P_mc": "off"}), "can't both be used")
    refused(lambda: Sweep(name="x", axes=[gate, Axis(control="T_mc", values=[0.1, 0.2])], hold={"V_sd": 0},
                          end={"V_g": 0, "T_mc": "off"}), "only be the OUTER axis")
    refused(lambda: Sweep(name="x", axes=[gate], hold={"V_sd": 0}, end={"V_g": 0}, temperature_settle={"timeout": 5}),
            "for a measurement that sets T_mc or P_mc")
    refused(lambda: iv_at(0.1, temperature_settle={"stable": 5}), "unknown setting 'stable'")
    refused(lambda: iv_at(0.1, temperature_settle={"timeout": 0}), "must be above 0")
    assert gate_vs_T([0.1, 0.2]).axes[0].pause == 0 and Axis(control="T_mc", values=[0.1], pause=30).pause == 30


def test_the_limits():
    assert limit_problems("T_mc", [0.02, 1.5], "off", FRIDGE_LIMITS) == []
    over = limit_problems("T_mc", [0.02, 1.6], 0.02, {"T_mc": (0.0, 5.0)})
    assert len(over) == 1 and "above 1.5 K, the most the code ever sets" in over[0], "1.5 K whatever is written"
    assert "outside the limits 0 to 0.5 K" in limit_problems("T_mc", [0.1], 0.6, {"T_mc": (0.0, 0.5)})[0], "the end too"
    assert limit_problems("T_mc", [-0.01], "off", None), "below 0 K"
    assert limit_problems("T_mc", [0.1], "off", None) == [], "default limits: 0 to 1.5 K"
    assert "no limits for it" in limit_problems("P_mc", [1e-6], "off", LIMITS)[0], "P_mc needs its own limits"
    assert "outside the limits" in limit_problems("P_mc", [2e-4], "off", FRIDGE_LIMITS)[0]
    assert resolve_settle({"stable_for": 60}, None, {"timeout": 10})["stable_for"] == 60
    # the pre-flight check says the same
    report = report_for(gate_vs_T([0.02, 1.6]))
    assert not report.ok and "above 1.5 K" in report.problems[0]
    refused(lambda: iv_at(0.1, temperature_settle={"tolerance_K": -1}), "must be at least 0")
    bad = report_for(iv_at(0.1), settle={"tolerance_K": -1})            # main.py's temperature_settle
    assert not bad.ok and "must be at least 0" in bad.problems[0], bad.problems


# ---------------------------------------------------------------- the engine

def test_a_held_temperature_is_set_and_stable_before_anything_moves():
    fridge = ControlFridge()
    outcome, waited, ds, mfli = simulate(iv_at(0.1), fridge)
    assert outcome == "completed", outcome
    assert fridge.sent[0][:2] == ("T_mc", 0.1) and fridge.sent[0][2] == [], "set before the gate or bias moved"
    assert fridge.sent[-1][0] == "off" and len(fridge.sent) == 2, "the heater off at the end (completed)"
    assert mfli.sigouts[0]._offset == 0.0 and not mfli.sigouts[0]._on, "the bias ends at 0 V and off, as always"
    meta = ds.metadata
    assert meta["T_mc_setpoint"] == 0.1 and meta["T_mc_end"] == "off" and meta["T_mc_stable_for"] == 10
    assert meta["T_mc_steps"].startswith("0.1 K: stable after") and meta["T_mc_went_on_unstable"] == 0
    assert column(ds, "T_mc") == [0.1, 0.1], "the measured temperature at every point"
    report = report_for(iv_at(0.1))
    assert abs(report.total_seconds - waited) < 1e-9, (report.seconds, waited)
    assert report.seconds["fridge"] == 11.0, "stable_for, after the first reading taken after the setpoint"


def test_each_step_waits_until_stable():
    # 20 mK: right away. 50 mK: off by 10 mK for the first 50 s, then a 1 s blip at 55 s, then right
    def approach(target, since):
        if target == 0.05 and (since < 50 or 55 <= since < 56):
            return target + 0.01
        return target
    fridge = ControlFridge(approach)
    outcome, waited, ds, _ = simulate(gate_vs_T([0.02, 0.05]), fridge)
    assert outcome == "completed", outcome
    assert [s[:2] for s in fridge.sent] == [("T_mc", 0.02), ("T_mc", 0.05), ("T_mc", 0.02)], \
        "each value once (the first isn't sent again), then the end value"
    assert column(ds, "dIdV", "T_mc_setpoint") == [0.02, 0.02, 0.05, 0.05]
    steps = ds.metadata["T_mc_steps"].split("; ")
    assert steps[0] == "0.02 K: stable after 11 s", steps
    assert steps[1] == "0.05 K: stable after 1 min 06 s", f"in tolerance from 50 s, again from 56 s, +10 s: {steps}"


def test_not_stable_in_time_asks_what_to_do():
    never = ControlFridge(lambda target, since: target + 0.01)      # always 10 mK too warm
    outcome, _, ds, mfli = simulate(iv_at(0.1), never, answers=["g"])
    assert outcome == "completed" and ds.metadata["T_mc_went_on_unstable"] == 1, outcome
    assert "NOT stable after 1 min 40 s (went on)" in ds.metadata["T_mc_steps"]
    # w: another timeout, then g
    outcome, waited, ds, _ = simulate(iv_at(0.1), ControlFridge(lambda target, since: target + 0.01), answers=["w", "g"])
    assert outcome == "completed" and "after 3 min 20 s" in ds.metadata["T_mc_steps"], ds.metadata["T_mc_steps"]
    # a: stopped, the bias and gate made safe, the heater LEFT AS IT IS (nothing more sent)
    fridge = ControlFridge(lambda target, since: target + 0.01)
    outcome, _, ds, mfli = simulate(iv_at(0.1), fridge, answers=["a"])
    assert outcome.startswith("UserAbort") and "wasn't stable at 100 mK" in outcome, outcome
    assert [s[0] for s in fridge.sent] == ["T_mc"], "no end value after a stop"
    assert not mfli.sigouts[0]._on and mfli.auxouts[0]._offset == 0.3


def test_unattended_the_safe_answer_stops_unless_chosen_in_advance():
    fridge = ControlFridge(lambda target, since: None)                # no readings at all
    outcome, _, _, _ = simulate(iv_at(0.1), fridge, unattended={})
    assert outcome.startswith("UserAbort") and [s[0] for s in fridge.sent] == ["T_mc"], outcome
    fridge = ControlFridge(lambda target, since: None)
    outcome, _, ds, _ = simulate(iv_at(0.1), fridge, unattended={"temperature_not_stable": "g"})
    assert outcome == "completed" and ds.metadata["T_mc_went_on_unstable"] == 1
    assert ask.DURING_A_RUN["temperature_not_stable"] == ("w", "g", "a")


def test_readings_from_before_the_setpoint_do_not_count():
    # readings 0.4 s old: right after the setpoint is sent, the latest reading is from before it
    fridge = ControlFridge()
    outcome, waited, _, _ = simulate(iv_at(0.1, temperature_settle={"stable_for": 0}), fridge)
    assert outcome == "completed" and waited >= 1.0, "the first reading that counts comes 1 s later, not at once"


def test_a_heater_power():
    sweep = Sweep(name="heat", axes=[Axis(control="P_mc", values=[0.0, 1e-6, 2e-6], pause=5)], end={"P_mc": "off"},
                  acquire=[Temperature()])
    fridge = ControlFridge()
    outcome, waited, ds, mfli = simulate(sweep, fridge)
    assert outcome == "completed" and not mfli.events, outcome
    assert [s[:2] for s in fridge.sent] == [("P_mc", 0.0), ("P_mc", 1e-6), ("P_mc", 2e-6), ("off", 0.0)]
    assert waited == 3 * (20 + 5), "power_wait, then the axis's pause, at each step"
    assert column(ds, "T_mc", "P_mc") == [0.0, 1e-6, 2e-6] and ds.metadata["P_mc_power_wait"] == 20
    assert report_for(sweep).total_seconds == waited


def test_the_end_value_and_a_run_that_stops():
    fridge = ControlFridge()
    outcome, _, ds, _ = simulate(gate_vs_T([0.02, 0.05], end=0.03), fridge)
    assert outcome == "completed" and fridge.sent[-1][:2] == ("T_mc", 0.03) and ds.metadata["T_mc_end"] == 0.03
    # an error part-way (the lock-in stops answering on the 4th point, in the 50 mK line): stopped, the heater left
    # at 50 mK
    class Breaking(ControlFridge):
        """Makes the MFLI's demodulator fail from its 4th sample (installed when the first setpoint is sent)."""
        def set(self, name, value):
            if not self.sent:
                demod, count = self.mfli.demods[0], [0]
                original = demod.sample
                def sample():
                    count[0] += 1
                    if count[0] > 3:
                        raise TimeoutError("the MFLI stopped answering")
                    return original()
                demod.sample = sample
            return super().set(name, value)
    fridge = Breaking()
    outcome, _, ds, mfli = simulate(gate_vs_T([0.02, 0.05]), fridge)
    assert outcome.startswith("TimeoutError"), outcome
    assert [s[:2] for s in fridge.sent] == [("T_mc", 0.02), ("T_mc", 0.05)], "no end value after a stop"
    assert not mfli.sigouts[0]._on and mfli.auxouts[0]._offset == 0.2, "the bias and gate made safe as always"
    assert "T_mc_end" in ds.metadata and ds.metadata["T_mc_steps"].count("stable") == 2


def test_with_the_field_the_field_comes_first_and_the_temperature_settles_after_each_field_step():
    # held field and held temperature: the field ramps first, then the setpoint is sent
    both = Sweep(name="iv", axes=[Axis(control="V_sd", values=[0.0, 1e-3])],
                 hold={"V_g": 0.3, "T_mc": 0.1, "field_z": 2e-3}, end={"V_g": 0.3, "T_mc": "off", "field_z": 0.0})
    fridge = ControlFridge()
    outcome, waited, ds, _ = simulate(both, fridge)
    assert outcome == "completed", outcome
    assert abs(fridge.field_at_set[0] - 2e-3) < 1e-9, "the setpoint is sent once the field is there"
    report = report_for(both)
    s = report.seconds
    assert abs(s["settling"] + s["voltage ramps"] + s["magnet pauses"] + s["fridge"] - waited) < 1e-9, (s, waited)
    # a field sweep with T_mc held: stable again after every field step that changes the field
    sweep = Sweep(name="gt_vs_B", axes=[Axis(control="field_z", values=[1e-3, 2e-3, 2e-3, 3e-3], pause=4),
                                        Axis(control="V_g", values=[0.2, 0.3])],
                  hold={"V_sd": 1e-3, "T_mc": 0.05}, end={"V_g": 0.2, "field_z": 0.0, "T_mc": "off"})
    fridge = ControlFridge()
    outcome, waited, ds, _ = simulate(sweep, fridge)
    assert outcome == "completed", outcome
    assert abs(fridge.field_at_set[0] - 1e-3) < 1e-9, "the first field before the fridge"
    steps = [step.split(":")[0] for step in ds.metadata["T_mc_steps"].split("; ")]
    assert steps == ["0.05 K", "0.05 K again after the field step to 0.002 T",
                     "0.05 K again after the field step to 0.003 T"], \
        f"after each field step that changes it (not the first, nor the repeated 2 mT): {steps}"
    s = report_for(sweep).seconds
    assert s["fridge"] == 3 * 11.0 and s["magnet pauses"] == 4 * 4
    assert abs(s["settling"] + s["voltage ramps"] + s["magnet pauses"] + s["fridge"] - waited) < 1e-9, (s, waited)


def thermometry(events, end=0.1):
    return Sweep(name="thermometry", axes=[Axis(control="time", every=1.0, duration=30)],
                 hold={"V_g": 0.3, "V_sd": 1e-3, "T_mc": 0.1}, end={"V_g": 0.3, "T_mc": end}, events=events)


def test_events_send_new_setpoints_without_waiting():
    # Each new setpoint takes the fridge 8 s to reach: the time axis doesn't wait for it, and the data shows it
    fridge = ControlFridge(lambda target, since: target if since >= 8 else target - 0.01)
    sweep = thermometry([At(10.0, set={"T_mc": 0.2}), At(20.0, set={"T_mc": 0.3})])
    outcome, _, ds, _ = simulate(sweep, fridge)
    assert outcome == "completed", outcome
    assert [s[:2] for s in fridge.sent] == [("T_mc", 0.1), ("T_mc", 0.2), ("T_mc", 0.3), ("T_mc", 0.1)], \
        "the held value (waited for), each event's, then the end value"
    assert column(ds, "dIdV", "time") == [float(t) for t in range(31)], "no point delayed by the setpoints"
    assert column(ds, "T_mc_setpoint", "T_mc_setpoint") == [0.1] * 10 + [0.2] * 10 + [0.3] * 11, "as set, at every point"
    measured = column(ds, "T_mc")
    assert measured[:10] == [0.1] * 10 and measured[10:18] == [0.19] * 8 and measured[18:20] == [0.2] * 2, measured
    assert measured[20:28] == [0.29] * 8 and measured[28:] == [0.3] * 3, "the fridge seen following each setpoint"
    meta = ds.metadata
    assert meta["events"] == "at 10 s T_mc = 0.2 K; at 20 s T_mc = 0.3 K", meta["events"]
    steps = meta["T_mc_steps"].split("; ")
    assert steps[0].startswith("0.1 K: stable after") and steps[1:] == ["0.2 K: sent by an event (no wait)",
                                                                        "0.3 K: sent by an event (no wait)"], steps
    report = report_for(sweep)
    assert report.ok and report.seconds["fridge"] == 11.0, "only the held value is waited for: the events add nothing"
    text = format_preflight([report])
    assert "sets the fridge: T_mc 0.1, then 2 more by events, 0.2 to 0.3 K, then 0.1 K if it completes" in text, text


def test_event_setpoints_are_checked_before_anything_moves():
    fridge = ControlFridge()
    outcome, _, ds, mfli = simulate(thermometry([At(10.0, set={"T_mc": 0.2}), At(20.0, set={"T_mc": 1.6})]), fridge)
    moved = [e for e in mfli.events if e[0].endswith(".offset") or e[0].endswith(".on")]
    assert outcome.startswith("ValueError") and "above 1.5 K" in outcome, outcome
    assert not fridge.sent and not moved and ds is None, (fridge.sent, moved)
    report = report_for(thermometry([At(20.0, set={"T_mc": 1.6})]))
    assert not report.ok and "above 1.5 K" in report.problems[0], report.problems
    refused(lambda: At(10.0, set={"P_mc": 1e-6}), "can't change P_mc")
    refused(lambda: Sweep(name="x", axes=[Axis(control="time", every=1.0, duration=30)], hold={"V_g": 0.3, "V_sd": 0.0},
                          end={"V_g": 0.3}, events=[At(10.0, set={"T_mc": 0.2})]), "so T_mc must be in hold")


def test_no_fridge_or_one_that_cannot_be_set_stops_before_anything_moves():
    for fridge, expected in ((None, "isn't connected"), (ControlFridge(problem="decs_visa's list is wrong"),
                                                         "can't set the fridge: decs_visa's list is wrong")):
        outcome, _, ds, mfli = simulate(iv_at(0.1), fridge)
        assert outcome.startswith("RuntimeError") and expected in outcome and ds is None, outcome
        assert not mfli.events or not [e for e in mfli.events if e[0].endswith(".on")], "nothing moved"
        assert fridge is None or fridge.sent == []
    fridge = ControlFridge()
    outcome, _, ds, _ = simulate(gate_vs_T([0.02, 1.6]), fridge)
    assert outcome.startswith("ValueError") and "above 1.5 K" in outcome and fridge.sent == [] and ds is None


def test_the_printed_report():
    text = format_preflight([report_for(gate_vs_T([0.02, 0.05, 0.1], temperature_settle={"stable_for": 120}))])
    assert "sets the fridge: T_mc 0.02 to 0.1 (3 steps) K, then 0.02 K if it completes" in text, text
    assert "fridge stable 6 min 03 s" in text, text


# ---------------------------------------------------------------- the Proteox: setting through decs_visa

READBACK = dict(readback_wait=0.01, readback_every=0.01, readback_for=0.1)     # (instead of 1 s, 2 s, 30 s)


def proteox(server, **changes):
    return Proteox("proteox", server=server, host=server.host, port=server.port, **(FAST | READBACK | changes))


VALUES = {"get_MC_T": "0.0112", "get_MC_T_SP": "0.0", "get_MC_H": "0.0"}


@contextmanager
def logged_messages():
    """Every log message while inside (a list of strings)."""
    messages, handler, root = [], logging.Handler(logging.DEBUG), logging.getLogger()
    handler.emit = lambda record: messages.append(record.getMessage())
    previous = root.level
    root.addHandler(handler)
    root.setLevel(logging.DEBUG)
    try:
        yield messages
    finally:
        root.removeHandler(handler)
        root.setLevel(previous)


def test_setting_and_reading_back():
    server = FakeServer(values=VALUES)
    f = proteox(server)
    try:
        assert f.set("T_mc", 0.1) == 0.1 and f.read("T_mc_setpoint") == 0.1
        assert server.fake.commands[-3:] == ["set_MC_T:0.1", "get_MC_T_SP", "get_MC_T_SP"]
        assert f.set("P_mc", 2e-6) == 2e-6 and server.fake.commands[-2:] == ["set_MC_H:2e-06", "get_MC_H"]
        f.heater_off()
        assert server.fake.commands[-2:] == ["set_MC_H_OFF:0", "get_MC_H"] and f.read("P_mc") == 0.0
        refused(lambda: f.set("T_mc", -0.1), "not a valid value", FridgeNotSet)
        refused(lambda: f.set("T_mc", math.nan), "not a valid value", FridgeNotSet)
        server.fake.ignore_sets = True
        refused(lambda: f.set("T_mc", 0.2), "Sent set_MC_T:0.2 3 times, but T_mc_setpoint still reads back as 0.1 K, "
                                            "not 0.2 K", FridgeNotSet)
        assert server.fake.commands.count("set_MC_T:0.2") == 3, "sent again, 3 times in all"
    finally:
        f.close()


def test_a_setting_that_takes_a_while_to_show_is_waited_for():
    import inspect
    defaults = inspect.signature(Proteox.__init__).parameters
    assert [defaults[k].default for k in ("readback_wait", "readback_every", "readback_for", "set_attempts")] == \
        [1.0, 2.0, 30.0, 3], "DECS takes a few seconds to show a new setpoint (lab, 2026-11-30)"
    server = FakeServer(values=VALUES)
    f = proteox(server, readback_for=10.0)
    try:
        server.fake.stale_reads = 3                     # the first 3 reads still show the old setpoint
        assert f.set("T_mc", 0.1) == 0.1
        assert server.fake.commands.count("set_MC_T:0.1") == 1 and server.fake.commands.count("get_MC_T_SP") == 4, \
            "sent once, read back until it showed"
    finally:
        f.close()
    # slower than one read-back window: sent again (the second send doesn't restart DECS's delay)
    server = FakeServer(values=VALUES)
    f = proteox(server, readback_every=0.04, readback_for=0.1)
    try:
        server.fake.stale_reads = 5
        with logged_messages() as messages:
            assert f.set("T_mc", 0.1) == 0.1
        assert server.fake.commands.count("set_MC_T:0.1") == 2, server.fake.commands
        assert any("still reads back as 0 K (not 0.1) 0.1 s after set_MC_T:0.1: sending it again" in m
                   for m in messages), messages
    finally:
        f.close()


def test_a_refused_setting_is_not_sent_again_and_reading_goes_on():
    server = FakeServer(values=VALUES)
    f = proteox(server)
    try:
        server.fake.set_faults = ["shutdown"]
        refused(lambda: f.set("T_mc", 0.1), "DECS refused 'set_MC_T:0.1'", FridgeNotSet)
        assert server.fake.commands.count("set_MC_T:0.1") == 1 and server.starts == 1, "sent once, not repeated"
        assert f.T_mc() == 0.0112 and server.starts == 2, "the next reading reconnects"
        server.fake.set_faults = ["silent"]                     # no reply: a timeout, so it is sent again
        assert f.set("T_mc", 0.1) == 0.1 and server.fake.commands.count("set_MC_T:0.1") == 2
    finally:
        f.close()


def test_decs_visas_command_list_must_match_the_decs_version():
    assert command_list_for("0.5.1.1312") == COMMAND_LIST_OLD and command_list_for("1.4.9") == COMMAND_LIST_OLD
    assert command_list_for("1.7.2.9015") == COMMAND_LIST_NEW and command_list_for("2.0") == COMMAND_LIST_NEW
    assert command_list_for("1.6.0") is None and command_list_for("x") is None and command_list_for(None) is None
    # this lab's DECS (0.5.1) with decs_visa's default list: refused, nothing sent, and said at the start
    server = FakeServer(values=VALUES, idn="QD - Oxford, DECS, decs-5579d1, 0.5.1.1312", command_list=COMMAND_LIST_NEW)
    f = proteox(server)
    try:
        assert "needs decs_visa's command list Proteox_cmd_uri_v0" in f.set_problem()
        refused(lambda: f.set("T_mc", 0.1), "from .command_dictionary import Proteox_cmd_uri_v0 as cmd_uri",
                FridgeNotSet)
        refused(lambda: f.heater_off(), "Not sent", FridgeNotSet)
        assert not [c for c in server.fake.commands if c.startswith("set_")] and f.T_mc() == 0.0112, "reading is fine"
        server._command_list = COMMAND_LIST_OLD
        assert f.set_problem() is None and f.set("T_mc", 0.05) == 0.05
    finally:
        f.close()
    # a version decs_visa has no list for: refused
    server = FakeServer(values=VALUES, idn="QD - Oxford, DECS, x, 1.6.0")
    f = proteox(server)
    try:
        assert "has no command list for it" in f.set_problem()
    finally:
        f.close()
    # what decs_visa's command_parser.py imports, read from its folder
    folder = tempfile.mkdtemp()
    server = DecsVisaServer(folder)
    assert server.command_list() is None, "no decs_visa_tools folder"
    os.makedirs(os.path.join(folder, "decs_visa_tools"))
    with open(os.path.join(folder, "decs_visa_tools", "command_parser.py"), "w", encoding="utf-8") as fh:
        fh.write("import time\n\nfrom .base_logger import logger\n\n"
                 "# from .command_dictionary import Proteox_cmd_uri as cmd_uri\n"
                 "from .command_dictionary import Proteox_cmd_uri_v0 as cmd_uri\n")
    assert server.command_list() == COMMAND_LIST_OLD, "the line in use, not the commented one"


if __name__ == "__main__":
    run_tests(globals())
