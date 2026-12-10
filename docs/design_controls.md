# Design: controls declared in one place

**Agreed 2026-12-04** (the decisions are at the end); stages 1 and 2 done 2026-12-04 (stage 2's short lab check
still to do); stage 3 done 2026-12-07; stage 4 agreed 2026-12-07 (its plan is below; step 1 done 2026-12-07).
It builds on [design.md](design.md): block 1, "Control: anything that can be set" (a QCoDeS parameter plus the
facts the engine needs to move it safely, and the safety classes), and build step 8 (named roles for more outputs;
virtual gates). Nothing here changes how queues are written today.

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
and off. (2026-12-07: it may, when `end` says so (decision 10). At the end it still goes to 0 before the gates
park, then back up to its end value (decision 13).)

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
   class, each value checked first, the settling wait after each change. **Agreed 2026-12-05; done 2026-12-07
   (plan and notes below).**
4. **More outputs, by name:** first the thermometry heater's bias and gate, later e.g. a sensor's bias and side
   gate, all from the wiring. The checks (two biases, the limits of each output), `make_safe.py` (from the
   classes: biases first, then the pulse, then the gates), new tests with two gates and two biases on the
   simulated MFLI. **Agreed 2026-12-07; plan below.**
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

## Stage 4: more outputs, by name (agreed 2026-12-07)

What was asked for (2026-12-07): voltages named freely (`V_sd`, `V_g`, `V_a`, `V_b`...), each told which output it
comes from, with its own ramp steps, and handled by its kind. The first use is a thermometry experiment:
- **The thermometer** is on the wiring "aux_dc_add": Aux Out 1 is its bias, added onto the Signal Output; Aux Out 2
  is its gate.
- **The heater** is a nearby, already characterised transistor on Aux Out 3 (its bias) and Aux Out 4 (its gate).
  Its current goes to ground and isn't measured.
- **Events on a time axis** switch the heater on and off while the thermometer is read.

Agreed 2026-12-07: decisions 9 to 18, at the end.

What you would write in my_setup/device.py:

```python
wiring = "aux_dc_add"              # V_sd: Aux Out 1 (aux0), added onto the Signal Output; V_g: Aux Out 2 (aux1)
more_outputs = {                   # more outputs, under names you choose: each a bias or a gate, on a free auxout
    "V_h":  {"kind": "bias", "output": "aux2"},     # Aux Out 3: the heater transistor's bias
    "V_hg": {"kind": "gate", "output": "aux3"},     # Aux Out 4: its gate
}
dividers = {"sigout": 1000, "aux2": 1}             # a bias's output needs its divider, as V_sd's does (1 = none)
voltage_steps = {"gate_increment": 50e-3, "gate_pause": 50e-3, "bias_increment": 1e-3, "bias_pause": 50e-3,
                 "V_h_increment": 1.0, "V_h_pause": 0.0}   # by name (optional): the heater on and off in one step
device_limits = {"V_g": (-6.0, 6.0), "V_hg": (-2.0, 2.0), "V_h": (0.0, 50e-3), ...}
```

and in the queue (time as the only axis, like the Joule heating in `examples/against_time.py`):

```python
Sweep(name="heater_response",
      axes=[Axis(control="time", every=0.2, duration=300)],
      hold={"V_sd": 0.5e-3, "V_g": 1.2, "V_h": 0.0, "V_hg": 0.8},
      events=[At(30.0, set={"V_h": 20e-3}), At(150.0, set={"V_h": 0.0})],
      end={"V_g": 1.2, "V_hg": 0.0},
      lockin="dIdV")
```

**The wiring:**

- **`more_outputs`:** each name, its kind (`"bias"` or `"gate"`, as `V_sd` and `V_g` are) and its output.
  - The output must be a free auxout: one of `"aux0"` to `"aux3"` that `V_sd`, `V_g` and the other names don't use.
    These are DC only.
  - The Signal Output carries `V_sd`'s AC, and Aux In 1's "add" belongs to `V_sd`, so neither can be given to a name.
