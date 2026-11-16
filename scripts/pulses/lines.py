"""
What is between an AWG channel and a gate, and how to compensate for it.

A `Line` describes one fast line:

    AWG  ->  cable + attenuators  ->  bias tee on the sample board  ->  gate

and answers two questions:

    line.at_gate(awg_wave, sample_rate)       what does the gate see, if the AWG plays this?
    line.compensate(gate_wave, sample_rate)   what must the AWG play, so the gate sees this?

Why it is needed: the bias tee lets the fast signal through a capacitor, so it blocks DC and slow
changes (a high-pass filter). With C = 22 nF and R = 50 kOhm the time constant is tau = R*C = 1.1 ms:
the flat top of a pulse sags towards the average of the waveform as exp(-t / tau), i.e. 9 % after
100 us and 60 % after 1 ms. Compensating means the AWG plays the pulse plus a ramp that cancels the sag.

THREE THINGS TO KNOW

1. The waveform is assumed to REPEAT CONTINUOUSLY (the AWG plays it in a loop). `sample_rate` times
   the number of samples is one period.

2. The tee removes the AVERAGE of the waveform, and no AWG signal can put it back. So `compensate`
   hands the average back as `dc_shift` (volts at the gate): add it to the gate's DC voltage (the
   auxout), and the gate then sees exactly the waveform asked for.

3. The AWG amplitude needed grows with (pulse length / tau): a 5 ms pulse through a 1.1 ms tee needs
   about 3-6 times the pulse height (more for a low duty cycle). `check_fits` tests it against the AWG.
   An error in tau tilts the flat top by at most the same fraction of the pulse height, however long
   the pulse: tau wrong by 2 % -> up to 2 % tilt for pulses longer than tau, far less for short ones.
   So for a 1 % flat top on ms pulses, tau must be known to 1 % (trim it on the device if needed).

UNITS AND CONVENTIONS

- `tau` is the time constant R*C in seconds. The filter's 3 dB frequency is 1 / (2 pi tau).
  (broadbean's own compensation calls 1/tau "f_cut", which is 2 pi times the 3 dB frequency.)
- `attenuation_dB` is the attenuation measured into 50 ohm (e.g. with a scope at the bottom of the
  cable). A gate is an open circuit, where the voltage is TWICE that: `open_end=True` (the default).
  Check it on the device: a square pulse of height V splits a Coulomb peak by V in gate voltage.
- AWG waveforms are in volts as the AWG defines them (into 50 ohm); gate waveforms in volts at the gate.
"""

from dataclasses import dataclass
from typing import Literal

import numpy as np
from pydantic import BaseModel, Field


class Stage(BaseModel):
    """One simple RC filter in the line. "HP" blocks slow changes (a bias tee); "LP" blocks fast ones."""
    kind: Literal["HP", "LP"]
    tau: float = Field(gt=0)   # s, = R*C


@dataclass
class Compensated:
    """The answer from Line.compensate()."""
    awg_wave: np.ndarray    # V, what the AWG must play (one period)
    dc_shift: float         # V at the gate: ADD this to the gate's DC voltage (the average the tee removes)
    predicted: np.ndarray   # V at the gate: what the gate will see, including dc_shift
    max_error: float        # V: largest difference between `predicted` and the waveform asked for
    capped: int             # number of frequencies where the correction hit `max_boost` (0 = exact)

    @property
    def awg_vpp(self) -> float:
        """V peak-to-peak the AWG channel must be set to (waveform centred on 0 V)."""
        return float(2 * np.max(np.abs(self.awg_wave)))

    def check_fits(self, awg_max_vpp: float) -> None:
        """Raise ValueError (with the reason) if the AWG can't play this waveform."""
        if self.awg_vpp > awg_max_vpp:
            wanted = float(np.ptp(self.predicted))
            raise ValueError(
                f"The compensated waveform needs {self.awg_vpp:.4g} Vpp from the AWG, more than the "
                f"{awg_max_vpp:g} Vpp available. Why: the pulse is {wanted:.4g} Vpp at the gate, and the AWG "
                f"must also make up for the line's attenuation and for the sag of the bias tee, which grows "
                f"with (pulse length / tau). To fit: shorter pulses, a smaller pulse height, or less attenuation.")


