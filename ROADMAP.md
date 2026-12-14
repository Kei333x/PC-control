# Roadmap

Planned ideas and improvements, in rough order of priority. No date is guaranteed.

## Next version (2.2)

- [ ] **Interface translations** with a language selector (Italian first). Today the interface is English only; only Crash Analyzer reports are available in both Italian and English.
- [ ] Crash Analyzer: comparison between two reports (before and after an intervention).
- [ ] **Temperatures** of CPU and GPU, where the sensors are accessible (for example through LibreHardwareMonitor, if present), also in Crash Analyzer reports.
- [ ] **Historical charts** of resources: CPU, RAM, GPU and network over the last few minutes, for the system and for a single process.
- [ ] **Network traffic per process** (download/upload in KB/s), not just the list of connections.
- [ ] **Background network test** at regular intervals, with a history of loss and jitter for intermittent problems.
- [ ] DNS test on encrypted servers (DoH/DoT) and over IPv6 as well.
- [ ] PC check-up: optional, on-request check of the latest graphics driver versions on the vendors' sites.
- [ ] Game mode: automatic activation when a chosen game starts.

## Later versions

- [ ] **Process tree**: hierarchical parent → child view.
- [ ] **Scheduled tasks**: show whether a process was started by a scheduled task, and list them in the Optimization tab.
- [ ] **Configurable alerts**: notification when a process exceeds a CPU, RAM or GPU threshold for too long.
- [ ] **Export** of the process snapshot, the PC check-up and the journal to CSV or JSON.
- [ ] **Additional process actions**: open file folder, change priority, suspend/resume.
- [ ] Automatic refresh of the "Context" section while the detail panel is open.
- [ ] Continuous expansion of the knowledge base (`knowledge.py`).
- [ ] Optional check of unknown executables on reputation services (for example a hash lookup on VirusTotal), only on explicit request.

## Technical improvements

From the code review:

- [ ] **Local server security**: address check on read requests too, session secret, framing protection, PC check-up actions chosen by the server and not by the browser.
- [ ] **Guaranteed reversibility**: a Journal that is not lost if a file is unreadable, undo available even when a change stops halfway, game mode that remembers the closed apps even after an interruption.
- [ ] **Single instance** of the monitor: today a second start can launch a second server.
- [ ] **More cautious deletions** in "Left unused": only real temporary folders, re-check of the file before deleting.
- [ ] Crash Analyzer: PCIe, WHEA and WinDbg sections always visible in the dashboard even with a single graphics card; event log read errors reported instead of shown as "no events".
- [ ] **Keyboard use** and accessibility of the dashboard: process table, tabs, confirmation dialogs, status announcements, contrast.
- [ ] Lighter dashboard: no refresh while the tab is hidden, table updated only where it changes.
- [ ] Automated tests for process classification, the PC check-up and the actions (apply and undo), with pytest and Pester.

Other:

- [ ] Single executable (for example with PyInstaller), runnable without installing Python.
- [ ] GPU counter reading that includes newly started processes right away.
- [ ] Persistent settings (port, refresh interval, visible columns).
- [ ] Cleanup: read the real location of the npm, pip, Yarn and pnpm caches (today the default folder is measured; for uv this is already the case) and evaluate the age of temporary files file by file rather than by the folder that contains them.

## Done

- [x] Cleanup: **large files** on disk by category and a deletable "left unused" group (2.1)
- [x] **Optimization** tab (PC check-up) with reversible fixes, **guided cleanup**, **game mode**, before/after **benchmark**, **Journal** with undo, sentinel **history**, **notification-area icon** with notifications and **automatic startup** (2.0)
- [x] Integrated Crash Analyzer, bilingual, with a sentinel for critical events and the "System health" tab (1.3)
- [x] Live network speed, connection stability test and DNS server comparison (1.2)
- [x] App icons (1.1)
- [x] GPU usage per process and in total (1.1)
- [x] In-depth descriptions for unknown processes and the "Context" section (1.1)
- [x] Basic dashboard with descriptions, resources and services (1.0)
