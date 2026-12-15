"""
The mixing chamber as a CONTROL in a measurement (engine/sweep.py), through the Proteox (core/fridge.py):

    "T_mc"   its SETPOINT, in K. DECS then holds it there with its own PID loop and the heater.
    "P_mc"   a fixed HEATER POWER, in W (no loop: the temperature settles wherever that power puts it).

    control = TemperatureControl(fridge, "T_mc", settle)     # settle: resolve_settle(my_setup/device.py's temperature_settle, ...)
    control.go_to(0.1)        # set it; then wait until the temperature is stable there (P_mc: a fixed wait)
    control.send(0.2)         # T_mc only, an event on a time axis (At): the setpoint sent, NO wait for it
    control.finish("off")     # at the end of a COMPLETED run: a value (set, no wait), or "off" (the heater off)

LIMITS, checked before anything moves (the engine and the pre-flight check both use limit_problems):
    T_mc   within device_limits["T_mc"] (my_setup/device.py; default 0 to 1.5 K), and NEVER above T_MC_MAX = 1.5 K: above
           that the fridge's state has to be changed by hand in the lab first.
    P_mc   within device_limits["P_mc"], which must be set: there is no default for a heater power.

STABLE (T_mc): every reading (a new one about every 5 s, core/fridge.py) within the tolerance of the setpoint
(tolerance_percent of it, or tolerance_K, whichever is larger) for stable_for s in a row, counting only readings
taken after the setpoint was sent. A missing reading starts the count again. If that doesn't happen within
timeout s, the question "temperature_not_stable" (core/ask.py): w keep waiting (another timeout) / g go on anyway
/ a stop this measurement (the safe answer). How long each step took goes in the metadata (T_mc_steps).
P_mc has no target to be stable at: each change is followed by power_wait s.
After either, the axis's pause (Axis(..., pause=...)), if it has one.
Setting the value already set (and waited for) returns at once.
With T_mc held and the field swept, the engine also waits for T_mc to be stable again after every field step
(wait_again): a field ramp heats the mixing chamber (eddy currents).

AFTER A STOP (an error, Ctrl+C, a question answered 'a'), the heater is LEFT AS IT IS: DECS keeps holding the last
setpoint (or power), which is safe for the fridge. Only a run that completes goes to its end value.
"""

import logging
import time

from core import ask
from core.safety import UserAbort
from core.utils import duration_text

T_MC_MAX = 1.5                     # K: never above this (see the module docstring)
T_MC_DEFAULT_LIMITS = (0.0, T_MC_MAX)
CHECK_EVERY_S = 1.0                # how often the latest reading is looked at while waiting (cheap: no DECS query)
REPORT_EVERY_S = 300.0             # while waiting, a line in the log this often

CONTROLS = {"T_mc": ("K", "mixing chamber setpoint"), "P_mc": ("W", "mixing chamber heater power")}
COLUMNS = {"T_mc": "T_mc_setpoint", "P_mc": "P_mc"}     # their names in the data (T_mc itself is the measured temperature)
OFF = "off"

SETTLE_DEFAULTS = {
    "tolerance_percent": 2.0,      # % of the setpoint...
    "tolerance_K": 0.5e-3,         # ...or this, whichever is larger
    "stable_for": 60.0,            # s within the tolerance, in a row (DECS's PID loop settles well within a minute
                                   # once there; the time to get there comes on top)
    "timeout": 3600.0,             # s: then the question temperature_not_stable
    "power_wait": 300.0,           # s after each change of P_mc
}


def resolve_settle(*settings) -> dict:
    """SETTLE_DEFAULTS, updated by each of `settings` in turn (my_setup/device.py's temperature_settle, then a measurement's
    own), checked. ValueError for an unknown key or a bad value."""
    settle = dict(SETTLE_DEFAULTS)
    for given in settings:
        for key, value in (given or {}).items():
            if key not in SETTLE_DEFAULTS:
                raise ValueError(f"temperature_settle: unknown setting '{key}'. They are: {', '.join(SETTLE_DEFAULTS)}.")
            try:
                value = float(value)
            except (TypeError, ValueError):
                raise ValueError(f"temperature_settle['{key}'] = {value!r}: not a number.") from None
            if value < 0 or (key == "timeout" and value <= 0):
                raise ValueError(f"temperature_settle['{key}'] = {value:g}: must be {'above' if key == 'timeout' else 'at least'} 0.")
            settle[key] = value
    return settle


