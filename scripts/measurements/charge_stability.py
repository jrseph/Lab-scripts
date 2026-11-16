import time
import logging
import numpy as np
from qcodes.dataset import Measurement
from tqdm import tqdm

from measurements.instrument_helpers.mfli import MFLIReadout
from measurements.instrument_helpers.outputs import MFLIOutputs
from config.user_config import UserConfig
from config.wiring import Wiring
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
        *, wiring: Wiring):
    """
    Charge stability diagram: for each gate voltage (outer loop), sweep the source-drain bias (inner loop).

    Units:
      bias_array, voltage_steps["bias_increment"]       -> volts AT THE DEVICE (the divider from the wiring is applied for you)
      gate_array, end_gate_value, gate_increment         -> volts at the gate's auxout

    device_limits: e.g. {"V_g": (-6, 6)} from main.py. Every gate value is checked against it before
    anything moves (default: the auxout's +/-10 V range).
    wiring: which outputs are V_sd and V_g, and the dividers (from main.py).
    """

    assert config.mfli is not None, "MFLI configuration is required in the UserConfig for this measurement."

    meas = Measurement(exp=exp, station=station,
                       name=f"charge_stability | V_g = {gate_array[0]:g} to {gate_array[-1]:g} V, "
                            f"V_sd = {bias_array[0]:g} to {bias_array[-1]:g} V",)
    mfli = station.mfli




    # =========================================
    #     Set up the measurement parameters
    # =========================================

    # --- Bias (device volts, range-checked) and gate (within the device limits), from the wiring ---
    outputs = MFLIOutputs(mfli, wiring, config.mfli, voltage_steps, device_limits)
    V_sd, V_g = outputs.V_sd, outputs.V_g
    # Check the whole bias sweep fits within the output range BEFORE anything is ramped
    V_sd.validate(float(np.min(bias_array)))
    V_sd.validate(float(np.max(bias_array)))
    # Check the gate values against the limits, and that the gate isn't already outside them, BEFORE anything moves
    outputs.check_gate_before_start([*gate_array, end_gate_value])

    # --- Demodulated signal: X, Y, R, phase and I or dI/dV, all from one sample ---
    readout = MFLIReadout(mfli, config.mfli, wiring.amp_sensitivity)
    settling_time = readout.settling_time

    # Register parameters with setpoints
    meas.register_parameter(V_sd)
    meas.register_parameter(V_g)
    readout.register(meas, setpoints=(V_sd, V_g))


    # Add metadata
    full_metadata = {
        "measurement_type": "charge_stability",
        **sweep_metadata("V_sd", bias_array),   # V_sd_min, V_sd_max, V_sd_points (V at device, inner loop)
        **sweep_metadata("V_g", gate_array),    # V_g_min, V_g_max, V_g_points (outer loop)
        "V_g_end": float(end_gate_value),
        "V_g_limit_low": V_g.limits[0],
        "V_g_limit_high": V_g.limits[1],
        **ramp_metadata(voltage_steps),
        **readout.metadata(),
        **outputs.metadata(),                   # wiring, dividers, output amplitude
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
        outputs.prepare()   # e.g. clears a leftover aux DC first, for wirings where that's needed

        # Ramp the gate first
        V_g(gate_array[0])

        # Switch the bias output on (at 0 V DC, AC enabled if lock-in), then ramp to the starting value
        outputs.bias_on()
        V_sd(bias_array[0])  # Set the initial bias voltage

        with meas.run() as datasaver:
            logging.debug(f"Adding metadata to dataset: {full_metadata}")
            add_metadata(datasaver.dataset, full_metadata)

            logging.info(f"Starting charge stability measurement. Settling for {4*settling_time:.3f} seconds before each bias sweep.")

            # Gate sweep loop
            for i, Vg in enumerate(tqdm(gate_array, desc="Sweeping gate voltage")):
                V_g(Vg)  # Set the gate voltage

                for j, Vsd in enumerate(bias_array):
                    V_sd(Vsd)  # Set the bias voltage

                    # If this this is the first point measured at a given gate voltage, wait an extra conservative settling time before taking the first measurement
                    if j == 0:
                        logging.debug(f"Waiting {4*settling_time:.3f} s for system to settle before taking the first measurement at Vg={Vg:.3f} V...")
                        time.sleep(settling_time * 4)
                    # Otherwise, wait the standard settling time between steps
                    else:
                        time.sleep(settling_time)

                    # One demod sample -> I or dI/dV, X, Y, R, phase
                    datasaver.add_result(
                        (V_g, Vg),
                        (V_sd, Vsd),
                        *readout.read(),
                    )

    finally:
        # Bias to 0 -> bias output off -> gate to its end value (only once the bias is at 0)
        run_cleanup(outputs.safe_exit_steps(end_gate_value))
        print_metadata(full_metadata)
