import time
import logging
import numpy as np

from qcodes import Parameter
from qcodes.validators import Numbers

from config.mfli_config import MFLIConfig


def ramp_DC_offset_mfli(param, target_value: float, increment: float, pause_time: float):

    current_value = param.offset()
    diff = abs(target_value - current_value)

    if diff < increment:
        param.offset(target_value)
        return
    elif diff >= increment:
        n_steps = int(np.ceil(diff / increment))
        vals = np.linspace(current_value, target_value, n_steps + 1)[1:]  # Exclude the first value (current_value)
        for v in vals:
            param.offset(v)
            time.sleep(pause_time)  # Adjust the sleep time as needed

    logging.debug(f"Ramped {param.name} from {current_value}V to {target_value}V in {n_steps} steps with increment {increment}.")


# ======================================================================
#     Bias (sigout DC offset), expressed as the voltage AT THE DEVICE
# ======================================================================

def make_device_bias_parameter(mfli, mfli_config: MFLIConfig,
                               increment: float, pause_time: float,
                               name: str = "V_sd") -> Parameter:
    """
    QCoDeS Parameter for the DC bias on sigout, in volts AT THE DEVICE.

    Setting it ramps the sigout offset to (value * divider). `increment` is also in
    device volts. Values the sigout can't produce within its configured range are
    refused before anything is sent to the instrument.
    """
    sigout = mfli.sigouts[0]
    divider = mfli_config.sigout.divider

    # The DC offset and the AC excitation share the output range: |V_DC| + V_pk <= range (at the output).
    # Same calculation as the "Max DC bias at device" shown when configuring the MFLI.
    ac_on = not np.isclose(mfli_config.oscillator.frequency, 0.0)
    max_device_bias = mfli_config.sigout.max_device_bias(ac_on)
    if max_device_bias <= 0:
        raise ValueError(f"Sigout range ({mfli_config.sigout.range} V) leaves no room for a DC offset "
                         f"alongside the AC amplitude ({mfli_config.sigout.amplitude_output} Vpk at the output).")

    return Parameter(
        name=name,
        label="Source-drain bias (at device)",
        unit="V",
        vals=Numbers(-max_device_bias, max_device_bias),
        set_cmd=lambda v: ramp_DC_offset_mfli(sigout, v * divider,
                                              increment=increment * divider, pause_time=pause_time),
        get_cmd=lambda: sigout.offset() / divider,
    )


# ======================================================================
#     Switching the bias output on and off (the ONE place this is done)
# ======================================================================
#
# What reaches the device:  master switch (sigout.on)  x  [ DC offset  +  AC oscillator (if enables[0]) ]
# So the master switch must only ever change state while the DC offset is 0:
#     start of a measurement:  gate to start  ->  bias_output_on()  ->  ramp V_sd up
#     end of a measurement:    ramp V_sd to 0  ->  bias_output_off()  ->  gate to end (only if the bias is at 0)

BIAS_ZERO_TOL = 1e-4   # V at the sigout: an offset this small counts as "at 0"


def bias_output_on(mfli, mfli_config: MFLIConfig) -> None:
    """
    Switch the bias output on at 0 V DC, then enable the AC excitation (AC mode only).
    Call BEFORE ramping V_sd to its first value.

    - Output OFF with a leftover offset: the offset is set to 0 first (nothing reaches the device
      while the output is off), so switching on causes no step.
    - Output already ON: it is left as it is, with a warning; the bias ramp then starts from the
      current offset, so there is no step either.
    """
    sigout = mfli.sigouts[0]
    divider = mfli_config.sigout.divider
    offset = sigout.offset()

    if sigout.on():
        if abs(offset) > BIAS_ZERO_TOL:
            logging.warning(f"Bias output is already ON with an offset of {offset:.6g} V at the sigout "
                            f"({offset / divider:.6g} V at the device). Carrying on from there: the bias "
                            f"will be ramped from its current value.")
    else:
        if abs(offset) > BIAS_ZERO_TOL:
            logging.info(f"Bias output is off with a leftover offset of {offset:.6g} V; setting it to 0 "
                         f"before switching on (nothing reaches the device while the output is off).")
            sigout.offset(0.0)
        sigout.on(True)

    if not np.isclose(mfli_config.oscillator.frequency, 0.0):
        sigout.enables[0].value(True)   # AC excitation on (small by choice, so no ramp needed)


def require_bias_zero(mfli) -> None:
    """Raise if the sigout DC offset is not at 0 (used to keep the gate 'outside' the bias)."""
    offset = mfli.sigouts[0].offset()
    if abs(offset) > BIAS_ZERO_TOL:
        raise RuntimeError(f"The bias offset is {offset:.6g} V at the sigout, not 0.")


def bias_output_off(mfli) -> None:
    """
    Disable the AC excitation, then switch the bias output off. Call AFTER ramping V_sd to 0.

    The AC excitation is always switched off (small by choice, so no step to worry about).
    The master switch is only switched off if the DC offset is at 0: if it isn't (e.g. the ramp to 0
    failed), this raises and leaves the output ON, because switching off would put a step on the device.
    """
    sigout = mfli.sigouts[0]
    sigout.enables[0].value(False)   # AC excitation off
    try:
        require_bias_zero(mfli)
    except RuntimeError as e:
        raise RuntimeError(f"{e} The AC excitation is off, but the bias output has been left ON to avoid "
                           f"a DC step at the device; ramp the offset to 0 by hand, then switch the output off.") from None
    sigout.on(False)


