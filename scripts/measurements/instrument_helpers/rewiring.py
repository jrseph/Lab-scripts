"""
Re-cabling safety for the MFLI outputs.

check_wiring() runs at the start of every main.py run (after connecting to the MFLI, before any
setting is changed). It compares the wiring in my_setup/device.py with the wiring last CONFIRMED on this PC:

  - unchanged:  one line, nothing else happens;
  - changed:    shows before/now, reads every output LIVE, makes the outputs whose role changes safe
                (DC ramped to 0, sigout off) before any cable is touched, tells you what to re-cable,
                and waits for you to type 'rewired';
  - unknown (first run on this PC, or a record from another computer): shows the wiring and the live
                outputs, and asks whether the cables already match ([c]) or you need to re-cable ([r]).

Rules, as for the measurements:
  - output voltages are always read from the instrument, never assumed;
  - each ramp uses the most cautious step size of what that output WAS and WILL BE
    (unknown: the smallest configured step, as output volts);
  - every gate stays 'outside' every bias: bias outputs go to 0 before gate outputs, by kind (the outputs named in
    more_outputs too).
Outputs are shown by their names on the MFLI's panel, with the code's: "Aux Out 3 (aux2)".
"""

import logging
import math

from config.wiring import STEP_KEYS, Wiring, connector
from config.wiring_state import load_record, output_kinds, output_roles, same_cabling, save_record
from core import ask
from core.safety import UserAbort, ctrl_c_guard
from measurements.instrument_helpers.mfli import (BIAS_ZERO_TOL, _aux_is_manual, ramp_DC_offset_mfli,
                                                  take_manual_control)

OUTPUTS = ("sigout", "aux0", "aux1", "aux2", "aux3")


# ---------------------------------------------------------------- reading the outputs

def read_outputs(mfli) -> dict:
    """The live state of every MFLI output."""
    s = mfli.sigouts[0]
    state = {"sigout": {"on": bool(s.on()), "offset": float(s.offset()), "ac": bool(s.enables[0].value())}}
    for i in range(4):
        a = mfli.auxouts[i]
        try:
            manual = _aux_is_manual(a)
        except Exception:
            manual = None
        state[f"aux{i}"] = {"manual": manual, "offset": float(a.offset())}
    return state


def describe_output(name: str, st: dict) -> str:
    if name == "sigout":
        if not st["on"]:
            return "OFF"
        return f"ON, offset {st['offset']:.4g} V, AC {'on' if st['ac'] else 'off'}"
    if st["manual"] is False:
        return "demodulator mode (voltage not known)"
    return f"manual, {st['offset']:.4g} V"


def is_safe(name: str, st: dict) -> bool:
    """Safe to (un)plug: the sigout is OFF; an auxout is in manual mode at 0 V."""
    if name == "sigout":
        return not st["on"]
    return st["manual"] is True and abs(st["offset"]) <= BIAS_ZERO_TOL


# ---------------------------------------------------------------- step sizes and order

def _role_step(role: str, wiring: Wiring, steps: dict):
    """(step, pause) in OUTPUT volts for the DC of a role or a named output, or None if it has no DC (V_ac) or no step
    is given. A named output's own steps (<name>_increment, <name>_pause) if given, else its kind's; a bias's step
    is in V at the device, so it is multiplied by its divider."""
    kind = wiring.kind_of(role)
    if kind is None:
        return None
    increment_key, pause_key = STEP_KEYS[kind]
    own = role in wiring.more_outputs
    increment = steps.get(f"{role}_increment", steps.get(increment_key)) if own else steps.get(increment_key)
    if increment is None:
        return None
    pause = steps.get(f"{role}_pause", steps.get(pause_key, 0.05)) if own else steps.get(pause_key, 0.05)
    return float(increment) * (wiring.divider(role) if kind == "bias" else 1.0), float(pause)


