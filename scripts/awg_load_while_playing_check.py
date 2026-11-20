"""
Does the AWG keep playing while a NEW waveform is loaded, assigned, or another one deleted? A bench check
that decides how a pulse with thousands of swept values can be played.

    python awg_load_while_playing_check.py      (from the scripts folder; options: --channel 2, --address ...)

CONNECT THE AWG CHANNEL TO A SCOPE, NOT TO THE FRIDGE: the output is switched ON. Trigger the scope on
the channel's marker 1 (high during the high half), or on the signal itself, and set it to run continuously
(not single shot) so a stop or a gap is visible. Volts are into 50 ohm; a 1 MOhm input shows twice as much.

Everything at the AWG's fixed 2.5 GSa/s (it won't change its sample rate: see docs/hardware_notes.md):
  1. Waveform A plays: a 0 / +50 mV square, 10 kHz (period 100 us, 250,000 samples).
  2. While A plays, waveform B (0 / +25 mV, 20 kHz) is LOADED into the list under a new name: does A keep going?
  3. B is ASSIGNED to the channel while it plays: does it switch without stopping?
  4. A (no longer playing) is DELETED from the list: does B keep going? (The manual says a delete stops the AWG.)
  5. A bigger waveform (1 ms period, 2.5 million samples) is loaded while B plays: how long, and does B keep going?
  6. The AWG is STOPPED with the output still on: what level does the output sit at?
After each step it reads the AWG's run state and asks what the scope showed. At the end the output is switched
off, the AWG stopped and the test waveforms deleted, however the script ends. Send back the summary.
"""

import argparse
import sys
import time

import numpy as np

from instruments.awg5204 import AWG5204, assign_waveform, load_waveform

DEFAULT_ADDRESS = "TCPIP0::169.254.193.91::inst0::INSTR"
RATE = 2.5e9           # Sa/s: this AWG's fixed sample rate
AMPLITUDE = 0.25       # Vpp channel amplitude (into 50 ohm): holds +-125 mV
NAMES = ("lab_test_a", "lab_test_b", "lab_test_big")


def square(high: float, frequency: float):
    """One period of a 0 / `high` V square at RATE, with marker 1 high during the high half."""
    n = int(round(RATE / frequency))
    wave, marker = np.zeros(n), np.zeros(n)
    wave[: n // 2] = high
    marker[: n // 2] = 1
    return wave, marker


def state(awg) -> str:
    try:
        return str(awg.run_state())
    except Exception as e:
        return f"(could not read: {type(e).__name__})"


def ask_user(awg, report, label: str, question: str, before: str, seconds: float = None) -> None:
    took = "" if seconds is None else f" (took {seconds:.1f} s)"
    after = state(awg)
    print(f"\n{label}{took}. Run state before: {before}, after: {after}")
    seen = input(f"   {question}\n   Type what the scope showed, then Enter: ").strip()
    report.append(f"{label}{took}: run state {before} -> {after}; scope: {seen or '(nothing typed)'}")


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--address", default=DEFAULT_ADDRESS)
    parser.add_argument("--channel", type=int, default=1, choices=[1, 2, 3, 4])
    args = parser.parse_args()

    print(f"AWG channel {args.channel} -> SCOPE. The output will be switched ON. NOT the fridge.")
    if input("Type yes to continue: ").strip().lower() != "yes":
        print("Stopped: nothing was sent.")
        return 1

    awg = AWG5204("awg_load_check", args.address)
    ch = awg.submodules[f"ch{args.channel}"]
    report = []
    try:
        awg.timeout(60)
        awg.device_clear()
        awg.stop()
        for n in range(1, 5):
            awg.submodules[f"ch{n}"].state(0)
        for name in NAMES:      # left from an earlier run: deleted now, while stopped (a delete stops the AWG)
            if name in awg.waveformList:
                awg.write(f'WLISt:WAVeform:DELete "{name}"')
        try:
            idle =awg.ask(f"OUTPut{args.channel}:WVALue:ANALog:STATe?").strip()
        except Exception as e:
            idle = f"(could not read: {type(e).__name__})"
        report.append(f"output level while stopped/waiting (OUTPut:WVALue:ANALog:STATe?): {idle}")

        print("\nUploading waveform A (250,000 samples)...")
        wave, marker = square(0.05, 10e3)
        load_waveform(awg, wave, marker1=marker, name=NAMES[0], amplitude=AMPLITUDE, sample_rate=RATE)
        assign_waveform(awg, args.channel, NAMES[0], RATE, AMPLITUDE)
        ch.state(1)
        awg.play()
        ask_user(awg, report, "1. A playing", "Expect a 0 / +50 mV square at 10 kHz (period 100 us).", "Stopped")

        before = state(awg)
        wave, marker = square(0.025, 20e3)
        t0 = time.perf_counter()
        load_waveform(awg, wave, marker1=marker, name=NAMES[1], amplitude=AMPLITUDE, sample_rate=RATE)
        ask_user(awg, report, "2. B loaded while A plays", "Did A keep going, or stop / pause during the upload?",
                 before, time.perf_counter() - t0)

        before = state(awg)
        t0 = time.perf_counter()
        ch.setWaveform(NAMES[1])
        ask_user(awg, report, "3. B assigned while playing",
                 "Expect a 0 / +25 mV square at 20 kHz (period 50 us). Did it switch without stopping?",
                 before, time.perf_counter() - t0)

        before = state(awg)
        awg.write(f'WLISt:WAVeform:DELete "{NAMES[0]}"')
        awg.ask("*OPC?")
        ask_user(awg, report, "4. A deleted while B plays", "Did B keep going?", before)
        if not state(awg).startswith(("Running", "Waiting")):
            print("   The AWG stopped: starting it again for step 5.")
            awg.play()

        before = state(awg)
        wave, marker = square(0.05, 1e3)
        t0 = time.perf_counter()
        load_waveform(awg, wave, marker1=marker, name=NAMES[2], amplitude=AMPLITUDE, sample_rate=RATE)
        ask_user(awg, report, "5. 2.5 million samples loaded while B plays", "Did B keep going during the upload?",
                 before, time.perf_counter() - t0)

        before = state(awg)
        awg.stop()
        ask_user(awg, report, "6. AWG stopped, output still on", "What level does the output sit at now (e.g. 0 mV)?",
                 before)
    finally:
        try:
            ch.state(0)
            awg.stop()
            for n in range(1, 5):
                awg.submodules[f"ch{n}"].state(0)
            for name in NAMES:
                if name in awg.waveformList:
                    awg.write(f'WLISt:WAVeform:DELete "{name}"')
        finally:
            awg.close()
            print("\nOutput off, AWG stopped, test waveforms deleted.")
            print("\n=== Summary (please send this back, with any error below it) ===\n" + "\n".join(report))
    return 0


if __name__ == "__main__":
    sys.exit(main())
