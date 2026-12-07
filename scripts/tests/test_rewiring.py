"""
Re-cabling: the wiring check at start-up (instrument_helpers/rewiring.py), make_safe.py, and handing the
auxouts over to manual mode at set-up (take_manual_control, the 'add' setting). Simulated lock-in, scripted
keyboard answers, and a temporary folder for the per-PC wiring record. No instruments needed.

Run from the scripts folder:      python tests/test_rewiring.py

The rules:
  - an unchanged wiring asks nothing; a changed or unknown one is shown, and the outputs involved are
    made safe (0 V, sigout off) before any cable is touched: by the code [r], by hand [m], or not [a];
  - the bias goes first, so a gate is never moved with the bias on; each output is ramped with the most
    cautious step of its old and new roles (the smallest step of all when the old wiring is unknown);
  - the record is only saved once the user has confirmed the re-cabling;
  - an auxout in demodulator mode is only switched to manual if its output can't jump.
"""

import os
import signal
import tempfile

import numpy as np
import yaml

import helpers  # noqa: F401  (sets up the import path)
from helpers import STEPS, fixed_config, keyboard, no_waiting, refused, run_tests

from config.wiring import resolve_wiring  # noqa: E402
import config.wiring_state as ws  # noqa: E402
from core.safety import UserAbort  # noqa: E402
import core.setup_mfli as setup_mod  # noqa: E402
import measurements.instrument_helpers.mfli as mfli_mod  # noqa: E402
from measurements.instrument_helpers.mfli import take_manual_control  # noqa: E402
from measurements.instrument_helpers.rewiring import check_wiring  # noqa: E402
import make_safe  # noqa: E402
from simulated.awg import FakeAWG  # noqa: E402
from simulated.mfli import FakeMFLI  # noqa: E402

no_waiting(mfli_mod)
STANDARD = resolve_wiring("standard", {"sigout": 1000}, 1e-7)
GATE_ON_AUX1 = resolve_wiring({"V_sd": "sigout", "V_ac": "sigout", "V_g": "aux1"}, {"sigout": 1000}, 1e-7)
DIVIDER_100 = resolve_wiring("standard", {"sigout": 100}, 1e-7)
EXTERNAL = resolve_wiring("aux_dc_external", {"sigout": 1e5, "aux0": 2}, 1e-7)
ADD = resolve_wiring("aux_dc_add", {"sigout": 1000}, 1e-7)
# A thermometer on "aux_dc_add" and a heater transistor: its bias V_h on aux2, its gate V_hg on aux3
HEATER_BIAS, HEATER_GATE = {"kind": "bias", "output": "aux2"}, {"kind": "gate", "output": "aux3"}
HEATER = resolve_wiring("aux_dc_add", {"sigout": 1000, "aux2": 1}, 1e-7,
                        more_outputs={"V_h": HEATER_BIAS, "V_hg": HEATER_GATE})
_real_computer = ws.this_computer


def fresh_record(wiring=None, **kwargs):
    """A new, empty per-PC record folder; optionally with a confirmed wiring in it."""
    os.environ["LAB_SCRIPTS_STATE_DIR"] = tempfile.mkdtemp()
    ws.this_computer = _real_computer
    if wiring is not None:
        ws.save_record(wiring, STEPS, **kwargs)


def saved_is(wiring) -> bool:
    """Is the saved record this wiring's cabling? (The record leaves out the preamp gain: not a re-cable.)"""
    record, _ = ws.load_record()
    return record is not None and ws.same_cabling(record.wiring, wiring)


def mfli_with(bias_on_at=None, aux=(0.0, 0.0, 0.0, 0.0), demodulator_mode=()):
    mfli = FakeMFLI(fixed_config().mfli)
    if bias_on_at is not None:
        mfli.sigouts[0]._on, mfli.sigouts[0]._offset = True, bias_on_at
        mfli.sigouts[0].enables[0]._v = True
    for i, volts in enumerate(aux):
        mfli.auxouts[i]._offset = volts
    for i in demodulator_mode:
        mfli.auxouts[i]._outputselect = 0
    mfli.events.clear()
    return mfli


def check(mfli, wiring, *answers, steps=STEPS):
    """Run the wiring check. Returns (outcome, prompts, printed)."""
    with keyboard(*answers) as (prompts, printed):
        try:
            check_wiring(mfli, wiring, steps)
            outcome = "continued"
        except UserAbort:
            outcome = "UserAbort"
        except KeyboardInterrupt:
            outcome = "KeyboardInterrupt"
    return outcome, prompts, printed


