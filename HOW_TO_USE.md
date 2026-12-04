# How to Use NetBoost

## Safe Default

Stable Ping Guard is enabled by default for VALORANT and CS2. It is read-only:

- Learns a relative latency baseline for each game session and monitored endpoint.
- Reports state transitions for repeated spikes, probe-loss bursts, and endpoint availability.
- Makes no DNS, Wi-Fi, registry, service, driver, QoS, process-priority, or power-plan changes.
- Does not need Game Mode to be enabled.

Guard observes network symptoms. It does not stabilize ping, lower ISP or server latency, or prove that a particular Windows setting caused a spike.

Manual optimizer tabs remain available, but they are separate from Guard and can change the PC.

---

## Run NetBoost

```powershell
cd path\to\netboost
python main.py
```

The app currently requests administrator access because its manual optimizer tools need it. Stable Ping Guard still follows the read-only path.

Closing the window hides NetBoost in the system tray. To exit fully, right-click the tray icon and choose **Quit NetBoost**.

---

## Recommended VALORANT / CS2 Workflow

1. Open **Settings**.
2. Leave **Stable Ping Guard - detect relative spikes/loss (no system changes)** enabled. This is the default.
3. Leave **Game Mode** off if you want monitoring only.
4. Launch VALORANT or CS2.
5. NetBoost detects the process and starts Guard automatically.
6. Wait while the Dashboard shows **Learning baseline**. Guard needs successful replies before judging changes relative to that session.
7. Play normally and review Guard state or transition events in the Dashboard and Monitor tab.
8. If you want route clues, open Route Analyzer and click **Trace Route** manually.
9. When the game exits, Guard clears the session baseline and returns to waiting.

No Apply action is needed for this workflow, and no optimizer settings are auto-applied.

---

## Guard States

| State | Meaning |
|-------|---------|
| **Waiting** | No supported game session is active, or Guard is disabled |
| **Learning baseline** | Guard is collecting enough successful probes for this endpoint |
| **Stable** | Recent probes remain within the learned session pattern |
| **Degraded** | Guard entered a relative spike-burst or probe-loss state |
| **Endpoint unavailable** | The monitored address stopped answering repeated ping probes |

Endpoint unavailable does not prove that the game disconnected or lost gameplay packets. Some servers filter or deprioritize ICMP ping.

Guard reports transitions only. An event appears when a condition starts, changes type, or clears; it does not repeat the same warning for every bad sample.

If the monitored endpoint changes, Guard discards the old baseline and learns a new one. This prevents readings from two different hosts being compared as if they were one connection.

---

## Dashboard and Monitor

The Dashboard shows:

- Detected game
- Current ping endpoint
- Ping, jitter, and probe-loss statistics
- Stable Ping Guard state and baseline detail

The Monitor tab shows the rolling graph and event history. Treat these values as ICMP monitoring data, not an exact copy of the latency reported inside VALORANT or CS2.

Guard events contain metrics only. They do not recommend or apply DNS changes, Wi-Fi driver changes, LSO or interrupt-moderation changes, or service stops.

---

## Route Analyzer

Game detection can produce an endpoint candidate. A candidate may be a game, control, authentication, or telemetry endpoint, so NetBoost does not claim it is always the active match server.

Traceroute never starts automatically:

1. Open **Route Analyzer**.
2. Review or enter the target IP.
3. Click **Trace Route**.

Displayed hop deltas and timeouts are diagnostic clues. Routers can filter or deprioritize traceroute probes, so one highlighted hop does not prove the location of a fault.

---

## Game Mode and Profiles

The built-in VALORANT Stable Ping, CS2 Stable Ping, and Gaming profiles are monitoring-focused. For VALORANT and CS2, the automatic stable-ping plan applies no Wi-Fi, TCP, DNS, service, FPS, or DSCP changes.

Stable Ping Guard starts from supported-game detection when its Settings option is enabled. The Dashboard Game Mode toggle is not required for Guard.

Do not enable **Auto-enable Game Mode on game detect** expecting lower ping. It does not turn Guard into an optimizer and does not make ISP or server routes faster.

---

## Manual Tools

These areas are outside Stable Ping Guard:

| Area | Possible system effect |
|------|------------------------|
| **Wi-Fi** | Writes driver properties and may require an adapter restart or brief disconnect |
| **Optimizer** | Can change TCP, DNS, services, and system settings |
| **FPS Boost** | Can change power, affinity, timer, Windows, or GPU settings |
| **Bandwidth** | Can change process priority or suspend a selected process |

Use manual tools only when you understand the specific change. Test one change at a time, outside a competitive match, and keep a restore path. Results are hardware- and network-dependent; no manual toggle guarantees more stable ping.

---

## What Guard Cannot Fix

Stable Ping Guard cannot:

- Shorten physical distance to a game server
- Change ISP peering or upstream routing
- Repair a congested or faulty router, modem, access point, or ISP link
- Force a server to answer ICMP
- Guarantee that game traffic follows the same behavior as ping probes
- Stabilize a connection merely by remaining open

Its job is narrower: learn what is normal for the current session, record meaningful changes, and avoid risky automatic fixes.

---

## Tray Colors

| Color | Meaning |
|-------|---------|
| Grey | Idle or no game detected |
| Yellow | Game detected while Game Mode is off |
| Green | Game Mode is active |

Green means Game Mode state, not proof that ping was optimized or improved.
