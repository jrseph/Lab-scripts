"""
Main script for electrical transport measurements: write what to measure in the QUEUE below, then run it.
    QMUL, Joseph Owen, 2026

Everything is set in this file (there are no start-up prompts). When run, it:
  1. checks every queued measurement (limits, settings, durations) before connecting anything;
  2. connects only the instruments needed, checks the cables match the WIRING, and shows ONE
     confirmation screen: press Enter to start;
  3. runs the measurements in order, each with its own lock-in settings. Ctrl+C or any error stops the
     whole queue, after the running measurement has returned everything to a safe state.

The original version (prompts, config/last_config.yaml, the scripts in measurements/) is main_classic.py,
kept until the sweep engine has been checked on hardware. How to use all this: README.md and docs/ (one folder up).
"""

import logging
import sys

import numpy as np

from core.utils import lin, log, symmetric_sweep
from engine.sweep import Axis, Sweep
from pulses.shapes import FGen, Levels, ThreeLevel, TwoLevel


# ============================== DATA ==============================
database_path = r"C:\Users\<lab user>\Documents\2026_07 graphene quantum dots\fridge round 2\2026_11_03 Temp dependence with voltage divider\meas_MATRIX.db"

# Every run also writes a full log file into a folder next to the database ("<database name>_logs").
show_debug = False      # True: the full detail on screen too, incl. every instrument command (only for debugging)
keep_logs_days = 180    # log files older than this are deleted when a run starts (None: keep them all)

wafer_name = "wafer_1"
chip_name = "CS2_TL_TR"
device_name = "GQD_V13"
sample_name = f"{wafer_name}_{chip_name}_{device_name}"

# The most general description of the experiment; each measurement's own name is set in the queue.
experiment_name = "October_2026_CBT"

extra_metadata = {
    # Fill this in as needed. Recorded AUTOMATICALLY, so don't add them here: sweep ranges and points, end
    # values, ramp steps, every lock-in setting, the wiring and dividers, and field_at_start (read from the
    # iPS, ONLY when the measurement uses the magnet).
    "temperature": "12.5mK",
    "field": None,   # T. Field set by hand on the iPS (e.g. for an IV at constant field): type the number, e.g. 0.5.
                     # Leave None if there's no field: then nothing is stored (an empty cell when filtering).
    "notes": "Gate excitation: 25kHz, triangle, 100mVpp",
    "wafer": wafer_name if wafer_name else "unknown",
    "chip": chip_name if chip_name else "unknown",
    "device": device_name if device_name else "unknown",
}


# ============================== WIRING (what is connected) ==============================
# What each MFLI output is connected to RIGHT NOW. Change this when you re-cable.
# Presets (and how to add your own) are in config/wiring_presets.py.
wiring = "standard"                 # sigout = V_sd (DC offset + AC excitation); aux0 = V_g
# wiring = "aux_dc_external"        # aux0 = V_sd DC + divided sigout = AC, summed externally; aux1 = V_g
#                                   #   !! needs a summing box: NOT a BNC T-piece (two outputs joined directly fight each other)
# wiring = "aux_dc_add"             # aux0 cabled into Aux In 1, added onto the sigout by the MFLI; aux1 = V_g
# wiring = {"V_sd": "sigout", "V_ac": "sigout", "V_g": "aux1"}   # ...or write the roles out yourself

# Divider on each output that carries V_sd or V_ac: V at the output / V at the device (1 = no divider).
# For external summing, give each path's EFFECTIVE ratio through the summing box, MEASURED (e.g. with a DMM),
# e.g. {"sigout": 1e5, "aux0": 1000}.
dividers = {"sigout": 1000}

# Current preamp on the signal input (e.g. SR570): its sensitivity in A/V. Change it whenever you change the
# preamp gain. (Only used when the lock-in reads sigin; with currin the MFLI measures the current itself.)
amp_sensitivity = 1e-7

