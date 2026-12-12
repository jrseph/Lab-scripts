"""
The Proteox dilution fridge (Oxford Instruments / Quantum Design Oxford, oi.DECS): the mixing chamber's
temperature, its setpoint and its heater power; and setting the setpoint or the heater power.

    fridge = Proteox("proteox", decs_visa_folder=r"C:\\...\\_decsvisa\\src", python=r"C:\\...\\envs\\decsvisa\\python.exe")
    fridge.T_mc()                       # K. After the retries and reconnections allowed (below): FridgeUnavailable
    fridge.try_read("T_mc")             # the same, but None instead of an error (e.g. for metadata)
    with BackgroundReader(fridge, ["T_mc"], interval=1.0) as reader:
        reader.value("T_mc")            # the latest reading, or None if there is none newer than stale_after
    fridge.set("T_mc", 0.1)             # the mixing chamber setpoint, K (DECS's own PID loop then holds it)
    fridge.set("P_mc", 1e-6)            # or a fixed heater power, W
    fridge.heater_off()                 # the heater's output off (power 0)
    fridge.close()                      # also stops decs_visa, if this code started it

Usually made from the "proteox" entry in my_setup/station_config.yaml; `python tools/proteox_check.py` tries it out
(read-only), and `python tools/proteox_set_check.py` tries setting, by hand.
Reading sends only *IDN?, get_... and SHUTDOWN. Only set() and heater_off() change anything on the fridge, and
each is read back (the setpoint, or the power) to check it was taken. They check NOTHING about whether a value is
sensible: the limits are the caller's (instruments/temperature.py, from device_limits).

WHICH COMMANDS: decs_visa has a list of DECS's commands for each DECS version (its command_dictionary.py), and
uses the one its command_parser.py imports. Reading the mixing chamber is the same in every list; setting is
not. DECS 1.4 and below needs the list Proteox_cmd_uri_v0; DECS 1.7, Proteox_cmd_uri (decs_visa's default).
set() refuses if the one imported doesn't match the DECS version (set_problem() says why, and how to fix it).

HOW IT CONNECTS
  DECS, the Proteox's control software, talks WAMP over a WebSocket. decs_visa (github.com/decs-visa/_decsvisa)
  is a small server from Oxford Instruments that runs on THIS PC, in a Python environment of its own. It holds
  the WAMP session, claiming remote control of the fridge, and answers plain text commands on a local TCP port,
  one line each way ("get_MC_T" -> "0.0112"): one client at a time, one command at a time, and every command
  answered (except SHUTDOWN, which stops it).
  This class talks to that port with a plain socket (no VISA library is needed), and starts decs_visa itself
  when it isn't running: `<python> decs_visa.py` in decs_visa_folder, which reads its .env there (the DECS
  address, the WAMP user and password) and writes its log there (decs_visa.log).

WHAT GOES WRONG, AND WHAT IT DOES (from decs_visa's own code, read 2026-11)
  - A reply that isn't a number (error text, e.g. "Unable to match data record type: ..."): the command is
    repeated, up to `retries` times, `retry_wait` s apart.
  - No reply within `timeout` s: the connection is dropped and a new one made. A connection is never used
    again after a failure, so a reply that arrives late can't be taken for the answer to the next command.
  - "SHUTDOWN" as the reply, or the connection closed: decs_visa has ended its DECS session. It does that on
    ANY error from DECS, then exits: this is what "booted out of the server session" looks like from here.
    decs_visa is started again and the command repeated.
  - decs_visa still running but no longer answering (its socket thread dies if a client leaves while a command
    is pending): if this code started it, it is stopped and started again.
  - At most `reconnects` reconnections within `reconnect_window` s. After that the fridge is UNAVAILABLE:
    every read fails at once (FridgeUnavailable) until a reconnection is allowed again. So a fridge that is
    down costs nothing to ask, and DECS isn't hammered.
  - A setting is sent again after a timeout or a dropped connection (setting the same value twice is harmless),
    but NOT after SHUTDOWN in reply to it: that means DECS refused it, so it fails at once (FridgeNotSet), and the
    next reading reconnects. So a refused setting can't use up the reconnections, and readings go on.
  The first of each kind of problem is logged as a WARNING with DECS's reply; repeats only go to the log file
  (DEBUG) until a reading succeeds again.

WHO STOPS decs_visa
  If this code started it, now or in an earlier run that didn't end cleanly (recorded in the file MARKER in
  decs_visa_folder), it is stopped at the end, with SHUTDOWN: it gives control of the fridge back, so the DECS
  GUI can take it. A decs_visa started by hand is left running.

ADDING READINGS
  Each is one line in READINGS below. decs_visa also offers, with these commands (its command_dictionary.py):
  the pressures get_P1_P to get_P6_P and get_OVC_P (Pa: set positive=False for these).
"""

import atexit
import logging
import math
import re
import socket
import subprocess
import sys
import threading
import time
from collections import deque
from dataclasses import dataclass
from functools import partial
from pathlib import Path
from typing import Optional

from qcodes.instrument import Instrument

PORT = 33576                      # decs_visa's default SERVER_PORT
LOCALHOST = "127.0.0.1"           # where decs_visa listens ("localhost" in its .env). Not the name: on Windows, connecting to
                                  # "localhost" can try IPv6 first and lose ~2 s each time
