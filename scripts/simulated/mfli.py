"""
A simulated MFLI (no instrument needed), for the tests; python main.py --simulate uses it too (simulated/lab.py).
It behaves like a resistor R_DEVICE behind the
configured divider, and logs every output command in mfli.events together with what the DEVICE then sees,
so tests can check the safety rules (check_rules below) and compare two pieces of code command by command.
It only has the parts of the zhinst MFLI that this project uses.
"""
import math

import numpy as np

R_DEVICE = 1e6  # ohms


class FakeNode:
    def __init__(self, mfli, label, value=0.0):
        self.mfli, self.label, self._v = mfli, label, value
        self.was_set = False
    def value(self, v=None):
        if v is None:
            return self._v
        self._v = v
        self.was_set = True
        self.mfli._log(self.label, v)


class FakeOutput:
    def __init__(self, name, mfli=None):
        self.name = name
        self.mfli = mfli
        self._offset = 0.0
        self._on = False
        self._add = False
        self._scale = 1.0
        self._preoffset = 0.0
        self._demod_value = 0.0        # what an auxout outputs while in demodulator mode
        self.history = []          # every offset value sent, to check ramp step sizes
        self.enables = [FakeNode(mfli, f"{name}.enables[{i}]", False) for i in range(4)]
        self.amplitudes = [FakeNode(mfli, f"{name}.amplitudes[{i}]", 0.0) for i in range(4)]
        self.fail_offset_when = None   # callable(v) -> True to raise a comms error on that set
        self._outputselect = -1        # auxouts: -1 = manual; 0..3 = demodulator X/Y/R/Theta (LabOne's start-up default)
    def outputselect(self, v=None):
        if v is None:
            return self._outputselect
        self._outputselect = -1 if v == "manual" else v
        if self.mfli: self.mfli._log(f"{self.name}.outputselect", v)
    def value(self):
        """auxouts/n/value: the voltage actually on the output."""
        return self._offset + self._preoffset * self._scale if self._outputselect == -1 else self._demod_value
    def scale(self, v=None):
        if v is None:
            return self._scale
        self._scale = float(v)
        if self.mfli: self.mfli._log(f"{self.name}.scale", v)
    def preoffset(self, v=None):
        if v is None:
            return self._preoffset
        self._preoffset = float(v)
    def add(self, v=None):
        if v is None:
            return self._add
        self._add = bool(v)
        if self.mfli: self.mfli._log(f"{self.name}.add", bool(v))
    # Other sigout settings (diff, 50 ohm, range): just remembered
    def diff(self, v=None): return self.__dict__.setdefault("_diff", False) if v is None else self.__dict__.__setitem__("_diff", v)
    def imp50(self, v=None): return self.__dict__.setdefault("_imp50", False) if v is None else self.__dict__.__setitem__("_imp50", v)
    def range(self, v=None): return self.__dict__.setdefault("_range", 10.0) if v is None else self.__dict__.__setitem__("_range", v)
    def offset(self, v=None):
        if v is None:
            return self._offset
        if self.fail_offset_when is not None and self.fail_offset_when(float(v)):
            raise ConnectionError(f"simulated comms error setting {self.name} offset to {v}")
        self._offset = float(v)
        self.history.append(self._offset)
        if self.mfli: self.mfli._log(f"{self.name}.offset", float(v))
    def on(self, v=None):
        if v is None:
            return self._on
        self._on = bool(v)
        if self.mfli: self.mfli._log(f"{self.name}.on", bool(v))


class FakeOscillator:
    """The oscillator's frequency (a lock-in frequency axis sets it: logged like every other command)."""
    def __init__(self, mfli, frequency):
        self.mfli, self._frequency = mfli, frequency
    def freq(self, v=None):
        if v is None:
            return self._frequency
        self._frequency = float(v)
        self.mfli._log("oscs0.freq", float(v))


