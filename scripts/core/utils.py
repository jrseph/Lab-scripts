"""
Helpers for building sweep arrays (setpoints) for measurements, and for showing numbers in messages.
"""

from typing import Sequence

import numpy as np


def si(value: float, unit: str, digits: int = 4) -> str:
    """A number with an SI prefix, for messages: si(2e-5, "s") -> "20 us", si(1e8, "Sa/s") -> "100 MSa/s"."""
    if value == 0 or not np.isfinite(value):
        return f"{value:g} {unit}"
    for scale, prefix in ((1e9, "G"), (1e6, "M"), (1e3, "k"), (1.0, ""), (1e-3, "m"), (1e-6, "u"), (1e-9, "n")):
        if abs(value) >= scale * 0.9999995:
            return f"{value / scale:.{digits}g} {prefix}{unit}"
    return f"{value / 1e-12:.{digits}g} p{unit}"


def duration_text(seconds) -> str:
    """A duration for messages: "2 h 05 min", "3 min 07 s", "42 s" ("unknown" for None)."""
    if seconds is None:
        return "unknown"
    seconds = int(round(seconds))
    hours, rest = divmod(seconds, 3600)
    minutes, secs = divmod(rest, 60)
    if hours:
        return f"{hours} h {minutes:02d} min"
    if minutes:
        return f"{minutes} min {secs:02d} s"
    return f"{secs} s"


def lin(start: float, stop: float, num_points: int) -> np.ndarray:
    """Evenly spaced points from start to stop (inclusive)."""
    return np.linspace(start, stop, num=num_points)


def log(start: float, stop: float, num_points: int) -> np.ndarray:
    """Logarithmically spaced points from start to stop (inclusive). Both must be > 0."""
    return np.logspace(np.log10(start), np.log10(stop), num=num_points)


def stepped_walk(start: float, edges: Sequence[float], steps: Sequence[float]) -> np.ndarray:
    """
    Walk from `start` towards each value in `edges` in turn, using a fixed step size
    for each segment.

    Segment k goes towards edges[k] in steps of steps[k]. If an edge is not a whole
    number of steps away, the walk stops at the last point before it (it never
    overshoots). The next segment then carries on from that point.

    Examples:
        stepped_walk(0, [1, 3], [0.5, 1])    ->  [0, 0.5, 1, 2, 3]
        stepped_walk(0, [1, 2.5], [0.4, 1])  ->  [0, 0.4, 0.8, 1.8]
            (stops at 0.8 because 1.2 would overshoot 1; carries on from 0.8, not from 1)

    Returns an array that starts with `start`.
    """
    if len(edges) != len(steps):
        raise ValueError(f"Need one step per edge, got {len(edges)} edges and {len(steps)} steps.")
    if any(step <= 0 for step in steps):
        raise ValueError(f"Step sizes must be positive, got {steps}.")

    points = [np.array([start], dtype=float)]
    position = float(start)
    for edge, step in zip(edges, steps):
        # Small tolerance so floating-point error doesn't drop a point that lands exactly on the edge
        n_steps = int(np.floor(abs(edge - position) / step + 1e-9))
        if n_steps == 0:
            continue
        segment = position + np.sign(edge - position) * step * np.arange(1, n_steps + 1)
        points.append(segment)
        position = segment[-1]
    return np.concatenate(points)


def symmetric_sweep(v_max: float, v_fine: float, dv_fine: float, dv_coarse: float,
                    centre: float = 0.0) -> np.ndarray:
    """
    Sweep from (centre - v_max) up to (centre + v_max) with a fine step close to the
    centre and a coarser step further out:

        |<-- coarse -->|<---- fine ---->|<---- fine ---->|<-- coarse -->|
     centre-v_max  centre-v_fine     centre       centre+v_fine   centre+v_max

    The array is symmetric about `centre` and always contains `centre` itself.

    Example (as used for IVs, device voltages):
        symmetric_sweep(8e-3, 3e-3, 40e-6, 100e-6)
        -> -8 mV ... -3 mV in 100 uV steps, -3 mV ... +3 mV in 40 uV steps, +3 mV ... +8 mV in 100 uV steps
    """
    if not 0 <= v_fine <= v_max:
        raise ValueError(f"Need 0 <= v_fine <= v_max, got v_fine={v_fine}, v_max={v_max}.")

    up = stepped_walk(centre, [centre + v_fine, centre + v_max], [dv_fine, dv_coarse])
    down = stepped_walk(centre, [centre - v_fine, centre - v_max], [dv_fine, dv_coarse])

    # `down` runs centre -> negative. Reverse it and drop its copy of `centre` (already in `up`).
    sweep = np.concatenate([down[:0:-1], up])

    # Round off floating-point fuzz (e.g. 2.9999999999 -> 3.0); 1e-12 is far below any real resolution
    return np.round(sweep, 12)
