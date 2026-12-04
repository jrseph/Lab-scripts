# Pulses on a gate (the AWG)

Any measurement can play a pulse on the gate from the AWG: add `pulse="square"`, a name from `pulses` in
my_setup/pulses.py. It plays only during that measurement; one without a pulse has the AWG output off. It
works with any sweep: gate, bias, both, or against field.

## The pulses (`pulses` in my_setup/pulses.py)

Volts **at the gate**, on top of its DC value V_g, and seconds. Each repeats continuously.

| Shape | What it is |
|---|---|
| `TwoLevel(low, high, t_low, t_high)` | low, then high: e.g. pulsing on and off a Coulomb peak |
| `ThreeLevel(empty=(V, t), load=(V, t), read=(V, t))` | Elzerman readout |
| `Levels(steps=[...])` | any named steps, flat `("name", level, duration)` or ramps `("name", "ramp", start, stop, duration)` |
| `Samples(volts=...)` | your own samples, one every 0.4 ns: an array, a .npy/.csv file (`Samples.from_file`) or a broadbean element at 2.5 GSa/s (`Samples.from_broadbean`) |
| `OnAWG(waveform="name")` | a waveform already on the AWG, played as it is |
| `FGen(shape, frequency, vpp)` | the AWG's function generator: sine, square or triangle, from 25 kHz; `vpp` at the gate |

Options on the stepped shapes: `marker_on="read"` (marker 1 high during that step, for triggering),
`marker_lead` (it rises that long early), `marker2_on`, and `dc_shift` (below). All of them:
`scripts/pulses/shapes.py`.

The **sample rate** is the AWG's, fixed at 2.5 GSa/s (it can't be changed): a sample every 0.4 ns, so one
period of 1 ms is 2.5 million samples. Periods up to a few ms are fine; above 4 ms a warning says the waveform
is large (slower to upload and to work out). Each step's duration is rounded to whole samples; the preview
shows the durations as played. In AWG mode there is no lowest frequency other than the waveform's size; the
function generator (`FGen`) starts at 25 kHz.

## The line to the gate (`awg_lines`, WIRING section of my_setup/device.py)

```python
awg_lines = {1: {"gate": "V_g", "tee_tau": 1.1e-3, "cable": {"attenuation_dB": 13}}}
```

| Part | Setting |
|---|---|
| the cable (coax and attenuators), measured **into 50 Ω** | `{"attenuation_dB": 13}` (flat); `{"attenuation_dB": 13, "f_3dB": 300e6}` (plus a roll-off); or `{"file": [...]}` (measured Bode files: `freq_hz`, `gain_db`) |
| the gate: an open end, so **twice** the voltage into 50 Ω | `"open_end": False` if the line is terminated instead |
| the bias tee on the sample board | `"tee_tau"`: its R×C (QBoard: 50 kΩ × 22 nF = 1.1 ms); `None` for no tee |

The code compensates the bias tee's sag and the line's overall gain. The cable's shape (edge rounding and
ringing on a nanosecond scale) is predicted, for the preview, but not corrected. A measured cable's phase isn't
used: the minimum phase of its gain is (`scripts/pulses/lines.py` explains why).

**Which pad to bond a pulsed gate to (QBoard-II).** Each bias tee on the board has two bonding pads (the QBoard-II
manual, sections 4.2 and 5.1):

```
                     ┌───────────────────── RF pad (red, "fast pad")
AWG coax ──22 nF─────┤
                     └──50 kΩ──┐
                               │
DC line (filtered) ────────────┴───────── DC pad (orange)
```

- **Bond the gate to the RF pad.** It gets the DC (through the 50 kΩ) and the pulses (through the 22 nF). The
  gate draws almost no current, so the only path that drains the 22 nF is the 50 kΩ to the DC line: the pulses
  are high-passed with τ = 50 kΩ × 22 nF = 1.1 ms (`"tee_tau": 1.1e-3`, which the code corrects for).
- **Not to the DC pad.** There the pulse has to go through the 50 kΩ to a DC line that the board's RC filter
  (1.2 kΩ, 1 nF) holds close to ground: only about 2 % of it reaches the gate, less above about 130 kHz. The
  code doesn't model that. (The DC itself is fine on either pad.)
