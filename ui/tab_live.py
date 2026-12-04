"""
ui/tab_live.py
The Live screen: ping badges and graph, Stable Ping Guard, Diagnose Ping and
the last match report. It only shows things; MainWindow feeds it.
"""
import os
from collections import deque

from PyQt5.QtCore import Qt, pyqtSignal
from PyQt5.QtWidgets import QFrame, QHBoxLayout, QPushButton, QVBoxLayout, QWidget

from core.session_report import leg_stats
from core.stable_ping_guard import EventKind, GuardState
from ui.widgets.common import card, fade_in, label
from ui.widgets.ping_graph import PingGraph

WINDOW = 20         # readings (10 s at 2 per second) behind the jitter and loss badges
GOOD, MEH, BAD, DIM = "#10B981", "#F59E0B", "#EF4444", "#9CA3AF"
GUARD_COLORS = {    # background, text, border
    "idle": ("#102330", "#4fc3f7", "#28556c"),
    "warming": ("#2d2608", "#ffeb3b", "#756516"),
    "stable": ("#102816", "#4caf50", "#296b34"),
    "degraded": ("#321414", "#ff6b6b", "#8a3030"),
    "unavailable": ("#2d210f", "#ff9800", "#805620"),
}


def guard_text(snap, warmup: int):
    """(color key, sentence) for a StablePingGuard snapshot."""
    if snap.state is GuardState.IDLE:
        return "idle", "starts by itself when Valorant or CS2 starts."
    if snap.state is GuardState.WARMING:
        return "warming", f"learning your normal ping ({min(snap.sample_count, warmup)} of {warmup})..."
    normal = f"normal {snap.baseline_ms:.0f} ms" if snap.baseline_ms is not None else "no normal yet"
    if snap.state is GuardState.MONITORING:
        return "stable", f"ping is stable ({normal})."
    if snap.condition is EventKind.TARGET_UNAVAILABLE:
        return "unavailable", f"no replies from {snap.host}. The internet may be down."
    if snap.condition is EventKind.LOSS_BURST:
        return "degraded", f"packets are being lost ({snap.recent_loss_pct:.0f}% lately, {normal})."
    return "degraded", f"ping is spiking ({normal})."


def _color(value: float, good: float, meh: float) -> str:
    return GOOD if value <= good else MEH if value <= meh else BAD


class _Badge(QFrame):
    """A big number with a small label under it."""

    def __init__(self, name: str):
        super().__init__()
        self.setObjectName("card")
        box = QVBoxLayout(self)
        box.setContentsMargins(12, 10, 12, 10)
        box.setSpacing(0)
        self.value = label("--")
        self.value.setAlignment(Qt.AlignCenter)
        caption = label(name, "dimLabel")
        caption.setAlignment(Qt.AlignCenter)
        box.addWidget(self.value)
        box.addWidget(caption)
        self.set("--", DIM)

    def set(self, text: str, color: str) -> None:
        self.value.setText(text)
        # Font size goes in the style sheet: the app style sheet overrides setFont().
        self.value.setStyleSheet(f"color: {color}; font-size: 24px; font-weight: 700;")


