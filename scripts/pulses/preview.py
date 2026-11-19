"""
A picture of a pulse before it is used: what you asked the gate to see, what the AWG plays, what the
gate should then see, and why one leads to the other. Used by preview_pulse.py. Works offline.

    traces = traces_for(plan)       # the curves, as plain arrays
    paragraphs = why(plan)          # the explanation, step by step, with the numbers
    draw(plan, figure)              # all of it, on a matplotlib figure

THE PANELS
  At the gate     what should arrive (pale band: what you asked for, with the DC as it arrives), what
                  the gate is predicted to see (blue), and what it would see without compensation (grey):
                  the bias tee's sag. In mV relative to V_g. Markers are shaded where they are high.
  The AWG plays   the compensated waveform (orange) and the plain one, only scaled for the line (grey),
                  into 50 ohm. The AWG's +-375 mV limits are drawn when the waveform comes near them.
  One edge        any step through the cable, as % of its height, with its 10-90 % rise time: the
                  cable's rounding, on a nanosecond scale the other panels can't show.
  Why             the chain from what you asked for to what the AWG plays, with your numbers.

Colours: the reference palette of the data-viz guide in its fixed order (blue, orange, aqua), and grey
for what is shown only for comparison. Every curve is also named in a legend.
"""

import textwrap
from dataclasses import dataclass
from typing import Optional

import numpy as np

from core.utils import si
from instruments.awg5204 import MAX_VPP, RESOLUTION
from pulses.for_awg import AwgPlan
from pulses.lines import Edge
from pulses.shapes import FGen

SURFACE, INK, INK_2, MUTED, GRID, AXIS = "#fcfcfb", "#0b0b0b", "#52514e", "#898781", "#e1e0d9", "#c3c2b7"
BLUE, BLUE_PALE, ORANGE, AQUA, VIOLET = "#2a78d6", "#b7d3f6", "#eb6834", "#1baf7a", "#6250d6"
FGEN_SAMPLES, FGEN_PERIODS = 512, 3       # how a function-generator waveform is drawn
MAX_POINTS = 40_000                       # longer curves are thinned for drawing (keeping each bucket's extremes)


@dataclass
class Traces:
    """The curves of the preview, as plain arrays (a future GUI could draw these too)."""
    times: np.ndarray                     # s from the start of the period
    target: np.ndarray                    # V at the gate relative to V_g: what you asked for, as it should arrive
    predicted: np.ndarray                 # V at the gate relative to V_g
    uncompensated: Optional[np.ndarray]   # V at the gate if the AWG played the plain pulse (None: FGen)
    awg: np.ndarray                       # V into 50 ohm: what the AWG plays, one period
    awg_plain: Optional[np.ndarray]       # V into 50 ohm: the pulse only scaled for the line (None: FGen)
    marker1: np.ndarray
    marker2: np.ndarray


def traces_for(plan: AwgPlan) -> Optional[Traces]:
    """The curves to draw; None if there is nothing (OnAWG, or a problem that stopped the working-out)."""
    if plan.compensated is not None and plan.pattern is not None and plan.gate_wave is not None:
        comp, pattern, line = plan.compensated, plan.pattern, plan.line
        plain = (pattern.gate_wave - comp.dc_shift) / line.gain
        return Traces(times=pattern.times, target=pattern.gate_wave - (comp.dc_shift - plan.dc_shift),
                      predicted=plan.gate_wave, uncompensated=line.at_gate(plain, pattern.sample_rate) + plan.dc_shift,
                      awg=comp.awg_wave, awg_plain=plain, marker1=pattern.marker1, marker2=pattern.marker2)
    if isinstance(plan.shape, FGen) and plan.amplitude_vpp is not None:
        shape = plan.shape
        sample_rate = FGEN_SAMPLES * shape.frequency
        times = np.arange(FGEN_PERIODS * FGEN_SAMPLES) / sample_rate
        cycles = np.arange(times.size) / FGEN_SAMPLES + shape.phase / 360
        unit = {"sine": np.sin(2 * np.pi * cycles),
                "square": np.where(cycles % 1 < 0.5, 1.0, -1.0),
                "triangle": 2 / np.pi * np.arcsin(np.sin(2 * np.pi * cycles))}[shape.shape]
        awg = plan.amplitude_vpp / 2 * unit
        zeros = np.zeros(times.size)
        return Traces(times=times, target=shape.vpp / 2 * unit, predicted=plan.line.at_gate(awg, sample_rate),
                      uncompensated=None, awg=awg, awg_plain=None, marker1=zeros, marker2=zeros)
    return None


