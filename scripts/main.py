"""
Main script for electrical transport measurements: write what to measure in the QUEUE below, then run it.
    QMUL, Joseph Owen, 2026

Everything is set in this file (there are no start-up prompts). When run, it:
  1. checks every queued measurement (limits, settings, durations) before connecting anything;
  2. connects only the instruments needed, checks the cables match the WIRING, and shows ONE
     confirmation screen: press Enter to start;
  3. runs the measurements in order, each with its own lock-in settings. Ctrl+C stops the whole queue, after
     the running measurement has returned everything to a safe state. So does any error, unless the queue is
     unattended: then it goes on with the next measurement, if everything was left safe.

How to use all this: README.md and docs/ (one folder up).
"""

import logging
import sys

import numpy as np

from core.utils import lin, log, symmetric_sweep
from engine.acquire import Demod, Temperature
from engine.sweep import At, Axis, Sweep
from pulses.shapes import FGen, Levels, ThreeLevel, TwoLevel


# ============================== DATA ==============================
# The QCoDeS database the data goes into (created if it doesn't exist; its folder must exist). SET THIS before the
# first run, e.g. r"C:\Users\<you>\Documents\<project>\measurements.db". Empty: main.py stops and asks for it.
# Keep a live database OFF OneDrive (or any synced folder): syncing a database while it is written can corrupt it.
database_path = r""

# Every run also writes a full log file into a folder next to the database ("<database name>_logs").
show_debug = False      # True: the full detail on screen too, incl. every instrument command (only for debugging)
keep_logs_days = 180    # log files older than this are deleted when a run starts (None: keep them all)

wafer_name = "wafer1"
chip_name = "chip1"
device_name = "A1"
sample_name = f"{wafer_name}_{chip_name}_{device_name}"

# The most general description of the experiment; each measurement's own name is set in the queue.
experiment_name = "test_experiment"

extra_metadata = {
    # Fill this in as needed. Recorded AUTOMATICALLY, so don't add them here: sweep ranges and points, end
    # values, ramp steps, every lock-in setting, the wiring and dividers, field_at_start (read from the iPS,
    # ONLY when the measurement uses the magnet), and the fridge's temperature (with read_fridge = True).
    "field": None,   # T. Field set by hand on the iPS (e.g. for an IV at constant field): type the number, e.g. 0.5.
                     # Leave None if there's no field: then nothing is stored (an empty cell when filtering).
    "notes": "",     # anything worth knowing later, e.g. "gate excitation: 25 kHz triangle, 100 mVpp"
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
    "T_mc": (0.0, 1.5),            # K: mixing chamber setpoints. Never above 1.5 K, whatever is written here
    "P_mc": (0.0, 1e-4),           # W: mixing chamber heater power, when set directly. SET FOR YOUR FRIDGE
}

# The fridge (Proteox), through decs_visa (set it up first: docs/lab_pc_environment.md, then
# python proteox_check.py). True: connected at the start if it can be (never required), and its mixing chamber
# temperature goes in every run's metadata. While it is connected, decs_visa holds control of DECS, so the DECS
# GUI can't take control until the queue ends. It is connected anyway if a measurement acquires Temperature(...),
# or sets T_mc or P_mc.
read_fridge = False

