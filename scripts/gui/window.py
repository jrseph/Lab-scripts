"""
The control panel's window (python panel.py): one window, four tabs. Nothing in it changes a setting or talks to an
instrument (docs/design.md, "How this leads to a GUI").

  Plan    the queue as written in main.py and my_setup/, checked as python main.py --check does, again every time
          one of those files is saved, or any other file the check read (gui/plan_check.files_read: e.g.
          config/wiring_presets.py, a file the queue imports, the wiring record). While a run is going, a banner
          says this is NOT what it is running. Its Start buttons open  python main.py  (or --simulate) in a console
          window of its own, as if typed there (gui/plan_view.why_no_start: when they can be used).
  Pulses  to come (docs/roadmap.md).
  Run     what a run is doing, from the status it publishes (core/status.py) and the run lock (gui/run_view.py says
          which run, and what to say: running, another program using the instruments, ended WITHOUT finishing,
          ended). Real and simulated runs. Its controls send the run commands it acts on (stop now, stop after this
          measurement, an answer to its question); Make safe... opens make_safe.py in a window of its own; Add a
          note... saves a note with the selected measurement's data (core/notes.py, as python note.py does).
  Log     that run's log file, as the console shows it (or everything in it).

Each check runs in a process of its own (gui/plan_check.py: main.py is only read, never run), so the window never
waits for it, and a mistake in the files can't take the window down: it shows the error, with its file and line.
"""

import datetime
import os
import sys
import tempfile

from PyQt5 import QtCore, QtGui, QtWidgets

from core import run_lock
from engine.check import CHECK_VERSION
from gui import plan_view, run_view

POLL_FILES_MS = 1000           # how often the files are looked at for a new save
POLL_RUN_MS = 2000             # how often the run lock is looked at (core/run_lock.holder())
CHECK_TIMEOUT_MS = 180_000     # a check taking longer than this is stopped

PROBLEM_COLOUR = QtGui.QColor(180, 0, 0)
WARNING_COLOUR = QtGui.QColor(150, 90, 0)
BANNER_STYLE = "background: #fff3c4; border: 1px solid #c9a227; padding: 4px;"

HEADER_TIPS = {
    "measurement": "Its name in the queue. Hover a cell for its full dataset name.",
    "sweeps": "The controls swept, outer axis first, with their range and number of values.",
    "holds": "The controls held at one value for the whole measurement (events on a time axis change them).",
    "acquires": "What is read and saved at each point.",
    "duration": "Only the predictable waits: lock-in settling, voltage and magnet ramps, pauses, the AWG, and the "
                "minimum stable time at each temperature. NOT the time the fridge takes to reach each temperature, "
                "nor talking to the instruments. Hover a cell for where the time goes.",
    "frequency": "The lock-in's oscillator frequency (DC: the current is measured directly). * marks a lock-in "
                 "setting that changed from the measurement before.",
    "excitation": "The lock-in's AC excitation amplitude (peak), at the device: the divider is applied for you.",
    "time constant": "The time constant of the lock-in's low-pass filter.",
    "filter order": "The order of the lock-in's low-pass filter (1 to 8).",
    "settling": "How long each point waits, in filter time constants, and how far the filter has settled by then.",
    "pulse": "The AWG pulse played during this measurement (only during it). Hover a cell for all of it: its shape step "
             "by step, the line, what the AWG plays.",
    "ends at": "Where the measurement leaves its controls (its end). The gate goes there however it ends; the field and "
               "the fridge only if it completes (after a stop, the magnet holds where it is and the heater is left as it "
               "is). The bias always ends at 0 V with its output off.",
    "check": "Problems stop the queue from starting; warnings don't. Hover a cell for them; the full check is below.",
}

PLACEHOLDERS = {
    "Pulses": "Each pulse as the gate sees it, redrawn whenever you save: to come.\n\n"
              "Until then:  python preview_pulse.py <name>",
}
POLL_STATUS_MS = 500           # how often the run's status (core/status.py) is looked at
ACK_WAIT_S = 3.0               # a command the run hasn't confirmed by then: said so (press Ctrl+C in its console)
START_WAIT_S = 60.0            # a run the panel opened that hasn't started by then: said so (look in its window)
START_TIPS = {
    "real": "Opens  python main.py  in a console window of its own, as if typed there: it checks your files again as "
            "they are then, connects the instruments, asks its start-up questions, and shows the confirmation screen "
            "(answer them in the Run tab, or in that window): nothing moves before the confirmation screen is "
            "answered. That window is the run's console: Ctrl+C there stops it, as always. Don't close it while the "
            "run is going (that stops the run without its cleanup); it stays open when the run ends.",
    "simulated": "Opens  python main.py --simulate  in a console window of its own: the same, on simulated "
                 "instruments (nothing is connected), into a database of its own.",
}
NOTE_TIP = ("Adds a note to run {run_id} (the measurement selected below), saved with its data with the time it is "
            "added: its metadata 'notes_after_run', shown in plottr-inspectr. Notes are only ever added, never changed. "
            "Any run:  python note.py RUN_ID \"text\".")
START_REAL_QUESTION = ("Start the queue on the REAL instruments?\n\npython main.py opens in a window of its own. It "
                       "checks your files again as they are then, connects the instruments and asks its start-up "
                       "questions, then shows its confirmation screen (in the Run tab too): nothing moves before that "
                       "is answered.")
SITUATION_COLOURS = {"running": "#e3f1e3", "other program": "#fff3c4", "ended abnormally": "#f8d7d7",
                     "version": "#f8d7d7"}


