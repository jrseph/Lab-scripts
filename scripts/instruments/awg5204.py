"""
Tektronix AWG5204 (4 channels), on top of the QCoDeS driver for the AWG70000 / AWG5208 family.

    awg = AWG5204("awg", "USB0::0x0699::0x0503::B051276::INSTR")      # or through station_config.yaml
    result = upload_waveform(awg, channel=1, wave=volts, sample_rate=10e6)
    awg.ch1.state(1); awg.play()

ALL VOLTAGES HERE ARE INTO 50 OHM, as the AWG defines them. A high-impedance load (e.g. a gate at the end
of a line, or a scope set to 1 MOhm) sees up to TWICE these values. pulses/lines.py (open_end) accounts
for that when converting gate voltages to AWG voltages.

WHY A PROJECT CLASS, NOT THE QCODES DRIVER ALONE
  1. The QCoDeS driver only accepts the models 70001A/B, 70002A/B and 5208, and refuses an AWG5204 with
     "Unknown model type". The 5204 is the 5208 with 4 channels instead of 8, so this class tells the
     driver it is a 5208 and asks for 4 channels. The real model is kept in `awg.true_model`.
     (This replaces editing the driver in site-packages: an edit there is lost whenever qcodes is updated
     or a new environment is made, and doesn't travel to another PC.)
  2. The driver's 5208 limits allow 1.5 Vpp (5208s with the amplified option). This AWG's DC High BW
     output gives at most 0.75 Vpp, so the limit is set to that here.
  3. The driver's play() never times out (the elapsed time has the wrong sign); fixed here.

THE SAMPLE RATE IS CHECKED, NOT ASSUMED
  On the bench a waveform written for 10 MSa/s played at 2.5 GSa/s (the AWG's maximum and its reset value):
  250 x too fast. The AWG has a setting (AWGControl:ARSettings) that, when a waveform is assigned to a
  channel, "attempts to use the waveform's recommended settings (sample rate, amplitude, and offset)", and
  the files QCoDeS writes leave the recommended rate blank. So upload_waveform() writes our rate into the
  waveform itself (WLISt:WAVeform:SRATe), sets the clock AFTER assigning it, then READS BACK the sample rate
  and the channel amplitude, and refuses to go on if either isn't what was asked for.

MODE SWITCHES ARE SLOW
  Switching between AWG and function generator mode can take about a minute, and commands sent meanwhile
  queue behind it (and time out). set_mode() only switches if needed, then waits for the AWG to finish.
  Deleting a waveform from the list STOPS the AWG (WLISt:WAVeform:DELete: "If the RUN state of the AWG is
  ON, the state is turned OFF"), so nothing is deleted while a pulse plays.

HOW THE AWG SCALES A WAVEFORM (the "scaling quirk")
  A waveform file holds numbers from -1 to +1. The AWG plays +1 as +amplitude/2 and -1 as -amplitude/2,
  where amplitude is the channel's peak-to-peak setting (awg.chN.awg_amplitude) WHEN IT PLAYS. The
  driver converts volts to that -1..+1 scale using an amplitude you give it, so the output is only right
  if that number equals the channel's setting. upload_waveform() sets both from the same value, so they
  can't disagree: always use it rather than makeWFMXFile + awg_amplitude by hand.
"""

import logging
import time
from dataclasses import dataclass

import numpy as np
from qcodes import validators as vals
from qcodes.instrument_drivers.tektronix.AWG70000A import TektronixAWG70000Base

from core.utils import si

