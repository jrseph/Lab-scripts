===========================================
    Workflow for the measurement script
===========================================


config/station_config.yaml contains the physical connection information for each instrument. Should only need to be modified rarely.

1. The user should only need to interact with the section in main.py under "User selection here". They choose their metadata (sample name etc) and then uncomment the relevant code block(s) for the measurement they wish to run. Currently there is no interactive prompting for measurement parameters such as voltage arrays; the user manually inputs these into the functions.

2. Based on the requested measurements, required_instruments is updated. Upon running main.py, the script runs config/build_config.py which interactively updates config/last_config.yaml for the relevant instruments. Pressing enter at any stage defaults to the last setting; skipping configuring an instrument entirely keeps all of the most recent settings.

3. The function initialise_station() then returns the QCoDeS station with the requested instruments added, using the addresses from config/station_config.yaml. The database is initialised and the QCoDeS experiment object is created.

4. Then the individual instruments are configured. Currently only supports configuring the MFLI for lock-in measurements.

Note: for the MFLI, setting the oscillator frequency to 0Hz means it acts effectively like a low-pass filtered sourcemeter. In this case, the readout from the demodulator is directly the amplitude of the (DC) current or voltage signal. For a nonzero frequency, R gives the RMS value of the oscillating input signal and then can be converted into a differential conductance.

5. Then the selected measurement loops are executed. Each measurement loop creates its own QCoDeS Measurement object with the relevant measurement name. It also adds metadata to the dataset. Not sure if plottr-inspectr supports viewing metadata directly, but SQLite DB browser will support it, or it can be loaded in Python with dataset.metadata.

6. To view the data and live plotting, open plottr-inspectr, load the relevant database and increase the refresh interval from 0 seconds.
