"""
core/session_report.py
Match report: what the connection did while a game was open, and where each
problem came from.

During the game NetBoost pings two places: the internet (1.1.1.1, every
0.5 s) and your router (every 1 s). Stable Ping Guard marks the moments the
internet ping spiked or lost packets. For each moment we look at the router
pings around it:
  - the router was slow or silent too  -> the problem is on your Wi-Fi/router
  - the router was fine                -> the problem is past your router
                                          (your ISP or the route to the server)
Pure logic plus save(); no Qt.
"""
import glob
import os
import re
import statistics
import time
from datetime import datetime

from core.app_settings import DATA_DIR

REPORTS_DIR = os.path.join(DATA_DIR, "reports")
MIN_SAMPLES = 60            # about 30 s of internet pings; shorter sessions get no report
WINDOW_BEFORE_S = 5.0       # router pings from 5 s before a problem...
WINDOW_AFTER_S = 1.0        # ...to 1 s after it
KIND_TEXT = {"spike": "ping spike", "loss": "packet loss", "outage": "no replies"}
WHERE_TEXT = {
    "local": "on your Wi-Fi or router",
    "isp": "past your router (ISP or route)",
    "unknown": "unknown (router not measured)",
}


def leg_stats(samples) -> dict | None:
    """Stats for [(t, latency_ms or None)]. None latency = no reply."""
    total = len(samples)
    if not total:
        return None
    ok = [ms for _, ms in samples if ms is not None]
    stats = {"count": total, "loss_pct": 100.0 * (total - len(ok)) / total,
             "avg": None, "p95": None, "worst": None, "jitter": None}
    if ok:
        stats.update(
            avg=statistics.fmean(ok),
            p95=statistics.quantiles(ok, n=20, method="inclusive")[18] if len(ok) > 1 else ok[0],
            worst=max(ok),
            jitter=statistics.fmean(abs(b - a) for a, b in zip(ok, ok[1:])) if len(ok) > 1 else 0.0,
        )
    return stats


def router_threshold(router_samples) -> float | None:
    """A router ping above this counts as slow (double the normal, and +25 ms)."""
    ok = [ms for _, ms in router_samples if ms is not None]
    if not ok:
        return None
    median = statistics.median(ok)
    # ponytail: fixed rule of thumb; tune from real reports if it mislabels
    return max(2 * median, median + 25)


def where(event_t, router_samples, threshold) -> str:
    """'local', 'isp' or 'unknown' for a problem at *event_t*."""
    window = [ms for t, ms in router_samples
              if event_t - WINDOW_BEFORE_S <= t <= event_t + WINDOW_AFTER_S]
    if not window:
        return "unknown"
    silent = sum(ms is None for ms in window)
    slow = threshold is not None and any(ms is not None and ms > threshold for ms in window)
    # One lost router ping is normal (routers answer ping last), two is not.
    return "local" if slow or silent >= 2 else "isp"


def verdict(local: int, isp: int, unknown: int, minor: bool = False) -> str:
    total = local + isp + unknown
    if not total:
        return "No ping problems found. The connection was stable."
    if minor:
        what = "One ping spike like this is" if total == 1 else "A few ping spikes like these are"
        return (f"The connection was steady. {what} normal on any internet connection, "
                "so there is nothing to fix.")
    if unknown == total:
        return ("NetBoost could not ping your router, so it can't tell where the "
                "problems came from.")
    if isp >= 2 * local:
        return ("Most problems happened past your router. Your Wi-Fi was fine at those "
                "moments. That points to your ISP or the route to the game server. "
                "You can send this report to your ISP.")
    if local >= 2 * isp:
        return ("Most problems happened on your Wi-Fi or router. Pause downloads on other "
                "devices, move closer to the router, or restart it.")
    return ("Problems came from both your Wi-Fi and past your router. Fix the Wi-Fi side "
            "first: pause downloads and move closer to the router.")


