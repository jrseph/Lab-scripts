# Roadmap

What is still to do, in one place (checked against the code on 2026-12-01). Tick or delete items as they are
done; anything not on this page is either built or was dropped. The design documents explain the planned
features in more detail; this page only lists them.

## Lab checks still to do

- **Setting the mixing chamber with new values** (round 3, T1, T3, T4, T4b): the setpoint read-back was made
  patient after round 3. A long queue with `T_mc` as the outer axis (as run on 2026-12-01) also covers T4b.
- **R6 again:** an AWG output left on is caught before the queue starts.
- **R8 and R9** (a lost MFLI connection): once the instruments have fixed addresses (below). Still not seen:
  whether zhinst's connection to the MFLI recovers within the same run.
- **E2 on a cold device:** `dc_shift=True` moves the pair of peaks by half the pulse height. E3 and E4 data
  taken, to analyse.
- **Round 3 items with no recorded result:** Q2 to Q5, R4, R5, R10, R11, T2, T5, T5b, T5c, T6. Record them in
  [lab_test_plan_round3.md](lab_test_plan_round3.md) or drop them here.
- **The magnet's Z rating:** `RATED_FIELD_Z = 8 T` in `config/mips_config.py` is from memory; confirm it against
  the datasheet.

## Code

- **Pre-flight time estimates: say what they count.** The estimate covers the predictable waits (lock-in
  settling, voltage ramps, magnet ramps and pauses, and the minimum stable time at each temperature), not the
  time the fridge takes to reach a new temperature, nor the instruments' communication per point. The
  confirmation screen should say so plainly, so a long estimate is read as a lower bound.
- **Save the measurement's description in the metadata** (the `Sweep` as JSON), so any run can be repeated
  exactly, as [design.md](design.md) planned. Today the instrument settings and the axes are saved, but not
  the description itself.
- **Progress bar and log messages:** wrap the sweep loops in `tqdm.contrib.logging.logging_redirect_tqdm`, so
  log lines during a sweep don't break the progress bar.
- **The AWG's output path in AWG mode:** the 0.75 Vpp limit assumes DC High BW, which the code only sets in
  function-generator mode. Set or check the path when a waveform is assigned.
- **`sigout.add` unreadable:** if `setup_mfli` can't read it, it sets it anyway without the Aux In check. Refuse
  instead when the sigout is on.
- **Library internals the code relies on** (work today, may break on an update; the tests catch most of it):
  - `core/reconnect.py` wraps every instrument's `write_raw`/`ask_raw` and every zhinst parameter at run time,
    and reads QCoDeS's private `_address`;
  - the switch-heater check on the older iPS driver calls its private `_param_getter`;
  - `instruments/awg5204.py` presents the AWG5204 to the driver as a 5208 (`as_5208`).

## New features

- **Fixed (static) addresses for all instruments,** then `station_config.yaml` updated and R8/R9 repeated. Keep
  the Proteox on its own network (see [hardware_notes.md](hardware_notes.md)).
- **Temperature as a condition** (`condition=`: wait for the fridge without setting it):
  [design_proteox.md](design_proteox.md).
- **Other Proteox temperatures** (e.g. the still, the cold plate, the pulse-tube stages), not just the mixing
  chamber: in the metadata and as `Temperature(...)` acquisitions. Needs the decs_visa commands for them.
- **`T_mc` / `P_mc` as events** on a time axis (`At(...)`; only `V_sd` and `V_g` today).
- **Time-resolved acquisition** (single-shot readout; covers MFLI DAQ streaming):
  [design_time_resolved.md](design_time_resolved.md). Its open questions need answering first.
- **Named roles, a second MFLI, virtual gates:** [design.md](design.md).
- **Keithley sourcemeters, a VNA:** when needed.
- **A GUI:** the plan for this comes later. The engine already never prints or asks directly, so a GUI can
  replace the console.

## Housekeeping

- **Before publishing on GitHub:** check the repository for instrument addresses, host names, personal paths and
  the commit author details, add a licence, and keep decs_visa's `.env` (it holds the DECS password) out of it.
- **The iPS driver edits in site-packages** (edits 2 and 3, [lab_pc_environment.md](lab_pc_environment.md)):
  replace them with a project class in `instruments/`, as was done for the AWG, so a new environment works as
  installed.
- **decs_visa's command list edit** (lab_pc_environment.md, step 5): undo it if DECS is updated to 1.7 or later.
- **Move `measurements/instrument_helpers/`** to a clearer place (it holds the MFLI outputs and readout, the
  magnet and the fridge control, used by the engine).
- **Optional:** make the code an installable package (`pip install -e .`).
- **Undecided:**
  - the step size `make_safe.py` uses for an output whose role it doesn't know (1 mV today: slow);
  - whether `field_at_start` should be recorded when a run doesn't use the magnet (today only when the iPS is
    connected);
  - whether to warn when `database_path` is in a synced folder such as OneDrive (SQLite and syncing don't mix).
