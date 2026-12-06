"""
The lock-in's settings, as checked models. my_setup/lockin.py writes them by their own names (config/settings.py maps those
onto these fields).
"""

from typing import Literal

from pydantic import BaseModel, Field


class OscConfig(BaseModel):
    frequency: float = Field(ge=0.0)          # Hz; 0 = DC

class DemodConfig(BaseModel):
    input_type: Literal["sigin", "currin"]
    harmonic: int = 1
    filter_order: int = Field(default=4, ge=1, le=8)            # the MFLI's filter orders
    filter_time_constant: float = Field(gt=0.0)                 # s
    filter_settling_tc_multiple: float = Field(default=5.0, gt=0.0)   # the wait per point, in time constants
    sinc: bool = False
    rate: float = 500.0

class SigoutConfig(BaseModel):
    # V PEAK (Vpk, not RMS), AC excitation amplitude AT THE DEVICE (after the divider). The MFLI is sent amplitude_device * divider.
    # (my_setup/lockin.py calls it "amplitude"; config/settings.py maps it here.)
    amplitude_device: float = Field(ge=0.0)
    diff: bool = False
    imp50: bool = False
    range: float = 1.0
    # The divider is NOT stored here: it is part of the wiring (`dividers` in my_setup/device.py).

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
    # The current preamp's sensitivity (A/V) is NOT stored here: it is set in my_setup/device.py next to the wiring
    # (`amp_sensitivity`), because it describes what is connected.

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
            sigin=SiginConfig(coupling="ac", scaling=1.0,   # preamp gain is handled in code (amp_sensitivity in my_setup/device.py)
                              range=1.0, diff=False, imp50=False),
            currin=CurrinConfig(),
        )