- **Names:** they start with `V_`, so a name can't clash with the data's other columns, and a typo in
  any other control is still refused when the `Sweep` is written (below). `V_sd`, `V_ac` and `V_g` can't be used:
  they are the wiring's roles.
- **Units, by kind:**
  - **A bias** is in volts AT THE DEVICE, like `V_sd`. Its output's divider must be given, as `V_sd`'s must (1 if
    there is none). Its steps and limits are at the device too, since a heater's power depends on the voltage at
    the device.
  - **A gate** is in volts AT ITS OUTPUT, like `V_g`, and so are its steps and limits.
  - **A divider other than 1 on a gate's output is refused:** a gate takes no divider, so it wouldn't be applied.
    Today one given for `V_g`'s output is shown in the wiring's description but never applied, which can only
    mislead.
  - **So is one anywhere else it isn't applied** (decided 2026-12-09): an unused output, or the auxout whose DC is
    added onto the Signal Output (`V_sd`'s divider is then the Signal Output's).
- **Steps:** by kind, as now (`gate_increment`, `bias_increment`...), or for an output in `more_outputs` with
  `<name>_increment` and `<name>_pause`. These are flat keys because the wiring record saves every `voltage_steps`
  value as a number. With a large increment, every change of that output is one step, e.g. a heater switched
  sharply on and off.
  - A key naming an output that isn't in the wiring is refused (e.g. a misspelt name).
  - `V_sd`'s and `V_g`'s steps stay the kind's keys for now: `V_sd_increment` and `V_g_increment` are refused
    rather than ignored.
- **Limits:** in `device_limits`, by name. A bias may have them too (today only `V_g`, the field and the fridge
  have them). Before anything moves, every value a measurement will visit, its end value included, is checked
  against them, as for `V_g`. It is also checked against the output's range: ±10 V at the output, which for a bias
  is ±10 V / divider at the device. A `V_` name that isn't in the wiring is refused.
  - **Without its own** (decision 21): a bias is held to ±0.5 V at the device, `V_sd` included; a gate to its
    auxout's ±10 V, as `V_g` is today. A bias's limits must include 0, where it is switched on and off.
- **The wiring record and the re-cabling check cover every output in the wiring.** Today they only know the three
  roles:
  - `config/wiring_state.py`'s `output_roles`, `same_cabling` and `save_record`, and `rewiring.py`'s
    `_output_signature`, only look at `V_sd`, `V_ac` and `V_g`.
  - So a named output wouldn't be noticed: moving the heater from aux2 to aux3 wouldn't count as a re-cable, and
    `make_safe.py` would call its output "unused".
  - Once they are covered, adding `V_h` on aux2 IS a re-cable of aux2. Before anything else moves, the first run
    after it makes Aux Out 3 safe (manual, 0 V) and asks you to confirm the cable. That is how the heater gets
    cabled safely.
  - A record written before stage 4 still reads, as having no named outputs.
