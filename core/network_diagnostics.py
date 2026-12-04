"""
core/network_diagnostics.py
Leg-by-leg ping diagnostic. It measures each part of the path on its own:

    you -> router (gateway) -> internet edge (1.1.1.1) -> game server

and says in plain English where the delay comes from, and whether anything
on this PC can help. Nothing on a PC can fix delay on the route to the game
server, and the verdict says so.

Pure logic, no Qt. All system access goes through ``subprocess`` /
``route_analyzer`` so the module is unit-testable with mocks.
"""

from __future__ import annotations

import ipaddress
import logging
import re
import subprocess
from statistics import stdev
from typing import List, Optional

from core import route_analyzer
from core.winshell import CREATE_NO_WINDOW

logger = logging.getLogger(__name__)

# Internet edge target used as the "ISP first mile" reference leg.
EDGE_HOST = "1.1.1.1"

# Classification thresholds (milliseconds / percent).  Tuned for Wi-Fi gaming:
# a healthy router ping is single-digit ms; the edge is usually <40 ms.
GATEWAY_BAD_MS = 30.0
GATEWAY_JITTER_MS = 15.0
EDGE_BAD_MS = 60.0
EDGE_JITTER_MS = 15.0
SERVER_BAD_MS = 80.0
LOSS_BAD_PCT = 5.0

# Shared "time=XXms" / "time<1ms" matcher for Windows ping.exe replies.
_PING_TIME_RE = re.compile(r"time[=<]\s*(\d+(?:\.\d+)?)\s*ms", re.IGNORECASE)
_PING_SUBMS_RE = re.compile(r"time<1\s*ms", re.IGNORECASE)
_PING_LOSS_RE = re.compile(r"\((\d+(?:\.\d+)?)%\s*loss\)", re.IGNORECASE)


# ---------------------------------------------------------------------------
# Ping
# ---------------------------------------------------------------------------

def _empty_ping_result(host: str) -> dict:
    return {
        "host": host,
        "reachable": False,
        "avg_ms": None,
        "min_ms": None,
        "max_ms": None,
        "jitter_ms": None,
        "loss_pct": 100.0,
        "samples": [],
    }


def parse_ping_stats(host: str, stdout: str) -> dict:
    """
    Parse Windows ``ping.exe`` output into a stats dict.

    Returns ``{host, reachable, avg_ms, min_ms, max_ms, jitter_ms, loss_pct,
    samples}``.  ``reachable`` is True when at least one reply was received.
    Jitter is the standard deviation of the per-reply round-trip times.
    """
    result = _empty_ping_result(host)

    samples: List[float] = []
    for line in stdout.splitlines():
        if _PING_SUBMS_RE.search(line):
            samples.append(0.5)
            continue
        m = _PING_TIME_RE.search(line)
        if m:
            samples.append(float(m.group(1)))

    loss_match = _PING_LOSS_RE.search(stdout)
    if loss_match:
        result["loss_pct"] = float(loss_match.group(1))

    if samples:
        result["reachable"] = True
        result["samples"] = samples
        result["avg_ms"] = round(sum(samples) / len(samples), 1)
        result["min_ms"] = round(min(samples), 1)
        result["max_ms"] = round(max(samples), 1)
        result["jitter_ms"] = round(stdev(samples), 1) if len(samples) > 1 else 0.0
        if not loss_match:
            result["loss_pct"] = 0.0

    return result


def ping_target(host: str, count: int = 10, timeout_ms: int = 2000) -> dict:
    """
    Ping *host* *count* times and return parsed stats (see :func:`parse_ping_stats`).

    Never raises — a failed launch or timeout returns an unreachable result.
    """
    if not host:
        return _empty_ping_result(host)

    try:
        proc = subprocess.run(
            ["ping", "-n", str(count), "-w", str(timeout_ms), host],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=count * (timeout_ms / 1000.0) + 10,
            creationflags=CREATE_NO_WINDOW,
        )
    except (subprocess.TimeoutExpired, FileNotFoundError, OSError) as exc:
        logger.warning("network_diagnostics: ping %s failed: %s", host, exc)
        return _empty_ping_result(host)

    return parse_ping_stats(host, proc.stdout or "")


# ---------------------------------------------------------------------------
# Default gateway (first hop / router)
# ---------------------------------------------------------------------------

def parse_gateway_from_route_print(stdout: str) -> Optional[str]:
    """
    Parse the active default-route gateway from ``route print -4`` output.

    Default routes look like::

        0.0.0.0          0.0.0.0      192.168.1.1     192.168.1.20     35

    Columns are: destination, netmask, gateway, interface, metric.  When more
    than one default route exists, the one with the lowest metric wins.  Rows
    with an on-link gateway (``0.0.0.0``) are skipped.  Returns the gateway IP
    string or ``None``.
    """
    best_ip: Optional[str] = None
    best_metric = float("inf")

    for line in stdout.splitlines():
        parts = line.split()
        if len(parts) < 4:
            continue
        if parts[0] != "0.0.0.0" or parts[1] != "0.0.0.0":
            continue

        gateway = parts[2]
        if gateway == "0.0.0.0":
            continue
        try:
            ipaddress.ip_address(gateway)
        except ValueError:
            continue

        try:
            metric = float(parts[4]) if len(parts) >= 5 else 0.0
        except ValueError:
            metric = 0.0

        if metric < best_metric:
            best_metric = metric
            best_ip = gateway

    return best_ip


