import logging
from config.user_config import UserConfig
from config.wiring import connector
from measurements.instrument_helpers.mfli import BIAS_ZERO_TOL, take_manual_control


def _reads_on(node) -> bool:
    """Read an on/off node (zhinst-toolkit may return an enum, an int, a bool or a string)."""
    value = node()
    if isinstance(value, str):
        return value.strip().lower() in ("on", "1", "true")
    return bool(int(value))


def _aux_in_1_volts(mfli):
    """The voltage on Aux In 1 (the input 'add' puts onto the sigout), from a demodulator sample; None if unreadable.
    (The sample's 'auxin0' field: CHECK ON HARDWARE that it is Aux In 1.)"""
    try:
        sample = mfli.demods[0].sample()
        return float(sample["auxin0"][0])
    except Exception:
        return None


def _is_floating(node) -> bool:
    """Read a sigin/currin 'float' node."""
    return _reads_on(node)


def apply_input_float(mfli, want_float: bool, bias_aux_index: int | None = None) -> None:
    """
    Set the signal-input grounding (floating or grounded) for BOTH sigin and currin, whose shields are
    linked inside the MFLI. Only changes it if it differs from the instrument's current state, and
    always says what it is doing. Refuses to change it while there is DC on the bias path (the sigout
    offset with the output on, or the DC-bias auxout `bias_aux_index` when the wiring uses one),
    because shifting the input's ground reference could kick a biased device.
    """
    sigin, currin, sigout = mfli.sigins[0], mfli.currins[0], mfli.sigouts[0]
    wanted = "FLOATING" if want_float else "GROUNDED"
    try:
        current = _is_floating(sigin.float)
    except Exception as e:
        logging.warning(f"Could not read the signal-input grounding ({type(e).__name__}: {e}); setting it to {wanted}.")
        current = None

    if current is not None and current == want_float:
        if want_float:
            logging.warning("Signal inputs (sigin AND currin) are FLOATING, as configured. Their shields must stay "
                            "within +/-1 V of ground. Set them back to grounded before disconnecting the device.")
        else:
            logging.debug("Signal inputs are grounded, as configured.")
        return

    if sigout.on() and abs(sigout.offset()) > BIAS_ZERO_TOL:
        raise RuntimeError(f"Not changing the signal inputs to {wanted} while the bias output is ON with a DC offset "
                           f"of {sigout.offset():.6g} V at the sigout. Ramp the bias to 0 first, or set "
                           f"\"float_inputs\" in my_setup/lockin.py to match the instrument's current state.")
    if bias_aux_index is not None and abs(mfli.auxouts[bias_aux_index].offset()) > BIAS_ZERO_TOL:
        raise RuntimeError(f"Not changing the signal inputs to {wanted} while the DC bias output "
                           f"{connector(f'aux{bias_aux_index}')} "
                           f"is at {mfli.auxouts[bias_aux_index].offset():.6g} V. Ramp the bias to 0 first (e.g. "
                           f"make_safe.py), or set \"float_inputs\" in my_setup/lockin.py to match the instrument's "
                           f"current state.")

    if want_float:
        logging.warning("Switching the signal inputs (sigin AND currin) to FLOATING. This is only safe if the device "
                        "was connected in grounded mode, and the shields stay within +/-1 V of ground. "
                        "Set them back to grounded before disconnecting the device.")
    else:
        logging.warning("Switching the signal inputs (sigin AND currin) to GROUNDED.")
    state = "on" if want_float else "off"
    sigin.float(state)
    currin.float(state)


