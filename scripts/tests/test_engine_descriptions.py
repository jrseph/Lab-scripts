"""
Tests for the measurement descriptions in engine/sweep.py (Axis, Sweep), and the controls they can use
(engine/controls.py). No instruments needed.

Run from the scripts folder:      python tests/test_engine_descriptions.py
(pytest also finds these tests, if it is installed.)

These check that a description with a mistake in it is refused with a message that says what to do,
before any instrument is involved. That the engine RUNS a sweep exactly as the original scripts did is
checked separately (tests/test_engine_matches_old_scripts.py).
"""

import os
import sys

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))   # the scripts folder

from engine.controls import CONTROLS, KINDS, UNRESOLVED, declared, is_wiring_name  # noqa: E402
from engine.sweep import At, Axis, Sweep  # noqa: E402


def _refused(make, expected: str):
    try:
        make()
    except ValueError as e:
        assert expected in str(e), f"refused, but with an unhelpful message: {e}"
    else:
        raise AssertionError(f"accepted, but should have been refused ({expected!r})")


def test_the_controls_and_their_kinds():
    """engine/controls.py: each control's kind, and its names in the metadata and dataset names (unchanged since
    before the declarations: the metadata of old and new runs match)."""
    kinds = {name: control.kind for name, control in CONTROLS.items()}
    assert kinds == {"V_sd": "bias", "V_g": "gate", "field_z": "slow", "time": "time", "T_mc": "slow", "P_mc": "slow"}
    assert {name: control.column for name, control in CONTROLS.items()} == {
        "V_sd": "V_sd", "V_g": "V_g", "field_z": "field_z", "time": "time", "T_mc": "T_mc_setpoint", "P_mc": "P_mc"}
    assert CONTROLS["field_z"].short == "B" and CONTROLS["time"].short == "t"
    assert all(control.kind in KINDS for control in CONTROLS.values())
    pulse = declared("pulse.high")
    assert (pulse.kind, pulse.column, pulse.unit, pulse.instrument) == ("pulse", "pulse_high", "V", "awg")
    assert declared("V_g") is CONTROLS["V_g"]
    try:
        declared("gate")
    except KeyError:
        pass
    else:
        raise AssertionError("declared() accepted an unknown control")
    gate = Axis(control="V_g", values=[0, 1])
    _refused(lambda: Sweep(name="x", axes=[gate], hold={"V_sd": 0}), "Say where the gate should be left afterwards")
    _refused(lambda: Sweep(name="x", axes=[gate], hold={"V_sd": 0}, end={"V_g": 0, "V_sd": 0}),
             "The bias always ends at 0 V with its output off")


def test_lockin_settings_as_controls():
    """Lock-in settings as axes (docs/design_controls.md, stage 3): their declaration, and the description's checks."""
    amplitude = declared("lockin.amplitude")
    assert (amplitude.kind, amplitude.column, amplitude.unit, amplitude.instrument) == ("free", "lockin_amplitude", "V", "mfli")
    assert not amplitude.holdable and not amplitude.needs_end
    assert declared("lockin.time_constant").words == "the lock-in's time constant"
    assert [declared(f"lockin.{s}").unit for s in ("frequency", "time_constant", "order", "settle")] == ["Hz", "s", "", ""]
    bias = Axis(control="V_sd", values=[0, 1e-3])

    def sweep(control="lockin.amplitude", **settings):
        return Sweep(name="x", axes=[Axis(control=control, values=[1e-5, 2e-5]), bias],
                     **{"hold": {"V_g": 0.5}, "end": {"V_g": 0.5}, **settings})
    _refused(lambda: Sweep(name="x", axes=[bias], hold={"V_g": 0.5, "lockin.amplitude": 1e-5}, end={"V_g": 0.5}),
             "lockin.amplitude: a lock-in setting can only be swept. To fix it at one value, write it in lockin=")
    _refused(lambda: sweep("lockin.harmonic"), "lockin.harmonic can't be swept: at another harmonic")
    _refused(lambda: sweep("lockin.sigout_range"), "lockin.sigout_range can't be swept: it is part of how the inputs")
    _refused(lambda: sweep("lockin.amplitud"), "no lock-in setting 'amplitud'. Did you mean 'lockin.amplitude'?")
    _refused(lambda: sweep(lockin={"preset": "dIdV", "amplitude": 3e-5}),
             "lockin.amplitude is swept, and 'amplitude' is also written in this measurement's lockin=")
    # Every setting that can be swept is accepted as an axis; the filter's only by a measurement that reads the
    # demodulator (the time constant, order and settle change nothing else)
    from config.settings import FILTER, SWEEPABLE
    from engine.acquire import Demod, Temperature
    for setting in SWEEPABLE:
        assert sweep(f"lockin.{setting}", lockin="dIdV").lockin_axes() == {setting: [1e-5, 2e-5]}
    for setting in FILTER:
        _refused(lambda: sweep(f"lockin.{setting}", acquire=[Temperature("T_mc")]),
                 f"lockin.{setting} is a setting of the lock-in's demodulator filter, but this measurement doesn't "
                 f"read the demodulator (no Demod() in acquire=)")
        sweep(f"lockin.{setting}", acquire=[Temperature("T_mc"), Demod()])
    sweep("lockin.amplitude", acquire=[Temperature("T_mc")])      # (e.g. heating against the excitation: allowed)
    # A preset name is fine, and lockin_axes() gives the values for config/settings.py
    s = sweep(lockin="dIdV")
    assert s.lockin_axes() == {"amplitude": [1e-5, 2e-5]} and s.uses_mfli() and s.instruments() == {"mfli"}
    assert s.dataset_name() == "x | lockin.amplitude = 1e-05 to 2e-05 V, V_sd = 0 to 0.001 V, V_g = 0.5 V"
    _refused(lambda: Sweep(name="x", axes=[Axis(control="lockin.amplitude", values=[1e-5], pause=2)],
                           hold={"V_g": 0.5, "V_sd": 0}, end={"V_g": 0.5}), "pause is for")


