"""
core/wifi_fix.py
The only system change NetBoost makes: Wi-Fi driver settings that stop the
card doing background radio work during a match.

On Gaurav's Intel AX211 (driver 24.50.0.4, checked 4 Dec 2026) two values
change: Roaming Aggressiveness Medium -> Lowest (fewer scans for other access
points) and MIMO Power Save Auto SMPS -> No SMPS (both antennas stay awake).
Packet Coalescing and U-APSD are already off. They stay in the list so the
Check notices if a driver update turns them back on.

It uses the official NetAdapter cmdlets, restarts the adapter once (the
driver only reads these values when it starts), reads them back to verify,
and saves the old values first so Undo can put them back. The UI never runs
it while a game is open.
"""
import json
import os
import re

from core.app_settings import DATA_DIR
from core.winshell import run_powershell_json

BACKUP_PATH = os.path.join(DATA_DIR, "wifi_backup.json")

# Registry keyword: (name shown to the user, best value, labels for the values)
SETTINGS = {
    "RoamAggressiveness": (
        "Roaming Aggressiveness", "0",
        {"0": "Lowest", "1": "Medium-low", "2": "Medium", "3": "Medium-high", "4": "Highest"},
    ),
    "MIMOPowerSaveMode": (
        "MIMO Power Save", "3",
        {"0": "Auto SMPS", "1": "Static SMPS", "2": "Dynamic SMPS", "3": "No SMPS"},
    ),
    "*PacketCoalescing": ("Packet Coalescing", "0", {"0": "Off", "1": "On"}),
    "uAPSDSupport": ("U-APSD power save", "0", {"0": "Off", "1": "On"}),
}

# Finds the Wi-Fi card (NdisPhysicalMedium 9 = 802.11), the connected one first.
PS_FIND_WIFI = (
    "$wifi = Get-NetAdapter -Physical | Where-Object { $_.NdisPhysicalMedium -eq 9 } | "
    "Sort-Object { $_.Status -ne 'Up' } | Select-Object -First 1; "
)
# Reads every advanced property of $wifi into $props (keyword -> value).
PS_READ = (
    "$props = @{}; "
    "if ($wifi) { Get-NetAdapterAdvancedProperty -Name $wifi.Name | ForEach-Object { "
    "$props[$_.RegistryKeyword] = [string]($_.RegistryValue -join ',') } }; "
)
_PS_OUTPUT = "@{ props = $props } | ConvertTo-Json -Compress -Depth 3"


def describe(keyword: str, value: str) -> str:
    """Label for a value, e.g. ('RoamAggressiveness', '0') -> 'Lowest'."""
    return SETTINGS[keyword][2].get(str(value), str(value))


def known_values(props: dict) -> dict:
    """Keep only the settings NetBoost manages, as strings."""
    return {k: str(v) for k, v in (props or {}).items() if k in SETTINGS}


def pending_changes(props: dict) -> dict:
    """{keyword: best value} for each managed setting not at its best value.

    Settings the card does not have are skipped.
    """
    current = known_values(props)
    return {k: best for k, (_, best, _) in SETTINGS.items() if k in current and current[k] != best}


def read_settings(run_ps=run_powershell_json) -> dict:
    """Current managed values of the Wi-Fi card ({} when there is no card)."""
    return known_values(run_ps(PS_FIND_WIFI + PS_READ + _PS_OUTPUT).get("props"))


def load_backup(path: str = BACKUP_PATH) -> dict:
    """The saved pre-fix values, or {} if there are none."""
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict):
        return {}
    return {k: str(v) for k, v in data.items() if k in SETTINGS and re.fullmatch(r"\d{1,3}", str(v))}


def _apply(values: dict, run_ps) -> dict:
    """Set *values*, restart the adapter once, read back. Returns ok/values/failed."""
    for key, value in values.items():
        if key not in SETTINGS or not re.fullmatch(r"\d{1,3}", str(value)):
            raise ValueError(f"Refusing to set {key}={value}")
    sets = "".join(
        f"Set-NetAdapterAdvancedProperty -Name $wifi.Name -RegistryKeyword '{key}' "
        f"-RegistryValue '{value}' -NoRestart; "
        for key, value in values.items()
    )
    script = (
        PS_FIND_WIFI
        + "if (-not $wifi) { throw 'No Wi-Fi card found.' }; "
        + sets
        + "Restart-NetAdapter -Name $wifi.Name -Confirm:$false; "
        + PS_READ
        + _PS_OUTPUT
    )
    after = known_values(run_ps(script, timeout=90).get("props"))
    failed = {k: after.get(k) for k, v in values.items() if after.get(k) != str(v)}
    return {"ok": not failed, "values": after, "failed": failed}


def fix(backup_path: str = BACKUP_PATH, run_ps=run_powershell_json) -> dict:
    """Move every managed setting to its best value. Saves old values first.

    Returns {"ok", "changed": {keyword: (old, new)}, "failed": {keyword: got}}.
    """
    current = read_settings(run_ps)
    changes = pending_changes(current)
    if not changes:
        return {"ok": True, "changed": {}, "failed": {}}
    # An older backup holds the true originals, so it wins over today's values.
    backup = {**{k: current[k] for k in changes}, **load_backup(backup_path)}
    os.makedirs(os.path.dirname(backup_path), exist_ok=True)
    with open(backup_path, "w", encoding="utf-8") as f:
        json.dump(backup, f, indent=2)
    result = _apply(changes, run_ps)
    result["changed"] = {
        k: (current[k], v) for k, v in changes.items() if k not in result["failed"]
    }
    return result


def undo(backup_path: str = BACKUP_PATH, run_ps=run_powershell_json) -> dict:
    """Put the saved pre-fix values back, then delete the backup."""
    backup = load_backup(backup_path)
    if not backup:
        return {"ok": True, "changed": {}, "failed": {}}
    before = read_settings(run_ps)
    # Skip values already back, and settings this card does not have.
    needed = {k: v for k, v in backup.items() if k in before and before[k] != v}
    result = _apply(needed, run_ps) if needed else {"ok": True, "values": before, "failed": {}}
    if result["ok"]:
        os.remove(backup_path)
    result["changed"] = {
        k: (before[k], v) for k, v in needed.items() if k not in result["failed"]
    }
    return result
