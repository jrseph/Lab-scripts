# Roadmap

What is still to do, in one place (checked against the code on 2026-12-12). Tick or delete items as they are
done; anything not on this page is either built or was dropped. The design documents explain the planned
features in more detail; this page only lists them.

## Lab checks still to do

- ~~**The lab PC's settings into `my_setup/`**~~ and ~~**the new environment, `qcodes-2026-12`**~~: done
  2026-12-11 (the code and the environment copied as in [lab_pc_environment.md](lab_pc_environment.md), "Copying
  it to the lab PC"; a long measurement running with the MFLI, the AWG and the Proteox). Still to see once:
  the iPS connecting in the new environment (if it doesn't: edit 2 in lab_pc_environment.md). `qcodes-2026` stays
  until that long run has finished well.
- **Lab start on the lab PC** (built 2026-12-04, [lab_pc_environment.md](lab_pc_environment.md)): check it opens
  everything (VS Code, the panel, plottr-inspectr, InSpectra Gadget, the DECS GUI at `http://192.168.1.254`, LabOne
  at the MFLI's address).
- **The safe order by kind** (stage 2 of [design_controls.md](design_controls.md), 2026-12-04): with the new code,
  a gate trace, an IV, a map, a field sweep and a temperature step (each short, on the dummy device), one of them
  stopped with Ctrl+C; compare each log's start and cleanup lines, and the data, with the same measurement on the
  code from before stage 2. The simulated recording (`tests/test_safe_order.py`) says they are identical; this
  checks it on the instruments.
- **Lock-in axes** (stage 3 of [design_controls.md](design_controls.md), steps 2 to 4, 2026-12-06 and 07): stepping
  a lock-in setting while the output is live has only been checked on the simulated MFLI. On the dummy device (or a
  resistor), each as the outer axis with the bias held or swept:
  - `lockin.amplitude` (e.g. 10, 20, 50 uV): dI/dV the same at every amplitude, demod R in proportion to it, the
    first point of each line not distorted by the step (compare with a later point of the same line), and no
    `oscillator_amplitude_*` in the metadata;
  - `lockin.frequency` (e.g. 79, 137, 229 Hz): dI/dV the same at every frequency (a resistor), the first point of
    each line not distorted;
  - `lockin.time_constant` (e.g. 0.3, 0.1, 0.03, 0.01 s): **LabOne's time constant at each step equal to the value
    asked for** (the MFLI may round it; the saved column is the value asked for), each line's waits as the log says,
    and the first point of each line settled (compare with a later point). Then, for the question it is for (how
    fast a measurement can go): the noise of dI/dV against the time constant;
  - `lockin.order` (e.g. 1, 4, 8): LabOne shows each order.
- **More outputs, by name** (stage 4 of [design_controls.md](design_controls.md), 2026-12-07 to 10): only seen on the
  simulated MFLI. With `examples/heater.py`'s setup in my_setup/device.py (the heater's outputs to a dummy device,
  or nothing connected to Aux Out 3 and 4, watched on a DMM or in LabOne):
  - the first run asks about the wiring (a re-cable) and every wired Aux Out is put in manual mode;
  - `gate_trace_heater_off` then `gate_trace_heater_on`: the log's start and end lines in the safe order (every gate
    before any bias at the start; every bias to 0 before any gate at the end), V_h's steps as `voltage_steps` says,
    and the metadata (`V_h_kind`, `V_hg_end`, ...);
  - `heater_pulse`, shortened: V_h stepped at the events' times, and its column in the data;
  - one of them stopped with Ctrl+C: V_h and V_sd to 0 before the gates move;
  - V_h left on by hand in LabOne (e.g. 0.1 V), then a measurement that doesn't mention it: the warning, and
    `V_h_at_start` in its metadata; then one that uses it: V_h brought to 0 before the gates move;
  - `python make_safe.py`: it lists the heater's outputs and makes them safe in the same order.
- **Higher harmonics** (2026-12-10, [design_acquisitions.md](design_acquisitions.md), build step 6): only seen on the
  simulated MFLI. First, `harmonic_1_check` from `examples/harmonics.py` (a minute): demod1_X and demod1_Y equal
  to demod_X and demod_Y within the noise, which shows that the input, the oscillator and the filter are copied on
  the real MFLI. LabOne counts from 1, so the code's demodulators 1 to 3 are LabOne's 2 to 4: it should show
  them enabled at their harmonics, on oscillator 1, with the same input as its demodulator 1 (the code's 0), and
  no signal output enabled for them. Then `iv_harmonics`, on a
  known nonlinear element if there is one (e.g. a diode): where each harmonic shows up (X or Y, and its sign) fixes
  the convention for the analysis.
- **Setting the mixing chamber with new values** (round 3, T1, T3, T4, T4b): the setpoint read-back was made
  patient after round 3. A long queue with `T_mc` as the outer axis (as run on 2026-12-01) also covers T4b.
- **R6 again:** an AWG output left on is caught before the queue starts.
- **R8 and R9** (a lost MFLI connection): once the instruments have fixed addresses (below). Still not seen:
  whether zhinst's connection to the MFLI recovers within the same run.
- **E2 on a cold device:** `dc_shift=True` moves the pair of peaks by half the pulse height. E3 and E4 data
  taken, to analyse.
- **Round 3 items with no recorded result:** Q2 to Q5, R4, R5, R10, R11, T2, T5, T5b, T5c, T6. Record them in
  lab_test_plan_round3.md (kept locally, not in the repository) or drop them here.
- **The AWG's output path, set by the code** (since 2026-12-01): if a channel is ever found on another path
  in AWG mode, the code sends `OUTPut<n>:PATH DCHB` (from the AWG5200 manual; reading the path is checked,
  setting it hasn't been seen yet). Optional check: set a channel to AC Direct on the front panel, run a
  pulsed measurement, and see "output path set to DC High BW" in the log.

## Code

- **Library internals the code relies on** (work today, may break on an update; the tests catch most of it):
  - `core/reconnect.py` wraps every instrument's `write_raw`/`ask_raw` and every zhinst parameter at run time,
    and reads QCoDeS's private `_address`;
  - the switch-heater check on the older iPS driver calls its private `_param_getter`;
  - `instruments/awg5204.py` presents the AWG5204 to the driver as a 5208 (`as_5208`).
- **Two flaky tests** (seen 2026-12-12), each failing only in qcodes-2026-12 while both environments' suites ran at
  once, and passing alone (the whole suite too):
  - `test_proteox.py`'s `test_reconnections_are_limited_then_unavailable_until_allowed_again` (twice: 4 decs_visa
    starts counted, not 5; 15 runs alone passed, also six at once). Probably the simulated decs_visa's restart on
    the same port meeting another test's port;
  - `test_panel_controls.py`'s `test_stop_after_from_the_console` (once: "The queue hasn't started yet"; 6 runs
    alone passed). Probably a wait too short under load.
  To look at; meanwhile, if one fails, run the suite again alone.

## New features

- **Fixed (static) addresses for all instruments,** then `station_config.yaml` updated and R8/R9 repeated. Keep
  the Proteox on its own network (see [hardware_notes.md](hardware_notes.md)).
- **More from the Proteox** (discussed 2026-12-01; for now, reading and setting `T_mc` / `P_mc` with the
  stability wait is enough). decs_visa (our version) can also read: the still, cold plate, PT2 and PT1 plates
  and the pulse tube's own PT1/PT2 sensors, the magnet, the sorb; the still heater power (also settable);
  the ³He flow, pressures P1 to P6 and the OVC; and it can write to DECS's event log (`PUBLISH`). DECS answers
  about one reading per 5 s, which limits how much can be read during a run. Ideas, roughly in order:
  1. **The fridge's stage temperatures as acquisitions:** built 2026-12-12 (`Temperature("T_still")`, `"T_cp"`,
     `"T_pt2"`, `"T_pt1"`), read in the background only during the measurements that ask for them. To do in the
     lab: `python tools/proteox_check.py`, which reads and times each one once (the decs_visa commands are from
     its command list, untried here; and DR2/DR1 are taken to be the PT2/PT1 plates: check against the DECS GUI).
     The OVC pressure and P1 to P6 later, when wanted.
  2. *(Dropped 2026-12-12: extra fridge readings in every run's metadata, at its start and end. DECS takes about
     5 s per reading, so about 30 s at each end of every run. Every run keeps `fridge_T_mc_start`, which costs
     nothing: it is the background reader's latest.)*
  3. **A fridge log for the whole queue:** one dataset on a time axis with the chosen channels AND our own events
     (measurement start/end, bias on/off, gate, field and temperature steps, pulse on/off), so device control and
     fridge heating line up without any work afterwards. Optionally the same events in DECS's event log.
     For the group studying the energy demands of cryogenics: ask them which quantities and time resolution.
  4. **Grafana** (on the Proteox's computer) for full-rate data of the whole fridge, e.g. a tool that saves
     Grafana's data for a run's time window beside the dataset. Not to touch for now.
  5. **The mixing chamber heater as a calorimeter:** with `T_mc` held by DECS's PID, `P_mc` drops by the extra
     heat reaching the mixing chamber, so recording it at each point measures the heat load of the bias or of AWG
     pulses (slow: DECS's pace and the PID's time constant).
  6. **Temperature as a condition** (`condition=`: wait for the fridge without setting it,
     [design_proteox.md](design_proteox.md)); **`T_mc` / `P_mc` as events** on a time axis (`At(...)`, e.g. heat
     steps); a **fridge guard** that stops an unattended queue safely if `T_mc` or the OVC pressure rises.
  7. **Setting the still heater** (changes the circulation and cooling power): only with strict limits, and
     only when wanted.
  - To know first: the lab PC is offline, so its clock drifts from the Proteox's; lining events up to the
    second needs a clock sync or a measured offset. What P1 to P6 are on this Proteox (the DECS GUI's labels).
- **Voltage measurements** (asked 2026-12-09; e.g. Hall sensors, reading V_diff): today the Signal Input is always
  read as a current through a current preamp (multiplied by `amp_sensitivity` in A/V, saved as I or dI/dV), so a
  voltage can't be measured. The MFLI's differential input is already a setting (`sigin_differential`). Needed:
  - a setting saying what is on the Signal Input: a current preamp (A/V), a voltage preamp (V/V), or nothing
    (the voltage read directly);
  - the saved column in volts: V for the DC, dV for the AC;
  - for four-terminal measurements (e.g. a Hall voltage with the current through the sample): the current read
    on the Current Input by a second demodulator at the same time, so each point has both, and R = dV/dI;
  - the check, the Setup box and the metadata saying which it is (the preamp's gain, as for the current today).
- **Time-resolved acquisition** (single-shot readout; covers MFLI DAQ streaming):
  [design_time_resolved.md](design_time_resolved.md). Its open questions need answering first. Separately, and
  simpler, and first: **continuous streaming** with subscribe and `poll()` (same document, last section), from two
  sources: the demodulators (`demods/n/sample`, at their `rate`) and the aux inputs directly
  (`auxins/0/sample`, both inputs, 15 MSa/s / 2^averaging), for drift, noise, telegraph noise, a charge sensor;
  as one long stream or a short stream at every point: a `Stream(...)` acquisition, one array per point
  (decided 2026-12-12; built against the simulated MFLI the same day, examples/streams.py). Step 1: the bench script `tools/stream_check.py`
  (losses, the highest rate kept up with, the real format of a sample): written 2026-12-12, to run in the lab; then instruments/mfli_stream.py fitted to what it prints (the fields of a sample).
- **Named roles, a second MFLI, virtual gates:** [design.md](design.md). First, **controls declared in one place**
  (agreed 2026-12-04: [design_controls.md](design_controls.md)): one declaration per control (its unit, limits, how
  it moves, where it is left, its safety class), read by the engine, the checks and make_safe.py. Stages 1 and 2
  done 2026-12-04: `engine/controls.py` (today's controls declared; the description's rules read them) and
  `engine/safe_order.py` (the start and the cleanup in order by kind, also for the queue's cleanup after a lost
  connection and the pre-flight's estimate); stage 2's lab check is above. Stage 3, lock-in settings as swept
  controls: done 2026-12-07, the amplitude, frequency, time constant, order and settle as axes
  (running_measurements.md, "Sweeping a lock-in setting"; `examples/lockin_axes.py`; the lab check is above).
  Stage 4, more outputs by name: done 2026-12-10 (running_measurements.md, "More outputs, by name";
  `examples/heater.py`; make_safe.py by kind; the lab check is above), except bias end values, deferred
  (design_controls.md, decision 22).
- **Keithley sourcemeters, a VNA:** when needed. The panel is ready for them (it follows the parts of a description,
  and each instrument brings its own group of settings and setup lines: design.md). What the ENGINE still needs
  for e.g. VNA reflectometry (S11 against frequency, no lock-in, gate or bias): array acquisitions (below); an
  acquisition class for the instrument (engine/acquire.py: one more class); ~~a measurement with no swept control~~
  (built 2026-12-04: `axes=[]`, a one-off reading); and its controls (e.g. a Keithley's voltage, the VNA's
  power) added to the controls the engine knows (today V_sd, V_g, field_z, T_mc, P_mc, time and the pulse's
  settings, declared in engine/controls.py and moved in the safe order by kind, engine/safe_order.py), with their
  limits; for an output of a new instrument, the code that moves it (stage 4 of design_controls.md and after).
- **The control panel (GUI)**, the current focus: a control panel, not a builder (the rules and the panels:
  [design.md](design.md), "How this leads to a GUI"). The steps, in order:
  1. ~~Settings out of `main.py`~~ into `my_setup/`, and the run itself into `engine/run.py` (done 2026-12-02).
  2. ~~A simulated mode~~: `python main.py --simulate` (done 2026-12-02; running_measurements.md). Possible later:
     a more interesting simulated device than a resistor (e.g. Coulomb peaks), for trying maps.
  2b. ~~One program at a time~~ (a run lock, safety.md; done 2026-12-02), and main.py's `operator`.
  2c. ~~The check on its own~~: `python main.py --check` (and `--json FILE`, which the Plan tab reads; done
     2026-12-02; engine/check.py, the same check a real run does first).
  3. **The panel's Plan and Pulses tabs** (no run needed). Done 2026-12-02: `python panel.py`, the Plan tab (the
     table, problems and warnings, summary and finish time, wiring, banner); 2026-12-03: an "ends at" column (also in
     the console's check), each pulse's full description under hover, and the panel made general (its columns are
     the parts of a description; each instrument's settings and setup only when the queue uses it; design.md). The
     timeline was dropped (2026-12-03: nothing the table doesn't show). To do: the user's verdict on the look (a
     pulsed queue not yet seen in the panel); the Pulses tab (each pulse as the gate sees it; low priority while the
     lines are unattenuated).
  4. ~~The Run and Log tabs~~ (done 2026-12-02: core/status.py publishes, gui/run_view.py shows; the values are the
     last SAVED, with when). Was: (read-only) the engine publishes its status (each measurement's state with the error
     if it stopped, progress, every control's last set and read value with its age, a pending question, the log),
     at most twice a second, never waiting for the panel. Console still the master.
  5. **The panel's controls:** ~~stop now, stop after this measurement~~ (done 2026-12-03: commands the run acts
     on, as Ctrl+C, once; tools/stop_after.py is the console's twin; safety.md); ~~make safe~~ (done 2026-12-03:
     make_safe.py --keep-open in a console of its own, only when the real instruments are free); ~~answering
     questions from the panel~~ (done 2026-12-03: read key by key in a real console, core/keyboard.py; type-ahead
     thrown away). Lab check: answering, Backspace and Ctrl+C at a question
     in the Anaconda Prompt, VS Code's terminal and Windows Terminal (if it misbehaves: `set
     LAB_SCRIPTS_PLAIN_INPUT=1` brings back plain typing; safety.md); ~~starting a run~~ (done 2026-12-03: the Plan
     tab's Start buttons open python main.py, or --simulate, in a console window of its own, kept open after the
     run; safety.md, "Starting from the panel"); ~~the confirmation screen from the panel~~ (done 2026-12-03: shown
     in full in the Run tab, Start the queue / q, for any run read key by key). Lab check: Start, then the
     confirmation screen answered from the panel, in the lab. ~~Notes appended to finished runs~~ (done
     2026-12-03: metadata `notes_after_run`, a line with the time per note; python tools/note.py and the Run tab's Add a
     note...; the notes before a run stay main.py's `notes`).
  - Once the viewer/controller panel is finished: **a checklist to work through using it**, like the lab test
    plans (lab_test_plan_round3.md), on the laptop (simulated) and then in the lab. It also covers a systematic
    check of everything else (the code, the docs, the new environment qcodes-2026-12), not only the panel.
  - Designed for from the start, built later: a **Live** tab (fast views of unsaved data: video-mode scans while
    tuning, time-resolved current, VNA traces; plottr can't refresh fast enough); controls published as a generic
    list (role, instrument, output, value, time), so a second MFLI, a VNA or Keithleys need no panel code;
    ~~the last status kept in a file~~ (done: after a crash the Run tab shows the last known state); ~~a version
    number in the status~~ (done); adding measurements to a running queue (each checked first).
  - Low priority: setting a control by hand through the code's ramps and limits (`python set.py V_g 0.3`); people
    will tune with LabOne anyway.
  - Alongside: **array acquisitions** (a whole trace per point, with QCoDeS's `ParameterWithSetpoints`), for
    the time traces above and later a VNA. Before building them: estimate the data volume in the pre-flight check,
    and decide how traces are stored (a map of traces can reach GBs in one SQLite file). Decided 2026-12-04: raw by
    default, with the size warning; the first trace source is likely a VNA (depending on practicalities), and both
    it and the MFLI's time traces are a few months away. Required: plottr opens them (checked before they are
    called done; InSpectra Gadget needn't open single points).
- **Analysis in InSpectra Gadget** (qcodes++'s offline plotter; outside this code, on the analysis laptop): a
  `.db` loader is being added to it, in a copy of qcodes++ (a run picker, and building the 2D grid from our data).
  It works with qcodes 0.52 (it opens the database read-only itself), but Gadget needs **matplotlib 3.10 or
  newer** (with 3.9 every 2D plot fails, `.dat` files too) and **Python 3.12 or newer**. Use copies of the
  databases: opening one also creates `.db-shm` and `.db-wal` files next to it. It runs in `qcodes-2026-12`:
  `gadget` (lab_pc_environment.md, "InSpectra Gadget").

## Housekeeping

- ~~**The scripts folder sorted by use**~~ (done 2026-12-12; README.md, "Where things are"): the occasional tools
  in `tools/` (`python tools/note.py` ...), and the instrument addresses in `my_setup/station_config.yaml`, so a
  new copy of the code never replaces a PC's addresses. **On the lab PC, once:** copy its
  `config/station_config.yaml` into `my_setup/` (a run says if it is missing).
- ~~**Publishing on GitHub**~~ (done 2026-12-04, private: github.com/jrseph/Lab-scripts). Checked first, every file
  in every commit: no secrets ever (decs_visa's `.env` was never committed), no data or logs, no laptop paths. The
  history was rewritten so every commit carries the GitHub "noreply" address (this repository's own git setting
  uses it for new commits) and `<lab user>` instead of the lab PC's user name (so every commit ID changed on
  2026-12-04: replace, don't merge, any older copy of the repository); MIT licence; `.env` and log files in
  `.gitignore`. Kept on purpose: the instruments' private addresses and serials (needed as configuration; not
  reachable from outside). **Before making it public:** check QMUL's rule on releasing research software (the
  licence's copyright line).
- **The iPS driver edits in site-packages** (edits 2 and 3, [lab_pc_environment.md](lab_pc_environment.md)):
  replace them with a project class in `instruments/`, as was done for the AWG, so a new environment works as
  installed. Not a priority: the edits are small, and easily made by hand.
- **decs_visa's command list edit** (lab_pc_environment.md, step 5): undo it if DECS is updated to 1.7 or later.
- ~~**`measurements/instrument_helpers/` moved**~~ into `instruments/` (done 2026-12-12).
- **Optional:** make the code an installable package (`pip install -e .`).
- **Undecided:**
  - whether `field_at_start` should be recorded when a run doesn't use the magnet (today only when the iPS is
    connected);
