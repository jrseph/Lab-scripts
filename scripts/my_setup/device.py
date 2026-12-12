"""
The device and the setup around it: where the data goes, the sample's names, what is cabled to what, the
limits, the magnet and the fridge. Change this when you change device, re-cable, or cool down again.
The measurements themselves are written in main.py's queue.
"""


# ============================== DATA ==============================
# The QCoDeS database the data goes into (created if it doesn't exist; its folder must exist). SET THIS before the
# first run, e.g. r"C:\Users\<you>\Documents\<project>\measurements.db". Empty: main.py stops and asks for it.
# Keep a live database OFF OneDrive (or any synced folder): syncing a database while it is written can corrupt it.
database_path = r""

# Every run also writes a full log file into a folder next to the database ("<database name>_logs").
show_debug = False      # True: the full detail on screen too, incl. every instrument command (only for debugging)
keep_logs_days = 180    # log files older than this are deleted when a run starts (None: keep them all)

wafer_name = "wafer1"
chip_name = "chip1"
device_name = "A1"
sample_name = f"{wafer_name}_{chip_name}_{device_name}"

# The most general description of the experiment; each measurement's own name is set in the queue.
experiment_name = "test_experiment"


# ============================== WIRING (what is connected) ==============================
# What each MFLI output is connected to RIGHT NOW. Change this when you re-cable.
# Presets (and how to add your own) are in config/wiring_presets.py.
wiring = "standard"                 # sigout = V_sd (DC offset + AC excitation); aux0 = V_g
# wiring = "aux_dc_external"        # aux0 = V_sd DC + divided sigout = AC, summed externally; aux1 = V_g
#                                   #   !! needs a summing box: NOT a BNC T-piece (two outputs joined directly fight each other)
# wiring = "aux_dc_add"             # aux0 cabled into Aux In 1, added onto the sigout by the MFLI; aux1 = V_g
# wiring = {"V_sd": "sigout", "V_ac": "sigout", "V_g": "aux1"}   # ...or write the roles out yourself

# More outputs, under names you choose (e.g. a heater's bias and gate): each a "bias" or a "gate", on an auxout the
# wiring above doesn't use. "aux0" to "aux3" are the MFLI's Aux Out 1 to 4 (the code counts from 0). Names start
# with V_. A bias is in V at the device, like V_sd (give its output's divider below, 1 if none); a gate is in V at
# its output, like V_g. Adding one, or moving it, is a re-cable: the next run makes its output safe and asks first.
# A measurement sets them by name, like V_sd and V_g (held, swept or changed by events; a gate needs its end value).
# One it doesn't mention isn't moved (its value goes in the metadata, e.g. V_h_at_start).
more_outputs = {}
# more_outputs = {                                  # e.g. a heater transistor next to the device:
#     "V_h":  {"kind": "bias", "output": "aux2"},   #   Aux Out 3 (aux2): its bias (dividers: "aux2": 1)
#     "V_hg": {"kind": "gate", "output": "aux3"},   #   Aux Out 4 (aux3): its gate
# }

# Divider on each output that carries a bias (V_sd, or one in more_outputs) or V_ac: V at the output / V at the
# device (1 = no divider). Only those outputs take one: a divider other than 1 anywhere else (a gate's output, an
# unused output, the auxout added onto the Signal Output) is refused, as it wouldn't be applied.
# For external summing, give each path's EFFECTIVE ratio through the summing box, MEASURED (e.g. with a DMM),
# e.g. {"sigout": 1e5, "aux0": 1000}.
dividers = {"sigout": 1000}

# Current preamp on the signal input (e.g. SR570): its sensitivity in A/V. Change it whenever you change the
# preamp gain. (Only used when the lock-in reads sigin; with currin the MFLI measures the current itself.)
amp_sensitivity = 1e-7

