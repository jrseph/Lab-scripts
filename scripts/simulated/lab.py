"""
A simulated lab, for  python main.py --simulate : the queue and the settings exactly as written, run by the same
code as a real run, on simulated instruments. Nothing is connected to any hardware.

    python main.py --simulate                fast: every wait is skipped (a long queue runs in seconds or minutes)
    python main.py --simulate --real-time    every wait kept, as in the lab (e.g. to watch the progress bars)

What is simulated:
  - the MFLI (simulated/mfli.py): every output as on the real one, and the device is a 1 MOhm RESISTOR, so a
    current measurement gives I = V/R and a lock-in measurement dI/dV = 1 uS. Read through the wiring as written
    (dividers, preamp sensitivity, which outputs);
  - the iPS (simulated/mips.py): the field ramps at the ramp rate set, and reports HOLD when there;
  - the AWG (simulated/awg.py): takes the pulses as the real one does (the waveform files are built, then dropped);
  - the fridge (SimulatedFridge below): a toy. T_mc relaxes towards the setpoint with a 30 s time constant, and
    is read every 5 s, as DECS does.

Kept apart from the real lab: the data goes into its own database, FOLDER/simulated.db (the system's temporary
folder; database_path is not used), with its log files next to it; every run's metadata says simulated = True;
every log line starts with [SIMULATED]. The wiring last confirmed (the re-cabling check, config/wiring_state.py)
is kept in FOLDER too, so a simulated run can never mark the real cabling as checked.

Fast: the modules that wait (FAST_MODULES) get the simulated clock instead of the `time` module while the run
lasts: a wait moves that clock on at once. The simulated instruments and the fridge run on the same clock, so
a magnet ramp or the fridge's approach to a setpoint takes the simulated time it would take in the lab.
"""

import importlib
import logging
import math
import os
import tempfile
import time as _time
from collections import deque

import numpy as np
from qcodes.station import Station

from simulated.awg import FakeAWG
from simulated.mfli import R_DEVICE, FakeMFLI
from simulated.mips import FakeGRPZ, FakeMiPS

# (LAB_SCRIPTS_SIMULATED_DIR: another folder, e.g. for the tests, which run main.py --simulate in a process of its own)
FOLDER = os.environ.get("LAB_SCRIPTS_SIMULATED_DIR") or os.path.join(tempfile.gettempdir(), "lab_scripts_fridge_simulated")

# The modules whose waits are skipped in a fast simulation (each has `import time` and waits with time.sleep)
FAST_MODULES = ("engine.sweep", "instruments.mfli", "instruments.mips",
                "instruments.temperature", "instruments.awg5204", "core.reconnect", "core.fridge")


# ---------------------------------------------------------------- the clock

class SimClock:
    """The time in a simulated run. Fast: a sleep takes no real time, and moves this clock on (only sleeps move
    it). Real time: the real clock. Stands in for the `time` module (sleep, monotonic, perf_counter, time)."""

    def __init__(self, fast: bool):
        self.fast = fast
        self._elapsed = 0.0                    # s of simulated time (fast)
        self._unix_start = _time.time()

    def sleep(self, seconds: float) -> None:
        if self.fast:
            self._elapsed += max(0.0, float(seconds))
        else:
            _time.sleep(seconds)

    def monotonic(self) -> float:
        return self._elapsed if self.fast else _time.monotonic()

    def perf_counter(self) -> float:
        return self.monotonic()

    def time(self) -> float:
        return self._unix_start + self._elapsed if self.fast else _time.time()

    @property
    def t(self) -> float:
        """(How the simulated iPS reads its clock.)"""
        return self.monotonic()

    def __getattr__(self, name):
        return getattr(_time, name)            # anything else (e.g. strftime): the real time module's


# ---------------------------------------------------------------- the MFLI

class _Node:
    """One instrument setting: node() reads it, node(value) sets it (and it is remembered)."""

    def __init__(self, value=0):
        self._value = value

    def __call__(self, value=None):
        if value is None:
            return self._value
        self._value = value


class _Settings:
    """A group of settings (e.g. sigins[0]): any setting asked for exists, starting at its default (0 unless given)."""

    def __init__(self, **defaults):
        self._nodes = {name: _Node(value) for name, value in defaults.items()}

    def __getattr__(self, name):
        if name.startswith("_"):
            raise AttributeError(name)
        return self._nodes.setdefault(name, _Node())


class _Session:
    def sync(self) -> None:
        pass


