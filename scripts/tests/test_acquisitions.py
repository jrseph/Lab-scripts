"""
What a measurement acquires (engine/acquire.py), time as an axis, events at given times, the fridge's temperature,
and measurements that don't use the MFLI. Simulated instruments: no instruments needed.

Run from the scripts folder:      python tests/test_acquisitions.py

Checked:
  - the descriptions: mistakes are refused with a reason, before anything is connected;
  - a time axis reads each point at its time (no settling in between), saves when each point was REALLY read,
    counts late points, restarts at 0 on each line when inner, and repeats the inner sweep when outer;
  - events step a held control at their times, by its usual ramp; the control is saved at every point, and the
    events' times go in the metadata; their values are checked against the limits before anything moves;
  - Temperature: the latest background reading at each point, NaN (counted) when there is none, its own time
    on a time axis; the fridge's temperature in the metadata;
  - a measurement that uses neither the bias, the gate nor the demodulator never touches the MFLI;
  - a one-off reading (axes=[]): every acquisition once, after the usual settling, one value per column; the held
    controls set and left in the safe order; one point in the pre-flight check, its time equal to the engine's;
  - the pre-flight check: instruments, warnings, problems, and durations equal to the engine's waits;
  - the default (Demod() only) is unchanged: tests/test_engine_matches_old_scripts.py.
"""

import math
from contextlib import contextmanager
import time as real_time

import numpy as np

import helpers  # noqa: F401  (sets up the import path)
from helpers import LIMITS, NoSleep, fixed_config, keyboard, no_waiting, refused, run_tests, saved_data, temporary_experiment

from qcodes.parameters import Parameter, ParameterWithSetpoints  # noqa: E402
from qcodes.station import Station  # noqa: E402
from qcodes.validators import Arrays  # noqa: E402
from qcodes.dataset import load_by_id  # noqa: E402

from config.wiring import resolve_wiring  # noqa: E402
from core.fridge import Fridge, connect_fridge  # noqa: E402
from core.utils import lin  # noqa: E402
from engine.acquire import Demod, Stream, Temperature, Trace  # noqa: E402
import engine.sweep as eng  # noqa: E402
from engine.preflight import format_preflight, preflight  # noqa: E402
from engine.sweep import At, Axis, Sweep, acquire_in_every, run_sweep  # noqa: E402
from instruments.proteox import BackgroundReader  # noqa: E402
import instruments.mfli as mfli_mod  # noqa: E402
import instruments.mfli_stream as stream_mod  # noqa: E402
from instruments.mfli_stream import aux_rate  # noqa: E402
from simulated.mfli import FakeMFLI, check_rules  # noqa: E402

no_waiting(eng, mfli_mod, stream_mod)
EXP = temporary_experiment("acquisitions")
STEPS = {"gate_increment": 0.05, "gate_pause": 0.05, "bias_increment": 1e-3, "bias_pause": 0.02}   # pauses NOT 0
STANDARD = resolve_wiring("standard", {"sigout": 1000}, 1e-7)
HELD = {"V_g": 0.3, "V_sd": 1e-3}


class FakeFridge:
    """Stands in for core/fridge.py's Fridge: each reading was taken 0.4 s before it is asked for. `values`: what
    successive points get (None: no recent reading); after them, 12.3 mK."""
    AGE = 0.4

    def __init__(self, values=()):
        self.values = list(values)
        self.also = []                                   # each read_also(...) asked, in order

    def fresh(self, name):
        if name != "T_mc":
            return 0.8, NoSleep.time() - self.AGE
        value = self.values.pop(0) if self.values else 0.0123
        return None if value is None else (value, NoSleep.time() - self.AGE)

    def read_also(self, names):
        self.also.append(list(names))

    def metadata(self):
        return {"fridge_T_mc_start": 0.0123, "decs_version": "0.9"}


def simulate(sweep, fridge=None, mfli=True, prepare=None, config=None, wiring=STANDARD):
    """Run a sweep on simulated instruments. Returns (outcome, engine's waits in s, dataset or None, the MFLI)."""
    cfg = config or fixed_config()
    station = Station()
    lockin = FakeMFLI(cfg.mfli)
    if mfli:
        station.mfli = lockin
    if prepare:
        prepare(lockin)
    NoSleep.total = 0.0
    before = len(EXP.data_sets())
    with keyboard():
        try:
            run_sweep(station, EXP, sweep, voltage_steps=STEPS, extra_metadata={}, config=cfg, device_limits=LIMITS,
                      wiring=wiring, fridge=fridge)
            outcome = "completed"
        except BaseException as e:
            outcome = f"{type(e).__name__}: {e}"
    dataset = load_by_id(EXP.last_data_set().run_id) if len(EXP.data_sets()) > before else None
    return outcome, NoSleep.total, dataset, lockin


def column(dataset, name, axis=None):
    data = saved_data(dataset)[name]
    return list(np.round(np.asarray(data[axis or name], float), 9))


def estimate(sweep, config=None):
    report = preflight(sweep, wiring=STANDARD, config=config or fixed_config(), voltage_steps=STEPS, device_limits=LIMITS)
    assert report.ok, report.problems
    return report


# ---------------------------------------------------------------- the descriptions

def test_what_is_acquired_by_default_and_as_written():
    gate = Axis(control="V_g", values=[0.2, 0.3])
    assert Sweep(name="x", axes=[gate], hold={"V_sd": 0}, end={"V_g": 0}).acquisitions() == [Demod()]
    both = Sweep(name="x", axes=[gate], hold={"V_sd": 0}, end={"V_g": 0}, acquire=[Demod(), Temperature("T_mc")])
    assert [a.describe() for a in both.acquisitions()] == ["Demod()", "Temperature(T_mc)"]
    assert Temperature() == Temperature("T_mc") == Temperature(reading="T_mc")
    refused(lambda: Temperature("T_50K"), "the fridge readings are: T_mc")
    refused(lambda: Sweep(name="x", axes=[gate], hold={"V_sd": 0}, end={"V_g": 0}, acquire=[]), "acquire is empty")
    refused(lambda: Sweep(name="x", axes=[gate], hold={"V_sd": 0}, end={"V_g": 0}, acquire=[Demod(), Demod()]),
            "more than once")


