"""
tools/note.py - add a note to a run after it was taken (or while it runs), saved with its data: the run's metadata
"notes_after_run", one line per note with the time it was added (core/notes.py). The same as the panel's
"Add a note..." (Run tab). The notes written BEFORE a run stay in "notes" (main.py's extra_metadata).

    python tools/note.py 12 "gate jumped near point 120"      add a note to run 12 in database_path (my_setup/device.py)
    python tools/note.py 12                                   show run 12's notes (before and after the run)
    python tools/note.py 12 "..." --simulated                 a run in the simulated lab's database (python main.py --simulate)
    python tools/note.py 12 "..." --db D:\\data\\other.db       a run in another database

Notes are only ever added, never changed: a correction is a new note. This takes no lock and moves nothing. Run
from the scripts folder, in the measurement environment (qcodes-2026-12).
"""

import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))   # the scripts folder (core, my_setup, ...)


def database(args) -> str:
    if args.db:
        return args.db
    if args.simulated:
        from simulated.lab import FOLDER
        return os.path.join(FOLDER, "simulated.db")
    from my_setup.device import database_path
    return database_path


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="python tools/note.py", description=__doc__.split("\n\n")[1])
    parser.add_argument("run_id", type=int, help="the run's id (as in plottr-inspectr, or the panel's Run tab)")
    parser.add_argument("text", nargs="?", help="the note (in quotes); left out: show the run's notes")
    where = parser.add_mutually_exclusive_group()
    where.add_argument("--simulated", action="store_true", help="the simulated lab's database")
    where.add_argument("--db", metavar="PATH", help="another database (default: database_path in my_setup/device.py)")
    args = parser.parse_args(argv)
    from core.notes import NOTES_KEY, add_note, read_notes
    path = database(args)
    try:
        if args.text is not None:
            line = add_note(path, args.run_id, args.text)
            print(f"Added to run {args.run_id} ({read_notes(path, args.run_id).name}), in {path}:\n  {line}")
            return 0
        notes = read_notes(path, args.run_id)
    except ValueError as e:
        print(e)
        return 1
    print(f"Run {notes.run_id}: {notes.name}  ({path})" + ("" if notes.completed else
                                                          "  [not completed: still running, or ended without finishing]"))
    print(f"  Before the run (notes): {notes.before or '(none)'}")
    print(f"  After the run ({NOTES_KEY}):" + ("\n    " + notes.after.replace("\n", "\n    ") if notes.after
                                                else " (none)"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
