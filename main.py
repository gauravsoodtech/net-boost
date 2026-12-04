"""
NetBoost 3: checks your PC before a Valorant match, watches your ping during
it, and writes a match report after. Entry point: dependency check, admin, Qt.

    python main.py           open the window
    python main.py --tray    start hidden in the tray (Start with Windows uses this)
"""
import ctypes
import importlib.util
import logging
import os
import sys
import traceback

VERSION = "3.0.0"

log_dir = os.path.join(os.environ.get("APPDATA", os.path.expanduser("~")), "NetBoost", "logs")
os.makedirs(log_dir, exist_ok=True)
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    handlers=[
        logging.FileHandler(os.path.join(log_dir, "netboost.log"), encoding="utf-8"),
        logging.StreamHandler(sys.stdout),
    ],
)
logger = logging.getLogger("netboost")


RUNTIME_DEPENDENCIES = {
    "PyQt5": "PyQt5",
    "PyQtGraph": "pyqtgraph",
    "psutil": "psutil",
}


def missing_runtime_dependencies(find_spec=importlib.util.find_spec):
    """Return requirement names whose import modules are unavailable."""
    return [req for req, module in RUNTIME_DEPENDENCIES.items() if find_spec(module) is None]


def _missing_dependency_message(missing):
    return (
        f"NetBoost cannot start because required Python packages are missing: {', '.join(missing)}.\n\n"
        "Install them from the project directory with:\n"
        "python -m pip install -r requirements.txt"
    )


def _show_missing_dependency_error(missing):
    message = _missing_dependency_message(missing)
    logger.critical(message)
    print(message, file=sys.stderr)
    if "PyQt5" in missing:
        return
    try:
        from PyQt5.QtWidgets import QApplication, QMessageBox
        app = QApplication.instance() or QApplication(sys.argv)
        QMessageBox.critical(None, "NetBoost - Missing Dependencies", message)
        app.quit()
    except Exception as exc:
        logger.warning("Could not show dependency error dialog: %s", exc)


_instance_mutex = None


def _already_running() -> bool:
    """True when another NetBoost is open. The mutex lives as long as this process."""
    global _instance_mutex
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _instance_mutex = kernel32.CreateMutexW(None, False, "NetBoost.SingleInstance")
    return ctypes.get_last_error() == 183           # ERROR_ALREADY_EXISTS


def _log_uncaught(exc_type, exc_value, exc_tb):
    logger.critical("Unhandled exception:\n" + "".join(traceback.format_exception(exc_type, exc_value, exc_tb)))


def main():
    sys.excepthook = _log_uncaught      # without this, PyQt5 aborts on an error in a slot

    missing = missing_runtime_dependencies()
    if missing:
        _show_missing_dependency_error(missing)
        sys.exit(1)

    # The Wi-Fi fix needs admin. Start with Windows launches us already elevated.
    from core.admin import elevate, is_admin
    if not is_admin():
        logger.info("Not running as admin, asking for elevation")
        try:
            elevate()
        except Exception as exc:
            logger.error("Failed to elevate: %s", exc)
            try:
                from PyQt5.QtWidgets import QApplication, QMessageBox
                app = QApplication(sys.argv)
                QMessageBox.critical(None, "NetBoost - Admin Required",
                                     "NetBoost needs administrator rights to change Wi-Fi settings.\n\n"
                                     "Right-click NetBoost.exe and choose 'Run as administrator'.")
            except Exception:
                pass
            sys.exit(1)
        return

    from PyQt5.QtGui import QIcon
    from PyQt5.QtWidgets import QApplication, QMessageBox

    app = QApplication(sys.argv)
    app.setApplicationName("NetBoost")
    app.setApplicationVersion(VERSION)
    app.setOrganizationName("NetBoost")
    app.setQuitOnLastWindowClosed(False)            # keeps running in the tray

    if _already_running():
        QMessageBox.information(None, "NetBoost",
                                "NetBoost is already running. Find it in the tray, next to the clock.")
        return

    here = os.path.dirname(os.path.abspath(__file__))
    try:
        with open(os.path.join(here, "resources", "styles", "dark_theme.qss"), encoding="utf-8") as f:
            app.setStyleSheet(f.read())
    except OSError as exc:
        logger.warning("Failed to load the dark theme: %s", exc)
    app.setWindowIcon(QIcon(os.path.join(here, "resources", "netboost.ico")))

    from core import app_settings
    from ui.main_window import MainWindow

    window = MainWindow(app_settings.load(), version=VERSION.rsplit(".", 1)[0])
    window.tray.show()
    if "--tray" not in sys.argv:
        window.show()
    window.start()
    logger.info("NetBoost %s started%s", VERSION, " in the tray" if "--tray" in sys.argv else "")

    exit_code = app.exec_()
    logger.info("Shutting down...")
    window.shutdown()
    logger.info("NetBoost exited cleanly")
    sys.exit(exit_code)


if __name__ == "__main__":
    main()
