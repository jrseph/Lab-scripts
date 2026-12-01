"""
SR570 amplifier bandwidth reference table.

Approximate 3dB bandwidths for each sensitivity and mode, based on manual and datasheet.
Access as:
    
    from reference.SR570_bandwidth_ref import AMP_3DB_BW     (from the scripts folder)
    AMP_3DB_BW["mode_string"][sensitivity_float]  <-- returns bandwidth in Hz

Allowed mode strings: "low noise", "high bw", "low drift"
Sensitivity values are floats in A/V, e.g. 1e-3 for 1 mA/V.

"""


AMP_3DB_BW = {
    "low noise": {
        1e-3: 1e6,   1e-4: 500e3,  1e-5: 200e3,
        1e-6: 20e3,  1e-7: 2e3,    1e-8: 200,
        1e-9: 15,    1e-10: 10,    1e-11: 10,
        1e-12: 10,
    },
    "high bw": {
        1e-3: 1e6,    1e-4: 1e6,   1e-5: 800e3,
        1e-6: 200e3,  1e-7: 20e3,  1e-8: 2e3,
        1e-9: 200,    1e-10: 100,  1e-11: 20,
        1e-12: 10,
    },
}
# Low drift: conservative approximation (10x slower than low noise)
AMP_3DB_BW["low drift"] = {
    k: v * 10 for k, v in AMP_3DB_BW["low noise"].items()
}

# Intermediate gain settings (2x, 5x each base sensitivity)
for _mode in AMP_3DB_BW:
    for _multiplier in [2, 5]:
        for _sensitivity in list(AMP_3DB_BW[_mode].keys()):
            AMP_3DB_BW[_mode][_multiplier * _sensitivity] = AMP_3DB_BW[_mode][_sensitivity]