CHANNELS = 4
MAX_VPP = 0.75       # V peak-to-peak into 50 ohm: the DC High BW output's maximum
MIN_VPP = 0.25       # V peak-to-peak: the smallest channel amplitude the QCoDeS driver accepts
MIN_SAMPLES = 2400   # the smallest waveform the AWG accepts (the driver refuses shorter ones)
RESOLUTION = 14      # bits: 14 leaves room for 2 markers per channel (16 bits would leave none)
MIN_SAMPLE_RATE = 1.49e3    # Sa/s: the QCoDeS driver's range for this family. (The AWG itself may go
MAX_SAMPLE_RATE = 2.5e9     # higher with its sample-rate option, but the driver refuses it.)
MODE_SWITCH_TIMEOUT = 180.0  # s allowed for a switch between AWG and function generator mode (seen: ~1 minute)
UPLOAD_TIMEOUT = 300.0      # s allowed for sending and loading one waveform (usually seconds; slower near a mode switch)
RUNNING = ("Running", "Waiting for trigger")    # the run states (AWGControl:RSTate?) in which it is playing


def as_5208(idn: dict) -> dict:
    """The *IDN? answer with an AWG5204 reported as an AWG5208, so the QCoDeS driver accepts it."""
    idn = dict(idn)
    if str(idn.get("model", "")).upper() == "AWG5204":
        idn["model"] = "AWG5208"
    return idn


class AWG5204(TektronixAWG70000Base):
    """
    Tektronix AWG5204. See the module docstring. Voltages are into 50 ohm.

    wfmx_folder: folder on the AWG's C: drive for uploaded waveform files, with a leading backslash.
    """

    def __init__(self, name: str, address: str,
                 wfmx_folder: str = "\\Users\\tek_local_admin\\Documents\\WFMX_files", **kwargs):
        super().__init__(name, address, num_channels=CHANNELS, **kwargs)   # asks *IDN? through get_idn() below
        self.wfmxFileFolder = wfmx_folder
        self._folders_checked = set()

        for n in range(1, CHANNELS + 1):
            channel = self.submodules[f"ch{n}"]
            # Into 50 ohm. DC High BW output: 0.25 (driver minimum) to 0.75 Vpp
            channel.awg_amplitude.vals = vals.Numbers(MIN_VPP, MAX_VPP)
            # Function generator mode, into 50 ohm. (AC Direct allows less, ~0.36 Vpp: the AWG limits it itself)
            channel.fgen_amplitude.vals = vals.Numbers(0.0, MAX_VPP)

    def get_idn(self) -> dict:
        idn = super().get_idn()
        if getattr(self, "true_model", None) is None:
            self.true_model = idn.get("model")        # e.g. "AWG5204"
        return as_5208(idn)

    def play(self, wait_for_running: bool = True, timeout: float = 10) -> None:
        """Start the AWG (the front-panel play button). Waits until it runs or waits for a trigger."""
        self.write("AWGControl:RUN")
        if not wait_for_running:
            return
        start = time.perf_counter()
        while self.run_state() not in RUNNING:
            if time.perf_counter() - start > timeout:
                raise RuntimeError(f"The AWG did not start playing within {timeout} s. Is a waveform assigned, "
                                   f"and is it valid?")
            time.sleep(0.1)

    def output_path(self, channel: int) -> str:
        """The channel's AWG-mode output path, as the AWG reports it (e.g. DCHB = DC High BW).
        NOT IN THE QCODES DRIVER, AND NOT YET CHECKED ON THIS AWG: the command is from the AWG5200 manual."""
        return self.ask(f"OUTPut{channel}:PATH?").strip()

    def ensure_folder(self, folder: str) -> None:
        """
        Create the waveform folder on the AWG's C: drive if it doesn't exist yet. Only ever the folder given
        (wfmx_folder in station_config.yaml), checked once per session. Its parent folder must exist.
        MMEMory:MDIRectory is the command of the AWG5000/7000/70000 families: CHECK ON THE AWG5204.
        """
        if folder in self._folders_checked:
            return
        self.write(f'MMEMory:MDIRectory "C:{folder}"')
        code = self.ask("SYSTem:ERRor:CODE?").strip()     # also clears it: an error usually means it already exists
        if code in ("0", "+0"):
            logging.info(f"AWG: created the folder C:{folder}")
        else:
            logging.debug(f"AWG: folder C:{folder} not created (error code {code}): it probably exists already")
        self._folders_checked.add(folder)

    def options(self) -> str:
        """The installed options (*OPT?), e.g. to see whether the DC High Volt output is present."""
        return self.ask("*OPT?").strip()

    def auto_settings(self) -> str:
        """AWGControl:ARSettings?: whether assigning a waveform applies its recommended settings (sample rate,
        amplitude, offset). Read only, for the log: the read-backs in assign_waveform() catch its effects."""
        return self.ask("AWGControl:ARSettings?").strip()

    def waveform_sample_rate(self, name: str) -> float:
        """The recommended sample rate stored with a waveform in the list (WLISt:WAVeform:SRATe?)."""
        return float(self.ask(f'WLISt:WAVeform:SRATe? "{name}"'))


