"""
The MFLI outputs for one measurement, set up from the wiring in my_setup/device.py.

The engine (engine/sweep.py) uses this instead of choosing outputs itself:

    outputs = MFLIOutputs(mfli, wiring, config.mfli, voltage_steps, device_limits)
    V_sd, V_g = outputs.V_sd, outputs.V_g          # QCoDeS parameters, whichever outputs play these roles
    outputs.check_gate_before_start([...])         # gate limits, before anything moves
    ...
    outputs.prepare()                                         # first, before anything else moves
    V_g(first_gate); outputs.bias_on(); V_sd(first_bias)      # gate outside the bias
    ...
    finally:      # (in the safe order: engine/safe_order.py)
        V_sd(0.0); outputs.bias_off(); outputs.require_bias_zero(); V_g(end_gate_value)

The outputs in more_outputs (outputs.named, by name) go the same way by their kind: every gate before every bias
at the start, every bias to 0 V before every gate moves at the end (an auxout has no switch).

So a new wiring arrangement (or, later, a different instrument as the gate) needs no change to the
engine.

Where the DC bias comes from (wiring.V_sd.kind):
  "sigout"   the sigout's DC offset, together with the AC (wiring "standard")
  "aux"      an auxout, summed EXTERNALLY with the divided sigout AC ("aux_dc_external"); the sigout
             carries only the AC, so its DC offset is kept at 0. It is switched on (at 0 V) in DC runs
             too, so the summing network, and so the DC divider, is the same in DC and lock-in runs.
  "aux_add"  an auxout cabled into Aux In 1 and ADDED onto the sigout by the MFLI ("aux_dc_add");
             the sigout's own DC offset is kept at 0. Whether the added DC still reaches the device
             with the sigout switched off is not assumed: the aux DC is always ramped, never jumped.
             The aux DC and the AC come out of the same sigout, so |V_DC| + V_pk <= 10 V is enforced.
"""

import logging

import numpy as np

from config.mfli_config import MFLIConfig
from config.wiring import Wiring, connector, limits_of, step_settings
from measurements.instrument_helpers.mfli import (BIAS_ZERO_TOL, BiasRange, GateParameter, make_device_bias_parameter,
                                                  make_aux_bias_parameter, make_gate_parameter,
                                                  check_gate_before_start, check_gate_targets, bias_output_on,
                                                  bias_output_off, require_bias_zero)


