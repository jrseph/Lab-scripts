"""
THE ORIGINAL main.py, kept unchanged as a fallback (start-up prompts, config/last_config.yaml, and the
original measurement scripts in measurements/). The new main.py runs a queue through the sweep engine.
Delete this file once the engine has been checked on hardware.

Main script for running electrical transport measurements.
    QMUL, Joseph Owen, 2026

See README.md and docs/ (one folder up) for how to use the scripts.
"""

# TODO: implement magnetic control, first measurement to be gate sweep as function of field
# TODO: allow user to choose primary sweep axis for charge stability

import sys
import time
import yaml
import logging
import numpy as np

from qcodes.dataset import initialise_or_create_database_at, load_or_create_experiment

from core.utils import lin, log, symmetric_sweep
from config.user_config import build_config
from core.setup_station import initialise_station
from core.safety import UserAbort
from config.wiring import resolve_wiring

required_instruments = set()


# =============================================================
#     User selection here, uncomment measurements as needed    
# =============================================================

# Set logging level and format
logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(levelname)s - %(message)s')

database_path = r"C:\Users\<lab user>\Documents\2026_07 graphene quantum dots\fridge round 2\2026_11_03 Temp dependence with voltage divider\meas_MATRIX.db"

wafer_name = "wafer_1"
chip_name = "CS2_TL_TR"
device_name = "GQD_V13"
sample_name = f"{wafer_name}_{chip_name}_{device_name}"

# The experiment name should cover the most general description of the experiment,
# the measurement name is set in the individual measurement scripts (e.g. "IV_trace", "charge_stability").
experiment_name = "October_2026_CBT"

# ============================== WIRING ==============================
# What each MFLI output is connected to RIGHT NOW. Change this when you re-cable.
# Presets (and how to add your own) are in config/wiring_presets.py.
wiring = "standard"                 # sigout = V_sd (DC offset + AC excitation); aux0 = V_g
# wiring = "aux_dc_external"        # aux0 = V_sd DC + divided sigout = AC, summed externally; aux1 = V_g
# wiring = "aux_dc_add"             # aux0 cabled into Aux In 1, added onto the sigout by the MFLI; aux1 = V_g
# wiring = {"V_sd": "sigout", "V_ac": "sigout", "V_g": "aux1"}   # ...or write the roles out yourself

# Divider on each output that carries V_sd or V_ac: V at the output / V at the device (1 = no divider).
# Required for those outputs, so a missing divider can never silently put the wrong voltage on the device.
# For external summing, give each path's EFFECTIVE ratio through the summing box, e.g. {"sigout": 1e5, "aux0": 2}
# ("aux_dc_add" needs only the sigout's: the added DC leaves through the sigout and its divider).
dividers = {"sigout": 1000}

# Current preamp on the signal input (e.g. SR570): its sensitivity in A/V. Change this whenever you change
# the preamp gain. (Only used when the lock-in reads sigin; with currin the MFLI measures the current itself.)
amp_sensitivity = 1e-7

# For large voltage changes, we pause between successive steps.
voltage_steps = {
    "gate_increment": 50e-3,  # V at the gate's auxout
    "gate_pause": 50e-3,      # s
    "bias_increment": 1e-3,   # V AT DEVICE (= 1 V steps at the sigout with a 1000:1 divider)
    "bias_pause": 50e-3,      # s
}

# Device safety limits. Before anything moves, every gate value a measurement will visit (including its
# end value) is checked against these, and a gate that is already outside them must be dealt with first.
device_limits = {
    "V_g": (-6.0, 6.0),   # V at the gate's auxout. SET FOR YOUR DEVICE, e.g. dielectric breaks down ~8 V -> 6 V
}

extra_metadata = {
    # Fill this in as needed. Recorded AUTOMATICALLY by the measurement scripts, so don't add them here:
    #   sweep ranges and points, end values, ramp steps, lock-in settings, the full instrument config,
    #   the wiring and dividers, and field_at_start (read from the iPS, ONLY when the measurement uses the magnet).
    "temperature": "12.5mK",
    "field": None,   # T. Field set by hand on the iPS (e.g. for an IV at constant field): type the number, e.g. 0.5.
                     # Leave None if there's no field: then nothing is stored (an empty cell when filtering).
    "notes": "Gate excitation: 25kHz, triangle, 100mVpp",
    # We can also add sample info here for SQL filtering later
    "wafer": wafer_name if wafer_name else "unknown",
    "chip": chip_name if chip_name else "unknown",
    "device": device_name if device_name else "unknown",
}




# Comment/uncomment each block to select which measurements to run.

# ======================================================================
# Common electrical transport measurements, using MFLI lock-in amplifier
# ======================================================================