class PlanTab(QtWidgets.QWidget):
    """The Plan tab. poll=False: nothing is checked or looked at by itself; main_path, timeout_ms: another main.py,
    another time limit (both for the tests)."""

    def __init__(self, parent=None, poll: bool = True, main_path: str | None = None,
                 timeout_ms: int = CHECK_TIMEOUT_MS):
        super().__init__(parent)
        self.process = None            # the check running now (a QProcess), if any
        self.pending = False           # a file was saved while a check was running: check again after it
        self.timed_out = False
        self.out_path = None
        self.mtimes = {}
        self.main_path, self.timeout_ms = main_path, timeout_ms
        self.checks_done = 0
        self.also_watched = set()      # the other files the last check read (current_mtimes)
        self.last_data = None          # the last check's data (None: it failed, or there is none yet)
        # Starting a run: the locks of the real and simulated instruments (from the main window's look at the runs),
        # and when this panel opened a run there that hasn't started yet: (unix time, "hh:mm:ss")
        self.holders = {"real": None, "simulated": None}
        self.opened = {"real": None, "simulated": None}
        self.open_run = None           # set by the main window: open_run(simulated) -> (ok, why not)
        self.can_open_console = os.name == "nt"
        self.confirm = lambda text: QtWidgets.QMessageBox.question(
            self, "Please confirm", text, QtWidgets.QMessageBox.Yes | QtWidgets.QMessageBox.No,
            QtWidgets.QMessageBox.No) == QtWidgets.QMessageBox.Yes
        self.start_real = QtWidgets.QPushButton("Start the queue (real instruments)...",
                                                clicked=lambda: self.ask_start("real"))
        self.start_simulated = QtWidgets.QPushButton("Start simulated", clicked=lambda: self.ask_start("simulated"))
        self.start_feedback = QtWidgets.QLabel(wordWrap=True)
        self.start_feedback.setTextInteractionFlags(QtCore.Qt.TextSelectableByMouse)

        self.banner = QtWidgets.QLabel(wordWrap=True)
        self.banner.setStyleSheet(BANNER_STYLE)
        self.banner.hide()
        self.status = QtWidgets.QLabel("Not checked yet.")
        larger = self.font()
        larger.setPointSizeF(larger.pointSizeF() + 1)
        self.summary = QtWidgets.QLabel(wordWrap=True)
        self.summary.setFont(larger)
        self.summary.setTextInteractionFlags(QtCore.Qt.TextSelectableByMouse)
        # The setup: worth checking before every start (a wrong preamp sensitivity scales all the data wrongly)
        self.setup = QtWidgets.QGroupBox("Setup: check before starting")
        self.setup.setFont(larger)
        self.setup_form = QtWidgets.QFormLayout(self.setup)
        self.setup_labels = {}         # label -> the QLabel showing its value

        self.table = QtWidgets.QTableWidget(0, len(plan_view.COLUMNS))
        self.table.setHorizontalHeaderLabels([plan_view.HEADERS.get(column, column) for column in plan_view.COLUMNS])
        for column, tip in HEADER_TIPS.items():
            self.table.horizontalHeaderItem(plan_view.COLUMNS.index(column)).setToolTip(tip)
        self.table.setEditTriggers(QtWidgets.QAbstractItemView.NoEditTriggers)
        self.table.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectRows)
        self.table.verticalHeader().hide()
        self.table.horizontalHeader().setStretchLastSection(True)

        self.details = QtWidgets.QPlainTextEdit(readOnly=True)
        self.details.setFont(QtGui.QFontDatabase.systemFont(QtGui.QFontDatabase.FixedFont))
        self.details.setLineWrapMode(QtWidgets.QPlainTextEdit.NoWrap)

        split = QtWidgets.QSplitter(QtCore.Qt.Vertical)
        split.addWidget(self.table)
        below = QtWidgets.QWidget()
        below_layout = QtWidgets.QVBoxLayout(below)
        below_layout.setContentsMargins(0, 0, 0, 0)
        below_layout.addWidget(QtWidgets.QLabel("The full check, as  python main.py --check  prints it:"))
        below_layout.addWidget(self.details)
        split.addWidget(below)
        split.setSizes([300, 300])

        layout = QtWidgets.QVBoxLayout(self)
        for widget in (self.banner, self.status, self.summary, self.setup):
            layout.addWidget(widget)
        self.setup.hide()
        start = QtWidgets.QHBoxLayout()
        start.addWidget(self.start_real)
        start.addWidget(self.start_simulated)
        start.addWidget(self.start_feedback, stretch=1)
        layout.addLayout(start)
        layout.addWidget(split, stretch=1)
        self.show_start()

        self.timeout = QtCore.QTimer(self, singleShot=True, timeout=self.check_timed_out)
        if poll:
            QtCore.QTimer(self, interval=POLL_FILES_MS, timeout=self.poll_files).start()
            QtCore.QTimer(self, interval=POLL_RUN_MS, timeout=self.poll_run).start()
            self.poll_files()
            self.poll_run()

    # ---------------------------------------------------------------- following the files, and the run lock

    def current_mtimes(self) -> dict:
        """{file: modification time (None: not there)} of main.py and my_setup/*.py, and of every other file the
        last check read (gui/plan_check.files_read: e.g. config/wiring_presets.py, the wiring record)."""
        found = {}
        for path in set(plan_view.watched_files()) | self.also_watched:
            try:
                found[path] = os.path.getmtime(path)
            except OSError:
                if path in self.also_watched:
                    found[path] = None             # (one that appears later counts as a change)
        return found

    def poll_files(self) -> None:
        now = self.current_mtimes()
        if now != self.mtimes:
            self.mtimes = now
            self.request_check()

    def poll_run(self) -> None:
        try:
            text = plan_view.banner(run_lock.holder(), self.current_mtimes())
        except OSError:
            return                     # (the lock file busy for an instant: look again next time)
        self.banner.setVisible(text is not None)
        if text is not None:
            self.banner.setText(text)

    # ---------------------------------------------------------------- starting a run (in a console of its own)

    def why_no_start(self, kind: str) -> str | None:
        """Why the Start button for `kind` ("real" or "simulated") can't be used now (None: it can)."""
        opened = self.opened.get(kind)
        return plan_view.why_no_start(kind == "simulated", self.holders.get(kind),
                                      self.process is not None or self.pending, self.last_data,
                                      self.can_open_console, opened[1] if opened else None)

    def show_start(self) -> None:
        for kind, button in (("real", self.start_real), ("simulated", self.start_simulated)):
            why = self.why_no_start(kind)
            button.setEnabled(why is None)
            button.setToolTip(why or START_TIPS[kind])

    def runs_seen(self, found: list, now_unix: float) -> None:
        """From the main window's look at the runs: found = [(label, lock holder, status), ...]. A run this panel
        opened counts as started once its status is from after the moment it was opened."""
        for label, holder, status in found:
            self.holders[label] = holder
            opened = self.opened.get(label)
            if opened is None:
                continue
            if (status or {}).get("started_unix", 0) >= opened[0] - 1:
                self.opened[label] = None
            elif now_unix - opened[0] > START_WAIT_S:
                self.opened[label] = None
                self.start_feedback.setText(f"The run opened at {opened[1]} hasn't started after {START_WAIT_S:g} s: "
                                            f"look in its window (e.g. another program was using the instruments).")
                self.start_feedback.setStyleSheet(f"color: {PROBLEM_COLOUR.name()};")
        self.show_start()

    def ask_start(self, kind: str) -> None:
        """A Start button: open python main.py (--simulate) in a console window of its own (asked first for the real
        instruments). The run checks everything again itself."""
        simulated = kind == "simulated"
        command = "python main.py" + (" --simulate" if simulated else "")
        if self.why_no_start(kind) is None and not simulated and not self.confirm(START_REAL_QUESTION):
            return
        why = self.why_no_start(kind)                  # (again: it may have changed while the question was open)
        if why is None and self.open_run is None:
            why = "this panel can't open it"
        now = datetime.datetime.now()
        if why is not None:
            self.start_feedback.setText(f"{command}: not opened. {why}")
            self.start_feedback.setStyleSheet("")
            return
        ok, problem = self.open_run(simulated)
        if ok:
            self.opened[kind] = (now.timestamp(), f"{now:%H:%M:%S}")
            self.start_feedback.setText(
                f"{command} opened in a window of its own at {now:%H:%M:%S} (if you can't see it, look in the "
                f"taskbar). It checks the files again, connects the {'simulated ' if simulated else ''}instruments and "
                f"asks its start-up questions, then shows its confirmation screen: answer them in the Run tab (or in "
                f"its window). Nothing moves before the confirmation screen is answered.")
            self.start_feedback.setStyleSheet("")
        else:
            self.start_feedback.setText(f"{command} couldn't be opened ({problem}): run it in a terminal.")
            self.start_feedback.setStyleSheet(f"color: {PROBLEM_COLOUR.name()};")
        self.show_start()

    # ---------------------------------------------------------------- the check, in a process of its own

    def request_check(self) -> None:
        if self.process is not None:
            self.pending = True
            self.show_start()
        else:
            self.start_check()

    def start_check(self) -> None:
        handle, self.out_path = tempfile.mkstemp(prefix="plan_check_", suffix=".json")
        os.close(handle)
        os.remove(self.out_path)                   # a fresh name, with nothing in it: no old result can be read back
        self.timed_out = False
        process = QtCore.QProcess(self)
        process.setWorkingDirectory(plan_view.SCRIPTS)
        process.setProgram(sys.executable)
        process.setArguments(["-X", "utf8", "-m", "gui.plan_check", self.out_path]
                             + (["--main", self.main_path] if self.main_path else []))
        process.setStandardInputFile(QtCore.QProcess.nullDevice())     # nothing it could wait for at a keyboard
        process.finished.connect(self.check_finished)
        process.errorOccurred.connect(self.check_failed_to_start)
        self.process = process
        self.status.setText("Checking...")
        self.show_start()
        self.timeout.start(self.timeout_ms)
        process.start()

    def check_failed_to_start(self, error) -> None:
        if error == QtCore.QProcess.FailedToStart:
            self.timeout.stop()
            self.process = None
            self.show_failure(f"The check couldn't be started ({sys.executable}).")
            self.show_start()

    def check_timed_out(self) -> None:
        if self.process is not None:
            self.timed_out = True
            self.process.kill()                    # check_finished follows

    def check_finished(self, code: int, status) -> None:
        self.timeout.stop()
        process, self.process = self.process, None
        errors = bytes(process.readAllStandardError()).decode("utf-8", errors="replace") if process else ""
        if process is not None:
            process.deleteLater()
        kind, result = plan_view.read_result(code, self.out_path, errors, self.timed_out, self.timeout_ms / 1000,
                                             CHECK_VERSION)
        self.checks_done += 1
        if kind == "data":
            # Watch what it read too, from the time it read them: a save since then (even during this check) shows
            # as a change at the next look
            for path, mtime in result.get("files_read", {}).items():
                if path not in self.also_watched and path not in self.mtimes:
                    self.mtimes[path] = mtime
                self.also_watched.add(path)
            self.show_data(result)
        else:
            self.show_failure(result)
        if self.pending:
            self.pending = False
            self.start_check()
        self.show_start()

    # ---------------------------------------------------------------- showing it

    def show_failure(self, text: str) -> None:
        """The files couldn't be checked: no table (an old one would look current), and why."""
        self.last_data = None
        last = [line for line in text.strip().splitlines() if line.strip()][-1:] or ["?"]
        self.status.setText(f"Checked at {datetime.datetime.now():%H:%M:%S}: the files can't be read.")
        self.summary.setText(last[0])
        self.summary.setStyleSheet(f"color: {PROBLEM_COLOUR.name()};")
        self.show_setup([])
        self.table.setRowCount(0)
        self.details.setPlainText(text)

    def show_setup(self, lines: list) -> None:
        """The Setup box: one row per (label, text, worth a second look); the value in bold if worth it."""
        while self.setup_form.rowCount():
            self.setup_form.removeRow(0)
        self.setup_labels = {}
        for label, text, important in lines:
            value = QtWidgets.QLabel(text, wordWrap=True)
            value.setTextInteractionFlags(QtCore.Qt.TextSelectableByMouse)
            if important:
                font = value.font()
                font.setBold(True)
                value.setFont(font)
            self.setup_form.addRow(f"{label}:", value)
            self.setup_labels[label] = value
        self.setup.setVisible(bool(lines))

    def show_data(self, data: dict) -> None:
        self.last_data = data
        now = datetime.datetime.now()
        self.status.setText(f"Checked at {now:%H:%M:%S}, after the last save.")
        self.summary.setText(plan_view.summary(data, now))
        bad = data.get("error") or data.get("problems")
        self.summary.setStyleSheet(f"color: {PROBLEM_COLOUR.name()};" if bad else "")
        self.show_setup(plan_view.setup_lines(data))
        table = plan_view.rows(data)
        self.table.setRowCount(len(table))
        bold = QtGui.QFont()
        bold.setBold(True)
        for r, row in enumerate(table):
            for c, column in enumerate(plan_view.COLUMNS):
                text = row.cells.get(column, "")
                item = QtWidgets.QTableWidgetItem(text + (" *" if column in row.changed else ""))
                if column in row.changed:
                    item.setFont(bold)
                if column in row.tips:
                    item.setToolTip(row.tips[column])
                if column == "check":
                    if row.problems:
                        item.setForeground(PROBLEM_COLOUR)
                    elif row.warnings:
                        item.setForeground(WARNING_COLOUR)
                self.table.setItem(r, c, item)
        self.table.resizeColumnsToContents()
        self.details.setPlainText(data.get("text", ""))


