"""
The pre-flight check (engine/preflight.py), against what the engine really does on simulated instruments.
No instruments needed.

Run from the scripts folder:      python tests/test_preflight.py

Checked:
  - its duration estimate equals the waits the engine actually makes (exactly, apart from the magnet's
    own polling), for every wiring, mode and kind of sweep, with non-zero ramp pauses;
  - it refuses exactly what the engine refuses, and accepts what the engine runs;
  - it reports every problem at once, without touching an instrument;
  - in a queue, each measurement starts from where the one before ended.
"""

import numpy as np

import helpers  # noqa: F401  (sets up the import path)
from helpers import LIMITS, NoSleep, fixed_config, keyboard, no_waiting, run_tests, saved_data, temporary_experiment

from qcodes.station import Station  # noqa: E402

from config.wiring import resolve_wiring  # noqa: E402
from core.utils import lin  # noqa: E402
import engine.sweep as eng  # noqa: E402
from engine.preflight import format_preflight, preflight, preflight_queue  # noqa: E402
from engine.sweep import Axis, Sweep, run_sweep  # noqa: E402
import measurements.instrument_helpers.mfli as mfli_mod  # noqa: E402
import measurements.instrument_helpers.mips as mips_mod  # noqa: E402
from measurements.instrument_helpers.outputs import MFLIOutputs  # noqa: E402
from engine.preflight import _NoInstrument  # noqa: E402
from simulated.mfli import FakeMFLI  # noqa: E402
from simulated.mips import FakeGRPZ, FakeMiPS, clock  # noqa: E402

no_waiting(eng, mfli_mod)
mips_mod.time = clock
EXP = temporary_experiment("preflight")
STEPS = {"gate_increment": 0.05, "gate_pause": 0.05, "bias_increment": 1e-3, "bias_pause": 0.02}   # pauses NOT 0

STANDARD = resolve_wiring("standard", {"sigout": 1000}, 1e-7)
WIRINGS = {
    "standard": (STANDARD, dict(divider=1000, route=("sigout",), gate_aux=0)),
    "external summing": (resolve_wiring("aux_dc_external", {"sigout": 1e5, "aux0": 2}, 1e-7),
                         dict(divider=1e5, route=("aux", 0, 2.0), gate_aux=1)),
    "add": (resolve_wiring("aux_dc_add", {"sigout": 1000}, 1e-7),
            dict(divider=1000, route=("aux_add", 0), add_gated=False, gate_aux=1)),
}
G = lin(0.2, 0.5, 4)
SWEEPS = {
    "gate trace, there and back": Sweep(name="gt", axes=[Axis(control="V_g", values=G, hysteretic=True)],
                                        hold={"V_sd": 3e-3}, end={"V_g": 0.1}),
    "IV sweep": Sweep(name="iv", axes=[Axis(control="V_sd", values=lin(-4e-3, 4e-3, 9))], hold={"V_g": 0.3}, end={"V_g": 0.7}),
    "charge stability": Sweep(name="cs", axes=[Axis(control="V_g", values=G), Axis(control="V_sd", values=lin(-2e-3, 2e-3, 5))],
                              end={"V_g": 0.0}),
    "charge stability, zigzag": Sweep(name="cs", axes=[Axis(control="V_g", values=G),
                                                       Axis(control="V_sd", values=lin(-2e-3, 2e-3, 5), zigzag=True)],
                                      end={"V_g": 0.0}),
    "charge stability, gate inside": Sweep(name="cs", axes=[Axis(control="V_sd", values=lin(-2e-3, 2e-3, 3)),
                                                            Axis(control="V_g", values=G)], end={"V_g": 0.0}),
}
FIELD_SWEEP = Sweep(name="gtf", axes=[Axis(control="field_z", values=[0.0, 2e-3, 5e-3], pause=7, first_wait=30),
                                      Axis(control="V_g", values=G)], hold={"V_sd": 2e-3}, end={"V_g": 0.1, "field_z": 1e-3})


LAST = {}      # the last simulated station (for checks on what it did)


