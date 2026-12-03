"""
preview_pulse.py - see a pulse from my_setup/pulses.py before using it: what the gate should see, what the AWG
plays, and why. Works offline: nothing is connected.

    python preview_pulse.py                              list the pulses in my_setup/pulses.py
    python preview_pulse.py elzerman                     open the window (zoom and pan with its toolbar)
    python preview_pulse.py elzerman --save elzerman.png      ...and save it as a picture
    python preview_pulse.py elzerman --channel 2         which AWG channel (if awg_lines has more than one)
    python preview_pulse.py square --set high=8e-3       with a setting changed, e.g. one value of a sweep
                                                         (the names as in pulse.<setting>; --set can be repeated)

The pulses come from my_setup/pulses.py, the lines from my_setup/device.py (`awg_lines`). The panels: pulses/preview.py.

Run from this folder, in the Anaconda Prompt with the measurement environment (qcodes-2026-12) active.
"""

import argparse
import sys


def run(arguments=None) -> int:
    parser = argparse.ArgumentParser(description="See a pulse from my_setup/pulses.py before using it.")
    parser.add_argument("pulse", nargs="?", help="its name in my_setup/pulses.py")
    parser.add_argument("--channel", type=int, help="the AWG channel (needed if awg_lines has more than one)")
    parser.add_argument("--save", metavar="FILE.png", help="also save the picture")
    parser.add_argument("--no-window", action="store_true", help="don't open the window (e.g. with --save)")
    parser.add_argument("--set", action="append", default=[], metavar="SETTING=VALUE",
                        help="change a setting first, e.g. --set high=8e-3 (the names as in pulse.<setting>)")
    args = parser.parse_args(arguments)

    import main as settings                       # main.py: `pulses` and `awg_lines` (from my_setup/) (nothing is connected)
    from pulses.for_awg import for_awg, read_awg_lines
    names = ", ".join(settings.pulses) or "(none)"
    if args.pulse is None:
        print(f"Pulses in my_setup/pulses.py: {names}\nSee one:  python preview_pulse.py <name>")
        return 0
    if args.pulse not in settings.pulses:
        print(f"There is no pulse called '{args.pulse}' in my_setup/pulses.py. The pulses are: {names}")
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

    shape, name = settings.pulses[args.pulse], args.pulse
    if args.set:
        from core.utils import si
        from pulses.settings import PREFIX, changed, unit_of
        try:
            values = {}
            for item in args.set:
                setting, separator, value = item.partition("=")
                if not separator:
                    raise ValueError(f"--set {item}: write it as setting=value, e.g. --set high=8e-3")
                values[setting.strip().removeprefix(PREFIX)] = float(value)
            shape = changed(shape, values)
        except ValueError as e:
            print(e)
            return 1
        name += " with " + ", ".join(f"{setting} = {si(value, unit_of(setting))}" for setting, value in values.items())
    plan = for_awg(shape, lines[channel], channel=channel, name=name)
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
