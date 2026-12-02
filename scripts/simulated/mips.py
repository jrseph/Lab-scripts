"""
A simulated Mercury iPS (GRPZ supply only) on a simulated clock (no instrument needed), for the tests; python
main.py --simulate uses it too (simulated/lab.py). Patch measurements.instrument_helpers.mips.time with `clock`, so
magnet ramps take no real time (or give FakeGRPZ a clock of its own: anything with .t, the time in s).
"""
import signal


class FakeClock:
    def __init__(self): self.t = 0.0
    def monotonic(self): return self.t
    def sleep(self, dt): self.t += dt

clock = FakeClock()


class FakeGRPZ:
    """Field ramps linearly to the target at `rate` T/s while TO SET, then returns to HOLD (like the iPS PID)."""
    def __init__(self, field=0.0, rate=0.1 / 60, target_delay=0.3, clamp_on_target=None, interrupt_on_status_call=None,
                 ctrl_c_while_ramping_to=None, clock=None):
        self._clock = clock if clock is not None else globals()["clock"]     # default: this module's clock
        self._field, self._rate = field, rate
        self._target, self._pending, self._pending_t = field, None, None
        self._status, self._ramp_t, self._ramp_from = "HOLD", None, field
        self.target_delay = target_delay
        self.clamp_on_target = clamp_on_target                  # go to CLAMP when ramping to this target
        self.interrupt_on_status_call = interrupt_on_status_call  # send a real Ctrl+C (SIGINT) on the Nth status read
        self.ctrl_c_while_ramping_to = ctrl_c_while_ramping_to  # send Ctrl+C a few status reads into a ramp to this target
        self._ramping_to_watched = 0
        self.status_calls, self.log = 0, []

    def _update(self):
        now = self._clock.t
        if self._pending is not None and now - self._pending_t >= self.target_delay:
            self._target, self._pending = self._pending, None
        if self._ramp_t is None:
            return
        if self.clamp_on_target is not None and abs(self._target - self.clamp_on_target) < 1e-9 and now - self._ramp_t > 0.2:
            self._status, self._ramp_t = "CLAMP", None
            return
        self._status = "TO SET"
        step = self._rate * (now - self._ramp_t)
        d = self._target - self._ramp_from
        if abs(d) <= step:
            self._field, self._status, self._ramp_t = self._target, "HOLD", None
        else:
            self._field = self._ramp_from + step * (1 if d > 0 else -1)

    def field_target(self, v=None):
        if v is None:
            self._update(); return self._target
        self._pending, self._pending_t = float(v), self._clock.t
    def field(self):
        self._update(); return round(self._field, 5)
    def field_ramp_rate(self, v=None):
        if v is None:
            return self._rate
        self._rate = float(v)
    def heater_switch(self): return "ON"
    def ramp_status(self, v=None):
        if v is None:
            self.status_calls += 1
            if self.interrupt_on_status_call == self.status_calls:
                self.log.append("<Ctrl+C>")
                signal.raise_signal(signal.SIGINT)
            if self._ramping_to_watched:
                self._ramping_to_watched += 1
                if self._ramping_to_watched == 4:      # a few reads into the watched ramp
                    self.log.append("<Ctrl+C>")
                    signal.raise_signal(signal.SIGINT)
            self._update(); return self._status
        if v == "HOLD":
            self._update(); self._status, self._ramp_t = "HOLD", None
            self.log.append(f"HOLD at {round(self._field, 5)} T")
    def ramp_to_target(self):
        self._update()
        self._ramp_t, self._ramp_from = self._clock.t, self._field
        self.log.append(f"ramp to {self._target} T")
        if self.ctrl_c_while_ramping_to is not None and abs(self._target - self.ctrl_c_while_ramping_to) < 1e-9:
            self._ramping_to_watched = 1


class FakeMiPS:
    def __init__(self, grpz):
        self.GRPZ, self.field_limits = grpz, None

    def set_new_field_limits(self, limits):     # (the driver's; this project checks the limit itself)
        self.field_limits = limits