def _table(columns: list[str]) -> QtWidgets.QTableWidget:
    table = QtWidgets.QTableWidget(0, len(columns))
    table.setHorizontalHeaderLabels(columns)
    table.setEditTriggers(QtWidgets.QAbstractItemView.NoEditTriggers)
    table.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectRows)
    table.verticalHeader().hide()
    table.horizontalHeader().setStretchLastSection(True)
    return table


def _fill(table: QtWidgets.QTableWidget, columns: list[str], rows: list[dict]) -> None:
    """Fill the table; its columns are sized to the contents only the first time it has any (after that, they keep
    the widths they have, e.g. as the user set them)."""
    first = table.rowCount() == 0
    table.setRowCount(len(rows))
    for r, row in enumerate(rows):
        for c, column in enumerate(columns):
            text, tip = row.get(column, ""), row.get("tip", "")
            item = table.item(r, c)
            if item is None:
                item = QtWidgets.QTableWidgetItem(text)
                table.setItem(r, c, item)
            elif item.text() != text:          # (changed in place: nothing is rebuilt under the mouse)
                item.setText(text)
            if item.toolTip() != tip:
                item.setToolTip(tip)
    if first and rows:
        table.resizeColumnsToContents()


class RunTab(QtWidgets.QWidget):
    """What a run is doing (gui/run_view.py says which run, and what to say about it), and the controls that send it
    commands: stop now, stop after this measurement, the answer to its question (the confirmation screen included,
    shown in full). The run's console can always do the same."""

    def __init__(self, parent=None):
        super().__init__(parent)
        larger = self.font()
        larger.setPointSizeF(larger.pointSizeF() + 1)
        self.title = QtWidgets.QLabel("Looking for a run...", wordWrap=True)
        self.title.setFont(larger)
        self.title.setTextInteractionFlags(QtCore.Qt.TextSelectableByMouse)
        self.detail = QtWidgets.QLabel(wordWrap=True)
        self.detail.setTextInteractionFlags(QtCore.Qt.TextSelectableByMouse)
        self.now = QtWidgets.QLabel(wordWrap=True)
        self.now.setTextInteractionFlags(QtCore.Qt.TextSelectableByMouse)
        self.question = QtWidgets.QLabel(wordWrap=True)
        self.question.setStyleSheet(BANNER_STYLE)
        self.question.setTextInteractionFlags(QtCore.Qt.TextSelectableByMouse)
        self.question.hide()
        # Its answers (one button each), or a box for a typed answer, or why it can only be answered in the console
        self.answers = QtWidgets.QWidget()
        self.answers_layout = QtWidgets.QHBoxLayout(self.answers)
        self.answers_layout.setContentsMargins(0, 0, 0, 0)
        self.answers.hide()
        self.answer_buttons = []
        self.answer_text = QtWidgets.QLineEdit(placeholderText="type the answer here, as you would in the console")
        self.answer_send = QtWidgets.QPushButton("Send this answer", clicked=self.send_typed_answer)
        self.answers_note = QtWidgets.QLabel(wordWrap=True)
        # The confirmation screen, in full, while it waits (as the run's console shows it)
        self.screen = QtWidgets.QPlainTextEdit(readOnly=True)
        self.screen.setFont(QtGui.QFontDatabase.systemFont(QtGui.QFontDatabase.FixedFont))
        self.screen.setLineWrapMode(QtWidgets.QPlainTextEdit.NoWrap)
        self.screen.hide()
        self.question_shown = None         # the number of the question the answers are for
        self.answer_watch = None           # (question number, what): to say who answered it in the end
        self.pending_question = None       # the number of the question the last command answered
        self.queue = _table(run_view.QUEUE_COLUMNS)
        self.values = _table(run_view.VALUE_COLUMNS)
        self.shown = None                  # what the tables show now (show_situation)
        # The controls: each sends a command the run acts on (core/status.py), and logs. send(command): (ok, id or
        # why), set by the main window (it knows which folder the run is in); confirm(text): yes or no
        self.send = None
        self.confirm = lambda text: QtWidgets.QMessageBox.question(
            self, "Please confirm", text, QtWidgets.QMessageBox.Yes | QtWidgets.QMessageBox.No,
            QtWidgets.QMessageBox.No) == QtWidgets.QMessageBox.Yes
        self.stop_now = QtWidgets.QPushButton("Stop now (as Ctrl+C)", clicked=self.ask_stop_now)
        self.stop_after = QtWidgets.QPushButton("Stop after this measurement", clicked=self.ask_stop_after)
        self.make_safe = QtWidgets.QPushButton("Make safe... (the real instruments)", clicked=self.ask_make_safe)
        self.open_make_safe = None         # set by the main window: opens make_safe.py in a window of its own
        # A note after the run, on the measurement selected in the queue (core/notes.py); ask_text(label): (text, ok)
        self.add_note = QtWidgets.QPushButton("Add a note...", clicked=self.ask_note)
        self.ask_text = lambda label: QtWidgets.QInputDialog.getMultiLineText(self, "Add a note", label)
        self.feedback = QtWidgets.QLabel(wordWrap=True)
        self.feedback.setTextInteractionFlags(QtCore.Qt.TextSelectableByMouse)
        self.pending = None                # (id, what, sent at) of the last command, until the run says what it did
        self.situation = None
        split = QtWidgets.QSplitter(QtCore.Qt.Vertical)
        for label, table in (("The queue:", self.queue),
                             ("The values last SAVED at a point (set, then read), with when: not what an output does "
                              "between points, e.g. during a ramp:", self.values)):
            box = QtWidgets.QWidget()
            box_layout = QtWidgets.QVBoxLayout(box)
            box_layout.setContentsMargins(0, 0, 0, 0)
            box_layout.addWidget(QtWidgets.QLabel(label))
            box_layout.addWidget(table)
            split.addWidget(box)
        layout = QtWidgets.QVBoxLayout(self)
        for widget in (self.title, self.detail, self.now, self.question, self.answers):
            layout.addWidget(widget)
        layout.addWidget(self.screen, stretch=2)
        controls = QtWidgets.QHBoxLayout()
        controls.addWidget(self.stop_now)
        controls.addWidget(self.stop_after)
        controls.addWidget(self.make_safe)
        controls.addWidget(self.add_note)
        controls.addWidget(self.feedback, stretch=1)
        layout.addLayout(controls)
        layout.addWidget(split, stretch=1)
        self.queue.itemSelectionChanged.connect(self.show_note_button)
        self.show_note_button()

    # ---------------------------------------------------------------- the controls

    def ask_stop_now(self) -> None:
        if not self.confirm("Stop the run now?\n\nThe running measurement returns everything to a safe state, exactly "
                            "as with Ctrl+C in its console; then the queue stops, and the rest are skipped."):
            return
        why = run_view.why_no_stop(self.situation) if self.situation else run_view.STOP_REASONS["not running"]
        if why is not None:                # (it changed while the question was open)
            self.feedback.setText(f"Stop now: not sent. {why}")
            self.feedback.setStyleSheet("")
            return
        self._send("stop", "Stop now")

    def ask_make_safe(self) -> None:
        """Open make_safe.py in a window of its own: it shows the outputs, and asks before moving anything."""
        if self.open_make_safe is None:
            return
        ok, why = self.open_make_safe()
        now = datetime.datetime.now()
        if ok:
            self.feedback.setText(f"make_safe.py opened in a window of its own at {now:%H:%M:%S}: it shows the outputs "
                                  f"and asks before moving anything (if you can't see it, look in the taskbar).")
            self.feedback.setStyleSheet("")
        else:
            self.feedback.setText(f"make_safe.py couldn't be opened ({why}): run  python make_safe.py  in a terminal.")
            self.feedback.setStyleSheet(f"color: {PROBLEM_COLOUR.name()};")

    def show_make_safe(self, why: str | None) -> None:
        self.make_safe.setEnabled(why is None)
        self.make_safe.setToolTip(why or "Opens python make_safe.py in a window of its own: it shows every output's "
                                         "state, and asks before bringing them safely to 0 V / off (bias first, then "
                                         "the AWG, then the gates). For the real instruments only.")

    def ask_stop_after(self) -> None:
        status = (self.situation.status or {}) if self.situation else {}
        if status.get("stop_after"):
            self._send("cancel_stop_after", "Don't stop after this measurement")
        else:
            self._send("stop_after", "Stop after this measurement")

    # ---------------------------------------------------------------- a note after the run (core/notes.py)

    def selected_row(self) -> int | None:
        rows = [index.row() for index in self.queue.selectionModel().selectedRows()]
        return min(rows) if rows else None

    def show_note_button(self) -> None:
        if self.situation is None:
            entry, why = None, "No run to add a note to."
        else:
            entry, why = run_view.note_target(self.situation, self.selected_row())
        self.add_note.setEnabled(why is None)
        self.add_note.setToolTip(why or NOTE_TIP.format(run_id=entry["run_id"]))

    def ask_note(self) -> None:
        entry, why = run_view.note_target(self.situation, self.selected_row()) if self.situation else (None, "")
        if why is not None:
            self.feedback.setText(f"Add a note: {why or 'no run to add a note to.'}")
            self.feedback.setStyleSheet("")
            return
        text, ok = self.ask_text(f"Run {entry['run_id']}: {entry['name']}\n\nSaved with the run's data (its metadata "
                                 f"'notes_after_run'), with the time it is added. Notes are only ever added: a "
                                 f"correction is a new note.")
        if not ok or not text.strip():
            return
        from core.notes import add_note
        try:
            line = add_note(self.situation.status["database"], entry["run_id"], text, expected_name=entry["name"])
        except ValueError as e:
            self.feedback.setText(f"Add a note: NOT added. {e}")
            self.feedback.setStyleSheet(f"color: {PROBLEM_COLOUR.name()};")
            return
        self.feedback.setText(f"Note added to run {entry['run_id']}: {line}")
        self.feedback.setStyleSheet("")

    # ---------------------------------------------------------------- answering a question

    def show_answers(self, situation) -> None:
        """The answers for the question waiting (rebuilt only when a new one appears)."""
        asked = (situation.status or {}).get("question") if situation.kind == "running" else None
        serial = asked.get("serial") if asked else None
        if serial == self.question_shown:
            return
        self.question_shown = serial
        while self.answers_layout.count():               # (the last question's buttons and spacing)
            item = self.answers_layout.takeAt(0)
            if item.widget() is not None:
                item.widget().hide()
        for button in self.answer_buttons:
            button.deleteLater()
        self.answer_buttons = []
        if asked is None:
            self.answers.hide()
            return
        why = run_view.why_no_answer(situation)
        if why is not None:
            self.answers_note.setText(why)
            self.answers_layout.addWidget(self.answers_note)
            self.answers_note.show()
        elif asked.get("options") is None and asked.get("kind") == "text":
            self.answer_text.clear()
            for widget in (self.answer_text, self.answer_send):
                self.answers_layout.addWidget(widget)
                widget.show()
        else:
            for choice in run_view.choices(asked):
                button = QtWidgets.QPushButton(choice.label, clicked=lambda _, c=choice: self.answer(c))
                button.setToolTip("Sent as if typed in the run's console" + (" (you are asked first)" if choice.confirm
                                                                               else ""))
                self.answers_layout.addWidget(button)
                self.answer_buttons.append(button)
            self.answers_layout.addStretch(0)
        self.answers.show()

    def answer(self, choice) -> None:
        asked = ((self.situation.status or {}) if self.situation else {}).get("question") or {}
        if asked.get("id") == "start_queue" and choice.value == "":
            simulated = bool(self.situation and self.situation.simulated)
            text = (f"Start the queue now{' (SIMULATED)' if simulated else ', on the REAL instruments'}, as on the "
                    f"confirmation screen shown in the Run tab?\n\nThe measurements start and the outputs move. To "
                    f"stop: Stop now here, or Ctrl+C in the run's console.")
        else:
            text = (f"Answer this question with  {choice.label}?\n\n{asked.get('message', '').strip()}\n"
                    f"{asked.get('prompt', '').strip()}")
        if choice.confirm and not self.confirm(text):
            return
        what = ({"": "Start the queue", "q": "Quit"}.get(choice.value) if asked.get("id") == "start_queue"
                else f"Answer {choice.value or '(Enter)'}")
        self._send("answer", what, serial=asked.get("serial"), value=choice.value)

    def send_typed_answer(self) -> None:
        text = self.answer_text.text().strip()
        asked = ((self.situation.status or {}) if self.situation else {}).get("question") or {}   # (before asking:
        if text and self.confirm(f"Answer this question with  {text!r}?\n\n"                       # the run refuses
                                 f"{asked.get('message', '').strip()}\n{asked.get('prompt', '').strip()}"):  # a later one)
            self._send("answer", f"Answer {text!r}", serial=asked.get("serial"), value=text)

    def _send(self, command: str, what: str, **fields) -> None:
        if self.send is None:
            return
        ok, ident = self.send(command, **fields)
        now = datetime.datetime.now()
        if ok:
            self.pending = (ident, what, now.timestamp())
            self.pending_question = fields.get("serial")
            self.feedback.setText(f"{what}: sent at {now:%H:%M:%S}, waiting for the run to confirm...")
            self.feedback.setStyleSheet("")
        else:
            self.pending = None
            self.feedback.setText(f"{what}: NOT sent ({ident}). Press Ctrl+C in the run's console to stop it now.")
            self.feedback.setStyleSheet(f"color: {PROBLEM_COLOUR.name()};")

    def _show_controls(self, situation, now_unix: float) -> None:
        status = situation.status or {}
        why = run_view.why_no_stop(situation)
        self.stop_now.setEnabled(why is None)
        self.stop_now.setToolTip(why or "The running measurement returns everything to a safe state, as with Ctrl+C; "
                                        "then the queue stops.")
        running = situation.kind == "running" and status.get("stage") == "running"
        self.stop_after.setEnabled(running)
        self.stop_after.setText("Don't stop after this measurement" if status.get("stop_after")
                                else "Stop after this measurement")
        self.stop_after.setToolTip("The queue stops once the running measurement has ended; the rest are skipped."
                                   if running else run_view.STOP_REASONS["not running"])
        if self.pending is not None:
            ident, what, sent = self.pending
            answer = run_view.acknowledgement(status, ident)
            if answer is not None:
                self.pending = None
                self.feedback.setText(f"{what}: {answer['done']} (received {answer['received']}).")
                self.feedback.setStyleSheet(f"color: {PROBLEM_COLOUR.name()};" if answer["done"].startswith(
                    ("not done", "ignored")) else "")
                if answer["done"].startswith("answered"):
                    self.answer_watch = (self.pending_question, what)
            elif situation.kind != "running":
                self.pending = None
                self.feedback.setText(f"{what}: the run ended before it received this.")
                self.feedback.setStyleSheet("")
            elif now_unix - sent > ACK_WAIT_S:
                self.pending = None
                self.feedback.setText(f"{what}: NOT received by the run after {ACK_WAIT_S:g} s. Press Ctrl+C in the "
                                      f"run's console to stop it now.")
                self.feedback.setStyleSheet(f"color: {PROBLEM_COLOUR.name()};")

    def _show_who_answered(self, status: dict) -> None:
        """Once the question the panel answered is over: who answered it in the end (the console may have been first)."""
        if self.answer_watch is None:
            return
        serial, what = self.answer_watch
        last = status.get("last_answer") or {}
        if last.get("serial") == serial:
            self.answer_watch = None
            if last.get("by") == "the panel":
                self.feedback.setText(f"{what}: done, the run took the panel's answer ({last['at']}).")
            else:
                self.feedback.setText(f"{what}: the console answered first ({last.get('value') or '(Enter)'}), so "
                                      f"the panel's answer wasn't used.")

    def show_situation(self, situation, now_unix: float) -> None:
        self.situation = situation
        self._show_controls(situation, now_unix)
        self._show_who_answered(situation.status or {})
        self.show_answers(situation)
        colour = SITUATION_COLOURS.get(situation.kind)
        self.title.setStyleSheet(f"background: {colour}; padding: 4px;" if colour else "padding: 4px;")
        self.title.setText(("SIMULATED. " if situation.simulated else "") + situation.title)
        status = situation.status or {}
        detail = situation.detail
        if situation.kind == "running" and status.get("stage") != "running":
            detail = f"Stage: {status.get('stage')}." + (" " + detail if detail else "")
        self.detail.setText(detail)
        self.detail.setVisible(bool(detail))
        now = status.get("now")
        self.now.setText(f"Last message ({now['at']}): {now['text']}" if now else "")
        self.now.setVisible(bool(now))
        asked = status.get("question") if situation.kind == "running" else None
        screen = asked is not None and asked.get("id") == "start_queue"
        if asked:
            where = ("here (below) or in the run's console" if asked.get("answerable_from_panel")
                     else "IN THE RUN'S CONSOLE")
            if screen:                     # the confirmation screen: in full, in the box below
                prompt = asked.get("prompt", "").strip().rstrip(":")
                self.question.setText(f"The confirmation screen is waiting (since {asked['since']}): check it below, "
                                      f"then answer it {where} ({prompt}). Nothing moves before it is answered.")
                text = asked.get("message") or ""
                if self.screen.toPlainText() != text:
                    self.screen.setPlainText(text)
            else:
                message = "\n".join(line for line in (asked.get("message") or "").splitlines() if line.strip())
                if len(message) > 600:
                    message = "..." + message[-600:]
                self.question.setText(f"A question is waiting (since {asked['since']}): answer it {where}.\n{message}\n"
                                      f"{asked['prompt'].strip()}")
        self.question.setVisible(bool(asked))
        self.screen.setVisible(screen)
        queue = run_view.queue_rows(status) if status else []
        values = run_view.value_rows(status, now_unix) if status else []
        shown = (queue, [{k: v for k, v in row.items() if k != "age"} for row in values])
        if shown != self.shown:            # rebuilt only when something changed (a tooltip being read stays put)
            self.shown = shown
            _fill(self.queue, run_view.QUEUE_COLUMNS, queue)
            _fill(self.values, run_view.VALUE_COLUMNS, values)
        else:                              # otherwise only the ages move on
            age = run_view.VALUE_COLUMNS.index("age")
            for r, row in enumerate(values):
                item = self.values.item(r, age)
                if item is not None and item.text() != row["age"]:
                    item.setText(row["age"])
        self.show_note_button()


