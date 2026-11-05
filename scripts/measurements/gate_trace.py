import time
import logging
import numpy as np
from qcodes import Parameter
from qcodes.dataset import Measurement
from tqdm import tqdm

from measurements.instrument_helpers.mfli import ramp_DC_offset_mfli
from config.user_config import UserConfig


def run(station, exp,
        gate_array: np.ndarray, bias_value: float,
        end_gate_value: float, hysteretic: bool,
        voltage_steps: dict,
        extra_metadata: dict,
        config: UserConfig):
    

    gate_increment = voltage_steps.get("gate_increment", 100e-3)  # V
    gate_pause = voltage_steps.get("gate_pause", 50e-3)  # s
    bias_increment = voltage_steps.get("bias_increment", 25e-3)  # V
    bias_pause = voltage_steps.get("bias_pause", 50e-3)  # s

    # If hysteresis is selected, mirror the gate sweep array to go back to the starting point
    if hysteretic:
        gate_array = np.concatenate((gate_array, gate_array[::-1]))

    assert config.mfli is not None, "MFLI configuration is required in the UserConfig for this measurement."
    input_type = config.mfli.demod.input_type
    osc_freq = config.mfli.oscillator.frequency
    osc_amp = config.mfli.sigout.amplitude_device  # AC excitation at the device (after the divider)
    amp_sensitivity = config.mfli.sigin.amp_sensitivity if input_type == "sigin" else None
    settling_time = 5e-3 + config.mfli.demod.filter_time_constant * config.mfli.demod.filter_settling_tc_multiple  # convert from multiples of time constant to seconds. 5ms is a buffer to account for communication delays and other overheads.

    meas = Measurement(exp=exp, station=station, name=f"gate_trace, V_sd = {bias_value} V",)
    mfli = station.mfli




    # =========================================
    #     Set up the measurement parameters    
    # =========================================

    # --- Sigout for bias voltage ---
    sigout = mfli.sigouts[0]
    # Bias voltage sits at a constant value, so doesn't need to be registered as a parameter, just added as metadata

    # --- Auxout for gate voltage ---
    auxout = mfli.auxouts[0]
    V_g = Parameter(
        name="V_g",
        unit="V",
        set_cmd = lambda v : ramp_DC_offset_mfli(auxout, v, increment=gate_increment, pause_time=gate_pause),
        get_cmd = lambda : auxout.offset
    )

    # --- Demodulated signal ---
    demod = mfli.demods[0]
    # Don't define get commands for demod values, because if we read each component separately,
    # the values will be separated in time and not correspond to exactly the same moment.
    demod_X = Parameter(name="demod_X", unit="V" if input_type == "sigin" else "A",)
    demod_Y = Parameter(name="demod_Y", unit="V" if input_type == "sigin" else "A",)
    demod_R = Parameter(name="demod_R", unit="V" if input_type == "sigin" else "A",)
    demod_P = Parameter(name="demod_phase", unit="deg",)

    primary_param = Parameter(
        name="I" if np.isclose(osc_freq, 0.0) else "dIdV",
        unit="A" if np.isclose(osc_freq, 0.0) else "S",
        get_cmd = None  # Again, we will ras this in the main loop to ensure all values are synchronized
    )

    # Register parameters with setpoints
    meas.register_parameter(V_g)
    meas.register_parameter(primary_param, setpoints=(V_g,))
    # Register demodulated parameters for completeness, even if not the primary readout
    meas.register_parameter(demod_X, setpoints=(V_g,))
    meas.register_parameter(demod_Y, setpoints=(V_g,))
    meas.register_parameter(demod_R, setpoints=(V_g,))
    meas.register_parameter(demod_P, setpoints=(V_g,))

    def primary_get_cmd(val):
        """ Either returns the DC current or differential conductance, depending on measuerment mode.

        Takes as an argument 'val' which is either demod_X (for DC) or demod_R (for AC).
        Returns the primary readout value, either I (for DC) or dI/dV (for AC).

        Assumes amp_sensitivity etc are all accessible in the current scope, and the correct params
        have already been registered with the relevant units (Amps or Siemens)."""
        is_current = input_type == "currin"
        if np.isclose(osc_freq, 0.0):
            # DC mode: use demod_X for sign-preserving current readout
            return val * amp_sensitivity if not is_current else val  # If using sigin, convert from V to A
        # If we are in AC mode, demod_R is the main readout, which reports RMS voltage/current
        # Again, we may need to convert to current if using sigin
        else:
            v_exc_amplitude = osc_amp  # Output excitation amplitude
            if v_exc_amplitude == 0:
                raise ValueError("AC excitation amplitude is set to zero during AC measurement!")
            ac_current_rms = val * amp_sensitivity if not is_current else val  # If using sigin, convert from V to A
            ac_current_amplitude = ac_current_rms * np.sqrt(2)  # AC outputs on the MFLI are set as amplitude, but demod returns RMS
            return ac_current_amplitude / v_exc_amplitude  # This is dI/dV


    # Add metadata
    full_metadata = {
        "V_sd": bias_value,
        "V_g_min": float(np.min(gate_array)),
        "V_g_max": float(np.max(gate_array)),
        "hysteretic": hysteretic,
        "amp_sensitivity": float(amp_sensitivity) if amp_sensitivity is not None else "Not used",
        "oscillator_frequency": float(osc_freq) if osc_freq > 0 else "Not used",
        "oscillator_amplitude": float(osc_amp) if osc_freq > 0 else "Not used",
        "filter_time_constant": float(config.mfli.demod.filter_time_constant),
        "filter_order": int(config.mfli.demod.filter_order),
        "filter_settling_tc_multiple": float(config.mfli.demod.filter_settling_tc_multiple),
        **extra_metadata
    }


    # =================================
    #     Main measurement protocol    
    # =================================

    # Turn on and ramp the bias voltage first
    sigout.on(True)
    ramp_DC_offset_mfli(sigout, bias_value, increment=bias_increment, pause_time=bias_pause)

    # Ramp the gate voltage to the starting value
    V_g(gate_array[0])

    try:
        with meas.run() as datasaver:
            logging.debug(f"Adding metadata to the dataset: {full_metadata}")
            for key, value in full_metadata.items():
                datasaver.dataset.add_metadata(key, value)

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
                
                # Get the demodulated values
                demod_dict = demod.sample()
                demod_X_val = demod_dict["x"][0]
                demod_Y_val = demod_dict["y"][0]
                demod_R_val = np.sqrt(demod_X_val**2 + demod_Y_val**2)
                demod_P_val = demod_dict["phase"][0]

                # Now dynamically calculate the primary readout parameter based on the measurement mode
                primary_param_val = primary_get_cmd(demod_R_val if not np.isclose(osc_freq, 0.0) else demod_Y_val)

                datasaver.add_result((V_g, V), (primary_param, primary_param_val),
                                     (demod_X, demod_X_val), (demod_Y, demod_Y_val),
                                     (demod_R, demod_R_val), (demod_P, demod_P_val))
                
            
            print(f"\nMetadata:\n")
            for key, value in full_metadata.items():
                print(f"    {key}: {value}")
            
            run_id = datasaver.dataset.run_id
        
    except KeyboardInterrupt:
        logging.warning("Measurement interrupted by user. Ramping back to safe voltages...")
        ramp_DC_offset_mfli(sigout, 0.0, increment=bias_increment, pause_time=bias_pause)  # Ramp the bias back to 0V
        sigout.on(False)  # Turn off the bias output
        V_g(end_gate_value)  # Ramp the gate back to the end value
        print(f"\nMetadata:\n")
        for key, value in full_metadata.items():
            print(f"    {key}: {value}")

    finally:
        logging.info(f"Measurement completed. Ramping back to safe voltages...")
        ramp_DC_offset_mfli(sigout, 0.0, increment=bias_increment, pause_time=bias_pause)  # Ramp the bias back to 0V
        sigout.on(False)  # Turn off the bias output
        V_g(end_gate_value)  # Ramp the gate back to the end value
        logging.info("Finished!")