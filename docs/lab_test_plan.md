# Lab test plan: checking the new code on the real setup

> **Round 1** (November 2026; done except Stages 6, 8, 9 and 10). What is still to check, including those
> stages and everything built since, is in **[lab_test_plan_round2.md](lab_test_plan_round2.md)**.

## Re-check after the fixes (from the first lab test, November 2026)

Quick checks of what changed, on the dummy device. The stages below are the full plan.

- [ ] **plot_x:** a charge stability with `plot_x="V_g"` shows V_g on the x axis in plottr (and `"V_sd"` gives V_sd).
- [ ] **aux to manual:** put aux1 in a demodulator mode in LabOne, then use it (e.g. move the gate to aux1).
      With its output near 0 it switches to manual by itself; with a larger output it asks (s / a).
- [ ] **Gate outside its limits, [r]:** one [r] is enough: it ramps to the limit and goes ahead.
- [ ] **AWG folder:** set `wfmx_folder` (station_config.yaml) to a new folder name, run `python awg_check.py`:
      the folder is created on the AWG and the upload works. (Then set it back, or keep the new one.)
- [ ] **'add' with the sigout on:** sigout on at 0 V in LabOne, Aux In 1 at 0 V, then a queue with the
      `aux_dc_add` wiring: it changes `add` by itself. With 1 V on Aux In 1, it refuses with a reason.
- [ ] **unattended_answers:** `unattended = True`, `unattended_answers = {"gate_outside_limits": "r"}`, aux0 at
      7 V: the confirmation screen lists the answer, and the queue ramps the gate to 6 V and runs.
      A typo in the question id is refused before anything connects.

**Result:**

---

Work through the stages **in order**: each one only uses things the earlier ones have shown to work.
Tick each box, and write what you saw in the space after **Result:**, especially anything unexpected.
Stages 1–4 need about half a day. Stages 5–10 can each be done separately, when convenient (9 after 7;
10 only with a cold device).

**Golden rules for the whole plan**

- Use a **dummy device** (resistors, see below) throughout; no real device. (Stage 7, the AWG, needs no device at all.)
- Use a **separate test database**: in `main.py` set `database_path` to a new file
  (e.g. `...\code_tests_2026_11.db`) and `experiment_name = "code_tests"`.
- Keep **LabOne open** on the MFLI's outputs (sigout and auxouts) the whole time. It is your independent
  view of what the code is really doing.
- If anything looks wrong: **Ctrl+C**, then run `python make_safe.py` if the outputs aren't safe.
  Copy the **whole** console text (tracebacks included) into a text file for me.
- `main_classic.py` is unchanged. If the new `main.py` misbehaves, you can still measure with it.

**The dummy device**

| Connection | What to put there |
|---|---|
| Bias line (after the 1000:1 divider) → current preamp input | **1 MΩ** resistor (expected: 1 mV gives 1 nA) |
| Gate (aux0) | **1 MΩ to ground**, or just an open BNC with a T-piece to a scope / DMM |
| Preamp | SR570 at **1e-7 A/V** (= `amp_sensitivity` in `main.py`), output into sigin |

---

## Stage 0 — Before going to the lab (on the laptop)

- [ ] `python tests/run_all.py` from `scripts`: **every test file passes** (the last line says "N/N test files passed").
- [ ] Zip and copy the whole `lab_scripts_fridge` folder to the lab PC as usual.
- [ ] Print this page, or have it open on another screen.

**Result:**

---

## Stage 1 — The lab PC, with nothing moving

**1.1 The environment.** On the lab PC, from `scripts`: `python tests/run_all.py`

- [ ] 13/13 pass. (The AWG simulator test is just *skipped* if `pyvisa-sim` isn't installed there; that's fine.)
- [ ] If anything fails, stop and send me the output: the lab environment differs from the laptop's.

**1.2 The pre-flight check refuses a bad queue, without connecting anything.**
Temporarily change the queue's IV sweep to `hold={"V_g": 7.0}` (beyond the ±6 V limit), then `python main.py`.

- [ ] It prints `PRE-FLIGHT CHECK ... PROBLEM: This run would set the gate to 7 V ...` and stops.
- [ ] Nothing was connected: no "Connected to" lines, and nothing changes in LabOne.
- [ ] Put the value back.

**1.3 A deliberate typo is caught.** Change `"amplitude"` in `lockin` to `"amplitud"`.

- [ ] `[ERROR] lockin: unknown setting 'amplitud'. Did you mean 'amplitude'?`, and it stops. Put it back.

**Result:**

