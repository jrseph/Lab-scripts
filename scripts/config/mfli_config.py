import numpy as np
from typing import Literal, Optional
from pydantic import BaseModel, Field, ValidationError, model_validator

from config.utils import prompt_user, prompt_select
from reference.MFLI_demod_filter_settling import settling_df

class OscConfig(BaseModel):
    frequency: float

class DemodConfig(BaseModel):
    input_type: Literal["sigin", "currin"]
    harmonic: int = 1
    filter_order: int = 4
    filter_time_constant: float
    filter_settling_tc_multiple: float = 5.0
    sinc: bool = False
    rate: float = 500.0

class SigoutConfig(BaseModel):
    # V PEAK (Vpk, not RMS), AC excitation amplitude AT THE DEVICE (after the divider). The MFLI is sent amplitude_device * divider.
    # Named "_device" on purpose: old configs used "amplitude" for the OUTPUT value, and must not be silently reused.
    amplitude_device: float = Field(ge=0.0)
    add: bool = False
    diff: bool = False
    imp50: bool = False
    range: float = 1.0
    # The divider is NOT stored here any more: it is part of the wiring (`dividers` in main.py).
    # (An old saved `divider` entry is simply ignored when loading.)

    def amplitude_output(self, divider: float) -> float:
        """V peak, AC amplitude actually set on the MFLI sigout, for the sigout divider from the wiring."""
        return self.amplitude_device * divider

    def max_device_bias(self, ac_on: bool, divider: float) -> float:
        """
        V at the device: the largest |DC bias| that still fits in the sigout range (DC bias on the sigout).

        The DC offset and the AC excitation share the output: |V_DC| + V_pk <= range (at the output).
        The AC amplitude only takes up room when the oscillator is on (ac_on).
        """
        headroom = self.range - (self.amplitude_output(divider) if ac_on else 0.0)
        return max(headroom, 0.0) / divider

    def check_amplitude_fits(self, divider: float) -> None:
        """Raise ValueError if the AC amplitude (x divider) doesn't fit in the sigout range on its own."""
        # Special case of |V_DC| + V_pk <= range with V_DC = 0; the full check is done on the V_sd parameter.
        if self.amplitude_output(divider) > self.range:
            raise ValueError(f"AC amplitude at device {self.amplitude_device} Vpk x divider {divider:g} "
                             f"= {self.amplitude_output(divider):.6g} Vpk at the output, which exceeds the sigout "
                             f"range ({self.range} V).")

class SiginConfig(BaseModel):
    range: float = 1.0
    coupling: Literal["ac", "dc"]
    diff: bool = False
    imp50: bool = False
    scaling: float = 1.0
    # The current preamp's sensitivity (A/V) is NOT stored here any more: it is set in main.py next to the
    # wiring (`amp_sensitivity`), because it describes what is connected. (An old saved entry is ignored.)

class CurrinConfig(BaseModel):
    range: float = 1.0
    scaling: float = 1.0

class MFLIConfig(BaseModel):
    oscillator: OscConfig
    demod: DemodConfig
    sigout: SigoutConfig
    sigin: SiginConfig
    currin: CurrinConfig
    # Float the signal-input BNC shields (disconnect them from instrument ground). ONE setting for both
    # sigin and currin: their shields are linked inside the MFLI. Default False (grounded).
    # Manual: max float voltage +/-1 V versus ground; driving the shields to different potentials can damage
    # the instrument. Enable only with the device already connected in grounded mode.
    inputs_float: bool = False

    @classmethod
    def get_defaults(cls) -> "MFLIConfig":
        return cls(
            oscillator=OscConfig(frequency=0.0),
            demod=DemodConfig(
                input_type="sigin", harmonic=1, filter_order=4,
                filter_time_constant=0.01, filter_settling_tc_multiple=5.0, sinc=False, rate=500.0
            ),
            sigout=SigoutConfig(amplitude_device=30e-6),   # 30 uV at the device (x the wiring's divider at the sigout)
            sigin=SiginConfig(coupling="ac", scaling=1.0,   # preamp gain is handled in code (amp_sensitivity in main.py)
                              range=1.0, diff=False, imp50=False),
            currin=CurrinConfig(),
        )

