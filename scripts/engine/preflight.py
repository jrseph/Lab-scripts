"""
Pre-flight check: everything about one measurement, or a whole queue of them, that can be checked BEFORE
any instrument is touched.

    from engine.preflight import preflight_queue, format_preflight
    reports = preflight_queue([sweep_1, sweep_2], wiring=active_wiring, config=config,
                              voltage_steps=voltage_steps, device_limits=device_limits)
    print(format_preflight(reports))
    if not all(r.ok for r in reports): ...   # don't start

For each measurement it reports:
  - every PROBLEM at once (not just the first): bias values beyond the output range, gate values (or the end
    value) beyond your gate limits, fields beyond the magnet's limit, an AC amplitude that doesn't fit,
    a missing preamp sensitivity or magnet configuration;
  - with a pulse: everything pulses/for_awg.py checks (what the AWG must play, its range...), and the gate
    limits with the pulse on (V_g plus the pulse, plus the margin while its output is switched); with its
    settings swept (pulse.<setting> axes), all that for every value (pulses/swept.py), and the time for each
    change of pulse;
  - with a time axis: its events' values against the same limits, and warnings when points come faster than
    the lock-in settles or than the fridge is read;
  - setting the fridge (T_mc, P_mc): every value and the end value within the limits (device_limits, and never
    above 1.5 K), and the stability settings (temperature_settle);
  - the number of points, and how long it should take, with where the time goes (settling, ramps, magnet,
    waiting along a time axis, the fridge's stability waits);
  - which instruments it needs (only those its controls and acquisitions use);
  - the names from the wiring it uses (more_outputs in my_setup/device.py): each in the wiring, a gate with its end
    value, a bias without one.

It uses the SAME checks and limits as the engine (it builds the same parameters, on a stand-in with no
instrument behind it), so the two can't disagree. The engine still makes its own checks when it runs,
including the ones that depend on what the instruments are doing at that moment (e.g. a gate already
outside its limits, a bias output already on): those can't be known in advance.

DURATIONS are the waits and ramps the code makes (settling times, ramp steps x pauses, magnet ramps at the
configured rate, pauses). Talking to the instruments adds a little per point on top, so the real time
is somewhat longer. Along a time axis, an event's ramps are made while waiting for the next point, so they add
time only if they go on past the last point. For the fridge only the stability waits are counted (stable_for, or
power_wait, per step):
the time to reach each temperature depends on the temperatures and the state of the fridge, so it isn't
estimated at all. The report says all this plainly (DURATIONS_NOTE), and how many times the queue sets the
fridge. Each measurement is assumed to start from where the one before ended (the first: the gates and field at
the `start` values, default 0, and every bias at 0 V, off). An output in more_outputs a measurement doesn't mention
isn't moved, so a gate's value carries on to the next.
"""

import itertools
from functools import partial
import math
from dataclasses import dataclass, field

import numpy as np

from config.settings import (LOCKIN_PREFIX, SWEEPABLE, at_largest_amplitude, at_values, is_lockin_setting,
                             settled_percent)
from config.user_config import UserConfig
from core.utils import duration_text
from reference.MFLI_demod_filter_settling import settling_df
from config.wiring import Wiring
from engine.acquire import Demod, Stream, Temperature
from engine.controls import CONTROLS, TIME
from engine import safe_order
from engine.safe_order import Leaving, Starting, end_steps
from engine.sweep import Sweep, wiring_name_problems
from instruments.mfli import MFLIReadout, check_gate_targets
from instruments.mips import make_field_parameter
from instruments.outputs import MFLIOutputs
from instruments.temperature import CHECK_EVERY_S, OFF, limit_problems, resolve_settle
from pulses.for_awg import AwgPlan, plan_pulse
from pulses.settings import is_pulse_setting, setting_of
from pulses.swept import SweptPulse, plan_swept_pulse

FIELD_SETTLE_S = 2.0   # the extra pause after every field step (ramp_field_z's settle_pause)
ROW_LIMIT_BYTES = 1_000_000_000   # SQLite refuses a row over this; QCoDeS saves each trace in a row of its own, with
BYTES_PER_SAMPLE = 8              #   its own copy of the time axis (checked 2026-12-14), 8 bytes per sample of each
FRIDGE_READ_EVERY_S = 5.0   # how often a new fridge reading comes: DECS answers about every 5 s, sometimes up to
                            # ~11 s (lab, 2026-11-30: 60 replies, 95 % within 11 s). The reader asks again at once.


def _harmonic_problems(sweep, mfli_config) -> list[str]:
    """A harmonic (Demod(n, harmonic=k)) needs a lock-in frequency: at 0 Hz (DC) there are none."""
    harmonics = [a for a in sweep.acquisitions()
                 if (isinstance(a, Demod) and a.number > 0) or (isinstance(a, Stream) and a.source == "demods")]
    frequencies = [mfli_config.oscillator.frequency, *sweep.lockin_axes().get("frequency", [])]
    if not harmonics or all(f > 0 for f in frequencies):
        return []
    return [f"{', '.join(a.describe() for a in harmonics)} read{'s' if len(harmonics) == 1 else ''} a harmonic of "
            f"the lock-in frequency, but this measurement is DC (0 Hz): there are none. Take "
            f"{'it' if len(harmonics) == 1 else 'them'} out of acquire=, or give the lock-in a frequency."]


class _NoInstrument:
    """Stands in for the lock-in and the magnet: the parameters can be built, but nothing can be read or sent."""
    sigouts = [None]
    auxouts = [None, None, None, None]
    demods = [None]
    GRPZ = None