---

## Stage 2 — Basic measurements on the dummy device (MFLI only, `standard` wiring)

Use small, quick sweeps with a short time constant, so each run takes a minute or two.
For example, use this as the whole queue:

```python
lockin_presets = {
    "current": {"frequency": 0,    "time_constant": 0.01, "order": 4, "settle": 10},
    "dIdV":    {"frequency": 79.0, "time_constant": 0.1,  "order": 4, "settle": 10},
}
queue = [
    Sweep(name="test_IV_DC", axes=[Axis(control="V_sd", values=lin(-2e-3, 2e-3, 21))],
          hold={"V_g": 0.5}, end={"V_g": 0.0}, lockin="current"),
]
```

**2.1 First run on this PC: the re-cabling check.** `python main.py`

- [ ] It says `WIRING NOT YET CONFIRMED ON THIS PC`, shows the outputs, and offers c / r / a.
- [ ] Type **c**. The next time you run it, it should say `Wiring unchanged since it was confirmed on ...`.

**2.2 The confirmation screen.**

- [ ] It shows the wiring, the setup, one settings row (DC, 0.01 s, order 4, 10 tc, 99%), and a duration.
- [ ] Type **q**: it stops, and **nothing has changed in LabOne**.
- [ ] Run again and press **Enter**.

**2.3 The DC IV sweep.**

- [ ] In LabOne: the gate (aux0) ramps to 0.5 V in 50 mV steps **before** the sigout switches on.
- [ ] The sigout switches on at 0 V. Moves bigger than 1 mV at the device (e.g. the first ramp to −2 mV) go in
      1 V steps at the output; between sweep points (0.2 mV apart) each move is a single 200 mV step.
- [ ] At the end: the bias goes back to 0 and the output switches off; **then** the gate goes to 0 V.
- [ ] In plottr: a straight line, **I = V/1 MΩ**, i.e. +2 nA at +2 mV. **Check the sign**: positive bias
      should give positive current. (This is the outstanding "DC sign" check.)
- [ ] Note the actual time in the queue summary against the pre-flight estimate (for the per-point overhead).

**2.4 Lock-in dI/dV.** Change the queue item to `lockin="dIdV"`, with the name `test_IV_AC`.

- [ ] In LabOne: the oscillator is at 79 Hz and the AC amplitude is 30 mV at the sigout (= 30 µV × 1000)
      **before** the sweep starts.
- [ ] In plottr: **dIdV = 1e-6 S** (1/1 MΩ), flat across the sweep. If it comes out √2 or 2 times off,
      tell me. (This checks the peak/RMS convention, the outstanding "√2 check".)

**2.5 The same measurement through `main_classic.py`.** Run the DC IV with the same values.

- [ ] Same data as 2.3, to within the noise. The metadata should match too, apart from the new entries.

**2.6 Gate trace and charge stability.**

```python
queue = [
    Sweep(name="test_gate_trace", axes=[Axis(control="V_g", values=lin(0.0, 1.0, 21))],
          hold={"V_sd": 1e-3}, end={"V_g": 0.0}, lockin="dIdV"),
    Sweep(name="test_charge_stability",
          axes=[Axis(control="V_g", values=lin(0.0, 0.4, 5)), Axis(control="V_sd", values=lin(-1e-3, 1e-3, 5))],
          end={"V_g": 0.0}, plot_x="V_g"),
    Sweep(name="test_charge_stability_zigzag",
          axes=[Axis(control="V_g", values=lin(0.0, 0.4, 5)), Axis(control="V_sd", values=lin(-1e-3, 1e-3, 5), zigzag=True)],
          end={"V_g": 0.0}, plot_x="V_g"),
]
```

