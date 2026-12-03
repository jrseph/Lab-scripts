"""
panel.py - the control panel: one window beside your editor that shows the queue as written (checked again every
time you save main.py or a file in my_setup/) and what a running queue is doing. It never changes a setting and
never talks to an instrument: you still write everything in the files. A run is started with  python main.py  as
before, or with the Plan tab's Start buttons, which open exactly that in a console window of its own.

Run from this folder, in the measurement environment (qcodes-2026-12):
    python panel.py

What each tab shows: gui/window.py; the plan: docs/design.md ("How this leads to a GUI").
"""

import sys

from gui.window import main

if __name__ == "__main__":
    sys.exit(main())
