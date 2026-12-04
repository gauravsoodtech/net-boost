import os

from core import session_report as sr

T0 = 1_780_000_000.0   # a fixed start time


def _session(edge_ms=20.0, n=120, router_ms=3.0):
    rec = sr.SessionRecorder("VALORANT-Win64-Shipping.exe", "1.1.1.1", start=T0)
    rec.router_ip = "192.168.1.254"
    for i in range(n):
        rec.add_edge(edge_ms, False, t=T0 + i * 0.5)
    for i in range(n // 2):
        rec.add_router(router_ms, False, t=T0 + i)
    return rec


def test_leg_stats():
    assert sr.leg_stats([]) is None
    silent = sr.leg_stats([(0, None), (1, None)])
    assert silent["avg"] is None and silent["loss_pct"] == 100.0
    stats = sr.leg_stats([(0, 10.0), (1, 20.0), (2, None), (3, 10.0)])
    assert stats["avg"] == 40 / 3
    assert stats["worst"] == 20.0
    assert stats["jitter"] == 10.0          # |20-10| and |10-20|
    assert stats["loss_pct"] == 25.0
    assert 10.0 <= stats["p95"] <= 20.0
    assert sr.leg_stats([(0, 7.0)])["p95"] == 7.0


def test_router_threshold():
    assert sr.router_threshold([]) is None
    assert sr.router_threshold([(0, None)]) is None
    assert sr.router_threshold([(0, 2.0), (1, 3.0), (2, 4.0)]) == 28.0
    assert sr.router_threshold([(0, 40.0), (1, 40.0)]) == 80.0


def test_where_blames_the_right_side():
    fine = [(t, 3.0) for t in range(100)]
    assert sr.where(50, fine, 28.0) == "isp"
    slow = fine[:48] + [(48, 150.0)] + fine[49:]
    assert sr.where(50, slow, 28.0) == "local"
    two_lost = fine[:47] + [(47, None), (48, None)] + fine[49:]
    assert sr.where(50, two_lost, 28.0) == "local"
    one_lost = fine[:48] + [(48, None)] + fine[49:]
    assert sr.where(50, one_lost, 28.0) == "isp"
    assert sr.where(500, fine, 28.0) == "unknown"
    assert sr.where(1, [(0, None), (1, None)], None) == "local"


def test_verdict_branches():
    assert "stable" in sr.verdict(0, 0, 0)
    assert "could not ping your router" in sr.verdict(0, 0, 3)
    assert "past your router" in sr.verdict(1, 4, 0)
    assert "on your Wi-Fi or router" in sr.verdict(4, 1, 0)
    assert "both" in sr.verdict(2, 2, 0)
    assert "A few ping spikes" in sr.verdict(0, 3, 0, minor=True)
    assert "One ping spike" in sr.verdict(0, 0, 1, minor=True)


def test_a_few_spikes_are_normal_but_many_are_not():
    rec = _session(n=1200)                          # 10 minutes, router always fine
    for t in (60, 200, 400):
        rec.add_event("spike", t=T0 + t)
    assert "nothing to fix" in rec.build(end=T0 + 600)["verdict"]
    for t in (450, 500, 550):
        rec.add_event("spike", t=T0 + t)            # 6 in 10 minutes is too many
    assert "past your router" in rec.build(end=T0 + 600)["verdict"]
    lost = _session(n=1200)
    lost.add_event("loss", t=T0 + 60)               # lost packets always count
    assert "past your router" in lost.build(end=T0 + 600)["verdict"]


def test_short_session_gives_no_report():
    assert _session(n=sr.MIN_SAMPLES - 1).build(end=T0 + 30) is None


def test_full_report_counts_problems_by_place():
    rec = _session()
    rec.router[10] = (T0 + 10, 180.0)       # router spiked with the first problem
    rec.add_event("spike", t=T0 + 11)
    rec.add_event("loss", t=T0 + 40)        # router fine here
    rec.add_event("outage", t=T0 + 30)      # router fine here
    report = rec.build(end=T0 + 60)
    assert report["counts"] == {"local": 1, "isp": 2, "unknown": 0}
    assert report["edge"]["avg"] == 20.0
    assert "past your router" in report["verdict"]
    assert [p["where"] for p in report["problems"]] == ["local", "isp", "isp"]


def test_format_report_is_plain_text_without_long_dashes():
    rec = _session()
    rec.add_event("spike", t=T0 + 20)
    text = sr.format_report(rec.build(end=T0 + 600))
    assert "Game: VALORANT-Win64-Shipping.exe" in text
    assert "Internet (1.1.1.1): average 20 ms" in text
    assert "Your router (192.168.1.254): average 3 ms" in text
    assert "Problems: 1" in text and "ping spike: past your router" in text
    assert "(10 min)" in text
    assert "—" not in text and "–" not in text


def test_format_report_handles_missing_router_and_silent_edge():
    rec = sr.SessionRecorder("cs2.exe", "1.1.1.1", start=T0)
    for i in range(sr.MIN_SAMPLES):
        rec.add_edge(None, True, t=T0 + i)
    text = sr.format_report(rec.build(end=T0 + 60))
    assert "no replies at all" in text
    assert "Your router (not found): not measured" in text


def test_save_and_latest(tmp_path):
    assert sr.latest(str(tmp_path)) is None
    path = sr.save(_session().build(end=T0 + 60), str(tmp_path))
    assert os.path.basename(path).endswith("_VALORANT-Win64-Shipping.txt")
    assert sr.latest(str(tmp_path)) == path
    assert "NetBoost match report" in open(path, encoding="utf-8").read()


def test_recorder_timestamps_default_to_now():
    rec = sr.SessionRecorder("cs2.exe", "1.1.1.1")
    rec.add_edge(12.0, False)
    rec.add_router(None, True)
    rec.add_event("spike")
    assert rec.edge[0][1] == 12.0 and rec.router[0][1] is None
    assert rec.events[0][1] == "spike" and rec.events[0][0] >= rec.start