class FakeDemod:
    """sigin voltage from a resistor: AC -> R from the excitation, DC -> Y from the DC at the device. The excitation:
    the amplitude set on the sigout (/ the divider), once one has been set (the settings applied, or a lock-in
    amplitude axis); before that, the settings' own (for the tests that don't apply the settings).
    Demodulators 1 to 3 (index): a resistor has no harmonics, so one reads what demodulator 0 reads only at harmonic
    1, on oscillator 0 and the same input; otherwise 0. Each starts as a forgetful setup would find it (its own
    oscillator, another input), so a reading that doesn't set them reads wrong. Every setting is logged as
    demods<index>.<node>."""
    def __init__(self, mfli, cfg, index=0):
        self.mfli, self.cfg, self.index = mfli, cfg, index
        self._filter = {"timeconstant": None, "order": None, "adcselect": "auxin0" if index else None,
                        "oscselect": index, "harmonic": 1, "sinc": None, "rate": None, "trigger": None,
                        "enable": index == 0, "phaseshift": 0.0}
    def _set(self, node, v):
        if v is None:
            return self._filter[node]
        self._filter[node] = v
        self.mfli._log(f"demods{self.index}.{node}", v)
    def adcselect(self, v=None):
        return self._set("adcselect", v)
    def oscselect(self, v=None):
        return self._set("oscselect", v)
    def harmonic(self, v=None):
        return self._set("harmonic", v)
    def sinc(self, v=None):
        return self._set("sinc", v)
    def rate(self, v=None):
        return self._set("rate", v)
    def trigger(self, v=None):
        return self._set("trigger", v)
    def enable(self, v=None):
        return self._set("enable", v)
    def phaseshift(self, v=None):
        return self._set("phaseshift", v)
    def timeconstant(self, v=None):
        """The filter (a lock-in time constant or order axis sets it): logged like every other command. (It doesn't
        change what this simulated demodulator reads: a resistor's signal doesn't change.)"""
        return self._set("timeconstant", v)
    def order(self, v=None):
        return self._set("order", v)
    def sample(self):
        if self.index:
            first = self.mfli.demods[0]
            if not self._filter["enable"]:
                raise RuntimeError(f"demods{self.index}: not enabled, so no sample comes")
            same = (self._filter["harmonic"] == 1 and self._filter["oscselect"] == 0
                    and self._filter["adcselect"] == f"{self.cfg.demod.input_type}0")
            reading = first.sample() if same else {"x": np.array([0.0]), "y": np.array([0.0])}
            return {"x": reading["x"], "y": reading["y"], "phase": np.array([0.7])}
        sens = self.mfli.amp_sensitivity
        if self.cfg.oscillator.frequency == 0:
            i_dc = self.mfli.device_dc() / R_DEVICE
            x, y = 0.0, i_dc / sens                      # DC signal appears in Y (as on the real setup)
        else:
            set_on_sigout = self.mfli.sigouts[0].amplitudes[0]
            excitation = (set_on_sigout.value() / self.mfli.divider if set_on_sigout.was_set
                          else self.cfg.sigout.amplitude_device)
            i_rms = (excitation / R_DEVICE) / np.sqrt(2)
            x, y = i_rms / sens, 0.0
        route = self.mfli.route
        aux_in_1 = self.mfli.auxouts[route[1]].value() if route[0] == "aux_add" else 0.0   # cabled into Aux In 1
        return {"x": np.array([x]), "y": np.array([y]), "phase": np.array([0.7]), "auxin0": np.array([aux_in_1])}