def test_time_axis_descriptions():
    axis = Axis(control="time", every=1.0, duration=5)
    assert list(axis.points()) == [0, 1, 2, 3, 4, 5]
    assert len(Axis(control="time", every=1.0, duration=10.5).points()) == 11          # up to duration, not beyond
    assert len(Axis(control="time", every=0.1, duration=1.0).points()) == 11           # (no rounding loss)
    refused(lambda: Axis(control="time", every=1.0), "needs every=")
    refused(lambda: Axis(control="time", every=1.0, duration=5, values=[0, 1]), "not values")
    refused(lambda: Axis(control="time", every=1.0, duration=5, hysteretic=True), "time only goes one way")
    refused(lambda: Axis(control="V_g", values=[0, 1], every=1.0), "for a time axis")
    time_axis = Axis(control="time", every=1.0, duration=5)
    refused(lambda: Sweep(name="x", axes=[time_axis], hold={**HELD, "time": 1.0}, end={"V_g": 0}), "time can only be an axis")
    refused(lambda: Sweep(name="x", axes=[time_axis, time_axis], hold=HELD, end={"V_g": 0}), "more than once")
    named =Sweep(name="noise", axes=[time_axis], hold=HELD, end={"V_g": 0.3})
    assert named.dataset_name() == "noise | t = 0 to 5 s, V_g = 0.3 V, V_sd = 0.001 V"


def test_a_measurement_without_the_mfli():
    heating = Sweep(name="heating", axes=[Axis(control="time", every=1.0, duration=60)], acquire=[Temperature("T_mc")])
    assert not heating.uses_mfli() and heating.instruments() == {"proteox"} and heating.dataset_name() == "heating | t = 0 to 60 s"
    # the default acquisition reads the lock-in, so V_sd and V_g must be said
    refused(lambda: Sweep(name="x", axes=[Axis(control="time", every=1.0, duration=60)]), "V_sd is neither swept nor held")
    # using an output means saying what both do, as always
    refused(lambda: Sweep(name="x", axes=[Axis(control="time", every=1.0, duration=60)], hold={"V_g": 0.2},
                          end={"V_g": 0.2}, acquire=[Temperature()]), "V_sd is neither swept nor held")
    refused(lambda: Sweep(name="x", axes=[Axis(control="time", every=1.0, duration=60)], hold={"V_sd": 0.0},
                          acquire=[Temperature()]), "V_g is neither swept nor held")
    refused(lambda: Sweep(name="x", axes=[Axis(control="time", every=1.0, duration=60)], hold={"V_sd": 0.0, "V_g": 0.2},
                          acquire=[Temperature()]), "where the gate should be left")


def test_an_output_that_is_not_in_the_wiring_is_refused_before_anything_moves():
    """A measurement naming an output the wiring doesn't have (more_outputs in my_setup/device.py) is refused by
    run_sweep before anything is set or saved. (Moving the ones it has: tests/test_more_outputs.py.)"""
    sweep = Sweep(name="heater", axes=[Axis(control="time", every=1.0, duration=10)],
                  hold={"V_sd": 0.0, "V_g": 0.3, "V_h": 0.0}, end={"V_g": 0.3}, events=[At(3.0, set={"V_h": 1e-3})])
    outcome, waited, dataset, _ = simulate(sweep)
    assert outcome == "ValueError: heater: V_h isn't in the wiring (V_sd, V_g). Nothing has been moved.", outcome
    assert dataset is None and waited == 0.0


def test_a_bias_found_on_beyond_its_limits_is_not_started_from():
    """The bias's limits (device_limits['V_sd'], else +/-0.5 V at the device; 2026-12-09): a bias found already on
    beyond them (e.g. left so in LabOne) refuses the start. The cleanup still takes it to 0 V and switches it off.
    (A divider of 1: with 1000, the Signal Output's range keeps it within about 10 mV anyway.)"""
    def left_on(lockin):
        lockin.sigouts[0]._on, lockin.sigouts[0]._offset = True, 0.6
    sweep = Sweep(name="iv", axes=[Axis(control="V_sd", values=[0.0, 1e-3])], hold={"V_g": 0.3}, end={"V_g": 0.3})
    outcome, _, dataset, lockin = simulate(sweep, prepare=left_on, wiring=resolve_wiring("standard", {"sigout": 1}, 1e-7))
    assert outcome.startswith("RuntimeError: The bias output is already ON with 0.6 V DC at the device, outside a "
                              "bias's default limits (-0.5, 0.5) V (to set your own: device_limits['V_sd'] in "
                              "my_setup/device.py). The measurement doesn't start: the cleanup now ramps the bias to "
                              "0 V and switches it off."), outcome
    assert dataset is None and lockin.sigouts[0].offset() == 0.0 and not lockin.sigouts[0].on(),         (lockin.sigouts[0].offset(), lockin.sigouts[0].on())


def test_event_descriptions():
    time_axis = Axis(control="time", every=1.0, duration=10)
    ok = Sweep(name="joule", axes=[time_axis], hold={"V_g": 0.3, "V_sd": 0.0}, end={"V_g": 0.3},
               events=[At(7.0, set={"V_sd": 0.0}), At(3.0, set={"V_sd": 2e-3})])
    assert list(ok.values_of("V_sd")) == [0.0, 2e-3, 0.0], "the held value, then the events' values in time order"
    assert At(time=3.0, set={"V_g": 0.2}).describe() == "at 3 s V_g = 0.2 V"
    refused(lambda: At(3.0, set={}), "sets nothing")
    refused(lambda: At(3.0, set={"field_z": 0.1}), "can't change field_z")
    refused(lambda: Sweep(name="x", axes=[Axis(control="V_g", values=[0, 1])], hold={"V_sd": 0}, end={"V_g": 0},
                          events=[At(3.0, set={"V_sd": 1e-3})]), "time as the only axis")
    refused(lambda: Sweep(name="x", axes=[time_axis], hold={"V_g": 0.3}, end={"V_g": 0.3},
                          events=[At(3.0, set={"V_sd": 1e-3})]), "V_sd is neither swept nor held")
    refused(lambda: Sweep(name="x", axes=[time_axis], hold={"V_g": 0.3, "V_sd": 0.0}, end={"V_g": 0.3},
                          events=[At(10.5, set={"V_sd": 1e-3})]), "after the last point")


def test_acquire_always_is_added_to_every_measurement_once():
    gate = Sweep(name="gt", axes=[Axis(control="V_g", values=[0.2, 0.3])], hold={"V_sd": 0}, end={"V_g": 0})
    temp = Sweep(name="t", axes=[Axis(control="time", every=1.0, duration=5)], acquire=[Temperature()])
    extended = acquire_in_every([gate, temp], [Temperature("T_mc")])
    assert [[a.describe() for a in s.acquisitions()] for s in extended] == [["Demod()", "Temperature(T_mc)"],
                                                                           ["Temperature(T_mc)"]]
    assert acquire_in_every([gate], []) == [gate]
    refused(lambda: acquire_in_every([temp], [Demod()]), "V_sd is neither swept nor held")


# ---------------------------------------------------------------- the engine

