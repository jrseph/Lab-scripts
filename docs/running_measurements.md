# Running measurements

## Where things are set

Four files, in `scripts/`, by how often they change. There are no start-up prompts.

| File | What is in it | Change it when |
|---|---|---|
| `main.py` | the queue: what to measure, `extra_metadata` (notes, a field set by hand), unattended runs, `acquire_always` | every session |
| `my_setup/lockin.py` | the lock-in's starting settings and named presets | optimising a measurement |
| `my_setup/pulses.py` | the AWG's pulse shapes, by name | for pulsed experiments |
| `my_setup/device.py` | where the data goes, the sample's names, the wiring (dividers, preamp, AWG lines, more outputs by name), ramp steps, device limits, the magnet, the fridge | changing device, re-cabling, a new cooldown |
| `my_setup/station_config.yaml` | this PC's instrument addresses (and decs_visa's folder) | a new instrument, or an address changed |

You run `python main.py`. It imports the settings from `my_setup/` by name (the list at its top), so every
setting has exactly one place where it is written. What running it does is in `engine/run.py`, which holds no
values. So to update the code on a PC (e.g. the lab PC), copy everything except `main.py` and `my_setup/`:
that PC's settings and queue stay as they are.

## What happens when you run main.py

1. **Everything written in main.py and my_setup/ is checked before any instrument is connected:** the
   wiring, every lock-in setting, and every value each measurement will visit (bias within the output range, gate values
   and end values within `device_limits`, fields within the magnet limit, pulses within the AWG's range...).
   All problems are listed at once, and nothing runs until they are fixed. Warnings are shown but don't
   stop anything: a filter that won't have settled; the sinc filter on for a DC measurement or above
   100 Hz; AC coupling on the signal input for a DC measurement; a sigout range barely used (under 10 %)
   when a smaller one would hold the signal; a lock-in frequency within 2 Hz of a 50 Hz mains harmonic; a
   time constant shorter than one period of the lock-in frequency without the sinc filter; the signal input
   at 50 Ω (it loads a current preamp). A lock-in measurement with an excitation of 0 is refused.
2. **Only the instruments the queue needs are connected**, and only if no other program is using them (e.g.
   make_safe.py, or another queue: it says which, since when and who; [safety.md](safety.md)). The fridge (Proteox) too, if a measurement acquires
   its temperature, or if `read_fridge = True` (see [The fridge](#the-fridge-proteox) below).
3. **The re-cabling check:** if the WIRING differs from the one last confirmed on this PC (or there is no
   record yet), the outputs involved are brought safely to 0 V (bias first) before you touch any cable.
4. **If the magnet is used:** its settings are applied and the switch heater is checked (read only).
5. **The confirmation screen:** the wiring, the setup, a table of each measurement's lock-in settings
   (changes marked with `*`, and how far the filter settles), each pulse in one line, the number of points
   and estimated duration of each, and the total. Durations count only the predictable waits (lock-in
   settling, voltage and magnet ramps, pauses, the AWG, and the minimum stable time at each temperature). The
   time the fridge takes to reach each temperature isn't counted (it depends on the temperatures and the
   state of the fridge), nor is talking to the instruments, so the real time is longer; the screen says how
   many times the queue sets the fridge.
6. **The queue runs**, one measurement after another. Before each, its lock-in settings are applied (the
   bias is at 0 V and off between measurements). If a measurement stops (Ctrl+C, an error), it first returns
   everything to a safe state; then the rest of the queue is skipped, except in an unattended run (see
   [Unattended runs](#unattended-runs-eg-overnight)). A summary at the end lists what completed (with the
   dataset run ids), what stopped and why, and what was skipped.

The console shows a few lines per measurement, each starting with the time, and a progress bar while it
sweeps: with two axes, one for the outer axis and one below it for the current line of the inner axis (with
its time left). Messages during a sweep appear above the bars. The bars are redrawn in place in the Anaconda
Prompt, Windows Terminal or VS Code's terminal; a console that can't do that (e.g. Spyder's) shows each
redraw as a new line instead, which is harmless. Every run also writes a full log file (every step, and
each measurement's metadata) into a folder next to the database, `<database name>_logs`. Files older than
`keep_logs_days` (my_setup/device.py) are deleted; `show_debug = True` puts the full detail on screen too.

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
| `V_h`, ... | an output you named in my_setup/device.py (`more_outputs`): a bias in volts at the device, or a gate in volts at its auxout (see [More outputs, by name](#more-outputs-by-name)) |
| `field_z` | magnetic field (z), in tesla: held, or the **outer** axis (or the only one). It comes **first**: ramped before anything else moves, the fridge included. `end` is required; it is only applied if the run completes (otherwise the magnet is held where it is) |
| `T_mc`, `P_mc` | the mixing chamber's setpoint (K) or heater power (W): held, or the outer (or only) axis; `T_mc` also by events on a time axis (see [Setting the fridge](#setting-the-fridge)) |
| `pulse.<setting>` | a setting of the measurement's pulse, e.g. `pulse.high` (see [pulses.md](pulses.md)) |
| `lockin.<setting>` | a lock-in setting, as an axis only: `lockin.amplitude`, `lockin.frequency`, `lockin.time_constant`, `lockin.order`, `lockin.settle` (see [Sweeping a lock-in setting](#sweeping-a-lock-in-setting)) |
| `time` | time, in s: an axis only, `Axis(control="time", every=1.0, duration=600)` (see [Against time](#against-time)) |

Which MFLI outputs are `V_sd` and `V_g` comes from the WIRING section of my_setup/device.py.

**Options**

| Option | Meaning |
|---|---|
| two axes | `axes=[outer, inner]`, e.g. a charge stability diagram: for each gate value, sweep the bias |
| no axis | `axes=[]`: a one-off reading. Every acquisition once, after the usual settling, with the held controls set (and left) as usual, e.g. the fridge's state, or the lock-in at one gate and bias. One value per column |
| `plot_x="V_g"` | which control plottr shows on the x axis (two axes; default: the inner one) |
| `hysteretic=True` | on an axis: sweep there and back |
| `zigzag=True` | on the inner axis: every other line backwards (faster; hysteresis shows as stripes) |
| `pause`, `first_wait` | on the field axis: seconds to wait after every field step / after the first ramp (`pause` also on a `T_mc` or `P_mc` axis). With `T_mc` held, every field step is also followed by a wait until the temperature is stable again (a ramp heats the mixing chamber) |
| `pulse="square"` | play a pulse from `pulses` on the gate during this measurement (see [pulses.md](pulses.md)) |
| `acquire=[...]` | what is read at each point (see [What is acquired](#what-is-acquired)); left out: the lock-in, as always |
| `events=[At(30.0, set={"V_sd": 50e-6})]` | on a time axis: change a held control at a given time (see [Against time](#against-time)) |

Every bias (`V_sd`, and any in `more_outputs`) always ends at 0 V, the Signal Output switched off; `end` must say
where each gate it uses (and the field) is left.
Examples of every kind of measurement, to copy into the queue, are in `scripts/examples/`:

| File | Examples |
|---|---|
| `basic_sweeps.py` | IV sweeps (also there and back), gate traces, a DC current measurement |
| `maps.py` | charge stability (also zigzag), a current map then a dI/dV map, a loop over excitation amplitudes |
| `heater.py` | more outputs by name, for thermometry: a heater switched on and off by events against time, a heater bias axis with time inside it, a gate trace with the heater off and on (with the setup they need in my_setup/device.py) |
| `harmonics.py` | higher harmonics on demodulators 1 to 3: the one-minute check on a new setup (harmonic 1 next to demodulator 0), an IV with the 2nd to 4th harmonics at a larger excitation, the same against temperature |
| `lockin_axes.py` | a lock-in setting as an axis: an IV at several amplitudes, a gate trace at several frequencies, how fast a measurement can go (the same trace at shorter time constants, or fewer time constants per point) |
| `magnet.py` | gate traces and IV sweeps against field, an IV at a held field, the signal against field, gate traces against field at 100 mK, a loop of maps at several held fields |
| `temperature.py` | setting the mixing chamber: an IV at 100 mK, gate traces against temperature, a fixed heater power |
| `pulses.py` | a pulse in a measurement: the peak split (calibrating the line), a pulsed IV and map, sweeping a pulse's height or frequency |
| `against_time.py` | the fridge's temperature against time, the current against time, a bias step at a given time (Joule heating), a gate trace every 10 minutes, one-off readings (the fridge's state, the lock-in once) |

The tests check that every example passes the pre-flight check with the settings in my_setup/, so they are valid as
written.

## What is acquired

Each measurement reads, at every point, what is in its `acquire` list (written in `scripts/engine/acquire.py`):

| Acquisition | What is saved at each point | Instrument |
|---|---|---|
| `Demod()` | `I` (DC) or `dIdV` (lock-in), `demod_X`, `demod_Y`, `demod_R`, `demod_phase`, from one sample | MFLI |
| `Demod(1, harmonic=2)` | demodulator 1 (or 2, 3) at 2 (any whole number) times the lock-in frequency, raw: `demod1_X`, `demod1_Y`, `demod1_R`, `demod1_phase` (RMS, V on sigin or A on currin; no dI/dV) | MFLI |
| `Temperature("T_mc")` | `T_mc` (K): the mixing chamber, as last read in the background (DECS gives a new reading about every 5 s, sometimes ~10 s); on a time axis also `T_mc_time` | Proteox |
| `Stream("demod0", duration=10)` / `Stream("demods", harmonics={1: 2, 2: 3}, duration=10)` / `Stream("auxin", inputs=[0], averaging=6, duration=10)` | a trace at every point: every sample the MFLI takes for `duration` s (demodulator 0's `demod0_X`, `demod0_Y`, at the lock-in settings' rate, `rate=` to change it; or demodulator 0 and harmonics on demodulators 1 to 3, `{demodulator: harmonic}`, set up as `Demod(n, harmonic=k)` is and streamed together, all at one rate: `demodN_X`, `demodN_Y`, each harmonic and phase shift in the metadata; or the aux inputs `auxin0`, `auxin1`, at 937.5 kSa/s / 2^averaging, at most 234,375 Sa/s), against its own time axis (`demod0_t`, `demods_t`, `auxin_t`), so the data grids with the sweep's axes; each trace's start (`<source>_start`, unix time). A lost sample is NaN, counted in the metadata (for `"demods"`, each demodulator's too: `demods_lost_demodN`). The pre-flight check gives the size and refuses a point over 1 GB. Examples: examples/streams.py | MFLI |
| `Temperature("T_still")` | the other stages the same way: `"T_still"`, `"T_cp"` (cold plate), `"T_pt2"`, `"T_pt1"` (the PT2 and PT1 plates). Read in the background only during a measurement that acquires them, in turn with `T_mc` (about 5 s each, so with n readings each is new about every n x 5 s); the measurement first waits for one reading of each (about 5 s each). | Proteox |

Leaving `acquire` out means `[Demod()]`: exactly what every measurement has always saved. So
`acquire=[Demod(), Temperature("T_mc")]` adds the fridge's temperature to a lock-in measurement, and
`acquire_always = [Temperature("T_mc")]` in main.py adds it to every measurement in the queue.

**Higher harmonics** (e.g. a larger excitation, to recover the signal's shape afterwards from the 2nd, 3rd and 4th):
`acquire=[Demod(), Demod(1, harmonic=2), Demod(2, harmonic=3), Demod(3, harmonic=4)]` keeps `dIdV` from
demodulator 0 and adds each harmonic's raw columns. Each demodulator is set up like demodulator 0 (the same input,
the lock-in's oscillator, the same filter, which a `lockin.time_constant` or `lockin.order` axis changes for all of
them), so the wait per point is unchanged; they are read one after another at each point, a few ms apart. Only in a
lock-in measurement (at 0 Hz there are none: the check refuses it). The current preamp passes each harmonic
differently (at 1e-7 A/V in low-noise mode, an SR570's bandwidth is about 2 kHz): `examples/harmonics.py` says
more. The metadata has each one's harmonic and phase
shift (`demod1_harmonic`, `demod1_phaseshift`, and `demod0_phaseshift`), read as LabOne has them. The check warns
if a demodulator would be above the MFLI's 500 kHz (harmonic x frequency), or within 2 Hz of a harmonic of the
50 Hz mains. The mains warning gives the nearest frequency at which all of them are clear: 137 Hz suits dI/dV, but
its 4th harmonic (548 Hz) is near 550 Hz, so it suggests 136 Hz; 229 Hz is clear up to the 4th.

- A point never waits for the fridge: it takes the latest reading. If there has been none in the last 30 s (or
  the fridge isn't connected), that point gets `NaN` (plottr leaves a gap), the number of such points goes in
  the metadata (`T_mc_missing`), and the measurement goes on. An error from the lock-in, as always, stops the
  measurement.
- A measurement that uses neither `V_sd` nor `V_g` (nor a pulse), and doesn't acquire `Demod()`, doesn't use the
  MFLI at all: the bias and the gate are left **exactly as they are**, and it doesn't say anything about them.
  For example the fridge's temperature for 30 minutes:

  ```python
  Sweep(name="heating", axes=[Axis(control="time", every=1.0, duration=1800)], acquire=[Temperature("T_mc")])
  ```

## Against time

`Axis(control="time", every=1.0, duration=600)`: a point every `every` seconds, at 0, `every`, 2 × `every`,
... up to `duration`, counted from when the axis starts.

- Nothing is set along a time axis, so there is no settling wait between its points (the usual 4 × settling
  still comes first, when the axis starts). Each point is read at its time.
- What is saved as `time` is when each point was **really** read. If an instrument was slow, that point is
  saved at its real time, the next comes as soon as it can (no burst of catch-up points), and the number of late
  points goes in the metadata (`time_points_late`). The clock time the axis started is `time_axis_started`.
- It can be the only axis; the **inner** one (e.g. `axes=[Axis(control="V_g", ...), Axis(control="time", ...)]`:
  a trace against time at each gate voltage, each starting at t = 0); or the **outer** one (the inner sweep
  repeated every `every` seconds, e.g. a gate trace every 10 minutes; if a line takes longer than `every`, the
  next starts straight away).
- The pre-flight check warns if `every` is shorter than the lock-in's settling (neighbouring points aren't
  independent) or than the fridge's readings, which come about every 5 s (they repeat).
- **What it is, and isn't:** each point is one reading of the lock-in's output, asked for by the PC at its time,
  not samples streamed by the MFLI at a rate it times itself. It suits slow drift and slow noise (seconds to
  hours). It resolves changes up to about 1/(2 × `every`) or the lock-in filter's bandwidth, whichever is lower: for
  a noise spectrum, choose the time constant so the filter cuts off near 1/(2 × `every`), or faster noise aliases
  into it. Each point is a separate request to the MFLI, which sets a floor on `every` (not measured yet:
  `time_points_late` counts the points that came late). Faster noise (e.g. up to 100 Hz): LabOne's DAQ or
  Spectrum tab, by hand. Triggered traces (single-shot readout): planned, [design_time_resolved.md](design_time_resolved.md).

**Events**, with time as the only axis, change a held control at a given time:

```python
Sweep(name="joule_heating", axes=[Axis(control="time", every=0.2, duration=600)],
      hold={"V_g": 2.85, "V_sd": 0.0}, end={"V_g": 2.85},
      events=[At(30.0, set={"V_sd": 1e-3}), At(300.0, set={"V_sd": 0.0})],
      acquire=[Demod(), Temperature("T_mc")])
```

- `V_sd`, `V_g` and any output in `more_outputs` can be changed this way, each by its own ramp, and `T_mc`, whose
  new setpoint is sent with no wait (see [Setting the fridge](#setting-the-fridge)). The control must be in `hold`
  (its value before the first event), and every event's value is checked against the limits before anything moves.
- An event due at the time of a point happens just before that point is read.
- The control is then saved at every point (a `V_sd` column, as set), and each event's actual start and end
  times go in the metadata (`event_1_started_s`, `event_1_done_s`, ...).

## More outputs, by name

Besides `V_sd` and `V_g`, a free Aux Out can carry an output under a name you choose, e.g. a heater's bias and gate
for thermometry. They are declared in my_setup/device.py:

```python
more_outputs = {
    "V_h":  {"kind": "bias", "output": "aux2"},   # Aux Out 3: the heater's bias
    "V_hg": {"kind": "gate", "output": "aux3"},   # Aux Out 4: the heater's gate
}
dividers = {"sigout": 1000, "aux2": 1}            # a bias's output needs its divider (1: none)
```

- **The kind decides how it is treated.** You say which it is; the code can't tell. A **bias** is in volts at
  the device (its divider is applied for you), steps like `V_sd` and always ends at 0 V. Its limits must include
  0; without its own they are ±0.5 V. A **gate** is in volts at its Aux Out (no divider), steps like `V_g`, and
  needs its end value. Without its own limits it gets the Aux Out's full ±10 V.
- **Names** start with `V_`; `aux0` to `aux3` are LabOne's Aux Out 1 to 4 (everything the code shows says both, e.g.
  "Aux Out 3 (aux2)").
- **In a measurement** a name is used like `V_sd` and `V_g`: held (`hold={"V_h": 0.0}`), swept (an axis), or
  changed by an event (`At(60.0, set={"V_h": 10e-3})`). A gate goes in `end`; a bias can't (it always ends at 0).
- **Its own steps and limits** (optional), by name: `voltage_steps` takes `"V_h_increment"` and `"V_h_pause"`,
  otherwise it uses its kind's steps (`bias_increment`, `gate_pause`, ...); `device_limits` takes `"V_hg": (-2.0, 2.0)`.
  A misspelt key is refused.
- **The safe order covers them.**
  - At the start, every gate (V_g and the named ones) moves before any bias is switched on.
  - At the end, and after a stop or a lost connection, every bias goes to 0 before any gate moves.
  - A bias the measurement uses that is found on at the start is brought to 0 before any gate moves. (V_sd found
    on is carried on, as before.)
- **One the measurement doesn't mention isn't moved.** Its value at the start goes in the metadata (e.g.
  `V_h_at_start`), and if it is a bias left on, a warning says the gates will move with it on and how to bring it
  to 0 first (use it: `hold={..., "V_h": 0.0}`).
- **The metadata** has each one's kind, steps and limits (`V_h_kind`, `V_h_increment`, `V_h_limit_low`, ...), and
  a gate's end value.
- **Adding one, or moving it to another Aux Out, is a re-cable.** The next run asks about the wiring and makes the
  output safe first, as for any change of wiring.

Examples: `examples/heater.py` (with the setup it needs).

On a PC whose `main.py` and `my_setup/` are older than this (updated by copying everything else), nothing changes:
there are no named outputs. To add them there, take three lines from the new files: `more_outputs = {...}` in
my_setup/device.py, `more_outputs,` in the import list at the top of main.py, and `more_outputs=more_outputs,` in
the `run_main(...)` call at its end.

## The fridge (Proteox)

The Proteox is reached through decs_visa (setting it up: [lab_pc_environment.md](lab_pc_environment.md); check
it with `python tools/proteox_check.py`, read-only, and try setting it once with `python tools/proteox_set_check.py`).

- It is connected when the queue has a measurement that acquires `Temperature(...)` or sets the fridge (below).
  If it can't be connected then, you are asked at the start whether to go on without it (the temperature is then
  `NaN`, and a measurement that sets the fridge stops before anything moves) or quit.
- With `read_fridge = True` in my_setup/device.py it is also connected for every queue, when it can be
  (never required: if it can't, the queue runs without it). Each run's metadata then gets `fridge_T_mc_start` (the mixing chamber
  when the run started) and `decs_version`.
- While it is connected, decs_visa holds control of DECS, so the DECS GUI can't take control until the queue
  ends (decs_visa is stopped at the end).
- Read in the background for the whole queue: a new reading about every 5 s (sometimes ~10 s: DECS's own pace;
  the code asks again as soon as each reading comes). If the connection drops, it reconnects by itself
  (within limits: `docs/design_proteox.md`); in the meantime the temperature is `NaN`.

### Setting the fridge

Two controls, like `V_g` or `field_z` (examples: `examples/temperature.py`):

| Control | What | Unit |
|---|---|---|
| `T_mc` | the mixing chamber **setpoint**: DECS holds it with its own PID loop and the heater | K |
| `P_mc` | a fixed mixing chamber **heater power** (no loop) | W |

```python
Sweep(name="iv_at_100mK", axes=[Axis(control="V_sd", values=lin(-1e-3, 1e-3, 101))],
      hold={"V_g": 2.85, "T_mc": 0.1}, end={"V_g": 2.85, "T_mc": "off"})

Sweep(name="gate_trace_vs_T", axes=[Axis(control="T_mc", values=[0.02, 0.05, 0.1, 0.2, 0.5]),
                                    Axis(control="V_g", values=lin(2.8, 2.9, 201))],
      hold={"V_sd": 5e-6}, end={"V_g": 2.8, "T_mc": 0.02}, plot_x="V_g", lockin="dIdV")
```

- **Held, or the outer axis** (or the only axis): each step takes minutes. Not both `T_mc` and `P_mc` in one
  measurement.
- **`end` is required**: a value, or `"off"` (the heater off). It is applied only if the measurement
  **completes**. After a stop (an error, Ctrl+C, a question answered "a"), the heater is **left as it is**: DECS
  keeps holding the last setpoint or power, which is safe for the fridge. The log says so.
- **Limits**, checked before anything moves (with the end value): `device_limits["T_mc"]` in my_setup/device.py
  (default 0 to 1.5 K) and **never above 1.5 K**, whatever is written there: above it the fridge's state has to
  be changed by hand first. `P_mc` needs `device_limits["P_mc"]` (no default).
- **Order:** the first value is set, and waited for, after the field (if the measurement uses the magnet) and
  before the gate or the bias move. With the field swept, the temperature is waited for again after every
  field step (a ramp heats the mixing chamber).
- **Waiting.** After each new `T_mc`, the measurement waits until every reading stays within the tolerance of the
  setpoint (2 %, or 0.5 mK, whichever is larger) for 1 minute in a row (only readings taken after the setpoint
  was sent count). If that hasn't happened within an hour: a question, `temperature_not_stable`: **w** wait
  another hour, **g** go on anyway, **a** stop this measurement (the safe answer; unattended, you can choose
  another in advance in `unattended_answers`). After each new `P_mc`: a fixed 5 minutes. Then the axis's `pause`,
  if it has one. All of these are `temperature_settle` in my_setup/device.py; one measurement can change them:
  `temperature_settle={"stable_for": 60}`.
- **Saved:** the setpoint as `T_mc_setpoint` (or the power as `P_mc`), and the measured `T_mc` at every point
  (a `Temperature("T_mc")` is added if the measurement doesn't list one). The metadata has each step's wait
  (`T_mc_steps`), how many went on unstable, the settings and the end value.
- **The time estimate** counts the stability waits only: reaching each temperature takes longer (cooling more
  than warming), and isn't known in advance.
- **By events on a time axis**, to record the fridge AND the device throughout, transitions included (e.g. a
  thermometer's conductance against the RuOx's `T_mc`, both against time):

  ```python
  Sweep(name="thermometer_vs_T", axes=[Axis(control="time", every=0.25, duration=3 * 3600)],
        hold={"V_g": 2.9, "V_sd": 0.0, "T_mc": 0.1}, end={"V_g": 2.9, "T_mc": "off"},
        events=[At(1800, set={"T_mc": 0.2}), At(3600, set={"T_mc": 0.4}), At(5400, set={"T_mc": 0.1})])
  ```

  `T_mc` must be held: that first value is waited for as usual, before the time axis starts. Each event then
  only SENDS the new setpoint (DECS confirms it within seconds, at most 30 s) and the axis goes straight on: no
  stability wait, so choose each step's length yourself. Saved at every point: the setpoint as `T_mc_setpoint`,
  the measured `T_mc` and `T_mc_time` (when that reading was taken: DECS gives a new one about every 5 s, so take
  one point per `T_mc_time` for the RuOx's curve); each event's times in the metadata. Every value is checked
  against the limits first. (`P_mc` can't be changed by events.)
- Before the first use on the fridge: decs_visa must use its command list for this DECS version
  (lab_pc_environment.md, step 5); `tools/proteox_check.py` says whether setting is allowed.

## Lock-in settings per measurement

The starting settings (`lockin`) and the presets (`lockin_presets`) are in `scripts/my_setup/lockin.py`.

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

### Sweeping a lock-in setting

Instead of one measurement per value (the loop above), a lock-in setting can be an **axis**: one dataset, with
the setting saved as a column at every point (examples: `examples/lockin_axes.py`).

```python
Sweep(name="gate_trace_vs_time_constant",            # how fast can it go? the same trace, shorter time constants
      axes=[Axis(control="lockin.time_constant", values=[0.3, 0.1, 0.03, 0.01]),
            Axis(control="V_g", values=lin(0.4, 0.6, 201))],
      hold={"V_sd": 5e-6}, end={"V_g": 0.4}, plot_x="V_g", lockin="dIdV")
```

| Axis | Unit | |
|---|---|---|
| `lockin.amplitude` | V peak at the device | a lock-in measurement only (frequency above 0), every value above 0. dI/dV is divided by the amplitude in force at each point. The output limits are worked out from the **largest** amplitude (the bias and the AC share the sigout's range) |
| `lockin.frequency` | Hz | every value above 0: with a frequency axis, the measurement is a lock-in one whatever `lockin=` says |
| `lockin.time_constant` | s | the wait per point follows it |
| `lockin.order` | 1 to 8 | doesn't change the wait; how far the filter has settled by then does change (the Plan tab's settling column; the pre-flight warns below 90 %) |
| `lockin.settle` | time constants | the wait per point itself; nothing is sent to the MFLI |

The last three need a measurement that reads the lock-in (`Demod()`, the default).

- **An axis only.** To fix a setting at one value, write it in `lockin=` as above. A setting both swept and
  written in the measurement's own `lockin={...}` is refused (which one is meant?); a preset is fine: the axis
  replaces its value.
- **It starts at the axis's first value.** Each change is a single step between points, never a ramp. Every value
  is checked before anything moves, like a value written in `lockin=`.
- **The wait per point** is time constant × settle + 5 ms (× 4 before the first point of each line), worked out
  with the values in force at that point, in the run and in the time estimate alike. At a short time constant,
  reading the MFLI at each point (a few ms or more) becomes a large part of each point's time; the estimate
  doesn't count it.
- **Warnings** that depend on these settings (a frequency near a mains harmonic, a time constant shorter than one
  period, a filter not settled, a time axis faster than the settling) are worked out at every value of the axis,
  and at every combination when two of them are swept (e.g. the shortest time constant at the lowest frequency).
  Each is given once, saying where it applies.
- **Nothing carries forward:** the next measurement gets its settings as written, and they are sent to the MFLI
  before it starts.
- **Saved:** the setting as a column (`lockin_amplitude`, `lockin_time_constant`, ...); in the metadata its min,
  max and points, and not the single value it would otherwise have (e.g. `oscillator_amplitude_device`,
  `filter_time_constant`, `settling_time_s`). `config_mfli` has the settings as the measurement started. The Plan
  tab, the confirmation screen and the log say e.g. "swept 0.01 to 0.3 s".
- **The time constant on the MFLI:** the saved column is the value asked for. The MFLI may round a time constant
  to one it supports (not checked yet: [roadmap.md](roadmap.md)), so the first time, compare LabOne's time
  constant with the values asked for.
- **Not as axes:** the harmonic (at the 2nd, R isn't dI/dV), sinc (on or off), rate (each point reads one sample)
  and the input and output set-up (ranges, input, coupling, 50 ohm: how things are connected). And two axes at
  most, so a dI/dV map at several amplitudes is still a loop (one dataset per amplitude).

## Unattended runs (e.g. overnight)

Set `unattended = True` in main.py. Two things change once the queue has started.

**No question waits for the keyboard.** Each gets its **safe** answer, and this is logged. For the questions
that can come up during a run (a gate found outside its limits, an auxout in demodulator mode, a temperature
that isn't stable in time), the safe answer is "abort": that measurement stops (the first two before anything
has moved), and the queue goes on with the next. While
setting up, **you** can choose other answers in advance with `unattended_answers`, e.g.
`{"gate_outside_limits": "r"}` (ramp a gate that is outside its limits to the nearest limit, only ever with the
bias at 0). They are checked before anything starts and shown on the confirmation screen; the code never picks
them itself. The start-up questions (re-cabling, switch heater, the fridge, the confirmation screen) are still
asked at the keyboard, before the queue starts.

**A measurement that stops doesn't stop the queue**, if everything was left safe. When a measurement stops (e.g.
an instrument stops answering, or a question's safe answer), it first returns everything to a safe state as
always. Then:

| What happened | The queue |
|---|---|
| it stopped before anything moved, or its cleanup completed every step (bias at 0 V and off, the AWG output off, the gate at its end value) | goes on with the next measurement |
| its cleanup did **not** complete (something may not be in its safe state) | stops: the rest are skipped; check the instruments by hand |
| it swept or held the field and had started (the magnet is left HOLDING where it got to) | stops: the rest are skipped |
| it had set the fridge (`T_mc`, `P_mc`): the heater is left as it is, which is safe | goes on (if the rest was left safe) |
| Ctrl+C | stops: the rest are skipped |

The summary at the end, and the log file, say which measurements stopped and why. (Attended, the default, any
error stops the whole queue: you are there to decide what to do next.)

## A lost connection

When the MFLI, the AWG or the iPS stops answering (a timeout, a dropped network connection, a LabOne session gone
stale), attended or not (`scripts/core/reconnect.py`):

1. **The command is tried again**, for up to 3 minutes (waiting 1, 2, 5, then 10 s between attempts; for the AWG
   and the iPS, on a fresh VISA connection each time). If it then works, the measurement simply carries on: the
   outputs held their values meanwhile, no point is lost, and the gap is in the log and in the measurement's
   metadata (`instrument_dropouts`, e.g. "mfli back after 12.3 s (14:02:11)").
2. **After 3 minutes without an answer**, the instrument counts as lost and the measurement stops. Its cleanup
   can't reach that instrument either, so then the instrument is **connected again** (as at the start; the MFLI
   with a new LabOne session) and the outputs are made safe on the new connection, in the usual order (bias to 0
   and off, the AWG output off, the gate to its end value; the magnet held). If that works, everything counts as
   left safe, and an unattended queue goes on with the next measurement. If the instrument still can't be
   reached, the queue stops, and the log says what to check by hand.
3. **Before each measurement**, each instrument it uses must answer a quick reading; one that doesn't is connected
   again first.

Not repeated: a waveform upload to the AWG (one binary transfer): if it fails, the measurement stops, and the
next one uploads its pulse again. The Proteox has its own reconnection (see [The fridge](#the-fridge-proteox)).

For overnight runs, set the PC's power plan so it never sleeps, and make sure Windows won't restart for
updates.

An instrument that comes back with a **different address** (the MFLI did, in round 3: it picks its own
`169.254.x.x` address) can't be found again: `my_setup/station_config.yaml` still has the old one. Fixed addresses
on every instrument avoid this (planned).

## Viewing the data

Open plottr-inspectr, load the database (`database_path` in my_setup/device.py) and set a refresh interval
above 0 s for live plotting. Each dataset's metadata (every setting, the wiring, sweep ranges, pulses, the fridge's
temperature when it was connected, `extra_metadata`...) is shown in plottr-inspectr. It can also be seen with an SQLite browser (each metadata
key is a column of the `runs` table, so it can be used for filtering) or loaded in Python with
`dataset.metadata`.

**Notes.** Before a run: `"notes"` in main.py's `extra_metadata` (saved with every measurement of the queue, as
`notes`). After a run: `python tools/note.py 12 "gate jumped near point 120"`, or the panel's **Add a note...** (Run tab,
the measurement selected in the queue), adds a line with the time to that run's `notes_after_run`, e.g.
`2026-12-03 16:52  gate jumped near point 120`; `python tools/note.py 12` shows both. Notes are only ever added, never
changed (a correction is a new note), and they show in plottr-inspectr with the rest of the metadata.
`--simulated` for the simulated lab's database, `--db PATH` for another one.

In Python, `dataset.get_parameter_data()` gives a **completed** map as grids, shape (outer, inner): the engine
tells QCoDeS each measurement's shape (`set_shapes`, as QCoDeS's own `dond` does; since 2026-12-02), which also
keeps saving fast in large maps. A map that **stopped** comes back as a flat list of the points taken, as before.
`.ravel()` gives the points in the order they were taken either way; `dataset.to_pandas_dataframe()` is the same
for both. (A zigzag map's grid has every other row in reverse order, with its setpoints reversed to match.)

## Trying a queue without the instruments (`--simulate`)

```
python main.py --simulate                fast: every wait is skipped
python main.py --simulate --real-time    every wait kept, as in the lab
```

The queue and every setting as written, run by the same code as a real run (the checks, the re-cabling check,
the confirmation screen, the queue, the cleanup), on simulated instruments: nothing is connected. Use it to try
a new queue or setting, or to learn the code away from the fridge.

- **The device is a 1 MΩ resistor**: a current measurement gives I = V/R, a lock-in measurement dI/dV = 1 µS. The
  magnet ramps at its ramp rate; the AWG takes the pulses as the real one does; the fridge is a toy (T_mc relaxes
  to each setpoint with a 30 s time constant, read every 5 s).
- **Fast** (the default): a long queue runs in seconds or minutes. Saving the data still takes its time: a map
  of hundreds of thousands of points takes minutes.
- **Kept apart from the real lab:** the data goes into its own database, `lab_scripts_fridge_simulated\simulated.db`
  in the system's temporary folder (the confirmation screen shows where), not `database_path`; every run's
  metadata has `simulated = True`; every log line starts with `[SIMULATED]`. The re-cabling check keeps its own
  record there too, so a simulated run never marks the real cabling as checked.
- What is simulated, and how: `scripts/simulated/lab.py`.

## Other tools (run from the scripts folder)

| Command | What it does |
|---|---|
| `python main.py --check` | only check the queue, and show what would run (the confirmation screen, with whether the wiring matches the one confirmed on this PC): nothing is connected, no log is written, and it works while another program uses the instruments. Durations assume the gate and field start at 0 |
| `python main.py --simulate` | the queue on simulated instruments (above) |
| `python tools/stop_after.py` | from another console: the running queue stops once its running measurement has ended (the rest skipped); `--cancel` to go on after all, `--simulated` for a simulated run. To stop now: Ctrl+C in the run's console. See [safety.md](safety.md) |
| `python panel.py` | the control panel: a window beside your editor. Its **Plan** tab shows the check of the queue as written (the table of measurements, problems and warnings under hover, the full text below; its columns are the parts of each description: sweeps, holds, acquires, what plays during it (a pulse: hover for all of it), where it ends, points and duration, with each instrument's settings, e.g. the lock-in's, only when the queue uses that instrument), again every time you save main.py, a file in my_setup/, or any other file the check read (e.g. your wiring presets, a file your queue imports, the wiring record); while a run is going, a banner says it is NOT what is running. Its **Run** tab shows what a run is doing (each measurement's status and progress, the values last saved with when, the last message, a question waiting in the console), real or simulated, from the status the run publishes about twice a second; it also says when another program (e.g. make_safe.py) is using the instruments, or when the last run ended without finishing. Its **Log** tab follows that run's log as the console shows it (everything, with "Full detail"). Two buttons on the Run tab: **Stop now** (exactly as Ctrl+C in the run's console: the measurement returns everything to a safe state, then the queue stops; only while a measurement is running and no question waits) and **Stop after this measurement** (the queue stops once the running one has ended; press again to cancel); each is logged by the run, and the panel shows what the run did (or, if it doesn't answer within 3 s, says to press Ctrl+C in its console). A **question** waiting in the run's console can be answered there or in the panel (one button per answer; "are you sure?" for all but the safe one), the confirmation screen included: the Run tab shows it in full, with **Start the queue** and **q: quit** ([safety.md](safety.md)). **Add a note...** (Run tab) saves a note with the time in the selected finished measurement's metadata (`notes_after_run`, as `python tools/note.py` does). A third button, **Make safe...**, opens `python make_safe.py` in a window of its own (only when no program is using the real instruments, e.g. after "the last run ended WITHOUT finishing"): that window shows the outputs and asks before moving anything, then waits for Enter. Two buttons on the Plan tab, **Start the queue (real instruments)...** (asked first) and **Start simulated**, open `python main.py` (or `--simulate`) in a console window of its own, exactly as if typed there: it checks the files again as they are then, connects, asks its start-up questions, and shows its confirmation screen (answer them in the Run tab, or in that window). That window is the run's console (Ctrl+C there stops it; don't close it while the run is going) and stays open afterwards. They can be used only when the last check found no problems and nothing was saved since, and while nothing else uses those instruments. Otherwise the panel changes nothing and connects nothing. (Pulses: to come) |
| `lab_start.bat` | (the lab PC, from a desktop shortcut) opens VS Code, the panel, plottr-inspectr, InSpectra Gadget and the DECS GUI and LabOne in Chrome, then prints the lab's status. See [lab_pc_environment.md](lab_pc_environment.md), "Lab start" |
| `python tools/lab_status.py` | the lab's status, read only: the environment, uncommitted code, a program using the instruments or the last run ended without finishing, where the data goes, the wiring record, the addresses |
| `python tools/note.py 12 "text"` | add a note with the time to run 12's `notes_after_run` (in `database_path`), after it was taken; `python tools/note.py 12` shows its notes. See "Viewing the data" above |
| `python make_safe.py` | every MFLI output safely to 0 V and the AWG outputs off (bias first, then the AWG, then the gates), e.g. before re-cabling. See [safety.md](safety.md) |
| `python preview_pulse.py square` | see a pulse from my_setup/pulses.py before using it (offline). See [pulses.md](pulses.md) |
| `python tools/awg_check.py` | bench check of the AWG with a scope (levels and upload times); **not** on the fridge |
| `python tools/stream_check.py` | bench check of streaming from the MFLI (demodulator 0 and the aux inputs, a few rates and polling intervals): samples lost, rates kept up with, the format of a sample; `--demods 0 1 2 3`: those demodulators together, with each one's offset from demodulator 0. No outputs are touched: it changes the streamed demodulators' rate and enable and the aux input averaging, and puts them back. Close LabOne's plotting and scope tabs first. About 4 minutes; `--help` for the options |
| `python tools/proteox_check.py` | check the connection to the Proteox (read-only): reads the mixing chamber temperature through decs_visa. Setting it up: [lab_pc_environment.md](lab_pc_environment.md) |
