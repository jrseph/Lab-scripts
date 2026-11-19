# Safety rules

These are built into every measurement; none of them needs setting up.

## The order of things

- **The gate is "outside" the bias:** it goes to its first value before the bias is switched on, and to its
  end value only after the bias is back at 0 V and off.
- **The bias output is only switched on or off at 0 V DC.** Every voltage change is ramped in the steps set in
  `voltage_steps` (main.py).
- **A pulse sits between the gate and the bias:** the AWG output is switched on after the gate has reached its
  first value and before the bias is on, and off after the bias is off, before the gate goes to its end value.
  It must be off when a measurement starts. If it can't be switched off, the gate is **not** moved.
- **The magnet:** if a run doesn't complete, the magnet is set to HOLD where it is. It only ramps to its end
  value after a completed run, and that ramp can itself be stopped with Ctrl+C (the magnet then holds where
  it got to).

## Stopping

- **Ctrl+C:** the first press stops the measurement and returns everything to a safe state; further presses
  are ignored until that is done. The rest of the queue is skipped.
- **Any error** also stops the whole queue, after the same safe cleanup. If the bias can't be brought to 0 V,
  the gate is not moved, and you are told what to check by hand.

## Before anything moves

- Every value a queue will visit is checked against its limits first (`device_limits`, the output ranges, the
  magnet limit, the AWG's range), and nothing runs until every problem is fixed.
- A gate already outside its limits when a measurement starts must be dealt with first: ramp it to the
  nearest limit (only with the bias at 0), fix it by hand, or abort.
- If the WIRING has changed since it was last confirmed on this PC, the outputs involved are made safe before
  you touch any cable.
- Unattended, every question gets its safe answer (which stops the queue), unless you chose another answer in
  advance in `unattended_answers`. The code never chooses one itself.

## make_safe.py

`python make_safe.py` (from the scripts folder) shows every output's live state and, after one confirmation,
makes them safe: the bias outputs to 0 V and off first, then the AWG outputs off, then the gates to 0 V. Use
it before touching cables, or after anything unexpected. Step sizes come from the wiring last confirmed on
this PC (small, cautious steps if there is none). If the outputs' roles aren't known, the AWG goes last.

## Limits to set for your device

- `device_limits` in main.py: the gate's limits, e.g. `(-6.0, 6.0)` V for a dielectric that breaks down near
  8 V.
- `magnet_setup["max_field"]`: the field limit.
- `voltage_steps`: how big each ramp step is, and the pause between steps.
