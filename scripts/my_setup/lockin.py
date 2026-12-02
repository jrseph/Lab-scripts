"""
The lock-in's settings (MFLI), used by the measurements in main.py's queue.

The first measurement uses `lockin`; every later one uses the same as the one before, unless it says (any
setting can be changed this way, except float_inputs):
  lockin="dIdV"                                    -> these settings + the "dIdV" preset (the same wherever it appears)
  lockin={"amplitude": 50e-6}                      -> the measurement before, with just this changed
  lockin={"preset": "dIdV", "currin_range": 1e-6}  -> these settings + the preset + this change
Settling per point = time_constant x settle. How far the filter has settled after `settle` time constants:
  order 1: 99% at 4.6     order 2: 99% at 6.6     order 4: 99% at 10     order 8: 99% at 16
  (full table: reference/MFLI_demod_filter_settling.py; the confirmation screen shows it for each measurement)
"""

lockin = {
    # --- excitation and filter ---
    "frequency": 229.0,            # Hz; 0 = DC (the lock-in then measures the current directly)
    "amplitude": 30e-6,            # V peak AT THE DEVICE (lock-in only; the divider is applied for you)
    "time_constant": 0.1,          # s. Lock-in: TC >> 1/frequency. DC: the smallest TC giving a stable signal.
                                   # (A very noisy signal, slowly: e.g. 0.5 s with order 8, settle 16.)
    "order": 4,                    # filter order, 1-8
    "settle": 10,                  # wait per point, in time constants (see above): 99% settled at order 4
    "rate": 2000,                  # Sa/s
    "harmonic": 1,
    "sinc": False,                 # the sinc filter: for lock-in frequencies below ~100 Hz with a short time constant
    # --- inputs ---
    "input": "sigin",              # "sigin" (via the preamp, amp_sensitivity in device.py) or "currin" (the MFLI's current input)
    "sigin_range": 0.03,           # V
    "sigin_coupling": "dc",        # "dc", or "ac": a high-pass of a few Hz (more dynamic range for a lock-in signal;
                                   # it blocks a DC measurement)
    "sigin_differential": False,
    "sigin_50ohm": False,
    "sigin_scaling": 1.0,          # normally 1 (the preamp gain is amp_sensitivity in device.py)
    "currin_range": 1e-5,          # A
    "currin_scaling": 1.0,
    # --- outputs ---
    "sigout_range": 10.0,          # V
    "sigout_differential": False,
    "sigout_50ohm": False,
    # --- grounding (set once for the whole run: can't be changed per measurement) ---
    # Float BOTH input shields (they are linked inside the MFLI), e.g. to break a ground loop. Only if the
    # shields stay within +/-1 V of ground and the device is already connected (connect in grounded mode
    # first). Set back to False BEFORE disconnecting the device.
    "float_inputs": False,
}

lockin_presets = {
    "current": {"frequency": 0, "time_constant": 0.1, "order": 4, "settle": 10},     # DC current: 99% settled
    "dIdV":    {"frequency": 223.0, "time_constant": 0.1, "order": 4, "settle": 10},  # lock-in dI/dV: 99% settled
}