- **Every auxout in the wiring is in manual mode** whenever the MFLI is set up for a measurement, whether that
  measurement uses it or not. LabOne starts an auxout on a demodulator's signal, which would reach
  the heater even if no measurement mentions it. Today only `V_sd`'s and `V_g`'s auxouts are switched
  (`core/setup_mfli.py`'s `apply_lockin_config`). `take_manual_control` asks first if switching would make the
  output jump.

**In a measurement:**

- **A name is used like `V_sd` or `V_g`:** swept, held or changed by events, by its kind's rules. A gate needs
  `end`; for a bias's end, see "Bias end values" below. `V_sd` and `V_g` are still needed whenever the MFLI is used,
  as now. A named output is needed only when the measurement uses it.
- **An output the measurement doesn't mention is never moved:** it stays where it is, in manual mode. Its value
  is read at the start and saved in the metadata (e.g. `V_h_at_start`), so a dataset
  records a heater that was left on.
- **The order is as now, by kind.**
  - At the start: the field and the fridge, then every gate to its first value, then the pulse, then every bias on
    at 0 V and up.
  - At the end: every bias to 0 and off, the pulse off, then every gate to its end value.
  - Within a kind, the wiring's order: `V_sd`, `V_g`, then `more_outputs` as written.
  - During the measurement every output steps freely, as `V_g` does today.
  - "Every bias" means every bias the measurement uses: its gates wait for those to be at 0. A bias it doesn't
    mention is never moved, so if one was left on, its gates move with that bias on. The queue's check warns about
    this (it knows where earlier measurements leave their biases), and so does the run, from the value it reads at
    the start.
- **Events:**
  - An event may change any bias or gate in the wiring. The changes in one event are made in the order written,
    each in that output's own steps (one step if its increment is at least the change).
  - Each output an event changes gets a column with its value at every point, as `V_sd` and `V_g` do now.
  - The estimate counts each change's steps. They are made while waiting for the next point, as now (the clock
    along a time axis doesn't stop for them), so they add time only if they go on past the last point. A ramp that
    takes longer than the time to the next point makes that point late (`time_points_late` in the metadata).
- **The names are checked by the queue's check.**
  - A `Sweep` is checked when it is written, without the wiring. It still refuses every name it doesn't know,
    except one starting with `V_`, which it takes as a name from the wiring.
  - The queue's check (`check_queue`: the panel's Plan tab, and before a run starts) then checks that name against
    the wiring, before anything moves, e.g. "V_gg isn't in the wiring (V_sd, V_g, V_h, V_hg)".
  - `run_sweep` also checks the names itself before anything moves, as it does the lock-in axes' values.
  - The code that looks controls up in the fixed `CONTROLS` today will use the declarations made from the wiring:
    the events' check, the event columns, the end checks, the pre-flight's estimate, the metadata, and the text of
    the check and the panel.
- **The gate's start check** (a gate already outside its limits is ramped back only with the bias at 0) checks
  every bias the measurement uses. Today it checks only `V_sd`'s.