class SessionRecorder:
    """Collects pings and problem moments for one game session."""

    def __init__(self, game: str, edge_host: str, start: float | None = None):
        self.game = game
        self.edge_host = edge_host
        self.router_ip = None
        self.start = time.time() if start is None else start
        self.edge = []      # (t, latency_ms or None)
        self.router = []
        self.events = []    # (t, kind) with kind in KIND_TEXT

    def add_edge(self, latency_ms, timed_out, t=None):
        self.edge.append((time.time() if t is None else t, None if timed_out else latency_ms))

    def add_router(self, latency_ms, timed_out, t=None):
        self.router.append((time.time() if t is None else t, None if timed_out else latency_ms))

    def add_event(self, kind, t=None):
        self.events.append((time.time() if t is None else t, kind))

    def build(self, end: float | None = None) -> dict | None:
        """The report as a dict, or None when the session was too short."""
        if len(self.edge) < MIN_SAMPLES:
            return None
        end = time.time() if end is None else end
        threshold = router_threshold(self.router)
        problems = [{"t": t, "kind": kind, "where": where(t, self.router, threshold)}
                    for t, kind in self.events]
        counts = {k: sum(p["where"] == k for p in problems) for k in ("local", "isp", "unknown")}
        # A few spikes and no lost packets is normal on any connection: nobody to blame.
        # ponytail: rule of thumb (at most one spike per 3 minutes); tune from real reports
        minor = (all(p["kind"] == "spike" for p in problems)
                 and len(problems) <= max(2, (end - self.start) / 180))
        return {
            "game": self.game,
            "edge_host": self.edge_host,
            "router_ip": self.router_ip,
            "start": self.start,
            "end": end,
            "edge": leg_stats(self.edge),
            "router": leg_stats(self.router),
            "problems": problems,
            "counts": counts,
            "verdict": verdict(counts["local"], counts["isp"], counts["unknown"], minor),
        }


def _leg_line(label, stats) -> str:
    if not stats:
        return f"{label}: not measured"
    if stats["avg"] is None:
        return f"{label}: no replies at all ({stats['count']} pings)"
    return (f"{label}: average {stats['avg']:.0f} ms, 95% of pings under {stats['p95']:.0f} ms, "
            f"worst {stats['worst']:.0f} ms, jitter {stats['jitter']:.1f} ms, "
            f"loss {stats['loss_pct']:.1f}%")


def format_report(report: dict) -> str:
    start, end = datetime.fromtimestamp(report["start"]), datetime.fromtimestamp(report["end"])
    minutes = max(1, round((report["end"] - report["start"]) / 60))
    lines = [
        "NetBoost match report",
        f"Game: {report['game']}",
        f"Time: {start:%d %b %Y, %H:%M} to {end:%H:%M} ({minutes} min)",
        "",
        _leg_line(f"Internet ({report['edge_host']})", report["edge"]),
        _leg_line(f"Your router ({report['router_ip'] or 'not found'})", report["router"]),
        "",
        f"Problems: {len(report['problems'])}",
    ]
    for p in report["problems"]:
        lines.append(f"  {datetime.fromtimestamp(p['t']):%H:%M:%S}  "
                     f"{KIND_TEXT.get(p['kind'], p['kind'])}: {WHERE_TEXT[p['where']]}")
    lines += ["", report["verdict"]]
    return "\n".join(lines) + "\n"


def save(report: dict, folder: str = REPORTS_DIR) -> str:
    """Write the report as text. Returns the file path."""
    os.makedirs(folder, exist_ok=True)
    game = re.sub(r"[^A-Za-z0-9]+", "-", os.path.splitext(report["game"])[0]).strip("-") or "game"
    path = os.path.join(folder, f"{datetime.fromtimestamp(report['start']):%Y-%m-%d_%H%M}_{game}.txt")
    with open(path, "w", encoding="utf-8") as f:
        f.write(format_report(report))
    return path


def latest(folder: str = REPORTS_DIR) -> str | None:
    """Path of the newest saved report, or None."""
    paths = glob.glob(os.path.join(folder, "*.txt"))
    return max(paths, key=os.path.getmtime) if paths else None
