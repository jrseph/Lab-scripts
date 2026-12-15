# Roadmap

What is still to do, in one place (rewritten 2026-12-14). Anything not on this page is either built (see git's
history, the design documents and [running_measurements.md](running_measurements.md)) or was dropped. Delete
items as they are done.

The aim: a streamlined, flexible set of scripts for quantum transport on quantum-dot and spin-qubit devices,
ready for on-chip EPR and reflectometry later.

## Lab checks still to do

- **Streaming on the MFLI** (fitted 2026-12-14): a short `examples/streams.py` measurement of each kind, e.g.
  `noise_vs_bias`, `demod_record` and `harmonics_record` with shorter durations: no loss in the log, and all open
  in plottr.
- **Several demodulators streamed together** (`Stream("demods", ...)`, built 2026-12-15 on the simulated MFLI):
  `python tools/stream_check.py --demods 0 1 2 3 --demod-rates 837 13393 --averaging`: no loss for any, and their
  offsets from demodulator 0 "on one grid" (if not, the shared time axis needs another look). Then LabOne shows
  demodulators 2 to 4 at their harmonics during `harmonics_record`.
- **Addresses:** copy the lab PC's `config/station_config.yaml` into `my_setup/` (a run says if it is missing).
- **The new environment** (`qcodes-2026-12`, on the lab PC since 2026-12-11): see the iPS connect once (if it
  doesn't: edit 2 in [lab_pc_environment.md](lab_pc_environment.md)). `qcodes-2026` stays until then.
- **Lab start** ([lab_pc_environment.md](lab_pc_environment.md)): it opens VS Code, the panel, plottr-inspectr,
  InSpectra Gadget, the DECS GUI (`http://192.168.1.254`) and LabOne.
- **The panel in the lab:** Start, then the confirmation screen answered from the panel; answering, Backspace and
  Ctrl+C at a question in the Anaconda Prompt, VS Code's terminal and Windows Terminal (if it misbehaves:
  `set LAB_SCRIPTS_PLAIN_INPUT=1`, [safety.md](safety.md)). Your verdict on the panel's look, a pulsed queue too.
- **The safe order by kind** ([design_controls.md](design_controls.md), stage 2): a gate trace, an IV, a map, a
  field sweep and a temperature step, short, on the dummy device, one stopped with Ctrl+C. Compare each log's start
  and cleanup lines, and the data, with the code from before stage 2 (simulated: identical,
  `tests/test_safe_order.py`).
- **Lock-in axes** (stage 3), on the dummy device or a resistor, each as the outer axis with the bias held or swept;
  in each case the first point of a line should match a later point:
  - `lockin.amplitude` (10, 20, 50 uV): dI/dV the same, demod R in proportion, no `oscillator_amplitude_*` in the
    metadata;
  - `lockin.frequency` (79, 137, 229 Hz): dI/dV the same;
  - `lockin.time_constant` (0.3 to 0.01 s): LabOne's value equal to the one asked for (the MFLI may round it), the
    waits as the log says; then the noise of dI/dV against the time constant;
  - `lockin.order` (1, 4, 8): LabOne shows each order.
- **More outputs, by name** (stage 4), with `examples/heater.py`'s setup in `my_setup/device.py` (a dummy device, or
  nothing on Aux Out 3 and 4, watched on a DMM or in LabOne):
  - the first run asks about the wiring, and every wired Aux Out goes to manual mode;
  - `gate_trace_heater_off` then `_on`: the safe order in the log, V_h's steps, the metadata (`V_h_kind`, ...);
  - `heater_pulse` shortened: V_h stepped at the events' times;
  - Ctrl+C: V_h and V_sd to 0 before the gates move;
  - V_h left on by hand: the warning and `V_h_at_start`; then a measurement that uses it brings it to 0 first;
  - `python make_safe.py` lists the heater's outputs and makes them safe in the same order.
- **Higher harmonics** ([design_acquisitions.md](design_acquisitions.md)):
  - `harmonic_1_check` (`examples/harmonics.py`): demod1 equals demod 0 within the noise. LabOne should show its
    demodulators 2 to 4 at their harmonics, on oscillator 1, on the same input, with no output enabled.
  - Then `iv_harmonics` on a known nonlinear element: where each harmonic shows up fixes the analysis's convention.
- **The mixing chamber with new values** (round 3, T1, T3, T4, T4b): a long queue with `T_mc` as the outer axis.
- **R6 again:** an AWG output left on is caught before the queue starts.
- **R8 and R9** (a lost MFLI connection): once the addresses are fixed (below). Does zhinst recover within a run?
- **E2 on a cold device:** `dc_shift=True` moves the pair of peaks by half the pulse height. E3/E4 data to analyse.
- **Round 3 items with no recorded result:** Q2 to Q5, R4, R5, R10, R11, T2, T5, T5b, T5c, T6. Record them in
  lab_test_plan_round3.md (kept locally) or drop them here.
- **Optional:** a channel set to AC Direct on the AWG's front panel, then a pulsed measurement: the log should say
  "output path set to DC High BW".

## Next

