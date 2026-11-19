"""
Examples: measurements with a pulse from the AWG on the gate. Copy into the queue in main.py and change the
values. The pulses ("square", "sine") are the ones in `pulses` in main.py; the line to the gate is `awg_lines`.

Look at a pulse first:   python preview_pulse.py square   (and --set high=8e-3 for one value of a sweep)
How pulses work, and what is checked: docs/pulses.md.

Every example here passes the pre-flight check with main.py's settings (tests/test_examples.py).
"""

from core.utils import lin, log
from engine.sweep import Axis, Sweep

# Calibrating the line: a square of height dV splits a Coulomb peak into two peaks dV apart in V_g. That
# measures the pulse AT THE GATE (attenuation and the open end's x2), with no lever arm involved.
peak_split = Sweep(name="peak_split",
                   axes=[Axis(control="V_g", values=lin(2.30, 2.40, 401))],
                   hold={"V_sd": 50e-6},
                   end={"V_g": 2.30},
                   pulse="square")

# An IV sweep with the pulse on.
iv_pulsed = Sweep(name="IV_pulsed",
                  axes=[Axis(control="V_sd", values=lin(-2e-3, 2e-3, 201))],
                  hold={"V_g": 2.35},
                  end={"V_g": 2.35},
                  pulse="square")

# A charge stability map with the pulse on (with a square, the diamonds appear twice, dV apart in V_g).
charge_stability_pulsed = Sweep(name="charge_stability_pulsed",
                                axes=[Axis(control="V_g", values=lin(2.80, 2.90, 201)),
                                      Axis(control="V_sd", values=lin(-1.2e-3, 0.8e-3, 21))],
                                end={"V_g": 0},
                                plot_x="V_g",
                                lockin="dIdV",
                                pulse="square")

# Sweeping a pulse's setting: an axis on pulse.<setting>, with the names written in the pulse (high, t_high,
# read.level, frequency...: pulses/settings.py). At each new value the pulse is replaced while it plays; on an
# inner axis that means an upload at every point (about 0.1-0.6 s), on an outer one at every line.

# The split against the pulse height (outer), across a Coulomb peak (inner): the peaks move apart linearly.
split_vs_height = Sweep(name="split_vs_height",
                        axes=[Axis(control="pulse.high", values=lin(0, 10e-3, 11)),
                              Axis(control="V_g", values=lin(2.30, 2.40, 401))],
                        hold={"V_sd": 50e-6},
                        end={"V_g": 2.30},
                        pulse="square",
                        plot_x="V_g")

# The line's gain against frequency: a function-generator sine at each frequency (outer). The two maxima stay
# vpp apart wherever the line is as described in awg_lines.
line_gain = Sweep(name="line_gain",
                  axes=[Axis(control="pulse.frequency", values=log(100e3, 10e6, 9)),
                        Axis(control="V_g", values=lin(2.30, 2.40, 401))],
                  hold={"V_sd": 50e-6},
                  end={"V_g": 2.30},
                  pulse="sine",
                  plot_x="V_g")

EXAMPLES = [peak_split, iv_pulsed, charge_stability_pulsed, split_vs_height, line_gain]