# ---------------------------------------------------------------------------------------------------
# The explanation
# ---------------------------------------------------------------------------------------------------

def why(plan: AwgPlan, edge: Optional[Edge] = None) -> list[str]:
    """The chain from what was asked for to what the AWG plays, one paragraph per step, with the numbers."""
    edge = plan.line.cable.edge() if edge is None else edge
    if isinstance(plan.shape, FGen):
        paragraphs = _why_fgen(plan)
    elif plan.compensated is not None and plan.pattern is not None:
        paragraphs = _why_waveform(plan, edge)
    else:
        paragraphs = []
    if paragraphs:
        paragraphs.append(_why_edges(edge))
    paragraphs += [f"PROBLEM: {p}" for p in plan.problems]
    paragraphs += [f"WARNING: {w}" for w in plan.warnings]
    return paragraphs


def _why_waveform(plan: AwgPlan, edge: Optional[Edge]) -> list[str]:
    comp, pattern, line = plan.compensated, plan.pattern, plan.line
    assert comp is not None and pattern is not None
    traces = traces_for(plan)
    assert traces is not None and traces.uncompensated is not None and traces.awg_plain is not None
    wave, average = pattern.gate_wave, float(np.mean(pattern.gate_wave))
    size = float(np.ptp(wave)) or 1.0
    out = [f"1. What you asked for: one period of {si(pattern.period, 's')}, repeated, going from "
           f"{si(float(wave.min()), 'V')} to {si(float(wave.max()), 'V')} on top of V_g, {si(average, 'V')} "
           f"on average."]
    if line.tee_tau is not None:
        longest = max(pattern.segments, key=lambda s: s.duration, default=None)
        sag = "" if longest is None else (
            f" Over the longest step ('{longest.name}', {si(longest.duration, 's')}) it would sag "
            f"{100 * (1 - np.exp(-longest.duration / line.tee_tau)):.2g} % of the way to the average.")
        off_by = float(np.max(np.abs(traces.uncompensated - traces.target)))
        out.append(f"2. The bias tee (tau = {si(line.tee_tau, 's')}) passes changes, not the average: a flat "
                   f"step sags towards the average as exp(-t / tau).{sag} Without compensation the gate would be "
                   f"up to {si(off_by, 'V')} off ({100 * off_by / size:.2g} % of the pulse): the grey line.")
        ratio = comp.awg_vpp / max(2 * float(np.max(np.abs(traces.awg_plain))), 1e-30)
        capped = " It was capped at the lowest frequencies: see the warning." if comp.capped else ""
        out.append(f"3. So the AWG adds a correction that cancels the sag (orange). That needs "
                   f"{si(comp.awg_vpp, 'Vpp')} rather than {si(2 * float(np.max(np.abs(traces.awg_plain))), 'Vpp')} "
                   f"({ratio:.3g} x): the longer the steps compared with tau, the bigger the correction.{capped}")
    else:
        out.append("2. No bias tee: the waveform arrives with its average, and nothing sags.")
    end = "the gate is an open end, which doubles the voltage" if line.open_end else "the line ends in 50 ohm"
    out.append(f"4. The line: cable {line.cable.describe()}; {end}. So the gate sees {line.gain:.3g} x what the "
               f"AWG plays, and the AWG plays {1 / line.gain:.3g} x the gate voltage.")
    if line.blocks_dc:
        if getattr(plan.shape, "dc_shift", False):
            out.append(f"5. dc_shift on: the auxout is moved by the average ({si(comp.dc_shift, 'V')}), so the gate "
                       f"sees the levels as written.")
        else:
            out.append(f"5. dc_shift off: the average ({si(comp.dc_shift, 'V')}) doesn't arrive, so the pulse is "
                       f"centred on V_g. (dc_shift=True moves the auxout by the average instead.)")
    if plan.amplitude_vpp is not None and plan.awg_wave is not None:
        step = plan.amplitude_vpp / 2 ** RESOLUTION * line.gain
        out.append(f"6. The AWG: {si(comp.awg_vpp, 'Vpp')} of its {MAX_VPP:g} Vpp ({100 * comp.awg_vpp / MAX_VPP:.2g} %), "
                   f"at a channel amplitude of {plan.amplitude_vpp:.3g} Vpp. One step of its {RESOLUTION}-bit output is "
                   f"{si(step, 'V')} at the gate ({100 * step / size:.2g} % of the pulse). "
                   f"{si(pattern.sample_rate, 'Sa/s')}: a sample every {si(1 / pattern.sample_rate, 's')}; uploaded as "
                   f"{plan.repeats} period{'s' if plan.repeats > 1 else ''}, {plan.awg_wave.size:,} samples.")
    worst = float(np.max(np.abs(traces.predicted - traces.target)))
    if worst < 1e-4 * size:
        out.append("7. Result: the gate should see what you asked for, to better than 0.01 % of the pulse.")
    else:
        where = " (at the edges: the cable's rounding)" if edge is not None else ""
        out.append(f"7. Result: the gate should see what you asked for to within {si(worst, 'V')} "
                   f"({100 * worst / size:.2g} % of the pulse){where}.")
    return out