def simulate(sweep, wiring_name="standard", freq=79.0, config=None):
    """Run the sweep through the engine on simulated instruments. Returns (outcome, engine waits, magnet clock).
    Each magnet ramp is also put in the MFLI's events, as ("mips: ramp", target), so the order can be checked."""
    wiring, routing = WIRINGS[wiring_name]
    cfg = config or fixed_config(freq)
    station = Station()
    station.mfli = FakeMFLI(cfg.mfli, **routing)
    station.mfli.sigouts[0]._add = wiring.V_sd.kind == "aux_add"
    station.mips = FakeMiPS(FakeGRPZ())
    grpz, ramp = station.mips.GRPZ, station.mips.GRPZ.ramp_to_target

    def recorded_ramp():
        station.mfli.events.append(("mips: ramp", grpz._target))
        return ramp()
    grpz.ramp_to_target = recorded_ramp
    LAST["station"] = station
    NoSleep.total, clock.t = 0.0, 0.0
    with keyboard():
        try:
            run_sweep(station, EXP, sweep, voltage_steps=STEPS, extra_metadata={}, config=cfg,
                      device_limits=LIMITS, wiring=wiring)
            outcome = "completed"
        except BaseException as e:
            outcome = f"{type(e).__name__}"
    return outcome, NoSleep.total, clock.t


def test_estimate_equals_the_engines_waits():
    mismatches = []
    for wiring_name, (wiring, _) in WIRINGS.items():
        for sweep_name, sweep in SWEEPS.items():
            for freq in (79.0, 0.0):
                report = preflight(sweep, wiring=wiring, config=fixed_config(freq), voltage_steps=STEPS, device_limits=LIMITS)
                outcome, waited, _ = simulate(sweep, wiring_name, freq)
                estimate = report.seconds["settling"] + report.seconds["voltage ramps"]
                if outcome != "completed" or not report.ok or abs(estimate - waited) > 1e-9 * max(1.0, waited):
                    mismatches.append(f"{wiring_name} | {sweep_name} | {freq} Hz: estimate {estimate:.6f} s, "
                                      f"engine waited {waited:.6f} s ({outcome}, problems {report.problems})")
    assert not mismatches, "\n   ".join(mismatches)
    assert report.seconds["voltage ramps"] > 0, "the ramps must actually be tested (non-zero pauses)"


def test_estimate_for_a_field_sweep():
    """Engine waits (settling, ramps, field pauses, the first wait) exactly; the magnet within its polling."""
    report = preflight(FIELD_SWEEP, wiring=STANDARD, config=fixed_config(), voltage_steps=STEPS, device_limits=LIMITS)
    outcome, waited, magnet_clock = simulate(FIELD_SWEEP)
    s = report.seconds
    assert outcome == "completed" and report.ok and report.instruments == {"mfli", "mips"}
    assert abs(s["settling"] + s["voltage ramps"] + s["magnet pauses"] - waited) < 1e-9, (s, waited)
    ramps = 1 + 3 + 1        # to the first field, one per line, back to the end field
    assert 0 <= magnet_clock - s["magnet ramps"] <= 0.6 * ramps, f"magnet: estimate {s['magnet ramps']:.1f} s, simulated {magnet_clock:.1f} s"
    assert s["magnet pauses"] == 30 + 3 * 7


HELD_FIELD = Sweep(name="iv_at_B", axes=[Axis(control="V_sd", values=lin(-2e-3, 2e-3, 5))],
                   hold={"V_g": 0.3, "field_z": 5e-3}, end={"V_g": 0.1, "field_z": 1e-3})
FIELD_ONLY = Sweep(name="vs_B", axes=[Axis(control="field_z", values=[0.0, 2e-3, 5e-3], pause=7, first_wait=30)],
                   hold={"V_sd": 2e-3, "V_g": 0.3}, end={"V_g": 0.1, "field_z": 0.0})


