"""
core/match_check.py
Pre-match Check: reads what matters for a ranked match and says in plain
English what to fix. It only looks. It never changes anything.

gather() collects the facts (one PowerShell probe, nvidia-smi, netsh,
G-Helper's config, a 2 second network sample). The check_* functions turn
facts into CheckItems and are pure, so they are easy to test.
"""
import json
import logging
import os
import re
import subprocess
import time
from dataclasses import dataclass

import psutil

from core import wifi_fix
from core.winshell import CREATE_NO_WINDOW, run_powershell_json

logger = logging.getLogger(__name__)

OK, WARN, BAD, UNKNOWN = "ok", "warn", "bad", "unknown"

GPU_TARGET_C = 80                # G-Helper's GPU temp target. 87 C means it lost its settings.
DOWNLOAD_BYTES_PER_S = 1_000_000  # above this, something is downloading or uploading
SLOW_LINK_MBPS = 100
WEAK_SIGNAL_PCT = 60
GHELPER_CONFIG = os.path.join(os.environ.get("APPDATA", ""), "GHelper", "config.json")
GHELPER_MODES = {0: "Balanced", 1: "Turbo", 2: "Silent"}
DOWNLOADERS = {
    "steam.exe": "Steam",
    "riotclientservices.exe": "Riot Client",
    "onedrive.exe": "OneDrive",
    "epicgameslauncher.exe": "Epic Games",
    "battle.net.exe": "Battle.net",
    "eadesktop.exe": "EA app",
    "upc.exe": "Ubisoft Connect",
    "qbittorrent.exe": "qBittorrent",
    "utorrent.exe": "uTorrent",
}


@dataclass(frozen=True)
class CheckItem:
    key: str
    status: str   # OK, WARN, BAD or UNKNOWN
    title: str
    detail: str


# ── Pure checks ──────────────────────────────────────────────────────────────

def check_power(battery) -> CheckItem:
    """*battery* is psutil.sensors_battery(): None on a desktop."""
    if battery is None:
        return CheckItem("power", OK, "Power", "No battery found, so this is a desktop PC.")
    if battery.power_plugged is None:
        return CheckItem("power", UNKNOWN, "Power", "Could not tell if the charger is connected.")
    if battery.power_plugged:
        return CheckItem("power", OK, "Plugged in", "The charger is connected.")
    return CheckItem(
        "power", BAD, f"On battery ({battery.percent:.0f}%)",
        "Plug in the charger. On battery the laptop cuts power and your FPS drops.",
    )


def check_ghelper(config) -> CheckItem:
    """*config* is G-Helper's config.json as a dict, or None."""
    if not isinstance(config, dict):
        return CheckItem("ghelper", UNKNOWN, "G-Helper mode", "G-Helper's settings were not found.")
    mode = config.get("performance_mode")
    if mode == 2:
        return CheckItem(
            "ghelper", BAD, "G-Helper is on Silent",
            "Silent mode cuts CPU and GPU power. Switch G-Helper to Balanced or Turbo.",
        )
    if mode in GHELPER_MODES:
        return CheckItem("ghelper", OK, f"G-Helper: {GHELPER_MODES[mode]}", "Good mode for gaming.")
    return CheckItem("ghelper", OK, "G-Helper: custom mode", f"You are using custom mode {mode}.")


def check_gpu_mode(gpus) -> CheckItem:
    """*gpus*: [{"name": str, "refresh": int}]. refresh > 0 means it drives a screen."""
    gpus = gpus if isinstance(gpus, list) else ([gpus] if isinstance(gpus, dict) else [])
    active = [g for g in gpus if (g.get("refresh") or 0) > 0]
    nvidia = [g for g in active if "nvidia" in str(g.get("name", "")).lower()]
    others = [g for g in active if g not in nvidia]
    if not gpus:
        return CheckItem("gpu_mode", UNKNOWN, "GPU mode", "Could not read the graphics cards.")
    if nvidia and not others:
        g = nvidia[0]
        return CheckItem(
            "gpu_mode", OK, "Ultimate GPU mode",
            f"The {g['name']} drives the screen at {g['refresh']} Hz.",
        )
    if others:
        return CheckItem(
            "gpu_mode", WARN, "Not in Ultimate GPU mode",
            f"The {others[0]['name']} drives the screen. For more FPS, pick Ultimate "
            "GPU mode in G-Helper while plugged in. It needs a restart.",
        )
    return CheckItem("gpu_mode", UNKNOWN, "GPU mode", "No active screen was found.")