def limits_of(control: str, device_limits: dict | None):
    """(low, high) for a control, or None if none is set (P_mc). T_mc is capped at T_MC_MAX whatever is set."""
    given = (device_limits or {}).get(control)
    if control == "T_mc":
        low, high = given if given is not None else T_MC_DEFAULT_LIMITS
        return float(low), min(float(high), T_MC_MAX)
    return None if given is None else (float(given[0]), float(given[1]))


def limit_problems(control: str, values, end, device_limits: dict | None) -> list[str]:
    """Every value a measurement sets `control` to (and its end value, unless "off") within the limits; one
    problem per value outside them, and one if there are no limits for P_mc."""
    unit, what = CONTROLS[control]
    limits = limits_of(control, device_limits)
    if limits is None:
        return [f"This measurement sets the {what} ({control}), but there are no limits for it: add "
                f"\"{control}\": (low, high) in W to device_limits in my_setup/device.py (e.g. (0.0, 1e-4))."]
    low, high = limits
    checked = [float(v) for v in values] + ([] if end == OFF or end is None else [float(end)])
    problems = []
    for value in sorted(set(checked)):
        if value < max(low, 0.0) or value > high:
            why = (f"above {T_MC_MAX:g} K, the most the code ever sets (above it the fridge's state has to be "
                   f"changed by hand first)" if control == "T_mc" and value > T_MC_MAX else
                   f"outside the limits {low:g} to {high:g} {unit} (device_limits['{control}'] in my_setup/device.py)")
            problems.append(f"{control} = {value:g} {unit} is {why}.")
    return problems