def test_a_held_field_and_the_field_as_the_only_axis():
    from qcodes.dataset import load_by_id
    for sweep, pauses, ramps in ((HELD_FIELD, 0, 1 + 1), (FIELD_ONLY, 30 + 3 * 7, 1 + 3 + 1)):
        report = preflight(sweep, wiring=STANDARD, config=fixed_config(), voltage_steps=STEPS, device_limits=LIMITS)
        outcome, waited, magnet_clock = simulate(sweep)
        s = report.seconds
        assert outcome == "completed" and report.ok and report.instruments == {"mfli", "mips"}, (outcome, report.problems)
        assert abs(s["settling"] + s["voltage ramps"] + s["magnet pauses"] - waited) < 1e-9, (sweep.name, s, waited)
        assert 0 <= magnet_clock - s["magnet ramps"] <= 0.6 * ramps, (sweep.name, magnet_clock, s["magnet ramps"])
        assert s["magnet pauses"] == pauses
        events = LAST["station"].mfli.events
        moved = [i for i, e in enumerate(events) if e[0].endswith(".offset") or e[0].endswith(".on")]
        ramp_at = [i for i, e in enumerate(events) if e[0] == "mips: ramp"]
        assert ramp_at[0] < moved[0], f"{sweep.name}: the field first, before the gate or bias move"
        assert events[ramp_at[-1]][1] == sweep.end["field_z"] and ramp_at[-1] > moved[-1], "the end ramp comes last"
    held = load_by_id(EXP.data_sets()[-2].run_id)            # (HELD_FIELD ran first)
    assert held.metadata["field_z"] == 5e-3 and held.metadata["field_z_end"] == 1e-3
    assert abs(held.metadata["field_z_measured"] - 5e-3) < 1e-6 and "Field_measured" not in saved_data(held)
    only = load_by_id(EXP.last_data_set().run_id)
    assert list(np.round(saved_data(only)["Field_measured"]["Field_measured"], 6)) == [0.0, 2e-3, 5e-3], \
        "the field as read back, at each point"
    assert only.metadata["field_pause"] == 7 and only.metadata["extra_initial_wait_s"] == 30


def test_it_refuses_exactly_what_the_engine_refuses():
    cfg_add = fixed_config(79.0)
    cfg_add.mfli.sigout.amplitude_device = 1e-3                                  # 1 Vpk at the sigout
    cfg_big_ac = fixed_config(79.0)
    cfg_big_ac.mfli.sigout.amplitude_device = 0.02                               # 20 V at the sigout: too big
    iv = lambda top, end=0.1: Sweep(name="iv", axes=[Axis(control="V_sd", values=lin(-top, top, 3))], hold={"V_g": 0.3},
                                    end={"V_g": end})
    cases = [("fits", "standard", iv(4e-3), None, True),
             ("bias beyond the output range", "standard", iv(20e-3), None, False),
             ("gate beyond its limits", "standard", Sweep(name="gt", axes=[Axis(control="V_g", values=[1.0, 7.0])],
                                                          hold={"V_sd": 1e-3}, end={"V_g": 0.0}), None, False),
             ("end gate beyond its limits", "standard", iv(4e-3, end=9.0), None, False),
             ("AC amplitude doesn't fit the range", "standard", iv(1e-3), cfg_big_ac, False),
             ("add mode: 9 V DC + 1 Vpk fits", "add", iv(9e-3), cfg_add, True),
             ("add mode: 9.5 V DC + 1 Vpk clips", "add", iv(9.5e-3), cfg_add, False),
             ("field beyond the magnet's limit", "standard", Sweep(name="f", axes=[Axis(control="field_z", values=[0, 9.0]),
                                                                                   Axis(control="V_g", values=G)],
                                                                   hold={"V_sd": 1e-3}, end={"V_g": 0, "field_z": 0}), None, False)]
    disagreements = []
    for label, wiring_name, sweep, cfg, should_run in cases:
        cfg = cfg or fixed_config()
        report = preflight(sweep, wiring=WIRINGS[wiring_name][0], config=cfg, voltage_steps=STEPS, device_limits=LIMITS)
        outcome, _, _ = simulate(sweep, wiring_name, config=cfg)
        engine_ran = outcome == "completed"
        if report.ok != should_run or engine_ran != should_run:
            disagreements.append(f"{label}: pre-flight ok={report.ok}, engine {outcome}, expected {'run' if should_run else 'refusal'}")
    no_sensitivity = resolve_wiring("standard", {"sigout": 1000}, None)
    report = preflight(iv(1e-3), wiring=no_sensitivity, config=fixed_config(), voltage_steps=STEPS, device_limits=LIMITS)
    if report.ok or "amp_sensitivity" not in report.problems[0]:
        disagreements.append(f"missing preamp sensitivity not reported: {report.problems}")
    assert not disagreements, "\n   ".join(disagreements)


