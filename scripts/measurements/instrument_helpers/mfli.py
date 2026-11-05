import time
import logging
import numpy as np

from qcodes import Parameter
from qcodes.dataset import Measurement


def ramp_DC_offset_mfli(param, target_value: float, increment: float, pause_time: float):
    
    current_value = param.offset()
    diff = abs(target_value - current_value)

    if diff < increment:
        param.offset(target_value)
        return
    elif diff >= increment:
        n_steps = int(np.ceil(diff / increment))
        vals = np.linspace(current_value, target_value, n_steps + 1)[1:]  # Exclude the first value (current_value)
        for v in vals:
            param.offset(v)
            time.sleep(pause_time)  # Adjust the sleep time as needed
    
    logging.debug(f"Ramped {param.name} from {current_value}V to {target_value}V in {n_steps} steps with increment {increment}.")

