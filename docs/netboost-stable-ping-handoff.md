# NetBoost Stable Ping Guard — Work Handoff

Updated: 2026-07-14

Status: implementation is present but **not ready to call finished yet**. Stop point was requested by the user. Do not launch NetBoost or run live integration/system tests without fresh permission.

## User goal

Help VALORANT and CS2 sessions identify unstable ping/spikes without risky automatic Windows, DNS, NIC, service, power, or QoS changes. The user explicitly said not to ruin the PC.

Important truth: this feature detects and classifies instability; it cannot directly lower ISP/server-route ping. Real improvements still come from Ethernet, router SQM, stopping uploads/downloads, strong 5 GHz/6 GHz signal, and choosing the correct game region.

## Work completed

- Added `core/stable_ping_guard.py`:
  - VALORANT and CS2 only.
  - Read-only per-session monitor.
  - 20 successful-reply warmup.
  - Median/MAD baseline and relative spike threshold.
  - Time-bounded spike/loss windows and long-gap reset.
  - Detects latency bursts, probe-loss bursts, unavailable endpoint, and recovery.
  - Host changes reset learning; stale-host samples are rejected.
  - ICMP timeout is explicitly not treated as proof of game packet loss.
- Wired Guard into Dashboard, Monitor, Settings, ProcessWatcher, and MainWindow.
- Guard starts from game detection; Game Mode is not required.
- VALORANT/CS2 Game Mode plans are monitoring-only: no Wi-Fi, FPS, TCP, DNS, service, system-tweak, or DSCP auto-apply.
- Removed legacy adaptive DNS/NIC/service rule registration from the active path.
- Route discovery now labels an IP as a candidate endpoint and no longer auto-starts traceroute.
- Added safe multi-game lifecycle handling, stale-reading rejection, and already-running-game detection.
- Updated `README.md`, `HOW_TO_USE.md`, and `docs/netboost-stable-gaming-settings.md` with honest limits and safe usage.
- Isolated DNS and StateGuard tests from the host PC; StateGuard tests now use pytest temp folders instead of real `%APPDATA%`.

## Restoration safety work

A final review found that old Game Mode cleanup swallowed failures and cleared recovery evidence. Changes now present:

- `RestoreFailure` and `RestoreReport` in `core/state_guard.py`.
- `restore_all()` continues best-effort work but clears `state.json` only after every step confirms success.
- Failed DNS/TCP/Wi-Fi/NVIDIA/FPS/MSI/NDU/throttling/service/process/QoS cleanup retains the complete journal for retry.
- Missing PID or missing DSCP key is treated as already resolved; access denial is a failure.
- Failed Wi-Fi adapter restart retains the journal.
- Restore APIs now return confirmation booleans instead of silently claiming success.
- DSCP deletion returns `False` on registry errors; MainWindow retains the policy handle.
- DSCP is not applied if its recovery journal cannot be written first.
- MainWindow blocks Stable Ping Guard while prior/persisted cleanup is unresolved and shows an honest warning.
- Prior game exit retries unresolved cleanup even if Game Mode was already switched off.
- The latest small hardening change made service restoration idempotent/verified and made FPS affinity/SysMain cleanup expose failure.

## Verification at stop point

- Before the final service/FPS hardening patch: full suite passed — **461 tests**, **72.40%** total coverage, Guard **96%** coverage.
- After that final patch: focused service/StateGuard/FPS tests passed — **69 tests**.
- Earlier focused restoration/Guard safety suite passed — **74 tests**.
- Python syntax checks passed before the last small hardening patch.
- Real `%APPDATA%\NetBoost\state.json` was checked after test isolation work: no leftover file.
- No NetBoost app launch, live integration check, registry edit, DNS change, service change, adapter restart, power-plan change, or game launch was performed during implementation/testing.
- Nothing was staged or committed.

## Exact next steps

1. Run syntax checks on all edited Python files.
2. Run the complete `pytest -q` suite again after the latest service/FPS hardening.
3. Finish an independent safety review of:
   - `core/state_guard.py`
   - `core/background_killer.py`
   - `core/bandwidth_manager.py`
   - low-level restore boolean contracts
   - `MainWindow._deactivate_game_mode()` and unresolved-state blocking
4. Fix any medium/high finding, then rerun focused tests and the full suite.
5. Run `git diff --check` and inspect `git status`; do not stage/commit unless asked.
6. Decide what to do with `docs/netboost-stable-gaming-settings.pdf`. It is legacy/outdated; the Markdown file warns not to follow it. Prefer regenerate or remove only with user approval.
7. Only after code review is clean, offer a user test plan:
   - Stable Ping Guard ON.
   - Game Mode OFF.
   - Launch VALORANT/CS2 and allow roughly 10 seconds for baseline learning.
   - Compare Guard transitions with in-game network graphs.
   - Treat “endpoint unavailable” as inconclusive if the game itself remains stable.

## Files added

- `core/stable_ping_guard.py`
- `tests/test_stable_ping_guard.py`
- `tests/test_main_window_stable_ping_guard.py`
- `tests/test_process_watcher.py`
- `tests/test_tab_route_guard_safety.py`
- `tests/test_bandwidth_manager_restore.py`

## Do not forget

- Do not promise lower ping. Guard is measurement and diagnosis, not magic routing or bandwidth control.
- Do not re-enable automatic DNS, NIC, service, power, or DSCP changes for VALORANT/CS2.
- Do not clear a recovery journal or UI recovery handle after an unconfirmed restore.
- Do not run `tests/integration_check.py` or launch the app without asking, because those paths may touch real Windows state.
- Preserve unrelated user changes in the worktree.
