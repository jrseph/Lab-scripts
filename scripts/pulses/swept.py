"""
A pulse whose settings a measurement sweeps (pulse.<setting> axes, see pulses/settings.py): every value worked
out and checked before anything moves.

    swept, problems, warnings = plan_swept_pulse("square", pulses, awg_lines, {"high": [0.0, 2e-3, ...]})
    swept.plan_for({"high": 2e-3})          # what the AWG plays for that value (an AwgPlan)
    swept.gate_problems(gate_values, limits)
    swept.summary()

- With two swept settings, every combination is worked out.
- AWG mode: ONE channel amplitude for the whole sweep, the largest any value needs, so the AWG's scaling
  never changes during the run. (With it, the smallest pulses may be coarse: that is warned about.)
- The gate limits count, besides each pulse's own range, the step when one pulse replaces the next: the
  bias tee's charge from the old pattern and the new one can add, so up to the two switching margins
  together, for a few tau.
"""

import itertools
from dataclasses import dataclass
from typing import Optional

import numpy as np

from core.utils import si
from pulses.for_awg import AwgPlan, Shape, _offset, find_pulse, for_awg, gate_limit_problems, resolution_warning
from pulses.lines import Line
from pulses.settings import PREFIX, changed, names, unit_of

MAX_VALUES_WITH_WARNINGS = 3      # the warnings of this many values are shown; the rest are counted


@dataclass
class SweptPulse:
    """Every value of a swept pulse, worked out (see the module docstring)."""
    name: str
    base: Shape                         # the pulse as written in my_setup/pulses.py
    line: Line
    channel: int
    settings: list[str]                 # the swept settings, in order, e.g. ["high"]
    values: dict[str, list[float]]      # each setting's values, in the order first met
    plans: dict[tuple, AwgPlan]         # one per combination that could be worked out, keyed by plan_key()
    amplitude_vpp: Optional[float] = None   # AWG mode: the one channel amplitude for the whole sweep

    def plan_key(self, values: dict) -> tuple:
        return tuple(float(values[setting]) for setting in self.settings)

    def plan_for(self, values: dict) -> AwgPlan:
        """The plan for these values of the swept settings ({setting: value})."""
        return self.plans[self.plan_key(values)]

    def ranges(self) -> str:
        """e.g. "high from 0 to 10 mV (11 values)"."""
        parts = []
        for setting in self.settings:
            values, unit = self.values[setting], unit_of(setting)
            parts.append(f"{setting} from {si(min(values), unit)} to {si(max(values), unit)} ({len(values)} values)")
        return ", ".join(parts)

    def gate_problems(self, gate_values, limits: tuple[float, float]) -> list[str]:
        """Like AwgPlan.gate_problems, over every value, counting the step when the pulse changes."""
        plans = [plan for plan in self.plans.values() if plan.gate_low is not None and plan.gate_high is not None]
        if not plans:
            return []
        margin = max(plan.switching_margin for plan in plans)
        return gate_limit_problems(f"Pulse '{self.name}' ({self.ranges()})", gate_values,
                                   min(plan.gate_low for plan in plans), max(plan.gate_high for plan in plans),
                                   2 * margin if len(plans) > 1 else margin, limits,
                                   "each time the pulse changes or the AWG output is switched")

    def summary(self) -> str:
        """One line, e.g. for the confirmation screen."""
        plans = list(self.plans.values())
        where = f"AWG channel {self.channel} -> {getattr(self.line, 'gate', 'the gate')}"
        known = [plan for plan in plans if plan.gate_low is not None and plan.gate_high is not None]
        gate = (f"; the gate from {_offset(min(p.gate_low for p in known))} to "
                f"{_offset(max(p.gate_high for p in known))}" if known else "")
        if plans and plans[0].mode == "fgen":
            amplitudes = [plan.amplitude_vpp for plan in plans if plan.amplitude_vpp is not None]
            awg = f"; AWG up to {si(max(amplitudes), 'Vpp')} (function generator)" if amplitudes else ""
        else:
            needed = [plan.compensated.awg_vpp for plan in plans if plan.compensated is not None]
            rate = next((plan.sample_rate for plan in plans if plan.sample_rate), None)
            awg = (f"; AWG up to {si(max(needed), 'Vpp')} at {si(rate, 'Sa/s')}, channel amplitude "
                   f"{self.amplitude_vpp:.3g} Vpp throughout" if needed and rate and self.amplitude_vpp else "")
        return f"'{self.name}', {where}: {self.ranges()}{gate}{awg}"