# Fast lines from the AWG (for pulses): which channel adds onto which gate, and what is in between.
# The gate's DC still comes from its auxout, through the bias tee's resistor. Details: pulses/lines.py.
#   tee_tau   the bias tee's R*C in s (QBoard: 50 kOhm x 22 nF = 1.1 ms); None if there is no tee
#   cable     coax + attenuators, measured INTO 50 OHM (e.g. a scope at the bottom of the coax), one of:
#               {"attenuation_dB": 13}                          flat
#               {"attenuation_dB": 13, "f_3dB": 300e6}          plus a roll-off
#               {"file": [r"C:\...\1MHz_10MHz_bode.csv", ...]}  measured Bode files (freq_hz, gain_db)
#   The gate is an open end, so it sees TWICE the voltage into 50 ohm (add "open_end": False if terminated).
# Used by measurements that play a pulse (pulse="..." in the queue).
awg_lines = {
    1: {"gate": "V_g", "tee_tau": 1.1e-3, "cable": {"attenuation_dB": 13}},   # SET FOR YOUR LINE
}


# ============================== SETUP ==============================
magnet_setup = {
    "ramp_rate": 0.1,              # T/min
    "max_field": 8.0,              # T (z): fields beyond this are refused before anything moves
}

# For large voltage changes, we pause between successive steps.
voltage_steps = {
    "gate_increment": 50e-3,       # V at the gate's auxout
    "gate_pause": 50e-3,           # s
    "bias_increment": 1e-3,        # V AT DEVICE (= 1 V steps at the sigout with a 1000:1 divider)
    "bias_pause": 50e-3,           # s
}

# Device safety limits: every gate value a measurement will visit (incl. its end value) is checked first.
device_limits = {
    "V_g": (-6.0, 6.0),            # V at the gate's auxout. SET FOR YOUR DEVICE (e.g. dielectric breaks down ~8 V -> 6 V)
}


# ============================== LOCK-IN SETTINGS ==============================
# Every lock-in setting. The first measurement uses these; every later one uses the same as the one before,
# unless it says (any setting can be changed this way, except float_inputs):
#   lockin="dIdV"                                    -> these settings + the "dIdV" preset (the same wherever it appears)
#   lockin={"amplitude": 50e-6}                      -> the measurement before, with just this changed
#   lockin={"preset": "dIdV", "currin_range": 1e-6}  -> these settings + the preset + this change
# Settling per point = time_constant x settle. How far the filter has settled after `settle` time constants:
#   order 1: 99% at 4.6     order 2: 99% at 6.6     order 4: 99% at 10     order 8: 99% at 16
#   (full table: reference/MFLI_demod_filter_settling.py; the confirmation screen shows it for each measurement)
lockin = {
    # --- excitation and filter ---
    "frequency": 79.0,             # Hz; 0 = DC (the lock-in then measures the current directly)
    "amplitude": 30e-6,            # V peak AT THE DEVICE (lock-in only; the divider is applied for you)
    "time_constant": 0.5,          # s. Lock-in: TC >> 1/frequency. DC: the smallest TC giving a stable signal
    "order": 8,                    # filter order, 1-8
    "settle": 16,                  # wait per point, in time constants (see above)
    "rate": 2000,                  # Sa/s
    "harmonic": 1,
    "sinc": True,
    # --- inputs ---
    "input": "sigin",              # "sigin" (via the preamp, amp_sensitivity above) or "currin" (the MFLI's current input)
    "sigin_range": 0.03,           # V
    "sigin_coupling": "ac",        # "ac" or "dc"
    "sigin_differential": False,
    "sigin_50ohm": False,
    "sigin_scaling": 1.0,          # normally 1 (the preamp gain is amp_sensitivity above)
    "currin_range": 1e-5,          # A
    "currin_scaling": 1.0,
    # --- outputs ---
    "sigout_range": 10.0,          # V
    "sigout_differential": False,
    "sigout_50ohm": False,
    # --- grounding (set once for the whole run: can't be changed per measurement) ---
    # Float BOTH input shields (they are linked inside the MFLI), e.g. to break a ground loop. Only if the
    # shields stay within +/-1 V of ground and the device is already connected (connect in grounded mode
    # first). Set back to False BEFORE disconnecting the device.
    "float_inputs": False,
}

