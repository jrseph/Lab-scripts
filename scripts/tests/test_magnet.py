"""
The magnet helpers (instrument_helpers/mips.py): ramping the field, its limits, and the switch-heater
check, against a simulated iPS on a simulated clock (ramps take no real time). No instruments needed.

Run from the scripts folder:      python tests/test_magnet.py

The rules:
  - a field step only starts once the iPS reports the new target; it ends when the iPS reports HOLD
    AT the target (the iPS's own controller decides when the field is stable);
  - anything else stops the measurement with an error: the target never updating, a ramp that never
    finishes (the magnet is then set to HOLD), CLAMP, or HOLD at the wrong field (e.g. Hold pressed on
    the front panel);
  - fields beyond the configured limit (8 T by default) are refused before anything moves;
  - the switch-heater check only stops a run if the heater reads OFF and the user says no.
"""

import helpers  # noqa: F401  (sets up the import path)
from helpers import keyboard, refused, run_tests

from config.mips_config import MiPSConfig  # noqa: E402
import measurements.instrument_helpers.mips as mips_mod  # noqa: E402
from measurements.instrument_helpers.mips import check_switch_heater, make_field_parameter, ramp_field_z  # noqa: E402


class Clock:
    def __init__(self):
        self.t = 0.0
    def monotonic(self):
        return self.t
    def sleep(self, dt):
        self.t += dt


clock = Clock()
mips_mod.time = clock


class SimulatedGRPZ:
    """
    The iPS's Z supply. The field ramps towards the target at `rate` T/s while the status is TO SET, then
    the status returns to HOLD (as the iPS's controller does). Ways it can go wrong:
      ignores_target  the target read-back never changes
      stuck           the status goes to TO SET but the field never moves
      panel_hold_at   Hold pressed on the front panel this many seconds into the ramp
      clamp_at        the iPS goes to CLAMP this many seconds into the ramp
      status_lag      for this many seconds after the ramp starts, the status still reads HOLD
    """
    def __init__(self, field=0.0, rate=0.1 / 60, target_delay=0.3, status_lag=0.0, stuck=False,
                 ignores_target=False, panel_hold_at=None, clamp_at=None):
        self._field, self._rate = field, rate
        self._target, self._pending, self._pending_t = field, None, None
        self._status, self._ramp_t, self._ramp_from = "HOLD", None, field
        self.target_delay, self.status_lag, self.stuck, self.ignores_target = target_delay, status_lag, stuck, ignores_target
        self.panel_hold_at, self.clamp_at = panel_hold_at, clamp_at
        self.ramps_started, self.holds_sent = 0, 0

    def _update(self):
        now = clock.t
        if self._pending is not None and now - self._pending_t >= self.target_delay and not self.ignores_target:
            self._target, self._pending = self._pending, None
        if self._ramp_t is None:
            return
        elapsed = now - self._ramp_t
        if elapsed < self.status_lag:
            return
        if self.clamp_at is not None and elapsed >= self.clamp_at:
            self._status, self._ramp_t = "CLAMP", None
            return
        self._status = "TO SET"
        if self.stuck:
            return
        step = self._rate * (elapsed - self.status_lag)
        distance = self._target - self._ramp_from
        direction = 1 if distance > 0 else -1
        if self.panel_hold_at is not None and elapsed >= self.panel_hold_at:
            self._field = self._ramp_from + self._rate * (self.panel_hold_at - self.status_lag) * direction
            self._status, self._ramp_t = "HOLD", None
            return
        if abs(distance) <= step:
            self._field, self._status, self._ramp_t = self._target, "HOLD", None
        else:
            self._field = self._ramp_from + step * direction

    def field_target(self, value=None):
        if value is None:
            self._update()
            return self._target
        self._pending, self._pending_t = float(value), clock.t

    def field(self):
        self._update()
        return round(self._field, 5)            # the iPS reports 5 decimal places

    def field_ramp_rate(self):
        return self._rate

    def ramp_status(self, value=None):
        if value is None:
            self._update()
            return self._status
        if value == "HOLD":
            self._update()
            self._status, self._ramp_t = "HOLD", None
            self.holds_sent += 1

    def ramp_to_target(self):
        self._update()
        self.ramps_started += 1
        self._ramp_t, self._ramp_from = clock.t, self._field