SHUTDOWN = "SHUTDOWN"             # decs_visa's reply once it has ended its DECS session; also the command that stops it
MARKER = "decs_visa_started_by_lab_scripts.txt"   # in decs_visa_folder while a decs_visa started by this code runs
CONSOLE_LOG = "decs_visa_console.log"            # decs_visa's own printed output and errors (its log is decs_visa.log)
ENV_KEYS = ("WAMP_USER", "WAMP_USER_SECRET", "WAMP_REALM", "WAMP_ROUTER_URL", "BIND_SERVER_TO_INTERFACE",
            "SERVER_PORT")


@dataclass(frozen=True)
class Reading:
    """One quantity the fridge can be asked for."""
    command: str          # decs_visa's command
    unit: str
    label: str
    positive: bool = True  # a value <= 0 is an error (a temperature of 0 K is a sensor fault, not a reading)


READINGS = {
    "T_mc": Reading("get_MC_T", "K", "Mixing chamber temperature"),
    "T_mc_setpoint": Reading("get_MC_T_SP", "K", "Mixing chamber setpoint", positive=False),
    "P_mc": Reading("get_MC_H", "W", "Mixing chamber heater power", positive=False),
    # The other stages (from decs_visa's command list; to confirm on this fridge: python tools/proteox_check.py)
    "T_still": Reading("get_STILL_T", "K", "Still temperature"),
    "T_cp": Reading("get_CP_T", "K", "Cold plate temperature"),
    "T_pt2": Reading("get_DR2_T", "K", "PT2 plate temperature"),
    "T_pt1": Reading("get_DR1_T", "K", "PT1 plate temperature"),
}


@dataclass(frozen=True)
class Setting:
    """One quantity the fridge can be set to."""
    command: str          # decs_visa's command: "<command>:<value>"
    readback: str         # the reading (in READINGS) that shows it was taken
    unit: str
    label: str
    tolerance: float      # read back within this (absolute, in the unit) or 0.1 %, whichever is larger


SETTINGS = {
    "T_mc": Setting("set_MC_T", "T_mc_setpoint", "K", "Mixing chamber setpoint", 1e-6),
    "P_mc": Setting("set_MC_H", "P_mc", "W", "Mixing chamber heater power", 1e-12),
}
HEATER_OFF = "set_MC_H_OFF:0"     # the heater's output off, at 0 W
SLOW_REPLY_S = 5.0                # a reply slower than this is noted in the log file
READBACK_RELATIVE = 1e-3

# decs_visa's command lists (its command_dictionary.py), by DECS version
COMMAND_LIST_OLD = "Proteox_cmd_uri_v0"      # DECS 1.4 and below
COMMAND_LIST_NEW = "Proteox_cmd_uri"         # DECS 1.7 (decs_visa's default)
COMMAND_PARSER = Path("decs_visa_tools") / "command_parser.py"     # imports one of them, as cmd_uri


def command_list_for(version) -> Optional[str]:
    """The decs_visa command list for a DECS version ("0.5.1.1312" -> Proteox_cmd_uri_v0), or None if decs_visa has
    none for it (1.5, 1.6) or the version can't be read."""
    try:
        major, minor = (int(x) for x in str(version).split(".")[:2])
    except ValueError:
        return None
    if (major, minor) <= (1, 4):
        return COMMAND_LIST_OLD
    if (major, minor) >= (1, 7):
        return COMMAND_LIST_NEW
    return None


class FridgeUnavailable(RuntimeError):
    """The fridge couldn't be read: after the retries and reconnections allowed, or while waiting to try again."""


class FridgeNotSet(RuntimeError):
    """A setting was refused before it was sent (e.g. decs_visa's command list doesn't match DECS), or it was sent
    but didn't read back as asked."""


class _Lost(Exception):
    """The connection to decs_visa was lost (handled inside this module). kind: "connect" (nothing listening),
    "timeout", "closed", or "shutdown" (decs_visa ended its DECS session, and is exiting)."""

    def __init__(self, message: str, kind: str = "closed"):
        super().__init__(message)
        self.kind = kind


# ======================================================================
#     One connection to decs_visa
# ======================================================================

class _Link:
    """One TCP connection to decs_visa. Any failure raises _Lost, and the connection is then dropped for good."""

    def __init__(self, host: str, port: int, connect_timeout: float = 2.0):
        try:
            self.sock = socket.create_connection((host, port), timeout=connect_timeout)
        except OSError as e:
            raise _Lost(f"can't connect to decs_visa at {host}:{port} ({type(e).__name__})", "connect") from e
        self.buffer = b""

    def query(self, command: str, timeout: float) -> str:
        """Send one command and return its reply (one line). Raises _Lost on SHUTDOWN, a timeout or a closed socket."""
        deadline = time.monotonic() + timeout
        try:
            self.sock.settimeout(timeout)
            self.sock.sendall((command + "\n").encode("utf-8"))
            while b"\n" not in self.buffer:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise socket.timeout()
                self.sock.settimeout(remaining)
                chunk = self.sock.recv(4096)
                if not chunk:
                    raise _Lost(f"decs_visa closed the connection (after {command!r})")
                self.buffer += chunk
        except socket.timeout as e:
            raise _Lost(f"no reply to {command!r} within {timeout:g} s", "timeout") from e
        except OSError as e:
            raise _Lost(f"the connection failed ({type(e).__name__}: {e})") from e
        line, _, rest = self.buffer.partition(b"\n")
        if rest.strip():
            raise _Lost(f"out of step: more than one reply to {command!r}")
        self.buffer = b""
        reply = line.decode("utf-8", errors="replace").strip()
        if reply == SHUTDOWN:
            raise _Lost(f"decs_visa ended its DECS session (it replied SHUTDOWN to {command!r})", "shutdown")
        return reply

    def send_only(self, command: str) -> None:
        """Send a command that gets no reply (SHUTDOWN)."""
        try:
            self.sock.settimeout(2.0)
            self.sock.sendall((command + "\n").encode("utf-8"))
        except OSError as e:
            raise _Lost(f"the connection failed ({type(e).__name__}: {e})") from e

    def close(self) -> None:
        try:
            self.sock.close()
        except OSError:
            pass


