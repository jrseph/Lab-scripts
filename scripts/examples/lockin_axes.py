"""
Examples: a lock-in setting swept as an axis, Axis(control="lockin.<setting>", ...): ONE dataset, with the setting
saved as a column at every point. Copy into the queue in main.py and change the values. (One dataset per value
instead: a loop in the queue, examples/maps.py.)

Every example here passes the pre-flight check with the settings in my_setup/ (tests/test_examples.py). They use
the "dIdV" preset (my_setup/lockin.py), so everything not swept is as written there.
"""

from core.utils import lin
from engine.sweep import Axis, Sweep

GATE = lin(0.4, 0.6, 201)
BIAS = lin(-1e-3, 1e-3, 101)

# Is the excitation small enough? An IV at several amplitudes (V peak at the device). dI/dV is divided by the
# amplitude in force at each point, so it should be the same at every amplitude; features broadened by too large
# an excitation show up as it grows. The output limits are worked out from the LARGEST amplitude (the bias and the
# AC share the sigout's range).
iv_vs_amplitude = Sweep(name="iv_vs_amplitude",
                        axes=[Axis(control="lockin.amplitude", values=[10e-6, 30e-6, 100e-6]),
                              Axis(control="V_sd", values=BIAS)],
                        hold={"V_g": 0.5},
                        end={"V_g": 0.5},
                        plot_x="V_sd",
                        lockin="dIdV")

# Pickup, or a roll-off (e.g. the cables' capacitance)? The same gate trace at several frequencies, between the
# harmonics of the 50 Hz mains (the pre-flight warns, at every frequency of the axis, if one is near a harmonic).
dIdV_vs_frequency = Sweep(name="dIdV_vs_frequency",
                          axes=[Axis(control="lockin.frequency", values=[37.0, 79.0, 137.0, 229.0, 437.0]),
                                Axis(control="V_g", values=GATE)],
                          hold={"V_sd": 5e-6},
                          end={"V_g": 0.4},
                          plot_x="V_g",
                          lockin="dIdV")

# How fast can it go? The same gate trace at shorter and shorter time constants, longest first. settle stays as
# in the preset (10), so the wait per point is time constant x 10 + 5 ms: about 3 s per point at 0.3 s, 0.1 s at
# 0.01 s (the time estimate follows it). Compare the traces' noise, e.g. the spread of dIdV along a flat part.
# At short time constants, reading the MFLI at each point (a few ms or more) is a larger part of each point's time,
# and the estimate doesn't count it.
gate_trace_vs_time_constant = Sweep(name="gate_trace_vs_time_constant",
                                    axes=[Axis(control="lockin.time_constant", values=[0.3, 0.1, 0.03, 0.01]),
                                          Axis(control="V_g", values=GATE)],
                                    hold={"V_sd": 5e-6},
                                    end={"V_g": 0.4},
                                    plot_x="V_g",
                                    lockin="dIdV")

# Shorter waits at the same time constant: fewer time constants per point (settle). The noise stays the same, but
# each point is read before the filter has caught up with the gate's step, so features shift along the sweep
# direction (compare with the trace at 10). The pre-flight warns where the filter has settled to less than 90 %
# (here at 5 and 3, with order 4): intended here.
gate_trace_vs_settle = Sweep(name="gate_trace_vs_settle",
                             axes=[Axis(control="lockin.settle", values=[10, 5, 3]),
                                   Axis(control="V_g", values=GATE)],
                             hold={"V_sd": 5e-6},
                             end={"V_g": 0.4},
                             plot_x="V_g",
                             lockin="dIdV")

EXAMPLES = [iv_vs_amplitude, dIdV_vs_frequency, gate_trace_vs_time_constant, gate_trace_vs_settle]
