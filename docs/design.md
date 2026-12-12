# Design: one sweep engine, many measurements

Status (2026-12-01): written as a plan on 2026-11-16, and now built: the engine with the lock-in acquisition,
the magnet (swept or held), the queue, the pre-flight check and confirmation screen, AWG pulses (a pulse per
measurement, and its settings as controls), what is acquired (`acquire=`), time as an axis with events, and the
fridge (its temperature read, and set as a control). All checked on hardware except where
[hardware_notes.md](hardware_notes.md) says otherwise. The plans for each part:

| Plan | What |
|---|---|
| [design_acquisitions.md](design_acquisitions.md) | what is measured (`acquire=`), time as an axis, events: built |
| [design_proteox.md](design_proteox.md) | the fridge: its temperature in the metadata, as a measured quantity and as a control (built); as a condition (planned) |
| [design_time_resolved.md](design_time_resolved.md) | single-shot readout: triggered time traces (planned) |

What is still to do, including more named outputs, virtual gates and the control panel (GUI):
[roadmap.md](roadmap.md).

## The idea

Before the engine, each measurement was its own script of 100-170 lines, and every script repeated the same
safety steps. The design splits that in two:

- a **description** of the measurement: what is swept, what is held, what is recorded;
- one **engine** that runs any description safely.

A new measurement is then a description of 10-20 lines. A safety rule lives in one place.

## The four building blocks

### 1. Control: anything that can be set

A QCoDeS Parameter plus the facts the engine needs to move it safely.

| Fact | Example |
|---|---|
| Limits and unit | gate: -6 to 6 V |
| How it ramps | steps of 50 mV, 50 ms pause |
| Where it parks afterwards | bias: 0 V; gate: the end value |
| Safety class | see below |
| Costly to set? | a pulse length: yes, the AWG waveform is rebuilt and uploaded |

Safety classes:

- **bias**: its output is switched on and off only at 0 V. Always ends at 0 V, switched off.
- **gate**: belongs to one or more named biases and is 'outside' them: it goes to its first value
  before they are switched on, and to its end value after they are back at 0 and off. During the
  sweep itself it steps normally, with the bias on.
- **slow**: magnet or temperature. Ramp can be interrupted; Ctrl+C means "hold".
- **free**: no ordering rule, e.g. lock-in frequency.
- **pulse**: a parameter of an AWG sequence (level, duration).

A control can also be a **combination** of other controls. That is how virtual gates will work:
one control moves the backgate and corrects the side gate by a fixed fraction.

Existing code that becomes controls: `V_sd`, `V_g` (from `MFLIOutputs`) and the field parameter.

### 2. Acquisition: anything that returns data

Three steps: **prepare** (once per run), **arm**, **acquire**. Before the run it declares what
it returns: names, units and axes. That lets the engine set up the dataset in advance.

| Acquisition | Returns per point |
|---|---|
| Lock-in point (today's `MFLIReadout`) | X, Y, R, phase, I or dI/dV: one number each |
| Time trace (MFLI aux input) | voltage against time, for N shots |
| VNA trace (later) | S-parameter against frequency |

Each has a save mode: **raw** (default) or **reduced** (averages, histograms).

### 3. Pulses: what the AWG plays on a gate (built: `scripts/pulses/`)

- **Shapes** (`shapes.py`), named in `pulses` in `my_setup/pulses.py`: `TwoLevel`, `ThreeLevel` (empty / load /
  read), `Levels` (named flat steps and ramps), `Samples` (an array, a file or a broadbean element),
  `OnAWG` (a waveform already on the AWG) and `FGen` (its function generator). Levels are volts **at the
  gate, on top of its DC value V_g**; times in seconds. Sampled at the AWG's fixed 2.5 GSa/s (it can't be
  changed on this AWG); every step's duration is rounded to whole samples (0.4 ns) and shown as played.
- **Markers**: high during a named step, with an optional lead, for triggering a time-resolved acquisition.
- **The DC shift** (`dc_shift` on the shape, OFF by default): the bias tee removes the waveform's
  average, so the pulse arrives centred on V_g. With the shift on, the auxout is moved by the average and
  the gate sees the levels as written.
- **What the AWG plays** (`for_awg.py`): the pulse compensated for the tee and the line's gain, repeated to
  the AWG's 2400-sample minimum, at the smallest channel amplitude that holds it. Everything is checked at
  once: the AWG's range and sample rate, the compensation cap, the AWG's resolution against the pulse, and
  the gate limits with the pulse on, including a margin for the moments its output is switched.
