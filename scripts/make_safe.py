"""
make_safe.py - make the MFLI outputs safe before touching any cables.

Ramps the DC on every MFLI output to 0 V (bias outputs first, gate outputs last) and switches the
sigout and its AC excitation off. It shows the live state first and asks before moving anything.

Step sizes come from the wiring last confirmed on this PC (see config/wiring_state.py); if there is
no record, small cautious steps are used.

Run from this folder, in the Anaconda Prompt with qcodes-plottr-env active:
    python make_safe.py
"""

import logging
import sys

from config.wiring_state import load_record, output_roles
from core import ask
from core.safety import ctrl_c_guard
from core.setup_station import initialise_station
from measurements.instrument_helpers.rewiring import (OUTPUTS, describe_output, is_safe, make_outputs_safe,
                                                      order_outputs, ramp_plan, read_outputs)

# Used only if there is no wiring record on this PC: steps in V AT THE OUTPUT
CAUTIOUS_STEPS = {"gate_increment": 0.01, "gate_pause": 0.05, "bias_increment": 0.01, "bias_pause": 0.05}


def show(state, record):
    roles = output_roles(record.wiring if record else None)
    for o in OUTPUTS:
        role = "+".join(roles[o]) or ("unused" if record else "role unknown")
        print(f"    {o:7s} {describe_output(o, state[o]):40s} ({role}){'' if is_safe(o, state[o]) else '   <- live'}")


@ctrl_c_guard()   # Ctrl+C stops a ramp in progress; further presses are ignored until it has stopped
def main():
    record, reason = load_record()
    if record:
        logging.info(f"Using the wiring confirmed on {record.confirmed}: {record.wiring.describe()}")
        old_wiring, steps = record.wiring, record.voltage_steps
    else:
        logging.info(f"{reason.capitalize()}: using cautious steps ({CAUTIOUS_STEPS['gate_increment']:g} V).")
        old_wiring, steps = None, CAUTIOUS_STEPS

    station = initialise_station(required_instruments=["mfli"])
    mfli = station.mfli

    state = read_outputs(mfli)
    print("\n  MFLI outputs right now:")
    show(state, record)
    live = order_outputs([o for o in OUTPUTS if not is_safe(o, state[o])], old_wiring)
    if not live:
        logging.info("All outputs are already safe (0 V, sigout off). You can handle the cables.")
        return

    plan = {o: ramp_plan(o, old_wiring, steps, None, {}) for o in live}
    print("\n  Plan, in this order:")
    for o in live:
        print(f"    {o:7s} -> 0 V in steps of {plan[o][0]:g} V" + (", then AC and output OFF" if o == "sigout" else ""))
    if ask.choose("make_safe_confirm", "", options=("y", "n"), prompt="Make these outputs safe now? (y/n): ",
                  safe="n") != "y":
        logging.info("Nothing was changed.")
        return

    problems = make_outputs_safe(mfli, live, plan)
    print("\n  MFLI outputs now:")
    show(read_outputs(mfli), record)
    for p in problems:
        logging.warning(f"Could not make safe: {p}")
    if not problems:
        logging.info("All outputs are safe. You can handle the cables.")


if __name__ == "__main__":
    from core.logs import setup_logging
    setup_logging()          # the console only (no database here)
    try:
        main()
    except KeyboardInterrupt:
        logging.info("Stopped with Ctrl+C. Check the MFLI outputs before touching any cables.")
        sys.exit(1)
