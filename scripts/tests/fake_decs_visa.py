"""
A stand-in for decs_visa (see instruments/proteox.py), for the tests: the same protocol on a local port (one client
at a time; one line per command, each answered; the command SHUTDOWN stops it, unanswered), with faults on demand.
It is a real TCP server, so the tests exercise the real socket code.

    fake = FakeDecsVisa(values={"get_MC_T": "0.0112"}).start()     # in a thread, on a free port
    fake.faults += ["error", "silent"]                             # what the next get_ commands get, in order
    server = FakeServer(...)       # what Proteox(server=...) needs from DecsVisaServer, made of FakeDecsVisa

    python fake_decs_visa.py       # as a process, run the way decs_visa.py is: reads SERVER_PORT (and FAKE_CLAIM,
                                   # FAKE_FAULTS) from .env in its working folder, logs to decs_visa.log there

Faults (for get_ commands; *IDN? is always answered, unless the claim was refused):
    "error"      a reply that isn't a number, as decs_visa gives for a record it can't parse
    "silent"     no reply; the connection is kept until the client drops it, then the server carries on
    "late"       the reply, but only after late_s (the client has given up by then, and must never see it)
    "drop"       the connection closed without a reply (the server keeps running)
    "shutdown"   "SHUTDOWN", then the server stops: what decs_visa does on any error from DECS
    "hang"       no reply, and nothing answered again: the port closes but the "process" stays alive (decs_visa
                 when its socket thread has died)
claim="refused": the first command gets "SHUTDOWN" and the server stops, as when decs_visa couldn't take control.

Setting: "set_MC_T:<K>" changes what get_MC_T_SP answers, "set_MC_H:<W>" get_MC_H, "set_MC_H_OFF:0" makes get_MC_H 0
(unless ignore_sets: then nothing changes). Each is answered with the value. set_faults: what the next set_ commands
get, in order ("shutdown", "silent", "drop", as above). stale_reads: after a set changes a value, this many reads
of it still give the old one (DECS is slow to show a new setpoint).
"""

import os
import socket
import sys
import threading
import time

