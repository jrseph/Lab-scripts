"""
Examples: measurements against magnetic field. Copy into the queue in main.py and change the values.

The field (field_z, in tesla) can only be the OUTER axis of a two-axis sweep, and `end` must say where it is
left. It only goes to its end value if the run completes; otherwise the magnet is held where it is.

Every example here passes the pre-flight check with main.py's settings (tests/test_examples.py).
"""

from core.utils import lin
from engine.sweep import Axis, Sweep

# Gate traces at a series of fields. pause: seconds after every field step (e.g. for the fridge to recover
# from the heating); first_wait: extra seconds after the ramp to the first field.
gate_trace_vs_field = Sweep(name="gate_trace_vs_field",
                            axes=[Axis(control="field_z", values=lin(-0.1, 0.1, 401), pause=5, first_wait=0),
                                  Axis(control="V_g", values=lin(2.8, 2.9, 2001))],
                            hold={"V_sd": 5e-6},
                            end={"V_g": 2.8, "field_z": 0.0},
                            plot_x="V_g")

# IV sweeps at a few fields, there and back in field (hysteretic on the field axis).
iv_vs_field = Sweep(name="IV_vs_field",
                    axes=[Axis(control="field_z", values=[0.0, 0.5, 1.0], pause=30, hysteretic=True),
                          Axis(control="V_sd", values=lin(-2e-3, 2e-3, 81))],
                    hold={"V_g": 2.35},
                    end={"V_g": 2.35, "field_z": 0.0},
                    plot_x="V_sd")

EXAMPLES = [gate_trace_vs_field, iv_vs_field]
