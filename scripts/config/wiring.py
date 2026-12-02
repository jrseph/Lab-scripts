"""
The wiring: which MFLI output plays which role, and the divider on each output.

Set in my_setup/device.py:
    wiring   = "standard"            # a preset name from config/wiring_presets.py, or a dict of roles
    dividers = {"sigout": 1000}      # V at the output / V at the device, per OUTPUT (1 = no divider)

resolve_wiring() turns that into a validated Wiring, and refuses anything inconsistent before any
instrument is touched. See config/wiring_presets.py for the roles and output names.
"""

import json
import re
from typing import Literal, Optional

from pydantic import BaseModel, ValidationError, model_validator

from config.wiring_presets import WIRING_PRESETS

OUTPUT_NAMES = ("sigout", "aux0", "aux1", "aux2", "aux3")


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


class Wiring(BaseModel):
    V_sd: Route
    V_ac: Route
    V_g: Optional[Route] = None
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
        return self

    def divider(self, role: str) -> float:
        """V at the output / V at the device for a role. The gate defaults to 1 (no divider)."""
        route = getattr(self, role)
        return float(self.dividers.get(route.device_output, 1.0))

    def describe(self) -> str:
        """One line, e.g.  V_sd = sigout (/1000) | V_ac = sigout (/1000) | V_g = aux0"""
        parts = []
        for role in ("V_sd", "V_ac", "V_g"):
            route = getattr(self, role)
            if route is None:
                continue
            div = self.divider(role)
            parts.append(f"{role} = {route.label}" + (f" (/{div:g})" if div != 1 else ""))
        if self.amp_sensitivity is not None:
            parts.append(f"preamp {self.amp_sensitivity:g} A/V")
        return " | ".join(parts) + (f"   [preset: {self.preset}]" if self.preset else "   [custom]")

    def metadata(self) -> dict:
        """Wiring details for the dataset metadata."""
        meta = {
            "wiring": self.describe(),
            "wiring_json": json.dumps({"roles": {r: getattr(self, r).label for r in ("V_sd", "V_ac", "V_g")
                                                 if getattr(self, r) is not None},
                                       "dividers": self.dividers, "preset": self.preset,
                                       "amp_sensitivity": self.amp_sensitivity}, separators=(",", ":")),
            "V_sd_output": self.V_sd.label,
            "V_sd_divider": self.divider("V_sd"),
            "V_ac_divider": self.divider("V_ac"),
        }
        if self.V_g is not None:
            meta["V_g_output"] = self.V_g.label
        if "sigout" in self.dividers:
            meta["sigout_divider"] = float(self.dividers["sigout"])   # same key as before the wiring existed
        return meta


def resolve_wiring(wiring, dividers: dict, amp_sensitivity: float | None = None) -> Wiring:
    """
    `wiring`: a preset name (config/wiring_presets.py) or a dict like {"V_sd": "sigout", "V_ac": "sigout", "V_g": "aux0"}.
    `dividers`: {"sigout": 1000, ...}, V at the output / V at the device, for each output used.
    `amp_sensitivity`: current preamp sensitivity in A/V (needed when the demod reads the signal input, sigin).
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
        raise ValueError(f"Unknown role(s) {sorted(unknown)} in the wiring: the roles are V_sd, V_ac, V_g.")
    if "V_sd" not in roles:
        raise ValueError("The wiring must say where V_sd (the DC bias) comes from.")

    try:
        return Wiring(
            V_sd=Route.parse(roles["V_sd"]),
            V_ac=Route.parse(roles.get("V_ac", "sigout")),
            V_g=Route.parse(roles["V_g"]) if roles.get("V_g") else None,
            dividers={str(k).lower(): float(v) for k, v in (dividers or {}).items()},
            preset=preset,
            amp_sensitivity=amp_sensitivity,
        )
    except ValidationError as e:
        # Report pydantic's message as one plain sentence, without its internal details
        raise ValueError(e.errors()[0]["msg"].removeprefix("Value error, ")) from None
