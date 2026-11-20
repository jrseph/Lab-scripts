# Hardware notes

## Known issues for future users

### The Mercury iPS (magnet) driver is locally modified

The magnet only has a Z axis, which the standard QCoDeS driver doesn't support, so the installed copy of

    <conda env>/Lib/site-packages/qcodes/instrument_drivers/oxford/MercuryiPS_VISA.py

was edited by hand (July 2026):

1. the check that only allows TCP/IP socket addresses was commented out (to allow the serial address used
   then, `ASRL3::INSTR`). Since November 2026 the iPS is on Ethernet
   (`TCPIP0::169.254.204.50::7020::SOCKET`), so this edit is no longer needed (it does no harm);
2. the creation of the GRPX / GRPY / GRPZ power supplies was wrapped in try/except. **Still needed.**

Updating qcodes or creating a new environment replaces that file and removes these edits: the iPS will then
fail to connect. Re-apply edit 2 by hand (details next to the `mips` entry in
`scripts/config/station_config.yaml`).

The lab PC's driver is older than the current QCoDeS one: it has no `heater_switch` parameter. The
switch-heater check reads the heater with the same command (`SIG:SWHT`) through the driver's own reader
instead, so there is no need to update qcodes for it. This should be temporary: the plan is to control the magnet (and fridge
temperatures) through the Proteox / oi.DECS software once it has been updated, which would replace this
driver entirely.

### The Tektronix AWG5204

The QCoDeS driver only accepts the AWG5208. `scripts/instruments/awg5204.py` is a project class that works
with the **unmodified** driver, so no edit in site-packages is needed (an older hand edit on the lab PC can
stay or go). All AWG voltages are into 50 Ω; a high-impedance load (e.g. a gate) sees up to twice as much.
Our waveforms appear in the AWG's waveform list as `lab_<pulse name>` (and `lab_<pulse name>_1`, `_2`, ...,
one per value, for a swept pulse).

Found on the bench (round 2), and handled in `awg5204.py`:
- **The sample rate is fixed at 2.5 GSa/s on this AWG.** A pulse written for 10 MSa/s played at 2.5 GSa/s
  (250 x too fast). `CLOCk:SRATe` is accepted with no error but ignored, with `ARSettings` off, the clock
  internal, nothing on channels 2-4 and no IQ option (`awg_rate_check.py`), and the front panel (Setup >
  Clock) won't change it either; the licence list shows "sample rate range 2.5 GSa/s to 5 GSa/s". The code
  reads the sample rate and channel amplitude back before the output goes on. (DDR, under Setup > Channel >
  DAC options, interpolates the output to 5 GSa/s without changing the timing: leave it off.)
- `awg_load_while_playing_check.py` (bench): does the AWG keep playing while a new waveform is loaded,
  assigned, or another deleted? It decides how swept pulses with thousands of values are played.
- **Mode switches are slow:** AWG to function generator mode (or back) can take about a minute. The code
  only switches when needed and waits for it (up to 3 minutes); the AWG's command timeout is 30 s
  (`station_config.yaml`).
- **Replacing a waveform in the list stops the AWG** (its manual, `WLISt:WAVeform:DELete`), so a swept pulse
  uploads every value before it starts.
- The channel offset (`SOURce:VOLTage:OFFSet`) only applies on the DC Amplified path, not DC High BW.

## Checked on hardware (November 2026, dummy device)

- The sweep engine and the new main.py: DC I = V/R, lock-in dI/dV = 1/R, the queue and per-measurement
  settings, Ctrl+C and the safety rules.
- `aux_dc_add`: the DC added from Aux In 1 **is** cut when the sigout is switched off. With add, the sigout BNC
  reached about 12 V on a multimeter; the code keeps a conservative 10 V limit on DC + AC (`SIGOUT_ADD_LIMIT`
  in `scripts/measurements/instrument_helpers/mfli.py`).
- The AWG: levels right (peak-to-peak within 1 %; offsets of a few mV), output path DCHB, uploads well under
  1 s for up to a million samples over Ethernet.

## Still to be checked on hardware

All in [lab_test_plan_round2.md](lab_test_plan_round2.md):

- The changes made after the first lab test, and the console and log file (Part A), in particular: the AWG
  creating its waveform folder (`MMEMory:MDIRectory`), and Aux In 1 being read from the demodulator sample
  (`auxin0`) when the `add` setting has to change with the sigout on.
- The magnet (Part B), and a long unattended run (Part D).
- Pulses in measurements (Part C, on the bench): the order on a scope, replacing a waveform by name on the AWG
  (`WLISt:WAVeform:DELete`), the function generator reporting "Running" after Play, the step on the gate when
  the AWG output is switched, and a swept setting: that the AWG keeps running when a channel is switched to
  another (already uploaded) waveform while it plays. The sample-rate fix: the frequencies on a scope.
- `scripts/pulses/lines.py` assumes the gate end of a fast line is an open circuit (twice the 50 Ω voltage):
  check that a square pulse of height V splits a Coulomb peak by V (Part E).
- Once the engine is trusted: delete `main_classic.py` and the scripts in `measurements/` it uses.
