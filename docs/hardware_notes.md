# Hardware notes

## Known issues for future users

### The Mercury iPS (magnet) driver is locally modified

The magnet only has a Z axis, which the standard QCoDeS driver doesn't support, so the installed copy of

    <conda env>/Lib/site-packages/qcodes/instrument_drivers/oxford/MercuryiPS_VISA.py

was edited by hand (July 2026). Compared with the unmodified qcodes 0.52.0 there are **three** edits (the
laptop's copy, checked 2026-11-23; details in [lab_pc_environment.md](lab_pc_environment.md)):

1. the check that only allows TCP/IP socket addresses is commented out (for the old serial address). Since
   November 2026 the iPS is on Ethernet (`TCPIP0::169.254.204.50::7020::SOCKET`), so it is no longer needed;
2. the creation of the GRPX / GRPY / GRPZ power supplies is wrapped in try/except. **Needed**;
3. the pulse-tube temperature parameters (`pt1_temp`, `pt2_temp`) are commented out: this iPS answers `N/A`
   for them, and each snapshot logs a warning. **Needed** (for clean logs). `magnet_temp` works and stays
   (checked 2026-11-25).

Updating qcodes or creating a new environment replaces that file and removes the edits: the iPS will then fail
to connect. A packed copy of an edited environment keeps them (lab_pc_environment.md).

The lab PC's driver is older than the current QCoDeS one: it has no `heater_switch` parameter. The
switch-heater check reads the heater with the same command (`SIG:SWHT`) through the driver's own reader
instead, so it works with both. The magnet stays on this direct connection; the Proteox code doesn't use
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
- `python proteox_check.py` (read-only) works (2026-11-26: connected in 3.7 s, 5 of 5 readings, 10 of 10 in the
  background). Setting is built but not yet tried on the fridge: `python proteox_set_check.py`.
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
  in `scripts/measurements/instrument_helpers/mfli.py`).
- The AWG: levels right (peak-to-peak within 1 %; offsets of a few mV), output path DCHB, uploads well under
  1 s for up to a million samples over Ethernet.
- Round 2 ([lab_test_plan_round2.md](lab_test_plan_round2.md)):
  - Part A (the fixes after round 1, the console and log file): checked, and its findings fixed, except A7
    (`aux_dc_add` with the sigout on), still to do.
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
- Round 3 ([lab_test_plan_round3.md](lab_test_plan_round3.md), 2026-11-30): this version and the new environment
  on the lab PC; the Proteox read (Q) and set; time axes and events; the AWG check; results and the fixes they
  led to are in the plan.

## Still to be checked on hardware

- Round 2: E2 on a cold device (`dc_shift` moves the pair of peaks by half the pulse height).
- Round 3: setting the mixing chamber to new values (T1, T3, T4, T4b) with the patient read-back; R6 again (the
  AWG checked before the queue); R8 and R9 once the instruments have fixed addresses (whether zhinst's
  connection to the MFLI recovers within the same run is still the one thing not seen).

(`main_classic.py` and the original scripts in `measurements/` were removed on 2026-11-23: the MFLI side of the
engine is trusted. What they did is recorded in `scripts/tests/recordings/`, and the engine is still compared
with it.)