def _why_fgen(plan: AwgPlan) -> list[str]:
    shape, line = plan.shape, plan.line
    assert isinstance(shape, FGen)
    out = [f"1. The AWG's function generator: a {shape.shape} of {si(shape.vpp, 'Vpp')} at the gate, "
           f"{si(shape.frequency, 'Hz')}."]
    if plan.amplitude_vpp is not None:
        out.append(f"2. The line's gain at {si(shape.frequency, 'Hz')} is {line.gain_at(shape.frequency):.4g} "
                   f"(cable {line.cable.describe()}{'; open end, x2' if line.open_end else ''}), so the AWG plays "
                   f"{si(plan.amplitude_vpp, 'Vpp')} into 50 ohm.")
    out.append("3. The AWG makes this waveform itself, so it can't be compensated: the gate sees it as the line "
               "lets it through (blue). Sines arrive whole; a square's flat parts tilt through the bias tee, "
               "and its corners are rounded by the cable.")
    return out


def _why_edges(edge: Optional[Edge]) -> str:
    if edge is None:
        return ("Edges: the cable is described as flat, so no rounding is predicted. Give f_3dB, or measured "
                "Bode files, in awg_lines to see it.")
    overshoot = "doesn't overshoot" if edge.overshoot < 1e-3 else f"overshoots by {100 * edge.overshoot:.2g} %"
    return (f"Edges: through the cable a step rises 10-90 % in {si(edge.rise_time, 's')}, {overshoot}, and is "
            f"within 1 % after {si(edge.settled, 's')} (bottom panel; the cable's delay is left out).")


# ---------------------------------------------------------------------------------------------------
# The picture
# ---------------------------------------------------------------------------------------------------