def set_mode(awg, mode: str, timeout: float = MODE_SWITCH_TIMEOUT) -> None:
    """
    Put the AWG in "AWG" or "FGEN" mode. Nothing is sent if it is already there. A switch can take about a
    minute: this waits (*OPC?, up to `timeout` s) until the AWG has finished, then checks the mode it reports.
    """
    if str(awg.mode()).strip().upper() == mode:
        return
    label = "function generator" if mode == "FGEN" else "AWG"
    logging.info(f"Switching the AWG to {label} mode (this can take up to a minute)...")
    old_timeout = awg.timeout()
    awg.timeout(timeout)
    t0 = time.perf_counter()
    try:
        awg.mode(mode)
        awg.wait_for_operation_to_complete()       # *OPC?: answers once the switch has finished
    finally:
        awg.timeout(old_timeout)
    now = str(awg.mode()).strip().upper()
    if now != mode:
        raise RuntimeError(f"The AWG was asked to switch to {label} mode but reports '{now}'. Check its screen.")
    logging.info(f"AWG in {label} mode after {time.perf_counter() - t0:.0f} s")


def assign_waveform(awg, channel: int, name: str, sample_rate: float, amplitude: float) -> None:
    """
    Assign a waveform from the list to a channel, at this sample rate and channel amplitude (Vpp), then read
    both back: raises if the AWG isn't playing what was asked for (see "THE SAMPLE RATE IS CHECKED").
    The clock is set AFTER the assignment, which may apply the waveform's own recommended rate.
    """
    ch = awg.submodules[f"ch{channel}"]
    ch.resolution(RESOLUTION)
    ch.setWaveform(name)
    if not _same(awg.sample_rate(), sample_rate):
        awg.sample_rate(sample_rate)
    ch.awg_amplitude(amplitude)                     # the SAME amplitude the file was scaled with
    check_playing_as_asked(awg, channel, sample_rate, amplitude)


RATE_TOLERANCE = 1e-4          # relative: the sample rate read back must agree this well
AMPLITUDE_TOLERANCE = 5e-3     # relative: the channel amplitude (the AWG may round it a little)


def check_playing_as_asked(awg, channel: int, sample_rate: float, amplitude: float) -> None:
    """Raise unless the AWG reports this sample rate and this channel amplitude (e.g. after assigning a waveform)."""
    actual_rate = float(awg.sample_rate())
    actual_amplitude = float(awg.submodules[f"ch{channel}"].awg_amplitude())
    wrong = []
    if not _same(actual_rate, sample_rate, RATE_TOLERANCE):
        wrong.append(f"its sample rate is {si(actual_rate, 'Sa/s')}, not the {si(sample_rate, 'Sa/s')} asked for "
                     f"(every time in the waveform would be {sample_rate / actual_rate:.4g} x as long as written)")
    if not _same(actual_amplitude, amplitude, AMPLITUDE_TOLERANCE):
        wrong.append(f"channel {channel}'s amplitude is {actual_amplitude:.4g} Vpp, not the {amplitude:.4g} Vpp the "
                     f"waveform was scaled for")
    if wrong:
        raise RuntimeError("The AWG is not set as asked: " + "; ".join(wrong) + ". (AWGControl:ARSettings, which "
                           "applies a waveform's own settings when it is assigned, may be the cause: see "
                           "instruments/awg5204.py.)")


