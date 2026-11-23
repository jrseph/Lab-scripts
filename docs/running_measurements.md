# Running measurements

## What happens when you run main.py

1. **Everything written in main.py is checked before any instrument is connected:** the wiring, every
   lock-in setting, and every value each measurement will visit (bias within the output range, gate values
   and end values within `device_limits`, fields within the magnet limit, pulses within the AWG's range...).
   All problems are listed at once, and nothing runs until they are fixed. Warnings are shown but don't
   stop anything: a filter that won't have settled; the sinc filter on for a DC measurement or above
   100 Hz; AC coupling on the signal input for a DC measurement; a sigout range barely used (under 10 %)
   when a smaller one would hold the signal; a lock-in frequency within 2 Hz of a 50 Hz mains harmonic; a
   time constant shorter than one period of the lock-in frequency without the sinc filter; the signal input
   at 50 Ω (it loads a current preamp). A lock-in measurement with an excitation of 0 is refused.
2. **Only the instruments the queue needs are connected.**
3. **The re-cabling check:** if the WIRING differs from the one last confirmed on this PC (or there is no
   record yet), the outputs involved are brought safely to 0 V (bias first) before you touch any cable.
4. **If the magnet is used:** its settings are applied and the switch heater is checked (read only).
5. **The confirmation screen:** the wiring, the setup, a table of each measurement's lock-in settings
   (changes marked with `*`, and how far the filter settles), each pulse in one line, the number of points
   and estimated duration of each, and the total. Durations count the waits and ramps; talking to the
   instruments adds a little per point.
6. **The queue runs**, one measurement after another. Before each, its lock-in settings are applied (the
   bias is at 0 V and off between measurements). A summary at the end lists what completed (with the
   dataset run ids), what stopped and why, and what was skipped.

The console shows a few lines per measurement, each starting with the time. Every run also writes a full
log file (every step, and each measurement's metadata) into a folder next to the database,
`<database name>_logs`. Files older than `keep_logs_days` (main.py) are deleted; `show_debug = True` puts
the full detail on screen too.

## Writing the queue

Each measurement is a short description:

```python
Sweep(name="gate_trace",
      axes=[Axis(control="V_g", values=lin(2.8, 2.9, 2001))],   # what is swept
      hold={"V_sd": 5e-6},                                       # what is held during the sweep
      end={"V_g": 2.8})                                          # where the gate is left afterwards
```

**Controls and units**

| Control | Meaning |
|---|---|
| `V_sd` | source-drain bias, in volts **at the device** (the divider is applied for you) |
| `V_g` | gate voltage, in volts at the gate's auxout |
| `field_z` | magnetic field (z), in tesla: only as the **outer** axis of a two-axis sweep |
| `pulse.<setting>` | a setting of the measurement's pulse, e.g. `pulse.high` (see [pulses.md](pulses.md)) |

Which MFLI outputs are `V_sd` and `V_g` comes from the WIRING section.

**Options**

| Option | Meaning |
|---|---|
| two axes | `axes=[outer, inner]`, e.g. a charge stability diagram: for each gate value, sweep the bias |
| `plot_x="V_g"` | which control plottr shows on the x axis (two axes; default: the inner one) |
| `hysteretic=True` | on an axis: sweep there and back |
| `zigzag=True` | on the inner axis: every other line backwards (faster; hysteresis shows as stripes) |
| `pause`, `first_wait` | on the field axis: seconds to wait after every field step / after the first ramp |
| `pulse="square"` | play a pulse from `pulses` on the gate during this measurement (see [pulses.md](pulses.md)) |

The bias always ends at 0 V with its output off; `end` must say where the gate (and the field) are left.
Examples of every kind of measurement, to copy into the queue, are in `scripts/examples/`:

| File | Examples |
|---|---|
| `basic_sweeps.py` | IV sweeps (also there and back), gate traces, a DC current measurement |
| `maps.py` | charge stability (also zigzag), a current map then a dI/dV map, a loop over excitation amplitudes |
| `magnet.py` | gate traces and IV sweeps against field |
| `pulses.py` | a pulse in a measurement: the peak split (calibrating the line), a pulsed IV and map, sweeping a pulse's height or frequency |

The tests check that every example passes the pre-flight check with main.py's settings, so they are valid as
written.

## Lock-in settings per measurement

| Written in the Sweep | Settings used |
|---|---|
| (nothing) | the same as the measurement before |
| `lockin="dIdV"` | the starting settings (`lockin`) + the `"dIdV"` preset |
| `lockin={"amplitude": 50e-6}` | the measurement before, with just this changed |
| `lockin={"preset": "dIdV", "amplitude": a}` | the starting settings + the preset + this change |

Changes carry forward. A loop in the queue gives one measurement (and one dataset) per value:

```python
*[Sweep(name=f"dIdV_map_{a * 1e6:g}uV", ..., lockin={"preset": "dIdV", "amplitude": a})
  for a in (10e-6, 20e-6, 50e-6)]
```

Any lock-in setting can be changed per measurement, except `float_inputs` (set once, in `lockin`).

On the MFLI, frequency 0 means DC: the lock-in then acts like a low-pass filtered sourcemeter and the current
is read directly (it appears in demod Y). With a non-zero frequency, R gives the RMS of the response, which is
converted to a differential conductance using the excitation amplitude at the device.

## Unattended runs (e.g. overnight)

Set `unattended = True` in main.py. Once the queue has started, no question waits for the keyboard: each gets
its **safe** answer, which stops the queue, and this is logged. While setting up, **you** can choose other
answers in advance with `unattended_answers`, e.g. `{"gate_outside_limits": "r"}` (ramp a gate that is outside
its limits to the nearest limit, only ever with the bias at 0). They are checked before anything starts and
shown on the confirmation screen; the code never picks them itself. The start-up questions (re-cabling,
switch heater, the confirmation screen) are still asked at the keyboard, before the queue starts.

For overnight runs, set the PC's power plan so it never sleeps, and make sure Windows won't restart for
updates.

## Viewing the data

Open plottr-inspectr, load the database (`database_path` in main.py) and set a refresh interval above 0 s
for live plotting. Each dataset's metadata (every setting, the wiring, sweep ranges, pulses,
`extra_metadata`...) is shown in plottr-inspectr. It can also be seen with an SQLite browser (each metadata
key is a column of the `runs` table, so it can be used for filtering) or loaded in Python with
`dataset.metadata`.

## Other tools (run from the scripts folder)

| Command | What it does |
|---|---|
| `python make_safe.py` | every MFLI output safely to 0 V and the AWG outputs off (bias first, then the AWG, then the gates), e.g. before re-cabling. See [safety.md](safety.md) |
| `python preview_pulse.py square` | see a pulse from main.py before using it (offline). See [pulses.md](pulses.md) |
| `python awg_check.py` | bench check of the AWG with a scope (levels and upload times); **not** on the fridge |
| `python proteox_check.py` | check the connection to the Proteox (read-only): reads the mixing chamber temperature through decs_visa. Setting it up: [lab_pc_environment.md](lab_pc_environment.md) |
| `python main_classic.py` | the **original** main.py (start-up prompts, `config/last_config.yaml`, the scripts in `measurements/`), kept as a fallback until the engine has been checked on hardware |
