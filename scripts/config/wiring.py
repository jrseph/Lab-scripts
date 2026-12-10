"""
The wiring: which MFLI output plays which role, the outputs you name yourself, and the divider on each output.

Set in my_setup/device.py:
    wiring       = "standard"        # a preset name from config/wiring_presets.py, or a dict of roles
    more_outputs = {"V_h": {"kind": "bias", "output": "aux2"}}   # more outputs, under names you choose (or {})
    dividers     = {"sigout": 1000}  # V at the output / V at the device, per OUTPUT (1 = no divider)

resolve_wiring() turns that into a validated Wiring, and refuses anything inconsistent before any
instrument is touched. See config/wiring_presets.py for the roles and output names.

The code names the auxouts aux0..aux3; the MFLI's panel and LabOne number them from 1 (Aux Out 1..4). Anything shown
to you about cabling gives both: connector("aux2") == "Aux Out 3 (aux2)".

More outputs (docs/design_controls.md, stage 4): each a bias or a gate, as V_sd and V_g are, on an auxout that
nothing else uses (DC only: the Signal Output carries V_sd's AC excitation, and Aux In 1's "add" is V_sd's).
A bias is in volts at the device, so its output's divider must be given; a gate is in volts at its output. A
divider other than 1 is refused anywhere it wouldn't be applied: only the outputs that carry a bias or the
excitation take one (not a gate's, not an unused output, not the auxout whose DC is added onto the Signal Output).
"""

import difflib
import json
import re
from typing import Literal, Optional

from pydantic import BaseModel, ValidationError, model_validator

from config.wiring_presets import WIRING_PRESETS

OUTPUT_NAMES = ("sigout", "aux0", "aux1", "aux2", "aux3")
ROLES = ("V_sd", "V_ac", "V_g")          # the wiring's three roles (config/wiring_presets.py)
KINDS = ("bias", "gate")                 # what an output in more_outputs is: as V_sd and V_g are
STEP_KEYS = {"bias": ("bias_increment", "bias_pause"), "gate": ("gate_increment", "gate_pause")}   # voltage_steps
LIMIT_KEYS = ("V_sd", "V_g", "T_mc", "P_mc")   # device_limits, besides the outputs in more_outputs (V_sd's, V_g's:
                                         # instrument_helpers/outputs.py; T_mc's, P_mc's: instrument_helpers/temperature.py)
BIAS_LIMITS = (-0.5, 0.5)                # V AT THE DEVICE: a bias's limits when device_limits doesn't give its own
AUXOUT_RANGE = (-10.0, 10.0)             # V, the hardware range of the MFLI's auxouts (a gate's limits without its own)
_ON_THE_PANEL = {"sigout": "Signal Output", "aux0": "Aux Out 1", "aux1": "Aux Out 2", "aux2": "Aux Out 3",
                 "aux3": "Aux Out 4"}


def connector(output: str) -> str:
    """An MFLI output as its panel and LabOne name it, with the code's name for an auxout (one lower):
    connector("aux2") == "Aux Out 3 (aux2)", connector("sigout") == "Signal Output"."""
    return _ON_THE_PANEL[output] if output == "sigout" else f"{_ON_THE_PANEL[output]} ({output})"


