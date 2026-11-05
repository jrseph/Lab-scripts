"""
Safe field control for the one-axis (Z) magnet on the Mercury iPS.

Talks to the GRPZ power supply module directly (mips.GRPZ), because the driver's top-level
x/y/z_target route assumes all three axes exist. The field limit is therefore enforced HERE,
by a QCoDeS validator, rather than by the driver's set_new_field_limits().
"""

import time
import logging

from qcodes import Parameter
from qcodes.validators import Numbers

from config.mips_config import MiPSConfig


def hold_field(grpz) -> None:
    """Stop any ramp in progress and hold the field where it is."""
    grpz.ramp_status("HOLD")
    logging.warning(f"Magnet set to HOLD at {grpz.field():.6g} T.")


def ramp_field_z(grpz, target: float, *,
                 field_tol: float = 1e-4,
                 target_tol: float = 5e-5,
                 target_timeout: float = 10.0,
                 settle_pause: float = 2.0) -> None:
    """
    Ramp GRPZ to `target` (T) and return only once the measured field has arrived.

    1. Send the target, then read it back until the iPS reports it (within target_tol).
       If it never does (target_timeout), do NOT ramp, and raise.
    2. Start the ramp, then wait until the measured field is within field_tol of the target.
       Timeout = 2 x (expected ramp time at the current ramp rate) + 60 s. On timeout: HOLD, and raise.
    3. Wait settle_pause seconds more.

    Tolerances are in tesla. The iPS reports field to 5 decimal places (0.01 mT), so the defaults
    (0.1 mT arrival, 0.05 mT target readback) are 10 and 5 counts, and well below the 0.5-1 mT steps
    used so far. A stale target would be off by a whole step, so it is still caught.
    """
    # --- 1. Send the target and confirm the iPS has actually taken it ---
    grpz.field_target(target)
    t0 = time.monotonic()
    while True:
        readback = grpz.field_target()
        if abs(readback - target) <= target_tol:
            break
        if time.monotonic() - t0 > target_timeout:
            raise RuntimeError(f"iPS field target did not update to {target} T within {target_timeout} s "
                               f"(it reads {readback} T). The magnet has NOT been ramped.")
        time.sleep(0.1)
    logging.debug(f"iPS target confirmed: {readback} T (requested {target} T) after {time.monotonic() - t0:.2f} s")

    # --- 2. Ramp, and wait for the measured field to arrive ---
    start = grpz.field()
    rate = grpz.field_ramp_rate()  # T/s
    if rate <= 0:
        raise RuntimeError(f"iPS ramp rate is {rate} T/s; refusing to ramp.")
    expected = abs(target - start) / rate
    timeout = 2 * expected + 60.0

    grpz.ramp_to_target()
    t0 = time.monotonic()
    while True:
        field = grpz.field()
        if abs(field - target) <= field_tol:
            break
        if time.monotonic() - t0 > timeout:
            hold_field(grpz)
            raise RuntimeError(f"Magnet did not reach {target} T within {timeout:.0f} s "
                               f"(expected ~{expected:.0f} s from {start} T); now at {field} T and HOLDING.")
        time.sleep(0.2)
    logging.debug(f"Field reached {field} T (target {target} T) after {time.monotonic() - t0:.1f} s")

    # --- 3. Small extra settling pause ---
    time.sleep(settle_pause)


def make_field_parameter(mips, mips_config: MiPSConfig, name: str = "Field", **ramp_kwargs) -> Parameter:
    """
    QCoDeS Parameter for the Z field (T).

    Setting it validates against mips_config.max_field_z, then calls ramp_field_z() (see there for
    the tolerances/pauses, which can be passed as keyword arguments). Getting it reads the MEASURED field.
    """
    grpz = mips.GRPZ
    limit = mips_config.max_field_z

    return Parameter(
        name=name,
        label="Magnetic field (z)",
        unit="T",
        vals=Numbers(-limit, limit),
        set_cmd=lambda B: ramp_field_z(grpz, B, **ramp_kwargs),
        get_cmd=lambda: grpz.field(),
    )
