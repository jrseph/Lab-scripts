"""
Check the connection to the Proteox (through decs_visa), read-only: nothing here can change the fridge.

    python tools/proteox_check.py                 (from the scripts folder; options: --readings 10, --background 60, --keep)

Uses the "proteox" entry in my_setup/station_config.yaml (decs_visa's folder and Python, the port). Setting it up:
docs/lab_pc_environment.md. What it does:
  0. Checks decs_visa's set-up (its folder, its Python, its .env), before starting anything.
  1. Connects: starts decs_visa if it isn't running, which takes control of the fridge in DECS (DECS must be in
     remote mode, with no other user holding control), and reads *IDN? (the DECS version).
  2. Reads the mixing chamber temperature a few times, one second apart; then its setpoint and heater power
     once each, and says whether setting would be allowed (decs_visa's command list against the DECS version).
     Then each other stage once (still, cold plate, PT2, PT1: for Temperature("T_still") etc.), with how long
     each reply took. Check them against the DECS GUI.
  3. Reads it in the background for 10 s (--background), as a measurement would: one reading a second.
  4. Disconnects. If it started decs_visa, it stops it, so the DECS GUI can take control back (--keep: leave it
     running, e.g. to run this again straight away).
Send back the summary at the end, and decs_visa's log (decs_visa.log in its folder) if anything failed.
Setting the fridge is tried separately, by hand: python tools/proteox_set_check.py.
"""

import argparse
import logging
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))   # the scripts folder (core, my_setup, ...)
import time

import yaml

from core import run_lock
from core.logs import setup_logging
from core.setup_station import STATION_CONFIG_PATH
from instruments.proteox import READINGS, BackgroundReader, DecsVisaServer, FridgeUnavailable, Proteox


@run_lock.exclusive("python tools/proteox_check.py")
def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--readings", type=int, default=5, help="how many readings in step 2 (default 5)")
    parser.add_argument("--background", type=float, default=10.0, help="s of background reading in step 3 (default 10)")
    parser.add_argument("--keep", action="store_true", help="leave decs_visa running at the end")
    args = parser.parse_args()
    setup_logging()

    with open(STATION_CONFIG_PATH, encoding="utf-8") as f:
        entry = (yaml.safe_load(f).get("instruments") or {}).get("proteox")
    if not entry:
        logging.error(f"There is no 'proteox' entry in {os.path.normpath(STATION_CONFIG_PATH)}.")
        return 1
    settings = dict(entry.get("init") or {})
    report = [f"settings: {settings}"]

    # 0. The set-up, before anything starts
    if settings.get("decs_visa_folder"):
        try:
            server = DecsVisaServer(settings["decs_visa_folder"], python=settings.get("python"),
                                    port=settings.get("port", 33576), env_file=settings.get("env_file"))
            warnings = server.check()
            report.append("decs_visa set-up: OK" + "".join(f"\n  WARNING: {w}" for w in warnings))
        except ValueError as e:
            logging.error(str(e))
            report.append(f"decs_visa set-up: {e}")
            return _summary(report, 1)

    # 1. Connect
    started = time.monotonic()
    try:
        fridge = Proteox("proteox", **settings)
    except FridgeUnavailable as e:
        logging.error(str(e))
        report.append(f"connection: FAILED: {e}")
        return _summary(report, 1)
    report.append(f"connection: DECS {fridge.decs_version} on {fridge.get_idn()['serial']}, after "
                  f"{time.monotonic() - started:.1f} s")
    try:
        # 2. A few readings
        values = []
        for _ in range(args.readings):
            try:
                values.append(fridge.T_mc())
            except FridgeUnavailable as e:
                values.append(None)
                logging.error(str(e))
            time.sleep(1.0)
        shown = ", ".join("failed" if v is None else f"{v * 1e3:.4g} mK" for v in values)
        logging.info(f"T_mc: {shown}")
        report.append(f"T_mc, {args.readings} readings 1 s apart: {shown}")
        for name, scale, unit in (("T_mc_setpoint", 1e3, "mK"), ("P_mc", 1e6, "uW")):
            try:
                found = f"{fridge.read(name) * scale:.4g} {unit}"
            except FridgeUnavailable as e:
                found = f"failed ({e})"
            logging.info(f"{name}: {found}")
            report.append(f"{name}: {found}")
        for name in ("T_still", "T_cp", "T_pt2", "T_pt1"):
            asked = time.monotonic()
            try:
                found = f"{fridge.read(name, attempts=1):.4g} K"
            except FridgeUnavailable as e:
                found = f"failed ({e})"
            found += f" (the reply took {time.monotonic() - asked:.1f} s)"
            logging.info(f"{name}: {found}")
            report.append(f"{name} ({READINGS[name].label.lower()}): {found}")
        problem = fridge.set_problem()
        report.append("setting: allowed (try it with python tools/proteox_set_check.py)" if problem is None
                      else f"setting: REFUSED: {problem}")

        # 3. In the background, as a measurement would
        seen, checks = [], max(1, int(round(args.background)))
        with BackgroundReader(fridge, ["T_mc"], interval=1.0) as reader:
            for _ in range(checks):
                time.sleep(args.background / checks)
                seen.append(reader.value("T_mc"))
        got = [v for v in seen if v is not None]
        report.append(f"background reader, {args.background:g} s: {len(got)} of {checks} checks had a reading"
                      + (f" ({min(got) * 1e3:.4g} to {max(got) * 1e3:.4g} mK)" if got else ""))
    finally:
        # 4. Disconnect (and stop decs_visa if it was started here, unless --keep)
        fridge.close(keep_decs_visa=args.keep)
        report.append("disconnected; decs_visa left running (--keep)" if args.keep else "disconnected")
    return _summary(report, 0)


def _summary(report: list, code: int) -> int:
    print("\n=== Summary (please send this back) ===\n" + "\n".join(report))
    return code


if __name__ == "__main__":
    sys.exit(main())
