import time
import logging
import numpy as np

from qcodes.parameters import Parameter
from qcodes.validators import Numbers

from config.mfli_config import MFLIConfig
from config.settings import FILTER, at_values
from config.wiring import AUXOUT_RANGE, connector
from core import ask
from core.safety import UserAbort


def ramp_DC_offset_mfli(param, target_value: float, increment: float, pause_time: float):
    """Ramp the DC offset of an MFLI output (a sigout or an auxout) from where it is now to target_value, in equal
    steps of at most `increment` (V at the output), waiting `pause_time` s after each. A change smaller than one
    increment is made in one go. (engine/preflight.py's _dc_ramp_seconds counts the same waits.)"""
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
            time.sleep(pause_time)

    logging.debug(f"Ramped {param.name} from {current_value}V to {target_value}V in {n_steps} steps with increment {increment}.")


# ======================================================================
#     Bias (sigout DC offset), expressed as the voltage AT THE DEVICE
# ======================================================================

class BiasRange(Numbers):
    """
    The allowed DC bias at the device: within +/- `limit` V, what its output can produce (`why`: what that depends
    on, and what would allow more), and within `limits`, the device's own (low, high, given): device_limits in
    my_setup/device.py, or config/wiring.py's BIAS_LIMITS (given=False). The error message says which one a value
    is outside (the plain QCoDeS message only gives the numbers).
    """

    def __init__(self, limit: float, why: str, limits: tuple = (-np.inf, np.inf, True), name: str = "V_sd"):
        low, high, given = limits
        super().__init__(max(-limit, low), min(limit, high))
        self.limit, self.why, self.limits, self.name = limit, why, limits, name

    def limits_text(self) -> str:
        """e.g. "your limits (-0.5, 0.5) V (device_limits['V_sd'] in my_setup/device.py)"."""
        low, high, given = self.limits
        where = f"device_limits['{self.name}'] in my_setup/device.py"
        return (f"your limits ({low:g}, {high:g}) V ({where})" if given else
                f"a bias's default limits ({low:g}, {high:g}) V (to set your own: {where})")

    def validate(self, value, context: str = "") -> None:
        try:
            super().validate(value, context)
        except ValueError:
            if not abs(value) <= self.limit:
                raise ValueError(f"{self.name} = {value:.6g} V at the device is outside the allowed range of "
                                 f"±{self.limit:.6g} V. {self.why}. This value has not been sent.") from None
            raise ValueError(f"{self.name} = {value:.6g} V at the device is outside {self.limits_text()}. This value "
                             f"has not been sent.") from None


