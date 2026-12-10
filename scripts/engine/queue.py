"""
Run a queue of measurements, one after another, each with its own lock-in settings.

    results = run_queue(station, exp, queue, settings, wiring=..., magnet=..., voltage_steps=...,
                        device_limits=..., extra_metadata=..., unattended=False, fridge=None)

For each measurement, in order:
    1. its lock-in settings are applied (the bias is at 0 V and off between measurements); a measurement that
       doesn't use the lock-in (e.g. only the fridge's temperature) skips this;
    2. it runs through the sweep engine (engine/sweep.py), with all the usual checks and the safe cleanup.
A summary of what completed, what stopped and why, and what was skipped is shown at the end, however the queue
ends.

WHEN A MEASUREMENT STOPS (an error, e.g. an instrument that stops answering, or a question answered "abort"):
  - attended (the default): the WHOLE queue stops, and the rest are skipped: you are there to decide what next.
  - unattended: the queue GOES ON with the next measurement, as long as the one that stopped left everything
    safe: it hadn't moved anything yet, or its cleanup completed every step (bias at 0 V and off, the AWG output
    off, the gate at its end value). The whole queue stops instead if
      - its cleanup did not complete (something may not be in its safe state: check by hand), or
      - it sweeps or holds the field and had started (the magnet is left HOLDING where it got to).
    A measurement that sets the fridge (T_mc, P_mc) leaves the heater as it is when it stops: DECS keeps holding
    it, which is safe, so the queue goes on (the next measurement records the fridge's temperature if it reads
    it, and sets its own if it has one).
  - Ctrl+C always stops the whole queue.

unattended=True also means no question waits for the keyboard while the queue runs: each gets the answer set
in advance in `answers` (by question id, see core/ask.py), or else its safe answer. For the questions that can
come up during a run, the safe answer is "abort": that measurement stops before anything has moved, and the
queue goes on.

A LOST CONNECTION (core/reconnect.py), attended or not: each command is tried again for up to 3 minutes, so a short
drop doesn't stop anything. With a `reconnector` (engine/run.py gives one):
  - before each measurement, the instruments it uses must answer; one that doesn't is connected again (if it
    still can't be reached, the measurement stops before anything moves);
  - if a measurement stopped and its cleanup couldn't be done because an instrument was lost, that instrument is
    connected again and the outputs are made safe on the new connection (bias to 0 and off, the AWG output off,
    the gate to its end value; the magnet held). If that works, everything counts as left safe (above).
"""

import logging
import time as _clock
from dataclasses import dataclass
from typing import Optional

from config.user_config import UserConfig
from core import ask, safety, status
from core.safety import run_cleanup
from core.setup_mfli import apply_lockin_config
from core.utils import duration_text
from engine.safe_order import Leaving, end_steps, mfli_leaving
from engine.sweep import run_sweep
from instruments.awg5204 import switch_outputs_off
from measurements.instrument_helpers.mips import hold_field
from measurements.instrument_helpers.outputs import MFLIOutputs


@dataclass
class Result:
    name: str
    status: str                  # "completed", "stopped (<reason>)" or "skipped"
    run_id: Optional[int] = None
    seconds: float = 0.0


def run_queue(station, exp, queue: list, settings: list, *, wiring, magnet, voltage_steps: dict,
              device_limits: dict, extra_metadata: dict, unattended: bool = False, answers: Optional[dict] = None,
              apply_settings=apply_lockin_config, log_file: Optional[str] = None,
              pulses: Optional[dict] = None, awg_lines: Optional[dict] = None, fridge=None,
              reconnector=None, temperature_settle: Optional[dict] = None) -> list[Result]:
    """Run each Sweep in `queue` with its Settings (from config/settings.resolve_settings). See the module docstring.
    pulses, awg_lines, temperature_settle: as written in my_setup/ (for measurements with a pulse, or that set the fridge).
    fridge: from core/fridge.py, or None.
    reconnector: core/reconnect.Reconnector, or None (no checks or reconnections between measurements)."""
    if len(settings) != len(queue):
        raise ValueError(f"{len(queue)} measurements but {len(settings)} sets of settings.")
    results = [Result(name=sweep.dataset_name(), status="skipped") for sweep in queue]

    def answering():
        # A fresh one for each measurement, so a question that stopped the measurement before isn't taken for
        # the same question coming back after its answer
        return ask.unattended(answers) if unattended else ask.use(ask.current())

    try:
        for number, (sweep, setting) in enumerate(zip(queue, settings), start=1):
            if number > 1 and status.stop_after_asked():  # (asked from the panel: core/status.py)
                logging.warning(f"Stopping after measurement {number - 1}, as asked from the panel: the rest of the "
                                f"queue is skipped.")
                break
            result = results[number - 1]
            config = UserConfig(mfli=setting.config, mips=magnet)
            logging.info(f"Measurement {number} of {len(queue)}: {sweep.dataset_name()}")
            status.measurement(number, "running")          # (for the panel: core/status.py)
            start = _clock.perf_counter()
            result.status = "stopped"
            safety.reset_run_record()
            try:
                status.stoppable(True)                     # (a stop from the panel may act from now...)
                with answering():
                    if reconnector is not None:              # each instrument it uses answers (connected again if not)
                        reconnector.check(sweep.instruments() - {"proteox"})
                    if sweep.uses_mfli():
                        apply_settings(station, config, wiring)
                    run_id = run_sweep(station, exp, sweep, voltage_steps=voltage_steps, extra_metadata=extra_metadata,
                                       config=config, device_limits=device_limits, wiring=wiring,
                                       pulses=pulses, awg_lines=awg_lines, fridge=fridge,
                                       temperature_settle=temperature_settle)
            except BaseException as e:
                status.stoppable(False)
                reason = (("Stop from the panel, as Ctrl+C" if status.stopped_from_panel() else "Ctrl+C")
                          if isinstance(e, KeyboardInterrupt) else f"{type(e).__name__}: {e}")
                result.status = f"stopped ({reason})"
                status.results(results, upto=number)
                if isinstance(e, Exception) and reconnector is not None and not safety.left_safe():
                    _make_safe_again(station, sweep, config, wiring, voltage_steps, device_limits, awg_lines,
                                     reconnector, number)
                if not _goes_on(e, sweep, unattended, number, len(queue)):
                    raise
                continue
            finally:
                status.stoppable(False)                    # (...until it has ended, however it ended)
                result.seconds = _clock.perf_counter() - start
            result.status, result.run_id = "completed", run_id
            status.results(results, upto=number)
    finally:
        status.results(results)                        # (the ones never started: skipped)
        with answering():
            ask.tell(format_results(results, log_file))
    return results


