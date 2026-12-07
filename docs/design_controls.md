# Design: controls declared in one place

**Agreed 2026-12-04** (the decisions are at the end); stages 1 and 2 done 2026-12-04 (stage 2's short lab check
still to do); stage 3 agreed 2026-12-05 (its plan is below). It builds on [design.md](design.md): block 1, "Control: anything that can be
set" (a QCoDeS parameter plus the facts the engine needs to move it safely, and the safety classes), and build
step 8 (named roles for more outputs; virtual gates). Nothing here changes how queues are written today.

## Why

The engine knows seven kinds of control: `V_sd`, `V_g`, `field_z`, `T_mc`, `P_mc`, `time` and the pulse's
settings (`pulse.<setting>`). Before stages 1 and 2, each was written into the code by name, about 270 times in 18
files (most in `engine/sweep.py` and `engine/preflight.py`), and the safe order (the field, the fridge, the gate,
the pulse, the bias, then back) was written out step by step for exactly these, in two places.

A new control (an SET sensor's bias and side gate, a Keithley, a second MFLI, a virtual gate, a lock-in setting
swept as an axis) would mean editing the engine in many places, the safety-critical order included. The goal: one
declaration per control, which the engine, the checks, the pre-flight's durations, the metadata, `make_safe.py`
and the panel all read. Adding a control then means adding its declaration (and, for a new kind of instrument,
the code that moves it), not editing the engine.

## Controls and the wiring

They answer different questions:

| | The wiring (`my_setup/device.py`) | A control's declaration (the code) |
|---|---|---|
| Answers | WHERE each output is connected: which MFLI output is `V_sd`, which is `V_g`, the dividers | WHAT kind of thing it is, and HOW the engine must treat it |
| E.g. for `V_g` | "auxout 0, no divider" | "a gate: moves in steps, stays within its limits, reaches its first value before any bias is switched on, parks only once every bias is off; saved as `V_g`, in volts" |
| Written by | you, when you re-cable | the code, once per kind of control |
| Covers | the MFLI's outputs | every control: also the field, `T_mc`, `P_mc`, time, the pulse's settings |

Today the right-hand column exists only implicitly: the engine "knows" what `V_g` and `V_sd` are by name, and the
wiring can only put the three fixed roles (`V_sd`, `V_ac`, `V_g`) on different outputs, not add a new one. After
this change you still only edit `my_setup/device.py`: a new output gets a name you choose and says what kind it is
(e.g. "`V_cs`: a bias on aux1, divider 1000"; "`V_sg`: a gate on aux2"), and the engine treats it correctly because
"bias" and "gate" are declared kinds. You never write the code side.

## What a control declares

