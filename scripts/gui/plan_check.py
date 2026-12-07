"""
The check the panel's Plan tab shows: main.py's queue and settings, checked as  python main.py --check  does
(engine/check.py), written as data to a file. Nothing is connected.

    python -m gui.plan_check OUT.json [--main PATH]        (from the scripts folder; PATH: default main.py here)

main.py is IMPORTED here, never run: whatever its last lines say (an older main.py may not know --check, and would
then start a real run), only its settings are read. Whether its last line passes the command line on to run_main is
read from its code too ("passes_command_line": the panel's Start buttons need it). The panel runs this in a process
of its own, so a mistake in the files (or a slow import) can never take the window down.

Exit code 0: OUT.json written (the check may still have found problems: see its "ok"). Anything else: the files
couldn't be read (e.g. a typo in my_setup/device.py); the traceback, with its file and line, is on stderr, and
OUT.json is not written.
"""

import argparse
import importlib.util
import inspect
import os
import sys

SCRIPTS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def load_main(path: str):
    """main.py as a module named "main": its settings, without its execution block (which runs only as __main__)."""
    folder = os.path.dirname(os.path.abspath(path))
    for where in (SCRIPTS, folder):
        if where not in sys.path:
            sys.path.insert(0, where)
    spec = importlib.util.spec_from_file_location("main", path)
    module = importlib.util.module_from_spec(spec)
    sys.modules["main"] = module
    spec.loader.exec_module(module)
    return module


def passes_command_line(path: str) -> bool:
    """Whether main.py hands what was typed on to run_main (command_line=..., as the repository's main.py does). An
    older main.py ignores e.g. --simulate (the oldest would start a REAL run, without the run lock), so the panel's
    Start buttons are refused for it. Read from its code (its syntax tree), never by running it."""
    import ast
    try:
        with open(path, encoding="utf-8-sig") as f:
            tree = ast.parse(f.read(), filename=path)
    except (OSError, SyntaxError, ValueError):
        return False
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            name = node.func.id if isinstance(node.func, ast.Name) else getattr(node.func, "attr", None)
            if name == "run_main" and any(keyword.arg == "command_line" for keyword in node.keywords):
                return True
    return False


def files_read(main_path: str) -> dict:
    """{file: modification time} of what the check depended on: every module it loaded from this project (or from
    main.py's folder), e.g. config/wiring_presets.py or a file a queue imports, and the wiring record it compared
    with. The panel watches these too, so changing any of them checks again."""
    from config.wiring_state import state_file
    roots = tuple(os.path.normcase(os.path.abspath(root)) + os.sep
                  for root in {SCRIPTS, os.path.dirname(os.path.abspath(main_path))})
    paths = {state_file()}
    for module in list(sys.modules.values()):
        path = getattr(module, "__file__", None)
        if path and os.path.normcase(os.path.abspath(path)).startswith(roots):
            paths.add(os.path.abspath(path))
    found = {}
    for path in paths:
        try:
            found[path] = os.path.getmtime(path)
        except OSError:
            pass                                 # (e.g. no wiring record yet: watched by the panel all the same)
    return {path: found.get(path) for path in sorted(paths)}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="python -m gui.plan_check", description=__doc__.split("\n\n")[1])
    parser.add_argument("out", help="the JSON file to write")
    parser.add_argument("--main", default=os.path.join(SCRIPTS, "main.py"), help="main.py (default: the one here)")
    args = parser.parse_args(argv)
    module = load_main(args.main)            # an error here (a typo in the files): traceback on stderr, exit 1

    from engine.check import check_data, check_queue, error_data, write_json    # (the same check as main.py's)
    parameters = {name: p for name, p in inspect.signature(check_queue).parameters.items() if name != "start"}
    needed = [name for name, p in parameters.items() if p.default is inspect.Parameter.empty]
    missing = [name for name in needed + ["unattended"] if not hasattr(module, name)]
    if missing:
        data = error_data(f"main.py has no {', '.join(missing)} (is it the version of main.py that goes with this "
                          f"code?)")
    else:
        # (a setting with a default, e.g. more_outputs, may be missing from an older main.py: its default is used)
        settings = {name: getattr(module, name) for name in parameters if hasattr(module, name)}
        try:
            data = check_data(check_queue(**settings), unattended=module.unattended,
                              unattended_answers=settings["unattended_answers"])
        except ValueError as e:
            data = error_data(str(e))
    data["files_read"] = files_read(args.main)
    data["passes_command_line"] = passes_command_line(args.main)
    write_json(args.out, data)
    return 0


if __name__ == "__main__":
    sys.exit(main())