def cautious_step(steps: dict):
    """The smallest configured step (taken as output volts) and the longest pause, the named outputs' own included:
    for outputs of unknown role."""
    values = [float(v) for k, v in steps.items() if k in ("gate_increment", "bias_increment")
              or (k.startswith("V_") and k.endswith("_increment"))] or [0.01]
    pauses = [float(v) for k, v in steps.items() if k in ("gate_pause", "bias_pause")
              or (k.startswith("V_") and k.endswith("_pause"))] or [0.05]
    return min(values), max(pauses)


def ramp_plan(output: str, old_wiring, old_steps: dict, new_wiring, new_steps: dict):
    """(step, pause) for ramping `output` to 0: the most cautious of what it was and what it will be."""
    candidates = []
    for wiring, steps in ((old_wiring, old_steps), (new_wiring, new_steps)):
        if wiring is None:
            continue
        for role in output_roles(wiring)[output]:
            rs = _role_step(role, wiring, steps)
            if rs is not None and rs[0] > 0:
                candidates.append(rs)
    if old_wiring is None or not candidates:
        candidates.append(cautious_step(new_steps or old_steps))
    return min(c[0] for c in candidates), max(c[1] for c in candidates)


def order_outputs(outputs, old_wiring) -> list:
    """Bias outputs first, gate outputs last (every gate stays 'outside' every bias), by kind, the named outputs'
    too. Unknown: sigout first."""
    kinds = output_kinds(old_wiring)
    def key(o):
        if old_wiring is None:
            return (0 if o == "sigout" else 1, o)
        return (0 if "bias" in kinds[o] else (2 if "gate" in kinds[o] else 1), o)
    return sorted(outputs, key=key)


def make_outputs_safe(mfli, outputs, plan: dict) -> list[str]:
    """
    Ramp the DC of each output to 0 in the given order; for the sigout, then switch the AC and the
    output off. Returns a list of problems (outputs that could not be made safe).
    """
    problems = []
    for name in outputs:
        step, pause = plan[name]
        if name == "sigout":
            s = mfli.sigouts[0]
            if s.on():
                logging.info(f"Ramping the sigout offset to 0 V (steps of {step:g} V)...")
                ramp_DC_offset_mfli(s, 0.0, increment=step, pause_time=pause)
                s.enables[0].value(False)
                s.on(False)
        else:
            a = mfli.auxouts[int(name[3])]
            if not _aux_is_manual(a):
                try:
                    take_manual_control(mfli, int(name[3]))     # asks first if the switch would make it jump
                except RuntimeError as e:
                    problems.append(f"{name}: {e}")
                    continue
            logging.info(f"Ramping {name} to 0 V (steps of {step:g} V)...")
            ramp_DC_offset_mfli(a, 0.0, increment=step, pause_time=pause)
    return problems


# ---------------------------------------------------------------- what to show the user

def _route_text(wiring, role) -> str:
    """Where a role or a named output comes from, by the connector's name, e.g. "Aux Out 3 (aux2) /10"; "-" if the
    wiring hasn't got it, "unknown" if the wiring isn't known."""
    if wiring is None:
        return "unknown"
    try:
        route = wiring.route_of(role)
    except KeyError:
        return "-"
    if route.kind == "sigout":
        where = "Signal Output"
    elif route.kind == "aux":
        where = connector(route.label)
    else:                                               # an auxout added onto the Signal Output
        where = f"{connector(f'aux{route.aux_index}')} + add"
    div = wiring.divider(role)
    return where + (f" /{div:g}" if div != 1 else "")


def _wiring_table(old, new, old_label: str) -> str:
    described = [("V_sd", "V_sd (DC)"), ("V_ac", "V_ac (AC)"), ("V_g", "V_g")]
    for wiring in (old, new):
        for name, named in (wiring.more_outputs.items() if wiring is not None else ()):
            if name not in [role for role, _ in described]:
                described.append((name, f"{name} ({named.kind})"))
    width = max(12, *(len(desc) for _, desc in described))
    rows = [f"    {'':{width}s} {old_label:40s} now (my_setup/device.py)"]
    for role, desc in described:
        rows.append(f"    {desc:{width}s} {_route_text(old, role):40s} {_route_text(new, role)}")
    return "\n".join(rows)


