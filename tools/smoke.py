"""Frozen smoke test (built by tools/smoke.spec with main.spec's settings).

Loads the theme and icon the way main.py does, builds the main window
(monitors are created but never started, nothing is shown, nothing on the PC
changes), feeds fake pings and draws the graph.
"""
import os
import sys
import tempfile

from PyQt5.QtGui import QIcon
from PyQt5.QtWidgets import QApplication

app = QApplication(sys.argv)
here = os.path.dirname(os.path.abspath(__file__))      # same lookup as main.py
with open(os.path.join(here, "resources", "styles", "dark_theme.qss"), encoding="utf-8") as f:
    app.setStyleSheet(f.read())
icon = QIcon(os.path.join(here, "resources", "netboost.ico"))
print("theme loaded; icon sizes:", [s.width() for s in icon.availableSizes()])

import core.admin  # noqa: E402,F401  (main.py imports it)
from core import app_settings  # noqa: E402,F401
from ui.main_window import MainWindow  # noqa: E402

tmp = tempfile.mkdtemp()
win = MainWindow({"ping_host": "1.1.1.1"}, settings_path=os.path.join(tmp, "s.json"),
                 reports_dir=os.path.join(tmp, "reports"), wifi_backup=os.path.join(tmp, "w.json"))
for i in range(40):
    win.on_ping_reading("1.1.1.1", 20.0 + i % 7, i == 30)
win.tabs.setCurrentIndex(1)
app.processEvents()
image = win.live.graph.grab()
print("SMOKE OK", "platform:", app.platformName(), "graph items:", len(win.live.graph.scene().items()),
      "graph size:", image.width(), "x", image.height(), "ping badge:", win.live.ping.value.text())
win.shutdown()
