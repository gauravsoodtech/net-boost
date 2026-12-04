"""
ui/main_window.py
NetBoost 3: three screens (Check, Live, Settings) and the game session logic.

Rules: never touch the game process, never change anything during a match,
and never block the Qt thread (slow work runs on the thread pool as a Task).
"""
import datetime
import functools
import logging

from PyQt5.QtCore import QObject, QRunnable, QThread, QThreadPool, QTimer, pyqtSignal
from PyQt5.QtWidgets import (QApplication, QHBoxLayout, QMainWindow, QScrollArea, QTabWidget,
                             QVBoxLayout, QWidget)

from core import app_settings, autostart, match_check, network_diagnostics, session_report, wifi_fix
from core.ping_monitor import PingMonitor
from core.process_watcher import ProcessWatcher
from core.stable_ping_guard import SUPPORTED_GAMES, EventKind, GuardState, StablePingGuard
from ui.tab_check import TabCheck, wifi_buttons
from ui.tab_live import TabLive, guard_text
from ui.tab_settings import TabSettings
from ui.tray_icon import TrayIcon
from ui.widgets.common import fade_in, label
from ui.widgets.status_toast import StatusToast

log = logging.getLogger(__name__)

PING_INTERVAL_MS = 500          # StablePingGuard is tuned for two readings a second
ROUTER_INTERVAL_MS = 1000
GAME_NAMES = {"valorant-win64-shipping.exe": "VALORANT", "cs2.exe": "CS2"}
EVENT_KINDS = {EventKind.SPIKE_BURST: "spike", EventKind.LOSS_BURST: "loss",
               EventKind.TARGET_UNAVAILABLE: "outage"}         # RECOVERED is not a problem
LAUNCH_SKIP = {"wifi_settings"}     # can't be fixed during a match, so no popup for it at launch


class TaskSignals(QObject):
    done = pyqtSignal(object)
    progress = pyqtSignal(str)


class Task(QRunnable):
    """Runs fn() on the thread pool, then emits its result (or the exception it raised)."""

    def __init__(self, fn, signals: TaskSignals):
        super().__init__()
        self._fn, self._signals = fn, signals

    def run(self):
        try:
            result = self._fn()
        except Exception as exc:        # shown in the UI; a pool thread must never die
            log.exception("Background task failed")
            result = exc
        try:
            self._signals.done.emit(result)
        except RuntimeError:            # the window is already gone
            pass


def _autostart_state(on=None):
    """Turn Start with Windows on or off (None: only read it).

    Returns (the real state afterwards, error text or None).
    """
    error = None
    if on is not None:
        try:
            (autostart.enable if on else autostart.disable)()
        except Exception as exc:
            log.warning("Start with Windows change failed: %s", exc)
            error = str(exc)
    return autostart.is_enabled(), error


