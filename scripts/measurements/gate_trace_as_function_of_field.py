import time
import logging
import numpy as np
from qcodes import Parameter
from qcodes.dataset import Measurement
from tqdm import tqdm

from measurements.instrument_helpers.mfli import (make_device_bias_parameter, make_gate_parameter, check_gate_before_start,
                                                  MFLIReadout, bias_output_on, bias_output_off, require_bias_zero)
from measurements.instrument_helpers.mips import make_field_parameter, hold_field
from config.user_config import UserConfig
from core.metadata import (add_metadata, print_metadata, sweep_metadata, ramp_metadata,
                           config_metadata, optional_station_metadata)
from core.safety import run_cleanup, ctrl_c_guard


@ctrl_c_guard()   # 1st Ctrl+C stops the measurement; further presses are ignored until cleanup is done
def run(station, exp,

        field_array: np.ndarray,
        end_field_value: float,
        field_pause: float,
        field_hysteretic: bool,

        gate_array: np.ndarray,
        end_gate_value: float,
        gate_hysteretic: bool,

        bias_value: float,

        voltage_steps: dict,
        extra_metadata: dict,
        config: UserConfig,
        device_limits: dict | None = None):
    """
    Gate traces at a series of magnetic fields: for each field (outer loop), sweep the gate (inner loop)
    at a fixed source-drain bias.

    device_limits: e.g. {"V_g": (-6, 6)} from main.py. Every gate value is checked against it before
    anything moves (default: the auxout's +/-10 V range).

    Units:
      bias_value, voltage_steps["bias_increment"]       -> volts AT THE DEVICE (the sigout divider is applied for you)
      gate_array, end_gate_value, gate_increment         -> volts at the MFLI auxout
      field_array, end_field_value                       -> tesla

    Magnet behaviour:
      - Every field step goes through make_field_parameter: limit check, target read-back, wait for the
        iPS to report HOLD, field sanity check, short settle pause. Then field_pause on top.
      - The field only ramps to end_field_value if the run COMPLETES. On Ctrl+C or any error, the
        magnet is set to HOLD where it is, and you decide what to do next.
      - Bias and gate always go back to safe values (0 V bias, output off, gate to end_gate_value).
    """

    gate_increment = voltage_steps.get("gate_increment", 100e-3)  # V
    gate_pause = voltage_steps.get("gate_pause", 50e-3)  # s
    # No fallback for the bias step: it is in device volts, and a wrong default could mean huge output steps.
    bias_increment = voltage_steps["bias_increment"]  # V at device
    bias_pause = voltage_steps.get("bias_pause", 50e-3)  # s

    # If hysteresis is selected, mirror the relevant arrays
    if field_hysteretic:
        field_array = np.concatenate((field_array, field_array[::-1]))
    if gate_hysteretic:
        gate_array = np.concatenate((gate_array, gate_array[::-1]))

    assert config.mfli is not None, "MFLI configuration is required in the UserConfig for this measurement."
    assert config.mips is not None, "MiPS configuration is required in the UserConfig for this measurement."

    meas = Measurement(exp=exp, station=station,
                       name=f"gate_trace_vs_field | B = {field_array[0]:g} to {field_array[-1]:g} T, "
                            f"V_g = {gate_array[0]:g} to {gate_array[-1]:g} V, V_sd = {bias_value:g} V",)
    mfli = station.mfli
    mips = station.mips




    # =========================================
    #     Set up the measurement parameters
    # =========================================


    # ---------- MiPS ----------
    # We only have z-control for now, via the GRPZ power supply (see instrument_helpers/mips.py)
    grpz = mips.GRPZ
    B_z = make_field_parameter(mips, config.mips)   # named "Field", as before
    # Check the whole field sweep (and the end value) is within the limits BEFORE anything moves
    for B in (np.min(field_array), np.max(field_array), end_field_value):
        B_z.validate(float(B))

    # Field as read back from the iPS once it is holding at each step (one value per field step)
    B_measured = Parameter(name="Field_measured", label="Measured field (z)", unit="T")

    # ---------- MFLI ----------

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
    meas.register_parameter(B_z)
    meas.register_parameter(V_g)
    readout.register(meas, setpoints=(B_z, V_g))
    meas.register_parameter(B_measured, setpoints=(B_z,))


    # Add metadata
    full_metadata = {
        "measurement_type": "gate_trace_vs_field",
        "V_sd": float(bias_value),
        **sweep_metadata("field_z", field_array),   # field_z_min, field_z_max, field_z_points (T, outer loop)
        "field_z_end": float(end_field_value),
        **sweep_metadata("V_g", gate_array),        # V_g_min, V_g_max, V_g_points (inner loop)
        "V_g_end": float(end_gate_value),
        "V_g_limit_low": V_g.limits[0],
        "V_g_limit_high": V_g.limits[1],
        "gate_hysteretic": gate_hysteretic,
        "field_hysteretic": field_hysteretic,
        "field_pause": float(field_pause),
        **ramp_metadata(voltage_steps),
        **readout.metadata(),
        **optional_station_metadata(station),       # field_at_start: the field BEFORE the initial ramp
        **config_metadata(config, "mfli", "mips"),
        **extra_metadata
    }

    # =================================
    #     Main measurement protocol
    # =================================

    # Ask BEFORE anything moves or the dataset is created.
    # The initial ramp of the magnet may cause a lot of heating, so allow an extra wait after it.
    _extra_initial_wait = int(input(f"Extra wait time after the initial field ramp to {field_array[0]} T (s), 0 for none: ") or 0)
    full_metadata["extra_initial_wait_s"] = _extra_initial_wait

    completed = False
    try:
        # Ramp the magnet to the first field value, then wait for the fridge to recover
        logging.info(f"Ramping field to the starting value {field_array[0]} T...")
        B_z(field_array[0])
        if _extra_initial_wait:
            logging.info(f"Waiting an extra {_extra_initial_wait} s after the initial field ramp...")
            time.sleep(_extra_initial_wait)

        # The gate is always 'outside' the bias: gate to its start value first (bias still off),
        # then switch the bias output on (at 0 V DC, AC enabled if lock-in) and ramp it up.
        V_g(gate_array[0])
        bias_output_on(mfli, config.mfli)
        V_sd(bias_value)
        logging.info(f"Ready to begin measurement.")

        with meas.run() as datasaver:
            logging.debug(f"Adding metadata to the dataset: {full_metadata}")
            add_metadata(datasaver.dataset, full_metadata)

            # Field sweep loop
            for i, B in enumerate(tqdm(field_array, desc="Sweeping field")):
                B_z(B)                    # limit check, ramp, wait for HOLD, sanity check, short settle
                time.sleep(field_pause)   # extra pause, e.g. for MXC heating to settle
                datasaver.add_result((B_z, B), (B_measured, grpz.field()))

                # Gate sweep loop
                for j, Vg in enumerate(tqdm(gate_array, desc="Sweeping gate voltage", leave=False)):
                    V_g(Vg)  # Set the gate voltage

                    # If this this is the first point measured at a given field value, wait an extra conservative settling time before taking the first measurement
                    if j == 0:
                        logging.debug(f"Waiting {4*settling_time:.3f} s for system to settle before taking the first measurement at B={B:.3f} T...")
                        time.sleep(settling_time * 4)
                    # Otherwise, wait the standard settling time between steps
                    else:
                        time.sleep(settling_time)

                    # One demod sample -> I or dI/dV, X, Y, R, phase
                    datasaver.add_result(
                            (V_g, Vg),
                            (B_z, B),
                            *readout.read(),
                        )

            run_id = datasaver.dataset.run_id
        completed = True

    finally:
        cleanup_steps = []
        # 1. Run did NOT complete (Ctrl+C or any error): stop the magnet FIRST. The iPS keeps ramping
        #    on its own after Python stops, so it must be told to HOLD explicitly.
        if not completed:
            cleanup_steps.append(("Hold magnet at its current field", lambda: hold_field(grpz)))
        # 2. Bias and gate: always back to safe values (gate only once the bias is at 0)
        def gate_to_end():
            require_bias_zero(mfli)
            V_g(end_gate_value)

        cleanup_steps += [
            ("Ramp bias to 0 V",       lambda: V_sd(0.0)),
            ("Switch bias output off", lambda: bias_output_off(mfli)),
            ("Ramp gate to end value", gate_to_end),
        ]
        # 3. Run COMPLETED: only now ramp the field to its end value. This can take minutes, so it is
        #    the one interruptible step: Ctrl+C here holds the magnet wherever it has got to.
        if completed:
            cleanup_steps.append((f"Ramp field to end value {end_field_value} T",
                                  lambda: B_z(end_field_value),
                                  lambda: hold_field(grpz)))
        run_cleanup(cleanup_steps)

        if not completed:
            logging.warning("Run did not complete: the magnet has been left HOLDING at its current field. "
                            "Ramp it manually when you are ready.")
        print_metadata(full_metadata)