@dataclass
class Preflight:
    """The pre-flight report for one measurement."""
    sweep: Sweep
    problems: list[str] = field(default_factory=list)     # stop the run
    warnings: list[str] = field(default_factory=list)     # shown, but don't stop it (you decide)
    points: int = 0
    seconds: dict = field(default_factory=dict)   # where the time goes: settling, voltage ramps, magnet ramps, magnet
                                                  # pauses, waiting (along a time axis), AWG
    instruments: set = field(default_factory=set)
    starts_from: dict = field(default_factory=dict)
    ends_at: dict = field(default_factory=dict)   # where the gate (and field) are left: the next measurement starts there
    pulse: AwgPlan | None = None                  # what the AWG plays, if the measurement has a pulse (the first
                                                  # value, if its settings are swept)
    swept: SweptPulse | None = None               # every value, if the measurement sweeps the pulse's settings
    data_bytes: int = 0                           # the traces' size, if it saves traces (engine/acquire.py's Trace)

    @property
    def ok(self) -> bool:
        return not self.problems

    @property
    def total_seconds(self) -> float | None:
        return sum(self.seconds.values()) if self.seconds else None


def _dc_ramp_seconds(current: float, target: float, increment: float, pause: float) -> float:
    """Time ramp_DC_offset_mfli waits to go from current to target (all in output volts): one step per increment."""
    diff = abs(target - current)
    if diff < increment:
        return 0.0
    return math.ceil(diff / increment) * pause


def preflight(sweep: Sweep, *, wiring: Wiring, config: UserConfig, voltage_steps: dict,
              device_limits: dict | None = None, start: dict | None = None,
              pulses: dict | None = None, awg_lines: dict | None = None,
              temperature_settle: dict | None = None) -> Preflight:
    """
    Check one measurement without touching any instrument (see the module docstring).
    start: where the gate and field are when it begins, e.g. {"V_g": 2.8, "field_z": 0.0} (default 0).
    pulses, awg_lines, temperature_settle: as written in my_setup/ (only needed if the measurement has a pulse, or sets the
    fridge).
    """
    start = {"V_g": 0.0, "field_z": 0.0, **(start or {})}
    uses_field = sweep.uses_field()
    uses_mfli = sweep.uses_mfli()
    report = Preflight(sweep=sweep, instruments=sweep.instruments(),
                       starts_from={"V_g": start["V_g"], **({"field_z": start["field_z"]} if uses_field else {})})
    report.problems += wiring_name_problems(sweep, wiring)
    report.ends_at = {"V_g": sweep.end.get("V_g", start["V_g"]), "field_z": sweep.end.get("field_z", start["field_z"])}
    report.ends_at.update({name: sweep.end.get(name, start.get(name, 0.0))      # (a bias in more_outputs: at 0 V)
                           for name, out in wiring.more_outputs.items() if out.kind == "gate"})
    report.points = math.prod(len(axis.points()) for axis in sweep.axes)     # (a one-off reading: 1)
    report.problems += _trace_problems(sweep, config, report)
    report.warnings += _stream_warnings(sweep, wiring)
    report.warnings += _time_warnings(sweep, config)
    fridge_settle = None
    if sweep.fridge_control() is not None:
        control = sweep.fridge_control()
        report.problems += limit_problems(control, sweep.values_of(control), sweep.end[control], device_limits)
        try:
            fridge_settle = resolve_settle(temperature_settle, sweep.temperature_settle)
        except ValueError as e:
            report.problems.append(str(e))

    if not uses_mfli:                # e.g. only the fridge's temperature: nothing about the lock-in to check
        report.problems += _magnet_problems(sweep, config) if uses_field else []
        if not report.problems:
            report.seconds = _estimate(sweep, None, wiring, config, 0.0, start, fridge_settle=fridge_settle)
            _add_trace_time(sweep, config, report)
        return report

    if config.mfli is None:
        report.problems.append("No lock-in (MFLI) settings.")
        return report
    report.problems += _harmonic_problems(sweep, config.mfli)

    # --- The same parameters and limits the engine builds, with no instrument behind them (with an amplitude axis:
    #     at its largest amplitude, where the AC takes the most room in the sigout) ---
    try:
        outputs = MFLIOutputs(_NoInstrument(), wiring, at_largest_amplitude(config.mfli, sweep.lockin_axes()),
                              voltage_steps, device_limits, offline=True)
    except ValueError as e:
        report.problems.append(str(e))
        return report

    bias_values = sweep.values_of("V_sd")
    for value in sorted({float(np.min(bias_values)), float(np.max(bias_values))}):
        try:
            outputs.V_sd.validate(value)
        except ValueError as e:
            report.problems.append(str(e).replace(" This value has not been sent.", ""))

    gate = None
    try:
        gate = outputs.V_g
        check_gate_targets(gate, [*sweep.values_of("V_g"), sweep.end["V_g"]])
    except ValueError as e:
        report.problems.append(str(e))
    report.problems += _named_output_problems(sweep, outputs)

    pulse_axes = [axis.control for axis in sweep.axes if is_pulse_setting(axis.control)]
    if sweep.pulse is not None:
        report.instruments.add("awg")
        if pulse_axes:
            swept, problems, warnings = plan_swept_pulse(sweep.pulse, pulses, awg_lines,
                                                         {setting_of(c): list(sweep.values_of(c)) for c in pulse_axes})
            report.problems += problems
            report.warnings += warnings
            report.swept = swept
            if swept is not None:
                first = {setting_of(c): float(sweep.values_of(c)[0]) for c in pulse_axes}
                report.pulse = swept.plans.get(swept.plan_key(first))
                if gate is not None:        # V_g plus every pulse (the end value is without it)
                    report.problems += swept.gate_problems(sweep.values_of("V_g"), gate.limits)
        else:
            report.pulse = _pulse_plan(sweep.pulse, pulses, awg_lines, report)
            if report.pulse is not None and gate is not None:   # V_g plus the pulse (the end value is without it)
                report.problems += report.pulse.gate_problems(sweep.values_of("V_g"), gate.limits)

    if uses_field:
        report.problems += _magnet_problems(sweep, config)

    settling = 0.0               # (a measurement that doesn't read the demodulator has no settling wait)
    if any(isinstance(a, Demod) for a in sweep.acquisitions()):
        try:
            settling = MFLIReadout(_NoInstrument(), config.mfli, wiring.amp_sensitivity).settling_time
        except ValueError as e:
            report.problems.append(str(e))
            return report
        report.warnings += _at_every_value(sweep, config.mfli, ("order", "settle"), _settled_warning)
    if any(isinstance(a, Demod) or (isinstance(a, Stream) and a.demodulators()) for a in sweep.acquisitions()):
        report.warnings += setting_warnings(sweep, config, wiring, outputs)     # (a demodulator stream: the same settings)
    if report.problems:         # no duration for a measurement that can't run as written
        return report

    report.seconds = _estimate(sweep, outputs, wiring, config, settling, start, report.pulse, report.swept,
                               fridge_settle=fridge_settle)
    _add_trace_time(sweep, config, report)
    return report