class Route(BaseModel):
    """Where one role comes from: the sigout, an auxout, or an auxout added onto the sigout."""
    kind: Literal["sigout", "aux", "aux_add"]
    aux_index: Optional[int] = None

    @classmethod
    def parse(cls, text: str) -> "Route":
        t = str(text).strip().lower().replace(" ", "")
        if t == "sigout":
            return cls(kind="sigout")
        m = re.fullmatch(r"aux([0-3])(\+add)?", t)
        if m:
            return cls(kind="aux_add" if m.group(2) else "aux", aux_index=int(m.group(1)))
        raise ValueError(f"Unknown output {text!r}: use 'sigout', 'aux0'..'aux3', or (for V_sd only) 'auxN+add'.")

    @property
    def label(self) -> str:
        return {"sigout": "sigout", "aux": f"aux{self.aux_index}", "aux_add": f"aux{self.aux_index}+add"}[self.kind]

    @property
    def device_output(self) -> str:
        """The BNC that actually leads to the device (an added aux leaves through the sigout)."""
        return f"aux{self.aux_index}" if self.kind == "aux" else "sigout"

    @property
    def driven_outputs(self) -> set:
        """Every MFLI output this role drives."""
        if self.kind == "sigout":
            return {"sigout"}
        if self.kind == "aux":
            return {f"aux{self.aux_index}"}
        return {f"aux{self.aux_index}", "sigout"}


class NamedOutput(BaseModel):
    """An output in more_outputs (my_setup/device.py): a bias or a gate, under a name you choose, on an auxout."""
    kind: Literal["bias", "gate"]
    route: Route


def _check_name(name) -> None:
    """A name in more_outputs starts with V_ and is one word (it becomes a column in the data), and isn't a role."""
    if not (isinstance(name, str) and name.startswith("V_") and len(name) > 2 and name.isidentifier()):
        raise ValueError(f"{name!r} in more_outputs: a name starts with V_ and is one word of letters, digits and _ "
                         f"(e.g. 'V_h', 'V_cs'), so that it can be a column in the data.")
    if name in ROLES:
        raise ValueError(f"{name} in more_outputs is one of the wiring's roles (V_sd, V_ac, V_g): give the extra "
                         f"output a name of its own.")


