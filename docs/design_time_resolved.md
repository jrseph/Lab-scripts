# Design: time-resolved acquisition (single-shot readout)

Status: a plan for review (2026-11-19). Nothing here is built. Where it relies on what the MFLI can do, it
says so: the first build step is to measure that on the instrument.

## The goal

Today every point of a measurement is **one number per signal**: the lock-in's output after it has settled.
Elzerman readout needs something else: at every point (a gate voltage, a pulse setting...), **many shots**,
each a short **time trace** of the charge-sensor signal recorded during the read step of the pulse, started by
the AWG's marker. From those traces come the physics: whether an electron tunnelled out during the read (a
"blip"), so the spin-up fraction, and from how it changes with the load time, T1.

What you have told me, which the plan is built on:

- the MFLI is the only digitiser (a second MFLI is available later);
- tunnelling times are microseconds or longer; the gate pulses don't need resolving in the recorded signal;
- no real-time display is needed, but the data should be saved as it comes (about every 0.1 s);
- often you want as much raw data as possible, but there should be an option to save it reduced;
- you have read the MFLI's aux inputs before, through the `auxins/n/...` nodes.

## What a measurement would look like

The sweep engine stays as it is; a measurement says **what it acquires** at each point. Leaving it out gives
today's lock-in point, so every existing measurement is unchanged.

```python
Sweep(name="elzerman_vs_load",
      axes=[Axis(control="pulse.load.duration", values=log(10e-6, 10e-3, 21))],
      hold={"V_g": 2.351, "V_sd": 0.0},
      end={"V_g": 2.351},
      pulse="elzerman",                       # with marker_on="read" (and a small marker_lead)
      acquire=TimeTraces(signal="auxin1",     # what is recorded: an aux input, or a demodulator output
                         trigger="marker1",   # AWG marker 1, cabled to the MFLI's trigger input
                         length=1e-3,         # s recorded after each trigger (at most the read step)
                         rate=100e3,          # Sa/s
                         shots=1000,          # traces per point
                         save="raw"))         # "raw", "reduced" or "both"
```

## What is saved

