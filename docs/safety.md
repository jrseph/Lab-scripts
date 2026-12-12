# Safety rules

These are built into every measurement; none of them needs setting up.

## The order of things

- **Every gate is "outside" every bias:** every gate (`V_g`, and each gate in `more_outputs`) goes to its first
  value before any bias (`V_sd`, and each bias in `more_outputs`) is switched on or moved from 0 V, and to its end
  value only after every bias is back at 0 V (the Signal Output off). During a measurement they step freely.
- **A bias found on when a measurement starts:** one in `more_outputs` that the measurement uses is brought to 0 V
  before any gate moves; `V_sd` is carried on from where it is, with a warning (as always); one the measurement
  doesn't use is left as it is, with a warning that the gates will move with it on.
- **The bias output is only switched on or off at 0 V DC.** Every voltage change is ramped in the steps set in
  `voltage_steps` (my_setup/device.py).
- **A pulse sits between the gate and the bias:** the AWG output is switched on after the gate has reached its
  first value and before the bias is on, and off after the bias is off, before the gate goes to its end value.
  It must be off when a measurement starts. If it can't be switched off, the gate is **not** moved.
- **The magnet:** if a run doesn't complete, the magnet is set to HOLD where it is. It only ramps to its end
  value after a completed run, and that ramp can itself be stopped with Ctrl+C (the magnet then holds where
  it got to).
- **The fridge** (`T_mc` or `P_mc`): set after the field and before the gate moves, and waited for until it is
  stable. It goes to its end value (or the heater off) only after a completed run; after a stop, DECS keeps the
  last setpoint or power.
- **An acquisition never moves an output.** The harmonics' demodulators (`Demod(1, harmonic=2)`, ...) are set up
  as a measurement starts, but never the Signal Output's enable or amplitude for them, so they add no excitation.
- **Where this order lives:** in one place, `engine/safe_order.py` (by the kind of each control: the slow ones,
  the gates, the pulse, the biases), used by every measurement, by the queue's cleanup after a lost connection
  and by the pre-flight's time estimate. `tests/test_safe_order.py` checks it against a recording.

## Stopping

- **Ctrl+C:** the first press stops the measurement and returns everything to a safe state; further presses
  are ignored until that is done. The rest of the queue is skipped.
- **An error** stops the measurement, after the same safe cleanup. If a bias can't be brought to 0 V, no gate
  is moved, and you are told what to check by hand.
  - Attended (the default), the rest of the queue is skipped.
  - Unattended, the queue goes on with the next measurement, but only if the one that stopped left everything
    safe: it hadn't moved anything yet, or its cleanup completed every step. If the cleanup didn't complete, or
    a measurement that sweeps or holds the field had started (the magnet is left holding), the rest of the
    queue is skipped.
- **An instrument that stops answering** (MFLI, AWG, iPS): each command is tried again for up to 3 minutes, so a
  short drop doesn't stop anything. After that the measurement stops; the instrument is connected again and the
  outputs are made safe on the new connection, in the same order as always. If it can't be reached, the queue
  stops and the log says what to check by hand
  ([running_measurements.md](running_measurements.md#a-lost-connection)).
- **A measurement that doesn't use the MFLI** (e.g. only the fridge's temperature) leaves every output exactly
  as it is, and never touches the MFLI. An output in `more_outputs` that a measurement doesn't mention isn't moved
  either (its value at the start goes in the metadata).
- **Reading the fridge never changes it:** an acquisition never moves an output. Only a measurement with `T_mc`
  or `P_mc` sets the fridge (the mixing chamber setpoint or heater power), and each setting is read back.
- **The fridge after a stop:** the heater is **left as it is** (DECS keeps holding the last setpoint or power,
  which is safe for the fridge); its end value is applied only if the measurement completes. make_safe.py
  doesn't touch the fridge. Unattended, the queue goes on after such a stop, if everything else was left safe.

## Before anything moves

- Every value a queue will visit is checked against its limits first (`device_limits`, the output ranges, the
  magnet limit, the AWG's range, the mixing chamber's setpoint and heater power: never a setpoint above 1.5 K),
  and nothing runs until every problem is fixed.
- A gate (`V_g`, or one in `more_outputs`) already outside its limits when a measurement starts must be dealt
  with first: ramp it to the nearest limit (only with every bias the measurement uses at 0), fix it by hand, or
  abort.
- If the WIRING has changed since it was last confirmed on this PC, the outputs involved are made safe before
  you touch any cable.
- **An AWG output already on** would pulse its gate during every measurement, including those without a pulse.
  So before the queue starts, whenever `awg_lines` connects an AWG channel to a gate, those channels are checked
  (the AWG is connected for this even if no measurement uses it). One that is on: switch it off now, or quit
  (asked at the keyboard, attended or not). If the AWG can't be reached, it is taken to be off. Each pulsed
  measurement checks its own channel again before anything moves.
- Unattended, every question gets its safe answer, unless you chose another answer in advance in
  `unattended_answers`. The code never chooses one itself. For the questions that can come up during a run,
  the safe answer stops that measurement before anything moves, and the queue goes on.
- Events on a time axis (e.g. a bias step at 30 s) are checked against the same limits, before anything moves.

## make_safe.py

`python make_safe.py` (from the scripts folder) shows every output's live state and, after one confirmation,
makes them safe: the bias outputs to 0 V and off first, then the AWG outputs off, then the gates to 0 V (the
outputs in `more_outputs` too, by their kind). Use
it before touching cables, or after anything unexpected. Step sizes come from the wiring last confirmed on
this PC (small, cautious steps if there is none). If the outputs' roles aren't known, the AWG goes last.
The panel's **Make safe...** button opens it in a window of its own (`python make_safe.py --keep-open`, which waits
for Enter before closing), only while no program is using the real instruments; the panel itself still moves
nothing, and closing the panel never stops it.

