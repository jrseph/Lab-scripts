"""
Returning the instruments to a safe state at the end of a measurement.

Every measurement runs through engine/sweep.py's run_sweep, which is laid out as:

    @ctrl_c_guard()
    def run_sweep(...):
        ...
        try:
            ...  # everything that moves an instrument
        finally:
            # = [("Ramp bias to 0 V", ...), ("Switch bias output off", ...), (the pulse off),
            #    ("Ramp gate to end value", ...)]   (the gate step checks the bias is at 0 first), with the
            # magnet and the fridge, in the safe order of engine/safe_order.py
            run_cleanup(end_steps(leaving, completed, pulse_off, pulse_is_off))

The `finally` runs whether the measurement completed, was stopped with Ctrl+C, or hit an error.

ctrl_c_guard() (decorator on run(), note the brackets):
  - the FIRST Ctrl+C stops the measurement as normal (KeyboardInterrupt);
  - every further Ctrl+C, until run() has finished, is IGNORED with a message. This covers the gap
    between the first Ctrl+C and the cleanup starting (e.g. while QCoDeS closes the dataset),
    so a quick double-tap can't skip the cleanup;
  - when run() ends, normal Ctrl+C is restored and the KeyboardInterrupt carries on to engine/run.py,
    which stops the whole run;
  - Ctrl+C presses are REMEMBERED even when they are deliberately ignored (during cleanup) or used
    to stop an interruptible step. If run() would otherwise return normally after such a press,
    the guard raises KeyboardInterrupt at the end, so ANY Ctrl+C during a measurement stops the run;
  - likewise, if the measurement finished but run_cleanup could NOT complete every step, the guard
    raises RuntimeError at the end, so the next measurement never starts from an unknown state.

run_cleanup:
  - runs the steps in order;
  - if a step FAILS (e.g. a comms error), logs which one and still tries the remaining steps;
  - IGNORES further Ctrl+C presses while it runs, so a panicked double Ctrl+C can't leave the
    device half-ramped (closing the window is the only way to force it to stop);
  - except for steps marked as interruptible (long ones, e.g. the final magnet ramp): there a
    Ctrl+C runs that step's `on_interrupt` action instead (e.g. hold the magnet);
  - finishes with a summary of anything that was NOT completed, so you know what to check by hand.

A step is either (description, action) or (description, action, on_interrupt).

Whether a measurement LEFT EVERYTHING SAFE, however it ended (for a queue that goes on after a measurement
stops, engine/queue.py):
    mark_moving()     the measurement calls this just before it first moves anything (the start of its `try`)
    left_safe()       afterwards: True if it never started moving anything, or its cleanup ran and completed
                      every step
    moved()           afterwards: True if it had started moving things
"""

import logging
import signal
import time
from contextlib import ContextDecorator
from typing import Callable, Optional, Sequence, Tuple, Union

Step = Union[Tuple[str, Callable[[], object]],
             Tuple[str, Callable[[], object], Optional[Callable[[], object]]]]

class UserAbort(Exception):
    """The user chose to abort (e.g. at a safety prompt). engine/run.py prints the reason and stops the run."""


_CLEANUP_MESSAGE = "Cleaning up - please wait. Ctrl+C is ignored until the instruments are in a safe state."


def _say(message: str) -> None:
    """A console line in the same format as the log messages. (Printed, not logged: this is called from the
    Ctrl+C handlers, where logging could deadlock if Ctrl+C arrived while a message was being written.)"""
    print(f"\n{time.strftime('%H:%M:%S')}  {message}", flush=True)

# "pressed": set by every handler below whenever Ctrl+C is pressed, including presses that are ignored.
# "cleanup_not_done": steps that run_cleanup could not complete during the current run().
# "moved": the current run() has started moving things (mark_moving). "cleanup_ran": its run_cleanup has finished.
_ctrl_c = {"pressed": False, "cleanup_not_done": [], "moved": False, "cleanup_ran": False}


def reset_run_record() -> None:
    """Forget the last measurement's record (a queue calls this before each measurement; so does ctrl_c_guard)."""
    _ctrl_c.update(pressed=False, cleanup_not_done=[], moved=False, cleanup_ran=False)


def mark_moving() -> None:
    """A measurement calls this just before it first moves anything (the start of its `try`)."""
    _ctrl_c["moved"] = True


def moved() -> bool:
    """Whether the last measurement had started moving things."""
    return _ctrl_c["moved"]


def stopping() -> bool:
    """Whether a stop is under way in this measurement: Ctrl+C was pressed (or raised as Ctrl+C, e.g. by the panel's
    Stop now: core/status.py). A further one would be a SECOND Ctrl+C (see the module docstring)."""
    return _ctrl_c["pressed"]


