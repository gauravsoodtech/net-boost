"""
NetBoost Main Window
QMainWindow with QTabWidget, wires all signals between core and UI
"""
import logging
import os
from collections import deque

from PyQt5.QtWidgets import (
    QMainWindow, QTabWidget, QWidget, QVBoxLayout,
    QStatusBar, QLabel, QMessageBox, QApplication, QGraphicsOpacityEffect
)
from PyQt5.QtCore import Qt, QTimer, QThreadPool, QRunnable, QObject, pyqtSignal, pyqtSlot, QPropertyAnimation
from PyQt5.QtGui import QCloseEvent

logger = logging.getLogger(__name__)


# ── Worker helpers (QRunnable cannot define pyqtSignal; use a QObject shim) ──

class _LatencyWorkerSignals(QObject):
    finished = pyqtSignal(float)
    error    = pyqtSignal()

class _LatencyWorker(QRunnable):
    def __init__(self, signals, host="1.1.1.1"):
        super().__init__()
        self.signals = signals
        self.host = host
        self.setAutoDelete(True)
    def run(self):
        try:
            from core.wifi_optimizer import test_latency
            ms = test_latency(self.host)
            if ms < 0:
                self.signals.error.emit()
            else:
                self.signals.finished.emit(ms)
        except Exception:
            self.signals.error.emit()

class _RamWorkerSignals(QObject):
    freed    = pyqtSignal(int)   # freed_mb after optimize()
    free_ram = pyqtSignal(int)   # current available RAM in MB

class _RamPollWorker(QRunnable):
    def __init__(self, signals):
        super().__init__()
        self.signals = signals
        self.setAutoDelete(True)
    def run(self):
        try:
            from core.ram_optimizer import RamOptimizer
            self.signals.free_ram.emit(RamOptimizer().get_free_ram_mb())
        except Exception:
            pass

class _RamOptimizeWorker(QRunnable):
    def __init__(self, signals):
        super().__init__()
        self.signals = signals
        self.setAutoDelete(True)
    def run(self):
        try:
            from core.ram_optimizer import RamOptimizer
            result = RamOptimizer().optimize()
            self.signals.freed.emit(result.get("freed_mb", 0))
        except Exception:
            self.signals.freed.emit(0)

class _GpuTempWorkerSignals(QObject):
    temp = pyqtSignal(int)   # GPU temp in Celsius; -1 on failure

class _GpuTempPollWorker(QRunnable):
    def __init__(self, signals):
        super().__init__()
        self.signals = signals
        self.setAutoDelete(True)
    def run(self):
        try:
            import subprocess
            result = subprocess.run(
                ["nvidia-smi", "--query-gpu=temperature.gpu",
                 "--format=csv,noheader,nounits"],
                capture_output=True, text=True, timeout=3,
            )
            self.signals.temp.emit(int(result.stdout.strip()))
        except Exception:
            self.signals.temp.emit(-1)

class _WifiRestartWorkerSignals(QObject):
    finished = pyqtSignal(bool, str)   # (ok, error) from restart_adapter()

class _WifiRestartWorker(QRunnable):
    """Power-cycle the Wi-Fi adapter off the Qt main thread (blocks ~5-10 s)."""
    def __init__(self, signals, driver_desc=None):
        super().__init__()
        self.signals = signals
        self.driver_desc = driver_desc
        self.setAutoDelete(True)
    def run(self):
        try:
            from core.wifi_optimizer import restart_adapter
            res = restart_adapter(self.driver_desc)
            self.signals.finished.emit(bool(res.get("ok")), str(res.get("error", "")))
        except Exception as exc:
            self.signals.finished.emit(False, str(exc))


