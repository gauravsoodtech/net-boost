"""Focused wiring tests for MainWindow's read-only Stable Ping Guard.

These tests construct ``MainWindow`` without running its Qt initializer and
replace every system-facing collaborator with an in-memory dummy.  No ping,
process scan, optimizer, registry, service, or adapter operation is performed.
"""

from collections import deque
from unittest.mock import MagicMock, patch

import pytest

from core.stable_ping_guard import GuardConfig, GuardState, StablePingGuard
from ui.main_window import MainWindow


class _PingMonitor:
    def __init__(self, host="1.1.1.1"):
        self.host = host
        self.host_changes = []
        self.interval_changes = []

    def set_host(self, host):
        self.host = host
        self.host_changes.append(host)

    def set_interval(self, interval_ms):
        self.interval_changes.append(interval_ms)


class _Dashboard:
    def __init__(self):
        self.guard_updates = []
        self.detected_game = None
        self.game_mode = None
        self.ping_host = None
        self.ping_stats = []

    def set_stable_ping_guard(self, state, detail=""):
        self.guard_updates.append((state, detail))

    def set_game_detected(self, game):
        self.detected_game = game

    def set_game_mode(self, enabled):
        self.game_mode = enabled

    def set_ping_host(self, host):
        self.ping_host = host

    def update_ping_stats(self, ping, jitter, loss):
        self.ping_stats.append((ping, jitter, loss))


class _MonitorTab:
    def __init__(self):
        self.host = "1.1.1.1"
        self.readings = []
        self.alerts = []
        self.recommendations = None

    def set_host(self, host):
        self.host = host

    def add_reading(self, host, latency_ms, timed_out):
        self.readings.append((host, latency_ms, timed_out))

    def add_health_alert(self, message, culprit_key=""):
        self.alerts.append((message, culprit_key))

    def set_recommendations(self, recommendations):
        self.recommendations = list(recommendations)


class _RouteTab:
    def __init__(self):
        self.detected = None
        self.exit_count = 0

    def on_game_detected(self, exe_name, pid):
        self.detected = (exe_name, pid)

    def on_game_exited(self):
        self.detected = None
        self.exit_count += 1


class _Toast:
    def __init__(self):
        self.messages = []

    def show_message(self, message, level, duration_ms=None):
        self.messages.append((message, level, duration_ms))


class _Recommendations:
    def __init__(self):
        self.clear_count = 0

    def clear(self):
        self.clear_count += 1


def _window(*, guard=None):
    window = MainWindow.__new__(MainWindow)
    window._stable_ping_guard = guard or StablePingGuard()
    window._stable_ping_guard_enabled = True

    window.ping_monitor = _PingMonitor()
    window.process_watcher = None
    window.tab_dashboard = _Dashboard()
    window.tab_monitor = _MonitorTab()
    window.tab_route = _RouteTab()
    window.tray = None
    window._toast = _Toast()
    window._recommendations = _Recommendations()

    window._current_game = None
    window._current_game_pid = 0
    window._deferred_stable_game = None
    window._game_mode_active = False
    window._game_mode_applied = False
    window._game_mode_dscp_policy = None
    window._unresolved_restore_state = False
    window._auto_game_mode = False
    window._ping_host_before_game = "1.1.1.1"

    window._ping_history = deque(maxlen=120)
    window._loss_count = 0
    window._total_count = 0
    window._consecutive_jitter_spikes = 0

    window._pcore_reapply_timer = MagicMock()
    window._pcore_reapply_remaining = 0
    window._pcore_reapply_pid = 0
    window._adaptive_engine = MagicMock()
    window._check_connectivity_health = MagicMock()
    window._set_status = MagicMock()

    # Safety sentinels: Guard wiring must never reach mutation paths.
    window._apply_wifi = MagicMock()
    window._apply_fps = MagicMock()
    window._apply_optimizer = MagicMock()
    window._maybe_restart_wifi_adapter = MagicMock()
    return window


def _assert_no_mutation_calls(window):
    window._apply_wifi.assert_not_called()
    window._apply_fps.assert_not_called()
    window._apply_optimizer.assert_not_called()
    window._maybe_restart_wifi_adapter.assert_not_called()