def plan_swept_pulse(name: str, pulses: Optional[dict], awg_lines: Optional[dict],
                     sweeps: dict[str, list[float]]) -> tuple[Optional[SweptPulse], list[str], list[str]]:
    """
    The pulse `name` from my_setup/pulses.py, worked out for every value of the swept settings ({setting: values}).
    Returns (swept, problems, warnings); swept is None if the pulse or its line can't be found, or a swept
    setting doesn't exist.
    """
    found, problems = find_pulse(name, pulses, awg_lines)
    if found is None:
        return None, problems, []
    shape, line, channel = found
    available = names(shape)
    unknown = [setting for setting in sweeps if setting not in available]
    if unknown:
        listed = f"Its settings are: {', '.join(available)}." if available else "It has none that can be swept."
        return None, [f"{PREFIX}{setting}: pulse '{name}' ({type(shape).__name__}) has no setting '{setting}'. "
                      f"{listed}" for setting in unknown], []

    settings = list(sweeps)
    values = {setting: list(dict.fromkeys(float(v) for v in sweeps[setting])) for setting in settings}
    plans, labelled = {}, []
    for combination in itertools.product(*(values[setting] for setting in settings)):
        these = dict(zip(settings, combination))
        label = ", ".join(f"{PREFIX}{s} = {si(v, unit_of(s))}" for s, v in these.items())
        try:
            plan = for_awg(changed(shape, these), line, channel=channel, name=name)
        except ValueError as e:
            problems.append(f"Pulse '{name}': {e}")
            continue
        problems += [f"Pulse '{name}' with {label}: {problem}" for problem in plan.problems]
        plans[combination] = plan
        labelled.append((label, plan))

    swept = SweptPulse(name=name, base=shape, line=line, channel=channel, settings=settings, values=values, plans=plans)
    _one_amplitude(swept)

    with_warnings = [(label, plan) for label, plan in labelled if plan.warnings]
    warnings = [f"Pulse '{name}' with {label}: {warning}"
                for label, plan in with_warnings[:MAX_VALUES_WITH_WARNINGS] for warning in plan.warnings]
    if len(with_warnings) > MAX_VALUES_WITH_WARNINGS:
        warnings.append(f"Pulse '{name}': {len(with_warnings) - MAX_VALUES_WITH_WARNINGS} more values have warnings "
                        f"too (not shown).")
    return swept, problems, warnings


def _one_amplitude(swept: SweptPulse) -> None:
    """AWG mode: give every value the same channel amplitude (the largest needed), and redo the resolution
    warnings with it."""
    playable = [plan for plan in swept.plans.values() if plan.mode == "awg" and plan.amplitude_vpp is not None]
    if not playable:
        return
    common = max(plan.amplitude_vpp for plan in playable)
    swept.amplitude_vpp = common
    for plan in playable:
        size = float(np.ptp(plan.pattern.gate_wave)) if plan.pattern is not None else 0.0
        own = resolution_warning(size, plan.amplitude_vpp, swept.line.gain)
        if own in plan.warnings:
            plan.warnings.remove(own)
        plan.amplitude_vpp = common
        coarse = resolution_warning(size, common, swept.line.gain)
        if coarse:
            plan.warnings.append(coarse)