def test_a_time_axis_reads_each_point_at_its_time():
    sweep = Sweep(name="noise", axes=[Axis(control="time", every=0.5, duration=3)], hold=HELD, end={"V_g": 0.3})
    outcome, waited, ds, _ = simulate(sweep)
    assert outcome == "completed", outcome
    assert column(ds, "dIdV", "time") == [0.0, 0.5, 1.0, 1.5, 2.0, 2.5, 3.0]
    report = estimate(sweep)
    assert abs(report.total_seconds - waited) < 1e-9, (report.seconds, waited)
    settling = 5e-3 + 0.01 * 1.0            # fixed_config: TC 0.01 s x settle 1, + 5 ms
    assert abs(report.seconds["settling"] - 4 * settling) < 1e-12 and report.seconds["waiting"] == 3.0, \
        "the usual 4x settling once, then no settling between the points"
    assert ds.metadata["time_every"] == 0.5 and ds.metadata["time_points_late"] == 0 and "time_axis_started" in ds.metadata
    assert "acquire" not in ds.metadata, "the default acquisition adds nothing to the metadata"


def test_a_late_point_is_saved_when_it_was_really_read():
    def slow_third_sample(mfli):
        original, count = mfli.demods[0].sample, [0]
        def sample():
            count[0] += 1
            if count[0] == 3:
                NoSleep.total += 0.7          # this reading takes 0.7 s
            return original()
        mfli.demods[0].sample = sample
    sweep = Sweep(name="noise", axes=[Axis(control="time", every=0.5, duration=3)], hold=HELD, end={"V_g": 0.3})
    outcome, _, ds, _ = simulate(sweep, prepare=slow_third_sample)
    assert outcome == "completed" and column(ds, "dIdV", "time") == [0.0, 0.5, 1.0, 1.7, 2.0, 2.5, 3.0], \
        column(ds, "dIdV", "time")
    assert ds.metadata["time_points_late"] == 1, "one point late, and no catch-up burst after it"


def test_an_inner_time_axis_restarts_on_each_line():
    sweep = Sweep(name="noise_vs_gate", axes=[Axis(control="V_g", values=[0.2, 0.3, 0.4]),
                                              Axis(control="time", every=1.0, duration=2)],
                  hold={"V_sd": 1e-3}, end={"V_g": 0.2})
    outcome, waited, ds, _ = simulate(sweep)
    assert outcome == "completed" and column(ds, "dIdV", "time") == [0.0, 1.0, 2.0] * 3
    assert column(ds, "dIdV", "V_g") == [0.2] * 3 + [0.3] * 3 + [0.4] * 3
    assert abs(estimate(sweep).total_seconds - waited) < 1e-9


def test_an_outer_time_axis_repeats_the_inner_sweep():
    def lines(every):
        return Sweep(name="gt_vs_t", axes=[Axis(control="time", every=every, duration=2 * every),
                                           Axis(control="V_g", values=lin(0.2, 0.3, 3))],
                     hold={"V_sd": 1e-3}, end={"V_g": 0.2}, plot_x="V_g")
    outcome, waited, ds, _ = simulate(lines(10.0))           # each line takes well under 10 s
    assert outcome == "completed" and column(ds, "dIdV", "time") == [0.0] * 3 + [10.0] * 3 + [20.0] * 3
    assert abs(estimate(lines(10.0)).total_seconds - waited) < 1e-9
    outcome, waited, ds, _ = simulate(lines(0.01))           # each line takes longer: the next starts straight away
    starts = sorted(set(column(ds, "dIdV", "time")))
    assert outcome == "completed" and len(starts) == 3 and starts[1] > 0.01 and ds.metadata["time_points_late"] == 2
    assert abs(estimate(lines(0.01)).total_seconds - waited) < 1e-9


def test_events_step_the_bias_at_their_times():
    sweep = Sweep(name="joule", axes=[Axis(control="time", every=1.0, duration=10)], hold={"V_g": 0.3, "V_sd": 0.0},
                  end={"V_g": 0.3}, events=[At(3.0, set={"V_sd": 2e-3}), At(7.0, set={"V_sd": 0.0})])
    outcome, waited, ds, mfli = simulate(sweep)
    assert outcome == "completed", outcome
    assert column(ds, "V_sd", "V_sd") == [0.0] * 3 + [2e-3] * 4 + [0.0] * 4, "V_sd as set, at every point"
    times = column(ds, "dIdV", "time")
    assert times[3] == 3.04 and times[7] == 7.04, f"just after each event's ramp (2 steps of 20 ms): {times}"
    meta = ds.metadata
    assert (meta["event_1_started_s"], meta["event_1_done_s"], meta["event_2_started_s"]) == (3.0, 3.04, 7.0), meta
    assert meta["events"] == "at 3 s V_sd = 0.002 V; at 7 s V_sd = 0 V"
    offsets = [round(e[1], 9) for e in mfli.events if e[0] == "sigout0.offset"]
    assert max(offsets) == 2.0, "2 mV at the device = 2 V at the sigout (/1000)"
    assert mfli.sigouts[0]._offset == 0.0 and not mfli.sigouts[0]._on and mfli.auxouts[0]._offset == 0.3
    assert abs(estimate(sweep).total_seconds - waited) < 1e-9


def test_event_values_are_checked_before_anything_moves():
    for event, expected in ((At(3.0, set={"V_sd": 20e-3}), "V_sd"), (At(3.0, set={"V_g": 7.0}), "limits")):
        sweep = Sweep(name="x", axes=[Axis(control="time", every=1.0, duration=5)], hold={"V_g": 0.3, "V_sd": 0.0},
                      end={"V_g": 0.3}, events=[event])
        outcome, _, ds, mfli = simulate(sweep)
        moved = [e for e in mfli.events if e[0].endswith(".offset") or e[0].endswith(".on")]
        assert outcome.startswith("ValueError") and ds is None and not moved, (outcome, moved[:2])
        report = preflight(sweep, wiring=STANDARD, config=fixed_config(), voltage_steps=STEPS, device_limits=LIMITS)
        assert not report.ok and expected in " ".join(report.problems), report.problems


