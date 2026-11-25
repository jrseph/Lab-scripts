# The lab PC's Python environment

What the code needs installed, and how to set up a new environment on the lab PC (or any PC that runs the
measurements). The lab PC is offline, so the environment is built on a PC with internet (e.g. the laptop),
checked there, and copied.

**Keep the lab PC's current environment** until the new one has run a real measurement: it is the one known to
work with every instrument today.

## What runs where

| Instrument | How the code reaches it | Needs on the PC |
|---|---|---|
| MFLI lock-in | Zurich Instruments' own connection (`zhinst`), to the MFLI's data server | `zhinst-core` matching the MFLI's LabOne version (below) |
| AWG5204, Mercury iPS | VISA (`TCPIP0::...` addresses in `config/station_config.yaml`) | **NI-VISA** installed on the PC (or the `pyvisa-py` package instead) |
| Proteox | decs_visa, a small server from Oxford Instruments on this PC, through a local socket | decs_visa's folder, and its two packages in the environment (below) |

## The packages

`requirements.txt` (in the repository's top folder) lists them, at versions known to work together (the
laptop's environment, November 2026, Python 3.10). Things to know about them:

- **Python 3.10** (3.10 to 3.12 are fine; decs_visa needs 3.13 or older).
- **`zhinst-core` must match the LabOne version on the MFLI** (version 26.1.x goes with LabOne 26.01). The safe
  choice is the version in the lab PC's current environment (`pip show zhinst-core` there), which is known to
  work with this MFLI; change the line in `requirements.txt` if it differs.
- **`pydantic` version 2** (the settings and descriptions use it; version 1 won't work).
- **`autobahn` exactly 24.4.2, and `python-dotenv`**: what decs_visa's server needs (its own `requirements.txt`
  also lists `pyvisa` and `pyvisa-py`, but only for its example client). So decs_visa runs in the measurement
  environment too, and `config/station_config.yaml` needs no `python` setting for it.
- **`PyVISA` 1.15**: qcodes 0.52 asks for a version below 1.16.
- `pandas` is needed by the pre-flight check (its filter settling table), not only for analysis.
- `scipy` and `PyVISA-sim` are only for the tests; `broadbean` only for `Samples.from_broadbean`.
- **`git`** (installed with conda below), to keep the code's history on the lab PC too.

## Building it (on a PC with internet)

```
conda create -n qcodes-2026 python=3.10 git
conda activate qcodes-2026
pip install -r requirements.txt
```

Then, still on that PC:

1. **The iPS driver** (next section): make the three edits in the new environment's copy.
2. **The tests**, from the `scripts` folder: `python tests/run_all.py`. All must pass.

## Copying it to the lab PC (offline)

With `conda-pack`, which copies a whole environment as one file:

```
conda install -n base -c conda-forge conda-pack           (once, on the PC with internet)
conda pack -n qcodes-2026 -o qcodes-2026.zip --format zip
```

On the lab PC:

1. Unzip it into a new folder in Anaconda's `envs` folder, e.g. `C:\Users\<lab user>\anaconda3\envs\qcodes-2026`
   (the folder name is the environment's name).
2. Run `Scripts\conda-unpack.exe` in that folder, once: it fixes the paths inside the environment.
3. `conda activate qcodes-2026`, then from the `scripts` folder `python tests/run_all.py` again.
4. A first measurement on the dummy device (part A of the lab test plan) before anything on a real device.

The edits to the iPS driver travel with the packed environment, since they are files inside it.

## The Mercury iPS driver: three edits

QCoDeS's driver assumes a three-axis magnet; ours has only Z. The installed copy of

    <environment>\Lib\site-packages\qcodes\instrument_drivers\oxford\MercuryiPS_VISA.py

has three edits, compared with the unmodified qcodes 0.52.0 (checked 2026-11-23, on the laptop's copy):

1. **The address check is commented out** (the block that refuses an address not ending in `SOCKET`). It was
   for the old serial address; the iPS is now on Ethernet (`...::7020::SOCKET`), so it is no longer needed.
2. **The creation of the GRPX / GRPY / GRPZ supplies is wrapped in try/except** (in `OxfordMercuryiPS.__init__`,
   the loop `for grp in ["GRPX", "GRPY", "GRPZ"]`), so the missing X and Y don't stop the connection.
   **Needed.**
3. **The two pulse-tube temperature parameters are commented out** (`pt1_temp`, `pt2_temp`). This iPS has no
   such sensors: it answers `N/A`, which the driver can't read as a number (`ValueError: could not convert
   string to float: 'N/'`), so every snapshot, at the start of each magnet measurement's dataset, logs a warning
   for each. **Needed** (to keep the logs clean). `magnet_temp` works: leave it in (checked on the lab PC,
   2026-11-25). The laptop's older environment has all three commented out; that works too.

A fresh environment (or updating qcodes) replaces that file and loses all three: the iPS then fails to connect.
Copy them from the old environment's file, or the laptop's. (A project class for the iPS, like the AWG's in
`instruments/awg5204.py`, would make the edits unnecessary; it is on the list, to be checked with the magnet.)

The lab PC's current driver is older than 0.52 (it has no `heater_switch`); the code works with both.

## decs_visa, for the Proteox

decs_visa holds the session with DECS (the Proteox's control software) and answers simple commands on a local
port. `instruments/proteox.py` starts it when needed and stops it at the end. To set it up:

1. **Get it**, on a PC with internet: `git clone https://github.com/decs-visa/_decsvisa` (or download it as a
   zip from that page). Copy the folder to the lab PC, e.g. `C:\Users\<lab user>\Documents\decs_visa`.
2. **Its settings file**: in its `src` folder, copy `.env_dummy` to `.env` and fill it in:

   | Setting | Value |
   |---|---|
   | `WAMP_USER` | `API_Controller_1` (decs_visa's suggestion: the DECS GUI then shows that remote control is on) |
   | `WAMP_USER_SECRET` | that user's password on the Proteox |
   | `WAMP_REALM` | `ucss` |
   | `WAMP_ROUTER_URL` | `ws://<the Proteox's IP address>:8080/ws` (the DECS GUI: System tab, About) |
   | `BIND_SERVER_TO_INTERFACE` | `localhost` (only this PC can connect: keep it so) |
   | `SERVER_PORT` | `33576` (the same as `port` in `config/station_config.yaml`) |

   The file holds a password: keep it out of anything shared (the code's zip, emails).
3. **`config/station_config.yaml`**: set `decs_visa_folder` in the `proteox` entry to that `src` folder.
4. **DECS**: in **remote** mode, with no other user holding control (the DECS GUI's own controller included).
   Switching from local to remote needs the Admin_Controller login (the QCoDeS driver's notes).
5. **Check it**, from the `scripts` folder: `python proteox_check.py`. It is read-only: it starts decs_visa,
   reads the mixing chamber temperature a few times and in the background, stops decs_visa, and prints a
   summary. If it fails, the summary says why, and decs_visa's own log (`decs_visa.log` in its `src` folder)
   has the details.
6. **Then, in main.py**, `read_fridge = True` puts the mixing chamber temperature in every run's metadata, and
   `Temperature("T_mc")` can be acquired (docs/running_measurements.md, "The fridge").

decs_visa's own messages, and what they mean (from its README):

| In decs_visa.log | Meaning |
|---|---|
| `DECS system is not in remote control mode` | switch DECS to remote |
| `DECS system is under control: GUI_Controller_1` | someone (here the GUI) holds control: release it |
| `wamp.error.authentication_failed` | wrong password in `.env` |
| `oi.decs.router.error.no_such_user` | wrong user name in `.env` |
| `Unable to bind socket server` | something else is using the port (another decs_visa?) |
| `Ready to process WAMP RPCs` | working |

**The DECS version.** The Proteox's DECS is at 0.x, older than any version decs_visa's command list covers (1.4
and below, and 1.7). Reading the mixing chamber uses the same command in both, so it should work now (the code
logs a warning about the version). Setting temperatures waits for the DECS update; after it, check that
decs_visa's command list (`src\decs_visa_tools\command_dictionary.py`, the one `command_parser.py` imports)
matches the new version.

If decs_visa ever needs its own environment (e.g. a qcodes update that conflicts with autobahn 24.4.2): create
one with Python 3.12, `pip install -r requirements.txt` in decs_visa's folder, and set `python` in the `proteox`
entry to that environment's `python.exe`.

## Static addresses

The instruments' addresses are in `config/station_config.yaml`. The MFLI's changed on its own once (it uses an
automatic 169.254.x.x address); fixed addresses for every instrument, on one private subnet of the lab PC's
instrument network adapter, avoid that. Update the file when they change.