def parse_gpu_target(nvidia_smi_text) -> int | None:
    """GPU temp target from `nvidia-smi -q -d TEMPERATURE`."""
    m = re.search(r"GPU Target Temperature Specification\s*:\s*(\d+)\s*C", nvidia_smi_text or "")
    return int(m.group(1)) if m else None


def check_gpu_heat_limit(target) -> CheckItem:
    if target is None:
        return CheckItem("gpu_heat", UNKNOWN, "GPU heat limit", "Could not read it from nvidia-smi.")
    if target <= GPU_TARGET_C:
        return CheckItem("gpu_heat", OK, f"GPU heat limit {target} C", "G-Helper's limit is active.")
    return CheckItem(
        "gpu_heat", BAD, f"GPU heat limit is {target} C",
        f"G-Helper lost its {GPU_TARGET_C} C limit. That is what caused your power-offs. "
        f"Restart G-Helper. If it stays, set GPU Temp Target to {GPU_TARGET_C} in G-Helper.",
    )


def check_downloads(bytes_per_s, running_names) -> CheckItem:
    """*bytes_per_s*: up + down traffic of this PC. *running_names*: lower-case exe names."""
    if bytes_per_s is None:
        return CheckItem("downloads", UNKNOWN, "Downloads", "Could not measure network use.")
    mb = bytes_per_s / 1_000_000
    if bytes_per_s < DOWNLOAD_BYTES_PER_S:
        return CheckItem("downloads", OK, "No big downloads", f"Network use is low ({mb:.1f} MB/s).")
    apps = sorted({DOWNLOADERS[n] for n in running_names or () if n in DOWNLOADERS})
    who = (
        f" Apps that may be doing it: {', '.join(apps)}."
        if apps else " It may be Windows Update or another app."
    )
    return CheckItem(
        "downloads", WARN, f"Something is downloading ({mb:.1f} MB/s)",
        "Big downloads and uploads cause ping spikes. Pause them before the match." + who,
    )


def parse_netsh(text) -> dict:
    """Signal, band and channel from `netsh wlan show interfaces` (None if hidden)."""
    fields = {}
    for line in (text or "").splitlines():
        key, sep, value = line.partition(":")
        if sep:
            fields[key.strip().lower()] = value.strip()
    signal = re.match(r"(\d+)\s*%", fields.get("signal", ""))
    return {
        "signal": int(signal.group(1)) if signal else None,
        "band": fields.get("band") or None,
        "channel": fields.get("channel") or None,
    }


def check_wifi_link(wired, wifi, radio) -> CheckItem:
    """*wifi*: {"status", "rx_bps"} or None. *radio*: parse_netsh() result."""
    if wired:
        return CheckItem("link", OK, "Wired connection", "A cable is the best connection for ping.")
    if not isinstance(wifi, dict) or wifi.get("status") != "Up":
        return CheckItem("link", BAD, "No connection", "Wi-Fi is not connected.")
    mbps = (wifi.get("rx_bps") or 0) / 1_000_000
    radio = radio or {}
    signal, band = radio.get("signal"), radio.get("band")
    title = f"Wi-Fi {mbps:.0f} Mbps" + (f", signal {signal}%" if signal is not None else "")
    if band:
        title += f", {band}"
    problems = []
    if mbps < SLOW_LINK_MBPS:
        problems.append("The Wi-Fi link is slow.")
    if signal is not None and signal < WEAK_SIGNAL_PCT:
        problems.append("The signal is weak.")
    if band and band.startswith("2.4"):
        problems.append("You are on 2.4 GHz. Join your 5 GHz network.")
    if problems:
        return CheckItem(
            "link", WARN, title,
            " ".join(problems) + " Move closer to the router or use the 5 GHz network.",
        )
    detail = "Strong and fast."
    if signal is None:
        detail += " To see signal strength, turn on Location in Windows settings."
    return CheckItem("link", OK, title, detail)