# Setting the mixing chamber in a measurement (T_mc, a setpoint; P_mc, a heater power: docs/running_measurements.md).
# After each new T_mc, the measurement waits until T_mc stays within the tolerance for stable_for s; if that
# takes longer than timeout s, a question (temperature_not_stable: w wait on / g go on / a stop). After each new
# P_mc, it waits power_wait s. A measurement can change any of these: temperature_settle={"stable_for": 60}.
temperature_settle = {
    "tolerance_percent": 2.0,      # % of the setpoint...
    "tolerance_K": 0.5e-3,         # ...or this many K, whichever is larger
    "stable_for": 60,              # s within the tolerance, in a row (counted once it is within it)
    "timeout": 3600,               # s
    "power_wait": 300,             # s after each change of P_mc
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
    "frequency": 229.0,            # Hz; 0 = DC (the lock-in then measures the current directly)
    "amplitude": 30e-6,            # V peak AT THE DEVICE (lock-in only; the divider is applied for you)
    "time_constant": 0.1,          # s. Lock-in: TC >> 1/frequency. DC: the smallest TC giving a stable signal.
                                   # (A very noisy signal, slowly: e.g. 0.5 s with order 8, settle 16.)
    "order": 4,                    # filter order, 1-8
    "settle": 10,                  # wait per point, in time constants (see above): 99% settled at order 4
    "rate": 2000,                  # Sa/s
    "harmonic": 1,
    "sinc": False,                 # the sinc filter: for lock-in frequencies below ~100 Hz with a short time constant
    # --- inputs ---
    "input": "sigin",              # "sigin" (via the preamp, amp_sensitivity above) or "currin" (the MFLI's current input)
    "sigin_range": 0.03,           # V
    "sigin_coupling": "dc",        # "dc", or "ac": a high-pass of a few Hz (more dynamic range for a lock-in signal;
                                   # it blocks a DC measurement)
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
    "dIdV":    {"frequency": 229.0, "time_constant": 0.1, "order": 4, "settle": 10},  # lock-in dI/dV: 99% settled
}


# ============================== PULSES (AWG) ==============================
# Pulse shapes by name, in volts AT THE GATE (on top of V_g) and seconds; each repeats continuously.
# All the shapes and settings: pulses/shapes.py. See one before using it:   python preview_pulse.py elzerman
# dc_shift=True: the gate sees the levels as written (its auxout is moved by the pulse's average); without
# it the pulse arrives centred on V_g, as the bias tee lets no average through.
# A measurement plays one with pulse="name" (any sweep; only during that measurement): see the queue examples.
# The AWG plays at a fixed 2.5 GSa/s (a sample every 0.4 ns; 1 ms of pulse = 2.5 million samples).
pulses = {
    "square":   TwoLevel(low=0.0, high=5e-3, t_low=50e-6, t_high=50e-6),
    "elzerman": ThreeLevel(empty=(0.0, 1e-3), load=(8e-3, 2e-3), read=(4e-3, 1e-3),
                           marker_on="read", marker_lead=10e-6, dc_shift=True),
    "ramped":   Levels(steps=[("up", "ramp", 0.0, 5e-3, 20e-6), ("top", 5e-3, 200e-6),
                              ("down", "ramp", 5e-3, 0.0, 20e-6), ("rest", 0.0, 200e-6)]),
    "sine":     FGen(shape="sine", frequency=100e3, vpp=2e-3),     # the AWG's function generator
}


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

