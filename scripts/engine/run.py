"""
Running the queue written in main.py: what happens when you type  python main.py.

main.py and my_setup/ hold every value; this file holds none. run_main() takes them all by name, and:
  1. checks every queued measurement (limits, settings, durations) before connecting anything;
  2. connects only the instruments needed, checks the cables match the wiring, and shows ONE confirmation
     screen: press Enter to start;
  3. runs the measurements in order (engine/queue.py).
It returns the exit code main.py exits with (0: finished or stopped before anything changed; 1: stopped by a
problem, Ctrl+C, or an answer).

The run holds core/run_lock.py's lock throughout: one program at a time uses the instruments.

    python main.py --simulate                the same, on simulated instruments, into a database of its own
    python main.py --simulate --real-time    the same, with every wait kept (the default skips them)
(simulated/lab.py: what is simulated, and how it is kept apart from the real lab.)
    python main.py --check                   only step 1, and what would run (engine/check.py): nothing is
                                             connected, no lock is taken, no log is written
    python main.py --check --json FILE       the same, also written as data to FILE (the panel's Plan tab)
    python main.py --from-panel              (added by the panel's Start buttons: only said in the log)
"""

import argparse
import logging
import os
import sys

from qcodes.dataset import initialise_or_create_database_at, load_or_create_experiment

from config.user_config import UserConfig
from core import ask, run_lock, status
from core.fridge import connect_fridge
from core.logs import setup_logging
from core.reconnect import Reconnector
from core.safety import UserAbort
from core.setup_station import initialise_station
from engine.check import check_data, check_queue, check_text, error_data, write_json
from engine.confirmation import ask_to_start, confirmation_text
from engine.preflight import format_preflight, preflight_queue
from engine.queue import run_queue


def run_main(*, database_path, show_debug, keep_logs_days, experiment_name, sample_name, extra_metadata,
             wiring, dividers, amp_sensitivity, awg_lines, magnet_setup, voltage_steps, device_limits,
             read_fridge, temperature_settle, lockin, lockin_presets, pulses,
             unattended, unattended_answers, acquire_always, queue, more_outputs=None, command_line=None):
    """Check, connect, confirm and run `queue`, with the settings from main.py and my_setup/. Returns main.py's exit
    code. more_outputs: the outputs by name in my_setup/device.py (None: none, as from a main.py older than them).
    command_line: what was typed after  python main.py  (e.g. ["--simulate"]; None: nothing)."""
    settings = dict(locals())                       # every setting above, by name
    typed = sys.argv[1:] if os.path.basename(sys.argv[0] or "") == "main.py" else []
    if command_line is None and typed:
        # An older main.py whose last line doesn't pass on what was typed: --check or --simulate would be ignored,
        # and a real run would start
        print(f"\nYou typed python main.py {' '.join(typed)}, but this main.py doesn't pass that on: its last line needs "
              f"command_line=sys.argv[1:] (as in the repository's main.py). Nothing has been run.")
        return 1
    options = parse_command_line(settings.pop("command_line"))
    if options.check:                               # only the check: no lock, no database, no log, nothing connected
        return _check_only(options.json, **settings)
    # One program at a time uses the instruments (core/run_lock.py): held for the whole run. A simulated run holds
    # the simulated lab's own lock (its folder is the state folder while inside SimulatedLab).
    program = "python main.py" + (" --simulate" if options.simulate else "")
    operator = str(extra_metadata.get("operator") or "")
    # While it holds the lock, the run publishes what it is doing for the panel (core/status.py; never waited for).
    try:
        if not options.simulate:
            with run_lock.held(program, operator) as lock, \
                    status.publishing(program=program, operator=operator, simulated=False):
                return _run(lab=None, lock=lock, from_panel=options.from_panel, **settings)
        from simulated.lab import SimulatedLab
        with SimulatedLab(real_time=options.real_time) as lab:
            settings["database_path"] = lab.database_path
            settings["extra_metadata"] = {**extra_metadata, "simulated": True}
            with run_lock.held(program, operator) as lock, \
                    status.publishing(program=program, operator=operator, simulated=True):
                return _run(lab=lab, lock=lock, from_panel=options.from_panel, **settings)
    except run_lock.RunInProgress as e:
        print(f"\n{e}\nNothing has been connected or changed.")
        return 1