def test_names_from_the_wiring_as_written():
    """Names from the wiring (more_outputs in my_setup/device.py; docs/design_controls.md, stage 4, step 2a): a
    measurement is written without the wiring, so any V_ name it doesn't know is taken as one, and checked against the
    wiring by the queue's check (tests/test_preflight.py). Here: what is checked as it is written."""
    unresolved = declared("V_h")
    assert (unresolved.kind, unresolved.unit, unresolved.column, unresolved.instrument) == (UNRESOLVED, "V", "V_h", "mfli")
    assert is_wiring_name("V_h") and not is_wiring_name("V_g") and not is_wiring_name("V_") and not is_wiring_name("Vh")
    time_axis = Axis(control="time", every=1.0, duration=60)
    heater = Sweep(name="heater_pulse", axes=[time_axis], hold={"V_sd": 1e-3, "V_g": 0.5, "V_h": 0.0, "V_hg": 1.0},
                   end={"V_g": 0.5, "V_hg": 0.0}, events=[At(10.0, set={"V_h": 2e-3}), At(40.0, set={"V_h": 0.0})])
    assert heater.wiring_names() == ["V_h", "V_hg"] and heater.uses_mfli()
    assert list(heater.values_of("V_h")) == [0.0, 2e-3, 0.0]
    assert At(10.0, set={"V_h": 2e-3}).describe() == "at 10 s V_h = 0.002 V"
    assert heater.dataset_name() == "heater_pulse | t = 0 to 60 s, V_sd = 0.001 V, V_g = 0.5 V, V_h = 0 V, V_hg = 1 V", \
        heater.dataset_name()
    assert Sweep(name="x", axes=[Axis(control="V_hg", values=[0, 1])], hold={"V_sd": 0, "V_g": 0},
                 end={"V_g": 0, "V_hg": 0}).wiring_names() == ["V_hg"], "an axis, with its end value"
    gate = Axis(control="V_g", values=[0.2, 0.3])
    _refused(lambda: Sweep(name="x", axes=[gate], hold={"V_sd": 0, "Vh": 1}, end={"V_g": 0}),
             "the outputs in more_outputs (my_setup/device.py, each starting with V_)")
    _refused(lambda: Sweep(name="x", axes=[Axis(control="V_h", values=[0, 1])], hold={"V_sd": 0, "V_g": 0, "V_h": 0},
                           end={"V_g": 0}), "V_h appears more than once")
    _refused(lambda: Sweep(name="x", axes=[gate], hold={"V_sd": 0, "V_hg": 1}, end={"V_g": 0, "V_hg": "off"}),
             "end['V_hg'] = 'off': give a number")
    _refused(lambda: Sweep(name="x", axes=[gate], hold={"V_sd": 0}, end={"V_g": 0, "V_hg": 0}),
             "end gives a value for V_hg, but it is neither swept nor held")
    _refused(lambda: Sweep(name="x", axes=[time_axis], hold={"V_sd": 0, "V_g": 0}, end={"V_g": 0},
                           events=[At(10.0, set={"V_h": 1e-3})]), "changes V_h, so V_h must be in hold")
    _refused(lambda: At(10.0, set={"heater": 1e-3}),
             "an event can't change heater: only V_sd, V_g, T_mc and the outputs in more_outputs")
    # V_ac is the wiring's AC role, not an output of its own: its size is the lock-in's amplitude
    assert not is_wiring_name("V_ac")
    _refused(lambda: Sweep(name="x", axes=[gate], hold={"V_sd": 0, "V_ac": 1e-5}, end={"V_g": 0}),
             "V_ac is the lock-in's AC excitation, set by its amplitude: to sweep it, use Axis(control='lockin.amplitude'")
    _refused(lambda: At(10.0, set={"V_ac": 1e-5}), "an event can't change V_ac")