class FakeDataServer:
    """The MFLI's data server, for streaming (instruments/mfli_stream.py): the nodes it gets and sets, and
    subscribe / poll / unsubscribe. poll() gives every sample since subscribing or the last poll, at the rate in
    force, on the clock instruments/mfli_stream.py waits on (so instant in the tests and in simulated runs), in the
    format that module expects. Demodulator n: its sample now (x, y), at its own rate (demods/n/rate). The aux
    inputs: auxin0 = Aux In 1 (an auxout added through it, as FakeDemod's auxin0 reads), auxin1 = 0.
    lose = (first, count): those samples of each subscription never come (a test's loss; lose_on: only on the nodes
    whose path contains it), and the chunk says so (time.dataloss, as the MFLI does). late = {part of a path: s}:
    those nodes start streaming that much after subscribing (float("inf"): never)."""
    CLOCKBASE = 60e6

    def __init__(self, mfli):
        self.mfli = mfli
        self.averaging = 0
        self.subscribed = {}           # path -> [when subscribed (s), samples delivered]
        self.lose, self.lose_on = None, None
        self.late = {}
        self.polls = 0

    @staticmethod
    def _now() -> float:
        import instruments.mfli_stream as stream
        return stream.time.monotonic()

    @staticmethod
    def _demod_number(path: str) -> int:
        return int(path.split("/demods/")[1].split("/")[0])

    def _demod_rate(self, number: int = 0) -> float:
        rate = self.mfli.demods[number].rate()
        if not rate:                   # (never set: the settings' rate, as the queue applies them)
            cfg = getattr(self.mfli, "cfg", None)
            rate = cfg.demod.rate if cfg is not None else 1000.0
        return float(rate)

    def _rate(self, path: str) -> float:
        from instruments.mfli_stream import aux_rate
        return self._demod_rate(self._demod_number(path)) if "/demods/" in path else aux_rate(self.averaging)

    def getDouble(self, path):
        if path.endswith("/clockbase"):
            return self.CLOCKBASE
        if "/demods/" in path and path.endswith("/rate"):
            return self._demod_rate(self._demod_number(path))
        raise KeyError(path)

    def setDouble(self, path, value):
        if not ("/demods/" in path and path.endswith("/rate")):
            raise KeyError(path)
        self.mfli.demods[self._demod_number(path)].rate(float(value))

    def setInt(self, path, value):
        if not path.endswith("/auxins/0/averaging"):
            raise KeyError(path)
        self.averaging = int(value)

    def sync(self):
        pass

    def subscribe(self, path):
        late = sum(s for part, s in self.late.items() if part in path)
        self.subscribed[path] = [self._now() + late, 0]

    def unsubscribe(self, path):
        self.subscribed.pop(path, None)

    def poll(self, recording_time, timeout_ms, flags=0, flat=False):
        self.polls += 1
        data = {}
        for path, (since, delivered) in self.subscribed.items():
            rate = self._rate(path)
            if not math.isfinite(since):      # (a node that never streams: nothing in the poll)
                continue
            total = max(delivered, int((self._now() - since) * rate))
            index = np.arange(delivered, total)
            self.subscribed[path][1] = total
            lost = np.zeros(index.size, dtype=bool)
            if self.lose is not None and (self.lose_on is None or self.lose_on in path):
                lost = (index >= self.lose[0]) & (index < self.lose[0] + self.lose[1])
            index = index[~lost]
            stamps = (int(since * self.CLOCKBASE) + np.rint(index * self.CLOCKBASE / rate)).astype(np.uint64)
            chunk = {"timestamp": stamps, "time": {"dataloss": int(lost.any()), "blockloss": 0}}
            if "/demods/" in path:
                sample = self.mfli.demods[self._demod_number(path)].sample()
                chunk.update(x=np.full(index.size, float(sample["x"][0])), y=np.full(index.size, float(sample["y"][0])))
            else:
                route = self.mfli.route
                aux_in_1 = self.mfli.auxouts[route[1]].value() if route[0] == "aux_add" else 0.0
                chunk.update(auxin0=np.full(index.size, float(aux_in_1)), auxin1=np.zeros(index.size))
            data[path] = chunk
        return data


class FakeSession:
    def __init__(self, daq_server):
        self.daq_server = daq_server

    def sync(self):
        pass


