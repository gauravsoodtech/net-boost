"""MainWindow flows with fakes: no threads, no PowerShell, no real pings."""
import pytest
from PyQt5.QtCore import QThread, pyqtSignal
from PyQt5.QtWidgets import QLabel

from core import app_settings, session_report
from core import match_check as mc
from core.stable_ping_guard import EventKind, GuardSnapshot, GuardState
from ui import main_window as mw
from ui.tab_check import wifi_buttons
from ui.tab_live import guard_text

VALORANT = "valorant-win64-shipping.exe"
CHECK_ITEMS = [
    mc.CheckItem("power", mc.BAD, "On battery (43%)", "Plug in the charger."),
    mc.CheckItem("ghelper", mc.OK, "G-Helper: Turbo", ""),
    mc.CheckItem("wifi_settings", mc.WARN, "2 Wi-Fi settings can be better", "Press Fix Wi-Fi."),
]


class FakeMonitor(QThread):
    """A PingMonitor that never starts a thread."""
    reading = pyqtSignal(str, float, bool)

    def __init__(self, host, interval_ms=500, parent=None):
        super().__init__(parent)
        self.host, self.running, self.stopped = host, False, False

    def start(self):
        self.running = True

    def stop(self):
        self.stopped = True

    def set_host(self, host):
        self.host = host


class SyncPool:
    """Runs each Task right away on this thread, so results arrive before start() returns."""

    def start(self, task):
        task.run()


@pytest.fixture
def window(qt_app, tmp_path, monkeypatch):
    monkeypatch.setattr(mw, "PingMonitor", FakeMonitor)
    monkeypatch.setattr(mw.network_diagnostics, "get_default_gateway", lambda: "192.168.1.254")
    monkeypatch.setattr(mw.match_check, "gather", lambda: CHECK_ITEMS)
    win = mw.MainWindow({"ping_host": "1.1.1.1"}, settings_path=str(tmp_path / "settings.json"),
                        reports_dir=str(tmp_path / "reports"),
                        wifi_backup=str(tmp_path / "wifi_backup.json"))
    win._pool = SyncPool()
    win.notes, win.toasts = [], []
    monkeypatch.setattr(win.tray, "notify", lambda *args: win.notes.append(args))
    monkeypatch.setattr(win._toast, "show_message",
                        lambda msg, kind="info", ms=3000: win.toasts.append((kind, msg)))
    yield win
    win.deleteLater()


def _feed(win, n, ms=20.0):
    for _ in range(n):
        win.on_ping_reading("1.1.1.1", ms, False)


def test_check_results_replace_the_placeholder(window):
    window.run_check()
    assert window.check.results.layout().count() == len(CHECK_ITEMS)
    texts = [lbl.text() for lbl in window.check.results.findChildren(QLabel)]
    assert "Not checked yet. Press Run check." not in texts and "On battery (43%)" in texts


def test_ping_reading_updates_live_and_ignores_the_old_host(window):
    window.on_ping_reading("8.8.8.8", 99.0, False)          # not the current target
    assert window.live.ping.value.text() == "--"
    window.on_ping_reading("1.1.1.1", 23.4, False)
    assert window.live.ping.value.text() == "23"
    window.on_ping_reading("1.1.1.1", -1.0, True)
    assert window.live.ping.value.text() == "lost"
    assert window.live.loss.value.text() == "50%"


def test_a_match_gets_a_report_that_blames_the_right_side(window, tmp_path):
    window.on_game_launched(VALORANT)
    assert window.guard.is_active and window.recorder.router_ip == "192.168.1.254"
    assert window.router_monitor.running
    assert not window.check.fix_btn.isEnabled()                 # never change anything mid-match
    title, message, screen = window.notes[-1]
    assert (title, screen) == ("Before your match", "check")
    assert "On battery" in message and "Wi-Fi settings" not in message

    for _ in range(40):
        window.on_router_reading("192.168.1.254", 3.0, False)
    _feed(window, 40)                   # learn the normal ping
    _feed(window, 6, ms=250.0)          # a spike burst while the router stays fast
    _feed(window, 30)
    router = window.router_monitor
    window.on_game_exited(VALORANT)

    assert not window.guard.is_active and router.stopped and window.router_monitor is None
    with open(session_report.latest(str(tmp_path / "reports")), encoding="utf-8") as f:
        text = f.read()
    assert "Game: VALORANT" in text and "Problems: 1" in text
    assert "ping spike: past your router" in text
    assert window.notes[-1][0] == "Match report ready" and window.notes[-1][2] == "live"
    assert window.check.fix_btn.isEnabled()                     # game closed: Fix is back
    assert window.live.report_text.text().startswith("The connection was steady")   # one spike is normal