class LogTab(QtWidgets.QWidget):
    """The run's log, as the console shows it (or everything in the file, with "Full detail")."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.path = None
        self.reader = run_view.LogReader(None)
        self.where = QtWidgets.QLabel("No log yet.", wordWrap=True)
        self.where.setTextInteractionFlags(QtCore.Qt.TextSelectableByMouse)
        self.full = QtWidgets.QCheckBox("Full detail (everything in the log file: every step, the libraries' messages)")
        self.full.toggled.connect(lambda _: self.follow(self.path, restart=True))
        self.text = QtWidgets.QPlainTextEdit(readOnly=True)
        self.text.setFont(QtGui.QFontDatabase.systemFont(QtGui.QFontDatabase.FixedFont))
        self.text.setLineWrapMode(QtWidgets.QPlainTextEdit.NoWrap)
        self.text.setMaximumBlockCount(20000)
        layout = QtWidgets.QVBoxLayout(self)
        layout.addWidget(self.where)
        layout.addWidget(self.full)
        layout.addWidget(self.text, stretch=1)

    def follow(self, path, restart: bool = False) -> None:
        """Show the log at `path` (a new path or restart: from its start), then what is new in it."""
        if path != self.path or restart:
            self.path = path
            self.reader = run_view.LogReader(path, full=self.full.isChecked())
            self.text.clear()
            self.where.setText(f"The log file: {path}" if path else "No log yet.")
        lines = self.reader.read_new()
        if lines:
            bar = self.text.verticalScrollBar()
            at_end = bar.value() >= bar.maximum() - 2
            self.text.appendPlainText("\n".join(lines))
            if at_end:
                bar.setValue(bar.maximum())


class MainWindow(QtWidgets.QMainWindow):
    def __init__(self, poll: bool = True, sources=None):
        super().__init__()
        self.setWindowTitle("Lab panel")
        self.resize(1200, 750)
        self.sources = sources            # (label, folder) to look for runs in; None: run_view.sources()
        self.tabs = QtWidgets.QTabWidget()
        self.plan = PlanTab(poll=poll)
        self.run = RunTab()
        self.log = LogTab()
        self.tabs.addTab(self.plan, "Plan")
        for name, text in PLACEHOLDERS.items():
            label = QtWidgets.QLabel(text, alignment=QtCore.Qt.AlignCenter)
            label.setTextInteractionFlags(QtCore.Qt.TextSelectableByMouse)
            self.tabs.addTab(label, name)
        self.tabs.addTab(self.run, "Run")
        self.tabs.addTab(self.log, "Log")
        self.setCentralWidget(self.tabs)
        self.situation = None
        self.run.send = self.send_command
        self.run.open_make_safe = self.open_make_safe
        self.launch = launch_make_safe     # (replaced in the tests: they never open a window)
        self.make_safe_process = None      # the make_safe.py this panel opened (never stopped by the panel)
        self.plan.open_run = self.open_run
        self.launch_run = launch_main      # (replaced in the tests)
        if poll:
            QtCore.QTimer(self, interval=POLL_STATUS_MS, timeout=self.poll_status).start()
            self.poll_status()

    def send_command(self, command: str, **fields) -> tuple[bool, str]:
        """Send `command` to the run shown now, in the folder it came from (core/status.send_command)."""
        situation = self.situation
        if situation is None or situation.status is None:
            return False, "no run is shown"
        folders = dict(self.sources if self.sources is not None else run_view.sources())
        return run_view.send_command(folders[situation.source], situation.status, command, **fields)

    def make_safe_open(self) -> bool:
        return self.make_safe_process is not None and self.make_safe_process.poll() is None

    def open_make_safe(self) -> tuple[bool, str]:
        """make_safe.py in a window of its own, if nothing holds the real instruments' lock (it checks again)."""
        folders = dict(self.sources if self.sources is not None else run_view.sources())
        why = run_view.why_no_make_safe(run_lock.holder(folders.get("real")), self.make_safe_open(), os.name == "nt")
        if why is not None:
            return False, why
        try:
            self.make_safe_process = self.launch()
        except OSError as e:
            return False, str(e)
        return True, ""

    def open_run(self, simulated: bool) -> tuple[bool, str]:
        """python main.py (--simulate) in a console window of its own (the Plan tab has checked it may)."""
        try:
            self.launch_run(simulated)
        except OSError as e:
            return False, str(e)
        return True, ""

    def poll_status(self) -> None:
        """Look at each source's run lock and status, and show what is going on (gui/run_view.py)."""
        found = []
        for label, folder in (self.sources if self.sources is not None else run_view.sources()):
            try:
                holder = run_lock.holder(folder)
            except OSError:
                return                    # (busy for an instant: look again next time, keeping what is shown)
            found.append((label, holder, run_view.read_status(folder)))
        now = datetime.datetime.now().timestamp()
        self.situation = run_view.look(found, now)
        self.run.show_situation(self.situation, now)
        self.plan.runs_seen(found, now)
        real = next((holder for label, holder, _ in found if label == "real"), None)
        self.run.show_make_safe(run_view.why_no_make_safe(real, self.make_safe_open(), os.name == "nt"))
        self.log.follow((self.situation.status or {}).get("log_file"))