def test_the_fridge_temperature_at_each_point():
    sweep = Sweep(name="heat", axes=[Axis(control="time", every=1.0, duration=4)], hold=HELD, end={"V_g": 0.3},
                  acquire=[Demod(), Temperature("T_mc")])
    outcome, _, ds, _ = simulate(sweep, fridge=FakeFridge([0.012, None, 0.013]))
    assert outcome == "completed", outcome
    values = column(ds, "T_mc")
    assert values[0] == 0.012 and math.isnan(values[1]) and values[2:] == [0.013, 0.0123, 0.0123], values
    ages = [t - r for t, r in zip(column(ds, "T_mc_time", "time"), column(ds, "T_mc_time"))]
    # (a unix time near 1.8e9 s resolves to about 0.2 us)
    assert all(math.isnan(a) or abs(a - FakeFridge.AGE) < 1e-6 for a in ages), f"T_mc_time on the time axis's clock: {ages}"
    meta = ds.metadata
    assert meta["T_mc_missing"] == 1 and meta["fridge_T_mc_start"] == 0.0123 and meta["decs_version"] == "0.9"
    assert meta["acquire"] == "Demod(), Temperature(T_mc)" and "dIdV" in saved_data(ds)
    # no fridge connected: every point NaN, counted, and the run still completes
    outcome, _, ds, _ = simulate(sweep, fridge=None)
    assert outcome == "completed" and all(math.isnan(v) for v in column(ds, "T_mc")) and ds.metadata["T_mc_missing"] == 5
    # without a time axis there is no T_mc_time
    gate = Sweep(name="gt", axes=[Axis(control="V_g", values=[0.2, 0.3])], hold={"V_sd": 1e-3}, end={"V_g": 0.2},
                 acquire=[Demod(), Temperature()])
    outcome, _, ds, _ = simulate(gate, fridge=FakeFridge())
    assert outcome == "completed" and sorted(saved_data(ds)) == ["T_mc", "dIdV", "demod_R", "demod_X",
                                                                          "demod_Y", "demod_phase"]


def test_a_measurement_without_the_mfli_never_touches_it():
    heating = Sweep(name="heating", axes=[Axis(control="time", every=1.0, duration=3)], acquire=[Temperature()])
    outcome, waited, ds, mfli = simulate(heating, fridge=FakeFridge(), mfli=False)      # no MFLI in the station at all
    assert outcome == "completed" and not mfli.events and waited == 3.0, (outcome, waited)
    assert column(ds, "T_mc") == [0.0123] * 4 and "config_mfli" not in ds.metadata
    report = estimate(heating)
    assert report.instruments == {"proteox"} and report.total_seconds == 3.0


# ---------------------------------------------------------------- a one-off reading (no axis)

def test_a_one_off_reading_described():
    state = Sweep(name="fridge_state", axes=[], acquire=[Temperature()])
    assert not state.uses_mfli() and state.instruments() == {"proteox"} and state.stored_order() == []
    assert state.dataset_name() == "fridge_state" and state.end_text() == ""
    once = Sweep(name="lockin_once", axes=[], hold=HELD, end={"V_g": 0.2})
    assert once.dataset_name() == "lockin_once | V_g = 0.3 V, V_sd = 0.001 V", once.dataset_name()
    refused(lambda: Sweep(name="x", axes=[], hold=HELD, end={"V_g": 0.2}, plot_x="V_g"), "plot_x must be one of")
    refused(lambda: Sweep(name="x", axes=[], hold=HELD, end={"V_g": 0.2}, events=[At(1.0, set={"V_sd": 0.0})]),
            "events need time as the only axis")
    refused(lambda: Sweep(name="x", axes=[]), "V_sd is neither swept nor held")      # the lock-in, by default


def test_a_one_off_reading_reads_once():
    once = Sweep(name="lockin_once", axes=[], hold=HELD, end={"V_g": 0.2}, acquire=[Demod(), Temperature()])
    outcome, waited, ds, mfli = simulate(once, fridge=FakeFridge([0.011]))
    assert outcome == "completed", outcome
    data = saved_data(ds)
    assert sorted(data) == ["T_mc", "dIdV", "demod_R", "demod_X", "demod_Y", "demod_phase"], sorted(data)
    assert all(list(data[name]) == [name] and np.asarray(data[name][name]).size == 1 for name in data), \
        "one value per column, and no setpoints"
    assert column(ds, "T_mc") == [0.011] and ds.metadata["V_g"] == 0.3 and ds.metadata["V_g_end"] == 0.2
    assert (ds.metadata["V_g_limit_low"], ds.metadata["V_g_limit_high"]) == (-6.0, 6.0)
    assert (ds.metadata["V_sd_limit_low"], ds.metadata["V_sd_limit_high"]) == (-0.5, 0.5), "a bias's default"
    assert check_rules(mfli, HELD["V_g"], 0.2, STEPS["bias_increment"]) == [], "set and left in the safe order"
    report = estimate(once)
    assert report.points == 1 and abs(waited - report.total_seconds) < 1e-9, (waited, report.total_seconds)
    assert "     1 point, about " in format_preflight([report])

    state = Sweep(name="fridge_state", axes=[], acquire=[Temperature()])      # no MFLI in the station at all
    outcome, waited, ds, mfli = simulate(state, fridge=FakeFridge(), mfli=False)
    assert outcome == "completed" and not mfli.events and waited == 0.0, (outcome, waited)
    assert column(ds, "T_mc") == [0.0123] and estimate(state).total_seconds == 0.0


# ---------------------------------------------------------------- the pre-flight check

def test_preflight_warnings_and_the_printed_report():
    config = fixed_config()
    config.mfli.demod.filter_time_constant = 0.1                  # 0.1 s x settle 1 + 5 ms > 0.05 s
    fast = Sweep(name="fast", axes=[Axis(control="time", every=0.05, duration=2)], hold=HELD, end={"V_g": 0.3},
                 acquire=[Demod(), Temperature()])
    report = estimate(fast, config)
    timed = [w for w in report.warnings if w.startswith("Time axis")]
    assert len(timed) == 2 and "not independent" in timed[0] and "same temperature" in timed[1], report.warnings
    slow = Sweep(name="slow", axes=[Axis(control="time", every=5.0, duration=10)], hold=HELD, end={"V_g": 0.3},
                 acquire=[Demod(), Temperature()])           # (DECS gives a reading about every 5 s)
    assert not [w for w in estimate(slow, config).warnings if w.startswith("Time axis")]
    assert report.instruments == {"mfli", "proteox"}
    joule = Sweep(name="joule", axes=[Axis(control="time", every=1.0, duration=10)], hold={"V_g": 0.3, "V_sd": 0.0},
                  end={"V_g": 0.3}, events=[At(3.0, set={"V_sd": 2e-3})], acquire=[Demod(), Temperature()])
    heating = Sweep(name="heating", axes=[Axis(control="time", every=1.0, duration=60)], acquire=[Temperature()])
    text = format_preflight([estimate(joule), estimate(heating)])
    assert "acquires: Demod(), Temperature(T_mc)\n" in text and "events: at 3 s V_sd = 0.002 V" in text
    assert "acquires: Temperature(T_mc) (the MFLI isn't used" in text and "waiting 1 min 00 s" in text, text


# ---------------------------------------------------------------- a trace at every point (the engine's arrays)

