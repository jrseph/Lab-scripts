"""
Tests for the measurement descriptions in engine/sweep.py (Axis, Sweep). No instruments needed.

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

from engine.sweep import Axis, Sweep  # noqa: E402


def _refused(make, expected: str):
    try:
        make()
    except ValueError as e:
        assert expected in str(e), f"refused, but with an unhelpful message: {e}"
    else:
        raise AssertionError(f"accepted, but should have been refused ({expected!r})")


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
    _refused(lambda: Sweep(name="x", axes=[gate], hold={"V_sd": 0, "V_gate": 1}, end={"V_g": 0}), "Unknown control 'V_gate'")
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
             "pause is for a field, T_mc or P_mc axis, not for V_g")
    _refused(lambda: Sweep(name="x", axes=[field, Axis(control="V_g", values=[0, 1], first_wait=2)], hold={"V_sd": 0},
                           end=ends), "first_wait is for the field axis, not for V_g")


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