| `save=` | Per point | Size (the example above) |
|---|---|---|
| `"raw"` | every trace: shots × samples | 1000 × 100 = 100 k values ≈ 0.8 MB per point |
| `"reduced"` | per shot, a few numbers (e.g. the trace's maximum, its mean in a window, whether it crossed a threshold), and per point their averages and a histogram | ≈ 30 kB per point |
| `"both"` | both | |

- Raw traces go into the QCoDeS database as array data against their own time axis, so plottr can show them,
  and they can be reprocessed later with a different threshold.
- The pre-flight check estimates the data volume of the whole queue (e.g. "about 12 GB") as well as its
  duration, and warns above a size you set.
- Saving happens in batches as the shots arrive (about every 0.1 s), so a stopped run keeps everything up to
  that point.
- The reduction (what "a blip" means) is a small, replaceable function, so it can change without touching
  the engine; the first version: a threshold set in the description, and the per-shot maximum and mean.

## How it would work, at each point

1. The engine sets the controls (gate, pulse...) as now, and waits for them to settle (the lock-in's settling
   time no longer applies; the pulse's own 10 τ does).
2. The acquisition is **armed**: the MFLI waits for the trigger.
3. The AWG plays continuously; each rising edge of marker 1 starts one recorded trace. After `shots` traces
   (or a time-out, which is a clear error, e.g. "no trigger: is marker 1 cabled to Trigger In 1?"), the
   traces are read back.
4. They are saved (raw, reduced or both), and the next point starts.

The time per point is roughly `shots × the pulse's period`, plus reading back: e.g. 1000 shots of a 4 ms
pulse = 4 s per point. The pre-flight check adds that up.

## The MFLI side: what needs measuring first

The MFLI offers more than one way to record triggered traces, and which one suits depends on numbers I can't
confirm from the documentation alone. So **step 1 is a bench script** (like `tools/awg_check.py`): the AWG's marker
into the MFLI's trigger input, a known signal into the aux input, and the script tries each way and reports.

| Way | What it records | To find out |
|---|---|---|
| the **Data Acquisition module**, triggered by the trigger input | demodulator samples, which include the aux inputs | the highest sample rate it really gives over Ethernet, how many triggers per second it keeps up with, the delay after a trigger |
| the **Scope** | the inputs at a much higher rate, short records | the record length, how many records per second (and whether the MF-DIG option is installed, which changes this) |
| (fallback) **polling** the aux input nodes, as you did before | an average per read step | the rate it keeps up with: no traces, but a cheap reduced measurement |

In practice the bandwidth will probably be set by the **current preamp**, not the MFLI: at the gains a charge
sensor needs, an SR570 has a bandwidth of a few kHz to tens of kHz (`reference/SR570_bandwidth_ref.py`). So
the pre-flight check would warn when the requested rate is far above what the preamp passes, or far below it
(aliasing). Blips shorter than the preamp's response can't be seen however fast the MFLI samples.

## Checks before anything moves

- The pulse has a marker on the step being read, and the record length fits within that step (minus the
  marker's lead).
- The trigger cabling is described in the WIRING section (e.g. `trigger = {"marker1": "MFLI Trigger In 1"}`),
  so the code knows which input to wait on.
- The sample rate against the preamp's bandwidth (a warning).
- The data volume and the duration of the whole queue.
- Nothing about safety changes: acquiring only reads; the order of gate, pulse and bias stays as it is.

## How it fits what exists

- The **acquisition interface** that `TimeTraces` plugs into is designed in
  [design_acquisitions.md](design_acquisitions.md) (from block 2 of design.md: prepare, arm, read, declaring its
  data in advance). Today's lock-in reading becomes the first acquisition, `Demod`, proven to give exactly
  the same data and commands as now. The Proteox's `Temperature` uses the same interface; a second MFLI, a
  reflectometry readout or the VNA would later be further acquisitions, without changing the engine.
- Time traces can also be taken at every point of a **time axis** (same document), e.g. single-shot statistics
  against time.
- Pulses, markers and their checks exist already; the marker's lead (`marker_lead`) is there for the trigger
  delay.

## Build order (each step a reviewed diff)

1. **Bench script:** measure the MFLI's ways of recording triggered traces (table above), with the AWG's marker
   as the trigger. You run it and send me the summary.
2. **The acquisition interface** in the engine, with `Demod` = today's reading, proven identical (step 1 of
   design_acquisitions.md; done once, for this plan and the Proteox's alike).
3. **`TimeTraces`** on a simulated MFLI: arming, triggering, shots, time-outs, saving raw data in batches.
4. **Reduction** and `save="reduced"`, and the data-volume estimate in the pre-flight check.
5. **Checks and docs**: the marker and record length, the trigger cabling, the preamp's bandwidth; a lab test
   plan section; examples.

## Questions for you

1. **The signal:** is the charge sensor read as a DC current through the preamp into an aux input (or the
   signal input), or through a lock-in demodulator? This decides the default `signal`.
2. **The preamp:** which one, and at which gain, for the charge sensor? This sets the real bandwidth.
3. **Shots and points:** typically how many shots per point, and how long a read step?
4. **Raw by default?** Saving everything raw is simplest and lets you re-analyse, but a long map can reach
   tens of GB. Would `save="both"` with raw on by default suit you, with the pre-flight's size warning?
   **Answered 2026-12-04: raw by default** (with the pre-flight's size warning).
5. **MFLI options:** do you know whether the MF-DIG option is installed (it changes what the Scope can do)?
   The bench script would report it anyway.
6. **Anything beyond Elzerman** you'd want the first version to handle (e.g. a continuous time trace with no
   trigger, for telegraph noise)? That is a small addition if planned now.
   **Answered 2026-12-12: yes, continuous streaming**, for slow drift and noise: planned separately, below.

## Continuous streaming (untriggered): a separate, simpler plan

Added 2026-12-12; built 2026-12-12 to 14 and fitted to the MFLI (below). For slow drift and noise, telegraph noise, a charge sensor's current: every
sample, gap-free, for seconds to hours, with no trigger. Simpler than the triggered traces above, so it can come
first.

**Today**, a time axis (`Axis(control="time", every=...)`) takes ONE sample per point (`demods[n].sample()`,
zhinst's getSample: the latest sample), timed by the PC: the samples in between are lost.

**How streaming works** (zhinst's own description of `poll()`): subscribe to a streaming node; from then on
every new sample is kept on the PC side, and each `poll()` returns all of them "since either subscribing to the
node or the last poll (assuming no buffer overflow has occurred on the Data Server)". So polling every second
or two loses nothing as long as the buffer doesn't overflow; `poll()`'s DETECT flag (with THROW: an exception)
reports a loss, and gaps in the timestamps show one. Each sample carries the MFLI's timestamp, in ticks of its
clock (`/devN/clockbase`, 60 MHz). The fast sampling is done in the MFLI; the PC only collects batches.

**Two sources**, read the same way:

| Source | Node | Rate | Contents |
|---|---|---|---|
| a demodulator | `/devN/demods/n/sample` | the demodulator's `rate` (2000 Sa/s in my_setup/lockin.py) | X, Y (and the aux inputs at that rate, the oscillator frequency, ...); several demodulators (e.g. the harmonics) subscribed together |
| the aux inputs, directly | `/devN/auxins/0/sample` | 937.5 kSa/s / 2^`averaging` (`/devN/auxins/0/averaging`, 0 to 16), at most 234,375 Sa/s (averaging 0 to 2): measured, NOT the aux ADC's quoted 15 MSa/s | both inputs in every sample, as `auxin0` and `auxin1` (one node and one averaging setting for both) |

**Two shapes of measurement**, one mechanism:
- a whole measurement as **one long stream**: drift, noise, telegraph noise;
- a **short stream at every point** of a sweep (e.g. 10 s of the charge sensor at each bias and temperature): a
  trace per point.

**Decided (2026-12-12):**
- **An acquisition, `Stream(...)`,** in `acquire=[...]` like `Demod()` and `Temperature(...)`: a trace at every
  point of any sweep, e.g. `acquire=[Stream("auxin", averaging=6, duration=10)]` with axes of bias and temperature.
  A long record is a sweep with no axes and one long stream. (So no events, `At`, during a stream for now; a
  stream-fed time axis, which would allow them, can come later.)
- **One array per point:** each trace saved with its own time axis as one QCoDeS `ParameterWithSetpoints` (compact
  and fast for millions of samples; plottr shows it). The engine's first array acquisition: the VNA's traces
  (array acquisitions, roadmap.md) will be stored the same way.
- **Every sample, at the MFLI's rate:** the rate is chosen with the demodulator's `rate` or the aux inputs'
  `averaging`; no averaging in the code for now (block averages can be added later).
- **A loss is recorded and the measurement goes on:** a warning, the number lost in the metadata, and the gap
  visible in the timestamps (as a missing fridge reading is).

- **Written as** `Stream("demod0", duration=10)` (demodulator 0 at its rate from the lock-in settings; `rate=` to
  change it; `duration` always required), `Stream("demods", harmonics={1: 2, 2: 3, 3: 5}, duration=10)` (added
  2026-12-15: demodulator 0 and harmonics on demodulators 1 to 3, set up as `Demod(n, harmonic=k)` is, in one
  subscription; all at one rate, set and read back, stopping if the MFLI rounds them differently; one time axis
  `demods_t` from the latest of their first timestamps, so the slots are the same moments on the MFLI's clock;
  losses counted for each; a demodulator that never streams is NaN with a warning, the others kept) and `Stream("auxin", inputs=[0], averaging=6, duration=10)` (the aux inputs directly: `inputs` says
  which to save, [0], [1] or [0, 1], and `averaging`, 0 to 16: both required, with no default; Aux In 1 is 0, as the code counts the outputs from 0). Both
  inputs come from one node with one `averaging`, so they share a rate; leaving one out halves the data stored
  (both still cross the network: every sample carries both). The pre-flight check warns when the
  wiring uses an input (e.g. `aux_dc_add` adds aux0 through Aux In 1: input 0 would record that bias).
- **Saved:** a demodulator's X and Y only, as read (RMS, V on sigin or A on currin, as `Demod()`'s X and Y): R,
  phase and I or dI/dV are computed from them afterwards, as each extra field adds a full trace to the data (it
  doesn't shorten the longest trace: below);
  a normal `Demod()` still saves all five at every point. Each chosen aux input (`auxin0`, `auxin1`). Every trace the same length (duration x rate samples), a lost sample saved as NaN in its
  place, so traces stay aligned and the dataset grids. Time within a trace: `<name>_t`, the SAME array at every
  point (0, 1/rate, 2/rate, ... from the rate in force), as QCoDeS grids the data only then (checked: (T_mc, V_g,
  auxin0_t) as 3D in both environments; with each trace's own times it refuses). The MFLI's timestamps only place
  each sample in its slot (NaN where none came) and give each point's absolute start (a unix time, one value),
  for drift.

**Checked on the MFLI** (2026-12-14, dev4324, `python tools/stream_check.py`, 15 s per case):
- a sample is a dict of arrays: `timestamp`, the fields (a demodulator's `x`, `y`, `frequency`, `phase`, `auxin0`,
  `auxin1`, ...; the aux inputs' `auxin0`, `auxin1`) and a dict `time` whose `dataloss` and `blockloss` flag a
  loss;
- the demodulator's rate is rounded by the MFLI (1000, 10^4, 10^5 Sa/s asked: 837, 13,393, 107,143 given; the code
  reads it back);
- the aux inputs' rate, from the timestamps: 117,188, 14,648 and 916 Sa/s at averaging 3, 6 and 10
  (937.5 kSa/s / 2^n), and 234,375 Sa/s at averaging 0, the most it streams (`aux_rate()` in
  instruments/mfli_stream.py; a stream stops if its timestamps disagree);
- nothing lost when polling every 0.5 s (as the code does), up to 107 kSa/s from the demodulator and 234 kSa/s
  from the aux inputs; one loss (5 s of samples) at 107 kSa/s polled every 2 s.

**Built in three steps:** (1) the engine's first array acquisition (a trace per point, `ParameterWithSetpoints`,
the pre-flight check giving the size): built 2026-12-12, tested with a stand-in acquisition; (2) `Stream(...)` against the simulated MFLI (subscribe, `poll()`, trim to
length, NaN for losses): built 2026-12-12 (engine/acquire.py, instruments/mfli_stream.py, the simulated data server
in simulated/mfli.py; examples/streams.py); (3) fitted to the real format and rates: done 2026-12-14.

**Data volume:** 2000 Sa/s is 7.2 million samples an hour; the aux inputs at their top rate, 234,375 samples a
second (840 million an hour).

**The longest trace** (checked 2026-12-14, both environments): QCoDeS saves each trace in an SQLite row of its own
(one row per field, e.g. `auxin0` and `auxin1` apart, each with its own copy of the time axis), 8 bytes per
sample, and SQLite refuses a row over 1 GB. So each field's trace holds at most 1 GB / (2 x 8 B), about 62
million samples, however many fields: e.g. 4 min 27 s for the aux inputs at their top rate (averaging 0 to 2),
71 min at averaging 6, 19 h at averaging 10, 8.7 h for a demodulator at 2000 Sa/s. (Corrected twice: on
2026-12-12 this said one row per point, all fields sharing it; and it took the aux inputs' rate to be 15 MSa/s /
2^averaging, until measured on 2026-12-14.) Each point stores fields x 2 x samples x 8 B. Over the limit, the row would be refused only at
the END of the point, losing the trace (held in memory until then). **Decided: the pre-flight check refuses a
trace over the limit** (a PROBLEM, saying the longest duration at that rate); below it, it gives the size. A
measurement with traces doesn't keep the whole dataset in memory as well (QCoDeS's in_memory_cache, off).
Longer records later: one long stream split into consecutive traces. So the rate (or block averages) is chosen per measurement, and
the pre-flight check gives the size and refuses nothing (as planned for traces): a slow rate for a long record,
a fast one for seconds.

**The bench script** (`tools/stream_check.py`, written 2026-12-12, run 2026-12-14: results above; it only reads, nothing moves): for each
source, at a few rates and polling intervals, the samples received against those expected, any loss (DETECT,
and the timestamps), how long each poll() takes; the highest rate kept up with over the network; the fields of
a sample as returned (the nested dict), to write the code against the real format.

VNA traces are another acquisition on the same arrays: one trace per point (roadmap.md, "Next").
