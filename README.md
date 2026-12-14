# Transport measurements in the dilution fridge

QCoDeS scripts for electrical transport measurements (SETs, quantum dots) with a Zurich Instruments MFLI
lock-in, a Mercury iPS magnet supply, a Tektronix AWG5204 for gate pulses, and the Proteox dilution fridge (its
mixing chamber temperature, read and set). QMUL, 2026.

You write what to measure in one file, `scripts/main.py`, as a queue of short descriptions (the device, the
lock-in and the pulses are set in `scripts/my_setup/`). One engine runs them, checking everything before any
instrument moves and returning the instruments to a safe state however a run ends.

## Quick start

1. In `scripts/my_setup/`, set `device.py` (where the data goes, the sample, the wiring, the limits, the magnet
   and the fridge), `lockin.py` (the lock-in's settings) and `pulses.py` (only if you use the AWG). Then write
   what to measure in the QUEUE in `scripts/main.py`. Everything is set in these files; there are no start-up
   prompts.
2. In the conda environment (`qcodes-2026-12`), from the `scripts` folder:
   `python main.py`
3. Check the confirmation screen, then press Enter to start (or type `q` to quit).

To try a queue without any instrument: `python main.py --simulate` (simulated instruments, a database of its
own; [docs/running_measurements.md](docs/running_measurements.md)). To only check it: `python main.py --check`,
or keep `python panel.py` open beside your editor: it checks the queue again every time you save.

`scripts/my_setup/station_config.yaml` holds each instrument's address; it should only need changing rarely.
Setting up an environment (on a new PC, or a new one on the lab PC): [docs/lab_pc_environment.md](docs/lab_pc_environment.md)
and `requirements.txt`.

## Documentation

| Read this | For |
|---|---|
| [docs/running_measurements.md](docs/running_measurements.md) | What happens when you run main.py, writing the queue, what is acquired (higher harmonics too), measurements against time, more outputs by name (e.g. a heater), the fridge, lock-in settings, unattended runs, viewing the data, the other tools |
| [docs/pulses.md](docs/pulses.md) | AWG pulses on a gate: the shapes, the line to the gate, the preview, sweeping a pulse's settings |
| [docs/safety.md](docs/safety.md) | The safety rules built into every measurement, and make_safe.py |
| [docs/hardware_notes.md](docs/hardware_notes.md) | Known issues (the edited iPS driver, the AWG5204, the Proteox), and what has been checked on hardware |
| [docs/lab_pc_environment.md](docs/lab_pc_environment.md) | What to install, building a new environment and copying it to the (offline) lab PC, the iPS driver edits, setting up decs_visa for the Proteox |
| [docs/roadmap.md](docs/roadmap.md) | What is still to do: lab checks, what is next, plans by goal, housekeeping |
| [docs/design.md](docs/design.md) | How the code is designed, and the decisions taken |
| [docs/design_controls.md](docs/design_controls.md) | Controls declared in one place: the plan, its stages (1 to 4 built: the safe order by kind, lock-in settings as axes, more outputs by name) and the decisions |
| [docs/design_acquisitions.md](docs/design_acquisitions.md) | Choosing what is measured (`acquire=`, higher harmonics), time as an axis, events (built), and what comes next |
| [docs/design_proteox.md](docs/design_proteox.md) | The fridge's temperature in measurements and as a control (built), and as a condition (planned) |
| [docs/design_time_resolved.md](docs/design_time_resolved.md) | Plan: time-resolved acquisition (single-shot readout) |

The details of each module are in its docstring (the text at the top of each `.py` file). The lab checklists
(`docs/lab_test_plan_round*.md`) are working notes, kept on the laptop and the lab PC but not in the repository;
what they found is in [docs/hardware_notes.md](docs/hardware_notes.md), and what is still open in the roadmap.

## Where things are

Run everything from the `scripts` folder. What you use, by how often:

```
scripts/
  --- every day
    main.py               what to measure: the queue (run this file)
    my_setup/             your settings, kept when a new copy of the code arrives:
                          device.py (data, sample, wiring, limits, magnet, fridge), lockin.py, pulses.py,
                          station_config.yaml (this PC's instrument addresses: rarely changed)
    examples/             measurements to copy into the queue (all checked by the tests)
    panel.py              the control panel (a window: the queue checked on every save, what a run is doing, its log)
    lab_start.bat         the lab PC's working set with one double-click (VS Code, the panel, the viewers, DECS, LabOne)
    make_safe.py          every output safely to 0 V / off, e.g. before re-cabling
    preview_pulse.py      see a pulse before using it
  --- now and then:  python tools/<name>.py
    tools/note.py              add a note to a run after it was taken (also in the panel)
    tools/stop_after.py        stop the queue once its running measurement has ended, from another console (also in the panel)
    tools/lab_status.py        what to know before starting work (lab_start.bat prints it)
    tools/proteox_check.py     check the connection to the Proteox (read-only)
    tools/proteox_set_check.py try setting the mixing chamber once, by hand
    tools/awg_check.py         bench check of the AWG with a scope
    tools/stream_check.py      bench check of streaming from the MFLI (no outputs touched; before streaming is built)
  --- the code itself (no need to open these to measure)
    config/               the wiring model and presets, the settings
    core/                 safety (Ctrl+C, cleanup), questions, logging, metadata, instrument set-up, the fridge
    engine/               the sweep engine, the controls and their safe order, what is acquired, the pre-flight
                          check, the confirmation screen, the queue
    gui/                  the control panel's window (Qt) and what it shows
    instruments/          each instrument: project drivers (the AWG5204, the Proteox), and how the engine uses
                          them (the MFLI outputs and readout, the re-cabling check, the magnet, the fridge's
                          temperature control)
    pulses/               AWG pulses: shapes, the line and its compensation, playing them, the preview
    reference/            reference tables (MFLI filter settling, SR570 bandwidth)
    simulated/            simulated instruments, for the tests and python main.py --simulate
    tests/                the tests
docs/                     the documentation above
```

## Tests

From the `scripts` folder: `python tests/run_all.py` (about 10 minutes; no instruments needed). Run it after
changing any code, and before taking the code to the lab. The tests use simulated instruments and check the
safety rules, every check, and that the engine does exactly what the original scripts did (recorded before
they were removed: `tests/recordings/`). One AWG test also
needs the `pyvisa-sim` package (it is skipped without it), and one pulse test `scipy` (both in
`requirements.txt`).

## Licence

MIT (`LICENSE`).