class Wiring(BaseModel):
    V_sd: Route
    V_ac: Route
    V_g: Optional[Route] = None
    more_outputs: dict[str, NamedOutput] = {}     # in the order written: the wiring's order after V_sd and V_g
    dividers: dict[str, float]
    preset: Optional[str] = None
    # Current preamp on the signal input (e.g. SR570): its sensitivity in A/V. Part of "what is connected",
    # but changing it (a setting) is NOT a re-cable, so the re-cabling check ignores it.
    amp_sensitivity: Optional[float] = None

    @model_validator(mode="after")
    def _check(self) -> "Wiring":
        if self.amp_sensitivity is not None and not self.amp_sensitivity > 0:
            raise ValueError(f"amp_sensitivity must be > 0 (A/V), got {self.amp_sensitivity}.")
        if self.V_ac.kind != "sigout":
            raise ValueError("V_ac (the lock-in excitation) must be 'sigout': that is where the MFLI oscillator is.")
        if self.V_g is not None and self.V_g.kind != "aux":
            raise ValueError(f"V_g must be an auxout ('aux0'..'aux3'), got {self.V_g.label!r}.")

        # No two roles on the same output - except V_sd and V_ac sharing the sigout (DC offset + AC on one BNC)
        if self.V_g is not None and self.V_g.driven_outputs & self.V_sd.driven_outputs:
            raise ValueError(f"V_g and V_sd can't both use {sorted(self.V_g.driven_outputs & self.V_sd.driven_outputs)}.")

        # More outputs: each on an auxout that nothing else uses (DC only)
        used = {output: role for role in ("V_sd", "V_g") if getattr(self, role) is not None
                for output in getattr(self, role).driven_outputs}
        for name, out in self.more_outputs.items():
            _check_name(name)
            if out.route.kind != "aux":
                raise ValueError(f"{name} must be on an auxout ('aux0'..'aux3'), not {out.route.label!r}: the Signal "
                                 f"Output carries V_sd's AC excitation, and '+add' (Aux In 1, added onto the Signal "
                                 f"Output) is V_sd's.")
            output = out.route.label
            if output in used:
                raise ValueError(f"{name} and {used[output]} can't both use {output} ({connector(output)}).")
            used[output] = name

        for name, value in self.dividers.items():
            if name not in OUTPUT_NAMES:
                raise ValueError(f"Unknown output {name!r} in dividers: use {', '.join(OUTPUT_NAMES)}.")
            if not value >= 1.0:
                raise ValueError(f"Divider for {name} must be >= 1 (1 = no divider), got {value}.")
        # The divider matters for the bias and the excitation: insist it is given explicitly, so a wrong
        # (missing) value can't silently put the wrong voltage on the device or scale the data wrongly.
        for role in ("V_sd", "V_ac"):
            out = getattr(self, role).device_output
            if out not in self.dividers:
                raise ValueError(f"No divider given for {out!r}, which carries {role}. Add it to `dividers` in "
                                 f"my_setup/device.py, e.g. dividers = {{'{out}': 1000}}  (use 1 if there is no divider).")
        for name, out in self.more_outputs.items():
            output = out.route.label
            if out.kind == "bias" and output not in self.dividers:
                raise ValueError(f"No divider given for {output!r} ({connector(output)}), which carries the bias "
                                 f"{name}. Add it to `dividers` in my_setup/device.py, e.g. dividers = {{..., "
                                 f"'{output}': 1}}  (use 1 if there is no divider).")
        # A divider is applied only on an output that carries a bias or the excitation: one given anywhere else
        # wouldn't be applied, and could only mislead
        applied = {self.route_of(name).device_output for name in self.names()
                   if name == "V_ac" or self.kind_of(name) == "bias"}
        for output, divider in self.dividers.items():
            if output in applied or divider == 1.0:
                continue
            carried = [name for name in self.names() if output in self.route_of(name).driven_outputs]
            if carried and self.kind_of(carried[0]) == "gate":
                why = f"it carries the gate {carried[0]}, and a gate is in volts at its output"
            elif carried:
                why = (f"{carried[0]}'s DC from it is added onto the Signal Output, so the Signal Output's divider "
                       f"('sigout') is the one that acts on it")
            else:
                why = "nothing in the wiring uses that output"
            raise ValueError(f"dividers gives {output} ({connector(output)}) a divider of {divider:g}, but it isn't "
                             f"applied there: {why}. Remove it from `dividers` (or set it to 1).")
        return self

    # ---------------------------------------------------------------- the roles and named outputs, by name

    def names(self) -> list[str]:
        """Every role and named output in the wiring, in its order: V_sd, V_ac, V_g (if any), then more_outputs."""
        return [role for role in ROLES if getattr(self, role) is not None] + list(self.more_outputs)

    def route_of(self, name: str) -> Route:
        """Where a role or a named output comes from. KeyError if the wiring has no such name."""
        if name in ROLES and getattr(self, name) is not None:
            return getattr(self, name)
        if name in self.more_outputs:
            return self.more_outputs[name].route
        raise KeyError(name)

    def kind_of(self, name: str) -> Optional[str]:
        """"bias" or "gate" (V_sd: a bias, V_g: a gate, a named output: its own); None for V_ac (the excitation)."""
        if name in self.more_outputs:
            return self.more_outputs[name].kind
        return {"V_sd": "bias", "V_g": "gate"}.get(name)

    def divider(self, role: str) -> float:
        """V at the output / V at the device for a role or a named output. A gate's is 1 (it takes no divider)."""
        route = self.route_of(role)
        return float(self.dividers.get(route.device_output, 1.0))

    def describe(self) -> str:
        """One line, e.g.  V_sd = sigout (/1000) | V_ac = sigout (/1000) | V_g = aux0 | V_h = aux2 (bias)"""
        parts = []
        for role in ("V_sd", "V_ac", "V_g"):
            route = getattr(self, role)
            if route is None:
                continue
            div = self.divider(role)
            parts.append(f"{role} = {route.label}" + (f" (/{div:g})" if div != 1 else ""))
        for name, out in self.more_outputs.items():
            div = self.divider(name)
            parts.append(f"{name} = {out.route.label} ({out.kind}" + (f", /{div:g}" if div != 1 else "") + ")")
        if self.amp_sensitivity is not None:
            parts.append(f"preamp {self.amp_sensitivity:g} A/V")
        return " | ".join(parts) + (f"   [preset: {self.preset}]" if self.preset else "   [custom]")

    def metadata(self) -> dict:
        """Wiring details for the dataset metadata."""
        written = {"roles": {r: getattr(self, r).label for r in ("V_sd", "V_ac", "V_g") if getattr(self, r) is not None}}
        if self.more_outputs:               # (only then: a wiring without them is recorded exactly as before)
            written["more_outputs"] = {name: {"kind": out.kind, "output": out.route.label}
                                       for name, out in self.more_outputs.items()}
        written.update({"dividers": self.dividers, "preset": self.preset, "amp_sensitivity": self.amp_sensitivity})
        meta = {
            "wiring": self.describe(),
            "wiring_json": json.dumps(written, separators=(",", ":")),
            "V_sd_output": self.V_sd.label,
            "V_sd_divider": self.divider("V_sd"),
            "V_ac_divider": self.divider("V_ac"),
        }
        if self.V_g is not None:
            meta["V_g_output"] = self.V_g.label
        for name, out in self.more_outputs.items():
            meta[f"{name}_output"] = out.route.label
            meta[f"{name}_kind"] = out.kind
            if out.kind == "bias":
                meta[f"{name}_divider"] = self.divider(name)
        if "sigout" in self.dividers:
            meta["sigout_divider"] = float(self.dividers["sigout"])   # same key as before the wiring existed
        return meta