# # -------- Simple IV sweep --------
from measurements.IV_sweep import run as __run_iv_sweep__
required_instruments.update(["mfli"])
def run_iv_sweep(station, exp, config):
    
    # Bias values are in volts AT THE DEVICE (the divider from `dividers` above is applied automatically)
    # bias_array = lin(-8e-3, +8e-3, 81)  # V at device, array
    bias_array = symmetric_sweep(8e-3, 3e-3, 40e-6, 100e-6)  # +/-8 mV; 40 uV steps within +/-3 mV, 100 uV steps beyond

    gate_value_Dirac = 2.85
    gate_value_away = 2.35

    gate_value = gate_value_away  # V, single value
    end_gate_value = 2.5  # V, single value <-- to be held constant after the sweep
    hysteretic=False
    __run_iv_sweep__(station, exp, bias_array, gate_value, end_gate_value, hysteretic=hysteretic, voltage_steps=voltage_steps, device_limits=device_limits, extra_metadata=extra_metadata, config=config, wiring=active_wiring)

# -------- Gate trace/transfer curve --------
# from measurements.gate_trace import run as __run_gate_trace__
# required_instruments.update(["mfli"])
# def run_gate_trace(station, exp, config):
#     gate_array = lin(2.8, 2.9, 2001)  # V at MFLI auxout, array
#     bias_value = 5e-6  # V AT DEVICE, single value
#     end_gate_value = 2.8  # V, single value <-- to be held constant after the sweep
#     hysteretic=False
#     __run_gate_trace__(station, exp, gate_array, bias_value, end_gate_value, hysteretic=hysteretic, voltage_steps=voltage_steps, device_limits=device_limits, extra_metadata=extra_metadata, config=config, wiring=active_wiring)

# -------- Gate trace: sweep engine version (TRIAL) --------
# The same measurement, written as a short description and run by the new sweep engine (engine/sweep.py).
# It sends the same commands and saves the same data as the block above. To go back, use the block above.
# An IV sweep is the same with the two controls swapped: axes=[Axis(control="V_sd", ...)], hold={"V_g": ...}.
# from engine.sweep import Sweep, Axis, run_sweep
# required_instruments.update(["mfli"])
# def run_gate_trace_engine(station, exp, config):
#     gate_trace = Sweep(
#         name="gate_trace",
#         axes=[Axis(control="V_g", values=lin(2.8, 2.9, 2001), hysteretic=False)],  # V at MFLI auxout, array
#         hold={"V_sd": 5e-6},   # V AT DEVICE, held during the sweep
#         end={"V_g": 2.8},      # V, where the gate is left after the sweep
#     )
#     run_sweep(station, exp, gate_trace, voltage_steps=voltage_steps, device_limits=device_limits, extra_metadata=extra_metadata, config=config, wiring=active_wiring)

# -------- Charge stability diagram --------
# from measurements.charge_stability import run as __run_charge_stability__
# required_instruments.update(["mfli"])
# def run_charge_stability(station, exp, config):
#     bias_array = lin(-1.2e-3, +0.8e-3, 21)  # V AT DEVICE, array (inner loop)
#     gate_array = lin(2.80,    2.90,    201)  # V at MFLI auxout, array (outer loop)
#     end_gate_value = 0  # V, single value <-- to be held constant after the sweep
#     __run_charge_stability__(station, exp, bias_array, gate_array, end_gate_value, voltage_steps=voltage_steps, device_limits=device_limits, extra_metadata=extra_metadata, config=config, wiring=active_wiring)

# -------- Charge stability diagram: sweep engine version (TRIAL) --------
# The same measurement as the block above, as a description run by the sweep engine (engine/sweep.py).
# Two axes are [outer, inner]: swap them to sweep the gate at each bias value instead.
# from engine.sweep import Sweep, Axis, run_sweep
# required_instruments.update(["mfli"])
# def run_charge_stability_engine(station, exp, config):
#     charge_stability = Sweep(
#         name="charge_stability",
#         axes=[Axis(control="V_g", values=lin(2.80, 2.90, 201)),                    # V at MFLI auxout (outer loop)
#               Axis(control="V_sd", values=lin(-1.2e-3, +0.8e-3, 21), zigzag=False)],  # V AT DEVICE (inner loop)
#         end={"V_g": 0},      # V, where the gate is left after the sweep
#         plot_x="V_sd",       # the control plottr shows on the x axis ("V_sd" is how the block above stores it)
#     )
#     # zigzag=True on the inner axis: every other line is swept backwards (faster; hysteresis shows as stripes)
#     run_sweep(station, exp, charge_stability, voltage_steps=voltage_steps, device_limits=device_limits, extra_metadata=extra_metadata, config=config, wiring=active_wiring)

