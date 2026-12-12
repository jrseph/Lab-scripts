"""
tools/stop_after.py - ask the queue running on this PC to stop once its running measurement has ended (the rest of the
queue is skipped), from another console: the same as the panel's "Stop after this measurement" button.

    python tools/stop_after.py               ask
    python tools/stop_after.py --cancel      go on with the queue after all
    python tools/stop_after.py --simulated   the simulated run (python main.py --simulate) instead of the real one

To stop NOW (the running measurement returning everything to a safe state): Ctrl+C in the run's own console, or the
panel's "Stop now". This takes no lock and moves nothing: it leaves a note the run acts on (core/status.py), and
prints what the run did with it. Run from the scripts folder, in the measurement environment (qcodes-2026-12).
"""

import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))   # the scripts folder (core, my_setup, ...)
import threading
import time

from core import run_lock, status

WAIT_S = 5.0          # how long to wait for the run to say what it did


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="python tools/stop_after.py", description=__doc__.split("\n\n")[1])
    parser.add_argument("--cancel", action="store_true", help="go on with the queue after all")
    parser.add_argument("--simulated", action="store_true", help="the simulated run (python main.py --simulate)")
    args = parser.parse_args(argv)
    if args.simulated:
        from simulated.lab import FOLDER as folder
    else:
        from config.wiring_state import state_folder
        folder = state_folder()
    which = "simulated run" if args.simulated else "run"
    holder = run_lock.holder(folder)
    data = status.read_status(folder)
    if holder is None or holder.get("state") != "running":
        print(f"No {which} is going on this PC: nothing to stop.")
        return 1
    if data is None or str(data.get("process")) != str(holder.get("process")) or data.get("stage") == "ended":
        print(f"{holder.get('program', 'A program')} is using the instruments; it takes no commands (only python "
              f"main.py does). To stop it: Ctrl+C in its console.")
        return 1
    if data.get("stage") != "running":
        print(f"The queue hasn't started yet (stage: {data.get('stage')}): to quit, type q in its console.")
        return 1
    command = "cancel_stop_after" if args.cancel else "stop_after"
    ok, ident = status.send_command(folder, data, command, sender="tools/stop_after.py")
    if not ok:
        print(f"Not sent: {ident}. To stop it now: Ctrl+C in its console.")
        return 1
    pause, started = threading.Event(), time.monotonic()
    while time.monotonic() - started < WAIT_S:
        answer = status.acknowledgement(status.read_status(folder) or {}, ident)
        if answer is not None:
            print(f"The {which} ({data.get('program')}, started {data.get('started')}): {answer['done']}.")
            return 0 if not answer["done"].startswith(("not done", "ignored")) else 1
        pause.wait(0.2)
    print(f"Sent, but the {which} hasn't said it received it after {WAIT_S:g} s. To stop it now: Ctrl+C in its "
          f"console.")
    return 1


if __name__ == "__main__":
    sys.exit(main())