class TemperatureControl:
    """One measurement's T_mc or P_mc (see the module docstring)."""

    def __init__(self, fridge, control: str, settle: dict, pause: float = 0.0):
        if control not in CONTROLS:
            raise ValueError(f"Unknown fridge control {control!r}: they are {', '.join(CONTROLS)}.")
        self.fridge, self.control, self.settle, self.pause = fridge, control, dict(settle), float(pause)
        self.unit = CONTROLS[control][0]
        self.current = None            # the value set and waited for (None: none yet, or a change didn't finish)
        self.sent_any = False          # whether anything has been sent to the fridge yet
        self.steps: list[str] = []     # what each step took, for the metadata
        self.went_on_unstable = 0

    # ---------------------------------------------------------------- during the run

    def go_to(self, value: float) -> None:
        value = float(value)
        if self.current is not None and value == self.current:
            return
        self.current = None
        sent_at = time.time()
        self.sent_any = True
        self.fridge.set(self.control, value)
        if self.control == "T_mc":
            how = self._wait_until_stable(value, sent_at)
        else:
            wait = self.settle["power_wait"]
            logging.info(f"Mixing chamber heater at {value:g} W: waiting {duration_text(wait)}")
            time.sleep(wait)
            how = f"waited {duration_text(wait)}"
        if self.pause:
            time.sleep(self.pause)
        self.current = value
        self.steps.append(f"{value:g} {self.unit}: {how}")

    def send(self, value: float) -> None:
        """An event on a time axis (At(..., set={"T_mc": ...})): the setpoint is sent now, with NO wait for the
        temperature to be stable there: the time axis goes on, and the data shows the fridge following it (T_mc and
        T_mc_time at every point, the setpoint as T_mc_setpoint). Its value was checked with the others first."""
        if self.control != "T_mc":
            raise ValueError(f"Only T_mc can be changed by an event, not {self.control}.")
        value = float(value)
        self.sent_any = True
        self.fridge.set(self.control, value)
        self.current = None            # (not waited for: going to it again later would wait)
        self.steps.append(f"{value:g} {self.unit}: sent by an event (no wait)")
        logging.info(f"Mixing chamber setpoint {_mK(value)}, sent by an event (not waited for)")

    def wait_again(self, why: str) -> None:
        """After something that heats the mixing chamber (a field step: eddy currents), with T_mc held: wait until it
        is stable at the setpoint again, by the same rules (only readings from now on count); nothing is sent. With
        P_mc (no target to be stable at), nothing: the axis's pause is the wait."""
        if self.control != "T_mc" or self.current is None:
            return
        target = self.current
        how = self._wait_until_stable(target, time.time())
        self.steps.append(f"{target:g} K again after {why}: {how}")

    def _wait_until_stable(self, target: float, sent_at: float) -> str:
        s = self.settle
        tolerance = max(target * s["tolerance_percent"] / 100.0, s["tolerance_K"])
        started = time.time()
        deadline, reported = started + s["timeout"], started
        stable_since = None
        logging.info(f"Mixing chamber setpoint {_mK(target)}: waiting until T_mc stays within {_mK(tolerance)} of it "
                     f"for {duration_text(s['stable_for'])} (at most {duration_text(s['timeout'])}, then a question)")
        while True:
            found = self.fridge.fresh("T_mc")
            now = time.time()
            if found is not None and found[1] >= sent_at and abs(found[0] - target) <= tolerance:
                stable_since = now if stable_since is None else stable_since
                if now - stable_since >= s["stable_for"]:
                    took = duration_text(now - started)
                    logging.info(f"T_mc stable at {_mK(target)} (after {took})")
                    return f"stable after {took}"
            else:
                stable_since = None
            if now - reported >= REPORT_EVERY_S:
                reported = now
                logging.info(f"Still waiting for T_mc to be stable at {_mK(target)}: {_now_text(found)} "
                             f"({duration_text(now - started)} so far)")
            if now >= deadline:
                reply = ask.choose(
                    "temperature_not_stable",
                    f"The mixing chamber hasn't been stable at {_mK(target)} (within {_mK(tolerance)} for "
                    f"{duration_text(s['stable_for'])}) after {duration_text(now - started)}: {_now_text(found)}.",
                    options=("w", "g", "a"),
                    prompt=f"Type w to wait another {duration_text(s['timeout'])}, g to go on anyway, or a to stop "
                           f"this measurement (the heater is left as it is): ",
                    safe="a")
                if reply == "w":
                    deadline = now + s["timeout"]
                elif reply == "g":
                    self.went_on_unstable += 1
                    logging.warning(f"Going on at {_mK(target)} although T_mc isn't stable ({_now_text(found)}).")
                    return f"NOT stable after {duration_text(now - started)} (went on)"
                else:
                    raise UserAbort(f"the mixing chamber wasn't stable at {_mK(target)} after "
                                    f"{duration_text(now - started)}")
            time.sleep(CHECK_EVERY_S)

    # ---------------------------------------------------------------- the end

    def finish(self, end) -> None:
        """A completed run: to its end value (no wait), or the heater off."""
        if end == OFF:
            self.fridge.heater_off()
        else:
            self.fridge.set(self.control, float(end))
        self.current = None

    def metadata(self, end) -> dict:
        meta = {f"{self.control}_end": end if end == OFF else float(end)}
        if self.control == "T_mc":
            meta.update({f"T_mc_{key}": self.settle[key] for key in ("tolerance_percent", "tolerance_K", "stable_for",
                                                                       "timeout")})
        else:
            meta["P_mc_power_wait"] = self.settle["power_wait"]
        return meta

    def end_metadata(self) -> dict:
        meta = {f"{self.control}_steps": "; ".join(self.steps) if self.steps else "none completed"}
        if self.control == "T_mc":
            meta["T_mc_went_on_unstable"] = self.went_on_unstable
        return meta


def _mK(kelvin: float) -> str:
    return f"{kelvin * 1e3:.4g} mK"


def _now_text(found) -> str:
    return f"T_mc {_mK(found[0])} now" if found is not None else "no recent T_mc reading"