class Line(BaseModel):
    """One fast line from an AWG channel to a gate (see the module docstring)."""
    attenuation_dB: float = Field(0.0, ge=0)   # dB, measured into 50 ohm
    open_end: bool = True                      # the gate is an open circuit: twice the 50 ohm voltage
    stages: list[Stage] = []                   # e.g. [Stage(kind="HP", tau=1.1e-3)] for the bias tee
    max_boost: float = Field(100.0, gt=1)      # the correction never amplifies any frequency by more than this

    @classmethod
    def with_bias_tee(cls, tee_tau: float, attenuation_dB: float = 0.0, open_end: bool = True) -> "Line":
        """The usual case: attenuators plus one bias tee with time constant tee_tau = R*C (s)."""
        return cls(attenuation_dB=attenuation_dB, open_end=open_end, stages=[Stage(kind="HP", tau=tee_tau)])

    @property
    def gain(self) -> float:
        """V at the gate per V at the AWG, for a signal the filters let through."""
        return (2.0 if self.open_end else 1.0) * 10 ** (-self.attenuation_dB / 20)

    @property
    def blocks_dc(self) -> bool:
        return any(s.kind == "HP" for s in self.stages)

    def response(self, freqs) -> np.ndarray:
        """Complex gain of the whole line at each frequency (Hz): gate voltage / AWG voltage."""
        jwt = 2j * np.pi * np.asarray(freqs, dtype=float)
        h = np.full(jwt.shape, self.gain, dtype=complex)
        for s in self.stages:
            x = jwt * s.tau
            h *= x / (1 + x) if s.kind == "HP" else 1 / (1 + x)
        return h

    def at_gate(self, awg_wave, sample_rate: float) -> np.ndarray:
        """V at the gate, for one period `awg_wave` (V) played in a loop by the AWG."""
        awg_wave = np.asarray(awg_wave, dtype=float)
        h = self.response(np.fft.fftfreq(awg_wave.size, 1 / sample_rate))
        return np.real(np.fft.ifft(np.fft.fft(awg_wave) * h))

    def compensate(self, gate_wave, sample_rate: float) -> Compensated:
        """
        What the AWG must play so that the gate sees `gate_wave` (V at the gate, one period).
        Remember to add the returned `dc_shift` to the gate's DC voltage.
        """
        gate_wave = np.asarray(gate_wave, dtype=float)
        freqs = np.fft.fftfreq(gate_wave.size, 1 / sample_rate)
        h = self.response(freqs)

        # The average: through a tee it can't pass, so it goes to the gate's DC voltage instead
        dc_shift = float(np.mean(gate_wave)) if self.blocks_dc else 0.0

        # Undo the line: divide by its response, frequency by frequency...
        inverse = np.zeros(h.shape, dtype=complex)
        passes = np.abs(h) > 0
        inverse[passes] = 1 / h[passes]
        # ...but never boost a frequency by more than max_boost (a measured or modelled response that is
        # nearly zero somewhere would otherwise ask the AWG for an enormous signal)
        limit = self.max_boost / self.gain
        too_big = np.abs(inverse) > limit
        inverse[too_big] *= limit / np.abs(inverse[too_big])
        capped = int(np.count_nonzero(too_big))

        awg_wave = np.real(np.fft.ifft(np.fft.fft(gate_wave - dc_shift) * inverse))
        predicted = self.at_gate(awg_wave, sample_rate) + dc_shift
        return Compensated(awg_wave=awg_wave, dc_shift=dc_shift, predicted=predicted,
                           max_error=float(np.max(np.abs(predicted - gate_wave))), capped=capped)
