# Hardware notes

## The instruments and their options

The addresses are in `scripts/my_setup/station_config.yaml`; the wiring in `scripts/my_setup/device.py`.

- **The MFLI** (dev4324) is the only digitiser. It has the **MF-MD** option: 4 demodulators and 4 oscillators
  (the code's demodulators 0 to 3 are LabOne's 1 to 4). Signal generation up to 500 kHz (MF-5M not known to be
  fitted).
  - **Two aux inputs** (Aux In 1 and Aux In 2), both under one node, `auxins/0`: in a sample they are `auxin0` and
    `auxin1`. This comes from Zurich Instruments' documents; `tools/stream_check.py` will confirm it on dev4324.
  - Only Aux In 1 feeds the Signal Output's "Add".
  - The code's `aux0` to `aux3` are LabOne's Aux Out 1 to 4.
  - `sigin.scaling` stays 1: the preamp's gain is in the code (`amp_sensitivity` in my_setup/device.py).
  - A **second MFLI** is available, for as long as it is needed.
- **Preamps:** SR570 (current) and SR560 (voltage). The SR570's bandwidth limits fast signals and higher harmonics:
  `reference/SR570_bandwidth_ref.py`.
- **The magnet:** one axis (Z), a Mercury iPS on its own Ethernet cable.
  - The switch heater **cannot be operated remotely**: take the magnet out of persistent mode by hand before a
    field sweep (the code only reads the heater).
  - DECS's control of the magnet is broken (a DECS update may fix it), so the code talks to the iPS directly.
- **The lines:**
  - RF lines: 0 to 13 dB attenuation depending on the configuration, dropping off from about 1 GHz; an RF upgrade
    is planned.
  - DC lines: low-passed at about 65 kHz (an estimate).
  - Whether there is a 50 Ω termination at the board is not known.
- **Also in the lab:**
  - Keithley sourcemeters (several models);
  - a Tektronix MSO64 oscilloscope, usable between cooldowns, e.g. for the lines' transfer functions;
  - a VNA, model to be confirmed.
- **The AWG5204's** sequencing licence is probably absent (to check).
- **Failures seen in practice:**
  - the MFLI is very reliable, but its LabOne session can go stale after weeks of running;
  - decs_visa drops on DECS's glitches and slow replies (below);
  - the iPS occasionally hangs;
  - the AWG's mode switches are slow (below).

  An unattended queue should carry on past these where it safely can ([running_measurements.md](running_measurements.md), "A lost connection").
