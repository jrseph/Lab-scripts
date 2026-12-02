"""
Running the queue written in main.py: what happens when you type  python main.py.

main.py and my_setup/ hold every value; this file holds none. run_main() takes them all by name, and:
  1. checks every queued measurement (limits, settings, durations) before connecting anything;
  2. connects only the instruments needed, checks the cables match the wiring, and shows ONE confirmation
     screen: press Enter to start;
  3. runs the measurements in order (engine/queue.py).
It returns the exit code main.py exits with (0: finished or stopped before anything changed; 1: stopped by a
problem, Ctrl+C, or an answer).
"""

import logging

from qcodes.dataset import initialise_or_create_database_at, load_or_create_experiment

from config.settings import magnet_settings, resolve_settings
from config.user_config import UserConfig
from config.wiring import resolve_wiring
from core import ask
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
             unattended, unattended_answers, acquire_always, queue):
    """Check, connect, confirm and run `queue`, with the settings from main.py and my_setup/. Returns main.py's exit code."""
    if not database_path.strip():
        print("Set database_path in my_setup/device.py (where the data goes) before the first run.")
        return 1
    log_file = setup_logging(database_path, show_debug=show_debug, keep_logs_days=keep_logs_days)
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
    station = initialise_station(required_instruments=[name for name in instruments if name != "proteox"])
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
        check_awg_at_start(station, awg_lines)
    except (UserAbort, KeyboardInterrupt) as e:
        logging.info(f"Stopped before any measurement ({e or 'Ctrl+C'}). Nothing else has been changed.")
        return 1

    # The fridge: needed if a measurement acquires its temperature or sets it; otherwise only if read_fridge
    # (never required)
    fridge = None
    if "proteox" in instruments or read_fridge:
        fridge = connect_fridge(station)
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