- **Playing it** (`player.py`, used by the engine): see "What the engine does" below.
- **The preview** (`preview_pulse.py`): what the gate should see, what the AWG plays, one edge through
  the cable, and the chain explained with the numbers (`--set high=8e-3` for one value of a sweep).
- **Settings as controls** (`settings.py`, `swept.py`): `Axis(control="pulse.high", ...)`; every value is
  worked out and checked first, and replaced while the pulse plays (decisions below).

Beyond the instruments' own limits, the engine warns rather than refuses: the user decides. The AWG
itself is `instruments/awg5204.py`; all its voltages are into 50 ohm.

### 4. Line description: what is between the AWG and the gate

One entry per AWG channel in the WIRING section of `my_setup/device.py`:

```python
awg_lines = {
    1: {"gate": "V_g", "tee_tau": 1.1e-3, "cable": {"attenuation_dB": 13}},
}
```

The line is cable × open end × bias tee (`pulses/lines.py`):

- **cable**, measured into 50 ohm: a flat attenuation; or that plus a one-pole roll-off (`f_3dB`); or
  measured Bode files (gain against frequency). The measured phase isn't used (it can't be followed above
  ~100 MHz); every cable gets the minimum phase of its gain, which keeps the prediction causal.
- **open end**: the gate is an open circuit, where the voltage is twice that into 50 ohm (`open_end`).
- **bias tee**: its time constant `tee_tau` (QBoard: 1.1 ms).

**Only the tee and the overall gain are compensated.** The cable's shape (edge rounding and ringing on a
nanosecond scale) is predicted, for the preview, but not corrected. Correcting the cable, if it is ever
needed, would be an add-on that changes the waveform before upload.

## What a description looks like

As built (more examples in `scripts/examples/`):

```python
iv = Sweep(
    name="IV_sweep",
    axes=[Axis(control="V_sd", values=lin(-2e-3, 2e-3, 201))],
    hold={"V_g": 0.35},
    end={"V_g": 0.0},
)

iv_pulsed = Sweep(
    name="IV_pulsed",
    axes=[Axis(control="V_sd", values=lin(-2e-3, 2e-3, 201))],
    hold={"V_g": 0.35},
    end={"V_g": 0.0},
    pulse="square",          # from my_setup/pulses.py; played only during this measurement
)

split_vs_height = Sweep(
    name="split_vs_height",
    axes=[Axis(control="pulse.high", values=lin(0, 10e-3, 11)),     # outer: a setting of the pulse
          Axis(control="V_g", values=lin(2.30, 2.40, 401))],        # inner
    hold={"V_sd": 50e-6},
    end={"V_g": 2.30},
    pulse="square",
    plot_x="V_g",
)
```

Built since: a choice of what is acquired (`acquire=[Demod(), Temperature("T_mc")]`, default the lock-in point
as before), and time as an axis (`Axis(control="time", every=1.0, duration=1800)`), with events. The design:
[design_acquisitions.md](design_acquisitions.md).

## What the engine does, in order

1. Builds the controls and acquisitions from the wiring and the description.
2. Checks **everything** before anything moves: every value against its limits, the sequence
   against the AWG range, the acquisition settings. Problems are reported together.
3. Prints a summary: axes, number of points, estimated duration.
4. Brings the instrument to the start in the safe order (gates outside the biases; a pulse in between:
   its AWG output is switched only while the bias is at 0 V and off, and the gate moves to its end value
   only once that output is known to be off).
5. Runs the loops. After each set it waits the settle time, then arms and acquires.
6. Saves results in batches every fraction of a second, so plottr shows them as they arrive.
7. Writes the metadata: the instrument settings, the axes, the held and end values, the wiring, the pulse.
   (Saving the description itself as one JSON was considered and dropped, 2026-12-01: the metadata already
   records the run, and the data holds every value reached.)
8. Cleans up in the safe order, whether the run finished, failed or was stopped with Ctrl+C.

All current rules carry over unchanged: a second Ctrl+C during cleanup is ignored, any error
stops the whole run, and a failed cleanup stops the run. (Since 2026-11-23, an unattended queue goes on with
the next measurement after one stops, if it left everything safe: engine/queue.py.)

## How this leads to a GUI

Agreed 2026-12-01: a **control panel, not a builder**. The user should feel like a scientist, not a customer:
measurements stay written in code (`main.py` and `my_setup/`), which users read and change for their
research, and the panel shows and runs them. Its rules:

1. **The code is the only place a setting is written.** The panel never stores or edits settings; it shows
   where each one is written, to open in an editor.