def test_every_problem_is_reported_at_once():
    sweep = Sweep(name="bad", axes=[Axis(control="field_z", values=[0, 9.0]),
                                    Axis(control="V_sd", values=lin(-30e-3, 30e-3, 3))],
                  hold={"V_g": 7.0}, end={"V_g": 0.0, "field_z": 0.0})
    report = preflight(sweep, wiring=STANDARD, config=fixed_config(), voltage_steps=STEPS, device_limits=LIMITS)
    text = " | ".join(report.problems)
    assert len(report.problems) == 4, report.problems           # bias too low, bias too high, gate, field
    assert "V_sd = -0.03 V" in text and "V_sd = 0.03 V" in text and "gate to 7 V" in text and "Field 9 T" in text, text


def test_offline_outputs_cannot_move_anything():
    outputs = MFLIOutputs(_NoInstrument(), STANDARD, fixed_config().mfli, STEPS, LIMITS, offline=True)
    try:
        outputs.V_sd(1e-3)
    except Exception:
        return
    raise AssertionError("an offline outputs object moved something")


def test_a_queue_starts_each_measurement_where_the_last_one_ended():
    first = Sweep(name="gt1", axes=[Axis(control="V_g", values=[0.2, 0.3])], hold={"V_sd": 1e-3}, end={"V_g": 2.0})
    second = Sweep(name="gt2", axes=[Axis(control="V_g", values=[2.0, 2.1])], hold={"V_sd": 1e-3}, end={"V_g": 0.0})
    reports = preflight_queue([first, second], wiring=STANDARD, config=fixed_config(), voltage_steps=STEPS, device_limits=LIMITS)
    alone = preflight(second, wiring=STANDARD, config=fixed_config(), voltage_steps=STEPS, device_limits=LIMITS)
    assert reports[1].starts_from["V_g"] == 2.0 and alone.starts_from["V_g"] == 0.0
    assert reports[1].seconds["voltage ramps"] < alone.seconds["voltage ramps"], \
        "starting at 2 V, the second needs no ramp up to 2 V"
    text = format_preflight(reports)
    assert "PRE-FLIGHT CHECK: 2 measurements" in text and "No problems found." in text and "2 points" in text, text


HEATER = resolve_wiring("standard", {"sigout": 1000, "aux2": 1}, 1e-7,
                        more_outputs={"V_h": {"kind": "bias", "output": "aux2"}, "V_hg": {"kind": "gate", "output": "aux3"}})
OWN_STEPS = {**STEPS, "V_h_increment": 0.01, "V_h_pause": 0.1}     # V_h's own: 10 mV at the device, 0.1 s


def heating(*events, end_hg=0.0):
    """10 s along a time axis, a point a second, the heater's gate held at 0.98 V and its bias changed by events."""
    return Sweep(name="heat", axes=[Axis(control="time", every=1.0, duration=10.0)],
                 hold={"V_sd": 0.0, "V_g": 0.0, "V_h": 0.0, "V_hg": 0.98}, end={"V_g": 0.0, "V_hg": end_hg},
                 events=list(events))


