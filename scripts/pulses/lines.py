"""
What is between an AWG channel and a gate: what the gate sees, and how to compensate for the bias tee.

    line = Line(cable=Cable(attenuation_dB=13), tee_tau=1.1e-3)
    line.at_gate(awg_wave, sample_rate)       what does the gate see, if the AWG plays this?
    line.compensate(gate_wave, sample_rate)   what must the AWG play, so the gate sees this?

THE LINE

    AWG  ->  cable (coax and attenuators)  ->  bias tee on the sample board  ->  gate (an open end)

    cable     measured into 50 ohm (e.g. with a scope at the bottom of the coax), in one of three ways:
                Cable(attenuation_dB=13)                   flat: the simplest
                Cable(attenuation_dB=13, f_3dB=300e6)      plus a simple roll-off (one pole)
                Cable(file="calibration/line3.csv")        measured gain against frequency (see below)
    open end  a gate is an open circuit, where the voltage is TWICE that into 50 ohm: open_end=True (the
              default). Check it on the device: a square pulse of height V splits a Coulomb peak by V.
    tee       a high-pass with time constant tee_tau = R*C (QBoard: 50 kOhm x 22 nF = 1.1 ms). None: no tee.

    The two filters work on very different time scales: the cable in the first few to tens of
    NANOseconds after each edge (rounding, and ringing from reflections), the tee over micro- to
    MILLIseconds (the flat tops sag).

WHAT IS COMPENSATED: the tee, and the line's overall gain (attenuation and open end). The cable's
SHAPE (its edge rounding and ringing) is not compensated, only predicted: at_gate() and
Compensated.predicted include it.

THE BIAS TEE: THREE THINGS TO KNOW

1. The waveform is assumed to REPEAT CONTINUOUSLY (the AWG plays it in a loop). `sample_rate` times
   the number of samples is one period.

2. The tee lets the fast signal through a capacitor, so it removes the AVERAGE of the waveform, and
   no AWG signal can put it back. So `compensate` hands the average back as `dc_shift` (volts at the
   gate): add it to the gate's DC voltage (the auxout), and the gate then sees exactly the waveform
   asked for. Without compensation, the flat top of a pulse sags towards the average as exp(-t / tau):
   9 % after 100 us and 60 % after 1 ms with tau = 1.1 ms.

3. The AWG amplitude needed grows with (pulse length / tau): a 5 ms pulse through a 1.1 ms tee needs
   about 3-6 times the pulse height (more for a low duty cycle). `check_fits` tests it against the AWG.
   An error in tau tilts the flat top by at most the same fraction of the pulse height, however long
   the pulse: tau wrong by 2 % -> up to 2 % tilt for pulses longer than tau, far less for short ones.
   So for a 1 % flat top on ms pulses, tau must be known to 1 % (trim it on the device if needed).

A MEASURED CABLE: Cable(file=...)

  A CSV file, or a list of them (e.g. one per decade of frequency), with the columns freq_hz and
  gain_db: what the Bode-plot scripts save. Other columns are ignored. A relative path is taken from
  the scripts folder.
  - Rows where the scope gave no reading (9.91e37 in vpp_ref or vpp_dut) are dropped; a frequency
    measured more than once is averaged.
  - Between measured frequencies the gain is interpolated (in log frequency). Below the lowest it is
    the typical value of the lowest five points (coax and attenuators are flat there), above the
    highest that of the highest five.
  - The measured PHASE is not used. Most of it is the cable's delay (15-20 ns on Line 3), which only
    shifts the pulse in time; and above about 100 MHz it changes by up to 180 degrees from one
    measured point to the next, so it can't be followed reliably. Instead every cable (f_3dB too) is
    given the MINIMUM PHASE that goes with its gain: exact for coax loss, attenuators and echoes
    weaker than the direct signal, and the prediction stays causal (nothing arrives before an edge).
  - The file is used as measured: noise in it becomes small ripples in the prediction.

UNITS AND CONVENTIONS
- `tee_tau` is R*C in seconds. The tee's 3 dB frequency is 1 / (2 pi tau). (broadbean's own
  compensation calls 1/tau "f_cut", which is 2 pi times the 3 dB frequency.)
- AWG waveforms are in volts as the AWG defines them (into 50 ohm); gate waveforms in volts at the gate.
- Responses are given on the FFT frequency grid of the waveform: np.fft.fftfreq(n, 1 / sample_rate).
"""

