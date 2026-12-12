"""
make_safe.py - make the MFLI and AWG outputs safe before touching any cables.

Ramps the DC on every MFLI output to 0 V and switches the sigout and its AC excitation off, and switches
every AWG output off (then stops the AWG). It shows the live state first and asks before moving anything.

The order is the measurements' own: bias outputs first, then the AWG outputs, then the gate outputs (by kind:
the named outputs in my_setup/device.py's more_outputs too). If the outputs' roles aren't known (no wiring record
on this PC), the AWG goes last, so it is never switched while a bias might still be on.

Step sizes come from the wiring last confirmed on this PC (see config/wiring_state.py); if there is
no record, small cautious steps are used. The AWG is checked if my_setup/station_config.yaml has one; if it
doesn't answer, you are told, and its outputs must be checked by hand.

Run from this folder, in the Anaconda Prompt with the measurement environment (qcodes-2026-12) active:
    python make_safe.py
(The panel, python panel.py, can open it in a window of its own: python make_safe.py --keep-open, which waits for
Enter before the window closes.) Not while another program uses the instruments (core/run_lock.py).
"""

import logging
import sys
import traceback

from config.wiring import connector
from config.wiring_state import load_record, output_kinds, output_roles
from core import ask, run_lock
from core.safety import ctrl_c_guard
from core.setup_station import initialise_station
from instruments.awg5204 import outputs_on, switch_outputs_off
from measurements.instrument_helpers.rewiring import (OUTPUTS, describe_output, is_safe, make_outputs_safe,
                                                      order_outputs, ramp_plan, read_outputs)

# Used only if there is no wiring record on this PC: steps in V AT THE OUTPUT
CAUTIOUS_STEPS = {"gate_increment": 0.01, "gate_pause": 0.05, "bias_increment": 0.01, "bias_pause": 0.05}


def show(state, record):
    roles = output_roles(record.wiring if record else None)
    for o in OUTPUTS:
        role = "+".join(roles[o]) or ("unused" if record else "role unknown")
        print(f"    {connector(o):16s} {describe_output(o, state[o]):40s} ({role})"
              f"{'' if is_safe(o, state[o]) else '   <- live'}")


def connect_awg(station):
    """The AWG, if the station config has one and it answers; None otherwise (with a warning if it should have)."""
    if getattr(station, "awg", None) is not None:
        return station.awg
    configured = (getattr(station, "config", None) or {}).get("instruments", {})
    if "awg" not in configured:
        return None
    try:
        return station.load_instrument("awg")
    except Exception as e:
        logging.warning(f"The AWG didn't answer ({type(e).__name__}: {e}), so its outputs are NOT checked. If it is "
                        f"on, switch its outputs off by hand.")
        return None


def show_awg(awg, on):
    if awg is None:
        return
    if on:
        print(f"    {'AWG':16s} output ON on channel {', '.join(map(str, on))}   <- live")
    else:
        print(f"    {'AWG':16s} every output off")


def split_at_gates(ordered, record):
    """(the outputs before the AWG, the gate outputs after it), by kind: every output that carries a gate and no
    bias, the named outputs' too. Unknown roles: all before (the AWG goes last)."""
    if record is None:
        return list(ordered), []
    kinds = output_kinds(record.wiring)
    gates = [o for o in ordered if "gate" in kinds[o] and "bias" not in kinds[o]]
    return [o for o in ordered if o not in gates], gates


@run_lock.exclusive("python make_safe.py")   # not while another program uses the instruments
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
    awg = connect_awg(station)

    state = read_outputs(mfli)
    awg_on = outputs_on(awg) if awg is not None else []
    print("\n  Outputs right now:")
    show(state, record)
    show_awg(awg, awg_on)
    live = order_outputs([o for o in OUTPUTS if not is_safe(o, state[o])], old_wiring)
    if not live and not awg_on:
        logging.info("All outputs are already safe (0 V, sigout off" + (", AWG outputs off" if awg is not None else "")
                     + "). You can handle the cables.")
        return

    plan = {o: ramp_plan(o, old_wiring, steps, None, {}) for o in live}
    before, gates = split_at_gates(live, record)
    print("\n  Plan, in this order:")
    for o in before:
        print(f"    {connector(o):16s} -> 0 V in steps of {plan[o][0]:g} V"
              + (", then AC and output OFF" if o == "sigout" else ""))
    if awg_on:
        print(f"    {'AWG':16s} -> output OFF on channel {', '.join(map(str, awg_on))}, then the AWG stopped")
    for o in gates:
        print(f"    {connector(o):16s} -> 0 V in steps of {plan[o][0]:g} V")
    if ask.choose("make_safe_confirm", "", options=("y", "n"), prompt="Make these outputs safe now? (y/n): ",
                  safe="n") != "y":
        logging.info("Nothing was changed.")
        return

    problems = make_outputs_safe(mfli, before, plan)
    if awg_on:
        logging.info(f"Switching the AWG output off on channel {', '.join(map(str, awg_on))}, then stopping it...")
        try:
            switch_outputs_off(awg, awg_on)
        except Exception as e:
            problems.append(f"AWG outputs ({type(e).__name__}: {e})")
    problems += make_outputs_safe(mfli, gates, plan)

    print("\n  Outputs now:")
    show(read_outputs(mfli), record)
    try:
        show_awg(awg, outputs_on(awg) if awg is not None else [])
    except Exception as e:
        print(f"    {'AWG':16s} could not be read ({type(e).__name__})")
    for p in problems:
        logging.warning(f"Could not make safe: {p}")
    if not problems:
        logging.info("All outputs are safe. You can handle the cables.")


def run_keeping_open(run, wait=input) -> int:
    """Run `run` (main), then wait for Enter before the window closes, however it ended (done, refused because
    another program uses the instruments, Ctrl+C, an error): the panel opens make_safe.py in a window of its own
    (python make_safe.py --keep-open), which would otherwise vanish with what it said. Returns the exit code."""
    try:
        code = run()
    except KeyboardInterrupt:
        logging.info("Stopped with Ctrl+C. Check the MFLI and AWG outputs before touching any cables.")
        code = 1
    except Exception:
        traceback.print_exc()                  # (printed here: the log's own hook only sees what reaches the top)
        print("\nmake_safe.py stopped with an error (above): check the outputs by hand before touching any cables.")
        code = 1
    try:
        wait("\nPress Enter to close this window. ")
    except (EOFError, KeyboardInterrupt):
        pass
    return 0 if code is None else code


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(prog="python make_safe.py", description="Make the MFLI and AWG outputs safe "
                                     "before touching any cables (it shows them first, and asks).")
    parser.add_argument("--keep-open", action="store_true",
                        help="wait for Enter before ending (the panel opens make_safe.py in a window of its own)")
    options = parser.parse_args()
    from core.logs import setup_logging
    setup_logging()          # the console only (no database here)
    if options.keep_open:
        sys.exit(run_keeping_open(main))
    try:
        code = main()
    except KeyboardInterrupt:
        logging.info("Stopped with Ctrl+C. Check the MFLI and AWG outputs before touching any cables.")
        sys.exit(1)
    sys.exit(code)