def largest_step(mfli, output, start):
    values = [start] + [e[1] for e in mfli.events if e[0] == f"{output}.offset"]
    return float(np.max(np.abs(np.diff(values)))) if len(values) > 1 else 0.0


def first_index(mfli, command, value=None):
    return next(i for i, e in enumerate(mfli.events) if e[0] == command and (value is None or e[1] == value))


# ---------------------------------------------------------------- the wiring check

def test_first_run_on_a_pc_confirm_and_then_unchanged():
    fresh_record()
    mfli = mfli_with(aux=(2.5, 0, 0, 0))
    outcome, prompts, _ = check(mfli, STANDARD, "c")
    assert outcome == "continued" and not mfli.events and saved_is(STANDARD), outcome
    outcome, prompts, _ = check(mfli, STANDARD)
    assert outcome == "continued" and prompts == [], prompts


def test_a_record_from_another_computer_counts_as_unknown():
    fresh_record()
    ws.this_computer = lambda: "LAB-PC"
    ws.save_record(STANDARD, STEPS)
    ws.this_computer = lambda: "LAPTOP"
    outcome, prompts, printed = check(mfli_with(), STANDARD, "c")
    ws.this_computer = _real_computer
    assert outcome == "continued" and any("c / r / a" in p for p in prompts), prompts
    assert any("another computer" in line for line in printed), "the reason should be shown"


def test_moving_the_gate_ramps_the_old_gate_first():
    fresh_record(STANDARD)
    mfli = mfli_with(aux=(2.5, 0, 0, 0))
    outcome, _, _ = check(mfli, GATE_ON_AUX1, "r", "rewired")
    assert outcome == "continued" and mfli.auxouts[0]._offset == 0.0
    assert largest_step(mfli, "auxout0", 2.5) <= STEPS["gate_increment"] + 1e-12
    assert not any(e[0].startswith("sigout0") for e in mfli.events), "the bias was off: nothing to do there"
    assert saved_is(GATE_ON_AUX1)


def test_moving_the_gate_with_the_bias_on_brings_the_bias_down_first():
    fresh_record(STANDARD)
    mfli = mfli_with(bias_on_at=2.0, aux=(2.5, 0, 0, 0))
    outcome, _, _ = check(mfli, GATE_ON_AUX1, "r", "rewired")
    switched_off = first_index(mfli, "sigout0.on", False)
    assert outcome == "continued" and switched_off < first_index(mfli, "auxout0.offset"), "bias off before the gate moves"
    assert mfli.events[switched_off][2] == 0.0, "the output is switched off only at 0 V"
    assert largest_step(mfli, "sigout0", 2.0) <= STEPS["bias_increment"] * 1000 + 1e-12   # device step x divider
    assert not mfli.sigouts[0].enables[0]._v


def test_not_confirming_the_re_cabling_aborts_and_keeps_the_record():
    fresh_record(STANDARD)
    outcome, _, _ = check(mfli_with(), GATE_ON_AUX1, "no")
    assert outcome == "UserAbort" and saved_is(STANDARD)


def test_fixing_by_hand_then_re_checking():
    fresh_record(STANDARD)
    mfli = mfli_with(aux=(2.5, 0, 0, 0))
    by_hand = lambda: setattr(mfli.auxouts[0], "_offset", 0.0) or ""
    outcome, _, _ = check(mfli, GATE_ON_AUX1, "m", by_hand, "rewired")
    assert outcome == "continued" and not any(e[0] == "auxout0.offset" for e in mfli.events), "the code must not move it"


def test_an_auxout_in_demodulator_mode_is_switched_to_manual_when_making_safe():
    """aux1-aux3 start in demodulator mode in LabOne: making them safe switches them to manual first."""
    fresh_record(STANDARD)
    mfli = mfli_with(demodulator_mode=(0, 1))
    mfli.auxouts[1]._demod_value = 2e-3                   # lock-in noise on aux1: a small change, no question
    outcome, prompts, _ = check(mfli, GATE_ON_AUX1, "r", "rewired")
    assert outcome == "continued" and mfli.auxouts[0]._outputselect == mfli.auxouts[1]._outputselect == -1
    assert not any("s / a" in p for p in prompts), "small changes: switched without asking"
    # outputting 2 V in demodulator mode: switching would make it jump, so it asks; [a] stops, nothing switched
    fresh_record(STANDARD)
    mfli = mfli_with(demodulator_mode=(0,))
    mfli.auxouts[0]._demod_value = 2.0
    outcome, prompts, _ = check(mfli, GATE_ON_AUX1, "r", "a")
    assert outcome == "UserAbort" and any("s / a" in p for p in prompts) and mfli.auxouts[0]._outputselect == 0