# -------- Charge stability diagram: dond version (TRIAL) --------
# The same measurement through QCoDeS's dond, with a choice of which axis is swept INSIDE the other.
# To go back to the original, use the block above instead (charge_stability.py is unchanged).
# from measurements.charge_stability_dond import run as __run_charge_stability_dond__
# required_instruments.update(["mfli"])
# def run_charge_stability_dond(station, exp, config):
#     bias_array = lin(-1.2e-3, +0.8e-3, 21)  # V AT DEVICE, array
#     gate_array = lin(2.80,    2.90,    201)  # V at MFLI auxout, array
#     end_gate_value = 0  # V, single value <-- to be held constant after the sweep
#     inner_axis = "bias"  # "bias": sweep the bias at each gate value (as above); "gate": sweep the gate at each bias value
#     __run_charge_stability_dond__(station, exp, bias_array, gate_array, end_gate_value, voltage_steps=voltage_steps, device_limits=device_limits, extra_metadata=extra_metadata, config=config, inner_axis=inner_axis, wiring=active_wiring)


# =======================================================================
# Common transport measurements, with MFLI and direct MiPS magnet control
# =======================================================================
# NOTE: The MiPS magnet is not yet fully integrated with the fridge, 
# in the future magnet control will be via oi.DECS WAMP server instead.

# ---------- Gate trace as function of field ----------
# required_instruments.update(["mips", "mfli"])
# from measurements.gate_trace_as_function_of_field import run as __run_gate_trace_as_function_of_field__
# def gate_trace_as_function_of_field(station, exp, config):

#     # Custom field array
#     pass1 = np.linspace(-50e-3, 50e-3, 101) 
#     pass2 = np.linspace(-49.5e-3, 49.5e-3, 101)
#     fields = np.concatenate([pass1, pass2])
#     # Return to B=0 for a reference sweep every 40th point, plus one at the end - check for device drift
#     idx = np.arange(0, fields.size, 40)
#     B_array_custom = np.append(np.insert(fields, idx, 0.0), 0.0).round(7)
#     print(B_array_custom)  # check

#     field_array = B_array_custom #lin(-0.1, 0.1, 401)  # T, array
#     end_field_value = 0.0  # T, single value <-- to be held constant after the sweep
#     # Magnet ramping can cause heating of the MXC plate, so we can add a pause after each field step to allow the system to settle.
#     field_pause = 5  # s
#     field_hysteretic = False
    
#     gate_array = lin(2.8, 2.9, 2001)  # V, array
#     end_gate_value = 2.8  # V, single value <-- to be held constant after the sweep
#     gate_hysteretic = False
    
#     bias_value = 5e-6  # V AT DEVICE, single value

#     __run_gate_trace_as_function_of_field__(station, exp,
#                                             field_array=field_array, end_field_value=end_field_value, field_pause=field_pause, field_hysteretic=field_hysteretic,
#                                             gate_array=gate_array, end_gate_value=end_gate_value, gate_hysteretic=gate_hysteretic,
#                                             bias_value=bias_value, voltage_steps=voltage_steps, device_limits=device_limits,
#                                             extra_metadata=extra_metadata, config=config, wiring=active_wiring)

# ---------- Gate trace as function of field: sweep engine version (TRIAL) ----------
# The same measurement as the block above, as a description run by the sweep engine (engine/sweep.py).
# One difference: the extra wait after the first field ramp is set here (first_wait), not asked for at the keyboard.
# required_instruments.update(["mips", "mfli"])
# from engine.sweep import Sweep, Axis, run_sweep
# def gate_trace_vs_field_engine(station, exp, config):
#     sweep = Sweep(
#         name="gate_trace_vs_field",
#         axes=[Axis(control="field_z", values=lin(-0.1, 0.1, 401),  # T (outer loop)
#                    pause=5,          # s, wait after every field step (heating of the MXC plate)
#                    first_wait=0,     # s, extra wait after the ramp to the first field value
#                    hysteretic=False),
#               Axis(control="V_g", values=lin(2.8, 2.9, 2001), hysteretic=False)],  # V at MFLI auxout (inner loop)
#         hold={"V_sd": 5e-6},                  # V AT DEVICE, held during the sweep
#         end={"V_g": 2.8, "field_z": 0.0},     # where the gate (V) and the field (T) are left after the sweep
#         plot_x="field_z",                     # the control plottr shows on the x axis (as the block above stores it)
#     )
#     run_sweep(station, exp, sweep, voltage_steps=voltage_steps, device_limits=device_limits, extra_metadata=extra_metadata, config=config, wiring=active_wiring)




# =======================
#     Execution block
# =======================