lockin_presets = {
    "current": {"frequency": 0, "time_constant": 0.1, "order": 4, "settle": 10},     # DC current: 99% settled
    "dIdV":    {"frequency": 79.0, "time_constant": 0.5, "order": 8, "settle": 16},  # lock-in dI/dV: 99% settled
}


# ============================== PULSES (AWG) ==============================
# Pulse shapes by name, in volts AT THE GATE (on top of V_g) and seconds; each repeats continuously.
# All the shapes and settings: pulses/shapes.py. See one before using it:   python preview_pulse.py elzerman
# dc_shift=True: the gate sees the levels as written (its auxout is moved by the pulse's average); without
# it the pulse arrives centred on V_g, as the bias tee lets no average through.
# A measurement plays one with pulse="name" (any sweep; only during that measurement): see the queue examples.
pulses = {
    "square":   TwoLevel(low=0.0, high=5e-3, t_low=50e-6, t_high=50e-6, sample_rate=100e6),
    "elzerman": ThreeLevel(empty=(0.0, 1e-3), load=(8e-3, 2e-3), read=(4e-3, 1e-3),
                           marker_on="read", marker_lead=10e-6, dc_shift=True, sample_rate=100e6),
    "ramped":   Levels(steps=[("up", "ramp", 0.0, 5e-3, 20e-6), ("top", 5e-3, 200e-6),
                              ("down", "ramp", 5e-3, 0.0, 20e-6), ("rest", 0.0, 200e-6)], sample_rate=100e6),
    "sine":     FGen(shape="sine", frequency=100e3, vpp=2e-3),     # the AWG's function generator
}


# ============================== THE QUEUE ==============================
# The measurements to run, in order. Copy examples from below. Values: V_sd in volts AT THE DEVICE, V_g in
# volts at the gate's auxout, field_z in tesla. Two axes are [outer, inner].
unattended = False     # True: once started, no question waits for the keyboard (safe answers, logged)
# Unattended only: answers YOU choose now for questions that may come up while nobody is there. Anything not
# listed gets its safe answer, which stops the queue. E.g. {"gate_outside_limits": "r"}: if a gate is found
# outside its limits, ramp it to the nearest limit (only ever with the bias at 0). Question ids: core/ask.py.
unattended_answers = {}

queue = [
    Sweep(name="IV_sweep",
          axes=[Axis(control="V_sd", values=symmetric_sweep(8e-3, 3e-3, 40e-6, 100e-6))],   # +/-8 mV; 40 uV steps within +/-3 mV
          hold={"V_g": 2.35},
          end={"V_g": 2.5}),
]