def _named_outputs(more_outputs) -> dict[str, NamedOutput]:
    """more_outputs as written in my_setup/device.py, read: {name: NamedOutput}, in the order written."""
    if more_outputs is None:
        return {}
    if not isinstance(more_outputs, dict):
        raise ValueError("more_outputs must be a dict of names, e.g. more_outputs = {'V_h': {'kind': 'bias', "
                         "'output': 'aux2'}} (or {} for none).")
    named = {}
    for name, entry in more_outputs.items():
        _check_name(name)
        example = f"more_outputs = {{'{name}': {{'kind': 'bias', 'output': 'aux2'}}}}"
        if not isinstance(entry, dict) or not {"kind", "output"} <= set(entry):
            raise ValueError(f"more_outputs[{name!r}]: write it as {{'kind': 'bias' or 'gate', 'output': 'aux0'.."
                             f"'aux3'}}, e.g. {example}.")
        others = sorted(set(entry) - {"kind", "output"})
        if others:
            raise ValueError(f"more_outputs[{name!r}] has {', '.join(map(repr, others))}: an entry only says its kind "
                             f"and its output. The dividers go in `dividers`, the steps in `voltage_steps` "
                             f"('{name}_increment', '{name}_pause'), the limits in `device_limits`.")
        if entry["kind"] not in KINDS:
            raise ValueError(f"more_outputs[{name!r}]: kind {entry['kind']!r}: a 'bias' or a 'gate'.")
        try:
            route = Route.parse(entry["output"])
        except ValueError:
            raise ValueError(f"more_outputs[{name!r}]: unknown output {entry['output']!r}: use 'aux0'..'aux3' "
                             f"(Aux Out 1..4).") from None
        named[name] = NamedOutput(kind=entry["kind"], route=route)
    return named