if __name__ == "__main__":
    from qcodes.dataset import initialise_or_create_database_at, load_or_create_experiment

    from config.settings import magnet_settings, resolve_settings
    from config.user_config import UserConfig
    from config.wiring import resolve_wiring
    from core.fridge import connect_fridge
    from core.reconnect import Reconnector
    from core.safety import UserAbort
    from core.setup_station import initialise_station
    from engine.confirmation import ask_to_start, confirmation_text
    from engine.preflight import format_preflight, preflight_queue
    from engine.queue import run_queue
    from engine.sweep import acquire_in_every
    from core import ask
    from core.logs import setup_logging

    if not database_path.strip():
        print("Set database_path at the top of main.py (where the data goes) before the first run.")
        sys.exit(1)
    log_file = setup_logging(database_path, show_debug=show_debug, keep_logs_days=keep_logs_days)
    if not queue:
        logging.info("The queue is empty: add measurements to `queue` in main.py.")
        sys.exit(0)

    # 1. Everything written above is checked BEFORE any instrument is connected
    try:
        queue = acquire_in_every(queue, acquire_always)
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
                              device_limits=device_limits, pulses=pulses, awg_lines=awg_lines,
                              temperature_settle=temperature_settle)
    if not all(report.ok for report in reports):
        print("\n" + format_preflight(reports))
        sys.exit(1)

    # 2. Connect only what the queue needs, and check the cables match the WIRING (before any setting changes)
    instruments = sorted(set().union(*(report.instruments for report in reports)))
    station = initialise_station(required_instruments=[name for name in instruments if name != "proteox"])
    initialise_or_create_database_at(database_path)
    exp = load_or_create_experiment(experiment_name=experiment_name, sample_name=sample_name)

    if "mfli" in instruments:
        from measurements.instrument_helpers.rewiring import check_wiring
        try:
            check_wiring(station.mfli, active_wiring, voltage_steps)
        except (UserAbort, KeyboardInterrupt) as e:
            logging.info(f"Stopped before any measurement ({e or 'Ctrl+C'}). Check the MFLI outputs before touching any cables.")
            sys.exit(1)

    # The AWG: an output already on would pulse its gate in EVERY measurement, so it is checked now, whenever
    # awg_lines connects it to a gate (even if no measurement uses it; taken to be off if it can't be reached)
    from pulses.player import check_awg_at_start
    try:
        check_awg_at_start(station, awg_lines)
    except (UserAbort, KeyboardInterrupt) as e:
        logging.info(f"Stopped before any measurement ({e or 'Ctrl+C'}). Nothing else has been changed.")
        sys.exit(1)

    # The fridge: needed if a measurement acquires its temperature or sets it; otherwise only if read_fridge
    # (never required)
    fridge = None
    if "proteox" in instruments or read_fridge:
        fridge = connect_fridge(station)
        if fridge is None and "proteox" in instruments:
            setting = [s.name for s in queue if s.fridge_control() is not None]
            reply = ask.choose("fridge_unavailable", "A measurement in the queue uses the fridge, but the Proteox "
                               "can't be connected (the reason is just above). Without it, its temperature is saved "
                               "as NaN at every point" + (f", and the measurements that set it ({', '.join(setting)}) "
                                                          f"stop before anything moves" if setting else "") + ".",
                               options=("g", "q"), prompt="Type g to go on without it, or q to quit: ", safe="q")
            if reply == "q":
                logging.info("Stopped: nothing has been changed.")
                sys.exit(0)

    start = {}
    if "mfli" in instruments and active_wiring.V_g is not None:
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
                              device_limits=device_limits, start=start, pulses=pulses, awg_lines=awg_lines,
                              temperature_settle=temperature_settle)
    screen = confirmation_text(wiring=active_wiring, magnet=magnet,
                               names=[sweep.dataset_name() for sweep in queue], settings=settings, reports=reports,
                               unattended=unattended, unattended_answers=unattended_answers,
                               fridge=(fridge.status() if fridge is not None else
                                       "not connected" if ("proteox" in instruments or read_fridge) else None))
    if not ask_to_start(screen):
        logging.info("Stopped: nothing has been changed.")
        sys.exit(0)

    # 4. Run the queue. Ctrl+C (or, attended, any error): the running measurement makes everything safe, the rest
    #    are skipped. Unattended, the queue goes on after a measurement that stopped, if everything was left safe.
    #    An instrument that stops answering is tried again for 3 minutes, then connected again (core/reconnect.py).
    try:
        run_queue(station, exp, queue, settings, wiring=active_wiring, magnet=magnet, voltage_steps=voltage_steps,
                  device_limits=device_limits, extra_metadata=extra_metadata, unattended=unattended,
                  answers=unattended_answers, log_file=log_file, pulses=pulses, awg_lines=awg_lines, fridge=fridge,
                  reconnector=Reconnector(station), temperature_settle=temperature_settle)
    except KeyboardInterrupt:
        logging.info("Queue stopped by Ctrl+C: the remaining measurements were skipped.")
        sys.exit(1)
    except UserAbort as e:
        logging.info(f"Queue stopped ({e}): the remaining measurements were skipped.")
        sys.exit(1)
    finally:
        if fridge is not None:
            fridge.close()
        if lockin.get("float_inputs"):
            logging.warning("The MFLI signal inputs (sigin AND currin) are FLOATING. "
                            "Set them back to grounded BEFORE disconnecting the device.")
