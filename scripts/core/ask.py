"""
Every question the code asks during a run goes through here (and the messages that go with them).

Why: so the same safety questions can be answered in different ways, without changing the checks:
  - at the keyboard (the default); during a run in a real console, read key by key, so the panel (python
    panel.py) can answer too, and keys typed before a question appeared never answer it (ConsoleAsker);
  - unattended (e.g. an overnight queue): a question never blocks the run. It gets the answer decided in
    advance, or else its SAFE answer, which stops that measurement (the queue then goes on with the next, if
    everything was left safe: engine/queue.py); either way it is logged;
  - later, a GUI: it answers the same questions in a dialog, by providing its own Asker.

In the code:
    from core import ask
    choice = ask.choose("gate_outside_limits", message, options=("r", "m", "a"), prompt="Choose r / m / a: ", safe="a")
    ask.wait("gate_fix_by_hand", "Fix the gate, then press Enter to re-check: ")
    ask.tell("--> Can't ramp the gate now ...")

Choosing who answers (e.g. in a queue):
    with ask.unattended({"gate_outside_limits": "r"}):    # answers decided in advance; any other question: its safe answer
        ...

THE QUESTIONS (id: what it asks; options; the SAFE answer, used when nobody is there)
    gate_outside_limits      the gate is already outside its limits: r ramp / m fix by hand / a abort   safe: a
    gate_fix_by_hand         "fix the gate, then press Enter"                                          safe: none (stops)
    wiring_unknown           no confirmed wiring on this PC: c cables match / r re-cable / a abort      safe: a
    wiring_make_safe         outputs must be at 0 V before re-cabling: r ramp / m by hand / a abort     safe: a
    wiring_fix_by_hand       "make the outputs safe, then press Enter"                                  safe: none (stops)
    wiring_rewired           type 'rewired' once the cables match                                       safe: "" (stops)
    aux_to_manual            an auxout in demodulator mode would jump when switched to manual: s / a    safe: a
    switch_heater_off        the magnet looks persistent: continue anyway? y / n                        safe: n
    awg_output_on            before the queue: an AWG output on a gate line is on: o switch it off /
                             q quit                                                                     safe: q
    fridge_unavailable       a measurement uses the fridge (its temperature, or setting it), but the Proteox
                             can't be connected: g go on without it / q quit                            safe: q
    temperature_not_stable   the mixing chamber isn't stable at its setpoint within the timeout:
                             w wait another timeout / g go on anyway / a stop this measurement          safe: a
    make_safe_confirm        make_safe.py: make these outputs safe now? y / n                           safe: n
    fridge_set_confirm       proteox_set_check.py: send this setting to the fridge? y / n               safe: n
    fridge_set_leave         proteox_set_check.py, at the end: s setpoint as before / o heater off /
                             l leave as it is                                                           safe: l
    start_queue              the confirmation screen: Enter starts the queue / q quits                  safe: q
"""

import builtins
import logging
import os
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Optional

from core import keyboard, status
from core.safety import UserAbort


# Questions that can come up while a queue runs, with their options: the ones an answer can be set for in
# advance (main.py: unattended_answers). The other questions are only asked before the queue starts.
DURING_A_RUN = {
    "gate_outside_limits": ("r", "m", "a"),
    "aux_to_manual": ("s", "a"),
    "temperature_not_stable": ("w", "g", "a"),
}


def check_answers(answers: dict) -> None:
    """Answers set in advance (main.py: unattended_answers) must be for a known question, with a valid option."""
    for question_id, reply in answers.items():
        if question_id not in DURING_A_RUN:
            raise ValueError(f"unattended_answers: '{question_id}' is not a question that can come up during a run. "
                             f"They are: {', '.join(DURING_A_RUN)}.")
        options = DURING_A_RUN[question_id]
        if str(reply).strip().lower() not in options:
            raise ValueError(f"unattended_answers['{question_id}'] = {reply!r}: the options are {', '.join(options)}.")


@dataclass
class Question:
    id: str                              # see the list above
    message: str                         # what the user needs to know (may be empty)
    prompt: str                          # the line the answer is typed after
    options: Optional[tuple] = None      # the allowed answers (lower case); None: free text, or just Enter
    safe: Optional[str] = None           # the answer when nobody is there; None: nobody there means stop
    kind: str = "choose"                 # "choose", "wait" (press Enter when done) or "text"


class Asker:
    """Answers questions. Subclass this for a new way of answering (e.g. a GUI dialog)."""

    def answer(self, question: Question) -> str:
        raise NotImplementedError

    def tell(self, message: str) -> None:
        """A message to the user that isn't a question (e.g. why an answer can't be carried out)."""
        raise NotImplementedError


def _please_type(options) -> str:
    return f"--> Please type {', '.join(options[:-1])} or {options[-1]}." if len(options) > 1 else f"--> Please type {options[0]}."


def _input_is_pythons_own() -> bool:
    """input() not replaced (the tests replace it with their own, which must then answer every question)."""
    return isinstance(builtins.input, type(len)) and getattr(builtins.input, "__module__", None) == "builtins"


PLAIN_INPUT = "LAB_SCRIPTS_PLAIN_INPUT"