def _connect_text(output: str, wiring: Wiring) -> str:
    """What a (new) output should be connected to."""
    roles = output_roles(wiring)[output]
    if not roles:
        return "nothing (disconnect it, or leave it unused at 0 V)"
    parts = []
    if "V_sd" in roles:
        route, div = wiring.V_sd, wiring.divider("V_sd")
        through = f" through the /{div:g} divider" if div != 1 else ""
        if route.kind == "aux_add" and output != "sigout":
            parts.append("Aux In 1 on the MFLI (its DC is added onto the sigout)")
        elif route.kind == "aux":
            parts.append(f"the DC input of the summing box (the DC bias){through}")
        else:
            parts.append(f"the device's bias (source) line{through}" +
                         (" - carries both the DC bias and the AC excitation" if "V_ac" in roles else ""))
    if "V_ac" in roles and "V_sd" not in roles:
        div = wiring.divider("V_ac")
        parts.append("the AC input of the summing box (the excitation)" + (f", through the /{div:g} divider" if div != 1 else ""))
    if "V_g" in roles:
        parts.append("the gate")
    for name in roles:
        if name in wiring.more_outputs:
            if wiring.kind_of(name) == "bias":
                div = wiring.divider(name)
                parts.append(f"{name}'s line (a bias" + (f", through the /{div:g} divider" if div != 1 else "") + ")")
            else:
                parts.append(f"{name}'s line (a gate)")
    return "; ".join(parts)


def _output_signature(output: str, wiring) -> list:
    """Everything about an output that a re-cable would change: its roles and named outputs, their kinds, how they're
    routed, dividers."""
    if wiring is None:
        return None
    return sorted((name, str(wiring.kind_of(name)), wiring.route_of(name).label, wiring.divider(name))
                  for name in output_roles(wiring)[output])


def _bring_to_safe(mfli, must_be_safe, old_wiring, old_steps, new_wiring, new_steps) -> None:
    """Loop until every output in must_be_safe is safe: [r] ramp, [m] fix by hand, [a] abort."""
    while True:
        state = read_outputs(mfli)
        unsafe = [o for o in must_be_safe if not is_safe(o, state[o])]
        # Every gate outside every bias: if a gate's output has to move, every bias output must be made safe first
        # (by kind: the named outputs' too)
        old_kinds = output_kinds(old_wiring)
        added_for_gate = []
        if any("gate" in old_kinds[o] for o in unsafe):
            added_for_gate = [o for o in OUTPUTS if "bias" in old_kinds[o] and not is_safe(o, state[o]) and o not in unsafe]
            unsafe += added_for_gate
        if not unsafe:
            return
        unsafe = order_outputs(unsafe, old_wiring)
        plan = {o: ramp_plan(o, old_wiring, old_steps, new_wiring, new_steps) for o in unsafe}
        lines = ["\n  Before touching any cables, these outputs must be at 0 V (the sigout OFF):"]
        for o in unsafe:
            step, pause = plan[o]
            n = math.ceil(abs(state[o]["offset"]) / step) if step > 0 else 0
            why = "   (the bias: so the gate is never moved with the bias on)" if o in added_for_gate else ""
            lines.append(f"    {connector(o):16s} {describe_output(o, state[o]):40s} -> ramp to 0 in steps of {step:g} V "
                         f"(~{n * pause:.1f} s){why}")
        lines.append("  [r] ramp them to 0 now, in that order\n"
                     "  [m] I'll do it myself (LabOne...), then re-check\n"
                     "  [a] abort")
        choice = ask.choose("wiring_make_safe", "\n".join(lines), options=("r", "m", "a"), prompt="Choose r / m / a: ",
                            safe="a")
        if choice == "r":
            for problem in make_outputs_safe(mfli, unsafe, plan):
                ask.tell(f"--> Could not make safe: {problem}. Choose m once you have, or a.")
        elif choice == "m":
            ask.wait("wiring_fix_by_hand", "Make the outputs safe, then press Enter to re-check: ")
        else:   # "a"
            raise UserAbort("wiring change not completed; outputs left as they are")