def _trace_problems(sweep: Sweep, config: UserConfig, report: Preflight) -> list[str]:
    """The traces' size (report.data_bytes), and a PROBLEM for a trace more than SQLite takes in one row (the trace
    and its copy of the time axis): it would refuse the row only at the END of the point, losing it (and the trace
    waits in memory till then)."""
    traces = [(a, a.trace(config)) for a in sweep.acquisitions()]
    traces = [(a, t) for a, t in traces if t is not None]
    report.data_bytes = sum(t.fields * 2 * t.samples * BYTES_PER_SAMPLE for _, t in traces) * report.points
    problems = []
    for a, t in traces:
        row = 2 * t.samples * BYTES_PER_SAMPLE
        if row > ROW_LIMIT_BYTES:
            longest = duration_text(ROW_LIMIT_BYTES / (2 * BYTES_PER_SAMPLE) / t.rate)
            problems.append(f"{a.describe()}: each trace would be {row / 1e9:.2f} GB, but QCoDeS saves a trace (with its "
                            f"own copy of the time axis) as one SQLite row of at most {ROW_LIMIT_BYTES / 1e9:g} GB "
                            f"(refused only at the END of the point: the trace would be lost). At most {longest} at "
                            f"{t.rate:,.0f} Sa/s: shorter, or a lower rate.")
    return problems


def _stream_warnings(sweep: Sweep, wiring: Wiring) -> list[str]:
    """A stream of Aux In 1 when the wiring adds an auxout through it (aux_dc_add): it would record that DC."""
    added = [name for name in wiring.names() if wiring.route_of(name).kind == "aux_add"]
    return [f"{a.describe()}: in this wiring Aux In 1 (input 0) carries {', '.join(added)} (its auxout is cabled into "
            f"Aux In 1 and added onto the Signal Output), so input 0 would record that DC, not a signal."
            for a in sweep.acquisitions()
            if isinstance(a, Stream) and a.source == "auxin" and 0 in a.inputs and added]


def _add_trace_time(sweep: Sweep, config: UserConfig, report: Preflight) -> None:
    """Each acquisition's own time at every point (e.g. a stream's duration), if any."""
    per_point = sum(a.seconds_per_point(config) for a in sweep.acquisitions())
    if per_point > 0 and report.seconds:
        report.seconds["traces"] = per_point * report.points


def _named_output_problems(sweep: Sweep, outputs: MFLIOutputs) -> list[str]:
    """Every value a name from the wiring takes (a gate's end value too) within its limits and its output's range,
    with the run's own check (MFLIOutputs.check_values). A name not in the wiring: wiring_name_problems says so."""
    problems = []
    for name in sweep.wiring_outputs(outputs.wiring):
        try:
            outputs.check_values(name, [*sweep.values_of(name), *([sweep.end[name]] if name in sweep.end else [])])
        except ValueError as e:
            problems.append(str(e).replace(" This value has not been sent.", ""))
    return problems


def _magnet_problems(sweep: Sweep, config: UserConfig) -> list[str]:
    """Every field value (and the end value) within the magnet's limit, with the engine's own field parameter."""
    if config.mips is None:
        return ["This measurement sweeps the field, but there are no magnet (MiPS) settings."]
    field_parameter = make_field_parameter(_NoInstrument(), config.mips)
    limit, problems = config.mips.max_field_z, []
    for value in sorted({float(np.min(sweep.values_of("field_z"))), float(np.max(sweep.values_of("field_z"))),
                         float(sweep.end["field_z"])}):
        try:
            field_parameter.validate(value)
        except ValueError:
            problems.append(f"Field {value:g} T is beyond the magnet's limit of +/-{limit:g} T "
                            f"(max_field_z in the magnet settings).")
    return problems


