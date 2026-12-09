"""
Settings and wiring: the WIRING section's checks, the preamp sensitivity, the default settings, floating
inputs, and how metadata is stored. No instruments needed.

Run from the scripts folder:      python tests/test_config.py
"""

import json
import sqlite3

import helpers  # noqa: F401  (sets up the import path)
from helpers import fixed_config, refused, run_tests, temporary_experiment

from qcodes.dataset import load_by_id, new_data_set  # noqa: E402

from config.mfli_config import MFLIConfig  # noqa: E402
from config.wiring import check_output_settings, connector, limits_of, resolve_wiring  # noqa: E402
import config.wiring_state as ws  # noqa: E402
from core.metadata import add_metadata, format_metadata  # noqa: E402
from core.setup_mfli import apply_input_float  # noqa: E402
from measurements.instrument_helpers.mfli import MFLIReadout  # noqa: E402
from simulated.mfli import FakeMFLI  # noqa: E402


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


THERMOMETRY = {"V_h": {"kind": "bias", "output": "aux2"}, "V_hg": {"kind": "gate", "output": "aux3"}}   # the heater


def test_connector_names_are_the_panels_one_higher_for_an_auxout():
    """my_setup names the auxouts aux0..aux3; the MFLI's panel and LabOne number them from 1. What is shown about
    cabling gives both, as this off-by-one is an easy mistake to make."""
    assert [connector(o) for o in ("sigout", "aux0", "aux1", "aux2", "aux3")] == \
        ["Signal Output", "Aux Out 1 (aux0)", "Aux Out 2 (aux1)", "Aux Out 3 (aux2)", "Aux Out 4 (aux3)"]


def test_more_outputs_by_name():
    """A thermometer on "aux_dc_add" and a heater transistor: its bias V_h on aux2 (through a /10 divider) and its gate
    V_hg on aux3. Each has a kind and a route, in the order written; without more_outputs, nothing changes."""
    w = resolve_wiring("aux_dc_add", {"sigout": 1000, "aux2": 10}, 1e-7, more_outputs=THERMOMETRY)
    assert list(w.more_outputs) == ["V_h", "V_hg"] and w.names() == ["V_sd", "V_ac", "V_g", "V_h", "V_hg"]
    assert [w.kind_of(name) for name in w.names()] == ["bias", None, "gate", "bias", "gate"]
    assert w.divider("V_h") == 10 and w.divider("V_hg") == 1 and w.route_of("V_hg").label == "aux3"
    assert w.describe() == ("V_sd = aux0+add (/1000) | V_ac = sigout (/1000) | V_g = aux1 | V_h = aux2 (bias, /10) | "
                            "V_hg = aux3 (gate) | preamp 1e-07 A/V   [preset: aux_dc_add]"), w.describe()
    meta = w.metadata()
    assert json.loads(meta["wiring_json"])["more_outputs"] == THERMOMETRY, meta["wiring_json"]
    assert (meta["V_h_output"], meta["V_h_divider"], meta["V_hg_output"]) == ("aux2", 10.0, "aux3")
    assert "V_hg_divider" not in meta, "a gate takes no divider"
    plain = resolve_wiring("aux_dc_add", {"sigout": 1000}, 1e-7)     # (as in the recordings of the original scripts)
    assert plain.describe() == "V_sd = aux0+add (/1000) | V_ac = sigout (/1000) | V_g = aux1 | preamp 1e-07 A/V   " \
                               "[preset: aux_dc_add]" and plain.more_outputs == {}
    assert plain.metadata()["wiring_json"] == ('{"roles":{"V_sd":"aux0+add","V_ac":"sigout","V_g":"aux1"},'
                                               '"dividers":{"sigout":1000.0},"preset":"aux_dc_add",'
                                               '"amp_sensitivity":1e-07}'), plain.metadata()["wiring_json"]