def apply_lockin_config(station, config: UserConfig, wiring) -> None:
    """
    Safely pushes configuration settings from the Pydantic model
    to the MFLI hardware using zhinst-qcodes parameter mappings.
    `wiring` (from my_setup/device.py) says which outputs are used for what, and the dividers.
    """
    # Make sure the MFLI is actually connected
    if "mfli" not in station.components:
        logging.warning("MFLI is not initialized in the current station. Skipping configuration.")
        return

    assert config.mfli is not None, "MFLI configuration is required in the UserConfig for this measurement."

    # The AC amplitude (at the device) x the sigout divider must fit in the sigout range: refuse before sending it
    config.mfli.sigout.check_amplitude_fits(wiring.divider("V_ac"))

    # Name instrument components for easier access
    # The 1st internal oscillator and demodulator are used; which auxout is the gate comes from the wiring.
    mfli = station.mfli
    sigout = mfli.sigouts[0]  # Bias voltage output
    sigin = mfli.sigins[0]    # There is only one sigin, but this is how it is accessed
    currin = mfli.currins[0]  # There is only one currin, but this is how it is accessed
    demod = mfli.demods[0]
    osc = mfli.oscs[0]

    # Apply configuration settings from the UserConfig model to the MFLI instrument

    # -------- Sigout settings --------
    logging.debug("Applying signal output settings")
    # The master switch and DC offset are NOT changed here: the measurements switch the output on/off
    # (bias_output_on / bias_output_off in measurements/instrument_helpers/mfli.py). If the output is
    # already live, carry on from where it is, but say so: the settings below are applied to a live output.
    if sigout.on():
        logging.warning(f"Bias output is already ON (DC offset {sigout.offset():.6g} V at the sigout). "
                        f"Range/diff/50 Ω changes below are applied to the live output, and the AC "
                        f"excitation is switched off until the measurement starts.")
    # Make sure no AC excitation is enabled; the measurement enables it when it starts
    for i in range(4):
        sigout.enables[i].value(False)
        sigout.amplitudes[i].value(0)
    sigout.diff(config.mfli.sigout.diff)
    sigout.imp50(config.mfli.sigout.imp50)
    sigout.range(config.mfli.sigout.range)
    # Config holds the amplitude at the device; the MFLI needs it at the output (x the wiring's sigout divider)
    amplitude_output = config.mfli.sigout.amplitude_output(wiring.divider("V_ac"))
    sigout.amplitudes[0].value(amplitude_output)  # Set the amplitude only; enabled when the measurement starts

    # -------- Oscillator settings --------
    logging.debug("Applying oscillator settings")
    osc.freq(config.mfli.oscillator.frequency)


    # -------- Auxout settings: every auxout in the wiring must be in manual mode --------
    # (V_sd's and V_g's, and every named output's in more_outputs.) LabOne starts them on demodulator signals;
    # take_manual_control only switches one automatically if nothing can jump, otherwise it stops and asks for it
    # to be done in LabOne. An auxout the wiring doesn't use is left as it is.
    routes = [wiring.V_sd, wiring.V_g] + [named.route for named in wiring.more_outputs.values()]
    wired_auxes = sorted({r.aux_index for r in routes if r is not None and r.kind != "sigout"})
    for i in wired_auxes:
        logging.debug(f"Applying auxiliary output settings ({connector(f'aux{i}')}: manual mode)")
        take_manual_control(mfli, i)

    # -------- 'add': Aux In 1 added onto the sigout, only for the "aux_dc_add" wiring --------
    # Changing it adds or removes whatever is on Aux In 1. With the sigout off, or Aux In 1 at ~0 V, that makes no
    # difference at the output, so it is changed straight away. Only a live sigout with DC on Aux In 1 is refused.
    # If 'add' can't be read, it may be about to change, so it is treated as a change.
    want_add = wiring.V_sd.kind == "aux_add"
    try:
        add_now = _reads_on(sigout.add)
    except Exception:
        add_now = None
    if (add_now is None or add_now != want_add) and sigout.on():
        aux_in = _aux_in_1_volts(mfli)
        if aux_in is None or abs(aux_in) > BIAS_ZERO_TOL:
            found = "could not be read" if aux_in is None else f"reads {aux_in:.6g} V"
            now = "unknown: it could not be read" if add_now is None else ("on" if add_now else "off")
            raise RuntimeError(f"The sigout 'add' setting may need to change ({now} -> "
                               f"{'on' if want_add else 'off'}) for this wiring, but the sigout is ON and Aux In 1 "
                               f"{found}: changing it would put a step on the device. Bring that DC to 0 (or switch "
                               f"the sigout off, e.g. with make_safe.py), then run again.")
        logging.info(f"Sigout 'add' {'on' if want_add else 'off'} (Aux In 1 at ~0 V, so nothing changes at the output).")
    sigout.add(want_add)

    # -------- Input grounding (sigin AND currin share it) --------
    apply_input_float(mfli, config.mfli.inputs_float,
                      bias_aux_index=wiring.V_sd.aux_index if wiring.V_sd.kind != "sigout" else None)

    # -------- Sigin settings --------
    logging.debug("Applying signal input settings")
    sigin.on(True)
    sigin.ac(config.mfli.sigin.coupling)
    sigin.imp50(config.mfli.sigin.imp50)
    sigin.diff(config.mfli.sigin.diff)
    sigin.scaling(config.mfli.sigin.scaling)
    sigin.range(config.mfli.sigin.range)

    # -------- Currin settings --------
    logging.debug("Applying current input settings")
    currin.on(True)
    currin.range(config.mfli.currin.range)
    currin.scaling(config.mfli.currin.scaling)

    # -------- Demod settings --------
    logging.debug("Applying demod settings")
    demod.adcselect(f"{config.mfli.demod.input_type}0")  # sigin0 or currin0
    demod.trigger("continuous")
    demod.harmonic(config.mfli.demod.harmonic)
    demod.order(config.mfli.demod.filter_order)
    demod.timeconstant(config.mfli.demod.filter_time_constant)
    demod.sinc(config.mfli.demod.sinc)
    demod.rate(config.mfli.demod.rate)
    # Demod settling time is implemented by a manual pause, not a hardware setting

    logging.debug("Syncing MFLI session to ensure all settings are applied.")
    mfli.session.sync()  # Ensure all settings are applied before proceeding

    logging.debug("MFLI configuration applied.")