def _ask_rewired(outputs, new_wiring) -> None:
    lines = ["\n  Now connect the cables to match the NEW wiring:"]
    for o in outputs:
        lines.append(f"    {connector(o):16s} -> {_connect_text(o, new_wiring)}")
    reply = ask.text("wiring_rewired", "Type 'rewired' when the cables match (anything else aborts): ",
                     message="\n".join(lines), safe="")
    if reply.strip().lower() != "rewired":
        raise UserAbort("re-cabling not confirmed")


# ---------------------------------------------------------------- the check itself

@ctrl_c_guard()   # Ctrl+C stops any ramp in progress and aborts the run; further presses are ignored
def check_wiring(mfli, wiring: Wiring, voltage_steps: dict) -> None:
    """Compare the wiring in my_setup/device.py with the last confirmed one, and handle a change safely (see module docstring)."""
    record, reason = load_record()
    old = record.wiring if record is not None else None
    old_steps = record.voltage_steps if record is not None else {}

    if record is not None and same_cabling(old, wiring):
        logging.info(f"Wiring unchanged since it was confirmed on {record.confirmed}.")
        if record.voltage_steps != voltage_steps:
            save_record(wiring, voltage_steps, confirmed=record.confirmed)   # keep the ramp settings current
        return

    state = read_outputs(mfli)
    old_roles, new_roles = output_roles(old), output_roles(wiring)

    if record is None:
        lines = ["\n" + "=" * 22 + " WIRING NOT YET CONFIRMED ON THIS PC " + "=" * 22,
                 f"  ({reason})",
                 _wiring_table(None, wiring, "before"),
                 "\n  Outputs right now:"]
        for o in OUTPUTS:
            lines.append(f"    {connector(o):16s} {describe_output(o, state[o]):40s} will be: "
                         f"{'+'.join(new_roles[o]) or 'unused'}")
        lines.append("  [c] the cables already match this wiring - continue (nothing is moved)\n"
                     "  [r] I need to re-cable first: make the outputs safe, then re-cable\n"
                     "  [a] abort")
        choice = ask.choose("wiring_unknown", "\n".join(lines), options=("c", "r", "a"), prompt="Choose c / r / a: ",
                            safe="a")
        if choice == "a":
            raise UserAbort("wiring not confirmed")
        if choice == "r":
            _bring_to_safe(mfli, list(OUTPUTS), None, {}, wiring, voltage_steps)
            _ask_rewired([o for o in OUTPUTS if new_roles[o]], wiring)
    else:
        involved = [o for o in OUTPUTS if _output_signature(o, old) != _output_signature(o, wiring)]
        lines = ["\n" + "=" * 26 + " WIRING CHANGE DETECTED " + "=" * 26,
                 _wiring_table(old, wiring, f"before (confirmed {record.confirmed})"),
                 "\n  Outputs whose role changes, and what they are doing right now:"]
        for o in involved:
            lines.append(f"    {connector(o):16s} {'+'.join(old_roles[o]) or 'unused':>10s} -> "
                         f"{'+'.join(new_roles[o]) or 'unused':10s} {describe_output(o, state[o])}")
        ask.tell("\n".join(lines))
        _bring_to_safe(mfli, involved, old, old_steps, wiring, voltage_steps)
        _ask_rewired(involved, wiring)

    save_record(wiring, voltage_steps)
    logging.info(f"Wiring confirmed and saved for this PC: {wiring.describe()}")
