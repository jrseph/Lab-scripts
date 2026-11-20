"""
A simulated Tektronix AWG5204 for the tests (no instrument needed), with the parts of the QCoDeS driver this
project uses. Every command is logged in awg.log as (what, value); with events=<a list> (e.g. a FakeMFLI's
events), each is also added there as ("awg: <what>", value), so a test sees one timeline of both instruments.
The real driver's makeWFMXFile builds the files, so what would be played can be decoded (test_awg5204.py).

    awg = FakeAWG(events=mfli.events, fail={"output off"})     # e.g. switching the output off raises
    awg = FakeAWG(fail_at={"load": 2})                         # the SECOND load raises (e.g. a change of pulse)

Like the real AWG (as its manual describes it, and as seen on the bench):
  - assigning a waveform applies its recommended sample rate, or 2.5 GSa/s if it has none
    (AWGControl:ARSettings on; auto_settings=False turns that off);
  - deleting a waveform from the list stops the AWG.
"""

from qcodes.instrument_drivers.tektronix.AWG70000A import TektronixAWG70000Base


class FakeChannel:
    def __init__(self, awg, number):
        self.awg, self.number = awg, number
        self.waveform, self.amplitude, self.res, self.off, self.on = None, 0.5, 16, 0.0, 0
        self.fgen = {}

    def resolution(self, v=None):
        if v is None:
            return self.res
        self.res = v
        self.awg.record("resolution", v)

    def setWaveform(self, name):
        if name not in self.awg.loaded:
            raise ValueError("No such waveform in the waveform list")
        self.waveform = name
        self.awg.record("setWaveform", name)
        if self.awg.auto_settings:
            self.awg.sr = self.awg.recommended.get(name, 2.5e9)

    def awg_amplitude(self, v=None):
        if v is None:
            return self.amplitude
        self.amplitude = v
        self.awg.record("awg_amplitude", v)

    def offset(self, v=None):
        if v is None:
            return self.off
        self.off = v

    def state(self, v=None):
        if v is None:
            return self.on
        self.awg.record("output on" if v else "output off", self.number)
        self.on = int(v)

    def _fgen(self, what):
        def parameter(v=None):
            if v is None:
                return self.fgen.get(what)
            self.fgen[what] = v
            self.awg.record(f"fgen_{what}", v)
        return parameter

    def __getattr__(self, name):          # fgen_type, fgen_frequency, fgen_amplitude, ...
        if name.startswith("fgen_"):
            return self._fgen(name[5:])
        raise AttributeError(name)


class FakeAWG:
    makeWFMXFile = staticmethod(TektronixAWG70000Base.makeWFMXFile)   # the real driver code builds the file

    def __init__(self, fail_send=False, events=None, fail=(), fail_at=None, auto_settings=True, mode="AWG"):
        self.log, self.files, self.loaded, self._timeout, self.fail_send = [], {}, set(), 10.0, fail_send
        self.events, self.fail, self.fail_at, self.calls = events, set(fail), dict(fail_at or {}), {}
        self.wfmxFileFolder = "\\Users\\test"
        self.submodules = {f"ch{n}": FakeChannel(self, n) for n in range(1, 5)}
        self.sr, self.running, self._mode = 2.5e9, False, mode
        self.auto_settings, self.recommended = auto_settings, {}     # {waveform: its recommended sample rate}

    def record(self, what, value=None):
        self.calls[what] = self.calls.get(what, 0) + 1
        if what in self.fail or self.fail_at.get(what) == self.calls[what]:
            raise ConnectionError(f"simulated: the AWG did not answer ({what})")
        self.log.append((what, value))
        if self.events is not None:
            self.events.append((f"awg: {what}", value))

    def mode(self, v=None):
        if v is None:
            return self._mode
        self._mode = v
        self.record("mode", v)

    def timeout(self, v=None):
        if v is None:
            return self._timeout
        self._timeout = v
        self.record("timeout", v)

    def sendWFMXFile(self, data, filename, path):
        if self.fail_send:
            raise TimeoutError("simulated VISA timeout")
        self.files[filename] = data
        self.record("send", filename)

    def wait_for_operation_to_complete(self):
        self.record("*OPC?")

    def ensure_folder(self, folder):
        self.record("folder", folder)

    def loadWFMXFile(self, filename, path):
        self.loaded.add(filename[:-5])
        self.record("load", filename)

    @property
    def waveformList(self):
        return sorted(self.loaded)

    def write(self, command):
        self.record("write", command)
        if command.startswith('WLISt:WAVeform:DELete "'):
            self.loaded.discard(command.split('"')[1])
            self.running = False                     # the manual: "If the RUN state of the AWG is ON, ... turned OFF"
        elif command.startswith('WLISt:WAVeform:SRATe "'):
            name, rate = command.split('"')[1], float(command.split(",")[-1])
            self.recommended[name] = rate

    def run_state(self):
        return "Running" if self.running else "Stopped"

    def sample_rate(self, v=None):
        if v is None:
            return self.sr
        self.sr = v
        self.record("sample_rate", v)

    def play(self, wait_for_running=True, timeout=10):
        self.record("play")
        self.running = True

    def stop(self):
        self.record("stop")
        self.running = False
