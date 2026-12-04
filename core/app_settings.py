"""
core/app_settings.py
NetBoost's data folder and its small settings file
(%APPDATA%\\NetBoost\\settings.json).
"""
import json
import os
import re

DATA_DIR = os.path.join(os.environ.get("APPDATA") or os.path.expanduser("~"), "NetBoost")
SETTINGS_PATH = os.path.join(DATA_DIR, "settings.json")
DEFAULTS = {"ping_host": "1.1.1.1"}

# A host name or IP address. It must not start with "-", so it can never be
# read as a ping.exe option.
_HOST_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9.:\-]{0,252}")


def is_valid_host(host: str) -> bool:
    return bool(_HOST_RE.fullmatch(host or ""))


def load(path: str = SETTINGS_PATH) -> dict:
    """Return the saved settings merged over DEFAULTS. Never raises."""
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        data = {}
    settings = {**DEFAULTS, **(data if isinstance(data, dict) else {})}
    if not is_valid_host(str(settings.get("ping_host", ""))):
        settings["ping_host"] = DEFAULTS["ping_host"]
    return settings


def save(settings: dict, path: str = SETTINGS_PATH) -> None:
    """Write settings atomically (temp file, then replace)."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(settings, f, indent=2)
    os.replace(tmp, path)