def draw(plan: AwgPlan, figure=None):
    """Draw the preview on `figure` (a new matplotlib Figure if None) and return it."""
    import matplotlib
    from matplotlib.figure import Figure
    traces = traces_for(plan)
    if traces is None:
        reason = plan.problems[0] if plan.problems else "the waveform is on the AWG, not here"
        raise ValueError(f"Nothing to draw: {reason}")
    edge = plan.line.cable.edge()
    style = {"font.family": "sans-serif", "font.sans-serif": ["Segoe UI", "DejaVu Sans"], "font.size": 9,
             "axes.titlesize": 10, "axes.titlelocation": "left", "axes.edgecolor": AXIS, "axes.labelcolor": INK_2,
             "xtick.color": MUTED, "ytick.color": MUTED, "xtick.labelcolor": INK_2, "ytick.labelcolor": INK_2,
             "text.color": INK, "legend.frameon": False, "legend.fontsize": 8}
    with matplotlib.rc_context(style):
        figure = figure if figure is not None else Figure(figsize=(15, 8.5))
        figure.set_facecolor(SURFACE)
        grid = figure.add_gridspec(3, 2, width_ratios=(3, 2), height_ratios=(3, 2, 2), hspace=0.6, wspace=0.08,
                                   left=0.06, right=0.99, top=0.9, bottom=0.07)
        gate_ax = figure.add_subplot(grid[0, 0])
        awg_ax = figure.add_subplot(grid[1, 0], sharex=gate_ax)
        edge_ax = figure.add_subplot(grid[2, 0])
        text_ax = figure.add_subplot(grid[:, 1])
        for ax in (gate_ax, awg_ax, edge_ax):
            _tidy(ax)

        title = f"Pulse '{plan.name}'" if plan.name else "Pulse"
        figure.suptitle(f"{title}: AWG channel {plan.channel} -> {getattr(plan.line, 'gate', 'the gate')}",
                        x=0.06, ha="left", fontsize=12, color=INK)
        _gate_panel(gate_ax, traces)
        _awg_panel(awg_ax, traces, plan)
        _edge_panel(edge_ax, edge)
        text_ax.axis("off")
        text_ax.set_title("Why", color=INK)
        text = "\n\n".join(textwrap.fill(p, width=78) for p in why(plan, edge))
        text_ax.text(0.0, 1.0, text, va="top", ha="left", transform=text_ax.transAxes, fontsize=8.5,
                     linespacing=1.35, color=INK)
    return figure


def _gate_panel(ax, traces: Traces) -> None:
    t_scale, t_unit = _time_unit(traces.times[-1])
    curves = [traces.target, traces.predicted] + ([traces.uncompensated] if traces.uncompensated is not None else [])
    v_scale, v_unit = _volt_unit(max(float(np.max(np.abs(c))) for c in curves))
    t = traces.times / t_scale
    ax.plot(*_thin(t, traces.target / v_scale), color=BLUE_PALE, lw=5, solid_capstyle="butt",
            label="asked for (as it should arrive)")
    if traces.uncompensated is not None:
        ax.plot(*_thin(t, traces.uncompensated / v_scale), color=MUTED, lw=1, label="without compensation")
    ax.plot(*_thin(t, traces.predicted / v_scale), color=BLUE, lw=1.5, label="predicted at the gate")
    _shade_markers(ax, t, traces)
    ax.set_title("At the gate", color=INK)
    ax.set_ylabel(f"gate - V_g ({v_unit})")
    ax.set_xlabel(f"time ({t_unit})")
    ax.legend(loc="lower right", bbox_to_anchor=(1.0, 1.0), ncol=4)


def _awg_panel(ax, traces: Traces, plan: AwgPlan) -> None:
    t_scale, t_unit = _time_unit(traces.times[-1])
    peak = float(np.max(np.abs(traces.awg)))
    near_limit = peak > 0.3 * MAX_VPP / 2
    v_scale, v_unit = _volt_unit(MAX_VPP / 2 if near_limit else peak)
    t = traces.times / t_scale
    if traces.awg_plain is not None:
        ax.plot(*_thin(t, traces.awg_plain / v_scale), color=MUTED, lw=1, label="plain (only scaled)")
    label = "compensated" if traces.awg_plain is not None else "what the AWG plays"
    ax.plot(*_thin(t, traces.awg / v_scale), color=ORANGE, lw=1.5, label=label)
    _shade_markers(ax, t, traces, legend=False)
    if near_limit:
        for sign in (1, -1):
            ax.axhline(sign * MAX_VPP / 2 / v_scale, color=INK_2, lw=0.8)
        ax.text(0.0, MAX_VPP / 2 / v_scale, " AWG limit", va="bottom", ha="left", color=INK_2, fontsize=8,
                transform=ax.get_yaxis_transform())
    ax.set_title("The AWG plays (into 50 ohm)", color=INK)
    ax.set_ylabel(f"AWG output ({v_unit})")
    ax.set_xlabel(f"time ({t_unit})")
    ax.legend(loc="lower right", bbox_to_anchor=(1.0, 1.0), ncol=2)


