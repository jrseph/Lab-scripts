from typing import Optional
from pydantic import BaseModel, Field, ValidationError

from config.utils import prompt_user


"""
NOTE: this script currently assumes only the Z component of the magnet is present.
If X and Y components are added, the code will need to be updated to handle them.
"""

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


def build_mips_config(last: Optional[MiPSConfig]) -> MiPSConfig:
    """Interactive MiPS configuration."""
    cfg = last or MiPSConfig.get_defaults()

    print("\n" + "="*50 + "\n    MERCURY iPS CONFIGURATION\n" + "="*50)

    while True:
        ramp_rate            = prompt_user("Ramp rate (T/min)", cfg.ramp_rate, float)

        change_field_limits = prompt_user("Change field limits? Note: normally not recommended to change. (y/n)", "n", str).lower() == "y"

        # start with current values to ensure variables are always bound
        max_field_x = cfg.max_field_x
        max_field_y = cfg.max_field_y
        max_field_z = cfg.max_field_z

        if change_field_limits:
            max_field_x = prompt_user(f"Max |field| X (T), at most {RATED_FIELD_X}", cfg.max_field_x, float)
            max_field_y = prompt_user(f"Max |field| Y (T), at most {RATED_FIELD_Y}", cfg.max_field_y, float)
            max_field_z = prompt_user(f"Max |field| Z (T), at most {RATED_FIELD_Z}", cfg.max_field_z, float)

        try:
            return MiPSConfig(ramp_rate=ramp_rate, max_field_x=max_field_x, max_field_y=max_field_y, max_field_z=max_field_z)
        except ValidationError as e:
            for err in e.errors():
                print(f"--> {err['loc'][0]}: {err['msg']}")
            print("--> Please re-enter the iPS settings.\n")