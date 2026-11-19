"""
Run a queue of measurements, one after another, each with its own lock-in settings.

    results = run_queue(station, exp, queue, settings, wiring=..., magnet=..., voltage_steps=...,
                        device_limits=..., extra_metadata=..., unattended=False)

For each measurement, in order:
    1. its lock-in settings are applied (the bias is at 0 V and off between measurements);
    2. it runs through the sweep engine (engine/sweep.py), with all the usual checks and the safe cleanup.
Any error or Ctrl+C stops the WHOLE queue (the measurement that was running cleans up first); the rest are
skipped. A summary of what ran, what stopped and what was skipped is printed either way.

unattended=True: no question waits for the keyboard while the queue runs. Each gets the answer set in
advance in `answers` (by question id, see core/ask.py) or its safe answer, which stops the queue.
"""

import logging
import time as _clock
from dataclasses import dataclass
from typing import Optional

from config.user_config import UserConfig
from core import ask
from core.setup_mfli import apply_lockin_config
from engine.sweep import run_sweep


@dataclass
class Result:
    name: str
    status: str                  # "completed", "stopped: <reason>" or "skipped"
    run_id: Optional[int] = None
    seconds: float = 0.0


def run_queue(station, exp, queue: list, settings: list, *, wiring, magnet, voltage_steps: dict,
              device_limits: dict, extra_metadata: dict, unattended: bool = False, answers: Optional[dict] = None,
              apply_settings=apply_lockin_config, log_file: Optional[str] = None,
              pulses: Optional[dict] = None, awg_lines: Optional[dict] = None) -> list[Result]:
    """Run each Sweep in `queue` with its Settings (from config/settings.resolve_settings). See the module docstring.
    pulses, awg_lines: as in main.py (for measurements with a pulse)."""
    if len(settings) != len(queue):
        raise ValueError(f"{len(queue)} measurements but {len(settings)} sets of settings.")
    results = [Result(name=sweep.dataset_name(), status="skipped") for sweep in queue]
    answering = ask.unattended(answers) if unattended else ask.use(ask.current())
    try:
        with answering:
            for number, (sweep, setting) in enumerate(zip(queue, settings), start=1):
                config = UserConfig(mfli=setting.config, mips=magnet)
                logging.info(f"Measurement {number} of {len(queue)}: {sweep.dataset_name()}")
                start = _clock.perf_counter()
                results[number - 1].status = "stopped"
                try:
                    apply_settings(station, config, wiring)
                    run_id = run_sweep(station, exp, sweep, voltage_steps=voltage_steps, extra_metadata=extra_metadata,
                                       config=config, device_limits=device_limits, wiring=wiring,
                                       pulses=pulses, awg_lines=awg_lines)
                except BaseException as e:
                    reason = "Ctrl+C" if isinstance(e, KeyboardInterrupt) else f"{type(e).__name__}: {e}"
                    results[number - 1].status = f"stopped ({reason})"
                    raise
                finally:
                    results[number - 1].seconds = _clock.perf_counter() - start
                results[number - 1].status, results[number - 1].run_id = "completed", run_id
    finally:
        ask.tell(format_results(results, log_file))
    return results


def _duration(seconds: float) -> str:
    seconds = int(round(seconds))
    hours, rest = divmod(seconds, 3600)
    minutes, secs = divmod(rest, 60)
    return f"{hours} h {minutes:02d} min" if hours else (f"{minutes} min {secs:02d} s" if minutes else f"{secs} s")


def format_results(results: list[Result], log_file: Optional[str] = None) -> str:
    width = min(max((len(r.status) for r in results), default=9), 60)
    lines = ["", "=" * 30 + " QUEUE SUMMARY " + "=" * 30]
    for number, r in enumerate(results, start=1):
        dataset = f"run id {r.run_id}" if r.run_id is not None else "-"
        took = _duration(r.seconds) if r.status != "skipped" else "-"
        lines.append(f"  {number:>2}. {r.status[:60]:<{width}}  {dataset:<10}  {took:>10}   {r.name}")
    done = sum(r.status == "completed" for r in results)
    lines.append(f"  {done} of {len(results)} completed.")
    if log_file:
        lines.append(f"  Full log of this run: {log_file}")
    return "\n".join(lines)
