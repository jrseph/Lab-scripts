"""
The safe order at the start and the end of a measurement, by the kind of each control (engine/controls.py), in one
place (docs/design_controls.md, stage 2). Used by run_sweep (engine/sweep.py), and by the queue when it makes
everything safe again after a lost connection (engine/queue.py).

THE START (START below; nothing is on yet, apart from what a measurement before left):
    the slow ones to their first values: the field, then the fridge (each settled before the next)
    -> every gate to its first value
    -> the pulse on (then the tee settles, 10 tau)
    -> every bias output on at 0 V, then to its first value

THE END:
    (if the run stopped: the magnet told to HOLD first: it would otherwise keep ramping on its own)
    -> every bias to 0 V, then its output off
    -> the pulse off (the AWG's output off, and the AWG stopped)
    -> every gate to its end value: only once every bias is at 0 V and the pulse is known to be off
    -> (only if the run completed) the slow ones to their end values: the fridge, then the field (the reverse of
       the start). After a stop they are left where they are (the magnet holding, DECS keeping the last setpoint).

Each caller says how each of ITS controls is brought to its first value (a Starting) and left (a Leaving: its
steps, in core/safety.run_cleanup's form); this module only puts them in order. With one bias and one gate, as
today, this is exactly the order written out by name before (tests/test_safe_order.py).
"""

from dataclasses import dataclass, field
from typing import Callable, Optional

START = ("slow", "gate", "pulse", "bias")      # "pulse": the AWG's output on (not a control: the pulse itself)
MOVED = ("slow", "gate", "bias")               # the kinds that have a place in the order (time and the pulse's
                                               # settings have none: nothing is set, or the pulse itself changes)


def _known(kind: str) -> None:
    """A control of another kind would silently never be set, or never be made safe: refused when it is declared
    (before anything moves), never in the middle of a cleanup."""
    if kind not in MOVED:
        raise ValueError(f"A control of kind {kind!r} has no place in the safe order (engine/safe_order.py): "
                         f"only {', '.join(MOVED)}.")


@dataclass
class Starting:
    """How one control used by a measurement is brought to its first value at the start."""
    kind: str                     # "slow", "gate" or "bias" (engine/controls.py)
    to_first: Callable            # e.g. the gate to its first value; a bias: its output on at 0 V, then to its first

    def __post_init__(self):
        _known(self.kind)


def start(starting: list, pulse_on: Optional[Callable] = None) -> None:
    """Bring every control used to its first value, in the order of START. starting: one per control, the slow ones
    in their own order (the field, then the fridge). pulse_on: switches the pulse on and waits for it to settle
    (None without a pulse)."""
    for kind in START:
        if kind == "pulse":
            if pulse_on is not None:
                pulse_on()
        else:
            for control in starting:
                if control.kind == kind:
                    control.to_first()


@dataclass
class Leaving:
    """How one control used by a measurement is left at its end."""
    kind: str                     # "bias", "gate" or "slow" (engine/controls.py)
    steps: list                   # run_cleanup steps: a bias to 0 V, then off; a gate or a slow one to its end value
    if_stopped: list = field(default_factory=list)   # a slow one: done FIRST if the run stopped (the magnet: HOLD)
    at_zero: Optional[Callable] = None               # a bias: raises unless it is at 0 V (every gate waits for it)

    def __post_init__(self):
        _known(self.kind)


def end_steps(leaving: list, completed: bool, pulse_off: list = (), pulse_is_off: Optional[Callable] = None) -> list:
    """The cleanup steps for core/safety.run_cleanup, in the safe order (the module docstring).
    leaving: one per control the measurement used, in the order they were set at the start (the slow ones: the
    field, then the fridge). pulse_off: the steps that switch the pulse off (none without a pulse); pulse_is_off:
    raises unless the pulse is known to be off."""
    def of(kind):
        return [control for control in leaving if control.kind == kind]

    steps = [] if completed else [step for control in leaving for step in control.if_stopped]
    steps += [step for bias in of("bias") for step in bias.steps]
    steps += list(pulse_off)
    checks = [bias.at_zero for bias in of("bias") if bias.at_zero is not None]
    if pulse_is_off is not None:
        checks.append(pulse_is_off)
    steps += [(description, _after(checks, move), *rest) for gate in of("gate")
              for description, move, *rest in gate.steps]
    if completed:
        steps += [step for slow in reversed(of("slow")) for step in slow.steps]
    return steps


def _after(checks: list, move: Callable) -> Callable:
    """move(), once every check has passed (a check raises if not: then the step fails and nothing moves)."""
    def guarded():
        for check in checks:
            check()
        move()
    return guarded


def mfli_leaving(outputs, end_gate_value: Optional[float], named: Optional[dict] = None) -> list:
    """The MFLI's bias and gate (instrument_helpers/outputs.py's MFLIOutputs). end_gate_value None: the gate is left
    where it is. named: the outputs in more_outputs the measurement uses, in the wiring's order -> a gate's end value
    (a bias's: None; it goes to 0 V, and an auxout has no switch). Each gate waits for every bias to be at 0 V."""
    named = named or {}
    biases = [name for name in named if outputs.wiring.kind_of(name) == "bias"]
    gates = [name for name in named if outputs.wiring.kind_of(name) == "gate"]
    leaving = [Leaving("bias", steps=[("Ramp bias to 0 V", lambda: outputs.V_sd(0.0)),
                                      ("Switch bias output off", outputs.bias_off)],
                       at_zero=outputs.require_bias_zero)]
    leaving += [Leaving("bias", steps=[(f"Ramp {name} to 0 V", lambda name=name: outputs.named[name](0.0))],
                        at_zero=lambda name=name: outputs.require_named_zero(name)) for name in biases]
    if end_gate_value is not None:
        leaving.append(Leaving("gate", steps=[("Ramp gate to end value", lambda: outputs.V_g(end_gate_value))]))
    leaving += [Leaving("gate", steps=[(f"Ramp {name} to its end value ({named[name]:g} V)",
                                        lambda name=name: outputs.named[name](named[name]))]) for name in gates]
    return leaving