def test_a_divider_change_involves_the_sigout():
    fresh_record(STANDARD)
    outcome, _, printed = check(mfli_with(), DIVIDER_100, "rewired")
    assert outcome == "continued" and saved_is(DIVIDER_100)
    assert any(line.strip().startswith("Signal Output") and "->" in line for line in printed), \
        "the Signal Output should be listed"


def test_ctrl_c_during_a_ramp_stops_it_and_saves_nothing():
    fresh_record(STANDARD)
    mfli = mfli_with(aux=(2.5, 0, 0, 0))
    original, count = mfli.auxouts[0].offset, [0]
    def offset(v=None):
        if v is not None:
            count[0] += 1
            if count[0] == 10:
                signal.raise_signal(signal.SIGINT)
        return original(v) if v is not None else original()
    mfli.auxouts[0].offset = offset
    outcome, _, _ = check(mfli, GATE_ON_AUX1, "r", "rewired")
    assert outcome == "KeyboardInterrupt" and 0.0 < mfli.auxouts[0]._offset < 2.5, (outcome, mfli.auxouts[0]._offset)
    assert saved_is(STANDARD), "the record must not change after an interrupted re-cable"


def test_unknown_old_wiring_uses_the_most_cautious_step():
    fresh_record()
    mfli = mfli_with(bias_on_at=0.5, aux=(0.2, 0, 0, 0))
    outcome, _, _ = check(mfli, STANDARD, "r", "r", "rewired")
    smallest = min(STEPS["gate_increment"], STEPS["bias_increment"])
    assert outcome == "continued" and not mfli.sigouts[0]._on and mfli.auxouts[0]._offset == 0.0
    assert largest_step(mfli, "sigout0", 0.5) <= smallest + 1e-12 and largest_step(mfli, "auxout0", 0.2) <= smallest + 1e-12
    assert first_index(mfli, "sigout0.on", False) < first_index(mfli, "auxout0.offset"), "unknown roles: sigout first"


def test_new_ramp_settings_only_update_the_record():
    fresh_record(STANDARD, confirmed="2026-11-01 09:00")
    outcome, prompts, _ = check(mfli_with(), STANDARD, steps={**STEPS, "gate_increment": 0.02})
    record, _ = ws.load_record()
    assert outcome == "continued" and prompts == []
    assert record.confirmed == "2026-11-01 09:00" and record.voltage_steps["gate_increment"] == 0.02


def test_re_cabling_to_and_between_the_auxout_wirings():
    fresh_record(STANDARD)
    mfli = mfli_with(aux=(2.5, 0, 0, 0))                     # the old gate at 2.5 V
    assert check(mfli, EXTERNAL, "r", "rewired")[0] == "continued" and mfli.auxouts[0]._offset == 0.0
    assert check(mfli, ADD, "rewired")[0] == "continued" and saved_is(ADD)


# ---------------------------------------------------------------- more outputs, by name (more_outputs)

def test_a_record_from_before_more_outputs_still_reads():
    """A record as written before more_outputs existed: it reads as having none, and an unchanged wiring asks
    nothing."""
    fresh_record()
    os.makedirs(os.path.dirname(ws.state_file()), exist_ok=True)
    with open(ws.state_file(), "w") as f:
        f.write("# Written by lab_scripts_fridge: the MFLI wiring last confirmed on this PC. Do not edit.\n")
        yaml.safe_dump({"computer": ws.this_computer(), "confirmed": "2026-12-01 10:00",
                        "roles": {"V_sd": "aux0+add", "V_ac": "sigout", "V_g": "aux1"}, "dividers": {"sigout": 1000.0},
                        "preset": "aux_dc_add", "voltage_steps": STEPS}, f, default_flow_style=False, sort_keys=False)
    record, reason = ws.load_record()
    assert record is not None and record.wiring.more_outputs == {}, reason
    assert check(mfli_with(), ADD)[:2] == ("continued", []), "unchanged: nothing is asked"