@pytest.mark.parametrize(
    ("exe_name", "canonical"),
    [
        ("VALORANT-Win64-Shipping.exe", "valorant-win64-shipping.exe"),
        ("cs2.exe", "cs2.exe"),
    ],
)
def test_supported_game_launch_starts_read_only_guard(exe_name, canonical):
    window = _window()

    # Prevent the best-effort PID lookup from inspecting the live process list.
    with patch("psutil.process_iter", return_value=[]):
        MainWindow.on_game_launched(window, exe_name)

    snapshot = window._stable_ping_guard.snapshot()
    assert snapshot.state is GuardState.WARMING
    assert snapshot.game == canonical
    assert snapshot.host == "1.1.1.1"
    assert window.tab_route.detected == (exe_name, 0)
    _assert_no_mutation_calls(window)


def test_unsupported_game_launch_leaves_guard_inactive():
    window = _window()

    with patch("psutil.process_iter", return_value=[]):
        MainWindow.on_game_launched(window, "r5apex.exe")

    assert window._stable_ping_guard.is_active is False
    assert window._stable_ping_guard.snapshot().state is GuardState.IDLE
    assert window.tab_dashboard.guard_updates[-1][0] == "idle"
    _assert_no_mutation_calls(window)


def test_host_switch_resets_guard_and_stale_sample_is_rejected():
    window = _window()
    assert MainWindow._start_stable_ping_guard(
        window, "VALORANT-Win64-Shipping.exe"
    )
    window._stable_ping_guard.observe("1.1.1.1", 18.0, False)
    window._ping_history.extend([18.0, 19.0])
    window._loss_count = 1
    window._total_count = 3

    MainWindow._reset_ping_stats_for_host_switch(window, "203.0.113.25")

    reset = window._stable_ping_guard.snapshot()
    assert reset.host == "203.0.113.25"
    assert reset.sample_count == 0
    assert reset.state is GuardState.WARMING
    assert list(window._ping_history) == []
    assert window._loss_count == 0
    assert window._total_count == 0
    assert window.tab_monitor.host == "203.0.113.25"

    # An in-flight signal from the old target must not enter the new baseline.
    assert MainWindow._observe_stable_ping_guard(
        window, "1.1.1.1", 999.0, False
    )
    assert window._stable_ping_guard.snapshot().sample_count == 0
    assert window.tab_monitor.alerts == []

    MainWindow._observe_stable_ping_guard(
        window, "203.0.113.25", 42.0, False
    )
    assert window._stable_ping_guard.snapshot().sample_count == 1


def test_late_old_host_signal_does_not_touch_dashboard_or_guard_counters():
    window = _window()
    MainWindow._start_stable_ping_guard(window, "cs2.exe")
    window.ping_monitor.set_host("203.0.113.25")
    MainWindow._reset_ping_stats_for_host_switch(window, "203.0.113.25")

    MainWindow.on_ping_reading(window, "1.1.1.1", 999.0, False)

    assert window._total_count == 0
    assert list(window._ping_history) == []
    assert window.tab_dashboard.ping_stats == []
    assert window.tab_monitor.readings == []
    assert window._stable_ping_guard.snapshot().sample_count == 0


def test_active_stable_guard_bypasses_legacy_health_and_adaptive_engine():
    window = _window()
    MainWindow._start_stable_ping_guard(window, "cs2.exe")

    MainWindow.on_ping_reading(window, "1.1.1.1", 21.0, False)

    window._check_connectivity_health.assert_not_called()
    window._adaptive_engine.on_reading.assert_not_called()
    assert window.tab_monitor.readings == [("1.1.1.1", 21.0, False)]
    _assert_no_mutation_calls(window)


def test_inactive_guard_keeps_legacy_health_and_adaptive_flow():
    window = _window()

    MainWindow.on_ping_reading(window, "1.1.1.1", 21.0, False)

    window._check_connectivity_health.assert_called_once()
    window._adaptive_engine.on_reading.assert_called_once_with(
        "1.1.1.1", 21.0, False
    )


