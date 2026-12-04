<div align="center">

# NetBoost V2.1 Premium

### Advanced Gaming Network Optimizer for Windows

**Measure ping stability · Diagnose spikes · Keep VALORANT and CS2 sessions read-only**

[![Python](https://img.shields.io/badge/Python-3.13-3776AB?style=for-the-badge&logo=python&logoColor=white)](https://python.org)
[![PyQt5](https://img.shields.io/badge/PyQt5-5.15.11-41CD52?style=for-the-badge&logo=qt&logoColor=white)](https://pypi.org/project/PyQt5/)
[![Windows](https://img.shields.io/badge/Windows_11-0078D4?style=for-the-badge&logo=windows&logoColor=white)](https://microsoft.com/windows)
[![License](https://img.shields.io/badge/License-MIT-yellow?style=for-the-badge)](LICENSE)
[![Built with Claude](https://img.shields.io/badge/Built%20with-Claude%20AI-D97706?style=for-the-badge&logo=anthropic&logoColor=white)](https://claude.ai)
[![Maintained with Codex](https://img.shields.io/badge/Maintained%20with-OpenAI%20Codex-412991?style=for-the-badge&logo=openai&logoColor=white)](https://openai.com/codex)

> **Version 2.1:** Adds Stable Ping Guard for VALORANT and CS2. It learns a relative baseline for the current endpoint, reports state transitions for spike bursts, probe loss, and endpoint availability, and never changes Windows settings.

![NetBoost Dashboard](https://i.imgur.com/placeholder.png)

</div>

---

## The Problem

Playing VALORANT or CS2 over Wi-Fi? You may see:

- 🔴 **Ping spikes or probe loss** during a match
- 🔴 **An endpoint that stops answering ping** even while the game remains connected
- 🔴 **A stable local connection but a poor ISP or server route**
- 🔴 **Latency that is normal for one server but high for another**

NetBoost records these conditions and helps you inspect them. It cannot lower distance-, ISP-, route-, or server-added latency, and monitoring alone does not stabilize a connection.

---

## Features

### Stable Ping Guard — Read-Only Session Monitoring

When game detection finds VALORANT or CS2 and Guard is enabled, NetBoost starts a metric-only session:

- Learns a per-session baseline from successful probes instead of using one fixed good-ping threshold.
- Reports transitions into and out of repeated spike, sustained probe-loss, and endpoint-unavailable states.
- Emits one event when a state changes; it does not repeat the same alert for every bad sample.
- Resets its baseline when the monitored endpoint changes.
- Makes no registry, DNS, service, QoS, adapter, process-priority, or power-plan changes.

An unavailable endpoint means only that the monitored address did not answer ping; it does not prove game packet loss. Stable Ping Guard observes symptoms. It does not claim to fix them.

### 📶 Wi-Fi Optimizer — Manual Experiments

The Wi-Fi tab contains optional Intel-adapter experiments. Stable Ping Guard does not apply them, and driver changes can require an adapter restart or briefly disconnect the link. Test one setting at a time outside a match.

Stable Ping Mode for VALORANT and CS2 is monitoring-only by default. Wi-Fi, TCP, DNS, service, and FPS tweaks stay manual so NetBoost does not destabilize the adapter automatically.

| Tweak | Scope / caveat |
|-------|----------------|
| Disable Large Send Offload | Manual driver experiment; no guaranteed game-ping benefit |
| Disable Interrupt Moderation | Trades possible driver latency for higher CPU interrupt load |
| Disable Power Saving (`PowerSavingMode=0`) | Manual driver setting; may increase power use |
| Minimize Roaming Aggressiveness (`RoamAggressiveness=0`) | Can delay handoff to a better access point |
| Prefer 6 GHz Band (`RoamingPreferredBandType=3`) | Useful only with a strong, stable 6 GHz link; may reconnect |
| Max TX Power (`IbssTxPower=100`) | Environment-dependent radio setting |
| Disable Background BSS Scanning | Stationary-use experiment; can impair roaming |

### 🎯 FPS Booster
| Tweak | Effect |
|-------|--------|
| P-Core Affinity (i7-13650HX: 0x0FFF) | Games run on performance cores only |
| 0.5ms Timer Resolution | Smoother frame delivery (default: 15.6ms) |
| Ultimate Performance Power Plan | No CPU/GPU throttling |
| Disable Xbox Game DVR | Frees GPU from background recording |
| NVIDIA Ultra Low Latency Mode | Sub-frame GPU queue |
| Disable Dynamic P-States | Stable GPU clocks between frames |

### 🌐 Network Optimizer
For VALORANT/CS2 Stable Ping Mode, TCP, DNS, service controls, and Wi-Fi driver tweaks are manual advanced settings. They can still be useful for specific situations, but they are no longer part of the automatic Game Mode path.

- **TCP tweaks** (`TCPNoDelay`, `TcpAckFrequency`, window scaling) are system-wide TCP changes and do not target VALORANT's UDP gameplay traffic.
- **DNS switch** to Cloudflare (1.1.1.1), Google (8.8.8.8), Quad9 (9.9.9.9), or OpenDNS. DNS can improve lookup speed, but it does not stabilize packets after a match connection is established.
- **DSCP QoS marking** is a manual experiment. It marks outbound traffic only and helps only when network equipment honors that marking.

### 🔇 Background Killer
- Manual advanced option to pause **Windows Update**, **OneDrive**, **BITS**, or telemetry during a session
- Suspends **SearchIndexer**, deprioritizes browsers
- Manual changes use the normal backup/restore path; Stable Ping Guard never invokes them

### 📊 Live Monitor
- Real-time ping/jitter/probe-loss graph (PyQtGraph, 60s rolling window)
- Stable Ping Guard status shows learning, stable, degraded, or endpoint-unavailable state
- Transition-only event messages always state that no settings were changed
- Dashboard badges update live every ~500ms — shows "--" when offline instead of a false 0.0
- Free RAM badge refreshes every 5 seconds; game processes highlighted green in Bandwidth tab
- Wi-Fi **Test Latency** button runs async (no UI freeze) and shows Before → After ms
- Auto game detection — activates in **<1.5 seconds** of game launch
- System tray: grey (idle) → yellow (game detected) → green (Game Mode active)

### 🗺️ Route Analyzer

Endpoint discovery may suggest a candidate address, but traceroute always remains manual. Click **Trace Route** only when you want to run it. Traceroute results are diagnostic clues, not proof that one displayed hop caused a spike.

| Feature | Detail |
|---------|--------|
| **Endpoint candidate detection** | Reads visible game-process connections and proposes a candidate IP |
| **Ping re-targeting** | A discovered candidate can become the monitored ping endpoint; ICMP latency may differ from in-game traffic |
| **Live hop table** | Populates row-by-row as `tracert` streams output |
| **Bottleneck highlighting** | Marks observed hop-to-hop deltas as clues; timeouts may mean ICMP filtering |
| **Manual trace** | Discovery never starts `tracert` automatically |
| **Manual IP fallback** | Enter any target IP if auto-detection doesn't find the server |

### 🩺 Manual Settings Health Monitor
Outside a VALORANT/CS2 Guard session, NetBoost can show warnings related to manually applied settings. Guard sessions bypass mutation recommendations.

| What it detects | How |
|----------------|-----|
| **Random disconnects** | Packet loss ≥8% while `Minimize Roaming Aggressiveness` or `Prefer 6 GHz` is on → amber toast + alert |
| **Jitter spikes** | 3 consecutive readings >30ms jitter → amber toast warning background traffic or Wi-Fi interference |
| **FPS drops after 10 min** | GPU temp ≥85°C while `NVIDIA Maximum Performance` is on → warns about thermal throttling |
| **Pre-apply risk warning** | Before applying HIGH/MEDIUM risk settings, a modal lists the risk and advice |
| **Health Diagnostics panel** | Monitor tab shows every active setting with a color-coded risk badge (🟢/🟡/🔴) and a live alert log |
| **Quick-disable** | Alert rows include a `[Disable <setting>]` button — one click unchecks the culprit without leaving the Monitor tab |
| **LSO apply failure** | If the Intel Wi-Fi adapter key can't be found, a warning toast fires instead of silently showing ✓ Applied |

### Stable Ping Guard Events

For VALORANT and CS2, telemetry produces observations, not DNS, Wi-Fi, or service-change recommendations:

| Transition | Meaning |
|------------|---------|
| Spike burst starts / clears | Recent replies moved unusually far above the learned session baseline, then recovered |
| Probe-loss burst starts / clears | Recent ping timeouts rose materially above the session baseline, then recovered |
| Endpoint unavailable / available | The monitored address stopped answering repeated probes, then replied again |

Events contain metrics only. They have no Apply action and no settings payload.

### 🛡️ Crash-Safe
Manual optimizer changes are tracked for restoration. Stable Ping Guard itself has nothing to restore because it makes no system changes.

### ✨ Visual Feedback
- Apply buttons flash **green ✓** on success and **red ✗** on error, then revert — no silent failures
- Floating toast notifications appear top-right for every apply action (success / error / info / **warning**)
- Polished dark theme: gradient buttons, tab underline indicator, focus glows on inputs, thin rounded scrollbars

---

## Screenshots

<div align="center">

| Dashboard | Wi-Fi Optimizer |
|-----------|----------------|
| ![Dashboard](https://i.imgur.com/placeholder1.png) | ![WiFi](https://i.imgur.com/placeholder2.png) |

| FPS Boost | Live Monitor |
|-----------|-------------|
| ![FPS](https://i.imgur.com/placeholder3.png) | ![Monitor](https://i.imgur.com/placeholder4.png) |

</div>

---

## Getting Started

### Requirements
- Windows 10/11 (64-bit)
- Python 3.13+
- Administrator privileges (required for registry and service access)

### Install & Run

```bash
git clone https://github.com/gauravsoodtech/netboost.git
cd netboost
pip install -r requirements.txt
python main.py
```

A UAC prompt will appear — click **Yes**. NetBoost requires admin to modify network and system settings.

### Build Standalone `.exe`

```bash
pyinstaller --onefile --windowed --uac-admin \
  --icon=netboost.ico \
  --add-data "config;config" \
  --add-data "resources;resources" \
  --hidden-import=win32timezone \
  main.py
```

Output: `dist/main.exe` → rename to `NetBoost.exe`

---

## Usage Guide

1. **Settings** - leave Stable Ping Guard enabled; it is on by default.
2. **Dashboard** - leave Game Mode off if you want monitoring only.
3. **Launch VALORANT or CS2** - game detection starts Guard without applying optimizer settings.
4. **Monitor tab** - let Guard learn its relative baseline, then watch transition-only spike, probe-loss, and availability events.
5. **Route Analyzer** - run traceroute manually if you want route clues.
6. **Advanced manual tuning** - optional and separate from Guard; test one change at a time outside a match.

After setup, just launch the game. NetBoost keeps the automatic path monitoring-only; driver and system tweaks stay manual.

---

## Project Structure

```
netboost/
├── main.py                    # Entry point: admin check, crash recovery, Qt bootstrap
├── requirements.txt
├── config/
│   └── games_default.json     # Pre-configured game list (Valorant, CS2, Apex, etc.)
├── core/
│   ├── admin.py               # UAC elevation
│   ├── state_guard.py         # Crash-safe atomic state file
│   ├── process_watcher.py     # QThread: game detection via psutil
│   ├── ping_monitor.py        # QThread: ICMP ping monitor
│   ├── wifi_optimizer.py      # Intel AX211 registry tweaks
│   ├── network_optimizer.py   # TCP registry per-interface
│   ├── dns_switcher.py        # netsh DNS management
│   ├── fps_booster.py         # Power plan, P-core affinity, timer
│   ├── nvidia_optimizer.py    # RTX registry + nvidia-smi
│   ├── background_killer.py   # Service/process management
│   ├── bandwidth_manager.py   # QoS DSCP + priority
│   ├── ram_optimizer.py       # Working set + file cache flush
│   ├── profile_manager.py     # JSON profile CRUD
│   ├── route_analyzer.py      # tracert parser + game server discovery
│   └── settings_risk.py       # Risk metadata registry (27 settings, 3 levels)
├── ui/
│   ├── main_window.py         # QMainWindow + signal wiring
│   ├── tray_icon.py           # System tray
│   ├── tab_dashboard.py       # Game Mode + ping stats
│   ├── tab_monitor.py         # Live PyQtGraph display
│   ├── tab_wifi.py            # Wi-Fi optimizer controls
│   ├── tab_fps.py             # FPS boost controls
│   ├── tab_optimizer.py       # TCP/DNS/service controls
│   ├── tab_bandwidth.py       # Process priority table
│   ├── tab_profiles.py        # Profile management
│   ├── tab_settings.py        # App settings + game list
│   ├── tab_route.py           # Route Analyzer (tracert + server discovery)
│   └── widgets/
│       ├── ping_graph.py          # PyQtGraph rolling graph
│       ├── toggle_switch.py       # Animated iOS-style toggle
│       ├── status_led.py          # Green/yellow/red LED
│       ├── status_toast.py        # Floating fade-in/out toast (success/error/info/warning)
│       └── risk_warning_dialog.py # Pre-apply risk warning modal
├── resources/styles/
│   └── dark_theme.qss         # Dark gaming UI theme
└── tests/
    ├── conftest.py
    ├── test_profile_manager.py
    ├── test_ping_monitor.py
    ├── test_dns_switcher.py
    ├── test_state_guard.py
    ├── test_settings_risk.py  # Risk registry: ordering, filtering, field validation
    └── integration_check.py   # Live system validation script
```

---

## Tech Stack

| Technology | Purpose |
|-----------|---------|
| **Python 3.13** | Core language |
| **PyQt5** | GUI framework |
| **PyQtGraph** | Real-time ping/jitter graphs |
| **psutil** | Process monitoring + network adapter info |
| **pywin32** | Windows service control, process priority |
| **ctypes** | Direct Windows API calls (timer resolution, affinity) |
| **winreg** | Registry read/write for all optimizations |
| **PyInstaller** | Package to standalone `.exe` |

---

## How It Works

### Stable Ping Guard
Game detection starts a read-only Guard for VALORANT and CS2. Successful ICMP replies establish a per-endpoint median baseline. Recent samples are compared with that baseline for relative spike and probe-loss transitions. A host switch resets the baseline, and game exit clears the session.

Wi-Fi driver writes remain optional manual experiments. They are not part of Guard and are not presented as a universal spike fix.

### P-Core Affinity
The i7-13650HX has 6 Performance cores (threads 0–11) and 8 Efficiency cores (threads 12–19). Windows sometimes schedules game threads on E-cores, causing stutters. NetBoost uses `SetProcessAffinityMask` to pin the game process to P-cores only (`0x0FFF`).

### Timer Resolution
Windows default timer fires every 15.6ms, causing uneven frame delivery. NetBoost calls `NtSetTimerResolution(5000)` to force 0.5ms resolution — the same technique used by CS2 and other competitive titles internally.

### Crash Recovery
Before every destructive operation, the original value is written to `%APPDATA%\NetBoost\state.json` via atomic write (`os.replace`). On startup, if a state file exists with a dead PID, all settings are auto-restored.

---

## Safety

- **Guard is read-only** — it records metrics and emits transition events only
- **No process injection or NetBoost kernel driver**
- **Manual tools are separate** — they can write registry values, control services, or restart an adapter
- **Recovery is best effort** — test manual changes outside a match and keep a manual restore path

---

## Running Tests

```bash
# Unit tests (no admin needed)
python -m pytest tests/ -v

# Live integration check (run as admin)
python tests/integration_check.py
```

---

## Target Hardware

Built and tested on:
- **CPU:** Intel Core i7-13650HX (6P + 8E cores)
- **GPU:** NVIDIA GeForce RTX 4060 Laptop
- **Wi-Fi:** Intel Wi-Fi 6E AX211
- **RAM:** 16GB DDR5
- **OS:** Windows 11 Build 26200

Works on any Windows 10/11 system. Wi-Fi optimizations require an Intel Wi-Fi adapter; other features work universally.

---

## Built with Generative AI

This project was designed and built with **[Claude](https://claude.ai) (Anthropic)** as an AI pair programmer, using **[Claude Code](https://claude.ai/code)** - Anthropic's agentic coding CLI. Later stability work, including the VALORANT Stable Ping Mode, conservative defaults, tests, and documentation updates, was contributed with **[OpenAI Codex](https://openai.com/codex)**.

### How AI was used

| What | How AI helped |
|------|---------------|
| **Architecture design** | Designed the full module structure, threading model, and signal flow before writing a single line |
| **Core implementation** | Wrote all 13 core optimizer modules - registry tweaks, service control, ICMP monitor, crash-safe state guard |
| **UI layer** | Built the entire PyQt5 interface - 9 tabs, animated toggle switches, PyQtGraph live graphs, system tray |
| **Windows internals** | Identified the exact Intel AX211 registry keys, P-core affinity masks, NtSetTimerResolution API calls |
| **Test suite** | Generated 4 unit test files + integration check script with mocked subprocess/registry |
| **Documentation** | Wrote this README and the CLAUDE.md developer guide |
| **Stable-ping iteration** | OpenAI Codex added VALORANT-focused stable defaults, Game Mode filtering, regression tests, and updated docs |

### Workflow

The original codebase (~9,500 lines across 45 files) was generated in a single session using Claude Code's agentic mode - Claude autonomously wrote files, ran parallel agents for different layers, and self-corrected import mismatches without manual intervention. Subsequent targeted improvements have been maintained with Codex.

> **My role:** Defined the problem (Wi-Fi ping spikes on my gaming laptop), specified the target hardware (i7-13650HX, RTX 4060, Intel AX211), described the desired UX, and reviewed the output. Claude handled the original research, implementation, and wiring; Codex helped refine the stable-ping behavior and documentation.

This is an example of **vibe coding** at scale — using AI to implement a technically deep, Windows-specific tool that would have taken weeks to build manually.

---

## Contributing

1. Fork the repo
2. Create a feature branch (`git checkout -b feature/new-optimizer`)
3. Add your optimizer in `core/`, wire it in `main_window.py`, add tests
4. Run `python -m pytest tests/ -v`
5. Open a pull request

See `CLAUDE.md` for detailed architecture notes and contribution guidelines.

---

## License

MIT License — see [LICENSE](LICENSE) for details.

---

<div align="center">

Built for gamers who are tired of blaming their ISP when it's actually Windows Update downloading in the background.

**⭐ Star this repo if NetBoost helped your ping**

</div>
