"""
ui/tray_icon.py
The tray icon. Grey = no ping yet, green = ping OK, red = no replies or ping problems.
Clicking a notification opens the screen it is about.
"""
from PyQt5.QtCore import Qt, pyqtSignal
from PyQt5.QtGui import QBrush, QColor, QIcon, QPainter, QPixmap
from PyQt5.QtWidgets import QMenu, QSystemTrayIcon

COLORS = {"grey": "#9e9e9e", "green": "#10B981", "red": "#EF4444"}


def _circle_icon(color: str, size: int = 22) -> QIcon:
    pixmap = QPixmap(size, size)
    pixmap.fill(Qt.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.Antialiasing)
    painter.setBrush(QBrush(QColor(color)))
    painter.setPen(Qt.NoPen)
    painter.drawEllipse(2, 2, size - 4, size - 4)
    painter.end()
    return QIcon(pixmap)


class TrayIcon(QSystemTrayIcon):
    show_requested = pyqtSignal(str)    # screen to open: "check", "live", "settings" or ""
    check_requested = pyqtSignal()
    quit_requested = pyqtSignal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._icons = {name: _circle_icon(color) for name, color in COLORS.items()}
        self._state = None
        self._click_screen = ""
        self._menu = QMenu()                # QSystemTrayIcon does not own its menu
        self._menu.addAction("Open NetBoost", lambda: self.show_requested.emit(""))
        self._menu.addAction("Run check", lambda: self.check_requested.emit())
        self._menu.addSeparator()
        self._menu.addAction("Quit", lambda: self.quit_requested.emit())
        self.setContextMenu(self._menu)
        self.activated.connect(self._on_activated)
        self.messageClicked.connect(lambda: self.show_requested.emit(self._click_screen))
        self.set_state("grey", "NetBoost: starting")

    def set_state(self, color: str, tooltip: str) -> None:
        if (color, tooltip) != self._state:     # called on every ping; only touch the shell on change
            self._state = (color, tooltip)
            self.setIcon(self._icons[color])
            self.setToolTip(tooltip)

    def notify(self, title: str, message: str, screen: str = "") -> None:
        self._click_screen = screen
        self.showMessage(title, message, QSystemTrayIcon.Information, 8000)

    def _on_activated(self, reason) -> None:
        if reason in (QSystemTrayIcon.Trigger, QSystemTrayIcon.DoubleClick):
            self.show_requested.emit("")
