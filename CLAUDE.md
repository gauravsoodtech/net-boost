# CLAUDE.md: NetBoost 3 developer guide

NetBoost is a Windows tray app (Python + PyQt5) for steady ping in Valorant on
Gaurav's laptop: ASUS ROG Strix G16 (G614JV), i7-13650HX, RTX 4060 Laptop,
Intel Wi-Fi 6E AX211, Windows 11, G-Helper. It has three screens: **Check**
(before a match), **Live** (during it) and **Settings**, plus a match report
when the game closes.

Version 3 (Dec 2026) replaced the v2 optimizer suite (Wi-Fi/FPS/TCP/DNS/RAM
tweaks, profiles, Game Mode). v2 is in git at commit `f0ab424`.

## Rules that must not break

1. **Never touch the game process.** No handles, no reads, no priority or
   affinity changes. ProcessWatcher only sees exe names through psutil, and
   Diagnose passes pid 0.
2. **Never change anything while a supported game runs.** MainWindow blocks
   Fix Wi-Fi and Undo while `running_games` is not empty, and blocks changing
   the ping target during a session. No popups during a match: the Check
   notification fires when the game starts, the report notification after it
   closes.
3. **The only system change is `core/wifi_fix.py`**: four Intel driver
   advanced properties. Every change saves a backup first, restarts the
   adapter once, reads the values back to verify, and Undo restores the
   backup.
4. **No automatic DNS, NIC, service, power, TCP or DSCP changes.** Do not bring
   the v2 tweaks back.
5. **Never promise lower ping** in UI text or docs. NetBoost shows where lag
   comes from.
6. Never suggest turning off Memory Integrity, Secure Boot, TPM or VT-d
   (Vanguard needs them). HAGS stays on.
7. Do not launch NetBoost or make live system changes (Fix Wi-Fi, autostart)
   without asking Gaurav first. Tests and offscreen renders are fine.

## Layout

| File | Job |
|---|---|
| `main.py` | Admin check and UAC, one-instance mutex (`NetBoost.SingleInstance`), logging to `%APPDATA%\NetBoost\logs\netboost.log`, QSS and icon, `--tray` flag |
| `core/match_check.py` | The Check. `gather()` collects facts (one PowerShell probe, nvidia-smi, netsh, G-Helper config, 2 s network sample); pure `check_*` functions turn them into `CheckItem(key, status, title, detail)`. Keys: power, ghelper, gpu_mode, gpu_heat, downloads, link, wifi_settings |
| `core/wifi_fix.py` | `fix()` / `undo()` / `read_settings()` / `load_backup()`; `SETTINGS[keyword] = (display name, best value, labels)` |
| `core/ping_monitor.py` | `PingMonitor(QThread)`, signal `reading(host, ms, timed_out)` |
| `core/stable_ping_guard.py` | Learns a per-session baseline (20 good replies), emits spike / loss / outage events. Metrics only |
| `core/session_report.py` | `SessionRecorder` (edge + router samples, events), `build()`, `save()`, `latest()`, `leg_stats()`, `verdict()` |
| `core/network_diagnostics.py` | Diagnose ping: router, 1.1.1.1, game server if found, tracert, then a plain-English verdict |
| `core/route_analyzer.py` | tracert parsing and server lookup used by Diagnose (no Qt) |
| `core/process_watcher.py` | `ProcessWatcher(QThread)`: `game_launched(exe)` / `game_exited(exe)` |
| `core/autostart.py` | Start with Windows: logon scheduled task `NetBoost`, highest privileges, `--tray` |
| `core/app_settings.py` | `DATA_DIR` (`%APPDATA%\NetBoost`), `settings.json` load/save, `is_valid_host()` |
| `core/winshell.py` | `run_powershell_json(script, timeout)`, no console window |
| `core/admin.py` | `is_admin()`, `elevate()` |
| `ui/main_window.py` | All wiring: threads, tasks, session flow, tray, toasts |
| `ui/tab_check.py`, `ui/tab_live.py`, `ui/tab_settings.py` | The three screens. They only show things and emit signals |
| `ui/tray_icon.py` | Tray icon (grey/green/red), menu, notifications that open a screen when clicked |
| `ui/widgets/` | `ping_graph.py` (pyqtgraph), `status_toast.py`, `common.py` (`label`, `card`, `fade_in`) |

## Threads and tasks

- `PingMonitor` pings the target every 500 ms. A second `PingMonitor` pings the
  router every 1000 ms, only during a game session. Raw ICMP first; after 5 raw
  timeouts in a row it switches to `ping.exe` for good (Vanguard swallows raw
  ICMP replies).