- **The lab PC is offline:** no online accounts, no remote access (IT won't network it), and its clock drifts from
  the Proteox's.

## Known issues for future users

### The Mercury iPS (magnet) driver is locally modified

The magnet only has a Z axis, which the standard QCoDeS driver doesn't support, so the installed copy of

    <conda env>/Lib/site-packages/qcodes/instrument_drivers/oxford/MercuryiPS_VISA.py

was edited by hand (since July 2026; details, and how to make them again, in
[lab_pc_environment.md](lab_pc_environment.md)):

1. the check that only allows TCP/IP socket addresses was commented out, for the old serial address. Since
   November 2026 the iPS is on Ethernet (`TCPIP0::169.254.204.50::7020::SOCKET`), so it is no longer edited
   (not in `qcodes-2026-12`, qcodes 0.63);
2. the creation of the GRPX / GRPY / GRPZ power supplies is wrapped in try/except. Kept as on the lab PC, but
   the line after it reads all three supplies anyway (lab_pc_environment.md): the place to look if a new
   environment doesn't connect;
3. the pulse-tube temperature parameters (`pt1_temp`, `pt2_temp`) are commented out: this iPS answers `N/A`
   for them, and each snapshot logs a warning. **Needed** (for clean logs). `magnet_temp` works and stays
   (checked 2026-11-25).

Updating qcodes or creating a new environment replaces that file and removes the edits. A packed copy of an
edited environment keeps them (lab_pc_environment.md).

Older copies of the driver (the lab PC's, November 2026) have no `heater_switch` parameter. The switch-heater
check then reads the heater with the same command (`SIG:SWHT`) through the driver's own reader instead, so it
works with both. The magnet stays on this direct connection; the Proteox code doesn't use
DECS's magnet commands.

### The Proteox (oi.DECS)

Reached through decs_visa, a small server from Oxford Instruments on the lab PC (setting it up:
[lab_pc_environment.md](lab_pc_environment.md); the design: [design_proteox.md](design_proteox.md)):

- decs_visa ends its DECS session on **any** error from DECS (it answers `SHUTDOWN` and exits): that is the
  "booted out" seen before. `instruments/proteox.py` restarts it and repeats the reading, within limits.
- DECS must be in **remote** mode, with no other user (the GUI's controller included) holding control.
- DECS is at version **0.5.1.1312** (host `decs-5579d1`). decs_visa must use its command list for DECS 1.4 and
  below (`Proteox_cmd_uri_v0`) to set anything: a one-line change in its `command_parser.py`
  (lab_pc_environment.md). DECS's diagnostics show the older command names on this fridge.
- **The network:** the lab PC reaches DECS through a USB-Ethernet adapter cabled to the Proteox's **LAN** port
  (`ws://192.168.1.254:8080/ws`; the adapter gets its address automatically). The WAN port (`eth0`) has no IPv4
  address on a direct cable and doesn't serve DECS over IPv6: it would need Oxford Instruments to give it a
  fixed address. Keep the Proteox off the instrument switch: on its network the MFLI and AWG take addresses from
  it (`192.168.1.x`) and drop their `169.254.x.x` ones.
- `python tools/proteox_check.py` (read-only) works (2026-11-26: connected in 3.7 s, 5 of 5 readings, 10 of 10 in the
  background). Setting the mixing chamber works (round 3, 2026-11-30), with the read-back made patient since:
  DECS takes a few seconds to show a new setpoint. By hand: `python tools/proteox_set_check.py`.
- **DECS is sometimes slow to answer** (round 3, 2026-11-30): during longer runs some readings took over 10 s.
  The code then gave up, which stopped decs_visa's socket thread, so decs_visa was restarted, again and again,
  until the reconnection limit made the readings unavailable for ~7 minutes; `T_mc_time` showed gaps of up to
  ~20 s. The thermometer itself is read at about 1 Hz on the instrument, but the DECS GUI updates more slowly.
  Since then the code waits up to 60 s for a reply, and logs how long the replies take (a summary at the end:
  "Proteox: N replies: median ..., slowest ..."). Confirmed: e.g. 60 replies, median ~5 s, 95 % within 11 s,
  slowest 11.1 s. So a new reading comes about every 5 s, and a new setpoint also takes a few seconds to show
  (setting reads it back for up to 30 s, and sends it again if needed).

### The Tektronix AWG5204

The QCoDeS driver only accepts the AWG5208. `scripts/instruments/awg5204.py` is a project class that works
with the **unmodified** driver, so no edit in site-packages is needed (an older hand edit on the lab PC can
stay or go). All AWG voltages are into 50 Ω; a high-impedance load (e.g. a gate) sees up to twice as much.
Our waveforms appear in the AWG's waveform list as `lab_<pulse name>` (and `lab_<pulse name>_2` for a swept
pulse: the two take turns).

Found on the bench (round 2), and handled in `awg5204.py`:
- **The sample rate is fixed at 2.5 GSa/s on this AWG**, so every waveform is written at that rate. A pulse
  written for 10 MSa/s played 250 x too fast. `CLOCk:SRATe` is accepted with no error but ignored (with
  `ARSettings` off, the clock internal, nothing on channels 2-4, no IQ option), and the front panel (Setup >
  Clock) won't change it either; the licence list shows "sample rate range 2.5 GSa/s to 5 GSa/s". The code
  reads the sample rate and channel amplitude back before the output goes on. (DDR, under Setup > Channel >
  DAC options, interpolates the output to 5 GSa/s without changing the timing: leave it off.)
- **Mode switches are slow:** AWG to function generator mode (or back) can take a couple of minutes (round 3).
  The code only switches when needed and waits for it (up to 5 minutes); the AWG's command timeout is 30 s
  (`station_config.yaml`).
- **Deleting a waveform from the list stops the AWG** (its manual, `WLISt:WAVeform:DELete`, which also says
  "If the channel is on, it will be switched off"). A swept pulse replaces the waveform that isn't playing,
  so after each change the code starts the AWG again if needed, then waits 10 τ before the next point. If
  the channel's output was switched off, the run stops.
- The channel offset (`SOURce:VOLTage:OFFSet`) only applies on the DC Amplified path, not DC High BW.

### The sample board (QBoard-II): bond a pulsed gate to the RF pad

Each bias tee has an RF ("fast") pad and a DC pad. A gate that gets pulses goes on the **RF pad**: it carries the
DC (through the 50 kΩ) and the pulses (through the 22 nF). On the DC pad only about 2 % of a pulse arrives. The
details and the circuit: [pulses.md](pulses.md), "Which pad to bond a pulsed gate to".

## Checked on hardware (November 2026, dummy device)

- The sweep engine and the new main.py: DC I = V/R, lock-in dI/dV = 1/R, the queue and per-measurement
  settings, Ctrl+C and the safety rules.
- `aux_dc_add`: the DC added from Aux In 1 **is** cut when the sigout is switched off. With add, the sigout BNC
  reached about 12 V on a multimeter; the code keeps a conservative 10 V limit on DC + AC (`SIGOUT_ADD_LIMIT`
  in `scripts/instruments/mfli.py`).
- The AWG: levels right (peak-to-peak within 1 %; offsets of a few mV), output path DCHB, uploads well under
  1 s for up to a million samples over Ethernet.
- Round 2 (lab_test_plan_round2.md, kept locally, not in the repository):
  - Part A (the fixes after round 1, the console and log file): checked, and its findings fixed (A7, done later
    in round 3, below).
  - Part B, the magnet: all of it (B1 to B5), with the lab PC's older driver.
  - Part C, pulses on the bench: checked, then fixed for what it found: the AWG's fixed 2.5 GSa/s, slow mode
    switches, the channel amplitude from 25 mVpp, and the function generator's limits (0 Vpp, 25 kHz). After
    the fixes: a function-generator sweep of `vpp` from 0 works.
  - Part D, a long unattended run: completed with no errors (its run times against the estimates: to compare).
  - Part E, pulses on a cold device: E1, the peak split, as expected (a square of height V splits a Coulomb peak
    by V: the line's attenuation, the open end's ×2 and the bonding are right).
  - Part F (`aux_dc_external`): not needed for now.
  - Later (round 3, part S): A7 works; small pulses in AWG mode use the 25 mVpp minimum channel amplitude
    correctly; `dc_shift` on the bench moves the auxout by the pulse's average (2.504 mV for a 0 to 5 mV square;
    the auxout reads ~60 µV low at any setting, an offset of the output). E3 and E4 data taken, to analyse: the
    unattenuated lines carry the pulse as intended up to about 1.2 to 1.5 GHz (the AWG's 2.5 GSa/s limit).
- Round 3 (lab_test_plan_round3.md, kept locally, not in the repository; 2026-11-30): this version and the new environment
  on the lab PC; the Proteox read (Q) and set; time axes and events; the AWG check; results and the fixes they
  led to are in the plan.

## Still to be checked on hardware

In [roadmap.md](roadmap.md), "Lab checks still to do".

(`main_classic.py` and the original scripts in `measurements/` were removed on 2026-11-23: the MFLI side of the
engine is trusted. What they did is recorded in `scripts/tests/recordings/`, and the engine is still compared
with it.)
