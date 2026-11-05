import logging
import numpy as np
from config.user_config import UserConfig


def apply_lockin_config(station, config: UserConfig) -> None:
    """
    Safely pushes configuration settings from the Pydantic model 
    to the MFLI hardware using zhinst-qcodes parameter mappings.
    """
    # Make sure the MFLI is actually connected
    if "mfli" not in station.components:
        logging.warning("MFLI is not initialized in the current station. Skipping configuration.")
        return
    
    assert config.mfli is not None, "MFLI configuration is required in the UserConfig for this measurement."

    # Name instrument components for easier access
    # Assume we are using 1st auxout (accessed as auxouts[0]) and 1st internal oscillator and demodulator.
    mfli = station.mfli
    sigout = mfli.sigouts[0]  # Bias voltage output
    auxout = mfli.auxouts[0]  # Gate voltage output
    sigin = mfli.sigins[0]    # There is only one sigin, but this is how it is accessed
    currin = mfli.currins[0]  # There is only one currin, but this is how it is accessed
    demod = mfli.demods[0]
    osc = mfli.oscs[0]

    # Apply configuration settings from the UserConfig model to the MFLI instrument
    
    # -------- Sigout settings --------
    logging.info(f"Applying signal output settings")
    # First ensure all signal outputs are off
    for i in range(4):
        sigout.enables[i].value(False)
        sigout.amplitudes[i].value(0)
    sigout.add(False)
    sigout.diff(config.mfli.sigout.diff)
    sigout.imp50(config.mfli.sigout.imp50)
    sigout.range(config.mfli.sigout.range)
    # Config holds the amplitude at the device; the MFLI needs it at the output (x divider)
    sigout.amplitudes[0].value(config.mfli.sigout.amplitude_output)  # Don't turn the output on yet, just set the amplitude
    
    # -------- Oscillator settings --------
    logging.info(f"Applying oscillator settings")
    osc.freq(config.mfli.oscillator.frequency)
    # Now turn on sigout
    if not np.isclose(osc.freq(), 0):
        sigout.enables[0].value(True)


    # -------- Auxout settings --------
    logging.info(f"Applying auxiliary output settings")
    auxout.outputselect("manual")
    auxout.scale(1)

    # -------- Sigin settings --------
    logging.info(f"Applying signal input settings")
    sigin.float("off")
    sigin.on(True)
    sigin.ac(config.mfli.sigin.coupling)
    sigin.imp50(config.mfli.sigin.imp50)
    sigin.diff(config.mfli.sigin.diff)
    sigin.scaling(config.mfli.sigin.scaling)
    sigin.range(config.mfli.sigin.range)

    # -------- Currin settings --------
    logging.info(f"Applying current input settings")
    currin.float("off")
    currin.on(True)
    currin.range(config.mfli.currin.range)
    currin.scaling(config.mfli.currin.scaling)

    # -------- Demod settings --------
    logging.info(f"Applying demod settings")
    demod.adcselect(f"{config.mfli.demod.input_type}0")  # sigin0 or currin0
    demod.trigger("continuous")
    demod.harmonic(config.mfli.demod.harmonic)
    demod.order(config.mfli.demod.filter_order)
    demod.timeconstant(config.mfli.demod.filter_time_constant)
    demod.sinc(config.mfli.demod.sinc)
    demod.rate(config.mfli.demod.rate)
    # Demod settling time is implemented by a manual pause, not a hardware setting

    logging.info("Syncing MFLI session to ensure all settings are applied.")
    mfli.session.sync()  # Ensure all settings are applied before proceeding

    logging.info("MFLI configuration applied successfully.")