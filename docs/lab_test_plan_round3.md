# Lab test plan, round 3: this version on the lab PC, and the Proteox

**Status (2026-12-01):** done on 2026-11-30, apart from the items listed in [roadmap.md](roadmap.md) ("Lab
checks still to do"). The results, and the fixes they led to, are under each part's **Result**.

This round brings the newest version of the code to the lab PC and tries what is new since round 2:

| Part | What | Needs | Time |
|---|---|---|---|
| **P** | Set-up on the lab PC: the code, the new Python environment, decs_visa | the lab PC | ~1 h |
| **Q** | The Proteox, read-only: `python proteox_check.py` | DECS in remote mode | ~20 min |
| **R** | What is new, with the instruments: the fridge in the metadata, time axes and events, the temperature as a measurement, an unattended queue that goes on after a measurement stops, riding out a lost connection | dummy device, the fridge cold (any temperature) | ~2 h |
| **T** | Setting the mixing chamber: by hand first (`proteox_set_check.py`), then in measurements | the fridge cold, at base; the DECS GUI in view; dummy device | ~2 h (mostly waiting) |
| **S** | Left from round 2: A7 and E2 | as in round 2 | as in round 2 |

Do **P**, then **Q**, then **R** and **T** (T after Q; R and T in either order). **S** whenever convenient.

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
- **Setting the mixing chamber** (added 2026-11-26): `T_mc` (the setpoint, K) or `P_mc` (a heater power, W),
  held or as the outer axis, with an end value or `"off"`; each step waits until the temperature is stable
  (`temperature_settle` in main.py). Examples: `examples/temperature.py`.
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
- **Only Part T changes the fridge** (the mixing chamber setpoint or heater; never above 1.5 K); everything else
  only reads it. While the code is connected, decs_visa holds control of DECS, so the GUI can't take control
  until the run ends (it still shows what DECS is doing).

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
- [x] **P5. decs_visa** (lab_pc_environment.md, "decs_visa, for the Proteox", steps 1 to 4): its folder on the lab
      PC; `.env` filled in (it holds the WAMP password: never in a zip or an email); `decs_visa_folder` in
      `config/station_config.yaml` set to its `src` folder (now `~\Documents\decs_visa\src`, `~` being the lab PC
      user's folder: change it if you put it elsewhere); DECS in **remote** mode with no other user holding control.
      The network (done 2026-11-26): a USB-Ethernet adapter to the Proteox's **LAN** port, on automatic
      addressing; `WAMP_ROUTER_URL=ws://192.168.1.254:8080/ws`; the Proteox NOT on the instrument switch.
- [ ] **P6. decs_visa's command list** (lab_pc_environment.md, step 5): in `src\decs_visa_tools\command_parser.py`,
      `Proteox_cmd_uri` changed to `Proteox_cmd_uri_v0` (DECS 0.5.1 needs it to set anything).

**Result:**

---

## Part Q — The Proteox, read-only

- [x] **Q1. `python proteox_check.py`** (from `scripts`). The summary at the end:
      - `decs_visa set-up: OK` (or what is missing);
      - `connection: DECS <version> on <serial>, after N s` (the first connection waits while decs_visa takes
        control: up to a minute);
      - five readings in mK, one second apart, and `background reader, 10 s: 10 of 10 checks had a reading`;
      - `disconnected`.
      Summary (2026-11-26): DECS 0.5.1.1312 on decs-5579d1, after 3.7 s; 5 readings; 10 of 10 in the background.
- [ ] **Q1b. Again, with this version** (after P6): the summary also has `T_mc_setpoint: ... mK`, `P_mc: ... uW`
      and `setting: allowed`. If either reading says `failed`, send me the summary and `decs_visa.log`: setting
      reads them back, so it needs them. T_mc_setpoint: ______ P_mc: ______ setting: ______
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
      the MFLI changes**. In plottr: 121 points of `T_mc` against `time`, and `T_mc_time` up to ~10 s behind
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
      about **10 s**, then plug it back. Expected: "mfli is not answering ... Trying again for up to 180 s", then
      "mfli is answering again, after ... s"; both measurements complete, no point is missing, and the first
      dataset's metadata has `instrument_dropouts`. If instead the error shows something else (or nothing
      recovers), send me the console text: this is the one thing about reconnecting I couldn't check offline.
      Result (2026-11-30): the MFLI came back with a NEW address (it picks its own 169.254.x.x), so it couldn't be
      found again. Repeat R8 and R9 once the instruments have fixed addresses (planned). The retry time is now
      3 minutes (was 1).
- [ ] **R9. A longer drop: connected again and made safe.** The same queue, `unattended = True`. Unplug the cable
      for about **4 minutes**. Expected: after 3 minutes, "mfli has not answered for 180 s"; the first measurement stops;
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

**Result (2026-11-30):**
- R1 to R3 work. At first, DECS answering slower than 10 s made the code restart decs_visa again and again
  (until readings were unavailable for ~7 min), and `T_mc_time` showed gaps of up to ~20 s. Fixed: it now waits
  up to 60 s for a reply, and closes without restarting. Since then: e.g. "60 replies, median ~5 s, 95 % within
  11 s, slowest 11.1 s": DECS gives a new reading about every 5 s (the docs and the pre-flight warning now say so).
- R6, R7 (with the function generator): an AWG output left ON was only caught when the pulsed measurement
  started; the measurements before it ran with the gate pulsed. Fixed: it is checked before the queue starts,
  whenever `awg_lines` connects the AWG to a gate (switch it off, or quit). Worth repeating R6.
- A mode switch (AWG <-> function generator) can take a couple of minutes: it is now allowed 5 minutes.
- R8: the MFLI came back with a new address, so it couldn't be found again (see R8). Repeat R8 and R9 once the
  instruments have fixed addresses. The retry time is now 3 minutes.
- The pre-flight table marked the first measurement's lock-in settings with `*` when it used a preset: fixed
  (the first row has nothing to compare with).

---

## Part T — Setting the mixing chamber

The fridge at base, the DECS GUI in view (it shows the setpoint, the heater and the loop even while decs_visa has
control). Values well within the fridge's normal range: never above 1.5 K (the code refuses it anyway). If DECS
refuses a setting, decs_visa ends its session (expected), the code says "DECS refused ..." and the next reading
reconnects: send me the summary and `decs_visa.log`.

- [ ] **T1. By hand, a setpoint.** `python proteox_set_check.py --setpoint 0.05` (50 mK). It shows the state now,
      asks (type y), sends it and reads it back, then shows T_mc every 5 s for 5 minutes. Expected: `sent T_mc =
      0.05 K: reads back 0.05 K`; the GUI shows the setpoint at 50 mK, the loop on, the heater working; T_mc rises
      towards 50 mK. At the end, type **s** (the setpoint back as before) or **o** (the heater off), and check the
      GUI follows. Write down what the GUI showed for the loop and the heater (mode, range), before and after:
      ______
- [ ] **T2. By hand, a heater power.** `python proteox_set_check.py --power 1e-6` (1 uW; within
      `device_limits["P_mc"]`). Expected: reads back 1e-06 W; the GUI shows the heater at 1 uW and NOT in the loop
      (open loop); T_mc rises slightly. At the end, **o**: the GUI shows the heater off. ______
- [ ] **T3. A measurement at a held temperature.** `iv_at_100mK` from `examples/temperature.py` on the dummy
      device, with `hold={"V_g": 0.0, "T_mc": 0.05}`, `end={"V_g": 0.0, "T_mc": "off"}`, round 2's quick IV values,
      and `temperature_settle={"stable_for": 60}`. Expected: the confirmation screen says "sets the fridge: T_mc
      0.05 K, then the heater off if it completes"; the log says "Fridge: mixing chamber setpoint to 0.05 K,
      before anything else moves", then "waiting until T_mc stays within 1 mK", then "T_mc stable at 50 mK (after
      ...)"; **only then** the gate and bias move (watch LabOne). After the IV: "Mixing chamber heater off". In
      plottr: a `T_mc` column (about 50 mK); the metadata: `T_mc_setpoint` 0.05, `T_mc_steps` (how long it took),
      `T_mc_end` off. Time to stable: ______
- [ ] **T4. Temperature as the only axis.** `signal_vs_T` from `examples/temperature.py` with
      `values=[0.03, 0.05, 0.07]` and `temperature_settle={"stable_for": 60}` (the dummy device: the signal won't
      change, that's fine). Expected: three points, each after "T_mc stable at ..."; `T_mc_setpoint` 0.03, 0.05,
      0.07 and `T_mc` close to each; the heater off at the end. Note how long each step took (`T_mc_steps`):
      ______ (this tells me what to put in the time estimates).
- [ ] **T4b. Temperature as the outer axis, a sweep inside.** `gate_trace_vs_T` from `examples/temperature.py`
      with `values=[0.03, 0.05]` (T_mc, outer), the gate `lin(0.2, 0.3, 11)` (inner), `pause=0`,
      `end={"V_g": 0.2, "T_mc": 0.03}`,
      `temperature_settle={"stable_for": 60}` and round 2's quick `"dIdV"` preset. Expected: the confirmation
      screen says "sets the fridge: T_mc 0.03 to 0.05 (2 steps) K, then 0.03 K if it completes"; at each
      temperature, "T_mc stable at ..." and only then that line's 11 gate points (the bias stays on between the
      lines, as for a field sweep); in plottr a 2 x 11 map with `T_mc_setpoint` and `V_g` as axes, plus `T_mc` at
      every point; at the end the setpoint goes back to 30 mK (the GUI shows it) and the metadata has
      `T_mc_end` 0.03. ______
- [ ] **T5. A stop while waiting.** T3 again with `"T_mc": 0.08`; press **Ctrl+C** while it is waiting for
      T_mc to be stable. Expected: "the mixing chamber heater has been left as it is"; the GUI still shows the
      setpoint at 80 mK (the code did NOT turn it off); nothing else had moved. Then set it back by hand
      (`python proteox_set_check.py --setpoint ...`, then **o** or **s**, or in the GUI once the run has ended).
- [ ] **T5b. A held field (added 2026-11-30).** `iv_at_1T` from `examples/magnet.py` with a small field (e.g.
      `"field_z": 0.05`, `end={"V_g": ..., "field_z": 0.0}`; the switch heater on, as for any field sweep). Expected:
      "Field to 0.05 T" before the gate and bias move; the IV; then the ramp back to 0. The metadata has `field_z`
      0.05 and `field_z_measured` close to it. Ctrl+C during the IV: the magnet HOLDS where it is (no ramp back).
- [ ] **T5c. The field swept with the temperature held.** `gate_trace_vs_field_at_100mK` from `examples/magnet.py`
      with a few small fields (e.g. `lin(0.0, 0.1, 3)`), `"T_mc": 0.05` and `temperature_settle={"stable_for": 60}`.
      Expected: the first field ramps BEFORE the setpoint is sent; after each field step, "waiting until T_mc stays
      within ..." again; `T_mc_steps` lists "again after the field step to ... T" for each step. How long did T_mc
      take to recover after a step? ______
- [ ] **T6. Optional: not stable in time.** T3 with `temperature_settle={"stable_for": 60, "timeout": 120,
      "tolerance_percent": 0.01, "tolerance_K": 1e-6}` (a tolerance it can't meet). Expected, after 2 minutes: the
      question "hasn't been stable at 50 mK ...", w / g / a. Type **g**: the IV runs; the metadata has
      `T_mc_went_on_unstable` 1.

**Result (2026-11-30):** a new setpoint failed its read-back: DECS takes a few seconds to show it, and the code
read it back at once, so the measurement stopped. The temperature loops themselves were tested with repeated
values (e.g. `[0.03, 0.03, 0.03]`) and worked. Fixed: the read-back now waits 1 s, then tries every 2 s for up to
30 s, and the setting is sent again (3 times in all) before giving up. **To repeat:** T1, T3, T4, T4b with
different values.

---

## Part S — Left from round 2

- [ ] **A7** (`aux_dc_add` with the sigout on): as in lab_test_plan_round2.md.
- [ ] **E2** (`dc_shift=True` moves the pair of peaks by half the pulse height): as in lab_test_plan_round2.md.
- [ ] Optional: E3, E4; the run times of Part D against the estimates.

**Result:**

---

## What to bring back

1. This page with the results filled in (a photo is fine).
2. The proteox_check summaries (Q1, Q1b, Q3) and proteox_set_check summaries (T1, T2), with what the DECS GUI
   showed; decs_visa's two log files if anything failed.
3. The console text of anything unexpected, **complete**, and the run's log file.
4. A photo of the confirmation screen for R2 and R6.
