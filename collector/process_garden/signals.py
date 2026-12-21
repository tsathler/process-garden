"""Deterministic, in-memory statistical signal detection for Process Garden snapshots.

Uses only the Python standard library and keeps bounded per-identity sliding
windows keyed by ``(pid, create_time)``.
"""

from __future__ import annotations

import json
import math
import statistics
from collections import deque
from dataclasses import asdict, dataclass
from typing import Any

from .collector import Snapshot

SIGNALS_SCHEMA_VERSION = 1
_MAD_CONSISTENCY_FACTOR = 0.6745


@dataclass(frozen=True, slots=True)
class ProcessSignal:
    """One detected statistical signal and its explainable evidence."""

    kind: str
    score: float
    evidence: dict[str, Any]


@dataclass(frozen=True, slots=True)
class ProcessInsight:
    """Signal summary for one active process identity."""

    pid: int
    create_time: float
    name: str
    status: str
    anomaly_score: float
    samples_seen: int
    cpu_samples: int
    signals: list[ProcessSignal]


@dataclass(frozen=True, slots=True)
class SignalsSummary:
    """Aggregate counts across all tracked process identities."""

    tracked_count: int
    warming_up_count: int
    anomalous_count: int


@dataclass(frozen=True, slots=True)
class SignalsReport:
    """JSON-serializable report returned by ``GET /v1/signals``."""

    schema_version: int
    sequence: int
    collected_at: str
    interval_ms: int
    snapshot_status: str
    window_size: int
    summary: SignalsSummary
    processes: list[ProcessInsight]

    def to_dict(self) -> dict[str, Any]:
        """Return plain Python values suitable for ``json.dumps``."""
        return asdict(self)

    def to_json(self) -> str:
        """Serialize this report as compact JSON."""
        return json.dumps(self.to_dict(), separators=(",", ":"))