def build_mfli_config(last: Optional[MFLIConfig], wiring=None) -> MFLIConfig:
    """
    Interactive MFLI configuration, using last config as defaults.
    `wiring` (from main.py) provides the dividers, so the output amplitude and the max DC bias can be
    checked and shown here. Without it, those checks happen when the measurement starts.
    """
    cfg = last or MFLIConfig.get_defaults()
    ac_divider = wiring.divider("V_ac") if wiring is not None else None

    print("\n" + "="*50 + "\n    MFLI LOCK-IN CONFIGURATION\n" + "="*50)
    if wiring is not None:
        print(f"  Wiring (set in main.py): {wiring.describe()}")

    # --- Sigout ---
    print("\n--- SIGOUT ---")
    sigout_diff = prompt_user("Differential output? (y/n)", cfg.sigout.diff, bool)
    sigout_imp50 = prompt_user("50 Ω impedance? (y/n)", cfg.sigout.imp50, bool)
    sigout_range = prompt_user("Output range (V)", cfg.sigout.range, float)
    while True:
        sigout_amp = prompt_user("AC excitation amplitude AT DEVICE (Vpk)", cfg.sigout.amplitude_device, float)
        try:
            sigout_cfg = SigoutConfig(amplitude_device=sigout_amp, diff=sigout_diff, imp50=sigout_imp50,
                                      range=sigout_range)
            # Catch an amplitude that doesn't fit the range here, not at the end
            if ac_divider is not None:
                sigout_cfg.check_amplitude_fits(ac_divider)
            break
        except ValidationError as e:
            print(f"--> {e.errors()[0]['msg']}")
        except ValueError as e:
            print(f"--> {e}")
    if ac_divider is not None:
        print(f"  -> MFLI sigout amplitude will be {sigout_cfg.amplitude_output(ac_divider):.4g} Vpk "
              f"(sigout divider {ac_divider:g}, from the wiring)")

    # --- Oscillator ---
    print("\n--- OSCILLATOR ---")
    osc_freq = prompt_user("Excitation frequency (Hz), 0 for DC", cfg.oscillator.frequency, float)
    # Now that we know whether the AC output is on, show how much DC bias is left in the range
    ac_on = not np.isclose(osc_freq, 0.0)
    if wiring is not None and wiring.V_sd.kind == "sigout":
        print(f"  -> Max DC bias at device: ±{sigout_cfg.max_device_bias(ac_on, wiring.divider('V_sd')):.4g} V  "
              f"(|V_DC| + V_pk <= {sigout_cfg.range} V at the output{'' if ac_on else '; AC output off in DC mode'})")
    elif wiring is not None and wiring.V_sd.kind == "aux_add" and ac_on:
        # 'add': the aux DC and the AC come out of the same sigout, so |V_DC| + V_pk <= 10 V there
        room = max(10.0 - sigout_cfg.amplitude_output(wiring.divider("V_ac")), 0.0)
        print(f"  -> Max DC bias at device: ±{room / wiring.divider('V_sd'):.4g} V  "
              f"({wiring.V_sd.label}: |V_DC| + V_pk <= 10 V at the sigout, divider {wiring.divider('V_sd'):g})")
    elif wiring is not None:
        # DC bias from an auxout: limited by the auxout's +/-10 V range and its path's divider
        print(f"  -> Max DC bias at device: ±{10.0 / wiring.divider('V_sd'):.4g} V  "
              f"({wiring.V_sd.label}: +/-10 V, divider {wiring.divider('V_sd'):g})")

    # --- Demodulator ---
    print("\n--- DEMODULATOR ---")
    demod_input    = prompt_select("Input type", ["sigin", "currin"], cfg.demod.input_type)
    demod_order    = prompt_user("Filter order", cfg.demod.filter_order, int)
    demod_tc       = prompt_user("Filter time constant (s).\n" \
                                 "  Starting point rule of thumb for lock-in: choose TC >> 1/f_ref to fully reject 2f component\n" \
                                 "  Starting point rule of thumb for DC: choose smallest TC to achieve stable signal, at least 1.25x TC of circuit\n" \
                                 "Choose TC"   , cfg.demod.filter_time_constant, float)
    # Based on filter order, inform the user of settling times for different percentages
    settling_times = settling_df.loc[demod_order]
    print(f"\n  Recommended settling times for filter order {demod_order}:")
    for percentage, time in settling_times.items():
        print(f"    {percentage}: {time} τ")
    demod_settling = prompt_user("Settling time as a multiple of filter time constant", cfg.demod.filter_settling_tc_multiple, float)
    demod_rate     = prompt_user("Sampling rate (Hz)", cfg.demod.rate, float)
    demod_harm     = prompt_user("Harmonic", cfg.demod.harmonic, int)
    demod_sinc     = prompt_user("Sinc filter? (y/n)", cfg.demod.sinc, bool)

    # --- Input-specific ---
    if demod_input == "sigin":
        print("\n--- SIGIN ---")
        sigin_range    = prompt_user("Range (V)", cfg.sigin.range, float)
        sigin_coupling = prompt_select("Coupling", ["ac", "dc"], cfg.sigin.coupling)
        sigin_diff     = prompt_user("Differential input? (y/n)", cfg.sigin.diff, bool)
        sigin_imp50    = prompt_user("50 Ω impedance? (y/n)", cfg.sigin.imp50, bool)
        sigin_scaling  = prompt_user("Scaling factor", cfg.sigin.scaling, float)
        if wiring is not None:
            print(f"  Current preamp sensitivity: {wiring.amp_sensitivity} A/V  (set `amp_sensitivity` in main.py)")
        sigin_cfg  = SiginConfig(range=sigin_range, coupling=sigin_coupling,
                                 diff=sigin_diff, imp50=sigin_imp50,
                                 scaling=sigin_scaling)
        currin_cfg = cfg.currin
    else:
        print("\n--- CURRIN ---")
        currin_range   = prompt_user("Range (A)", cfg.currin.range, float)
        currin_scaling = prompt_user("Scaling factor", cfg.currin.scaling, float)
        currin_cfg = CurrinConfig(range=currin_range, scaling=currin_scaling)
        sigin_cfg  = cfg.sigin

    # --- Input grounding (applies to BOTH sigin and currin) ---
    print("\n--- INPUT GROUNDING (sigin AND currin) ---")
    print("  Floating disconnects the input BNC shields from the MFLI ground (e.g. to break a ground loop).\n"
          "  Only float if the shields stay within +/-1 V of ground, both inputs' shields go to the same\n"
          "  reference, and the device is already connected (connect in grounded mode first).\n"
          "  Set the inputs back to grounded BEFORE disconnecting the device.")
    inputs_float = prompt_user("Float the signal inputs? (y/n)", cfg.inputs_float, bool)

    return MFLIConfig(
        inputs_float=inputs_float,
        oscillator=OscConfig(frequency=osc_freq),
        demod=DemodConfig(
            input_type=demod_input, harmonic=demod_harm, filter_order=demod_order,
            filter_time_constant=demod_tc, filter_settling_tc_multiple=demod_settling,
            sinc=demod_sinc, rate=demod_rate,
        ),
        sigout=sigout_cfg,
        sigin=sigin_cfg,
        currin=currin_cfg,
    )