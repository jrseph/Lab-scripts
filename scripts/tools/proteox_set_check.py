"""
Try SETTING the Proteox's mixing chamber, by hand, once: the first time on this fridge, with the DECS GUI in view.

    python tools/proteox_set_check.py --setpoint 0.05            (from the scripts folder: a setpoint of 50 mK)
    python tools/proteox_set_check.py --power 1e-6               (or a heater power, W)
    options: --watch 300 (s to watch T_mc afterwards; Ctrl+C stops watching early)

Run `python tools/proteox_check.py` first (read-only). What this does:
  1. Connects (as tools/proteox_check.py does) and shows T_mc, the setpoint and the heater power as they are now, and
     whether setting is allowed (decs_visa's command list against the DECS version).
  2. Checks the value against device_limits in my_setup/device.py (and T_mc never above 1.5 K), then asks before sending it.
  3. Sends it, and reads it back.
  4. Shows T_mc every 5 s for --watch s. Compare with the DECS GUI: the setpoint, the heater, the loop.
  5. Asks what to leave: the setpoint as it was before, the heater off, or as it is now. Then disconnects.
Send back the summary at the end, what the DECS GUI showed, and decs_visa's log (decs_visa.log) if anything failed.
"""

import argparse
import logging
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))   # the scripts folder (core, my_setup, ...)
import time

import yaml

from core import ask, run_lock
from core.logs import setup_logging
from core.setup_station import STATION_CONFIG_PATH
from instruments.proteox import FridgeNotSet, FridgeUnavailable, Proteox
from measurements.instrument_helpers.temperature import limit_problems


@run_lock.exclusive("python tools/proteox_set_check.py")
def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    which = parser.add_mutually_exclusive_group(required=True)
    which.add_argument("--setpoint", type=float, help="the mixing chamber setpoint to try, K")
    which.add_argument("--power", type=float, help="the mixing chamber heater power to try, W")
    parser.add_argument("--watch", type=float, default=300.0, help="s to watch T_mc afterwards (default 300)")
    args = parser.parse_args()
    setup_logging()
    name, value = ("T_mc", args.setpoint) if args.setpoint is not None else ("P_mc", args.power)
    unit = "K" if name == "T_mc" else "W"

    import main as settings_file                       # (only its settings: nothing runs)
    problems = limit_problems(name, [value], "off", settings_file.device_limits)
    if problems:
        logging.error(" ".join(problems))
        return 1

    with open(STATION_CONFIG_PATH, encoding="utf-8") as f:
        entry = (yaml.safe_load(f).get("instruments") or {}).get("proteox")
    if not entry:
        logging.error(f"There is no 'proteox' entry in {os.path.normpath(STATION_CONFIG_PATH)}.")
        return 1
    report = []
    try:
        fridge = Proteox("proteox", **dict(entry.get("init") or {}))
    except FridgeUnavailable as e:
        logging.error(str(e))
        return _summary(report + [f"connection: FAILED: {e}"], 1)
    try:
        # 1. As it is now
        before = {reading: fridge.try_read(reading) for reading in ("T_mc", "T_mc_setpoint", "P_mc")}
        report.append(f"DECS {fridge.decs_version}; before: " + _state(before))
        logging.info("Now: " + _state(before))
        problem = fridge.set_problem()
        if problem is not None:
            logging.error(f"Setting is refused: {problem}")
            return _summary(report + [f"setting: REFUSED: {problem}"], 1)

        # 2. Ask first
        if ask.choose("fridge_set_confirm", "", options=("y", "n"), safe="n",
                      prompt=f"\nSend {name} = {value:g} {unit} to the fridge? Type y to send it, n to stop: ") != "y":
            return _summary(report + ["not sent (stopped at the question)"], 0)

        # 3. Send, and read back
        try:
            got = fridge.set(name, value)
        except (FridgeNotSet, FridgeUnavailable) as e:
            logging.error(str(e))
            return _summary(report + [f"sent {name} = {value:g} {unit}: FAILED: {e}"], 1)
        report.append(f"sent {name} = {value:g} {unit}: reads back {got:g} {unit}")

        # 4. Watch
        logging.info(f"Watching T_mc every 5 s for {args.watch:g} s (Ctrl+C stops watching). Compare with the DECS GUI.")
        seen, started = [], time.monotonic()
        try:
            while time.monotonic() - started < args.watch:
                found = fridge.try_read("T_mc")
                seen.append(found)
                logging.info(f"  {time.monotonic() - started:5.0f} s: T_mc "
                             + ("not read" if found is None else f"{found * 1e3:.4g} mK"))
                time.sleep(5.0)
        except KeyboardInterrupt:
            logging.info("Stopped watching.")
        got_any = [v for v in seen if v is not None]
        report.append(f"watched {time.monotonic() - started:.0f} s: T_mc " + (
            f"from {got_any[0] * 1e3:.4g} mK to {got_any[-1] * 1e3:.4g} mK" if got_any else "never read"))
        report.append("after: " + _state({reading: fridge.try_read(reading) for reading in ("T_mc_setpoint", "P_mc")}))

        # 5. What to leave
        previous = before["T_mc_setpoint"]
        options = ("s", "o", "l") if previous is not None else ("o", "l")
        prompt = ((f"s: the setpoint back to {previous * 1e3:.4g} mK (as before), " if previous is not None else "")
                  + "o: the heater off, l: leave it as it is now. Type " + " / ".join(options) + ": ")
        reply = ask.choose("fridge_set_leave", "", options=options, prompt=prompt, safe="l")
        try:
            if reply == "s":
                fridge.set("T_mc", previous)
                report.append(f"left: the setpoint back to {previous * 1e3:.4g} mK")
            elif reply == "o":
                fridge.heater_off()
                report.append("left: the heater off")
            else:
                report.append("left as it is")
        except (FridgeNotSet, FridgeUnavailable) as e:
            logging.error(str(e))
            report.append(f"leaving it ({reply}): FAILED: {e}. Check the DECS GUI.")
    finally:
        fridge.close()
    return _summary(report, 0)


def _state(values: dict) -> str:
    shown = {"T_mc": ("T_mc", 1e3, "mK"), "T_mc_setpoint": ("setpoint", 1e3, "mK"), "P_mc": ("heater", 1e6, "uW")}
    return ", ".join(f"{shown[k][0]} " + ("not read" if v is None else f"{v * shown[k][1]:.4g} {shown[k][2]}")
                     for k, v in values.items())


def _summary(report: list, code: int) -> int:
    print("\n=== Summary (please send this back, with what the DECS GUI showed) ===\n" + "\n".join(report))
    return code


if __name__ == "__main__":
    sys.exit(main())