if __name__ == "__main__":

    if not required_instruments:
        print("\n[INFO] No measurements selected. Please uncomment the relevant lines in main.py to select a measurement.")
        exit()
    
    req_inst = [inst.lower() for inst in required_instruments]
    print(f"\n[INFO] Required instruments: {req_inst}")

    # Check the wiring FIRST, before any prompts or instruments: anything inconsistent stops here
    try:
        active_wiring = resolve_wiring(wiring, dividers, amp_sensitivity)
    except ValueError as e:
        print(f"\n[ERROR] Problem with the WIRING section of main.py: {e}")
        sys.exit(1)
    print(f"[INFO] Wiring: {active_wiring.describe()}")

    # Build the configuration interactively, only prompting for required instruments
    config = build_config(required_instruments=required_instruments, wiring=active_wiring)
    if config.mfli is not None and "mfli" in req_inst and config.mfli.demod.input_type == "sigin" \
            and active_wiring.amp_sensitivity is None:
        print("\n[ERROR] The lock-in reads the signal input (sigin): set `amp_sensitivity` (the current preamp's "
              "sensitivity, A/V) in the WIRING section of main.py.")
        sys.exit(1)

    # Set up QCoDeS objects, initialise instruments and apply configuration
    station = initialise_station(required_instruments=req_inst)
    initialise_or_create_database_at(database_path)
    exp = load_or_create_experiment(
        experiment_name = experiment_name,
        sample_name=sample_name
    )

    # Check the cables match the wiring above, BEFORE any MFLI setting is changed. If the wiring changed
    # since it was last confirmed on this PC, the outputs involved are made safe and you re-cable.
    if "mfli" in req_inst:
        from measurements.instrument_helpers.rewiring import check_wiring
        try:
            check_wiring(station.mfli, active_wiring, voltage_steps)
        except (UserAbort, KeyboardInterrupt) as e:
            print(f"\n[INFO] Run aborted before any measurement ({e or 'Ctrl+C'}). "
                  f"Check the MFLI outputs before touching any cables.")
            sys.exit(1)

    # Apply the lock-in configuration if the MFLI is required
    if "mfli" in req_inst:
        from core.setup_mfli import apply_lockin_config
        apply_lockin_config(station, config, active_wiring)
    
    if "mips" in req_inst:
        from core.setup_mips import apply_mips_config
        apply_mips_config(station, config)

        # OPTIONAL HEATER CHECK (read-only, best effort; see check_switch_heater in instrument_helpers/mips.py).
        # To remove it, delete the next three lines.
        from measurements.instrument_helpers.mips import check_switch_heater
        if not check_switch_heater(station.mips.GRPZ):
            print("\n[INFO] Aborting."); exit()

        _continue = input("\n[INFO] Please ensure the magnet is in a safe state before proceeding"\
                          "\nIf the magnet is to be ramped, the heater needs to be on and the switch needs to be in a stable state."\
                          "\nPress Enter to continue, or Ctrl+C to abort.")
        _confirm = input("\nConfirm? (y/n): ")
        if _confirm.lower() != "y":
            print("\n[INFO] Aborting.")
            exit()

    # Selectively run the chosen measurements.
    # Ctrl+C: the running measurement returns its instruments to a safe state, then EVERYTHING stops
    # (remaining measurements are skipped). Errors also stop everything (shown with a traceback).
    try:
        if "run_iv_sweep" in locals():
            run_iv_sweep(station, exp, config)
        if "run_gate_trace" in locals():
            run_gate_trace(station, exp, config)
        if "run_gate_trace_engine" in locals():
            run_gate_trace_engine(station, exp, config)
        if "run_charge_stability" in locals():
            run_charge_stability(station, exp, config)
        if "run_charge_stability_engine" in locals():
            run_charge_stability_engine(station, exp, config)
        if "run_charge_stability_dond" in locals():
            run_charge_stability_dond(station, exp, config)
        if "gate_trace_as_function_of_field" in locals():
            gate_trace_as_function_of_field(station, exp, config)
        if "gate_trace_vs_field_engine" in locals():
            gate_trace_vs_field_engine(station, exp, config)
    except KeyboardInterrupt:
        print("\n[INFO] Run aborted by user (Ctrl+C): remaining measurements skipped.")
        sys.exit(1)
    except UserAbort as e:
        print(f"\n[INFO] Run aborted by user ({e}): remaining measurements skipped.")
        sys.exit(1)
    finally:
        # Printed whether the run completed, was stopped, or failed
        if "mfli" in req_inst and config.mfli is not None and config.mfli.inputs_float:
            print("\n[REMINDER] The MFLI signal inputs (sigin AND currin) are FLOATING. "
                  "Set them back to grounded BEFORE disconnecting the device.")
    