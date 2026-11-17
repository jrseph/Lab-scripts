===========================================
    Workflow for the measurement script
===========================================


config/station_config.yaml contains the physical connection information for each instrument. Should only need to be modified rarely.

1. The user should only need to interact with the section in main.py under "User selection here". They choose their metadata (sample name etc) and then uncomment the relevant code block(s) for the measurement they wish to run. Currently there is no interactive prompting for measurement parameters such as voltage arrays; the user manually inputs these into the functions.

2. Based on the requested measurements, required_instruments is updated. Upon running main.py, the script runs build_config() (in config/user_config.py) which interactively updates config/last_config.yaml for the relevant instruments. Pressing enter at any stage defaults to the last setting; skipping configuring an instrument entirely keeps all of the most recent settings.

3. The function initialise_station() then returns the QCoDeS station with the requested instruments added, using the addresses from config/station_config.yaml. The database is initialised and the QCoDeS experiment object is created.

4. Then the individual instruments are configured. Currently only supports configuring the MFLI for lock-in measurements.

Note: for the MFLI, setting the oscillator frequency to 0Hz means it acts effectively like a low-pass filtered sourcemeter. In this case, the readout from the demodulator is directly the amplitude of the (DC) current or voltage signal. For a nonzero frequency, R gives the RMS value of the oscillating input signal and then can be converted into a differential conductance.

5. Then the selected measurement loops are executed. Each measurement loop creates its own QCoDeS Measurement object with the relevant measurement name. It also adds metadata to the dataset. plottr-inspectr shows each dataset's metadata; it can also be seen with an SQLite DB browser (each metadata key is a column of the `runs` table, so it can be used for filtering), or loaded in Python with dataset.metadata.

6. To view the data and live plotting, open plottr-inspectr, load the relevant database and increase the refresh interval from 0 seconds.


===========================================
    Known issues for future users
===========================================

Mercury iPS (magnet) driver is locally modified
-----------------------------------------------
The magnet power supply is currently connected directly to the lab PC by USB (serial), and the
magnet only has a Z axis. The standard QCoDeS driver supports neither, so the installed copy of
    <conda env>/Lib/site-packages/qcodes/instrument_drivers/oxford/MercuryiPS_VISA.py
was edited by hand (July 2026):
  1. the check that only allows TCP/IP socket addresses was commented out (to allow ASRL3::INSTR);
  2. the creation of the GRPX / GRPY / GRPZ power supplies was wrapped in try/except.
Updating qcodes or creating a new environment replaces that file and removes these edits: the iPS
will then refuse to connect. Re-apply them by hand (details next to the `mips` entry in
config/station_config.yaml).
This should be temporary: the plan is to control the magnet (and fridge temperatures) through the
Proteox / oi.DECS software once it has been updated, which would replace this driver entirely.