def port_open(host: str, port: int, timeout: float = 0.5) -> bool:
    """Whether something is listening on host:port. (On Windows a closed port can take the whole timeout.)"""
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def _number(reply: str, positive: bool) -> Optional[float]:
    """The reply as a number, or None if it isn't a valid one (text, NaN, infinite, or <= 0 when it must be positive)."""
    try:
        value = float(reply)
    except ValueError:
        return None
    if not math.isfinite(value) or (positive and value <= 0):
        return None
    return value


def parse_idn(reply: str) -> dict:
    """decs_visa's *IDN? reply, "QD - Oxford, DECS, <host name>, <DECS version>", as QCoDeS's IDN dict."""
    parts = [part.strip() for part in reply.split(",")]
    if len(parts) != 4 or parts[1] != "DECS":
        raise _Lost(f"*IDN? gave {reply!r}, not decs_visa's 'QD - Oxford, DECS, <host>, <version>'")
    return {"vendor": parts[0], "model": parts[1], "serial": parts[2], "firmware": parts[3]}


def read_env(path: Path) -> dict:
    """The KEY="VALUE" lines of decs_visa's .env (comments and blank lines skipped)."""
    values = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        values[key.strip()] = value.strip().strip('"').strip("'")
    return values


# ======================================================================
#     decs_visa as a process
# ======================================================================

