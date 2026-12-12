# Design: the Proteox (temperatures, and temperature as a control)

Status (2026-11-26): **the connection is built and tested** (`scripts/instruments/proteox.py`, checked against a
simulated decs_visa: `tests/test_proteox.py`), and so are **the fridge in every run's metadata, the temperature
as an acquisition** (sections 1 and 2 below; `scripts/core/fridge.py`, `scripts/engine/acquire.py`) and **the
temperature as a control** (section 4; `scripts/measurements/instrument_helpers/temperature.py`,
`tests/test_temperature_control.py`). Reading works on the fridge (`tools/proteox_check.py`, 2026-11-26: DECS
0.5.1.1312, through the Proteox's LAN), and so does setting (round 3, 2026-11-30: part T of
lab_test_plan_round3.md, kept locally; the read-back was made patient after it). Section 3 is still
a plan.
Setting it up on the lab PC: [lab_pc_environment.md](lab_pc_environment.md).

## The goal

1. **The fridge's temperature in every dataset's metadata**, at the start of the run, when it can be read. Never
   required: if DECS can't be reached, the run goes ahead, with a note in the log.
2. **The temperature as a measured quantity**, at every point, alongside the lock-in, or on its own against
   time (e.g. heating dynamics).
3. **A temperature condition**: wait for it before a measurement starts ("the mixing chamber below 12 mK"), and
   pause if it breaks (a spike).
4. **Temperature as a control**: hold the mixing chamber at a temperature, or step through temperatures as an
   outer axis.
5. **Robust**: DECS's errors, timeouts and dropped sessions are handled by the code, and a measurement never
   records a stale or wrong temperature without saying so.

The mixing chamber only, for now; the other plates and the pressures are one line each in the class, later.
Not needed: a fridge logger. DECS already records all the fridge's data at a high rate and keeps it.

The magnet stays on its direct Ethernet connection to the iPS: nothing here uses DECS's magnet commands. (If the
iPS were put back under DECS, the direct connection would conflict with it, and the magnet would have to be
driven through DECS.)

## How the connection works (built)

```
 measurement code  --text over a local TCP socket, 127.0.0.1:33576-->  decs_visa.py  --WAMP-->  DECS (the Proteox)
     "get_MC_T"  <-- "0.0112" --                                       (a process of its own)    ws://<ip>:8080/ws
```

- **decs_visa** (github.com/decs-visa/_decsvisa) is a small server from Oxford Instruments, on the lab PC. It holds
  the WAMP session with DECS, claiming remote control, and answers one command at a time, one client at a time.
  It runs in the measurement environment (it needs only autobahn 24.4.2 and python-dotenv there).
- **Why you get "booted out":** decs_visa ends everything on ANY error from DECS: it gives up control, leaves the
  session, answers `SHUTDOWN` and exits. Neither it nor the QCoDeS contrib driver reconnects. Smaller problems come
  back as text in place of a number ("Unable to match data record type: ..."): the `ValueError` your 2025 script
  caught.