def test_axis_takes_arrays_and_lists():
    assert Axis(control="V_g", values=np.linspace(0, 1, 3)).values == [0.0, 0.5, 1.0]
    assert Axis(control="V_g", values=[0, 1]).values == [0.0, 1.0]


def test_hysteretic_axis_goes_there_and_back():
    there = Axis(control="V_g", values=[0, 1, 2])
    back = Axis(control="V_g", values=[0, 1, 2], hysteretic=True)
    assert list(there.points()) == [0, 1, 2]
    assert list(back.points()) == [0, 1, 2, 2, 1, 0]


def test_a_gate_trace_and_an_iv_sweep_are_accepted():
    gate_trace = Sweep(name="gate_trace", axes=[Axis(control="V_g", values=[0.2, 0.3])],
                       hold={"V_sd": 1e-3}, end={"V_g": 0.0})
    assert list(gate_trace.values_of("V_g")) == [0.2, 0.3] and list(gate_trace.values_of("V_sd")) == [1e-3]
    iv = Sweep(name="IV_sweep", axes=[Axis(control="V_sd", values=[-1e-3, 1e-3], hysteretic=True)],
               hold={"V_g": 0.25}, end={"V_g": 0.0})
    assert list(iv.values_of("V_sd")) == [-1e-3, 1e-3, 1e-3, -1e-3] and list(iv.values_of("V_g")) == [0.25]


def test_mistakes_are_refused_with_a_reason():
    gate = Axis(control="V_g", values=[0.2, 0.3])
    _refused(lambda: Sweep(name="x", axes=[gate], hold={"V_sd": 0}), "where the gate should be left")
    _refused(lambda: Sweep(name="x", axes=[gate], end={"V_g": 0}), "V_sd is neither swept nor held")
    _refused(lambda: Sweep(name="x", axes=[gate], hold={"V_sd": 0, "V_g": 1}, end={"V_g": 0}), "more than once")
    _refused(lambda: Sweep(name="x", axes=[gate], hold={"V_sd": 0}, end={"V_g": 0, "V_sd": 0}), "always ends at 0 V")
    _refused(lambda: Sweep(name="x", axes=[gate], hold={"V_sd": 0, "Vgate": 1}, end={"V_g": 0}), "Unknown control 'Vgate'")
    _refused(lambda: Sweep(name="x", axes=[Axis(control="V_g", values=[])], hold={"V_sd": 0}, end={"V_g": 0}), "has no values")
    _refused(lambda: Sweep(name="x", axes=[gate, Axis(control="V_sd", values=[0.0]), Axis(control="field_z", values=[0])],
                           end={"V_g": 0, "field_z": 0}), "one, or two as [outer, inner]")
    _refused(lambda: Sweep(name="x", axes=[gate, gate], hold={"V_sd": 0}, end={"V_g": 0}), "more than once")


def test_two_axes_outer_then_inner():
    """Two axes are [outer, inner]. plot_x (default: the inner one) is registered last: plottr shows it on x."""
    gate, bias = Axis(control="V_g", values=[0.2, 0.3]), Axis(control="V_sd", values=[-1e-3, 0, 1e-3])
    cs = Sweep(name="charge_stability", axes=[gate, bias], end={"V_g": 0.0})
    assert cs.stored_order() == ["V_g", "V_sd"]
    assert Sweep(name="cs", axes=[gate, bias], end={"V_g": 0.0}, plot_x="V_g").stored_order() == ["V_sd", "V_g"]
    assert Sweep(name="cs", axes=[bias, gate], end={"V_g": 0.0}).stored_order() == ["V_sd", "V_g"]
    assert cs.dataset_name() == "charge_stability | V_g = 0.2 to 0.3 V, V_sd = -0.001 to 0.001 V"
    one = Sweep(name="gate_trace", axes=[gate], hold={"V_sd": 5e-6}, end={"V_g": 0.0})
    assert one.stored_order() == ["V_g"] and one.dataset_name() == "gate_trace | V_sd = 5e-06 V"


