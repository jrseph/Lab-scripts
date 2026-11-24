# Lab test plan, round 3: this version on the lab PC, and the Proteox

This round brings the newest version of the code to the lab PC and tries what is new since round 2:

| Part | What | Needs | Time |
|---|---|---|---|
| **P** | Set-up on the lab PC: the code, the new Python environment, decs_visa | the lab PC | ~1 h |
| **Q** | The Proteox, read-only: `python proteox_check.py` | DECS in remote mode | ~20 min |
| **R** | What is new, with the instruments: the fridge in the metadata, time axes and events, the temperature as a measurement, an unattended queue that goes on after a measurement stops, riding out a lost connection | dummy device, the fridge cold (any temperature) | ~2 h |
| **S** | Left from round 2: A7 and E2 | as in round 2 | as in round 2 |

Do **P**, then **Q**, then **R**. **S** whenever convenient (with the new version or the old).

**What is new since round 2** (docs/running_measurements.md has the details):
- **Unattended queues go on** after a measurement stops (an error, or a question's safe answer), if everything
  was left safe. They still stop if the cleanup didn't complete, if a field sweep had started, or on Ctrl+C.
  Attended queues stop on any error, as before.
- **What is acquired:** `acquire=[Demod(), Temperature("T_mc")]` adds the mixing chamber temperature at every
  point. Left out, a measurement acquires `[Demod()]`: exactly what it always has.
- **Time as an axis:** `Axis(control="time", every=1.0, duration=600)`, and **events** on it
  (`At(30.0, set={"V_sd": 1e-3})`).
- **Measurements that don't use the MFLI** (e.g. only the temperature) leave the bias and gate exactly as they are.
- **The fridge in every run's metadata** (`fridge_T_mc_start`, `decs_version`) with `read_fridge = True`.
- **A lost connection** to the MFLI, AWG or iPS: each command is tried again for up to a minute; after that the
  instrument is connected again and the outputs made safe on the new connection.
- **Gone:** the start-up prompts' leftovers (`config/utils.py`, `config/last_config.yaml`, `config/old_configs/`),
  unused since main_classic.py was removed.

Tick each box, and write what you saw after **Result:**, especially anything unexpected.

**Golden rules** (as in round 2)

- Use the **dummy device** for Part R (1 MΩ bias resistor, SR570 at 1e-7 A/V, the gate into 1 MΩ or a scope).
- Use a **separate test database** (`database_path` = e.g. `...\code_tests_round3.db`, `experiment_name =
  "code_tests"`). Put your real values back afterwards.
- Keep **LabOne open** on the MFLI's outputs, and the **DECS GUI** in view for Parts Q and R.
- If anything looks wrong: **Ctrl+C**, then `python make_safe.py`. Send me the **whole** console text and the
  run's log file (in the `_logs` folder next to the database). For the Proteox, also `decs_visa.log` and
  `decs_visa_console.log` from decs_visa's `src` folder.
- **Nothing in this round can change the fridge:** the code only reads it. But while the code is connected,
  decs_visa holds control of DECS, so the GUI can't take control until the run ends.

---

## Before going to the lab (on the laptop)

- [ ] **L1. The tests:** `python tests/run_all.py` from `scripts`: **"N/N test files passed"**.
- [ ] **L2. The new environment** ([lab_pc_environment.md](lab_pc_environment.md), "Building it" and "Copying
      it"): `conda create`, `pip install -r requirements.txt`, the **three iPS driver edits** in the new
      environment's copy, the tests in it, then `conda pack`. It has the two packages decs_visa needs (autobahn
      24.4.2, python-dotenv), which the lab PC's current environment probably doesn't.
      (`zhinst-core` must match the MFLI's LabOne version: if you know the lab PC's version, set it in
      `requirements.txt` first; otherwise check in P3.)
- [ ] **L3. decs_visa:** download it (github.com/decs-visa/_decsvisa: `git clone`, or the green "Code" button,
      "Download ZIP").
- [ ] **L4. The code:** zip the whole `lab_scripts_fridge` folder as usual (it holds no passwords).

---

## Part P — Set-up on the lab PC (nothing moves)

- [ ] **P1. The code into a NEW folder**, next to the old one (e.g. `lab_scripts_fridge_round3`), rather than over
      it: files removed in this version would otherwise stay, and the old folder stays as a fallback.
- [ ] **P2. main.py.** This version's main.py has new lines (the imports, `read_fridge`, `acquire_always`, and a
      changed block at the end), so start from **the new main.py** and copy into it, from your lab copy, the values
      you have changed: `database_path`, the names, `extra_metadata`, `wiring`, `dividers`, `amp_sensitivity`,
      `awg_lines`, `magnet_setup`, `voltage_steps`, `device_limits`, `lockin`, `lockin_presets`, `pulses`,
      the queue and `unattended_answers`.