class FakeTrace:
    """Stands in for a trace acquisition (a stream, to come): n samples at every point, the third one lost (NaN)."""
    instruments = ()

    def __init__(self, n=5, rate=10.0, fields=1):
        self.n, self.rate, self.fields = n, rate, fields

    def describe(self):
        return "FakeTrace()"

    def trace(self, config=None):
        return Trace(self.n, self.fields, self.rate)

    def seconds_per_point(self, config=None):
        return self.n / self.rate

    def start(self, **kwargs):
        return _FakeTraceReading(self.n, self.rate)


class _FakeTraceReading:
    settle_s = 0.0

    def __init__(self, n, rate):
        self.times = np.arange(n) / rate                  # the SAME time axis at every point
        self.t = Parameter("fake_t", label="Time in the trace", unit="s", get_cmd=lambda: self.times,
                           vals=Arrays(shape=(n,)))
        self.trace = ParameterWithSetpoints("fake", unit="V", setpoints=(self.t,), vals=Arrays(shape=(n,)))
        self.parameters = [self.trace]
        self.points = 0

    def read(self):
        self.points += 1
        values = np.arange(len(self.times)) + 10.0 * self.points
        values[2] = np.nan
        return [(self.trace, values), (self.t, self.times)]

    def metadata(self):
        return {}

    def end_metadata(self):
        return {}


@contextmanager
def acquiring(*extra):
    """Every Sweep also acquires `extra` (an acquisition the Acquisition type doesn't know yet)."""
    original = Sweep.acquisitions
    Sweep.acquisitions = lambda self: [*original(self), *extra]
    try:
        yield
    finally:
        Sweep.acquisitions = original


def test_a_trace_at_every_point_grids_with_the_axes():
    sweep = Sweep(name="traces", axes=[Axis(control="V_g", values=[0.1, 0.2]), Axis(control="V_sd", values=[0.0, 1e-3, 2e-3])],
                  end={"V_g": 0.1})
    with acquiring(FakeTrace()):
        outcome, _, ds, _ = simulate(sweep)
    assert outcome == "completed", outcome
    grid = ds.to_xarray_dataset()["fake"]
    assert grid.dims == ("V_g", "V_sd", "fake_t") and grid.shape == (2, 3, 5), (grid.dims, grid.shape)
    assert list(grid["fake_t"].values) == [0.0, 0.1, 0.2, 0.3, 0.4]
    last = grid.sel(V_g=0.2, V_sd=2e-3).values
    assert math.isnan(last[2]) and list(last[[0, 1, 3, 4]]) == [60.0, 61.0, 63.0, 64.0], last
    assert "dIdV" in saved_data(ds), "the demodulator as well, one value per point"
    assert ds.get_parameter_data()["fake"]["fake"].shape == (2, 3, 5), "stored as arrays: one per point"


def test_a_trace_with_no_axes_is_one_long_trace():
    sweep = Sweep(name="one_trace", axes=[], hold=HELD, end={"V_g": 0.3})
    with acquiring(FakeTrace(n=7)):
        outcome, _, ds, _ = simulate(sweep)
    assert outcome == "completed", outcome
    data = ds.get_parameter_data()["fake"]
    assert np.shape(data["fake"]) == (1, 7) and list(data["fake_t"][0]) == [i / 10 for i in range(7)], data


def test_the_preflight_gives_the_traces_size_and_time_and_refuses_one_too_big():
    sweep = Sweep(name="traces", axes=[Axis(control="V_g", values=[0.1, 0.2]), Axis(control="V_sd", values=[0.0, 1e-3, 2e-3])],
                  end={"V_g": 0.1})
    with acquiring(FakeTrace()):
        report = estimate(sweep)
        text = format_preflight([report])
    assert report.data_bytes == 6 * 5 * 2 * 8 and report.seconds["traces"] == 6 * 0.5, (report.data_bytes, report.seconds)
    assert "data: about 480 B (a trace at every point)" in text and "traces 3 s" in text, text
    with acquiring(FakeTrace(n=70_000_000, rate=1e4)):             # 70 M samples x 2 (trace, time) x 8 B: 1.12 GB
        big = preflight(sweep, wiring=STANDARD, config=fixed_config(), voltage_steps=STEPS, device_limits=LIMITS)
    assert not big.ok and "FakeTrace(): each trace would be 1.12 GB" in big.problems[0], big.problems
    assert "At most 1 h 44 min at 10,000 Sa/s" in big.problems[0], big.problems
    plain = estimate(Sweep(name="iv", axes=[Axis(control="V_sd", values=[0.0, 1e-3])], hold={"V_g": 0.3}, end={"V_g": 0.3}))
    assert plain.data_bytes == 0 and "traces" not in plain.seconds and "data:" not in format_preflight([plain])


def test_the_panel_is_given_a_summary_of_a_trace():
    from core.status import _plain
    assert _plain(np.zeros(1_000_000)) == "a trace of 1,000,000 values" and _plain(np.float64(2.5)) == 2.5


# ---------------------------------------------------------------- Stream(...): streamed from the (simulated) MFLI

def test_a_demodulator_stream_at_every_point_of_a_sweep():
    sweep = Sweep(name="streams", axes=[Axis(control="V_sd", values=[0.0, 1e-3, 2e-3])], hold={"V_g": 0.3},
                  end={"V_g": 0.3}, acquire=[Demod(), Stream("demod0", duration=2)])
    report = estimate(sweep)
    assert report.seconds["traces"] == 3 * 2 and report.data_bytes == 3 * 2 * 2 * 1000 * 8, (report.seconds, report.data_bytes)
    outcome, _, ds, lockin = simulate(sweep)
    assert outcome == "completed", outcome
    grid = ds.to_xarray_dataset()["demod0_X"]
    assert grid.dims == ("V_sd", "demod0_t") and grid.shape == (3, 1000), (grid.dims, grid.shape)  # 2 s at 500 Sa/s
    assert not np.isnan(grid.values).any() and np.allclose(grid.values[1], grid.values[1][0])
    assert list(ds.to_xarray_dataset()["demod0_t"].values[:3]) == [0.0, 0.002, 0.004]
    meta = ds.metadata
    assert meta["demod0_stream"] == 'Stream("demod0", duration=2)' and meta["demod0_rate"] == 500.0
    assert meta["demod0_samples"] == 1000 and meta["demod0_lost"] == 0 and "X, Y" in meta["demod0_saved"].replace("demod0_", "")
    starts = column(ds, "demod0_start")
    assert len(starts) == 3 and starts[0] < starts[1] < starts[2], starts
    assert not lockin.session.daq_server.subscribed, "unsubscribed after every trace"
    assert "dIdV" in saved_data(ds)


