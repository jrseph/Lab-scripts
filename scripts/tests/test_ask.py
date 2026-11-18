"""
The question layer (core/ask.py): at the keyboard, unattended, and through a stand-in for a GUI.
No instruments needed.

Run from the scripts folder:      python tests/test_ask.py

Checked:
  - at the keyboard it behaves as before (a wrong answer is asked again);
  - unattended, no question ever waits: it gets the answer set in advance or its safe answer (which stops),
    an answer that can't help stops the run instead of repeating for ever, and nothing unsafe happens;
  - every question carries an id, its options and its safe answer, so a GUI can answer it;
  - no keyboard prompt is left in the code a run uses, except where listed (and why).
"""

import glob
import os
import re

import helpers  # noqa: F401  (sets up the import path)
from helpers import LIMITS, SCRIPTS, STEPS, fixed_config, keyboard, no_waiting, refused, run_tests, temporary_experiment

import qcodes as qc  # noqa: E402

from config.wiring import resolve_wiring  # noqa: E402
import config.wiring_state as ws  # noqa: E402
from core import ask  # noqa: E402
from core.safety import UserAbort  # noqa: E402
import engine.sweep as eng  # noqa: E402
from engine.sweep import Axis, Sweep, run_sweep  # noqa: E402
import measurements.instrument_helpers.mfli as mfli_mod  # noqa: E402
from measurements.instrument_helpers.mips import check_switch_heater  # noqa: E402
from measurements.instrument_helpers.rewiring import check_wiring  # noqa: E402
from fake_mfli import FakeMFLI  # noqa: E402

no_waiting(eng, mfli_mod)
EXP = temporary_experiment("ask")
STANDARD = resolve_wiring("standard", {"sigout": 1000}, 1e-7)
GATE_TRACE = Sweep(name="gt", axes=[Axis(control="V_g", values=[1.0, 2.0])], hold={"V_sd": 2e-3}, end={"V_g": 0.5})


def gate_trace(gate_at=7.5, bias_on_at=None):
    """A gate trace with the gate starting OUTSIDE its limits (-6, 6). Returns (outcome, mfli)."""
    cfg = fixed_config()
    station = qc.Station()
    station.mfli = FakeMFLI(cfg.mfli)
    station.mfli.auxouts[0]._offset = gate_at
    if bias_on_at is not None:
        station.mfli.sigouts[0]._on, station.mfli.sigouts[0]._offset = True, bias_on_at
    station.mfli.events.clear()
    try:
        run_sweep(station, EXP, GATE_TRACE, voltage_steps=STEPS, extra_metadata={}, config=cfg,
                  device_limits=LIMITS, wiring=STANDARD)
        return "completed", station.mfli
    except BaseException as e:
        return type(e).__name__, station.mfli


# ---------------------------------------------------------------- the two ways of answering

def test_at_the_keyboard_a_wrong_answer_is_asked_again():
    with keyboard("x", "R") as (prompts, printed):
        reply = ask.choose("demo", "The message", options=("r", "m", "a"), prompt="Choose r / m / a: ", safe="a")
    assert reply == "r" and prompts == ["Choose r / m / a: "] * 2
    assert printed.count("The message") == 1 and "--> Please type r, m or a." in printed


def test_unattended_answers():
    with ask.unattended({"demo": "r"}) as asker:
        assert ask.choose("demo", "set in advance", options=("r", "m", "a"), prompt="?", safe="a") == "r"
        assert ask.choose("other", "not set: the safe answer", options=("y", "n"), prompt="?", safe="n") == "n"
        refused(lambda: ask.wait("by_hand", "Fix it, then press Enter"), "needs someone at the instrument", UserAbort)
    assert asker.history == [("demo", "r", "set in advance"), ("other", "n", "safe answer")]
    with ask.unattended({"demo": "z"}):
        refused(lambda: ask.choose("demo", "m", options=("r", "a"), prompt="?", safe="a"), "the options are r, a")
    with ask.unattended({"demo": "r"}):
        ask.choose("demo", "same", options=("r", "a"), prompt="?", safe="a")
        refused(lambda: ask.choose("demo", "same", options=("r", "a"), prompt="?", safe="a"), "came back unchanged", UserAbort)
    assert isinstance(ask.current(), ask.ConsoleAsker), "back to the keyboard after the with block"


# ---------------------------------------------------------------- the real questions, unattended

def test_gate_outside_limits_unattended_stops_and_moves_nothing():
    with ask.unattended() as asker:
        outcome, mfli = gate_trace()
    assert outcome == "UserAbort" and not mfli.events, outcome
    assert asker.history == [("gate_outside_limits", "a", "safe answer")]


def test_gate_outside_limits_with_an_answer_set_in_advance():
    with ask.unattended({"gate_outside_limits": "r"}):
        outcome, mfli = gate_trace()
    assert outcome == "completed" and abs(next(e[1] for e in mfli.events if e[0] == "auxout0.offset") - 7.45) < 1e-9


