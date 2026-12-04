<div align="center">

# NetBoost 3

### Stable ping for Valorant on a Windows gaming laptop

[![Python](https://img.shields.io/badge/Python-3.11+-3776AB?style=for-the-badge&logo=python&logoColor=white)](https://python.org)
[![PyQt5](https://img.shields.io/badge/PyQt5-5.15.11-41CD52?style=for-the-badge&logo=qt&logoColor=white)](https://pypi.org/project/PyQt5/)
[![Windows](https://img.shields.io/badge/Windows_11-0078D4?style=for-the-badge&logo=windows&logoColor=white)](https://microsoft.com/windows)
[![Built with Claude Code](https://img.shields.io/badge/Built%20with-Claude%20Code-D97706?style=for-the-badge&logo=anthropic&logoColor=white)](https://claude.ai/code)

</div>

NetBoost checks your PC before you play, watches your ping while you play, and
when the game closes it tells you where any lag came from: your own Wi-Fi, or
past your router (your internet provider or the route to the game server).

It never touches the game. It never changes anything while a game is running.

| Check | Live |
|---|---|
| ![The Check screen](docs/check.png) | ![The Live screen](docs/live.png) |

<sub>Screens shown with sample data.</sub>

---

## What it does

### Check: before you play

The check runs by itself when Valorant starts, and any time you press
**Run check**. It only reads. It changes nothing. If something needs fixing, a
tray notification tells you before the match starts.

| Item | Good when | If not |
|---|---|---|
| Power | The charger is connected | On battery the laptop cuts power and FPS drops |
| G-Helper mode | Balanced or Turbo | Silent mode cuts CPU and GPU power |
| GPU mode | Ultimate: the NVIDIA GPU drives the screen | Pick Ultimate in G-Helper while plugged in (needs a restart) |
| GPU heat limit | 80 C or lower | G-Helper lost its limit: restart G-Helper |
| Downloads | Under 1 MB/s of network use | Pause them. NetBoost names apps that may be doing it, like Steam or Riot Client |
| Wi-Fi link | 100 Mbps or more, signal 60% or more, not 2.4 GHz | Move closer to the router or join the 5 GHz network |
| Wi-Fi card settings | All at the best values for steady ping | Press **Fix Wi-Fi** |

### Fix Wi-Fi: the only change NetBoost makes

| Intel Wi-Fi driver setting | Best value | Why |
|---|---|---|
| Roaming Aggressiveness | Lowest | The card stops scanning for other access points in the middle of a match |
| MIMO Power Save | No SMPS | Both antennas stay awake |
| Packet Coalescing | Off | Packets are not held back to be sent in batches |
| U-APSD power save | Off | The card does not doze between packets |

- NetBoost saves your old values first. **Undo** puts them back.
- The Wi-Fi adapter restarts once, so Wi-Fi drops for about 10 seconds.
- NetBoost reads the values back to make sure they really changed.
- The button is blocked while a game is running.

### Live: while you play

- Ping, jitter and packet loss to the internet (1.1.1.1, twice a second), plus
  ping to your router.
- **Stable Ping Guard** learns your normal ping from the first 20 good replies,
  then marks spikes, packet loss and outages.
- A graph of the last 60 seconds.
- **Diagnose ping** tests your router, the internet and the route, then says
  which part is slow. Valorant hides its server address, so the game server
  itself usually can't be tested.

There are no popups during a match.

### Match report: when the game closes

When you close the game, NetBoost saves a report of the whole session and shows
a notification. For every problem it checks your router ping at the same
moment:

- Router slow or silent too: the problem is **on your Wi-Fi or router**.
- Router fine: the problem is **past your router**, at your internet provider
  or on the route to the game server.

Reports are plain text files in `%APPDATA%\NetBoost\reports\`, so you can send
one to your internet provider. Sessions shorter than about 30 seconds get no
report.

### Tray and startup

- Closing the window keeps NetBoost running in the tray. Right-click the tray
  icon to quit.
- Tray colors: grey = no ping yet, green = ping OK, red = no replies or ping
  problems.
- **Start with Windows** (in Settings) adds a Windows scheduled task named
  `NetBoost`. It starts NetBoost in the tray when you sign in, already with
  admin rights, so there is no UAC popup.

---

## What it does not do

- It can't shorten the distance to the game server or fix your internet
  provider's route. It shows you where the problem is, so you know who to call.
- It has no FPS boosters, RAM cleaners, DNS switching, TCP tweaks or service
  killing. Version 3 removed them: they gave no real gain for Valorant, and
  some of them caused problems of their own.
- It never opens, reads or changes the game process. It only sees that the
  game is running.

---

## Install and run

You need Windows 10 or 11. Python 3.11 or newer is only needed to run from
source.

```powershell
pip install -r requirements.txt
python main.py
```

NetBoost asks for admin rights (a UAC popup) because the Wi-Fi fix changes
driver settings. Add `--tray` to start in the tray.

### Build NetBoost.exe

```powershell
pyinstaller main.spec --noconfirm
```

This makes one file, `dist\NetBoost.exe`, that asks for admin rights when it
starts.

---

## Files NetBoost keeps

Everything lives in `%APPDATA%\NetBoost\`:

| File | What it is |
|---|---|
| `settings.json` | Your ping target |
| `wifi_backup.json` | Your Wi-Fi values from before Fix Wi-Fi. Undo uses it, then deletes it. |
| `reports\` | Match reports |
| `logs\netboost.log` | The app log |

[HOW_TO_USE.md](HOW_TO_USE.md) is a step-by-step guide.
[UNINSTALL.md](UNINSTALL.md) explains how to remove NetBoost.

---

## Project structure

```
netboost/
├── main.py                   # admin check, one-instance lock, starts the app
├── main.spec                 # PyInstaller recipe for NetBoost.exe
├── core/                     # logic, no widgets
│   ├── match_check.py        # the Check (read only)
│   ├── wifi_fix.py           # Fix Wi-Fi and Undo
│   ├── ping_monitor.py       # ping thread (raw ICMP, falls back to ping.exe)
│   ├── stable_ping_guard.py  # learns normal ping, marks spikes and loss
│   ├── session_report.py     # match report: Wi-Fi or past the router?
│   ├── network_diagnostics.py# Diagnose ping
│   ├── route_analyzer.py     # tracert and server lookup for Diagnose
│   ├── process_watcher.py    # sees Valorant and CS2 start and close
│   ├── autostart.py          # Start with Windows (scheduled task)
│   ├── app_settings.py       # data folder and settings.json
│   ├── winshell.py           # runs PowerShell with no window
│   └── admin.py              # admin check and UAC
├── ui/
│   ├── main_window.py        # wires everything together
│   ├── tab_check.py
│   ├── tab_live.py
│   ├── tab_settings.py
│   ├── tray_icon.py
│   └── widgets/              # ping graph, toast, shared helpers
├── resources/                # dark theme and icon
├── tools/                    # smoke test for the NetBoost.exe build
└── tests/                    # pytest; nothing touches the real PC
```

---

## Tests

```powershell
$env:QT_QPA_PLATFORM = "offscreen"
python -m pytest tests/
```

The tests fake PowerShell, ping and Windows, so they never change your PC.
They also check that the core code keeps at least 55% test coverage (it is
about 87% now).

---

## Built with

Python, PyQt5, PyQtGraph and psutil.

## How AI was used

NetBoost was built with AI coding agents:

- **Earlier versions:** Claude Code wrote the original codebase (about 9,500
  lines across 45 files) in one agentic session. OpenAI Codex later refined the
  stable-ping behavior and the docs.
- **Version 3 (December 2026):** a rebuild with
  [Claude Code](https://claude.ai/code). It removed the optimizer features that
  gave no real gain and kept what helps steady ping: the Check, the Wi-Fi fix,
  live ping and the match report. Claude wrote the code, the tests and these
  docs.

> **My role:** Defined the problem (Wi-Fi ping spikes on my gaming laptop),
> specified the target hardware (i7-13650HX, RTX 4060, Intel AX211), described
> the desired UX, and reviewed the output. For version 3 I set the goal (steady
> ping in Valorant, nothing unnecessary), approved what to cut, and tested it on
> my own laptop in a real Valorant match.

I'm upfront about this because it's how I work: the AI writes code fast, and my
job is to know exactly what the problem is, test the result on the real
hardware it was built for, and decide what ships.

<div align="center">

Built for players who want to know whether to blame their Wi-Fi or their
internet provider.

</div>