def test_two_axis_mistakes_are_refused_with_a_reason():
    gate, bias = Axis(control="V_g", values=[0.2, 0.3]), Axis(control="V_sd", values=[0, 1e-3])
    _refused(lambda: Sweep(name="x", axes=[gate, bias], end={"V_g": 0}, plot_x="V_bias"), "plot_x must be one of the swept controls")
    _refused(lambda: Sweep(name="x", axes=[Axis(control="V_g", values=[0, 1], zigzag=True), bias], end={"V_g": 0}),
             "zigzag only applies to the inner axis")
    _refused(lambda: Sweep(name="x", axes=[Axis(control="V_g", values=[0, 1], zigzag=True)], hold={"V_sd": 0}, end={"V_g": 0}),
             "zigzag only applies to the inner axis")
    _refused(lambda: Sweep(name="x", axes=[gate, Axis(control="V_sd", values=[0, 1], zigzag=True, hysteretic=True)], end={"V_g": 0}),
             "zigzag or hysteretic, not both")
    _refused(lambda: Sweep(name="x", axes=[gate, bias], hold={"V_sd": 0}, end={"V_g": 0}), "more than once")


def test_a_field_sweep_is_accepted():
    """The field is the outer axis; the name uses "B" and tesla; the field registered last (on x) when plot_x says so."""
    sweep = Sweep(name="gate_trace_vs_field",
                  axes=[Axis(control="field_z", values=[0, 0.1], pause=5, first_wait=60),
                        Axis(control="V_g", values=[0.2, 0.3])],
                  hold={"V_sd": 5e-6}, end={"V_g": 0.0, "field_z": 0.0}, plot_x="field_z")
    assert sweep.stored_order() == ["V_g", "field_z"]
    assert sweep.dataset_name() == "gate_trace_vs_field | B = 0 to 0.1 T, V_g = 0.2 to 0.3 V, V_sd = 5e-06 V"
    # the bias can be the inner axis too (IV sweeps against field)
    Sweep(name="iv_vs_field", axes=[Axis(control="field_z", values=[0, 0.1]), Axis(control="V_sd", values=[0, 1e-3])],
          hold={"V_g": 0.2}, end={"V_g": 0.0, "field_z": 0.0})


def test_field_mistakes_are_refused_with_a_reason():
    field, gate = Axis(control="field_z", values=[0, 0.1]), Axis(control="V_g", values=[0.2, 0.3])
    ends = {"V_g": 0.0, "field_z": 0.0}
    _refused(lambda: Sweep(name="x", axes=[gate, field], hold={"V_sd": 0}, end=ends), "only be the OUTER axis")
    _refused(lambda: Sweep(name="x", axes=[field, gate], hold={"V_sd": 0}, end={"V_g": 0.0}), "where the field should be left")
    _refused(lambda: Sweep(name="x", axes=[gate], hold={"V_sd": 0}, end=ends), "the field is neither swept nor held")
    _refused(lambda: Sweep(name="x", axes=[gate], hold={"V_sd": 0, "field_z": 0.1}, end={"V_g": 0.0}),
             "where the field should be left")
    # held, or the only axis: allowed (since 2026-11-30)
    held = Sweep(name="x", axes=[gate], hold={"V_sd": 0, "field_z": 0.1}, end=ends)
    only = Sweep(name="x", axes=[field], hold={"V_sd": 0, "V_g": 0}, end=ends)
    assert held.uses_field() and held.field_axis() is None and "mips" in held.instruments()
    assert only.uses_field() and only.field_axis() is only.axes[0]
    assert held.dataset_name() == "x | V_sd = 0 V, B = 0.1 V".replace("0.1 V", "0.1 T")
    _refused(lambda: Sweep(name="x", axes=[field, Axis(control="V_g", values=[0, 1], pause=2)], hold={"V_sd": 0}, end=ends),
             "pause is for a field_z, T_mc or P_mc axis, not for V_g")
    _refused(lambda: Sweep(name="x", axes=[field, Axis(control="V_g", values=[0, 1], first_wait=2)], hold={"V_sd": 0},
                           end=ends), "first_wait is for the field_z axis, not for V_g")


if __name__ == "__main__":
    tests = [(n, f) for n, f in sorted(globals().items()) if n.startswith("test_") and callable(f)]
    failed = 0
    for name, fn in tests:
        try:
            fn()
            print(f"[PASS] {name}")
        except AssertionError as e:
            failed += 1
            print(f"[FAIL] {name}: {e}")
    print(f"\n{len(tests) - failed}/{len(tests)} passed")
    sys.exit(1 if failed else 0)