def test_the_record_keeps_more_outputs_in_their_order():
    """The wiring's order (V_sd, V_g, then more_outputs as written) survives the record: here not alphabetical."""
    gate_first = resolve_wiring("aux_dc_add", {"sigout": 1000, "aux2": 1}, 1e-7,
                                more_outputs={"V_hg": HEATER_GATE, "V_h": HEATER_BIAS})
    fresh_record(gate_first)
    record, _ = ws.load_record()
    assert list(record.wiring.more_outputs) == ["V_hg", "V_h"] and record.wiring.kind_of("V_hg") == "gate"
    assert ws.same_cabling(record.wiring, gate_first) and ws.same_cabling(record.wiring, HEATER), \
        "the order alone isn't a re-cable"


def test_a_change_of_a_named_output_is_a_re_cable():
    def heater(bias=HEATER_BIAS, gate=HEATER_GATE, dividers=None):
        return resolve_wiring("aux_dc_add", dividers or {"sigout": 1000, "aux2": 1, "aux3": 1}, 1e-7,
                              more_outputs={"V_h": bias, "V_hg": gate})
    assert not ws.same_cabling(ADD, HEATER), "the heater added"
    assert not ws.same_cabling(HEATER, heater(bias={"kind": "bias", "output": "aux3"},
                                              gate={"kind": "gate", "output": "aux2"})), "its outputs swapped"
    assert not ws.same_cabling(HEATER, heater(bias={"kind": "gate", "output": "aux2"})), "V_h now a gate"
    assert not ws.same_cabling(HEATER, heater(dividers={"sigout": 1000, "aux2": 10})), "V_h's divider changed"
    assert ws.same_cabling(HEATER, heater()), "the same (a divider of 1 given for the gate's output too)"


def test_adding_the_heater_re_cables_only_its_auxouts():
    """The heater's auxouts, live (aux2 at 0.3 V; aux3 in demodulator mode, as LabOne starts it), are made safe before
    you're asked to cable them, each shown by its name on the panel; the thermometer's outputs aren't touched."""
    fresh_record(ADD)
    mfli = mfli_with(aux=(0.2, 1.0, 0.3, 0.0), demodulator_mode=(3,))
    outcome, prompts, printed = check(mfli, HEATER, "r", "rewired")
    assert outcome == "continued" and saved_is(HEATER), outcome
    assert mfli.auxouts[2]._offset == 0.0 and mfli.auxouts[3]._outputselect == -1
    assert (mfli.auxouts[0]._offset, mfli.auxouts[1]._offset) == (0.2, 1.0), "the thermometer's outputs: left alone"
    assert not any(e[0].startswith(("auxout0", "auxout1", "sigout0")) for e in mfli.events), mfli.events
    shown = "\n".join(printed + prompts)
    assert "Aux Out 3 (aux2)" in shown and "Aux Out 4 (aux3)" in shown, shown
    assert "V_h's line (a bias)" in shown and "V_hg's line (a gate)" in shown, shown


def test_the_heater_bias_goes_to_0_before_its_gate():
    """Every gate outside every bias, by kind. Both heater outputs re-cabled, both live: the bias (here on aux3, so
    not first by name) is ramped to 0 first. Only the gate V_hg re-cabled (removed), with V_h live: V_h is brought
    to 0 first too."""
    swapped = resolve_wiring("aux_dc_add", {"sigout": 1000, "aux3": 1}, 1e-7,
                             more_outputs={"V_h": {"kind": "bias", "output": "aux3"},
                                           "V_hg": {"kind": "gate", "output": "aux2"}})
    fresh_record(swapped)
    mfli = mfli_with(aux=(0, 0, 1.5, 0.3))                   # the gate (aux2) at 1.5 V, the bias (aux3) at 0.3 V
    assert check(mfli, HEATER, "r", "rewired")[0] == "continued"
    assert first_index(mfli, "auxout3.offset") < first_index(mfli, "auxout2.offset"), "the old bias (aux3) first"
    fresh_record(HEATER)
    mfli = mfli_with(aux=(0, 0, 0.3, 1.5))
    no_gate = resolve_wiring("aux_dc_add", {"sigout": 1000, "aux2": 1}, 1e-7, more_outputs={"V_h": HEATER_BIAS})
    outcome, _, printed = check(mfli, no_gate, "r", "rewired")
    assert outcome == "continued" and mfli.auxouts[2]._offset == 0.0 and mfli.auxouts[3]._offset == 0.0
    assert first_index(mfli, "auxout2.offset") < first_index(mfli, "auxout3.offset"), "V_h to 0 before its gate moves"
    assert any("so the gate is never moved with the bias on" in line for line in printed), printed