class MainWindow(QMainWindow):
    def __init__(self, settings: dict, version: str = "3.0",
                 settings_path: str = app_settings.SETTINGS_PATH,
                 reports_dir: str = session_report.REPORTS_DIR,
                 wifi_backup: str = wifi_fix.BACKUP_PATH):
        super().__init__()
        self.settings = settings
        self._settings_path = settings_path
        self._reports_dir = reports_dir
        self._wifi_backup = wifi_backup
        self.guard = StablePingGuard()
        self.recorder = None            # SessionRecorder while Valorant or CS2 runs
        self.router_monitor = None      # pings the router during a game session
        self.running_games = set()
        self._check_items = None
        self._notify_check = False      # the next check result came from a game launch
        self._timeouts = 0
        self._quitting = False
        self._told_tray = False
        self._pool = QThreadPool.globalInstance()
        self._busy = set()
        self._signals = {}
        for kind, handler in (("check", self._on_check_done), ("wifi", self._on_wifi_done),
                              ("diagnose", self._on_diagnose_done), ("gateway", self._on_gateway),
                              ("autostart", self._on_autostart_done)):
            signals = TaskSignals(self)
            signals.done.connect(functools.partial(self._finish, kind, handler))
            self._signals[kind] = signals

        self.ping_monitor = PingMonitor(settings["ping_host"], PING_INTERVAL_MS, parent=self)
        self.process_watcher = ProcessWatcher(sorted(SUPPORTED_GAMES), 1500, parent=self)
        self.ping_monitor.reading.connect(self.on_ping_reading)
        self.process_watcher.game_launched.connect(self.on_game_launched)
        self.process_watcher.game_exited.connect(self.on_game_exited)

        self.setWindowTitle("NetBoost")
        self.resize(880, 760)
        self.setMinimumSize(780, 660)
        central = QWidget()
        central.setObjectName("centralWidget")
        root = QVBoxLayout(central)
        root.setContentsMargins(16, 12, 16, 16)
        root.setSpacing(10)
        head = QHBoxLayout()
        head.addWidget(label("NETBOOST", "titleLabel"))
        head.addWidget(label("Stable ping for Valorant", "subtitleLabel"))
        head.addStretch(1)
        root.addLayout(head)

        self.check = TabCheck()
        self.live = TabLive(settings["ping_host"], reports_dir)
        self.settings_tab = TabSettings(settings["ping_host"], version)
        self.tabs = QTabWidget()
        # Long check results scroll instead of being cut off in a small window. Live
        # stays out: in a scroll area its graph would take its full height.
        check_area = QScrollArea()
        check_area.setWidgetResizable(True)
        check_area.setWidget(self.check)
        for page, name in ((check_area, "Check"), (self.live, "Live"), (self.settings_tab, "Settings")):
            self.tabs.addTab(page, name)
        self.tabs.currentChanged.connect(lambda index: fade_in(self.tabs.widget(index)))
        root.addWidget(self.tabs, 1)
        self.setCentralWidget(central)
        self._toast = StatusToast(self)
        self.tray = TrayIcon(self)

        self.check.run_requested.connect(self.run_check)
        self.check.fix_requested.connect(self.fix_wifi)
        self.check.undo_requested.connect(self.undo_wifi)
        self.live.diagnose_requested.connect(self.diagnose)
        self._signals["diagnose"].progress.connect(self.live.set_diagnose_progress)
        self.settings_tab.autostart_toggled.connect(self.set_autostart)
        self.settings_tab.host_saved.connect(self.save_host)
        self.tray.show_requested.connect(self.show_screen)
        self.tray.check_requested.connect(self.run_check)
        self.tray.quit_requested.connect(self.quit)

        self._render_guard()
        self._refresh_wifi_buttons()
        latest = session_report.latest(reports_dir)
        if latest:
            self.live.show_report(latest)

    # ── lifecycle ────────────────────────────────────────────────────────────
    def start(self) -> None:
        """Start the background work. main.py calls this; tests do not."""
        self.ping_monitor.start()
        self.process_watcher.start()
        self._start("autostart", _autostart_state)
        QTimer.singleShot(3000, self._startup_check)

    def _startup_check(self) -> None:
        if self._check_items is None:
            self.run_check()

    def shutdown(self) -> None:
        """Stop every thread. A match that is still running gets its report saved."""
        if self.guard.is_active:
            self._end_session(notify=False)
        threads = self.findChildren(QThread)
        for thread in threads:
            thread.stop()
        for thread in threads:
            thread.wait(3000)

    def quit(self) -> None:
        self._quitting = True
        QApplication.quit()

    def closeEvent(self, event) -> None:
        if self._quitting:
            event.accept()
            return
        event.ignore()                  # closing the window keeps NetBoost in the tray
        self.hide()
        if not self._told_tray:
            self._told_tray = True
            self.tray.notify("NetBoost is still running",
                             "It waits for Valorant in the tray. Right-click the tray icon to quit.")

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._toast._reposition()

    def show_screen(self, name: str = "") -> None:
        screens = ["check", "live", "settings"]       # tab order
        if name in screens:
            self.tabs.setCurrentIndex(screens.index(name))
        self.showNormal()
        self.raise_()
        self.activateWindow()

    # ── background tasks ─────────────────────────────────────────────────────
    def _start(self, kind: str, fn) -> bool:
        """Run fn on the thread pool unless a task of the same kind is still running."""
        if kind in self._busy:
            return False
        self._busy.add(kind)
        self._pool.start(Task(fn, self._signals[kind]))
        return True

    def _finish(self, kind: str, handler, result) -> None:
        self._busy.discard(kind)
        handler(result)

    # ── ping ─────────────────────────────────────────────────────────────────
    def on_ping_reading(self, host: str, latency_ms: float, timed_out: bool) -> None:
        if host.lower() != self.ping_monitor.host.lower():
            return                      # a reading for the old target, from before Save
        latency = None if timed_out else latency_ms
        self.live.add_reading(latency)
        if self.guard.is_active:
            self.recorder.add_edge(latency, timed_out)
            for event in self.guard.observe(host, latency, timed_out):
                if event.kind in EVENT_KINDS:
                    self.recorder.add_event(EVENT_KINDS[event.kind])
            self._render_guard()
        self._timeouts = self._timeouts + 1 if timed_out else 0
        if self._timeouts >= 3 or self.guard.snapshot().state is GuardState.DEGRADED:
            self.tray.set_state("red", "NetBoost: ping problems right now")
        else:
            self.tray.set_state("green", "NetBoost: ping OK")

    def on_router_reading(self, host: str, latency_ms: float, timed_out: bool) -> None:
        if self.recorder is None or self.router_monitor is None or host != self.router_monitor.host:
            return
        self.recorder.add_router(latency_ms, timed_out)
        self.live.set_router(None if timed_out else latency_ms)

    def _render_guard(self) -> None:
        self.live.set_guard(*guard_text(self.guard.snapshot(), self.guard.config.warmup_successes))

    # ── game sessions ────────────────────────────────────────────────────────
    def on_game_launched(self, exe: str) -> None:
        self.running_games.add(exe)
        self._refresh_wifi_buttons()
        if exe in SUPPORTED_GAMES and not self.guard.is_active:
            host = self.ping_monitor.host
            self.guard.start_session(exe, host)
            self.recorder = session_report.SessionRecorder(GAME_NAMES.get(exe, exe), host)
            self._render_guard()
            self._start("gateway", network_diagnostics.get_default_gateway)
            self._notify_check = True
            self.run_check()

    def on_game_exited(self, exe: str) -> None:
        self.running_games.discard(exe)
        self._refresh_wifi_buttons()
        if self.guard.is_active and self.guard.snapshot().game == exe:
            self._end_session()

    def _on_gateway(self, ip) -> None:
        if self.recorder is None or not isinstance(ip, str) or not ip:
            return                      # the game closed, or no router found (the report says so)
        self.recorder.router_ip = ip
        self._stop_router()
        self.router_monitor = PingMonitor(ip, ROUTER_INTERVAL_MS, parent=self)
        self.router_monitor.reading.connect(self.on_router_reading)
        self.router_monitor.start()

    def _stop_router(self) -> None:
        monitor, self.router_monitor = self.router_monitor, None
        if monitor is not None:
            # No wait() here: a ping in flight can take 2 s. Qt deletes it once it ends.
            monitor.finished.connect(monitor.deleteLater)
            monitor.stop()

    def _end_session(self, notify: bool = True) -> None:
        self._stop_router()
        report = self.recorder.build()
        self.guard.stop_session()
        self.recorder = None
        self._render_guard()
        self.live.clear_router()
        if report is None:
            log.info("Game session too short for a match report")
            return
        try:
            path = session_report.save(report, self._reports_dir)
        except OSError as exc:
            log.exception("Could not save the match report")
            self._toast.show_message(f"Could not save the match report: {exc}", "error", 6000)
            return
        log.info("Match report saved: %s", path)
        self.live.show_report(path)
        if notify:
            self.tray.notify("Match report ready", report["verdict"], "live")

    # ── check ────────────────────────────────────────────────────────────────
    def run_check(self) -> None:
        if self._start("check", match_check.gather):
            self.check.set_busy(True)

    def _on_check_done(self, items) -> None:
        self.check.set_busy(False)
        notify, self._notify_check = self._notify_check, False
        if isinstance(items, Exception):
            self._toast.show_message(f"The check failed: {items}", "error", 6000)
            return
        self._check_items = items
        self.check.show_results(items, datetime.datetime.now())
        self._refresh_wifi_buttons()
        problems = [i.title for i in items
                    if i.status in (match_check.BAD, match_check.WARN) and i.key not in LAUNCH_SKIP]
        if notify and problems:
            self.tray.notify("Before your match", ". ".join(problems) + ".", "check")

    # ── Wi-Fi fix ────────────────────────────────────────────────────────────
    def _wifi_status(self):
        for item in self._check_items or ():
            if item.key == "wifi_settings":
                return item.status
        return None

    def _refresh_wifi_buttons(self) -> None:
        has_backup = bool(wifi_fix.load_backup(self._wifi_backup))
        self.check.set_wifi(*wifi_buttons(self._wifi_status(), bool(self.running_games),
                                          "wifi" in self._busy, has_backup))

    def fix_wifi(self) -> None:
        self._change_wifi(wifi_fix.fix)

    def undo_wifi(self) -> None:
        self._change_wifi(wifi_fix.undo)

    def _change_wifi(self, action) -> None:
        if self.running_games:
            return                      # the buttons are off during a game too; this is the hard stop
        backup = self._wifi_backup
        if self._start("wifi", lambda: action(backup)):
            self._refresh_wifi_buttons()

    def _on_wifi_done(self, result) -> None:
        self._refresh_wifi_buttons()
        if isinstance(result, Exception):
            self._toast.show_message(f"Wi-Fi was not changed: {result}", "error", 7000)
            return
        if result["failed"]:
            names = ", ".join(wifi_fix.SETTINGS[k][0] for k in result["failed"])
            self._toast.show_message(f"Your Wi-Fi card did not keep: {names}", "warning", 7000)
        elif result["changed"]:
            self._toast.show_message("Done. Wi-Fi settings changed.", "success", 5000)
        else:
            self._toast.show_message("Nothing needed changing.", "info")
        QTimer.singleShot(12000, self.run_check)     # check again once Wi-Fi has reconnected

    # ── diagnose ─────────────────────────────────────────────────────────────
    def diagnose(self) -> None:
        progress = self._signals["diagnose"].progress.emit
        # pid 0: never open the game process. Vanguard hides its connections anyway.
        if self._start("diagnose", lambda: network_diagnostics.diagnose(0, progress)):
            self.live.set_diagnosing(True)

    def _on_diagnose_done(self, result) -> None:
        self.live.set_diagnosing(False)
        if isinstance(result, Exception):
            self.live.show_diagnosis(f"Diagnose failed: {result}")
        else:
            self.live.show_diagnosis(result["verdict"])

    # ── settings ─────────────────────────────────────────────────────────────
    def set_autostart(self, on: bool) -> None:
        if self._start("autostart", lambda: _autostart_state(on)):
            self.settings_tab.set_autostart_busy(True)

    def _on_autostart_done(self, result) -> None:
        self.settings_tab.set_autostart_busy(False)
        if isinstance(result, Exception):
            self._toast.show_message(f"Could not read Start with Windows: {result}", "error", 6000)
            return
        enabled, error = result
        self.settings_tab.set_autostart(enabled)
        if error:
            self._toast.show_message(f"Start with Windows did not change: {error}", "error", 7000)

    def save_host(self, host: str) -> None:
        host = host.strip()
        if self.guard.is_active:
            self._toast.show_message("Change the ping target after the match.", "warning", 5000)
            return
        if not app_settings.is_valid_host(host):
            self._toast.show_message("That is not a valid address. Example: 1.1.1.1", "error", 5000)
            return
        try:
            app_settings.save({**self.settings, "ping_host": host}, self._settings_path)
        except OSError as exc:
            self._toast.show_message(f"Could not save: {exc}", "error", 6000)
            return
        self.settings["ping_host"] = host
        self.ping_monitor.set_host(host)
        self.live.set_host(host)
        self._toast.show_message(f"Now pinging {host}.", "success")