class SimulatedDemod(_Settings):
    """A demodulator of the SimulatedMFLI: its settings, and samples of the resistor's current, worked out from what
    the outputs are doing now (as the real one would measure it). A resistor has no harmonics: demodulators 1 to 3
    read it only at harmonic 1 on oscillator 0 (each starts on its own oscillator); otherwise 0."""

    def __init__(self, mfli: "SimulatedMFLI", index: int = 0):
        super().__init__(adcselect="sigin0", oscselect=index, harmonic=1, timeconstant=0.01, order=4, rate=2000,
                         enable=1 if index == 0 else 0, phaseshift=0.0)
        self._mfli, self._index = mfli, index

    def sample(self) -> dict:
        mfli = self._mfli
        if self._index and not (int(self.oscselect()) == 0 and int(self.harmonic()) == 1):
            return {"x": np.array([0.0]), "y": np.array([0.0]), "phase": np.array([0.0])}
        on_sigin = str(self.adcselect()).lower().startswith("sigin")
        per_amp = mfli.amp_sensitivity if on_sigin else 1.0      # sigin reads the preamp's volts; currin reads amps
        if float(mfli.oscs[0].freq()) == 0.0:                     # DC: the current shows up in Y
            x, y = 0.0, (mfli.device_dc() / R_DEVICE) / per_amp
        else:                                                     # lock-in: the excitation's current, RMS, in X
            sigout = mfli.sigouts[0]
            excitation = (sigout.amplitudes[0].value() / mfli.divider
                          if sigout.on() and sigout.enables[0].value() else 0.0)      # V peak at the device
            x, y = (excitation / R_DEVICE / np.sqrt(2)) / per_amp, 0.0
        route = mfli.route
        aux_in_1 = mfli.auxouts[route[1]].value() if route[0] == "aux_add" else 0.0   # cabled into Aux In 1
        return {"x": np.array([x]), "y": np.array([y]), "phase": np.array([0.0]), "auxin0": np.array([aux_in_1])}


class SimulatedMFLI(FakeMFLI):
    """The tests' simulated MFLI (simulated/mfli.py), cabled as `wiring` says, with every other node a run uses."""
    name = "mfli"

    def __init__(self, wiring):
        sd = wiring.V_sd
        route = {"sigout": ("sigout",),
                 "aux": ("aux", sd.aux_index, wiring.divider("V_sd")),
                 "aux_add": ("aux_add", sd.aux_index)}[sd.kind]
        super().__init__(cfg=None, divider=wiring.divider("V_ac"), route=route, add_gated=True,
                         gate_aux=wiring.V_g.aux_index if wiring.V_g is not None else 0,
                         amp_sensitivity=wiring.amp_sensitivity)
        self.demods = [SimulatedDemod(self, index) for index in range(4)]
        self.oscs = [_Settings(freq=0.0)]
        self.sigins = [_Settings(float=0, on=0, range=1.0, scaling=1.0)]
        self.currins = [_Settings(float=0, on=0, range=1e-6, scaling=1.0)]
        self.session = _Session()
        for output in (*self.sigouts, *self.auxouts):
            output.history = deque(maxlen=1000)       # (the tests keep every value; a long run would fill the memory)
        self._wiring = wiring.describe()

    def _log(self, command, value) -> None:
        pass                                          # (the tests' list of every command: not kept, as above)

    def snapshot(self, update=True) -> dict:
        return {"simulated": True, "device": f"a {R_DEVICE / 1e6:g} MOhm resistor", "wiring": self._wiring}


# ---------------------------------------------------------------- the iPS and the AWG

class SimulatedMiPS(FakeMiPS):
    name = "mips"

    def __init__(self, clock: SimClock):
        super().__init__(FakeGRPZ(clock=clock))

    def snapshot(self, update=True) -> dict:
        return {"simulated": True, "field_z": self.GRPZ.field()}


class SimulatedAWG(FakeAWG):
    name = "awg"

    def sendWFMXFile(self, data, filename, path) -> None:
        self.record("send", filename)                 # (the file itself is not kept: a long sweep would fill the memory)

    def snapshot(self, update=True) -> dict:
        return {"simulated": True}


# ---------------------------------------------------------------- the fridge

