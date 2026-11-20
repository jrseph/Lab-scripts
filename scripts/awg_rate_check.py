"""
Why doesn't the AWG take the sample rate we set? A step-by-step check, with EVERY OUTPUT OFF.

    python awg_rate_check.py                 (from the scripts folder; --address ... if not the usual one)

Nothing is played: the AWG is stopped and all outputs are switched off first, and stay off. Safe to run with
the fridge connected, but the bench is fine too.

After each step it prints the clock's sample rate (CLOCk:SRATe?) and any errors the AWG has logged
(SYSTem:ERRor?), and it polls the rate for a few seconds in case the change takes time. Send back the summary
at the end.
"""

import argparse
import re
import sys
import time

import numpy as np

from instruments.awg5204 import AWG5204, load_waveform

DEFAULT_ADDRESS = "TCPIP0::169.254.193.91::inst0::INSTR"
WANTED = 10e6         # Sa/s
NAME = "rate_check"
POLL_S, POLL_EVERY = 10.0, 0.5
ODD_REPLIES = []      # every reply that wasn't plain text, as received (they go in the summary)


def ask(awg, query: str) -> str:
    """Ask, timing it, and keep any reply that isn't plain text (binary bytes: answers getting out of step?)."""
    t0 = time.perf_counter()
    reply = awg.ask(query)
    took = time.perf_counter() - t0
    if not reply.isprintable() or took > 2:
        note = f"{query!r} took {took:.1f} s and returned {reply[:200]!r}" + (" ..." if len(reply) > 200 else "")
        print("   ODD REPLY: " + note)
        ODD_REPLIES.append(note)
    return reply.strip()


def errors(awg) -> str:
    """Every error in the AWG's queue (this also clears it)."""
    found = []
    for _ in range(20):
        reply = ask(awg, "SYSTem:ERRor?")
        if reply.startswith(("0", "+0")):
            break
        found.append(reply)
    return "; ".join(found) if found else "none"


def rate(awg) -> float:
    """The clock rate; from the last number in the reply if it came with other bytes."""
    reply = ask(awg, "CLOCk:SRATe?")
    numbers = re.findall(r"[-+]?\d+(?:\.\d*)?(?:[eE][-+]?\d+)", reply)
    return float(numbers[-1]) if numbers else float("nan")


def watch(awg, report, label):
    """The rate right away, after *OPC?, and then polled; plus the errors."""
    now = rate(awg)
    ask(awg, "*OPC?")
    after_opc = rate(awg)
    t0, polled = time.perf_counter(), after_opc
    while abs(polled - WANTED) > 1e-4 * WANTED and time.perf_counter() - t0 < POLL_S:
        time.sleep(POLL_EVERY)
        polled = rate(awg)
    waited = time.perf_counter() - t0
    reached = abs(polled - WANTED) <= 1e-4 * WANTED
    line = (f"{label}: rate at once {now:.6g}, after *OPC? {after_opc:.6g}, "
            f"{'reached 1e7 after ' + format(waited, '.1f') + ' s' if reached else f'still {polled:.6g} after {POLL_S:g} s'}; "
            f"errors: {errors(awg)}")
    print(line)
    report.append(line)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--address", default=DEFAULT_ADDRESS)
    args = parser.parse_args()

    awg = AWG5204("awg_rate_check", args.address)
    report = []
    try:
        awg.timeout(20)
        awg.device_clear()      # empty the connection of any reply left unread
        awg.stop()
        for n in range(1, 5):
            awg.submodules[f"ch{n}"].state(0)
        print("AWG stopped, every output off; the connection cleared.\n")
        report.append(f"model: {awg.true_model}")
        report.append(f"errors already queued (e.g. -256 = file not found, harmless): {errors(awg)}")
        print(report[-1])
        for label, query in (("mode", "INSTrument:MODE?"), ("run state", "AWGControl:RSTate?"),
                             ("clock source", "CLOCk:SOURce?"), ("clock rate", "CLOCk:SRATe?"),
                             ("ARSettings", "AWGControl:ARSettings?"),
                             ("ch1 waveform", "SOURce1:CASSet?")):
            try:
                value = ask(awg, query)
            except Exception as e:
                value = f"(could not read: {type(e).__name__}: {e})"
            report.append(f"{label}: {value!r}")
            print(report[-1])
        print()

        # 1. Only the clock, nothing else touched
        awg.write(f"CLOCk:SRATe {WANTED:.10g}")
        watch(awg, report, "1. CLOCk:SRATe 1e7 alone")

        # 2. A waveform loaded into the list, our rate stored with it (not assigned yet)
        n = 3000
        wave = np.zeros(n)
        wave[: n // 2] = 0.05
        load_waveform(awg, wave, name=NAME, amplitude=0.25, sample_rate=WANTED, timeout=300)
        try:
            stored = ask(awg, f'WLISt:WAVeform:SRATe? "{NAME}"')
        except Exception as e:
            stored = f"(could not read: {type(e).__name__})"
        line = f"2. loaded '{NAME}': its stored rate {stored}; clock {rate(awg):.6g}; errors: {errors(awg)}"
        print(line)
        report.append(line)

        # 3. Assigned to channel 1 (output still off)
        awg.write(f'SOURce1:CASSet:WAVeform "{NAME}"')
        watch(awg, report, "3. after assigning to ch1")

        # 4. The clock set again, after the assignment
        awg.write(f"CLOCk:SRATe {WANTED:.10g}")
        watch(awg, report, "4. CLOCk:SRATe 1e7 after assigning")
    finally:
        try:
            awg.stop()
            for n in range(1, 5):
                awg.submodules[f"ch{n}"].state(0)
        finally:
            awg.close()
            # The summary even if a step failed: what was found up to there
            print("\n=== Summary (please send this back, with any error below it) ===\n" + "\n".join(report))
            if ODD_REPLIES:
                print("Odd replies:\n" + "\n".join(ODD_REPLIES))
    return 0


if __name__ == "__main__":
    sys.exit(main())
