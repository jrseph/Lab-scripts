# The lab PC's Python environment

What the code needs installed, and how to set up a new environment on the lab PC (or any PC that runs the
measurements). The lab PC is offline, so the environment is built on a PC with internet (e.g. the laptop),
checked there, and copied.

**Keep the lab PC's current environment** until the new one has run a real measurement: it is the one known to
work with every instrument today. (December 2026: the old one is `qcodes-2026`, qcodes 0.52; the new one,
`qcodes-2026-12`, qcodes 0.63, was built on the laptop and has been in use on the lab PC since 2026-12-11.)

## What runs where

| Instrument | How the code reaches it | Needs on the PC |
|---|---|---|
| MFLI lock-in | Zurich Instruments' own connection (`zhinst`), to the MFLI's data server | `zhinst-core` matching the MFLI's LabOne version (below) |
| AWG5204, Mercury iPS | VISA (`TCPIP0::...` addresses in `my_setup/station_config.yaml`) | **NI-VISA** installed on the PC (or the `pyvisa-py` package instead) |
| Proteox | decs_visa, a small server from Oxford Instruments on this PC, through a local socket | decs_visa's folder, and its two packages in the environment (below) |

## The packages

`requirements.txt` (in the repository's top folder) lists them, at versions known to work together (the
laptop's `qcodes-2026-12`, December 2026: the newest versions then, except where it says why not). Things to
know about them:

- **Python 3.12** (qcodes 0.63 and plottr 0.18 need 3.12 or newer; decs_visa needs 3.13 or older).
- **`zhinst-core` must match the LabOne version on the MFLI** (version 26.1.x goes with LabOne 26.01). The safe
  choice is the version in the lab PC's current environment (`pip show zhinst-core` there), which is known to
  work with this MFLI; change the line in `requirements.txt` if it differs. `zhinst-qcodes` and
  `zhinst-toolkit` are held at the versions used with the MFLI so far (0.7.0 and 1.3.0): newer ones can only be
  checked on the MFLI itself.
- **`pydantic` version 2** (the settings and descriptions use it; version 1 won't work).
- **`autobahn` exactly 24.4.2, and `python-dotenv`**: what decs_visa's server needs (its own `requirements.txt`
  also lists `pyvisa` and `pyvisa-py`, but only for its example client). So decs_visa runs in the measurement
  environment too, and `my_setup/station_config.yaml` needs no `python` setting for it.
- **`PyVISA` 1.16**: qcodes 0.63 asks for a version below 1.17.
- `pandas` is needed by the pre-flight check (its filter settling table), not only for analysis.
- `scipy` and `PyVISA-sim` are only for the tests; `broadbean` only for `Samples.from_broadbean`.
- **`git`** (installed with conda below), to keep the code's history on the lab PC too.

## Building it (on a PC with internet)

```
conda create -n qcodes-2026-12 python=3.12 git
conda activate qcodes-2026-12
pip install -r requirements.txt
```

Then, still on that PC:

1. **The iPS driver** (next section): make edits 2 and 3 in the new environment's copy.
2. **The tests**, from the `scripts` folder: `python tests/run_all.py`. All must pass.

## Copying it to the lab PC (offline)

With `conda-pack`, which copies a whole environment as one file:

```
conda install -n base -c conda-forge conda-pack           (once, on the PC with internet)
conda pack -n qcodes-2026-12 -o E:\qcodes-2026-12.zip --format zip
```

(About 15 minutes on the laptop, and under 1 GB.) Write the zip straight to the USB stick (`E:` here), or anywhere
outside a synced folder such as OneDrive. Take the code folder too, and the qcodes++ folder if InSpectra Gadget is
wanted there. On the lab PC, in an Anaconda Prompt:

1. `conda info --envs` shows where the environments are (the `envs` folder). Unzip into a new folder there,
   named after the environment, and leave the old environment's folder as it is:
   ```
   mkdir <envs folder>\qcodes-2026-12
   tar -xf E:\qcodes-2026-12.zip -C <envs folder>\qcodes-2026-12
   ```
   (`tar` comes with Windows; Explorer's Extract All works too, more slowly.)
2. `conda activate qcodes-2026-12`, then `conda-unpack`, once: it fixes the paths inside the environment.
   `pip show zhinst-core` should give the same version as in the old environment.
3. The code into a NEW folder next to the old one (the old one stays as the fallback), and from its `scripts`
   folder `python tests/run_all.py`, before changing any settings: some tests read `my_setup/`. Then the old
   folder's `main.py` and `my_setup/` (the lab's settings, queue and instrument addresses) copied over the new
   ones. (Once, for code from before 2026-12-12: the addresses were in `config/station_config.yaml`; copy that
   file into `my_setup/`. Until then a run, and `tools/lab_status.py`, say it is missing.)
4. A first measurement on the dummy device (the first part of the lab checklist) before anything on a real device.
5. For `qcodes-2026-12` (new versions of everything except the MFLI's packages and decs_visa's autobahn), also
   check each instrument once: the iPS connects and reads the field (if it doesn't: edit 2, below); the MFLI;
   the AWG, with a pulsed measurement on the dummy device (PyVISA 1.16); `python tools/proteox_check.py`; and
   `plottr-inspectr` on the new data (see "plottr on the lab PC" below). Until all of that works, the old
   environment is the one to measure with.

The edits to the iPS driver travel with the packed environment, since they are files inside it. So do
`gadget.bat` and its `.pth` file (InSpectra Gadget, below). On the lab PC the `.pth` file's one line still names
the laptop's qcodes++ folder, so Gadget isn't found until it is changed: copy the qcodes++ folder there (e.g.
`C:\Users\<lab user>\dev\qcodespp`), then, with the environment active,
`notepad %CONDA_PREFIX%\Lib\site-packages\qcodespp_checkout.pth`, and put that folder's path as its line.
`python -c "import qcodespp; print(qcodespp.__file__)"` checks it.

## The Mercury iPS driver: local edits

QCoDeS's driver assumes a three-axis magnet; ours has only Z. The installed copy of

    <environment>\Lib\site-packages\qcodes\instrument_drivers\oxford\MercuryiPS_VISA.py

is edited by hand. In qcodes 0.63 (the upgraded environment, 2026-12-03) each edit is marked `LOCAL EDIT` in
the file:

1. **The address check: no longer edited.** It refuses an address not ending in `SOCKET`, and was commented
   out for the old serial address; the iPS is now on Ethernet (`...::7020::SOCKET`), so it stays as it is.
2. **The creation of the GRPX / GRPY / GRPZ supplies is wrapped in try/except** (in `OxfordMercuryiPS.__init__`;
   in qcodes 0.63 three separate blocks, each wrapped; in 0.52 one loop, `for grp in ["GRPX", "GRPY", "GRPZ"]`),
   so a supply that can't be created is skipped with a warning. Kept as on the lab PC. But creating a supply
   doesn't talk to the iPS, and the next line (`self._target_vector = FieldVector(x=self.GRPX.field(), ...)`)
   reads all three, so a supply that really can't be created still stops the connection there (checked on
   QCoDeS's simulated iPS, qcodes 0.52 and 0.63 alike). If a new environment doesn't connect to the magnet,
   look at that line first.
3. **The two pulse-tube temperature parameters are commented out** (`pt1_temp`, `pt2_temp`). This iPS has no
   such sensors: it answers `N/A`, which the driver can't read as a number (`ValueError: could not convert
   string to float: 'N/'`), so every snapshot, at the start of each magnet measurement's dataset, logs a warning
   for each. **Needed** (to keep the logs clean). `magnet_temp` works: leave it in (checked on the lab PC,
   2026-11-25). The laptop's older environment has all three commented out; that works too.

A fresh environment (or updating qcodes) replaces that file and loses the edits. Make them again by hand in the
new file: don't copy an old file over a newer one, as the rest of the driver changes between versions. (A
project class for the iPS, like the AWG's in `instruments/awg5204.py`, would make the edits unnecessary; it is
in the roadmap, but not a priority: the edits are small.)

Older copies of the driver have no `heater_switch` parameter (the lab PC's, November 2026); the code works with
both.

## InSpectra Gadget (analysis, on the laptop)

qcodes++'s offline plotter, with the `.db` loader being added to it in a copy of qcodes++ ([roadmap.md](roadmap.md)),
runs in this environment too. qcodes++ is not pip-installed here (its requirements would change this
environment's packages); two small files in the environment point at the copy instead:

- `Lib\site-packages\qcodespp_checkout.pth`: one line, the folder of the qcodes++ copy (the folder that holds
  the `qcodespp` package folder). Python then finds qcodes++ from any folder.
- `Scripts\gadget.bat`: starts Gadget with this environment's Python:
  ```
  @echo off
  "%~dp0..\python.exe" -m qcodespp.cli offline_plotting %*
  ```

Then, with the environment active, from any folder: `gadget` (or `gadget --folder FOLDER`). The first start
may bring up a Windows firewall prompt (qcodes++ opens a network socket when it starts): Cancel is fine for
viewing files. Open copies of the databases (opening one also creates `.db-shm` and `.db-wal` files beside it).
A new environment needs the two files made again.

## decs_visa, for the Proteox

decs_visa holds the session with DECS (the Proteox's control software) and answers simple commands on a local
port. `instruments/proteox.py` starts it when needed and stops it at the end. To set it up:

1. **Get it**, on a PC with internet: `git clone https://github.com/decs-visa/_decsvisa` (or download it as a
   zip from that page). Copy the folder to the lab PC, e.g. `C:\Users\<lab user>\Documents\decs_visa` (then
   `decs_visa_folder: '~\Documents\decs_visa\src'` in step 3: `~` is the user folder).
2. **Its settings file**: in its `src` folder, copy `.env_dummy` to `.env` and fill it in:

   | Setting | Value |
   |---|---|
   | `WAMP_USER` | `API_Controller_1` (decs_visa's suggestion: the DECS GUI then shows that remote control is on) |
   | `WAMP_USER_SECRET` | that user's password on the Proteox |
   | `WAMP_REALM` | `ucss` |
   | `WAMP_ROUTER_URL` | `ws://192.168.1.254:8080/ws`: the Proteox's address on its own network (its LAN), see "The network" below |
   | `BIND_SERVER_TO_INTERFACE` | `localhost` (only this PC can connect: keep it so) |
   | `SERVER_PORT` | `33576` (the same as `port` in `my_setup/station_config.yaml`) |

   The file holds a password: keep it out of anything shared (the code's zip, emails).
3. **`my_setup/station_config.yaml`**: set `decs_visa_folder` in the `proteox` entry to that `src` folder (`~` at
   its start stands for the user folder, so `'~\Documents\decs_visa\src'` works on any PC it is copied to).
4. **DECS**: in **remote** mode, with no other user holding control (the DECS GUI's own controller included).
   Switching from local to remote needs the Admin_Controller login (the QCoDeS driver's notes).
5. **Its command list, for setting the fridge.** This Proteox's DECS is at 0.5.1, which needs decs_visa's list
   for DECS 1.4 and below; decs_visa uses its 1.7 list by default. In decs_visa's
   `src\decs_visa_tools\command_parser.py`, change the line
   ```
   from .command_dictionary import Proteox_cmd_uri as cmd_uri
   ```
   to
   ```
   from .command_dictionary import Proteox_cmd_uri_v0 as cmd_uri
   ```
   Reading works with either; with the wrong one, the code refuses to set anything and says so. (After a DECS
   update to 1.7 or later, change it back.)
6. **Check it**, from the `scripts` folder: `python tools/proteox_check.py`. It is read-only: it starts decs_visa,
   reads the mixing chamber temperature a few times (and its setpoint and heater power once) and in the
   background, stops decs_visa, and prints a summary, including whether setting is allowed. If it fails, the
   summary says why, and decs_visa's own log (`decs_visa.log` in its `src` folder) has the details.
7. **Setting, once by hand**, with the DECS GUI in view: `python tools/proteox_set_check.py --setpoint 0.05`. It shows
   the setpoint and heater as they are, asks before sending, reads back, shows T_mc for 5 minutes, then asks
   what to leave (the setpoint as before, the heater off, or as it is).
8. **Then, in my_setup/device.py**, `read_fridge = True` puts the mixing chamber temperature in every run's
   metadata, `Temperature("T_mc")` can be acquired, and T_mc or P_mc set (docs/running_measurements.md, "The fridge").

decs_visa's own messages, and what they mean (from its README):

| In decs_visa.log | Meaning |
|---|---|
| `DECS system is not in remote control mode` | switch DECS to remote |
| `DECS system is under control: GUI_Controller_1` | someone (here the GUI) holds control: release it |
| `wamp.error.authentication_failed` | wrong password in `.env` |
| `oi.decs.router.error.no_such_user` | wrong user name in `.env` |
| `Unable to bind socket server` | something else is using the port (another decs_visa?) |
| `Ready to process WAMP RPCs` | working |

**The DECS version.** The Proteox's DECS is at 0.5.1 (`decs-5579d1`, checked 2026-11-26). decs_visa has a
command list for "1.4 and below" (`Proteox_cmd_uri_v0`) and one for 1.7 (`Proteox_cmd_uri`), in
`src\decs_visa_tools\command_dictionary.py`; `command_parser.py` imports one of them (step 5). Reading the mixing
chamber is the same command in both. Setting differs (1.4 and below: `...DRI_MIX_CL.setpoint` and
`...DRI_MIX_H.power`; 1.7: `set_setpoint` and `set_power`), and DECS's diagnostics list the older names on this
fridge. `instruments/proteox.py` checks the import against the DECS version before setting anything.

**The network.** The Proteox has two Ethernet ports: its LAN (its own network, `enp1s0`, `192.168.1.254`, which
hands out addresses) and its WAN (`eth0`). The WAN has no IPv4 address on a direct cable (it waits for one from
a network that hands them out, and doesn't fall back to one of its own), and doesn't serve DECS over IPv6, so it
can't be used without Oxford Instruments setting a fixed address on it. So the lab PC reaches DECS through a
**USB-Ethernet adapter, cabled to the Proteox's LAN port**, left on automatic addressing (it gets
`192.168.1.x`). Keep the Proteox off the instrument switch: on its network the MFLI and AWG take addresses
from it and leave their `169.254.x.x` ones, and the code can no longer find them.

**plottr on the lab PC.** If `plottr-inspectr` gives "Fatal error in launcher: Unable to create process using
...python.exe", its launcher still points at the laptop's environment (pip's launchers have the full path of
python.exe written into them: the laptop's `...\envs\qcodes-2026-12\python.exe`). Run `Scripts\conda-unpack.exe`
if it wasn't run; if the error stays, start it with
`python -c "from plottr.apps.inspectr import script; script()"` instead (the same for `monitr` and
`autoplot`), or reinstall plottr on the lab PC to make new launchers (e.g. `pip install --no-deps
--force-reinstall plottr-0.18.3-py3-none-any.whl`, with the wheel copied from the laptop).

If decs_visa ever needs its own environment (e.g. a qcodes update that conflicts with autobahn 24.4.2): create
one with Python 3.12, `pip install -r requirements.txt` in decs_visa's folder, and set `python` in the `proteox`
entry to that environment's `python.exe`.

## Static addresses

The instruments' addresses are in `my_setup/station_config.yaml`. The MFLI's changed on its own once (it uses an
automatic 169.254.x.x address); fixed addresses for every instrument, on one private subnet of the lab PC's
instrument network adapter, avoid that. Update the file when they change.

## Lab start (on the lab PC)

`scripts/lab_start.bat` opens the working set with one double-click. Make a desktop shortcut to it once
(right-click it, Send to, Desktop). It opens:

- **VS Code** on the `scripts` folder: its terminal is where `python main.py` runs. Once, in VS Code, choose the
  environment (Python: Select Interpreter, `qcodes-2026-12`) so the terminal has it.
- **The control panel** (`python panel.py`).
- **plottr-inspectr**, with no database: open the one you want from its File menu.
- **InSpectra Gadget**, if qcodes++ can be found from the environment. On the lab PC that needs a copy of qcodes++
  there, and the one line in `Lib\site-packages\qcodespp_checkout.pth` (InSpectra Gadget, above) pointing at it;
  otherwise it says so and opens the rest.
- **Chrome** with the DECS GUI (`http://192.168.1.254`; or `http://gui.decs.oi/` if the lab PC can look that name
  up) and LabOne (the MFLI's own address, from `my_setup/station_config.yaml`).

Then it prints the lab's status (`python tools/lab_status.py`, read only): the environment, uncommitted code changes,
whether a program is using the instruments or **the last run ended without finishing** (check the outputs with
`python make_safe.py` before touching any cables), whether `database_path` is set, not in a synced folder and has
free space, the wiring last confirmed on this PC, and the instruments' addresses. Lines starting with `!!` need a
look. It never connects an instrument, takes the run lock, starts decs_visa or starts a run.

The environment's name and the DECS GUI's address are the two settings at the top of `lab_start.bat`.
`lab_start.bat --dry-run` (in a terminal) only says what it would open. Once, in Windows: the power plan set to
never sleep, and no automatic restarts for updates (running_measurements.md).
