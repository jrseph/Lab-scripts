"""
The one confirmation screen before a queue starts: the setup and each measurement's lock-in settings (changes
marked; both only when a measurement uses the MFLI), the magnet and the fridge (when used), each pulse, the
pre-flight check (each measurement, where it leaves its controls, its duration), and the total time.
Enter starts, q quits.

    text = confirmation_text(wiring=..., magnet=..., names=..., settings=..., reports=...)
    if not ask_to_start(text): ...   # quit: nothing has been changed on the instruments

The setup is one row per connector (setup_rows): every MFLI connector, used or not, by its name on the MFLI's
panel, then each AWG channel a pulse plays on. The panel's Setup box shows the same rows (engine/check.py).
"""

from config.settings import SETUP, format_settings
from config.wiring import OUTPUT_NAMES, connector, step_settings
from core import ask
from core.utils import si
from engine.preflight import format_preflight

MAGNET_REMINDER = ("MAGNET: make sure it is in a safe state. If it is to be ramped, the switch heater must be ON and "
                   "the switch stable.")


def _measurements(numbers: list) -> str:
    """e.g. "measurement 1", "measurements 1, 3"."""
    return f"measurement{'s' if len(numbers) != 1 else ''} {', '.join(map(str, numbers))}"


def _steps_text(wiring, name: str, voltage_steps: dict | None, device_limits: dict | None) -> str:
    """A role's or a named output's steps and limits, and where they apply, e.g. "steps 50 mV / 50 ms, limits -6 V to
    6 V, at the output" ("" if there are none to show)."""
    parts = []
    if voltage_steps is not None:
        increment, pause = step_settings(wiring, name, voltage_steps)
        parts.append("steps not given (voltage_steps)" if increment is None else
                     f"steps {si(float(increment), 'V')} / {si(0.05 if pause is None else float(pause), 's')}")
    limits = (device_limits or {}).get(name)
    if limits is not None:
        parts.append(f"limits {si(float(limits[0]), 'V')} to {si(float(limits[1]), 'V')}")
    if not parts:
        return ""
    where = "at the device" if wiring.kind_of(name) == "bias" else "at the output"
    return ", ".join(parts) + (" " if len(parts) == 1 else ", ") + where


def _output_row(output: str, wiring, voltage_steps, device_limits) -> dict:
    """One MFLI output's row: what it carries, its divider, and the steps and limits of the DC it outputs."""
    carries, dc = [], None                            # in words; the role or name whose DC it outputs
    V_sd = wiring.V_sd
    if output == "sigout":
        if V_sd.kind == "sigout":
            carries.append("V_sd (the DC bias)")
            dc = "V_sd"
        if wiring.V_ac is not None and wiring.V_ac.label == "sigout":
            carries.append("V_ac (the AC excitation)")
        if V_sd.kind == "aux_add":
            carries.append(f"V_sd's DC, from {connector(f'aux{V_sd.aux_index}')} through Aux In 1")
    elif V_sd.kind != "sigout" and output == f"aux{V_sd.aux_index}":
        dc = "V_sd"
        carries.append("V_sd (the DC bias)" if V_sd.kind == "aux" else
                       "V_sd's DC, cabled into Aux In 1 and added onto the Signal Output (so through its divider)")
    elif wiring.V_g is not None and output == wiring.V_g.label:
        dc = "V_g"
        carries.append("V_g (a gate)")
    else:
        for name, named in wiring.more_outputs.items():
            if output == named.route.label:
                dc = name
                carries.append(f"{name} (a {named.kind})")
    # Where a divider is applied: the outputs carrying a bias (V_sd's own, or the Signal Output for "+add") or V_ac
    applied = {wiring.route_of(name).device_output for name in wiring.names()
               if name == "V_ac" or wiring.kind_of(name) == "bias"}
    parts = ["output: " + (" and ".join(carries) if carries else "not in the wiring")]
    stray = False
    if output in applied:
        parts.append(f"divider {wiring.dividers.get(output, 1.0):g}")
    elif wiring.dividers.get(output, 1.0) != 1.0:
        stray = True
        why = ("V_sd's DC goes through the Signal Output's divider" if carries else
               "nothing in the wiring uses this output")
        parts.append(f"divider {wiring.dividers[output]:g} given, but not applied ({why})")
    if dc is not None:
        steps = _steps_text(wiring, dc, voltage_steps, device_limits)
        if steps:
            parts.append(steps)
    return {"label": f"MFLI {connector(output)}", "text": " · ".join(parts), "important": bool(carries) or stray}


