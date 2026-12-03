"""
Reading an answer at the console one key at a time (core/keyboard.py), with a stand-in keyboard. No instruments
needed.

Run from the scripts folder:      python tests/test_keyboard.py

Checked: a typed line (shown as typed); Backspace; arrow and function keys ignored; keys pressed before the question
thrown away; an answer from elsewhere ending the wait and dropping a half-typed line; Ctrl+C arriving as a key
raised as Ctrl+C; nothing typed: it keeps waiting (and keeps looking for an answer from elsewhere).
"""

import signal

import helpers  # noqa: F401  (sets up the import path)
from helpers import run_tests

from core.keyboard import read_line  # noqa: E402


class Keys:
    """A keyboard: `before` were pressed before the question; then `script` gives, at each look, the keys pressed
    since the last look."""

    def __init__(self, script, before=""):
        self.buffer, self.script, self.shown, self.looks = list(before), list(script), [], 0

    def available(self):
        if not self.buffer and self.script:
            self.buffer.extend(self.script.pop(0))
        return bool(self.buffer)

    def read(self):
        return self.buffer.pop(0)

    def write(self, text):
        self.shown.append(text)

    def discard_typeahead(self):
        self.buffer.clear()


class Pause:
    def __init__(self):
        self.waits = 0

    def wait(self, seconds):
        self.waits += 1


def never():
    return None


def test_a_typed_line_shown_as_typed():
    keys = Keys(["r", "", "\r"])
    assert read_line("Choose r / m / a: ", never, keys, Pause()) == ("console", "r")
    assert "".join(keys.shown) == "Choose r / m / a: r\n"


def test_backspace_and_special_keys():
    keys = Keys(["x\x08\x08r", "\xe0K", "\x00;e", "wired\r"])
    assert read_line("Type rewired: ", never, keys, Pause()) == ("console", "rewired")
    assert "".join(keys.shown) == "Type rewired: x\b \brewired\n"


def test_keys_pressed_before_the_question_never_answer_it():
    keys = Keys(["a\r"], before="r\r")
    assert read_line("Choose r / m / a: ", never, keys, Pause()) == ("console", "a")


def test_an_answer_from_elsewhere_ends_the_wait_and_drops_a_half_typed_line():
    looks = []

    def panel():
        looks.append(1)
        return "r" if len(looks) == 2 else None
    keys = Keys(["a", "", "\r"])          # 'a' typed (first look), then the panel answers (second) before Enter
    assert read_line("Choose r / m / a: ", panel, keys, Pause()) == ("elsewhere", "r")
    assert keys.script == ["\r"], "the Enter is never read: the next question starts afresh (type-ahead thrown away)"
    assert "".join(keys.shown) == "Choose r / m / a: a\n"


def test_ctrl_c_as_a_key_is_ctrl_c():
    raised = []
    original = signal.signal(signal.SIGINT, lambda signum, frame: raised.append(signum))
    try:
        keys = Keys(["\x03", "a\r"])
        assert read_line("Choose r / m / a: ", never, keys, Pause()) == ("console", "a")
    finally:
        signal.signal(signal.SIGINT, original)
    assert raised == [signal.SIGINT], "raised through the installed handler (as a real Ctrl+C)"


def test_nothing_typed_keeps_waiting_and_looking():
    looks = []

    def panel():
        looks.append(1)
        return "g" if len(looks) == 50 else None
    pause = Pause()
    assert read_line("Type w, g or a: ", panel, Keys([]), pause) == ("elsewhere", "g")
    assert pause.waits == 49


if __name__ == "__main__":
    run_tests(globals())
