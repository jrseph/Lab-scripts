"""
Named wiring presets: which MFLI output plays which role. Pick one in main.py with  wiring = "<name>".

Roles:
  V_sd : DC source-drain bias
  V_ac : lock-in AC excitation (always the sigout; only used in AC mode)
  V_g  : gate voltage

Outputs:
  "sigout"           the signal output (its DC offset and/or its AC oscillator)
  "aux0" .. "aux3"   the auxiliary outputs (manual DC voltage)
  "auxN+add"         V_sd only: auxN cabled into Aux In 1 and ADDED onto the sigout inside the MFLI
                     ("add" on), so the DC leaves through the sigout BNC together with the AC

Dividers are NOT part of a preset: they are given in main.py (`dividers`), so a preset can never
silently assume a divider that isn't physically there.

Add a new preset here when you set up an arrangement you want to reuse.
"""

WIRING_PRESETS = {
    # sigout = V_sd (DC offset + AC excitation, through the same divider); aux0 = gate
    "standard": {"V_sd": "sigout", "V_ac": "sigout", "V_g": "aux0"},

    # Very small AC on a medium/large DC: aux0 = DC bias and divided sigout = AC, summed EXTERNALLY;
    # aux1 = gate. Each path has its own divider in main.py.
    # NEEDS A SUMMING BOX (a resistive summer or a summing amplifier), NOT a BNC T-piece: a T-piece joins two
    # voltage outputs directly, so they fight each other. See the WIRING section of main.py.
    "aux_dc_external": {"V_sd": "aux0", "V_ac": "sigout", "V_g": "aux1"},

    # Small AC on a medium DC: aux0 cabled into Aux In 1 and added onto the sigout INSIDE the MFLI
    # ("add"), so DC and AC share the sigout's path and divider; aux1 = gate.
    "aux_dc_add": {"V_sd": "aux0+add", "V_ac": "sigout", "V_g": "aux1"},
}
