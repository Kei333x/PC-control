<div align="center">

# PC-control

**A local dashboard for Windows 10/11:** processes explained in plain language, system health, reversible optimization and guided cleanup.

![Windows 10/11](https://img.shields.io/badge/Windows-10%20%7C%2011-0078D4)
![Python 3.10+](https://img.shields.io/badge/Python-3.10%2B-3776AB)
![MIT license](https://img.shields.io/badge/license-MIT-green)
![Local only](https://img.shields.io/badge/network-127.0.0.1%20only-informational)

</div>

![The Processes tab of the dashboard](docs/dashboard.png)

<sub>Screenshot with demo data.</sub>

PC-control lists every running process and explains what it does and whether it is safe to close. It watches system health (crashes, blue screens, hardware errors), audits your configuration with fixes you can undo, and cleans caches safely. It runs entirely on your PC (`127.0.0.1` only, no telemetry). The interface is in English; Crash Analyzer reports are available in Italian and English.

## At a glance

| | |
|---|---|
| **Processes** | All running processes with CPU, RAM, GPU, disk and network, and a plain-language explanation of what they are and whether you can close them |
| **System health** | Sentinel for crashes, blue screens, unexpected shutdowns and hardware errors; in-depth analysis with Crash Analyzer |
| **Optimization** | PC check-up: a configuration audit in 7 groups with reversible fixes; every change can be undone |
| **Cleanup** | Guided cleanup: caches and temporary files that regenerate on their own, plus a search for the largest files on disk |
| **Tools** | Game mode, before/after benchmark, automatic startup with a notification-area icon |
| **Journal** | A record of every change made, with the previous value and an undo |

No installation, no account, no libraries in the browser: a local Python server and a single web page.

## Quick start

```powershell
git clone https://github.com/Kei333x/PC-control.git
cd PC-control
python -m pip install --user -r requirements.txt
python monitor.py
```

The browser opens at http://127.0.0.1:8765. Alternatively, download the ZIP from **Code → Download ZIP**, extract it and double-click `Start Monitor.bat`.

## Contents

- [Features](#features)
- [Requirements](#requirements) · [Starting](#starting)
- [Crash Analyzer](#crash-analyzer)
- [Privacy and security](#privacy-and-security)
- [Network test from the terminal](#network-test-from-the-terminal)
- [How to add a description](#how-to-add-a-description)
- [Local API](#local-api) · [Project structure](#project-structure)
- [Known limitations](#known-limitations)
- [Contributing](#contributing) · [License](#license)

## Features

- **Live process list** (refreshed every 2 seconds), with app icon, CPU, RAM, GPU, disk I/O, threads and PID.
- **"System health" tab**:
  - an always-on **sentinel**, no administrator rights needed: every minute it counts graphics driver resets, WHEA hardware errors, unexpected shutdowns and blue screens since the last boot and over the last 7 days; an indicator at the top turns red as soon as a critical event appears;
  - **crash analysis** in one click (quick or full, period, report language Italian/English): runs Crash Analyzer through a UAC prompt, shows progress and then the results right in the page: main hypothesis, problems with what to do about them, PCIe link of the graphics card, WHEA errors per device, WinDbg analysis, tests and events filterable by category;
  - **saved reports** in `crash_reports\`, reopenable from the dashboard, with the full HTML version, text and ZIP;
  - **history of critical events** (30, 90 or 180 days): stacked bars per day and category, with Journal changes and notes as dashed lines so you can see whether an intervention worked; details on hover and a table view.
- **"Optimization" tab** (PC check-up): a configuration audit in 7 groups, valid on any PC (desktop or laptop), with a status (OK / To review / Recommended / Problem), an explanation and a button to fix it:
  - **Power**: power plan, sleep, turning off hard disks, USB selective suspend, PCIe power saving, Wi-Fi, Fast Startup (on a laptop only the plugged-in power settings change);
  - **Startup**: programs that run at startup with a switch for each, orphaned entries, entries that point to missing files, unsigned programs, pending restart;
  - **System**: SysMain, Windows Search, paging file, blue screen dumps, disk space, Insider builds, WSL/Docker limits (`.wslconfig`), Game Mode, GPU scheduling;
  - **Network**: link speed compared with the adapter, adapter power saving, encrypted DNS;
  - **Privacy**: diagnostic data, advertising ID, promotional apps and suggestions, activity history;
  - **Security**: antivirus, firewall, Secure Boot, TPM, VBS and memory integrity, UAC, Remote Desktop, SMB1, remote access programs;
  - **Drivers and BIOS**: BIOS version and date, microcode of 13th/14th generation Intel CPUs, graphics driver with links to the official sites, very old drivers, devices with errors.

  Every change saves the previous value in the Journal and can be undone. Changes that need administrator rights go through **a single UAC prompt**, even when there is more than one. The **"Apply recommended"** button shows the list with the recommended items already selected and the personal ones left for you to choose.
- **"Cleanup" tab** (guided cleanup): size of caches and temporary files (Windows, error reports, Windows Update, DISM, Recycle Bin, npm, pip, uv, Yarn, pnpm, NuGet, Docker with virtual disk compaction, NVIDIA/AMD/DirectX shaders, Spotify, Discord) and one-click cleaning. Only what regenerates on its own is deleted; personal files (Downloads) are only shown; sizes do not count what sits behind junctions and symbolic links; a cleanup that fails is reported as failed; items that need a program to be closed check that first.
  - **Large files** (the largest files on disk; on request, threshold 500 MB / 1 GB / 5 GB): searches all fixed disks, with progress and a stop button, and groups the files by category (video and audio, games, disk images and virtual machines, archives and installers, development and AI models, installed programs, backups, dumps and logs, system files with an explanation of `pagefile.sys`/`hiberfil.sys`/`swapfile.sys`, other). Every file opens in File Explorer. The **"Left unused"** group (temporary files older than 3 days, interrupted downloads, old `.tmp` files, old crash dumps, `Windows.old`, `$WINDOWS.~BT`, `$Windows.~WS`, `ESD`, extracted NVIDIA/AMD/Intel drivers) is the only one you can delete: explicit choice, confirmation, a check that the file is not in use, Recycle Bin when possible (it tells you when it is not), UAC for protected folders, everything in the Journal. ProgramData's `Package Cache` is shown but cannot be deleted (uninstallers need it). Leftover folders are searched only on the system disk. If the Recycle Bin does not accept a file, the monitor does not delete it on its own: it asks you to retry with "Delete permanently". It does not follow junctions and symbolic links, and it skips `WinSxS` and `node_modules` (except inside `Windows.old`, which is measured in full). The first search can take a few minutes; later ones are much faster.
- **"Tools" tab**:
  - **game mode**: closes the apps you choose (with a normal close request; forced only if enabled), Docker Desktop and WSL, shows the RAM freed and reopens everything when you finish;
  - **before/after benchmark** (about 30 seconds): CPU on one core and on all cores, memory, disk (sequential and 4K latency), internet and DNS latency; comparison between two runs with the differences in percent and a warning if the PC was busy during the measurement;
  - **automatic startup** of the monitor at Windows sign-in, with an icon in the notification area.
- **"Journal" tab**: every change made by the monitor (with date, previous value and outcome) with undo, plus manual notes for things you did by hand (BIOS, hardware...).
- **Notification-area icon** (with `--tray`, used by `Start Monitor.bat` and by automatic startup): opens the dashboard, shows the sentinel status and sends a **Windows notification** when a new critical event appears.
- **System summary**: CPU, RAM and GPU usage (with VRAM in use and the names of the graphics cards), system disk, number of processes, uptime and live **network speed** (download/upload, adapter and link speed).
- **Network test on request** (button in the Network panel, or `python network.py` from the terminal):
  - **connection stability**: spaced pings to your home router and to two internet servers, with lost packets, minimum/average/maximum latency and jitter, plus a verdict that tells problems "inside your home" from your provider's;
  - **DNS server comparison**: queries your current DNS and the main public DNS services (Cloudflare, Google, Quad9, OpenDNS, AdGuard) for the same names and ranks them from fastest, saying whether switching is worthwhile;
  - errors and discarded packets on the network adapter;
  - generates less than 15 KB of traffic and needs no administrator rights (it uses the Windows ICMP APIs).
- **Descriptions** for about 300 common processes (Windows, drivers, antivirus, browsers, games, development tools...), with an indication of whether it is **safe to close** them.
- **Automatic description** for unknown processes, derived from:
  - data in the executable file (description, company, product, version);
  - clues in the name (updater, notification icon, service, crash handler...);
  - hosted Windows services (essential for `svchost.exe`).
- **"Context" section** in the detail of every process:
  - open windows and their titles, or background work;
  - **role of the subprocesses** of Chrome, Edge, Electron and Firefox (tab, extension, GPU, network, audio...);
  - the process that started it and its child processes;
  - **automatic startup** at boot (registry Run keys, Startup folder, services);
  - **digital signature** (who signed it, or a warning if it is unsigned or the signature is not valid);
  - what it uses the GPU for (3D, video decoding/encoding, compute...).
- **Security warnings**: flags processes with system names (for example `svchost.exe`) that are not in `System32`, typical of malware.
- **Advanced details**: command line, working directory, priority, total CPU time, handles, network connections.
- **Grouping by name** (for example all Chrome instances added together), free-text search, category filters, sorting by column.
- **Process termination** with confirmation; processes critical for Windows cannot be ended.
- Automatic light/dark theme, layout that also works in narrow windows.

## Requirements

- Windows 10 or 11
- Python 3.10 or later
- Python dependencies (see `requirements.txt`):

```powershell
python -m pip install --user -r requirements.txt
```

| Dependency | What it is for | License |
|---|---|---|
| [psutil](https://github.com/giampaolo/psutil) | Process and system data | BSD-3-Clause |
| [Pillow](https://github.com/python-pillow/Pillow) | Program icons | MIT-CMU |
| [pystray](https://github.com/moses-palmer/pystray) | Notification-area icon (optional) | LGPL-3.0 |

The dependencies are installed with `pip` and are not included in the repository.

## Starting

| File | What it does |
|---|---|
| `Start Monitor.bat` | Starts the monitor in the background with the notification-area icon and opens the browser at http://127.0.0.1:8765 |
| `Start as administrator.bat` | Same as above, but with administrator rights: shows path, icon, signature and resource usage even for protected system processes |

Or, from a terminal:

```powershell
python monitor.py               # opens the browser automatically
python monitor.py --no-browser  # server only
python monitor.py --tray        # with the notification-area icon
```

If the monitor is already running, a new start only opens the browser. If it runs as administrator, open the dashboard from its icon instead.

**To quit:** right-click the notification-area icon → **Exit**; if you started it from a terminal, `Ctrl+C`. Without the icon, end the `pythonw.exe` process whose command line contains `monitor.py` from Task Manager (the dashboard cannot end its own server).

## Crash Analyzer

Analysis of Windows crashes and unexpected shutdowns (`crash_analyzer.ps1`). It does not change the system: it reads logs and events, chkdsk works read-only and sfc only verifies. The only possible installation is WinDbg, and only if requested. Besides the report, it uses a working folder in `C:\Program Files\PC-control-work`, emptied at the end; the full analysis keeps there the debug symbols downloaded for WinDbg (`symbols`), which you can delete.

**Quick analysis (2-5 minutes):**
- unexpected shutdowns (Kernel-Power 41) classified as: blue screen, sudden shutdown with no errors (power/temperature), power button held down, crash during sleep;
- blue screens with name, category (RAM, driver, graphics card, disk, hardware, system files) and explanation; reading of minidump headers;
- **WHEA hardware errors decoded per device**: for PCIe errors it shows the port, the attached device (for example the graphics card) and the error type (for example "receiver error" = degraded electrical signal);
- **PCIe link of graphics cards** from any vendor: current and maximum lanes and generation, with a warning if the card runs at x8 instead of x16 or if the generation is limited in the BIOS (with `nvidia-smi` also the slot maximum);
- **RAM beyond the platform's official specification** (XMP/EXPO profiles), recognizing Intel 10th-14th generation and Core Ultra, AMD Ryzen AM4, 7000/8000 and 9000;
- **microcode of 13th/14th generation Intel CPUs** (Vmin Shift degradation issue: 0x12B or later is required);
- disk/controller errors (severity depends on the type: bad blocks and predicted failures are serious, isolated resets are not), NTFS corruption, graphics driver problems, recovered hangs (LiveKernelEvent);
- CPU throttling by the firmware grouped into **episodes**, distinguishing real thermal throttling from power limits;
- SMART health, temperature and wear of disks; free space; dump and paging file configuration;
- third-party drivers (antivirus, anti-cheat, overclocking, RGB) and **conflicts between multiple RGB programs**;
- Insider builds, pending restarts, virtual machines, outdated BIOS, old graphics drivers, **battery wear** on laptops.

**Full analysis (15-40 minutes):** adds WinDbg (`!analyze -v`) on the dumps to identify the culprit driver, read-only `chkdsk`, DISM CheckHealth and `sfc /verifyonly`, a RAM test inside Windows and a 2 GB write-and-read-back test on the system disk (only with more than 20 GB free).

**Output:** `REPORT.html` (interactive, with category filters and search links), `REPORT.txt` (to paste into chat or email), `report.json` (for the dashboard), raw data and copies of the minidumps in `data\` and `minidump\`, plus a ZIP.

> [!WARNING]
> The report and the ZIP contain data from your PC: computer and user name, hardware, installed programs and drivers, the event log and copies of the minidumps (which can include fragments of memory). Send them only to people you trust and **do not attach them to a public issue**.

### Ways to use it

| Way | How |
|---|---|
| From the dashboard | **System health** tab → **Run analysis** (accept the UAC prompt) |
| From this folder | Double-click `CrashAnalyzer.bat`: interactive menu with language selection (`L`) |
| On another PC | `python build_standalone.py` creates `dist\CrashAnalyzer.bat`, a single file with the script inside, plus a bilingual `dist\README.txt`. The target PC does not need Python |
| Quick version, on any PC | `dist\CrashAnalyzer-Quick-EN.bat` (created by the same command): starts right away with no menu, quick analysis, report in English |

From the command line (as administrator):

```powershell
powershell -ExecutionPolicy Bypass -File crash_analyzer.ps1 -Mode quick -Lang en -Days 30 -OutDir C:\Report -Json
```

| Parameter | Values | Default |
|---|---|---|
| `-Mode` | `quick`, `full` (omitted: interactive menu) | menu |
| `-Lang` | `it`, `en` | `en` |
| `-Days` | number of days to analyze | 90 |
| `-OutDir` | report folder | `Desktop\Crash-Report-PCNAME-DATE` |
| `-Json` | also writes `report.json` | no |
| `-StatusFile` | JSON file with progress | none |
| `-WorkDir` | working folder with the progress in `status.json` (used by the dashboard); as administrator it must be a folder inside `C:\Program Files\PC-control-work` | a random folder in there |
| `-WinDbg` | `ask`, `install`, `skip` | `ask` from the menu, `skip` otherwise |
| `-NoOpen`, `-NoZip` | do not open the report / do not create the ZIP | no |

The same settings can be given with the environment variables `CRASH_MODE` (`1`/`2`/`quick`/`full`), `CRASH_LANG`, `CRASH_DAYS`, `CRASH_OUTDIR`, `CRASH_WINDBG`. Compatible with Windows PowerShell 5.1 and PowerShell 7.

## Privacy and security

- **Local only**: the server listens on `127.0.0.1` and cannot be reached from other computers. There is no telemetry and no report is sent automatically.
- **When traffic goes out to the internet**, always on your action:
  - network test, DNS comparison and benchmark: pings and DNS queries to public servers (Cloudflare, Google, Quad9, OpenDNS, AdGuard);
  - online search buttons: they open Google in the browser with the process name or the motherboard model;
  - full Crash Analyzer analysis with WinDbg: downloads debug symbols from Microsoft servers.
- **Reversible changes**: before changing a setting the monitor saves the previous value in the Journal, from which you can undo it. Deletions only concern what regenerates on its own or the leftovers you choose, using the Recycle Bin when possible.
- **Administrator rights**: operations that need them go through an explicit UAC prompt. With `Start as administrator.bat` the whole server runs with elevated privileges: use it only when you need to see protected system processes. In this mode the dashboard opens only from the monitor itself or from its icon, not by typing the address, each change is also confirmed in a Windows dialog, and the cleanups of development tools and Docker and the deletion of large files and leftovers are not available. After reloading the page, open it again from the icon.
- **Request protection**: every request must come from the dashboard: the server checks the Host and Origin headers and a session key, new at each start, that only the page receives, when it is opened by a program of the same Windows user. Settings that can be changed are a closed list decided by the server.
- **What it does not protect from**: a malicious program already running with your user account. It can read the page like the browser does and can modify the files of the monitor, which are in a normal folder, before the next start. For this reason it is better not to keep the monitor running as administrator.
- **Crash Analyzer reports**: they contain data from your PC, see the warning in the [Crash Analyzer](#crash-analyzer) section.
- **Local data**: journal, benchmarks and settings are in `data\`, reports in `crash_reports\`; both folders are excluded from the repository.

## Network test from the terminal

```powershell
python network.py       # 20 pings per destination (about 10 seconds)
python network.py 40    # longer test, useful for catching occasional fluctuations
```

It prints the same table shown by the dashboard. The DNS queries of the test are unencrypted (UDP 53): if you use encrypted DNS (DoH/DoT) or a filter such as AdGuard, real timings can differ by a few milliseconds.

## How to add a description

Open `knowledge.py` and add an entry to the `KNOWN` dictionary, with the executable name in lowercase:

```python
"programname.exe": ("App", "What the program does, explained simply.", "yes"),
```

- **Categories:** `System`, `Service`, `Security`, `Driver`, `App`, `Development`, `Other`.
- **Can it be closed:** `"yes"`, `"caution"` or `"no"` (critical for Windows).

Restart the monitor to apply the changes.

## Local API

Requests to `/api/…` need the `X-Session-Key` header with the key found in the dashboard page (`<meta name="session-key">`, first word). `/api/icon` and `/api/health/file` take the second word in the `k` parameter instead. When the monitor runs as administrator, the page contains the key only if opened from the monitor or from its icon.

| Endpoint | Description |
|---|---|
| `GET /api/processes` | List of processes with resources, descriptions and context, plus system data |
| `GET /api/details?pid=N` | Details computed on request: command line, parent and child processes, network connections |
| `GET /api/icon?path=...` | PNG icon of the executable (only for running processes) |
| `GET /api/network?pings=20` | Runs the network test (5-60 pings per destination) and returns stability, DNS ranking, adapter data and verdicts. Takes about 10 seconds; one test at a time |
| `GET /api/health` | Sentinel (counts and latest events), state of the analysis in progress, list of saved reports |
| `GET /api/health/report?id=...` | Saved report in JSON format |
| `GET /api/health/file?id=...&name=REPORT.html` | Report file (`REPORT.html` or `REPORT.txt`) |
| `POST /api/health/run?mode=quick&lang=it&days=90&windbg=skip` | Starts the analysis with the UAC prompt (one at a time) |
| `POST /api/health/cancel` | Stops the analysis in progress |
| `POST /api/health/open?id=...` | Opens the report's ZIP or folder in File Explorer |
| `GET /api/health/history?days=90` | Critical events per day and category, with the Journal markers |
| `GET /api/audit` · `POST /api/audit/refresh` | PC check-up items and the list of startup programs / new check |
| `POST /api/actions/run` | Applies one or more changes (JSON body `{"uids":[…]}`, with the `uid` of the actions listed by `GET /api/audit`) |
| `GET /api/journal` · `POST /api/journal/undo?id=` · `POST /api/journal/note` · `POST /api/journal/delete?id=` | Journal: list, undo, manual notes |
| `GET /api/cleanup` · `POST /api/cleanup/scan` · `POST /api/cleanup/run` · `POST /api/cleanup/open?id=` | Cleanup: sizes, recalculation, emptying (`{"ids":[…]}`), opening the folder |
| `GET /api/bigfiles` · `POST /api/bigfiles/scan` · `POST /api/bigfiles/cancel` · `POST /api/bigfiles/reveal` · `POST /api/bigfiles/delete` | Large files: state and results with progress, start (`{"min":bytes}`), stop, opening in File Explorer (`{"path":…}`), deletion of only the "left unused" items from the last search (`{"paths":[…],"permanent":false}`) |
| `GET /api/gamemode` · `POST /api/gamemode/settings` · `POST /api/gamemode/on` · `POST /api/gamemode/off` | Game mode |
| `GET /api/bench` · `POST /api/bench/run` · `POST /api/bench/delete?id=` | Benchmark |
| `GET /api/settings` · `POST /api/settings/autostart` | Automatic startup and icon |
| `POST /api/open` | Opens a Windows Settings or Windows Security page |
| `POST /api/kill` | Ends the process (`{"pid":…,"name":…,"started":…}`, as listed by `GET /api/processes`) |

## Project structure

| File | Contents |
|---|---|
| `monitor.py` | Local HTTP server, process data collection, API and assembly of descriptions |
| `knowledge.py` | Knowledge base: descriptions, categories and the "can be closed" indication |
| `context.py` | Open windows, automatic startup, digital signature, subprocess role, clues from the name |
| `gpu.py` | Per-process GPU usage through the Windows performance counters (PDH) |
| `icons.py` | Icon extraction from executables and conversion to PNG |
| `audit.py` | Configuration audit (Optimization tab): read-only data collection and evaluation of the items |
| `actions.py` | Changes that can be applied from the Optimization tab: previous value, apply, undo |
| `runner.py` | Running PowerShell scripts, with a single UAC prompt per group of operations |
| `winsafe.py` | Safe start of Windows programs: full paths, verified scripts, programs opened without administrator rights |
| `journal.py` | Journal of interventions (`data\journal.json`) |
| `cleanup.py` | Guided cleanup: sizes and emptying of caches and temporary files |
| `bigfiles.py` | Large files: on-request search by category, deletable leftovers (Recycle Bin, UAC), also runnable on its own (`python bigfiles.py [GB]`) |
| `gamemode.py` | Game mode: closing and reopening apps, Docker and WSL |
| `bench.py` | Before/after benchmark (CPU, memory, disk, network), also runnable on its own |
| `tray.py` | Notification-area icon, notifications and automatic startup |
| `health.py` | Sentinel for critical events, launching Crash Analyzer with the UAC prompt, management of saved reports |
| `crash_analyzer.ps1` | Crash Analyzer: crashes, blue screens, hardware errors, disks, drivers and platform (Italian/English) |
| `CrashAnalyzer.bat` | Starts Crash Analyzer from this folder with the interactive menu |
| `build_standalone.py` | Creates `dist\CrashAnalyzer.bat`, the single-file version to use on other PCs |
| `network.py` | Live network speed, stability test (ICMP ping) and DNS server comparison; also runnable on its own |
| `index.html` | Web interface (HTML, CSS and JavaScript, no external libraries) |
| `porte_log.ps1` | Standalone, read-only script: logs the dynamic ports used by each process to `data\porte_*.csv` until you press `Ctrl+C` |
| `tests\` | Automated tests: pytest for Python, Pester in `tests\ps\` for PowerShell |

## Known limitations

- Without administrator rights, some system processes do not show path, icon, signature and disk usage.
- Recently started processes appear in the GPU column within about 30 seconds.
- Digital signatures are verified in the background: on the first start it can take a few seconds.
- The network test measures IPv4 only; configured IPv6 DNS servers are ignored.
- Windows does not record the real CPU and GPU temperatures or the quality of the power supply: for shutdowns without a blue screen you also need HWiNFO64 and, if possible, a test with another power supply.
- The Crash Analyzer RAM test is a basic check: the reliable test remains MemTest86 from a USB stick.
- If you stop a full analysis, any child processes already started (WinDbg, chkdsk) keep running to the end on their own.
- Reports in `crash_reports\` are not deleted automatically.
- The dashboard interface is in English; Crash Analyzer reports are in Italian or English. Entries already in the Journal keep the language they were written in.
- The PC check-up takes 10-20 seconds and measuring the cleanup up to a minute: they are prepared in the background after startup.
- Cleanup: the uv cache cannot be emptied while a program started with `uv` or `uvx` is open (the item says so). For npm, pip, Yarn and pnpm the default folder is measured: if it was moved elsewhere, the size shown does not match. "npm cache" empties the downloaded packages, not the logs or the `npx` packages, so it does not drop to zero.
- Game mode closes programs like the X button: those that ask to save stay open, unless forced closing is enabled.
- The notification-area icon needs the `pystray` library (in `requirements.txt`); without it the monitor works anyway.
- The monitor's data (journal, benchmarks, settings, game mode state) is in `data\`.
- Windows only.

## Contributing

Reports and proposals are welcome in [Issues](https://github.com/Kei333x/PC-control/issues). Before attaching screenshots or reports, check that they contain no personal data (computer name, paths, command lines).

- The easiest way to contribute is to [add a program description](#how-to-add-a-description).
- Ideas and planned improvements: [`ROADMAP.md`](ROADMAP.md). Release notes: [`CHANGELOG.md`](CHANGELOG.md).
- Project constraints: no external libraries in the interface, compatibility with Windows PowerShell 5.1, every change to the system must be undoable.
- Automated tests cover the Journal, the event log, the local server, the actions and the deletions with administrator rights: `python -m pytest` (needs `pip install -r requirements-dev.txt`) and `powershell.exe -NoProfile -Command "Invoke-Pester .\tests\ps"` (Pester 3.4, included in Windows). They use temporary folders and do not change the system.

## License

[MIT](LICENSE): you can use, modify and redistribute it freely. The software is provided as is, without warranty: changes to the system are designed to be undoable, but use it at your own risk. The files created by `build_standalone.py` contain the license text, so it travels with them even when they are copied on their own.
