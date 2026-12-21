"""Deterministic side-by-side evals: SignalAnalyzer vs. EwmaSignalDetector."""

import math
import time
from dataclasses import dataclass

import pytest
from process_garden.api import MAX_RESPONSE_BYTES
from process_garden.collector import ProcessRecord, Snapshot
from process_garden.signals import (
    SIGNALS_SCHEMA_VERSION,
    ProcessInsight,
    ProcessSignal,
    SignalAnalyzer,
    SignalsReport,
    SignalsSummary,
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
    """Experimental O(1) EWMA detector kept in tests for side-by-side evals."""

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
                cpu_signal: ProcessSignal | None = None
                if state.cpu_samples >= self.min_samples and state.cpu_mean is not None:
                    cpu_signal = self._detect_cpu_spike(cpu, state.cpu_mean, state.cpu_var)
                    if cpu_signal is not None:
                        signals.append(cpu_signal)
                if cpu_signal is None:
                    if state.cpu_mean is None:
                        state.cpu_mean = cpu
                        state.cpu_var = 0.0
                    else:
                        diff = cpu - state.cpu_mean
                        state.cpu_mean += self.alpha * diff
                        state.cpu_var = (1.0 - self.alpha) * (
                            state.cpu_var + self.alpha * diff * diff
                        )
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


def _snapshot(seq: int, records: list[ProcessRecord]) -> Snapshot:
    return Snapshot(
        schema_version=1,
        sequence=seq,
        collected_at=f"2026-12-21T12:{seq // 60:02d}:{seq % 60:02d}+00:00",
        interval_ms=2000,
        status="ok",
        processes=records,
        skipped_count=0,
    )


def test_ewma_parameter_validation():
    with pytest.raises(ValueError, match="alpha"):
        EwmaSignalDetector(alpha=0.0)
    with pytest.raises(ValueError, match="alpha"):
        EwmaSignalDetector(alpha=1.0)
    with pytest.raises(ValueError, match="window_size"):
        EwmaSignalDetector(window_size=1)
    with pytest.raises(ValueError, match="min_samples"):
        EwmaSignalDetector(min_samples=1)


def test_compare_stable_and_high_constant_cpu_zero_false_positives():
    baseline_det = SignalAnalyzer()
    ewma_det = EwmaSignalDetector()
    low_cpu = [4.0, 5.2, 4.8, 5.5, 4.3, 5.0]
    high_cpu = [70.0, 72.0, 71.0, 73.0, 74.0, 71.5]

    for seq in range(1, 25):
        records = [
            ProcessRecord(
                1,
                1.0,
                "steady-low",
                None if seq == 1 else low_cpu[(seq - 2) % len(low_cpu)],
                20_000_000,
            ),
            ProcessRecord(
                2,
                2.0,
                "steady-high",
                None if seq == 1 else high_cpu[(seq - 2) % len(high_cpu)],
                64 * 1024 * 1024,
            ),
        ]
        snap = _snapshot(seq, records)
        assert baseline_det.update(snap).summary.anomalous_count == 0
        assert ewma_det.update(snap).summary.anomalous_count == 0


def test_compare_short_cpu_spike_latency_and_recovery():
    baseline_det = SignalAnalyzer()
    ewma_det = EwmaSignalDetector()
    cpu_pattern = [3.2, 3.6, 3.4, 3.8, 3.5, 3.3, 3.7]
    baseline_first: int | None = None
    ewma_first: int | None = None

    for seq in range(1, 14):
        if seq == 1:
            cpu: float | None = None
        elif seq <= 8:
            cpu = cpu_pattern[(seq - 2) % len(cpu_pattern)]
        elif seq <= 10:
            cpu = 85.0
        else:
            cpu = 3.5

        snap = _snapshot(seq, [ProcessRecord(10, 1.0, "bursty", cpu, 20_000_000)])
        base_report = baseline_det.update(snap)
        ewma_report = ewma_det.update(snap)

        if baseline_first is None and base_report.summary.anomalous_count == 1:
            baseline_first = seq
        if ewma_first is None and ewma_report.summary.anomalous_count == 1:
            ewma_first = seq
        if seq >= 11:
            assert base_report.summary.anomalous_count == 0
            assert ewma_report.summary.anomalous_count == 0

    assert baseline_first == 9
    assert ewma_first == 9


def test_compare_rss_step_vs_linear_leak_tradeoff():
    baseline_det = SignalAnalyzer()
    ewma_det = EwmaSignalDetector()
    base_rss = 50 * 1024 * 1024
    step_jump = 10 * 1024 * 1024
    leak_per_tick = 512 * 1024

    baseline_step_fp = False
    ewma_step_fp = False
    baseline_leak_first: int | None = None
    ewma_leak_first: int | None = None

    for seq in range(1, 13):
        snap = _snapshot(
            seq,
            [
                ProcessRecord(
                    30,
                    3.0,
                    "step",
                    None if seq == 1 else 2.0,
                    base_rss + (0 if seq == 1 else step_jump),
                ),
                ProcessRecord(
                    31, 4.0, "leak", None if seq == 1 else 2.0, base_rss + (seq - 1) * leak_per_tick
                ),
            ],
        )
        base_pids = {item.pid for item in baseline_det.update(snap).processes}
        ewma_pids = {item.pid for item in ewma_det.update(snap).processes}

        baseline_step_fp = baseline_step_fp or (30 in base_pids)
        ewma_step_fp = ewma_step_fp or (30 in ewma_pids)
        if baseline_leak_first is None and 31 in base_pids:
            baseline_leak_first = seq
        if ewma_leak_first is None and 31 in ewma_pids:
            ewma_leak_first = seq

    # Both detect linear leak immediately at min_samples=6; OLS rejects the
    # single early step allocation while EWMA over-reacts due to exponential decay.
    assert baseline_leak_first == 6
    assert ewma_leak_first == 6
    assert baseline_step_fp is False
    assert ewma_step_fp is True


def test_compare_scale_500_processes_within_budget():
    baseline_det = SignalAnalyzer()
    ewma_det = EwmaSignalDetector()
    population = 500
    base_rss = 32 * 1024 * 1024
    base_max_ms = 0.0
    ewma_max_ms = 0.0
    base_max_bytes = 0
    ewma_max_bytes = 0

    for seq in range(1, 16):
        records = [
            ProcessRecord(
                idx + 1,
                100.0 + idx,
                f"proc-{idx:03d}",
                None
                if seq == 1
                else (95.0 if idx < 10 and seq == 12 else 2.0 + float(idx % 5) * 0.5),
                base_rss
                + (idx % 10) * 1024 * 1024
                + ((seq - 1) * 512 * 1024 if 10 <= idx < 20 else 0),
            )
            for idx in range(population)
        ]
        snap = _snapshot(seq, records)

        t0 = time.perf_counter()
        base_report = baseline_det.update(snap)
        base_max_ms = max(base_max_ms, (time.perf_counter() - t0) * 1000.0)
        base_max_bytes = max(base_max_bytes, len(base_report.to_json().encode("utf-8")))

        t1 = time.perf_counter()
        ewma_report = ewma_det.update(snap)
        ewma_max_ms = max(ewma_max_ms, (time.perf_counter() - t1) * 1000.0)
        ewma_max_bytes = max(ewma_max_bytes, len(ewma_report.to_json().encode("utf-8")))

    assert base_max_ms < 500.0
    assert ewma_max_ms < 500.0
    assert base_max_bytes < MAX_RESPONSE_BYTES
    assert ewma_max_bytes < MAX_RESPONSE_BYTES


def test_ewma_repeated_spike_not_masked_by_baseline_poisoning():
    ewma_det = EwmaSignalDetector()
    cpu_pattern = [3.2, 3.6, 3.4, 3.8, 3.5, 3.3, 3.7]
    spike_seqs: list[int] = []

    for seq in range(1, 16):
        if seq == 1:
            cpu: float | None = None
        elif seq in (9, 13):
            cpu = 85.0
        else:
            cpu = cpu_pattern[(seq - 2) % len(cpu_pattern)]
        report = ewma_det.update(
            _snapshot(seq, [ProcessRecord(10, 1.0, "bursty", cpu, 20_000_000)])
        )
        if report.summary.anomalous_count == 1:
            spike_seqs.append(seq)

    assert spike_seqs == [9, 13]
