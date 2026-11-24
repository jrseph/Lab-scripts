# Design: the Proteox (temperatures, and temperature as a control)

Status (2026-11-23): **the connection is built, read-only and tested** (`scripts/instruments/proteox.py`, checked
against a simulated decs_visa: `tests/test_proteox.py`), and so are **the fridge in every run's metadata and the
temperature as an acquisition** (sections 1 and 2 below; `scripts/core/fridge.py`, `scripts/engine/acquire.py`).
None of it has been tried on the fridge yet: [lab_test_plan_round3.md](lab_test_plan_round3.md), starting with
`python proteox_check.py`. Sections 3 and 4 are still plans. Setting it up on the lab PC:
[lab_pc_environment.md](lab_pc_environment.md).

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
  | no reply within 10 s | drops the connection (never reused, so a late reply can't be taken for the next answer) and connects again |
  | `SHUTDOWN`, or the connection closed | waits for decs_visa to exit, starts it again, waits for it to take control, repeats the command |
  | decs_visa running but no longer answering | stops it (if this code started it) and starts it again |
  | more than 3 reconnections in 10 minutes | **unavailable**: reads fail at once until a reconnection is allowed again |
  | decs_visa can't take control at the start | says why, from decs_visa's own log (not in remote mode, another user holding control, a wrong password) |

  The first of each kind of problem is a warning in the log, with DECS's reply; repeats go to the log file only.
- **The background reader** (`BackgroundReader`) reads once a second in a thread of its own and keeps the
  latest value with its time. A measurement takes the latest value at each point, so it never waits for DECS. A
  reading older than 30 s counts as none.
- **Nothing in it can change the fridge**: it only sends `*IDN?`, `get_MC_T` and `SHUTDOWN`.
- **Its DECS version:** the Proteox's DECS is at 0.x, older than any version decs_visa's command list covers (1.4
  and below; 1.7). Reading the mixing chamber is the same command in both. **The DECS update comes before
  anything sets the fridge.**

## Using it in measurements

### 1. The fridge in every run's metadata (built)

At the start of each run, if the Proteox is connected, its latest mixing chamber reading is added to the metadata
(`fridge_T_mc_start`, with `decs_version`). Nothing happens if it isn't. main.py connects it when it can (if its
entry in `station_config.yaml` is set), and goes on without it if not.

Built: main.py connects it when `read_fridge = True` (or when a measurement acquires the temperature), once for
the whole queue, with one background reader. `read_fridge` is off by default until `proteox_check.py` has worked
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

### 4. Temperature as a control

`T_mc`, in kelvin: the mixing chamber setpoint, which DECS holds with its heater. Only after the DECS update.

```python
Sweep(name="iv_at_100mK", axes=[Axis(control="V_sd", values=lin(-1e-3, 1e-3, 201))],
      hold={"V_g": 2.85, "T_mc": 0.1}, end={"V_g": 2.85, "T_mc": "off"})

Sweep(name="gate_trace_vs_T",
      axes=[Axis(control="T_mc", values=[0.02, 0.05, 0.1, 0.2, 0.5]),
            Axis(control="V_g", values=lin(2.8, 2.9, 501))],
      hold={"V_sd": 5e-6}, end={"V_g": 2.8, "T_mc": "off"})
```

- **From base to 1.5 K only.** Above that the fridge's state has to be changed by hand in the lab, so a setpoint
  above 1.5 K is refused (a separate high-temperature setting could come later, used only after that change).
  The highest setpoint and heater power are in `device_limits`, checked before anything starts.
- **Outer axis or `hold` only** (each step takes minutes); **`end` is required**: a temperature, or `"off"`.
- **The setpoint and the measured temperature are both saved.**
- **"Stable"** means within a tolerance of the setpoint (e.g. 2 %, or 0.5 mK, whichever is larger) for a time
  (e.g. 5 minutes), with a timeout (e.g. 1 hour): then a question (go on / skip this step / stop), whose safe
  answer stops. The settings are in main.py, changeable per measurement.
- **On a stop, an error or Ctrl+C**, the bias and the gate are made safe as now, and **the heater is left as it
  is** (safe). make_safe.py doesn't touch the fridge.
- **The time estimate** counts each step's stability wait (a guess: cooling is slower than warming).
- **Heater power as a control too** (`P_mc`, W), for a fixed power rather than a temperature: a small addition
  once `T_mc` works. With a time axis, it would give a heater step and the relaxation in one dataset
  (design_acquisitions.md, question 2).

`T_mc` is in the **slow** safety class of design.md ("magnet or temperature"), like `field_z`.

## Build steps

| Step | What | Status |
|---|---|---|
| 1 | The instrument class, read-only: connecting, supervising decs_visa, retries and reconnects, the background reader; `proteox_check.py`; tests against a simulated decs_visa | **done**, offline |
| 2 | Set-up on the lab PC: decs_visa's folder and `.env`, DECS in remote mode; `python proteox_check.py` | yours ([lab_test_plan_round3.md](lab_test_plan_round3.md)) |
| 3 | The fridge in every run's metadata | **built**, offline; to try in the lab (round 3) |
| 4 | The acquisition interface (design_acquisitions.md), then `Temperature` and the time axis | **built**, offline; to try in the lab (round 3) |
| 5 | The temperature condition | after 4 |
| 6 | The DECS update; then `T_mc` (and `P_mc`) as controls | after the update |
| 7 | Docs, and a lab test plan for all of it | with each step |

Steps 1 to 5 only read: nothing they do can change the fridge.

## Decisions (2026-11-22)

1. The DECS update comes before any control. The current decs_visa (and its command list for DECS 1.7) is used.
2. decs_visa runs on the lab PC, reaching DECS over the local Ethernet.
3. The mixing chamber only, for now.
4. Control from base to 1.5 K; the change of state for 1.5 to 30 K stays a manual step in the lab.
5. After a stop, the heater is left as it is.
6. No fridge logger (DECS keeps its own records). The fridge temperature in the metadata is attempted, never
   required.
7. One reading a second is enough (including for heating dynamics).
