import numpy as np
from typing import Literal, Optional
from pydantic import BaseModel, Field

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
    amplitude: float  # V, AC excitation amplitude at the MFLI output (before any divider)
    add: bool = False
    diff: bool = False
    imp50: bool = False
    range: float = 1.0
    # Voltage divider between sigout and the device, e.g. 1000 for 1000:1. Device voltage = output / divider.
    # Default 1.0 (no divider) is the safe choice: if it's wrong, the device sees LESS voltage than requested, not more.
    divider: float = Field(default=1.0, ge=1.0)

class SiginConfig(BaseModel):
    range: float = 1.0
    coupling: Literal["ac", "dc"]
    diff: bool = False
    imp50: bool = False
    scaling: float = 1.0
    amp_sensitivity: float = 1e-9  # Current-to-voltage amplifier sensitivity in A/V

class CurrinConfig(BaseModel):
    range: float = 1.0
    scaling: float = 1.0

class MFLIConfig(BaseModel):
    oscillator: OscConfig
    demod: DemodConfig
    sigout: SigoutConfig
    sigin: SiginConfig
    currin: CurrinConfig

    @classmethod
    def get_defaults(cls) -> "MFLIConfig":
        return cls(
            oscillator=OscConfig(frequency=0.0),
            demod=DemodConfig(
                input_type="sigin", harmonic=1, filter_order=4,
                filter_time_constant=0.01, filter_settling_tc_multiple=5.0, sinc=False, rate=500.0
            ),
            sigout=SigoutConfig(amplitude=100e-3),
            sigin=SiginConfig(coupling="ac", scaling=np.sqrt(0.5),
                              range=1.0, diff=False, imp50=False, amp_sensitivity=1e-9),
            currin=CurrinConfig(),
        )

def build_mfli_config(last: Optional[MFLIConfig]) -> MFLIConfig:
    """Interactive MFLI configuration, using last config as defaults."""
    cfg = last or MFLIConfig.get_defaults()

    print("\n" + "="*50 + "\n    MFLI LOCK-IN CONFIGURATION\n" + "="*50)

    # --- Sigout ---
    print("\n--- SIGOUT ---")
    sigout_amp  = prompt_user("Oscillator amplitude (V, at MFLI output, before divider)", cfg.sigout.amplitude, float)
    sigout_diff = prompt_user("Differential output? (y/n)", cfg.sigout.diff, bool)
    sigout_imp50 = prompt_user("50 Ω impedance? (y/n)", cfg.sigout.imp50, bool)
    sigout_range = prompt_user("Output range (V)", cfg.sigout.range, float)
    while True:
        sigout_divider = prompt_user("Voltage divider on sigout, e.g. 1000 for 1000:1 (1 = none)", cfg.sigout.divider, float)
        if sigout_divider >= 1.0:
            break
        print("--> Divider must be >= 1.")
    print(f"  -> AC excitation at device: {sigout_amp / sigout_divider:.4g} V")

    # --- Oscillator ---
    print("\n--- OSCILLATOR ---")
    osc_freq = prompt_user("Excitation frequency (Hz), 0 for DC", cfg.oscillator.frequency, float)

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
        sigin_amp_sensitivity = prompt_user("Amplifier sensitivity (A/V)", cfg.sigin.amp_sensitivity, float)
        sigin_cfg  = SiginConfig(range=sigin_range, coupling=sigin_coupling,
                                 diff=sigin_diff, imp50=sigin_imp50,
                                 scaling=sigin_scaling,
                                 amp_sensitivity=sigin_amp_sensitivity)
        currin_cfg = cfg.currin
    else:
        print("\n--- CURRIN ---")
        currin_range   = prompt_user("Range (A)", cfg.currin.range, float)
        currin_scaling = prompt_user("Scaling factor", cfg.currin.scaling, float)
        currin_cfg = CurrinConfig(range=currin_range, scaling=currin_scaling)
        sigin_cfg  = cfg.sigin

    return MFLIConfig(
        oscillator=OscConfig(frequency=osc_freq),
        demod=DemodConfig(
            input_type=demod_input, harmonic=demod_harm, filter_order=demod_order,
            filter_time_constant=demod_tc, filter_settling_tc_multiple=demod_settling,
            sinc=demod_sinc, rate=demod_rate,
        ),
        sigout=SigoutConfig(amplitude=sigout_amp, diff=sigout_diff, imp50=sigout_imp50, range=sigout_range,
                            divider=sigout_divider),
        sigin=sigin_cfg,
        currin=currin_cfg,
    )