# ---------------------------------------------------------------- examples to copy into the queue
#
# IV sweep (bias swept at a fixed gate), there and back:
#     Sweep(name="IV_sweep", axes=[Axis(control="V_sd", values=lin(-8e-3, 8e-3, 81), hysteretic=True)],
#           hold={"V_g": 2.35}, end={"V_g": 2.5}),
#
# Gate trace (gate swept at a fixed bias):
#     Sweep(name="gate_trace", axes=[Axis(control="V_g", values=lin(2.8, 2.9, 2001))],
#           hold={"V_sd": 5e-6}, end={"V_g": 2.8}),
#
# Charge stability: for each gate value (outer), sweep the bias (inner). zigzag=True sweeps every other line
# backwards (faster; hysteresis shows as stripes). plot_x: the control plottr shows on the x axis (gate, the SET convention).
#     Sweep(name="charge_stability",
#           axes=[Axis(control="V_g", values=lin(2.80, 2.90, 201)),
#                 Axis(control="V_sd", values=lin(-1.2e-3, 0.8e-3, 21), zigzag=False)],
#           end={"V_g": 0}, plot_x="V_g", lockin="dIdV"),
#
# Current map, then a dI/dV map of the same region (different lock-in settings):
#     Sweep(name="current_map", axes=[...as above...], end={"V_g": 0}, plot_x="V_g", lockin="current"),
#     Sweep(name="dIdV_map",    axes=[...as above...], end={"V_g": 0}, plot_x="V_g", lockin="dIdV"),
#
# A loop: one dI/dV map per excitation amplitude (three measurements, three datasets; the value is in the name):
#     *[Sweep(name=f"dIdV_map_{a * 1e6:g}uV",
#             axes=[Axis(control="V_g", values=lin(2.80, 2.90, 201)), Axis(control="V_sd", values=lin(-1.2e-3, 0.8e-3, 21))],
#             end={"V_g": 0}, plot_x="V_g", lockin={"preset": "dIdV", "amplitude": a})
#       for a in (10e-6, 20e-6, 50e-6)],
#
# Gate traces at a series of fields (the magnet: outer axis only). pause: s after every field step (fridge
# heating); first_wait: extra s after the ramp to the first field. The field only goes to its end value if
# the run completes; otherwise the magnet is held where it is.
#     Sweep(name="gate_trace_vs_field",
#           axes=[Axis(control="field_z", values=lin(-0.1, 0.1, 401), pause=5, first_wait=0),
#                 Axis(control="V_g", values=lin(2.8, 2.9, 2001))],
#           hold={"V_sd": 5e-6}, end={"V_g": 2.8, "field_z": 0.0}, plot_x="V_g"),
#
# PULSES: any measurement can play a pulse from `pulses` (above) on the gate, only during that measurement.
# Look at it first:  python preview_pulse.py square.  The pre-flight checks the gate limits with the pulse on.
#
# Calibrating the line: a square of height dV splits a Coulomb peak into two peaks dV apart in V_g. That
# measures the pulse AT THE GATE (attenuation and the open end's x2), with no lever arm involved.
#     Sweep(name="peak_split", axes=[Axis(control="V_g", values=lin(2.30, 2.40, 401))],
#           hold={"V_sd": 50e-6}, end={"V_g": 2.30}, pulse="square"),
#
# An IV sweep with the pulse on:
#     Sweep(name="IV_pulsed", axes=[Axis(control="V_sd", values=lin(-2e-3, 2e-3, 201))],
#           hold={"V_g": 2.35}, end={"V_g": 2.35}, pulse="square"),
#
# A charge stability map with the pulse on (with a square, the diamonds appear twice, dV apart in V_g):
#     Sweep(name="charge_stability_pulsed",
#           axes=[Axis(control="V_g", values=lin(2.80, 2.90, 201)),
#                 Axis(control="V_sd", values=lin(-1.2e-3, 0.8e-3, 21))],
#           end={"V_g": 0}, plot_x="V_g", lockin="dIdV", pulse="square"),
#
# Sweeping a pulse's settings: an axis on pulse.<setting>, with the names written in the pulse (high, t_high,
# read.level, frequency...: pulses/settings.py). At each new value the pulse is replaced while it plays; on an
# inner axis that means an upload at every point (about 0.1-0.6 s). To see one value first:
#   python preview_pulse.py square --set high=8e-3
#
# The split against the pulse height (outer), across a Coulomb peak (inner): the peaks move apart linearly.
#     Sweep(name="split_vs_height",
#           axes=[Axis(control="pulse.high", values=lin(0, 10e-3, 11)),
#                 Axis(control="V_g", values=lin(2.30, 2.40, 401))],
#           hold={"V_sd": 50e-6}, end={"V_g": 2.30}, pulse="square", plot_x="V_g"),
#
# The line's gain against frequency: a function-generator sine at each frequency (outer). The two maxima stay
# vpp apart wherever the line is as described in awg_lines.
#     Sweep(name="line_gain",
#           axes=[Axis(control="pulse.frequency", values=log(100e3, 10e6, 9)),
#                 Axis(control="V_g", values=lin(2.30, 2.40, 401))],
#           hold={"V_sd": 50e-6}, end={"V_g": 2.30}, pulse="sine", plot_x="V_g"),


# =======================
#     Execution block
# =======================