def test_make_safe_puts_every_gate_after_the_awg():
    """Two biases (V_sd on the Signal Output, V_h on aux2) and two gates (V_g on aux0, V_hg on aux3): every bias goes
    to 0, then the AWG's output is switched off, then every gate."""
    wiring = resolve_wiring("standard", {"sigout": 1000, "aux2": 1}, 1e-7,
                            more_outputs={"V_h": HEATER_BIAS, "V_hg": HEATER_GATE})
    fresh_record(wiring)
    mfli = mfli_with(bias_on_at=2.0, aux=(2.5, 0, 0.3, 1.5))
    awg = FakeAWG(events=mfli.events)
    awg.submodules["ch1"].on = 1
    printed = make_safe_with_awg(mfli, awg)
    awg_off = [e[0] for e in mfli.events].index("awg: output off")
    assert first_index(mfli, "sigout0.on", False) < awg_off and first_index(mfli, "auxout2.offset") < awg_off
    assert awg_off < first_index(mfli, "auxout0.offset") and awg_off < first_index(mfli, "auxout3.offset"), \
        "the gates only once every bias is at 0 and the AWG is off"
    assert all(mfli.auxouts[i]._offset == 0.0 for i in (0, 2, 3)) and not mfli.sigouts[0]._on
    assert any("Aux Out 4 (aux3)" in line and "V_hg" in line for line in printed), printed


# ---------------------------------------------------------------- make_safe.py

def test_make_safe_brings_everything_to_0_bias_first():
    fresh_record(STANDARD)
    mfli = mfli_with(bias_on_at=2.0, aux=(2.5, 0, 0, 0))
    class Station:
        pass
    station = Station()
    station.mfli = mfli
    make_safe.initialise_station = lambda required_instruments: station
    with keyboard("y") as (_, printed):
        make_safe.main()
    assert not mfli.sigouts[0]._on and mfli.sigouts[0]._offset == 0.0 and mfli.auxouts[0]._offset == 0.0
    assert first_index(mfli, "sigout0.on", False) < first_index(mfli, "auxout0.offset")
    assert largest_step(mfli, "sigout0", 2.0) <= 1.0 + 1e-12 and largest_step(mfli, "auxout0", 2.5) <= 0.05 + 1e-12
    assert any("All outputs are safe" in line for line in printed)


def test_make_safe_changes_nothing_unless_asked():
    fresh_record(STANDARD)
    mfli = mfli_with(bias_on_at=2.0)
    class Station:
        pass
    station = Station()
    station.mfli = mfli
    make_safe.initialise_station = lambda required_instruments: station
    with keyboard("n"):
        make_safe.main()
    assert not mfli.events and mfli.sigouts[0]._offset == 2.0


def make_safe_with_awg(mfli, awg=None, answer="y", config=None, load=None):
    """Run make_safe.py with this MFLI and (optionally) AWG. Returns the console lines."""
    class Station:
        pass
    station = Station()
    station.mfli = mfli
    if awg is not None:
        station.awg = awg
    if config is not None:
        station.config, station.load_instrument = config, load
    make_safe.initialise_station = lambda required_instruments: station
    with keyboard(answer) as (_, printed):
        make_safe.main()
    return printed


def test_make_safe_switches_the_awg_off_between_the_bias_and_the_gate():
    fresh_record(STANDARD)
    mfli = mfli_with(bias_on_at=2.0, aux=(2.5, 0, 0, 0))
    awg = FakeAWG(events=mfli.events)
    awg.submodules["ch1"].on = 1
    printed = make_safe_with_awg(mfli, awg)
    names = [e[0] for e in mfli.events]
    bias_off, awg_off, stop = first_index(mfli, "sigout0.on", False), names.index("awg: output off"), names.index("awg: stop")
    assert bias_off < awg_off < stop < first_index(mfli, "auxout0.offset"), "bias, then the AWG, then the gate"
    assert awg.submodules["ch1"].on == 0 and not awg.running and mfli.auxouts[0]._offset == 0.0
    assert any("output ON on channel 1" in line for line in printed) and any("All outputs are safe" in line for line in printed)