def resolve_wiring(wiring, dividers: dict, amp_sensitivity: float | None = None, more_outputs: dict | None = None
                   ) -> Wiring:
    """
    `wiring`: a preset name (config/wiring_presets.py) or a dict like {"V_sd": "sigout", "V_ac": "sigout", "V_g": "aux0"}.
    `dividers`: {"sigout": 1000, ...}, V at the output / V at the device, for each output used.
    `amp_sensitivity`: current preamp sensitivity in A/V (needed when the demod reads the signal input, sigin).
    `more_outputs`: more outputs under names you choose, e.g. {"V_h": {"kind": "bias", "output": "aux2"}} (None: none).
    """
    preset = None
    if isinstance(wiring, str):
        if wiring not in WIRING_PRESETS:
            raise ValueError(f"Unknown wiring preset {wiring!r}. Presets: {', '.join(WIRING_PRESETS)} "
                             f"(defined in config/wiring_presets.py), or write the roles out as a dict.")
        preset, roles = wiring, WIRING_PRESETS[wiring]
    elif isinstance(wiring, dict):
        roles = wiring
    else:
        raise ValueError("`wiring` must be a preset name or a dict of roles.")

    unknown = set(roles) - {"V_sd", "V_ac", "V_g"}
    if unknown:
        raise ValueError(f"Unknown role(s) {sorted(unknown)} in the wiring: the roles are V_sd, V_ac, V_g "
                         f"(more outputs, under names of your own: more_outputs in my_setup/device.py).")
    if "V_sd" not in roles:
        raise ValueError("The wiring must say where V_sd (the DC bias) comes from.")

    named = _named_outputs(more_outputs)
    try:
        return Wiring(
            V_sd=Route.parse(roles["V_sd"]),
            V_ac=Route.parse(roles.get("V_ac", "sigout")),
            V_g=Route.parse(roles["V_g"]) if roles.get("V_g") else None,
            more_outputs=named,
            dividers={str(k).lower(): float(v) for k, v in (dividers or {}).items()},
            preset=preset,
            amp_sensitivity=amp_sensitivity,
        )
    except ValidationError as e:
        # Report pydantic's message as one plain sentence, without its internal details
        raise ValueError(e.errors()[0]["msg"].removeprefix("Value error, ")) from None


def step_settings(wiring: Wiring, name: str, voltage_steps: dict | None) -> tuple:
    """(increment, pause) for moving a role or a named output, as written in voltage_steps (None where not given): in
    V at the device for a bias, at the output for a gate. A named output's own (<name>_increment, <name>_pause) where
    given, else its kind's (bias_increment, gate_pause...). (None, None) for V_ac, which has no DC."""
    kind = wiring.kind_of(name)
    if kind is None:
        return None, None
    steps = voltage_steps or {}
    increment_key, pause_key = STEP_KEYS[kind]
    if name in wiring.more_outputs:
        return steps.get(f"{name}_increment", steps.get(increment_key)), steps.get(f"{name}_pause", steps.get(pause_key))
    return steps.get(increment_key), steps.get(pause_key)


def _did_you_mean(key, known: list) -> str:
    """" (did you mean 'gate_increment'?)" for a key close to one of `known`, else ""."""
    close = difflib.get_close_matches(key, known, n=1) if isinstance(key, str) else []
    return f" (did you mean '{close[0]}'?)" if close else ""


