"""Deterministic side-by-side evals: SignalAnalyzer vs. EwmaSignalDetector."""

import time

import pytest
from process_garden.api import MAX_RESPONSE_BYTES
from process_garden.collector import ProcessRecord, Snapshot
from process_garden.signals import EwmaSignalDetector, SignalAnalyzer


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