class DecsVisaServer:
    """
    decs_visa.py as a process of its own (see the module docstring): checked, started, stopped.

    folder:    decs_visa's src folder (the one with decs_visa.py and .env)
    python:    the Python of decs_visa's environment (default: this one, if decs_visa's requirements are here too)
    env_file:  its .env, if decs_visa_settings.py points somewhere else (default: folder/.env)
    """

    def __init__(self, folder, python=None, host: str = LOCALHOST, port: int = PORT, env_file=None):
        self.folder = Path(folder).expanduser()            # (~ is this user's own folder, e.g. C:\Users\<you>)
        self.python = str(Path(python).expanduser()) if python else sys.executable
        self.host, self.port = host, int(port)
        self.env_file = Path(env_file).expanduser() if env_file else self.folder / ".env"
        self.process: Optional[subprocess.Popen] = None
        self.ours = False            # started by this code: now, or by an earlier run (MARKER)
        self._log_start = {}         # log file -> its size when started, so log_tail shows only this start

    def check(self) -> list[str]:
        """Everything about the set-up that would stop decs_visa from working, all at once (ValueError).
        Returns warnings."""
        problems, warnings = [], []
        if not (self.folder / "decs_visa.py").is_file():
            problems.append(f"There is no decs_visa.py in {self.folder} (decs_visa_folder should be the src folder of "
                            f"the decs_visa repository).")
        if not Path(self.python).is_file():
            problems.append(f"The Python to run decs_visa with, {self.python}, doesn't exist (the `python` setting: "
                            f"the python.exe of decs_visa's environment).")
        if not self.env_file.is_file():
            problems.append(f"decs_visa's settings file {self.env_file} doesn't exist: copy .env_dummy (in the same "
                            f"folder) to .env and fill it in (docs/lab_pc_environment.md).")
        else:
            env = read_env(self.env_file)
            missing = [key for key in ENV_KEYS if key not in env]
            if missing:
                problems.append(f"{self.env_file} doesn't set {', '.join(missing)}.")
            if "WAMP_USER_SECRET" in env and not env["WAMP_USER_SECRET"].strip("*"):
                problems.append(f"{self.env_file}: WAMP_USER_SECRET is still the placeholder: set the password of "
                                f"the WAMP user ({env.get('WAMP_USER', '?')}).")
            if "xxx" in env.get("WAMP_ROUTER_URL", ""):
                problems.append(f"{self.env_file}: WAMP_ROUTER_URL is still the placeholder: put in the Proteox's IP "
                                f"address (the DECS GUI, System tab, About).")
            if "SERVER_PORT" in env and env["SERVER_PORT"] != str(self.port):
                problems.append(f"{self.env_file} has SERVER_PORT {env['SERVER_PORT']}, but this code connects to "
                                f"port {self.port}: make them the same (the `port` setting).")
            if env.get("BIND_SERVER_TO_INTERFACE") == "":
                warnings.append(f"{self.env_file}: BIND_SERVER_TO_INTERFACE is \"\", so decs_visa accepts connections "
                                f"from the network, and anyone on it could control the fridge. \"localhost\" is safer.")
        if problems:
            raise ValueError("decs_visa can't be started:\n  " + "\n  ".join(problems))
        return warnings

    def port_open(self, timeout: float = 0.5) -> bool:
        return port_open(self.host, self.port, timeout)

    def command_list(self) -> Optional[str]:
        """Which of its command lists decs_visa uses (what its command_parser.py imports as cmd_uri), or None if
        that can't be read."""
        try:
            text = (self.folder / COMMAND_PARSER).read_text(encoding="utf-8", errors="replace")
        except OSError:
            return None
        found = re.search(r"^\s*from\s+\.command_dictionary\s+import\s+(\w+)\s+as\s+cmd_uri", text, re.MULTILINE)
        return found.group(1) if found else None

    def adopt_if_ours(self) -> bool:
        """A decs_visa already running: was it started by this code (an earlier run that didn't end cleanly)?"""
        self.ours = (self.folder / MARKER).is_file()
        return self.ours

    def start(self) -> None:
        """Start decs_visa (after check()). Its printed output and errors go to CONSOLE_LOG in its folder."""
        for warning in self.check():
            logging.warning(warning)
        for name in ("decs_visa.log", CONSOLE_LOG):
            path = self.folder / name
            self._log_start[path] = path.stat().st_size if path.is_file() else 0
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)        # no console window pops up (Windows)
        with open(self.folder / CONSOLE_LOG, "a", encoding="utf-8") as console:
            console.write(f"\n--- started by lab_scripts_fridge, {time.strftime('%Y-%m-%d %H:%M:%S')} ---\n")
            console.flush()
            self.process = subprocess.Popen([self.python, "decs_visa.py"], cwd=self.folder, stdout=console,
                                            stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, creationflags=flags)
        (self.folder / MARKER).write_text(f"pid {self.process.pid}, started {time.strftime('%Y-%m-%d %H:%M:%S')}\n",
                                          encoding="utf-8")
        self.ours = True
        logging.info(f"Started decs_visa (process {self.process.pid}), in {self.folder}")

    def alive(self) -> Optional[bool]:
        """Whether the process started here is still running (None: not started here, so not known)."""
        if self.process is None:
            return None
        return self.process.poll() is None

    def wait_until_listening(self, timeout: float, sleep=time.sleep, now=time.monotonic) -> None:
        """Wait until decs_visa listens on its port. Raises FridgeUnavailable if it stops, or doesn't listen in time."""
        deadline = now() + timeout
        while not self.port_open(timeout=0.2):
            if self.alive() is False:
                raise FridgeUnavailable(f"decs_visa stopped straight away. Its log:\n{self.log_tail()}")
            if now() > deadline:
                raise FridgeUnavailable(f"decs_visa didn't start listening on port {self.port} within {timeout:g} s. "
                                        f"Its log:\n{self.log_tail()}")
            sleep(0.2)

    def wait_exit(self, timeout: float) -> bool:
        """Wait for the process started here to end. True if it has (or none was started here)."""
        if self.process is None:
            return True
        try:
            self.process.wait(timeout)
            return True
        except subprocess.TimeoutExpired:
            return False

    def kill(self) -> None:
        """Stop the process started here at once (when it no longer answers)."""
        if self.process is not None and self.process.poll() is None:
            self.process.kill()
            self.wait_exit(5.0)
            logging.warning(f"Stopped decs_visa (process {self.process.pid}): it was no longer answering")

    def forget(self) -> None:
        """It has stopped: no longer ours to stop."""
        try:
            (self.folder / MARKER).unlink()
        except FileNotFoundError:
            pass
        self.ours = False

    def log_tail(self, lines: int = 8) -> str:
        """The last lines decs_visa logged since it was started here (its reasons for stopping are there)."""
        found = []
        for name in ("decs_visa.log", CONSOLE_LOG):
            path = self.folder / name
            if not path.is_file():
                continue
            with open(path, "rb") as f:
                f.seek(self._log_start.get(path, 0))
                text = f.read().decode("utf-8", errors="replace")
            found += [f"    {line.strip()}" for line in text.splitlines() if line.strip() and not line.startswith("---")]
        return "\n".join(found[-lines:]) if found else "    (nothing logged)"


# ======================================================================
#     The fridge
# ======================================================================