def _same(a, b, rel: float = RATE_TOLERANCE) -> bool:
    return a is not None and abs(float(a) - float(b)) <= rel * abs(float(b))


def outputs_on(awg) -> list[int]:
    """The channels whose output is on."""
    return [n for n in range(1, CHANNELS + 1) if int(awg.submodules[f"ch{n}"].state()) != 0]


def switch_outputs_off(awg, channels) -> None:
    """Switch these channels' outputs off, then stop the AWG (e.g. before touching any cable)."""
    for n in channels:
        awg.submodules[f"ch{n}"].state(0)
    awg.stop()


@dataclass
class Uploaded:
    """What upload_waveform() did."""
    name: str               # the waveform's name in the AWG's waveform list
    channel: int
    amplitude_vpp: float    # the channel amplitude set, V peak-to-peak into 50 ohm
    samples: int
    sample_rate: float      # Sa/s
    send_s: float           # seconds to send the file
    load_s: float           # seconds for the AWG to load it into its waveform list

    @property
    def duration(self) -> float:
        """Length of one period of the waveform, in seconds."""
        return self.samples / self.sample_rate


def choose_amplitude(wave: np.ndarray) -> float:
    """
    The channel amplitude (Vpp into 50 ohm) for a waveform: just enough to hold it, so the AWG's
    resolution is used as well as possible, and never below MIN_VPP. Raises if it is above MAX_VPP.
    """
    peak = float(np.max(np.abs(wave)))
    needed = 2 * peak
    if needed > MAX_VPP:
        raise ValueError(f"The waveform reaches {peak:.4g} V, which needs {needed:.4g} Vpp from the AWG, more than "
                         f"its {MAX_VPP:g} Vpp (into 50 ohm). Make the waveform smaller.")
    return max(needed, MIN_VPP)


def upload_waveform(awg, channel: int, wave, sample_rate: float, *, marker1=None, marker2=None,
                    name: str = "lab_waveform", amplitude: float | None = None,
                    timeout: float = UPLOAD_TIMEOUT) -> Uploaded:
    """
    Send one waveform to the AWG and assign it to a channel, with the channel amplitude and the file's
    scaling set from the SAME value (see the module docstring), then check the sample rate and amplitude.

    wave:          volts AT THE AWG OUTPUT, INTO 50 OHM, one period (played in a loop in continuous mode)
    sample_rate:   Sa/s. The AWG has ONE sample rate for all channels.
    marker1/2:     optional arrays of 0/1, the same length as wave (e.g. to trigger the lock-in)
    amplitude:     channel amplitude in Vpp; default: just enough for the waveform (choose_amplitude)
    timeout:       seconds allowed for sending and loading (large waveforms take a while)

    Does NOT start the AWG and does NOT switch outputs on or off: that is up to the caller. (Changing the
    amplitude of an output that is on changes what it is playing at that moment.) A waveform already in the
    AWG's list under the same name is replaced, which stops the AWG if it is running.
    """
    wave = np.asarray(wave, dtype=float)
    if amplitude is None:
        amplitude = choose_amplitude(wave)
    markers = _checked(wave, marker1, marker2, amplitude)       # every refusal before anything is sent

    set_mode(awg, "AWG")
    n, send_s, load_s = load_waveform(awg, wave, marker1=markers[0], marker2=markers[1], name=name,
                                      amplitude=amplitude, sample_rate=sample_rate, timeout=timeout)
    assign_waveform(awg, channel, name, sample_rate, amplitude)
    ch = awg.submodules[f"ch{channel}"]
    offset = ch.offset()
    if abs(offset) > 1e-6:
        logging.warning(f"AWG channel {channel} has a DC offset of {offset:g} V (into 50 ohm), added to the waveform. "
                        f"Through a bias tee it doesn't arrive, but changing it, or switching the output, puts a "
                        f"step on whatever is connected.")
    logging.info(f"AWG channel {channel}: '{name}', {n} samples at {si(sample_rate, 'Sa/s')}, {amplitude:.4g} Vpp "
                 f"(sent in {send_s:.1f} s, loaded in {load_s:.1f} s)")
    return Uploaded(name=name, channel=channel, amplitude_vpp=amplitude, samples=n, sample_rate=sample_rate,
                    send_s=send_s, load_s=load_s)


