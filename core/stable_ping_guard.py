"""Pure telemetry classifier for supported stable-ping game sessions.

``StablePingGuard`` compares a short recent window with a rolling, robust
baseline.  It reports state transitions only; it cannot apply settings or call
platform services.  Callers remain responsible for rendering the metric-only
events and deciding what diagnostic UI to offer.
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass
from enum import Enum
import math
from statistics import median
import time


SUPPORTED_GAMES = frozenset(
    {
        "valorant-win64-shipping.exe",
        "cs2.exe",
    }
)


class GuardState(str, Enum):
    """Lifecycle state for the current supported-game session."""

    IDLE = "idle"
    WARMING = "warming"
    MONITORING = "monitoring"
    DEGRADED = "degraded"


class EventKind(str, Enum):
    """Observable condition transitions emitted by :class:`StablePingGuard`."""

    SPIKE_BURST = "spike_burst"
    LOSS_BURST = "loss_burst"
    RECOVERED = "recovered"
    TARGET_UNAVAILABLE = "target_unavailable"


@dataclass(frozen=True, slots=True)
class GuardConfig:
    """Detection tuning values.

    Defaults assume one reading about every 500 ms.  Twenty successful probes
    establish the initial baseline; later clean readings roll into it after
    leaving the recent window.
    """

    baseline_samples: int = 60
    warmup_successes: int = 20
    recent_samples: int = 20
    loss_min_samples: int = 10
    spike_window: int = 3
    spike_count: int = 2
    spike_ratio: float = 1.35
    spike_delta_ms: float = 15.0
    spike_mad_factor: float = 6.0
    loss_floor_pct: float = 20.0
    loss_delta_pct: float = 10.0
    unavailable_samples: int = 3
    recovery_clean_samples: int = 5
    condition_transition_samples: int = 2
    max_sample_gap_s: float = 10.0

    def __post_init__(self) -> None:
        count_fields = {
            "baseline_samples": self.baseline_samples,
            "warmup_successes": self.warmup_successes,
            "recent_samples": self.recent_samples,
            "loss_min_samples": self.loss_min_samples,
            "spike_window": self.spike_window,
            "spike_count": self.spike_count,
            "unavailable_samples": self.unavailable_samples,
            "recovery_clean_samples": self.recovery_clean_samples,
            "condition_transition_samples": self.condition_transition_samples,
        }
        for name, value in count_fields.items():
            if isinstance(value, bool) or not isinstance(value, int) or value < 1:
                raise ValueError(f"{name} must be a positive integer")

        numeric_fields = {
            "spike_ratio": self.spike_ratio,
            "spike_delta_ms": self.spike_delta_ms,
            "spike_mad_factor": self.spike_mad_factor,
            "loss_floor_pct": self.loss_floor_pct,
            "loss_delta_pct": self.loss_delta_pct,
            "max_sample_gap_s": self.max_sample_gap_s,
        }
        for name, value in numeric_fields.items():
            if (
                isinstance(value, bool)
                or not isinstance(value, (int, float))
                or not math.isfinite(float(value))
            ):
                raise ValueError(f"{name} must be finite")

        if self.baseline_samples < self.warmup_successes:
            raise ValueError("baseline_samples must be >= warmup_successes")
        if self.recent_samples < self.loss_min_samples:
            raise ValueError("recent_samples must be >= loss_min_samples")
        if not 1 <= self.spike_count <= self.spike_window:
            raise ValueError("spike_count must be within spike_window")
        if self.unavailable_samples < 1 or self.recovery_clean_samples < 1:
            raise ValueError("transition sample counts must be positive")
        if self.spike_ratio <= 1.0 or self.spike_delta_ms < 0.0:
            raise ValueError("spike threshold values are invalid")
        if self.spike_mad_factor < 0.0:
            raise ValueError("spike_mad_factor cannot be negative")
        if not 0.0 < self.loss_floor_pct <= 100.0:
            raise ValueError("loss_floor_pct must be greater than 0 and at most 100")
        if not 0.0 <= self.loss_delta_pct <= 100.0:
            raise ValueError("loss_delta_pct must be between 0 and 100")
        if self.max_sample_gap_s <= 0.0:
            raise ValueError("max_sample_gap_s must be positive")


@dataclass(frozen=True, slots=True)
class GuardSnapshot:
    """Immutable, integration-friendly view of current guard state."""

    state: GuardState
    game: str | None
    host: str | None
    baseline_ms: float | None
    threshold_ms: float | None
    recent_loss_pct: float
    sample_count: int
    condition: EventKind | None = None


@dataclass(frozen=True, slots=True)
class GuardEvent:
    """Metric-only transition event; contains no action or settings payload."""

    kind: EventKind
    snapshot: GuardSnapshot
    previous_kind: EventKind | None = None


@dataclass(frozen=True, slots=True)
class _Sample:
    latency_ms: float | None
    timed_out: bool
    observed_at: float


class StablePingGuard:
    """Classify relative ping degradation for VALORANT and CS2 sessions.

    A host change is always explicit through :meth:`reset_host`.  Samples for a
    different host are treated as stale and ignored, which protects a freshly
    reset baseline from an in-flight reading emitted by the previous target.
    """

    def __init__(self, config: GuardConfig | None = None) -> None:
        self.config = config or GuardConfig()
        self._baseline: deque[_Sample] = deque(maxlen=self.config.baseline_samples)
        self._recent: deque[_Sample] = deque()
        tail_size = max(
            self.config.spike_window,
            self.config.unavailable_samples,
            self.config.recovery_clean_samples,
        )
        self._tail: deque[_Sample] = deque(maxlen=tail_size)
        self._state = GuardState.IDLE
        self._game: str | None = None
        self._host: str | None = None
        self._sample_count = 0
        self._warmed = False
        self._condition: EventKind | None = None
        self._clean_streak = 0
        self._pending_condition: EventKind | None = None
        self._pending_condition_count = 0
        self._last_sample_at: float | None = None

    @property
    def is_active(self) -> bool:
        """Return whether a supported-game session is active."""

        return self._state is not GuardState.IDLE

    def start_session(self, exe_name: str, host: str) -> bool:
        """Start a fresh session when *exe_name* is supported.

        Unsupported executables leave the guard idle and return ``False``.
        """

        game = self._normalise_game(exe_name)
        target = self._normalise_host(host)
        if (
            game in SUPPORTED_GAMES
            and self.is_active
            and game == self._game
            and target == self._host
        ):
            return True
        self.stop_session()
        if game not in SUPPORTED_GAMES:
            return False

        self._game = game
        self._host = target
        self._state = GuardState.WARMING
        return True

    def stop_session(self) -> None:
        """Stop monitoring and discard all session telemetry."""

        self._baseline.clear()
        self._recent.clear()
        self._tail.clear()
        self._state = GuardState.IDLE
        self._game = None
        self._host = None
        self._sample_count = 0
        self._warmed = False
        self._condition = None
        self._clean_streak = 0
        self._pending_condition = None
        self._pending_condition_count = 0
        self._last_sample_at = None

    def reset_host(self, host: str) -> None:
        """Switch target and require a new baseline for the active session."""

        target = self._normalise_host(host)
        if not self.is_active:
            raise RuntimeError("cannot reset host without an active session")
        if target == self._host:
            return

        self._baseline.clear()
        self._recent.clear()
        self._tail.clear()
        self._host = target
        self._sample_count = 0
        self._warmed = False
        self._condition = None
        self._clean_streak = 0
        self._pending_condition = None
        self._pending_condition_count = 0
        self._last_sample_at = None
        self._state = GuardState.WARMING

    def observe(
        self,
        host: str,
        latency_ms: float | None,
        timed_out: bool,
    ) -> tuple[GuardEvent, ...]:
        """Record one probe and return zero or more transition events.

        Readings for a non-current host are stale and return an empty tuple
        without changing counters or windows.
        """

        if not self.is_active:
            return ()

        target = self._normalise_host(host)
        if target != self._host:
            return ()

        now = time.monotonic()
        sample = self._make_sample(latency_ms, timed_out, now)
        if (
            self._last_sample_at is not None
            and now - self._last_sample_at > self.config.max_sample_gap_s
        ):
            self._restart_warmup_after_gap()

        self._sample_count += 1
        self._tail.append(sample)
        self._last_sample_at = now

        if not self._warmed:
            self._baseline.append(sample)
            warmup_loss = self._loss_pct(self._baseline)
            if (
                self._successful_count(self._baseline) >= self.config.warmup_successes
                and warmup_loss < self.config.loss_floor_pct
            ):
                self._warmed = True
                if self._condition is None:
                    self._state = GuardState.MONITORING
        else:
            self._append_recent(sample)

        candidate = self._classify_candidate()

        if self._condition is not None:
            if candidate is not None and candidate is not self._condition:
                self._clean_streak = 0
                if candidate is not EventKind.TARGET_UNAVAILABLE:
                    if candidate is self._pending_condition:
                        self._pending_condition_count += 1
                    else:
                        self._pending_condition = candidate
                        self._pending_condition_count = 1
                    if (
                        self._pending_condition_count
                        < self.config.condition_transition_samples
                    ):
                        return ()
                previous = self._condition
                self._condition = candidate
                self._pending_condition = None
                self._pending_condition_count = 0
                self._state = GuardState.DEGRADED
                return (GuardEvent(candidate, self.snapshot(), previous),)

            self._pending_condition = None
            self._pending_condition_count = 0
            if self._is_clean_for_recovery(sample):
                self._clean_streak += 1
            else:
                self._clean_streak = 0

            if (
                candidate is None
                and self._clean_streak >= self.config.recovery_clean_samples
            ):
                previous = self._condition
                self._condition = None
                self._clean_streak = 0
                self._fold_clean_tail_into_baseline()
                self._state = GuardState.MONITORING if self._warmed else GuardState.WARMING
                return (GuardEvent(EventKind.RECOVERED, self.snapshot(), previous),)
            return ()

        if candidate is None:
            return ()

        self._condition = candidate
        self._clean_streak = 0
        self._pending_condition = None
        self._pending_condition_count = 0
        self._state = GuardState.DEGRADED
        return (GuardEvent(candidate, self.snapshot()),)

    def snapshot(self) -> GuardSnapshot:
        """Return an immutable snapshot of current metrics and state."""

        baseline_ms, threshold_ms = self._latency_threshold()
        recent_window = self._bounded_recent() if self._recent else self._baseline
        return GuardSnapshot(
            state=self._state,
            game=self._game,
            host=self._host,
            baseline_ms=baseline_ms,
            threshold_ms=threshold_ms,
            recent_loss_pct=self._loss_pct(recent_window),
            sample_count=self._sample_count,
            condition=self._condition,
        )

    def _append_recent(self, sample: _Sample) -> None:
        if len(self._recent) >= self.config.recent_samples:
            oldest = self._recent.popleft()
            if self._condition is None and self._is_baseline_eligible(oldest):
                self._baseline.append(oldest)
        self._recent.append(sample)

    def _classify_candidate(self) -> EventKind | None:
        unavailable = self._unavailable_candidate()
        if unavailable is not None:
            return unavailable
        if not self._warmed:
            if (
                len(self._baseline) >= self.config.loss_min_samples
                and self._loss_pct(self._baseline) >= self.config.loss_floor_pct
            ):
                return EventKind.LOSS_BURST
            return None
        if self._is_loss_burst():
            return EventKind.LOSS_BURST
        if self._is_spike_burst():
            return EventKind.SPIKE_BURST
        return None

    def _unavailable_candidate(self) -> EventKind | None:
        count = self.config.unavailable_samples
        if len(self._tail) < count:
            return None
        window = list(self._tail)[-count:]
        if (
            self._window_within_time_limit(window)
            and all(sample.timed_out for sample in window)
        ):
            return EventKind.TARGET_UNAVAILABLE
        return None

    def _is_loss_burst(self) -> bool:
        recent = self._bounded_recent()
        if len(recent) < self.config.loss_min_samples:
            return False
        recent_loss = self._loss_pct(recent)
        baseline_loss = self._loss_pct(self._baseline)
        threshold = max(
            self.config.loss_floor_pct,
            baseline_loss + self.config.loss_delta_pct,
        )
        return recent_loss >= threshold

    def _is_spike_burst(self) -> bool:
        count = self.config.spike_window
        if len(self._tail) < count:
            return False
        _baseline_ms, threshold_ms = self._latency_threshold()
        if threshold_ms is None:
            return False
        window = list(self._tail)[-count:]
        if not self._window_within_time_limit(window):
            return False
        spikes = sum(
            1
            for sample in window
            if not sample.timed_out
            and sample.latency_ms is not None
            and sample.latency_ms > threshold_ms
        )
        return spikes >= self.config.spike_count

    def _latency_threshold(self) -> tuple[float | None, float | None]:
        values = [
            sample.latency_ms
            for sample in self._baseline
            if not sample.timed_out and sample.latency_ms is not None
        ]
        if len(values) < self.config.warmup_successes:
            return None, None

        baseline_ms = float(median(values))
        deviations = [abs(value - baseline_ms) for value in values]
        mad_ms = float(median(deviations)) if deviations else 0.0
        threshold_ms = max(
            baseline_ms * self.config.spike_ratio,
            baseline_ms + self.config.spike_delta_ms,
            baseline_ms + self.config.spike_mad_factor * max(mad_ms, 1.0),
        )
        return baseline_ms, threshold_ms

    def _is_clean_for_recovery(self, sample: _Sample) -> bool:
        if sample.timed_out or sample.latency_ms is None:
            return False
        _baseline_ms, threshold_ms = self._latency_threshold()
        if threshold_ms is None:
            return True
        return sample.latency_ms <= threshold_ms

    def _fold_clean_tail_into_baseline(self) -> None:
        # During warm-up every accepted sample already enters the baseline.
        # A non-empty recent window means these recovery samples have not.
        if not self._recent:
            return
        count = self.config.recovery_clean_samples
        for sample in list(self._tail)[-count:]:
            if self._is_baseline_eligible(sample):
                self._baseline.append(sample)
        self._recent.clear()

    def _is_baseline_eligible(self, sample: _Sample) -> bool:
        if sample.timed_out or sample.latency_ms is None:
            return False
        _baseline_ms, threshold_ms = self._latency_threshold()
        return threshold_ms is None or sample.latency_ms <= threshold_ms

    def _restart_warmup_after_gap(self) -> None:
        """Discard incomparable windows after monitoring pauses for too long."""
        self._baseline.clear()
        self._recent.clear()
        self._tail.clear()
        self._sample_count = 0
        self._warmed = False
        self._condition = None
        self._clean_streak = 0
        self._pending_condition = None
        self._pending_condition_count = 0
        self._last_sample_at = None
        self._state = GuardState.WARMING

    def _bounded_recent(self) -> list[_Sample]:
        if not self._recent:
            return []
        newest = self._recent[-1].observed_at
        return [
            sample
            for sample in self._recent
            if newest - sample.observed_at <= self.config.max_sample_gap_s
        ]

    def _window_within_time_limit(self, samples: list[_Sample]) -> bool:
        if not samples:
            return False
        return (
            samples[-1].observed_at - samples[0].observed_at
            <= self.config.max_sample_gap_s
        )

    @staticmethod
    def _successful_count(samples) -> int:
        return sum(1 for sample in samples if not sample.timed_out)

    @staticmethod
    def _loss_pct(samples) -> float:
        if not samples:
            return 0.0
        lost = sum(1 for sample in samples if sample.timed_out)
        return (lost / len(samples)) * 100.0

    @staticmethod
    def _normalise_game(exe_name: str) -> str:
        if not isinstance(exe_name, str):
            raise TypeError("exe_name must be a string")
        return exe_name.strip().lower()

    @staticmethod
    def _normalise_host(host: str) -> str:
        if not isinstance(host, str):
            raise TypeError("host must be a string")
        target = host.strip().lower()
        if not target:
            raise ValueError("host cannot be empty")
        return target

    @staticmethod
    def _make_sample(
        latency_ms: float | None,
        timed_out: bool,
        observed_at: float,
    ) -> _Sample:
        if not isinstance(timed_out, bool):
            raise TypeError("timed_out must be a bool")
        if timed_out:
            return _Sample(None, True, observed_at)
        if latency_ms is None:
            raise ValueError("latency_ms is required for a successful reading")
        if isinstance(latency_ms, bool):
            raise ValueError("latency_ms must not be a bool")
        try:
            value = float(latency_ms)
        except (TypeError, ValueError) as exc:
            raise ValueError("latency_ms must be a finite non-negative number") from exc
        if not math.isfinite(value) or value < 0.0:
            raise ValueError("latency_ms must be a finite non-negative number")
        return _Sample(value, False, observed_at)


__all__ = [
    "SUPPORTED_GAMES",
    "EventKind",
    "GuardConfig",
    "GuardEvent",
    "GuardSnapshot",
    "GuardState",
    "StablePingGuard",
]
