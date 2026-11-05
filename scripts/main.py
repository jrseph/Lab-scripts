"""
Main script for running electrical transport measurements.
    QMUL, Joseph Owen, 2026

See readme.md for script 
"""

# TODO: implement magnetic control, first measurement to be gate sweep as function of field
# TODO: allow user to choose primary sweep axis for charge stability

import time
import yaml
import logging
import numpy as np

from qcodes.dataset import initialise_or_create_database_at, load_or_create_experiment

from core.utils import lin, log
from config.user_config import build_config
from core.setup_station import initialise_station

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

# For large voltage changes, we pause between successive steps.
voltage_steps = {
    "gate_increment": 50e-3,  # V
    "gate_pause": 50e-3,      # s
    "bias_increment": 100e-3,   # V
    "bias_pause": 50e-3,      # s
}

extra_metadata = {
    # Fill this in as needed, note timestamp and basic parameters
    # are already added by the measurement scripts
    "temperature": "12.5mK",
    "field": "None",
    "voltage_divider": "1000:1",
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


# Put into functions!!!
# def piecewise_sweep(edges, steps):
#     segs = []
#     for a, b, dv in zip(edges[:-1], edges[1:], steps):
#         n = max(1, int(np.ceil(abs(b-a) / dv - 1e-9)))
#         seg = np.linspace(a, b, n+1)
#         segs.append(seg if not segs else seg[1:])
#     return np.concatenate(segs)

def walk(start, edges, steps):
    pts = [np.array([start])]
    v = start
    for edge, dv in zip(edges, steps):
        n = int(np.floor(abs(edge - v) / dv + 1e-9))
        seg = v + np.sign(edge - v) * dv * np.arange(1, n+1)
        pts.append(seg)
        if n:
            v = seg[-1]
    return np.concatenate(pts)

def symmetric_sweep(v_max, v_inner, dv_inner, dv_outer, centre=0.0):
    up = walk(centre, [centre + v_inner, centre + v_max], [dv_inner, dv_outer])
    down = walk(centre, [centre - v_inner, centre - v_max], [dv_inner, dv_outer])
    return np.round(np.concatenate([down[:0:-1], up]), 12)


# # -------- Simple IV sweep --------
from measurements.IV_sweep import run as __run_iv_sweep__
required_instruments.update(["mfli"])
def run_iv_sweep(station, exp, config):
    
    # bias_array = lin(-8, +8, 81)  # V, array
    bias_array = symmetric_sweep(8, 3, 40e-3, 100e-3)

    gate_value_Dirac = 2.85
    gate_value_away = 2.35

    gate_value = gate_value_away  # V, single value
    end_gate_value = 2.5  # V, single value <-- to be held constant after the sweep
    hysteretic=False
    __run_iv_sweep__(station, exp, bias_array, gate_value, end_gate_value, hysteretic=hysteretic, voltage_steps=voltage_steps, extra_metadata=extra_metadata, config=config)

# -------- Gate trace/transfer curve --------
# from measurements.gate_trace import run as __run_gate_trace__
# required_instruments.update(["mfli"])
# def run_gate_trace(station, exp, config):
#     gate_array = lin(2.8, 2.9, 2001)  # V, array
#     bias_value = 5e-6  # V, single value
#     end_gate_value = 2.8  # V, single value <-- to be held constant after the sweep
#     hysteretic=False
#     __run_gate_trace__(station, exp, gate_array, bias_value, end_gate_value, hysteretic=hysteretic, voltage_steps=voltage_steps, extra_metadata=extra_metadata, config=config)

# -------- Charge stability diagram --------
# from measurements.charge_stability import run as __run_charge_stability__
# required_instruments.update(["mfli"])
# def run_charge_stability(station, exp, config):
#     bias_array = lin((-1.2),    (+0.8),     21)  # V, array
#     gate_array = lin(2.80,    2.90,    201)  # V, array
#     end_gate_value = 0  # V, single value <-- to be held constant after the sweep
#     __run_charge_stability__(station, exp, bias_array, gate_array, end_gate_value, voltage_steps=voltage_steps, extra_metadata=extra_metadata, config=config)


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
    
#     bias_value = 5e-6  # V, single value

#     __run_gate_trace_as_function_of_field__(station, exp,
#                                             field_array=field_array, end_field_value=end_field_value, field_pause=field_pause, field_hysteretic=field_hysteretic,
#                                             gate_array=gate_array, end_gate_value=end_gate_value, gate_hysteretic=gate_hysteretic,
#                                             bias_value=bias_value, voltage_steps=voltage_steps,
#                                             extra_metadata=extra_metadata, config=config)






# =======================
#     Execution block
# =======================

if __name__ == "__main__":

    if not required_instruments:
        print("\n[INFO] No measurements selected. Please uncomment the relevant lines in main.py to select a measurement.")
        exit()
    
    req_inst = [inst.lower() for inst in required_instruments]
    print(f"\n[INFO] Required instruments: {req_inst}")

    # Build the configuration interactively, only prompting for required instruments
    config = build_config(required_instruments=required_instruments)

    # Set up QCoDeS objects, initialise instruments and apply configuration
    station = initialise_station(required_instruments=req_inst)
    initialise_or_create_database_at(database_path)
    exp = load_or_create_experiment(
        experiment_name = experiment_name,
        sample_name=sample_name
    )

    # Apply the lock-in configuration if the MFLI is required
    if "mfli" in req_inst:
        from core.setup_mfli import apply_lockin_config
        apply_lockin_config(station, config)
    
    if "mips" in req_inst:
        from core.setup_mips import apply_mips_config
        apply_mips_config(station, config)
        _continue = input("\n[INFO] Please ensure the magnet is in a safe state before proceeding"\
                          "\nIf the magnet is to be ramped, the heater needs to be on and the switch needs to be in a stable state."\
                          "\nPress Enter to continue, or Ctrl+C to abort.")
        _confirm = input("\nConfirm? (y/n): ")
        if _confirm.lower() != "y":
            print("\n[INFO] Aborting.")
            exit()

    # Selectively run the chosen measurements

    if "run_iv_sweep" in locals():
        run_iv_sweep(station, exp, config)
    if "run_gate_trace" in locals():
        run_gate_trace(station, exp, config)
    if "run_charge_stability" in locals():
        run_charge_stability(station, exp, config)
    if "gate_trace_as_function_of_field" in locals():
        gate_trace_as_function_of_field(station, exp, config)
    