if __name__ == "__main__":
    from qcodes.dataset import initialise_or_create_database_at, load_or_create_experiment

    from config.settings import magnet_settings, resolve_settings
    from config.user_config import UserConfig
    from config.wiring import resolve_wiring
    from core.safety import UserAbort
    from core.setup_station import initialise_station
    from engine.confirmation import ask_to_start, confirmation_text
    from engine.preflight import format_preflight, preflight_queue
    from engine.queue import run_queue
    from core import ask
    from core.logs import setup_logging

    log_file = setup_logging(database_path, show_debug=show_debug, keep_logs_days=keep_logs_days)
    if not queue:
        logging.info("The queue is empty: add measurements to `queue` in main.py.")
        sys.exit(0)

    # 1. Everything written above is checked BEFORE any instrument is connected
    try:
        active_wiring = resolve_wiring(wiring, dividers, amp_sensitivity)
        settings = resolve_settings([sweep.lockin for sweep in queue], lockin=lockin,
                                    lockin_presets=lockin_presets)
        magnet = magnet_settings(magnet_setup)
        ask.check_answers(unattended_answers)
    except ValueError as e:
        logging.error(str(e))
        sys.exit(1)
    configs = [UserConfig(mfli=s.config, mips=magnet) for s in settings]
    reports = preflight_queue(queue, wiring=active_wiring, config=configs, voltage_steps=voltage_steps,
                              device_limits=device_limits, pulses=pulses, awg_lines=awg_lines)
    if not all(report.ok for report in reports):
        print("\n" + format_preflight(reports))
        sys.exit(1)

    # 2. Connect only what the queue needs, and check the cables match the WIRING (before any setting changes)
    instruments = sorted(set().union(*(report.instruments for report in reports)))
    station = initialise_station(required_instruments=instruments)
    initialise_or_create_database_at(database_path)
    exp = load_or_create_experiment(experiment_name=experiment_name, sample_name=sample_name)

    from measurements.instrument_helpers.rewiring import check_wiring
    try:
        check_wiring(station.mfli, active_wiring, voltage_steps)
    except (UserAbort, KeyboardInterrupt) as e:
        logging.info(f"Stopped before any measurement ({e or 'Ctrl+C'}). Check the MFLI outputs before touching any cables.")
        sys.exit(1)

    start = {}
    if active_wiring.V_g is not None:
        start["V_g"] = float(station.mfli.auxouts[active_wiring.V_g.aux_index].offset())
    if "mips" in instruments:
        from core.setup_mips import apply_mips_config
        apply_mips_config(station, UserConfig(mips=magnet))
        # OPTIONAL HEATER CHECK (read-only, best effort; see check_switch_heater in instrument_helpers/mips.py).
        # To remove it, delete the next three lines.
        from measurements.instrument_helpers.mips import check_switch_heater
        if not check_switch_heater(station.mips.GRPZ):
            logging.info("Stopped: nothing has been changed."); sys.exit(0)
        start["field_z"] = float(station.mips.GRPZ.field())

    # 3. The confirmation screen, with the durations from where the gate (and field) are now
    reports = preflight_queue(queue, wiring=active_wiring, config=configs, voltage_steps=voltage_steps,
                              device_limits=device_limits, start=start, pulses=pulses, awg_lines=awg_lines)
    screen = confirmation_text(wiring=active_wiring, magnet=magnet,
                               names=[sweep.dataset_name() for sweep in queue], settings=settings, reports=reports,
                               unattended=unattended, unattended_answers=unattended_answers)
    if not ask_to_start(screen):
        logging.info("Stopped: nothing has been changed.")
        sys.exit(0)

    # 4. Run the queue. Ctrl+C or any error: the running measurement makes everything safe, the rest are skipped.
    try:
        run_queue(station, exp, queue, settings, wiring=active_wiring, magnet=magnet, voltage_steps=voltage_steps,
                  device_limits=device_limits, extra_metadata=extra_metadata, unattended=unattended,
                  answers=unattended_answers, log_file=log_file, pulses=pulses, awg_lines=awg_lines)
    except KeyboardInterrupt:
        logging.info("Queue stopped by Ctrl+C: the remaining measurements were skipped.")
        sys.exit(1)
    except UserAbort as e:
        logging.info(f"Queue stopped ({e}): the remaining measurements were skipped.")
        sys.exit(1)
    finally:
        if lockin.get("float_inputs"):
            logging.warning("The MFLI signal inputs (sigin AND currin) are FLOATING. "
                            "Set them back to grounded BEFORE disconnecting the device.")