def check_wifi_settings(props) -> CheckItem:
    """*props*: the Wi-Fi card's advanced properties (keyword -> value)."""
    current = wifi_fix.known_values(props if isinstance(props, dict) else {})
    if not current:
        return CheckItem("wifi_settings", UNKNOWN, "Wi-Fi card settings",
                         "Could not read the Wi-Fi card settings.")
    changes = wifi_fix.pending_changes(current)
    if not changes:
        return CheckItem("wifi_settings", OK, "Wi-Fi card settings", "All set for low ping.")
    parts = [
        f"{wifi_fix.SETTINGS[k][0]}: {wifi_fix.describe(k, current[k])} → {wifi_fix.describe(k, v)}"
        for k, v in changes.items()
    ]
    count = len(changes)
    return CheckItem(
        "wifi_settings", WARN,
        f"{count} Wi-Fi setting{'s' if count > 1 else ''} can be better",
        "; ".join(parts) + ". Press Fix Wi-Fi. Wi-Fi drops for about 10 seconds.",
    )


# ── Gathering (talks to Windows) ─────────────────────────────────────────────

_PS_PROBE = (
    wifi_fix.PS_FIND_WIFI
    + wifi_fix.PS_READ
    + "$gpus = @(Get-CimInstance Win32_VideoController | ForEach-Object { "
      "@{ name = [string]$_.Name; refresh = [int]$_.CurrentRefreshRate } }); "
    + "$wired = @(Get-NetAdapter -Physical | Where-Object { "
      "$_.NdisPhysicalMedium -ne 9 -and $_.Status -eq 'Up' }).Count -gt 0; "
    + "$w = $null; if ($wifi) { $w = @{ status = [string]$wifi.Status; "
      "rx_bps = [int64]$wifi.ReceiveLinkSpeed } }; "
    + "@{ gpus = $gpus; wired = $wired; wifi = $w; props = $props } "
      "| ConvertTo-Json -Compress -Depth 4"
)


def _run_text(args, timeout=10) -> str:
    proc = subprocess.run(args, capture_output=True, text=True, errors="replace",
                          timeout=timeout, creationflags=CREATE_NO_WINDOW)
    return proc.stdout or ""


def _read_ghelper(path=None):
    with open(path or GHELPER_CONFIG, encoding="utf-8-sig") as f:
        return json.load(f)


def _net_bytes() -> int:
    counters = psutil.net_io_counters(pernic=True)
    return sum(c.bytes_recv + c.bytes_sent
               for name, c in counters.items() if not name.lower().startswith("loopback"))


def _running_names() -> set:
    return {p.info["name"].lower() for p in psutil.process_iter(["name"]) if p.info.get("name")}


def _safe(fn, default=None):
    try:
        return fn()
    except Exception as exc:
        logger.info("Check step %s failed: %s", getattr(fn, "__name__", fn), exc)
        return default


def gather(sample_s: float = 2.0) -> list:
    """Run every check. Takes about 2 to 3 seconds. Never raises."""
    t0, bytes0 = time.monotonic(), _safe(_net_bytes)
    probe = _safe(lambda: run_powershell_json(_PS_PROBE, timeout=30), {}) or {}
    nvidia = _safe(lambda: _run_text(["nvidia-smi", "-q", "-d", "TEMPERATURE"]))
    netsh = _safe(lambda: _run_text(["netsh", "wlan", "show", "interfaces"], timeout=5))
    ghelper = _safe(_read_ghelper)
    running = _safe(_running_names, set())
    wait = sample_s - (time.monotonic() - t0)
    if wait > 0:
        time.sleep(wait)
    bytes1 = _safe(_net_bytes)
    rate = None
    if bytes0 is not None and bytes1 is not None:
        rate = max(0, bytes1 - bytes0) / max(time.monotonic() - t0, 0.001)
    try:
        power = check_power(psutil.sensors_battery())
    except Exception:
        power = CheckItem("power", UNKNOWN, "Power", "Could not read the battery state.")
    return [
        power,
        check_ghelper(ghelper),
        check_gpu_mode(probe.get("gpus")),
        check_gpu_heat_limit(parse_gpu_target(nvidia)),
        check_downloads(rate, running),
        check_wifi_link(probe.get("wired"), probe.get("wifi"), parse_netsh(netsh)),
        check_wifi_settings(probe.get("props")),
    ]