class FakeMFLI:
    """
    route: how the DC reaches the device
      ("sigout",)                  sigout offset / divider (wiring "standard")
      ("aux", i, aux_divider)      aux i / aux_divider, plus any sigout DC through the AC path ("aux_dc_external")
      ("aux_add", i)               (sigout offset + aux i if 'add') / divider ("aux_dc_add")
    add_gated: for "aux_add", whether the added DC is cut when the sigout is OFF (unknown on the real MFLI,
               so tests run both ways)
    gate_aux: which auxout is the gate (for the event log)
    """
    def __init__(self, cfg, divider=None, route=("sigout",), add_gated=True, gate_aux=0, amp_sensitivity=None):
        self.cfg = cfg
        self.amp_sensitivity = amp_sensitivity or 1e-7                # A/V, as in my_setup/device.py
        self.divider = divider if divider is not None else 1000.0      # the 'standard' wiring's sigout divider
        self.route, self.add_gated, self.gate_aux = route, add_gated, gate_aux
        self.events = []   # (command, value, sigout offset, device_dc_V, ac_at_device, gate_V)
        self.sigouts = [FakeOutput("sigout0", self)]
        self.auxouts = [FakeOutput(f"auxout{i}", self) for i in range(4)]
        self.oscs = [FakeOscillator(self, cfg.oscillator.frequency if cfg is not None else 0.0)]
        self.demods = [FakeDemod(self, cfg, index) for index in range(4)]
        self.serial = "dev0000"
        self.session = FakeSession(FakeDataServer(self))      # (streaming: instruments/mfli_stream.py)

    def device_dc(self):
        s = self.sigouts[0]
        sig_dc = s._offset if s._on else 0.0
        kind = self.route[0]
        if kind == "sigout":
            return sig_dc / self.divider
        if kind == "aux":
            a = self.auxouts[self.route[1]]
            return a.value() / self.route[2] + sig_dc / self.divider
        a = self.auxouts[self.route[1]]
        added = a.value() if (s._add and (s._on or not self.add_gated)) else 0.0
        return (sig_dc + added) / self.divider

    def _log(self, command, value):
        if not hasattr(self, "sigouts") or not hasattr(self, "auxouts"):
            return
        s = self.sigouts[0]
        ac = s._on and bool(s.enables[0]._v)
        # (command, value, sigout offset after the command, DC at the device, AC reaching device?, gate V)
        self.events.append((command, value, s._offset, self.device_dc(), ac, self.auxouts[self.gate_aux]._offset))

def check_rules(mfli, gate_start, gate_end, bias_step_device, initial_device_dc=0.0, started_on=False,
                expect_gate_end=True):
    """Check the switching rules on mfli.events. Returns a list of violations (empty = all good)."""
    ev, problems = mfli.events, []
    on_events = [(i, e) for i, e in enumerate(ev) if e[0] == "sigout0.on"]
    # 1. master switch only changes state while the sigout offset is 0
    for i, e in on_events:
        if abs(e[2]) > 1e-4:
            problems.append(f"master switched {'ON' if e[1] else 'OFF'} with the offset at {e[2]} V")
    # 2. DC at the device never jumps by more than one ramp step
    dc = np.array([initial_device_dc] + [e[3] for e in ev])
    if len(dc) > 1 and np.abs(np.diff(dc)).max() > bias_step_device + 1e-12:
        problems.append(f"device DC jumped by {np.abs(np.diff(dc)).max() * 1e3:.3f} mV (> {bias_step_device * 1e3} mV step)")
    # 3. gate outside the bias
    gate_sets = [i for i, e in enumerate(ev) if e[0] == "auxout0.offset"]
    first_on = next((i for i, e in on_events if e[1]), None)
    if not started_on:
        if first_on is None:
            problems.append("bias output never switched on")
        else:
            before = [ev[i][1] for i in gate_sets if i < first_on]
            if not before or abs(before[-1] - gate_start) > 1e-12:
                problems.append(f"gate was not at its start value {gate_start} V before the bias switched on")
    last_off = max((i for i, e in on_events if not e[1]), default=None)
    if expect_gate_end:
        if last_off is None:
            problems.append("bias output never switched off")
        else:
            after = [i for i in gate_sets if i > last_off]
            if not after or abs(ev[after[-1]][1] - gate_end) > 1e-12:
                problems.append(f"gate did not go to {gate_end} V after the bias was off")
    # 4. AC only while the master is on, and not reaching the device at the end
    for i, e in enumerate(ev):
        if e[0] == "sigout0.enables[0]" and e[1] and not mfli.sigouts[0]._on and not started_on:
            pass  # enabling with master off is harmless; what matters is what reaches the device
    if ev and ev[-1][4]:
        problems.append("AC still reaching the device at the end")
    if mfli.sigouts[0].enables[0]._v and not mfli.sigouts[0]._on and expect_gate_end:
        problems.append("AC enable left on (would reappear if the output is switched on in LabOne)")
    return problems
