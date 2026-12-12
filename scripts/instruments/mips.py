"""
Safe field control for the one-axis (Z) magnet on the Mercury iPS.

Talks to the GRPZ power supply module directly (mips.GRPZ), because the driver's top-level
x/y/z_target route assumes all three axes exist. The field limit is therefore enforced HERE,
by a QCoDeS validator, rather than by the driver's set_new_field_limits().
"""

import time
import logging

from qcodes.parameters import Parameter
from qcodes.validators import Numbers

from config.mips_config import MiPSConfig
from core import ask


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
    Ramp GRPZ to `target` (T) and return once the iPS reports it is holding there.

    1. Send the target, then read it back until the iPS reports it (within target_tol).
       If it never does (target_timeout), do NOT ramp, and raise.
    2. Start the ramp and wait for the iPS's own controller to return the ramp status to HOLD,
       which it does once the field is at the setpoint and stable.
         - CLAMP or TO ZERO while waiting -> raise (something other than our ramp is in control).
         - Watchdog timeout = 2 x (expected ramp time at the current ramp rate) + 60 s -> HOLD, and raise.
    3. Once HOLD: one sanity read of the field. If it isn't within field_tol of the target
       (e.g. Hold pressed on the front panel mid-ramp), raise rather than measure at the wrong field.
    4. Wait settle_pause seconds more.

    Tolerances are in tesla. The iPS reports field to 5 decimal places (0.01 mT), so the defaults
    (0.1 mT field check, 0.05 mT target readback) are 10 and 5 counts, and well below the 0.5-1 mT steps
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

    # --- 2. Ramp, and wait for the iPS to report HOLD (at setpoint and stable) ---
    start = grpz.field()
    rate = grpz.field_ramp_rate()  # T/s
    if rate <= 0:
        raise RuntimeError(f"iPS ramp rate is {rate} T/s; refusing to ramp.")
    expected = abs(target - start) / rate
    timeout = 2 * expected + 60.0

    grpz.ramp_to_target()
    t0 = time.monotonic()
    while True:
        status = grpz.ramp_status()
        if status == "HOLD":
            break
        if status in ("CLAMP", "TO ZERO"):
            raise RuntimeError(f"iPS ramp status changed to {status} while ramping to {target} T "
                               f"(field now {grpz.field()} T). Stopping.")
        if time.monotonic() - t0 > timeout:
            hold_field(grpz)
            raise RuntimeError(f"Magnet did not reach {target} T within {timeout:.0f} s "
                               f"(expected ~{expected:.0f} s from {start} T); now HOLDING.")
        time.sleep(0.2)

    # --- 3. One sanity check that HOLD really means "at the target" ---
    field = grpz.field()
    if abs(field - target) > field_tol:
        raise RuntimeError(f"iPS reports HOLD but the field is {field} T, not the target {target} T. "
                           f"Not measuring at the wrong field.")
    logging.debug(f"Field holding at {field} T (target {target} T) after {time.monotonic() - t0:.1f} s")

    # --- 4. Small extra settling pause ---
    time.sleep(settle_pause)


# =====================================================================
#     OPTIONAL: switch-heater check (read-only, best effort)
# =====================================================================
# Only READS the persistent-switch heater status; it never changes the heater.
# Not relied on: if the status can't be read, or reads as something unexpected, it says so and carries on.
# TO REMOVE IT: delete the comment marked "OPTIONAL HEATER CHECK" in engine/run.py and the five lines after it.
# Nothing else uses this function.

def check_switch_heater(grpz) -> bool:
    """
    Report the switch heater status before a field sweep.

    Returns False only if the heater reads OFF (magnet persistent, so sweeping the supply would
    only ramp the leads) AND the user chooses not to continue. Otherwise returns True.
    """
    try:
        if hasattr(grpz, "heater_switch"):
            raw = grpz.heater_switch()
        else:
            # Older QCoDeS drivers (as on the lab PC) have no heater_switch parameter: ask the iPS directly,
            # with the same command (SIG:SWHT) through the driver's own reader
            raw = grpz._param_getter("SIG:SWHT")
    except Exception as e:
        logging.warning(f"Could not read the switch heater status ({e}). Please check it manually on the iPS.")
        return True

    status = str(raw).replace(":", "").strip().upper()
    if status == "ON":
        logging.info(f"Switch heater reads ON (raw reply: {raw!r}): magnet is not persistent, "
                 f"so field sweeps will reach the sample.")
        return True
    if status == "OFF":
        return ask.choose("switch_heater_off",
                          f"\n[WARNING] Switch heater reads OFF (raw reply: {raw!r}). The magnet looks PERSISTENT:"
                          f"\n          ramping the supply would only ramp the leads, NOT the field at the sample.",
                          options=("y", "n"), prompt="Continue anyway? (y/n): ", safe="n") == "y"

    logging.warning(f"Switch heater status not understood (raw reply: {raw!r}). Please check it manually on the iPS.")
    return True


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