def test_disabled_guard_never_reenables_legacy_advice_for_supported_game():
    window = _window()
    window._current_game = "cs2.exe"
    window._stable_ping_guard_enabled = False

    MainWindow.on_ping_reading(window, "1.1.1.1", 80.0, False)

    window._check_connectivity_health.assert_not_called()
    window._adaptive_engine.on_reading.assert_not_called()
    _assert_no_mutation_calls(window)


def test_spike_transition_alerts_once_while_condition_remains_active():
    guard = StablePingGuard(
        GuardConfig(
            baseline_samples=4,
            warmup_successes=3,
            recent_samples=3,
            loss_min_samples=3,
            spike_window=2,
            spike_count=2,
            spike_ratio=1.1,
            spike_delta_ms=1.0,
            spike_mad_factor=0.0,
            loss_floor_pct=100.0,
            loss_delta_pct=100.0,
            unavailable_samples=3,
            recovery_clean_samples=2,
        )
    )
    window = _window(guard=guard)
    MainWindow._start_stable_ping_guard(window, "cs2.exe")

    for latency in (10.0, 10.0, 10.0, 50.0, 50.0, 60.0):
        MainWindow._observe_stable_ping_guard(
            window, "1.1.1.1", latency, False
        )

    assert guard.snapshot().state is GuardState.DEGRADED
    assert len(window.tab_monitor.alerts) == 1
    assert len(window._toast.messages) == 1
    message, level, duration_ms = window._toast.messages[0]
    assert "No settings changed" in message
    assert level == "warning"
    assert duration_ms == 6000
    _assert_no_mutation_calls(window)


def test_game_exit_stops_guard_and_clears_session_state():
    window = _window()
    with patch("psutil.process_iter", return_value=[]):
        MainWindow.on_game_launched(window, "cs2.exe")
    window._stable_ping_guard.observe("1.1.1.1", 20.0, False)

    MainWindow.on_game_exited(window, "cs2.exe")

    snapshot = window._stable_ping_guard.snapshot()
    assert snapshot.state is GuardState.IDLE
    assert snapshot.game is None
    assert snapshot.host is None
    assert snapshot.sample_count == 0
    assert window.tab_dashboard.guard_updates[-1][0] == "idle"
    assert window.tab_dashboard.detected_game is None
    assert window.tab_route.exit_count == 1
    assert window._pcore_reapply_timer.stop.call_count == 1
    _assert_no_mutation_calls(window)


def test_unrelated_game_exit_cannot_stop_active_stable_guard():
    window = _window()
    with patch("psutil.process_iter", return_value=[]):
        MainWindow.on_game_launched(window, "cs2.exe")

    MainWindow.on_game_exited(window, "r5apex.exe")

    assert window._current_game == "cs2.exe"
    assert window._stable_ping_guard.is_active is True
    assert window._pcore_reapply_timer.stop.call_count == 0
    _assert_no_mutation_calls(window)


def test_stable_game_exit_never_enters_generic_mutation_teardown():
    window = _window()
    with patch("psutil.process_iter", return_value=[]):
        MainWindow.on_game_launched(window, "cs2.exe")
    window._game_mode_active = True
    window._deactivate_game_mode = MagicMock()

    MainWindow.on_game_exited(window, "cs2.exe")

    window._deactivate_game_mode.assert_not_called()
    _assert_no_mutation_calls(window)


def test_stable_guard_waits_for_inherited_game_mode_state_to_restore():
    window = _window()
    window._current_game = "r5apex.exe"
    window._game_mode_active = True
    window._game_mode_applied = True
    window._deactivate_game_mode = MagicMock(
        side_effect=lambda: setattr(window, "_game_mode_applied", False)
    )
    window._activate_game_mode = MagicMock()

    MainWindow.on_game_launched(window, "cs2.exe")

    assert window._current_game == "r5apex.exe"
    assert window._stable_ping_guard.is_active is False
    assert window._deferred_stable_game == "cs2.exe"

    with patch("psutil.process_iter", return_value=[]):
        MainWindow.on_game_exited(window, "r5apex.exe")

    window._deactivate_game_mode.assert_called_once()
    assert window._current_game == "cs2.exe"
    assert window._stable_ping_guard.is_active is True
    window._activate_game_mode.assert_called_once_with("cs2.exe")
    _assert_no_mutation_calls(window)


