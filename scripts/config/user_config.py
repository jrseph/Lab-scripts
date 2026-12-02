"""
The instrument settings of one measurement, as one object: the lock-in's (MFLIConfig) and the magnet's (MiPSConfig).
They come from my_setup/ (config/settings.py works them out for each measurement of the queue).
"""

from typing import Optional

from pydantic import BaseModel

from config.mfli_config import MFLIConfig
from config.mips_config import MiPSConfig


class UserConfig(BaseModel):
    mfli: Optional[MFLIConfig] = None
    mips: Optional[MiPSConfig] = None