- [ ] **P3. The environment:** unpack it as in lab_pc_environment.md (keep the old one). Check `zhinst-core`:
      `pip show zhinst-core` in the old environment and in the new one must give the same version (or one that
      matches the MFLI's LabOne). Then, in the new environment, from `scripts`: `python tests/run_all.py`.
      Old version: ______ New version: ______ Tests: ______
- [ ] **P4. The instruments connect** in the new environment, before anything else: run main.py with round 2's
      quick IV queue on the dummy device and **quit at the confirmation screen** (type q). It connects the MFLI
      (and the iPS/AWG if the queue uses them) and moves nothing.
- [ ] **P5. decs_visa** (lab_pc_environment.md, "decs_visa, for the Proteox", steps 1 to 4): its folder on the lab
      PC; `.env` filled in (it holds the WAMP password: never in a zip or an email); `decs_visa_folder` in
      `config/station_config.yaml` set to its `src` folder (now `C:\Users\<lab user>\Documents\decs_visa\src`:
      change it if you put it elsewhere); DECS in **remote** mode with no other user holding control.

**Result:**

---

## Part Q — The Proteox, read-only

- [ ] **Q1. `python proteox_check.py`** (from `scripts`). The summary at the end:
      - `decs_visa set-up: OK` (or what is missing);
      - `connection: DECS <version> on <serial>, after N s` (the first connection waits while decs_visa takes
        control: up to a minute);
      - five readings in mK, one second apart, and `background reader, 10 s: 10 of 10 checks had a reading`;
      - `disconnected`.
      A warning that DECS's version is older than 1.7 is expected. Summary: ______
- [ ] **Q2. Control comes back.** While Q1 runs, the DECS GUI shows that remote control is held (by
      `API_Controller_1`); after it, the GUI can take control again.
- [ ] **Q3. Again, twice.** Run Q1 again straight away: it works the same (decs_visa was stopped properly). Then
      `python proteox_check.py --keep`, and once more without `--keep`: the second says decs_visa, started by an
      earlier run, is still running and is used (then stopped).
- [ ] **Q4. Optional: a refusal on purpose.** Put DECS in local mode, run Q1: it fails, and the summary quotes
      decs_visa's log ("not in remote control mode"). Back to remote.
- [ ] **Q5. Optional: 10 minutes.** `python proteox_check.py --background 600`: every check had a reading. Any
      line in the console about reconnecting: copy it for me.

**Result:**

---

## Part R — What is new, with the instruments (dummy device)

Set `read_fridge = True` in main.py for this part.

- [ ] **R1. An ordinary measurement, as before.** Round 2's quick IV queue. Data as in round 2 (I = V/R). The
      confirmation screen has a `Fridge: connected (DECS ...), T_mc ... mK` line, and says "Attended: ... If a
      measurement stops with an error, the whole queue stops." In plottr-inspectr, the dataset's metadata has
      `fridge_T_mc_start` (in K) and `decs_version`. During the run the DECS GUI can't take control; after it, it can.
- [ ] **R2. The temperature on its own, against time.** The queue: `heating` from `examples/against_time.py`, with
      `duration=120`. The confirmation screen lists it as "(doesn't use the lock-in)", with "acquires:
      Temperature(T_mc) (the MFLI isn't used: ...)" and "Instruments needed: proteox". In LabOne, **nothing on
      the MFLI changes**. In plottr: 121 points of `T_mc` against `time`, and `T_mc_time` about 0 to 1 s behind
      `time`. The metadata: `T_mc_missing` 0, `time_points_late` 0 (or very few).
- [ ] **R3. A bias step at a given time (an event).** `joule_heating` from `examples/against_time.py`, shortened for
      the dummy device: `duration=60`, `events=[At(10.0, set={"V_sd": 1e-3}), At(40.0, set={"V_sd": 0.0})]`. In
      plottr: the current steps to 1 nA at 10 s and back to 0 at 40 s (1 mV across 1 MΩ), and so does the `V_sd`
      column. The metadata: `event_1_started_s` close to 10.0 and `event_2_started_s` close to 40.0, and
      `events` listing both. The pre-flight check warns that points come faster than the fridge's readings
      (expected).
- [ ] **R4. A gate trace every minute (time as the outer axis).** `gate_trace_vs_time` from
      `examples/against_time.py` with `every=60, duration=180` and 11 gate values (`lin(0.2, 0.3, 11)`), with
      round 2's quick `"dIdV"` preset (0.1 s x 10: each line takes about 15 s): four lines, at `time` about 0, 60,
      120 and 180 s, and `time_points_late` 0. (With a slower preset, a line longer than 60 s is followed straight
      away by the next, and counted as late: also fine.)
- [ ] **R5. The temperature with the lock-in.** Round 2's quick IV with `acquire=[Demod(), Temperature("T_mc")]`
      (or `acquire_always = [Temperature("T_mc")]`): a `T_mc` column next to `I`; `T_mc_missing` 0.
- [ ] **R6. Unattended: the queue goes on after a measurement stops.** `unattended = True`, and a queue of three:
      the quick IV, the same IV with `pulse="bench"`, and the quick IV again (round 2's Part C set-up: the bench
      pulse, the bench `awg_lines`, the AWG into the scope). **Before starting, switch the AWG's channel 1 output
      ON by hand.** Expected: measurement 2
      is refused before anything moves ("...output is already on..."), and the summary says: 1 completed, 2
      stopped (the reason), 3 completed. The log has "the queue goes on with measurement 3 (unattended)".
- [ ] **R7. The same, attended.** `unattended = False`, the same queue, the AWG output on again: measurement 2
      stops it, and 3 is skipped. Switch the AWG output off afterwards (or `python make_safe.py`).
- [ ] **R8. A short drop of the MFLI's connection.** A queue of two of the quick IVs, the first with ~60 points
      (e.g. `lin(-2e-3, 2e-3, 61)`), attended. Halfway through the first, unplug the MFLI's Ethernet cable for
      about **10 s**, then plug it back. Expected: "mfli is not answering ... Trying again for up to 60 s", then
      "mfli is answering again, after ... s"; both measurements complete, no point is missing, and the first
      dataset's metadata has `instrument_dropouts`. If instead the error shows something else (or nothing
      recovers), send me the console text: this is the one thing about reconnecting I couldn't check offline.
- [ ] **R9. A longer drop: connected again and made safe.** The same queue, `unattended = True`. Unplug the cable
      for about **90 s**. Expected: after a minute, "mfli has not answered for 60 s"; the first measurement stops;
      once the cable is back, "Connecting to mfli again...", then "everything is safe now, on the new connection"
      (in LabOne: bias at 0 V and off, the gate at its end value); the second measurement runs. If the cable is
      still out when it tries, the queue stops instead, and the log says to check by hand: also fine (then
      `python make_safe.py`).
- [ ] **R10. Optional: the iPS.** If the iPS hangs again during a run, note whether "mips is not answering" appears
      (a timeout, ridden out as above), or whether the run just waits: that tells me whether its hangs ever end.
- [ ] **R11. Optional: the fridge lost during a run.** Start R2 again (`duration=300`); after a minute, put DECS
      in local mode for about 30 s, then back to remote. Expected: a warning that the readings stopped, `NaN`
      points for that time (a gap in plottr), then "readings are back"; the run completes, and `T_mc_missing`
      counts the gap. If decs_visa can't take control again within its limits, the rest of the run is NaN but it
      still completes: tell me which happened.

**Result:**

---

## Part S — Left from round 2

- [ ] **A7** (`aux_dc_add` with the sigout on): as in lab_test_plan_round2.md.
- [ ] **E2** (`dc_shift=True` moves the pair of peaks by half the pulse height): as in lab_test_plan_round2.md.
- [ ] Optional: E3, E4; the run times of Part D against the estimates.

**Result:**

---

## What to bring back

1. This page with the results filled in (a photo is fine).
2. The proteox_check summaries (Q1, Q3), and decs_visa's two log files if anything failed.
3. The console text of anything unexpected, **complete**, and the run's log file.
4. A photo of the confirmation screen for R2 and R6.
