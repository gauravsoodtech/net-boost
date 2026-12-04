"""
ui/tab_check.py
The Check screen: is the PC ready for a match? It only shows results.
MainWindow runs the check (core/match_check.py) and the Wi-Fi fix.
"""
from PyQt5.QtCore import Qt, pyqtSignal
from PyQt5.QtWidgets import QFrame, QHBoxLayout, QPushButton, QVBoxLayout, QWidget

from core import match_check as mc
from ui.widgets.common import card, fade_in, label

STATUS_COLORS = {mc.OK: "#10B981", mc.WARN: "#F59E0B", mc.BAD: "#EF4444", mc.UNKNOWN: "#9CA3AF"}


def wifi_buttons(settings_status, game_running: bool, busy: bool, has_backup: bool):
    """(can_fix, can_undo, note) for the Wi-Fi fix card.

    settings_status is the status of the check's wifi_settings item, or None
    before the first check.
    """
    if busy:
        return False, False, "Changing Wi-Fi settings. Wi-Fi comes back in about 10 seconds."
    if game_running:
        return False, False, "Close the game first. NetBoost never changes anything during a match."
    undo = " Undo puts your old values back." if has_backup else ""
    if settings_status == mc.WARN:
        return True, has_backup, ("Press Fix Wi-Fi to use the best values for steady ping. "
                                  "Wi-Fi drops for about 10 seconds." + undo)
    if settings_status == mc.OK:
        return False, has_backup, "Your Wi-Fi settings are already the best ones." + undo
    if settings_status == mc.UNKNOWN:
        return False, has_backup, "NetBoost could not read your Wi-Fi card settings." + undo
    return False, has_backup, "Run the check to see your Wi-Fi settings." + undo


def _item_row(item) -> QFrame:
    """One result: a colored dot, the title, and the detail under it."""
    row = QFrame()                      # NoFrame, so dark_theme.qss makes it transparent
    box = QHBoxLayout(row)
    box.setContentsMargins(0, 4, 0, 4)
    box.setSpacing(12)
    dot = label("●")
    dot.setStyleSheet(f"color: {STATUS_COLORS.get(item.status, '#9CA3AF')}; font-size: 16px;")
    box.addWidget(dot, 0, Qt.AlignTop)
    text = QVBoxLayout()
    text.setSpacing(2)
    title = label(item.title, wrap=True)
    title.setStyleSheet("font-weight: 600;")
    text.addWidget(title)
    if item.detail:
        text.addWidget(label(item.detail, "dimLabel", wrap=True))
    box.addLayout(text, 1)
    return row


class TabCheck(QWidget):
    run_requested = pyqtSignal()
    fix_requested = pyqtSignal()
    undo_requested = pyqtSignal()

    def __init__(self, parent=None):
        super().__init__(parent)
        root = QVBoxLayout(self)
        root.setContentsMargins(20, 18, 20, 18)
        root.setSpacing(12)

        head = QHBoxLayout()
        titles = QVBoxLayout()
        titles.addWidget(label("Before you play", "titleLabel"))
        titles.addWidget(label("NetBoost checks your PC when Valorant starts. "
                               "The check only looks. It changes nothing.", "dimLabel", wrap=True))
        head.addLayout(titles, 1)
        self.run_btn = QPushButton("Run check")
        self.run_btn.setObjectName("primaryButton")
        self.run_btn.clicked.connect(self.run_requested)
        head.addWidget(self.run_btn, 0, Qt.AlignTop)
        root.addLayout(head)

        self.results = card()
        self.results.layout().addWidget(label("Not checked yet. Press Run check.", "dimLabel"))
        root.addWidget(self.results)
        self.when = label("", "dimLabel")
        root.addWidget(self.when)

        wifi = card(QHBoxLayout)
        info = QVBoxLayout()
        info.addWidget(label("Wi-Fi fix", "subtitleLabel"))
        self.wifi_note = label("", "dimLabel", wrap=True)
        info.addWidget(self.wifi_note)
        wifi.layout().addLayout(info, 1)
        self.fix_btn = QPushButton("Fix Wi-Fi")
        self.fix_btn.clicked.connect(self.fix_requested)
        self.undo_btn = QPushButton("Undo")
        self.undo_btn.clicked.connect(self.undo_requested)
        for btn in (self.fix_btn, self.undo_btn):
            wifi.layout().addWidget(btn, 0, Qt.AlignVCenter)
        root.addWidget(wifi)
        root.addStretch(1)
        self.set_wifi(False, False, "")

    def set_busy(self, busy: bool) -> None:
        self.run_btn.setEnabled(not busy)
        self.run_btn.setText("Checking..." if busy else "Run check")

    def show_results(self, items, when) -> None:
        box = self.results.layout()
        while box.count():
            old = box.takeAt(0).widget()
            if old is not None:
                old.setParent(None)     # gone now; deleteLater() would leave it drawn until later
        for item in items:
            box.addWidget(_item_row(item))
        self.when.setText(f"Checked at {when:%H:%M}")
        fade_in(self.results)

    def set_wifi(self, can_fix: bool, can_undo: bool, note: str) -> None:
        self.fix_btn.setEnabled(can_fix)
        self.undo_btn.setEnabled(can_undo)
        self.wifi_note.setText(note)