IDN = "QD - Oxford, DECS, decs-test, 1.7.2.9015"
ERROR_REPLY = "Unable to match data record type: 1050"
UNKNOWN_REPLY = "uri not returned from command_dictionary"     # decs_visa's reply to a command it doesn't know
REFUSED_LOG = "DECS system is under control: GUI_Controller_1"
SETS = {"set_MC_T": "get_MC_T_SP", "set_MC_H": "get_MC_H", "set_MC_H_OFF": "get_MC_H"}   # what each set_ changes


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class FakeDecsVisa:
    def __init__(self, port: int = 0, values=None, idn: str = IDN, claim: str = "ok", late_s: float = 0.5,
                 log_path=None, persist=None):
        self.port, self.idn, self.claim, self.late_s = port, idn, claim, late_s
        self.values = dict(values or {"get_MC_T": "0.0112"})
        self.persist = persist          # a dict that also gets what is set (DECS keeps a setpoint when decs_visa restarts)
        self.faults: list = []          # for the next get_ commands, in order
        self.set_faults: list = []      # for the next set_ commands, in order
        self.ignore_sets = False        # True: set_ commands are answered but change nothing
        self.stale_reads = 0            # after a set CHANGES a value, this many reads of it still give the old one
        self._stale: dict = {}          # (as DECS, which takes a few seconds to show a new setpoint)
        self.commands: list = []        # every command received
        self.connections = 0
        self.listening = False
        self.process_alive = False      # the "process": from start until it stops (SHUTDOWN, a kill), hung or not
        self.log: list = []
        self._log_path = log_path
        self._listener = None
        self._thread = None
        self._stop = threading.Event()

    # ---------------------------------------------------------------- running

    def start(self) -> "FakeDecsVisa":
        listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)    # as decs_visa does
        listener.bind(("127.0.0.1", self.port))
        listener.listen(1)
        listener.settimeout(0.05)
        self.port = listener.getsockname()[1]
        self._listener, self.listening, self.process_alive = listener, True, True
        self._write_log(f"Server listening: localhost:{self.port}")
        if self.claim == "ok":
            self._write_log("Ready to process WAMP RPCs")
        else:
            self._write_log(REFUSED_LOG)
        self._thread = threading.Thread(target=self._serve, daemon=True)
        self._thread.start()
        return self

    def stop(self) -> None:
        """The process ends (e.g. killed)."""
        self._stop.set()
        self._close_listener()
        self.process_alive = False
        if self._thread is not None and threading.current_thread() is not self._thread:
            self._thread.join(2.0)

    def _close_listener(self) -> None:
        if self._listener is not None:
            try:
                self._listener.close()
            except OSError:
                pass
            self._listener = None
        self.listening = False

    def _write_log(self, message: str) -> None:
        self.log.append(message)
        if self._log_path:
            with open(self._log_path, "a", encoding="utf-8") as f:
                f.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} - INFO - {message}\n")

    # ---------------------------------------------------------------- serving

    def _serve(self) -> None:
        while not self._stop.is_set() and self._listener is not None:
            try:
                conn, _ = self._listener.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            self.connections += 1
            with conn:
                if self._handle(conn) == "stopped":
                    break

    def _handle(self, conn) -> str:
        """Serve one connection. "next": back to waiting for a client; "stopped": the server has stopped (or hung)."""
        conn.settimeout(0.05)
        buffer = b""
        while not self._stop.is_set():
            try:
                chunk = conn.recv(4096)
            except socket.timeout:
                continue
            except OSError:
                return "next"
            if not chunk:
                return "next"                    # the client left: wait for the next one
            buffer += chunk
            while b"\n" in buffer:
                line, buffer = buffer.split(b"\n", 1)
                outcome = self._command(conn, line.decode("utf-8").strip())
                if outcome != "go on":
                    return outcome
        return "stopped"

    def _command(self, conn, command: str) -> str:
        self.commands.append(command)
        if command == "SHUTDOWN":                # asked to stop: no reply
            self._write_log("WAMP shutdown request from queue")
            self._end()
            return "stopped"
        if self.claim != "ok":                   # it never got control: the first command ends it
            self._send(conn, "SHUTDOWN")
            self._end()
            return "stopped"
        if "IDN" in command:
            self._send(conn, self.idn)
            return "go on"
        if command.startswith("set_"):
            fault = self.set_faults.pop(0) if self.set_faults else None
            name, _, value = command.partition(":")
            if fault is None:
                if name in SETS and not self.ignore_sets:
                    key, new = SETS[name], ("0.0" if name == "set_MC_H_OFF" else value)
                    if self.stale_reads and self.values.get(key) != new:
                        self._stale[key] = [self.values.get(key), self.stale_reads]
                    self.values[key] = new
                    if self.persist is not None:
                        self.persist[SETS[name]] = self.values[SETS[name]]
                self._send(conn, value if name in SETS else UNKNOWN_REPLY)
                return "go on"
            return self._fault(conn, fault)
        fault = self.faults.pop(0) if self.faults and command.startswith("get_") else None
        reply = self.values.get(command, UNKNOWN_REPLY)
        if command in self._stale and self._stale[command][1] > 0:
            self._stale[command][1] -= 1
            reply = self._stale[command][0]
        if fault is None:
            self._send(conn, reply)
            return "go on"
        return self._fault(conn, fault)

    def _fault(self, conn, fault: str) -> str:
        if fault == "error":
            self._send(conn, ERROR_REPLY)
            return "go on"
        if fault == "silent":
            self._wait_for_client_to_leave(conn)
            return "next"
        if fault == "late":
            time.sleep(self.late_s)
            self._send(conn, "0.999")            # a value the client must never use: it gave up before this came
            return "go on"
        if fault == "drop":
            return "next"                        # the connection closes (the `with` in _serve)
        if fault == "shutdown":
            self._write_log("WAMP error: simulated")
            self._send(conn, "SHUTDOWN")
            self._end()
            return "stopped"
        if fault == "hang":
            self._write_log("(socket thread died)")
            self._close_listener()               # the port closes; the "process" stays alive
            return "stopped"
        raise ValueError(f"unknown fault {fault!r}")

    def _send(self, conn, reply: str) -> None:
        try:
            conn.sendall((reply + "\n").encode("utf-8"))
        except OSError:
            pass                                 # the client has gone

    def _wait_for_client_to_leave(self, conn) -> None:
        while not self._stop.is_set():
            try:
                if not conn.recv(4096):
                    return
            except socket.timeout:
                continue
            except OSError:
                return

    def _end(self) -> None:
        self._close_listener()
        self.process_alive = False
        self._write_log("DECS<->VISA stopped")


