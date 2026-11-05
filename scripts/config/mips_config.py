import numpy as np
from typing import Callable, Optional
from pydantic import BaseModel

from config.utils import prompt_user


"""
NOTE: this script currently assumes only the Z component of the magnet is present.
If X and Y components are added, the code will need to be updated to handle them.
"""


class MiPSConfig(BaseModel):

    # NOTE: the driver actually uses T/s, so this needs to be converted. However, the MiPS itself uses T/min, so this is the more user-friendly unit to use in the config.
    ramp_rate: float = 0.1          # T/min
    
    # Max allowable fields.  Normally these limits should not be changed.
    # NOTE: that currently the driver assumes all three components are present, but this script is written for the Z component only.
    max_field_x: float = 0
    max_field_y: float = 0
    max_field_z: float = 8.0



    @classmethod
    def get_defaults(cls) -> "MiPSConfig":
        return cls()


def build_mips_config(last: Optional[MiPSConfig]) -> MiPSConfig:
    """Interactive MiPS configuration."""
    cfg = last or MiPSConfig.get_defaults()

    print("\n" + "="*50 + "\n    MERCURY iPS CONFIGURATION\n" + "="*50)
    ramp_rate            = prompt_user("Ramp rate (T/min)", cfg.ramp_rate, float)

    change_field_limits = prompt_user("Change field limits? Note: normally not recommended to change. (y/n)", "n", str).lower() == "y"

    # start with current values to ensure variables are always bound
    max_field_x = cfg.max_field_x
    max_field_y = cfg.max_field_y
    max_field_z = cfg.max_field_z

    if change_field_limits:
        max_field_x = prompt_user("Max field X (T)", cfg.max_field_x, float)
        max_field_y = prompt_user("Max field Y (T)", cfg.max_field_y, float)
        max_field_z = prompt_user("Max field Z (T)", cfg.max_field_z, float)

    return MiPSConfig(ramp_rate=ramp_rate, max_field_x=max_field_x, max_field_y=max_field_y, max_field_z=max_field_z)