- `ProcessWatcher` polls every 1.5 s for `SUPPORTED_GAMES` (Valorant, CS2).
- Slow work (check, Wi-Fi fix, gateway lookup, Diagnose, autostart) runs as a
  `Task` (QRunnable) in `MainWindow._pool`. Each kind has one long-lived
  `TaskSignals` (`done`, `progress`) connected once; a busy set stops two tasks
  of the same kind running together.
- `on_ping_reading` ignores readings for any host except the current target.
- Stop a QThread without blocking: `monitor.finished.connect(monitor.deleteLater); monitor.stop()`.
  `shutdown()` stops and waits for every QThread child.

## Session flow

Game starts → `guard.start_session` + `SessionRecorder` → gateway task →
router monitor → `run_check()` (notifies problems, skips wifi_settings).
Each internet reading → `recorder.add_edge` + `guard.observe` → events
(spike, loss, outage) → `recorder.add_event`. Game closes →
`recorder.build()` (None under 60 samples) → `session_report.save()` → Live
shows the verdict → tray notification. Quitting mid-game saves the report with
no popup.

## UI rules

- Neo-Dark Glassmorphism: `resources/styles/dark_theme.qss` (`#00E5FF`
  accent, `#05050A` background, `#0E0E14` panels, 12 px radius).
- Animate with `common.fade_in` (QGraphicsOpacityEffect + QPropertyAnimation).
  No instant transitions for new UI.
- Panels are `QFrame#card` (`common.card()`). A plain QFrame is NoFrame, which
  the QSS makes transparent.
- The app QSS rule `QWidget { font-size: 13px }` beats `setFont()`: put font
  sizes in the widget's own stylesheet.
- A plain `QWidget()` paints `#05050A`; Python subclasses do not.
- Check sits in a QScrollArea (made see-through in the QSS). Live must not: in
  a scroll area its graph takes its full height and pushes the cards off.
- Remove layout children with `setParent(None)`, not `deleteLater()`: a
  deleted-later widget stays drawn until the event loop runs.

## Gotchas

- **pyqtgraph:** `GraphicsLayoutWidget.__init__` puts `clear`, `addPlot` and
  others on each instance (pointing at `self.ci`). That hides subclass methods
  with those names, and `clear()` removes every plot. `PingGraph` uses
  `reset()`. Create the legend with `addLegend()` before `plot(name=...)`, or
  it stays empty.
- Valorant (Vanguard) hides its UDP connections from user mode, so the game
  server address is usually not found. Diagnose says so.
- `wifi_fix` validates keywords and values (`\d{1,3}`) before they reach
  PowerShell.
- G-Helper's config is `%APPDATA%\GHelper\config.json`; `performance_mode` is
  0 Balanced, 1 Turbo, 2 Silent.

## Testing

Python: `C:\Users\Gaurav Sood\AppData\Local\Programs\Python\Python311\python.exe` (3.11.9).

```powershell
$env:QT_QPA_PLATFORM = "offscreen"
python -m pytest tests/                              # with the 55% coverage gate (pytest.ini)
python -m pytest tests/ -q --no-cov -p no:randomly   # quick run
```

- Tests never touch the system. Core functions take a fake runner
  (`run_ps=...`, `run=...`). MainWindow tests swap `PingMonitor` for
  `FakeMonitor` and `_pool` for `SyncPool`.
- Offscreen screenshots on Windows also need
  `QT_QPA_FONTDIR=C:\Windows\Fonts` (or no text renders), and about 500 ms of
  `processEvents()` after a tab switch so the fade finishes before `grab()`.

## Build

```powershell
pyinstaller main.spec --noconfirm
```

One file, `dist\NetBoost.exe`: windowed, asks for admin (`uac_admin`), bundles
`resources/` (theme and icon). `main.spec` excludes optional packages that
pyqtgraph and pkg_resources drag in (SciPy, pytest, Pygments, Pillow, pywin32)
and drops Qt's OpenGL and Qt Quick DLLs. If you add a dependency, check it is
not on that list.

NumPy 2.4 imports parts of itself from C code, which PyInstaller 6.11 can't
see, so `main.spec` packs every `numpy._core` submodule. Without that the exe
built fine and then crashed at start on `numpy._core._exceptions`. Unit tests
can't catch this kind of break: after changing `main.spec` or upgrading
packages, build and run the frozen smoke test (see `tools/`).