def _time_warnings(sweep: Sweep, config: UserConfig) -> list[str]:
    """Points along a time axis that come faster than what is read can change (warnings: you decide). With a lock-in
    time constant or settle axis, at each of their values."""
    axis = sweep.time_axis()
    if axis is None:
        return []
    every = axis.every
    assert every is not None
    warnings = []
    acquisitions = sweep.acquisitions()

    def faster_than_settling(cfg) -> dict[str, str]:
        settling = MFLIReadout.settling_for(cfg)            # Demod()'s wait per point (TC x settle + 5 ms)
        if every >= settling:
            return {}
        shown = math.ceil(settling * 1000 - 1e-6) / 1000     # to the ms, rounded UP (1.005, not "1" next to every=1)
        return {"settling": f"Time axis: a point every {every:g} s, but the lock-in takes {shown:g} s to settle "
                            f"(time constant x settle): neighbouring points are not independent. That's fine for a "
                            f"smooth trace; for independent points, make `every` at least {shown:g} s."}
    if config.mfli is not None and any(isinstance(a, Demod) for a in acquisitions):
        warnings += _at_every_value(sweep, config.mfli, ("time_constant", "settle"), faster_than_settling)
    fridge_readings = {"T_mc"} | {a.reading for a in acquisitions if isinstance(a, Temperature)}
    fridge_every = FRIDGE_READ_EVERY_S * len(fridge_readings)     # (read in turn: about 5 s each)
    if any(isinstance(a, Temperature) for a in acquisitions) and every < fridge_every:
        each = (f"each of its {len(fridge_readings)} fridge readings anew" if len(fridge_readings) > 1 else
                "a new fridge reading")
        warnings.append(f"Time axis: a point every {axis.every:g} s, but DECS gives {each} only about "
                        f"every {fridge_every:g} s (sometimes {2 * fridge_every:g} s): several points in a row will "
                        f"have the same temperature.")
    return warnings


SINC_MAX_FREQUENCY = 100.0                # Hz: above this the sinc filter isn't needed
MFLI_MAX_FREQUENCY = 500e3              # Hz: the MFLI's range (5 MHz with the MF-5M option), for every demodulator
MAINS_HZ, MAINS_NEAR_HZ = 50.0, 2.0       # a lock-in frequency within 2 Hz of a mains harmonic: a warning
SIGOUT_RANGES = (0.01, 0.1, 1.0, 10.0)    # V: the MFLI's sigout ranges
RANGE_USED_AT_LEAST = 0.1                 # below 10 % of the sigout range used: suggest a smaller range


NOUNS = {"amplitude": "amplitudes", "frequency": "frequencies", "time_constant": "time constants", "order": "orders",
         "settle": "settle values"}           # a lock-in axis's values, e.g. "of the axis's 4 frequencies"
SHOWN_AT_MOST = 8                             # combinations listed where a warning applies (then "and N more")


def _at_every_value(sweep: Sweep, cfg, depends_on: tuple, warnings_at) -> list[str]:
    """Warnings that depend on some lock-in settings (`depends_on`): warnings_at(settings) -> {kind: text}, worked out
    at every combination of the values of those this measurement sweeps (the others as it starts). Each kind is given
    once, its text at the first combination it applies to, saying where it applies. With none of them swept, just
    as warnings_at gives them (word for word as before: tests/test_estimates.py)."""
    axes = {s: list(dict.fromkeys(values)) for s, values in sweep.lockin_axes().items() if s in depends_on}
    combinations = [dict(zip(axes, values)) for values in itertools.product(*axes.values())]   # ([{}]: none swept)
    by_kind: dict[str, tuple[str, list]] = {}
    for combination in combinations:
        settings = at_values(cfg, combination) if combination else cfg
        for kind, text in warnings_at(settings).items():
            by_kind.setdefault(kind, (text, []))[1].append(combination)
    if len(combinations) == 1:
        return [text for text, _ in by_kind.values()]
    return [f"{text} ({_where(axes, at, len(combinations))})" for text, at in by_kind.values()]


def _where(axes: dict, at: list, total: int) -> str:
    """Where a warning applies, e.g. "lockin.frequency: this applies at 49, 151 Hz of the axis's 4 frequencies.", or
    with two lock-in axes "lockin.time_constant and lockin.frequency: this applies at 0.003 s with 7 Hz, ... (3 of the
    4 combinations)."."""
    if len(axes) == 1:
        (setting,) = axes
        unit = f" {SWEEPABLE[setting]}" if SWEEPABLE[setting] else ""
        values = ", ".join(f"{combination[setting]:g}" for combination in at)
        return f"{LOCKIN_PREFIX}{setting}: this applies at {values}{unit} of the axis's {total} {NOUNS[setting]}."

    def value(setting: str, v: float) -> str:          # e.g. "0.003 s", "order 4"
        return f"{v:g} {SWEEPABLE[setting]}" if SWEEPABLE[setting] else f"{setting} {v:g}"
    shown = ", ".join(" with ".join(value(s, combination[s]) for s in axes) for combination in at[:SHOWN_AT_MOST])
    more = f", and {len(at) - SHOWN_AT_MOST} more" if len(at) > SHOWN_AT_MOST else ""
    return (f"{' and '.join(LOCKIN_PREFIX + s for s in axes)}: this applies at {shown}{more} ({len(at)} of the "
            f"{total} combinations).")


def _settled_warning(cfg) -> dict[str, str]:
    """Each point read before the filter has settled to 90 % (the order and settle, from the MFLI's table)."""
    order, settle = cfg.demod.filter_order, cfg.demod.filter_settling_tc_multiple
    reached = settled_percent(order, settle)
    if reached not in ("<50%", "50%", "63%"):
        return {}
    needed = settling_df.loc[int(order), "99%"]
    return {"settled": f"Each point is read after {settle:g} time constants: with filter order {order} the signal has "
                       f"only settled to {reached} (99% needs {needed:g}). Raise 'settle' if that isn't intended."}


def _ripple_warning(cfg) -> dict[str, str]:
    """A time constant shorter than one period of the lock-in frequency, with the sinc filter off."""
    frequency, tc = cfg.oscillator.frequency, cfg.demod.filter_time_constant
    if np.isclose(frequency, 0.0) or cfg.demod.sinc or tc >= 1 / frequency:
        return {}
    return {"ripple": f"The time constant ({tc:g} s) is shorter than one period of the lock-in frequency "
                      f"(1/{frequency:g} Hz = {1 / frequency:.3g} s), and the sinc filter is off: the ripple at twice "
                      f"the frequency stays in the data. Lengthen the time constant"
                      + (", or turn the sinc filter on ('sinc': True)." if frequency <= SINC_MAX_FREQUENCY else ".")}