class SignalAnalyzer:
    """Maintain bounded sliding windows and detect CPU spikes and RSS growth."""

    def __init__(
        self,
        window_size: int = 30,
        min_cpu_samples: int = 6,
        min_rss_samples: int = 6,
        cpu_z_threshold: float = 3.5,
        cpu_min_delta: float = 10.0,
        rss_min_slope_bytes_per_sample: float = 65_536.0,
        rss_min_total_growth_bytes: int = 1_048_576,
        rss_min_r2: float = 0.7,
    ):
        if window_size < 2:
            raise ValueError("window_size must be at least 2")
        if min_cpu_samples < 1:
            raise ValueError("min_cpu_samples must be at least 1")
        if min_rss_samples < 2:
            raise ValueError("min_rss_samples must be at least 2")
        if cpu_z_threshold <= 0:
            raise ValueError("cpu_z_threshold must be greater than zero")
        if cpu_min_delta < 0:
            raise ValueError("cpu_min_delta must be non-negative")
        if not 0.0 <= rss_min_r2 <= 1.0:
            raise ValueError("rss_min_r2 must be between 0.0 and 1.0")

        self.window_size = window_size
        self.min_cpu_samples = min_cpu_samples
        self.min_rss_samples = min_rss_samples
        self.cpu_z_threshold = cpu_z_threshold
        self.cpu_min_delta = cpu_min_delta
        self.rss_min_slope_bytes_per_sample = rss_min_slope_bytes_per_sample
        self.rss_min_total_growth_bytes = rss_min_total_growth_bytes
        self.rss_min_r2 = rss_min_r2
        self._windows: dict[tuple[int, float], deque[tuple[int, float | None, int]]] = {}

    @property
    def tracked_count(self) -> int:
        """Number of process identities currently retained in memory."""
        return len(self._windows)

    def update(self, snapshot: Snapshot) -> SignalsReport:
        """Ingest one snapshot and produce a deterministic signals report."""
        seen: set[tuple[int, float]] = set()
        warming_up_count = 0
        anomalous: list[ProcessInsight] = []

        for record in snapshot.processes:
            identity = (record.pid, record.create_time)
            seen.add(identity)
            history = self._windows.get(identity)
            if history is None:
                history = deque(maxlen=self.window_size)
                self._windows[identity] = history
            history.append((snapshot.sequence, record.cpu_percent, record.memory_rss_bytes))

            cpu_values = [cpu for _, cpu, _ in history if cpu is not None]
            rss_values = [rss for _, _, rss in history]

            cpu_ready = record.cpu_percent is not None and len(cpu_values) >= (
                self.min_cpu_samples + 1
            )
            rss_ready = len(rss_values) >= self.min_rss_samples

            signals: list[ProcessSignal] = []
            if cpu_ready and record.cpu_percent is not None:
                cpu_signal = self._detect_cpu_spike(cpu_values[:-1], record.cpu_percent)
                if cpu_signal is not None:
                    signals.append(cpu_signal)
            if rss_ready:
                rss_signal = self._detect_rss_growth(rss_values)
                if rss_signal is not None:
                    signals.append(rss_signal)

            if signals:
                score = round(max(signal.score for signal in signals), 4)
                anomalous.append(
                    ProcessInsight(
                        pid=record.pid,
                        create_time=record.create_time,
                        name=record.name,
                        status="anomalous",
                        anomaly_score=score,
                        samples_seen=len(history),
                        cpu_samples=len(cpu_values),
                        signals=signals,
                    )
                )
            elif not (cpu_ready or rss_ready):
                warming_up_count += 1

        if snapshot.status == "ok":
            self._windows = {
                identity: window for identity, window in self._windows.items() if identity in seen
            }
        else:
            # Partial snapshots retain briefly missing identities, but bound memory
            # when Windows keeps returning AccessDenied on unrelated system processes.
            self._windows = {
                identity: window
                for identity, window in self._windows.items()
                if identity in seen or (snapshot.sequence - window[-1][0]) < self.window_size
            }

        anomalous.sort(key=lambda item: (-item.anomaly_score, item.pid, item.create_time))
        return SignalsReport(
            schema_version=SIGNALS_SCHEMA_VERSION,
            sequence=snapshot.sequence,
            collected_at=snapshot.collected_at,
            interval_ms=snapshot.interval_ms,
            snapshot_status=snapshot.status,
            window_size=self.window_size,
            summary=SignalsSummary(
                tracked_count=len(self._windows),
                warming_up_count=warming_up_count,
                anomalous_count=len(anomalous),
            ),
            processes=anomalous,
        )

    def _detect_cpu_spike(self, baseline: list[float], current: float) -> ProcessSignal | None:
        baseline_median = float(statistics.median(baseline))
        mad = float(statistics.median(abs(value - baseline_median) for value in baseline))
        delta = current - baseline_median

        if delta < self.cpu_min_delta:
            return None

        if mad > 0.0:
            modified_z = _MAD_CONSISTENCY_FACTOR * delta / mad
            if modified_z < self.cpu_z_threshold:
                return None
            ratio = (modified_z - self.cpu_z_threshold) / self.cpu_z_threshold
            score = min(1.0, max(0.5, 0.5 + 0.5 * ratio))
            reason = "modified_z"
            z_value: float | None = round(modified_z, 4)
        else:
            step_scale = max(self.cpu_min_delta, 1.0)
            ratio = (delta - self.cpu_min_delta) / step_scale
            score = min(1.0, max(0.5, 0.5 + 0.5 * ratio))
            reason = "mad_zero_step"
            z_value = None

        return ProcessSignal(
            kind="cpu_spike",
            score=round(score, 4),
            evidence={
                "current": round(current, 4),
                "median": round(baseline_median, 4),
                "mad": round(mad, 4),
                "modified_z": z_value,
                "delta": round(delta, 4),
                "reason": reason,
            },
        )

    def _detect_rss_growth(self, rss_values: list[int]) -> ProcessSignal | None:
        n = len(rss_values)
        mean_x = (n - 1) / 2.0
        mean_y = sum(rss_values) / n
        ss_xx = sum((i - mean_x) ** 2 for i in range(n))
        ss_xy = sum((i - mean_x) * (value - mean_y) for i, value in enumerate(rss_values))
        ss_yy = sum((value - mean_y) ** 2 for value in rss_values)

        slope = ss_xy / ss_xx
        total_growth = rss_values[-1] - rss_values[0]
        r2 = (ss_xy * ss_xy) / (ss_xx * ss_yy) if ss_yy > 0.0 else 0.0

        if (
            slope < self.rss_min_slope_bytes_per_sample
            or total_growth < self.rss_min_total_growth_bytes
            or r2 < self.rss_min_r2
        ):
            return None

        r2_span = max(1.0 - self.rss_min_r2, 1e-6)
        score = min(1.0, max(0.5, 0.5 + 0.5 * (r2 - self.rss_min_r2) / r2_span))
        return ProcessSignal(
            kind="rss_growth",
            score=round(score, 4),
            evidence={
                "slope_bytes_per_sample": round(slope, 2),
                "total_growth_bytes": total_growth,
                "r2": round(r2, 4),
                "start_rss_bytes": rss_values[0],
                "current_rss_bytes": rss_values[-1],
                "samples": n,
            },
        )