def gates_now(mfli, wiring) -> dict:
    """Where each gate is now, read from the MFLI (nothing is set): V_g, and each gate in more_outputs. The
    pre-flight's estimate starts there (engine/preflight.py's `start`)."""
    now = {}
    if wiring.V_g is not None:
        now["V_g"] = float(mfli.auxouts[wiring.V_g.aux_index].offset())
    for name, out in wiring.more_outputs.items():
        if out.kind == "gate":
            now[name] = float(mfli.auxouts[out.route.aux_index].offset())
    return now


def parse_command_line(command_line) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="python main.py", description="Check, then run, the queue in main.py.")
    parser.add_argument("--simulate", action="store_true",
                        help="run on simulated instruments (no hardware), into a database of its own")
    parser.add_argument("--real-time", action="store_true",
                        help="with --simulate: keep every wait, as in the lab (by default they are skipped)")
    parser.add_argument("--check", action="store_true",
                        help="only check the queue and show what would run; nothing is connected (works while "
                             "another program uses the instruments)")
    parser.add_argument("--json", metavar="FILE", help="with --check: also write the check as data to FILE (the "
                                                       "panel's Plan tab reads it)")
    parser.add_argument("--from-panel", action="store_true",
                        help="added by the panel's Start buttons (python panel.py): only said in the log")
    options = parser.parse_args(list(command_line or []))
    if options.real_time and not options.simulate:
        parser.error("--real-time only goes with --simulate")
    if options.json and not options.check:
        parser.error("--json only goes with --check")
    if options.check and options.simulate:
        parser.error("--check only checks the queue (nothing is run or connected): leave out --simulate")
    return options


def _check_only(json_path, *, queue, acquire_always, wiring, dividers, amp_sensitivity, lockin, lockin_presets,
                magnet_setup, unattended, unattended_answers, voltage_steps, device_limits, pulses, awg_lines,
                temperature_settle, more_outputs, **unused) -> int:
    """python main.py --check: print the check (engine/check.py); with json_path, also write it as data. Exit code 0
    if nothing stops the queue, 1 otherwise."""
    try:
        checked = check_queue(queue=queue, acquire_always=acquire_always, wiring=wiring, dividers=dividers,
                              amp_sensitivity=amp_sensitivity, lockin=lockin, lockin_presets=lockin_presets,
                              magnet_setup=magnet_setup, unattended_answers=unattended_answers,
                              voltage_steps=voltage_steps, device_limits=device_limits, pulses=pulses,
                              awg_lines=awg_lines, temperature_settle=temperature_settle, more_outputs=more_outputs)
    except ValueError as e:
        print(f"\n{e}")
        write_json(json_path, error_data(str(e)))
        return 1
    if not checked.queue:
        print("The queue is empty: add measurements to `queue` in main.py.")
    print(check_text(checked, unattended=unattended, unattended_answers=unattended_answers))
    write_json(json_path, check_data(checked, unattended=unattended, unattended_answers=unattended_answers))
    return 0 if checked.ok else 1