| Fact | `V_g` today | `field_z` today |
|---|---|---|
| Its name in the queue | `V_g` | `field_z` |
| In the data: column, label, unit; in dataset names | `V_g`, gate voltage, V; `V_g` | `Field`, field, T; `B` |
| The instrument it needs | the MFLI | the iPS |
| Its safety class (below) | gate | slow |
| Where it may be used | an axis, held, events; `end` required | the outer (or only) axis, or held; `end` required |
| How it moves | ramped in steps (`gate_increment`, `gate_pause`) | ramped at the magnet's rate, then waits for HOLD |
| Its limits | `device_limits["V_g"]` (and the output's range) | `magnet_setup`'s maximum, never above the rated field |
| Where it is left | its end value, however the measurement ends | its end value only if it completes; otherwise held |
| Its time, for the pre-flight check | steps x pause | change / rate, plus the settling pause |
| What it adds to the metadata | `V_g_end`, the limits, the ramp steps | `field_z_end`, `field_at_start`, ... |

## Safety classes, and the order

The classes from design.md: **bias**, **gate**, **slow** (the magnet, the fridge), **free** (no ordering rule,
e.g. a lock-in frequency or a VNA's power), **pulse** (a setting of the AWG's pulse); and **time** (an axis only:
nothing is set). The order, by class:

- **Start:** the slow ones (the field first, then the fridge: decided 2026-11-30) -> every gate to its first
  value -> the pulse on (then 10 tau) -> every bias output on at 0 V, then to its first value.
- **End:** (if the measurement didn't complete: the magnet told to HOLD first) -> every bias to 0 V and off -> the
  pulse off -> every gate to its end value -> (if it completed) the fridge to its end value -> the field to its end
  value.

With one gate and one bias, this is exactly today's order. With several: **every gate is outside every bias** (all
gates move before any bias is switched on, and park only once every bias is at 0 and off). This is only about the
moments outputs are switched on and off: DURING a measurement any gate steps or sweeps with the biases on, as every
gate trace and map does today (so tuning a side gate is unaffected). Still open, for when the sensor comes: whether
a bias (e.g. the sensor's) should ever stay on BETWEEN measurements; today every measurement ends with its bias at 0
and off.

## Where the declarations live

- **`engine/controls.py`**: the declarations of today's controls (stage 1): for each, its names, unit, kind,
  instrument, and where it may be written (an axis, held, an event; whether `end` must say where it is left).
- **`engine/safe_order.py`**: the safe order at the start and the end, by kind (stage 2): `START`, `start()` and
  `end_steps()`. Each user of the order (`run_sweep`, the queue's cleanup after a lost connection, the pre-flight's
  estimate) says how each of ITS controls gets to its first value and is left; the module puts them in order. How
  an instrument actually moves (a ramp in steps, the magnet's ramp and HOLD) stays in its own code
  (`measurements/instrument_helpers/`).
- **Which outputs exist comes from the setup, as now:** the wiring in `my_setup/device.py` (each role to an MFLI
  output, with its divider), the magnet, the fridge, the AWG's lines. A new output (a second bias, a side gate, a
  Keithley channel) is declared there too, under a name you choose, so the queue's names stay yours.

## What doesn't change

- **Every queue written today:** the same names, meaning, data and metadata.
- **The order of every instrument command,** at every stage, proven by the existing tests: the recordings of the
  original scripts (`tests/test_engine_matches_old_scripts.py`), the switching rules on the simulated MFLI
  (`simulated/mfli.check_rules`), the cleanup and stop tests, and the safe order of combined cases (the field, the
  fridge and a pulse together; completed, Ctrl+C, an error, the queue's cleanup after a lost connection), recorded
  before stage 2 (`tests/test_safe_order.py`).
- **The panel:** it already reads names from the data (it needs nothing new).

## Stages (each a reviewed commit, proven identical before the next)

1. **The declarations of today's controls** in `engine/controls.py`. The engine's tables (`CONTROLS`, `UNITS`,
   `SHORT`, `ALWAYS_NEEDED`, `EVENT_CONTROLS`...) and the description's rules (what may be swept, held, needs an
   `end`) read from them. No behaviour change. **Done 2026-12-04:** the description's checks
   (`engine/sweep.py`'s `Sweep`), dataset names, `end_text`, the metadata's names and the check's text
   (`engine/check.py`) read the declarations; the same queues give the same commands, data and metadata (the
   tests, including the recordings of the original scripts). A few refusal messages now name the control as it is
   written (e.g. "first_wait is for the field_z axis"). Still by name: `run_sweep`'s start and cleanup, the
   queue's cleanup after a lost connection and the pre-flight's durations (stage 2); `make_safe.py` (stage 4).
2. **The order by class:** the start and the cleanup in `run_sweep`, and the pre-flight's durations, walk the
   controls by class instead of naming `V_g`, `V_sd`, `field_z`... The cleanup's order is built in one place, also
   used by the queue when it connects again to make things safe after a lost connection (`engine/queue.py`). The
   AWG's output (the pulse on and off) is a fixed step between the gates and the biases, not a control. Still only
   today's controls; identical commands (recorded first, for the combined cases the tests didn't cover). Then a
   short lab check (a gate trace, an IV, a map, a field sweep, a temperature step), compared with before.
   **Done 2026-12-04** (the lab check still to do: roadmap): `engine/safe_order.py` (above); `run_sweep`'s start and
   cleanup, the queue's cleanup after a lost connection and the pre-flight's estimate use it. A control of a kind
   with no place in the order is refused before anything moves (never in the middle of a cleanup). The same
   commands, waits and messages in every recorded case; the recording was made again once, for one deliberate
   wording fix ("keeps the 1 point measured", was "1 points"). Still fixed: WHICH controls there are (the MFLI's
   bias and gate, the field, the fridge), each given its moves by name in `run_sweep`; making them from the
   wiring's outputs is stage 4, with `make_safe.py`.
3. **Lock-in settings as swept controls** (decision 3): `lockin.amplitude`, `lockin.frequency`... in the free
   class, each value checked first, the settling wait after each change. **Agreed 2026-12-05; plan below.**
4. **More outputs, by name:** e.g. a sensor's bias and side gate from the wiring. The checks (two biases, the
   limits of each output), `make_safe.py` (from the classes: biases first, then the pulse, then the gates), new
   tests with two gates and two biases on the simulated MFLI.
5. **Later, each on its own:** a Keithley as a bias or a gate; virtual gates (a control that moves several others,
   design.md).

## Stage 3: lock-in settings as swept controls (agreed 2026-12-05)

What you would write: a lock-in setting as an axis, by its name in `lockin` (my_setup/lockin.py) with `lockin.` in
front, like the pulse's settings:

```python
Sweep(name="dIdV_vs_amplitude",
      axes=[Axis(control="lockin.amplitude", values=[10e-6, 20e-6, 50e-6, 100e-6]),   # V peak at the device
            Axis(control="V_sd", values=lin(-1e-3, 1e-3, 201))],
      hold={"V_g": 0.5}, end={"V_g": 0.5}, lockin="dIdV")
```

The settings that can be swept: `lockin.amplitude` (V peak at the device), `lockin.frequency` (Hz),
`lockin.time_constant` (s), `lockin.order` (1 to 8) and `lockin.settle` (the wait per point, in time constants). In
the data, the column is the name with "_" for "." (`lockin_amplitude`...).

**The rules:**

- **Kind "free":** no place in the safe order. The axis sets it between points, with the bias on. Every change is
  a step, not a ramp: a lock-in excitation is by definition a small perturbation. Nothing is left anywhere:
  switching the bias off turns the AC off, and the next measurement's settings are applied afresh.
- **The first value is the measurement's own:** the measurement's lock-in settings take the axis's first value, so
  the MFLI is set to it before anything is switched on. It is worked out in one place, which the queue, the
  pre-flight, the check and the panel all read.
- **Every value is checked before anything moves:** each is checked as a lock-in setting (as for `lockin=`). The
  limits that depend on the amplitude are worked out from the **largest** amplitude, not the first: the AC must
  fit in the sigout range, and |V_DC| + V_pk must stay within the range when the bias shares the sigout. The
  pre-flight's warnings (the mains harmonics, a time constant shorter than one period, the sinc filter, a wait
  too short for the filter to settle, a time axis faster than the settling) are given for **every** value, and every combination
  of values when two settings are swept (e.g. the shortest time constant at the lowest frequency).