@dataclass(slots=True)
class _EwmaState:
    last_seq: int = 0
    samples_seen: int = 0
    cpu_samples: int = 0
    cpu_mean: float | None = None
    cpu_var: float = 0.0
    last_rss: int = 0
    rss_diff_ewma: float | None = None


class EwmaSignalDetector:
    """Experimental O(1) EWMA detector for deterministic side-by-side evals.

    Not wired into ``CollectorAPI``; ``SignalAnalyzer`` remains the production
    detector. Uses only Python stdlib.
    """

    def __init__(
        self,
        alpha: float = 0.2,
        window_size: int = 30,
        min_samples: int = 6,
        cpu_z_threshold: float = 3.5,
        cpu_min_delta: float = 10.0,
        rss_min_ewma_delta_bytes: float = 65_536.0,
    ):
        if not 0.0 < alpha < 1.0:
            raise ValueError("alpha must be between 0.0 and 1.0")
        if window_size < 2:
            raise ValueError("window_size must be at least 2")
        if min_samples < 2:
            raise ValueError("min_samples must be at least 2")
        if cpu_z_threshold <= 0:
            raise ValueError("cpu_z_threshold must be greater than zero")
        if cpu_min_delta < 0:
            raise ValueError("cpu_min_delta must be non-negative")

        self.alpha = alpha
        self.window_size = window_size
        self.min_samples = min_samples
        self.cpu_z_threshold = cpu_z_threshold
        self.cpu_min_delta = cpu_min_delta
        self.rss_min_ewma_delta_bytes = rss_min_ewma_delta_bytes
        self._states: dict[tuple[int, float], _EwmaState] = {}

    @property
    def tracked_count(self) -> int:
        return len(self._states)

    def update(self, snapshot: Snapshot) -> SignalsReport:
        seen: set[tuple[int, float]] = set()
        warming_up_count = 0
        anomalous: list[ProcessInsight] = []

        for record in snapshot.processes:
            identity = (record.pid, record.create_time)
            seen.add(identity)
            state = self._states.get(identity)
            if state is None:
                state = _EwmaState(last_rss=record.memory_rss_bytes)
                self._states[identity] = state
            else:
                rss_diff = record.memory_rss_bytes - state.last_rss
                state.last_rss = record.memory_rss_bytes
                if state.rss_diff_ewma is None:
                    state.rss_diff_ewma = float(rss_diff)
                else:
                    state.rss_diff_ewma = (
                        self.alpha * rss_diff + (1.0 - self.alpha) * state.rss_diff_ewma
                    )

            state.last_seq = snapshot.sequence
            state.samples_seen += 1
            signals: list[ProcessSignal] = []

            if record.cpu_percent is not None:
                cpu = record.cpu_percent
                if state.cpu_samples >= self.min_samples and state.cpu_mean is not None:
                    cpu_signal = self._detect_cpu_spike(cpu, state.cpu_mean, state.cpu_var)
                    if cpu_signal is not None:
                        signals.append(cpu_signal)
                if state.cpu_mean is None:
                    state.cpu_mean = cpu
                    state.cpu_var = 0.0
                else:
                    diff = cpu - state.cpu_mean
                    state.cpu_mean += self.alpha * diff
                    state.cpu_var = (1.0 - self.alpha) * (state.cpu_var + self.alpha * diff * diff)
                state.cpu_samples += 1

            if (
                state.samples_seen >= self.min_samples
                and state.rss_diff_ewma is not None
                and state.rss_diff_ewma >= self.rss_min_ewma_delta_bytes
            ):
                ratio = (state.rss_diff_ewma - self.rss_min_ewma_delta_bytes) / max(
                    self.rss_min_ewma_delta_bytes, 1.0
                )
                score = min(1.0, max(0.5, 0.5 + 0.5 * ratio))
                signals.append(
                    ProcessSignal(
                        kind="rss_growth",
                        score=round(score, 4),
                        evidence={
                            "ewma_delta_bytes_per_sample": round(state.rss_diff_ewma, 2),
                            "samples": state.samples_seen,
                        },
                    )
                )

            if signals:
                score = round(max(signal.score for signal in signals), 4)
                anomalous.append(
                    ProcessInsight(
                        pid=record.pid,
                        create_time=record.create_time,
                        name=record.name,
                        status="anomalous",
                        anomaly_score=score,
                        samples_seen=state.samples_seen,
                        cpu_samples=state.cpu_samples,
                        signals=signals,
                    )
                )
            elif state.samples_seen < self.min_samples and state.cpu_samples < self.min_samples:
                warming_up_count += 1

        if snapshot.status == "ok":
            self._states = {
                identity: state for identity, state in self._states.items() if identity in seen
            }
        else:
            self._states = {
                identity: state
                for identity, state in self._states.items()
                if identity in seen or (snapshot.sequence - state.last_seq) < self.window_size
            }

        anomalous.sort(key=lambda item: (-item.anomaly_score, item.pid, item.create_time))
        return SignalsReport(
            schema_version=SIGNALS_SCHEMA_VERSION,
            sequence=snapshot.sequence,
            collected_at=snapshot.collected_at,
            interval_ms=snapshot.interval_ms,
            snapshot_status=snapshot.status,
            window_size=self.window_size,
            summary=SignalsSummary(
                tracked_count=len(self._states),
                warming_up_count=warming_up_count,
                anomalous_count=len(anomalous),
            ),
            processes=anomalous,
        )

    def _detect_cpu_spike(
        self, current: float, mean: float, variance: float
    ) -> ProcessSignal | None:
        delta = current - mean
        if delta < self.cpu_min_delta:
            return None
        std = math.sqrt(variance)
        if std > 0.0:
            z_score = delta / std
            if z_score < self.cpu_z_threshold:
                return None
            ratio = (z_score - self.cpu_z_threshold) / self.cpu_z_threshold
            score = min(1.0, max(0.5, 0.5 + 0.5 * ratio))
            reason = "ewma_z"
            z_value: float | None = round(z_score, 4)
        else:
            step_scale = max(self.cpu_min_delta, 1.0)
            ratio = (delta - self.cpu_min_delta) / step_scale
            score = min(1.0, max(0.5, 0.5 + 0.5 * ratio))
            reason = "ewma_zero_std"
            z_value = None
        return ProcessSignal(
            kind="cpu_spike",
            score=round(score, 4),
            evidence={
                "current": round(current, 4),
                "ewma_mean": round(mean, 4),
                "ewma_std": round(std, 4),
                "z_score": z_value,
                "delta": round(delta, 4),
                "reason": reason,
            },
        )