class FakeServer:
    """
    What Proteox needs from DecsVisaServer (instruments/proteox.py), made of FakeDecsVisa: each start is a new one on
    the same port.
        faults:              one list per start, in order (e.g. [["shutdown"], []]: the first one shuts down)
        faults_every_start:  given to every new one
        claims:              "ok" or "refused", one per start (then "ok")
        running=True:        one is already running before Proteox connects (started by hand; with ours=True, by an
                             earlier run of this code, so Proteox adopts it)
    """

    def __init__(self, values=None, faults=None, faults_every_start=None, claims=None, running: bool = False,
                 ours: bool = False, command_list=None, idn: str = IDN):
        self.host, self.port = "127.0.0.1", free_port()
        self.values = dict(values or {"get_MC_T": "0.0112"})
        self.idn = idn
        self._command_list = command_list      # what DecsVisaServer.command_list() would find (None: not known)
        self.faults = [list(f) for f in (faults or [])]
        self.faults_every_start = list(faults_every_start or [])
        self.claims = list(claims or [])
        self.starts = self.kills = 0
        self.fake = None
        self.process = None          # (set once started here, as DecsVisaServer.process)
        self.ours = False
        self._marker = ours
        if running:
            self._new()

    def _new(self) -> None:
        claim = self.claims.pop(0) if self.claims else "ok"
        self.fake = FakeDecsVisa(port=self.port, values=self.values, idn=self.idn, claim=claim,
                                 persist=self.values).start()
        self.fake.faults += (self.faults.pop(0) if self.faults else []) + list(self.faults_every_start)

    def check(self) -> list:
        return []

    def command_list(self):
        return self._command_list

    def port_open(self, timeout: float = 0.5) -> bool:
        return self.fake is not None and self.fake.listening

    def adopt_if_ours(self) -> bool:
        self.ours = self._marker
        return self.ours

    def start(self) -> None:
        self.starts += 1
        self._new()
        self.process = self.fake
        self.ours = self._marker = True

    def alive(self):
        return None if self.process is None else self.fake.process_alive

    def wait_until_listening(self, timeout: float, sleep=time.sleep, now=time.monotonic) -> None:
        deadline = time.monotonic() + timeout
        while not self.port_open():
            if time.monotonic() > deadline:
                raise AssertionError("the fake never listened")
            time.sleep(0.01)

    def wait_exit(self, timeout: float) -> bool:
        deadline = time.monotonic() + timeout
        while self.fake is not None and self.fake.process_alive:
            if time.monotonic() > deadline:
                return False
            time.sleep(0.01)
        return True

    def kill(self) -> None:
        self.kills += 1
        self.fake.stop()

    def forget(self) -> None:
        self.ours = self._marker = False

    def log_tail(self, lines: int = 8) -> str:
        return "\n".join(f"    {line}" for line in (self.fake.log if self.fake else [])[-lines:])


def main() -> None:
    """Run as decs_visa.py is: in its folder, with its .env there (SERVER_PORT; FAKE_CLAIM, FAKE_FAULTS for tests)."""
    env = {}
    for line in open(".env", encoding="utf-8").read().splitlines():
        if "=" in line and not line.strip().startswith("#"):
            key, _, value = line.partition("=")
            env[key.strip()] = value.strip().strip('"')
    fake = FakeDecsVisa(port=int(env["SERVER_PORT"]), claim=env.get("FAKE_CLAIM", "ok"),
                        log_path=os.path.abspath("decs_visa.log"))
    fake.faults += [fault for fault in env.get("FAKE_FAULTS", "").split(",") if fault]
    print("fake decs_visa running", flush=True)
    fake.start()
    while fake.process_alive:
        time.sleep(0.05)
    sys.exit(0)


if __name__ == "__main__":
    main()