class MFLIOutputs:
    def __init__(self, mfli, wiring: Wiring, mfli_config: MFLIConfig, voltage_steps: dict,
                 device_limits: dict | None = None, *, offline: bool = False):
        """
        offline=True: only build the parameters and their limits, without reading the instrument (for the
        pre-flight check, engine/preflight.py). Such an object must not be used to move anything.
        """
        self.mfli = mfli
        self.wiring = wiring
        self._cfg = mfli_config
        self.ac_on = not np.isclose(mfli_config.oscillator.frequency, 0.0)
        self.kind = wiring.V_sd.kind
        self._sigout = mfli.sigouts[0]

        self.gate_increment = voltage_steps.get("gate_increment", 100e-3)   # V
        self.gate_pause = voltage_steps.get("gate_pause", 50e-3)            # s
        # No fallback for the bias step: it is in device volts, and a wrong default could mean huge output steps.
        bias_increment = voltage_steps["bias_increment"]                    # V at device
        bias_pause = voltage_steps.get("bias_pause", 50e-3)                 # s
        self.bias_increment, self.bias_pause = bias_increment, bias_pause

        # The AC excitation must fit in the sigout range on its own (with the DC on the sigout, |V_DC| + V_pk
        # is checked by V_sd; with the DC on an auxout, the sigout only carries the AC)
        if self.ac_on:
            mfli_config.sigout.check_amplitude_fits(wiring.divider("V_ac"))

        # --- V_sd, in volts AT THE DEVICE, within its limits (device_limits, or a bias's default) ---
        bias_limits = limits_of(wiring, "V_sd", device_limits)
        if self.kind == "sigout":
            self.V_sd = make_device_bias_parameter(mfli, mfli_config, increment=bias_increment, pause_time=bias_pause,
                                                   divider=wiring.divider("V_sd"), limits=bias_limits)
            self._dc_aux = None
        else:
            self._dc_aux = mfli.auxouts[wiring.V_sd.aux_index]
            # "add": the aux DC and the AC share the sigout, so the AC peak takes up some of its room
            ac_peak = (mfli_config.sigout.amplitude_output(wiring.divider("V_ac"))
                       if self.kind == "aux_add" and self.ac_on else 0.0)
            self.V_sd = make_aux_bias_parameter(mfli, wiring.V_sd.aux_index, increment=bias_increment,
                                                pause_time=bias_pause, divider=wiring.divider("V_sd"),
                                                ac_peak_output=ac_peak, limits=bias_limits)
            # The sigout must carry no DC of its own in these wirings: refuse NOW, before anything moves
            if not offline:
                self._sigout_dc_must_be_zero()

        # --- V_g: an auxout, within the device limits ---
        self._V_g = None
        if wiring.V_g is not None:
            self._V_g = make_gate_parameter(mfli, self.gate_increment, self.gate_pause,
                                            limits=(device_limits or {}).get("V_g"),
                                            aux_index=wiring.V_g.aux_index)

        # --- The outputs in more_outputs (docs/design_controls.md, stage 4), each by its kind on its auxout, in its
        #     own steps and limits: a bias in volts at the device, a gate at its output. (Built for their limits,
        #     which the pre-flight checks; moving them is stage 4, step 3.) ---
        self.named = {}
        self.named_steps = {}     # name -> (increment, pause) as used: in V at the device for a bias (the estimate's)
        self.named_limits = {}    # name -> (low, high) it is held to: in V at the device for a bias
        for name, out in wiring.more_outputs.items():
            increment, pause = step_settings(wiring, name, voltage_steps)
            if out.kind == "gate":
                increment = self.gate_increment if increment is None else increment
                pause = self.gate_pause if pause is None else pause
                self.named[name] = make_gate_parameter(
                    mfli, increment, pause, limits=(device_limits or {}).get(name), aux_index=out.route.aux_index,
                    name=name, label=f"{name} (a gate)")
                limits = self.named[name].limits
            else:
                pause = bias_pause if pause is None else pause
                limits = limits_of(wiring, name, device_limits)
                self.named[name] = make_aux_bias_parameter(
                    mfli, out.route.aux_index, increment=increment, pause_time=pause,
                    divider=wiring.divider(name), name=name, limits=limits, label=f"{name} (a bias, at the device)")
            self.named_steps[name] = (increment, pause)
            self.named_limits[name] = (float(limits[0]), float(limits[1]))

    @property
    def V_g(self) -> GateParameter:
        if self._V_g is None:
            raise ValueError("This measurement needs a gate, but the wiring in my_setup/device.py has no V_g.")
        return self._V_g

    def check_gate_before_start(self, targets, name: str = "V_g", used=()) -> None:
        """A gate's limits for every value of the run (incl. the end value), before anything moves. One already
        outside them is moved back only with every bias the measurement uses at 0 V (V_sd, and the biases among
        `used`, the outputs in more_outputs it uses). name: V_g, or a gate in more_outputs."""
        if name == "V_g":
            gate, increment, pause = self.V_g, self.gate_increment, self.gate_pause
        else:
            gate, (increment, pause) = self.named[name], self.named_steps[name]
        check_gate_before_start(self.mfli, gate, targets, increment=increment, pause_time=pause,
                                aux_index=self.wiring.route_of(name).aux_index,
                                bias_zero_check=lambda: self.biases_at_zero(used))

    def check_values(self, name: str, values) -> None:
        """Every value an output in more_outputs will take (a gate's end value too) within its limits and its output's
        range: ValueError if not. The pre-flight (engine/preflight.py) makes the same check."""
        parameter = self.named[name]
        if isinstance(parameter, GateParameter):
            check_gate_targets(parameter, values)
        else:
            for value in sorted({float(np.min(values)), float(np.max(values))}):
                parameter.validate(value)

    # ---------------------------------------------------------------- switching on and off

    def _sigout_dc_must_be_zero(self) -> None:
        """With the DC bias on an auxout, the sigout must carry no DC of its own while it is on."""
        if self._sigout.on() and abs(self._sigout.offset()) > BIAS_ZERO_TOL:
            raise RuntimeError(f"The sigout is ON with a DC offset of {self._sigout.offset():.6g} V, but in this "
                               f"wiring ({self.wiring.V_sd.label} carries the DC bias) the sigout must carry no DC. "
                               f"Ramp it to 0 first (e.g. run make_safe.py).")

    def prepare(self, used=()) -> None:
        """
        Call FIRST in the measurement (before the gate moves). used: the outputs in more_outputs it uses.

        "aux_dc_add" with the sigout off: a DC left on the aux may or may not reach the device (it depends on
        whether the MFLI's adder is cut by the sigout switch, which isn't assumed), so it is ramped to 0
        before the gate moves. In every other case the bias is carried on from wherever it is.

        If the bias output is already ON with a DC on it, that DC must leave room for the AC (|V_DC| + V_pk
        within the output's limit), or the output would clip as soon as the AC is enabled: refused here.
        """
        if self.kind == "aux_add" and not self._sigout.on() and abs(self._dc_aux.offset()) > BIAS_ZERO_TOL:
            logging.info(f"Ramping {self.wiring.V_sd.label} ({self._dc_aux.offset():.6g} V, left over) to 0 V "
                         f"before the gate moves.")
            self.V_sd(0.0)

        if self.kind in ("sigout", "aux_add") and self._sigout.on():
            present = self.V_sd()
            try:
                self.V_sd.validate(present)
            except ValueError:
                rng = self.V_sd.vals
                if isinstance(rng, BiasRange) and abs(present) <= rng.limit:      # within the range: not the limits
                    raise RuntimeError(f"The bias output is already ON with {present:.6g} V DC at the device, outside "
                                       f"{rng.limits_text()}. The measurement doesn't start: the cleanup now ramps "
                                       f"the bias to 0 V and switches it off.") from None
                limit, why = ((f"±{rng.limit:.6g} V", f" {rng.why}.") if isinstance(rng, BiasRange)
                              else ("range", ""))
                raise RuntimeError(f"The bias output is already ON with {present:.6g} V DC at the device, beyond the "
                                   f"allowed {limit}: the output would clip once the AC is enabled.{why} Nothing has "
                                   f"been moved. Ramp the DC down first (e.g. make_safe.py).") from None

        # Every bias in more_outputs the measurement uses: brought to 0 V before any gate moves, so that no gate
        # moves with it on (an auxout has no switch). One it doesn't use isn't touched.
        for name in used:
            if self.wiring.kind_of(name) == "bias":
                try:
                    self.require_named_zero(name)
                except RuntimeError as e:
                    logging.info(f"{e} Ramping it to 0 V before any gate moves.")
                    self.named[name](0.0)

    def bias_on(self) -> None:
        """Get the bias path ready, at 0 V DC, with the AC enabled in lock-in mode. Call BEFORE ramping V_sd up."""
        s = self._sigout
        if self.kind == "sigout":
            bias_output_on(self.mfli, self._cfg, divider=self.wiring.divider("V_sd"))
            return

        self._sigout_dc_must_be_zero()
        if self.kind == "aux":
            # External summing: the DC is on the auxout (no switch: ramping V_sd does it); the sigout only
            # carries the AC. The sigout is switched on (at 0 V DC) in DC mode TOO, so the summing network
            # always sees the same, live sigout: the DC divider is then the same in DC and lock-in runs.
            if not s.on():
                if abs(s.offset()) > BIAS_ZERO_TOL:
                    s.offset(0.0)              # output off: nothing reaches the device
                s.on(True)
            if self.ac_on:
                s.enables[0].value(True)
            return

        # "aux_add": the aux DC is added onto the sigout. Never let the aux DC jump: if it isn't at 0 with the
        # sigout off, ramp it to 0 BEFORE switching the sigout on (safe whether or not the adder is switched).
        if s.on():
            if abs(self._dc_aux.offset()) > BIAS_ZERO_TOL:
                logging.warning(f"The sigout is already ON with {self._dc_aux.offset():.6g} V on "
                                f"{self.wiring.V_sd.label} ({self.V_sd():.6g} V at the device). Carrying on from there.")
        else:
            if abs(s.offset()) > BIAS_ZERO_TOL:
                s.offset(0.0)                  # output off: the sigout's own offset doesn't reach the device
            if abs(self._dc_aux.offset()) > BIAS_ZERO_TOL:
                logging.info(f"Ramping {self.wiring.V_sd.label} to 0 V before switching the sigout on.")
                self.V_sd(0.0)
            s.on(True)
        if self.ac_on:
            s.enables[0].value(True)

    def bias_off(self) -> None:
        """AC off, then the sigout off (only with no DC on the bias path). Call AFTER ramping V_sd to 0."""
        if self.kind == "sigout":
            bias_output_off(self.mfli)
            return
        s = self._sigout
        s.enables[0].value(False)              # AC excitation off
        try:
            self.require_bias_zero()
        except RuntimeError as e:
            raise RuntimeError(f"{e} The AC excitation is off, but the sigout has been left as it is to avoid a "
                               f"DC step at the device; ramp the DC to 0 by hand, then switch the sigout off.") from None
        s.on(False)

    def set_amplitude(self, device_volts: float) -> None:
        """
        The AC excitation's amplitude, V peak AT THE DEVICE (sent x the wiring's sigout divider), by a step: a lock-in
        excitation is a small perturbation (a lock-in amplitude axis, docs/design_controls.md, stage 3).

        Never above the amplitude these outputs' limits were worked out for (with an amplitude axis, its largest:
        config/settings.py's at_largest_amplitude), so |V_DC| + V_pk stays within the sigout range.
        """
        largest = self._cfg.sigout.amplitude_device
        if not 0 < device_volts <= largest * (1 + 1e-9):
            raise ValueError(f"AC amplitude {device_volts:.6g} V at the device: the limits were worked out for up to "
                             f"{largest:.6g} V (and it must be above 0). This value has not been sent.")
        self._sigout.amplitudes[0].value(device_volts * self.wiring.divider("V_ac"))

    def set_frequency(self, hz: float) -> None:
        """
        The AC excitation's frequency (the oscillator), by a step (a lock-in frequency axis, docs/design_controls.md,
        stage 3). Only for a lock-in measurement, and always above 0: at 0 the lock-in would measure the current, not
        dI/dV, and the bias path was set up for the AC.
        """
        if not (self.ac_on and hz > 0):
            raise ValueError(f"Lock-in frequency {hz!r} Hz: only a lock-in (AC) measurement's frequency changes, and it "
                             f"must stay above 0. This value has not been sent.")
        self.mfli.oscs[0].freq(float(hz))

    def require_named_zero(self, name: str) -> None:
        """Raise unless the bias `name` in more_outputs is at 0 V (its auxout's offset)."""
        route = self.wiring.route_of(name)
        offset = self.mfli.auxouts[route.aux_index].offset()
        if abs(offset) > BIAS_ZERO_TOL:
            raise RuntimeError(f"{name} ({connector(route.label)}) is at {offset / self.wiring.divider(name):.6g} V "
                               f"at the device, not 0.")

    def biases_at_zero(self, used=()) -> None:
        """Raise unless every bias a measurement uses is at 0 V: V_sd's path, and each bias in more_outputs among
        `used`. Every gate waits for this."""
        self.require_bias_zero()
        for name in used:
            if self.wiring.kind_of(name) == "bias":
                self.require_named_zero(name)

    def require_bias_zero(self) -> None:
        """Raise if any DC is on the bias path (used to keep the gate 'outside' the bias)."""
        if self.kind == "sigout":
            require_bias_zero(self.mfli)
            return
        dc = self._dc_aux.offset()
        if abs(dc) > BIAS_ZERO_TOL:
            raise RuntimeError(f"The DC bias output {self.wiring.V_sd.label} is at {dc:.6g} V, not 0.")
        if abs(self._sigout.offset()) > BIAS_ZERO_TOL:
            raise RuntimeError(f"The sigout has a DC offset of {self._sigout.offset():.6g} V, not 0.")

    def metadata(self) -> dict:
        """Wiring and the output-side values that depend on it."""
        meta = self.wiring.metadata()
        meta["dc_bias_route"] = {"sigout": "sigout offset", "aux": "auxout, summed externally",
                                 "aux_add": "auxout via Aux In 1, added inside the MFLI"}[self.kind]
        if self.ac_on:
            meta["oscillator_amplitude_output"] = float(self._cfg.sigout.amplitude_output(self.wiring.divider("V_ac")))
        for name in self.wiring.more_outputs:       # each output in more_outputs: the steps and limits it is held to
            (increment, pause), (low, high) = self.named_steps[name], self.named_limits[name]
            meta.update({f"{name}_increment": float(increment), f"{name}_pause": float(pause),
                         f"{name}_limit_low": low, f"{name}_limit_high": high})
        return meta
