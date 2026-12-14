# Design: acquisitions, and time as an axis

Status (2026-11-23): **build steps 1 to 3 are built**, with events (`scripts/engine/acquire.py`,
`scripts/engine/sweep.py`, `scripts/core/fridge.py`; tested offline: `tests/test_acquisitions.py`, and the
default is still identical to the original scripts: `tests/test_engine_matches_old_scripts.py`). Tried in the
lab in round 3 (2026-11-30, part R of lab_test_plan_round3.md, kept locally). How to use it:
[running_measurements.md](running_measurements.md).
Where the build differs from the plan below, it says so ("Built:"). This completes block 2 of
[design.md](design.md) ("Acquisition: anything that returns data"), planned from the start. The time-resolved
plan ([design_time_resolved.md](design_time_resolved.md)) and the Proteox plan ([design_proteox.md](design_proteox.md))
both build on it.

## Where things stand

- **Controls** (what is set) are looked up by name: `V_sd`, `V_g`, `field_z`, `pulse.<setting>`.
- **What is measured is fixed.** `run_sweep` always makes one `MFLIReadout` (demodulator 0: I or dI/dV, X, Y,
  R, phase), waits its settling time after every set, and saves it at every point. The measured field on
  field sweeps is a second, separate special case.
- That was deliberate: when the engine was written, the acquisition interface was to be added when a second
  acquisition needed it. The Proteox's temperature and the time-resolved traces are that second one.

## What you would write

A measurement lists what it acquires. **Leaving `acquire` out means `[Demod()]`: today's data, exactly.**

```python
# Today, unchanged: the lock-in point, by default
Sweep(name="gate_trace", axes=[Axis(control="V_g", values=lin(2.8, 2.9, 2001))],
      hold={"V_sd": 5e-6}, end={"V_g": 2.8})

# The lock-in and the mixing chamber temperature at every point
Sweep(name="gate_trace", axes=[Axis(control="V_g", values=lin(2.8, 2.9, 2001))],
      hold={"V_sd": 5e-6}, end={"V_g": 2.8},
      acquire=[Demod(), Temperature("T_mc")])

# Heating dynamics: the temperature once a second for 30 minutes, nothing on the device
Sweep(name="heating", axes=[Axis(control="time", every=1.0, duration=1800)],
      acquire=[Temperature("T_mc")])

# The current at a fixed gate, against time (e.g. noise, or drift)
Sweep(name="current_vs_time", axes=[Axis(control="time", every=0.5, duration=600)],
      hold={"V_g": 2.85, "V_sd": 50e-6}, end={"V_g": 2.85}, lockin="current")

# A gate trace every 10 minutes for 5 hours: time as the OUTER axis
Sweep(name="gate_trace_vs_time",
      axes=[Axis(control="time", every=600, duration=5 * 3600),
            Axis(control="V_g", values=lin(2.8, 2.9, 501))],
      hold={"V_sd": 5e-6}, end={"V_g": 2.8}, acquire=[Demod(), Temperature("T_mc")])
```

`acquire_always = [Temperature("T_mc")]` in main.py adds acquisitions to every measurement (on top of its own,
or of the default).

The lock-in's settings stay where they are (`lockin`, the presets, `lockin=` per measurement, carried forward):
`Demod()` uses them. So nothing about writing a lock-in measurement changes.

## The acquisitions

