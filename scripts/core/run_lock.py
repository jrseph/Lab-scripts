"""
One program at a time uses the instruments: python main.py, make_safe.py, tools/awg_check.py, tools/proteox_check.py and
tools/proteox_set_check.py each hold this lock while they run, and refuse to start while another holds it (e.g.
make_safe.py during a queue, or a second queue).

    with held("python main.py", operator="Jo") as lock:   # RunInProgress if another program holds it
        lock.unfinished                                    # a warning if the last holder didn't end normally, else None
    @exclusive("python make_safe.py")                      # the same for a tool's main(): refused -> returns 1
    holder()                                               # who holds it now, as a dict (None: nobody)

The lock is a small text file in this PC's own folder (config/wiring_state.state_folder(): never the project
folder, so syncing the project can't carry it to another PC), held open with a lock of the operating system's.
Whatever way the program ends (finished, Ctrl+C, an error, its window closed, a crash or a power cut), the
operating system releases that lock, so it can never be left stuck. The text says who holds it ("state: running")
or who held it last ("state: ended"); a holder that ended without saying so ended abnormally, and the next program
says so (its outputs may have been left live).

A simulated run (python main.py --simulate) uses the simulated lab's folder, so it has a lock of its own: it never
blocks a real run, nor a real run it.
"""

import datetime
import functools
import logging
import os
import time
from contextlib import contextmanager
from typing import Optional

from config.wiring_state import state_folder

LOCK_FILE = "instruments_in_use.lock"
TRIES, TRY_FOR_S = 20, 1.0      # held(): tries before refusing, over this many seconds (see there)
_LOCKED_BYTE = 1 << 20          # the byte locked, past the text (a locked byte can't be read on Windows; the text can)


class RunInProgress(RuntimeError):
    """Another program is using the instruments."""


def lock_path(folder: Optional[str] = None) -> str:
    return os.path.join(folder or state_folder(), LOCK_FILE)


def _try_lock(fd: int) -> bool:
    """Lock the file for this program; False if another program (or another `held` here) holds it."""
    try:
        if os.name == "nt":
            import msvcrt
            os.lseek(fd, _LOCKED_BYTE, os.SEEK_SET)
            msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return True
    except OSError:
        return False


def _unlock(fd: int) -> None:
    if os.name == "nt":
        import msvcrt
        os.lseek(fd, _LOCKED_BYTE, os.SEEK_SET)
        msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
    else:
        import fcntl
        fcntl.flock(fd, fcntl.LOCK_UN)


def _open() -> int:
    os.makedirs(state_folder(), exist_ok=True)
    return os.open(lock_path(), os.O_RDWR | os.O_CREAT | getattr(os, "O_BINARY", 0))


def _read(fd: int) -> dict:
    os.lseek(fd, 0, os.SEEK_SET)
    text = os.read(fd, 1 << 16).decode("utf-8", errors="replace")
    return {key.strip(): value.strip() for key, _, value in
            (line.partition(":") for line in text.splitlines() if ":" in line)}


def _write(fd: int, info: dict) -> None:
    os.lseek(fd, 0, os.SEEK_SET)
    os.ftruncate(fd, 0)
    os.write(fd, "".join(f"{key}: {value}\n" for key, value in info.items()).encode("utf-8"))


def _who(info: dict) -> str:
    """e.g. "python main.py, started 2026-12-02 14:02:11 by Jo (process 1234)" """
    by = f" by {info['operator']}" if info.get("operator") else ""
    return f"{info.get('program', 'a program')}, started {info.get('started', '?')}{by} (process {info.get('process', '?')})"


class RunLock:
    def __init__(self, fd: int, info: dict, unfinished: Optional[str]):
        self.fd, self.info, self.unfinished = fd, info, unfinished


@contextmanager
def held(program: str, operator: str = ""):
    """Hold the lock while inside (see the module docstring). RunInProgress, with who holds it, if another does."""
    fd = _open()
    # holder() (e.g. the panel, every few seconds) takes the lock for an instant to see whether it is free: try again
    # for up to TRY_FOR_S before refusing, so a program starting at that instant isn't refused because of it
    for attempt in range(TRIES):
        if _try_lock(fd):
            break
        time.sleep(TRY_FOR_S / TRIES)
    else:
        info = _read(fd)
        os.close(fd)
        raise RunInProgress(f"Another program is using the instruments: {_who(info)}. Only one may at a time: wait "
                            f"for it to finish, or stop it (Ctrl+C in its window), then try again.")
    info = None
    try:
        before = _read(fd)
        unfinished = None
        if before.get("state") == "running":
            unfinished = (f"The last program to use the instruments ({_who(before)}) did not end normally (its window "
                          f"closed, a crash or a power cut?): outputs may have been left live. Check them (python "
                          f"make_safe.py) before touching any cables.")
        info = {"state": "running", "program": program,
                "started": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                "operator": operator or "", "process": os.getpid()}
        _write(fd, info)
        yield RunLock(fd, info, unfinished)
    finally:
        try:
            if info is not None:
                _write(fd, {**info, "state": "ended",
                            "ended": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")})
        finally:
            _unlock(fd)
            os.close(fd)


def holder(folder: Optional[str] = None) -> Optional[dict]:
    """Who holds the lock now (what its file says), or None if nobody does. Changes nothing. folder: another state
    folder's lock (e.g. the simulated lab's), instead of this PC's."""
    path = lock_path(folder)
    if not os.path.exists(path):
        return None
    fd = os.open(path, os.O_RDWR | getattr(os, "O_BINARY", 0))
    try:
        if _try_lock(fd):
            _unlock(fd)
            return None
        return _read(fd)
    finally:
        os.close(fd)


def exclusive(program: str):
    """Decorator for a tool's main(): run it holding the lock. If another program holds it: say so, return 1."""
    def wrap(main):
        @functools.wraps(main)
        def run(*args, **kwargs):
            try:
                with held(program) as lock:
                    if lock.unfinished:
                        logging.warning(lock.unfinished)
                    return main(*args, **kwargs)
            except RunInProgress as e:
                logging.error(str(e))
                return 1
        return run
    return wrap