import os
from dataclasses import dataclass
from typing import Optional, Union

import numpy as np
from pydantic import BaseModel, ConfigDict, Field, PrivateAttr, model_validator

from core.utils import si

_SCRIPTS_FOLDER = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_STRICT = ConfigDict(extra="forbid", allow_inf_nan=False)    # misspelt settings, NaN and inf are refused
NO_READING = 1e30      # Tektronix scopes give 9.91e37 when they have no reading


def load_gain_table(files: Union[str, list[str]]) -> tuple[np.ndarray, np.ndarray]:
    """(frequencies in Hz, gain in dB), sorted by frequency, from one or more Bode files (see the module docstring)."""
    files = [files] if isinstance(files, str) else list(files)
    freqs, gains = [], []
    for path in files:
        full_path = path if os.path.isabs(path) else os.path.join(_SCRIPTS_FOLDER, path)
        if not os.path.isfile(full_path):
            raise ValueError(f"Cable file not found: {full_path}")
        table = np.genfromtxt(full_path, delimiter=",", names=True, dtype=float, invalid_raise=False)
        names = table.dtype.names or ()
        if "freq_hz" not in names or "gain_db" not in names:
            raise ValueError(f"Cable file {full_path} needs the columns freq_hz and gain_db "
                             f"(found: {', '.join(names) or 'none'}).")
        freq, gain_db = np.atleast_1d(table["freq_hz"]), np.atleast_1d(table["gain_db"])
        good = np.isfinite(freq) & np.isfinite(gain_db) & (freq > 0)
        for column in ("vpp_ref", "vpp_dut"):
            if column in names:
                reading = np.atleast_1d(table[column])
                good &= np.isfinite(reading) & (np.abs(reading) < NO_READING) & (reading > 0)
        freqs.append(freq[good])
        gains.append(gain_db[good])
    freq, gain_db = np.concatenate(freqs), np.concatenate(gains)
    if np.unique(freq).size < 2:
        raise ValueError(f"The cable file(s) {', '.join(files)} have fewer than 2 usable rows.")
    unique, inverse = np.unique(freq, return_inverse=True)
    return unique, np.bincount(inverse, weights=gain_db) / np.bincount(inverse)