def test_failed_prior_restore_keeps_guard_deferred_and_honest():
    window = _window()
    window._current_game = "r5apex.exe"
    window._game_mode_active = True
    window._game_mode_applied = True
    window._deferred_stable_game = "cs2.exe"
    window._deactivate_game_mode = MagicMock()

    MainWindow.on_game_exited(window, "r5apex.exe")

    assert window._current_game is None
    assert window._stable_ping_guard.is_active is False
    assert window._deferred_stable_game == "cs2.exe"
    assert "could not be fully restored" in window._toast.messages[-1][0]
    _assert_no_mutation_calls(window)


def test_later_stable_launch_stays_blocked_after_failed_restore():
    window = _window()
    window._unresolved_restore_state = True

    MainWindow.on_game_launched(window, "cs2.exe")

    assert window._current_game is None
    assert window._stable_ping_guard.is_active is False
    assert window._deferred_stable_game == "cs2.exe"
    assert "not confirmed restored" in window._toast.messages[-1][0]
    _assert_no_mutation_calls(window)


def test_prior_game_exit_retries_unresolved_cleanup_even_when_mode_is_off():
    window = _window()
    window._current_game = "r5apex.exe"
    window._game_mode_active = False
    window._unresolved_restore_state = True
    window._deferred_stable_game = "cs2.exe"

    def restore():
        window._unresolved_restore_state = False
        return True

    window._deactivate_game_mode = MagicMock(side_effect=restore)
    with patch("psutil.process_iter", return_value=[]):
        MainWindow.on_game_exited(window, "r5apex.exe")

    window._deactivate_game_mode.assert_called_once()
    assert window._current_game == "cs2.exe"
    assert window._stable_ping_guard.is_active is True


def test_direct_guard_start_refuses_unresolved_restore_state():
    window = _window()
    window._unresolved_restore_state = True

    started = MainWindow._start_stable_ping_guard(window, "cs2.exe")

    assert started is False
    assert window._stable_ping_guard.is_active is False
    assert window.tab_dashboard.guard_updates[-1] == (
        "idle",
        "waiting for earlier settings to restore",
    )


def test_exiting_one_supported_game_resumes_guard_for_other_running_game():
    window = _window()
    window.process_watcher = MagicMock()
    window.process_watcher.get_running_games.return_value = [
        "cs2.exe",
        "valorant-win64-shipping.exe",
    ]
    with patch("psutil.process_iter", return_value=[]):
        MainWindow.on_game_launched(window, "cs2.exe")
        MainWindow.on_game_launched(window, "valorant-win64-shipping.exe")
        MainWindow.on_game_exited(window, "valorant-win64-shipping.exe")

    assert window._current_game == "cs2.exe"
    assert window._stable_ping_guard.is_active is True
    assert window._stable_ping_guard.snapshot().game == "cs2.exe"
    _assert_no_mutation_calls(window)


def test_settings_disable_stops_active_guard_and_clears_advice():
    window = _window()
    window._current_game = "cs2.exe"
    MainWindow._start_stable_ping_guard(window, window._current_game)

    MainWindow._on_settings_changed(
        window,
        {
            "adaptive_mode": False,
            "auto_game_mode": False,
            "ping_interval_ms": 750,
            "proc_poll_interval_ms": 1500,
        },
    )

    assert window._stable_ping_guard_enabled is False
    assert window._stable_ping_guard.is_active is False
    assert window._adaptive_engine.enabled is False
    assert window._recommendations.clear_count == 1
    assert window.tab_monitor.recommendations == []
    assert window.tab_dashboard.guard_updates[-1] == (
        "idle",
        "disabled in Settings",
    )
    assert window.ping_monitor.interval_changes == [750]
    _assert_no_mutation_calls(window)