2. **It mostly reads.** Its only controls: start (opening `python main.py` in a console of its own, as if typed
   there), stop (the same path as Ctrl+C), stop after this measurement, make safe, answering the engine's
   questions, and a note added to a finished run (saved with its data, as `python tools/note.py` does); each one
   logged, or (a note) kept with its time.
3. **A separate program**: a Qt window with plain, native widgets (no animations, nothing decorative;
   explanations under hover). Closing it, or a crash in it, never affects a run.
4. **It never talks to the instruments itself.** It shows what the engine last read, with the time (DECS
   answers about once per 5 s, to one client at a time). No conflicts of control: one program at a time uses
   the instruments (the run lock, [safety.md](safety.md)).
5. **Nothing only in the GUI.** Everything it does can be done from the console too.

Three windows at most: VS Code (the files, and its terminal as the console where `python main.py` runs),
the panel, and plottr-inspectr (the saved data, live). The panel's tabs (agreed 2026-12-02):

| Tab | Shows | Needs a run? |
|---|---|---|
| Plan | the queue as written in the files, checked on every save: the confirmation table, warnings, durations and finish time, the wiring, where each measurement leaves its controls. During a run, a banner: NOT what is running. (A timeline of every control was considered and dropped, 2026-12-03: it showed nothing the table doesn't, once "ends at" was added) | no |
| Pulses | each pulse as the gate sees it, on every save | no |
| Run | what the running queue is doing: each measurement's state (with the error if it stopped) and progress, the controls held, the values last SAVED at a point (set and read) with when, the last message, a question waiting in the console; or another program using the instruments, or a run that ended without finishing | yes |
| Log | the run's log lines | yes |

The panel follows the parts of a description, not particular instruments (2026-12-03): the Plan table's columns
are what each measurement sweeps, holds, acquires, what plays during it (a pulse), where it leaves its controls,
its points and duration; each instrument's settings come as a group of columns written by the instrument's side
(engine/check.py's check_data: "groups", e.g. the lock-in's from config/settings.panel_group), and the setup to
check as lines ("setup", e.g. the MFLI's wiring), both only for the instruments the queue uses. So a queue
without the lock-in (a VNA, a Keithley, the fridge alone) shows no lock-in columns, and a new instrument needs no
panel code: only its group and setup lines. The confirmation screen does the same (the wiring and the lock-in's
table only when the MFLI is used).

A Live tab (fast views of unsaved data) comes later. The panel asks for the run's status at most twice a
second; the engine never waits for it, so a fast measurement is never slowed by drawing. The steps are in
[roadmap.md](roadmap.md).

Four choices already made keep the panel a thin layer rather than a rewrite:

1. **Descriptions are checked data.** Settings are pydantic models and each measurement a `Sweep`, so the
   panel can show them exactly as the engine will use them.
2. **One check, used by both.** "Check without running" (step 2 above) returns a list of
   problems and the summary. The console prints it; a GUI would show it beside the form.
3. **The engine never talks to the user directly.** No `input()` or `print()` inside it.
   Progress ("point 40 of 201", "ramping gate", "cleaning up") is sent as events. Questions
   ("gate is outside its limits: ramp, fix by hand or abort?") go through one "ask the user"
   interface. The console version uses the keyboard; a GUI version shows a dialog. (Done for
   questions: `core/ask.py`. Every question has an id, its options and a safe answer; unattended,
   it gets an answer set in advance or its safe one, which stops that measurement.)
4. **Stopping is one path.** A GUI Stop button triggers the same route as Ctrl+C, so the
   cleanup is identical.

The overnight **queue** comes from the same choices: it is a list of descriptions run in order.

## Where the code goes

```
scripts/main.py        the queue; scripts/my_setup/: the settings (device.py, lockin.py, pulses.py)
scripts/engine/        controls, acquisitions, descriptions, the engine, the user interface layer, run.py
                       (what python main.py does: no values)
scripts/instruments/   project drivers: the AWG5204, the Proteox
scripts/pulses/        pulse shapes, the line and its compensation, what the AWG plays, playing it, the preview
scripts/simulated/     simulated instruments, for the tests and python main.py --simulate (simulated/lab.py)
scripts/tests/         tests that need no instruments (run with plain Python)
scripts/measurements/  instrument_helpers/: the MFLI outputs and readout, the magnet, the fridge's temperature
                       control, the re-cabling check (the
                       original scripts that were here were removed on 2026-11-23, once the engine had been
                       checked on hardware; tests/recordings/ keeps what they did, for the comparison test)
```

## Build order

1. Bias-tee compensation, tested against a simulated tee. No hardware needed. (Done.)
2. Engine, with the lock-in acquisition. Port the gate trace and prove it sends identical commands
   and saves identical data. (Done; checked on hardware, November 2026.)
3. Port the other measurements one at a time, each proven identical. (Done; checked on hardware, including
   the magnet.)
4. AWG pulses: shapes, the line and its compensation, the preview, a pulse played during a measurement,
   and its settings as controls. (Done; checked on the bench, round 2. The device checks are part E of the
   lab test plan.)
5. Queue. (Done.)
6. The Proteox connection (`instruments/proteox.py`). (Done; reading and setting tried on the fridge, round 3.)
7. Acquisitions and the time axis (design_acquisitions.md); then the fridge in measurements
   (design_proteox.md) and time-resolved traces (design_time_resolved.md). (Acquisitions, the time axis with
   events, and the fridge's temperature read and set: done, round 3. Time traces: to do.)
8. Named roles for more outputs (second bias, side gate, second MFLI); virtual gates. First, controls declared in
   one place: [design_controls.md](design_controls.md) (agreed 2026-12-04; stages 1 to 4 done by 2026-12-10: the
   declarations, the safe order by kind, lock-in settings as axes, more outputs by name).
9. The settings out of `main.py` into `my_setup/`, and what running it does into `engine/run.py`. (Done,
   2026-12-02.) Then the steps towards the control panel: [roadmap.md](roadmap.md).

## Decisions (agreed 2026-11-16)

1. **Where descriptions are written.** In Python: the queue in `main.py`, the settings in `my_setup/` (split
   out of `main.py` on 2026-12-02). No YAML presets: the code stays the one place things are written.
2. **2D maps: direction of the inner sweep.** The same direction by default (as now). The
   inner axis also has a zigzag option: alternate the direction on every pass, which is faster
   but shows hysteresis as stripes.
3. **2D maps: which control is on the x axis in plottr.** A setting per measurement (`plot_x`),
   because the older scripts differ. Default: the inner axis.
4. **dond.** The engine uses QCoDeS's `Measurement` directly, as the original scripts did,
   rather than `dond`. (A dond trial of the charge stability map was removed with the original scripts.)
   dond's loop has no place for the safety order, the clean-up path, the first-point settling, zigzag and
   hysteresis, pulses, the fridge's waits or events, so the engine is in effect a specialised dond. Like dond,
   it gives QCoDeS each measurement's shape (`Measurement.set_shapes`, since 2026-12-02).

## Decisions on pulses (agreed 2026-11-19)

1. **Order.** A pulse is switched on after the gate reaches its first value and before the bias is
   on; off after the bias is off and before the gate goes to its end value.
2. **Pulses don't carry over.** Each measurement names its own pulse; one without has the AWG output
   off. (Unlike lock-in settings, which do carry over: a forgotten pulse can't stay on.)
3. **V_g in the data is the value written.** With the DC shift on, the auxout is at V_g + shift; the
   shift is in the metadata.
4. **Waveforms on the AWG:** one entry per pulse name (`lab_<name>`), with an older copy deleted before
   loading, so the list doesn't fill up.
5. **make_safe.py also switches the AWG outputs off**: after the bias outputs, before the gates (last,
   if the outputs' roles aren't known).
6. **10 τ wait** after switching the AWG output on, before the bias goes on.
7. **The measured cable** is used to predict what the gate sees, not to correct it; its phase is the
   minimum phase of its gain.

## Decisions on pulse settings as controls (agreed 2026-11-19)

1. **Names** are the ones written in the pulse: `pulse.high`, `pulse.read.level`, `pulse.<step>.duration`,
   `pulse.frequency`... (`pulses/settings.py`). In the data and metadata: `pulse_high`, `pulse_read_level`.
2. **Pulse changes with the bias on**: the step is counted in the gate limits (the switching margins of
   the old and new pulses together). Switching the AWG output itself still happens only with the bias off.
3. **Upload each value as it is reached**, alternating between two names so the one playing is never
   touched. Replacing a waveform stops the AWG (`WLISt:WAVeform:DELete`, per its manual): agreed 2026-11-20
   that a stop between values is fine, as long as it is running during acquisition. So after each change it
   is started again if needed, then the usual 10 τ wait. If a change switches the channel's output off, the
   run stops (the output only switches with the bias off). Uploading every value first was ruled out:
   sweeps can have thousands of values.
4. **One channel amplitude for the whole sweep**: the largest any value needs.
5. **With the DC shift on, the auxout follows each pulse's average**; the shift is saved at every point.
