@echo off
rem ===============================================================================================================
rem lab_start.bat - the lab PC's working set, with one double-click. Make a desktop shortcut to it once (right-click
rem it, Send to, Desktop). See docs/lab_pc_environment.md, "Lab start".
rem
rem Opens VS Code on this folder (its terminal is where python main.py runs), the control panel, plottr-inspectr (no
rem database: open one from its File menu), InSpectra Gadget (if qcodes++ is in the environment), and Chrome with the
rem DECS GUI and LabOne (the MFLI's own address, from my_setup/station_config.yaml). Then it prints the lab's status
rem (python tools/lab_status.py) and waits for a key. It never connects an instrument, takes the run lock, starts decs_visa
rem or starts a run.
rem
rem     lab_start.bat --dry-run      only says what it would open (opens nothing, doesn't wait)
rem ===============================================================================================================
setlocal

rem ---- Settings ----
set "ENV_NAME=qcodes-2026-12"
set "DECS_GUI=http://192.168.1.254"
rem   (or http://gui.decs.oi/ if this PC can look that name up on the Proteox's network)
rem ------------------

set "RUN=start"
if /i "%~1"=="--dry-run" set "RUN=echo would start:"
cd /d "%~dp0"

rem The environment, wherever Anaconda or Miniconda was installed
set "CONDA_ROOT="
for %%R in ("%USERPROFILE%\anaconda3" "%USERPROFILE%\miniconda3" "%LOCALAPPDATA%\anaconda3" "%LOCALAPPDATA%\miniconda3" "%ProgramData%\anaconda3" "%ProgramData%\miniconda3") do (
    if not defined CONDA_ROOT if exist "%%~R\envs\%ENV_NAME%\python.exe" set "CONDA_ROOT=%%~R"
)
if not defined CONDA_ROOT (
    echo The environment %ENV_NAME% wasn't found ^(looked for anaconda3 and miniconda3 in your user folder,
    echo AppData\Local and ProgramData^). If it has another name, change ENV_NAME at the top of lab_start.bat.
    if /i not "%~1"=="--dry-run" pause
    exit /b 1
)
call "%CONDA_ROOT%\Scripts\activate.bat" "%CONDA_ROOT%\envs\%ENV_NAME%"

rem VS Code on this folder
set "VSCODE="
for %%V in ("%LOCALAPPDATA%\Programs\Microsoft VS Code\Code.exe" "%ProgramFiles%\Microsoft VS Code\Code.exe") do (
    if not defined VSCODE if exist "%%~V" set "VSCODE=%%~V"
)
if defined VSCODE (
    %RUN% "" "%VSCODE%" "%~dp0."
) else (
    echo VS Code wasn't found: open this folder in it yourself.
)

rem The control panel, and plottr-inspectr with no database (each in a minimised console that shows its errors)
%RUN% "Lab panel" /min python panel.py
%RUN% "plottr-inspectr" /min python -c "from plottr.apps.inspectr import script; script()"

rem InSpectra Gadget, if qcodes++ can be found from this environment (docs/lab_pc_environment.md)
python -c "import importlib.util, sys; sys.exit(0 if importlib.util.find_spec('qcodespp') else 1)" >nul 2>nul
if errorlevel 1 (
    echo InSpectra Gadget: not opened, qcodes++ isn't found from %ENV_NAME% ^(lab_pc_environment.md, "InSpectra Gadget"^).
) else (
    %RUN% "InSpectra Gadget" /min python -m qcodespp.cli offline_plotting
)

rem Chrome with the DECS GUI and LabOne (the default browser if Chrome isn't found)
set "LABONE="
for /f "usebackq delims=" %%U in (`python tools/lab_status.py --labone-url`) do set "LABONE=%%U"
set "CHROME="
for %%C in ("%ProgramFiles%\Google\Chrome\Application\chrome.exe" "%ProgramFiles(x86)%\Google\Chrome\Application\chrome.exe" "%LOCALAPPDATA%\Google\Chrome\Application\chrome.exe") do (
    if not defined CHROME if exist "%%~C" set "CHROME=%%~C"
)
if defined CHROME (
    %RUN% "" "%CHROME%" "%DECS_GUI%" %LABONE%
) else (
    echo Chrome wasn't found: opening the DECS GUI and LabOne in the default browser.
    %RUN% "" "%DECS_GUI%"
    if defined LABONE %RUN% "" "%LABONE%"
)

echo.
python tools/lab_status.py
echo.
if /i not "%~1"=="--dry-run" pause