def _edge_panel(ax, edge: Optional[Edge]) -> None:
    ax.set_title("One edge, zoomed: a step through the cable", color=INK)
    if edge is None:
        ax.text(0.5, 0.5, "The cable is described as flat: no rounding of the edges is predicted.\n"
                          "Give f_3dB, or measured Bode files, in awg_lines to see it.",
                ha="center", va="center", transform=ax.transAxes, color=INK_2)
        ax.set_xticks([])
        ax.set_yticks([])
        return
    window = min(max(2 * edge.settled, 10 * edge.rise_time), float(edge.times[-1]) / 2)
    shown = (edge.times >= -0.15 * window) & (edge.times <= window)
    t_scale, t_unit = _time_unit(window)
    t = edge.times[shown] / t_scale
    ax.plot(t, 100 * (edge.times[shown] >= 0), color=BLUE_PALE, lw=5, solid_capstyle="butt", label="a step, as asked")
    ax.plot(t, 100 * edge.response[shown], color=BLUE, lw=1.5, label="at the gate, through the cable")
    ax.plot([edge.t10 / t_scale, edge.t90 / t_scale], [10, 90], "o", color=INK, ms=4, zorder=5)
    ax.annotate(f"10-90 %: {si(edge.rise_time, 's')}", (edge.t90 / t_scale, 90), xytext=(8, -14),
                textcoords="offset points", color=INK, fontsize=8)
    ax.set_ylabel("% of the step")
    ax.set_xlabel(f"time from the step ({t_unit})")
    ax.legend(loc="lower right", bbox_to_anchor=(1.0, 1.0), ncol=2)


def _shade_markers(ax, t: np.ndarray, traces: Traces, legend: bool = True) -> None:
    """Shade where each marker is high (at most 50 stretches each)."""
    for marker, colour, label in ((traces.marker1, AQUA, "marker 1 high"), (traces.marker2, VIOLET, "marker 2 high")):
        if not marker.any():
            continue
        high = np.concatenate([[0], (marker > 0).astype(int), [0]])
        starts, stops = np.flatnonzero(np.diff(high) == 1), np.flatnonzero(np.diff(high) == -1)
        step = t[1] - t[0] if t.size > 1 else 0.0
        for k, (a, b) in enumerate(list(zip(starts, stops))[:50]):
            ax.axvspan(t[a], t[b - 1] + step, color=colour, alpha=0.14, lw=0,
                       label=label if legend and k == 0 else None)


def _tidy(ax) -> None:
    ax.set_facecolor(SURFACE)
    ax.grid(True, color=GRID, lw=0.6)
    ax.set_axisbelow(True)
    for side in ("top", "right"):
        ax.spines[side].set_visible(False)


def _thin(t: np.ndarray, y: np.ndarray):
    """At most ~MAX_POINTS points to draw, keeping the lowest and highest of each bucket (so no peak is lost)."""
    if y.size <= MAX_POINTS:
        return t, y
    k = int(np.ceil(y.size / (MAX_POINTS // 2)))
    m = y.size // k * k
    ys, ts = y[:m].reshape(-1, k), t[:m].reshape(-1, k)
    rows = np.arange(ys.shape[0])
    low, high = ys.argmin(axis=1), ys.argmax(axis=1)
    first, second = np.minimum(low, high), np.maximum(low, high)
    return (np.column_stack([ts[rows, first], ts[rows, second]]).ravel(),
            np.column_stack([ys[rows, first], ys[rows, second]]).ravel())


def _time_unit(seconds: float):
    for scale, unit in ((1.0, "s"), (1e-3, "ms"), (1e-6, "µs"), (1e-9, "ns")):
        if seconds >= scale:
            return scale, unit
    return 1e-12, "ps"


def _volt_unit(volts: float):
    for scale, unit in ((1.0, "V"), (1e-3, "mV")):
        if volts >= scale:
            return scale, unit
    return 1e-6, "µV"