| Acquisition | What it saves at each point | Instrument | When |
|---|---|---|---|
| `Demod()` | `I` or `dIdV`, `demod_X`, `demod_Y`, `demod_R`, `demod_phase` (today's columns) | MFLI | first: the default, identical to today |
| `Temperature("T_mc")` | `T_mc` (K), and `T_mc_time` (s): when that reading was taken, from the start of the measurement | Proteox | with the Proteox (read in the background: a new reading about every 5 s, DECS's pace) |
| `Temperature("T_still")`, `"T_cp"`, `"T_pt2"`, `"T_pt1"` | the other stages, as `T_mc` | Proteox | built 2026-12-12: read in the background only during a measurement that acquires them, in turn with `T_mc` |
| `Stream(...)` | a trace streamed at every point (subscribe and `poll()`), against its own time axis | MFLI | built 2026-12-12 against the simulated MFLI; [design_time_resolved.md](design_time_resolved.md), "Continuous streaming" |
| `TimeTraces(...)` | a trace per shot, against its own time axis | MFLI | [design_time_resolved.md](design_time_resolved.md) |
| `Demod(1, harmonic=2)` | `demod1_X`, `demod1_Y`, `demod1_R`, `demod1_phase`: demodulator 1 (2, 3) at a harmonic, raw | MFLI | built 2026-12-10 (build step 6) |
| later: `AuxIn(1)`, a VNA trace, a Keithley | | | each a new class; the engine doesn't change |

Each is a small pydantic model (like `Sweep` and the pulse shapes), so it is checked as soon as it is written,
saved in the metadata, and a GUI can make a form from it later.

Built: `Demod()`, `Demod(n, harmonic=k)` (n = 1 to 3) and `Temperature(...)` for each stage. `T_mc_time` is on the time
axis's clock (the same zero as the `time` column), so `time - T_mc_time` is the reading's age.

## The interface

Every acquisition has the same few parts. The engine only ever uses these:

| Part | When | What it does |
|---|---|---|
| `check(setup)` | the pre-flight check, offline | its problems (e.g. a missing preamp sensitivity) and warnings, all at once |
| `instruments` | the pre-flight check | what must be connected (`{"mfli"}`, `{"proteox"}`) |
| `settle_s(first_of_line)` | the pre-flight check and the run | how long to wait after a control changes, before reading. `Demod`: time constant × settle (4× at the start of a line), exactly as now. `Temperature`: 0 |
| `seconds_per_point(setup)` | the pre-flight check | its own time per point beyond the settling (`TimeTraces`: shots × period) |
| `parameters()` | before the run | what it saves: names, units, labels; arrays with their own axis (QCoDeS `ParameterWithSetpoints`, which plottr shows) |
| `prepare(station)` | once, as the measurement starts | e.g. `Demod` makes today's `MFLIReadout`; `Temperature` makes sure the background reader runs |
| `arm()` | before each point | `TimeTraces`: wait for the trigger. The others: nothing |
| `read()` | each point | its values |
| `metadata()` | once | e.g. the lock-in's mode and settling, the DECS version |
| `finish()` | always, in the cleanup | e.g. disarm. Never moves an output |

**At each point** the engine sets the controls as now, waits the longest `settle_s` of the measurement's
acquisitions, arms each, then reads each **in the order written**, and saves one row. With `Demod` first,
its demodulator sample is taken at the same moment as today.

Built, more simply: each acquisition has `instruments`, `describe()` and `start(...)`, which returns its reading
object for that measurement, with `settle_s`, `parameters`, `read()`, `metadata()` and `end_metadata()` (e.g.
`T_mc_missing`). Since 2026-12-12 also `trace(config)` and `seconds_per_point(config)`, for an acquisition that
saves a trace (an array) at every point: the pre-flight check gives the data size and the time, and refuses a
trace too big for its SQLite row (design_time_resolved.md, "The longest trace"); the engine saves each trace as one
array per point (QCoDeS `ParameterWithSetpoints`, its time axis the same at every point, so the data grids). The
checks stay in the pre-flight check (`engine/preflight.py`), as for the controls. `arm()` and
`finish()` come with `TimeTraces`, the first acquisition that needs them.

**Rules that keep it safe:**
- **An acquisition only reads.** It may arm a trigger or configure its own readout, never move an output. So the
  safe order of gate, pulse and bias (safety.md) is untouched by anything here.
- **What a failed reading does is the acquisition's own rule, fixed and documented:**
  - `Demod`: an error stops the measurement, as now (the cleanup runs, the queue stops);
  - `Temperature`: the point is saved with `NaN` (QCoDeS stores it, plottr leaves a gap), counted in the
    metadata (`T_mc_missing`), and the run goes on.
- **The default `[Demod()]` must give identical commands and data.** The tests that prove the engine
  matches the original scripts (`test_engine_matches_old_scripts.py`, `test_switching_rules.py`, the pulse
  tests) must pass unchanged. That is the acceptance test for step 1 below.

**The measured field** (`Field_measured`, saved once per field step) is a read-back of the field control, not
an acquisition. It stays as it is; it would move into the field control if the controls get one interface too
(design_proteox.md, "How this fits the engine").

## Time as an axis

`Axis(control="time", every=1.0, duration=1800)`: a point every `every` seconds, for `duration` seconds (or
`points=N` instead of `duration`). Setting it means waiting until that moment.

Built: `every` and `duration` only (one way to write it); the points are at 0, `every`, ... up to `duration`.

- **What is saved as the axis is the real elapsed time** at each reading (s, from the start of that axis), not
  the planned one, so a late point is plotted where it really happened. The clock time of the start is in the
  metadata (`time_axis_started`). The planned spacing is in the metadata too (`time_every`).
- **No settling wait** along the time axis: nothing changes between its points. The lock-in's settling still
  applies after anything else changes (e.g. at the start, or after the outer axis steps).
- **If a point takes longer than `every`**, the next comes as soon as possible: no burst of catch-up points.
  How many points were late is in the metadata.
- **Warnings** (you decide): `every` shorter than the lock-in's settling (time constant × settle), since the
  points are then not independent; `every` shorter than the Temperature's 1 s readings, which repeat the same
  value.
- **Inner or outer.** Inner: a trace against time at each value of the outer axis (e.g. the noise at each gate
  voltage). Outer: an inner sweep repeated every `every` seconds (e.g. a gate trace every 10 minutes); if a line
  takes longer than `every`, the next starts straight away.
- **Not with** `hysteretic` or `zigzag` (time only goes one way), and not as a pulse setting.
- **The duration is exact** in the pre-flight estimate (`duration`, or `every` × points), plus the line times
  for an outer time axis.
- **Indirect time** (your streamed aux-input data at a known rate) is the acquisition's own axis inside each
  point (`TimeTraces`), not this axis. The two combine: time traces at every point of a time axis.

### Measurements that don't touch the device

Today every measurement must say what `V_sd` and `V_g` do, because the engine always brings up the bias and
gate in the safe order. A temperature-only measurement (the heating example above) touches neither, and needs no
MFLI at all. With the interface, the rule becomes: **only the outputs a measurement uses are brought up, and only
the instruments its controls and acquisitions need are connected.** One that uses no MFLI output and acquires
nothing from the MFLI leaves the bias and gate exactly as they are (it doesn't even connect to the MFLI).

## What changes in the pre-flight check and the confirmation screen

- Each measurement's acquisitions are listed with their instruments, problems and warnings, like the pulse now.
- The duration counts the longest settling per point, each acquisition's own time per point, and the time axes.
- "Instruments needed" is the union of every control's and acquisition's instruments, as now.

## The Proteox in this picture

- The **fridge temperature in the metadata of every run** is not an acquisition: at the start of each run, if
  the Proteox is connected, its latest reading is added (`fridge_T_mc_start`), and nothing happens if it isn't.
- `Temperature("T_mc")` reads from the background reader in `instruments/proteox.py` (built, read-only, tested:
  one reading a second, reconnecting by itself). A measurement never waits for DECS.
- If a measurement acquires the temperature and the Proteox can't be connected when it starts: a question,
  "fridge_unavailable": go on without it (NaN) or stop. Its safe answer stops; unattended, you can choose "go on"
  in advance in `unattended_answers`, as for the other questions.

  Built: the Proteox is connected once, at the start of the queue (one background reader for all of it), so the
  question is asked then, at the keyboard, with the other start-up questions. If the connection drops later, the
  reader reconnects by itself; meanwhile the temperature is NaN. The metadata (`fridge_T_mc_start`,
  `decs_version`) needs the Proteox connected: a measurement acquiring the temperature, or
  `read_fridge = True` in my_setup/device.py (off by default until `tools/proteox_check.py` has been run on the
  fridge, because decs_visa holds control of DECS while connected).
- The temperature condition (wait for base, pause on a spike) and `T_mc` as a control are in
  [design_proteox.md](design_proteox.md).

## Build steps

1. **The interface, with `Demod` as the only acquisition.** `acquire=` on `Sweep` (default
   `[Demod()]`), `acquire_always` in main.py. Proven identical: every existing test passes unchanged. **Built.**
2. **The time axis**, and measurements that use no MFLI output (the bias and gate left as they are, the MFLI not
   connected). **Built**, with events (decision 2 below).
3. **`Temperature`**, the Proteox connected when a measurement needs it, and the fridge temperature in every
   run's metadata (attempted, never required). **Built.**
4. **The temperature condition** (design_proteox.md). To do.
5. **`TimeTraces`** (design_time_resolved.md), after its bench measurements on the MFLI. To do.
6. **Higher harmonics on demodulators 1 to 3** (asked 2026-12-10: a larger excitation, and the 2nd, 3rd and 4th
   harmonics to recover the signal's shape afterwards). The input is the same for all (sigin or currin, as
   demodulator 0's), and the data is raw.
   - **Step 1, reading them. Built 2026-12-10.**
     - `Demod(n, harmonic=k)`; `Demod()` is unchanged, as demodulator 0, with dI/dV.
     - `engine/acquire.py`'s `HarmonicReading` sets demodulator n up as it starts: demodulator 0's input,
       oscillator 0 (set, not assumed), the same filter, then enabled. Nothing else is sent: not the sigout's enable
       or amplitude for that demodulator, which would add an excitation.
     - A lock-in time constant or order axis reaches every demodulator read; the amplitude divides only
       demodulator 0's dI/dV.
     - Refused: a demodulator read twice, `Demod(0, harmonic=...)` (that is `lockin.harmonic`), and harmonics in
       a DC measurement (by the pre-flight and the run).
     - The metadata has `demod<n>_harmonic` and `demod<n>_phaseshift`, plus `demod0_phaseshift`, read and not set.
       The phase shifts aren't set (the user, 2026-12-10): X and Y are both saved, so the analysis can rotate them.
     - A warning, not a refusal, when a demodulator (demodulator 0 too) would be above the MFLI's 500 kHz
       (harmonic x frequency, at every frequency of an axis). `MFLI_MAX_FREQUENCY` in `engine/preflight.py`; the
       warning says that 5 MHz is fine with the MF-5M option.
     - Tests: `tests/test_harmonics.py`, and test_simulate's `test_harmonics_run_simulated`.
   - **Step 2, the mains at each harmonic. Built 2026-12-10.** A demodulator at a harmonic above 1 that is within
     2 Hz of a harmonic of the 50 Hz mains gets a warning (e.g. 137 Hz is clear of the mains, but its 4th harmonic,
     548 Hz, is 2 Hz from 550 Hz). The warning gives the nearest frequency at which the lock-in frequency and every
     harmonic read are clear (136 Hz there), and on a frequency axis it says where it applies. The lock-in
     frequency's own warning is unchanged.
   - **Step 3, the example and the lab check. Written 2026-12-10.** `examples/harmonics.py` has three
     measurements: `harmonic_1_check` (the lab check: `Demod(1, harmonic=1)` should match demodulator 0's X and Y
     within noise, which shows the input, oscillator and filter are copied on the real MFLI), an IV with the 2nd
     to 4th harmonics, and the same against temperature. The lab check is in the roadmap.

## Proposed for later (not yet agreed)

- **More than two axes**: e.g. a dI/dV map at several excitation amplitudes as ONE dataset (today: a loop in the
  queue, one dataset per amplitude, which stays possible). The engine keeps its own loops rather than QCoDeS's
  dond: the safe order, the settling at the start of each line, the checks before each move and the cleanup need
  them. (~~Lock-in settings as controls~~: built 2026-12-07 as axes, `lockin.amplitude`, `lockin.frequency`,
  `lockin.time_constant`, `lockin.order`, `lockin.settle`: design_controls.md, stage 3.)
- **Queue steps that aren't measurements:** `Wait(minutes=30)`, `Set(field_z=0.5)` (ramp, hold, then go on),
  `Pause("change the preamp gain")` (attended runs only).
- ~~**A one-off reading:**~~ a `Sweep` with no axes reads every acquisition once (e.g. the fridge's state).
  Built 2026-12-04 (`axes=[]`; examples/against_time.py).
- Later still, if wanted: tracking (recentre the inner window on a Coulomb peak at each outer step) and adaptive
  sweeps.

## Decisions (2026-11-23)

1. **An open-ended time axis** (until stopped): not now.
2. **Events at given times along a time axis: needed.** The first use: heating the chip locally (Joule heating),
   to see the heating on-chip before the mixing chamber thermometer registers it. So "the bias to 50 uV at
   t = 30 s" on the device, and later a Proteox heater step (`P_mc`). A sketch:

   ```python
   Sweep(name="joule_heating", axes=[Axis(control="time", every=0.2, duration=600)],
         hold={"V_g": 2.85, "V_sd": 0.0}, end={"V_g": 2.85},
         events=[At(30.0, set={"V_sd": 50e-6}), At(300.0, set={"V_sd": 0.0})],
         acquire=[Demod(), Temperature("T_mc")])
   ```

   An event changes a control by the usual rules (the bias by its ramp steps, with its output already on at
   0 V; checked against the limits before anything moves). The control's value is saved at every point, so the
   step is in the data, and each event's actual start and end times go in the metadata.

   Built as sketched: `V_sd` and `V_g`, with time as the only axis; the control must be in `hold`; an event due
   at the time of a point happens just before that point is read. `P_mc` (and `T_mc`) exist as controls since
   2026-11-26 (held, or as an axis: design_proteox.md); as events, not yet: once setting has worked on the fridge.
3. **`T_mc_time`**: only on a time axis (where a reading's own time matters next to the point's); otherwise left
   out.
4. **Names:** say that it is demodulator data, since the lock-in also has aux inputs, scopes and so on:
   `Demod()` (demodulator 0, today's reading; `Demod(1)` for another), with `AuxIn(...)`, `Scope(...)` for the
   others later.