def _frequency_warnings(cfg) -> dict[str, str]:
    """The warnings that depend on the lock-in frequency (only), by kind (in the order they are given)."""
    found = {}
    frequency = cfg.oscillator.frequency
    dc = bool(np.isclose(frequency, 0.0))
    if cfg.demod.sinc and dc:
        found["sinc"] = ("The sinc filter is on for a DC measurement (frequency 0). It removes the ripple at twice "
                         "the lock-in frequency, and at DC there is none. Set 'sinc': False unless that is intended.")
    elif cfg.demod.sinc and frequency > SINC_MAX_FREQUENCY:
        found["sinc"] = (f"The sinc filter is on at {frequency:g} Hz. It is meant for low frequencies (below about "
                         f"{SINC_MAX_FREQUENCY:g} Hz), where the ordinary filter can't remove the ripple at twice the "
                         f"lock-in frequency; above that it isn't needed. Set 'sinc': False unless that is intended.")
    if dc and cfg.demod.input_type == "sigin" and cfg.sigin.coupling == "ac":
        found["coupling"] = ("A DC measurement through the signal input with AC coupling: the coupling is a high-pass "
                             "filter (a few Hz), so it blocks the DC signal and the current reads close to 0. Set "
                             "'sigin_coupling': 'dc' unless that is intended.")
    near = _near_mains(frequency) if not dc else None
    if near is not None:
        found["mains"] = (f"The lock-in frequency, {frequency:g} Hz, is at or near {near:g} Hz, a "
                          f"harmonic of the {MAINS_HZ:g} Hz mains, where pickup is strongest. A frequency between "
                          f"the harmonics (e.g. 137 Hz or 229 Hz) avoids it.")
    return found


def _near_mains(frequency: float) -> float | None:
    """The harmonic of the mains (a multiple of 50 Hz) that `frequency` is at or near (within 2 Hz), or None."""
    harmonic = round(frequency / MAINS_HZ)
    if harmonic >= 1 and abs(frequency - harmonic * MAINS_HZ) <= MAINS_NEAR_HZ:
        return harmonic * MAINS_HZ
    return None


def _clear_of_mains(frequency: float, harmonics: set) -> float | None:
    """The frequency nearest `frequency` (in 1 Hz steps, up to 25 Hz away) at which it and each of its `harmonics`
    are clear of the mains' harmonics, or None."""
    for step in range(26):
        for f in (frequency + step, frequency - step):
            if f > 0 and all(_near_mains(k * f) is None for k in {1, *harmonics}):
                return f
    return None


def _demodulator_warnings(acquisitions: list, cfg) -> dict[str, str]:
    """Each demodulator read works at its harmonic x the lock-in frequency (demodulator 0's harmonic:
    lockin.harmonic): above the MFLI's range, or, at a harmonic above 1, at or near a harmonic of the mains (the lock-in
    frequency itself: _frequency_warnings)."""
    frequency = cfg.oscillator.frequency
    if frequency <= 0:
        return {}
    read = {}                             # {demodulator: harmonic}, each once (a stream's included)
    for a in acquisitions:
        if isinstance(a, Demod):
            read[a.number] = a.harmonic if a.number else cfg.demod.harmonic
        elif isinstance(a, Stream):
            read.update({n: k if n else cfg.demod.harmonic for n, k in a.demodulators().items()})
    read = sorted(read.items())
    found = {}
    over = [(n, k) for n, k in read if k * frequency > MFLI_MAX_FREQUENCY]
    if over:
        each = ", ".join(f"demodulator {n} at {k} x {frequency / 1e3:g} kHz = {k * frequency / 1e3:g} kHz"
                         for n, k in over)
        found["above"] = (f"Above the MFLI's {MFLI_MAX_FREQUENCY / 1e3:g} kHz: {each}. It can't measure there: lower "
                          f"the frequency or the harmonic. (With the MF-5M option the MFLI reaches 5 MHz: then this "
                          f"is fine.)")
    mains = [(n, k, _near_mains(k * frequency)) for n, k in read if k > 1]
    mains = [(n, k, near) for n, k, near in mains if near is not None]
    if mains:
        each = ", ".join(f"demodulator {n} at {k} x {frequency:g} Hz = {k * frequency:g} Hz (near {near:g} Hz)"
                         for n, k, near in mains)
        clear = _clear_of_mains(frequency, {k for _, k in read})
        found["mains"] = (f"At or near a harmonic of the {MAINS_HZ:g} Hz mains, where pickup is strongest: {each}."
                          + (f" At {clear:g} Hz the lock-in frequency and every harmonic read are clear of them."
                             if clear is not None else ""))
    return found