def _make_safe_again(station, sweep, config, wiring, voltage_steps, device_limits, awg_lines, reconnector,
                     number: int) -> bool:
    """After a measurement whose cleanup couldn't be done because an instrument was lost: connect it again, then
    make the outputs safe on the new connection, in the usual order. True if everything is safe now."""
    lost = reconnector.lost()
    if not lost:
        return False                       # the cleanup failed for another reason: left as it is (check by hand)
    logging.warning(f"Measurement {number}'s cleanup couldn't be done ({', '.join(lost)} not answering): connecting "
                    f"again to make everything safe.")
    try:
        for name in lost:
            reconnector.reconnect(name)
        # As after any stop (engine/safe_order.py): the magnet's HOLD, the bias to 0 and off, the pulse off, the gate
        # to its end value; the fridge and the field are left where they are
        leaving, pulse_off, awg_is_off = [], [], None
        if sweep.uses_field():
            leaving.append(Leaving("slow", steps=[],
                                   if_stopped=[("Hold magnet at its current field",
                                                lambda: hold_field(station.mips.GRPZ))]))
        if sweep.uses_mfli():
            outputs = MFLIOutputs(station.mfli, wiring, config.mfli, voltage_steps, device_limits)
            leaving += mfli_leaving(outputs, sweep.end.get("V_g"),
                                    {name: sweep.end.get(name) for name in sweep.wiring_outputs(wiring)})
            awg_off = {"done": sweep.pulse is None}
            if sweep.pulse is not None:
                channels = [channel for channel, line in (awg_lines or {}).items() if line.get("gate") == "V_g"]

                def awg_outputs_off():
                    switch_outputs_off(station.awg, channels)
                    awg_off["done"] = True
                pulse_off.append(("Switch AWG output off and stop the AWG", awg_outputs_off))

            def awg_is_off():
                if not awg_off["done"]:
                    raise RuntimeError("the AWG output may still be on, so the gate was left where it is")
        steps = end_steps(leaving, completed=False, pulse_off=pulse_off, pulse_is_off=awg_is_off)
    except Exception as e:
        logging.error(f"Measurement {number}: the outputs could NOT be made safe ({type(e).__name__}: {e}). Check them "
                      f"by hand (python make_safe.py).")
        return False
    if run_cleanup(steps):
        return False                       # (run_cleanup has said what wasn't done)
    safety.mark_made_safe()
    logging.info(f"Measurement {number}: everything is safe now, on the new connection.")
    return True


def _goes_on(error: BaseException, sweep, unattended: bool, number: int, total: int) -> bool:
    """Whether the queue goes on after measurement `number` stopped with `error` (see the module docstring)."""
    if not unattended or not isinstance(error, Exception):        # attended, or Ctrl+C
        return False
    if not safety.left_safe():
        logging.error(f"Measurement {number} stopped, and its cleanup did NOT complete: stopping the queue (the "
                      f"rest are skipped). Check the instruments by hand.")
        return False
    if sweep.uses_field() and safety.moved():
        logging.error(f"Measurement {number} stopped while using the magnet: it is HOLDING where it got to, so the "
                      f"queue stops (the rest are skipped).")
        return False
    if number < total:
        logging.warning(f"Measurement {number} stopped ({type(error).__name__}: {error}). Everything was left safe, "
                        f"so the queue goes on with measurement {number + 1} (unattended).")
    return True


def format_results(results: list[Result], log_file: Optional[str] = None) -> str:
    width = min(max((len(r.status) for r in results), default=9), 60)
    lines = ["", "=" * 30 + " QUEUE SUMMARY " + "=" * 30]
    for number, r in enumerate(results, start=1):
        dataset = f"run id {r.run_id}" if r.run_id is not None else "-"
        took = duration_text(r.seconds) if r.status != "skipped" else "-"
        lines.append(f"  {number:>2}. {r.status[:60]:<{width}}  {dataset:<10}  {took:>10}   {r.name}")
    done = sum(r.status == "completed" for r in results)
    lines.append(f"  {done} of {len(results)} completed.")
    if log_file:
        lines.append(f"  Full log of this run: {log_file}")
    return "\n".join(lines)
