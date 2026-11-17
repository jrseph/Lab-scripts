"""
Settings and wiring: the WIRING section's checks, the preamp sensitivity, the lock-in prompts, saved config
files from older versions, floating inputs, and how metadata is stored. No instruments needed.

Run from the scripts folder:      python tests/test_config.py
"""

import io
import os
import sqlite3
import tempfile
from contextlib import redirect_stdout

import yaml

import helpers  # noqa: F401  (sets up the import path)
from helpers import fixed_config, keyboard, refused, run_tests, temporary_experiment

from qcodes.dataset import load_by_id, new_data_set  # noqa: E402

from config.mfli_config import MFLIConfig, build_mfli_config  # noqa: E402
from config.user_config import UserConfig, load_config  # noqa: E402
from config.wiring import resolve_wiring  # noqa: E402
import config.wiring_state as ws  # noqa: E402
from core.metadata import add_metadata, print_metadata  # noqa: E402
from core.setup_mfli import apply_input_float  # noqa: E402
from measurements.instrument_helpers.mfli import MFLIReadout  # noqa: E402
from fake_mfli import FakeMFLI  # noqa: E402


# ---------------------------------------------------------------- the WIRING section

def test_valid_wirings():
    for wiring, dividers, expected in (
            ("standard", {"sigout": 1000}, "V_sd = sigout (/1000) | V_ac = sigout (/1000) | V_g = aux0"),
            ("aux_dc_external", {"sigout": 1e5, "aux0": 1}, "V_sd = aux0"),
            ("aux_dc_add", {"sigout": 1000}, "V_sd = aux0+add"),
            ({"V_sd": "sigout", "V_ac": "sigout", "V_g": "Aux1"}, {"sigout": 1000}, "V_g = aux1"),   # capitals accepted
            ({"V_sd": "sigout"}, {"sigout": 1}, "V_sd = sigout")):                                 # no gate
        described = resolve_wiring(wiring, dividers, 1e-7).describe()
        assert expected in described, f"{wiring}: {described}"


def test_wiring_mistakes_are_refused():
    for label, wiring, dividers in (
            ("no divider for the sigout", "standard", {}),
            ("external summing without the aux0 divider", "aux_dc_external", {"sigout": 1e5}),
            ("divider below 1", "standard", {"sigout": 0.001}),
            ("typo in the preset name", "standrad", {"sigout": 1000}),
            ("unknown output (aux7)", {"V_sd": "sigout", "V_g": "aux7"}, {"sigout": 1000}),
            ("gate on the same aux as the DC bias", {"V_sd": "aux1", "V_ac": "sigout", "V_g": "aux1"}, {"sigout": 1, "aux1": 1}),
            ("gate on the aux of an added DC bias", {"V_sd": "aux0+add", "V_g": "aux0"}, {"sigout": 1000}),
            ("gate on the sigout", {"V_sd": "aux0", "V_g": "sigout"}, {"sigout": 1, "aux0": 1}),
            ("excitation on an auxout", {"V_sd": "sigout", "V_ac": "aux2", "V_g": "aux0"}, {"sigout": 1000, "aux2": 1}),
            ("unknown role (V_gate)", {"V_sd": "sigout", "V_gate": "aux0"}, {"sigout": 1000}),
            ("unknown output in dividers", "standard", {"sigout": 1000, "sigout2": 10}),
            ("no V_sd", {"V_g": "aux0"}, {"sigout": 1000})):
        try:
            resolve_wiring(wiring, dividers, 1e-7)
        except ValueError:
            continue
        raise AssertionError(f"accepted: {label}")


def test_preamp_sensitivity():
    for bad in (0, -1e-7):
        refused(lambda: resolve_wiring("standard", {"sigout": 1000}, bad), "")
    cfg = fixed_config().mfli
    refused(lambda: MFLIReadout(FakeMFLI(cfg), cfg, None), "amp_sensitivity")             # sigin needs it
    current_input = cfg.model_copy(deep=True)
    current_input.demod.input_type = "currin"
    assert MFLIReadout(FakeMFLI(cfg), current_input, None).amp_sensitivity == 1.0          # currin reads amps
    a, b = resolve_wiring("standard", {"sigout": 1000}, 1e-7), resolve_wiring("standard", {"sigout": 1000}, 1e-9)
    assert ws.same_cabling(a, b), "a preamp gain change is not a re-cable"


# ---------------------------------------------------------------- the lock-in prompts and saved files

def test_lockin_prompts_check_the_amplitude_against_the_wiring():
    """30 mV at the device is 30 V at the sigout through /1000: refused and asked again; 30 uV accepted."""
    wiring = resolve_wiring("standard", {"sigout": 1000}, 1e-7)
    with keyboard("", "", "", "0.03", "3e-5", *[""] * 40) as (prompts, printed):
        cfg = build_mfli_config(fixed_config().mfli, wiring=wiring)
    assert cfg.sigout.amplitude_device == 3e-5
    assert any("exceeds the sigout range" in line for line in printed), "the refusal should say why"
    assert not any("divider" in p.lower() for p in prompts), "the divider comes from the wiring, not a prompt"


