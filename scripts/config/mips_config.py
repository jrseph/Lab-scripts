"""
The magnet's settings (Mercury iPS), as a checked model. main.py writes them in `magnet_setup` (config/settings.py).

NOTE: this assumes only the Z component of the magnet is present. If X and Y components are added, the code
will need to be updated to handle them.
"""

from pydantic import BaseModel, Field

# Hard ceilings from the magnet's rating. The configurable max_field_* limits below can be set
# LOWER than these, but never higher. Only change these if the hardware changes.
# TODO: confirm the Z rating against the magnet datasheet (believed to be +/- 8 T).
RATED_FIELD_X = 0.0   # T, no X coil
RATED_FIELD_Y = 0.0   # T, no Y coil
RATED_FIELD_Z = 8.0   # T


class MiPSConfig(BaseModel):

    # NOTE: the driver actually uses T/s, so this needs to be converted. However, the MiPS itself uses T/min, so this is the more user-friendly unit to use in the config.
    ramp_rate: float = Field(default=0.1, gt=0.0)   # T/min

    # Max allowable |field| per axis (T). Normally these limits should not be changed.
    # NOTE: that currently the driver assumes all three components are present, but this script is written for the Z component only.
    max_field_x: float = Field(default=0.0, ge=0.0, le=RATED_FIELD_X)
    max_field_y: float = Field(default=0.0, ge=0.0, le=RATED_FIELD_Y)
    max_field_z: float = Field(default=8.0, ge=0.0, le=RATED_FIELD_Z)

    @classmethod
    def get_defaults(cls) -> "MiPSConfig":
        return cls()