# ======================================================================
#     Demodulator readout: X, Y, R, phase and I or dI/dV from ONE sample
# ======================================================================

class MFLIReadout:
    """
    Reads demodulator 0 once and returns every derived quantity from that same sample,
    so all the values in a row of the dataset belong to the same moment in time.

    Usage in a measurement script:
        readout = MFLIReadout(mfli, config.mfli)
        readout.register(meas, setpoints=(V_g,))
        ...
        datasaver.add_result((V_g, Vg), *readout.read())

    Primary readout:
      * DC (oscillator at 0 Hz):  I = Y * amp_sensitivity   (Y, because that's where the DC signal appears)
      * AC (lock-in):             dI/dV = I_amplitude / V_excitation_at_device
                                  where I_amplitude = sqrt(2) * R * amp_sensitivity (demod gives RMS)
                                  and   V_excitation_at_device = sigout.amplitude_device from the config
      With currin, the demod already reads amps, so no amp_sensitivity is applied.
    """

    def __init__(self, mfli, mfli_config: MFLIConfig):
        self._demod = mfli.demods[0]
        self._cfg = mfli_config

        self.input_type = mfli_config.demod.input_type
        self.is_dc = bool(np.isclose(mfli_config.oscillator.frequency, 0.0))
        # V -> A conversion for an external current preamp on sigin. With currin the demod reads amps directly.
        self.amp_sensitivity = mfli_config.sigin.amp_sensitivity if self.input_type == "sigin" else 1.0
        self.excitation_at_device = mfli_config.sigout.amplitude_device  # V (amplitude, not RMS)

        if not self.is_dc and self.excitation_at_device == 0:
            raise ValueError("AC measurement selected but the sigout amplitude is zero.")

        raw_unit = "V" if self.input_type == "sigin" else "A"
        self.X = Parameter("demod_X", label="Demod X (RMS)", unit=raw_unit)
        self.Y = Parameter("demod_Y", label="Demod Y (RMS)", unit=raw_unit)
        self.R = Parameter("demod_R", label="Demod R (RMS)", unit=raw_unit)
        self.phase = Parameter("demod_phase", label="Signal phase atan2(Y, X)", unit="deg")
        if self.is_dc:
            self.primary = Parameter("I", label="Current", unit="A")
        else:
            self.primary = Parameter("dIdV", label="Differential conductance", unit="S")

    @property
    def parameters(self) -> list[Parameter]:
        """Primary readout first, so plottr lists it at the top."""
        return [self.primary, self.X, self.Y, self.R, self.phase]

    @property
    def settling_time(self) -> float:
        """Seconds to wait after a setpoint change: filter TC x chosen multiple, plus 5 ms for communication overhead."""
        return 5e-3 + self._cfg.demod.filter_time_constant * self._cfg.demod.filter_settling_tc_multiple

    def register(self, meas, setpoints: tuple) -> None:
        """Register all readout parameters on a QCoDeS Measurement against the given setpoints."""
        for param in self.parameters:
            meas.register_parameter(param, setpoints=setpoints)

    def read(self) -> list[tuple[Parameter, float]]:
        """Take one demod sample and return (parameter, value) pairs ready for datasaver.add_result()."""
        sample = self._demod.sample()
        x = float(sample["x"][0])
        y = float(sample["y"][0])
        r = float(np.hypot(x, y))
        # NOTE: sample["phase"] is the OSCILLATOR's phase at the sample time, not the signal phase.
        phase_deg = float(np.degrees(np.arctan2(y, x)))

        if self.is_dc:
            primary = y * self.amp_sensitivity
        else:
            current_amplitude = np.sqrt(2) * r * self.amp_sensitivity  # RMS -> amplitude, to match sigout amplitude
            primary = current_amplitude / self.excitation_at_device

        return [(self.primary, primary), (self.X, x), (self.Y, y), (self.R, r), (self.phase, phase_deg)]

    def metadata(self) -> dict:
        """Readout settings worth storing with every dataset."""
        cfg = self._cfg
        meta = {
            "mfli_mode": "DC" if self.is_dc else "AC",
            "mfli_input": self.input_type,
            "sigout_divider": float(cfg.sigout.divider),
            "filter_time_constant": float(cfg.demod.filter_time_constant),
            "filter_order": int(cfg.demod.filter_order),
            "filter_settling_tc_multiple": float(cfg.demod.filter_settling_tc_multiple),
            "settling_time_s": float(self.settling_time),   # actual wait per point (first point of a line: 4x)
            "inputs_float": bool(cfg.inputs_float),         # stored as "True" / "False"
        }
        if self.input_type == "sigin":
            meta["amp_sensitivity"] = float(self.amp_sensitivity)
        if not self.is_dc:
            meta["oscillator_frequency"] = float(cfg.oscillator.frequency)
            meta["oscillator_amplitude_output"] = float(cfg.sigout.amplitude_output)
            meta["oscillator_amplitude_device"] = float(self.excitation_at_device)
        return meta