def test_an_answer_that_cannot_be_carried_out_stops_instead_of_looping():
    """'Ramp it' set in advance, but the bias is ON, so the gate may not move: the run stops, nothing moved."""
    with ask.unattended({"gate_outside_limits": "r"}):
        outcome, mfli = gate_trace(bias_on_at=2.0)
    assert outcome == "UserAbort" and not mfli.events, outcome
    with ask.unattended({"gate_outside_limits": "m"}):
        outcome, mfli = gate_trace()
    assert outcome == "UserAbort" and not mfli.events, "'fix it by hand' needs someone there"


def test_wiring_check_unattended():
    import tempfile
    os.environ["LAB_SCRIPTS_STATE_DIR"] = tempfile.mkdtemp()
    mfli = FakeMFLI(fixed_config().mfli)
    with ask.unattended():
        refused(lambda: check_wiring(mfli, STANDARD, STEPS), "", UserAbort)
    assert not mfli.events and ws.load_record()[0] is None, "an unknown wiring is never confirmed unattended"
    # a change, with 'ramp them' set in advance: the outputs are made safe, but nobody can re-cable, so it stops
    ws.save_record(STANDARD, STEPS)
    mfli.auxouts[0]._offset = 2.5
    gate_on_aux1 = resolve_wiring({"V_sd": "sigout", "V_ac": "sigout", "V_g": "aux1"}, {"sigout": 1000}, 1e-7)
    with ask.unattended({"wiring_make_safe": "r"}) as asker:
        refused(lambda: check_wiring(mfli, gate_on_aux1, STEPS), "", UserAbort)
    assert mfli.auxouts[0]._offset == 0.0 and ws.same_cabling(ws.load_record()[0].wiring, STANDARD)
    assert [q for q, *_ in asker.history] == ["wiring_make_safe", "wiring_rewired"]


def test_answers_set_in_advance_are_checked_and_shown():
    """unattended_answers in main.py: only questions that can come up during a run, only valid options; shown on
    the confirmation screen. Nothing set: every question gets its safe answer."""
    ask.check_answers({})
    ask.check_answers({"gate_outside_limits": "r", "aux_to_manual": "S"})
    refused(lambda: ask.check_answers({"gate_outside_limit": "r"}), "is not a question that can come up during a run")
    refused(lambda: ask.check_answers({"wiring_unknown": "c"}), "is not a question that can come up during a run")
    refused(lambda: ask.check_answers({"gate_outside_limits": "ramp"}), "the options are r, m, a")
    from engine.confirmation import confirmation_text
    shown = confirmation_text(wiring=STANDARD, magnet=None, names=[], settings=[], reports=[], unattended=True,
                              unattended_answers={"gate_outside_limits": "r"})
    assert "Answers you set in advance: gate_outside_limits -> r" in shown
    assert "Every question gets its safe answer" in confirmation_text(wiring=STANDARD, magnet=None, names=[], settings=[],
                                                                      reports=[], unattended=True)


def test_switch_heater_off_unattended_says_no():
    class Heater:
        def heater_switch(self):
            return "OFF"
    with ask.unattended():
        assert check_switch_heater(Heater()) is False


# ---------------------------------------------------------------- a stand-in for a GUI

class RecordingAsker(ask.Asker):
    """What a GUI would do: receive each question (id, message, options, safe answer) and reply."""
    def __init__(self, replies):
        self.replies, self.questions, self.messages = dict(replies), [], []
    def answer(self, question):
        self.questions.append(question)
        return self.replies[question.id]
    def tell(self, message):
        self.messages.append(message)


def test_a_gui_receives_every_question_with_its_options():
    gui = RecordingAsker({"gate_outside_limits": "r"})
    with ask.use(gui):
        outcome, _ = gate_trace()
    question = gui.questions[0]
    assert outcome == "completed" and question.id == "gate_outside_limits"
    assert question.options == ("r", "m", "a") and question.safe == "a" and "OUTSIDE your gate limits" in question.message


# ---------------------------------------------------------------- nothing left at the keyboard

ALLOWED = {   # files that still read the keyboard directly, and why
    "core/ask.py": "the one place questions are asked",
    "config/utils.py": "the start-up settings prompts, used only by main_classic.py",
    "main_classic.py": "the original main.py, kept as a fallback until the engine is checked on hardware",
    "awg_check.py": "a bench tool, interactive by nature",
    "measurements/gate_trace_as_function_of_field.py": "the original field script, kept as a reference",
}


def test_no_keyboard_prompts_left_in_the_code_a_run_uses():
    found = []
    for path in glob.glob(os.path.join(SCRIPTS, "**", "*.py"), recursive=True):
        relative = os.path.relpath(path, SCRIPTS).replace(os.sep, "/")
        if relative.startswith("tests/") or relative in ALLOWED:
            continue
        for number, line in enumerate(open(path, encoding="utf-8"), start=1):
            if re.search(r"(?<![\w.])input\(", line) and not line.lstrip().startswith("#"):
                found.append(f"{relative}:{number}: {line.strip()}")
    assert not found, "keyboard prompts outside core/ask.py:\n   " + "\n   ".join(found)


if __name__ == "__main__":
    run_tests(globals())