- **The metadata:** for each output in the wiring: its connector, kind, divider, steps and limits. For an output
  the measurement uses, also what `V_g` gets now (the held value or the axis's range, and the end value).
  `wiring_json` includes `more_outputs`.
- **After a stop, an error or a lost connection:** as now, for every output used: every bias to 0 and off, then
  every gate to its end value. This includes the queue's cleanup after a lost connection (`engine/queue.py`).
- **`make_safe.py`:** every output in the wiring, by its kind: the biases first, then the AWG, then the gates, each
  in its own steps (from the wiring record).

**Bias end values (the user's rule, 2026-12-07; NOT BUILT: deferred 2026-12-10, decision 22):**

- `end={"V_sd": 1e-3}` is allowed: the bias is left there, on. Without it, as now: 0 V and off.
- **Switched off only at 0:**
  - The Signal Output, the only output with a switch, is switched off when its bias ends at 0.
  - With a non-zero end it stays on, in all three wirings. With "standard" and "aux_dc_add" the Signal Output
    carries `V_sd`'s DC. With "aux_dc_external" it is part of the summing network, so switching it off would change
    the DC at the device.
  - The AC is switched off in every case. Note that `apply_lockin_config` switches every AC
    excitation off before each measurement that uses the MFLI. So neither way below keeps the excitation on between
    measurements (e.g. to avoid a thermal transient on a thermometer); that would be a change of its own.
  - An auxout has no switch: it is ramped to its end value (0 by default).
- **After a stop, every bias goes to 0 and off, whatever `end` says.** The end value is only for a
  measurement that completes, as for the field and the fridge (which, after a stop, are held where they are).
- **It collides with three of today's rules:**
  - (a) **The cleanup:** every gate is parked only once every bias is at 0. `engine/safe_order.py`'s `end_steps`
    guards each gate's move with each bias's `at_zero`, so with a bias left on, the gate's park would raise in the
    middle of the cleanup.
  - (b) **The next measurement's start:** its gates move before its biases are switched on, so with a bias left on,
    a gate moves with that bias on. (Today, an output found on is carried on from where it is, with a warning.)
  - (c) **The next measurement's lock-in settings** are applied by `apply_lockin_config` before it starts. If
    `V_sd` was left on, they are applied to a live Signal Output, and a change of its range, 50 ohm or differential
    output can put a glitch on the bias (see "Not in stage 3").
- **Two ways to resolve it. (i) was chosen (2026-12-07, decision 13): there is little need for a bias to stay on
  without a break.**
  - (i) **Keep the order:**
    - At the end: every bias to 0, every gate to its end value, THEN each bias with a non-zero end back up to it.
    - The next measurement that uses that bias brings it to 0 first, before its gates move.
    - So a bias "left on" stays on until the next measurement that uses it: through the end of the queue, or
      through a field or fridge measurement. Decision 1 is unchanged for the biases a measurement uses; a bias it
      doesn't mention may still be on (see "The order" above).
  - (ii) **Carry on live** (not chosen):
    - The gates park with that bias on: each gate waits for each bias to be where it is left, not at 0.
    - The next measurement's gates move with that bias on.
    - The check warns when a measurement starts with a bias left on, and when the next measurement's lock-in
      settings change the Signal Output while it is live.
    - Decision 1 becomes "every gate is outside every bias, except a bias left on by `end`".

**The panel's Setup box: the connectors (the user's request, 2026-12-07).** The Setup box (the Plan tab, and the
console's check) lists every connector, used or not, one row each, by its official name. Each row says whether
it is an output or an input, what it carries, and its divider, steps and limits, each with where it applies (at
the device or at the output). For the wiring above:

```
MFLI Signal Output     output: V_sd's AC excitation, with V_sd's DC added from Aux In 1 · divider 1000
MFLI Aux Out 1 (aux0)  output: V_sd's DC, into Aux In 1 · steps 1 mV / 50 ms at the device
MFLI Aux Out 2 (aux1)  output: V_g · steps 50 mV / 50 ms, limits -6 to 6 V, at the output
MFLI Aux Out 3 (aux2)  output: V_h (bias) · divider 1 · one step · limits 0 to 50 mV at the device
MFLI Aux Out 4 (aux3)  output: V_hg (gate) · steps 50 mV / 50 ms, limits -2 to 2 V, at the output
MFLI Signal Input      input: the current, through the preamp at 1e-07 A/V (read by measurements 1 and 3)
MFLI Current Input     input: not read by this queue
MFLI Aux In 1          input: V_sd's DC from Aux Out 1, added onto the Signal Output
MFLI Aux In 2          input: unused
AWG channel 1          output: pulses onto V_g · bias tee 1.1 ms · 13 dB   (only when a measurement plays a pulse)
On this PC             the wiring as confirmed on ...
```

What is worth a second look is in bold, as now (e.g. the preamp's gain when the Signal Input is read). The rows fit
the Setup box as it is (a label and a text per row), so the panel's window doesn't change. What does change:
- `engine/check.py`'s `_setup`, and `CHECK_VERSION`;
- the console's confirmation screen (`engine/confirmation.py`), which prints `wiring.describe()` today, for both
  `main.py --check` and a run;
- the tests that read the Setup box's labels (`tests/test_panel.py`).

**Not in stage 4:**

- A named output on the Signal Output, on a second MFLI or on a Keithley (stage 5).
- AC on a named output: that needs a second oscillator, which the MF-MD option provides, so it can come later.
- Pulses onto another gate: the AWG lines still name `V_g`.
- Reading an output at every point. It is read only at the start, for the metadata.
- More readouts: a second demodulator, the Signal Input and Current Input at once, Aux In 2. The MF-MD option is
  installed; these are acquisitions, and come with the charge sensor.
- Virtual gates (stage 5).

**Tests:**

- **Two gates and two biases on the simulated MFLI:** the order of the commands at the start and at the end (on
  completion, Ctrl+C, an error, and the queue's cleanup after a lost connection). The switching rules
  (`simulated/mfli.check_rules`) apply to every output in the wiring, not only `V_sd`'s and `V_g`'s.
- **A heater switched by events on a time axis:** each change in one step, at its time, with its own column.
- **The refusals:**
  - an output used twice;
  - the Signal Output or "+add" given to a name;
  - a name that clashes with another;
  - a bias without its divider;
  - a divider on a gate's output;
  - a step or a limit for a name that isn't in the wiring;
  - a name not in the wiring, refused by the queue's check and by `run_sweep`.
- **The wiring record:** one written before stage 4 still reads; adding `V_h` asks to re-cable aux2, and nothing
  else.
- **`make_safe.py`:** with two gates and two biases, every bias goes to 0 first, then the AWG, then every gate.
- **The bias end values:** their own tests (way (i)).
- **Unchanged:** a queue with no named output gives the same commands, waits, data and metadata. The recordings
  (the original scripts, the safe order, the estimates) are not made again.

**Steps (each a commit):**

1. **The wiring,** in two commits:
   - **1a, the safety code:**
     - `more_outputs` is read and checked: the names, outputs, dividers, steps and limits. `main.py` passes it
       on (`run_main(more_outputs=...)`, which defaults to none, for a `main.py` written before it).
     - The wiring record and the re-cabling check cover every output.
     - `make_safe.py` goes by kind, for every output in the wiring. It shares the re-cabling check's code, so it
       comes with it: once that code knows a named gate, `make_safe.py` must already put it after the AWG.
     - Every auxout in the wiring is put in manual mode.
     - Nothing moves a named output in a measurement yet: a `Sweep` that uses one is still refused, as an unknown
       control.
     - **Done 2026-12-07:**
       - The code: `config/wiring.py` (`more_outputs`, `connector`, `check_output_settings`),
         `config/wiring_state.py` (`output_kinds`), `rewiring.py`, `make_safe.py` and `core/setup_mfli.py`.
       - An older `main.py`: the panel's check (`gui/plan_check.py`) also reads one without `more_outputs` as
         having none. The new `main.py` needs `more_outputs = {}` in `device.py`.
       - The messages about an output name it as the MFLI's panel does, with the code's name: "Aux Out 3 (aux2)".
       - Tests: `test_config.py`, `test_rewiring.py`, `test_check.py`, and a simulated run with the heater in the
         wiring (`test_simulate.py`).
   - **1b, what is shown:** the Setup box's connector rows, in the panel and the console (`CHECK_VERSION` 5).
     - **Done 2026-12-07:**
       - `engine/confirmation.py`'s `setup_rows` builds the rows once. The console's screen (`--check` and a run)
         and the panel's Setup box (`engine/check.py`'s `_setup`, which adds "On this PC") show the same.
       - The steps and limits shown are those a ramp uses (`config/wiring.py`'s `step_settings`, shared with the
         re-cabling check).
       - A divider given where it isn't applied is shown as such, and is bold (decision 12's open question; since
         2026-12-09 refused instead, below).
       - Tests: `test_panel.py` (the thermometry setup, row by row), `test_check.py` and `test_simulate.py`.
2. **The names in measurements:** declarations made from the wiring, accepted by the queue's check; the
   pre-flight's checks (limits, ranges) and estimate; the metadata; the check's and the panel's text. A
   measurement that uses one is refused by the run, as still being built. In two commits:
   - **2a, the names:** a measurement may use them, and the queue's check looks them up in the wiring.
     - **Done 2026-12-09:**
       - A measurement is written without the wiring, so any `V_` name that isn't one of `CONTROLS` is taken as
         a name from the wiring (`engine/controls.py`'s `is_wiring_name`). Its kind is `UNRESOLVED` until the
         wiring is known, and `declared(name, wiring)` gives it by its kind.
       - As it is written (`Sweep`): an axis, held, or changed by an event (`At`); used once; an end value is a
         number, and only for a name that is used. Any other unknown name is refused as before, with
         `more_outputs` in the list. `V_ac` (a role, not an output) is refused with a pointer to
         `lockin.amplitude`.
       - The queue's check (`engine/preflight.py`'s `wiring_name_problems`): the name must be in the wiring; a
         gate needs its end value, as `V_g` does; a bias can't have one, as `V_sd` can't.
       - Refused when run, before anything is connected (`engine/run.py`), and by `run_sweep` itself.
       - Tests: `test_engine_descriptions.py`, `test_check.py`, `test_acquisitions.py` and `test_simulate.py`.
   - **Between 2a and 2b, two settings refused rather than ignored** (decisions 19 and 20). **Done 2026-12-09**
     (`config/wiring.py`; tests in `test_config.py`, `test_panel.py`):
     - a divider other than 1 anywhere it isn't applied (the Setup box's "given, but not applied" is gone);
     - any key in `voltage_steps` or `device_limits` the code doesn't read, with "did you mean" for a typo, and
       `device_limits['V_sd']` (never read; since decision 21, applied instead).
   - **2b, the pre-flight:** their limits and ranges; the estimate (their steps, the start and the end, the
     events); the metadata when `more_outputs` isn't empty; where an output that isn't used is at the start. In
     three commits:
     - **The limits. Done 2026-12-09:**
       - `MFLIOutputs` builds a parameter for each output in `more_outputs`, by its kind, with its own steps and
         limits (`.named`). Nothing moves them yet. The pre-flight checks every value a name takes, a gate's end
         value too, with them (`_named_output_problems`).
       - `V_sd`'s limits (decision 21): its validator (`BiasRange`) holds it within both its output's range and
         its limits, and says which one a value is outside. `config/wiring.py`'s `limits_of` gives the limits each
         is held to. `check_output_settings` checks every bias's and gate's limits once: a bias's include 0, a
         gate's are within ±10 V.
       - A bias found on beyond its limits at the start (e.g. 0.6 V with a divider of 1) refuses the start, and the
         cleanup takes it to 0 V and off. With the Signal Output's divider of 1000 its range (about ±10 mV at the
         device) is the tighter, so nothing changes there.
       - The Setup box shows a bias's limits, "(default)" when not given.
       - Every run's metadata has `V_sd_limit_low` and `V_sd_limit_high`, as it has `V_g`'s (the user,
         2026-12-09). `test_engine_matches_old_scripts.py` allows them as added.
       - Recordings unchanged. Tests: `test_check.py`, `test_config.py`, `test_acquisitions.py`, `test_panel.py`,
         `test_simulate.py`.
     - **The estimate. Done 2026-12-09:**
       - Each output in `more_outputs` a measurement uses is ramped in its own steps (`MFLIOutputs.named_steps`:
         the steps the run will use), in output volts: for a bias, device volts x its divider, as for `V_sd`.
       - At the start, every gate (`V_g`, then the named ones in the wiring's order), then every bias; at the end,
         every bias to 0, then every gate to its end value (`safe_order.start` and `end_steps`, as the run).
       - An event's ramps, `V_sd`'s and `V_g`'s included, add time only if the events go on past the last point
         (from each event's time, or once the one before it is done). None of the examples does, so the recorded
         estimates are unchanged.
       - A named gate starts where the measurement before left it, or at 0 for the first: one a measurement
         doesn't mention isn't moved, so its value carries on (`Preflight.ends_at`).
       - Tests: `test_preflight.py`, with numbers worked out by hand on a heater wiring. Each was seen to fail with
         the named ramps not counted, with the events never going past the last point, and with a named gate
         always starting from 0.
     - **The metadata. Done 2026-12-09:** for each output in `more_outputs`, only when there are any (so the
       recordings are unchanged):
       - From the wiring: `<name>_output` (e.g. "aux2"), `<name>_kind` ("bias" or "gate") and, for a bias,
         `<name>_divider`. `wiring_json` has `more_outputs`.
       - The steps and limits it is held to, its own or its kind's (`MFLIOutputs.metadata`): `<name>_increment`,
         `<name>_pause`, `<name>_limit_low`, `<name>_limit_high`, for a bias in V at the device.
       - One the measurement doesn't mention: `<name>_at_start`, read through its parameter before anything moves
         (a bias in V at the device), so a dataset records a heater that was left on.
       - One it uses: as for `V_g`, its held value or its axis's range, and a gate's `<name>_end` (tested in step
         3).
       - Tests: `test_simulate.py`'s heater test, with the heater left on before a run that doesn't mention it: its
         `_at_start` values, and it isn't moved.
3. **Moving them,** in two pieces, so that every commit is safe to copy to the lab PC:
   - **Piece 1, the engine moves them. Done 2026-12-10.** `main.py` still refused them (`engine/run.py`), so
     only the tests reached this:
     - `run_sweep` looks each name up in the wiring itself (`wiring_name_problems`, moved to `engine/sweep.py`),
       and checks every value with the pre-flight's own check (`MFLIOutputs.check_values`), before anything moves.
     - The start and the end by kind (`Sweep.wiring_outputs`: the outputs it uses, in the wiring's order): every
       gate to its first value, then every bias from 0 V; at the end every bias to 0 V, then every gate to its end
       value, each gate only once every bias is at 0 (`mfli_leaving`'s `named`). The same after a stop, and in the
       queue's cleanup after a lost connection.
     - Events change them, each in its own steps, with a column of its value at every point.
     - At the start: a bias it uses, found away from 0 V, is ramped to 0 before any gate moves (`prepare`; the
       next measurement's rule of way (i), decision 13). `V_sd` found on is carried on, as before. Every gate it
       uses (`V_g` too) found outside its limits is moved back only with every bias it uses at 0 V. `V_g`'s
       question is word for word as before; a named gate's says its name.
     - Tests: `tests/test_more_outputs.py` (a heater's bias and gate next to `V_sd` and `V_g`: the order from every
       command, the steps, the event column and metadata, a stop, a bias that can't be brought to 0, the states
       found at the start, the estimate against the run's own waits, the refusals, the queue's cleanup after a
       lost connection). Each was seen to fail with the engine broken five ways. Recordings unchanged.
   - **Piece 2, open to the queue. Done 2026-12-10.**
     - The "still being built" refusal in `engine/run.py` removed, and `my_setup/device.py`'s note about it
       replaced by how a measurement sets them.
     - The run reads where every gate is before the confirmation (`engine/run.py`'s `gates_now`: `V_g` and each
       named gate, read only), so the estimate starts from there, not from 0.
     - A warning, from the value the run reads at the start, when a measurement moves its gates with a bias it
       doesn't use left on: it says how to bring it to 0 first (`hold={..., 'V_h': 0.0}`). It doesn't stop the
       run (a bias staying on between measurements is decision 1's open question).
     - Not done: the same warning from the queue's check, before anything runs, for a bias an earlier measurement
       leaves on. No measurement can end with a bias on before step 4, so it goes there.
     - Tests: `test_simulate.py`'s heater test runs the heating measurement (its events column, the gate's end
       value, the warning for the heater left on), and `test_more_outputs.py` reads where every gate is.
4. **Bias end values: NOT BUILT, deferred (the user, 2026-12-10, decision 22).** Every bias ends at 0, as before.
   As written: way (i), with its tests and decision 1's text, and the queue's check warning before anything runs
   when a measurement moves its gates with a bias an earlier one left on. Two questions were open for it: (1) the
   next measurement's lock-in settings are applied to a live Signal Output before its run brings `V_sd` to 0
   (proposed: bring it to 0 before applying them); (2) `V_sd` found on at the start is carried on, while a named
   bias is brought to 0 (proposed: the same rule for every bias, re-recording that case of tests/test_safe_order.py).
5. **The docs. Done 2026-12-10.** running_measurements.md ("More outputs, by name", the controls table, the end
   rule, and how a PC with an older main.py and my_setup/ adds them), `examples/heater.py` (a heater switched by
   events against time, a heater bias axis with time inside it, a gate trace with the heater off and on; with the
   setup it needs, `SETUP`, which the examples' tests use in place of my_setup/'s), and the lab check (roadmap).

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

## Decisions (2026-12-07), stage 4

9. **More outputs, in a general form.** You choose the names in my_setup/device.py; each is a bias or a gate on a
   free auxout, with its own steps. `V_sd` and `V_g` stay as they are, as the lock-in's bias and gate. The first
   use is the thermometry heater.
10. **A bias may be left at a value,** e.g. `end={"V_sd": 1e-3}`. By default it ends at 0 V and off. An output with
    a switch (the Signal Output) is switched off only when its bias ends at 0; an auxout is ramped to its end value.
    This settles decision 1's open question: a bias may stay on between measurements. At the end, every bias
    still goes to 0 before the gates park (decision 13).
11. **The panel's Setup box lists every MFLI connector by its official name:** whether it is an output or an
    input, what it carries, its divider, its steps and limits, and the preamp's gain.
12. **A divider only on the outputs that carry a bias or the excitation** ("a divider on the bias/sigout only, for
    now"). One other than 1 on a gate's output is refused: gates, their steps and their limits stay in volts at
    the output. (One given where it isn't applied otherwise, e.g. for an unused output, is shown in the Setup box;
    whether to refuse it too is to be decided: refused, decision 19.)
13. **Bias end values, way (i):** at the end, every bias goes to 0, every gate to its end value, then each bias
    with a non-zero end back up to it. The next measurement that uses that bias brings it to 0 first. After a stop,
    every bias goes to 0 and off, whatever `end` says; the AC is switched off in every case.
14. **Steps by name** are flat keys in `voltage_steps`: `<name>_increment`, `<name>_pause`, for the outputs in
    `more_outputs`. (`V_sd`'s and `V_g`'s stay the kind's keys for now.)
15. **The Setup box has one row per connector,** as the box shows its lines today.
16. **`aux0` to `aux3` stay the names in my_setup;** every display shows both, e.g. "Aux Out 3 (aux2)": the
    one-off difference is an easy mistake to make.
17. **Named outputs start with `V_`.**
18. **Every auxout in the wiring is put in manual mode** whenever the MFLI is set up ("should have been done
    earlier"). An output a measurement doesn't mention is never moved, but its value at the start is saved in
    the metadata.
19. **A divider only where it is applied** (2026-12-09, settling decision 12's open question): one other than 1 on
    an unused output, or on the auxout whose DC is added onto the Signal Output, is refused, as on a gate's output.
    One rule: a divider only on an output that carries a bias or the excitation.
20. **Every key in `voltage_steps` and `device_limits` must be one the code reads** (2026-12-09): a typo was
    silently ignored, leaving a default in place (a misspelt `V_g` limit gave the gate its auxout's full ±10 V).
    `device_limits['V_sd']` is refused too: the bias has no limit of its own, so it was never applied (though the
    Setup box showed it). (Replaced the same day by decision 21: `V_sd` has limits.)
21. **Every bias and gate has limits, a default part of the setup like the ramp steps** (the user, 2026-12-09):
    `device_limits['V_sd']`, at the device, default ±0.5 V ("a good default V_sd limit is 500 mV"), and in
    my_setup/device.py from the start. A named bias without its own has the same default; a gate without its own,
    its auxout's ±10 V, as `V_g` has had. A bias's limits must include 0. `V_sd`'s go in every run's metadata,
    as `V_g`'s do.
22. **Bias end values are deferred** (the user, 2026-12-10: "needing to leave bias on is a rare special case which
    I can deal with if it arises"). Every bias ends at 0 V; `end` for a bias is refused. Decisions 10 and 13
    describe the design for when it is needed (step 4 above).