def test_make_safe_with_unknown_roles_switches_the_awg_last():
    fresh_record()                                            # no record: the roles aren't known
    mfli = mfli_with(bias_on_at=2.0, aux=(0.5, 0, 0, 0))
    awg = FakeAWG(events=mfli.events)
    awg.submodules["ch2"].on = 1
    make_safe_with_awg(mfli, awg)
    names = [e[0] for e in mfli.events]
    assert names.index("awg: output off") > max(i for i, n in enumerate(names) if n.endswith(".offset") or n.endswith(".on"))


def test_make_safe_with_only_the_awg_on():
    fresh_record(STANDARD)
    mfli = mfli_with()
    awg = FakeAWG()
    awg.submodules["ch3"].on = 1
    printed = make_safe_with_awg(mfli, awg)
    assert awg.submodules["ch3"].on == 0 and not mfli.events and any("All outputs are safe" in l for l in printed)
    untouched = FakeAWG()
    untouched.submodules["ch1"].on = 1
    make_safe_with_awg(mfli_with(), untouched, answer="n")
    assert untouched.submodules["ch1"].on == 1 and not untouched.log, "nothing changes unless asked"


def test_make_safe_carries_on_if_the_awg_does_not_answer():
    fresh_record(STANDARD)
    mfli = mfli_with(bias_on_at=2.0)
    def refuse(name):
        raise ConnectionError("simulated: no answer")
    printed = make_safe_with_awg(mfli, config={"instruments": {"awg": {}, "mfli": {}}}, load=refuse)
    assert any("The AWG didn't answer" in line and "by hand" in line for line in printed), printed
    assert not mfli.sigouts[0]._on and any("All outputs are safe" in line for line in printed)
    no_awg = make_safe_with_awg(mfli_with(bias_on_at=1.0), config={"instruments": {"mfli": {}}}, load=refuse)
    assert not any("AWG" in line for line in no_awg), "no AWG in the station config: not mentioned at all"


# ---------------------------------------------------------------- handing the auxouts to manual mode

def test_take_manual_control_switches_unless_the_output_would_jump():
    def attempt(mode=-1, outputting=0.0, offset=0.0, preoffset=0.0, answer="a"):
        mfli = FakeMFLI(fixed_config().mfli)
        aux = mfli.auxouts[1]
        aux._outputselect, aux._demod_value, aux._offset, aux._preoffset = mode, outputting, offset, preoffset
        with keyboard(answer) as (prompts, _):
            try:
                take_manual_control(mfli, 1)
                result = "switched" if mode != -1 else "nothing to do"
            except UserAbort:
                result = "aborted"
        return result, bool(prompts), aux._outputselect, aux.value()
    assert attempt() == ("nothing to do", False, -1, 0.0), "already manual: nothing sent"
    assert attempt(mode=0) == ("switched", False, -1, 0.0), "demodulator mode at 0 V: switched, no question"
    assert attempt(mode=0, outputting=4e-3) == ("switched", False, -1, 0.0), "lock-in noise (4 mV): switched, no question"
    for label, kwargs in (("outputting 0.5 V", {"outputting": 0.5}), ("offset 2.5 V stored", {"offset": 2.5}),
                          ("preoffset 0.3", {"preoffset": 0.3})):
        result, asked, mode, _ = attempt(mode=0, **kwargs)
        assert (result, asked, mode) == ("aborted", True, 0), f"{label}: should ask, and [a] leaves it alone"
    result, asked, mode, volts = attempt(mode=0, outputting=0.5, offset=0.2, answer="s")
    assert (result, asked, mode, volts) == ("switched", True, -1, 0.2), "[s]: switched; it now outputs its offset"
    result, _, _, volts = attempt(mode=0, preoffset=1e-3, offset=0.0)
    assert result == "switched" and volts == 0.0, "the preoffset is zeroed, so the output is the offset alone"


class _Recorder:
    """Stands in for every lock-in node the set-up touches other than the outputs (inputs, demodulator...)."""
    def __init__(self, path=""):
        self._path = path
    def __getattr__(self, name):
        return _Recorder(f"{self._path}.{name}")
    def __getitem__(self, i):
        return _Recorder(f"{self._path}[{i}]")
    def __call__(self, *args):
        return 0


