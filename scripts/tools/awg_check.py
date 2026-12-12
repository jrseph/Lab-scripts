"""
Bench check of the AWG5204 with a scope: are the volts right, and how long do uploads take?

    python tools/awg_check.py                   (from the scripts folder; options: --channel 2, --big, --address ...)

CONNECT THE AWG CHANNEL TO A SCOPE, NOT TO THE FRIDGE. Set the scope input to 50 ohm if you can.
The levels printed are into 50 ohm; a 1 MOhm scope input shows TWICE as much.

What it does (everything at the AWG's fixed 2.5 GSa/s):
  0. Reads the AWG's identity, installed options and the channel's output path, and sets its DC offset to 0.
  1. A square wave of -100 / +100 mV, 10 kHz (period 100 us). Marker 1 is high during the +100 mV half
     (trigger the scope on it).
  2. A square wave of 0 / +100 mV, uploaded with the channel amplitude at 0.25 Vpp (the smallest that holds it).
  3. The SAME 0 / +100 mV square wave, uploaded with the channel amplitude at 0.75 Vpp.
     If 2 and 3 look the same on the scope, the scaling (see instruments/awg5204.py) is handled correctly.
  4. Times uploads of 10 thousand to 1 million samples (10 million with --big), with the output OFF.
At the end every output is switched off and the AWG stopped, however the script ends.
"""

import argparse
import logging
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))   # the scripts folder (core, my_setup, ...)

import numpy as np
import yaml

from core import run_lock
from instruments.awg5204 import AWG5204, SAMPLE_RATE, upload_waveform

FREQUENCY = 10e3     # Hz: 250,000 samples at 2.5 GSa/s


def station_address():
    """The AWG's address in my_setup/station_config.yaml (the one main.py uses), or None if it has no "awg" entry."""
    from core.setup_station import STATION_CONFIG_PATH
    with open(STATION_CONFIG_PATH, encoding="utf-8") as f:
        entry = (yaml.safe_load(f).get("instruments") or {}).get("awg") or {}
    return (entry.get("init") or {}).get("address")


def square(low, high, samples):
    wave = np.full(samples, float(low))
    wave[: samples // 2] = high
    marker = np.zeros(samples)
    marker[: samples // 2] = 1
    return wave, marker


def show(awg, channel, wave, marker, label, expect, amplitude=None):
    awg.stop()
    result = upload_waveform(awg, channel, wave, marker1=marker, name="awg_check", amplitude=amplitude)
    awg.submodules[f"ch{channel}"].state(1)
    awg.play()
    print(f"\n{label}\n   channel amplitude {result.amplitude_vpp:g} Vpp; uploaded in {result.send_s + result.load_s:.1f} s")
    print(f"   EXPECT on a 50 ohm scope input: {expect}, period 100 us (10 kHz)   (1 MOhm input: twice the volts)")
    reading = input("   Type what the scope shows (e.g. '-98 / +101 mV'), then Enter: ").strip()
    return f"{label}: expected {expect}; scope showed {reading or '(nothing typed)'}"


@run_lock.exclusive("python tools/awg_check.py")
def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--address", default=None, help="default: the awg entry in my_setup/station_config.yaml")
    parser.add_argument("--channel", type=int, default=1, choices=[1, 2, 3, 4])
    parser.add_argument("--big", action="store_true", help="also time a 10-million-sample upload")
    args = parser.parse_args()
    logging.basicConfig(level=logging.WARNING)
    args.address = args.address or station_address()
    if not args.address:
        print("No AWG address: my_setup/station_config.yaml has no awg entry. Give one with --address.")
        return 1

    print(f"AWG check, channel {args.channel}. The AWG must be connected to a SCOPE, NOT to the fridge.")
    if input("Type yes to continue: ").strip().lower() != "yes":
        print("Stopped: nothing was sent.")
        return 1

    awg = AWG5204("awg_check", args.address)
    ch = awg.submodules[f"ch{args.channel}"]
    report = []
    try:
        awg.stop()
        for n in range(1, 5):
            awg.submodules[f"ch{n}"].state(0)
        report.append(f"model {awg.true_model}; options: {awg.options() or '(none listed)'}")
        try:
            report.append(f"channel {args.channel} output path (AWG mode): {awg.output_path(args.channel)}")
        except Exception as e:
            report.append(f"output path could not be read ({type(e).__name__}): check on the front panel that it is DC High BW")
        report.append(f"DC offset was {ch.offset():g} V; set to 0 for this check")
        ch.offset(0.0)
        print("\n" + "\n".join(report))

        samples = int(round(SAMPLE_RATE / FREQUENCY))
        report.append(show(awg, args.channel, *square(-0.1, 0.1, samples), "1. -100 / +100 mV square",
                           "-100 mV and +100 mV (200 mVpp)"))
        report.append(show(awg, args.channel, *square(0.0, 0.1, samples), "2. 0 / +100 mV square, 0.25 Vpp channel amplitude",
                           "0 mV and +100 mV", amplitude=0.25))
        report.append(show(awg, args.channel, *square(0.0, 0.1, samples), "3. 0 / +100 mV square, 0.75 Vpp channel amplitude",
                           "0 mV and +100 mV, the same as 2", amplitude=0.75))

        awg.stop()
        ch.state(0)
        print("\n4. Upload times (output OFF)")
        sizes = [10_000, 100_000, 1_000_000] + ([10_000_000] if args.big else [])
        for n in sizes:
            result = upload_waveform(awg, args.channel, square(-0.1, 0.1, n)[0], name=f"awg_check_{n}", timeout=600)
            line = f"   {n:>10,d} samples: sent in {result.send_s:6.1f} s, loaded in {result.load_s:6.1f} s"
            print(line)
            report.append(line.strip())
    finally:
        try:
            awg.stop()
            for n in range(1, 5):
                awg.submodules[f"ch{n}"].state(0)
        finally:
            awg.close()

    print("\n=== Summary (please send this back) ===\n" + "\n".join(report))
    return 0


if __name__ == "__main__":
    sys.exit(main())
