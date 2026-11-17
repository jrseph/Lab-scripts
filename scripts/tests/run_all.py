"""
Run every test in this folder (tests/test_*.py), each in its own Python process, and print a summary.
No instruments are needed: the tests use simulated ones.

    python tests/run_all.py            (from the scripts folder)
    python tests/run_all.py -v         (also show each test's own output)

Run it after changing any code, and before taking the code to the lab.
"""

import glob
import os
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))


def main() -> int:
    verbose = "-v" in sys.argv[1:]
    files = sorted(glob.glob(os.path.join(HERE, "test_*.py")))
    results = []
    for path in files:
        name = os.path.basename(path)
        start = time.perf_counter()
        run = subprocess.run([sys.executable, "-X", "utf8", path], cwd=os.path.dirname(HERE),
                             capture_output=True, text=True, encoding="utf-8", errors="replace")
        seconds = time.perf_counter() - start
        lines = [line for line in run.stdout.splitlines() if line.strip()]
        summary = next((line for line in reversed(lines) if "passed" in line), "(no summary: it crashed)")
        ok = run.returncode == 0
        results.append(ok)
        print(f"[{'PASS' if ok else 'FAIL'}] {name:38s} {summary:16s} ({seconds:.0f} s)")
        if verbose or not ok:
            shown = run.stdout if verbose else "\n".join(l for l in lines if "FAIL" in l or "DIFFERENT" in l)
            if shown:
                print("    " + shown.replace("\n", "\n    "))
            if not ok and run.stderr.strip():
                print("    --- errors ---\n    " + "\n    ".join(run.stderr.strip().splitlines()[-15:]))
    print(f"\n{sum(results)}/{len(results)} test files passed" + ("" if all(results) else ": see above"))
    return 0 if all(results) else 1


if __name__ == "__main__":
    sys.exit(main())
