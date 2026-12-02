"""
Examples: measurements in a magnetic field. Copy into the queue in main.py and change the values.

The field (field_z, in tesla) is held (hold={"field_z": ...}), or the OUTER axis of two, or the only axis; `end`
must say where it is left. It comes FIRST: ramped to its first (or held) value before anything else moves. It
only goes to its end value if the run completes; otherwise the magnet is held where it is.
With the mixing chamber held as well (hold={"T_mc": ...}), the temperature is set after the field's ramp, and
after every field step the measurement waits for it to be stable again (a ramp heats the mixing chamber).

Every example here passes the pre-flight check with the settings in my_setup/ (tests/test_examples.py).
"""

from core.utils import lin
from engine.sweep import Axis, Sweep

# Gate traces at a series of fields. pause: seconds after every field step (e.g. for the fridge to recover
# from the heating); first_wait: extra seconds after the ramp to the first field.
gate_trace_vs_field = Sweep(name="gate_trace_vs_field",
                            axes=[Axis(control="field_z", values=lin(-0.1, 0.1, 401), pause=5, first_wait=0),
                                  Axis(control="V_g", values=lin(0.4, 0.6, 2001))],
                            hold={"V_sd": 5e-6},
                            end={"V_g": 0.4, "field_z": 0.0},
                            plot_x="V_g")

# IV sweeps at a few fields, there and back in field (hysteretic on the field axis).
iv_vs_field = Sweep(name="IV_vs_field",
                    axes=[Axis(control="field_z", values=[0.0, 0.5, 1.0], pause=30, hysteretic=True),
                          Axis(control="V_sd", values=lin(-2e-3, 2e-3, 81))],
                    hold={"V_g": 0.5},
                    end={"V_g": 0.5, "field_z": 0.0},
                    plot_x="V_sd")

# An IV at a fixed field (held), left there afterwards for the next measurement.
iv_at_1T = Sweep(name="IV_at_1T",
                 axes=[Axis(control="V_sd", values=lin(-2e-3, 2e-3, 81))],
                 hold={"V_g": 0.5, "field_z": 1.0},
                 end={"V_g": 0.5, "field_z": 1.0})

# The lock-in signal at a fixed gate and bias against field (the field as the only axis).
signal_vs_field = Sweep(name="signal_vs_field",
                        axes=[Axis(control="field_z", values=lin(0.0, 1.0, 101), pause=2)],
                        hold={"V_g": 0.5, "V_sd": 5e-6},
                        end={"V_g": 0.5, "field_z": 0.0},
                        lockin="dIdV")

# Gate traces against field at 100 mK: the field first, then the temperature; after each field step, the
# measurement waits until the mixing chamber is stable at 100 mK again.
gate_trace_vs_field_at_100mK = Sweep(name="gate_trace_vs_field_100mK",
                                     axes=[Axis(control="field_z", values=lin(0.0, 0.5, 11)),
                                           Axis(control="V_g", values=lin(0.4, 0.6, 201))],
                                     hold={"V_sd": 5e-6, "T_mc": 0.1},
                                     end={"V_g": 0.4, "field_z": 0.0, "T_mc": "off"},
                                     plot_x="V_g")

# A loop over fields in the queue: one 2D map (one dataset) per field, each at its own held field. The last
# leaves the field at 0.
charge_stability_vs_field = [
    Sweep(name=f"charge_stability_B{b:g}T",
          axes=[Axis(control="V_g", values=lin(0.4, 0.6, 101)), Axis(control="V_sd", values=lin(-1e-3, 1e-3, 41))],
          hold={"field_z": b},
          end={"V_g": 0.4, "field_z": 0.0 if b == 1.0 else b})
    for b in (0.0, 0.5, 1.0)]

EXAMPLES = [gate_trace_vs_field, iv_vs_field, iv_at_1T, signal_vs_field, gate_trace_vs_field_at_100mK,
            *charge_stability_vs_field]