class TabLive(QWidget):
    diagnose_requested = pyqtSignal()

    def __init__(self, host: str, reports_dir: str, parent=None):
        super().__init__(parent)
        self._reports_dir = reports_dir
        self._report_path = None
        self._recent = deque(maxlen=WINDOW)     # latency in ms, None = no reply
        self._last_ms = 0.0
        self._guard = None

        root = QVBoxLayout(self)
        root.setContentsMargins(20, 18, 20, 18)
        root.setSpacing(12)
        head = QHBoxLayout()
        head.addWidget(label("Live", "titleLabel"))
        head.addStretch(1)
        self.host_lbl = label("", "dimLabel")
        head.addWidget(self.host_lbl, 0, Qt.AlignBottom)
        root.addLayout(head)

        badges = QHBoxLayout()
        badges.setSpacing(10)
        self.ping, self.jitter = _Badge("Ping (ms)"), _Badge("Jitter (ms)")
        self.loss, self.router = _Badge("Loss (last 10 s)"), _Badge("Router (ms)")
        for badge in (self.ping, self.jitter, self.loss, self.router):
            badges.addWidget(badge)
        root.addLayout(badges)

        self.guard_lbl = label(wrap=True)
        root.addWidget(self.guard_lbl)

        self.graph = PingGraph()
        self.graph.setMinimumHeight(190)
        root.addWidget(self.graph, 1)

        bottom = QHBoxLayout()
        bottom.setSpacing(10)
        self.diag_card = card()
        top = QHBoxLayout()
        top.addWidget(label("Diagnose ping", "subtitleLabel"), 1)
        self.diag_btn = QPushButton("Diagnose")
        self.diag_btn.clicked.connect(self.diagnose_requested)
        top.addWidget(self.diag_btn)
        self.diag_card.layout().addLayout(top)
        self.diag_text = label("Finds where lag comes from: your Wi-Fi, your internet line, or the "
                               "route to the game server. Takes up to a minute.", wrap=True)
        self.diag_card.layout().addWidget(self.diag_text)
        self.diag_card.layout().addStretch(1)
        bottom.addWidget(self.diag_card, 1)

        self.report_card = card()
        top = QHBoxLayout()
        top.addWidget(label("Last match report", "subtitleLabel"), 1)
        self.open_btn = QPushButton("Open")
        self.open_btn.setEnabled(False)
        self.open_btn.clicked.connect(lambda: self._report_path and os.startfile(self._report_path))
        folder_btn = QPushButton("Folder")
        folder_btn.clicked.connect(self._open_folder)
        top.addWidget(self.open_btn)
        top.addWidget(folder_btn)
        self.report_card.layout().addLayout(top)
        self.report_text = label("No report yet. Play a match and the report shows here "
                                 "when the game closes.", wrap=True)
        self.report_card.layout().addWidget(self.report_text)
        self.report_card.layout().addStretch(1)
        bottom.addWidget(self.report_card, 1)
        root.addLayout(bottom)

        for text in (self.diag_text, self.report_text):
            text.setStyleSheet(f"color: {DIM};")
        self.set_host(host)

    # ── ping ──
    def set_host(self, host: str) -> None:
        self.host_lbl.setText(f"Pinging {host} twice a second")
        self._recent.clear()
        self._last_ms = 0.0
        self.graph.reset()

    def add_reading(self, latency) -> None:
        """One ping result: latency in ms, or None when there was no reply."""
        self._recent.append(latency)
        stats = leg_stats([(0, ms) for ms in self._recent])
        jitter, loss = stats["jitter"] or 0.0, stats["loss_pct"]
        if latency is None:
            self.ping.set("lost", BAD)
        else:
            self._last_ms = latency
            self.ping.set(f"{latency:.0f}", _color(latency, 60, 100))
        self.jitter.set(f"{jitter:.1f}", _color(jitter, 10, 25))
        self.loss.set(f"{loss:.0f}%", _color(loss, 0, 5))      # one lost ping in 20 is amber
        # A lost ping keeps the line flat; the red loss area below shows the loss.
        self.graph.add_reading(self._last_ms, jitter, loss)

    def set_router(self, latency) -> None:
        if latency is None:
            self.router.set("lost", BAD)
        else:
            self.router.set(f"{latency:.0f}", _color(latency, 10, 30))

    def clear_router(self) -> None:
        self.router.set("--", DIM)

    def set_guard(self, key: str, text: str) -> None:
        if (key, text) == self._guard:      # skip: set_guard runs on every ping
            return
        self._guard = (key, text)
        bg, fg, border = GUARD_COLORS[key]
        self.guard_lbl.setText(f"Stable Ping Guard: {text}")
        self.guard_lbl.setStyleSheet(f"background: {bg}; color: {fg}; border: 1px solid {border}; "
                                     "border-radius: 10px; padding: 8px 12px; font-weight: 600;")

    # ── diagnose ──
    def set_diagnosing(self, busy: bool) -> None:
        self.diag_btn.setEnabled(not busy)
        self.diag_btn.setText("Diagnosing..." if busy else "Diagnose")

    def set_diagnose_progress(self, message: str) -> None:
        self.diag_text.setStyleSheet(f"color: {DIM};")
        self.diag_text.setText(message)

    def show_diagnosis(self, verdict: str) -> None:
        self.diag_text.setStyleSheet("color: #F3F4F6;")
        self.diag_text.setText(verdict)
        fade_in(self.diag_card)

    # ── match report ──
    def show_report(self, path: str) -> None:
        self._report_path = path
        try:
            with open(path, encoding="utf-8") as f:
                lines = [line for line in f.read().splitlines() if line.strip()]
        except OSError:
            lines = []
        verdict = lines[-1] if lines else "The report could not be read."
        self.report_text.setStyleSheet("color: #F3F4F6;")
        self.report_text.setText(f"{verdict}\n\nSaved as {os.path.basename(path)}")
        self.open_btn.setEnabled(True)
        fade_in(self.report_card)

    def _open_folder(self) -> None:
        os.makedirs(self._reports_dir, exist_ok=True)
        os.startfile(self._reports_dir)