def ramp(grpz, target):
    """Ramp with no extra settling pause. Returns 'done' or the error message."""
    try:
        ramp_field_z(grpz, target, settle_pause=0)
        return "done"
    except RuntimeError as e:
        return str(e)


def test_normal_ramps_end_holding_at_the_target():
    for start, target in ((0.0, 1e-3), (1e-3, -48.51e-3)):
        grpz = SimulatedGRPZ(field=start)
        assert ramp(grpz, target) == "done" and grpz.field() == round(target, 5) and grpz.ramp_status() == "HOLD"


def test_status_still_reading_hold_just_after_the_ramp_starts():
    """
    If the iPS still reported HOLD for a moment after the ramp starts, the wait would end at once. The field
    check then catches it: the run stops with an error rather than measuring at the wrong field. (Safe, but it
    would stop a long run. The ramp status is the iPS's commanded action, so a lag is not expected.)
    """
    grpz = SimulatedGRPZ(status_lag=0.5)
    result = ramp(grpz, 1e-3)
    assert "not the target" in result, result


def test_a_target_that_never_updates_is_not_ramped_to():
    grpz = SimulatedGRPZ(ignores_target=True)
    result = ramp(grpz, 2e-3)
    assert "did not update" in result and grpz.ramps_started == 0, result


def test_a_ramp_that_never_finishes_is_held_and_stops_the_run():
    grpz = SimulatedGRPZ(stuck=True)
    result = ramp(grpz, 10e-3)
    assert "did not reach" in result and grpz.holds_sent == 1, result


def test_hold_pressed_on_the_front_panel_mid_ramp():
    grpz = SimulatedGRPZ()
    result = ramp(grpz, 50e-3)
    assert "done" == result, "without a front-panel HOLD it completes"
    grpz = SimulatedGRPZ(panel_hold_at=10)
    result = ramp(grpz, 50e-3)
    assert "not the target" in result, result


def test_clamp_mid_ramp_stops_the_run():
    result = ramp(SimulatedGRPZ(clamp_at=5), 50e-3)
    assert "CLAMP" in result, result


def test_field_limits_are_refused_before_anything_moves():
    grpz = SimulatedGRPZ()
    class Mips:
        GRPZ = grpz
    field = make_field_parameter(Mips(), MiPSConfig.get_defaults(), settle_pause=0)
    field.validate(8.0)
    field.validate(-8.0)
    refused(lambda: field(8.5), "8.5")
    assert grpz.ramps_started == 0 and grpz._pending is None, "nothing may be sent for a refused field"


def test_switch_heater_check():
    class Heater:
        def __init__(self, reply):
            self.reply = reply
        def heater_switch(self):
            if isinstance(self.reply, Exception):
                raise self.reply
            return self.reply
    for label, reply, answer, expected in (("reads ON", "ON", "", True), ("reads OFF, continue", "OFF", "y", True),
                                           ("reads OFF, stop", "OFF", "n", False), ("reply not understood", "INVALID", "", True),
                                           ("can't be read", TimeoutError("VISA timeout"), "", True)):
        with keyboard(answer) as (prompts, _):
            result = check_switch_heater(Heater(reply))
        assert result is expected, f"heater {label}: returned {result}"
        assert bool(prompts) == (reply == "OFF"), f"heater {label}: should only ask when it reads OFF"


def test_switch_heater_check_with_an_older_driver():
    """An older QCoDeS driver has no heater_switch parameter: the check asks the iPS for SIG:SWHT directly."""
    class OlderSupply:
        def __init__(self, reply):
            self.reply, self.asked = reply, []
        def _param_getter(self, command):
            self.asked.append(command)
            return self.reply
    for reply, answer, expected in ((":ON", "", True), ("OFF", "n", False)):
        supply = OlderSupply(reply)
        with keyboard(answer) as (prompts, shown):
            assert check_switch_heater(supply) is expected
        assert supply.asked == ["SIG:SWHT"]
        assert (reply == "OFF") == bool(prompts)
    supply = OlderSupply("ON")
    with keyboard() as (_, shown):
        check_switch_heater(supply)
    assert any("Switch heater reads ON" in line for line in shown), shown


if __name__ == "__main__":
    run_tests(globals())