## Starting from the panel

The Plan tab's **Start** buttons don't run anything themselves: they open `python main.py` (or `--simulate`) in a
console window of its own, as if typed there, so a run started this way is the same as one started by hand. It
checks the files again as they are then, takes the lock (refusing if another program holds it), connects, asks its
start-up questions, and waits at the confirmation screen; nothing moves before that is answered (in the Run tab, or
with Enter in its window). The real one
asks "are you sure?" first; both can be used only when the panel's last check found no problems, nothing was saved
since, and nothing holds that lock. The run's log says it was started from the panel. That window is the run's
console: Ctrl+C there stops the run, and closing it while the run goes stops it without its cleanup (as closing
any terminal would): use Stop now or Ctrl+C instead.

## Stopping from the panel

The panel's **Stop now** (python panel.py, Run tab) is Ctrl+C: the run raises the same signal in its own process,
so the same handler, cleanup and guards apply. It acts only while a measurement is running (and, if a question is waiting,
only when that question is read key by key: see below; one typed with input() can only be ended by answering it, or
by Ctrl+C in its console), and only ONCE: while a stop is under way (from the panel, or Ctrl+C in the console) a further one is refused, because a
second Ctrl+C can cut a long cleanup step short (e.g. hold the magnet where it is instead of ramping it to its end
value). A deliberate second Ctrl+C in the console still does that, as before.

**Answering a question from the panel.** During a run in a real Windows console (the Anaconda Prompt, VS Code's
terminal, Windows Terminal), the run reads its questions' answers key by key (core/keyboard.py), so the panel can
answer them too, whichever comes first: one button per answer, with what it does, and "are you sure?" for every
answer except the safe one. The run takes a panel answer only for the question still waiting, and only if it is one
of its options; it prints "Answered from the panel: r" in the console and logs it. Keys pressed BEFORE a question
appeared are thrown away, so type-ahead never answers a safety question. **The confirmation screen** too (since
2026-12-03): the Run tab shows the run's own screen in full (what it will run, not the Plan tab's view of the files),
with **Start the queue** (asked first, saying REAL or SIMULATED) and **q: quit**; the log then says "The
confirmation screen answered from the panel: start the queue". Anywhere else (Spyder's console, a pipe), questions
are typed as always, and the panel says to answer them in the console. With a question read key by key, Stop now works during it too.
**The way back to plain typing**, if reading key by key ever misbehaves in a terminal: in that console,
`set LAB_SCRIPTS_PLAIN_INPUT=1`, then `python main.py` as usual. Every question is then typed as before (the panel
shows them but can't answer them, and type-ahead is no longer thrown away); the log says so at the start.

**Stop after this measurement** (the panel's button, or `python tools/stop_after.py` from another console; `--cancel` to
go on after all) lets the running measurement finish normally, then skips the rest. Every request is logged by the
run, including the ones it doesn't act on, and why (core/status.py).

## One program at a time

Only one program uses the instruments at a time: `python main.py`, `make_safe.py`, `tools/awg_check.py`,
`tools/proteox_check.py` and `tools/proteox_set_check.py` each hold a lock while they run (since 2026-12-02;
`core/run_lock.py`). Started while another holds it, a program refuses before connecting anything, and says
which program holds it, since when and who (main.py's `operator`). So make_safe.py can't move the outputs under
a running queue: stop the queue first (Ctrl+C in its window).

The lock frees itself however the program ends, even if its window is closed or the PC loses power. A program
that didn't end normally is reported by the next one: "outputs may have been left live", check them with
make_safe.py. (Programs outside this code, e.g. LabOne or the DECS GUI, can't be locked out.) A simulated run
(`--simulate`) has a lock of its own and never blocks a real one; `python main.py --check` connects nothing and
takes no lock, so a queue can be checked while another runs.

## Limits to set for your device

- `device_limits` in my_setup/device.py: the gate's limits, e.g. `(-6.0, 6.0)` V for a dielectric that
  breaks down near 8 V. Without them the gate may go to its auxout's full ±10 V, so a misspelt key in
  `device_limits` or `voltage_steps` is refused rather than ignored. The bias's (`V_sd`), in V at the device,
  default to ±0.5 V; a bias found on beyond them at the start refuses the start (the cleanup then takes it to 0).
- An output in `more_outputs` can have its own limits, by name (e.g. `"V_hg": (-2.0, 2.0)`). Without them, a bias
  gets ±0.5 V at the device (a bias's limits must include 0) and a gate its auxout's full ±10 V.
- `magnet_setup["max_field"]`: the field limit.
- `voltage_steps`: how big each ramp step is, and the pause between steps.
