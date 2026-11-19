"""
preview_pulse.py - see a pulse from main.py before using it: what the gate should see, what the AWG
plays, and why. Works offline: nothing is connected.

    python preview_pulse.py                              list the pulses in main.py
    python preview_pulse.py elzerman                     open the window (zoom and pan with its toolbar)
    python preview_pulse.py elzerman --save elzerman.png      ...and save it as a picture
    python preview_pulse.py elzerman --channel 2         which AWG channel (if awg_lines has more than one)

The pulses and the lines come from main.py (`pulses`, `awg_lines`). The panels: pulses/preview.py.

Run from this folder, in the Anaconda Prompt with qcodes-plottr-env active.
"""

import argparse
import sys


def run(arguments=None) -> int:
    parser = argparse.ArgumentParser(description="See a pulse from main.py before using it.")
    parser.add_argument("pulse", nargs="?", help="its name in main.py's pulses")
    parser.add_argument("--channel", type=int, help="the AWG channel (needed if awg_lines has more than one)")
    parser.add_argument("--save", metavar="FILE.png", help="also save the picture")
    parser.add_argument("--no-window", action="store_true", help="don't open the window (e.g. with --save)")
    args = parser.parse_args(arguments)

    import main as settings                       # main.py: `pulses` and `awg_lines` (nothing is connected)
    from pulses.for_awg import for_awg, read_awg_lines
    names = ", ".join(settings.pulses) or "(none)"
    if args.pulse is None:
        print(f"Pulses in main.py: {names}\nSee one:  python preview_pulse.py <name>")
        return 0
    if args.pulse not in settings.pulses:
        print(f"There is no pulse called '{args.pulse}' in main.py. The pulses are: {names}")
        return 1

    lines = read_awg_lines(settings.awg_lines)
    channel = args.channel
    if channel is None:
        if len(lines) != 1:
            print(f"awg_lines has channels {', '.join(map(str, lines)) or '(none)'}: say which, e.g. --channel 1")
            return 1
        channel = next(iter(lines))
    if channel not in lines:
        print(f"Channel {channel} is not in awg_lines (it has {', '.join(map(str, lines)) or 'none'}).")
        return 1

    plan = for_awg(settings.pulses[args.pulse], lines[channel], channel=channel, name=args.pulse)
    from pulses.preview import draw, traces_for, why
    print(plan.describe())
    print()
    print("\n".join(why(plan)))
    if traces_for(plan) is None:
        print("\nNothing to draw." if plan.ok else "\nNothing to draw until the problems above are fixed.")
        return 0 if plan.ok else 1

    import matplotlib
    if args.no_window:
        matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    figure = draw(plan, plt.figure(figsize=(15, 8.5)))
    if args.save:
        figure.savefig(args.save, dpi=150, facecolor=figure.get_facecolor())
        print(f"\nSaved {args.save}")
    if args.no_window:
        plt.close(figure)
    else:
        plt.show()
    return 0 if plan.ok else 1


if __name__ == "__main__":
    sys.exit(run())
