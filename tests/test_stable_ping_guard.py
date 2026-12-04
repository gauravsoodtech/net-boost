"""Focused unit tests for the pure Stable Ping Guard classifier."""

from __future__ import annotations

import ast
from dataclasses import FrozenInstanceError, fields
from pathlib import Path

import pytest

import core.stable_ping_guard as guard_module
from core.stable_ping_guard import (
    EventKind,
    GuardConfig,
    GuardEvent,
    GuardSnapshot,
    GuardState,
    StablePingGuard,
)

GAME = "valorant-win64-shipping.exe"
HOST = "1.1.1.1"


def _start_guard(*, host: str = HOST, config: GuardConfig | None = None) -> StablePingGuard:
    guard = StablePingGuard(config)
    assert guard.start_session(GAME, host)
    return guard


def _warm(guard: StablePingGuard, *, host: str = HOST, latency: float = 20.0) -> None:
    for _ in range(guard.config.warmup_successes):
        assert guard.observe(host, latency, False) == ()
    assert guard.snapshot().state is GuardState.MONITORING


def _make_spike_burst(
    guard: StablePingGuard,
    *,
    host: str = HOST,
    high: float = 60.0,
    normal: float = 20.0,
) -> tuple[GuardEvent, ...]:
    assert guard.observe(host, high, False) == ()
    assert guard.observe(host, normal, False) == ()
    return guard.observe(host, high, False)


def test_supported_game_session_lifecycle_is_case_insensitive():
    guard = StablePingGuard()
    assert guard.start_session('CS2.EXE', ' Game.Example ')
    assert guard.is_active
    assert guard.snapshot() == GuardSnapshot(
        GuardState.WARMING, 'cs2.exe', 'game.example', None, None, 0.0, 0, None
    )
    guard.stop_session()
    assert not guard.is_active
    assert guard.snapshot().state is GuardState.IDLE


def test_unsupported_game_stays_idle_and_ignores_samples():
    guard = StablePingGuard()
    assert not guard.start_session('other-game.exe', HOST)
    assert guard.observe(HOST, 20.0, False) == ()
    assert guard.snapshot().sample_count == 0


def test_twenty_successful_samples_establish_robust_baseline():
    guard = _start_guard()
    values = [19.0, 20.0, 21.0, 20.0] * 5
    for index, value in enumerate(values):
        assert guard.observe(HOST, value, False) == ()
        expected = GuardState.MONITORING if index == 19 else GuardState.WARMING
        assert guard.snapshot().state is expected
    snapshot = guard.snapshot()
    assert snapshot.baseline_ms == pytest.approx(20.0)
    assert snapshot.threshold_ms >= snapshot.baseline_ms + guard.config.spike_delta_ms


def test_stable_high_latency_becomes_baseline_not_false_spike():
    guard = _start_guard()
    _warm(guard, latency=80.0)
    for value in [82.0, 79.0, 85.0, 81.0, 80.0, 84.0]:
        assert guard.observe(HOST, value, False) == ()
    assert guard.snapshot().baseline_ms == pytest.approx(80.0)


def test_relative_two_of_three_spike_burst_emits_once_then_recovers():
    guard = _start_guard()
    _warm(guard)
    events = _make_spike_burst(guard)
    assert events[0].kind is EventKind.SPIKE_BURST
    assert events[0].snapshot.state is GuardState.DEGRADED
    assert guard.observe(HOST, 60.0, False) == ()
    for _ in range(guard.config.recovery_clean_samples - 1):
        assert guard.observe(HOST, 20.0, False) == ()
    recovered = guard.observe(HOST, 20.0, False)
    assert recovered[0].kind is EventKind.RECOVERED
    assert recovered[0].previous_kind is EventKind.SPIKE_BURST


def test_one_of_three_high_readings_is_not_a_burst():
    guard = _start_guard()
    _warm(guard)
    for value in [20.0, 60.0, 20.0, 20.0, 60.0, 20.0]:
        assert guard.observe(HOST, value, False) == ()


def test_loss_burst_is_relative_to_clean_rolling_baseline():
    guard = _start_guard()
    _warm(guard)
    for _ in range(8):
        assert guard.observe(HOST, 20.0, False) == ()
    assert guard.observe(HOST, None, True) == ()
    events = guard.observe(HOST, None, True)
    assert events[0].kind is EventKind.LOSS_BURST
    assert events[0].snapshot.recent_loss_pct == pytest.approx(20.0)