def test_an_aux_stream_keeps_a_lost_sample_as_nan_and_counts_it():
    sweep = Sweep(name="aux_stream", axes=[Axis(control="V_g", values=[0.1, 0.2])], hold={"V_sd": 0.0}, end={"V_g": 0.1},
                  acquire=[Stream("auxin", inputs=[0, 1], averaging=10, duration=0.5)])
    outcome, _, ds, lockin = simulate(sweep, prepare=lambda mfli: setattr(mfli.session.daq_server, "lose", (3, 5)))
    assert outcome == "completed", outcome
    assert lockin.session.daq_server.averaging == 10
    data = ds.to_xarray_dataset()
    n = int(round(0.5 * 937_500 / 2 ** 10))                # 458 samples (the MFLI's aux stream rate, aux_rate)
    assert data["auxin0"].shape == (2, n) and data["auxin1"].shape == (2, n)
    for trace in data["auxin0"].values:
        assert np.isnan(trace[3:8]).all() and not np.isnan(trace[:3]).any() and not np.isnan(trace[8:]).any()
    meta = ds.metadata
    assert meta["auxin_lost"] == 10 and meta["auxin_traces_with_loss"] == 2 and meta["auxin_loss_reported"] == 2, meta
    assert "demod0_X" not in data and "dIdV" not in saved_data(ds), "acquire= says what is read: no demodulator"


def test_ctrl_c_during_a_stream_unsubscribes():
    def interrupted(*args, **kwargs):
        raise KeyboardInterrupt
    sweep = Sweep(name="stopped", axes=[Axis(control="V_g", values=[0.1, 0.2])], hold={"V_sd": 0.0}, end={"V_g": 0.1},
                  acquire=[Stream("demod0", duration=5)])
    outcome, _, _, lockin = simulate(sweep, prepare=lambda mfli: setattr(mfli.session.daq_server, "poll", interrupted))
    assert outcome.startswith("KeyboardInterrupt"), outcome
    assert not lockin.session.daq_server.subscribed


def test_the_aux_rate_is_as_measured_on_the_mfli():
    assert [aux_rate(n) for n in (0, 1, 2, 3, 6, 10)] == [234_375, 234_375, 234_375, 117_187.5, 14_648.4375, 915.52734375]


def test_a_stream_whose_samples_come_at_another_rate_stops():
    def faster(mfli):
        server = mfli.session.daq_server
        server._rate = lambda path: 2 * aux_rate(server.averaging)
    sweep = Sweep(name="wrong_rate", axes=[Axis(control="V_g", values=[0.1, 0.2])], hold={"V_sd": 0.0}, end={"V_g": 0.1},
                  acquire=[Stream("auxin", inputs=[0], averaging=10, duration=0.5)])
    outcome, _, _, lockin = simulate(sweep, prepare=faster)
    assert outcome.startswith("RuntimeError: Stream /dev0000/auxins/0/sample: the MFLI's samples come every 32,768 clock "
                              "ticks (1,831 Sa/s), not every 65,536 (916 Sa/s)"), outcome
    assert not lockin.session.daq_server.subscribed


def test_stream_is_checked_as_it_is_written():
    refused(lambda: Stream("auxin", inputs=[0], duration=1), "averaging is required, 0 to 16")
    refused(lambda: Stream("auxin", averaging=3, duration=1), "inputs is required")
    refused(lambda: Stream("auxin", inputs=[2], averaging=3, duration=1), "inputs is required")
    refused(lambda: Stream("auxin", inputs=[0], averaging=17, duration=1), "averaging is required, 0 to 16")
    refused(lambda: Stream("auxin", inputs=[0], averaging=3, rate=100, duration=1), "set by averaging")
    refused(lambda: Stream("demod0", inputs=[0], duration=1), "averaging and inputs are for Stream(\"auxin\"")
    refused(lambda: Stream("demod0", duration=0), "must be more than 0")
    assert Stream("auxin", inputs=[1, 0], averaging=6, duration=10).describe() == \
        'Stream("auxin", inputs=[1, 0], averaging=6, duration=10)'


def test_a_stream_of_several_demodulators_is_checked_as_it_is_written():
    refused(lambda: Stream("demods", duration=1), "harmonics is required")
    refused(lambda: Stream("demods", harmonics={}, duration=1), "harmonics is required")
    refused(lambda: Stream("demods", harmonics=[2, 3], duration=1), "harmonics is {demodulator: harmonic}")
    refused(lambda: Stream("demods", harmonics={0: 2}, duration=1), "the harmonics go on demodulators 1 to 3")
    refused(lambda: Stream("demods", harmonics={4: 2}, duration=1), "the harmonics go on demodulators 1 to 3")
    refused(lambda: Stream("demods", harmonics={1: 0}, duration=1), "a whole number from 1 to 1023")
    refused(lambda: Stream("demods", harmonics={1: 2}, averaging=3, duration=1), "averaging and inputs are for")
    refused(lambda: Stream("demod0", harmonics={1: 2}, duration=1), "harmonics is for Stream(\"demods\"")
    stream = Stream("demods", harmonics={3: 5, 1: 2, 2: 3}, duration=10)
    assert stream.describe() == 'Stream("demods", harmonics={1: 2, 2: 3, 3: 5}, duration=10)', stream.describe()
    assert stream.demodulators() == {0: None, 1: 2, 2: 3, 3: 5}
    assert stream.fields() == ["demod0_X", "demod0_Y", "demod1_X", "demod1_Y", "demod2_X", "demod2_Y", "demod3_X",
                               "demod3_Y"]
    assert stream.trace(fixed_config()) == Trace(samples=5000, fields=8, rate=500.0)      # the settings' rate
    assert Stream("demods", harmonics={2: 3}, rate=100, duration=10).trace().samples == 1000
    # A demodulator set to a harmonic twice is refused; demodulator 0 read by Demod() as well is not
    refused(lambda: Sweep(name="twice", axes=[], hold=HELD, end={"V_g": 0.3},
                          acquire=[Demod(), Demod(2, harmonic=4), Stream("demods", harmonics={1: 2, 2: 3}, duration=1)]),
            "acquire reads demodulator 2 more than once (Demod(2, harmonic=4), "
            "Stream(\"demods\", harmonics={1: 2, 2: 3}, duration=1))")
    Sweep(name="both", axes=[], hold=HELD, end={"V_g": 0.3},
          acquire=[Demod(), Demod(3, harmonic=4), Stream("demods", harmonics={1: 2, 2: 3}, duration=1)])