def test_more_outputs_mistakes_are_refused():
    def heater(more, dividers=None, preset="aux_dc_add"):
        return lambda: resolve_wiring(preset, dividers or {"sigout": 1000, "aux2": 1}, 1e-7, more_outputs=more)
    bias, gate = {"kind": "bias", "output": "aux2"}, {"kind": "gate", "output": "aux3"}
    for label, make, says in (
            ("a name without V_", heater({"heater": bias}), "starts with V_"),
            ("a name of two words", heater({"V_h 1": bias}), "starts with V_"),
            ("V_ alone", heater({"V_": bias}), "starts with V_"),
            ("a role's name", heater({"V_g": gate}), "one of the wiring's roles"),
            ("V_ac", heater({"V_ac": bias}), "one of the wiring's roles"),
            ("neither a bias nor a gate", heater({"V_h": {"kind": "heater", "output": "aux2"}}), "'bias' or a 'gate'"),
            ("the Signal Output", heater({"V_h": {"kind": "bias", "output": "sigout"}}), "must be on an auxout"),
            ("'+add'", heater({"V_h": {"kind": "bias", "output": "aux2+add"}}), "must be on an auxout"),
            ("an unknown output", heater({"V_h": {"kind": "bias", "output": "aux4"}}), "unknown output 'aux4'"),
            ("V_g's auxout", heater({"V_hg": {"kind": "gate", "output": "aux1"}}), "V_hg and V_g can't both use aux1"),
            ("the added V_sd's auxout", heater({"V_h": {"kind": "bias", "output": "aux0"}}, {"sigout": 1000, "aux0": 1}),
             "V_h and V_sd can't both use aux0"),
            ("two names on one auxout", heater({"V_h": bias, "V_hg": {"kind": "gate", "output": "aux2"}}),
             "can't both use aux2"),
            ("a bias without its divider", heater({"V_h": bias}, {"sigout": 1000}), "No divider given for 'aux2'"),
            ("a divider on a named gate's output", heater({"V_hg": gate}, {"sigout": 1000, "aux3": 10}),
             "carries the gate V_hg"),
            ("a divider on V_g's output", lambda: resolve_wiring("standard", {"sigout": 1000, "aux0": 10}, 1e-7),
             "carries the gate V_g"),
            ("a divider on an unused output", lambda: resolve_wiring("standard", {"sigout": 1000, "aux3": 10}, 1e-7),
             "dividers gives aux3 (Aux Out 4 (aux3)) a divider of 10, but it isn't applied there: nothing in the "
             "wiring uses that output"),
            ("a divider on the auxout added onto the Signal Output",
             lambda: resolve_wiring("aux_dc_add", {"sigout": 1000, "aux0": 10}, 1e-7),
             "V_sd's DC from it is added onto the Signal Output, so the Signal Output's divider ('sigout') is the one"),
            ("an entry written another way", heater({"V_h": ("bias", "aux2")}), "write it as"),
            ("a divider in the entry", heater({"V_h": {**bias, "divider": 10}}), "dividers go in `dividers`"),
            ("more_outputs not a dict", heater([("V_h", "bias", "aux2")]), "more_outputs must be a dict")):
        try:
            refused(make, says)
        except AssertionError as e:
            raise AssertionError(f"{label}: {e}") from None
    # A divider of 1 is fine anywhere (1 = none), and a bias's directly on its auxout is applied
    resolve_wiring("standard", {"sigout": 1000, "aux0": 1}, 1e-7)
    resolve_wiring("standard", {"sigout": 1000, "aux3": 1}, 1e-7)
    resolve_wiring("aux_dc_add", {"sigout": 1000, "aux0": 1}, 1e-7)
    assert resolve_wiring("aux_dc_add", {"sigout": 1000, "aux2": 100}, 1e-7,
                          more_outputs={"V_h": bias}).divider("V_h") == 100.0