class _Lockin:
    def __init__(self, fake):
        self._fake = fake
    def __getattr__(self, name):
        if name == "demods":            # the simulated sample (incl. Aux In 1); every other demod setting is recorded
            demod = _Recorder("demods[0]")
            demod.sample = self._fake.demods[0].sample
            return [demod]
        return getattr(self._fake, name) if name in ("sigouts", "auxouts") else _Recorder(name)


def test_set_up_sets_add_and_hands_over_the_auxouts():
    cfg = fixed_config()
    def set_up(wiring, add_now=False, sigout_on=False, demodulator_mode=(), aux_in_1=None):
        # aux_in_1: volts on aux0, cabled into Aux In 1 (None: nothing cabled into Aux In 1)
        fake = FakeMFLI(cfg.mfli, route=("aux_add", 0) if aux_in_1 is not None else ("sigout",))
        fake.sigouts[0]._add, fake.sigouts[0]._on = bool(add_now), sigout_on
        if add_now == "unreadable":                  # reading 'add' fails; setting it works
            setter = fake.sigouts[0].add
            def add(v=None):
                if v is None:
                    raise ConnectionError("simulated: 'add' could not be read")
                setter(v)
            fake.sigouts[0].add = add
        if aux_in_1 is not None:
            fake.auxouts[0]._offset = aux_in_1
        for i in demodulator_mode:
            fake.auxouts[i]._outputselect = 0
        class Station:
            pass
        station = Station()
        station.mfli = _Lockin(fake)
        station.components = {"mfli": station.mfli}
        setup_mod.apply_lockin_config(station, cfg, wiring)
        return fake
    fake = set_up(STANDARD, demodulator_mode=(0,))
    assert fake.auxouts[0]._outputselect == -1 and fake.sigouts[0]._add is False
    # every auxout in the wiring, the named ones too (here a heater's); one not in the wiring is left as it is
    heater = resolve_wiring("standard", {"sigout": 1000, "aux2": 1}, 1e-7,
                            more_outputs={"V_h": HEATER_BIAS, "V_hg": HEATER_GATE})
    fake = set_up(heater, demodulator_mode=(1, 2, 3))
    assert fake.auxouts[2]._outputselect == fake.auxouts[3]._outputselect == -1, "the heater's auxouts: manual"
    assert fake.auxouts[1]._outputselect == 0, "aux1 isn't in the wiring: left in demodulator mode"
    fake = set_up(ADD, demodulator_mode=(0, 1))
    assert fake.sigouts[0]._add is True and fake.auxouts[0]._outputselect == fake.auxouts[1]._outputselect == -1
    # 'add' must change with the sigout ON: fine if Aux In 1 is at ~0 V (nothing changes at the output)...
    assert set_up(ADD, sigout_on=True, aux_in_1=0.0).sigouts[0]._add is True
    assert set_up(STANDARD, add_now=True, sigout_on=True, aux_in_1=0.0).sigouts[0]._add is False
    # ...refused if there is DC on Aux In 1 (it would be added or removed at once), and nothing is changed
    refused(lambda: set_up(ADD, sigout_on=True, aux_in_1=1.0), "Aux In 1 reads 1 V", RuntimeError)
    refused(lambda: set_up(STANDARD, add_now=True, sigout_on=True, aux_in_1=1.0), "Aux In 1 reads 1 V", RuntimeError)
    assert set_up(STANDARD, add_now=True).sigouts[0]._add is False, "back to standard: add switched off (sigout off)"
    # 'add' unreadable: treated as a change. Sigout ON with DC on Aux In 1: refused; ~0 V, or sigout off: set
    refused(lambda: set_up(STANDARD, add_now="unreadable", sigout_on=True, aux_in_1=1.0),
            "unknown: it could not be read", RuntimeError)
    assert set_up(ADD, add_now="unreadable", sigout_on=True, aux_in_1=0.0).sigouts[0]._add is True
    assert set_up(STANDARD, add_now="unreadable").sigouts[0]._add is False
    assert set_up(EXTERNAL, demodulator_mode=(0, 1)).sigouts[0]._add is False


if __name__ == "__main__":
    run_tests(globals())