def test_the_preflight_checks_a_stream_of_several_demodulators():
    streams = Sweep(name="harmonics", axes=[Axis(control="V_g", values=[0.1, 0.2])], hold={"V_sd": 0.0},
                    end={"V_g": 0.1}, acquire=[Stream("demods", harmonics={1: 2, 2: 3, 3: 5}, duration=10)])
    report = estimate(streams)
    assert report.data_bytes == 2 * 8 * 2 * 5000 * 8, report.data_bytes       # 2 traces of 8 fields (each + time)
    assert report.seconds["traces"] == 2 * 10, report.seconds
    dc = preflight(streams, wiring=STANDARD, config=fixed_config(freq=0.0), voltage_steps=STEPS, device_limits=LIMITS)
    assert any(p.startswith('Stream("demods", harmonics={1: 2, 2: 3, 3: 5}, duration=10) reads a harmonic of the '
                            'lock-in frequency, but this measurement is DC') for p in dc.problems), dc.problems
    near = preflight(streams, wiring=STANDARD, config=fixed_config(freq=25.1), voltage_steps=STEPS, device_limits=LIMITS)
    assert any("demodulator 1 at 2 x 25.1 Hz = 50.2 Hz (near 50 Hz)" in w for w in near.warnings), near.warnings


def test_several_demodulators_stream_together_with_their_harmonics():
    sweep = Sweep(name="harmonic_streams", axes=[Axis(control="V_g", values=[0.1, 0.2])], hold={"V_sd": 1e-3},
                  end={"V_g": 0.1}, acquire=[Stream("demods", harmonics={1: 1, 3: 2}, duration=2)])
    outcome, _, ds, lockin = simulate(sweep)
    assert outcome == "completed", outcome
    data = ds.to_xarray_dataset()
    for name in ("demod0_X", "demod0_Y", "demod1_X", "demod1_Y", "demod3_X", "demod3_Y"):
        assert data[name].dims == ("V_g", "demods_t") and data[name].shape == (2, 1000), (name, data[name].shape)
        assert not np.isnan(data[name].values).any(), name
    assert "demod2_X" not in data
    # The simulated resistor has no harmonics: demodulator 1 (at the 1st) reads what 0 does, 3 (at the 2nd) reads 0
    assert np.allclose(data["demod1_X"].values, data["demod0_X"].values) and data["demod0_X"].values.min() > 0
    assert np.allclose(data["demod3_X"].values, 0.0)
    labels = {p.name: p.label for p in ds.get_parameters()}
    assert labels["demod3_X"] == "Demod 3 X (RMS, 2nd harmonic, streamed)", labels
    assert labels["demod0_Y"] == "Demod 0 Y (RMS, streamed)", labels
    sent = [(name, value) for name, value, *_ in lockin.events if name.startswith(("demods1.", "demods3."))]
    assert ("demods3.harmonic", 2) in sent and ("demods3.oscselect", 0) in sent and ("demods3.enable", True) in sent
    meta = ds.metadata
    assert meta["demods_stream"] == 'Stream("demods", harmonics={1: 1, 3: 2}, duration=2)', meta["demods_stream"]
    assert meta["demod3_harmonic"] == 2 and meta["demods_rate"] == 500.0 and meta["demods_lost"] == 0
    assert meta["demods_lost_demod0"] == meta["demods_lost_demod3"] == 0
    assert not lockin.session.daq_server.subscribed, "unsubscribed after every trace"


def test_streamed_demodulators_share_one_time_axis_and_count_their_own_losses():
    def prepare(mfli):
        server = mfli.session.daq_server
        server.late = {"/demods/1/": 0.3}           # demodulator 1 starts 0.3 s (150 samples) after the others
        server.lose, server.lose_on = (300, 5), "/demods/2/"
    sweep = Sweep(name="late_and_lost", axes=[Axis(control="V_g", values=[0.1, 0.2])], hold={"V_sd": 1e-3},
                  end={"V_g": 0.1}, acquire=[Stream("demods", harmonics={1: 1, 2: 1}, duration=1)])
    outcome, _, ds, _ = simulate(sweep, prepare=prepare)
    assert outcome == "completed", outcome
    data = ds.to_xarray_dataset()
    assert not np.isnan(data["demod0_X"].values).any() and not np.isnan(data["demod1_X"].values).any(), \
        "the trace starts when every demodulator streams: nothing lost for the late one"
    for trace in data["demod2_X"].values:          # its samples 300 to 304: slots 150 to 154 (the trace starts at 150)
        assert np.isnan(trace[150:155]).all() and np.isnan(trace).sum() == 5, np.flatnonzero(np.isnan(trace))
    meta = ds.metadata
    assert meta["demods_lost"] == 10 and meta["demods_lost_demod2"] == 10 and meta["demods_lost_demod1"] == 0, meta


def test_a_demodulator_that_never_streams_is_nan_and_the_others_are_kept():
    sweep = Sweep(name="one_silent", axes=[Axis(control="V_g", values=[0.1, 0.2])], hold={"V_sd": 1e-3},
                  end={"V_g": 0.1}, acquire=[Stream("demods", harmonics={1: 1, 2: 1}, duration=1)])
    prepare = lambda mfli: setattr(mfli.session.daq_server, "late", {"/demods/2/": float("inf")})   # noqa: E731
    outcome, _, ds, lockin = simulate(sweep, prepare=prepare)
    assert outcome == "completed", outcome
    data = ds.to_xarray_dataset()
    assert np.isnan(data["demod2_X"].values).all()
    assert not np.isnan(data["demod0_X"].values).any() and not np.isnan(data["demod1_X"].values).any()
    meta = ds.metadata
    assert meta["demods_lost_demod2"] == 2 * 500 and meta["demods_lost_demod0"] == 0, meta
    assert not lockin.session.daq_server.subscribed


def test_streamed_demodulators_at_different_rates_stop_before_subscribing():
    def rounds_differently(mfli):
        server = mfli.session.daq_server
        set_rate = server.setDouble
        server.setDouble = lambda path, value: set_rate(path, value + (1.0 if "/demods/2/" in path else 0.0))
    sweep = Sweep(name="two_rates", axes=[Axis(control="V_g", values=[0.1, 0.2])], hold={"V_sd": 1e-3},
                  end={"V_g": 0.1}, acquire=[Stream("demods", harmonics={2: 3}, rate=100, duration=1)])
    outcome, _, _, lockin = simulate(sweep, prepare=rounds_differently)
    assert outcome.startswith("ValueError: The demodulators to stream don't have one rate (demodulator 0 at 100 Sa/s, "
                              "demodulator 2 at 101 Sa/s)"), outcome
    assert not lockin.session.daq_server.subscribed


