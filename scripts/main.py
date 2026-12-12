"""
Main script for electrical transport measurements: write what to measure in the QUEUE below, then run it.
    QMUL, Joseph Owen, 2026

Everything is set in this file and in my_setup/ (there are no start-up prompts). When run, it:
  1. checks every queued measurement (limits, settings, durations) before connecting anything;
  2. connects only the instruments needed, checks the cables match the wiring, and shows ONE
     confirmation screen: press Enter to start;
  3. runs the measurements in order, each with its own lock-in settings. Ctrl+C stops the whole queue, after
     the running measurement has returned everything to a safe state. So does any error, unless the queue is
     unattended: then it goes on with the next measurement, if everything was left safe.

How to use all this: README.md and docs/ (one folder up).
"""

import sys

import numpy as np

from core.utils import lin, log, symmetric_sweep
from engine.acquire import Demod, Temperature
from engine.sweep import At, Axis, Sweep

# Your settings in my_setup/ (open them from there):
from my_setup.device import (                           # the device and the setup around it:
    database_path, show_debug, keep_logs_days,          #   where the data and logs go
    wafer_name, chip_name, device_name, sample_name, experiment_name,
    wiring, dividers, amp_sensitivity, awg_lines,       #   what is cabled to what
    more_outputs,                                       #   more outputs, by name (e.g. a heater's)
    magnet_setup, voltage_steps, device_limits,         #   the magnet, ramp steps, safety limits
    read_fridge, temperature_settle,                    #   the fridge
)
from my_setup.lockin import lockin, lockin_presets      # the lock-in's settings, and presets by name
from my_setup.pulses import pulses                      # pulse shapes for the AWG, by name


# ============================== THE QUEUE ==============================
# The measurements to run, in order. Copy examples from examples/ (listed below). Values: V_sd in volts AT THE DEVICE, V_g in
# volts at the gate's auxout, field_z in tesla. Two axes are [outer, inner].
unattended = False     # True: once started, no question waits for the keyboard (safe answers, logged), and a
                       # measurement that stops (e.g. an instrument stops answering) doesn't stop the queue: the
                       # next one starts, if everything was left safe (docs/running_measurements.md)
# Unattended only: answers YOU choose now for questions that may come up while nobody is there. Anything not
# listed gets its safe answer: that measurement stops before anything moves, and the queue goes on. E.g.
# {"gate_outside_limits": "r"}: if a gate is found outside its limits, ramp it to the nearest limit (only ever
# with the bias at 0). Question ids: core/ask.py.
unattended_answers = {}

# Added to what EVERY measurement acquires (a measurement's own: acquire=[...]; left out, the lock-in's Demod()),
# e.g. [Temperature("T_mc")]: the fridge's mixing chamber temperature at every point.
acquire_always = []

# Saved with every measurement of this queue.
extra_metadata = {
    # Fill this in as needed. Recorded AUTOMATICALLY, so don't add them here: sweep ranges and points, end
    # values, ramp steps, every lock-in setting, the wiring and dividers, field_at_start (read from the iPS,
    # ONLY when the measurement uses the magnet), and the fridge's temperature (with read_fridge = True).
    "operator": "",  # who is running this queue (the lab PC has one shared login), e.g. "Jo". Also shown to anyone
                     # who tries to use the instruments while it runs.
    "field": None,   # T. Field set by hand on the iPS (e.g. for an IV at constant field): type the number, e.g. 0.5.
                     # Leave None if there's no field: then nothing is stored (an empty cell when filtering).
    "notes": "",     # anything worth knowing later, e.g. "gate excitation: 25 kHz triangle, 100 mVpp"
                     # (notes AFTER a run: python tools/note.py RUN_ID "text", or the panel's Add a note...)
    "wafer": wafer_name if wafer_name else "unknown",
    "chip": chip_name if chip_name else "unknown",
    "device": device_name if device_name else "unknown",
}

queue = [
    Sweep(name="IV_sweep",
          axes=[Axis(control="V_sd", values=symmetric_sweep(8e-3, 3e-3, 40e-6, 100e-6))],   # +/-8 mV; 40 uV steps within +/-3 mV
          hold={"V_g": 0.5},
          end={"V_g": 0.5}),
]

# ---------------------------------------------------------------- examples to copy into the queue
# In examples/ (each one is checked by the tests, so it is valid as written):
#   examples/basic_sweeps.py   IV sweeps (also there and back), gate traces, a DC current measurement
#   examples/maps.py           charge stability (also zigzag), a current map then a dI/dV map, a loop over amplitudes
#   examples/magnet.py         against field (also with the temperature held), at a held field, a loop over fields
#   examples/pulses.py         a pulse in a measurement: the peak split (calibrating the line), a pulsed IV and
#                              map, sweeping a pulse's height or frequency
#   examples/against_time.py   against time: the fridge's temperature, the current, a bias step at a given time
#                              (Joule heating), a gate trace every 10 minutes
#   examples/temperature.py    setting the mixing chamber: an IV at 100 mK, gate traces against temperature, a
#                              fixed heater power
# How to write a measurement: docs/running_measurements.md (one folder up); pulses: docs/pulses.md.


# =======================
#     Execution block
# =======================
# Runs everything above: checks, connects, confirms, runs the queue (engine/run.py).
# python main.py --simulate: the same on simulated instruments, into a database of its own (simulated/lab.py).
# python main.py --check: only check the queue and show what would run; nothing is connected (engine/check.py).

if __name__ == "__main__":
    from engine.run import run_main
    sys.exit(run_main(
        database_path=database_path, show_debug=show_debug, keep_logs_days=keep_logs_days,
        experiment_name=experiment_name, sample_name=sample_name, extra_metadata=extra_metadata,
        wiring=wiring, dividers=dividers, amp_sensitivity=amp_sensitivity, awg_lines=awg_lines,
        more_outputs=more_outputs, magnet_setup=magnet_setup, voltage_steps=voltage_steps, device_limits=device_limits,
        read_fridge=read_fridge, temperature_settle=temperature_settle,
        lockin=lockin, lockin_presets=lockin_presets, pulses=pulses,
        unattended=unattended, unattended_answers=unattended_answers, acquire_always=acquire_always,
        queue=queue, command_line=sys.argv[1:]))
