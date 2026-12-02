"""
What the console shows, and the log file kept for every run.

    log_file = setup_logging(database_path, show_debug=False, keep_logs_days=180)

The console: one line per message, "HH:MM:SS  message"; warnings and errors are labelled ("WARNING",
"ERROR"); a message during a sweep is written above its progress bar. Only our own messages at INFO and above, plus WARNINGS and ERRORS from the libraries (QCoDeS,
zhinst, pyvisa...); their routine chatter (database upgrades, "Registered ... in the Measurement") is
left out.

The log file: everything of ours down to DEBUG (e.g. each cleanup step, the full metadata), plus the
libraries' INFO and above, with full timestamps. One file per run, in a folder next to the database
("<database name>_logs"). Files older than keep_logs_days are deleted when a run starts (None: keep all).

show_debug=True: the full detail on the console too, and the libraries' own DEBUG (every instrument
command) in both: only for debugging, as it is verbose and makes the file much bigger.
"""

import datetime
import logging
import os
import sys
import time
from typing import Optional

from tqdm import tqdm

LIBRARIES = ("qcodes", "zhinst", "pyvisa", "pyvisa_py", "urllib3", "matplotlib", "asyncio", "PIL", "h5py",
             "opencensus", "azure")


def _is_ours(record: logging.LogRecord) -> bool:
    """Our code logs through the root logger (logging.info(...)); the libraries use their own named loggers."""
    return record.name == "root"


class _ConsoleFormatter(logging.Formatter):
    def __init__(self, label: str = ""):
        super().__init__()
        self.label = label

    def format(self, record: logging.LogRecord) -> str:
        label = f"{record.levelname:<8} " if record.levelno >= logging.WARNING else ""
        message = record.getMessage()
        if record.exc_info:
            message += "\n" + self.formatException(record.exc_info)
        return f"{self.formatTime(record, '%H:%M:%S')}  {self.label}{label}{message}"


class _ConsoleHandler(logging.StreamHandler):
    """The console. Each message goes through tqdm.write, so a message during a sweep appears on its own line
    above the progress bar instead of breaking it (with no bar on screen, it is an ordinary write). Unlike
    tqdm's own logging_redirect_tqdm, this keeps the console's filter: no DEBUG or library chatter."""
    def emit(self, record: logging.LogRecord) -> None:
        try:
            tqdm.write(self.format(record), file=self.stream)
        except Exception:
            self.handleError(record)


class _Levels(logging.Filter):
    """Our messages from `ours`, the libraries' from `libraries` (logging levels)."""
    def __init__(self, ours: int, libraries: int):
        super().__init__()
        self.ours, self.libraries = ours, libraries

    def filter(self, record: logging.LogRecord) -> bool:
        return record.levelno >= (self.ours if _is_ours(record) else self.libraries)


def _log_uncaught(kind, value, traceback) -> None:
    if issubclass(kind, KeyboardInterrupt):
        sys.__excepthook__(kind, value, traceback)
        return
    logging.error(f"Stopped by an error: {kind.__name__}: {value}", exc_info=(kind, value, traceback))


def log_folder(database_path: str) -> str:
    """The folder next to the database where its runs' log files go."""
    folder, name = os.path.split(os.path.abspath(database_path))
    return os.path.join(folder, f"{os.path.splitext(name)[0]}_logs")


def delete_old_logs(folder: str, keep_logs_days: Optional[float]) -> int:
    """Delete the .log files in `folder` older than keep_logs_days. Returns how many were deleted."""
    if keep_logs_days is None or not os.path.isdir(folder):
        return 0
    cutoff, deleted = time.time() - keep_logs_days * 86400, 0
    for name in os.listdir(folder):
        path = os.path.join(folder, name)
        if name.endswith(".log") and os.path.isfile(path) and os.path.getmtime(path) < cutoff:
            try:
                os.remove(path)
                deleted += 1
            except OSError:
                pass
    return deleted


def setup_logging(database_path: Optional[str] = None, *, show_debug: bool = False,
                  keep_logs_days: Optional[float] = 180, label: str = "") -> Optional[str]:
    """Set up the console and (if database_path is given) this run's log file. Returns the log file's path.
    label: put at the start of every message, on the console and in the file (e.g. "[SIMULATED] ")."""
    root = logging.getLogger()
    for handler in list(root.handlers):
        root.removeHandler(handler)
    root.setLevel(logging.DEBUG)
    for name in LIBRARIES:       # the libraries' own DEBUG is only created when asked for (it is verbose)
        logging.getLogger(name).setLevel(logging.DEBUG if show_debug else logging.INFO)

    sys.excepthook = _log_uncaught     # an error that stops the run goes to the log file too, with its traceback

    console = _ConsoleHandler()
    console.setFormatter(_ConsoleFormatter(label))
    console.addFilter(_Levels(ours=logging.DEBUG if show_debug else logging.INFO,
                              libraries=logging.DEBUG if show_debug else logging.WARNING))
    root.addHandler(console)

    if database_path is None:
        return None
    folder = log_folder(database_path)
    os.makedirs(folder, exist_ok=True)
    deleted = delete_old_logs(folder, keep_logs_days)
    path = os.path.join(folder, datetime.datetime.now().strftime("%Y-%m-%d_%H%M%S") + ".log")
    file = logging.FileHandler(path, encoding="utf-8")
    file.setFormatter(logging.Formatter("%(asctime)s %(levelname)-7s %(name)s: " + label.replace("%", "%%")
                                        + "%(message)s"))
    file.addFilter(_Levels(ours=logging.DEBUG, libraries=logging.DEBUG if show_debug else logging.INFO))
    root.addHandler(file)
    if deleted:
        logging.debug(f"Deleted {deleted} log file(s) older than {keep_logs_days:g} days from {folder}")
    return path
