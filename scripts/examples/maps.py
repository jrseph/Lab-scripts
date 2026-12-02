"""
Examples: two-axis maps, and changing the lock-in settings between measurements. Copy into the queue in
main.py and change the values.

Every example here passes the pre-flight check with the settings in my_setup/ (tests/test_examples.py).
"""

from core.utils import lin
from engine.sweep import Axis, Sweep

GATE = lin(0.4, 0.6, 201)
BIAS = lin(-1.2e-3, 0.8e-3, 21)

# Charge stability: for each gate value (outer), sweep the bias (inner). plot_x: the control plottr shows on
# the x axis (here the gate, the SET convention).
charge_stability = Sweep(name="charge_stability",
                         axes=[Axis(control="V_g", values=GATE), Axis(control="V_sd", values=BIAS)],
                         end={"V_g": 0},
                         plot_x="V_g",
                         lockin="dIdV")

# zigzag=True: every other line backwards, so the bias never flies back between lines. Faster; hysteresis
# shows up as stripes.
charge_stability_zigzag = Sweep(name="charge_stability",
                                axes=[Axis(control="V_g", values=GATE), Axis(control="V_sd", values=BIAS, zigzag=True)],
                                end={"V_g": 0},
                                plot_x="V_g")

# A current map, then a dI/dV map of the same region: each measurement with its own lock-in preset.
current_then_dIdV = [
    Sweep(name="current_map", axes=[Axis(control="V_g", values=GATE), Axis(control="V_sd", values=BIAS)],
          end={"V_g": 0}, plot_x="V_g", lockin="current"),
    Sweep(name="dIdV_map", axes=[Axis(control="V_g", values=GATE), Axis(control="V_sd", values=BIAS)],
          end={"V_g": 0}, plot_x="V_g", lockin="dIdV"),
]

# A loop: one dI/dV map per excitation amplitude (three measurements, three datasets; the value is in the
# name). In main.py's queue, write it with a * in front: queue = [*dIdV_per_amplitude]
dIdV_per_amplitude = [
    Sweep(name=f"dIdV_map_{a * 1e6:g}uV",
          axes=[Axis(control="V_g", values=GATE), Axis(control="V_sd", values=BIAS)],
          end={"V_g": 0}, plot_x="V_g", lockin={"preset": "dIdV", "amplitude": a})
    for a in (10e-6, 20e-6, 50e-6)
]

EXAMPLES = [charge_stability, charge_stability_zigzag, *current_then_dIdV, *dIdV_per_amplitude]
