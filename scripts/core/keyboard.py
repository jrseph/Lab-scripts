"""
Reading an answer at the console one key at a time, while also watching for the same question to be answered
elsewhere (the panel: core/status.py). Used by core/ask.py's ConsoleAsker during a run, in a real Windows console.

Why not input(): a console read can't be cancelled, so an answer from the panel would leave input() waiting, and the
next line typed would then answer the NEXT question. Reading the keys ourselves, nothing is left behind:
  - keys pressed BEFORE the question was shown are thrown away (type-ahead never answers a question);
  - an answer from elsewhere ends the wait, and a half-typed line is simply dropped;
  - typed: each key is shown as it is typed; Backspace removes the last one; Enter ends the line; the arrow and
    function keys are ignored; Ctrl+C is Ctrl+C (the console normally sends it as the usual interrupt; if it ever
    arrives as a key, it is raised as one, through the same handler).

    source, line = read_line("Choose r / m / a: ", other=lambda: answer_from_the_panel_or_None)
    # source: "console" (typed, then Enter) or "elsewhere" (`other` gave an answer first)
"""

import os
import signal
import sys
import threading
from typing import Callable, Optional

CHECK_EVERY_S = 0.05      # how often the keyboard and `other` are looked at while waiting


def is_console() -> bool:
    """True if the keys can be read one at a time here: a real Windows console (not Spyder's, not a pipe)."""
    if os.name != "nt" or sys.stdin is None:
        return False
    try:
        return sys.stdin.isatty()
    except (AttributeError, ValueError):
        return False


class ConsoleKeys:
    """The console's keyboard (msvcrt) and screen. A test gives read_line a stand-in with the same four methods."""

    def __init__(self):
        import msvcrt
        self._msvcrt = msvcrt

    def available(self) -> bool:
        return self._msvcrt.kbhit()

    def read(self) -> str:
        return self._msvcrt.getwch()

    def write(self, text: str) -> None:
        sys.stdout.write(text)
        sys.stdout.flush()

    def discard_typeahead(self) -> None:
        while self._msvcrt.kbhit():
            self._msvcrt.getwch()


def read_line(prompt: str, other: Callable[[], Optional[str]], keys=None, pause: Optional[threading.Event] = None):
    """Show `prompt`, then wait for a line typed at the console or an answer from `other` (None: none yet), whichever
    comes first. Returns ("console", the line) or ("elsewhere", the answer). See the module docstring."""
    keys = keys or ConsoleKeys()
    pause = pause or threading.Event()                  # (Event.wait: real time, also in a simulated run)
    keys.discard_typeahead()
    keys.write(prompt)
    typed = []
    while True:
        answer = other()
        if answer is not None:
            keys.write("\n")                            # (anything half-typed is dropped)
            return "elsewhere", answer
        while keys.available():
            key = keys.read()
            if key in ("\x00", "\xe0"):                 # an arrow or function key: two codes, both ignored
                keys.read()
            elif key == "\x03":                         # Ctrl+C as a key: raised as Ctrl+C (the same handler)
                keys.write("\n")
                signal.raise_signal(signal.SIGINT)
            elif key in ("\r", "\n"):
                keys.write("\n")
                return "console", "".join(typed)
            elif key == "\x08":                         # Backspace
                if typed:
                    typed.pop()
                    keys.write("\b \b")
            elif key.isprintable():
                typed.append(key)
                keys.write(key)
        pause.wait(CHECK_EVERY_S)
