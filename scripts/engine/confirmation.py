"""
The one confirmation screen before a queue starts: the setup and each measurement's lock-in settings (changes
marked; both only when a measurement uses the MFLI), the magnet and the fridge (when used), each pulse, the
pre-flight check (each measurement, where it leaves its controls, its duration), and the total time.
Enter starts, q quits.

    text = confirmation_text(wiring=..., magnet=..., names=..., settings=..., reports=...)
    if not ask_to_start(text): ...   # quit: nothing has been changed on the instruments
"""

from config.settings import SETUP, format_settings
from core import ask
from engine.preflight import format_preflight

MAGNET_REMINDER = ("MAGNET: make sure it is in a safe state. If it is to be ramped, the switch heater must be ON and "
                   "the switch stable.")


def confirmation_text(*, wiring, magnet, names: list[str], settings: list, reports: list,
                      unattended: bool = False, unattended_answers: dict | None = None,
                      fridge: str | None = None, title: str = "READY TO START", extra: list | None = None) -> str:
    """fridge: one line about the Proteox (connected, its temperature; or why not), or None to leave it out.
    title, extra: for  python main.py --check  (engine/check.py): its own title, and lines about the wiring (shown
    after it). The wiring and the lock-in's settings only appear if a measurement uses the MFLI."""
    uses_magnet = any("mips" in report.instruments for report in reports)
    used = [report.sweep.uses_mfli() for report in reports] if len(reports) == len(names) else None
    uses_mfli = any(used) if used is not None else True
    lines = ["", "=" * 30 + f" {title} " + "=" * 30]
    if uses_mfli:
        first = settings[0].values if settings else {}
        setup = ", ".join(f"{name} {first[name]!r}" for name in SETUP if name in first)
        lines += [f"  Wiring: {wiring.describe()}", *(extra or []),
                  f"  Lock-in inputs and outputs (first measurement; later changes are listed in the table): {setup}"]
    if uses_magnet and magnet is not None:
        lines.append(f"  Magnet: ramp rate {magnet.ramp_rate:g} T/min, limit +/-{magnet.max_field_z:g} T")
    if fridge:
        lines.append(f"  Fridge: {fridge}")
    if uses_mfli:
        lines += ["", "  Lock-in settings for each measurement:", format_settings(names, settings, used)]
    pulsed = [(number, report.swept or report.pulse) for number, report in enumerate(reports, start=1)
              if report.swept is not None or report.pulse is not None]
    if pulsed:
        lines += ["", "  Pulses (each only during its own measurement; the others have the AWG output off):"]
        lines += [f"    {number}. {pulse.summary()}" for number, pulse in pulsed]
    lines += ["", format_preflight(reports)]
    if uses_magnet:
        lines += ["", "  " + MAGNET_REMINDER]
    lines.append("")
    if unattended:
        chosen = ", ".join(f"{q} -> {a}" for q, a in (unattended_answers or {}).items())
        lines.append("  Unattended: once started, no question waits for the keyboard. "
                     + (f"Answers you set in advance: {chosen}; any other question gets its safe answer."
                        if chosen else "Every question gets its safe answer."))
        lines.append("    If a measurement stops (an error, or a safe answer of 'abort'), the queue goes on with the "
                     "next one, as long as everything was left safe; otherwise (or once a measurement using the "
                     "magnet had started) the queue stops.")
    else:
        lines.append("  Attended: if a question comes up during the queue, it waits for the keyboard. If a "
                     "measurement stops with an error, the whole queue stops.")
    return "\n".join(lines)


def ask_to_start(text: str) -> bool:
    """Show the screen; True if the user presses Enter, False if they type q."""
    return ask.choose("start_queue", text, options=("", "q"), prompt="Press Enter to start, or type q to quit: ",
                      safe="q") == ""
