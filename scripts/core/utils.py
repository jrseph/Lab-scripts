import time
import logging
import numpy as np


def lin(start: float, stop: float, num_points: int) -> np.ndarray:
    return np.linspace(start, stop, num=num_points)

def log(start: float, stop: float, num_points: int) -> np.ndarray:
    return np.logspace(np.log10(start), np.log10(stop), num=num_points)
