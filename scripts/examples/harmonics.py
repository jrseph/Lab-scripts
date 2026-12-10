"""
Examples: higher harmonics on the MFLI's other demodulators, acquire=[Demod(), Demod(1, harmonic=2), ...]. Demodulator
0 gives dI/dV as always; demodulators 1 to 3 each read a harmonic of the lock-in frequency, raw (demod1_X, demod1_Y,
demod1_R, demod1_phase, ...). Copy into the queue in main.py and change the values.

Every example here passes the pre-flight check with the settings in my_setup/ (tests/test_examples.py). They use
the "dIdV" preset (my_setup/lockin.py): 223 Hz, whose 2nd to 4th harmonics (446, 669, 892 Hz) are clear of the
mains' (the pre-flight warns if a harmonic is within 2 Hz of one, and gives the nearest frequency that is clear).

Two things to know before using them:
  - To leading order, the n-th harmonic of the current has the amplitude a^n / (2^(n-1) n!) x d^nI/dV^n (a: the
    excitation's peak at the device). The demodulator gives RMS in the input's units: the current's amplitude is
    sqrt(2) x R (x amp_sensitivity on sigin). At a larger excitation the higher orders mix in: hence the raw X and Y,
    for the analysis afterwards. The phase shifts are in the metadata (demod0_phaseshift, demod1_phaseshift, ...).
  - The current preamp changes each harmonic differently: an SR570 at 1e-7 A/V in low-noise mode has a bandwidth of
    about 2 kHz (reference/SR570_bandwidth_ref.py), so at 223 Hz the 4th harmonic (892 Hz) comes through about 9 %
    low and 24 degrees late, if it rolls off as a single pole. Keep n x the frequency well below the preamp's
    bandwidth, or measure its response (e.g. a lockin.frequency axis on a resistor, examples/lockin_axes.py) to
    divide it out.
"""

from core.utils import lin
from engine.acquire import Demod
from engine.sweep import Axis, Sweep

BIAS = lin(-1e-3, 1e-3, 101)
HARMONICS = [Demod(), Demod(1, harmonic=2), Demod(2, harmonic=3), Demod(3, harmonic=4)]

# The lab check, first on a new setup (a minute): demodulator 1 at harmonic 1 is set up like demodulator 0, so
# demod1_X and demod1_Y should equal demod_X and demod_Y within the noise. If they don't, the input, oscillator or
# filter isn't copied as it should be on this MFLI.
harmonic_1_check = Sweep(name="harmonic_1_check",
                         axes=[Axis(control="V_g", values=lin(0.4, 0.6, 21))],
                         hold={"V_sd": 5e-6},
                         end={"V_g": 0.4},
                         lockin="dIdV",
                         acquire=[Demod(), Demod(1, harmonic=1)])

# An IV with the 2nd, 3rd and 4th harmonics, at a larger excitation than usual (100 uV peak at the device, in place of
# the preset's): dI/dV from demodulator 0, and each harmonic raw.
iv_harmonics = Sweep(name="iv_harmonics",
                     axes=[Axis(control="V_sd", values=BIAS)],
                     hold={"V_g": 0.5},
                     end={"V_g": 0.5},
                     lockin={"preset": "dIdV", "amplitude": 100e-6},
                     acquire=HARMONICS)

# The same IV at each of five temperatures (T_mc as the OUTER axis; the measured T_mc is saved at every point),
# ending at the first one.
iv_harmonics_vs_T = Sweep(name="iv_harmonics_vs_T",
                          axes=[Axis(control="T_mc", values=[0.02, 0.05, 0.1, 0.2, 0.5], pause=30),
                                Axis(control="V_sd", values=BIAS)],
                          hold={"V_g": 0.5},
                          end={"V_g": 0.5, "T_mc": 0.02},
                          plot_x="V_sd",
                          lockin={"preset": "dIdV", "amplitude": 100e-6},
                          acquire=HARMONICS)

EXAMPLES = [harmonic_1_check, iv_harmonics, iv_harmonics_vs_T]
