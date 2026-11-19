# Transport measurements in the dilution fridge

QCoDeS scripts for electrical transport measurements (SETs, quantum dots) with a Zurich Instruments MFLI
lock-in, a Mercury iPS magnet supply and a Tektronix AWG5204 for gate pulses. QMUL, 2026.

You write what to measure in one file, `scripts/main.py`, as a queue of short descriptions. One engine runs
them, checking everything before any instrument moves and returning the instruments to a safe state however
a run ends.

## Quick start

1. Open `scripts/main.py` and edit the sections at the top: DATA, WIRING, SETUP, LOCK-IN SETTINGS, PULSES
   (only if you use the AWG) and the QUEUE. Everything is set in this file; there are no start-up prompts.
2. In the conda environment `qcodes-plottr-env`, from the `scripts` folder: `python main.py`
3. Check the confirmation screen, then press Enter to start (or type `q` to quit).

`scripts/config/station_config.yaml` holds each instrument's address; it should only need changing rarely.

## Documentation

| Read this | For |
|---|---|
| [docs/running_measurements.md](docs/running_measurements.md) | What happens when you run main.py, writing the queue, lock-in settings, unattended runs, viewing the data, the other tools |
| [docs/pulses.md](docs/pulses.md) | AWG pulses on a gate: the shapes, the line to the gate, the preview, sweeping a pulse's settings |
| [docs/safety.md](docs/safety.md) | The safety rules built into every measurement, and make_safe.py |
| [docs/hardware_notes.md](docs/hardware_notes.md) | Known issues (the edited iPS driver, the AWG5204), and what has been checked on hardware |
| [docs/lab_test_plan_round2.md](docs/lab_test_plan_round2.md) | The checklist for what is still to check on the real setup |
| [docs/design.md](docs/design.md) | How the code is designed, the decisions taken, and what is planned |
| [docs/design_time_resolved.md](docs/design_time_resolved.md) | The plan for time-resolved acquisition (single-shot readout), for review |

The details of each module are in its docstring (the text at the top of each `.py` file).

## Where things are

```
scripts/
    main.py               what to measure: the only file you normally edit
    make_safe.py          every output safely to 0 V / off, e.g. before re-cabling
    preview_pulse.py      see a pulse before using it
    awg_check.py          bench check of the AWG with a scope
    main_classic.py       the original main.py, kept until the engine is trusted on hardware
    examples/             measurements to copy into the queue (all checked by the tests)
    config/               the wiring model and presets, the settings, instrument addresses
    core/                 safety (Ctrl+C, cleanup), questions, logging, metadata, instrument set-up
    engine/               the sweep engine, the pre-flight check, the confirmation screen, the queue
    measurements/         the original measurement scripts (used by main_classic.py), and
      instrument_helpers/   the MFLI outputs and readout, the magnet, the re-cabling check
    instruments/          project drivers (the AWG5204)
    pulses/               AWG pulses: shapes, the line and its compensation, playing them, the preview
    reference/            reference tables (MFLI filter settling, SR570 bandwidth)
    tests/                the tests
docs/                     the documentation above
```

## Tests

From the `scripts` folder: `python tests/run_all.py` (a few minutes; no instruments needed). Run it after
changing any code, and before taking the code to the lab. The tests use simulated instruments and check the
safety rules, every check, and that the engine does exactly what the original scripts did. One AWG test also
needs the `pyvisa-sim` package (it is skipped without it).