def _minimum_phase(magnitude: np.ndarray) -> np.ndarray:
    """
    The causal, minimum-phase response with this magnitude, on an FFT frequency grid (np.fft.fftfreq
    order, the magnitude the same at f and -f). Standard method: fold the cepstrum of log|H|.
    """
    n = magnitude.size
    cepstrum = np.fft.ifft(np.log(np.maximum(magnitude, 1e-12))).real
    fold = np.zeros(n)
    fold[0] = 1.0
    fold[1:(n + 1) // 2] = 2.0
    if n % 2 == 0:
        fold[n // 2] = 1.0
    return np.exp(np.fft.fft(cepstrum * fold))


class Cable(BaseModel):
    """The coax and attenuators between the AWG and the sample board, measured into 50 ohm (see the module docstring)."""
    model_config = _STRICT
    attenuation_dB: float = Field(default=0.0, ge=0)        # dB, flat
    f_3dB: Optional[float] = Field(default=None, gt=0)      # Hz: a one-pole roll-off (None: none)
    file: Optional[Union[str, list[str]]] = None            # measured Bode file(s): replaces both of the above
    _table: Optional[tuple] = PrivateAttr(None)             # (Hz, dB), loaded from `file`

    @model_validator(mode="after")
    def _load_the_file(self):
        if self.file is not None:
            if self.attenuation_dB or self.f_3dB is not None:
                raise ValueError("give either file, or attenuation_dB (and f_3dB), not both: the measured gain "
                                 "already includes the attenuation")
            self._table = load_gain_table(self.file)
        return self

    @property
    def gain(self) -> float:
        """V out per V in (into 50 ohm) for slow signals: below the lowest measured frequency, for a file."""
        if self._table is None:
            return 10 ** (-self.attenuation_dB / 20)
        return 10 ** (float(np.median(self._table[1][:5])) / 20)

    def magnitude(self, freqs) -> np.ndarray:
        """|V out / V in| at each frequency (Hz; a negative frequency counts as positive)."""
        f = np.abs(np.asarray(freqs, dtype=float))
        if self._table is None:
            magnitude = np.full(f.shape, self.gain)
            return magnitude if self.f_3dB is None else magnitude / np.sqrt(1 + (f / self.f_3dB) ** 2)
        table_f, table_db = self._table
        low, high = np.median(table_db[:5]), np.median(table_db[-5:])
        db = np.interp(np.log10(np.maximum(f, table_f[0])), np.log10(table_f), table_db)
        return 10 ** (np.where(f < table_f[0], low, np.where(f > table_f[-1], high, db)) / 20)

    def response(self, n: int, sample_rate: float) -> np.ndarray:
        """Complex V out / V in on the FFT grid np.fft.fftfreq(n, 1 / sample_rate), with the minimum phase."""
        magnitude = self.magnitude(np.fft.fftfreq(n, 1 / sample_rate))
        if self._table is None and self.f_3dB is None:
            return magnitude.astype(complex)                # flat: no phase at all
        return _minimum_phase(magnitude)

    def describe(self) -> str:
        """e.g. "13 dB, flat", or "measured (3 files, 1.05 MHz to 1 GHz), 13.41 dB at low frequencies"."""
        if self._table is not None:
            files = [self.file] if isinstance(self.file, str) else list(self.file or [])
            f = self._table[0]
            return (f"measured ({len(files)} file{'s' if len(files) > 1 else ''}, {si(f[0], 'Hz')} to "
                    f"{si(f[-1], 'Hz')}), {-20 * np.log10(self.gain):.2f} dB at low frequencies")
        if self.f_3dB is None:
            return f"{self.attenuation_dB:g} dB, flat"
        return f"{self.attenuation_dB:g} dB, rolling off from {si(self.f_3dB, 'Hz')} (one pole)"

    def edge(self) -> Optional["Edge"]:
        """
        How a step arrives through the cable (e.g. for the preview's edge zoom), or None for a flat cable,
        which rounds nothing. Worked out at its own sample rate, independent of any pulse: twice the
        highest measured frequency (nothing is assumed beyond the measurement), or 100 x f_3dB. The
        AWG's own edge (well under a ns) and the cable's delay are not included.
        """
        if self._table is None and self.f_3dB is None:
            return None
        sample_rate = 2 * float(self._table[0][-1]) if self._table is not None else 100 * float(self.f_3dB)
        n, start = 1 << 15, 1 << 11
        wave = np.zeros(n)
        wave[start:n // 2] = 1.0                       # a long pulse: its rising edge is the step
        response = np.real(np.fft.ifft(np.fft.fft(wave) * self.response(n, sample_rate))) / self.gain
        times = (np.arange(n) - start) / sample_rate
        after = response[start:n // 2]
        outside = np.flatnonzero(np.abs(after - 1) > 0.01)
        return Edge(times=times[:n // 2], response=response[:n // 2], sample_rate=sample_rate,
                    t10=_crossing(after, 0.1, sample_rate), t90=_crossing(after, 0.9, sample_rate),
                    overshoot=max(0.0, float(after.max()) - 1),
                    settled=(outside[-1] + 1) / sample_rate if outside.size else 0.0)


@dataclass
class Edge:
    """A step through the cable, as a fraction of its height (0 before it, 1 once settled)."""
    times: np.ndarray       # s from the step
    response: np.ndarray
    sample_rate: float      # Sa/s it was worked out at
    t10: float              # s after the step when it first reaches 10 %
    t90: float              # ...and 90 %
    overshoot: float        # fraction of the step above 1 (0: none)
    settled: float          # s after the step from which it stays within 1 % of the step

    @property
    def rise_time(self) -> float:
        """s, 10 % to 90 %."""
        return self.t90 - self.t10


def _crossing(rising: np.ndarray, level: float, sample_rate: float) -> float:
    """s from the first sample to where `rising` first reaches `level` (interpolated between samples)."""
    i = int(np.argmax(rising >= level))
    if i == 0:
        return 0.0
    below, above = rising[i - 1], rising[i]
    return (i - 1 + (level - below) / (above - below)) / sample_rate


@dataclass
class Compensated:
    """The answer from Line.compensate()."""
    awg_wave: np.ndarray    # V, what the AWG must play (one period)
    dc_shift: float         # V at the gate: ADD this to the gate's DC voltage (the average the tee removes)
    predicted: np.ndarray   # V at the gate: what the gate will see, including dc_shift and the cable's edges
    max_error: float        # V: largest difference between `predicted` and the waveform asked for, as the
                            # cable lets it through (i.e. what the compensation leaves; 0 unless capped)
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
    model_config = _STRICT
    cable: Cable = Field(default_factory=Cable)
    open_end: bool = True                           # the gate is an open circuit: twice the voltage into 50 ohm
    tee_tau: Optional[float] = Field(default=None, gt=0)    # s, the bias tee's R*C (None: no bias tee)
    max_boost: float = Field(default=100.0, gt=1)   # compensating the tee never boosts a frequency more than this

    @property
    def gain(self) -> float:
        """V at the gate per V at the AWG, for a signal that the tee lets through and the cable doesn't round."""
        return (2.0 if self.open_end else 1.0) * self.cable.gain

    @property
    def blocks_dc(self) -> bool:
        return self.tee_tau is not None

    def gain_at(self, frequency: float) -> float:
        """|V at the gate / V at the AWG| for a sine of this frequency (Hz), through the whole line."""
        gain = (2.0 if self.open_end else 1.0) * float(self.cable.magnitude([frequency])[0])
        if self.tee_tau is not None:
            x = 2 * np.pi * frequency * self.tee_tau
            gain *= x / np.sqrt(1 + x ** 2)
        return gain

    def describe(self) -> str:
        """e.g. "cable 13 dB, flat; open end (x2); bias tee tau = 1.1 ms. Gain to the gate 0.4477 V/V"."""
        tee = f"bias tee tau = {si(self.tee_tau, 's')}" if self.tee_tau is not None else "no bias tee"
        end = "open end (x2)" if self.open_end else "50 ohm end"
        return f"cable {self.cable.describe()}; {end}; {tee}. Gain to the gate {self.gain:.4g} V/V"

    def _tee(self, n: int, sample_rate: float) -> np.ndarray:
        if self.tee_tau is None:
            return np.ones(n, dtype=complex)
        x = 2j * np.pi * np.fft.fftfreq(n, 1 / sample_rate) * self.tee_tau
        return x / (1 + x)

    def response(self, n: int, sample_rate: float) -> np.ndarray:
        """Complex V at the gate / V at the AWG, for the whole line, on the grid np.fft.fftfreq(n, 1 / sample_rate)."""
        return (2.0 if self.open_end else 1.0) * self.cable.response(n, sample_rate) * self._tee(n, sample_rate)

    def at_gate(self, awg_wave, sample_rate: float) -> np.ndarray:
        """V at the gate, for one period `awg_wave` (V) played in a loop by the AWG."""
        awg_wave = np.asarray(awg_wave, dtype=float)
        return np.real(np.fft.ifft(np.fft.fft(awg_wave) * self.response(awg_wave.size, sample_rate)))

    def compensate(self, gate_wave, sample_rate: float) -> Compensated:
        """
        What the AWG must play so that the gate sees `gate_wave` (V at the gate, one period), apart from
        the cable's edge rounding. Remember to add the returned `dc_shift` to the gate's DC voltage.
        """
        gate_wave = np.asarray(gate_wave, dtype=float)
        n = gate_wave.size
        tee = self._tee(n, sample_rate)

        # The average: through a tee it can't pass, so it goes to the gate's DC voltage instead
        dc_shift = float(np.mean(gate_wave)) if self.blocks_dc else 0.0

        # Undo the tee, frequency by frequency (it passes nothing at 0 Hz: that is the dc_shift)...
        inverse = np.zeros(n, dtype=complex)
        passes = np.abs(tee) > 0
        inverse[passes] = 1 / tee[passes]
        # ...but never boost a frequency by more than max_boost (for a very long period the lowest
        # frequencies would otherwise ask the AWG for an enormous signal)
        too_big = np.abs(inverse) > self.max_boost
        inverse[too_big] *= self.max_boost / np.abs(inverse[too_big])
        capped = int(np.count_nonzero(too_big))

        spectrum = np.fft.fft(gate_wave - dc_shift)
        awg_wave = np.real(np.fft.ifft(spectrum * inverse)) / self.gain       # and undo the overall gain

        cable = self.cable.response(n, sample_rate)
        predicted = np.real(np.fft.ifft(np.fft.fft(awg_wave) * (2.0 if self.open_end else 1.0) * cable * tee)) + dc_shift
        through_cable = np.real(np.fft.ifft(spectrum * cable)) / self.cable.gain + dc_shift   # a perfect compensation
        return Compensated(awg_wave=awg_wave, dc_shift=dc_shift, predicted=predicted,
                           max_error=float(np.max(np.abs(predicted - through_cable))), capped=capped)