def test_steps_and_limits_by_name_are_for_outputs_in_the_wiring():
    w = resolve_wiring("aux_dc_add", {"sigout": 1000, "aux2": 1}, 1e-7, more_outputs=THERMOMETRY)
    steps = {"gate_increment": 0.05, "gate_pause": 0.05, "bias_increment": 1e-3, "bias_pause": 0.05}
    check_output_settings(w, {**steps, "V_h_increment": 1.0, "V_h_pause": 0.0, "V_hg_increment": 0.01},
                          {"V_g": (-6, 6), "V_hg": (-2, 2), "V_h": (0, 0.05), "T_mc": (0, 1.5)})
    for label, given, limits, says in (
            ("a misspelt name's step", {**steps, "V_hh_increment": 1.0}, {}, "there is no V_hh in the wiring"),
            ("V_sd's own step", {**steps, "V_sd_increment": 1e-3}, {}, "'bias_increment'"),
            ("V_g's own pause", {**steps, "V_g_pause": 0.1}, {}, "'gate_pause'"),
            ("a step of 0", {**steps, "V_h_increment": 0}, {}, "must be above 0"),
            ("a negative pause", {**steps, "V_h_pause": -1}, {}, "must be 0 or more"),
            ("a step that isn't a number", {**steps, "V_h_increment": "1 mV"}, {}, "must be a number"),
            ("a misspelt name's limits", steps, {"V_hgg": (-1, 1)}, "there is no V_hgg in the wiring"),
            ("limits the wrong way round", steps, {"V_hg": (2, -2)}, "low < high"),
            ("one number as limits", steps, {"V_h": 0.05}, "must be (low, high)"),
            # Any key the code doesn't read is refused: it would leave a default in place (e.g. the gate's limits
            # the auxout's full +/-10 V)
            ("a misspelt step", {**steps, "gate_incremnt": 0.01}, {},
             "voltage_steps['gate_incremnt'] isn't a setting the code reads (did you mean 'gate_increment'?)"),
            ("a key without a name", {**steps, "something_else": 1}, {}, "The steps are bias_increment, bias_pause, gate_increment, gate_pause, and"),
            ("the gate's limits misspelt", steps, {"Vg": (-6, 6)},
             "device_limits['Vg'] isn't a limit the code reads (did you mean 'V_g'?). The limits are V_sd, V_g, T_mc, "
             "P_mc"),
            ("a limit for something else", steps, {"field_z": (-1, 1)}, "isn't a limit the code reads"),
            # A bias's limits include 0 (it is switched on and off there); a gate's are within its auxout's range
            ("a bias's limits without 0", steps, {"V_h": (0.01, 0.05)}, "V_h is a bias, switched on and off at 0 V"),
            ("V_sd's limits without 0", steps, {"V_sd": (1e-3, 2e-3)}, "V_sd is a bias, switched on and off at 0 V"),
            ("a named gate beyond its auxout", steps, {"V_hg": (-12, 2)},
             "a gate's limits must be within its auxout's range, -10 to 10 V"),
            ("V_g beyond its auxout", steps, {"V_g": (-6, 11)}, "within its auxout's range")):
        try:
            refused(lambda: check_output_settings(w, given, limits), says)
        except AssertionError as e:
            raise AssertionError(f"{label}: {e}") from None
    check_output_settings(w, steps, {"V_sd": (-0.5, 0.5), "V_g": (-6, 6), "T_mc": (0, 1.5), "P_mc": (0, 1e-4)})
    # The limits each is held to: its own, else a bias's default (at the device), a gate's auxout's range
    assert limits_of(w, "V_sd", {"V_sd": (-0.2, 0.3)}) == (-0.2, 0.3, True)
    assert limits_of(w, "V_sd", {}) == limits_of(w, "V_h", {}) == (-0.5, 0.5, False)
    assert limits_of(w, "V_hg", {}) == limits_of(w, "V_g", None) == (-10.0, 10.0, False)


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


# ---------------------------------------------------------------- the default settings

def test_default_settings_fit_the_standard_wiring():
    """The default lock-in settings (used by the tests) fit the standard 1000:1 divider."""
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
    assert "field: None (not stored)" in format_metadata({"field": None})


if __name__ == "__main__":
    run_tests(globals())
