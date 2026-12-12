"""
Examples: SETTING the fridge's mixing chamber in a measurement. Copy a Sweep(...) into the queue in main.py and
change its values.

Every example here passes the pre-flight check with the settings in my_setup/ (tests/test_examples.py), so they are
known to be valid as written. Values: V_sd in volts AT THE DEVICE, V_g in volts at the gate's auxout, T_mc in K,
P_mc in W.

    "T_mc"   the mixing chamber's setpoint: DECS holds it with its own PID loop and the heater. After each new
             value the measurement waits until T_mc is stable there (temperature_settle in my_setup/device.py).
    "P_mc"   a fixed heater power instead (no loop): after each new value, a fixed wait (power_wait).
    Either is held, or the OUTER axis (or the only one), and needs an end value: a number, or "off" (the heater
    off). The end value is only applied if the measurement completes; after a stop the heater is left as it is.
    The setpoint (T_mc_setpoint) or power (P_mc) is saved, and the measured T_mc at every point.

Needs the fridge (Proteox) connected, and decs_visa set up for this DECS version: docs/lab_pc_environment.md,
then `python tools/proteox_check.py`, then (once) `python tools/proteox_set_check.py`.
"""

from core.utils import lin
from engine.acquire import Temperature
from engine.sweep import Axis, Sweep

# An IV at 100 mK: the setpoint first (the bias stays off while it settles), then the sweep; the heater off at
# the end.
iv_at_100mK = Sweep(name="iv_at_100mK",
                    axes=[Axis(control="V_sd", values=lin(-1e-3, 1e-3, 101))],
                    hold={"V_g": 0.5, "T_mc": 0.1},
                    end={"V_g": 0.5, "T_mc": "off"})

# A gate trace at each of five temperatures (T_mc as the OUTER axis), ending at the first one. Here each step
# must be stable for 2 minutes rather than my_setup/device.py's 1 minute (temperature_settle, changed for this measurement
# only), then 30 s more (pause), e.g. for the chip to follow the thermometer.
gate_trace_vs_T = Sweep(name="gate_trace_vs_T",
                        axes=[Axis(control="T_mc", values=[0.02, 0.05, 0.1, 0.2, 0.5], pause=30),
                              Axis(control="V_g", values=lin(0.4, 0.6, 201))],
                        hold={"V_sd": 5e-6},
                        end={"V_g": 0.4, "T_mc": 0.02},
                        plot_x="V_g",
                        lockin="dIdV",
                        temperature_settle={"stable_for": 120})

# The lock-in signal at a fixed gate and bias, stepping the temperature up: one point per temperature (T_mc as
# the only axis).
signal_vs_T = Sweep(name="signal_vs_T",
                    axes=[Axis(control="T_mc", values=[0.02, 0.04, 0.06, 0.08, 0.1])],
                    hold={"V_g": 0.5, "V_sd": 5e-6},
                    end={"V_g": 0.5, "T_mc": "off"},
                    lockin="dIdV")

# The heater at fixed powers, recording only the temperature: the MFLI isn't used at all. Each power is held
# for power_wait s (my_setup/device.py), then one reading. (P_mc's limits: device_limits["P_mc"] in my_setup/device.py.)
heater_steps = Sweep(name="heater_steps",
                     axes=[Axis(control="P_mc", values=[0.0, 1e-6, 2e-6, 5e-6, 1e-5])],
                     end={"P_mc": "off"},
                     acquire=[Temperature("T_mc")])

EXAMPLES = [iv_at_100mK, gate_trace_vs_T, signal_vs_T, heater_steps]
