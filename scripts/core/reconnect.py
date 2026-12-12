"""
Riding out a lost connection to an instrument (the MFLI, the AWG, the iPS), attended or not. (The Proteox has its
own: instruments/proteox.py.)

1. EVERY COMMAND (protect(), applied as each instrument is connected: core/setup_station.py). A command or reading
   that fails because the instrument isn't answering (a timeout, a dropped connection) is tried again, for up to
   RETRY_FOR_S (180 s) from the first failure, waiting 1, 2, 5, then 10 s between attempts. If it then works, the
   measurement simply carries on: the outputs hold their values meanwhile, and the next reading is taken after
   the usual settling. The gap goes in the log, and in the measurement's metadata (instrument_dropouts).
     - VISA instruments (the AWG, the iPS): before each new attempt, the VISA connection is reopened, so a late
       reply to the failed query can't be taken for the next query's.
     - The MFLI: the same call is repeated (zhinst keeps its own connection to the MFLI's data server).
   Repeating is safe: what is sent sets a value or a state (the same one again), or asks for one. Our own checks
   and refusals are never repeated (they aren't connection errors); nor is a waveform upload to the AWG (the
   driver sends the file in one binary transfer of its own): that fails, and the measurement stops.
   If the instrument still isn't answering after RETRY_FOR_S, it is LOST: from then on every command to it fails
   at once (so a cleanup says quickly what it couldn't do, rather than waiting minutes for every step), until it
   is connected again (2).

2. BETWEEN MEASUREMENTS (the queue, engine/queue.py, with a Reconnector):
     - before each measurement, each instrument it uses must answer a quick reading. One that is lost, or doesn't
       answer, is closed and connected again from my_setup/station_config.yaml, as at the start (the MFLI with a new
       data-server session: e.g. a LabOne session gone stale). If it still can't be reached, that measurement
       stops before anything moves;
     - after a measurement whose cleanup could NOT be done because an instrument was lost: that instrument is
       connected again and the outputs are made safe on the new connection (engine/queue.py).
"""

import logging
import time
from dataclasses import dataclass
from datetime import datetime
from typing import Callable, Optional

RETRY_FOR_S = 180.0              # how long to keep trying a command before the instrument counts as lost (60 s until
                                 # 2026-11-30: the user prefers to ride out longer drops; losing one is rare)
WAITS_S = (1.0, 2.0, 5.0, 10.0)  # between attempts (then 10 s each)

# zhinst errors that are about what was asked, not about the connection: never repeated
_NOT_CONNECTION = {"InvalidArgumentError", "InvalidKeywordError", "NotFoundError", "ReadOnlyError", "WriteOnlyError",
                   "DeviceNotFoundError", "DeviceInUseError", "DeviceInterfaceError"}

# Every time an instrument came back after not answering: "mfli back after 12.3 s (14:02:11)". The engine puts the
# ones during a measurement in its metadata.
DROPOUTS: list[str] = []


def is_connection_error(error: BaseException) -> bool:
    """A timeout or a dropped connection, from Python, VISA (pyvisa) or zhinst."""
    if isinstance(error, (TimeoutError, ConnectionError)):        # (zhinst's TimeoutError, ConnectionError too)
        return True
    names = {cls.__name__ for cls in type(error).__mro__}
    if "VisaIOError" in names:
        return True
    return (type(error).__module__.startswith("zhinst") and "CoreError" in names
            and type(error).__name__ not in _NOT_CONNECTION)


class InstrumentLost(ConnectionError):
    """An instrument that hasn't answered for RETRY_FOR_S: commands to it fail at once until it is connected again."""


@dataclass
class Link:
    """The state of one instrument's connection."""
    name: str
    reopen: Optional[Callable[[], None]] = None   # a fresh connection, before each new attempt (VISA)
    down_since: Optional[float] = None            # monotonic time of the first failure (None: answering)
    down_at: str = ""                             # the same, as clock time
    lost: bool = False


def _keep_trying(link: Link, call: Callable) -> Callable:
    """`call`, tried again (see the module docstring) when it fails with a connection error."""
    def attempt(*args, **kwargs):
        waits = iter(WAITS_S)
        while True:
            if link.lost:
                raise InstrumentLost(f"{link.name} has not answered since {link.down_at} (more than {RETRY_FOR_S:g} s): "
                                     f"it will be connected again before the next measurement.")
            try:
                result = call(*args, **kwargs)
            except Exception as e:
                if not is_connection_error(e):
                    raise
                now = time.monotonic()
                if link.down_since is None:
                    link.down_since, link.down_at = now, datetime.now().strftime("%H:%M:%S")
                    logging.warning(f"{link.name} is not answering ({type(e).__name__}: {e}). Trying again for up to "
                                    f"{RETRY_FOR_S:g} s...")
                left = link.down_since + RETRY_FOR_S - now
                if left <= 0:
                    link.lost = True
                    logging.error(f"{link.name} has not answered for {RETRY_FOR_S:g} s: given up for now (it will be "
                                  f"connected again before the next measurement).")
                    raise
                time.sleep(min(next(waits, WAITS_S[-1]), left))
                if link.reopen is not None:
                    try:
                        link.reopen()
                    except Exception as reopen_error:
                        logging.debug(f"{link.name}: reopening the connection failed ({type(reopen_error).__name__}: "
                                      f"{reopen_error}); trying the command anyway.")
                continue
            if link.down_since is not None:
                gone = time.monotonic() - link.down_since
                DROPOUTS.append(f"{link.name} back after {gone:.1f} s ({link.down_at})")
                logging.warning(f"{link.name} is answering again, after {gone:.1f} s.")
                link.down_since = None
            return result
    return attempt


