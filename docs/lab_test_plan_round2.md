# Lab test plan, round 2: what is still to check on the real setup

**Status (2026-11-23):** done, except **A7** and **E2** (and the optional E3, E4; F isn't needed for now). The
results are summarised in [hardware_notes.md](hardware_notes.md). The next round, with the newest version:
[lab_test_plan_round3.md](lab_test_plan_round3.md).

This round covers everything not yet checked on hardware:

| Part | What | Needs | Time |
|---|---|---|---|
| **A** | Re-checks of the fixes made after round 1, and the new console and log file | dummy device | ~45 min |
| **B** | The magnet | the magnet safe to ramp | ~45 min |
| **C** | Pulses: the AWG in a measurement, a swept pulse, make_safe with the AWG | AWG → scope, dummy device | ~1 h 15 min |
| **D** | A long unattended run | dummy device, overnight | overnight |
| **E** | The first pulsed measurements: calibrating the line | a cold device | ~half a day |
| **F** | Optional: the auxout DC-bias wiring with a summing box | summing box, dummy device | ~30 min |

Do **A** first. B, C, D and F in any order, when convenient; **E** after C. If you already did some of
Stage 9 of the round-1 plan on the bench, tick those rows in Part C and skip them.

**Already confirmed in round 1, no need to repeat:** DC I = V/R with the right sign; lock-in dI/dV = 1/R;
the queue and per-measurement lock-in settings; Ctrl+C and the safety rules; make_safe.py for the MFLI;
'add' is cut when the sigout is off; the AWG's levels, output path and upload times.

Tick each box, and write what you saw after **Result:**, especially anything unexpected.

**Golden rules**

- Use the **dummy device** (below), except for Part E; Part B can use it too.
- Use a **separate test database**: in `main.py`, `database_path` = a new file (e.g. `...\code_tests_round2.db`)
  and `experiment_name = "code_tests"`. Put your real values back afterwards.
- Keep **LabOne open** on the MFLI's outputs the whole time, and for the AWG parts, the AWG's own screen
  in view: your independent view of what the code is doing.
- If anything looks wrong: **Ctrl+C**, then `python make_safe.py` (it now handles the AWG too). Copy the
  **whole** console text into a .txt file for me; since round 1, every run also writes a log file (see A2):
  send that too.
- (`main_classic.py`, the original main.py, was removed on 2026-11-23, once the engine was trusted.)

**The dummy device** (as in round 1)

| Connection | What to put there |
|---|---|
| Bias line (after the 1000:1 divider) → current preamp input | **1 MΩ** resistor (1 mV gives 1 nA) |
| Gate (aux0) | **1 MΩ to ground**, or an open BNC with a T-piece to a scope / DMM |
| Preamp | SR570 at **1e-7 A/V** (= `amp_sensitivity` in `main.py`), output into sigin |

A quick queue to reuse (a minute or so per run):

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

---

## Before going to the lab (on the laptop)

- [ ] `python tests/run_all.py` from `scripts`: the last line says **"N/N test files passed"**.
- [ ] Zip and copy the whole `lab_scripts_fridge` folder to the lab PC as usual.

---

## Part A — Re-checks, and the new console and log file (dummy device)

- [ ] **A1. The tests on the lab PC.** `python tests/run_all.py`: every file passes. (One AWG test is
      *skipped* if `pyvisa-sim` isn't installed on the lab PC; that's fine.)
- [ ] **A2. The console and the log file.** Run the quick queue above.
  - The console shows a few lines per measurement, each starting with the time, e.g.
    `14:02:31  Gate to 0.5 V, bias output on` and `14:02:40  Done: run id 12, 21 points saved. ...`;
    warnings are labelled WARNING. No QCoDeS chatter (e.g. "Registered ...").
  - Next to the database there is a folder **`code_tests_round2_logs`** with one `.log` file for this run.
    It has every step (each ramp and cleanup step) and, near the end, "Metadata of this run:".
- [ ] **A3. plot_x.** A small charge stability with `plot_x="V_g"`:
      `Sweep(name="test_cs", axes=[Axis(control="V_g", values=lin(0.0, 0.4, 5)), Axis(control="V_sd", values=lin(-1e-3, 1e-3, 5))], end={"V_g": 0.0}, plot_x="V_g")`.
      In plottr, V_g is on the x axis. With `plot_x="V_sd"`, V_sd is.
- [ ] **A4. An auxout in a demodulator mode.** In LabOne put aux1 in a demodulator mode, then use it as the
      gate (`wiring = {"V_sd": "sigout", "V_ac": "sigout", "V_g": "aux1"}`, and confirm the re-cabling).
      With its output near 0 it switches to manual by itself; with a larger output it asks (s / a).
      Set the wiring back afterwards.
- [ ] **A5. Gate outside its limits, [r].** aux0 at 7 V in LabOne (limit 6 V), run, choose **r**: it ramps
      to 6 V and the run goes ahead. **One** r is enough.
- [ ] **A6. Answers chosen in advance.** `unattended = True`, `unattended_answers = {"gate_outside_limits": "r"}`,
      aux0 at 7 V: the confirmation screen lists the answer, and the queue ramps the gate to 6 V and runs.
      Then a typo in the question id (e.g. `"gate_outside_limit"`): refused before anything connects.
      Set both back (`unattended = False`, `unattended_answers = {}`).
- [ ] **A7. Only if you'll use `aux_dc_add`.** Sigout on at 0 V in LabOne, Aux In 1 at 0 V, then the quick
      queue with `wiring = "aux_dc_add"`: it changes `add` by itself. With 1 V on Aux In 1: refused, with
      the reading in the message.

**Result:**

---

## Part B — The magnet (only when it is safe to ramp it)

Switch heater ON, the magnet in a safe state, no sample at risk. Tiny fields only. The dummy device is fine.

```python
queue = [
    Sweep(name="test_field",
          axes=[Axis(control="field_z", values=[0.0, 1e-3, 2e-3], pause=2, first_wait=0),
                Axis(control="V_g", values=lin(0.0, 0.2, 5))],
          hold={"V_sd": 1e-3}, end={"V_g": 0.0, "field_z": 0.0}, plot_x="V_g", lockin="dIdV"),
]
```

- [ ] **B1. A field beyond the limit is refused before anything connects.** Temporarily use
      `values=[0.0, 9.0]`: `PROBLEM: Field 9 T is beyond the magnet's limit of +/-8 T ...`, nothing connects.
      Put it back.
- [ ] **B2. The switch-heater check.** It says `Switch heater reads ON (raw reply: ...)`.
      Raw reply: ________ (I haven't seen this format on the real iPS yet.)
      The confirmation screen has the magnet line (ramp rate, limit) and the MAGNET reminder.
- [ ] **B3. The run.** "Field to 0 T", then each field step waits for the iPS to show HOLD before the gate
      sweep. Completed: at the end "Ramp field to end value 0.0 T (press Ctrl+C to stop this step instead)",
      and the iPS returns to 0 T. In plottr: three gate traces, and a `Field_measured` within 0.1 mT of
      each target. The metadata has `field_at_start`.
- [ ] **B4. Ctrl+C during a field step.** Run again (e.g. with steps of 5 mT so the ramps take longer) and
      press Ctrl+C while the field is ramping: the iPS goes to **HOLD** where it is (check its front panel),
      the bias and gate are made safe, "the magnet has been left HOLDING", and the field is **not** ramped to
      its end value. Ramp it back by hand.
- [ ] **B5. Ctrl+C during the final ramp.** Let a run complete, and press Ctrl+C during "Ramp field to end
      value": that ramp stops and the magnet holds where it got to. Ramp it back by hand.

**Result:**

---

## Part C — Pulses (bench: AWG → scope, plus the dummy device)

**Setup.** AWG channel 1 → scope channel 1 at **1 MΩ**. At 1 MΩ the scope is an open end, like a gate: it
shows twice the 50 Ω voltage, as the code expects. The MFLI and the dummy device as usual; LabOne open.
In `main.py`, for the bench only (no bias tee, no attenuators, so the scope shows the pulse as written):

```python
awg_lines = {1: {"gate": "V_g", "tee_tau": None, "cable": {"attenuation_dB": 0}}}
```

and just after the `pulses = {...}` dict:

```python
pulses["bench"] = TwoLevel(low=0.0, high=50e-3, t_low=50e-6, t_high=50e-6)
pulses["bench_sine"] = FGen(shape="sine", frequency=100e3, vpp=50e-3)
```

The queue: `Sweep(name="IV_pulsed", axes=[Axis(control="V_sd", values=lin(-1e-3, 1e-3, 11))], hold={"V_g": 0.5}, end={"V_g": 0.0}, pulse="bench")`.

| ☐ | Test | How | What should happen |
|---|---|---|---|
| ☐ | **C1. Preview** | `python preview_pulse.py bench`, then `python preview_pulse.py bench --set high=20e-3 --save bench20.png` | A window you can zoom and pan; then the 20 mV version, titled "bench with high = 20 mV", saved as a picture. |
| ☐ | **C2. The run** | `python main.py` | The confirmation screen lists the pulse. On the scope: a 0 to 50 mV square at 10 kHz (period 100 µs; it was 400 ns before the fixed 2.5 GSa/s), appearing **after** aux0 reaches 0.5 V and **before** the sigout switches on; gone **after** the sigout is off and **before** aux0 goes to 0. The log: "Gate to 0.5 V, pulse 'bench' on (AWG channel 1), bias output on". |
| ☐ | **C3. Run it again** | The same queue once more | On the AWG, the waveform list has ONE `lab_bench`, not a copy such as `lab_bench_1`. (This checks the delete-by-name command.) |
| ☐ | **C4. Ctrl+C mid-sweep** | Ctrl+C halfway | The bias goes to 0 and off, the square disappears, then aux0 goes to its end value. |
| ☐ | **C5. AWG output already on** | Switch channel 1's output on at the AWG, then run | Refused: "...output is already on. Switch it off (on the AWG, or with python make_safe.py)...". Nothing moves. |
| ☐ | **C6. make_safe.py with the AWG** | Leave channel 1 on, aux0 at 1 V and the sigout on at 0.5 V in LabOne; `python make_safe.py`; **y** | The AWG is listed among the live outputs. In order: the sigout to 0 and off, **then** the AWG output off (the square disappears), **then** aux0 to 0. "All outputs are safe". |
| ☐ | **C7. Function generator** | `pulse="bench_sine"` | A 100 kHz sine of 50 mVpp on the scope. If it stops with "The AWG did not start playing", note it: function generator mode may report its state differently. |
| ☐ | **C8. A swept setting** | Axes `[Axis(control="pulse.high", values=[20e-3, 40e-3, 60e-3]), Axis(control="V_sd", values=lin(-1e-3, 1e-3, 5))]`, `hold={"V_g": 0.5}`, `pulse="bench"` | The confirmation screen: "high from 20 mV to 60 mV (3 values)". On the scope the square steps 20 → 40 → 60 mV between lines; a short gap at each change is fine (the AWG may stop while the new value loads, and is started again before the next point). The AWG's list has `lab_bench` and `lab_bench_2` only. In plottr, `pulse_high` is an axis. If the run stops with "...output was switched off when pulse 'bench' changed", tell me. |
| ☐ | **C9. A swept function generator** | Axes `[Axis(control="pulse.frequency", values=[100e3, 200e3, 400e3]), Axis(control="V_sd", values=lin(-1e-3, 1e-3, 5))]`, `pulse="bench_sine"` | The sine's frequency steps 100 → 200 → 400 kHz between lines, without stopping. |
| ☐ | **C10. Optional: a bench bias tee** | If one is available: AWG → its RF port, aux0 → its DC port, scope (1 MΩ) on its output. `tee_tau` = its R×C; pulse `square` with `dc_shift=False`, then `True` | Flat tops. Off: the square is centred on 0.5 V. On: it sits at 0.5 V and 0.505 V. Watch the step when the output switches on and off: it settles within a few τ. |

Put `awg_lines` back to the real line afterwards (and remove the two bench pulses, or leave them: they
do no harm).

**Result:**

---

## Part D — A long, unattended run (overnight, dummy device)

A queue of three or four realistic maps with your normal lock-in settings, totalling about 6–12 hours
(the confirmation screen gives the total), with `unattended = True`. Optionally add one pulsed map
(`pulse="bench"`, with the bench `awg_lines` from Part C; the AWG output can go into the scope or be left
open), so a long run with the AWG is checked too.

Before leaving: set the PC's power plan so it **never sleeps**, and make sure Windows won't restart for
updates overnight.

- [ ] The morning after: the queue summary says all completed, with their run ids. In LabOne the bias is
      0 V and off, the gate at its end value; the AWG output off (if a pulse was in the queue).
- [ ] plottr showed the data arriving during the run (refresh interval above 0 s).
- [ ] The run's log file: no ERROR lines; any WARNING lines copied for me.
- [ ] Actual times (the queue summary) against the estimates (the confirmation screen; take a photo of it
      before leaving): ____ s extra per point. (This calibrates the estimates.)

**Result:**

---

## Part E — The first pulsed measurements (a cold device)

These calibrate the line: a square of height ΔV splits a Coulomb peak into two peaks ΔV apart in gate
voltage, whatever the lever arm.

- [ ] `awg_lines` back to the real line: the cable's attenuation (measured into 50 Ω) and `"tee_tau": 1.1e-3`.
      `python preview_pulse.py square` looks sensible.
- [ ] Find a clean, isolated Coulomb peak with a gate trace.
- [ ] **E1. The split.** `peak_split` (the example in `examples/pulses.py`) across it, `pulse="square"` (5 mV).
      Two peaks, separated in V_g by ____ mV (expected: **5 mV**).
  - About 5 mV: the attenuation and the gate's ×2 (open end) are right.
  - About 2.5 mV: the gate isn't seeing the ×2, or there are 6 dB more attenuation than set.
  - Anything else: the ratio is the line's real gain. Send me the number.
- [ ] **E2. The DC shift.** The same with `dc_shift=True` on `square`: the two peaks are still 5 mV apart,
      and the pair has moved by **2.5 mV** in V_g (the auxout now carries the pulse's average).
- [ ] **E3. Optional: `split_vs_height`** (example in `examples/pulses.py`): the peaks move apart linearly with the
      pulse height, the separation equal to the height at every value.
- [ ] **E4. Optional: `line_gain`** (example in `examples/pulses.py`): a 2 mVpp function-generator sine from 100 kHz to
      10 MHz. The two maxima should stay about 2 mV apart at every frequency; where they aren't, the line's
      gain there differs from its description in `awg_lines`.

**Result:**

---

## Part F — Optional: `aux_dc_external` (only if you'll use it)

A **summing box** is needed, **not a BNC T-piece**. Measure the box's two ratios with a DMM first, and
put them in `dividers` (e.g. `{"sigout": 1e5, "aux0": 1000}`).

- [ ] With `wiring = "aux_dc_external"`: the quick DC IV gives I = V/R, and a dI/dV run gives 1/R.
- [ ] The sigout stays on at 0 V even in the DC run (so the box's ratios stay the same).

**Result:**

---

## What to bring back

1. This page with the results filled in (a photo is fine).
2. The console text of anything unexpected, **complete**, and the run's log file (from the `_logs` folder).
3. Part B: the switch heater's raw reply.
4. Part C: the AWG's waveform list after C3 and C8, and anything about function generator mode (C7, C9).
5. Part D: the actual against estimated times (the photo of the confirmation screen, and the summary).
6. Part E: the peak separation(s) (and the frequencies, if you did E4).
7. The test database (`code_tests_round2.db`), if anything in the data looked odd.
