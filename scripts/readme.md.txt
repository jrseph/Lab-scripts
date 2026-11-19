===========================================
    Measurement scripts: how to use them
===========================================

Quick start
-----------
1. Open main.py and edit the sections at the top: DATA, WIRING, SETUP, LOCK-IN SETTINGS, PULSES (only if
   you use the AWG), and the QUEUE (the list of measurements to run). Everything is set in this file; there
   are no start-up prompts.
2. In the conda environment qcodes-plottr-env, from this (scripts) folder:   python main.py
3. Check the confirmation screen, then press Enter to start (or type q to quit).

config/station_config.yaml holds each instrument's address. It should only need changing rarely.


What happens when you run main.py
---------------------------------
1. Everything written in main.py is checked BEFORE any instrument is connected: the wiring, every
   lock-in setting, and every value each measurement will visit (bias within the output range, gate
   values and end values within device_limits, fields within the magnet limit...). All problems are
   listed at once, and nothing runs until they are fixed. Warnings (e.g. a filter that won't have
   settled) are shown but don't stop anything.
2. Only the instruments the queue needs are connected.
3. The re-cabling check: if the WIRING differs from the one last confirmed on this PC (or there is no
   record yet), the outputs involved are brought safely to 0 V (bias first) before you touch any cable.
4. If the magnet is used: its settings are applied and the switch heater is checked (read only).
5. The confirmation screen: the wiring, the setup, a table of each measurement's lock-in settings
   (changes marked with *, and how far the filter settles), each pulse in one line, the number of points
   and estimated duration of each, and the total. Durations count the waits and ramps; talking to the instruments adds a
   little per point.
6. The queue runs, one measurement after another. Before each, its lock-in settings are applied (the
   bias is at 0 V and off between measurements). A summary at the end lists what completed (with the
   dataset run ids), what stopped and why, and what was skipped.


Writing the queue
-----------------
Each measurement is a short description:

    Sweep(name="gate_trace",
          axes=[Axis(control="V_g", values=lin(2.8, 2.9, 2001))],   # what is swept
          hold={"V_sd": 5e-6},                                       # what is held during the sweep
          end={"V_g": 2.8})                                          # where the gate is left afterwards

Controls and units:
    V_sd      source-drain bias, in volts AT THE DEVICE (the divider is applied for you)
    V_g       gate voltage, in volts at the gate's auxout
    field_z   magnetic field (z), in tesla: only as the OUTER axis of a two-axis sweep
Which MFLI outputs are V_sd and V_g comes from the WIRING section.

Options:
    two axes          axes=[outer, inner], e.g. a charge stability diagram: for each gate value, sweep the bias
    plot_x="V_sd"     which control plottr shows on the x axis (two axes; default: the inner one)
    hysteretic=True   on an axis: sweep there and back
    zigzag=True       on the inner axis: every other line backwards (faster; hysteresis shows as stripes)
    pause, first_wait on the field axis: seconds to wait after every field step / after the first ramp
The bias always ends at 0 V with its output off. end must say where the gate (and the field) are left.
main.py has commented examples of every kind of measurement to copy into the queue.

Lock-in settings per measurement:
    (nothing)                                  the same settings as the measurement before
    lockin="dIdV"                              the starting settings (`lockin`) + the "dIdV" preset
    lockin={"amplitude": 50e-6}                the measurement before, with just this changed
    lockin={"preset": "dIdV", "amplitude": a}  the starting settings + the preset + this change
Changes carry forward. A loop in the queue gives one measurement (and one dataset) per value:
    *[Sweep(name=f"dIdV_map_{a * 1e6:g}uV", ..., lockin={"preset": "dIdV", "amplitude": a})
      for a in (10e-6, 20e-6, 50e-6)]
Any lock-in setting can be changed per measurement, except float_inputs (set once, in lockin, for the whole run).

Note on the MFLI: frequency 0 means DC. The lock-in then acts like a low-pass filtered sourcemeter and the
current is read directly (it appears in demod Y). With a non-zero frequency, R gives the RMS of the
response, which is converted to a differential conductance using the excitation amplitude at the device.


