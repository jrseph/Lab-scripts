"""
Pulse shapes for the AWG, by name, used by the measurements in main.py's queue (pulse="name").

In volts AT THE GATE (on top of V_g) and seconds; each repeats continuously.
All the shapes and settings: pulses/shapes.py. See one before using it:   python preview_pulse.py elzerman
dc_shift=True: the gate sees the levels as written (its auxout is moved by the pulse's average); without
it the pulse arrives centred on V_g, as the bias tee lets no average through.
A measurement plays one with pulse="name" (any sweep; only during that measurement): see examples/pulses.py.
The AWG plays at a fixed 2.5 GSa/s (a sample every 0.4 ns; 1 ms of pulse = 2.5 million samples).
The line from each AWG channel to its gate is `awg_lines` in my_setup/device.py.
"""

from pulses.shapes import FGen, Levels, ThreeLevel, TwoLevel

pulses = {
    "square":   TwoLevel(low=0.0, high=5e-3, t_low=50e-6, t_high=50e-6),
    "elzerman": ThreeLevel(empty=(0.0, 1e-3), load=(8e-3, 2e-3), read=(4e-3, 1e-3),
                           marker_on="read", marker_lead=10e-6, dc_shift=True),
    "ramped":   Levels(steps=[("up", "ramp", 0.0, 5e-3, 20e-6), ("top", 5e-3, 200e-6),
                              ("down", "ramp", 5e-3, 0.0, 20e-6), ("rest", 0.0, 200e-6)]),
    "sine":     FGen(shape="sine", frequency=100e3, vpp=2e-3),     # the AWG's function generator
}