1. **A VNA acquisition** (EPR, reflectometry): e.g. S21 or S11 against frequency, one trace per point, on top of the
   arrays the engine already has. First: the VNA model and its QCoDeS driver. Then a short design note (its
   controls: power, IF bandwidth, span; what is saved; its safety class) before any code.

## Plans, by goal

### Transport on quantum dots and spin qubits

- **Voltage measurements** (e.g. Hall sensors, V_diff). Today the Signal Input is always a current through a
  current preamp. Needed:
  - a setting for what is on it (current preamp A/V, voltage preamp V/V, or nothing);
  - columns in volts (V, dV);
  - for four-terminal measurements, the current read on the Current Input by a second demodulator, so R = dV/dI;
  - the check, the Setup box and the metadata saying which.
- **Controlling a charge sensor** (an SET next to the device, for Elzerman readout): you will explain what is meant
  when it comes up. It needs a second current input (Aux In 2 through a `Stream`, the Current Input, a second MFLI
  or a Keithley).
- **Time-resolved, triggered acquisition** (single-shot readout): [design_time_resolved.md](design_time_resolved.md);
  its open questions first.
- **Streaming, later:** block averages, a stream-fed time axis with events, long records split into chunks
  (same document, last section).
- **Named roles, a second MFLI, virtual gates:** [design.md](design.md), [design_controls.md](design_controls.md).
  Deferred there: a bias left at a non-zero end value (decision 22).

### EPR and reflectometry

- **A VNA** (see Next), then its controls (e.g. power) declared in `engine/controls.py` with their limits.
- **Keithley sourcemeters**, when needed: an acquisition class each, and their outputs as named controls.
- The panel needs no code for them (each instrument brings its own settings and setup lines: design.md).

### The fridge (Proteox)

DECS answers about one reading per 5 s, which limits what can be read during a run. Roughly in order:
1. The OVC pressure and P1 to P6 as acquisitions, when wanted (what P1 to P6 are: the DECS GUI's labels).
2. **A fridge log for the whole queue:** one dataset on a time axis with the chosen channels and our own events
   (measurement start/end, bias, gate, field and temperature steps, pulses); optionally the events in DECS's event
   log (`PUBLISH`). Ask the cryogenics energy group which quantities and resolution they want.
3. **The mixing chamber heater as a calorimeter:** with `T_mc` held by DECS's PID, the drop in `P_mc` measures the
   heat load of the bias or of pulses.
4. **Temperature as a condition** (wait without setting, [design_proteox.md](design_proteox.md)); `P_mc` as events
   (`T_mc` as events: built 2026-12-15, running_measurements.md); a **fridge guard** that stops an unattended queue safely if `T_mc` or the OVC pressure rises.
5. **The still heater:** only with strict limits, only when wanted.
6. **Grafana** (on the Proteox's computer) for full-rate data: not now.

To know first: the lab PC is offline, so its clock drifts from the Proteox's; lining events up to the second needs a
clock sync or a measured offset.

### The panel

- **The Pulses tab** (each pulse as the gate sees it): low priority while the lines are unattenuated.
- **A Live tab** (fast views of unsaved data: video-mode scans, streams, VNA traces), controls published as a
  generic list, and adding measurements to a running queue: designed for, built later.
- **A checklist for the whole system** (the panel, the code, the docs, the environment), like the lab test plans,
  first simulated and then in the lab, once the panel is finished.
- Low priority: setting a control by hand through the code's ramps and limits (`python set.py V_g 0.3`).

## Housekeeping

- **Two flaky tests** (seen 2026-12-12), failing only in qcodes-2026-12 while both environments' suites run at once,
  and passing alone: `test_proteox.py`'s `test_reconnections_are_limited_then_unavailable_until_allowed_again` (4
  decs_visa starts counted, not 5; probably a port shared with another test) and `test_panel_controls.py`'s
  `test_stop_after_from_the_console` (probably a wait too short under load). Meanwhile: rerun the suite alone.
- **Library internals the code relies on** (may break on an update; the tests catch most of it):
  `core/reconnect.py` wraps `write_raw`/`ask_raw` and zhinst parameters and reads QCoDeS's private `_address`; the
  older iPS driver's private `_param_getter`; `instruments/awg5204.py` presents the AWG5204 as a 5208.
- **Fixed (static) addresses for all instruments,** as a whole; then `station_config.yaml` and R8/R9. Keep the
  Proteox on its own network ([hardware_notes.md](hardware_notes.md)).
- **The iPS driver edits** (edits 2 and 3, [lab_pc_environment.md](lab_pc_environment.md)) as a project class in
  `instruments/`: not a priority.
- **decs_visa's command list edit** (lab_pc_environment.md, step 5): undo it if DECS is updated to 1.7 or later.
- **InSpectra Gadget's `.db` loader** (in a copy of qcodes++, on the analysis laptop; needs matplotlib 3.10+ and
  Python 3.12+; open copies of databases): `gadget` in qcodes-2026-12 ([lab_pc_environment.md](lab_pc_environment.md)).
- **Before making the repository public:** QMUL's rule on releasing research software (the licence's copyright line).
- **Optional:** an installable package (`pip install -e .`); a more interesting simulated device (Coulomb peaks).
- **Undecided:** whether `field_at_start` should be recorded when a run doesn't use the magnet.
