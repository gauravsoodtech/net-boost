# NetBoost Stable Gaming Supplement

> [!WARNING]
> **netboost-stable-gaming-settings.pdf is legacy and outdated.** It still describes the old automatic Wi-Fi and service-tweak bundle. Do not follow those instructions. The PDF must be regenerated from this Markdown before it is treated as current.

This supplement covers the current safe path for VALORANT and CS2: Stable Ping Guard.

## Safe Default

Stable Ping Guard is enabled by default and is read-only. When NetBoost detects VALORANT or CS2, Guard:

- Learns a relative latency baseline for the current session and ping endpoint.
- Reports transitions into and out of repeated spike, probe-loss, and endpoint-unavailable states.
- Resets its baseline when the monitored endpoint changes.
- Clears session state when the game exits.
- Makes no Wi-Fi, DNS, TCP, registry, service, driver, QoS, process, or power-plan changes.

Game Mode is not required for Guard. Leave Game Mode off when you want monitoring only.

## Quick Use

1. Open NetBoost.
2. In **Settings**, leave **Stable Ping Guard - detect relative spikes/loss (no system changes)** enabled.
3. Launch VALORANT or CS2.
4. Wait while the Dashboard shows **Learning baseline**.
5. Play normally and review state transitions in the Dashboard and Monitor tab.
6. Run **Trace Route** manually only when you want route clues.
7. Exit the game to end the Guard session and discard its baseline.

No profile apply, optimizer apply, or Game Mode auto-apply is needed.

## Interpret Guard Carefully

| State | Meaning |
|-------|---------|
| **Learning baseline** | Guard needs more successful replies before comparing recent samples |
| **Stable** | Recent ping probes remain within the learned session pattern |
| **Degraded** | A relative spike burst or probe-loss burst became active |
| **Endpoint unavailable** | The monitored address stopped answering repeated ICMP probes |

Events are transition-only: they appear when a condition starts, changes type, or clears. Guard does not repeat the same event for every sample.

Endpoint unavailable does not prove that game traffic was lost. Some game or network endpoints filter or deprioritize ICMP. A discovered endpoint is also only a candidate; it may be a match, control, authentication, or telemetry address.

## Local Troubleshooting

Use Guard data to narrow the next check, not to assume a cause:

- Compare the router or gateway, a stable public endpoint, and the game endpoint candidate.
- If local and public probes both vary, check Wi-Fi signal, band, interference, router load, and other devices using the connection.
- If only the game candidate varies, the route or remote endpoint may be involved.
- If an endpoint does not answer ping, confirm in-game behavior before calling it packet loss.
- Try a wired connection as a comparison when possible.
- Pause large downloads or uploads in their own apps; do not stop Windows services merely because one ping window looked bad.

Traceroute stays manual. Hop timeouts and latency deltas are clues, not proof that a displayed router caused the problem.

## Manual Tools

Wi-Fi, Optimizer, FPS Boost, and Bandwidth controls are outside Stable Ping Guard. They can change Windows or interrupt connectivity.

If you deliberately test a manual setting:

1. Do it outside a competitive match.
2. Change one setting only.
3. Record the before state.
4. Measure long enough to compare similar conditions.
5. Restore it if results are neutral or worse.

Do not apply an automatic Wi-Fi bundle, stop Windows Update or BITS, switch DNS, or change TCP settings as a generic response to Guard events. Guard does not recommend those actions.

## Limits

NetBoost cannot shorten physical distance, change ISP peering, repair router congestion, control a game server, or guarantee that ICMP behaves like game traffic. Running Guard does not itself lower or stabilize ping.

Current goal: make unusual session changes visible without risking the PC.