- When the RF pad is used, its DC pad can't be used as an independent DC line: both carry the same DC.
- The 50 kΩ can be removed on the main board (then the RF pad is AC-only, and no DC reaches the gate): with V_g
  moving your Coulomb peaks, it is there. A check out of the fridge: about 50 kΩ between the DC pad and its RF pad.
- A 50 Ω load on the RF pad (e.g. reflectometry) would drain the 22 nF through 50 Ω instead: τ ≈ 1 µs, fine
  for RF but not for slow pulses.
- The peak split (Part E of the lab plan) checks it all: a square of height V splits a Coulomb peak by about V.

All AWG voltages are into 50 Ω, as the AWG defines them.

## The DC shift

The bias tee lets no average through, so a pulse arrives **centred on V_g**: e.g. `TwoLevel(low=0, high=5e-3)`
with equal times gives V_g − 2.5 mV and V_g + 2.5 mV. With `dc_shift=True` on the pulse, the auxout is moved by
the average instead (here +2.5 mV), and the gate sees V_g and V_g + 5 mV: the levels as written. Either way
V_g is saved as you wrote it, and the shift is in the metadata.

## Seeing a pulse first

```
python preview_pulse.py square                  the window: zoom and pan with its toolbar
python preview_pulse.py square --save sq.png    ...and save it as a picture
python preview_pulse.py square --set high=8e-3  with a setting changed (one value of a sweep)
```

It shows what the gate should see, what it would see without compensation, what the AWG plays, one edge
through the cable with its rise time, and the chain from one to the other explained with the numbers. It
works offline: nothing is connected.

## What the code checks

Before anything moves, for every pulse (and every value of a swept one):

- the AWG's range (25 mVpp to 0.75 Vpp: the channel amplitude is the smallest that holds the waveform), its
  fixed sample rate and minimum size (the pattern is repeated to 2400 samples);
- the gate limits with the pulse on: V_g plus the pulse's highest and lowest points, plus a margin for the
  few ms after its output is switched (or the pulse changes), while the bias tee settles;
- warnings: steps under 20 samples (8 ns), a period over 4 ms (a large waveform), a capped compensation (very long periods), a pulse small against the
  AWG's resolution (steps over 1 %), a slow function-generator square tilting through the tee.

During a measurement the AWG output is switched on after the gate has reached its first value and before
the bias is on, and off after the bias is off, before the gate goes to its end value (see
[safety.md](safety.md)).

## Sweeping a pulse's settings

A setting of the pulse can be an axis, like any control, with the names written in the pulse
(`scripts/pulses/settings.py`):

| Shape | Settings |
|---|---|
| TwoLevel | `low`, `high`, `t_low`, `t_high` |
| ThreeLevel | `empty.level`, `empty.duration`, `load.level`, `load.duration`, `read.level`, `read.duration` |
| Levels | `<step>.level`, `<step>.duration`; for a ramp `<step>.start`, `<step>.stop` |
| FGen | `frequency`, `vpp`, `phase` |

```python
Sweep(name="split_vs_height",
      axes=[Axis(control="pulse.high", values=lin(0, 10e-3, 11)),
            Axis(control="V_g", values=lin(2.30, 2.40, 401))],
      hold={"V_sd": 50e-6}, end={"V_g": 2.30}, pulse="square", plot_x="V_g")
```

Every value is worked out and checked before anything moves. At each new value the next waveform replaces the
one that isn't playing (the two take turns, `lab_<name>` and `lab_<name>_2`), with one channel amplitude for the
whole sweep, and the channel switches to it; the bias stays on, and the step is within the checked gate limits.
Replacing a waveform can stop the AWG for a moment: it is started again, then the bias tee settles for 10 τ
before the next point, so it is always running while data is taken. With `dc_shift` on, the auxout follows each
pulse's average. On an inner axis that means an upload at every point; on an outer one, at every line. The
setting is saved as a data column (`pulse_high`, `pulse_read_level`...), and with the DC shift on, so is the
auxout's shift.

## Calibrating the line on a device

A square of height ΔV splits a Coulomb peak into two peaks ΔV apart in gate voltage, whatever the lever arm:
a direct measurement of the pulse at the gate. The examples `peak_split`, `split_vs_height` and
`line_gain` (a function-generator sine at several frequencies) in `scripts/examples/pulses.py` do this; see
Part E of the
lab test plan (lab_test_plan_round2.md, kept locally, not in the repository; results in
[hardware_notes.md](hardware_notes.md)).