def test_wifi_fix_is_blocked_during_a_game(window, monkeypatch, tmp_path):
    calls = []
    monkeypatch.setattr(mw.wifi_fix, "fix",
                        lambda path: calls.append(path) or {"ok": True, "changed": {}, "failed": {}})
    window.run_check()
    assert window.check.fix_btn.isEnabled()
    window.on_game_launched(VALORANT)
    window.fix_wifi()
    assert calls == []
    window.on_game_exited(VALORANT)                             # too short for a report
    assert session_report.latest(str(tmp_path / "reports")) is None
    window.fix_wifi()
    assert calls == [str(tmp_path / "wifi_backup.json")]
    assert window.toasts[-1] == ("info", "Nothing needed changing.")


def test_save_host(window, tmp_path):
    window.save_host("not valid!")
    assert window.toasts[-1][0] == "error" and window.ping_monitor.host == "1.1.1.1"
    window.save_host(" 8.8.8.8 ")
    assert window.ping_monitor.host == "8.8.8.8"
    assert len(window.live.graph.scene().items()) > 1           # the reset kept the plots
    assert app_settings.load(str(tmp_path / "settings.json"))["ping_host"] == "8.8.8.8"
    window.on_game_launched(VALORANT)
    window.save_host("1.0.0.1")                                 # not during a match
    assert window.toasts[-1][0] == "warning" and window.ping_monitor.host == "8.8.8.8"


def test_shutdown_mid_match_saves_the_report_quietly(window, tmp_path):
    window.on_game_launched(VALORANT)
    _feed(window, 70)
    window.shutdown()
    assert session_report.latest(str(tmp_path / "reports"))
    assert window.notes[-1][0] == "Before your match"           # no popup while quitting


def test_close_hides_to_the_tray_and_says_so_once(window):
    window.close()
    window.close()
    assert [note[0] for note in window.notes] == ["NetBoost is still running"]
    window.show_screen("live")                                  # a tray message click
    assert window.isVisible() and window.tabs.currentIndex() == 1


def test_wifi_buttons():
    assert wifi_buttons(mc.WARN, False, False, False)[:2] == (True, False)
    assert wifi_buttons(mc.WARN, True, False, True)[:2] == (False, False)      # game running
    assert wifi_buttons(mc.WARN, False, True, True)[:2] == (False, False)      # busy
    can_fix, can_undo, note = wifi_buttons(mc.OK, False, False, True)
    assert (can_fix, can_undo) == (False, True) and "Undo" in note
    assert "could not read" in wifi_buttons(mc.UNKNOWN, False, False, False)[2]
    assert "Run the check" in wifi_buttons(None, False, False, False)[2]


def test_guard_text():
    def snap(state, baseline=None, loss=0.0, count=0, condition=None):
        return GuardSnapshot(state, "cs2.exe", "1.1.1.1", baseline, None, loss, count, condition)

    assert guard_text(snap(GuardState.IDLE), 20)[0] == "idle"
    assert "5 of 20" in guard_text(snap(GuardState.WARMING, count=5), 20)[1]
    assert guard_text(snap(GuardState.MONITORING, 21.6), 20) == ("stable", "ping is stable (normal 22 ms).")
    down = snap(GuardState.DEGRADED, 20.0, condition=EventKind.TARGET_UNAVAILABLE)
    assert guard_text(down, 20)[0] == "unavailable"
    lossy = snap(GuardState.DEGRADED, 20.0, loss=30.0, condition=EventKind.LOSS_BURST)
    assert "30%" in guard_text(lossy, 20)[1]
    assert "spiking" in guard_text(snap(GuardState.DEGRADED, 20.0, condition=EventKind.SPIKE_BURST), 20)[1]
