import time
import logging
import numpy as np
from qcodes import Parameter
from qcodes.dataset import Measurement
from tqdm import tqdm

from measurements.instrument_helpers.mfli import ramp_DC_offset_mfli, make_device_bias_parameter, MFLIReadout
from config.user_config import UserConfig
from core.metadata import add_metadata

def run(station, exp,
        bias_array: np.ndarray, gate_array: np.ndarray,
        end_gate_value: float, voltage_steps: dict,
        extra_metadata: dict,
        config: UserConfig):
    """
    Charge stability diagram: for each gate voltage (outer loop), sweep the source-drain bias (inner loop).

    Units:
      bias_array, voltage_steps["bias_increment"]       -> volts AT THE DEVICE (the sigout divider is applied for you)
      gate_array, end_gate_value, gate_increment         -> volts at the MFLI auxout
    """

    gate_increment = voltage_steps.get("gate_increment", 100e-3)  # V
    gate_pause = voltage_steps.get("gate_pause", 50e-3)  # s
    # No fallback for the bias step: it is in device volts, and a wrong default could mean huge output steps.
    bias_increment = voltage_steps["bias_increment"]  # V at device
    bias_pause = voltage_steps.get("bias_pause", 50e-3)  # s

    assert config.mfli is not None, "MFLI configuration is required in the UserConfig for this measurement."

    meas = Measurement(exp=exp, station=station, name=f"Charge stability, Vg: {gate_array[0]} to {gate_array[-1]} V, Vsd: {bias_array[0]} to {bias_array[-1]} V",)
    mfli = station.mfli




    # =========================================
    #     Set up the measurement parameters
    # =========================================

    # --- Sigout for bias voltage (device volts, range-checked) ---
    sigout = mfli.sigouts[0]
    V_sd = make_device_bias_parameter(mfli, config.mfli, increment=bias_increment, pause_time=bias_pause)
    # Check the whole bias sweep fits within the sigout range BEFORE anything is ramped
    V_sd.validate(float(np.min(bias_array)))
    V_sd.validate(float(np.max(bias_array)))

    # --- Auxout for gate voltage ---
    auxout = mfli.auxouts[0]
    V_g = Parameter(
        name="V_g",
        unit="V",
        set_cmd = lambda v : ramp_DC_offset_mfli(auxout, v, increment=gate_increment, pause_time=gate_pause),
        get_cmd = lambda : auxout.offset()
    )

    # --- Demodulated signal: X, Y, R, phase and I or dI/dV, all from one sample ---
    readout = MFLIReadout(mfli, config.mfli)
    settling_time = readout.settling_time

    # Register parameters with setpoints
    meas.register_parameter(V_sd)
    meas.register_parameter(V_g)
    readout.register(meas, setpoints=(V_sd, V_g))


    # Add metadata
    full_metadata = {
        "V_sd_min": float(np.min(bias_array)),
        "V_sd_max": float(np.max(bias_array)),
        "V_g_min": float(np.min(gate_array)),
        "V_g_max": float(np.max(gate_array)),
        **readout.metadata(),
        **extra_metadata
    }


    # =================================
    #     Main measurement protocol
    # =================================

    # Ramp the gate first
    ramp_DC_offset_mfli(auxout, gate_array[0], increment=gate_increment, pause_time=gate_pause)

    # Turn on and ramp the bias voltage to the starting value
    sigout.on(True)
    V_sd(bias_array[0])  # Set the initial bias voltage

    try:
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


            print(f"\nMetadata:\n")
            for key, value in full_metadata.items():
                print(f"    {key}: {value}")

            run_id = datasaver.dataset.run_id

    except KeyboardInterrupt:
        logging.warning("Measurement interrupted by user. Ramping back to safe voltages...")
        V_sd(0.0)  # Ramp the bias back to 0V
        sigout.on(False)  # Turn off the bias output
        V_g(end_gate_value)  # Ramp the gate back to the end value
        print(f"\nMetadata:\n")
        for key, value in full_metadata.items():
            print(f"    {key}: {value}")

    finally:
        logging.info(f"Measurement completed. Ramping back to safe voltages...")
        V_sd(0.0)  # Ramp the bias back to 0V
        sigout.on(False)  # Turn off the bias output
        V_g(end_gate_value)  # Ramp the gate back to the end value
        logging.info("Finished!")
