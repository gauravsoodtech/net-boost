"""
ui/tab_settings.py
The Settings screen: start with Windows, the ping target, and About.
"""
from PyQt5.QtCore import pyqtSignal
from PyQt5.QtWidgets import QCheckBox, QHBoxLayout, QLineEdit, QPushButton, QVBoxLayout, QWidget

from core.app_settings import DATA_DIR
from ui.widgets.common import card, label


class TabSettings(QWidget):
    autostart_toggled = pyqtSignal(bool)    # only from a click, never from set_autostart()
    host_saved = pyqtSignal(str)

    def __init__(self, host: str, version: str, parent=None):
        super().__init__(parent)
        root = QVBoxLayout(self)
        root.setContentsMargins(20, 18, 20, 18)
        root.setSpacing(12)
        root.addWidget(label("Settings", "titleLabel"))

        start = card()
        self.autostart = QCheckBox("Start with Windows")
        self.autostart.setEnabled(False)            # until the real state is known
        self.autostart.clicked.connect(self.autostart_toggled)
        start.layout().addWidget(self.autostart)
        start.layout().addWidget(label("NetBoost starts in the tray when you sign in, "
                                       "with no admin popup.", "dimLabel", wrap=True))
        root.addWidget(start)

        ping = card()
        ping.layout().addWidget(label("Ping target", "subtitleLabel"))
        row = QHBoxLayout()
        self.host_edit = QLineEdit(host)
        self.host_edit.setMaxLength(253)
        save = QPushButton("Save")
        save.clicked.connect(lambda: self.host_saved.emit(self.host_edit.text()))
        self.host_edit.returnPressed.connect(save.click)
        row.addWidget(self.host_edit, 1)
        row.addWidget(save)
        ping.layout().addLayout(row)
        ping.layout().addWidget(label("NetBoost pings this address to watch your connection. "
                                      "1.1.1.1 (Cloudflare) is a good choice.", "dimLabel", wrap=True))
        root.addWidget(ping)

        about = card()
        about.layout().addWidget(label(f"NetBoost {version}", "subtitleLabel"))
        about.layout().addWidget(label(
            "Checks your PC before a match, watches your ping during it, and shows where lag "
            "came from after. It never touches the game and never changes anything during a "
            "match.", "dimLabel", wrap=True))
        about.layout().addWidget(label(f"Match reports and logs: {DATA_DIR}", "dimLabel", wrap=True))
        root.addWidget(about)
        root.addStretch(1)

    def set_autostart(self, enabled: bool) -> None:
        self.autostart.setChecked(enabled)          # setChecked() does not emit clicked

    def set_autostart_busy(self, busy: bool) -> None:
        self.autostart.setEnabled(not busy)