# Fast lines from the AWG (for pulses): which channel adds onto which gate, and what is in between.
# The gate's DC still comes from its auxout, through the bias tee's resistor. Details: pulses/lines.py.
#   tee_tau   the bias tee's R*C in s (QBoard: 50 kOhm x 22 nF = 1.1 ms); None if there is no tee
#   cable     coax + attenuators, measured INTO 50 OHM (e.g. a scope at the bottom of the coax), one of:
#               {"attenuation_dB": 13}                          flat
#               {"attenuation_dB": 13, "f_3dB": 300e6}          plus a roll-off
#               {"file": [r"C:\...\1MHz_10MHz_bode.csv", ...]}  measured Bode files (freq_hz, gain_db)
#   The gate is an open end, so it sees TWICE the voltage into 50 ohm (add "open_end": False if terminated).
# Used by measurements that play a pulse (pulse="..." in the queue; the pulses: my_setup/pulses.py).
awg_lines = {
    1: {"gate": "V_g", "tee_tau": 1.1e-3, "cable": {"attenuation_dB": 13}},   # SET FOR YOUR LINE
}


# ============================== SETUP ==============================
magnet_setup = {
    "ramp_rate": 0.1,              # T/min
    "max_field": 8.0,              # T (z): fields beyond this are refused before anything moves
}

# For large voltage changes, we pause between successive steps. By kind; an output in more_outputs may have its own,
# by name: "<name>_increment" and "<name>_pause" (e.g. "V_h_increment": 1e-3, in V at the device for a bias).
# Any other key is refused (a misspelt one would leave the default in place).
voltage_steps = {
    "gate_increment": 50e-3,       # V at the gate's auxout
    "gate_pause": 50e-3,           # s
    "bias_increment": 1e-3,        # V AT DEVICE (= 1 V steps at the sigout with a 1000:1 divider)
    "bias_pause": 50e-3,           # s
}

# Device safety limits: every value a measurement will visit (incl. its end value) is checked first.
# A bias's are in V AT THE DEVICE and include 0 (without its own: +/-0.5 V); a gate's at its auxout (without its own:
# the auxout's full +/-10 V). An output in more_outputs may have its own, by name, e.g. "V_hg": (-2.0, 2.0).
# Any other key is refused (a misspelt "V_g" would leave the gate its auxout's full +/-10 V).
device_limits = {
    "V_sd": (-0.5, 0.5),           # V AT THE DEVICE (the bias). SET FOR YOUR DEVICE
    "V_g": (-6.0, 6.0),            # V at the gate's auxout. SET FOR YOUR DEVICE (e.g. dielectric breaks down ~8 V -> 6 V)
    "T_mc": (0.0, 1.5),            # K: mixing chamber setpoints. Never above 1.5 K, whatever is written here
    "P_mc": (0.0, 1e-4),           # W: mixing chamber heater power, when set directly. SET FOR YOUR FRIDGE
}

# The fridge (Proteox), through decs_visa (set it up first: docs/lab_pc_environment.md, then
# python tools/proteox_check.py). True: connected at the start if it can be (never required), and its mixing chamber
# temperature goes in every run's metadata. While it is connected, decs_visa holds control of DECS, so the DECS
# GUI can't take control until the queue ends. It is connected anyway if a measurement acquires Temperature(...),
# or sets T_mc or P_mc.
read_fridge = False

# Setting the mixing chamber in a measurement (T_mc, a setpoint; P_mc, a heater power: docs/running_measurements.md).
# After each new T_mc, the measurement waits until T_mc stays within the tolerance for stable_for s; if that
# takes longer than timeout s, a question (temperature_not_stable: w wait on / g go on / a stop). After each new
# P_mc, it waits power_wait s. A measurement can change any of these: temperature_settle={"stable_for": 60}.
temperature_settle = {
    "tolerance_percent": 2.0,      # % of the setpoint...
    "tolerance_K": 0.5e-3,         # ...or this many K, whichever is larger
    "stable_for": 60,              # s within the tolerance, in a row (counted once it is within it)
    "timeout": 3600,               # s
    "power_wait": 300,             # s after each change of P_mc
}
