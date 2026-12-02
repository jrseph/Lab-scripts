"""
The control panel's window (python panel.py): one window, four tabs. It only shows: nothing in it changes a setting
or talks to an instrument (docs/design.md, "How this leads to a GUI").

  Plan    the queue as written in main.py and my_setup/, checked as python main.py --check does, again every time
          one of those files is saved, or any other file the check read (gui/plan_check.files_read: e.g.
          config/wiring_presets.py, a file the queue imports, the wiring record). While a run is going, a banner
          says this is NOT what it is running.
  Pulses, Run, Log: to come (docs/roadmap.md).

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
from gui import plan_view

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
    "pulse": "The AWG pulse played during this measurement (only during it).",
    "check": "Problems stop the queue from starting; warnings don't. Hover a cell for them; the full check is below.",
}

PLACEHOLDERS = {
    "Pulses": "Each pulse as the gate sees it, redrawn whenever you save: to come.\n\n"
              "Until then:  python preview_pulse.py <name>",
    "Run": "What a running queue is doing (each measurement's state, progress, every control's last value): to come.\n\n"
           "Until then: the console where python main.py runs.",
    "Log": "The running queue's log: to come.\n\n"
           "Until then: the console, and the log file next to the database (<database name>_logs).",
}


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
        layout.addWidget(split, stretch=1)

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

    # ---------------------------------------------------------------- the check, in a process of its own

    def request_check(self) -> None:
        if self.process is not None:
            self.pending = True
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
        self.timeout.start(self.timeout_ms)
        process.start()

    def check_failed_to_start(self, error) -> None:
        if error == QtCore.QProcess.FailedToStart:
            self.timeout.stop()
            self.process = None
            self.show_failure(f"The check couldn't be started ({sys.executable}).")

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

    # ---------------------------------------------------------------- showing it

    def show_failure(self, text: str) -> None:
        """The files couldn't be checked: no table (an old one would look current), and why."""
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


class MainWindow(QtWidgets.QMainWindow):
    def __init__(self, poll: bool = True):
        super().__init__()
        self.setWindowTitle("Lab panel")
        self.resize(1200, 750)
        self.tabs = QtWidgets.QTabWidget()
        self.plan = PlanTab(poll=poll)
        self.tabs.addTab(self.plan, "Plan")
        for name, text in PLACEHOLDERS.items():
            label = QtWidgets.QLabel(text, alignment=QtCore.Qt.AlignCenter)
            label.setTextInteractionFlags(QtCore.Qt.TextSelectableByMouse)
            self.tabs.addTab(label, name)
        self.setCentralWidget(self.tabs)


def main() -> int:
    QtCore.QCoreApplication.setAttribute(QtCore.Qt.AA_EnableHighDpiScaling)
    app = QtWidgets.QApplication(sys.argv)
    window = MainWindow()
    window.show()
    return app.exec_()