- **AC only:** a measurement that sweeps either setting must be a lock-in measurement, and every value must be
  above 0. A frequency of 0 would change what is measured (I instead of dI/dV) in the middle of a dataset.
- **dI/dV uses the amplitude at each point:** the readout divides by the amplitude in force at that point, not
  the first one.
- **The wait per point follows the settings in force:** time constant x settle + 5 ms, worked out from the
  setting at that point (4x for the first point of a line, as now). Today the run and the pre-flight both use one
  wait for the whole measurement; with a time constant, order or settle axis, both work it out at each point,
  from the same function (`MFLIReadout.settling_for`), so the estimate and the run can't drift apart.
- **The time estimate:** a lock-in setting's change counts no time of its own (it is a step), only the waits that
  follow it. It gets its own case in the estimate (today a control the estimate doesn't name would be counted as a
  magnet ramp). The estimate still counts only the predictable waits: at a short time constant, reading the MFLI
  at each point (a few ms or more) can be most of the time per point, and isn't counted.
- **Not written twice:** a setting both written in the measurement's `lockin=` and swept is refused, because it
  isn't clear which one is meant. (A value carried forward from an earlier measurement is fine: the axis replaces
  it.)
- **Nothing carries forward:** the next measurement gets its settings as written; the axis's values don't carry
  forward to it.
- **Metadata:** the axis's min, max and points, as for any axis. The single values (e.g.
  `oscillator_amplitude_device`, `oscillator_amplitude_output`, `oscillator_frequency`, `filter_time_constant`,
  `settling_time_s`) are left out for a swept setting rather than recording only the first. (`config_mfli`, the
  settings as one JSON string, records them as the measurement starts: a swept setting's values are in its own
  column, at every point.) **The panel:** the
  lock-in column says e.g. "swept 10 to 100 uV"; the run's log says so too.

**Not in stage 3:**

- **Three axes** (later, agreed). A dI/dV map (V_g x V_sd) at several amplitudes as ONE dataset needs three axes,
  and the engine has two. Stage 3 gives amplitude x V_sd or amplitude x V_g; the map at several amplitudes stays a
  loop in the queue (one dataset per amplitude) until three axes are added.
