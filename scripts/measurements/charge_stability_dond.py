"""
Charge stability diagram using QCoDeS's dond  --  TRIAL VERSION.

Same measurement, checks and safety as charge_stability.py (the original loop version, kept unchanged so
you can switch back), plus a choice of which axis is swept INSIDE the other:

    inner_axis="bias"  (default, as in charge_stability.py): for each gate value, sweep the bias
    inner_axis="gate":                                        for each bias value, sweep the gate

Whichever axis is inside, the gate stays 'outside' the bias when entering and leaving the measurement:
gate to its first value -> bias on and up ... bias down and off -> gate to its end value.
"""

import logging
import numpy as np
from qcodes.dataset import dond, ArraySweep

from measurements.instrument_helpers.mfli import (make_device_bias_parameter, make_gate_parameter, check_gate_before_start,
                                                  MFLIReadout, bias_output_on, bias_output_off, require_bias_zero)
from config.user_config import UserConfig
from core.metadata import (add_metadata, print_metadata, sweep_metadata, ramp_metadata,
                           config_metadata, optional_station_metadata)
from core.safety import run_cleanup, ctrl_c_guard


@ctrl_c_guard()   # 1st Ctrl+C stops the measurement; further presses are ignored until cleanup is done
def run(station, exp,
        bias_array: np.ndarray, gate_array: np.ndarray,
        end_gate_value: float, voltage_steps: dict,
        extra_metadata: dict,
        config: UserConfig,
        device_limits: dict | None = None,
        inner_axis: str = "bias"):
    """
    Charge stability diagram via dond. See the module docstring for inner_axis.

    Units:
      bias_array, voltage_steps["bias_increment"]       -> volts AT THE DEVICE (the sigout divider is applied for you)
      gate_array, end_gate_value, gate_increment         -> volts at the MFLI auxout

    device_limits: e.g. {"V_g": (-6, 6)} from main.py. Every gate value is checked against it before
    anything moves (default: the auxout's +/-10 V range).
    """
    if inner_axis not in ("bias", "gate"):
        raise ValueError(f'inner_axis must be "bias" or "gate", got {inner_axis!r}.')

    gate_increment = voltage_steps.get("gate_increment", 100e-3)  # V
    gate_pause = voltage_steps.get("gate_pause", 50e-3)  # s
    # No fallback for the bias step: it is in device volts, and a wrong default could mean huge output steps.
    bias_increment = voltage_steps["bias_increment"]  # V at device
    bias_pause = voltage_steps.get("bias_pause", 50e-3)  # s

    assert config.mfli is not None, "MFLI configuration is required in the UserConfig for this measurement."

    name = (f"charge_stability | V_g = {gate_array[0]:g} to {gate_array[-1]:g} V, "
            f"V_sd = {bias_array[0]:g} to {bias_array[-1]:g} V, inner = {inner_axis}")
    mfli = station.mfli




    # =========================================
    #     Set up the measurement parameters
    # =========================================

    # --- Sigout for bias voltage (device volts, range-checked) ---
    V_sd = make_device_bias_parameter(mfli, config.mfli, increment=bias_increment, pause_time=bias_pause)
    # Check the whole bias sweep fits within the sigout range BEFORE anything is ramped
    V_sd.validate(float(np.min(bias_array)))
    V_sd.validate(float(np.max(bias_array)))

    # --- Auxout for gate voltage (within the device limits from main.py) ---
    V_g = make_gate_parameter(mfli, gate_increment, gate_pause, limits=(device_limits or {}).get("V_g"))
    # Check the gate values against the limits, and that the gate isn't already outside them, BEFORE anything moves
    check_gate_before_start(mfli, V_g, [*gate_array, end_gate_value], increment=gate_increment, pause_time=gate_pause)

    # --- Demodulated signal: X, Y, R, phase and I or dI/dV, all from one sample ---
    # As ONE MultiParameter for dond; it also does the settling wait before each sample (4x at a line start)
    readout = MFLIReadout(mfli, config.mfli)
    settling_time = readout.settling_time
    readout_param = readout.as_multi_parameter()

    # --- Which axis is inside which ---
    if inner_axis == "bias":
        (outer_param, outer_values), (inner_param, inner_values) = (V_g, gate_array), (V_sd, bias_array)
    else:
        (outer_param, outer_values), (inner_param, inner_values) = (V_sd, bias_array), (V_g, gate_array)


    # Add metadata
    full_metadata = {
        "measurement_type": "charge_stability",
        "sweep_engine": "dond",
        "inner_axis": inner_axis,
        **sweep_metadata("V_sd", bias_array),   # V_sd_min, V_sd_max, V_sd_points (V at device)
        **sweep_metadata("V_g", gate_array),    # V_g_min, V_g_max, V_g_points
        "V_g_end": float(end_gate_value),
        "V_g_limit_low": V_g.limits[0],
        "V_g_limit_high": V_g.limits[1],
        **ramp_metadata(voltage_steps),
        **readout.metadata(),
        **optional_station_metadata(station),   # e.g. field_at_start, only if that instrument is connected
        **config_metadata(config, "mfli"),
        **extra_metadata
    }

    # dond creates the dataset itself, so the metadata is added at the FIRST point (when the dataset
    # already exists): as early as in the loop version, so it is there even if the run is stopped.
    metadata_added = {"done": False}
    def add_metadata_once():
        if not metadata_added["done"]:
            metadata_added["done"] = True
            logging.debug(f"Adding metadata to dataset: {full_metadata}")
            add_metadata(exp.last_data_set(), full_metadata)

    # Outer axis: after each step, the next point starts a new line (4x settling); first step also adds metadata
    outer_sweep = ArraySweep(outer_param, outer_values, delay=0,
                             post_actions=(add_metadata_once, readout_param.mark_line_start))
    # Inner axis: no dond delay, the readout does the settling wait itself (see MFLIReadoutMulti)
    inner_sweep = ArraySweep(inner_param, inner_values, delay=0)


    # =================================
    #     Main measurement protocol
    # =================================

    # Everything that moves an instrument is inside the try, so the cleanup in `finally` always runs.
    # Ctrl+C is NOT caught here (dond re-raises it): the cleanup runs, then main.py stops the whole run.
    # The gate is always 'outside' the bias: gate first, then bias on and up; at the end, bias down and off, then gate.
    try:
        # Ramp the gate first
        V_g(gate_array[0])

        # Switch the bias output on (at 0 V DC, AC enabled if lock-in), then ramp to the starting value
        bias_output_on(mfli, config.mfli)
        V_sd(bias_array[0])  # Set the initial bias voltage

        logging.info(f"Starting charge stability measurement (dond, inner axis: {inner_axis}). Settling "
                     f"{settling_time:.3f} s per point, {4*settling_time:.3f} s at the start of each line.")

        # dond sets the first point itself; both axes are already there, so those first sets don't move anything
        dond(outer_sweep, inner_sweep, readout_param,
             exp=exp, measurement_name=name, do_plot=False, show_progress=True)

    finally:
        def gate_to_end():
            require_bias_zero(mfli)   # only move the gate once the bias is at 0
            V_g(end_gate_value)

        run_cleanup([
            ("Ramp bias to 0 V",       lambda: V_sd(0.0)),
            ("Switch bias output off", lambda: bias_output_off(mfli)),
            ("Ramp gate to end value", gate_to_end),
        ])
        print_metadata(full_metadata)