class MainWindow(QMainWindow):
    def __init__(self, state_guard=None, profile_manager=None, parent=None):
        super().__init__(parent)
        self.state_guard = state_guard
        self.profile_manager = profile_manager
        self.ping_monitor = None   # set by main.py after creation
        self.process_watcher = None

        # Rolling stats
        self._ping_history = deque(maxlen=120)
        self._loss_count = 0
        self._total_count = 0
        self._current_game = None
        self._current_game_pid: int = 0
        self._deferred_stable_game: str | None = None
        self._game_mode_active = False
        self._game_mode_applied = False   # True only if Game Mode itself applied changes
        self._game_mode_pending = False   # latest value for debounce
        self._game_mode_dscp_policy: str | None = None   # active CS2-class DSCP policy name
        self._pre_game_mode_settings = None   # tab toggle snapshot, restored on deactivate
        self._unresolved_restore_state = False
        if self.state_guard:
            try:
                persisted = self.state_guard.get_state()
                if isinstance(persisted, dict):
                    self._unresolved_restore_state = bool(
                        persisted.get("backup_history")
                    )
            except Exception as exc:
                self._unresolved_restore_state = True
                logger.warning("Could not inspect pending restore state: %s", exc)
        self._auto_game_mode = False      # mirrors tab_settings auto_game_mode checkbox
        self.tray = None                  # set by main.py after TrayIcon is created

        # Read-only, per-session latency guard for VALORANT and CS2.
        # This object has no system mutation dependencies.
        from core.stable_ping_guard import StablePingGuard
        self._stable_ping_guard = StablePingGuard()
        self._stable_ping_guard_enabled = True

        # Worker signal objects (created once, reused for all pool tasks)
        self._latency_signals = _LatencyWorkerSignals()
        self._latency_signals.finished.connect(self._on_latency_result)
        self._latency_signals.error.connect(self._on_latency_error)

        self._ram_signals = _RamWorkerSignals()
        self._ram_signals.free_ram.connect(self._on_ram_poll_reading)
        self._ram_signals.freed.connect(self._on_ram_optimize_done)

        self._wifi_restart_signals = _WifiRestartWorkerSignals()
        self._wifi_restart_signals.finished.connect(self._on_wifi_restart_done)

        # Optimizer instances (lazy-created when needed)
        self._wifi_optimizer = None
        self._nvidia_optimizer = None
        self._fps_booster = None
        self._ram_optimizer = None
        self._dns_switcher = None
        self._network_optimizer = None
        self._background_killer = None
        self._bandwidth_manager = None

        self._setup_ui()
        self._connect_signals()
        self._check_battery()
        self._init_toast()

        # Battery check timer
        self._battery_timer = QTimer(self)
        self._battery_timer.timeout.connect(self._check_battery)
        self._battery_timer.start(30000)  # every 30s

        # Debounce timer for Game Mode toggle — collapses rapid clicks into one action
        self._game_mode_debounce = QTimer(self)
        self._game_mode_debounce.setSingleShot(True)
        self._game_mode_debounce.setInterval(300)
        self._game_mode_debounce.timeout.connect(self._apply_game_mode_toggle)

        # Free-RAM poll timer — refreshes dashboard badge every 5 seconds
        self._ram_poll_timer = QTimer(self)
        self._ram_poll_timer.setInterval(5000)
        self._ram_poll_timer.timeout.connect(self._poll_free_ram)
        self._ram_poll_timer.start()
        QTimer.singleShot(500, self._poll_free_ram)   # populate immediately on startup

        # Applied-settings tracking for health diagnostics
        self._applied_settings: dict[str, dict] = {}
        from core.adaptive_advisor import RecommendationQueue
        self._recommendations = RecommendationQueue()

        # Health alert cooldown (60s between repeat alerts for the same condition)
        self._health_alert_cooldown = False
        self._health_alert_timer = QTimer(self)
        self._health_alert_timer.setSingleShot(True)
        self._health_alert_timer.setInterval(60_000)
        self._health_alert_timer.timeout.connect(
            lambda: setattr(self, "_health_alert_cooldown", False)
        )

        # GPU temperature polling (5s; only while nvidia settings are applied)
        self._gpu_temp_timer = QTimer(self)
        self._gpu_temp_timer.setInterval(5000)
        self._gpu_temp_signals = _GpuTempWorkerSignals()
        self._gpu_temp_signals.temp.connect(self._on_gpu_temp)
        self._gpu_temp_timer.timeout.connect(self._poll_gpu_temp)
        self._gpu_throttle_alerted = False

        # P-core affinity re-apply window — Source 2 (CS2) and many UE titles
        # reclaim all logical processors during their own startup *after*
        # NetBoost has already pinned the process. Re-pin at 5/10/15/20s
        # post-apply to outlast that init phase.
        self._pcore_reapply_timer = QTimer(self)
        self._pcore_reapply_timer.setInterval(5000)
        self._pcore_reapply_timer.timeout.connect(self._on_pcore_reapply_tick)
        self._pcore_reapply_remaining: int = 0
        self._pcore_reapply_pid: int = 0

        # Ping host tracking — restored when game exits
        self._ping_host_before_game: str = "1.1.1.1"
        # Consecutive jitter spike counter for proactive health alerts
        self._consecutive_jitter_spikes: int = 0

        # Adaptive Advisor recommends fixes based on network conditions
        self._init_adaptive_engine()

    # ------------------------------------------------------------------ Adaptive engine

    def _init_adaptive_engine(self):
        from core.adaptive_engine import AdaptiveEngine
        self._adaptive_engine = AdaptiveEngine()
        # Legacy DNS/NIC/service rules are intentionally not registered. Their
        # fixed thresholds could misdiagnose a healthy distant game server and
        # suggest unrelated system changes. Stable Ping Guard is metric-only.

    def _get_dns_switcher(self):
        from core.dns_switcher import DnsSwitcher
        if self._dns_switcher is None:
            self._dns_switcher = DnsSwitcher()
        return self._dns_switcher

    def _get_wifi_optimizer(self):
        from core.wifi_optimizer import WifiOptimizer
        if self._wifi_optimizer is None:
            self._wifi_optimizer = WifiOptimizer()
        return self._wifi_optimizer

    def _get_background_killer(self):
        from core.background_killer import BackgroundKiller
        if self._background_killer is None:
            self._background_killer = BackgroundKiller()
        return self._background_killer

    def _on_adaptive_recommendation(self, recommendation):
        """Callback from AdaptiveEngine when a rule creates a recommendation."""
        if not self._recommendations.add(recommendation):
            return
        item = recommendation.to_dict()
        logger.info(
            "Adaptive Advisor recommendation queued: %s target=%s patch=%s",
            item["title"],
            item["target"],
            item["settings_patch"],
        )
        self.tab_monitor.set_recommendations(self._recommendations.list())
        self._toast.show_message(f"Advisor: {item['title']}", "warning", duration_ms=6000)

    # ------------------------------------------------------------------ UI setup

    def _setup_ui(self):
        self.setWindowTitle("NetBoost — Gaming Network Optimizer")
        self.setMinimumSize(900, 650)
        self.resize(1050, 720)

        # Central widget
        central = QWidget()
        self.setCentralWidget(central)
        layout = QVBoxLayout(central)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        # Tab widget
        self.tabs = QTabWidget()
        self.tabs.setTabPosition(QTabWidget.North)
        layout.addWidget(self.tabs)

        # V2 Premium Additions: Smooth Alpha Fade on Tab Change
        self._tab_opacity = QGraphicsOpacityEffect(self.tabs)
        self.tabs.setGraphicsEffect(self._tab_opacity)
        self._tab_anim = QPropertyAnimation(self._tab_opacity, b"opacity", self)
        self._tab_anim.setDuration(150)
        self._tab_anim.setStartValue(0.5)
        self._tab_anim.setEndValue(1.0)
        self.tabs.currentChanged.connect(lambda idx: self._tab_anim.start())

        self._init_tabs()

        # Status bar
        self.status_bar = QStatusBar()
        self.setStatusBar(self.status_bar)
        self._status_label = QLabel("Ready")
        self.status_bar.addWidget(self._status_label)

        self._version_label = QLabel("NetBoost v2.1.0")
        self._version_label.setObjectName("dimLabel")
        self.status_bar.addPermanentWidget(self._version_label)

    def _init_tabs(self):
        """Lazily import and create all tab widgets."""
        from ui.tab_dashboard import TabDashboard
        from ui.tab_monitor import TabMonitor
        from ui.tab_wifi import TabWifi
        from ui.tab_fps import TabFps
        from ui.tab_optimizer import TabOptimizer
        from ui.tab_bandwidth import TabBandwidth
        from ui.tab_profiles import TabProfiles
        from ui.tab_settings import TabSettings

        self.tab_dashboard = TabDashboard()
        self.tab_monitor = TabMonitor()
        self.tab_wifi = TabWifi()
        self.tab_fps = TabFps()
        self.tab_optimizer = TabOptimizer()
        self.tab_bandwidth = TabBandwidth()
        self.tab_profiles = TabProfiles()
        self.tab_settings = TabSettings()

        from ui.tab_route import TabRoute
        self.tab_route = TabRoute()

        self.tabs.addTab(self.tab_dashboard, "Dashboard")
        self.tabs.addTab(self.tab_monitor, "Monitor")
        self.tabs.addTab(self.tab_wifi, "Wi-Fi")
        self.tabs.addTab(self.tab_fps, "FPS Boost")
        self.tabs.addTab(self.tab_optimizer, "Optimizer")
        self.tabs.addTab(self.tab_bandwidth, "Bandwidth")
        self.tabs.addTab(self.tab_profiles, "Profiles")
        self.tabs.addTab(self.tab_settings, "Settings")
        self.tabs.addTab(self.tab_route, "Route Analyzer")

        # Populate profiles if available
        if self.profile_manager:
            profiles = self.profile_manager.list_profiles()
            active = self.profile_manager.get_active().get("name", "Default") if profiles else "Default"
            self.tab_profiles.set_profiles(profiles, active)
            self.tab_dashboard.set_active_profile(active)

    def _init_toast(self):
        from ui.widgets.status_toast import StatusToast
        self._toast = StatusToast(self)

    def _connect_signals(self):
        """Wire UI signals to handler methods."""
        self.tab_dashboard.game_mode_toggled.connect(self._on_game_mode_toggled)
        self.tab_monitor.host_changed.connect(self._on_host_changed)
        self.tab_wifi.settings_applied.connect(self._on_wifi_apply)
        self.tab_wifi.settings_restored.connect(self._on_wifi_restore)
        self.tab_wifi.latency_test_requested.connect(self._on_latency_test)
        self.tab_fps.settings_applied.connect(self._on_fps_apply)
        self.tab_fps.settings_restored.connect(self._on_fps_restore)
        self.tab_optimizer.settings_applied.connect(self._on_optimizer_apply)
        self.tab_optimizer.settings_restored.connect(self._on_optimizer_restore)
        self.tab_optimizer.ram_optimize_requested.connect(self._on_ram_optimize)
        self.tab_bandwidth.refresh_requested.connect(self._on_bandwidth_refresh)
        self.tab_bandwidth.priority_change_requested.connect(self._on_priority_change)
        self.tab_bandwidth.suspend_requested.connect(self._on_process_suspend)
        self.tab_bandwidth.resume_requested.connect(self._on_process_resume)
        self.tab_profiles.profile_load_requested.connect(self._on_profile_load)
        self.tab_profiles.profile_delete_requested.connect(self._on_profile_delete)
        self.tab_profiles.profile_new_requested.connect(self._on_profile_new)
        self.tab_profiles.profile_duplicate_requested.connect(self._on_profile_duplicate)
        self.tab_profiles.profile_import_requested.connect(self._on_profile_import)
        self.tab_profiles.profile_export_requested.connect(self._on_profile_export)
        self.tab_settings.settings_changed.connect(self._on_settings_changed)
        self.tab_settings.game_list_changed.connect(self._on_game_list_changed)
        self.tab_settings.cs2_autoexec_requested.connect(self._on_cs2_autoexec_clicked)
        self.tab_monitor.disable_setting_requested.connect(self._on_disable_setting)
        self.tab_monitor.recommendation_action_requested.connect(self._on_recommendation_action)
        self.tab_route.server_found.connect(self._on_game_server_found)

    # ------------------------------------------------------------------ Ping signals

    @pyqtSlot(str, float, bool)
    def on_ping_reading(self, host: str, latency_ms: float, timed_out: bool):
        """Called from PingMonitor thread via Qt signal (thread-safe)."""
        monitor = self.__dict__.get("ping_monitor")
        active_host = getattr(monitor, "host", None)
        if (
            isinstance(active_host, str)
            and active_host.strip()
            and host.strip().lower() != active_host.strip().lower()
        ):
            logger.debug(
                "Ignoring stale ping reading for %s; active host is %s",
                host,
                active_host,
            )
            return

        guard_active = self._observe_stable_ping_guard(
            host,
            None if timed_out else latency_ms,
            timed_out,
        )

        self._total_count += 1
        if timed_out:
            self._loss_count += 1
            latency_ms = 0.0
        else:
            self._ping_history.append(latency_ms)

        # Compute stats
        recent = list(self._ping_history)[-20:]
        avg_ping = (sum(recent) / len(recent)) if recent else None
        jitter = self._compute_jitter(recent) if recent else None
        loss_pct = (self._loss_count / self._total_count * 100) if self._total_count > 0 else 0

        self.tab_dashboard.update_ping_stats(avg_ping, jitter, loss_pct)
        self.tab_monitor.add_reading(host, latency_ms, timed_out)
        if not guard_active:
            from core.stable_ping_policy import is_stable_ping_game
            if not is_stable_ping_game(self.__dict__.get("_current_game")):
                self._check_connectivity_health(loss_pct, jitter or 0.0)
                self._adaptive_engine.on_reading(host, latency_ms, timed_out)

    def _compute_jitter(self, readings: list) -> float:
        if len(readings) < 2:
            return 0.0
        diffs = [abs(readings[i] - readings[i-1]) for i in range(1, len(readings))]
        return sum(diffs) / len(diffs)

    def _guard_instance(self):
        guard = self.__dict__.get("_stable_ping_guard")
        if guard is None:
            from core.stable_ping_guard import StablePingGuard
            guard = StablePingGuard()
            self._stable_ping_guard = guard
        return guard

    def _start_stable_ping_guard(self, exe_name: str | None) -> bool:
        """Start metric-only monitoring for a supported game."""
        from core.stable_ping_policy import is_stable_ping_game

        if (
            not self.__dict__.get("_stable_ping_guard_enabled", True)
            or not is_stable_ping_game(exe_name)
        ):
            self._stop_stable_ping_guard()
            return False
        if self._has_unresolved_game_mode_state():
            self._stop_stable_ping_guard("waiting for earlier settings to restore")
            return False

        monitor = self.__dict__.get("ping_monitor")
        host = getattr(monitor, "host", None) or "1.1.1.1"
        guard = self._guard_instance()
        started = guard.start_session(exe_name, str(host))
        if started:
            self._render_stable_ping_guard(guard.snapshot())
        return started

    def _has_unresolved_game_mode_state(self) -> bool:
        """Return True while any earlier mutating session lacks confirmed cleanup."""
        return bool(
            self.__dict__.get("_game_mode_applied")
            or self.__dict__.get("_game_mode_dscp_policy")
            or self.__dict__.get("_unresolved_restore_state")
        )

    def _stop_stable_ping_guard(self, detail: str = "waiting for VALORANT or CS2") -> None:
        guard = self.__dict__.get("_stable_ping_guard")
        if guard is not None:
            guard.stop_session()
        dashboard = self.__dict__.get("tab_dashboard")
        setter = getattr(dashboard, "set_stable_ping_guard", None)
        if setter:
            setter("idle", detail)

    def _observe_stable_ping_guard(
        self,
        host: str,
        latency_ms: float | None,
        timed_out: bool,
    ) -> bool:
        guard = self.__dict__.get("_stable_ping_guard")
        if guard is None or not guard.is_active:
            return False
        try:
            events = guard.observe(host, latency_ms, timed_out)
            self._render_stable_ping_guard(guard.snapshot())
            for event in events:
                self._notify_stable_ping_guard_event(event)
        except (TypeError, ValueError) as exc:
            logger.warning("Stable Ping Guard ignored invalid reading: %s", exc)
        return True

    def _render_stable_ping_guard(self, snapshot) -> None:
        dashboard = self.__dict__.get("tab_dashboard")
        setter = getattr(dashboard, "set_stable_ping_guard", None)
        if not setter:
            return

        from core.stable_ping_guard import EventKind, GuardState

        if snapshot.state is GuardState.WARMING:
            required = self._guard_instance().config.warmup_successes
            setter(
                "warming",
                f"learning baseline ({snapshot.sample_count} probes; needs {required} replies)",
            )
        elif snapshot.state is GuardState.MONITORING:
            baseline = (
                f"baseline {snapshot.baseline_ms:.0f} ms"
                if snapshot.baseline_ms is not None
                else "monitoring"
            )
            setter("stable", baseline)
        elif snapshot.state is GuardState.DEGRADED:
            if snapshot.condition is EventKind.TARGET_UNAVAILABLE:
                setter("unavailable", "endpoint does not answer ping; game loss unconfirmed")
            elif snapshot.condition is EventKind.LOSS_BURST:
                setter("degraded", f"{snapshot.recent_loss_pct:.1f}% recent probe loss")
            else:
                threshold = (
                    f"{snapshot.threshold_ms:.0f} ms"
                    if snapshot.threshold_ms is not None
                    else "session threshold"
                )
                setter("degraded", f"latency burst over {threshold}")
        else:
            setter("idle", "waiting for VALORANT or CS2")

    def _notify_stable_ping_guard_event(self, event) -> None:
        from core.stable_ping_guard import EventKind, GuardState

        snapshot = event.snapshot
        if event.kind is EventKind.SPIKE_BURST:
            baseline = snapshot.baseline_ms or 0.0
            threshold = snapshot.threshold_ms or 0.0
            message = (
                f"Latency burst detected: session threshold {threshold:.0f} ms "
                f"(baseline {baseline:.0f} ms). No settings changed."
            )
            level = "warning"
        elif event.kind is EventKind.LOSS_BURST:
            message = (
                f"Recent probe loss reached {snapshot.recent_loss_pct:.1f}%. "
                "No settings changed."
            )
            level = "warning"
        elif event.kind is EventKind.TARGET_UNAVAILABLE:
            message = (
                "Monitored endpoint stopped answering ping. This does not prove "
                "the game connection is losing packets."
            )
            level = "warning"
        elif snapshot.state is GuardState.WARMING:
            message = (
                "Stable Ping Guard: endpoint is responding again; "
                "baseline learning continues."
            )
            level = "success"
        else:
            message = "Stable Ping Guard: replies returned to the session baseline."
            level = "success"

        logger.info("Stable Ping Guard event: %s", message)
        monitor = self.__dict__.get("tab_monitor")
        add_alert = getattr(monitor, "add_health_alert", None)
        if add_alert:
            add_alert(message)
        toast = self.__dict__.get("_toast")
        if toast:
            toast.show_message(message, level, duration_ms=6000)

    def _reset_ping_stats_for_host_switch(self, new_host: str, reset_monitor_tab: bool = True) -> None:
        # Without this, the 20-sample rolling window in on_ping_reading mixes
        # samples from the old host (e.g. 1.1.1.1 ~15 ms) with the new host
        # (game server ~60 ms), producing recurring consecutive-diff jitter
        # >30 ms = red until the window fully drains. _on_host_changed has
        # been doing this manually for the user-initiated path; the auto
        # paths (server discovery, game exit) now share it.
        self._ping_history.clear()
        self._loss_count = 0
        self._total_count = 0
        self._consecutive_jitter_spikes = 0
        if reset_monitor_tab:
            self.tab_monitor.set_host(new_host)
        guard = self.__dict__.get("_stable_ping_guard")
        if guard is not None and guard.is_active:
            guard.reset_host(new_host)
            self._render_stable_ping_guard(guard.snapshot())

    def _find_running_game_for_mode(self) -> str | None:
        """Return a currently running watched game, prioritizing stable-ping games."""
        from core.stable_ping_policy import is_stable_ping_game

        running: list[str] = []
        if self.process_watcher:
            try:
                running = list(self.process_watcher.get_running_games())
            except Exception as exc:
                logger.warning("ProcessWatcher running-game query failed: %s", exc)

        if not running:
            try:
                import psutil
                running = [
                    proc.info["name"]
                    for proc in psutil.process_iter(["name"])
                    if proc.info.get("name") and is_stable_ping_game(proc.info["name"])
                ]
            except Exception as exc:
                logger.warning("Running game process scan failed: %s", exc)
                running = []

        for exe_name in running:
            if is_stable_ping_game(exe_name):
                return exe_name
        return running[0] if running else None

    def _find_other_running_stable_game(self, excluded_exe: str) -> str | None:
        """Find another watched stable game while an exit signal is in flight."""
        from core.stable_ping_policy import is_stable_ping_game

        watcher = self.__dict__.get("process_watcher")
        if watcher is None:
            return None
        try:
            running = watcher.get_running_games()
        except Exception as exc:
            logger.warning("ProcessWatcher replacement-game query failed: %s", exc)
            return None

        excluded = excluded_exe.strip().lower()
        for exe_name in running:
            if exe_name.strip().lower() != excluded and is_stable_ping_game(exe_name):
                return exe_name
        return None

    def _mark_game_detected(self, exe_name: str) -> None:
        """Update UI state for a detected game and locate its PID for route analysis."""
        self._current_game = exe_name
        self.tab_dashboard.set_game_detected(exe_name)
        if self.tray:
            self.tray.set_game_detected(exe_name)
        self._set_status(f"Game detected: {exe_name}")

        self._current_game_pid = 0
        try:
            import psutil
            for proc in psutil.process_iter(["name", "pid"]):
                if proc.info["name"] and proc.info["name"].lower() == exe_name.lower():
                    self._current_game_pid = proc.info["pid"]
                    break
        except Exception as exc:
            logger.warning("PID lookup failed for '%s': %s", exe_name, exc)
        self.tab_route.on_game_detected(exe_name, self._current_game_pid)
        self._start_stable_ping_guard(exe_name)

    def _wifi_apply_outcome(self, backup: dict) -> tuple[bool, str]:
        """Return (usable, message) from Wi-Fi apply verification metadata."""
        if not backup.get("_adapter_found", True):
            return False, (
                "Wi-Fi adapter key not found - LSO may still be active. "
                "Run as admin and confirm the adapter is supported."
            )

        has_metadata = "_write_count" in backup or "_verified_count" in backup
        if not has_metadata:
            return True, ""

        attempted = int(backup.get("_write_count") or len(backup.get("_attempted_values") or []))
        verified = int(backup.get("_verified_count") or len(backup.get("_verified_values") or []))
        failed = int(backup.get("_failed_count") or len(backup.get("_failed_values") or []))

        if attempted <= 0:
            return False, "No Wi-Fi tweaks were attempted."
        if verified <= 0:
            return False, "Wi-Fi tweaks were attempted but none were confirmed by readback."
        if failed:
            return True, f"Wi-Fi partially applied: {verified}/{attempted} values confirmed."
        return True, ""

    # ------------------------------------------------------------------ Game detection

    @pyqtSlot(str)
    def on_game_launched(self, exe_name: str):
        logger.info(f"Game launched: {exe_name}")
        from core.stable_ping_policy import is_stable_ping_game

        current_game = self.__dict__.get("_current_game")
        current_is_stable = is_stable_ping_game(current_game)
        incoming_is_stable = is_stable_ping_game(exe_name)
        if current_is_stable and not incoming_is_stable:
            logger.info(
                "Keeping active Stable Ping Guard for %s; ignoring secondary game %s",
                current_game,
                exe_name,
            )
            return
        inherited_game_mode_state = self._has_unresolved_game_mode_state()
        if incoming_is_stable and inherited_game_mode_state:
            self._deferred_stable_game = exe_name
            message = (
                "Stable Ping Guard is waiting because earlier Game Mode settings "
                "are not confirmed restored."
            )
            logger.warning("%s Game=%s", message, current_game or "none")
            self._set_status(message)
            self._toast.show_message(message, "warning", duration_ms=7000)
            return
        if incoming_is_stable:
            self._deferred_stable_game = None
        self._mark_game_detected(exe_name)

        if self._game_mode_active:
            self._activate_game_mode(exe_name)
        elif self._auto_game_mode:
            # Auto-enable Game Mode when a game is detected
            self._game_mode_active = True
            self.tab_dashboard.set_game_mode(True)
            if self.tray:
                self.tray._on_game_mode_changed(True)
            self._activate_game_mode(exe_name)

    @pyqtSlot(str)
    def _on_game_server_found(self, ip: str) -> None:
        """Switch PingMonitor to the discovered game server IP."""
        if self.ping_monitor:
            self._ping_host_before_game = self.ping_monitor.host
            self.ping_monitor.set_host(ip)
            self._reset_ping_stats_for_host_switch(ip)
        self.tab_dashboard.set_ping_host(f"Game endpoint candidate ({ip})")
        logger.info("PingMonitor re-targeted to game endpoint candidate %s", ip)

    @pyqtSlot(str)
    def on_game_exited(self, exe_name: str):
        logger.info(f"Game exited: {exe_name}")
        current_game = self.__dict__.get("_current_game")
        if (
            not current_game
            or current_game.strip().lower() != exe_name.strip().lower()
        ):
            deferred = self.__dict__.get("_deferred_stable_game")
            if deferred and deferred.strip().lower() == exe_name.strip().lower():
                self._deferred_stable_game = None
            logger.info(
                "Ignoring exit for %s; active game is %s",
                exe_name,
                current_game or "none",
            )
            return

        from core.stable_ping_policy import is_stable_ping_game
        stable_guard_exit = is_stable_ping_game(exe_name)
        replacement_game = (
            self._find_other_running_stable_game(exe_name)
            if stable_guard_exit
            else None
        )
        self._current_game = None
        self._current_game_pid = 0
        self._stop_stable_ping_guard()
        # Cancel any pending P-core re-apply ticks targeted at this PID.
        self._pcore_reapply_timer.stop()
        self._pcore_reapply_remaining = 0
        self._pcore_reapply_pid = 0
        self.tab_dashboard.set_game_detected(None)
        if self.tray:
            self.tray.set_game_detected(None)
        self._set_status("No game detected")
        self.tab_route.on_game_exited()

        # Restore ping monitor to its original host
        if self.ping_monitor:
            self.ping_monitor.set_host(self._ping_host_before_game)
            self._reset_ping_stats_for_host_switch(self._ping_host_before_game)
        self.tab_dashboard.set_ping_host("Current Ping")

        if (
            not stable_guard_exit
            and (
                self._game_mode_active
                or self._has_unresolved_game_mode_state()
            )
        ):
            self._deactivate_game_mode()

        next_game = self.__dict__.get("_deferred_stable_game") or replacement_game
        self._deferred_stable_game = None
        unresolved_game_mode_state = self._has_unresolved_game_mode_state()
        if next_game and unresolved_game_mode_state:
            self._deferred_stable_game = next_game
            message = (
                "Stable Ping Guard is waiting because earlier Game Mode settings "
                "could not be fully restored."
            )
            logger.warning(message)
            self._set_status(message)
            self._toast.show_message(message, "warning", duration_ms=7000)
            return
        if next_game:
            self.on_game_launched(next_game)

    # ------------------------------------------------------------------ Game Mode

    @pyqtSlot(bool)
    def _on_game_mode_toggled(self, enabled: bool):
        # Store latest value and (re)start the debounce timer — rapid clicks collapse into one
        self._game_mode_pending = enabled
        self._game_mode_debounce.start()

    def _apply_game_mode_toggle(self):
        """Called once after the debounce timer fires."""
        enabled = self._game_mode_pending
        self._game_mode_active = enabled
        if enabled:
            self._set_status("Game Mode activated")
            exe_name = self._current_game or self._find_running_game_for_mode()
            if exe_name and exe_name != self._current_game:
                self._mark_game_detected(exe_name)
            self._activate_game_mode(exe_name)
        else:
            self._set_status("Game Mode deactivated")
            self._deactivate_game_mode()

    def _activate_game_mode(self, exe_name: str):
        """Apply the game-session settings selected for the detected game."""
        logger.info(f"Activating game mode" + (f" for {exe_name}" if exe_name else ""))
        from core.stable_ping_policy import build_game_mode_plan, is_stable_ping_game

        plan = build_game_mode_plan(
            exe_name,
            current_wifi=self.tab_wifi.get_settings(),
            current_fps=self.tab_fps.get_settings(),
            current_optimizer=self.tab_optimizer.get_settings(),
        )

        if not plan:
            self._game_mode_applied = False
            if is_stable_ping_game(exe_name):
                label = self._stable_ping_label(exe_name)
                self._set_status(
                    f"{label} Stable Ping Guard active - Guard applied no system settings"
                )
                self._toast.show_message(
                    f"{label} Stable Ping Guard is read-only - Guard made no PC changes",
                    "info",
                )
                return
            self._set_status("Game Mode armed - waiting for a detected game")
            self._toast.show_message(
                "Game Mode armed - launch VALORANT or CS2 to monitor without applying settings",
                "info",
            )
            return

        # Snapshot the user's current tab toggles once, before Game Mode
        # overwrites them, so _deactivate_game_mode can put them back.  Guarded
        # so a re-activate (without an intervening deactivate) can't clobber the
        # real pre-game state.
        if self._pre_game_mode_settings is None:
            self._pre_game_mode_settings = {
                "wifi": self.tab_wifi.get_settings(),
                "fps": self.tab_fps.get_settings(),
                "optimizer": self.tab_optimizer.get_settings(),
            }

        any_succeeded = False
        failed_sections = []
        warning_messages = []

        if "wifi" in plan:
            try:
                wifi_settings = plan["wifi"]
                backup = self._apply_wifi(wifi_settings)
                wifi_succeeded, wifi_message = self._wifi_apply_outcome(backup)
                if wifi_succeeded:
                    self._applied_settings["wifi"] = wifi_settings
                    self.tab_wifi.set_settings(wifi_settings)
                    self.tab_wifi.mark_applied(wifi_settings)
                    any_succeeded = True
                    self._maybe_restart_wifi_adapter(backup)
                    if wifi_message:
                        warning_messages.append(wifi_message)
                else:
                    failed_sections.append("Wi-Fi")
                    if wifi_message:
                        warning_messages.append(wifi_message)
            except Exception as e:
                logger.warning(f"Wi-Fi game mode apply failed: {e}")
                failed_sections.append("Wi-Fi")

        if "fps" in plan:
            try:
                fps_settings = plan["fps"]
                self._apply_fps(fps_settings)
                self._applied_settings["fps"] = fps_settings
                self.tab_fps.set_settings(fps_settings)
                self.tab_fps.mark_applied(fps_settings)
                any_succeeded = True
            except Exception as e:
                logger.warning(f"FPS game mode apply failed: {e}")
                failed_sections.append("FPS")

        if "optimizer" in plan:
            try:
                optimizer_settings = plan["optimizer"]
                self._apply_optimizer(optimizer_settings)
                self._applied_settings["optimizer"] = optimizer_settings
                self.tab_optimizer.set_settings(optimizer_settings)
                self.tab_optimizer.mark_applied(optimizer_settings)
                any_succeeded = True
            except Exception as e:
                logger.warning(f"Optimizer game mode apply failed: {e}")
                failed_sections.append("Optimizer")

        if "dscp" in plan:
            dscp_ok = self._apply_game_mode_dscp(exe_name, plan["dscp"])
            if dscp_ok:
                any_succeeded = True
            else:
                failed_sections.append("DSCP")

        self._game_mode_applied = any_succeeded
        self.tab_monitor.update_applied_settings(self._applied_settings)

        # Apply-transient grace period. DSCP refresh + sequential service pauses
        # in BackgroundKiller can hitch the main thread / briefly perturb UDP
        # for a couple of seconds. Without this grace, the 8% packet-loss
        # alarm and the "3 consecutive >30 ms" jitter-streak alarm in
        # _check_connectivity_health can fire toasts on top of the visible
        # spike. Don't shorten an already-active 60 s cooldown.
        self._consecutive_jitter_spikes = 0
        if not self._health_alert_cooldown:
            self._health_alert_cooldown = True
            self._health_alert_timer.start(3000)

        # Start GPU temp polling if nvidia settings are on
        fps = self._applied_settings.get("fps", {})
        if fps.get("nvidia_max_perf") or fps.get("nvidia_ull"):
            self._gpu_temp_timer.start()

        if failed_sections:
            detail = f": {warning_messages[0]}" if warning_messages else ""
            msg = f"Game Mode: {', '.join(failed_sections)} failed{detail}"
            self._set_status(msg)
            self._toast.show_message(msg, "warning")
        elif warning_messages:
            msg = warning_messages[0]
            self._set_status(msg)
            self._toast.show_message(msg, "warning")
        else:
            self._toast.show_message("Game Mode: configured profile applied", "success")

    def _deactivate_game_mode(self) -> bool:
        """Best-effort restore; retain every recovery handle until confirmed."""
        self._consecutive_jitter_spikes = 0

        had_dscp = bool(self.__dict__.get("_game_mode_dscp_policy"))
        dscp_ok = True
        if had_dscp:
            try:
                from core import bandwidth_manager
                dscp_ok = (
                    bandwidth_manager.remove_dscp_policy(
                        self._game_mode_dscp_policy
                    )
                    is True
                )
            except Exception as exc:
                dscp_ok = False
                logger.warning("DSCP policy removal failed: %s", exc)
            if dscp_ok:
                self._game_mode_dscp_policy = None

        state_was_applied = bool(self.__dict__.get("_game_mode_applied"))
        restore_was_pending = bool(
            self.__dict__.get("_unresolved_restore_state")
        )
        journal_needed = state_was_applied or restore_was_pending or had_dscp
        journal_ok = True
        attempted_entries = 0
        if journal_needed and self.state_guard:
            try:
                report = self.state_guard.restore_all()
                journal_ok = getattr(report, "ok", False) is True
                attempted_entries = int(
                    getattr(report, "attempted_entries", 0) or 0
                )
                if state_was_applied and attempted_entries < 1:
                    journal_ok = False
                    logger.error(
                        "restore_all returned no journal entries for applied state"
                    )
            except Exception as exc:
                journal_ok = False
                logger.error("restore_all failed: %s", exc)
        elif state_was_applied or restore_was_pending:
            journal_ok = False
            logger.error("No StateGuard available for pending Game Mode restore")

        if journal_ok:
            self._game_mode_applied = False
            snap = self._pre_game_mode_settings
            if snap:
                self.tab_wifi.set_settings(snap["wifi"])
                self.tab_wifi.clear_applied()
                self.tab_fps.set_settings(snap["fps"])
                self.tab_fps.clear_applied()
                self.tab_optimizer.set_settings(snap["optimizer"])
                self.tab_optimizer.clear_applied()
                self._applied_settings.clear()
                self.tab_monitor.update_applied_settings(self._applied_settings)
            self._pre_game_mode_settings = None

        if dscp_ok and journal_ok:
            self._unresolved_restore_state = False
            if journal_needed:
                self._toast.show_message("Game Mode: settings restored", "info")
            else:
                logger.info("Game Mode deactivated - no changes to restore")
            return True

        self._unresolved_restore_state = True
        message = (
            "Game Mode cleanup is incomplete; Stable Ping Guard will wait. "
            "Retry cleanup as administrator."
        )
        logger.error(
            "%s DSCP ok=%s, journal ok=%s, attempted entries=%d",
            message,
            dscp_ok,
            journal_ok,
            attempted_entries,
        )
        self._set_status(message)
        self._toast.show_message(message, "warning", duration_ms=8000)
        return False

    # -------------------------------------------------------- DSCP helpers

    _STABLE_PING_LABELS = {
        "valorant-win64-shipping.exe": "VALORANT",
        "cs2.exe": "CS2",
    }

    def _stable_ping_label(self, exe_name: str | None) -> str:
        if not exe_name:
            return "Game"
        return self._STABLE_PING_LABELS.get(exe_name.lower(), exe_name)

    def _apply_game_mode_dscp(self, exe_name: str | None, dscp_intent: dict) -> bool:
        """Apply a per-app DSCP QoS policy for the detected game executable.

        Returns True when the policy was created and tracked, False otherwise.
        State is recorded in StateGuard *before* the registry write so a crash
        mid-apply still results in a cleanup on the next NetBoost launch.
        """
        from core import bandwidth_manager

        pid = self._current_game_pid
        if not pid:
            logger.info("DSCP skip: no PID for detected game %s", exe_name)
            return False

        try:
            import psutil
            exe_path = psutil.Process(pid).exe()
        except Exception as exc:
            logger.warning("DSCP skip: cannot resolve exe path for pid %s: %s", pid, exc)
            return False

        if not exe_path:
            return False

        policy_name = f"NetBoost_{bandwidth_manager._sanitise_name(exe_path)}"
        dscp_value = int(dscp_intent.get("dscp_value", 46))

        if not self.state_guard:
            logger.warning("DSCP skipped: no StateGuard available for safe cleanup")
            return False
        try:
            self.state_guard.add_qos_policy(policy_name)
        except Exception as exc:
            logger.warning("DSCP skipped: recovery journal write failed: %s", exc)
            return False

        ok = bandwidth_manager.apply_dscp_policy(policy_name, exe_path, dscp_value)
        if ok:
            self._game_mode_dscp_policy = policy_name
            logger.info("DSCP policy '%s' applied (DSCP=%d) for %s",
                        policy_name, dscp_value, exe_path)
            return True

        logger.warning("DSCP policy '%s' failed to apply for %s (admin required?)",
                       policy_name, exe_path)
        return False

    # ------------------------------------------------------------------ Wi-Fi

    @pyqtSlot(dict)
    def _on_wifi_apply(self, settings: dict):
        from core.settings_risk import filter_by_level
        from ui.widgets.risk_warning_dialog import RiskWarningDialog
        from PyQt5.QtWidgets import QDialog
        enabled_keys = [k for k, v in settings.items() if v]
        risky = filter_by_level(enabled_keys, min_level="MEDIUM")
        if risky:
            dlg = RiskWarningDialog(risky, parent=self)
            if dlg.exec_() == QDialog.Rejected:
                return
        try:
            backup = self._apply_wifi(settings)
            wifi_succeeded, wifi_message = self._wifi_apply_outcome(backup)
            if not wifi_succeeded:
                self.tab_wifi.show_apply_error()
                self._set_status(wifi_message)
                self._toast.show_message(wifi_message, "warning", duration_ms=8000)
                return
            self.tab_wifi.set_settings(settings)
            self.tab_wifi.mark_applied(settings)
            self.tab_wifi.show_apply_success()
            self._toast.show_message("Wi-Fi optimizations applied", "success")
            if wifi_message:
                self._set_status(wifi_message)
                self._toast.show_message(wifi_message, "warning", duration_ms=8000)
            self._applied_settings["wifi"] = settings
            self.tab_monitor.update_applied_settings(self._applied_settings)
            self._maybe_restart_wifi_adapter(backup)
            if not backup.get("_adapter_found", True):
                self._toast.show_message(
                    "Wi-Fi adapter key not found — LSO may still be active. "
                    "Ping spikes may persist.",
                    "warning",
                    duration_ms=8000,
                )
        except Exception as e:
            logger.error(f"Wi-Fi apply failed: {e}")
            self.tab_wifi.show_apply_error()
            self._toast.show_message("Wi-Fi apply failed", "error")

    def _apply_wifi(self, settings: dict) -> dict:
        try:
            from core.wifi_optimizer import WifiOptimizer
            if self._wifi_optimizer is None:
                self._wifi_optimizer = WifiOptimizer()
            backup = self._wifi_optimizer.apply(settings)
            has_restore_values = any(not key.startswith("_") for key in backup)
            if self.state_guard and backup.get("_adapter_found", True) and has_restore_values:
                self.state_guard.record_wifi_backup(backup)
            self._set_status("Wi-Fi optimizations applied")
            return backup
        except Exception as e:
            logger.error(f"Wi-Fi apply error: {e}")
            self._set_status(f"Wi-Fi error: {e}")
            raise

    def _maybe_restart_wifi_adapter(self, backup: dict) -> None:
        """
        Power-cycle the Wi-Fi adapter so the driver re-reads the values just
        written/restored — otherwise registry changes never go live.  Only fires
        when a value actually changed (no needless drops on repeated identical
        applies).  Runs async; result handled in
        :meth:`_on_wifi_restart_done`.
        """
        if not backup.get("_requires_restart"):
            return
        if not backup.get("_adapter_found", True):
            return
        self._toast.show_message(
            "Activating Wi-Fi changes — adapter restarting (~5-10 s, brief Wi-Fi drop)…",
            "info",
            duration_ms=8000,
        )
        worker = _WifiRestartWorker(self._wifi_restart_signals, backup.get("_driver_desc"))
        QThreadPool.globalInstance().start(worker)

    @pyqtSlot(bool, str)
    def _on_wifi_restart_done(self, ok: bool, error: str):
        if ok:
            self._set_status("Wi-Fi changes now live")
            self._toast.show_message(
                "Wi-Fi adapter restarted — driver settings now live.",
                "success",
            )
        else:
            logger.warning(f"Wi-Fi adapter restart failed: {error}")
            self._set_status("Wi-Fi adapter restart failed")
            self._toast.show_message(
                "Couldn't auto-restart Wi-Fi — disable/enable the adapter in "
                "Device Manager, or reboot, to activate the changes.",
                "warning",
                duration_ms=8000,
            )

    @pyqtSlot()
    def _on_wifi_restore(self):
        self.tab_wifi.clear_applied()
        self._applied_settings.pop("wifi", None)
        self.tab_monitor.update_applied_settings(self._applied_settings)
        try:
            if self._wifi_optimizer and self.state_guard:
                state = self.state_guard.get_state()
                backup = state.get("wifi_backup", {})
                if backup:
                    restore_backup = dict(backup)
                    self._wifi_optimizer.restore(restore_backup)
                    self._set_status("Wi-Fi settings restored")
                    self._maybe_restart_wifi_adapter(backup)
        except Exception as e:
            logger.error(f"Wi-Fi restore error: {e}")

    # ── Wi-Fi Latency Test ────────────────────────────────────────────────────

    @pyqtSlot()
    def _on_latency_test(self):
        worker = _LatencyWorker(self._latency_signals)
        QThreadPool.globalInstance().start(worker)

    @pyqtSlot(float)
    def _on_latency_result(self, ms: float):
        self.tab_wifi.on_latency_result(ms)

    @pyqtSlot()
    def _on_latency_error(self):
        self.tab_wifi.on_latency_error()

    # ------------------------------------------------------------------ FPS

    @pyqtSlot(dict)
    def _on_fps_apply(self, settings: dict):
        from core.settings_risk import filter_by_level
        from ui.widgets.risk_warning_dialog import RiskWarningDialog
        from PyQt5.QtWidgets import QDialog
        enabled_keys = [k for k, v in settings.items() if v]
        risky = filter_by_level(enabled_keys, min_level="MEDIUM")
        if risky:
            dlg = RiskWarningDialog(risky, parent=self)
            if dlg.exec_() == QDialog.Rejected:
                return
        try:
            self._apply_fps(settings)
            self.tab_fps.set_settings(settings)
            self.tab_fps.mark_applied(settings)
            self.tab_fps.show_apply_success()
            gpu_warning = getattr(self, "_fps_verify_warning", "")
            if gpu_warning:
                self._toast.show_message(gpu_warning, "warning", duration_ms=8000)
            else:
                self._toast.show_message("FPS optimizations applied", "success")
            self._applied_settings["fps"] = settings
            self.tab_monitor.update_applied_settings(self._applied_settings)
            if settings.get("nvidia_max_perf") or settings.get("nvidia_ull"):
                self._gpu_temp_timer.start()
        except Exception as e:
            logger.error(f"FPS apply failed: {e}")
            self.tab_fps.show_apply_error()
            self._toast.show_message("FPS apply failed", "error")

    def _apply_fps(self, settings: dict):
        self._fps_verify_warning = ""
        try:
            from core.fps_booster import FpsBooster
            if self._fps_booster is None:
                self._fps_booster = FpsBooster()

            # Find game PID if running (best-effort; failure falls back gracefully)
            game_pid = None
            if self._current_game:
                try:
                    import psutil
                    for proc in psutil.process_iter(["name", "pid"]):
                        if proc.info["name"] and proc.info["name"].lower() == self._current_game.lower():
                            game_pid = proc.info["pid"]
                            break
                except Exception as e:
                    logger.warning(f"Could not find game PID for '{self._current_game}': {e}")

            backup = self._fps_booster.apply(settings, game_pid=game_pid)
            if self.state_guard:
                self.state_guard.record_fps_backup(backup)
            from core import apply_report
            _usable, _fps_msg = apply_report.summarize(backup.get("_verify", {}), "FPS")
            if _fps_msg:
                self._fps_verify_warning = "  ".join(
                    x for x in (self._fps_verify_warning, _fps_msg) if x
                )

            # Apply GPU settings via nvidia_optimizer (FPS tab GPU rows)
            if settings.get("nvidia_max_perf") or settings.get("nvidia_ull") or settings.get("disable_hags"):
                try:
                    from core.nvidia_optimizer import NvidiaOptimizer
                    if self._nvidia_optimizer is None:
                        self._nvidia_optimizer = NvidiaOptimizer()
                    nvidia_settings = {
                        "max_power":          settings.get("nvidia_max_perf", False),
                        "ull_mode":           settings.get("nvidia_ull", False),
                        "disable_hags":       settings.get("disable_hags", False),
                    }
                    nvidia_backup = self._nvidia_optimizer.apply(nvidia_settings)
                    if self.state_guard:
                        self.state_guard.record_nvidia_backup(nvidia_backup)
                    from core import apply_report
                    _usable, _gpu_msg = apply_report.summarize(
                        nvidia_backup.get("_verify", {}), "GPU"
                    )
                    if _gpu_msg:
                        self._fps_verify_warning = "  ".join(
                            x for x in (self._fps_verify_warning, _gpu_msg) if x
                        )
                        logger.warning("nvidia apply verification: %s", _gpu_msg)
                except Exception as e:
                    logger.warning(f"NVIDIA optimizer apply failed: {e}")

            # Re-pin the game during its startup window. Without this, Source 2
            # (CS2) and many UE titles call SetProcessAffinityMask back to all
            # logical processors a few seconds into their own init and the
            # initial pin above is silently overwritten.
            if settings.get("pcores_affinity") and game_pid:
                self._start_pcore_reapply_window(game_pid)

            self._set_status("FPS optimizations applied")
        except Exception as e:
            logger.error(f"FPS apply error: {e}")
            self._set_status(f"FPS error: {e}")
            raise

    def _start_pcore_reapply_window(self, pid: int) -> None:
        """Schedule 4 additional P-core affinity re-pins at 5s intervals.

        A second Apply (or a second Game Mode activation) restarts the
        countdown from 4 rather than stacking timer connections — the
        QTimer is reused.
        """
        self._pcore_reapply_timer.stop()
        self._pcore_reapply_pid = pid
        self._pcore_reapply_remaining = 4
        self._pcore_reapply_timer.start()
        logger.info(
            "fps_booster: P-core re-apply window armed for PID %d (4 × 5s)", pid,
        )

    @pyqtSlot()
    def _on_pcore_reapply_tick(self) -> None:
        """Re-pin the game's affinity once. Stops the timer when the
        countdown reaches zero or the PID is gone."""
        pid = self._pcore_reapply_pid
        if not pid:
            self._pcore_reapply_timer.stop()
            return

        import psutil
        if not psutil.pid_exists(pid):
            logger.info("fps_booster: re-apply skipped — PID %d no longer alive", pid)
            self._pcore_reapply_timer.stop()
            self._pcore_reapply_remaining = 0
            self._pcore_reapply_pid = 0
            return

        try:
            from core.fps_booster import set_p_core_affinity
            set_p_core_affinity(pid)
        except OSError as exc:
            logger.warning("fps_booster: re-apply tick failed for PID %d: %s", pid, exc)

        self._pcore_reapply_remaining -= 1
        if self._pcore_reapply_remaining <= 0:
            self._pcore_reapply_timer.stop()
            self._pcore_reapply_pid = 0
            logger.info("fps_booster: P-core re-apply window finished")

    @pyqtSlot()
    def _on_fps_restore(self):
        self.tab_fps.clear_applied()
        self._applied_settings.pop("fps", None)
        self.tab_monitor.update_applied_settings(self._applied_settings)
        self._gpu_temp_timer.stop()
        self._gpu_throttle_alerted = False
        # Stop any pending P-core re-apply ticks so they don't run against a
        # process whose affinity the user has just asked us to leave alone.
        self._pcore_reapply_timer.stop()
        self._pcore_reapply_remaining = 0
        self._pcore_reapply_pid = 0
        try:
            if self.state_guard:
                state = self.state_guard.get_state()
                fps_backup = state.get("fps_backup", {})
                if fps_backup and self._fps_booster:
                    self._fps_booster.restore(fps_backup)
                nvidia_backup = state.get("nvidia_backup", {})
                if nvidia_backup:
                    from core.nvidia_optimizer import NvidiaOptimizer
                    if self._nvidia_optimizer is None:
                        self._nvidia_optimizer = NvidiaOptimizer()
                    self._nvidia_optimizer.restore(nvidia_backup)
                if fps_backup or nvidia_backup:
                    self._set_status("FPS settings restored")
        except Exception as e:
            logger.error(f"FPS restore error: {e}")

    # ------------------------------------------------------------------ Optimizer (TCP/DNS/Services)

    @pyqtSlot(dict)
    def _on_optimizer_apply(self, settings: dict):
        from core.settings_risk import filter_by_level
        from ui.widgets.risk_warning_dialog import RiskWarningDialog
        from PyQt5.QtWidgets import QDialog
        enabled_keys = [k for k, v in settings.items() if v]
        risky = filter_by_level(enabled_keys, min_level="MEDIUM")
        if risky:
            dlg = RiskWarningDialog(risky, parent=self)
            if dlg.exec_() == QDialog.Rejected:
                return
        try:
            self._apply_optimizer(settings)
            self.tab_optimizer.set_settings(settings)
            self.tab_optimizer.mark_applied(settings)
            self.tab_optimizer.show_apply_success()
            tcp_warning = getattr(self, "_optimizer_verify_warning", "")
            if tcp_warning:
                self._toast.show_message(tcp_warning, "warning", duration_ms=8000)
            else:
                self._toast.show_message("Network optimizations applied", "success")
            self._applied_settings["optimizer"] = settings
            self.tab_monitor.update_applied_settings(self._applied_settings)
        except Exception as e:
            logger.error(f"Optimizer apply failed: {e}")
            self.tab_optimizer.show_apply_error()
            self._toast.show_message("Optimizer apply failed", "error")

    def _apply_optimizer(self, settings: dict):
        from core.transaction import ApplyTransaction

        self._optimizer_verify_warning = ""
        tx = ApplyTransaction()

        # TCP
        if settings.get("tcp_no_delay") or settings.get("tcp_ack_freq") or settings.get("tcp_window_scale"):
            from core.network_optimizer import NetworkOptimizer
            if self._network_optimizer is None:
                self._network_optimizer = NetworkOptimizer()
            net_settings = dict(settings)
            net_settings["window_scaling"] = settings.get("tcp_window_scale")
            net_opt = self._network_optimizer
            tx.add_step(
                "TCP",
                lambda: net_opt.apply(net_settings),
                lambda backup: net_opt.restore(backup),
            )

        # DNS
        if settings.get("switch_dns") and settings.get("dns_provider"):
            from core.dns_switcher import DnsSwitcher
            if self._dns_switcher is None:
                self._dns_switcher = DnsSwitcher()
            _dns_name_map = {
                "OpenDNS 208.67.222.222": "opendns",
                "Cloudflare 1.1.1.1":     "cloudflare",
                "Google 8.8.8.8":         "google",
                "Quad9 9.9.9.9":          "quad9",
                "Custom":                 "custom",
            }
            provider_key = _dns_name_map.get(settings["dns_provider"],
                                              settings["dns_provider"].lower())
            dns = self._dns_switcher
            dns_primary = settings.get("dns_primary")
            dns_secondary = settings.get("dns_secondary")
            tx.add_step(
                "DNS",
                lambda: dns.apply(
                    provider_key,
                    custom_primary=dns_primary,
                    custom_secondary=dns_secondary,
                ),
                lambda backup: dns.restore(backup),
            )

        # Background killer
        if settings.get("pause_windows_update") or settings.get("pause_onedrive") or settings.get("pause_bits") or settings.get("pause_telemetry"):
            from core.background_killer import BackgroundKiller
            if self._background_killer is None:
                self._background_killer = BackgroundKiller()
            bk = self._background_killer
            tx.add_step(
                "Services",
                lambda: bk.apply(settings),
                lambda backup: self._restore_background_killer(backup),
            )

        # System Tweaks — MSI Mode / NDU / NetworkThrottlingIndex.
        # Each requires a reboot to take full effect; the apply writes
        # land immediately so the backup is recorded synchronously.
        if settings.get("force_msi_mode"):
            from core import system_tweaks
            tx.add_step(
                "MSI",
                lambda: system_tweaks.apply_msi_mode_all(),
                lambda backup: system_tweaks.restore_msi_mode(backup),
            )

        if settings.get("disable_ndu"):
            from core import system_tweaks
            tx.add_step(
                "NDU",
                lambda: system_tweaks.disable_ndu_service(),
                lambda backup: system_tweaks.restore_ndu_service(backup),
            )

        if settings.get("disable_network_throttling"):
            from core import system_tweaks
            tx.add_step(
                "Throttling",
                lambda: system_tweaks.disable_network_throttling(),
                lambda backup: system_tweaks.restore_network_throttling(backup),
            )

        # Execute all-or-nothing
        from core.transaction import TransactionError
        try:
            results = tx.execute()
        except TransactionError as exc:
            self._set_status(f"Apply failed at {exc.failed_step} — rolled back")
            raise RuntimeError(str(exc)) from exc

        # Record backups in state_guard only after all steps succeed
        if self.state_guard:
            if "TCP" in results:
                self.state_guard.record_tcp_backup(results["TCP"])
            if "DNS" in results:
                self.state_guard.record_dns_backup(results["DNS"])
            if "Services" in results:
                svc_backup = results["Services"]
                for svc in svc_backup.get("services_backup", []):
                    self.state_guard.add_paused_service(svc["name"])
                for pid in svc_backup.get("suspended_pids", []):
                    self.state_guard.add_suspended_pid(pid)
            if "MSI" in results:
                self.state_guard.record_msi_backup(results["MSI"])
            if "NDU" in results:
                self.state_guard.record_ndu_backup(results["NDU"])
            if "Throttling" in results:
                self.state_guard.record_throttling_backup(results["Throttling"])

        # Surface TCP read-back verification (mirrors the GPU / Wi-Fi pattern):
        # network_optimizer reports whether each registry write actually stuck.
        if "TCP" in results:
            from core import apply_report
            _usable, _tcp_msg = apply_report.summarize(
                results["TCP"].get("_verify", {}), "TCP"
            )
            if _tcp_msg:
                self._optimizer_verify_warning = _tcp_msg
                logger.warning("network apply verification: %s", _tcp_msg)

        # Reboot-required toast for the new System Tweaks group. Fire once,
        # only if any of the three actually ran this apply.
        system_tweaks_ran = any(k in results for k in ("MSI", "NDU", "Throttling"))
        if system_tweaks_ran:
            self._toast.show_message(
                "Reboot required for full effect of System Tweaks.",
                "warning",
                duration_ms=8000,
            )
            if "MSI" in results and results["MSI"].get("_access_denied"):
                self._toast.show_message(
                    "MSI Mode: some device writes were denied — may need SYSTEM-level permission.",
                    "warning",
                    duration_ms=8000,
                )

        self._set_status("All network optimizations applied")

    def _restore_background_killer(self, backup: dict):
        """Helper to reverse background_killer.apply() during rollback."""
        from core.background_killer import resume_service, resume_process
        for svc in backup.get("services_backup", []):
            try:
                resume_service(svc["name"])
            except Exception:
                pass
        for pid in backup.get("suspended_pids", []):
            try:
                resume_process(pid)
            except Exception:
                pass

    @pyqtSlot()
    def _on_optimizer_restore(self):
        self.tab_optimizer.clear_applied()
        self._applied_settings.pop("optimizer", None)
        self.tab_monitor.update_applied_settings(self._applied_settings)
        try:
            if self.state_guard:
                state = self.state_guard.get_state()

                # DNS
                dns_backup = state.get("dns_backup") or {}
                if dns_backup:
                    try:
                        from core.dns_switcher import DnsSwitcher
                        if self._dns_switcher is None:
                            self._dns_switcher = DnsSwitcher()
                        self._dns_switcher.restore(dns_backup)
                    except Exception as e:
                        logger.error(f"DNS restore error: {e}")

                # TCP
                tcp_backup = state.get("tcp_backup") or {}
                if tcp_backup:
                    try:
                        from core.network_optimizer import NetworkOptimizer
                        if self._network_optimizer is None:
                            self._network_optimizer = NetworkOptimizer()
                        self._network_optimizer.restore(tcp_backup)
                    except Exception as e:
                        logger.error(f"TCP restore error: {e}")

                # Background killer — resume services and suspended pids
                paused_services = state.get("paused_services") or []
                suspended_pids = state.get("suspended_pids") or []
                if paused_services or suspended_pids:
                    try:
                        from core.background_killer import resume_service, resume_process
                        for svc in paused_services:
                            try:
                                resume_service(svc)
                            except Exception:
                                pass
                        for pid in suspended_pids:
                            try:
                                resume_process(pid)
                            except Exception:
                                pass
                    except Exception as e:
                        logger.error(f"Services restore error: {e}")

                # System Tweaks — MSI / NDU / NetworkThrottlingIndex.
                # Targeted restores; mirrors the per-tab restore pattern
                # already used for DNS/TCP/services above.
                msi_backup = state.get("msi_backup") or {}
                if msi_backup:
                    try:
                        from core import system_tweaks
                        system_tweaks.restore_msi_mode(msi_backup)
                    except Exception as e:
                        logger.error(f"MSI restore error: {e}")

                ndu_backup = state.get("ndu_backup") or {}
                if ndu_backup:
                    try:
                        from core import system_tweaks
                        system_tweaks.restore_ndu_service(ndu_backup)
                    except Exception as e:
                        logger.error(f"NDU restore error: {e}")

                throttling_backup = state.get("throttling_backup") or {}
                if throttling_backup:
                    try:
                        from core import system_tweaks
                        system_tweaks.restore_network_throttling(throttling_backup)
                    except Exception as e:
                        logger.error(f"Throttling restore error: {e}")

                self._set_status("Network settings restored")
                self._toast.show_message("Network settings restored", "success")
        except Exception as e:
            logger.error(f"Optimizer restore error: {e}")

    # ------------------------------------------------------------------ RAM

    def _poll_free_ram(self):
        QThreadPool.globalInstance().start(_RamPollWorker(self._ram_signals))

    @pyqtSlot(int)
    def _on_ram_poll_reading(self, mb: int):
        self.tab_dashboard.set_free_ram(mb)

    @pyqtSlot()
    def _on_ram_optimize(self):
        self.tab_optimizer._free_ram_btn.setEnabled(False)
        self.tab_optimizer._free_ram_btn.setText("Working...")
        QThreadPool.globalInstance().start(_RamOptimizeWorker(self._ram_signals))

    @pyqtSlot(int)
    def _on_ram_optimize_done(self, freed_mb: int):
        self.tab_optimizer._free_ram_btn.setEnabled(True)
        self.tab_optimizer._free_ram_btn.setText("Free RAM Now")
        self.tab_optimizer.set_ram_freed(freed_mb)
        self._set_status(f"RAM freed: {freed_mb} MB")
        self._poll_free_ram()

    # ------------------------------------------------------------------ Bandwidth

    @pyqtSlot()
    def _on_bandwidth_refresh(self):
        try:
            from core.bandwidth_manager import BandwidthManager
            if self._bandwidth_manager is None:
                self._bandwidth_manager = BandwidthManager()
            processes = self._bandwidth_manager.get_running_processes()
            watch_set = self.process_watcher._watch_set if self.process_watcher else set()
            for proc in processes:
                proc["is_game"] = proc.get("name", "").lower() in watch_set
            self.tab_bandwidth.refresh_processes(processes)
        except Exception as e:
            logger.error(f"Bandwidth refresh error: {e}")

    @pyqtSlot(int, int)
    def _on_priority_change(self, pid: int, priority: int):
        try:
            from core.bandwidth_manager import BandwidthManager
            if self._bandwidth_manager is None:
                self._bandwidth_manager = BandwidthManager()
            self._bandwidth_manager.set_process_priority(pid, priority)
        except Exception as e:
            logger.warning(f"Priority change failed for PID {pid}: {e}")

    @pyqtSlot(int)
    def _on_process_suspend(self, pid: int):
        reply = QMessageBox.question(
            self, "Confirm Suspend",
            f"Suspend process PID {pid}? It will freeze until resumed.",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        if reply != QMessageBox.Yes:
            return
        try:
            from core.background_killer import BackgroundKiller
            if self._background_killer is None:
                self._background_killer = BackgroundKiller()
            self._background_killer.suspend_process(pid)
            self.tab_bandwidth.set_suspended(pid, True)
            self._on_bandwidth_refresh()
        except Exception as e:
            logger.warning(f"Suspend failed for PID {pid}: {e}")

    @pyqtSlot(int)
    def _on_process_resume(self, pid: int):
        try:
            from core.background_killer import BackgroundKiller
            if self._background_killer is None:
                self._background_killer = BackgroundKiller()
            self._background_killer.resume_process(pid)
            self.tab_bandwidth.set_suspended(pid, False)
            self._on_bandwidth_refresh()
        except Exception as e:
            logger.warning(f"Resume failed for PID {pid}: {e}")

    # ------------------------------------------------------------------ Profiles

    @pyqtSlot(str)
    def _on_profile_load(self, name: str):
        if not self.profile_manager:
            return
        try:
            profile = self.profile_manager.load_profile(name)
            self.profile_manager.set_active(name)
            self._apply_profile(profile)
            self.tab_dashboard.set_active_profile(name)
            profiles = self.profile_manager.list_profiles()
            self.tab_profiles.set_profiles(profiles, name)
            if self.tray:
                self.tray.update_profiles(profiles, name)
            self._set_status(f"Profile '{name}' loaded")
        except Exception as e:
            logger.error(f"Profile load error: {e}")

    def _apply_profile(self, profile: dict):
        """Apply all settings from a loaded profile to the UI tabs."""
        try:
            self.tab_wifi.set_settings(profile.get("wifi_optimizer", {}))
            self.tab_fps.set_settings(profile.get("fps_boost", {}))
            self.tab_optimizer.set_settings({
                **profile.get("tcp_optimizer", {}),
                **profile.get("dns", {}),
                **profile.get("background_killer", {}),
                **profile.get("system_tweaks", {}),
            })
            game_list = profile.get("game_list", [])
            if game_list:
                self.tab_settings.set_game_list(game_list)
        except Exception as e:
            logger.warning(f"Profile apply UI error: {e}")

    @pyqtSlot(str)
    def _on_profile_delete(self, name: str):
        if not self.profile_manager:
            return
        try:
            self.profile_manager.delete_profile(name)
            profiles = self.profile_manager.list_profiles()
            active = self.profile_manager.get_active().get("name", "")
            self.tab_profiles.set_profiles(profiles, active)
            if self.tray:
                self.tray.update_profiles(profiles, active)
        except Exception as e:
            logger.error(f"Profile delete error: {e}")

    @pyqtSlot()
    def _on_profile_new(self):
        from PyQt5.QtWidgets import QInputDialog
        name, ok = QInputDialog.getText(self, "New Profile", "Profile name:")
        if ok and name.strip():
            if not self.profile_manager:
                return
            try:
                default = self.profile_manager.load_profile("Default")
                default["name"] = name.strip()
                self.profile_manager.save_profile(name.strip(), default)
                profiles = self.profile_manager.list_profiles()
                active = self.profile_manager.get_active().get("name", "")
                self.tab_profiles.set_profiles(profiles, active)
                if self.tray:
                    self.tray.update_profiles(profiles, active)
            except Exception as e:
                logger.error(f"Profile create error: {e}")

    @pyqtSlot(str)
    def _on_profile_duplicate(self, source_name: str):
        from PyQt5.QtWidgets import QInputDialog
        name, ok = QInputDialog.getText(self, "Duplicate Profile", "New profile name:")
        if ok and name.strip():
            if not self.profile_manager:
                return
            try:
                source = self.profile_manager.load_profile(source_name)
                source["name"] = name.strip()
                self.profile_manager.save_profile(name.strip(), source)
                profiles = self.profile_manager.list_profiles()
                active = self.profile_manager.get_active().get("name", "")
                self.tab_profiles.set_profiles(profiles, active)
                if self.tray:
                    self.tray.update_profiles(profiles, active)
            except Exception as e:
                logger.error(f"Profile duplicate error: {e}")

    @pyqtSlot()
    def _on_profile_import(self):
        from PyQt5.QtWidgets import QFileDialog
        path, _ = QFileDialog.getOpenFileName(self, "Import Profile", "", "JSON Files (*.json)")
        if path and self.profile_manager:
            try:
                name = self.profile_manager.import_profile(path)
                profiles = self.profile_manager.list_profiles()
                active = self.profile_manager.get_active().get("name", "")
                self.tab_profiles.set_profiles(profiles, active)
                if self.tray:
                    self.tray.update_profiles(profiles, active)
                self._set_status(f"Imported profile: {name}")
            except Exception as e:
                QMessageBox.warning(self, "Import Failed", str(e))

    @pyqtSlot(str)
    def _on_profile_export(self, name: str):
        from PyQt5.QtWidgets import QFileDialog
        path, _ = QFileDialog.getSaveFileName(self, "Export Profile", f"{name}.json", "JSON Files (*.json)")
        if path and self.profile_manager:
            try:
                self.profile_manager.export_profile(name, path)
                self._set_status(f"Exported profile: {name}")
            except Exception as e:
                QMessageBox.warning(self, "Export Failed", str(e))

    # ------------------------------------------------------------------ Settings

    @pyqtSlot(dict)
    def _on_settings_changed(self, settings: dict):
        if self.ping_monitor:
            interval = settings.get("ping_interval_ms", 500)
            self.ping_monitor.set_interval(interval)
        if self.process_watcher:
            proc_interval = settings.get("proc_poll_interval_ms", 1500)
            self.process_watcher.set_poll_interval(proc_interval)
        self._auto_game_mode = settings.get("auto_game_mode", False)
        was_guard_enabled = self.__dict__.get("_stable_ping_guard_enabled", True)
        guard_enabled = settings.get("adaptive_mode", was_guard_enabled)
        self._stable_ping_guard_enabled = bool(guard_enabled)

        # The legacy mutation-advice engine stays disabled. The historical
        # adaptive_mode key now controls the read-only guard so existing
        # settings dictionaries remain compatible.
        self._adaptive_engine.enabled = False
        if not self._stable_ping_guard_enabled:
            self._stop_stable_ping_guard("disabled in Settings")
            self._recommendations.clear()
            self.tab_monitor.set_recommendations([])
        elif not was_guard_enabled and self.__dict__.get("_current_game"):
            self._start_stable_ping_guard(self._current_game)

    @pyqtSlot(list)
    def _on_game_list_changed(self, game_list: list):
        if self.process_watcher:
            self.process_watcher.set_game_list(game_list)

    @pyqtSlot()
    def _on_cs2_autoexec_clicked(self):
        """Resolve CS2's cfg dir, confirm overwrite if needed, write autoexec."""
        import os
        from core import cs2_paths
        from ui.widgets.cs2_autoexec_dialog import Cs2AutoexecDialog
        from PyQt5.QtWidgets import QDialog

        found = cs2_paths.find_cs2_install()
        if not found:
            self.tab_settings.set_cs2_status(
                "CS2 status: not detected in any Steam library.", ok=False
            )
            self._toast.show_message(
                "CS2 not found in any Steam library — install CS2 first.", "warning"
            )
            return

        cfg_dir, _exe_path = found
        existing = os.path.isfile(os.path.join(cfg_dir, "autoexec.cfg"))
        dlg = Cs2AutoexecDialog(cfg_dir, existing_autoexec=existing, parent=self)
        if dlg.exec_() != QDialog.Accepted:
            self._toast.show_message("CS2 autoexec write cancelled", "info")
            return

        ok, info = cs2_paths.write_autoexec(cfg_dir, overwrite=True)
        if ok:
            self.tab_settings.set_cs2_status(
                f"CS2 status: autoexec.cfg written to {cfg_dir}", ok=True
            )
            self._toast.show_message("CS2 autoexec.cfg written successfully.", "success")
        else:
            self.tab_settings.set_cs2_status(
                f"CS2 status: write failed ({info})", ok=False
            )
            self._toast.show_message(f"CS2 autoexec write failed: {info}", "warning")

    @pyqtSlot(str)
    def _on_host_changed(self, host: str):
        if self.ping_monitor:
            self.ping_monitor.set_host(host)
            # TabMonitor._on_apply already reset its own _prev_latency / _sum_ping
            # when the user clicked Apply in the Monitor tab, so don't re-trigger
            # tab_monitor.set_host() here — it would clobber that and refresh
            # the host label twice.
            self._reset_ping_stats_for_host_switch(host, reset_monitor_tab=False)

    # ------------------------------------------------------------------ Battery

    def _check_battery(self):
        try:
            import ctypes
            class SYSTEM_POWER_STATUS(ctypes.Structure):
                _fields_ = [
                    ("ACLineStatus", ctypes.c_byte),
                    ("BatteryFlag", ctypes.c_byte),
                    ("BatteryLifePercent", ctypes.c_byte),
                    ("SystemStatusFlag", ctypes.c_byte),
                    ("BatteryLifeTime", ctypes.c_ulong),
                    ("BatteryFullLifeTime", ctypes.c_ulong),
                ]
            sps = SYSTEM_POWER_STATUS()
            ctypes.windll.kernel32.GetSystemPowerStatus(ctypes.byref(sps))
            on_battery = sps.ACLineStatus == 0
            self.tab_dashboard.set_battery_warning(on_battery)
        except Exception:
            pass

    # ------------------------------------------------------------------ Health monitoring

    def _check_connectivity_health(self, loss_pct: float, jitter: float = 0.0) -> None:
        """Called every ping reading. Fires warning toasts for high loss or jitter spikes."""
        wifi = self._applied_settings.get("wifi", {})

        # Track consecutive jitter spikes (>30 ms) regardless of cooldown
        if jitter > 30.0:
            self._consecutive_jitter_spikes += 1
        else:
            self._consecutive_jitter_spikes = 0

        if self._health_alert_cooldown:
            return

        # Packet loss alert — lowered threshold to 8% (from 15%) to catch micro-drops
        if loss_pct >= 8.0:
            if wifi.get("minimize_roaming"):
                msg = (
                    "Packet loss detected — 'Minimize Roaming Aggressiveness' "
                    "may be causing brief disconnects during AP handoffs."
                )
                culprit = "minimize_roaming"
            elif wifi.get("prefer_6ghz"):
                msg = "Packet loss — 'Prefer 6 GHz Band' may be causing reconnects."
                culprit = "prefer_6ghz"
            else:
                return
            self._toast.show_message(msg, "warning", duration_ms=6000)
            self.tab_monitor.add_health_alert(msg, culprit_key=culprit)
            self._health_alert_cooldown = True
            self._health_alert_timer.start()
            return

        # Jitter spike alert — 3 consecutive readings >30 ms
        if self._consecutive_jitter_spikes >= 3:
            msg = (
                f"Jitter spike detected ({jitter:.0f} ms) — background traffic or "
                "Wi-Fi interference may be competing with game packets."
            )
            self._toast.show_message(msg, "warning", duration_ms=6000)
            self.tab_monitor.add_health_alert(msg)
            self._health_alert_cooldown = True
            self._health_alert_timer.start()

    def _poll_gpu_temp(self) -> None:
        """Fire nvidia-smi in a background thread (non-blocking)."""
        QThreadPool.globalInstance().start(_GpuTempPollWorker(self._gpu_temp_signals))

    @pyqtSlot(int)
    def _on_gpu_temp(self, temp: int) -> None:
        """Receive GPU temp result on the main thread (from background worker)."""
        if temp < 0:
            return
        if temp >= 85 and not self._gpu_throttle_alerted:
            msg = (
                f"GPU {temp}\u00b0C — thermal throttling may be causing FPS drops. "
                "Consider disabling 'NVIDIA Maximum Performance Mode'."
            )
            self._toast.show_message(msg, "warning", duration_ms=8000)
            self.tab_monitor.add_health_alert(msg, culprit_key="nvidia_max_perf")
            self._gpu_throttle_alerted = True
        elif temp < 80:
            self._gpu_throttle_alerted = False

    @pyqtSlot(str, str)
    def _on_recommendation_action(self, recommendation_id: str, action: str) -> None:
        """Apply or dismiss an Adaptive Advisor recommendation."""
        recommendation = self._recommendations.get(recommendation_id)
        if not recommendation:
            return

        if action == "dismiss":
            self._recommendations.remove(recommendation_id)
            self._adaptive_engine.mark_recommendation_handled(recommendation_id)
            self.tab_monitor.set_recommendations(self._recommendations.list())
            logger.info("Adaptive Advisor recommendation dismissed: %s", recommendation["title"])
            self._toast.show_message("Recommendation dismissed", "info")
            return

        if action != "apply":
            logger.warning("Unknown recommendation action '%s' for %s", action, recommendation_id)
            return

        try:
            self._apply_recommendation(recommendation)
        except Exception as exc:
            logger.error("Adaptive Advisor apply failed for %s: %s", recommendation_id, exc)
            self._toast.show_message(f"Could not apply recommendation: {exc}", "error")
            return

        self._recommendations.remove(recommendation_id)
        self._adaptive_engine.mark_recommendation_handled(recommendation_id)
        self.tab_monitor.set_recommendations(self._recommendations.list())
        logger.info("Adaptive Advisor recommendation applied: %s", recommendation["title"])
        self._toast.show_message(f"Applied: {recommendation['title']}", "success")

    def _apply_recommendation(self, recommendation: dict) -> None:
        from core.adaptive_advisor import merge_settings_patch

        target = recommendation.get("target")
        patch = recommendation.get("settings_patch") or {}
        if target == "wifi":
            settings = merge_settings_patch(self.tab_wifi.get_settings(), patch)
            backup = self._apply_wifi(settings)
            self.tab_wifi.set_settings(settings)
            self.tab_wifi.mark_applied(settings)
            self.tab_wifi.show_apply_success()
            self._applied_settings["wifi"] = settings
            self._maybe_restart_wifi_adapter(backup)
        elif target == "optimizer":
            settings = merge_settings_patch(self.tab_optimizer.get_settings(), patch)
            self._apply_optimizer(settings)
            self.tab_optimizer.set_settings(settings)
            self.tab_optimizer.mark_applied(settings)
            self.tab_optimizer.show_apply_success()
            self._applied_settings["optimizer"] = settings
        elif target == "fps":
            settings = merge_settings_patch(self.tab_fps.get_settings(), patch)
            self._apply_fps(settings)
            self.tab_fps.set_settings(settings)
            self.tab_fps.mark_applied(settings)
            self.tab_fps.show_apply_success()
            self._applied_settings["fps"] = settings
        else:
            raise ValueError(f"Unsupported recommendation target: {target}")

        self.tab_monitor.update_applied_settings(self._applied_settings)

    @pyqtSlot(str)
    def _on_disable_setting(self, key: str) -> None:
        """Quick-disable a setting: uncheck UI, restore that tab, re-apply without the key."""
        from core.settings_risk import get_risk
        risk = get_risk(key)
        tab_name = risk.get("tab") if risk else None
        tab_map = {
            "wifi": self.tab_wifi,
            "fps": self.tab_fps,
            "optimizer": self.tab_optimizer,
        }
        tab = tab_map.get(tab_name)
        if not tab:
            return

        # Uncheck the toggle in the UI
        tab.set_settings({key: False})

        # Get the current applied settings for this tab, remove the key
        current_applied = self._applied_settings.get(tab_name, {})
        if not current_applied:
            self._toast.show_message(f"'{risk.get('display', key)}' unchecked.", "info")
            return

        # Restore this tab's settings, then re-apply with the key disabled
        restore_map = {
            "wifi": self._on_wifi_restore,
            "fps": self._on_fps_restore,
            "optimizer": self._on_optimizer_restore,
        }
        apply_map = {
            "wifi": lambda s: self._apply_wifi(s),
            "fps": lambda s: self._apply_fps(s),
            "optimizer": lambda s: self._apply_optimizer(s),
        }
        try:
            # Restore current tab settings
            restore_fn = restore_map.get(tab_name)
            if restore_fn:
                restore_fn()

            # Re-apply with the problematic key disabled
            new_settings = dict(current_applied)
            new_settings[key] = False
            apply_fn = apply_map.get(tab_name)
            if apply_fn:
                result = apply_fn(new_settings)
                self._applied_settings[tab_name] = new_settings
                self.tab_monitor.update_applied_settings(self._applied_settings)
                if tab_name == "wifi" and isinstance(result, dict):
                    self._maybe_restart_wifi_adapter(result)

            display = risk.get("display", key)
            self._toast.show_message(f"'{display}' disabled and settings re-applied.", "success")
        except Exception as e:
            logger.error(f"Quick-disable of '{key}' failed: {e}")
            self._toast.show_message(f"Could not disable '{key}': {e}", "error")

    # ------------------------------------------------------------------ Misc

    def _set_status(self, msg: str):
        self._status_label.setText(msg)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, "_toast"):
            self._toast._reposition()

    def closeEvent(self, event: QCloseEvent):
        """Hide to tray instead of closing."""
        event.ignore()
        self.hide()