def plain_input_asked() -> bool:
    """The way back to plain typing, if reading key by key ever misbehaves in a terminal: in that console,
        set LAB_SCRIPTS_PLAIN_INPUT=1          (then python main.py as usual)
    and every question is typed with input(), as before 2026-12-03 (the panel can then only show them; type-ahead
    is no longer thrown away). Anything but empty or 0 counts."""
    return os.environ.get(PLAIN_INPUT, "").strip() not in ("", "0")


# Answered only in the console, even during a run (starting a queue from the panel is a later step)
CONSOLE_ONLY = ("start_queue",)


class ConsoleAsker(Asker):
    """
    At the keyboard: the message is printed, then the prompt; an answer that isn't an option is asked again.

    During a run (core/status.py publishing) in a real Windows console, the keys are read one at a time
    (core/keyboard.py) instead of input(): keys pressed before the question appeared are thrown away, so type-ahead
    never answers it; and the panel can answer it too (not the CONSOLE_ONLY ones), whichever comes first. A panel
    answer is checked by the run (core/status.py: still this question, one of its options), printed here, and logged.
    Anywhere else (not a run, Spyder's console, a pipe, the tests' own input()), or with LAB_SCRIPTS_PLAIN_INPUT=1
    set in that console (plain_input_asked): input(), as always.
    """
    keys = None              # (the tests: a stand-in keyboard for core/keyboard.read_line)

    def _reads_keys(self) -> bool:
        return (status.publishing_now() and _input_is_pythons_own() and not plain_input_asked()
                and (self.keys is not None or keyboard.is_console()))

    def answer(self, question: Question) -> str:
        if question.message:
            print(question.message)
        by_keys = self._reads_keys()
        serial = status.ask(question, answerable=by_keys and question.id not in CONSOLE_ONLY)   # (the panel shows it)
        try:
            reply, by = self._read(question, by_keys, serial)
        except BaseException:
            status.question(None)            # (e.g. Ctrl+C at the question: none waits any more)
            raise
        status.answered(serial, by, reply)
        return reply

    def _read(self, question: Question, by_keys: bool, serial) -> tuple[str, str]:
        while True:
            if by_keys:
                source, reply = keyboard.read_line(question.prompt, lambda: status.take_panel_answer(serial),
                                                   keys=self.keys)
                by = "the panel" if source == "elsewhere" else "the console"
            else:
                reply, by = input(question.prompt), "the console"
            reply = reply.strip()
            if by == "the panel":
                print(f"Answered from the panel: {reply or '(Enter)'}")
            if question.options is None:
                return reply, by
            reply = reply.lower()
            if reply in question.options:
                return reply, by
            print(_please_type(question.options))

    def tell(self, message: str) -> None:
        print(message)


@dataclass
class UnattendedAsker(Asker):
    """
    Nobody at the keyboard. Each question gets the answer set in advance for its id (`answers`), or else its
    safe answer; a question with neither stops the measurement (UserAbort). Every answer is logged and kept in
    `history`. If the same question comes back with nothing changed, the answer didn't help: the measurement
    stops, rather than asking for ever. (A queue uses a new one for each measurement.)
    """
    answers: dict = field(default_factory=dict)
    history: list = field(default_factory=list)       # (question id, answer, "set in advance" or "safe answer")
    _last: Optional[tuple] = None

    def answer(self, question: Question) -> str:
        if (question.id, question.message) == self._last:
            raise UserAbort(f"unattended: '{question.id}' came back unchanged after the answer "
                            f"'{self.history[-1][1]}', so that answer can't resolve it")
        self._last = (question.id, question.message)
        if question.id in self.answers:
            reply, how = str(self.answers[question.id]).strip().lower(), "set in advance"
            if question.options is not None and reply not in question.options:
                raise ValueError(f"The answer set in advance for '{question.id}' is '{reply}', but the options are "
                                 f"{', '.join(question.options)}.")
        elif question.safe is not None:
            reply, how = question.safe, "safe answer"
        else:
            raise UserAbort(f"unattended: '{question.id}' needs someone at the instrument ({question.prompt.strip()})")
        self.history.append((question.id, reply, how))
        first_line = next((line.strip() for line in question.message.splitlines() if line.strip()), question.prompt.strip())
        logging.warning(f"Unattended: '{question.id}' answered '{reply}' ({how}). The question: {first_line}")
        return reply

    def tell(self, message: str) -> None:
        logging.warning(message.strip())


_current: Asker = ConsoleAsker()


def current() -> Asker:
    return _current


@contextmanager
def use(asker: Asker):
    """Answer every question inside the `with` block with this Asker."""
    global _current
    previous, _current = _current, asker
    try:
        yield asker
    finally:
        _current = previous


def unattended(answers: Optional[dict] = None):
    """Nobody at the keyboard inside the `with` block: answers set in advance, or the safe ones."""
    return use(UnattendedAsker(answers=dict(answers or {})))


def choose(question_id: str, message: str, *, options: tuple, prompt: str, safe: Optional[str]) -> str:
    """One of `options` (lower case)."""
    return _current.answer(Question(question_id, message, prompt, tuple(options), safe, "choose"))


def wait(question_id: str, prompt: str, message: str = "") -> None:
    """Wait for the user to do something by hand and press Enter. Unattended, this stops the run."""
    _current.answer(Question(question_id, message, prompt, None, None, "wait"))


def text(question_id: str, prompt: str, *, message: str = "", safe: Optional[str] = None) -> str:
    """Free text."""
    return _current.answer(Question(question_id, message, prompt, None, safe, "text"))


def tell(message: str) -> None:
    _current.tell(message)
