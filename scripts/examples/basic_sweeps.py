"""
Examples: one-axis sweeps. Copy a Sweep(...) into the queue in main.py and change its values.

Every example here passes the pre-flight check with main.py's settings (tests/test_examples.py), so they are
known to be valid as written. Values: V_sd in volts AT THE DEVICE, V_g in volts at the gate's auxout.
"""

from core.utils import lin, symmetric_sweep
from engine.sweep import Axis, Sweep

# IV sweep: the bias swept at a fixed gate. +/-8 mV, with finer 40 uV steps within +/-3 mV.
iv_sweep = Sweep(name="IV_sweep",
                 axes=[Axis(control="V_sd", values=symmetric_sweep(8e-3, 3e-3, 40e-6, 100e-6))],
                 hold={"V_g": 2.35},
                 end={"V_g": 2.5})

# The same, there and back (hysteretic=True: the values, then the same values reversed).
iv_there_and_back = Sweep(name="IV_sweep",
                          axes=[Axis(control="V_sd", values=lin(-8e-3, 8e-3, 81), hysteretic=True)],
                          hold={"V_g": 2.35},
                          end={"V_g": 2.5})

# Gate trace: the gate swept at a fixed bias.
gate_trace = Sweep(name="gate_trace",
                   axes=[Axis(control="V_g", values=lin(2.8, 2.9, 2001))],
                   hold={"V_sd": 5e-6},
                   end={"V_g": 2.8})

# A DC current measurement instead of the lock-in's dI/dV: the "current" preset (frequency 0) from main.py.
gate_trace_current = Sweep(name="gate_trace_current",
                           axes=[Axis(control="V_g", values=lin(2.8, 2.9, 201))],
                           hold={"V_sd": 1e-3},
                           end={"V_g": 2.8},
                           lockin="current")

EXAMPLES = [iv_sweep, iv_there_and_back, gate_trace, gate_trace_current]