- **Settings that aren't axes:** the harmonic (at the 2nd harmonic R isn't dI/dV, so the dIdV column would be
  wrong from the point it changes; both harmonics at every point would be a second demodulator, an acquisition);
  sinc (on or off); rate (each point reads one sample, so it doesn't change the data); the input and output setup
  (ranges, input, coupling, 50 ohm: how things are connected, not a condition at the device; a sigout range change
  on a live output can glitch the bias; the input changes the units).

**Tests:**

- The simulated MFLI reads the amplitude actually set on its sigout. Today it uses the settings' value, so it
  couldn't catch a dI/dV divided by the wrong amplitude.
- An amplitude sweep on a resistor gives the same dI/dV at every amplitude, and the commands come in the right
  order.
- The refusals: frequency 0, a DC measurement, a bias beyond the range at the largest amplitude, and a setting
  written twice.
- The recordings (the original scripts and the safe order) are unchanged and not made again.
- **The time estimates:** before step 2, the estimate of every example queue and test queue is recorded (every
  number); after each step, they must be identical, since a measurement with no lock-in axis has the same waits as
  today. (Before step 2, not 4: from step 2 a lock-in axis reaches the estimate, where today any control it doesn't
  name is counted as the magnet.) For a time constant axis, the estimate's settling must equal the waits a
  simulated run actually makes.

**Steps (each a commit):**

1. The names, the checks and the first value. Nothing new moves yet. **Done 2026-12-05:** `lockin.<setting>`
   declared (kind "free", `engine/controls.py`); which settings can be swept, and why the others can't, in
   `config/settings.py` (`SWEEPABLE`, `NOT_SWEPT`); `Sweep`'s checks (an axis only, not also in `lockin=`);
   `resolve_settings` checks every value, AC only, and starts the measurement at each axis's first value (read by
   the run, the pre-flight and the panel through `check_queue`). The time constant (> 0), the order (1 to 8) and
   settle (> 0) are now checked for `lockin=` too (before, e.g. an order of 9 got through). A lock-in axis is
   refused as "still being built" until its step adds it to `LOCKIN_AXES_BUILT` (`engine/sweep.py`; removed in
   step 4, when all were built).
2. Sweeping the amplitude: first the limits from the largest amplitude (a test with a bias that fits at the
   first amplitude but not the largest, seen to fail before the fix); then set between points, dI/dV per point,
   the simulator, the estimate's own case for a lock-in setting (the estimates recorded first, above), the
   metadata and the panel. **Done 2026-12-06:** `tests/test_estimates.py` records every number of the estimates of
   the 34 example measurements (fixed settings), unchanged since. `config/settings.py`'s `at_largest_amplitude`
   gives the limits, in the pre-flight and in the run; `MFLIOutputs.set_amplitude` never goes above it. The run sets
   the first amplitude before anything is switched on (the queue has already applied it), then steps it between
   points; `MFLIReadout.set_excitation` keeps dI/dV right. The tests' simulated MFLI now measures the amplitude set
   on its sigout (the `--simulate` lab already did). The estimate's last case now takes only the field (any other
   control without a case of its own stops the check, rather than being counted as the magnet).
   `tests/test_lockin_axes.py` (the limits, a run on a resistor, the guard, the estimate, the panel) and a
   simulated run through the whole queue (`tests/test_simulate.py`); one test seen to fail with the dI/dV update
   taken out.
3. Sweeping the frequency: the same, with the warnings for every frequency. **Done 2026-12-06:**
   `MFLIOutputs.set_frequency` (a lock-in measurement only, always above 0), set first before anything is switched
   on, then stepped between points; dI/dV doesn't depend on it, so the readout is unchanged. The pre-flight's
   warnings that depend on the frequency (the sinc filter, the AC coupling, the mains harmonics, a time constant
   shorter than one period) are worked out at every frequency of the axis: each kind once, saying at which
   frequencies it applies (without an axis, word for word as before; the estimates unchanged). With a time constant
   axis too, step 4 makes this every combination. With a frequency axis the measurement is a lock-in one whatever
   `lockin=` says, so the panel's lock-in columns and what the check says it acquires now follow the frequency it
   starts at (before, the settings as written; the same whenever nothing is swept). The tests' simulated MFLI has
   an oscillator (the `--simulate` lab already had). `tests/test_lockin_axes.py` (a run on a resistor, the guard,
   the warnings, a DC preset with a frequency axis) and a simulated run (`tests/test_simulate.py`); the resistor test
   seen to fail with the frequency never sent.
