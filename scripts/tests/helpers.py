"""
Shared pieces for the tests: fixed settings, no real waiting, scripted keyboard answers, a small runner.
Import it FIRST in a test file: it puts the scripts folder and this folder on the import path.
"""

import builtins
import logging
import os
import sys
import tempfile
from contextlib import contextmanager

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPTS = os.path.dirname(HERE)
for _path in (SCRIPTS, HERE):
    if _path not in sys.path:
        sys.path.insert(0, _path)
logging.basicConfig(level=logging.CRITICAL)
# The tests never touch this PC's own records (the wiring record, core/run_lock.py's lock): a folder of their own
os.environ["LAB_SCRIPTS_STATE_DIR"] = tempfile.mkdtemp(prefix="lab_scripts_tests_")
os.environ["LAB_SCRIPTS_SIMULATED_DIR"] = tempfile.mkdtemp(prefix="lab_scripts_tests_simulated_")   # (not yours)

from config.mfli_config import MFLIConfig  # noqa: E402
from config.mips_config import MiPSConfig  # noqa: E402
from config.user_config import UserConfig  # noqa: E402

STEPS = {"gate_increment": 0.05, "gate_pause": 0.0, "bias_increment": 1e-3, "bias_pause": 0.0}
LIMITS = {"V_g": (-6.0, 6.0)}


def fixed_config(freq: float = 79.0) -> UserConfig:
    """The same lock-in and magnet settings every time."""
    mfli = MFLIConfig.get_defaults()
    mfli.oscillator.frequency = freq
    mfli.sigout.amplitude_device = 30e-6     # V at the device
    mfli.sigout.range = 10.0                 # V
    mfli.demod.filter_time_constant = 0.01
    mfli.demod.filter_settling_tc_multiple = 1.0
    return UserConfig(mfli=mfli, mips=MiPSConfig.get_defaults())


class NoSleep:
    """Replaces a module's `time`: sleeps take no real time (and are added up). Its clock (monotonic, time) moves
    only by those sleeps, so a wait until a given time ends exactly then."""
    total = 0.0
    UNIX_START = 1.8e9

    @staticmethod
    def sleep(dt):
        NoSleep.total += dt

    @staticmethod
    def perf_counter():
        return 0.0

    @staticmethod
    def monotonic():
        return NoSleep.total

    @staticmethod
    def time():
        return NoSleep.UNIX_START + NoSleep.total


def no_waiting(*modules) -> None:
    """Make time.sleep in these modules instant (and their clock follow it), and silence progress bars."""
    for module in modules:
        module.time = NoSleep
        if hasattr(module, "tqdm"):
            module.tqdm = lambda iterable, **kwargs: iterable


def temporary_experiment(name: str):
    """A QCoDeS experiment in a new, temporary database."""
    from qcodes.dataset import initialise_or_create_database_at, load_or_create_experiment
    initialise_or_create_database_at(os.path.join(tempfile.mkdtemp(), f"{name}.db"))
    return load_or_create_experiment(name, sample_name="simulated")


def saved_data(dataset, *names) -> dict:
    """dataset.get_parameter_data(*names), every array flattened, in the order the points were taken. (The engine
    gives QCoDeS the shape of each measurement, so a COMPLETED map comes back as grids, (outer, inner), and one that
    stopped as the points taken: the tests compare the points either way.)"""
    return {name: {column: values.ravel() for column, values in columns.items()}
            for name, columns in dataset.get_parameter_data(*names).items()}


@contextmanager
def keyboard(*answers, capture_print: bool = True):
    """
    Answer input() prompts in order (an answer can be a function, called when its prompt comes; when the
    answers run out, "a" is typed, which aborts at every prompt in this project). Yields (prompts, printed).
    """
    queue, prompts, printed = list(answers), [], []
    original_input, original_print = builtins.input, builtins.print

    def fake_input(message=""):
        prompts.append(str(message))
        answer = queue.pop(0) if queue else "a"
        return answer() if callable(answer) else answer

    builtins.input = fake_input
    root, capture, previous_level = logging.getLogger(), None, logging.getLogger().level
    if capture_print:   # one entry per line ON SCREEN, however many print() calls made them; log messages too
        builtins.print = lambda *args, **kwargs: printed.extend(" ".join(str(a) for a in args).split("\n"))
        capture = logging.Handler(logging.INFO)
        capture.emit = lambda record: printed.extend(record.getMessage().split("\n"))
        quiet = [(h, h.level) for h in root.handlers]
        for handler, _ in quiet:
            handler.setLevel(logging.CRITICAL)
        root.addHandler(capture)
        root.setLevel(logging.INFO)
    try:
        yield prompts, printed
    finally:
        builtins.input, builtins.print = original_input, original_print
        if capture is not None:
            root.removeHandler(capture)
            root.setLevel(previous_level)
            for handler, level in quiet:
                handler.setLevel(level)


def refused(make, expected: str, error=ValueError) -> None:
    """`make()` must raise `error` with `expected` in its message."""
    try:
        make()
    except error as e:
        assert expected in str(e), f"refused, but the message doesn't say {expected!r}: {e}"
    else:
        raise AssertionError(f"accepted, but should have been refused ({expected!r})")


def run_tests(namespace: dict) -> None:
    """Run every test_* function in `namespace`, print PASS / FAIL, exit 1 if any failed."""
    tests = [(n, f) for n, f in namespace.items() if n.startswith("test_") and callable(f)]
    failed = 0
    for name, fn in tests:
        try:
            fn()
            print(f"[PASS] {name}")
        except AssertionError as e:
            failed += 1
            print(f"[FAIL] {name}: {e}")
    print(f"\n{len(tests) - failed}/{len(tests)} passed")
    sys.exit(1 if failed else 0)