- [ ] Gate trace: constant dI/dV (the resistor doesn't care about the gate), and the gate ends at 0 V.
- [ ] Charge stability: in plottr, V_g is on the x axis by default (plot_x="V_g").
- [ ] Zigzag: same picture; in LabOne the bias doesn't fly back to −1 mV between lines.
- [ ] Queue summary: 3 of 3 completed, with three run ids.

**Result:**

---

## Stage 3 — The queue and per-measurement settings

```python
queue = [
    Sweep(name="test_current", axes=[Axis(control="V_sd", values=lin(-1e-3, 1e-3, 11))],
          hold={"V_g": 0.0}, end={"V_g": 0.0}, lockin="current"),
    *[Sweep(name=f"test_dIdV_{a * 1e6:g}uV", axes=[Axis(control="V_sd", values=lin(-1e-3, 1e-3, 11))],
            hold={"V_g": 0.0}, end={"V_g": 0.0}, lockin={"preset": "dIdV", "amplitude": a})
      for a in (10e-6, 20e-6, 50e-6)],
]
```

- [ ] Confirmation screen: four rows, with `DC*` then `79 Hz*`, and `10 uV*`, `20 uV*`, `50 uV*` marked as changes.
- [ ] In LabOne, between measurements: the bias is at 0 and **off** whenever the frequency or amplitude changes.
- [ ] All four complete. In plottr: one current dataset, then three dI/dV datasets, all ≈ 1e-6 S.
      With the larger amplitudes the noise should be lower.
- [ ] In each dataset's metadata (plottr-inspectr), `oscillator_amplitude_device` is 1e-05, 2e-05 and 5e-05.

**Result:**

---

## Stage 4 — Safety stress tests (dummy device)

Use a queue of two slow-ish measurements (e.g. 51 points with `time_constant: 0.1`), so there's time to act.
After every test, check LabOne: **bias 0 V and off, gate at its end value**, unless stated otherwise.

| ☐ | Test | How | What should happen |
|---|---|---|---|
| ☐ | **Ctrl+C mid-sweep** | Ctrl+C halfway through measurement 1 | Bias ramps to 0 and switches off, then the gate goes to its end value. Summary: 1 stopped (Ctrl+C), 2 skipped. The data up to the press is saved. |
| ☐ | **Ctrl+C three times quickly** | As above, but press 3× | "Cleaning up - please wait. Ctrl+C is ignored..." The cleanup still completes. |
| ☐ | **Ctrl+C during the first gate ramp** | Set the gate to −3 V in LabOne first; the queue starts it at 0.5 V; Ctrl+C while it ramps | It stops, and nothing is left half-done: bias off, gate to its end value. |
| ☐ | **Gate already outside its limits** | Set aux0 to 7 V in LabOne (limit 6 V), then run | Warning with r / m / a. Try **r**: it ramps to 6 V and the run goes ahead. Repeat with **m** (fix it in LabOne, press Enter) and with **a** (nothing moves). |
| ☐ | **The same, with the bias on** | aux0 at 7 V **and** the sigout on at 0.5 V in LabOne; choose r | "Can't ramp the gate now ... bias ... at 0". Then **a**: nothing moves. Run `make_safe.py` after. |
| ☐ | **Bias already on at the start** | Sigout on at 0.2 V in LabOne, then run | A warning, and it carries on from there: the bias ramps from 0.2 V, with no jump. |
| ☐ | **Bias on with no room for the AC** | `"sigout_range": 1.0`, a `lockin="dIdV"` measurement (30 mV at the sigout), sigout on at 0.98 V in LabOne | Refused before anything moves: "...would clip once the AC is enabled" (the limit is 0.97 V). |
| ☐ | **Unattended** | `unattended = True`, aux0 at 7 V in LabOne, then run | The confirmation screen says Unattended. At the start of measurement 1: a logged warning, the queue stops, **nothing moved**. |
| ☐ | **An error mid-sweep** (optional) | Unplug the MFLI's network cable for ~5 s mid-sweep, then reconnect | It stops with an error. When reconnected, LabOne shows where it left the outputs. Run `make_safe.py` if they're live. Send me the console output. |
| ☐ | **Re-cabling detected** | In `main.py` set `wiring = {"V_sd": "sigout", "V_ac": "sigout", "V_g": "aux1"}` with aux0 at 1 V | "WIRING CHANGE DETECTED"; choose **r**: aux0 ramps to 0 in 50 mV steps. Type **rewired** (move the cable for real). Then change it back, the same way. |
| ☐ | **make_safe.py** | Sigout on at 0.5 V and aux0 at 2 V in LabOne; `python make_safe.py`; **y** | The bias goes to 0 and off **first**, then aux0 goes to 0. "All outputs are safe". |
| ☐ | **Floating inputs** | `"float_inputs": True` in `lockin`, run, then back to False | A warning when switching to FLOATING, and the reminder at the end. With the bias on (as in "bias already on"), the switch is refused. |

**Result:**

---

## Stage 5 — The auxout DC-bias wirings (only if you'll use them)

These answer the open hardware questions. **No device and no divider: measure at the MFLI's sigout BNC
with a scope or DMM.**

**5.1 Does `add` still pass the Aux In 1 DC with the sigout switched OFF?** In LabOne: aux0 → Aux In 1
cable, aux0 manual at 1 V, sigout `add` on, sigout offset 0, AC off.

- [ ] Sigout on: the BNC reads **1 V**.
- [ ] Sigout off: the BNC reads ____ V (0 V means `add` is cut with the output; 1 V means it isn't).

**5.2 The DC + AC limit in add mode.** aux0 at 9 V, AC on at 0.9 Vpk (sigout on, `add` on).

- [ ] The scope shows a clean sine riding on 9 V, not clipped at 10 V. Then try 9.5 V + 0.9 Vpk:
      clipped? ____ (this tells us whether the code's 10 V limit is right)

**5.3 Handing an auxout over to manual mode.** In LabOne, put aux1 in a demodulator mode (e.g. X), then run a
queue with a wiring that uses aux1.

- [ ] If aux1 is outputting something non-zero: refused, with a message to set it to manual in LabOne.
- [ ] If its output is 0: switched to manual quietly.

**5.4 (If you have the summing box) `aux_dc_external`.** A short DC IV and a short dI/dV.
A summing box is needed, **not a BNC T-piece**. Measure the box's two ratios with a DMM first, and put them
in `dividers`.

- [ ] I = V/R, and dI/dV = 1/R, with your box's ratios in `dividers`.

**Result:**

---

## Stage 6 — The magnet (only when it is safe to ramp it)

Switch heater ON, the magnet in a safe state, no sample at risk. Tiny fields only.

```python
queue = [
    Sweep(name="test_field", axes=[Axis(control="field_z", values=[0.0, 1e-3, 2e-3], pause=2, first_wait=0),
                                   Axis(control="V_g", values=lin(0.0, 0.2, 5))],
          hold={"V_sd": 1e-3}, end={"V_g": 0.0, "field_z": 0.0}, plot_x="field_z", lockin="dIdV"),
]
```

- [ ] The switch-heater check reads ON. The confirmation screen shows the magnet line and the reminder.
- [ ] Each field step waits for the iPS to show HOLD. `Field_measured` matches the target to within 0.1 mT.
- [ ] Completed: the field ramps back to 0 T at the end.
- [ ] **Ctrl+C during a field ramp**: the magnet goes to HOLD where it is (check on the iPS front panel), bias
      and gate are made safe, and the field is **not** ramped to its end value. Ramp it back by hand.
- [ ] `field_at_start` appears in the dataset's metadata.

**Result:**

---

## Stage 7 — The AWG (bench only: AWG → scope, NOT the fridge)

- [ ] `python awg_check.py` from `scripts`, with the MSO64 at **50 Ω**. Follow its prompts and type what the
      scope shows.
- [ ] Copy the **Summary** it prints at the end (levels, model, options, output path, upload times) and send it to me.
- [ ] In particular: do steps 2 (0.25 Vpp) and 3 (0.75 Vpp) look **identical**? That confirms the scaling is right.

**Result:**

---

## Stage 8 — A long, unattended run (overnight, dummy device)

A queue of three or four realistic maps (your normal time constants), `unattended = True`, about 6–12 hours.

- [ ] The morning after: the queue summary says all completed. The bias is off and the gate at its end value.
- [ ] plottr showed the data live during the run.
- [ ] Actual times vs pre-flight estimates (from the summary): ____ s extra per point.

**Result:**

---

## Stage 9 — Pulses in a measurement (bench: AWG → scope, plus the dummy device)

**Setup.** AWG channel 1 → scope channel 1 at **1 MΩ**. At 1 MΩ the scope is an open end, like a gate: it
shows twice the 50 Ω voltage, as the code expects. The MFLI and the dummy device as in Stages 1–4; LabOne open.
In `main.py`, for the bench only (no bias tee, no attenuators, so the scope shows the pulse as written):

```python
awg_lines = {1: {"gate": "V_g", "tee_tau": None, "cable": {"attenuation_dB": 0}}}
pulses["bench"] = TwoLevel(low=0.0, high=50e-3, t_low=50e-6, t_high=50e-6, sample_rate=10e6)
pulses["bench_sine"] = FGen(shape="sine", frequency=100e3, vpp=50e-3)
```

(Put the two `pulses[...]` lines just after the `pulses = {...}` dict.) The queue: one IV sweep with
`hold={"V_g": 0.5}`, `end={"V_g": 0.0}` and `pulse="bench"`.

| ☐ | Test | How | What should happen |
|---|---|---|---|
| ☐ | **Preview** | `python preview_pulse.py bench`, then the same with `--save bench.png` | A window you can zoom and pan; the picture is saved. |
| ☐ | **The run** | `python main.py` | The confirmation screen lists the pulse. The scope: a 0 to 50 mV square at 10 kHz, appearing **after** aux0 reaches 0.5 V and **before** the sigout switches on; gone **after** the sigout is off and **before** aux0 goes to 0. The log says "Gate to 0.5 V, pulse 'bench' on (AWG channel 1), bias output on". |
| ☐ | **Run it again** | Run the same queue a second time | On the AWG, the waveform list has ONE `lab_bench`, not a copy such as `lab_bench_1`. (The old copy is deleted by name: this checks that command.) |
| ☐ | **Ctrl+C mid-sweep** | Ctrl+C halfway | The bias goes to 0 and off, the square disappears, then aux0 goes to its end value. |
| ☐ | **AWG output already on** | Switch channel 1's output on at the AWG, then run | Refused: "...output is already on...". Nothing moves (LabOne and the scope unchanged). |
| ☐ | **make_safe.py with the AWG** | Leave channel 1 on, set aux0 to 1 V and the sigout on at 0.5 V in LabOne; `python make_safe.py`; **y** | It lists the AWG among the live outputs. Order: the sigout to 0 and off, **then** the AWG output off (the square disappears), **then** aux0 to 0. "All outputs are safe". |
| ☐ | **Function generator** | `pulse="bench_sine"` | A 100 kHz sine, 50 mVpp, on the scope. If it stops with "The AWG did not start playing", note it (function generator mode may report its state differently). |
| ☐ | **A swept setting** | Axes `[Axis(control="pulse.high", values=[20e-3, 40e-3, 60e-3]), Axis(control="V_sd", values=lin(-1e-3, 1e-3, 5))]`, `hold={"V_g": 0.5}`, `pulse="bench"` | The confirmation screen gives "high from 20 mV to 60 mV (3 values)". On the scope the square steps 20 → 40 → 60 mV between lines, and the AWG **keeps running**: no gap, just the change. The AWG's list has `lab_bench` and `lab_bench_2` only. **If the AWG stops at each change, note it**: the code would then upload every value first. In plottr, `pulse_high` is an axis. |
| ☐ | **Preview one value** | `python preview_pulse.py bench --set high=20e-3` | The window shows the 20 mV version, titled "bench with high = 20 mV". |
| ☐ | **Optional: a bench bias tee** | If one is available: AWG → its RF port, aux0 → its DC port, scope (1 MΩ) on its output. `tee_tau` = its R×C; pulse `square` with `dc_shift=False`, then `True` | Flat tops. Off: the square is centred on 0.5 V. On: it sits at 0.5 V and 0.505 V. Watch the step on the scope when the output switches on and off (it settles within a few τ). |

**Result:**

---

## Stage 10 — The first pulsed measurement on a device (when it is cold)

This calibrates the line: a square of height ΔV splits a Coulomb peak into two peaks ΔV apart in gate
voltage, whatever the lever arm.

- [ ] Set `awg_lines` back to the real line: the cable's attenuation (measured into 50 Ω) and `"tee_tau": 1.1e-3`.
- [ ] Find a clean, isolated Coulomb peak with a gate trace.
- [ ] Run `peak_split` (the example in `main.py`) across it with `pulse="square"` (5 mV, as in `pulses`).
      Two peaks, separated in V_g by ____ mV (expected: **5 mV**).
  - About 5 mV: the attenuation and the gate's ×2 (open end) are right.
  - About 2.5 mV: the gate isn't seeing the ×2, or there are 6 dB more attenuation than set.
  - Anything else: the ratio is the line's real gain. Send me the number.
- [ ] Optional: `split_vs_height` (the example in `main.py`): the two peaks move apart linearly with the
      pulse height, the separation equal to the height at every value.
- [ ] Optional: `line_gain` (the example in `main.py`): a function-generator sine of 2 mVpp from 100 kHz to
      10 MHz. The two maxima should stay about 2 mV apart at every frequency; where they aren't, the line's
      gain at that frequency differs from its description in `awg_lines`.

**Result:**

---

## What to bring back

1. This page with the results filled in (a photo is fine).
2. The console text of anything unexpected, **complete** (copy it into a .txt file).
3. The AWG check summary (Stage 7).
4. Pre-flight estimates vs actual durations (Stages 2 and 8), to calibrate the time per point.
5. The test database (`code_tests_2026_11.db`), if anything in the data looked odd.
6. From Stage 9: the AWG's waveform list after the second run, and anything about function generator mode.
7. From Stage 10: the peak separation (and the frequencies, if you tried the sine).
