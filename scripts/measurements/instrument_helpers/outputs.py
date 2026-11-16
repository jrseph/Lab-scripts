"""
The MFLI outputs for one measurement, set up from the wiring in main.py.

Measurement scripts use this instead of choosing outputs themselves:

    outputs = MFLIOutputs(mfli, wiring, config.mfli, voltage_steps, device_limits)
    V_sd, V_g = outputs.V_sd, outputs.V_g          # QCoDeS parameters, whichever outputs play these roles
    outputs.check_gate_before_start([...])         # gate limits, before anything moves
    ...
    V_g(first_gate); outputs.bias_on(); V_sd(first_bias)      # gate outside the bias
    ...
    finally:
        run_cleanup(outputs.safe_exit_steps(end_gate_value))   # bias to 0 -> off -> gate to end

So a new wiring arrangement (or, later, a different instrument as the gate) needs no change to the
measurement scripts.
"""

import numpy as np

from config.mfli_config import MFLIConfig
from config.wiring import Wiring
from measurements.instrument_helpers.mfli import (GateParameter, make_device_bias_parameter, make_gate_parameter,
                                                  check_gate_before_start, bias_output_on, bias_output_off,
                                                  require_bias_zero)


class MFLIOutputs:
    def __init__(self, mfli, wiring: Wiring, mfli_config: MFLIConfig, voltage_steps: dict,
                 device_limits: dict | None = None):
        self.mfli = mfli
        self.wiring = wiring
        self._cfg = mfli_config
        self.ac_on = not np.isclose(mfli_config.oscillator.frequency, 0.0)

        self.gate_increment = voltage_steps.get("gate_increment", 100e-3)   # V
        self.gate_pause = voltage_steps.get("gate_pause", 50e-3)            # s
        # No fallback for the bias step: it is in device volts, and a wrong default could mean huge output steps.
        bias_increment = voltage_steps["bias_increment"]                    # V at device
        bias_pause = voltage_steps.get("bias_pause", 50e-3)                 # s

        if wiring.V_sd.kind != "sigout":
            raise NotImplementedError(f"DC bias from {wiring.V_sd.label!r} is not implemented yet. "
                                      f"Use the 'standard' wiring (V_sd on the sigout) for now.")

        # The AC excitation must fit in the sigout range on its own (|V_DC| + V_pk is checked by V_sd)
        if self.ac_on:
            mfli_config.sigout.check_amplitude_fits(wiring.divider("V_ac"))

        # --- V_sd: DC offset on the sigout, in volts AT THE DEVICE ---
        self.V_sd = make_device_bias_parameter(mfli, mfli_config, increment=bias_increment, pause_time=bias_pause,
                                               divider=wiring.divider("V_sd"))

        # --- V_g: an auxout, within the device limits ---
        self._V_g = None
        if wiring.V_g is not None:
            self._V_g = make_gate_parameter(mfli, self.gate_increment, self.gate_pause,
                                            limits=(device_limits or {}).get("V_g"),
                                            aux_index=wiring.V_g.aux_index)

    @property
    def V_g(self) -> GateParameter:
        if self._V_g is None:
            raise ValueError("This measurement needs a gate, but the wiring in main.py has no V_g.")
        return self._V_g

    def check_gate_before_start(self, targets) -> None:
        """Gate limits for every gate value of the run (incl. the end value), before anything moves."""
        check_gate_before_start(self.mfli, self.V_g, targets, increment=self.gate_increment,
                                pause_time=self.gate_pause, aux_index=self.wiring.V_g.aux_index)

    def bias_on(self) -> None:
        """Switch the bias output on at 0 V DC (AC enabled in lock-in mode). Call BEFORE ramping V_sd up."""
        bias_output_on(self.mfli, self._cfg, divider=self.wiring.divider("V_sd"))

    def bias_off(self) -> None:
        """AC off, then the bias output off (only if the DC is at 0). Call AFTER ramping V_sd to 0."""
        bias_output_off(self.mfli)

    def require_bias_zero(self) -> None:
        require_bias_zero(self.mfli)

    def safe_exit_steps(self, end_gate_value: float | None = None) -> list:
        """The run_cleanup steps for these outputs: bias to 0 -> bias off -> gate to its end value."""
        steps = [
            ("Ramp bias to 0 V",       lambda: self.V_sd(0.0)),
            ("Switch bias output off", self.bias_off),
        ]
        if end_gate_value is not None:
            def gate_to_end():
                self.require_bias_zero()   # only move the gate once the bias is at 0
                self.V_g(end_gate_value)
            steps.append(("Ramp gate to end value", gate_to_end))
        return steps

    def metadata(self) -> dict:
        """Wiring and the output-side values that depend on it."""
        meta = self.wiring.metadata()
        if self.ac_on:
            meta["oscillator_amplitude_output"] = float(self._cfg.sigout.amplitude_output(self.wiring.divider("V_ac")))
        return meta
