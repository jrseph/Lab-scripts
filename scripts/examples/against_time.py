"""
Examples: measurements against time, one-off readings, and the fridge's temperature. Copy a Sweep(...) into the queue in main.py
and change its values.

Every example here passes the pre-flight check with the settings in my_setup/ (tests/test_examples.py), so they are
known to be valid as written. Values: V_sd in volts AT THE DEVICE, V_g in volts at the gate's auxout, times in s.

A time axis, Axis(control="time", every=..., duration=...): a point every `every` s, from 0 to `duration`.
What is saved as `time` is when each point was really read. Temperature("T_mc") needs the fridge (Proteox)
connected: docs/lab_pc_environment.md, then `python tools/proteox_check.py`.
"""

from core.utils import lin
from engine.acquire import Demod, Temperature
from engine.sweep import At, Axis, Sweep

# The fridge's mixing chamber temperature for 30 minutes, e.g. after changing the heater by hand. A point every
# second; DECS gives a new reading about every 5 s, so several points in a row share one (the pre-flight check says
# so). Use every=5.0 for one point per reading.
# It uses neither the bias nor the gate (both left exactly as they are), so the MFLI isn't even connected.
heating = Sweep(name="heating",
                axes=[Axis(control="time", every=1.0, duration=1800)],
                acquire=[Temperature("T_mc")])

# The DC current at a fixed gate and bias for 10 minutes (noise, drift), with the fridge's temperature.
current_vs_time = Sweep(name="current_vs_time",
                        axes=[Axis(control="time", every=2.0, duration=600)],
                        hold={"V_g": 0.5, "V_sd": 50e-6},
                        end={"V_g": 0.5},
                        lockin="current",
                        acquire=[Demod(), Temperature("T_mc")])

# Joule heating: the bias stepped up 30 s in, and back to 0 at 300 s, by its usual ramp. The current is read every
# 0.2 s (a short time constant, so the lock-in keeps up), the mixing chamber about every 5 s (the pre-flight check
# warns that several points in a row share a temperature reading). V_sd is saved at every point, and each step's
# actual times go in the metadata.
joule_heating = Sweep(name="joule_heating",
                      axes=[Axis(control="time", every=0.2, duration=600)],
                      hold={"V_g": 0.5, "V_sd": 0.0},
                      end={"V_g": 0.5},
                      events=[At(30.0, set={"V_sd": 1e-3}), At(300.0, set={"V_sd": 0.0})],
                      lockin={"preset": "current", "time_constant": 0.01},
                      acquire=[Demod(), Temperature("T_mc")])

# A gate trace every 10 minutes for 5 hours: time as the OUTER axis (a line that takes longer than 10 minutes is
# followed straight away by the next). plot_x="V_g": plottr shows the gate on x.
gate_trace_vs_time = Sweep(name="gate_trace_vs_time",
                           axes=[Axis(control="time", every=600, duration=5 * 3600),
                                 Axis(control="V_g", values=lin(0.4, 0.6, 51))],
                           hold={"V_sd": 5e-6},
                           end={"V_g": 0.4},
                           plot_x="V_g",
                           lockin="dIdV")

# A one-off reading (axes=[]): every acquisition once, e.g. the fridge's state before a long queue. Nothing is
# swept and the MFLI isn't used, so it isn't even connected.
fridge_state = Sweep(name="fridge_state", axes=[], acquire=[Temperature("T_mc")])

# The lock-in once, at one gate and bias: the gate and bias are set in the usual safe order, read after the usual
# settling, and left as end says (the bias at 0 and off, as always).
lockin_once = Sweep(name="lockin_once",
                    axes=[],
                    hold={"V_g": 0.5, "V_sd": 1e-3},
                    end={"V_g": 0.5},
                    lockin="current")

EXAMPLES = [heating, current_vs_time, joule_heating, gate_trace_vs_time, fridge_state, lockin_once]