Pulses (the AWG)
----------------
Any measurement can play a pulse on the gate: add pulse="square", a name from `pulses` in main.py. It plays
only during that measurement; one without a pulse has the AWG output off.
    pulses       (main.py) the shapes, in volts AT THE GATE on top of V_g, and seconds: TwoLevel, ThreeLevel
                 (empty / load / read), Levels (any steps and ramps), Samples (your own), OnAWG (a waveform
                 already on the AWG) or FGen (its function generator). All of them: pulses/shapes.py.
    awg_lines    (main.py, WIRING) which AWG channel adds onto the gate, and what is in between: the cable
                 (attenuation measured into 50 ohm, optionally a roll-off or measured Bode files), the gate's
                 open end (x2) and the bias tee's time constant.
    python preview_pulse.py square    what the gate should see, what the AWG plays, one edge, and why.
The code compensates the bias tee's sag and the line's gain. The pre-flight check covers the AWG's range and
the gate limits with the pulse on. The bias tee lets no average through, so a pulse arrives centred on V_g;
with dc_shift=True on the pulse, the auxout is moved by the average instead and the gate sees the levels as
written. V_g is saved as written, and the metadata holds everything needed to make the pulse again.

A pulse's settings can be swept like any control, with the names written in the pulse (pulses/settings.py):
    Axis(control="pulse.high", values=lin(0, 10e-3, 11))        e.g. the outer axis of a map against V_g
    TwoLevel: low, high, t_low, t_high    ThreeLevel: read.level, read.duration (and empty, load)
    Levels: <step>.level, <step>.duration (ramps: .start, .stop)    FGen: frequency, vpp, phase
Every value is worked out and checked before anything moves. At each new value the pulse is replaced while
it plays (the bias stays on; the step is within the checked gate limits), with one channel amplitude for the
whole sweep, then the bias tee settles for 10 tau. On an inner axis that means an upload at every point
(about 0.1-0.6 s); on an outer one, at every line. The setting is saved as a data column (pulse_high, ...).
To see one value:   python preview_pulse.py square --set high=8e-3


Safety rules (built in, for every measurement)
----------------------------------------------
- The gate is 'outside' the bias: it goes to its first value before the bias is switched on, and to
  its end value only after the bias is back at 0 V and off.
- The bias output is only switched on or off at 0 V DC. Every voltage change is ramped in the steps
  set in voltage_steps.
- Ctrl+C: the first press stops the measurement and returns everything to a safe state; further presses
  are ignored until that is done. The rest of the queue is skipped.
- Any error also stops the whole queue, after the same safe cleanup. If the bias can't be brought to
  0 V, the gate is NOT moved, and you are told what to check by hand.
- The magnet: if a run doesn't complete, the magnet is set to HOLD where it is (it only ramps to its
  end value after a completed run, and that ramp can itself be stopped with Ctrl+C).
- A gate already outside its limits when a measurement starts must be dealt with first: ramp it to the
  nearest limit (only with the bias at 0), fix it by hand, or abort.
- A pulse sits between the gate and the bias: the AWG output is switched on after the gate has reached its
  first value and before the bias is on, and off after the bias is off, before the gate goes to its end
  value. It must be off when a measurement starts. If it can't be switched off, the gate is NOT moved.


Unattended runs (e.g. overnight)
--------------------------------
Set unattended = True in main.py. Once the queue has started, no question waits for the keyboard: each
gets its SAFE answer, which stops the queue, and this is logged. While setting up, YOU can choose other
answers in advance with unattended_answers, e.g. {"gate_outside_limits": "r"} (ramp a gate that is outside
its limits to the nearest limit, only ever with the bias at 0). They are checked before anything starts and
shown on the confirmation screen; the code never picks them itself. The start-up questions (re-cabling,
switch heater, the confirmation screen) are still asked at the keyboard, before the queue starts.


Viewing the data
----------------
Open plottr-inspectr, load the database (database_path in main.py) and set a refresh interval above 0 s
for live plotting. Each dataset's metadata (every setting, the wiring, sweep ranges, extra_metadata...) is
shown in plottr-inspectr; it can also be seen with an SQLite browser (each metadata key is a column of the
`runs` table, so it can be used for filtering) or loaded in Python with dataset.metadata.


Other tools (run from this folder)
----------------------------------
    python make_safe.py        bring every MFLI output safely to 0 V and switch the AWG outputs off (bias
                               first, then the AWG, then the gates), e.g. before re-cabling
    python awg_check.py        bench check of the AWG with a scope (levels and upload times); NOT on the fridge
    python preview_pulse.py elzerman   see a pulse from main.py before using it: what the gate should see,
                               what the AWG plays, one edge through the cable, and why (offline; --save x.png;
                               --set high=8e-3 for one value of a swept setting)
    python main_classic.py     the ORIGINAL main.py (start-up prompts, config/last_config.yaml, the scripts in
                               measurements/), kept as a fallback until the sweep engine has been checked on
                               hardware. Delete it (and those scripts) once you are happy.