def setting_warnings(sweep: Sweep, config: UserConfig, wiring: Wiring, outputs: MFLIOutputs) -> list[str]:
    """Lock-in settings that are allowed but probably not intended for this measurement (warnings: you decide). With
    lock-in axes, those that depend on the swept settings are worked out at every value (_at_every_value): the
    frequency's at every frequency, the ripple at every combination of time constant and frequency."""
    cfg = config.mfli
    assert cfg is not None
    warnings = []
    dc = bool(np.isclose(cfg.oscillator.frequency, 0.0))
    warnings += _at_every_value(sweep, cfg, ("frequency",), _frequency_warnings)
    warnings += _at_every_value(sweep, cfg, ("frequency",), partial(_demodulator_warnings, sweep.acquisitions()))
    warnings += _at_every_value(sweep, cfg, ("frequency", "time_constant"), _ripple_warning)
    if cfg.demod.input_type == "sigin" and cfg.sigin.imp50:
        warnings.append("The signal input is set to 50 ohm ('sigin_50ohm': True). With a current preamp driving it, "
                        "the 50 ohm load roughly halves the preamp's output, so the current reads too low. Set "
                        "'sigin_50ohm': False unless that is intended.")

    # The sigout range: how much of it this measurement uses (the DC bias, if the sigout carries it, plus the AC, at
    # its largest)
    used = 0.0
    if outputs.kind == "sigout":
        used += float(np.max(np.abs(sweep.values_of("V_sd")))) * wiring.divider("V_sd")
    if not dc:
        used += at_largest_amplitude(cfg, sweep.lockin_axes()).sigout.amplitude_output(wiring.divider("V_ac"))
    smaller = [r for r in SIGOUT_RANGES if r < cfg.sigout.range and used <= 0.9 * r]
    if used > 0 and used < RANGE_USED_AT_LEAST * cfg.sigout.range and smaller:
        warnings.append(f"The sigout reaches at most {used:.3g} V, {100 * used / cfg.sigout.range:.2g} % of its "
                        f"{cfg.sigout.range:g} V range. The {min(smaller):g} V range would hold it, with finer steps and "
                        f"less noise: 'sigout_range': {min(smaller):g}.")
    return warnings


def _pulse_plan(name: str, pulses: dict | None, awg_lines: dict | None, report: Preflight) -> AwgPlan | None:
    """The pulse `name` from my_setup/pulses.py, worked out for the AWG channel connected to the gate (the same way the
    engine does it). Its problems and warnings go into the report; None if it can't be worked out at all."""
    plan, problems = plan_pulse(name, pulses, awg_lines)
    report.problems += problems
    if plan is not None:
        report.warnings += [f"Pulse '{name}': {warning}" for warning in plan.warnings]
    return plan