def _input_rows(wiring, settings: list, uses: list) -> list[dict]:
    """The MFLI's inputs: which measurements read the current on which (the preamp's sensitivity worth a second look
    when the Signal Input is read), and Aux In 1 for "+add"."""
    readers = {"sigin": [], "currin": []}
    for number, (s, used) in enumerate(zip(settings, uses), start=1):
        if used and s.values.get("input") in readers:
            readers[s.values["input"]].append(number)
    sigin, currin = readers["sigin"], readers["currin"]
    if sigin:
        sensitivity = f"{wiring.amp_sensitivity:g} A/V" if wiring.amp_sensitivity is not None else "NOT SET"
        sigin_text = (f"input: the current, through the preamp at {sensitivity} ({_measurements(sigin)}) · check the "
                      f"preamp is set to it")
    else:
        sigin_text = "input: not read by this queue (the lock-in reads its Current Input)"
    currin_text = (f"input: the current, measured by the MFLI itself ({_measurements(currin)})" if currin else
                   "input: not read by this queue")
    add = wiring.V_sd.kind == "aux_add"
    aux_in_1 = (f"input: V_sd's DC from {connector(f'aux{wiring.V_sd.aux_index}')}, added onto the Signal Output"
                if add else "input: not used")
    return [{"label": "MFLI Signal Input", "text": sigin_text, "important": bool(sigin)},
            {"label": "MFLI Current Input", "text": currin_text, "important": False},
            {"label": "MFLI Aux In 1", "text": aux_in_1, "important": add},
            {"label": "MFLI Aux In 2", "text": "input: not used", "important": False}]


def _awg_rows(reports: list) -> list[dict]:
    """Each AWG channel a measurement plays a pulse on: the gate it adds onto, and the line in between."""
    channels = {}
    for number, report in enumerate(reports, start=1):
        pulse = report.swept or report.pulse
        if pulse is not None:
            channels.setdefault(pulse.channel, (pulse.line, []))[1].append(number)
    return [{"label": f"AWG channel {channel}",
             "text": (f"output: pulses onto {getattr(line, 'gate', 'the gate')} ({_measurements(numbers)}) · "
                      f"{line.describe()}"),
             "important": True}
            for channel, (line, numbers) in sorted(channels.items())]


def setup_rows(*, wiring, settings: list, reports: list, voltage_steps: dict | None = None,
               device_limits: dict | None = None) -> list[dict]:
    """
    The setup to check before starting, one row per connector: {"label", "text", "important"} (important: worth a
    second look; bold in the panel). If a measurement uses the MFLI, every MFLI connector, used or not, by its name
    on the MFLI's panel (with the code's name for an auxout):
      - an output: what it carries, its divider, and its steps and limits, each where it applies (at the device for
        a bias, at the output for a gate). A divider given where it isn't applied is shown as such;
      - an input: which measurements read it (the Signal Input: the preamp's gain).
    Then each AWG channel a measurement plays a pulse on. settings, reports: one per measurement. voltage_steps,
    device_limits: as in my_setup/device.py (None: the steps or limits aren't shown).
    """
    uses = [report.sweep.uses_mfli() for report in reports]
    rows = []
    if any(uses):
        rows += [_output_row(output, wiring, voltage_steps, device_limits) for output in OUTPUT_NAMES]
        rows += _input_rows(wiring, settings, uses)
    return rows + _awg_rows(reports)


def setup_text(rows: list[dict]) -> list[str]:
    """setup_rows as console lines, the labels in a column."""
    width = max((len(row["label"]) for row in rows), default=0)
    return [f"    {row['label']:{width}s}  {row['text']}" for row in rows]


def confirmation_text(*, wiring, magnet, names: list[str], settings: list, reports: list,
                      unattended: bool = False, unattended_answers: dict | None = None,
                      fridge: str | None = None, title: str = "READY TO START", extra: list | None = None,
                      voltage_steps: dict | None = None, device_limits: dict | None = None) -> str:
    """fridge: one line about the Proteox (connected, its temperature; or why not), or None to leave it out.
    title, extra: for  python main.py --check  (engine/check.py): its own title, and lines about the wiring (shown
    after it). The setup (one row per connector: setup_rows, with the steps and limits in voltage_steps and
    device_limits) and the lock-in's settings only appear if a measurement uses the MFLI."""
    uses_magnet = any("mips" in report.instruments for report in reports)
    used = [report.sweep.uses_mfli() for report in reports] if len(reports) == len(names) else None
    uses_mfli = any(used) if used is not None else True
    lines = ["", "=" * 30 + f" {title} " + "=" * 30]
    if uses_mfli:
        first = settings[0].values if settings else {}
        setup = ", ".join(f"{name} {first[name]!r}" for name in SETUP if name in first)
        rows = setup_rows(wiring=wiring, settings=settings, reports=reports, voltage_steps=voltage_steps,
                          device_limits=device_limits)
        lines += ["  Setup, one row per connector (check it before starting):", *setup_text(rows), *(extra or []),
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