Tests
-----
    python tests/run_all.py    (from this folder; about 2-3 minutes; no instruments needed)
Run it after changing any code, and before taking the code to the lab. The tests use simulated
instruments (tests/fake_mfli.py, tests/fake_mips.py) and check the safety rules, the checks above, and
that the sweep engine does exactly what the original scripts did. One AWG test also needs the pyvisa-sim
package (it is skipped without it).


Where things are
----------------
    main.py                    what to measure (the only file you normally edit)
    config/                    the wiring model and presets, the settings, instrument addresses
    core/                      safety (Ctrl+C, cleanup), questions (ask.py), metadata, instrument set-up
    engine/                    the sweep engine, the pre-flight check, the confirmation screen, the queue
    measurements/              the original measurement scripts (used by main_classic.py), and
    measurements/instrument_helpers/   the MFLI outputs and readout, the magnet, the re-cabling check
    instruments/               project drivers (the AWG5204)
    pulses/                    AWG pulses: the shapes, the line to the gate (cable, bias tee) and its
                               compensation, what the AWG plays (for_awg.py), the preview
    docs/design_sweep_engine.md   how the engine is designed, and what is planned
    tests/                     the tests


===========================================
    Known issues for future users
===========================================

Mercury iPS (magnet) driver is locally modified
-----------------------------------------------
The magnet power supply is currently connected directly to the lab PC by USB (serial), and the
magnet only has a Z axis. The standard QCoDeS driver supports neither, so the installed copy of
    <conda env>/Lib/site-packages/qcodes/instrument_drivers/oxford/MercuryiPS_VISA.py
was edited by hand (July 2026):
  1. the check that only allows TCP/IP socket addresses was commented out (to allow ASRL3::INSTR);
  2. the creation of the GRPX / GRPY / GRPZ power supplies was wrapped in try/except.
Updating qcodes or creating a new environment replaces that file and removes these edits: the iPS
will then refuse to connect. Re-apply them by hand (details next to the `mips` entry in
config/station_config.yaml).
This should be temporary: the plan is to control the magnet (and fridge temperatures) through the
Proteox / oi.DECS software once it has been updated, which would replace this driver entirely.

Tektronix AWG5204
-----------------
The QCoDeS driver only accepts the AWG5208. instruments/awg5204.py is a project class that works with
the UNMODIFIED driver, so no edit in site-packages is needed (an older hand edit on the lab PC can stay
or go). All AWG voltages are into 50 ohm; a high-impedance load (e.g. a gate) sees up to twice as much.

Checked on hardware (November 2026, dummy device)
-------------------------------------------------
- The sweep engine and the new main.py: DC I = V/R, lock-in dI/dV = 1/R, the queue and per-measurement
  settings, Ctrl+C and the safety rules. (Not yet: the magnet, and a long unattended run.)
- "aux_dc_add": the DC added from Aux In 1 IS cut when the sigout is switched off. With add, the sigout BNC
  reached about 12 V on a multimeter; the code keeps a conservative 10 V limit on DC + AC (SIGOUT_ADD_LIMIT
  in measurements/instrument_helpers/mfli.py).
- The AWG: levels right (peak-to-peak within 1%; offsets of a few mV), output path DCHB, uploads well under
  1 s for up to a million samples over Ethernet.

Still to be checked on hardware (all in docs/lab_test_plan_round2.md)
-------------------------------------------------------------------
- The changes made after the first lab test, and the console and log file (part A), in particular: the
  AWG creating its waveform folder (MMEMory:MDIRectory), and Aux In 1 being read from the demodulator
  sample ('auxin0') when the 'add' setting has to change with the sigout on.
- The magnet (part B), and a long unattended run (part D).
- Pulses in measurements (part C, on the bench): the order on a scope, replacing a waveform by name on
  the AWG (WLISt:WAVeform:DELete), the function generator reporting 'Running' after Play, the step on the
  gate when the AWG output is switched, and a swept setting: that the AWG keeps running when a channel is
  switched to another waveform while it plays.
- pulses/lines.py assumes the gate end of a fast line is an open circuit (twice the 50 ohm voltage):
  check that a square pulse of height V splits a Coulomb peak by V (part E).
- Once the engine is trusted: delete main_classic.py and the scripts in measurements/ it uses.