4. Sweeping the time constant, order and settle: the wait per point follows them, in the run and in the
   estimate. **Done 2026-12-07:**
   - **One function for the settings at a value:** `config/settings.py`'s `at_values` gives the lock-in settings
     with some changed, as a new, checked copy (the settings the queue checked are never changed). The run, the
     estimate, the run's log and the pre-flight's warnings all work out the settings at a value with it.
   - **The run:** `MFLIReadout.set_filter` sends the time constant or the order to the demodulator (settle is only
     the wait: nothing is sent) and keeps its own copy of the settings, so `settling_time` follows;
     `DemodReading.settle_s` asks it at each point, and the run asks for the wait at each point (x4 before a line's
     first). Every value of every lock-in axis is checked by the run itself before anything moves.
   - **The estimate** works out the wait at each point from the time constant and settle in force (`settling_for`,
     the run's own function). With neither swept it is the one wait as before: the 34 recorded estimates are
     unchanged. A test runs six cases and finds the estimate equal to the run's own waits: the time constant
     changed between lines, at every point, on a zigzag, before each line of a time axis; a settle axis; an order
     axis. It was seen to fail with the run keeping its first wait, and with the estimate ignoring the axis.
   - **The order doesn't change the wait** (time constant x settle): with an order axis, `settling_time_s` stays in
     the metadata as one value. A time constant, order or settle axis needs a measurement that reads the
     demodulator (`Demod()`): without one it is refused, as nothing it measures would change.
   - **The warnings** that depend on the swept settings are worked out at every value, and at every combination
     when two of the settings they depend on are swept (`engine/preflight.py`'s `_at_every_value`): each kind once,
     saying where it applies. The frequency's at every frequency; a time constant shorter than one period at every
     time constant and frequency; the settling (how far the filter has settled) at every order and settle; a time
     axis faster than the settling at every time constant and settle. With none swept, word for word as before
     (compared with the step 3 code on measurements that give every kind, and in `tests/test_lockin_axes.py`).
   - **The panel and the console** say e.g. "swept 0.003 to 0.03 s", "swept 1 to 8", "swept 1 to 20 tc (<50% to
     99%)"; the run's log gives the wait per point's range, worked out from the axes. A setting without a unit no
     longer leaves a stray space in the dataset name.
   - **Nothing carries forward on the instrument either:** the queue applies every lock-in setting before each
     measurement that uses the lock-in (`engine/queue.py`, `core/setup_mfli.py`), so an axis's last value isn't
     left in force. `tests/test_queue.py` now checks it, on what is sent (the amplitude, time constant, frequency and
     order), for steps 2 to 4; seen to fail with the settings applied only once.
   - `LOCKIN_AXES_BUILT` is removed: all five are built. The lab check (does the MFLI round a time constant?) is in
     the roadmap.

5. The docs (running_measurements.md's lock-in section, and an example). **Done 2026-12-07:** running_measurements.md
   has "Sweeping a lock-in setting" (and `lockin.<setting>` in its table of controls); `examples/lockin_axes.py`
   has an IV at several amplitudes, a gate trace at several frequencies, and how fast a measurement can go (the
   same trace at shorter time constants, or fewer time constants per point). Its four estimates are added to the
   recording (nothing else in it changed). The tests that check the examples and main.py's queue now give the
   settings check the measurements' lock-in axes, as the queue's own check does.

## Decisions (2026-12-04)

1. **Every gate is outside every bias** at the start and end of a measurement; gates step freely during it (see
   "the order" above). Whether a bias may stay on between measurements: decided when the sensor comes.
2. **Names:** new outputs are named by the user in `my_setup/device.py` (e.g. `V_cs`, `V_sg`); `V_sd` and `V_g`
   stay as they are.
3. **First after stages 1 and 2: lock-in settings as swept controls** (the free class, e.g. `lockin.amplitude`),
   which also lets a map at several excitation amplitudes be one dataset (design_acquisitions.md, "Proposed for
   later"). So stage 3 is that; the sensor's outputs come after.
4. **"Array-valued" means acquisitions** (traces), not controls: covered by the traces work (roadmap), not here.

## Decisions (2026-12-05), stage 3

5. **Three axes later**, as a stage of their own.
6. **Swept: amplitude, frequency, time constant, order and settle.** The time constant for finding how fast a
   measurement can go; frequencies are compared at a fixed time constant (the noise bandwidth depends only on the
   time constant and the order, not on the frequency), chosen for the lowest frequency.
7. **A lock-in setting changes by a step**, never a ramp: it is by definition a small perturbation.
8. **A setting written in `lockin=` and swept is refused; a swept value doesn't carry forward** to the next
   measurement.
