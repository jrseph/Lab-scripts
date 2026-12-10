"""
Examples: more outputs by name (more_outputs in my_setup/device.py), for thermometry: a transistor next to the device
as a heater, its bias V_h on Aux Out 3 (aux2) and its gate V_hg on Aux Out 4 (aux3), while the device (the
thermometer) is measured as usual. Copy into the queue in main.py and change the values.

These need the setup below in my_setup/device.py (the thermometer on "aux_dc_add": its bias's DC from Aux Out 1, added
onto the Signal Output through Aux In 1, its gate on Aux Out 2). With it, every example here passes the pre-flight
check (tests/test_examples.py).

A named output is used like V_sd and V_g: held, swept, or changed by an event, each in its own steps
(voltage_steps: V_h_increment, V_h_pause, ...; otherwise its kind's). V_h is a bias, in V at the device (its divider:
"aux2" in dividers); V_hg is a gate, in V at its output, and needs its end value. The safe order covers them: at the
start every gate (V_g and V_hg) moves before any bias (V_sd and V_h); at the end, and after a stop, every bias goes to
0 before any gate moves. A measurement that doesn't mention them doesn't move them (their values at the start go in
the metadata, e.g. V_h_at_start; a warning if the heater's bias is on while the gates move).
"""

from core.utils import lin
from engine.acquire import Demod, Temperature
from engine.sweep import At, Axis, Sweep

# What these examples need in my_setup/device.py (the tests use it in place of yours)
SETUP = {
    "wiring": "aux_dc_add",
    "dividers": {"sigout": 1000, "aux2": 1},             # the heater's bias: no divider
    "more_outputs": {"V_h": {"kind": "bias", "output": "aux2"},     # Aux Out 3: the heater's bias
                     "V_hg": {"kind": "gate", "output": "aux3"}},   # Aux Out 4: the heater's gate
}

THERMOMETER = {"V_sd": 5e-6, "V_g": 0.5}               # the thermometer's bias and gate, held

# The thermometer against time while the heater is switched on for 5 minutes: its gate first (with every bias at 0),
# then the heater's bias stepped up at 60 s and back to 0 at 360 s by events, each in its own steps. The fridge's
# temperature is saved at every point too.
heater_pulse = Sweep(name="heater_pulse",
                     axes=[Axis(control="time", every=2.0, duration=900)],
                     hold={**THERMOMETER, "V_hg": 1.0, "V_h": 0.0},
                     end={"V_g": 0.5, "V_hg": 0.0},
                     events=[At(60.0, set={"V_h": 10e-3}), At(360.0, set={"V_h": 0.0})],
                     lockin="dIdV",
                     acquire=[Demod(), Temperature("T_mc")])

# The same, at several heater biases (the heater's bias as the outer axis): two minutes at each, against time (the
# time axis starts again at 0 on each line), so each line shows the response settling at that heater bias.
heater_steps = Sweep(name="heater_steps",
                     axes=[Axis(control="V_h", values=[0.0, 2e-3, 5e-3, 10e-3, 20e-3]),
                           Axis(control="time", every=2.0, duration=120)],
                     hold={**THERMOMETER, "V_hg": 1.0},
                     end={"V_g": 0.5, "V_hg": 0.0},
                     lockin="dIdV",
                     acquire=[Demod(), Temperature("T_mc")])

# The thermometer's gate trace with the heater off, then on: two measurements, one dataset each. Between them the
# heater's bias goes to 0 (the end of the first) before the gates move, then up to 10 mV once they have.
gate_trace_heater_off = Sweep(name="gate_trace_heater_off",
                              axes=[Axis(control="V_g", values=lin(0.4, 0.6, 201))],
                              hold={"V_sd": 5e-6, "V_hg": 1.0, "V_h": 0.0},
                              end={"V_g": 0.4, "V_hg": 0.0},
                              lockin="dIdV")
gate_trace_heater_on = Sweep(name="gate_trace_heater_on",
                             axes=[Axis(control="V_g", values=lin(0.4, 0.6, 201))],
                             hold={"V_sd": 5e-6, "V_hg": 1.0, "V_h": 10e-3},
                             end={"V_g": 0.4, "V_hg": 0.0},
                             lockin="dIdV")

EXAMPLES = [heater_pulse, heater_steps, gate_trace_heater_off, gate_trace_heater_on]
