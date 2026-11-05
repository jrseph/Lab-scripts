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
        gate_array: np.ndarray, bias_value: float,
        end_gate_value: float, hysteretic: bool,
        voltage_steps: dict,
        extra_metadata: dict,
        config: UserConfig):
    """
    Gate trace / transfer curve: step the gate voltage at a fixed source-drain bias.

    Units:
      bias_value, voltage_steps["bias_increment"]       -> volts AT THE DEVICE (the sigout divider is applied for you)
      gate_array, end_gate_value, gate_increment         -> volts at the MFLI auxout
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

    meas = Measurement(exp=exp, station=station, name=f"gate_trace, V_sd = {bias_value} V",)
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
    meas.register_parameter(V_g)
    readout.register(meas, setpoints=(V_g,))


    # Add metadata
    full_metadata = {
        "V_sd": float(bias_value),
        "V_g_min": float(np.min(gate_array)),
        "V_g_max": float(np.max(gate_array)),
        "hysteretic": hysteretic,
        **readout.metadata(),
        **extra_metadata
    }


    # =================================
    #     Main measurement protocol
    # =================================

    # Turn on and ramp the bias voltage first
    sigout.on(True)
    V_sd(bias_value)

    # Ramp the gate voltage to the starting value
    V_g(gate_array[0])

    try:
        with meas.run() as datasaver:
            logging.debug(f"Adding metadata to the dataset: {full_metadata}")
            add_metadata(datasaver.dataset, full_metadata)

            # Voltage sweep loop
            for i, V in enumerate(tqdm(gate_array, desc="Sweeping gate voltage")):
                V_g(V)  # Set the gate voltage

                # If this is the first iteration, wait an extra conservative settling time before taking the first measurement
                if i == 0:
                    logging.info(f"Waiting {4*settling_time:.3f} s for system to settle before taking the first measurement...")
                    time.sleep(settling_time * 4)
                # Otherwise, wait the standard settling time between steps
                else:
                    time.sleep(settling_time)

                # One demod sample -> I or dI/dV, X, Y, R, phase
                datasaver.add_result((V_g, V), *readout.read())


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