def test_add_mode_shows_the_reduced_maximum_bias():
    wiring = resolve_wiring({"V_sd": "aux2+add", "V_ac": "sigout", "V_g": "aux3"}, {"sigout": 1000}, 1e-7)
    start = fixed_config(79.0).mfli
    start.sigout.amplitude_device = 1e-3                                   # 1 Vpk at the sigout
    with keyboard(*[""] * 40) as (_, printed):
        build_mfli_config(start, wiring=wiring)
    line = next(l for l in printed if "Max DC bias" in l)
    assert "±0.009 V" in line, line                                        # (10 V - 1 V) / 1000


def test_older_saved_files_still_load():
    """Entries that have moved to main.py (divider, amp_sensitivity) are ignored in an old last_config.yaml."""
    data = UserConfig(mfli=MFLIConfig.get_defaults()).model_dump()
    data["mfli"]["sigout"]["divider"] = 1000.0
    data["mfli"]["sigin"]["amp_sensitivity"] = 1e-9
    path = os.path.join(tempfile.mkdtemp(), "old_last_config.yaml")
    with open(path, "w") as f:
        yaml.safe_dump(data, f)
    loaded = load_config(path)
    assert loaded.mfli is not None and not hasattr(loaded.mfli.sigout, "divider")


def test_default_settings_fit_the_standard_wiring():
    """A fresh install (no last_config.yaml) must be able to run with the standard 1000:1 divider."""
    defaults = MFLIConfig.get_defaults()
    defaults.sigout.check_amplitude_fits(resolve_wiring("standard", {"sigout": 1000}, 1e-7).divider("V_ac"))


# ---------------------------------------------------------------- floating inputs

class _FloatNode:
    def __init__(self, state, fail_read=False):
        self.state, self.fail_read, self.sets = state, fail_read, []
    def __call__(self, value=None):
        if value is None:
            if self.fail_read:
                raise TimeoutError("simulated read timeout")
            return self.state
        self.sets.append(value)
        self.state = 1 if value == "on" else 0


class _Input:
    def __init__(self, node):
        self.float = node


def _lockin(floating, bias_on=False, bias_offset=0.0, aux2=0.0, fail_read=False):
    mfli = FakeMFLI(fixed_config().mfli)
    mfli.sigin_node, mfli.currin_node = _FloatNode(int(floating), fail_read), _FloatNode(int(floating))
    mfli.sigins, mfli.currins = [_Input(mfli.sigin_node)], [_Input(mfli.currin_node)]
    mfli.sigouts[0]._on, mfli.sigouts[0]._offset = bias_on, bias_offset
    mfli.auxouts[2]._offset = aux2
    return mfli


def test_floating_inputs():
    mfli = _lockin(floating=False)
    apply_input_float(mfli, False)
    assert mfli.sigin_node.sets == [] and mfli.currin_node.sets == [], "already grounded: nothing sent"
    mfli = _lockin(floating=False)
    apply_input_float(mfli, True)
    assert mfli.sigin_node.sets == ["on"] and mfli.currin_node.sets == ["on"], "both inputs together (linked shields)"
    mfli = _lockin(floating=True)
    apply_input_float(mfli, False)
    assert mfli.sigin_node.sets == ["off"] and mfli.currin_node.sets == ["off"]
    refused(lambda: apply_input_float(_lockin(floating=False, bias_on=True, bias_offset=2.0), True), "Not changing", RuntimeError)
    apply_input_float(_lockin(floating=False, bias_on=True, bias_offset=0.0), True)        # on, but at 0 V: fine
    refused(lambda: apply_input_float(_lockin(floating=False, aux2=1.0), True, bias_aux_index=2), "aux2", RuntimeError)
    mfli = _lockin(floating=False, fail_read=True)
    apply_input_float(mfli, False)
    assert mfli.sigin_node.sets == ["off"], "state unknown: set it explicitly"


# ---------------------------------------------------------------- metadata

def test_metadata_none_is_not_stored_numbers_are():
    exp = temporary_experiment("metadata")
    first = new_data_set("none")
    add_metadata(first, {"field": None, "temperature": "12mK", "flag": True, "step": 0.030000000000000002})
    first.mark_started(); first.mark_completed()
    second = new_data_set("number")
    add_metadata(second, {"field": 0.5})
    second.mark_started(); second.mark_completed()
    meta = load_by_id(first.run_id).metadata
    assert "field" not in meta and meta["temperature"] == "12mK" and meta["flag"] == "True" and meta["step"] == 0.03, meta
    db = exp.path_to_db
    hits = sqlite3.connect(db).execute("select run_id from runs where field > 0.1").fetchall()
    assert hits == [(second.run_id,)], f"filtering on field should find only the real value: {hits}"
    shown = io.StringIO()
    with redirect_stdout(shown):
        print_metadata({"field": None})
    assert "field: None (not stored)" in shown.getvalue()


if __name__ == "__main__":
    run_tests(globals())
