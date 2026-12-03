"""
panel.py - the control panel: one window beside your editor that shows the queue as written (checked again every
time you save main.py or a file in my_setup/) and, later, what a running queue is doing. It never changes a setting
and never talks to an instrument: you still write everything in the files, and run  python main.py  as before.

Run from this folder, in the measurement environment (qcodes-2026-12):
    python panel.py

What each tab shows: gui/window.py; the plan: docs/design.md ("How this leads to a GUI").
"""

import sys

from gui.window import main

if __name__ == "__main__":
    sys.exit(main())