class SimulatedFridge:
    """Stands in for core/fridge.py's Fridge. T_mc relaxes exponentially (TAU_S) towards the setpoint, or towards
    BASE_K + K_PER_W x the heater power, from wherever it was; it is read every READ_EVERY_S. A toy: real cooling is
    slower than warming, and slower at low temperature."""
    BASE_K = 0.012
    TAU_S = 30.0
    READ_EVERY_S = 5.0
    K_PER_W = 2000.0                                  # (100 uW -> 0.2 K above base)

    def __init__(self, clock: SimClock):
        self.clock = clock
        self._start = clock.time()
        self._from = self._to = self.BASE_K           # K: where it was at _since, where it is going
        self._since = self._start

    def _at(self, when: float) -> float:
        if when <= self._since:
            return self._from
        return self._to + (self._from - self._to) * math.exp(-(when - self._since) / self.TAU_S)

    def _aim(self, target: float) -> None:
        now = self.clock.time()
        self._from, self._to, self._since = self._at(now), float(target), now

    OTHERS = {"T_still": 0.8, "T_cp": 0.1, "T_pt2": 3.5, "T_pt1": 45.0}    # K: the other stages, fixed

    def fresh(self, name: str):
        """(K, unix time) of the latest reading, as core/fridge.py's."""
        now = self.clock.time()
        read_at = self._start + math.floor((now - self._start) / self.READ_EVERY_S) * self.READ_EVERY_S
        if name != "T_mc":
            return (self.OTHERS[name], read_at) if name in self.OTHERS else None
        return self._at(read_at), read_at

    def read_also(self, names) -> None:
        """As core/fridge.py's (the other stages are always there)."""

    def metadata(self) -> dict:
        return {"fridge_T_mc_start": self.fresh("T_mc")[0], "decs_version": "simulated"}

    def status(self) -> str:
        return (f"SIMULATED, T_mc {self.fresh('T_mc')[0] * 1e3:.4g} mK (a toy: relaxes to each setpoint with a "
                f"{self.TAU_S:g} s time constant)")

    def set_problem(self):
        return None

    def set(self, name: str, value: float) -> float:
        if name == "T_mc":
            self._aim(value)
        elif name == "P_mc":
            self._aim(self.BASE_K + self.K_PER_W * float(value))
        else:
            raise ValueError(f"The simulated fridge can't set {name!r}.")
        return float(value)

    def heater_off(self) -> None:
        self._aim(self.BASE_K)

    def close(self) -> None:
        pass


# ---------------------------------------------------------------- the lab

class SimulatedLab:
    """Everything a simulated run of main.py uses instead of the real lab (engine/run.py):

        with SimulatedLab(real_time=False) as lab:      # fast: the waits skipped while inside
            lab.database_path                           # where the data goes
            station = lab.station(["mfli", "mips"], wiring)
            lab.awg()                                   # the simulated AWG (the same one every time)
            lab.fridge()                                # the simulated fridge
    """

    def __init__(self, real_time: bool = False, folder: str | None = None):
        self.fast = not real_time
        self.folder = folder or FOLDER
        self.database_path = os.path.join(self.folder, "simulated.db")
        self.clock = SimClock(fast=self.fast)
        self._awg = None
        self._fridge = None
        self._saved_state_dir = None
        self._saved_time = {}

    def __enter__(self) -> "SimulatedLab":
        os.makedirs(self.folder, exist_ok=True)
        self._saved_state_dir = os.environ.get("LAB_SCRIPTS_STATE_DIR")
        os.environ["LAB_SCRIPTS_STATE_DIR"] = self.folder      # the simulated wiring record (config/wiring_state.py)
        if self.fast:
            for name in FAST_MODULES:
                module = importlib.import_module(name)
                if not hasattr(module, "time"):
                    raise RuntimeError(f"{name} has no `time` to replace: update FAST_MODULES in simulated/lab.py.")
                self._saved_time[name] = module.time
                module.time = self.clock
        return self

    def __exit__(self, *exc) -> None:
        for name, original in self._saved_time.items():
            importlib.import_module(name).time = original
        self._saved_time = {}
        if self._saved_state_dir is None:
            os.environ.pop("LAB_SCRIPTS_STATE_DIR", None)
        else:
            os.environ["LAB_SCRIPTS_STATE_DIR"] = self._saved_state_dir

    def describe(self) -> str:
        """For the log and the confirmation screen."""
        pace = ("fast: every wait is skipped (python main.py --simulate --real-time keeps them)" if self.fast else
                "in real time: every wait is kept")
        return ("=" * 30 + " SIMULATED RUN " + "=" * 30 + "\n"
                f"  No instrument is connected: simulated ones (the device is a {R_DEVICE / 1e6:g} MOhm resistor), {pace}.\n"
                f"  Data: {self.database_path} (not database_path), with simulated = True in each run's metadata.")

    def station(self, required, wiring) -> Station:
        """A station with the simulated instruments in `required` (as core/setup_station.initialise_station)."""
        station = Station()
        for name in required:
            if name == "mfli":
                instrument = SimulatedMFLI(wiring)
            elif name == "mips":
                instrument = SimulatedMiPS(self.clock)
            elif name == "awg":
                instrument = self.awg()
            else:
                raise RuntimeError(f"There is no simulated {name}.")
            station.add_component(instrument, name)
            logging.info(f"Connected: {name} (simulated)")
        return station

    def awg(self) -> SimulatedAWG:
        if self._awg is None:
            self._awg = SimulatedAWG()
        return self._awg

    def fridge(self) -> SimulatedFridge:
        if self._fridge is None:
            self._fridge = SimulatedFridge(self.clock)
            logging.info("Connected: the fridge (simulated)")
        return self._fridge