def get_default_gateway() -> Optional[str]:
    """
    Return the active IPv4 default-gateway IP, or ``None`` if undeterminable.
    """
    try:
        proc = subprocess.run(
            ["route", "print", "-4"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=10,
            creationflags=CREATE_NO_WINDOW,
        )
    except (subprocess.TimeoutExpired, FileNotFoundError, OSError) as exc:
        logger.warning("network_diagnostics: route print failed: %s", exc)
        return None

    return parse_gateway_from_route_print(proc.stdout or "")


# ---------------------------------------------------------------------------
# Game server discovery
# ---------------------------------------------------------------------------

def parse_netstat_remote_ips(stdout: str) -> List[str]:
    """
    Return public remote IPs from ESTABLISHED connections in ``netstat -n``
    output, in first-seen order, de-duplicated.

    UDP rows have no foreign endpoint and are ignored — this only finds TCP
    control channels, so Vanguard-protected UDP games may still yield nothing
    (handled by the caller / verdict).
    """
    found: List[str] = []
    seen = set()
    for line in stdout.splitlines():
        parts = line.split()
        # Layout: Proto  Local Address  Foreign Address  State
        if len(parts) < 4:
            continue
        if parts[0].upper() != "TCP":
            continue
        if parts[3].upper() != "ESTABLISHED":
            continue

        foreign = parts[2]
        # Strip the :port suffix (IPv4 "1.2.3.4:443"; IPv6 "[::1]:443").
        if foreign.startswith("["):
            host = foreign[1:].split("]")[0]
        else:
            host = foreign.rsplit(":", 1)[0]

        if route_analyzer._is_private_ip(host):
            continue
        if host in seen:
            continue
        seen.add(host)
        found.append(host)

    return found


def find_active_server_ip(pid: Optional[int] = None) -> Optional[str]:
    """
    Best-effort discovery of the current game server IP.

    Tries the per-process connection scan first (``route_analyzer`` —
    accurate when the game's connections are visible), then falls back to a
    system-wide ``netstat`` scan for the first public remote endpoint.

    Returns the IP string or ``None`` when it cannot be determined (common for
    Vanguard-protected UDP titles — the UI then asks for manual entry).
    """
    if pid:
        ip = route_analyzer.discover_game_server(pid)
        if ip:
            return ip

    try:
        proc = subprocess.run(
            ["netstat", "-n"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=10,
            creationflags=CREATE_NO_WINDOW,
        )
    except (subprocess.TimeoutExpired, FileNotFoundError, OSError) as exc:
        logger.warning("network_diagnostics: netstat failed: %s", exc)
        return None

    ips = parse_netstat_remote_ips(proc.stdout or "")
    return ips[0] if ips else None


# ---------------------------------------------------------------------------
# Verdict
# ---------------------------------------------------------------------------

def _leg_label(res: dict) -> str:
    """One-line human summary of a ping leg."""
    if not res or not res.get("reachable"):
        return "unreachable"
    avg = res.get("avg_ms")
    jit = res.get("jitter_ms") or 0.0
    loss = res.get("loss_pct") or 0.0
    out = f"{avg:.0f} ms (jitter {jit:.0f} ms"
    if loss:
        out += f", {loss:.0f}% loss"
    return out + ")"


def _bottleneck_summary(hops: List[dict]) -> Optional[str]:
    """Describe the first bottleneck hop, or None when there is none."""
    if not hops:
        return None
    prev_ms = None
    for h in hops:
        if h.get("is_timeout") or h.get("latency_ms") is None:
            continue
        if h.get("is_bottleneck") and prev_ms is not None:
            jump = h["latency_ms"] - prev_ms
            where = h.get("ip") or "an upstream hop"
            return f"hop {h['hop']} ({where}, +{jump:.0f} ms)"
        prev_ms = h["latency_ms"]
    return None


def build_verdict(
    gateway_res: Optional[dict],
    edge_res: Optional[dict],
    server_res: Optional[dict],
    hops: Optional[List[dict]] = None,
) -> str:
    """
    Classify the three measured legs into a plain-English verdict.

    Each ``*_res`` is a :func:`ping_target` result dict (or ``None`` if that
    leg was skipped).  *hops* is the traceroute hop list from
    ``route_analyzer`` (used to localize a server-path bottleneck).
    """
    hops = hops or []

    def _clean(res, avg_max: float, jit_max: float) -> bool:
        return bool(
            res and res.get("reachable")
            and (res.get("avg_ms") or 0) <= avg_max
            and (res.get("jitter_ms") or 0) <= jit_max
            and (res.get("loss_pct") or 0) <= LOSS_BAD_PCT
        )

    gw_ok = bool(gateway_res and gateway_res.get("reachable"))
    edge_ok = bool(edge_res and edge_res.get("reachable"))
    server_ok = bool(server_res and server_res.get("reachable"))

    # The edge leg (1.1.1.1) crosses the SAME Wi-Fi link as everything else and
    # is a steady, reliable ICMP responder, so it -- not the router's own ping --
    # is the trustworthy proxy for local link health.  Home routers routinely
    # deprioritize ICMP to their own management IP (answering it on a slow path),
    # so a high/jittery gateway reading alongside a clean edge does NOT mean the
    # Wi-Fi is bad.  We therefore treat the gateway only as a *supporting* signal:
    # a clean gateway is trustworthy, an inflated one is not.
    edge_clean = _clean(edge_res, EDGE_BAD_MS, EDGE_JITTER_MS)
    edge_bad = edge_ok and not edge_clean
    gw_clean = _clean(gateway_res, GATEWAY_BAD_MS, GATEWAY_JITTER_MS)

    server_bad = server_ok and (
        (server_res["avg_ms"] or 0) > SERVER_BAD_MS
        or (server_res.get("loss_pct") or 0) > LOSS_BAD_PCT
    )

    # --- No usable internet path ---
    if not edge_ok:
        if gw_ok:
            return (
                "Your router answers, but the internet (1.1.1.1) is unreachable. "
                "Your internet line or ISP is down. It is not your PC."
            )
        return (
            "No connectivity. NetBoost could not reach your router or the "
            "internet. Check that Wi-Fi is connected."
        )

    # --- The link out to the internet is unstable ---
    if edge_bad:
        if gw_clean:
            return (
                f"Your router is fine ({_leg_label(gateway_res)}), but the internet "
                f"is unstable (1.1.1.1: {_leg_label(edge_res)}). The problem is your "
                f"ISP line. Restart the router. If it keeps happening, tell your ISP."
            )
        return (
            f"Your connection is unstable (1.1.1.1: {_leg_label(edge_res)}) and "
            f"your router answers slowly too. The problem is your Wi-Fi. Move "
            f"closer to the router, use the 5 GHz network, or pause downloads on "
            f"other devices."
        )

    # --- Local legs are healthy (edge is clean). The router's own ping may read
    #     high here; that's normal ICMP deprioritization, not a fault, because
    #     the clean edge proves the link itself is fine. ---
    healthy = f"Your Wi-Fi and internet are fine (1.1.1.1: {_leg_label(edge_res)})."
    bottleneck = _bottleneck_summary(hops)

    if server_bad or bottleneck:
        text = healthy
        if server_ok:
            text += f" The game server is {_leg_label(server_res)}."
        text += (
            f" The delay is added at {bottleneck}."
            if bottleneck
            else " The delay is on the route to the server."
        )
        return (
            text + " This is the path to the game server. NetBoost cannot fix it, "
            "and no PC setting can. Pick a closer server region if the game lets "
            "you. If the region is right, it is your ISP's route to that server."
        )

    if not server_ok:
        return (
            healthy + " Couldn't measure the game server: its address was not "
            "found. Games like Valorant hide it. If the game still lags while this "
            "looks fine, the problem is the route to the server, and no PC setting "
            "can fix that."
        )

    # --- Everything measured fine ---
    return (
        f"Everything looks fine (1.1.1.1: {_leg_label(edge_res)}, server: "
        f"{_leg_label(server_res)}). If the game still spikes, a big download is "
        "probably filling your connection (bufferbloat). Pause downloads and "
        "updates while you play."
    )


def diagnose(pid: int = 0, progress=lambda message: None) -> dict:
    """Measure every leg, then build the verdict.

    Blocking (about 20 to 60 seconds): run it on a worker thread, never on the
    Qt main thread. *progress* is called with a short status line per step.
    """
    progress("Pinging your router...")
    gateway_ip = get_default_gateway()
    gateway = ping_target(gateway_ip) if gateway_ip else None

    progress(f"Pinging the internet ({EDGE_HOST})...")
    edge = ping_target(EDGE_HOST)

    progress("Looking for the game server...")
    server_ip = find_active_server_ip(pid or None)
    server, hops = None, []
    if server_ip:
        progress(f"Pinging the game server ({server_ip})...")
        server = ping_target(server_ip)
        progress(f"Tracing the route to {server_ip}...")
        hops = route_analyzer.trace_route(server_ip)

    return {
        "gateway": gateway,
        "gateway_ip": gateway_ip,
        "edge": edge,
        "server": server,
        "server_ip": server_ip,
        "hops": hops,
        "verdict": build_verdict(gateway, edge, server, hops),
    }