def test_the_estimate_counts_the_named_outputs_ramps():
    # Worked out by hand (the run can't be compared yet: it moves them from stage 4, step 3). V_hg in the gate's
    # steps, 50 mV and 0.05 s: 0 -> 0.98 V is 20 steps, 1 s. V_h in its own, 10 mV and 0.1 s: 0 <-> 0.0955 V is
    # 10 steps, 1 s; in the bias's, 1 mV and 0.02 s: 96 steps, 1.92 s.
    def seconds(sweep, steps=OWN_STEPS):
        report = preflight(sweep, wiring=HEATER, config=fixed_config(), voltage_steps=steps, device_limits=LIMITS)
        assert report.ok, report.problems
        return round(report.seconds["voltage ramps"], 9), report.seconds["waiting"]

    # V_hg up at the start and back at the end (1 s each); V_h's event ramp (1 s) is made while waiting for the
    # next point, so it adds nothing; V_h, left at 0.0955 V by the event, back to 0 at the end (1 s)
    assert seconds(heating(eng.At(2.0, set={"V_h": 0.0955}))) == (3.0, 10.0)
    assert seconds(heating(eng.At(2.0, set={"V_h": 0.0955})), STEPS) == (3.92, 10.0), "the bias's steps, without its own"
    # Back to 0 by an event: nothing at the end
    assert seconds(heating(eng.At(2.0, set={"V_h": 0.0955}), eng.At(5.0, set={"V_h": 0.0}))) == (2.0, 10.0)
    # Events that go on past the last point: 9.5 s -> 10.5 s, then the one due at 10 s from 10.5 s -> 11.5 s,
    # 1.5 s past the last point
    assert seconds(heating(eng.At(9.5, set={"V_h": 0.0955}), eng.At(10.0, set={"V_h": 0.0}))) == (3.5, 10.0)
    # V_hg left where it is: no ramp at the end
    assert seconds(heating(eng.At(2.0, set={"V_h": 0.0955}), end_hg=0.98)) == (2.0, 10.0)


def test_a_named_gate_carries_on_to_the_next_measurement():
    """A gate in more_outputs starts where the measurement before left it, even if one in between doesn't mention it
    (that one doesn't move it)."""
    leaves = heating(end_hg=0.98)
    between = Sweep(name="iv", axes=[Axis(control="V_sd", values=lin(-2e-3, 2e-3, 5))], hold={"V_g": 0.0},
                    end={"V_g": 0.0})
    again = heating()
    reports = preflight_queue([leaves, between, again], wiring=HEATER, config=fixed_config(), voltage_steps=OWN_STEPS,
                              device_limits=LIMITS)
    alone = preflight(again, wiring=HEATER, config=fixed_config(), voltage_steps=OWN_STEPS, device_limits=LIMITS)
    assert reports[0].ends_at["V_hg"] == 0.98 and reports[1].ends_at["V_hg"] == 0.98, [r.ends_at for r in reports]
    assert round(alone.seconds["voltage ramps"] - reports[2].seconds["voltage ramps"], 9) == 1.0, \
        "already at 0.98 V, the third doesn't ramp V_hg up (20 steps of 0.05 s)"


def test_the_printed_report():
    bad = Sweep(name="bad", axes=[Axis(control="V_g", values=[1.0, 7.0])], hold={"V_sd": 1e-3}, end={"V_g": 0.0})
    reports = preflight_queue([SWEEPS["IV sweep"], bad, FIELD_SWEEP], wiring=STANDARD, config=fixed_config(),
                              voltage_steps=STEPS, device_limits=LIMITS)
    text = format_preflight(reports)
    print("   " + text.replace("\n", "\n   "))
    assert "PROBLEM: This run would set the gate to 7 V" in text
    assert "1 problem: nothing will run until it is fixed." in text
    assert "Instruments needed: mfli, mips." in text and "(not counting those with problems)" in text