def reopen_visa(instrument) -> None:
    """A fresh VISA connection to the same address, with the same timeout and line endings (QCoDeS's set_address
    opens a new one but doesn't restore those)."""
    old = instrument.visa_handle
    kept = {}
    for attr in ("timeout", "read_termination", "write_termination"):
        try:
            kept[attr] = getattr(old, attr)
        except Exception:
            pass
    try:
        old.close()
    except Exception:
        pass
    instrument.set_address(instrument._address)
    for attr, value in kept.items():
        try:
            setattr(instrument.visa_handle, attr, value)
        except Exception:
            pass


def _parameters(node, seen: set):
    """Every QCoDeS parameter of an instrument, its channels and their channels, once each."""
    if id(node) in seen:
        return
    seen.add(id(node))
    for parameter in (getattr(node, "parameters", None) or {}).values():
        if id(parameter) not in seen:
            seen.add(id(parameter))
            yield parameter
    for sub in (getattr(node, "submodules", None) or {}).values():
        if getattr(sub, "parameters", None) is None and hasattr(sub, "__iter__"):     # a list of channels
            for channel in sub:
                yield from _parameters(channel, seen)
        else:
            yield from _parameters(sub, seen)


def protect(instrument, name: Optional[str] = None) -> Link:
    """Make every command to this instrument ride out a lost connection (see the module docstring). Returns its Link
    (also kept as instrument.lab_link)."""
    name = name or getattr(instrument, "name", "instrument")
    if hasattr(instrument, "visa_handle"):                        # a VISA instrument: every write and query
        link = Link(name, reopen=lambda: reopen_visa(instrument))
        for method in ("write_raw", "ask_raw"):
            setattr(instrument, method, _keep_trying(link, getattr(instrument, method)))
    else:                                                         # e.g. the MFLI (zhinst): every node's get and set
        link = Link(name)
        for parameter in _parameters(instrument, set()):
            for method in ("get", "set"):
                if method in vars(parameter):
                    setattr(parameter, method, _keep_trying(link, getattr(parameter, method)))
    instrument.lab_link = link
    return link


def reconnect_instrument(station, name: str):
    """Close an instrument (as far as it can be) and connect it again from the station's config, protected. The MFLI
    gets a new data-server session (zhinst would otherwise reuse the old, possibly broken, one)."""
    old = station.components.get(name)
    if old is not None:
        try:
            station.close_and_remove_instrument(name)
        except Exception as e:
            logging.debug(f"Closing {name} failed ({type(e).__name__}: {e}); removing it anyway.")
            station.components.pop(name, None)
            try:
                type(old).remove_instance(old)          # frees the name for the new connection
            except Exception:
                pass
    extra = {"new_session": True} if old is not None and type(old).__module__.startswith("zhinst") else {}
    logging.info(f"Connecting to {name} again...")
    instrument = station.load_instrument(name, **extra)
    protect(instrument, name)
    logging.info(f"Connected again: {name}")
    return instrument


def _probe(instrument):
    """A quick reading that changes nothing."""
    if hasattr(instrument, "visa_handle"):             # the AWG, the iPS
        return instrument.ask("*IDN?")
    if hasattr(instrument, "sigouts"):                 # the MFLI
        return instrument.sigouts[0].on()
    if hasattr(instrument, "GRPZ"):                    # (the simulated iPS in the tests)
        return instrument.GRPZ.field()
    return None


class Reconnector:
    """Between measurements (engine/queue.py): check that the instruments a measurement uses answer, and connect
    again those that don't. connect(station, name): reconnect_instrument, or a stand-in in the tests."""

    def __init__(self, station, connect: Callable = reconnect_instrument, probe: Callable = _probe):
        self.station, self.connect, self.probe = station, connect, probe

    def _instrument(self, name: str):
        return (getattr(self.station, "components", None) or {}).get(name) or getattr(self.station, name, None)

    def lost(self) -> list[str]:
        """The instruments that have stopped answering (given up on)."""
        names = set((getattr(self.station, "components", None) or {})) | {"mfli", "awg", "mips"}
        return sorted(name for name in names
                      if getattr(getattr(self._instrument(name), "lab_link", None), "lost", False))

    def _answers(self, name: str) -> bool:
        try:
            self.probe(self._instrument(name))
            return True
        except Exception as e:
            if not is_connection_error(e):
                raise
            return False

    def check(self, names) -> None:
        """Every instrument in `names` answers, connected again if it didn't. Raises ConnectionError if one can't be
        reached (nothing has been moved)."""
        for name in sorted(names):
            if self._instrument(name) is None:
                continue
            if name not in self.lost() and self._answers(name):
                continue
            logging.warning(f"{name} isn't answering before this measurement: connecting it again.")
            self.reconnect(name)

    def reconnect(self, name: str) -> None:
        try:
            self.connect(self.station, name)
        except Exception as e:
            raise ConnectionError(f"{name} can't be reached ({type(e).__name__}: {e}). Nothing has been moved.") from e
        if not self._answers(name):
            raise ConnectionError(f"{name} was connected again but doesn't answer. Nothing has been moved.")
