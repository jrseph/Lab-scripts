"""
tools/lab_status.py - what to know before starting work at the lab PC, in a few lines (lab_start.bat prints it). It only
READS: no instrument is connected or asked anything, and the run lock is only looked at.

    python tools/lab_status.py                 the status
    python tools/lab_status.py --labone-url    only LabOne's address in a browser (the MFLI's own, from station_config.yaml)

It says: the environment (Python, qcodes); the code (its last commit, any uncommitted changes); whether a program is
using the instruments, or the last run ended WITHOUT finishing (then check the outputs with make_safe.py before
touching any cables); where the data goes (database_path: set? its folder there? in a synced folder? free space);
the wiring last confirmed on this PC; the instruments' addresses. Lines starting with !! need a look.
Run from the scripts folder, in the measurement environment (qcodes-2026-12).
"""

import argparse
import datetime
import os
import shutil
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))   # the scripts folder (core, my_setup, ...)

SCRIPTS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))     # the scripts folder
MIN_FREE_GB = 20                   # less free space than this where the data goes: said so
SYNCED = ("onedrive", "dropbox", "google drive", "icloud drive")      # folder names of syncing services


def station_config() -> dict:
    """my_setup/station_config.yaml, as read (nothing is connected); {} if it isn't there."""
    import yaml
    from core.setup_station import STATION_CONFIG_PATH, missing_station_config
    if missing_station_config():
        return {}
    with open(STATION_CONFIG_PATH, encoding="utf-8") as f:
        return yaml.safe_load(f) or {}


def labone_url(config: dict) -> str:
    """LabOne in a browser: the MFLI's own address ("" if station_config.yaml gives no host for it)."""
    host = (((config.get("instruments") or {}).get("mfli") or {}).get("init") or {}).get("host")
    return f"http://{host}" if host else ""


def environment_line() -> str:
    try:
        import qcodes
        version = f"qcodes {qcodes.__version__}"
    except ImportError:
        version = "qcodes NOT installed"
    return f"Environment: {os.path.basename(sys.prefix)} (Python {sys.version.split()[0]}, {version})"


def code_lines(repository: str) -> list[str]:
    """The last commit, and any uncommitted changes (git, if it is there)."""
    def git(*args):
        return subprocess.run(["git", *args], cwd=repository, capture_output=True, text=True, timeout=30)
    try:
        last, changes = git("log", "-1", "--format=%h %s (%cr)"), git("status", "--porcelain")
    except (OSError, subprocess.TimeoutExpired):
        return ["Code: (git not found: its history can't be shown)"]
    if last.returncode != 0:
        return ["Code: not a git repository here"]
    changed = [line for line in changes.stdout.splitlines() if line.strip()]
    lines = [f"Code: last commit {last.stdout.strip()}"]
    if changed:
        lines.append(f"   {len(changed)} file{'s' if len(changed) != 1 else ''} changed since then (git status): commit "
                     f"what you want to keep")
    return lines


def run_lines(now_unix: float) -> list[str]:
    """Whether a program is using the (real) instruments, or how the last run ended (gui/run_view.judge)."""
    from config.wiring_state import state_folder
    from core import run_lock
    from gui import run_view
    folder = state_folder()
    situation = run_view.judge(run_lock.holder(folder), run_view.read_status(folder), now_unix)
    if situation.kind == "running":
        return [f"!! {situation.title}"]
    if situation.kind == "other program":
        return [f"!! In use: {situation.title}"]
    if situation.kind == "ended abnormally":
        return [f"!! {situation.title}", f"   {situation.detail}"]
    return [f"Instruments: free. {situation.title}"]           # (the last run ended, or there was none yet)


def data_lines(database_path: str) -> list[str]:
    """Where the data goes: database_path set, its folder there, not in a synced folder, enough free space."""
    if not database_path or not database_path.strip():
        return ["!! Data: database_path isn't set (my_setup/device.py): a run stops until it is."]
    path = os.path.abspath(database_path)
    folder = os.path.dirname(path)
    if not os.path.isdir(folder):
        return [f"!! Data: {path}: its folder doesn't exist (a run can't create the database there)."]
    lines = [f"Data: {path} ({'exists' if os.path.isfile(path) else 'a new database: made by the first run'})"]
    synced = [name for name in SYNCED if name in path.lower()]
    if synced:
        lines.append(f"!! It is in a synced folder ({synced[0]}): a database being written while it syncs can be "
                     f"corrupted. Keep the live database outside it.")
    free_gb = shutil.disk_usage(folder).free / 1e9
    if free_gb < MIN_FREE_GB:
        lines.append(f"!! Only {free_gb:.1f} GB free on that drive.")
    else:
        lines.append(f"   {free_gb:.0f} GB free on that drive")
    return lines


def wiring_line() -> str:
    from config.wiring_state import load_record
    record, reason = load_record()
    if record is None:
        return f"Wiring: {reason} (you will be asked to confirm it when a queue starts)"
    return f"Wiring last confirmed on this PC: {record.confirmed} ({record.wiring.describe()})"


def address_lines(config: dict) -> list[str]:
    from core.setup_station import address_in, missing_station_config
    if missing_station_config():
        return [f"!! Addresses: {missing_station_config()}"]
    found = [(name, address_in(config, name)) for name in (config.get("instruments") or {})]
    return ["Addresses (my_setup/station_config.yaml): "
            + ", ".join(f"{name} {where}" for name, where in found if where)]


def status_text(database_path: str, now: datetime.datetime) -> str:
    config = station_config()
    lines = [environment_line(), *code_lines(os.path.dirname(SCRIPTS)), *run_lines(now.timestamp()),
             *data_lines(database_path), wiring_line(), *address_lines(config)]
    header = f"LAB STATUS ({now:%Y-%m-%d %H:%M}), read only: nothing is connected"
    return "\n".join([header, *("  " + line for line in lines)])


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="python tools/lab_status.py", description=__doc__.split("\n\n")[1])
    parser.add_argument("--labone-url", action="store_true", help="only print LabOne's address in a browser")
    args = parser.parse_args(argv)
    if args.labone_url:
        print(labone_url(station_config()))
        return 0
    from my_setup.device import database_path
    print(status_text(database_path, datetime.datetime.now()))
    return 0


if __name__ == "__main__":
    sys.exit(main())
