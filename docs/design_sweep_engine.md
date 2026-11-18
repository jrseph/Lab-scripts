# Design: one sweep engine, many measurements

Status: DRAFT for review (2026-11-16). Nothing here is built yet.

## The idea

Today each measurement is its own script of 100-170 lines, and every script repeats the same
safety steps. The plan is to split that in two:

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

### 3. Sequence: the AWG pulses

A named pulse pattern built with broadbean. Levels are in volts **at the device**, times in
seconds. Its parameters appear as pulse controls, so "sweep the pulse length" is an ordinary sweep.

Shifting the gate's DC level by the waveform's average (step 1 below) is a setting, OFF by default:
the waveform is played as written unless asked. Beyond the instruments' own limits, the engine warns
rather than refuses (e.g. a non-zero AWG offset, or the step when an output is switched): the user
decides. The AWG itself is `instruments/awg5204.py`; all its voltages are into 50 ohm.

The sample rate is set per sequence. An edge can't be shorter than about one sample, so the
rate is chosen from the rise time needed; the engine reports the edge time and waveform size.

Before upload the engine:

1. shifts the gate's DC level by the pattern's average (the bias tee removes it);
2. applies the line compensation (block 4);
3. checks the result fits the AWG's range, and the gate limit covers DC plus pulse peak;
4. can plot what the gate is expected to see.

A marker with a lead time triggers the acquisition when one is time-resolved.

### 4. Line description: what is between the AWG and the gate

One entry per AWG channel in the WIRING section of `main.py`:

```python
awg_lines = {
    1: {"gate": "backgate", "attenuation_dB": 13, "tee_tau": 1.1e-3},
}
```

The core knows three things about a line: its attenuation, that the gate is an open end, and
the bias tee's time constant. From these it compensates the sag of the tee (`pulses/lines.py`).

`attenuation_dB` is the value measured into 50 ohm (e.g. with a scope). The gate is an open
circuit, where the voltage is twice that, so the line has an `open_end` setting (default on).

**Measured transfer functions are deliberately NOT part of the core.** Measuring a line, and
any correction beyond the tee, is done in a separate script or add-on. Such an add-on changes
the waveform before upload; the core does not need to know about it.

## What a description looks like

Sketches, not final syntax:

```python
iv = Sweep(
    name="IV_sweep",
    axes=[Axis("V_sd", lin(-2e-3, 2e-3, 201))],
    hold={"V_g": 0.35},
    acquire=LockinPoint(),
    end={"V_g": 0.0},
)

pulsed_current = Sweep(
    name="current_vs_pulse_height",
    sequence=SquarePulse(gate="backgate", low=0.0, high=5e-3, t_low=50e-6, t_high=50e-6),
    axes=[Axis("V_g", lin(0.2, 0.4, 101)),            # outer
          Axis("pulse.high", lin(0, 10e-3, 21))],     # inner; costly, so the engine warns
    hold={"V_sd": 100e-6},
    acquire=LockinPoint(),
    end={"V_g": 0.0},
)
```

## What the engine does, in order

1. Builds the controls and acquisitions from the wiring and the description.
2. Checks **everything** before anything moves: every value against its limits, the sequence
   against the AWG range, the acquisition settings. Problems are reported together.
3. Prints a summary: axes, number of points, estimated duration.
4. Brings the instrument to the start in the safe order (gates outside the biases).
5. Runs the loops. After each set it waits the settle time, then arms and acquires.
6. Saves results in batches every fraction of a second, so plottr shows them as they arrive.
7. Writes the metadata, including the description itself, so any run can be repeated exactly.
8. Cleans up in the safe order, whether the run finished, failed or was stopped with Ctrl+C.

All current rules carry over unchanged: a second Ctrl+C during cleanup is ignored, any error
stops the whole run, and a failed cleanup stops the run.

## How this leads to a GUI

Four choices now make a GUI a thin layer later rather than a rewrite:

1. **Descriptions are typed data.** They are pydantic models, like the existing config. Every
   field has a type, a unit, limits and a help text, so a form can be generated from the model.
   The same model saves to and loads from a file, which gives presets.
2. **One check, used by both.** "Check without running" (step 2 above) returns a list of
   problems and the summary. The console prints it; a GUI would show it beside the form.
3. **The engine never talks to the user directly.** No `input()` or `print()` inside it.
   Progress ("point 40 of 201", "ramping gate", "cleaning up") is sent as events. Questions
   ("gate is outside its limits: ramp, fix by hand or abort?") go through one "ask the user"
   interface. The console version uses the keyboard; a GUI version shows a dialog. (Done for
   questions: `core/ask.py`. Every question has an id, its options and a safe answer; unattended,
   it gets an answer set in advance or its safe one, which stops the run.)
4. **Stopping is one path.** A GUI Stop button triggers the same route as Ctrl+C, so the
   cleanup is identical.

The overnight **queue** comes from the same choices: it is a list of descriptions run in order.
plottr is built on Qt, so Qt is the natural toolkit; that decision can wait.

## Where the code goes

```
scripts/engine/        controls, acquisitions, descriptions, the engine, the user interface layer
scripts/pulses/        sequences, line descriptions, bias-tee compensation
scripts/tests/         tests that need no instruments (run with plain Python)
scripts/measurements/  the current scripts, kept until each port is checked on hardware
```

## Build order

1. Bias-tee compensation, tested against a simulated tee. No hardware needed. (Done.)
2. Engine, with the lock-in acquisition and a fake time-trace acquisition. Port the gate trace
   and prove it sends identical commands and saves identical data.
3. Port the other measurements one at a time, each proven identical.
4. AWG sequences as controls; first pulsed measurement (time-averaged current against gate pulses).
5. Named roles for more outputs (second bias, side gate, second MFLI); virtual gates.
6. Queue. GUI later.

## Decisions (agreed 2026-11-16)

1. **Where descriptions are written.** In `main.py`, as Python, as now. Files (YAML presets)
   are added when the queue arrives.
2. **2D maps: direction of the inner sweep.** The same direction by default (as now). The
   inner axis also has a zigzag option: alternate the direction on every pass, which is faster
   but shows hysteresis as stripes.
3. **2D maps: which control is on the x axis in plottr.** A setting per measurement (`plot_x`),
   because the older scripts differ. Default: the inner axis.
4. **dond.** The engine uses QCoDeS's `Measurement` directly, as the current scripts do,
   rather than `dond`. The dond trial stays as it is until it has been tried on hardware.
