"""
Examples: traces streamed from the MFLI, at every point of a sweep or as one long record. Copy a Sweep(...) into the
queue in main.py and change its values.

Every example here passes the pre-flight check with the settings in my_setup/ (tests/test_examples.py), so they are
known to be valid as written. Values: V_sd in volts AT THE DEVICE, V_g in volts at the gate's auxout, times in s.

Stream(...) records every sample the MFLI takes for `duration` s at each point (subscribe, then poll() for what has
arrived), saved as one trace per point against its own time axis (`<source>_t`, from 0 s): the data grids with the
sweep's axes (e.g. V_sd x time). A lost sample is saved as NaN and counted in the metadata; the run goes on.
    Stream("demod0", duration=10)                         demodulator 0's X and Y, at the lock-in settings' rate
                                                          (rate=... to change it for this measurement)
    Stream("demods", harmonics={1: 2, 2: 3}, duration=10) demodulator 0 and harmonics on demodulators 1 to 3
                                                          ({demodulator: harmonic}), streamed together on one time
                                                          axis (demods_t), all at one rate: demodN_X, demodN_Y
    Stream("auxin", inputs=[0], averaging=6, duration=10) the aux inputs directly, at 937.5 kSa/s / 2^averaging,
                                                          at most 234,375 Sa/s (averaging 0 to 2)
                                                          (inputs: [0] Aux In 1, [1] Aux In 2, or [0, 1])
The pre-flight check gives each measurement's data size, and refuses a trace too big for one row of the database
(1 GB, each field apart: e.g. the aux inputs at their top rate for more than about 4 min, or at averaging 6 for
more than about 70 min).
"""

from core.utils import lin
from engine.acquire import Demod, Stream
from engine.sweep import Axis, Sweep

# Charge noise against the bias: at each bias, 10 s of Aux In 1 at about 14.6 kSa/s (averaging 6), with the
# lock-in's reading at that bias too (one point each).
noise_vs_bias = Sweep(name="noise_vs_bias",
                      axes=[Axis(control="V_sd", values=lin(-100e-6, 100e-6, 5))],
                      hold={"V_g": 0.5},
                      end={"V_g": 0.5},
                      acquire=[Demod(), Stream("auxin", inputs=[0], averaging=6, duration=10)])

# One long record: the demodulator's X and Y for 10 minutes, every sample, at a fixed gate and bias (drift, telegraph
# noise). No axes: one trace.
demod_record = Sweep(name="demod_record",
                     axes=[],
                     hold={"V_g": 0.5, "V_sd": 50e-6},
                     end={"V_g": 0.5},
                     acquire=[Stream("demod0", duration=600)])

# dI/dV and its 2nd, 3rd and 5th harmonics for 10 minutes, every sample, on one time axis, at a fixed gate and bias
# (e.g. a thermometer's harmonics as the fridge drifts). Demodulators 1 to 3 are set up at those harmonics as
# Demod(n, harmonic=k) sets them up: the same input, oscillator and filter.
harmonics_record = Sweep(name="harmonics_record",
                         axes=[],
                         hold={"V_g": 0.5, "V_sd": 50e-6},
                         end={"V_g": 0.5},
                         acquire=[Stream("demods", harmonics={1: 2, 2: 3, 3: 5}, duration=600)])

EXAMPLES = [noise_vs_bias, demod_record, harmonics_record]