- **`instruments/proteox.py`** (a QCoDeS `Instrument`, talking to decs_visa with a plain socket: no VISA library
  needed) starts decs_visa when it isn't running, and stops it at the end if it started it. What it does when
  things go wrong, all tested:

  | What happens | What the code does |
  |---|---|
  | a reply that isn't a valid number (error text, NaN, 0 or below) | repeats the command, up to 3 times, 2 s apart |
  | no reply within 60 s (10 s until 2026-11-30: DECS sometimes takes longer, and each give-up then cost a decs_visa restart) | drops the connection (never reused, so a late reply can't be taken for the next answer) and connects again |
  | `SHUTDOWN`, or the connection closed | waits for decs_visa to exit, starts it again, waits for it to take control, repeats the command |
  | decs_visa running but no longer answering | stops it (if this code started it) and starts it again |
  | more than 3 reconnections in 10 minutes | **unavailable**: reads fail at once until a reconnection is allowed again |
  | decs_visa can't take control at the start | says why, from decs_visa's own log (not in remote mode, another user holding control, a wrong password) |

  The first of each kind of problem is a warning in the log, with DECS's reply; repeats go to the log file only.
- **The background reader** (`BackgroundReader`) reads in a thread of its own, asking again at most once a second
  (in practice each reply takes about 5 s, sometimes ~10 s: DECS's pace, lab 2026-11-30), and keeps the
  latest value with its time. A measurement takes the latest value at each point, so it never waits for DECS. A
  reading older than 30 s counts as none.
- **What it sends:** reading, only `*IDN?`, `get_...` and `SHUTDOWN`. Setting (`set("T_mc", K)`, `set("P_mc", W)`,
  `heater_off()`) sends `set_MC_T:<K>`, `set_MC_H:<W>` or `set_MC_H_OFF:0`, then reads the setpoint or the power
  back: DECS takes a few seconds to show a new value (lab, 2026-11-30), so after 1 s, then every 2 s for up to
  30 s, until it matches; if it still doesn't, the setting is sent again, 3 times in all, and only then does it
  fail (`FridgeNotSet`). A setting is sent again after a timeout or a dropped
  connection, but not after DECS refuses it (decs_visa then answers `SHUTDOWN`): so a refused setting can't use up
  the reconnections, and readings go on. The class checks no limits: the temperature control does.
- **Its DECS version:** 0.5.1. decs_visa has a command list for DECS 1.4 and below and one for 1.7; it imports
  the 1.7 one by default. Reading the mixing chamber is the same in both, setting is not, and DECS's own
  diagnostics show this fridge has the older names (`...DRI_MIX_CL.setpoint`, `...DRI_MIX_H.power`). So
  decs_visa's `command_parser.py` is changed to import the older list (lab_pc_environment.md), and the class
  refuses to set anything if the import doesn't match the DECS version (it reads that file).

## Using it in measurements

### 1. The fridge in every run's metadata (built)

At the start of each run, if the Proteox is connected, its latest mixing chamber reading is added to the metadata
(`fridge_T_mc_start`, with `decs_version`). Nothing happens if it isn't. main.py connects it when it can (if its
entry in `station_config.yaml` is set), and goes on without it if not.

Built: main.py connects it when `read_fridge = True` (or when a measurement acquires the temperature), once for
the whole queue, with one background reader. `read_fridge` is off by default until `tools/proteox_check.py` has worked
on the fridge: while connected, decs_visa holds control of DECS, so the GUI can't take it.

### 2. The temperature as an acquisition (built)

`Temperature("T_mc")` in `acquire=` (design_acquisitions.md): `T_mc` (K) at every point, and, on a time axis,
`T_mc_time` (s, when that reading was taken, on the time axis's clock). A missing reading is saved as NaN and
counted in the metadata; the run goes on. With a time axis, it measures heating dynamics directly:

```python
Sweep(name="heating", axes=[Axis(control="time", every=1.0, duration=1800)], acquire=[Temperature("T_mc")])
```

If a measurement acquires the temperature and the Proteox can't be connected when the queue starts: a question
at the keyboard, "fridge_unavailable" (go on without it / quit), with the other start-up questions.

### 3. The temperature condition (wait before, pause during)

```python
Sweep(..., condition={"T_mc": below(12e-3)})           # the mixing chamber below 12 mK
Sweep(..., condition={"T_mc": within(1e-3)})           # within 1 mK of where it was when the measurement started
Sweep(..., condition={"T_mc": within_percent(10)})     # within 10 % of that
```

`condition_always` in main.py applies one to every measurement.

- **Before the measurement**, it waits until the condition holds.
- **During it**, it pauses between points if the condition breaks: nothing is switched, the bias and the pulse
  stay as they are. The point that was being measured is measured again, so no point is saved while the
  temperature was out of range.
- **Resuming** needs the condition to hold for a while (e.g. 30 s), then the lock-in's usual settling wait.
- **If it doesn't come back within a timeout** (e.g. 1 hour): a question (keep waiting / go on anyway / stop),
  whose safe answer stops; unattended, you choose in advance.
- **If the fridge can't be read**, the condition is "not known": by default the measurement pauses (a spike
  can't be ruled out); main.py can say to go on instead.
- Every pause is logged (when, the temperature, how long); their number and total time go in the metadata.

### 4. Temperature as a control (built, 2026-11-26)

`T_mc`, in kelvin: the mixing chamber setpoint, which DECS holds with its heater (its own PID loop). `P_mc`, in
W: a fixed heater power instead. As built (the details: `instrument_helpers/temperature.py`, and
running_measurements.md, "Setting the fridge"):

```python
Sweep(name="iv_at_100mK", axes=[Axis(control="V_sd", values=lin(-1e-3, 1e-3, 201))],
      hold={"V_g": 2.85, "T_mc": 0.1}, end={"V_g": 2.85, "T_mc": "off"})

Sweep(name="gate_trace_vs_T",
      axes=[Axis(control="T_mc", values=[0.02, 0.05, 0.1, 0.2, 0.5]),
            Axis(control="V_g", values=lin(2.8, 2.9, 501))],
      hold={"V_sd": 5e-6}, end={"V_g": 2.8, "T_mc": "off"})
```

- **From base to 1.5 K only.** Above that the fridge's state has to be changed by hand in the lab, so a setpoint
  above 1.5 K is refused, whatever `device_limits` says (a separate high-temperature setting could come later,
  used only after that change). The setpoint limits (default 0 to 1.5 K) and the heater power limits (no
  default: required for `P_mc`) are in `device_limits`, checked before anything starts, with the end value.
- **The outer axis, the only axis, or `hold`** (each step takes minutes); **`end` is required**: a value, or
  `"off"` (the heater off). `T_mc` and `P_mc` can't both be used in one measurement.
- **The first value comes first**: set, and stable, before the gate or the bias move.
- **The setpoint and the measured temperature are both saved**: `T_mc_setpoint` (or `P_mc`) as the control, and
  `T_mc` at every point (a `Temperature("T_mc")` acquisition is added if it isn't listed).
- **"Stable"** means every reading within a tolerance of the setpoint (2 %, or 0.5 mK, whichever is larger) for
  1 minute in a row (DECS's PID loop is good: once at the temperature it is stable within a minute; the user,
  2026-11-26), counting only readings taken after the setpoint was sent; a missing reading starts the
  count again. After a timeout (1 hour): a question, w wait another timeout / g go on anyway / a stop this
  measurement, whose safe answer stops (unattended, you can choose in advance). The settings are
  `temperature_settle` in my_setup/device.py, changeable per measurement. How long each step took goes in
  the metadata (`T_mc_steps`).
  (Skipping one step and going on to the next, as first planned, isn't built: g or a cover it for now.)
- **`P_mc`**: no target, so a fixed wait (`power_wait`, 5 minutes) after each change.
- **On a stop, an error or Ctrl+C**, the bias and the gate are made safe as now, and **the heater is left as it
  is** (safe: DECS keeps holding it). The end value is only applied if the run completes. make_safe.py doesn't
  touch the fridge. Unattended, the queue goes on after such a stop (if everything else was left safe).
- **The time estimate** counts each step's stability wait only, and says that reaching each temperature isn't
  counted.
- **Not built yet:** setting the fridge in an event on a time axis (a heater step and the relaxation in one
  dataset, design_acquisitions.md, question 2): one more event control, once setting works on the fridge.

`T_mc` is in the **slow** safety class of design.md ("magnet or temperature"), like `field_z`.

## Build steps

| Step | What | Status |
|---|---|---|
| 1 | The instrument class, read-only: connecting, supervising decs_visa, retries and reconnects, the background reader; `tools/proteox_check.py`; tests against a simulated decs_visa | **done**, offline |
| 2 | Set-up on the lab PC: decs_visa's folder and `.env`, DECS in remote mode; `python tools/proteox_check.py` | **done** (2026-11-26) |
| 3 | The fridge in every run's metadata | **built**, offline; to try in the lab (round 3) |
| 4 | The acquisition interface (design_acquisitions.md), then `Temperature` and the time axis | **built**, offline; to try in the lab (round 3) |
| 5 | The temperature condition | after 4 |
| 6 | `T_mc` and `P_mc` as controls, with decs_visa's command list for DECS 1.4 and below | **built**, offline; `tools/proteox_set_check.py`, then round 3 part T |
| 7 | Docs, and a lab test plan for all of it | with each step |

Steps 1 to 5 only read: nothing they do can change the fridge.

## Decisions (2026-11-22; 1 changed on 2026-11-26)

1. ~~The DECS update comes before any control.~~ Setting is needed now, so it is built for DECS 0.5.1, with
   decs_visa's command list for 1.4 and below (DECS's diagnostics show those names on this fridge). Checked by
   hand first (`tools/proteox_set_check.py`).
2. decs_visa runs on the lab PC, reaching DECS over the local Ethernet.
3. The mixing chamber only, for now.
4. Control from base to 1.5 K; the change of state for 1.5 to 30 K stays a manual step in the lab.
5. After a stop, the heater is left as it is.
6. No fridge logger (DECS keeps its own records). The fridge temperature in the metadata is attempted, never
   required.
7. One reading a second is enough (including for heating dynamics). (In practice DECS gives one about every 5 s,
   lab 2026-11-30.)