def _run(*, lab, lock, from_panel=False, database_path, show_debug, keep_logs_days, experiment_name, sample_name,
         extra_metadata, wiring, dividers, amp_sensitivity, awg_lines, magnet_setup, voltage_steps, device_limits,
         read_fridge, temperature_settle, lockin, lockin_presets, pulses,
         unattended, unattended_answers, acquire_always, queue, more_outputs=None):
    """run_main's work. lab: a simulated/lab.py SimulatedLab (a simulated run), or None (the real instruments).
    lock: the core/run_lock.py lock this run holds. from_panel: started by the panel's Start button (logged)."""
    # (status.outcome: how the run ended, for the panel: each return below says it)
    if not database_path.strip():
        print("Set database_path in my_setup/device.py (where the data goes) before the first run.")
        status.outcome("database_path isn't set: nothing was run")
        return 1
    log_file = setup_logging(database_path, show_debug=show_debug, keep_logs_days=keep_logs_days,
                             label="[SIMULATED] " if lab is not None else "")
    status.follow_log()
    status.stage("checking", log_file=log_file, database=os.path.abspath(database_path))   # (the panel's notes)
    if from_panel:
        logging.info("Started with the panel's Start button: this window is the run's console.")
    if lab is not None:
        logging.info(lab.describe())
    if lock.unfinished:
        logging.warning(lock.unfinished)
    if ask.plain_input_asked():
        logging.info(f"{ask.PLAIN_INPUT} is set: questions are typed as before (the panel can show them, not answer "
                     f"them).")
    if not queue:
        logging.info("The queue is empty: add measurements to `queue` in main.py.")
        status.outcome("the queue is empty: nothing was run")
        return 0

    # 1. Everything written in main.py and my_setup/ is checked BEFORE any instrument is connected (engine/check.py:
    #    the same check as python main.py --check)
    try:
        checked = check_queue(queue=queue, acquire_always=acquire_always, wiring=wiring, dividers=dividers,
                              amp_sensitivity=amp_sensitivity, lockin=lockin, lockin_presets=lockin_presets,
                              magnet_setup=magnet_setup, unattended_answers=unattended_answers,
                              voltage_steps=voltage_steps, device_limits=device_limits, pulses=pulses,
                              awg_lines=awg_lines, temperature_settle=temperature_settle, more_outputs=more_outputs)
    except ValueError as e:
        logging.error(str(e))
        status.outcome(f"the settings can't be used ({e}): nothing was run")
        return 1
    queue, active_wiring, settings, magnet = checked.queue, checked.wiring, checked.settings, checked.magnet
    configs, reports = checked.configs, checked.reports
    status.plan(check_data(checked, unattended=unattended, unattended_answers=unattended_answers))
    if not checked.ok:
        print("\n" + format_preflight(reports))
        status.outcome("the pre-flight check found problems: nothing was run")
        return 1
    status.stage("connecting")

    # 2. Connect only what the queue needs, and check the cables match the wiring (before any setting changes)
    instruments = sorted(set().union(*(report.instruments for report in reports)))
    required = [name for name in instruments if name != "proteox"]
    station = initialise_station(required_instruments=required) if lab is None else lab.station(required, active_wiring)
    initialise_or_create_database_at(database_path)
    exp = load_or_create_experiment(experiment_name=experiment_name, sample_name=sample_name)

    if "mfli" in instruments:
        from measurements.instrument_helpers.rewiring import check_wiring
        try:
            check_wiring(station.mfli, active_wiring, voltage_steps)
        except (UserAbort, KeyboardInterrupt) as e:
            logging.info(f"Stopped before any measurement ({str(e) or 'Ctrl+C'}). Check the MFLI outputs before touching any cables.")
            status.outcome(f"stopped at the re-cabling check ({str(e) or 'Ctrl+C'}): no measurement was run")
            return 1

    # The AWG: an output already on would pulse its gate in EVERY measurement, so it is checked now, whenever
    # awg_lines connects it to a gate (even if no measurement uses it; taken to be off if it can't be reached)
    from pulses.player import check_awg_at_start
    try:
        check_awg_at_start(station, awg_lines, connect=lab.awg if lab is not None else None)
    except (UserAbort, KeyboardInterrupt) as e:
        logging.info(f"Stopped before any measurement ({str(e) or 'Ctrl+C'}). Nothing else has been changed.")
        status.outcome(f"stopped at the AWG check ({str(e) or 'Ctrl+C'}): no measurement was run")
        return 1

    # The fridge: needed if a measurement acquires its temperature or sets it; otherwise only if read_fridge
    # (never required)
    fridge = None
    if "proteox" in instruments or read_fridge:
        fridge = connect_fridge(station) if lab is None else lab.fridge()
        if fridge is None and "proteox" in instruments:
            setting = [s.name for s in queue if s.fridge_control() is not None]
            reply = ask.choose("fridge_unavailable", "A measurement in the queue uses the fridge, but the Proteox "
                               "can't be connected (the reason is just above). Without it, its temperature is saved "
                               "as NaN at every point" + (f", and the measurements that set it ({', '.join(setting)}) "
                                                          f"stop before anything moves" if setting else "") + ".",
                               options=("g", "q"), prompt="Type g to go on without it, or q to quit: ", safe="q")
            if reply == "q":
                logging.info("Stopped: nothing has been changed.")
                status.outcome("quit: the fridge can't be connected; nothing was run")
                return 0

    start = gates_now(station.mfli, active_wiring) if "mfli" in instruments else {}
    if "mips" in instruments:
        from core.setup_mips import apply_mips_config
        apply_mips_config(station, UserConfig(mips=magnet))
        # OPTIONAL HEATER CHECK (read-only, best effort; see check_switch_heater in instrument_helpers/mips.py).
        # To remove it, delete this comment and the next five lines.
        from measurements.instrument_helpers.mips import check_switch_heater
        if not check_switch_heater(station.mips.GRPZ):
            logging.info("Stopped: nothing has been changed.")
            status.outcome("quit at the switch heater check: nothing was run")
            return 0
        start["field_z"] = float(station.mips.GRPZ.field())

    # 3. The confirmation screen, with the durations from where the gate (and field) are now
    reports = preflight_queue(queue, wiring=active_wiring, config=configs, voltage_steps=voltage_steps,
                              device_limits=device_limits, start=start, pulses=pulses, awg_lines=awg_lines,
                              temperature_settle=temperature_settle)
    screen = confirmation_text(wiring=active_wiring, magnet=magnet,
                               names=[sweep.dataset_name() for sweep in queue], settings=settings, reports=reports,
                               unattended=unattended, unattended_answers=unattended_answers,
                               voltage_steps=voltage_steps, device_limits=device_limits,
                               fridge=(fridge.status() if fridge is not None else
                                       "not connected" if ("proteox" in instruments or read_fridge) else None))
    if lab is not None:
        screen = lab.describe() + "\n" + screen
    status.stage("waiting to start")
    if not ask_to_start(screen):
        logging.info("Stopped: nothing has been changed.")
        status.outcome("quit at the confirmation screen: nothing was changed")
        return 0
    status.stage("running")

    # 4. Run the queue. Ctrl+C (or, attended, any error): the running measurement makes everything safe, the rest
    #    are skipped. Unattended, the queue goes on after a measurement that stopped, if everything was left safe.
    #    An instrument that stops answering is tried again for 3 minutes, then connected again (core/reconnect.py).
    try:
        results = run_queue(station, exp, queue, settings, wiring=active_wiring, magnet=magnet,
                            voltage_steps=voltage_steps, device_limits=device_limits, extra_metadata=extra_metadata,
                            unattended=unattended, answers=unattended_answers, log_file=log_file, pulses=pulses,
                            awg_lines=awg_lines, fridge=fridge, reconnector=Reconnector(station),
                            temperature_settle=temperature_settle)
        done = sum(result.status == "completed" for result in results)
        last = max((n for n, r in enumerate(results, start=1) if r.status != "skipped"), default=0)
        if status.stop_after_asked() and last < len(results):
            status.outcome(f"stopped after measurement {last}, as asked from the panel: {done} of {len(results)} "
                           f"completed, the rest skipped")
        else:
            status.outcome(f"finished: {done} of {len(results)} completed")
    except KeyboardInterrupt:
        logging.info("Queue stopped by Ctrl+C: the remaining measurements were skipped.")
        status.outcome("stopped from the panel (as Ctrl+C): the remaining measurements were skipped"
                       if status.stopped_from_panel() else "stopped by Ctrl+C: the remaining measurements were skipped")
        return 1
    except UserAbort as e:
        logging.info(f"Queue stopped ({e}): the remaining measurements were skipped.")
        status.outcome(f"stopped ({e}): the remaining measurements were skipped")
        return 1
    finally:
        if fridge is not None:
            fridge.close()
        if lockin.get("float_inputs"):
            logging.warning("The MFLI signal inputs (sigin AND currin) are FLOATING. "
                            "Set them back to grounded BEFORE disconnecting the device.")
    return 0