def test_lossy_warmup_is_never_labeled_stable():
    guard = _start_guard()
    events = []
    for _ in range(5):
        events.extend(guard.observe(HOST, None, True))
        for _ in range(4):
            events.extend(guard.observe(HOST, 20.0, False))
    assert any(event.kind is EventKind.LOSS_BURST for event in events)
    assert all(event.kind is not EventKind.RECOVERED for event in events)
    assert guard.snapshot().state is GuardState.DEGRADED
    assert guard.snapshot().condition is EventKind.LOSS_BURST


def test_three_timeouts_emit_target_unavailable_even_during_warmup():
    guard = _start_guard(
        config=GuardConfig(loss_floor_pct=100.0, loss_delta_pct=100.0)
    )
    assert guard.observe(HOST, None, True) == ()
    assert guard.observe(HOST, None, True) == ()
    events = guard.observe(HOST, None, True)
    assert events[0].kind is EventKind.TARGET_UNAVAILABLE
    assert events[0].snapshot.recent_loss_pct == 100.0
    for _ in range(4):
        assert guard.observe(HOST, 20.0, False) == ()
    recovered = guard.observe(HOST, 20.0, False)
    assert recovered[0].kind is EventKind.RECOVERED
    assert recovered[0].previous_kind is EventKind.TARGET_UNAVAILABLE
    assert recovered[0].snapshot.state is GuardState.WARMING
    assert recovered[0].snapshot.baseline_ms is None


def test_reset_host_restarts_warmup_and_rejects_late_old_host_sample():
    guard = _start_guard()
    _warm(guard, latency=15.0)
    guard.reset_host('9.9.9.9')
    assert guard.snapshot().sample_count == 0
    assert guard.observe(HOST, 500.0, False) == ()
    assert guard.snapshot().sample_count == 0
    _warm(guard, host='9.9.9.9', latency=70.0)
    assert guard.snapshot().baseline_ms == pytest.approx(70.0)
    assert guard.observe('9.9.9.9', 72.0, False) == ()


def test_long_monitoring_gap_discards_incomparable_windows(monkeypatch):
    now = [100.0]
    monkeypatch.setattr(guard_module.time, 'monotonic', lambda: now[0])
    guard = _start_guard(config=GuardConfig(max_sample_gap_s=2.0))
    _warm(guard)
    assert guard.observe(HOST, 60.0, False) == ()
    now[0] = 103.0
    assert guard.observe(HOST, 60.0, False) == ()
    snapshot = guard.snapshot()
    assert snapshot.state is GuardState.WARMING
    assert snapshot.sample_count == 1
    assert snapshot.baseline_ms is None


def test_slow_samples_cannot_form_a_false_spike_burst(monkeypatch):
    now = [100.0]
    monkeypatch.setattr(guard_module.time, "monotonic", lambda: now[0])
    guard = _start_guard(config=GuardConfig(max_sample_gap_s=10.0))
    _warm(guard)

    assert guard.observe(HOST, 60.0, False) == ()
    now[0] = 109.0
    assert guard.observe(HOST, 20.0, False) == ()
    now[0] = 118.0
    assert guard.observe(HOST, 60.0, False) == ()
    assert guard.snapshot().condition is None


def test_slow_samples_cannot_form_a_false_loss_burst(monkeypatch):
    now = [100.0]
    monkeypatch.setattr(guard_module.time, "monotonic", lambda: now[0])
    guard = _start_guard(config=GuardConfig(max_sample_gap_s=10.0))
    _warm(guard)

    for timed_out in [False] * 8 + [True] * 2:
        now[0] += 9.0
        latency = None if timed_out else 20.0
        assert guard.observe(HOST, latency, timed_out) == ()
    assert guard.snapshot().condition is None


def test_successful_readings_are_validated_and_timeout_latency_is_ignored():
    guard = _start_guard()
    with pytest.raises(ValueError):
        guard.observe(HOST, None, False)
    with pytest.raises(ValueError):
        guard.observe(HOST, -1.0, False)
    with pytest.raises(ValueError):
        guard.observe(HOST, float('nan'), False)
    with pytest.raises(TypeError):
        guard.observe(HOST, 20.0, 1)
    with pytest.raises(ValueError):
        guard.observe(HOST, True, False)
    assert guard.observe(HOST, -999.0, True) == ()
    assert guard.snapshot().sample_count == 1


