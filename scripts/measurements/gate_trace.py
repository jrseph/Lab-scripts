import time
import logging
import numpy as np
from qcodes.dataset import Measurement
from tqdm import tqdm

from measurements.instrument_helpers.mfli import (make_device_bias_parameter, make_gate_parameter, check_gate_before_start,
                                                  MFLIReadout, bias_output_on, bias_output_off, require_bias_zero)
from config.user_config import UserConfig
from core.metadata import (add_metadata, print_metadata, sweep_metadata, ramp_metadata,
                           config_metadata, optional_station_metadata)
from core.safety import run_cleanup, ctrl_c_guard


@ctrl_c_guard()   # 1st Ctrl+C stops the measurement; further presses are ignored until cleanup is done
def run(station, exp,
        gate_array: np.ndarray, bias_value: float,
        end_gate_value: float, hysteretic: bool,
        voltage_steps: dict,
        extra_metadata: dict,
        config: UserConfig,
        device_limits: dict | None = None):
    """
    Gate trace / transfer curve: step the gate voltage at a fixed source-drain bias.

    Units:
      bias_value, voltage_steps["bias_increment"]       -> volts AT THE DEVICE (the sigout divider is applied for you)
      gate_array, end_gate_value, gate_increment         -> volts at the MFLI auxout

    device_limits: e.g. {"V_g": (-6, 6)} from main.py. Every gate value is checked against it before
    anything moves (default: the auxout's +/-10 V range).
    """

    gate_increment = voltage_steps.get("gate_increment", 100e-3)  # V
    gate_pause = voltage_steps.get("gate_pause", 50e-3)  # s
    # No fallback for the bias step: it is in device volts, and a wrong default could mean huge output steps.
    bias_increment = voltage_steps["bias_increment"]  # V at device
    bias_pause = voltage_steps.get("bias_pause", 50e-3)  # s

    # If hysteresis is selected, mirror the gate sweep array to go back to the starting point
    if hysteretic:
        gate_array = np.concatenate((gate_array, gate_array[::-1]))

    assert config.mfli is not None, "MFLI configuration is required in the UserConfig for this measurement."

    meas = Measurement(exp=exp, station=station, name=f"gate_trace | V_sd = {bias_value:g} V",)
    mfli = station.mfli




    # =========================================
    #     Set up the measurement parameters
    # =========================================

    # --- Sigout for bias voltage (device volts, range-checked) ---
    sigout = mfli.sigouts[0]
    V_sd = make_device_bias_parameter(mfli, config.mfli, increment=bias_increment, pause_time=bias_pause)
    # Check the bias fits within the sigout range BEFORE anything is ramped
    V_sd.validate(float(bias_value))
    # Bias voltage sits at a constant value, so doesn't need to be registered as a parameter, just added as metadata

    # --- Auxout for gate voltage (within the device limits from main.py) ---
    V_g = make_gate_parameter(mfli, gate_increment, gate_pause, limits=(device_limits or {}).get("V_g"))
    # Check the gate values against the limits, and that the gate isn't already outside them, BEFORE anything moves
    check_gate_before_start(mfli, V_g, [*gate_array, end_gate_value], increment=gate_increment, pause_time=gate_pause)

    # --- Demodulated signal: X, Y, R, phase and I or dI/dV, all from one sample ---
    readout = MFLIReadout(mfli, config.mfli)
    settling_time = readout.settling_time

    # Register parameters with setpoints
    meas.register_parameter(V_g)
    readout.register(meas, setpoints=(V_g,))


    # Add metadata
    full_metadata = {
        "measurement_type": "gate_trace",
        "V_sd": float(bias_value),
        **sweep_metadata("V_g", gate_array),    # V_g_min, V_g_max, V_g_points
        "V_g_end": float(end_gate_value),
        "V_g_limit_low": V_g.limits[0],
        "V_g_limit_high": V_g.limits[1],
        "hysteretic": hysteretic,
        **ramp_metadata(voltage_steps),
        **readout.metadata(),
        **optional_station_metadata(station),   # e.g. field_at_start, only if that instrument is connected
        **config_metadata(config, "mfli"),
        **extra_metadata
    }


    # =================================
    #     Main measurement protocol
    # =================================

    # Everything that moves an instrument is inside the try, so the cleanup in `finally` always runs.
    # Ctrl+C is NOT caught here: the cleanup runs, then main.py stops the whole run.
    # The gate is always 'outside' the bias: gate first, then bias on and up; at the end, bias down and off, then gate.
    try:
        # Ramp the gate voltage to the starting value first (bias still off)
        V_g(gate_array[0])

        # Switch the bias output on (at 0 V DC, AC enabled if lock-in), then ramp to the bias value
        bias_output_on(mfli, config.mfli)
        V_sd(bias_value)

        with meas.run() as datasaver:
            logging.debug(f"Adding metadata to the dataset: {full_metadata}")
            add_metadata(datasaver.dataset, full_metadata)

            # Logged before the loop, so it doesn't break up the progress bar
            logging.info(f"Settling {settling_time:.3f} s per point ({4*settling_time:.3f} s before the first point).")

            # Voltage sweep loop
            for i, V in enumerate(tqdm(gate_array, desc="Sweeping gate voltage")):
                V_g(V)  # Set the gate voltage

                # If this is the first iteration, wait an extra conservative settling time before taking the first measurement
                if i == 0:
                    time.sleep(settling_time * 4)
                # Otherwise, wait the standard settling time between steps
                else:
                    time.sleep(settling_time)

                # One demod sample -> I or dI/dV, X, Y, R, phase
                datasaver.add_result((V_g, V), *readout.read())

            run_id = datasaver.dataset.run_id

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