def _estimate(sweep: Sweep, outputs: MFLIOutputs | None, wiring: Wiring, config: UserConfig, settling: float,
              start: dict, pulse: AwgPlan | None = None, swept: SweptPulse | None = None,
              fridge_settle: dict | None = None) -> dict:
    """Walk through the run in the engine's order (engine/sweep.py), adding up its waits. outputs None: the
    measurement doesn't use the MFLI's outputs. settling: the wait per point as it starts (0: it doesn't read the
    demodulator); a lock-in time constant or settle axis changes it, point by point, as in the run.
    fridge_settle: the stability settings, if it sets the fridge."""
    t = {"settling": 0.0, "voltage ramps": 0.0, "magnet ramps": 0.0, "magnet pauses": 0.0}
    if sweep.time_axis() is not None:
        t["waiting"] = 0.0                         # along a time axis: until each point's time
    fridge_control = sweep.fridge_control()
    fridge_wait = 0.0
    if fridge_control is not None:
        assert fridge_settle is not None
        t["fridge"] = 0.0                          # the stability waits only (see the module docstring)
        pause = next((axis.pause for axis in sweep.axes if axis.control == fridge_control), 0.0)
        # T_mc: the first reading after the setpoint counts from the next check, then stable_for; P_mc: power_wait
        fridge_wait = pause + (fridge_settle["stable_for"] + CHECK_EVERY_S if fridge_control == "T_mc"
                               else fridge_settle["power_wait"])
    if pulse is not None:
        t["AWG"] = pulse.seconds_to_start          # upload, and the tee settling after the output is switched on
    divider = wiring.divider("V_sd") if outputs is not None else 1.0
    rate = (config.mips.ramp_rate / 60.0) if config.mips is not None else None     # T/s
    now = {"V_g": float(start["V_g"]), "V_sd": 0.0, "field_z": float(start["field_z"])}
    for name, out in wiring.more_outputs.items():     # a gate where it was left (default 0), a bias at 0 V
        now[name] = float(start.get(name, 0.0)) if out.kind == "gate" else 0.0
    if swept is not None:                          # the first values: what is uploaded at the start
        now.update({f"pulse.{s}": float(sweep.values_of(f"pulse.{s}")[0]) for s in swept.settings})
    lockin_axes = sweep.lockin_axes()
    now.update({LOCKIN_PREFIX + s: float(values[0]) for s, values in lockin_axes.items()})   # (each at its first)
    wait_axes = [s for s in ("time_constant", "settle") if s in lockin_axes]       # what the wait per point follows
    waits = {}

    def settling_now() -> float:
        """The wait per point with the lock-in settings in force, as the run's MFLIReadout.settling_time works it
        out (a time constant or settle axis changes it between points). `settling` itself unless one is swept."""
        if not wait_axes or not settling:
            return settling
        key = tuple(now[LOCKIN_PREFIX + s] for s in wait_axes)
        if key not in waits:
            assert config.mfli is not None
            waits[key] = MFLIReadout.settling_for(at_values(config.mfli, dict(zip(wait_axes, key))))
        return waits[key]

    def set_control(control: str, value: float) -> None:
        value = float(value)
        if is_lockin_setting(control):  # a step: no time of its own (the settling waits that follow are counted below)
            now[control] = value
            return
        if is_pulse_setting(control):   # a new pulse: uploaded (or set), then the tee settles
            if swept is not None and value != now[control]:
                now[control] = value
                these = {s: now[f"pulse.{s}"] for s in swept.settings}
                if swept.plan_key(these) in swept.plans:
                    t["AWG"] = t.get("AWG", 0.0) + swept.plan_for(these).seconds_to_start
            return
        if control in wiring.more_outputs:      # in its own steps, in output volts (a bias: device volts x divider)
            assert outputs is not None
            increment, pause = outputs.named_steps[control]
            d = wiring.divider(control)              # (a gate's is 1)
            t["voltage ramps"] += _dc_ramp_seconds(now[control] * d, value * d, increment * d, pause)
        elif control == "V_g":      # in volts at the auxout
            assert outputs is not None
            t["voltage ramps"] += _dc_ramp_seconds(now["V_g"], value, outputs.gate_increment, outputs.gate_pause)
        elif control == "V_sd":     # the engine ramps in output volts: device volts x divider
            assert outputs is not None
            t["voltage ramps"] += _dc_ramp_seconds(now["V_sd"] * divider, value * divider,
                                                   outputs.bias_increment * divider, outputs.bias_pause)
        elif control == fridge_control:     # a new value (the same one again: no wait)
            if now.get(control) != value:
                t["fridge"] += fridge_wait
        else:                       # the magnet: at the configured rate, then the settle pause
            assert control == "field_z" and rate is not None, f"no time worked out for {control}"
            t["magnet ramps"] += abs(value - now["field_z"]) / rate + FIELD_SETTLE_S
        now[control] = value

    inner = sweep.axes[-1] if sweep.axes else None        # (None: a one-off reading)
    outer = sweep.axes[0] if len(sweep.axes) == 2 else None
    field_axis = sweep.field_axis()
    # With T_mc held and the field swept: after every field step that changes the field, a new stability wait
    rewait = (fridge_settle["stable_for"] + CHECK_EVERY_S) if fridge_control == "T_mc" and field_axis is not None else 0.0

    def field_step(value: float) -> None:
        """A step of the field axis, as the engine makes it: ramp, pause, (T_mc held) stable again."""
        changed = float(value) != now["field_z"]
        set_control("field_z", value)
        t["magnet pauses"] += field_axis.pause
        if changed and rewait:
            t["fridge"] += rewait

    # The start, in the engine's order (engine/safe_order.py): the field, the fridge, every gate, every bias. (The
    # pulse's time to start is counted above, in t["AWG"].)
    starting = []
    if sweep.uses_field():
        def field_to_first():
            set_control("field_z", sweep.values_of("field_z")[0])
            t["magnet pauses"] += field_axis.first_wait if field_axis is not None else 0.0
        starting.append(Starting("slow", field_to_first))
    if fridge_control is not None:
        starting.append(Starting("slow", lambda: set_control(fridge_control, sweep.values_of(fridge_control)[0])))
    used = sweep.wiring_outputs(wiring)            # in the wiring's order (others aren't moved)
    if outputs is not None:
        starting.append(Starting("gate", lambda: set_control("V_g", sweep.values_of("V_g")[0])))
        starting.append(Starting("bias", lambda: set_control("V_sd", sweep.values_of("V_sd")[0])))
        for name in used:          # after V_g and V_sd: within a kind, in the wiring's order
            starting.append(Starting(wiring.kind_of(name), lambda name=name: set_control(name, sweep.values_of(name)[0])))
    safe_order.start(starting)                     # (`start` here: where the gate and field begin)

    if inner is None:                      # a one-off reading: the usual settling, then one read
        t["settling"] += settling_now() * 4
        lines = []
    elif outer is None:
        lines = [(None, inner.points())]
    else:
        lines = [(value, inner.points()) for value in outer.points()]
    first_line_at = None
    for line_number, (outer_value, line) in enumerate(lines):
        if outer is not None:
            if outer.control == TIME:      # this line starts `outer_value` after the first, or when the one before ends
                elapsed = sum(t.values())
                first_line_at = elapsed if first_line_at is None else first_line_at
                t["waiting"] += max(0.0, first_line_at + outer_value - elapsed)
            elif outer is field_axis:
                field_step(outer_value)
            else:
                set_control(outer.control, outer_value)
            if inner.zigzag and line_number % 2 == 1:
                line = line[::-1]
        if inner.control == TIME:          # the usual settling once, then each point at its time
            t["settling"] += settling_now() * 4
            t["waiting"] += float(line[-1])
            # Each event's changes are ramped while waiting for the next point, from its time (or once the event
            # before it is done), in the order written: they add time only if they go on past the last point
            ramps_before, finish = t["voltage ramps"], 0.0
            for event in sorted(sweep.events, key=lambda e: e.time):    # (same time: in the order written)
                began, ramped = max(event.time, finish), t["voltage ramps"]
                for control, value in event.set.items():
                    if control == fridge_control:    # T_mc: sent, not waited for (no time of its own)
                        now[control] = float(value)
                        continue
                    set_control(control, value)
                finish = began + t["voltage ramps"] - ramped
            t["voltage ramps"] = ramps_before + max(0.0, finish - float(line[-1]))
            continue
        for i, value in enumerate(line):
            if inner is field_axis:        # the field as the only axis
                field_step(value)
            else:
                set_control(inner.control, value)
            t["settling"] += settling_now() * 4 if i == 0 else settling_now()

    # The end of a run that completes, in the engine's order: every bias to 0, every gate to its end value, the field
    # to its end value. (The fridge's end value is sent, not waited for.)
    leaving = []
    if sweep.uses_field():
        leaving.append(Leaving("slow", steps=[("field", lambda: set_control("field_z", sweep.end["field_z"]))]))
    if outputs is not None:
        leaving.append(Leaving("bias", steps=[("bias", lambda: set_control("V_sd", 0.0))]))
        leaving.append(Leaving("gate", steps=[("gate", lambda: set_control("V_g", sweep.end["V_g"]))]))
        for name in used:          # a bias to 0 V, a gate to its end value
            target = sweep.end[name] if wiring.kind_of(name) == "gate" else 0.0
            leaving.append(Leaving(wiring.kind_of(name), steps=[(name, lambda name=name, target=target:
                                                                       set_control(name, target))]))
    for _, move, *_ in end_steps(leaving, completed=True):
        move()
    return t


