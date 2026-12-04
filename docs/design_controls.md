# Design: controls declared in one place

**Agreed 2026-12-04** (the decisions are at the end); stages 1 and 2 done 2026-12-04 (stage 2's short lab check
still to do), stage 3 next. It builds on [design.md](design.md): block 1, "Control: anything that can be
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
   class, each value checked first, the settling wait after each change.
4. **More outputs, by name:** e.g. a sensor's bias and side gate from the wiring. The checks (two biases, the
   limits of each output), `make_safe.py` (from the classes: biases first, then the pulse, then the gates), new
   tests with two gates and two biases on the simulated MFLI.
5. **Later, each on its own:** a Keithley as a bias or a gate; virtual gates (a control that moves several others,
   design.md).

## Decisions (2026-12-04)

1. **Every gate is outside every bias** at the start and end of a measurement; gates step freely during it (see
   "the order" above). Whether a bias may stay on between measurements: decided when the sensor comes.
2. **Names:** new outputs are named by the user in `my_setup/device.py` (e.g. `V_cs`, `V_sg`); `V_sd` and `V_g`
   stay as they are.
3. **First after stages 1 and 2: lock-in settings as swept controls** (the free class, e.g. `lockin.amplitude`),
   which also lets a map at several excitation amplitudes be one dataset (design_acquisitions.md, "Proposed for
   later"). So stage 3 is that; the sensor's outputs come after.
4. **"Array-valued" means acquisitions** (traces), not controls: covered by the traces work (roadmap), not here.