def test_a_lock_in_filter_axis_sets_the_streamed_harmonics_filter_too():
    sweep = Sweep(name="filter_axis", axes=[Axis(control="lockin.time_constant", values=[0.01, 0.02])],
                  hold=HELD, end={"V_g": 0.3},
                  acquire=[Demod(), Stream("demods", harmonics={1: 2}, duration=0.5)])
    outcome, _, _, lockin = simulate(sweep)
    assert outcome == "completed", outcome
    sent = [value for name, value, *_ in lockin.events if name == "demods1.timeconstant"]
    assert sent[-2:] == [0.01, 0.02], sent


def test_the_preflight_refuses_a_stream_too_big_and_warns_of_an_input_the_wiring_uses():
    huge = Sweep(name="huge", axes=[], hold=HELD, end={"V_g": 0.3},
                 acquire=[Stream("auxin", inputs=[0], averaging=0, duration=600)])     # 141 M samples x 2 x 8 B
    report = preflight(huge, wiring=STANDARD, config=fixed_config(), voltage_steps=STEPS, device_limits=LIMITS)
    assert not report.ok and "2.25 GB" in report.problems[0] and "At most 4 min 27 s at 234,375 Sa/s" in report.problems[0], \
        report.problems
    # Each field is a row of its own: both inputs at the top rate for 250 s fit (each 59 M samples x 2 x 8 B)
    both = Sweep(name="both", axes=[], hold=HELD, end={"V_g": 0.3},
                 acquire=[Stream("auxin", inputs=[0, 1], averaging=0, duration=250)])
    fits = preflight(both, wiring=STANDARD, config=fixed_config(), voltage_steps=STEPS, device_limits=LIMITS)
    assert fits.ok and fits.data_bytes == 2 * 2 * 58_593_750 * 8, (fits.problems, fits.data_bytes)
    added = resolve_wiring("aux_dc_add", {"sigout": 1000}, 1e-7)
    sweep = Sweep(name="aux", axes=[], hold=HELD, end={"V_g": 0.3},
                  acquire=[Stream("auxin", inputs=[0], averaging=10, duration=1)])
    warned = preflight(sweep, wiring=added, config=fixed_config(), voltage_steps=STEPS, device_limits=LIMITS)
    assert any("Aux In 1 (input 0) carries V_sd" in w for w in warned.warnings), warned.warnings
    other = Sweep(name="aux", axes=[], hold=HELD, end={"V_g": 0.3},
                  acquire=[Stream("auxin", inputs=[1], averaging=10, duration=1)])
    assert not any("Aux In 1" in w for w in preflight(other, wiring=added, config=fixed_config(), voltage_steps=STEPS,
                                                      device_limits=LIMITS).warnings)


# ---------------------------------------------------------------- the fridge for a run

class _Reader:
    def __init__(self, found):
        self.found, self.stopped = found, False
        self.names, self.stale_after = ["T_mc"], 30.0
    def fresh(self, name):
        return self.found
    def stop(self, timeout=None):
        self.stopped = True


class _Proteox:
    decs_version = "0.9"
    closed = False
    def close(self):
        self.closed = True


def test_the_other_stages_are_read_only_during_a_measurement_that_acquires_them():
    sweep = Sweep(name="stages", axes=[Axis(control="time", every=1.0, duration=2)], hold=HELD, end={"V_g": 0.3},
                  acquire=[Demod(), Temperature("T_mc"), Temperature("T_still")])
    fridge = FakeFridge()
    outcome, _, ds, _ = simulate(sweep, fridge=fridge)
    assert outcome == "completed", outcome
    assert column(ds, "T_still") == [0.8, 0.8, 0.8] and column(ds, "T_mc") == [0.0123] * 3
    assert fridge.also == [["T_still"], []], f"read during the measurement, then T_mc alone again: {fridge.also}"
    assert ds.metadata["acquire"] == "Demod(), Temperature(T_mc), Temperature(T_still)"
    warned = " ".join(estimate(sweep).warnings)
    assert "each of its 2 fridge readings anew only about every 10 s (sometimes 20 s)" in warned, warned
    plain = FakeFridge()
    simulate(Sweep(name="mc", axes=[Axis(control="time", every=1.0, duration=1)], hold=HELD, end={"V_g": 0.3},
                   acquire=[Demod(), Temperature("T_mc")]), fridge=plain)
    assert plain.also == [], "T_mc alone: the reader isn't changed"
    refused(lambda: Temperature("T_sorb"), "the fridge readings are: T_mc, T_still, T_cp, T_pt2, T_pt1")


def test_read_also_switches_the_reader_and_waits_for_the_first_readings():
    fridge = Fridge(_Proteox(), _Reader((0.8, real_time.time())))
    fridge.read_also(["T_still", "T_cp", "T_mc", "T_still"])
    assert fridge.reader.names == ["T_mc", "T_still", "T_cp"] and fridge.reader.stale_after == 50.0
    fridge.read_also([])
    assert fridge.reader.names == ["T_mc"] and fridge.reader.stale_after == 30.0
    refused(lambda: fridge.read_also(["T_sorb"]), "Unknown fridge reading(s) T_sorb")
    never = Fridge(_Proteox(), _Reader(None))
    began = real_time.monotonic()
    never.read_also(["T_pt1"], wait_s=0.3)
    assert 0.3 <= real_time.monotonic() - began < 2.0, "waits for the first reading, then goes on without it"
    assert never.reader.names == ["T_mc", "T_pt1"]


def test_the_fridge_for_a_run():
    fridge = Fridge(_Proteox(), _Reader((0.0112, real_time.time())))
    assert fridge.metadata() == {"fridge_T_mc_start": 0.0112, "decs_version": "0.9"}
    assert fridge.status().startswith("connected (DECS 0.9), T_mc 11.2 mK")
    none_yet = Fridge(_Proteox(), _Reader(None))
    assert none_yet.metadata()["fridge_T_mc_start"] is None, "left out of the metadata (None is never stored)"
    assert "no reading yet" in none_yet.status()
    none_yet.close()
    assert none_yet.reader.stopped and none_yet.proteox.closed
    with keyboard():
        assert connect_fridge(Station()) is None, "no 'proteox' in the station's config: not connected, no error"


def test_the_background_reader_gives_fresh_readings_with_their_time():
    class Proteox:
        def read(self, name):
            return 0.0101
    with BackgroundReader(Proteox(), ["T_mc"], interval=0.05, stale_after=0.2) as reader:
        for _ in range(100):
            if reader.fresh("T_mc") is not None:
                break
            real_time.sleep(0.01)
        value, when = reader.fresh("T_mc")
        assert value == 0.0101 and abs(when - real_time.time()) < 1.0 and reader.value("T_mc") == 0.0101
    real_time.sleep(0.3)
    assert reader.fresh("T_mc") is None and reader.latest("T_mc") is not None, "stale after 0.2 s: not fresh"


if __name__ == "__main__":
    run_tests(globals())