class Proteox(Instrument):
    """
    The Proteox, through decs_visa (see the module docstring).

    decs_visa_folder, python, env_file:  where decs_visa is, to start it when needed (see DecsVisaServer). Without
                                         decs_visa_folder, a decs_visa started by hand is used, and never restarted.
    host, port:          where decs_visa listens (its .env: BIND_SERVER_TO_INTERFACE, SERVER_PORT)
    timeout:             s to wait for a reply. Long (60 s) on purpose: DECS sometimes takes over 10 s to answer
                         (seen on the lab PC, 2026-11-30), and a connection given up while a command is pending
                         can stop decs_visa's socket thread, so it has to be restarted. Measurements never wait for
                         a reply (they use the background reader's latest reading), so waiting costs nothing.
    start_timeout:       s to wait for decs_visa to start and take control of the fridge
    retries, retry_wait: attempts per reading, and s between them
    reconnects, reconnect_window: at most this many reconnections within this many s (then: unavailable)
    connect_timeout:     s to wait for decs_visa to accept a connection (Windows takes about 1 s to report a closed port)
    exit_wait:           s to let a decs_visa started here exit by itself before it is stopped (it exits in well under
                         a second after ending its session)
    readback_wait, readback_every, readback_for, set_attempts:  after a setting, read it back first after
                         readback_wait s, then every readback_every s for up to readback_for s; then send it again,
                         set_attempts times in all (DECS takes a few seconds to show a new setpoint: lab, 2026-11-30)
    server:              (for the tests) a stand-in for DecsVisaServer
    """

    def __init__(self, name: str, *, decs_visa_folder=None, python=None, env_file=None, host: str = LOCALHOST,
                 port: int = PORT, timeout: float = 60.0, start_timeout: float = 60.0, retries: int = 3,
                 retry_wait: float = 2.0, reconnects: int = 3, reconnect_window: float = 600.0,
                 connect_timeout: float = 2.0, exit_wait: float = 3.0, readback_wait: float = 1.0,
                 readback_every: float = 2.0, readback_for: float = 30.0, set_attempts: int = 3, server=None,
                 **kwargs):
        super().__init__(name, **kwargs)
        self.readback_wait, self.readback_every = float(readback_wait), float(readback_every)
        self.readback_for, self.set_attempts = float(readback_for), int(set_attempts)
        self.host, self.port = host, int(port)
        self.timeout, self.start_timeout, self.exit_wait = float(timeout), float(start_timeout), float(exit_wait)
        self.connect_timeout = float(connect_timeout)
        self.retries, self.retry_wait = int(retries), float(retry_wait)
        self.reconnects, self.reconnect_window = int(reconnects), float(reconnect_window)
        if server is None and decs_visa_folder is not None:
            server = DecsVisaServer(decs_visa_folder, python=python, host=host, port=port, env_file=env_file)
        self._server = server
        self._link: Optional[_Link] = None
        self._lock = threading.RLock()            # one command at a time, whichever thread asks
        self._reconnected_at: deque = deque()     # when each recent reconnection happened (monotonic s)
        self._unavailable_until: Optional[float] = None
        self._unavailable_reason = ""
        self._reported: set = set()               # kinds of problem already logged as a WARNING since the last success
        self._idn = {"vendor": None, "model": None, "serial": None, "firmware": None}
        self._now, self._sleep = time.monotonic, time.sleep      # (replaced in the tests)
        self._closing = False                     # set by close(): no new command, retry or reconnection after it
        self.reply_times: deque = deque(maxlen=100_000)   # s each answered command took (reply_summary())

        for reading_name, reading in READINGS.items():
            # snapshot_get=False: a snapshot (e.g. QCoDeS's at the start of every dataset) never asks DECS
            self.add_parameter(reading_name, label=reading.label, unit=reading.unit, set_cmd=False,
                               get_cmd=partial(self.read, reading_name), snapshot_get=False)

        atexit.register(self._stop_server_at_exit)
        try:
            self._connect(first=True)
        except BaseException:
            self.close()
            raise
        logging.info(f"Connected to the Proteox: DECS {self.decs_version} on {self._idn['serial']}, through decs_visa "
                     f"on port {self.port}" + (" (started by this code)" if self._server is not None and self._server.ours
                                               else " (already running)"))
        self._note_command_list()

    # ---------------------------------------------------------------- information

    def get_idn(self) -> dict:
        return dict(self._idn)

    @property
    def decs_version(self) -> Optional[str]:
        return self._idn["firmware"]

    @property
    def unavailable(self) -> bool:
        """True while reads fail at once (too many reconnections recently)."""
        return self._unavailable_until is not None and self._now() < self._unavailable_until

    def set_problem(self) -> Optional[str]:
        """Why set() and heater_off() would be refused now (None: they can go ahead). See the module docstring."""
        needed = command_list_for(self.decs_version)
        if needed is None:
            return (f"DECS is at version {self.decs_version}, and decs_visa has no command list for it (it has one "
                    f"for 1.4 and below, and one for 1.7): nothing can be set.")
        getter = getattr(self._server, "command_list", None)
        used = getter() if callable(getter) else None
        if used is not None and used != needed:
            return (f"DECS {self.decs_version} needs decs_visa's command list {needed}, but decs_visa's "
                    f"{COMMAND_PARSER.as_posix()} imports {used}. In that file, change the line to\n"
                    f"      from .command_dictionary import {needed} as cmd_uri\n"
                    f"  (docs/lab_pc_environment.md). Reading is unaffected.")
        return None

    def _note_command_list(self) -> None:
        problem = self.set_problem()
        if problem is not None:
            logging.warning(f"Setting the fridge will be refused: {problem}")
        elif self._server is None or not callable(getattr(self._server, "command_list", None)):
            logging.info("decs_visa's command list can't be checked (its folder isn't known): settings are read back "
                         "to check they were taken.")

    # ---------------------------------------------------------------- reading

    def read(self, name: str, *, attempts: Optional[int] = None, reconnect: bool = True) -> float:
        """
        One reading (a name in READINGS), checked: a number, finite, and positive if it must be. Retries and
        reconnects as described in the module docstring. Raises FridgeUnavailable if it gets no valid reading.
        attempts=1, reconnect=False: one try on the existing connection only (quick, e.g. for metadata).
        """
        reading = READINGS[name]
        return self._exchange(reading.command, partial(_number, positive=reading.positive), attempts=attempts,
                              reconnect=reconnect, success=lambda value: f"{name} = {value:g} {reading.unit}",
                              failure=f"No valid {name} from the Proteox")

    def _exchange(self, command: str, accept, *, attempts: Optional[int] = None, reconnect: bool = True,
                  success, failure: str, refused_on_shutdown: bool = False):
        """Send `command` until `accept(reply)` gives something other than None, with the retries and reconnections
        of the module docstring. refused_on_shutdown (a setting): SHUTDOWN in reply means DECS refused this command,
        so it isn't sent again (FridgeNotSet). Otherwise FridgeUnavailable when no attempt is left."""
        attempts = self.retries if attempts is None else int(attempts)
        with self._lock:
            if self.unavailable:
                raise FridgeUnavailable(f"The Proteox is unavailable ({self._unavailable_reason}); it is tried again "
                                        f"in {self._unavailable_until - self._now():.0f} s.")
            problems, lost = [], None
            for attempt in range(1, attempts + 1):
                if attempt > 1:
                    self._sleep(self.retry_wait)
                if self._closing:
                    raise FridgeUnavailable("The connection to the Proteox is closing: nothing more is sent.")
                sent = False                              # (whether this attempt got as far as sending the command)
                try:
                    if self._link is None:
                        if not reconnect:
                            raise FridgeUnavailable("The Proteox isn't connected (and reconnecting wasn't allowed).")
                        self._reconnect(problems[-1] if problems else "not connected",
                                        lost.kind if lost is not None else "closed")
                    sent = True
                    asked = time.monotonic()
                    reply = self._link.query(command, self.timeout)
                    took = time.monotonic() - asked
                    self.reply_times.append(took)
                    if took > SLOW_REPLY_S:
                        logging.debug(f"Proteox: {command} answered after {took:.1f} s")
                except _Lost as e:
                    self._drop_link()
                    problems.append(str(e))
                    lost = e
                    self._report("lost", f"Proteox: {e}")
                    if refused_on_shutdown and e.kind == "shutdown" and sent:
                        # (the next reading reconnects, within the usual limits)
                        log = f" decs_visa's log:\n{self._server.log_tail()}" if self._server is not None else ""
                        raise FridgeNotSet(f"DECS refused {command!r}: decs_visa ended its session straight after "
                                           f"it, as it does on any error from DECS.{log}") from e
                    continue
                value = accept(reply)
                if value is not None:
                    if problems:
                        logging.info(f"Proteox: {success(value)}, after {attempt} attempts")
                    self._reported.clear()
                    return value
                problems.append(f"{command} -> {reply!r}")
                self._report(f"reply {command}", f"Proteox: {command} gave {reply!r}, not a valid reading (attempt "
                                                 f"{attempt} of {attempts})")
            raise FridgeUnavailable(f"{failure} after {attempts} attempt{'s' if attempts > 1 else ''}: "
                                    + "; ".join(problems))

    # ---------------------------------------------------------------- setting

    def set(self, name: str, value: float) -> float:
        """
        Set the mixing chamber's setpoint ("T_mc", K) or its heater power ("P_mc", W), then read it back (patiently:
        _send_and_check). Returns the value read back. FridgeNotSet: refused (set_problem()), DECS refused it, or it
        still read back differently after set_attempts sends;
        FridgeUnavailable: decs_visa couldn't be reached. NO limits are checked here (see the module docstring).
        """
        setting = SETTINGS[name]
        value = float(value)
        if not math.isfinite(value) or value < 0:
            raise FridgeNotSet(f"{name} = {value!r} {setting.unit}: not a valid value (it must be 0 or more).")
        return self._send_and_check(f"{setting.command}:{value:.9g}", setting.readback, value,
                                    max(setting.tolerance, READBACK_RELATIVE * value), setting.unit,
                                    f"{setting.label} set to {value:g} {setting.unit}")

    def heater_off(self) -> None:
        """The mixing chamber heater's output off, at 0 W; read back."""
        self._send_and_check(HEATER_OFF, "P_mc", 0.0, SETTINGS["P_mc"].tolerance, "W", "Mixing chamber heater off")

    def _send_and_check(self, command: str, readback: str, expected: float, tolerance: float, unit: str,
                        done: str) -> float:
        """Send a setting, then read it back until it matches: DECS takes a while to show a new value (it answers
        about every 5 s). First after readback_wait s, then every readback_every s for up to readback_for s; if it
        still doesn't match, the setting is sent again, set_attempts times in all. (The connection isn't held
        while waiting, so the background readings go on.) A setting DECS refuses is not sent again."""
        problem = self.set_problem()
        if problem is not None:
            raise FridgeNotSet(f"Not sent ({command}): {problem}")
        got = None
        for attempt in range(1, self.set_attempts + 1):
            self._exchange(command, lambda reply: reply, success=lambda reply: f"{command} sent",
                           failure=f"{command} couldn't be sent to the Proteox", refused_on_shutdown=True)
            deadline = self._now() + self.readback_for
            self._sleep(self.readback_wait)
            while True:
                got = self.read(readback)
                if abs(got - expected) <= tolerance:
                    logging.info(f"Proteox: {done} ({readback} reads back {got:g} {unit}"
                                 + (f"; sent {attempt} times)" if attempt > 1 else ")"))
                    return got
                if self._now() >= deadline:
                    break
                self._sleep(self.readback_every)
            if attempt < self.set_attempts:
                logging.warning(f"Proteox: {readback} still reads back as {got:g} {unit} (not {expected:g}) "
                                f"{self.readback_for:g} s after {command}: sending it again")
        raise FridgeNotSet(f"Sent {command} {self.set_attempts} times, but {readback} still reads back as {got:g} "
                           f"{unit}, not {expected:g} {unit}.")

    def try_read(self, name: str, **kwargs) -> Optional[float]:
        """Like read, but None instead of FridgeUnavailable (the reason is logged)."""
        try:
            return self.read(name, **kwargs)
        except FridgeUnavailable as e:
            logging.debug(f"Proteox: {name} not read: {e}")
            return None

    def _report(self, kind: str, message: str) -> None:
        """The first problem of each kind since the last good reading is a WARNING; repeats are DEBUG (log file)."""
        if kind in self._reported:
            logging.debug(message)
        else:
            self._reported.add(kind)
            logging.warning(message)

    # ---------------------------------------------------------------- connecting

    def _connect(self, first: bool = False) -> None:
        """Connect to decs_visa, starting it if it isn't running (and can be), and check *IDN?."""
        server = self._server
        link = None
        try:
            link = _Link(self.host, self.port, self.connect_timeout)      # (tried directly: every probe would be a client to decs_visa)
        except _Lost:
            if server is None:
                raise FridgeUnavailable(f"decs_visa isn't running at {self.host}:{self.port}, and this code doesn't "
                                        f"know where it is to start it (decs_visa_folder).") from None
            if server.ours and server.alive():        # ours, running, but no longer listening: stuck
                server.kill()
                server.forget()
            server.start()
            server.wait_until_listening(self.start_timeout, sleep=self._sleep, now=self._now)
        if link is not None and first and server is not None and server.adopt_if_ours():
            logging.info("decs_visa, started by an earlier run of this code, is still running: using it (it is "
                         "stopped at the end).")
        try:
            link = link or _Link(self.host, self.port, self.connect_timeout)
            # The first command waits while decs_visa takes control of the fridge: it can take a while
            self._idn = parse_idn(link.query("*IDN?", self.start_timeout))
        except _Lost as e:
            if link is not None:
                link.close()
            reason = str(e)
            if server is not None and server.ours:
                # It is stopping (e.g. it couldn't take control), or it doesn't answer: either way, start afresh
                if not server.wait_exit(self.exit_wait) and server.alive():
                    server.kill()
                if server.alive() is not True:
                    server.forget()
                reason += f". decs_visa's log:\n{server.log_tail()}"
            raise FridgeUnavailable(f"Couldn't connect to the Proteox through decs_visa: {reason}\n  Usual causes: "
                                    f"DECS not in remote mode; another user (e.g. the GUI) holding control; a wrong "
                                    f"address or password in decs_visa's .env.") from e
        self._link = link

    def _reconnect(self, reason: str, kind: str = "closed") -> None:
        """Reconnect after a lost connection (kind: as _Lost.kind), within the allowed number per window (then:
        unavailable)."""
        now = self._now()
        while self._reconnected_at and now - self._reconnected_at[0] > self.reconnect_window:
            self._reconnected_at.popleft()
        if len(self._reconnected_at) >= self.reconnects:
            self._unavailable_until = self._reconnected_at[0] + self.reconnect_window
            self._unavailable_reason = (f"{len(self._reconnected_at)} reconnections in the last "
                                        f"{self.reconnect_window / 60:g} min; the last problem: {reason}")
            logging.error(f"Proteox: too many reconnections ({len(self._reconnected_at)} in "
                          f"{self.reconnect_window / 60:g} min): readings unavailable for "
                          f"{self._unavailable_until - now:.0f} s.")
            raise FridgeUnavailable(f"The Proteox is unavailable ({self._unavailable_reason}).")
        self._reconnected_at.append(now)
        self._unavailable_until = None
        self._report("reconnect", f"Proteox: reconnecting to decs_visa ({reason}); reconnection "
                                  f"{len(self._reconnected_at)} of {self.reconnects} allowed in "
                                  f"{self.reconnect_window / 60:g} min")
        server = self._server
        if kind == "shutdown":
            # It ended its session and is exiting. Let it finish first: its port closes a moment after the reply,
            # and a new decs_visa can only take control once the old session has gone
            if server is not None and server.process is not None:
                server.wait_exit(self.exit_wait)
            else:
                self._wait_port_closed(self.exit_wait)
        if server is not None and server.ours and server.alive() and not server.port_open(timeout=0.2):
            # Running but no longer listening: stuck (its socket thread died)
            if not server.wait_exit(self.exit_wait):
                server.kill()
        if server is not None and server.ours and server.alive() is False:
            server.forget()
        try:
            self._connect()
        except FridgeUnavailable as e:             # counts as one failed attempt; the next one reconnects again
            raise _Lost(str(e)) from e

    def _drop_link(self) -> None:
        if self._link is not None:
            self._link.close()
            self._link = None

    # ---------------------------------------------------------------- stopping

    def _stop_server(self) -> None:
        """SHUTDOWN decs_visa if this code started it, so it gives control of the fridge back."""
        server = self._server
        if server is None or not server.ours:
            return
        try:
            link = self._link or _Link(self.host, self.port, self.connect_timeout)
            link.send_only(SHUTDOWN)
            link.close()
            self._link = None
        except _Lost:
            pass                                   # not answering: stopped already, or stuck (below)
        stopped = server.wait_exit(10.0) if server.process is not None else self._wait_port_closed(10.0)
        if not stopped and server.alive():
            server.kill()
            stopped = True
        server.forget()
        if stopped:
            logging.info("decs_visa stopped: control of the fridge given back.")
        else:
            logging.warning("decs_visa (started by an earlier run) didn't stop when asked. Stop it by hand (end the "
                            "python process running decs_visa.py), or the DECS GUI can't take control back.")

    def _wait_port_closed(self, timeout: float) -> bool:
        deadline = self._now() + timeout
        while port_open(self.host, self.port, timeout=0.2):
            if self._now() > deadline:
                return False
            self._sleep(0.2)
        return True

    def _stop_server_at_exit(self) -> None:
        try:
            with self._lock:
                self._stop_server()
                self._drop_link()
        except Exception:
            pass

    def reply_summary(self) -> Optional[str]:
        """How long DECS took to answer, e.g. "1234 replies: median 0.3 s, 95 % within 4.1 s, slowest 18.2 s, 12 over
        5 s" (None if nothing was answered)."""
        times = sorted(self.reply_times)
        if not times:
            return None
        slow = sum(t > SLOW_REPLY_S for t in times)
        return (f"{len(times)} replies: median {times[len(times) // 2]:.2g} s, 95 % within "
                f"{times[min(len(times) - 1, int(0.95 * len(times)))]:.2g} s, slowest {times[-1]:.3g} s, "
                f"{slow} over {SLOW_REPLY_S:g} s")

    def close(self, keep_decs_visa: bool = False) -> None:
        """Disconnect; stop decs_visa if this code started it (unless keep_decs_visa: then it keeps control of the
        fridge, and the next run of this code uses it, and stops it). A command already waiting for its reply (e.g.
        the background reader's) is let finish, but not retried, and nothing is reconnected."""
        self._closing = True
        if not self._lock.acquire(blocking=False):
            logging.info(f"Waiting for the fridge reading in progress to finish (at most {self.timeout:g} s)...")
        else:
            self._lock.release()
        summary = self.reply_summary()
        if summary is not None:
            logging.info(f"Proteox: {summary}")
        with self._lock:
            try:
                if not keep_decs_visa:
                    self._stop_server()
            finally:
                self._drop_link()
                atexit.unregister(self._stop_server_at_exit)
                super().close()