def launch_make_safe():
    """python make_safe.py --keep-open in a console window of its own (Windows): it shows the outputs and asks before
    moving anything, then waits for Enter. The panel's environment is passed on as it is; closing the panel never
    stops it, and a Ctrl+C in either window can't reach the other."""
    import subprocess
    return subprocess.Popen([sys.executable, "-X", "utf8", "make_safe.py", "--keep-open"], cwd=plan_view.SCRIPTS,
                            creationflags=subprocess.CREATE_NEW_CONSOLE)


def main_command(simulated: bool, keep_open: bool = True) -> str:
    """The command line launch_main runs: cmd, so the window stays open when the run ends (/k; /c: closes, for the
    tests). With /s, cmd removes the outer quotes and runs the rest as typed: the window's title, then python."""
    program = "python main.py" + (" --simulate" if simulated else "")
    cmd = os.environ.get("COMSPEC") or "cmd.exe"
    return (f'"{cmd}" /s /{"k" if keep_open else "c"} "title {program} (started from the panel) & '
            f'"{sys.executable}" -X utf8 main.py{" --simulate" if simulated else ""} --from-panel"')


def launch_main(simulated: bool):
    """python main.py (--simulate) --from-panel in a console window of its own (Windows), as if typed there: that
    window is the run's console (Ctrl+C there stops it, as always), and it stays open when the run ends, to read its
    last lines or start again. The panel's environment is passed on as it is. Closing the panel never stops the run;
    closing that window while it runs stops it as closing any terminal would (without its cleanup: the Run tab then
    says it ended without finishing)."""
    import subprocess
    return subprocess.Popen(main_command(simulated), cwd=plan_view.SCRIPTS,
                            creationflags=subprocess.CREATE_NEW_CONSOLE)


def main() -> int:
    QtCore.QCoreApplication.setAttribute(QtCore.Qt.AA_EnableHighDpiScaling)
    app = QtWidgets.QApplication(sys.argv)
    window = MainWindow()
    window.show()
    return app.exec_()
