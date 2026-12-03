"""
For the tests: type keys into ANOTHER process's console (Windows), as if pressed there, e.g. Enter at a run's
confirmation screen, in a run started in a hidden console of its own (tests/test_panel_answers.py).

    python tests/console_input.py <process id> <text>       (escapes as in Python: \\r Enter, \\x03 Ctrl+C)

Run in a process of its own: to reach that console, this one leaves its own (FreeConsole), attaches to it, writes
the keys into its input (WriteConsoleInputW), and is gone.
"""

import ctypes
import sys
from ctypes import wintypes


class _KeyEvent(ctypes.Structure):
    _fields_ = [("bKeyDown", wintypes.BOOL), ("wRepeatCount", wintypes.WORD), ("wVirtualKeyCode", wintypes.WORD),
                ("wVirtualScanCode", wintypes.WORD), ("UnicodeChar", wintypes.WCHAR),
                ("dwControlKeyState", wintypes.DWORD)]


class _Event(ctypes.Union):
    _fields_ = [("KeyEvent", _KeyEvent), ("padding", ctypes.c_byte * 16)]


class _InputRecord(ctypes.Structure):
    _fields_ = [("EventType", wintypes.WORD), ("Event", _Event)]


KEY_EVENT = 0x0001


def type_into(process_id: int, text: str) -> int:
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.FreeConsole()
    if not kernel32.AttachConsole(wintypes.DWORD(process_id)):
        return 2
    kernel32.CreateFileW.restype = wintypes.HANDLE
    handle = kernel32.CreateFileW("CONIN$", 0x80000000 | 0x40000000, 0x1 | 0x2, None, 3, 0, None)
    if handle in (None, wintypes.HANDLE(-1).value):
        return 3
    records = (_InputRecord * (2 * len(text)))()
    for i, char in enumerate(text):
        for j, down in enumerate((True, False)):
            record = records[2 * i + j]
            record.EventType = KEY_EVENT
            record.Event.KeyEvent.bKeyDown = down
            record.Event.KeyEvent.wRepeatCount = 1
            record.Event.KeyEvent.wVirtualKeyCode = 0x0D if char == "\r" else 0
            record.Event.KeyEvent.UnicodeChar = char
    written = wintypes.DWORD()
    ok = kernel32.WriteConsoleInputW(handle, records, len(records), ctypes.byref(written))
    kernel32.CloseHandle(handle)
    return 0 if ok and written.value == len(records) else 4


if __name__ == "__main__":
    sys.exit(type_into(int(sys.argv[1]), sys.argv[2].encode("ascii").decode("unicode_escape")))
