"""
Notes added to a run AFTER it was taken (or while it runs): saved with its data, in the run's own metadata in the
QCoDeS database, under NOTES_KEY. The notes written BEFORE a run are main.py's extra_metadata["notes"] (metadata
"notes"): this never touches them.

    add_note(database_path, run_id, "gate jumped near point 120")   # -> "2026-12-03 16:52  gate jumped near point 120"
    read_notes(database_path, run_id)                              # -> RunNotes(name, before, after)

One line per note, with the time it was added. Notes are only ever appended: a correction is a new note. They show
in plottr-inspectr with the run's other metadata. Used by python tools/note.py and the panel's "Add a note..." (Run tab).
Nothing here talks to an instrument or takes the run lock; the database is never created here (a wrong path is
refused), and a note is a few milliseconds' write, so a run writing to the same database just waits for it.
"""

import datetime
import os
from dataclasses import dataclass
from typing import Optional

NOTES_KEY = "notes_after_run"


@dataclass
class RunNotes:
    run_id: int
    name: str                  # the dataset's name
    before: str                # main.py's extra_metadata["notes"], as saved with the run ("" if none)
    after: str                 # the notes added since (NOTES_KEY), one per line ("" if none)
    completed: bool            # False: still running, or its program ended without finishing


def _load(database_path: str, run_id: int):
    """(connection, dataset) for run `run_id` in an EXISTING database. ValueError if there is no such database or
    run (the message says which)."""
    from qcodes.dataset import load_by_id
    from qcodes.dataset.sqlite.database import connect
    if not database_path or not os.path.isfile(database_path):
        raise ValueError(f"There is no database at {database_path or '(no path)'}.")
    conn = connect(database_path)
    try:
        return conn, load_by_id(int(run_id), conn=conn)
    except Exception as e:
        conn.close()
        raise ValueError(f"There is no run {run_id} in {database_path} ({e}).") from None


def read_notes(database_path: str, run_id: int) -> RunNotes:
    conn, dataset = _load(database_path, run_id)
    try:
        meta = dataset.metadata
        return RunNotes(int(run_id), dataset.name, str(meta.get("notes") or ""), str(meta.get(NOTES_KEY) or ""),
                        bool(dataset.completed))
    finally:
        conn.close()


def note_line(text: str, now: Optional[datetime.datetime] = None) -> str:
    """The note as saved: the time, then the text on one line (its line breaks become " / ")."""
    words = " / ".join(line.strip() for line in str(text).splitlines() if line.strip())
    if not words:
        raise ValueError("The note is empty: nothing was added.")
    return f"{(now or datetime.datetime.now()):%Y-%m-%d %H:%M}  {words}"


def add_note(database_path: str, run_id: int, text: str, expected_name: Optional[str] = None,
             now: Optional[datetime.datetime] = None) -> str:
    """Append a note to run `run_id`'s NOTES_KEY; returns the line added. expected_name: refuse unless the run has
    this dataset name (the panel: so a note can't land on another run, e.g. if database_path changed since)."""
    line = note_line(text, now)
    conn, dataset = _load(database_path, run_id)
    try:
        if expected_name is not None and dataset.name != expected_name:
            raise ValueError(f"Run {run_id} in {database_path} is '{dataset.name}', not '{expected_name}': nothing "
                             f"was added.")
        old = str(dataset.metadata.get(NOTES_KEY) or "")
        dataset.add_metadata(NOTES_KEY, f"{old}\n{line}" if old else line)
    finally:
        conn.close()
    return line