def make_device_bias_parameter(mfli, mfli_config: MFLIConfig,
                               increment: float, pause_time: float,
                               divider: float, name: str = "V_sd", limits: tuple = (-np.inf, np.inf, True)
                               ) -> Parameter:
    """
    QCoDeS Parameter for the DC bias on sigout, in volts AT THE DEVICE.

    Setting it ramps the sigout offset to (value * divider), with `divider` from the wiring.
    `increment` is also in device volts. Values the sigout can't produce within its configured
    range, or outside `limits` (low, high, given: config/wiring.py's limits_of), are refused before anything is
    sent to the instrument.
    """
    sigout = mfli.sigouts[0]

    # The DC offset and the AC excitation share the output range: |V_DC| + V_pk <= range (at the output).
    # Same calculation as the "Max DC bias at device" shown when configuring the MFLI.
    ac_on = not np.isclose(mfli_config.oscillator.frequency, 0.0)
    max_device_bias = mfli_config.sigout.max_device_bias(ac_on, divider)
    if max_device_bias <= 0:
        raise ValueError(f"Sigout range ({mfli_config.sigout.range} V) leaves no room for a DC offset alongside the "
                         f"AC amplitude ({mfli_config.sigout.amplitude_output(divider):.6g} Vpk at the output).")
    rng = mfli_config.sigout.range
    if ac_on:
        why = (f"Why: the DC bias and the AC excitation share the sigout, so |V_DC| + V_pk <= {rng:g} V (the sigout "
               f"range); the AC takes {mfli_config.sigout.amplitude_output(divider):.4g} Vpk of it, and the sigout "
               f"divider is {divider:g}. To allow more: a larger sigout range, a smaller AC amplitude, or a smaller divider")
    else:
        why = (f"Why: the sigout range is {rng:g} V and the sigout divider is {divider:g}. "
               f"To allow more: a larger sigout range or a smaller divider")

    return Parameter(
        name=name,
        label="Source-drain bias (at device)",
        unit="V",
        vals=BiasRange(max_device_bias, why, limits, name),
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


def bias_output_on(mfli, mfli_config: MFLIConfig, divider: float) -> None:
    """
    Switch the bias output on at 0 V DC, then enable the AC excitation (AC mode only).
    Call BEFORE ramping V_sd to its first value. `divider`: the sigout divider from the wiring.

    - Output OFF with a leftover offset: the offset is set to 0 first (nothing reaches the device
      while the output is off), so switching on causes no step.
    - Output already ON: it is left as it is, with a warning; the bias ramp then starts from the
      current offset, so there is no step either.
    """
    sigout = mfli.sigouts[0]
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
#     Gate (auxout DC offset), with the user's device limits
# ======================================================================

# AUXOUT_RANGE (config/wiring.py, imported above): (-10, 10) V, the hardware range of the MFLI auxiliary outputs
GATE_LIMIT_TOL = 1e-6          # V: read-back rounding allowed at a gate limit


class GateParameter(Parameter):
    """A QCoDeS Parameter for a gate output that also remembers its (low, high) limits."""

    def __init__(self, *args, limits: tuple[float, float], **kwargs):
        super().__init__(*args, **kwargs)
        self.limits = limits


def make_gate_parameter(mfli, increment: float, pause_time: float,
                        limits: tuple | None = None, aux_index: int = 0, name: str = "V_g",
                        label: str = "Gate voltage") -> GateParameter:
    """
    QCoDeS Parameter for the gate voltage on an auxout, in V at the auxout.

    Setting it ramps in steps of `increment` (pausing `pause_time` between steps). Values outside
    `limits` (the user's device limits from my_setup/device.py; default: the auxout's +/-10 V range) are refused
    before anything is sent to the instrument.
    """
    lo, hi = limits if limits is not None else AUXOUT_RANGE
    if not (AUXOUT_RANGE[0] <= lo < hi <= AUXOUT_RANGE[1]):
        raise ValueError(f"{name}'s limits {limits} must satisfy {AUXOUT_RANGE[0]} <= low < high <= "
                         f"{AUXOUT_RANGE[1]} V.")
    auxout = mfli.auxouts[aux_index]
    return GateParameter(
        name=name,
        label=label,
        unit="V",
        vals=Numbers(lo, hi),
        set_cmd=lambda v: ramp_DC_offset_mfli(auxout, v, increment=increment, pause_time=pause_time),
        get_cmd=lambda: auxout.offset(),
        limits=(lo, hi),
    )


def check_gate_targets(V_g: GateParameter, targets) -> None:
    """Every gate value a run will visit (incl. the end value) must be within the limits: ValueError if not.
    Needs no instrument (also used by the pre-flight check, engine/preflight.py)."""
    lo, hi = V_g.limits
    targets = np.asarray(targets, dtype=float)
    for value in (float(np.min(targets)), float(np.max(targets))):
        try:
            V_g.validate(value)
        except ValueError:
            what, whose = ("the gate", "your gate") if V_g.name == "V_g" else (V_g.name, f"{V_g.name}'s")
            raise ValueError(f"This run would set {what} to {value:g} V, outside {whose} limits ({lo:g}, {hi:g}) V "
                             f"(device_limits in my_setup/device.py). Nothing has been moved.") from None


def check_gate_before_start(mfli, V_g: GateParameter, targets, *, increment: float, pause_time: float,
                            aux_index: int = 0, bias_zero_check=None) -> None:
    """
    Call BEFORE anything moves.

    1. Every gate value the run will visit (`targets`, including the end value) must be within the
       limits; otherwise the run is refused (ValueError) and nothing moves.
    2. If the gate is ALREADY outside the limits (e.g. set by hand in LabOne), the run does not start
       until that is resolved. The user can:
         [r] ramp it to the nearest limit, following the usual rules (only with the bias at 0);
         [m] fix it themselves (LabOne, by hand...), then press Enter to re-check;
         [a] abort the run.
    `bias_zero_check`: raises if the DC bias isn't at 0 (from the wiring; default: the sigout offset).
    """
    bias_zero_check = bias_zero_check or (lambda: require_bias_zero(mfli))
    lo, hi = V_g.limits
    check_gate_targets(V_g, targets)
    # The words: for V_g as they have always been; for a gate in more_outputs (stage 4), by its name
    named = V_g.name != "V_g"
    gate = V_g.name if named else "the gate"

    auxout = mfli.auxouts[aux_index]
    current = auxout.offset()
    # A read-back a hair beyond the limit (e.g. 6.0000002 V after ramping to exactly 6 V) counts as at the limit
    while not (lo - GATE_LIMIT_TOL <= current <= hi + GATE_LIMIT_TOL):
        nearest = min(max(current, lo), hi)
        choice = ask.choose(
            "gate_outside_limits",
            f"\n[WARNING] {gate[0].upper() + gate[1:]} (auxout {aux_index}) is currently at {current:.6g} V, OUTSIDE "
            f"{'its' if named else 'your gate'} limits ({lo:g}, {hi:g}) V. The run will not start until this is "
            f"resolved.\n"
            f"  [r] ramp {gate} to the nearest limit, {nearest:g} V (steps of {increment:g} V, "
            f"{'every bias' if named else 'bias'} must be at 0)\n"
            f"  [m] I'll fix it myself (LabOne, by hand...), then re-check\n"
            f"  [a] abort the run",
            options=("r", "m", "a"), prompt="Choose r / m / a: ", safe="a")
        if choice == "r":
            try:
                bias_zero_check()
            except RuntimeError as e:
                ask.tell(f"--> Can't ramp {gate} now: {e} {gate[0].upper() + gate[1:]} is only moved with "
                         f"{'every' if named else 'the'} bias at 0. Choose m or a.")
                continue
            logging.info(f"Ramping {gate} from {current:.6g} V to {nearest:g} V...")
            ramp_DC_offset_mfli(auxout, nearest, increment=increment, pause_time=pause_time)
        elif choice == "m":
            ask.wait("gate_fix_by_hand", "Fix the gate, then press Enter to re-check: ")
        else:   # "a" (ask.choose only returns one of the options)
            raise UserAbort(f"{V_g.name if named else 'gate'} at {current:.6g} V is outside "
                            f"{'its' if named else 'the gate'} limits ({lo:g}, {hi:g}) V")
        current = auxout.offset()


# ======================================================================
#     DC bias from an auxout (wirings "aux_dc_external" and "aux_dc_add")
# ======================================================================

SIGOUT_ADD_LIMIT = 10.0   # V, largest |DC + AC| allowed at the sigout with 'add' on (~12 V measured: kept conservative)


def make_aux_bias_parameter(mfli, aux_index: int, increment: float, pause_time: float,
                            divider: float, ac_peak_output: float = 0.0, name: str = "V_sd",
                            limits: tuple = (-np.inf, np.inf, True), label: str = "Source-drain bias (at device)"
                            ) -> Parameter:
    """
    QCoDeS Parameter for a DC bias on an auxout, in volts AT THE DEVICE.

    Setting it ramps the auxout offset to (value * divider), in steps of (increment * divider);
    `increment` is in device volts, `divider` is the DC path's divider from the wiring (for "add":
    the sigout's). Values beyond the auxout's +/-10 V range are refused before anything is sent.

    `ac_peak_output` (V peak at the sigout): only for "add", where the aux DC and the AC come out of the
    SAME sigout. Then |V_DC| + V_pk must stay within SIGOUT_ADD_LIMIT, or the output clips (the bias at
    the device would be wrong), so the largest allowed DC is reduced by the AC peak. 0 otherwise.
    `limits` (low, high, given: config/wiring.py's limits_of): the device's own, at the device.
    """
    auxout = mfli.auxouts[aux_index]
    max_output_dc = min(AUXOUT_RANGE[1], SIGOUT_ADD_LIMIT - ac_peak_output) if ac_peak_output else AUXOUT_RANGE[1]
    if max_output_dc <= 0:
        raise ValueError(f"The AC amplitude ({ac_peak_output:.6g} Vpk at the sigout) leaves no room for a DC bias "
                         f"with 'add' (|V_DC| + V_pk <= {SIGOUT_ADD_LIMIT:g} V at the sigout).")
    max_device_bias = max_output_dc / divider
    if ac_peak_output:
        why = (f"Why: the DC from {connector(f'aux{aux_index}')} and the AC excitation are added in the same sigout "
               f"('add'), so "
               f"|V_DC| + V_pk <= {SIGOUT_ADD_LIMIT:g} V there; the AC takes {ac_peak_output:.4g} Vpk of it, and the "
               f"divider is {divider:g}. To allow more: a smaller AC amplitude or a smaller divider")
    else:
        why = (f"Why: {connector(f'aux{aux_index}')} can output at most ±{AUXOUT_RANGE[1]:g} V and its divider is "
               f"{divider:g}. "
               f"To allow more: a smaller divider")
    return Parameter(
        name=name,
        label=label,
        unit="V",
        vals=BiasRange(max_device_bias, why, limits, name),
        set_cmd=lambda v: ramp_DC_offset_mfli(auxout, v * divider,
                                              increment=increment * divider, pause_time=pause_time),
        get_cmd=lambda: auxout.offset() / divider,
    )


def _aux_is_manual(auxout) -> bool:
    """True if the auxout is in manual mode (zhinst-toolkit may return an enum, an int or a string)."""
    value = auxout.outputselect()
    if isinstance(value, str):
        return value.strip().lower() in ("manual", "-1")
    return int(value) == -1


AUX_TO_MANUAL_MAX_JUMP = 10e-3   # V: switch an auxout to manual without asking if its output moves by at most this


def take_manual_control(mfli, aux_index: int, max_jump: float = AUX_TO_MANUAL_MAX_JUMP) -> None:
    """
    Put an auxout in manual mode (needed for any role): outputselect = manual (-1).

    LabOne starts the auxouts on demodulator signals: output = (signal + preoffset) x scale + offset. In manual
    mode, with the preoffset set to 0, the output is just the offset, which is what the code then ramps.
    Switching changes the output from what it is now to that offset. If the change is at most `max_jump`
    (e.g. an auxout showing lock-in noise), the switch is made straight away and logged; a bigger change is
    asked about first ("aux_to_manual": switch anyway, or abort and do it in LabOne).
    """
    auxout, name = mfli.auxouts[aux_index], connector(f"aux{aux_index}")      # e.g. "Aux Out 3 (aux2)"
    if _aux_is_manual(auxout):
        return
    try:
        present, offset = float(auxout.value()), float(auxout.offset())
        preoffset, scale = float(auxout.preoffset()), float(auxout.scale())
    except Exception as e:
        raise RuntimeError(f"{name} is in demodulator mode and its state could not be read "
                           f"({type(e).__name__}: {e}). Set it to manual in LabOne (Aux tab), then run again.") from None
    # In manual mode the output is first offset + preoffset x scale, then offset once the preoffset is zeroed
    jump = max(abs(offset + preoffset * scale - present), abs(offset - present))
    if jump > max_jump:
        choice = ask.choose(
            "aux_to_manual",
            f"\n[WARNING] {name} is in demodulator mode (LabOne's default), outputting {present:.6g} V. In manual "
            f"mode it will output its offset, {offset:.6g} V: a change of up to {jump:.6g} V on whatever it is "
            f"connected to.\n  [s] switch it to manual now\n  [a] abort (set it in LabOne yourself)",
            options=("s", "a"), prompt="Choose s / a: ", safe="a")
        if choice == "a":
            raise UserAbort(f"{name} left in demodulator mode")
    logging.info(f"{name}: demodulator mode -> manual (output {present:.4g} V -> {offset:.4g} V).")
    auxout.outputselect("manual")
    auxout.preoffset(0.0)
    auxout.scale(1)


# ======================================================================
#     Demodulator readout: X, Y, R, phase and I or dI/dV from ONE sample
# ======================================================================

class MFLIReadout:
    """
    Reads demodulator 0 once and returns every derived quantity from that same sample,
    so all the values in a row of the dataset belong to the same moment in time.

    Usage, e.g. in a script of your own (the engine makes one through engine/acquire.py's Demod, and registers
    readout.parameters itself):
        readout = MFLIReadout(mfli, config.mfli, wiring.amp_sensitivity)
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

    def __init__(self, mfli, mfli_config: MFLIConfig, amp_sensitivity: float | None = None):
        """`amp_sensitivity`: the current preamp's sensitivity in A/V (from my_setup/device.py), needed when reading sigin."""
        self._demod = mfli.demods[0]
        self._cfg = mfli_config

        self.input_type = mfli_config.demod.input_type
        self.is_dc = bool(np.isclose(mfli_config.oscillator.frequency, 0.0))
        # V -> A conversion for an external current preamp on sigin. With currin the demod reads amps directly.
        if self.input_type == "sigin":
            if amp_sensitivity is None or not amp_sensitivity > 0:
                raise ValueError("The demodulator reads the signal input (sigin), so the current preamp's sensitivity "
                                 "is needed: set `amp_sensitivity` (A/V) in the WIRING section of my_setup/device.py.")
            self.amp_sensitivity = float(amp_sensitivity)
        else:
            self.amp_sensitivity = 1.0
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

    def set_excitation(self, amplitude_device: float) -> None:
        """The AC amplitude now at the device (V peak), after the engine has changed it (a lock-in amplitude axis):
        dI/dV is divided by it from the next reading on."""
        if self.is_dc or not amplitude_device > 0:
            raise ValueError(f"An excitation of {amplitude_device!r} V for a {'DC' if self.is_dc else 'lock-in'} "
                             f"readout: only a lock-in readout's amplitude changes, and it must be above 0.")
        self.excitation_at_device = float(amplitude_device)

    def set_filter(self, setting: str, value: float) -> None:
        """A lock-in time constant, order or settle axis (the engine): the filter from the next point on. The time
        constant and the order are sent to the demodulator; settle is only the wait, so nothing is sent for it. The
        wait per point (settling_time) follows. The value is checked first, like one written in lockin=: nothing is
        sent if it isn't allowed. (The settings this readout was given are left as they are: it keeps its own copy.)"""
        if setting not in FILTER:
            raise ValueError(f"lockin.{setting} isn't a setting of the demodulator's filter ({', '.join(FILTER)}).")
        self._cfg = at_values(self._cfg, {setting: value}, f"lockin.{setting}")
        if setting == "time_constant":
            self._demod.timeconstant(self._cfg.demod.filter_time_constant)
        elif setting == "order":
            self._demod.order(self._cfg.demod.filter_order)          # (checked: a whole number, 1 to 8)

    @property
    def parameters(self) -> list[Parameter]:
        """Primary readout first, so plottr lists it at the top."""
        return [self.primary, self.X, self.Y, self.R, self.phase]

    @property
    def settling_time(self) -> float:
        """Seconds to wait after a setpoint change: filter TC x chosen multiple, plus 5 ms for communication overhead.
        With the filter in force now (set_filter changes it)."""
        return self.settling_for(self._cfg)

    @staticmethod
    def settling_for(mfli_config: MFLIConfig) -> float:
        """settling_time for these settings, without a lock-in (e.g. for the pre-flight check)."""
        return 5e-3 + mfli_config.demod.filter_time_constant * mfli_config.demod.filter_settling_tc_multiple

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
            meta["oscillator_amplitude_device"] = float(self.excitation_at_device)
            # (sigout_divider and oscillator_amplitude_output depend on the wiring: see MFLIOutputs.metadata)
        return meta