def preflight_queue(sweeps: list[Sweep], *, wiring: Wiring, config: UserConfig | list[UserConfig],
                    voltage_steps: dict, device_limits: dict | None = None, start: dict | None = None,
                    pulses: dict | None = None, awg_lines: dict | None = None,
                    temperature_settle: dict | None = None) -> list[Preflight]:
    """
    Check every measurement of a queue; each starts from where the one before ended.
    config: the same for all, or one per measurement (each with its own lock-in settings).
    pulses, awg_lines, temperature_settle: as written in my_setup/.
    """
    configs = config if isinstance(config, list) else [config] * len(sweeps)
    if len(configs) != len(sweeps):
        raise ValueError(f"{len(sweeps)} measurements but {len(configs)} configs.")
    reports, where = [], dict(start or {})
    for sweep, cfg in zip(sweeps, configs):
        report = preflight(sweep, wiring=wiring, config=cfg, voltage_steps=voltage_steps,
                           device_limits=device_limits, start=where, pulses=pulses, awg_lines=awg_lines,
                           temperature_settle=temperature_settle)
        reports.append(report)
        where = dict(report.ends_at)
    return reports


def _size_text(size: int) -> str:
    for unit, scale in (("GB", 1e9), ("MB", 1e6), ("kB", 1e3)):
        if size >= scale:
            return f"{size / scale:.3g} {unit}"
    return f"{size} B"


def format_preflight(reports: list[Preflight]) -> str:
    """The pre-flight report as text, for the console (the engine itself never prints)."""
    n = len(reports)
    lines = [f"PRE-FLIGHT CHECK: {n} measurement{'s' if n != 1 else ''} (nothing has been moved)"]
    for number, report in enumerate(reports, start=1):
        lines.append(f"  {number}. {report.sweep.dataset_name()}")
        detail = ""
        if report.seconds:
            s = report.seconds
            parts = [f"{name} {duration_text(seconds)}" for name, seconds in (
                         ("settling", s["settling"]), ("voltage ramps", s["voltage ramps"]),
                         ("magnet", s["magnet ramps"] + s["magnet pauses"]), ("waiting", s.get("waiting", 0.0)),
                         ("AWG", s.get("AWG", 0.0)), ("fridge stable", s.get("fridge", 0.0)),
                         ("traces", s.get("traces", 0.0)))
                     if seconds >= 0.5]
            detail = f"  ({', '.join(parts)})" if parts else ""
        duration = (f"about {duration_text(report.total_seconds)}" if report.seconds
                    else "duration not estimated (see below)")
        lines.append(f"     {report.points} point{'s' if report.points != 1 else ''}, {duration}{detail}")
        if report.data_bytes:
            lines.append(f"     data: about {_size_text(report.data_bytes)} (a trace at every point)")
        acquisitions = report.sweep.acquisitions()
        if acquisitions != [Demod()]:
            lines.append(f"     acquires: {', '.join(a.describe() for a in acquisitions)}"
                         + ("" if report.sweep.uses_mfli() else " (the MFLI isn't used: the bias and gate are left "
                                                               "as they are)"))
        if report.sweep.events:
            lines.append("     events: " + "; ".join(e.describe() for e in sorted(report.sweep.events, key=lambda e: e.time)))
        ends = report.sweep.end_text()
        if ends:
            lines.append(f"     ends at: {ends}")
        control = report.sweep.fridge_control()
        if control is not None:
            values = report.sweep.values_of(control)
            unit = CONTROLS[control].unit
            end = report.sweep.end[control]
            swept = any(axis.control == control for axis in report.sweep.axes)
            if len(values) == 1:
                which = f"{values[0]:g}"
            elif swept:
                which = f"{values[0]:g} to {values[-1]:g} ({len(values)} steps)"
            else:                      # held, then changed by events (up and down, in any order)
                which = (f"{values[0]:g}, then {len(values) - 1} more by events, {min(values[1:]):g} to "
                         f"{max(values[1:]):g}")
            lines.append(f"     sets the fridge: {control} " + which
                         + f" {unit}, then " + ("the heater off" if end == OFF else f"{end:g} {unit}")
                         + " if it completes (the time to reach each temperature isn't counted above)")
        for problem in report.problems:
            lines.append(f"     PROBLEM: {problem}")
        for warning in report.warnings:
            lines.append(f"     WARNING: {warning}")
    known = [r.total_seconds for r in reports if r.total_seconds is not None]
    problems = sum(len(r.problems) for r in reports)
    instruments = sorted(set().union(*(r.instruments for r in reports))) if reports else []
    total = f"about {duration_text(sum(known))}" + ("" if len(known) == n else " (not counting those with problems)")
    lines.append(f"  Total: {total}. Instruments needed: {', '.join(instruments)}.")
    lines.append("  " + ("No problems found." if not problems else
                         f"{problems} problem{'s' if problems != 1 else ''}: nothing will run until "
                         f"{'it is' if problems == 1 else 'they are'} fixed."))
    lines.extend(DURATIONS_NOTE)
    changes = sum(len(r.sweep.values_of(r.sweep.fridge_control())) for r in reports
                  if r.sweep.fridge_control() is not None)
    if changes:
        lines.append(f"  This queue sets the fridge {changes} time{'s' if changes != 1 else ''}: allow extra time for "
                     f"each (from minutes to\n  much longer, depending on the temperatures and the state of the fridge).")
    return "\n".join(lines)


DURATIONS_NOTE = (
    "  Durations count only the predictable waits: lock-in settling, voltage and magnet ramps, pauses, the AWG,",
    "  and the minimum stable time at each temperature. NOT counted: the time the fridge takes to reach each",
    "  temperature, and talking to the instruments (a little per point). So the real time is longer.",
)