def test_snapshots_and_events_are_frozen_metric_only_values():
    guard = _start_guard()
    _warm(guard)
    event = _make_spike_burst(guard)[0]
    with pytest.raises(FrozenInstanceError):
        event.snapshot.sample_count = 999  # type: ignore[misc]
    with pytest.raises(FrozenInstanceError):
        event.kind = EventKind.LOSS_BURST  # type: ignore[misc]
    snapshot_fields = {field.name for field in fields(GuardSnapshot)}
    event_fields = {field.name for field in fields(GuardEvent)}
    forbidden = {'action', 'callback', 'settings', 'settings_patch', 'target'}
    assert snapshot_fields.isdisjoint(forbidden)
    assert event_fields.isdisjoint(forbidden)


def test_guard_module_has_no_platform_or_mutation_imports():
    source = Path(guard_module.__file__).read_text(encoding='utf-8')
    tree = ast.parse(source)
    imported_roots = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported_roots.update(alias.name.split('.', 1)[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported_roots.add(node.module.split('.', 1)[0])
    forbidden = {'PyQt5', 'psutil', 'subprocess', 'winreg', 'ctypes', 'core', 'ui'}
    assert imported_roots.isdisjoint(forbidden)


def test_reset_requires_active_session_and_empty_hosts_are_rejected():
    guard = StablePingGuard()
    with pytest.raises(RuntimeError):
        guard.reset_host(HOST)
    with pytest.raises(ValueError):
        guard.start_session(GAME, '  ')


def test_repeated_degradation_never_becomes_baseline():
    guard = _start_guard()
    _warm(guard)
    assert _make_spike_burst(guard)[0].kind is EventKind.SPIKE_BURST
    for _ in range(guard.config.recovery_clean_samples - 1):
        assert guard.observe(HOST, 20.0, False) == ()
    assert guard.observe(HOST, 20.0, False)[0].kind is EventKind.RECOVERED

    assert _make_spike_burst(guard)[0].kind is EventKind.SPIKE_BURST
    assert guard.snapshot().baseline_ms == pytest.approx(20.0)


def test_huge_replies_transition_loss_to_spike_instead_of_false_recovery():
    guard = _start_guard()
    _warm(guard)
    for _ in range(8):
        assert guard.observe(HOST, 20.0, False) == ()
    assert guard.observe(HOST, None, True) == ()
    assert guard.observe(HOST, None, True)[0].kind is EventKind.LOSS_BURST

    assert guard.observe(HOST, 500.0, False) == ()
    assert guard.observe(HOST, 500.0, False) == ()
    transition = guard.observe(HOST, 500.0, False)
    assert transition[0].kind is EventKind.SPIKE_BURST
    assert transition[0].previous_kind is EventKind.LOSS_BURST
    assert guard.observe(HOST, 500.0, False) == ()
    assert guard.observe(HOST, 500.0, False) == ()
    assert guard.snapshot().state is GuardState.DEGRADED
    assert guard.snapshot().condition is EventKind.SPIKE_BURST
    assert guard.snapshot().baseline_ms == pytest.approx(20.0)


def test_isolated_outliers_and_timeouts_never_age_into_baseline():
    guard = _start_guard()
    _warm(guard)
    for _ in range(10):
        for value in (60.0, 20.0, 20.0):
            assert guard.observe(HOST, value, False) == ()
    assert guard.snapshot().baseline_ms == pytest.approx(20.0)


def test_high_latency_baseline_detects_meaningful_relative_jump():
    guard = _start_guard()
    _warm(guard, latency=80.0)
    assert guard.observe(HOST, 110.0, False) == ()
    assert guard.observe(HOST, 80.0, False) == ()
    events = guard.observe(HOST, 110.0, False)
    assert events[0].kind is EventKind.SPIKE_BURST
    assert events[0].snapshot.threshold_ms == pytest.approx(108.0)


def test_duplicate_start_and_same_host_reset_are_idempotent():
    guard = _start_guard()
    _warm(guard)
    before = guard.snapshot()
    assert guard.start_session(GAME.upper(), HOST)
    assert guard.snapshot() == before
    guard.reset_host(HOST.upper())
    assert guard.snapshot() == before


@pytest.mark.parametrize(
    "kwargs",
    [
        {"recent_samples": 0, "loss_min_samples": 0},
        {"loss_min_samples": -1},
        {"spike_ratio": float("nan")},
        {"spike_delta_ms": float("inf")},
        {"loss_floor_pct": 0.0},
        {"max_sample_gap_s": 0.0},
        {"condition_transition_samples": 0},
        {"baseline_samples": True},
    ],
)
def test_malformed_config_is_rejected(kwargs):
    with pytest.raises(ValueError):
        GuardConfig(**kwargs)
