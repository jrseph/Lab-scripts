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
"""

import argparse
import logging

from qcodes.dataset import initialise_or_create_database_at, load_or_create_experiment

from config.settings import magnet_settings, resolve_settings
from config.user_config import UserConfig
from config.wiring import resolve_wiring
from core import ask, run_lock
from core.fridge import connect_fridge
from core.logs import setup_logging
from core.reconnect import Reconnector
from core.safety import UserAbort
from core.setup_station import initialise_station
from engine.confirmation import ask_to_start, confirmation_text
from engine.preflight import format_preflight, preflight_queue
from engine.queue import run_queue
from engine.sweep import acquire_in_every


def run_main(*, database_path, show_debug, keep_logs_days, experiment_name, sample_name, extra_metadata,
             wiring, dividers, amp_sensitivity, awg_lines, magnet_setup, voltage_steps, device_limits,
             read_fridge, temperature_settle, lockin, lockin_presets, pulses,
             unattended, unattended_answers, acquire_always, queue, command_line=None):
    """Check, connect, confirm and run `queue`, with the settings from main.py and my_setup/. Returns main.py's exit
    code. command_line: what was typed after  python main.py  (e.g. ["--simulate"]; None: nothing)."""
    settings = dict(locals())                       # every setting above, by name
    options = parse_command_line(settings.pop("command_line"))
    # One program at a time uses the instruments (core/run_lock.py): held for the whole run. A simulated run holds
    # the simulated lab's own lock (its folder is the state folder while inside SimulatedLab).
    program = "python main.py" + (" --simulate" if options.simulate else "")
    operator = str(extra_metadata.get("operator") or "")
    try:
        if not options.simulate:
            with run_lock.held(program, operator) as lock:
                return _run(lab=None, lock=lock, **settings)
        from simulated.lab import SimulatedLab
        with SimulatedLab(real_time=options.real_time) as lab:
            settings["database_path"] = lab.database_path
            settings["extra_metadata"] = {**extra_metadata, "simulated": True}
            with run_lock.held(program, operator) as lock:
                return _run(lab=lab, lock=lock, **settings)
    except run_lock.RunInProgress as e:
        print(f"\n{e}\nNothing has been connected or changed.")
        return 1


def parse_command_line(command_line) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="python main.py", description="Check, then run, the queue in main.py.")
    parser.add_argument("--simulate", action="store_true",
                        help="run on simulated instruments (no hardware), into a database of its own")
    parser.add_argument("--real-time", action="store_true",
                        help="with --simulate: keep every wait, as in the lab (by default they are skipped)")
    options = parser.parse_args(list(command_line or []))
    if options.real_time and not options.simulate:
        parser.error("--real-time only goes with --simulate")
    return options


def _run(*, lab, lock, database_path, show_debug, keep_logs_days, experiment_name, sample_name, extra_metadata,
         wiring, dividers, amp_sensitivity, awg_lines, magnet_setup, voltage_steps, device_limits,
         read_fridge, temperature_settle, lockin, lockin_presets, pulses,
         unattended, unattended_answers, acquire_always, queue):
    """run_main's work. lab: a simulated/lab.py SimulatedLab (a simulated run), or None (the real instruments).
    lock: the core/run_lock.py lock this run holds."""
    if not database_path.strip():
        print("Set database_path in my_setup/device.py (where the data goes) before the first run.")
        return 1
    log_file = setup_logging(database_path, show_debug=show_debug, keep_logs_days=keep_logs_days,
                             label="[SIMULATED] " if lab is not None else "")
    if lab is not None:
        logging.info(lab.describe())
    if lock.unfinished:
        logging.warning(lock.unfinished)
    if not queue:
        logging.info("The queue is empty: add measurements to `queue` in main.py.")
        return 0

    # 1. Everything written in main.py and my_setup/ is checked BEFORE any instrument is connected
    try:
        queue = acquire_in_every(queue, acquire_always)
        active_wiring = resolve_wiring(wiring, dividers, amp_sensitivity)
        settings = resolve_settings([sweep.lockin for sweep in queue], lockin=lockin,
                                    lockin_presets=lockin_presets)
        magnet = magnet_settings(magnet_setup)
        ask.check_answers(unattended_answers)
    except ValueError as e:
        logging.error(str(e))
        return 1
    configs = [UserConfig(mfli=s.config, mips=magnet) for s in settings]
    reports = preflight_queue(queue, wiring=active_wiring, config=configs, voltage_steps=voltage_steps,
                              device_limits=device_limits, pulses=pulses, awg_lines=awg_lines,
                              temperature_settle=temperature_settle)
    if not all(report.ok for report in reports):
        print("\n" + format_preflight(reports))
        return 1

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
            logging.info(f"Stopped before any measurement ({e or 'Ctrl+C'}). Check the MFLI outputs before touching any cables.")
            return 1

    # The AWG: an output already on would pulse its gate in EVERY measurement, so it is checked now, whenever
    # awg_lines connects it to a gate (even if no measurement uses it; taken to be off if it can't be reached)
    from pulses.player import check_awg_at_start
    try:
        check_awg_at_start(station, awg_lines, connect=lab.awg if lab is not None else None)
    except (UserAbort, KeyboardInterrupt) as e:
        logging.info(f"Stopped before any measurement ({e or 'Ctrl+C'}). Nothing else has been changed.")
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
                return 0

    start = {}
    if "mfli" in instruments and active_wiring.V_g is not None:
        start["V_g"] = float(station.mfli.auxouts[active_wiring.V_g.aux_index].offset())
    if "mips" in instruments:
        from core.setup_mips import apply_mips_config
        apply_mips_config(station, UserConfig(mips=magnet))
        # OPTIONAL HEATER CHECK (read-only, best effort; see check_switch_heater in instrument_helpers/mips.py).
        # To remove it, delete the next four lines.
        from measurements.instrument_helpers.mips import check_switch_heater
        if not check_switch_heater(station.mips.GRPZ):
            logging.info("Stopped: nothing has been changed.")
            return 0
        start["field_z"] = float(station.mips.GRPZ.field())

    # 3. The confirmation screen, with the durations from where the gate (and field) are now
    reports = preflight_queue(queue, wiring=active_wiring, config=configs, voltage_steps=voltage_steps,
                              device_limits=device_limits, start=start, pulses=pulses, awg_lines=awg_lines,
                              temperature_settle=temperature_settle)
    screen = confirmation_text(wiring=active_wiring, magnet=magnet,
                               names=[sweep.dataset_name() for sweep in queue], settings=settings, reports=reports,
                               unattended=unattended, unattended_answers=unattended_answers,
                               fridge=(fridge.status() if fridge is not None else
                                       "not connected" if ("proteox" in instruments or read_fridge) else None))
    if lab is not None:
        screen = lab.describe() + "\n" + screen
    if not ask_to_start(screen):
        logging.info("Stopped: nothing has been changed.")
        return 0

    # 4. Run the queue. Ctrl+C (or, attended, any error): the running measurement makes everything safe, the rest
    #    are skipped. Unattended, the queue goes on after a measurement that stopped, if everything was left safe.
    #    An instrument that stops answering is tried again for 3 minutes, then connected again (core/reconnect.py).
    try:
        run_queue(station, exp, queue, settings, wiring=active_wiring, magnet=magnet, voltage_steps=voltage_steps,
                  device_limits=device_limits, extra_metadata=extra_metadata, unattended=unattended,
                  answers=unattended_answers, log_file=log_file, pulses=pulses, awg_lines=awg_lines, fridge=fridge,
                  reconnector=Reconnector(station), temperature_settle=temperature_settle)
    except KeyboardInterrupt:
        logging.info("Queue stopped by Ctrl+C: the remaining measurements were skipped.")
        return 1
    except UserAbort as e:
        logging.info(f"Queue stopped ({e}): the remaining measurements were skipped.")
        return 1
    finally:
        if fridge is not None:
            fridge.close()
        if lockin.get("float_inputs"):
            logging.warning("The MFLI signal inputs (sigin AND currin) are FLOATING. "
                            "Set them back to grounded BEFORE disconnecting the device.")
    return 0