# ======================================================================
#     Reading in the background
# ======================================================================

class BackgroundReader:
    """
    Reads the fridge every `interval` s in a thread of its own, so a measurement never waits for DECS.

        with BackgroundReader(fridge, ["T_mc"], interval=1.0, stale_after=30.0) as reader:
            reader.value("T_mc")      # the latest reading, or None if none is newer than stale_after
            reader.fresh("T_mc")      # (value, unix time) of that reading, or None if none is newer than stale_after
            reader.latest("T_mc")     # (value, unix time) of the latest reading, or None if never read

    Losing the fridge is logged once (a WARNING), and getting it back once; the thread keeps going either way.
    """

    def __init__(self, fridge: Proteox, names=("T_mc",), interval: float = 1.0, stale_after: float = 30.0):
        unknown = [name for name in names if name not in READINGS]
        if unknown:
            raise ValueError(f"Unknown reading(s) {', '.join(unknown)}: the readings are {', '.join(READINGS)}.")
        self.fridge, self.names = fridge, list(names)
        self.interval, self.stale_after = float(interval), float(stale_after)
        self._latest: dict = {}                  # name -> (value, unix time, monotonic time)
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._lost_since: dict = {}              # name -> monotonic time it was lost

    def start(self) -> "BackgroundReader":
        if self._thread is None:
            self._stop.clear()
            self._thread = threading.Thread(target=self._run, name="proteox-reader", daemon=True)
            self._thread.start()
        return self

    def stop(self, timeout: Optional[float] = None) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout)
            self._thread = None

    def __enter__(self) -> "BackgroundReader":
        return self.start()

    def __exit__(self, *exc) -> None:
        self.stop()

    def latest(self, name: str) -> Optional[tuple[float, float]]:
        with self._lock:
            found = self._latest.get(name)
        return None if found is None else (found[0], found[1])

    def value(self, name: str) -> Optional[float]:
        found = self.fresh(name)
        return None if found is None else found[0]

    def fresh(self, name: str) -> Optional[tuple[float, float]]:
        with self._lock:
            found = self._latest.get(name)
        if found is None or time.monotonic() - found[2] > self.stale_after:
            return None
        return found[0], found[1]

    def _run(self) -> None:
        next_time = time.monotonic()
        while not self._stop.is_set():
            for name in self.names:
                try:
                    value = self.fridge.read(name)
                except Exception as e:                       # (never let the thread die silently)
                    if not self._stop.is_set():              # (a reading cut short by stopping isn't a lost fridge)
                        self._lost(name, str(e) if isinstance(e, FridgeUnavailable) else f"{type(e).__name__}: {e}")
                    continue
                with self._lock:
                    self._latest[name] = (value, time.time(), time.monotonic())
                if name in self._lost_since:
                    gone = time.monotonic() - self._lost_since.pop(name)
                    logging.info(f"Proteox: {name} readings are back, after {gone:.0f} s without")
            next_time += self.interval
            if next_time < time.monotonic():                 # fell behind (e.g. a reconnection): start afresh
                next_time = time.monotonic()
            self._stop.wait(max(0.0, next_time - time.monotonic()))

    def _lost(self, name: str, reason: str) -> None:
        if name not in self._lost_since:
            self._lost_since[name] = time.monotonic()
            logging.warning(f"Proteox: no {name} readings for now ({reason}). The reader keeps trying.")