def test_settings_that_are_probably_not_intended_get_a_warning():
    """Sinc at DC or above 100 Hz; AC coupling for a DC measurement through sigin; a sigout range barely used.
    Warnings only: the measurement still runs."""
    def warnings_for(sweep, freq=79.0, sinc=False, coupling="dc", input_type="sigin", sigout_range=10.0, wiring=STANDARD):
        cfg = fixed_config(freq)
        cfg.mfli.demod.sinc, cfg.mfli.sigin.coupling, cfg.mfli.demod.input_type = sinc, coupling, input_type
        cfg.mfli.sigout.range, cfg.mfli.demod.filter_time_constant = sigout_range, 0.1
        report = preflight(sweep, wiring=wiring, config=cfg, voltage_steps=STEPS, device_limits=LIMITS)
        assert report.ok, report.problems
        return [w for w in report.warnings if "settled" not in w]
    iv = SWEEPS["IV sweep"]                                  # +/-4 mV x 1000 = 4 V at the sigout, + 30 mV AC
    assert warnings_for(iv) == []
    assert any("sinc filter is on for a DC measurement" in w for w in warnings_for(iv, freq=0.0, sinc=True))
    assert warnings_for(iv, freq=79.0, sinc=True) == [], "sinc at 79 Hz: what it is for"
    assert any("sinc filter is on at 1000 Hz" in w for w in warnings_for(iv, freq=1000.0, sinc=True))
    assert any("blocks the DC signal" in w for w in warnings_for(iv, freq=0.0, coupling="ac"))
    assert warnings_for(iv, freq=0.0, coupling="ac", input_type="currin") == [], "currin has no coupling setting"
    assert warnings_for(iv, freq=79.0, coupling="ac") == [], "AC coupling is right for a lock-in measurement"
    small = Sweep(name="gt", axes=[Axis(control="V_g", values=G)], hold={"V_sd": 5e-6}, end={"V_g": 0.1})  # 5 mV + 30 mV
    shown = warnings_for(small)
    assert len(shown) == 1 and "reaches at most 0.035 V, 0.35 % of its 10 V range" in shown[0], shown
    assert "'sigout_range': 0.1" in shown[0]
    assert warnings_for(small, sigout_range=0.1) == [], "35 mV in the 100 mV range: fine"
    external, _ = WIRINGS["external summing"]                 # the sigout carries only the AC (30 mV x 1e5: 3 V)
    assert warnings_for(iv, wiring=external) == []


def test_more_settings_that_get_a_warning():
    """A mains harmonic; a time constant shorter than one period without sinc; the signal input at 50 ohm.
    (An AC measurement with no excitation is refused outright.)"""
    def warnings_for(freq=79.0, tc=0.1, sinc=False, amplitude=30e-6, imp50=False, input_type="sigin"):
        cfg = fixed_config(freq)
        cfg.mfli.demod.filter_time_constant, cfg.mfli.demod.sinc = tc, sinc
        cfg.mfli.sigout.amplitude_device, cfg.mfli.sigin.imp50, cfg.mfli.demod.input_type = amplitude, imp50, input_type
        cfg.mfli.sigin.coupling = "dc"
        report = preflight(SWEEPS["IV sweep"], wiring=STANDARD, config=cfg, voltage_steps=STEPS, device_limits=LIMITS)
        assert report.ok, report.problems
        return [w for w in report.warnings if "settled" not in w]
    assert warnings_for() == [], "79 Hz, TC 0.1 s > 1/79 s: fine"
    assert any("shorter than one period" in w for w in warnings_for(tc=0.01)), "0.01 s < 1/79 s = 0.0127 s"
    for freq in (50.0, 101.5, 148.0):
        assert any("harmonic of the 50 Hz mains" in w for w in warnings_for(freq=freq, tc=1.0)), freq
    assert not any("mains" in w for w in warnings_for(freq=137.0, tc=1.0))
    short = warnings_for(freq=79.0, tc=0.005)
    assert len(short) == 1 and "shorter than one period" in short[0] and "turn the sinc filter on" in short[0], short
    assert warnings_for(freq=79.0, tc=0.005, sinc=True) == [], "with the sinc filter: fine"
    above = warnings_for(freq=1037.0, tc=0.0005)
    assert len(above) == 1 and "Lengthen the time constant." in above[0], "above 100 Hz: no sinc suggested"
    zero = fixed_config(79.0)                                 # (already refused, not just warned about)
    zero.mfli.sigout.amplitude_device = 0.0
    refused_zero = preflight(SWEEPS["IV sweep"], wiring=STANDARD, config=zero, voltage_steps=STEPS, device_limits=LIMITS)
    assert any("amplitude is zero" in p for p in refused_zero.problems), refused_zero.problems
    assert warnings_for(freq=0.0, amplitude=0.0) == [], "DC: no excitation needed"
    assert any("set to 50 ohm" in w for w in warnings_for(imp50=True))
    assert not any("50 ohm" in w for w in warnings_for(imp50=True, input_type="currin"))


if __name__ == "__main__":
    run_tests(globals())