def mark_made_safe() -> None:
    """Everything was made safe after all (e.g. once a lost instrument was connected again: engine/queue.py)."""
    _ctrl_c.update(cleanup_ran=True, cleanup_not_done=[])


def left_safe() -> bool:
    """After a measurement, however it ended: True if it never started moving anything, or if its cleanup ran and
    completed every step (a step stopped with Ctrl+C counts as completed: Ctrl+C stops the run anyway)."""
    if not _ctrl_c["moved"]:
        return True
    return _ctrl_c["cleanup_ran"] and not _ctrl_c["cleanup_not_done"]


class ctrl_c_guard(ContextDecorator):
    """
    Use as a decorator on a measurement's run(), WITH brackets: @ctrl_c_guard()  (or as `with ctrl_c_guard():`).
    First Ctrl+C -> KeyboardInterrupt; any further Ctrl+C until the end -> ignored with a message.
    Any Ctrl+C at all during run() -> KeyboardInterrupt reaches engine/run.py once run() has finished.
    """

    def __enter__(self):
        self._previous = signal.getsignal(signal.SIGINT)
        self._stopping = False
        reset_run_record()
        signal.signal(signal.SIGINT, self._handler)
        return self

    def __exit__(self, exc_type, exc, tb):
        signal.signal(signal.SIGINT, self._previous)
        if exc_type is None and _ctrl_c["cleanup_not_done"]:
            # The measurement finished but the instruments are NOT all in their safe state:
            # stop the whole run rather than start the next measurement from an unknown state.
            raise RuntimeError("Cleanup did not complete, stopping the run. Check by hand: "
                               + "; ".join(_ctrl_c["cleanup_not_done"]))
        if exc_type is None and _ctrl_c["pressed"]:
            # A press was absorbed by the cleanup (ignored, or used to stop an interruptible step).
            # The measurement itself finished, but you asked to stop, so stop the whole run now.
            _say("Ctrl+C was pressed during this measurement: stopping the run.")
            raise KeyboardInterrupt
        return False   # never swallow the exception: engine/run.py needs to see the KeyboardInterrupt

    def _handler(self, signum, frame):
        _ctrl_c["pressed"] = True
        if not self._stopping:
            self._stopping = True
            _say("Ctrl+C: stopping the measurement and returning instruments to a safe state...")
            raise KeyboardInterrupt
        _say(_CLEANUP_MESSAGE)


class _IgnoreCtrlC:
    """While active, Ctrl+C prints a message instead of raising KeyboardInterrupt."""

    def __enter__(self):
        self._previous = signal.getsignal(signal.SIGINT)
        signal.signal(signal.SIGINT, self._handler)
        return self

    def __exit__(self, *exc):
        signal.signal(signal.SIGINT, self._previous)
        return False

    @staticmethod
    def _handler(signum, frame):
        _ctrl_c["pressed"] = True
        _say(_CLEANUP_MESSAGE)


class _AllowCtrlC:
    """Temporarily restore normal Ctrl+C (raise KeyboardInterrupt), e.g. during an interruptible step."""

    def __enter__(self):
        self._previous = signal.getsignal(signal.SIGINT)
        signal.signal(signal.SIGINT, signal.default_int_handler)
        return self

    def __exit__(self, *exc):
        signal.signal(signal.SIGINT, self._previous)
        return False


def run_cleanup(steps: Sequence[Step]) -> list[str]:
    """
    Run each cleanup step in order (see module docstring). Returns the descriptions of the steps
    that did not complete; an empty list means everything is in its safe state.
    """
    not_done: list[str] = []

    with _IgnoreCtrlC():
        logging.debug("Returning instruments to a safe state...")
        for step in steps:
            description, action = step[0], step[1]
            on_interrupt = step[2] if len(step) > 2 else None
            try:
                if on_interrupt is None:
                    action()
                else:
                    logging.info(f"{description} (press Ctrl+C to stop this step instead)")
                    try:
                        with _AllowCtrlC():
                            action()
                    except KeyboardInterrupt:
                        _ctrl_c["pressed"] = True
                        logging.warning(f"Ctrl+C during '{description}': stopping this step.")
                        not_done.append(f"{description} (stopped with Ctrl+C)")
                        on_interrupt()
                        continue
                logging.debug(f"  done: {description}")
            except Exception as e:
                logging.error(f"  FAILED: {description} ({type(e).__name__}: {e})")
                not_done.append(f"{description} (failed: {e})")
                # Only genuine failures count here; a step you stopped with Ctrl+C is deliberate
                _ctrl_c["cleanup_not_done"].append(f"{description} (failed: {e})")

    _ctrl_c["cleanup_ran"] = True
    if not_done:
        logging.error("Cleanup finished, but these steps were NOT completed - please check them by hand:\n    "
                      + "\n    ".join(not_done))
    else:
        logging.debug("Cleanup finished: all instruments in their safe state.")
    return not_done