def check_output_settings(wiring: Wiring, voltage_steps: dict | None, device_limits: dict | None) -> None:
    """
    Every key in voltage_steps and device_limits must be one the code reads: a misspelt one is refused rather than
    ignored, since it would leave a default in place (for the gate: its auxout's full +/-10 V, and 100 mV steps).
      voltage_steps: the kinds' steps (gate_increment, gate_pause, bias_increment, bias_pause: V_g's and V_sd's),
                     and <name>_increment, <name>_pause for an output in more_outputs;
      device_limits: LIMIT_KEYS (V_sd, V_g, T_mc, P_mc), and <name> for an output in more_outputs.
    The values of the steps given by name are checked here, and the limits of every bias and gate (a bias's must
    include 0, where it is switched on and off; a gate's must be within its auxout's range); the others where they
    are used, as before.
    """
    named = ", ".join(wiring.more_outputs) or "none"
    step_keys = [key for pair in STEP_KEYS.values() for key in pair]
    for key, value in (voltage_steps or {}).items():
        if key in step_keys:
            continue
        suffix = next((s for s in ("_increment", "_pause") if isinstance(key, str) and key.endswith(s)), None)
        name = key[:-len(suffix)] if suffix else None
        if name in ("V_sd", "V_g"):
            kind_key = STEP_KEYS[wiring.kind_of(name) or "gate"][0 if suffix == "_increment" else 1]
            raise ValueError(f"voltage_steps['{key}']: {name}'s steps are its kind's, '{kind_key}' (steps by name "
                             f"are for the outputs in more_outputs).")
        if name not in wiring.more_outputs:
            if name is not None and name.startswith("V_"):
                raise ValueError(f"voltage_steps['{key}']: there is no {name} in the wiring (more_outputs in "
                                 f"my_setup/device.py: {named}).")
            known = step_keys + [f"{n}{s}" for n in wiring.more_outputs for s in ("_increment", "_pause")]
            raise ValueError(f"voltage_steps[{key!r}] isn't a setting the code reads{_did_you_mean(key, known)}. The "
                             f"steps are {', '.join(step_keys)}, and <name>_increment, <name>_pause for an output in "
                             f"more_outputs ({named}).")
        if not isinstance(value, (int, float)) or isinstance(value, bool):
            raise ValueError(f"voltage_steps['{key}'] must be a number, got {value!r}.")
        if suffix == "_increment" and not value > 0:
            raise ValueError(f"voltage_steps['{key}'] must be above 0, got {value!r}.")
        if suffix == "_pause" and not value >= 0:
            raise ValueError(f"voltage_steps['{key}'] must be 0 or more (s), got {value!r}.")
    for key, value in (device_limits or {}).items():
        if key in ("T_mc", "P_mc"):          # (checked where they are used: instrument_helpers/temperature.py)
            continue
        if key not in ("V_sd", "V_g") and key not in wiring.more_outputs:
            if isinstance(key, str) and key.startswith("V_"):
                raise ValueError(f"device_limits['{key}']: there is no {key} in the wiring (more_outputs in "
                                 f"my_setup/device.py: {named}).")
            raise ValueError(f"device_limits[{key!r}] isn't a limit the code reads"
                             f"{_did_you_mean(key, [*LIMIT_KEYS, *wiring.more_outputs])}. The limits are "
                             f"{', '.join(LIMIT_KEYS)}, and one for each output in more_outputs ({named}).")
        try:
            low, high = (float(v) for v in value)
        except (TypeError, ValueError):
            raise ValueError(f"device_limits['{key}'] must be (low, high), e.g. (-2.0, 2.0); got {value!r}.") from None
        if not low < high:
            raise ValueError(f"device_limits['{key}'] = {value!r}: it must be (low, high) with low < high.")
        kind = wiring.kind_of(key) or "gate"             # (V_g's limits, even with no V_g in the wiring)
        if kind == "bias" and not low <= 0.0 <= high:
            raise ValueError(f"device_limits['{key}'] = {value!r}: {key} is a bias, switched on and off at 0 V, so its "
                             f"limits must include 0.")
        if kind == "gate" and not AUXOUT_RANGE[0] <= low < high <= AUXOUT_RANGE[1]:
            raise ValueError(f"device_limits['{key}'] = {value!r}: a gate's limits must be within its auxout's range, "
                             f"{AUXOUT_RANGE[0]:g} to {AUXOUT_RANGE[1]:g} V.")


def limits_of(wiring: Wiring, name: str, device_limits: dict | None) -> tuple:
    """(low, high, given) for a bias or a gate: the limits it is held to, in V at the device for a bias and at its
    output for a gate. Its own in device_limits (given=True), else a bias's BIAS_LIMITS, a gate's auxout's range."""
    if name in (device_limits or {}):
        low, high = (float(v) for v in device_limits[name])
        return low, high, True
    return (*(BIAS_LIMITS if wiring.kind_of(name) == "bias" else AUXOUT_RANGE), False)