def load_waveform(awg, wave, *, marker1=None, marker2=None, name: str, amplitude: float,
                  sample_rate: float | None = None, timeout: float = UPLOAD_TIMEOUT) -> tuple[int, float, float]:
    """
    Send a waveform file, scaled for a channel amplitude of `amplitude` Vpp, and load it into the AWG's
    waveform list, replacing an older copy of the same name (which STOPS the AWG if it is running: load
    everything before it plays). With `sample_rate`, that rate is stored with the waveform as its
    recommended rate. Assigns nothing (see assign_waveform). Returns (samples, seconds to send, seconds to load).
    """
    wave = np.asarray(wave, dtype=float)
    markers = _checked(wave, marker1, marker2, amplitude)
    # The file's scaling comes from `amplitude`: the channel must be (or be set) at the same amplitude
    wfmx = awg.makeWFMXFile(np.stack([wave, *markers]), amplitude)
    filename = f"{name}.wfmx"
    old_timeout = awg.timeout()
    awg.timeout(timeout)
    try:
        awg.ensure_folder(awg.wfmxFileFolder)
        t0 = time.perf_counter()
        awg.sendWFMXFile(wfmx, filename, awg.wfmxFileFolder)
        awg.wait_for_operation_to_complete()          # *OPC?: returns once the AWG has the whole file
        t1 = time.perf_counter()
        if name in awg.waveformList:    # an older copy: replace it, so the list doesn't fill up with copies
            awg.write(f'WLISt:WAVeform:DELete "{name}"')     # (this stops the AWG if it is running)
        awg.loadWFMXFile(filename, awg.wfmxFileFolder)  # waits for *OPC? itself
        if sample_rate is not None:     # the file leaves the waveform's recommended rate blank: store ours
            awg.write(f'WLISt:WAVeform:SRATe "{name}",{float(sample_rate):.10g}')
        t2 = time.perf_counter()
    finally:
        awg.timeout(old_timeout)
    logging.debug(f"AWG: '{name}' loaded, {wave.size} samples (sent in {t1 - t0:.1f} s, loaded in {t2 - t1:.1f} s)")
    return wave.size, t1 - t0, t2 - t1


def _checked(wave: np.ndarray, marker1, marker2, amplitude: float) -> list[np.ndarray]:
    """Refuse a waveform the AWG can't take, or that the amplitude would clip. Returns the two markers (0/1)."""
    n = wave.size
    if wave.ndim != 1 or n < MIN_SAMPLES:
        raise ValueError(f"The waveform has {n} samples; the AWG needs at least {MIN_SAMPLES}. Repeat the "
                         f"pattern within one waveform, or use a higher sample rate.")
    if not np.all(np.isfinite(wave)):
        raise ValueError("The waveform contains NaN or infinite values.")
    markers = []
    for label, marker in (("marker1", marker1), ("marker2", marker2)):
        marker = np.zeros(n) if marker is None else np.asarray(marker, dtype=float)
        if marker.shape != (n,) or not np.all(np.isin(marker, (0, 1))):
            raise ValueError(f"{label} must be {n} values of 0 or 1, like the waveform.")
        markers.append(marker)
    if not MIN_VPP <= amplitude <= MAX_VPP:
        raise ValueError(f"Channel amplitude {amplitude:g} Vpp is outside {MIN_VPP:g} to {MAX_VPP:g} Vpp.")
    if np.max(np.abs(wave)) > amplitude / 2 * (1 + 1e-12):
        raise ValueError(f"The waveform reaches {np.max(np.abs(wave)):.4g} V, beyond the +/-{amplitude / 2:.4g} V of "
                         f"a {amplitude:g} Vpp channel amplitude: it would be clipped.")
    return markers
