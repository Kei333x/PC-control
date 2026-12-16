# Changelog

All notable changes to this project are listed here.
The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project uses [Semantic Versioning](https://semver.org/).

## [Unreleased]

### Added
- MIT license (`LICENSE`); the files created by `build_standalone.py` contain its text and `dist\README.txt` warns that the report contains PC data. A table of dependency licenses in the README.
- `dist\CrashAnalyzer-Quick-EN.bat`, created by `build_standalone.py` together with `CrashAnalyzer.bat`: a portable version that starts without a menu, runs the quick analysis and writes the report in English.
- README: a "For developers" section; `porte_log.ps1` in the project structure; the `--tray` option among the terminal commands.
- Automated tests for the Journal, the event log, the local server, the actions and the deletions: pytest in `tests\`, Pester in `tests\ps\`.

### Security
- Session key: every API request must carry a key created at each start and written only in the dashboard page. Icons and report files use a separate, weaker key. The page receives the key only if it is opened by a program of the same Windows user, not by other users, containers or virtual machines. When the monitor runs as administrator, it takes a single-use address opened by the monitor or by its icon, and each change is also confirmed in a Windows dialog that shows what will be done.
- `Host` and `Origin` are now checked on every request, reads included: a website could read processes and the Journal through DNS rebinding.
- The page can no longer be embedded in other sites and has a Content Security Policy; `REPORT.html` is opened isolated from the dashboard.
- Optimization: the page only says which proposal to apply, settings and values are decided by the server. Apply and undo accept only a closed list of registry values, services and options. An undo that turns off UAC, the firewall or Defender, or turns on Remote Desktop or SMB1, asks for a separate confirmation, because the Journal file could have been modified.
- Ending a process: the server checks that the PID still belongs to the same process and refuses the ones critical for Windows.
- Scripts run with administrator rights are verified before they start (SHA-256 fingerprint in the command line) and their output never overwrites an existing file. PowerShell loads commands only from Windows folders: a module placed in the user's Documents could run with administrator rights. `crash_analyzer.ps1` and `index.html` are read once at startup. The compaction of the Docker disk no longer uses a script file with a fixed name.
- Deletions with administrator rights check each file after opening it and delete that very file: replacing a folder with a junction or a symbolic link, even during the deletion, no longer has any effect. Protected folders are deleted without changing their owner and permissions.
- Crash Analyzer, also in the single-file version, creates the report in a folder that other programs cannot change and copies it to its destination without administrator rights. WinDbg no longer loads extensions from the user's profile. With the monitor running as administrator, the Journal, the settings and the benchmarks are written, and temporary files deleted, without those rights too.
- With the monitor running as administrator, the browser and the apps reopened by game mode start without those rights, and the cleanups of development tools and Docker and the deletion of large files and leftovers are not available.
- Game mode accepts only program names without wildcards and reopens only the programs it closed. The "Open" button opens only Windows pages. Windows tools are started with their full path.
- Only one monitor can listen on the port; malformed or oversized requests are refused.

### Changed
- Crash Analyzer: run as administrator, it keeps the debug symbols for WinDbg in `C:\Program Files\PC-control-work\symbols` instead of `C:\symbols`; Crash Analyzer no longer uses the old folder. New `-WorkDir` parameter, used by the dashboard.
- API (incompatible with earlier scripts): every request needs the session key. `POST /api/actions/run` takes `{"uids":[…]}` and `POST /api/kill` takes `{"pid":…,"name":…,"started":…}`.
- The whole project is now in English: interface, messages, documentation and code comments. The launchers are renamed to `Start Monitor.bat` and `Start as administrator.bat` (formerly `Avvia Monitor.bat` and `Avvia come amministratore.bat`). Crash Analyzer reports stay available in Italian and English; entries already in the Journal keep the language they were written in.
- README reorganized for visitors from the public repository: summary, quick start, contents, a new "Privacy and security" section (what goes out to the internet, data contained in Crash Analyzer reports, known limits of the local server), "Contributing" and "License" sections.
- Crash Analyzer: the default report language is now English (it used to follow the Windows language), from the command line and `CrashAnalyzer.bat` as well as in the dashboard and the `/api/health/run` API. Italian is still available with `-Lang it`, the `L` key or the "Report language" menu.
- ROADMAP: the next version is 2.2 (2.1 is already out); added the technical improvements that emerged from the review.

### Fixed
- Journal: if `data\journal.json` cannot be read it is no longer treated as empty and overwritten, which erased every entry and its undo. A file locked for a moment is read again, a damaged one is set aside as `journal.corrupt-<date>.json` and reported in the Journal tab, and while the Journal cannot be read or written the Optimization tab and automatic startup change nothing. Entries are now flushed to disk before the old file is replaced.
- Sentinel: if the Windows event log cannot be read, the dashboard and the notification-area icon say so instead of showing "no critical errors". The last valid counts are kept and old events are not notified again.
- Crash Analyzer: an event log that cannot be read is now reported as a high-severity finding, instead of "No unexpected shutdowns logged".
- Crash Analyzer: the online search link for scheduled shutdowns and restarts (event 1074) no longer contains the computer name, which ended up in the Google search.
- Cleanup: the size of items no longer follows junctions and symbolic links. The "Unused pnpm packages" showed tens of GB because the pnpm store contains links to project folders, which were counted in full.
- Cleanup: the "uv cache" considers the folder given by `UV_CACHE_DIR` in addition to the default one in `AppData\Local\uv\cache`, which stays orphaned when the cache is moved; before, one folder was measured and another one was emptied.
- Cleanup: an emptying command that fails (npm, pip, uv, Yarn, pnpm, NuGet) is now marked as failed, in the summary and in the Journal; before, it was reported as successful with the error message next to it. If the uv cache is in use, the warning now arrives after 15 seconds instead of 5 minutes and tells you to close the program started with uv or uvx.
- README: the instructions for quitting the monitor said to end it from the dashboard, which refuses to close its own server; they now point to the icon's "Exit" item and `Ctrl+C`.

## [2.1.0] - 2026-11-06

### Added
- **Large files** (the largest files on disk) in the Cleanup tab (`bigfiles.py`): on-request search across all fixed disks (threshold 500 MB / 1 GB / 5 GB, progress, stop), results grouped by category (video and audio, games, disk images and VMs, archives and installers, development and AI models, programs, backups, dumps and logs, system files, other) with opening in File Explorer and an explanation of the system files (`pagefile.sys`, `hiberfil.sys`, `swapfile.sys`, `MEMORY.DMP`).
  - **"Left unused"** group: old temporary files, interrupted downloads, old `.tmp` files and dumps, `Windows.old`, `$WINDOWS.~BT`, `$Windows.~WS`, `ESD`, extracted drivers; deletion only with an explicit choice and confirmation, a check that the file is not in use, Recycle Bin when possible, UAC for protected folders, a Journal entry with the space freed. The server only accepts paths from the last search.
  - Folders already covered by guided cleanup (temporary files, dumps, Windows Update, Docker) point to the corresponding item.
- API `GET /api/bigfiles`, `POST /api/bigfiles/scan`, `/cancel`, `/reveal`, `/delete`.

### Fixed (pre-release review)
- If moving a file to the Recycle Bin failed, the file was deleted permanently without asking: the operation now stops and offers to retry with "Delete permanently".
- Leftover folders (`Windows.old`, `ESD`, `NVIDIA`, `AMD`, `Intel`...) are searched only on the system disk: on another disk a folder with the same name may belong to the user. Folders that are junctions are ignored.
- The size of `Windows.old` now includes its `WinSxS` too (previously skipped, so the folder looked much smaller).
- An unexpected error during the search no longer leaves it "in progress" forever: the error appears in the status line.
- Interface: during the search the list is no longer redrawn every 1.5 seconds (only the progress updates) and nothing can be deleted; if the server does not respond during a deletion the page no longer hangs; the selected threshold shows the one from the last search.

## [2.0.0] - 2026-10-15

The monitor becomes a complete tool: besides observing, it checks the PC's configuration and fixes it in a reversible way.

### Added
- **"Optimization" tab** (PC check-up) (`audit.py`, `actions.py`): read-only check of power, startup, system, network, privacy, security, drivers and BIOS, valid for desktops and laptops, with status, explanation and buttons to fix.
  - Available changes: Balanced + Best performance plan, sleep, disks, USB, PCIe, Wi-Fi, Fast Startup, startup programs (a switch for each), orphaned entries, SysMain, Windows Search, automatic dump, `.wslconfig`, Game Mode, network adapter power saving, encrypted DNS, telemetry, ads and suggestions, activity history, firewall, Defender, UAC, Remote Desktop, SMB1.
  - Every change reads and saves the previous value; those that need administrator rights go through **a single UAC prompt** per group (`runner.py`).
  - "Apply recommended": a list with the recommended items preselected.
- **"Cleanup" tab** (guided cleanup) (`cleanup.py`): sizes and emptying of temporary files, dumps, error reports, Windows Update downloads, DISM components, Recycle Bin, npm/pip/uv/Yarn/pnpm/NuGet caches, Docker (images, cache and virtual disk compaction), NVIDIA/AMD/DirectX shaders, Spotify, Discord; check of the programs to close first.
- **"Tools" tab**:
  - **game mode** (`gamemode.py`): closes the chosen apps, Docker Desktop and WSL and reopens them when you finish;
  - **benchmark** (`bench.py`): CPU, memory, disk (sequential and 4K latency), network and DNS, with a comparison between two runs and a warning if the PC was busy; during the measurement the monitor pauses process collection;
  - **automatic startup** of the monitor at Windows sign-in.
- **"Journal" tab** (`journal.py`): all changes with date, previous value and outcome, **undo**, manual notes.
- **History of critical events** in the System health tab: bars per day and category over 30/90/180 days, markers for Journal changes and notes, details on hover, table view.
- **Notification-area icon** (`tray.py`, `--tray` option): opens the dashboard, shows the sentinel status, **Windows notification** at every new critical event; `Start Monitor.bat` and `Start as administrator.bat` use it.
- `pystray` dependency (optional: without it, the monitor works without the icon).

### Changed
- `POST` requests now also check the Host header, besides Origin (DNS rebinding protection), because they can now change the system.
- The sentinel notifies listeners (icon) of new events and computes the history per day.

## [1.3.0] - 2026-10-15

### Added
- **Integrated Crash Analyzer** (`crash_analyzer.ps1`, version 2.0.0, derived from the `CrashAnalyzer.bat` 1.x script):
  - **bilingual Italian/English**: `-Lang` parameter, `L` choice in the menu, Windows language as the default;
  - command-line parameters and environment variables (`-Mode`, `-Days`, `-OutDir`, `-Json`, `-StatusFile`, `-WinDbg`, `-NoOpen`, `-NoZip`);
  - **`report.json`** output and a progress file for the dashboard.
- New Crash Analyzer checks, valid for any configuration:
  - **WHEA errors decoded per device**: PCIe port, attached device and error type (receiver, TLP/DLLP, retransmissions...);
  - **PCIe link of graphics cards** from any vendor (lanes and generation), with `nvidia-smi` also the slot maximum and the limit set in the BIOS;
  - **RAM beyond the platform specification** (DDR4 and DDR5, Intel 10th-14th generation and Core Ultra, AMD AM4/7000/8000/9000), more serious if there are already memory crashes;
  - **microcode of 13th/14th generation Intel CPUs** (Vmin Shift);
  - Insider builds, pending restart, graphics drivers older than a year, laptop battery wear, multiple RGB programs active together.
- **"System health" tab** in the dashboard (`health.py`):
  - sentinel without administrator rights, updated every minute, with an indicator in the header and a counter on the tab;
  - starting the quick or full analysis with a UAC prompt, step-by-step progress, stop;
  - report view: main hypothesis, findings with what to do, PCIe, WHEA, WinDbg, tests, filterable events; opening the HTML report, the text version and the ZIP;
  - list of the reports saved in `crash_reports\`.
- `CrashAnalyzer.bat` in the project folder and `build_standalone.py`, which creates `dist\CrashAnalyzer.bat` (a single file to use on other PCs) with a bilingual `dist\README.txt`.
- Endpoints `/api/health`, `/api/health/report`, `/api/health/file`, `/api/health/run`, `/api/health/cancel`, `/api/health/open`.

### Changed
- CPU throttling by the firmware (event 37, written once per thread) is grouped into **episodes**: severity depends on duration and frequency, and "high" only for real thermal throttling.
- Disk errors have severity based on type: bad blocks and predicted failures are serious, an isolated controller reset is informational only.
- The main hypothesis also considers PCIe errors + graphics driver problems, and a single blue screen is no longer described as "recurring".
- The XMP check no longer covers DDR4 only.
- WinDbg is no longer installed automatically in non-interactive runs: `-WinDbg install` is required.
- The disk test starts only with more than 20 GB free (previously 8).

### Fixed
- With a `PSModulePath` inherited from PowerShell 7, Windows PowerShell 5.1 could fail to load the Storage and PnpDevice modules.

## [1.2.0] - 2026-10-15

### Added
- **Network panel** in the summary: live download and upload speed, adapter name and link speed (`network.py`).
- **Network test on request**, from the button in the Network panel or with `python network.py`:
  - connection stability with ICMP pings spaced out to the router and two internet servers: lost packets, minimum/average/maximum latency, jitter and a verdict;
  - DNS server comparison (current, Cloudflare, Google, Quad9, OpenDNS, AdGuard) for the same names, ranked from fastest with an indication of whether switching is worthwhile;
  - errors and discarded packets on the network adapter;
  - notes to help interpret jitter and DNS times.
- Endpoint `GET /api/network?pings=N`.

### Notes
- The test uses the Windows ICMP APIs, so it works without administrator rights, and generates less than 15 KB of traffic.
- The test's DNS queries are unencrypted (UDP 53); with encrypted DNS or local filters, real timings can differ by a few milliseconds.

## [1.1.0] - 2026-10-14

### Added
- **App icons** in the process list and in the detail panel, extracted directly from the executables (`icons.py`).
- **GPU usage** through the Windows performance counters (`gpu.py`):
  - GPU panel in the summary, with total usage, VRAM in use and the names of the graphics cards;
  - sortable GPU column in the list;
  - in the detail: GPU percentage, type of use (3D, video decoding/encoding, compute...) and dedicated and shared GPU memory.
- **"Context" section** in the detail of every process (`context.py`):
  - open windows and their titles;
  - role of the subprocesses of Chrome, Edge, Electron and Firefox;
  - the process that started it;
  - automatic startup at boot (registry, Startup folder, service start type);
  - digital signature verification, with a warning if the file is unsigned and located in the user folder, or if the signature is not valid.
- **Automatic description** for processes not in the knowledge base, based on file data, clues in the name and hosted services.
- About 130 new descriptions in `knowledge.py`: peripherals (Corsair, Focusrite, Logitech, GIGABYTE, Intel), games and anti-cheat, antivirus, VPN, databases, remote control tools and more.
- Grouping by name: summed GPU, context taken from the main instance and the role of each instance in the instances table.
- Search also considers the automatic description, the role and the window titles.

### Changed
- The row order stays fixed while the mouse is over the table, so a click does not open the wrong process when the list refreshes.
- "System Idle Process" is no longer counted as CPU consumption (it indicates free CPU).

### Fixed
- Truncated file descriptions or descriptions with stray characters (for example "Spotify 4File").
- Signature verification not working when the monitor was started from PowerShell 7 (inherited `PSModulePath` variable).
- Accented characters not read correctly from PowerShell output.
- In the detail of "System Idle Process", it appeared among its own child processes and showed network connections that were not its own.
- Child processes with no readable name now appear as "protected process".

## [1.0.0] - 2026-10-14

### Added
- First version: local Python server (`monitor.py`) with a web dashboard (`index.html`) at http://127.0.0.1:8765.
- Live process list with CPU, RAM (working set and private), disk I/O, threads and PID.
- System summary: CPU, RAM, disk, number of processes, uptime.
- Knowledge base with descriptions and a "can be closed" indication (`knowledge.py`).
- Reading of description, company, product and version from the executables' resources.
- Windows services hosted by each process, with their description.
- Warning for system processes running outside `System32`.
- On-request details: command line, parent and child processes, priority, network connections.
- Grouping by name, search, category filters, sorting by column.
- Process termination with confirmation.
- Launch files `Start Monitor.bat` and `Start as administrator.bat`.
