"""Deterministic scenario evaluations for SignalAnalyzer.

Each scenario feeds synthetic snapshots with zero randomness and asserts
explicit detection and false-positive expectations.
"""

import time

from process_garden.api import MAX_RESPONSE_BYTES
from process_garden.collector import ProcessRecord, Snapshot
from process_garden.signals import SignalAnalyzer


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


def test_eval_stable_baseline_has_zero_false_positives():
    analyzer = SignalAnalyzer()
    cpu_pattern = [4.0, 5.2, 4.8, 5.5, 4.3, 5.0]
    rss_pattern = [20_000_000, 20_050_000, 19_980_000, 20_020_000]

    for seq in range(1, 31):
        records = [
            ProcessRecord(
                pid=10 + idx,
                create_time=100.0 + idx,
                name=f"steady-{idx}",
                cpu_percent=None if seq == 1 else cpu_pattern[(seq + idx) % len(cpu_pattern)],
                memory_rss_bytes=rss_pattern[(seq + idx) % len(rss_pattern)],
            )
            for idx in range(5)
        ]
        report = analyzer.update(_snapshot(seq, records))
        assert report.summary.anomalous_count == 0
        assert report.processes == []


def test_eval_cpu_spike_detects_target_without_flagging_peers():
    analyzer = SignalAnalyzer()
    baseline = [3.0, 3.5, 4.0, 3.2, 3.8, 3.4, 3.6, 3.9]
    report = None

    for seq in range(1, 12):
        target_cpu = None if seq == 1 else (92.0 if seq == 11 else baseline[(seq - 2) % 8])
        peer_cpu = None if seq == 1 else baseline[(seq - 1) % 8]
        report = analyzer.update(
            _snapshot(
                seq,
                [
                    ProcessRecord(1, 1.0, "target", target_cpu, 15_000_000),
                    ProcessRecord(2, 2.0, "peer", peer_cpu, 15_000_000),
                ],
            )
        )

    assert report is not None
    assert report.summary.anomalous_count == 1
    assert report.processes[0].pid == 1
    assert [s.kind for s in report.processes[0].signals] == ["cpu_spike"]


def test_eval_linear_memory_leak_detects_growth_and_reports_slope():
    analyzer = SignalAnalyzer()
    step_bytes = 512 * 1024  # 512 KiB per sample
    base_rss = 50 * 1024 * 1024
    report = None

    for seq in range(1, 13):
        report = analyzer.update(
            _snapshot(
                seq,
                [
                    ProcessRecord(
                        pid=7,
                        create_time=50.0,
                        name="leaky",
                        cpu_percent=None if seq == 1 else 2.0,
                        memory_rss_bytes=base_rss + (seq - 1) * step_bytes,
                    ),
                    ProcessRecord(
                        pid=8,
                        create_time=51.0,
                        name="flat",
                        cpu_percent=None if seq == 1 else 2.0,
                        memory_rss_bytes=base_rss,
                    ),
                ],
            )
        )

    assert report is not None
    assert report.summary.anomalous_count == 1
    insight = report.processes[0]
    assert insight.pid == 7
    assert [s.kind for s in insight.signals] == ["rss_growth"]
    evidence = insight.signals[0].evidence
    assert evidence["slope_bytes_per_sample"] == float(step_bytes)
    assert evidence["r2"] == 1.0
    assert evidence["total_growth_bytes"] == 11 * step_bytes


def test_eval_process_churn_prunes_exited_identities_and_stays_bounded():
    analyzer = SignalAnalyzer(window_size=10)
    report = None

    for seq in range(1, 51):
        # 3 long-lived processes plus 2 short-lived processes rotating every sample.
        records = [
            ProcessRecord(
                pid=100 + i,
                create_time=1.0,
                name=f"daemon-{i}",
                cpu_percent=None if seq == 1 else 3.0,
                memory_rss_bytes=12_000_000,
            )
            for i in range(3)
        ]
        records.extend(
            [
                ProcessRecord(
                    pid=1000 + seq,
                    create_time=float(seq),
                    name="short-a",
                    cpu_percent=None,
                    memory_rss_bytes=4_000_000,
                ),
                ProcessRecord(
                    pid=2000 + seq,
                    create_time=float(seq),
                    name="short-b",
                    cpu_percent=None,
                    memory_rss_bytes=4_000_000,
                ),
            ]
        )
        report = analyzer.update(_snapshot(seq, records))

    assert report is not None
    assert report.summary.tracked_count == 5
    assert analyzer.tracked_count == 5
    assert report.summary.warming_up_count == 2
    assert report.summary.anomalous_count == 0


def test_eval_short_cpu_spike_detects_and_recovers_cleanly():
    analyzer = SignalAnalyzer()
    baseline = [3.2, 3.6, 3.4, 3.8, 3.5, 3.3, 3.7]
    spike_detected_at: int | None = None

    for seq in range(1, 14):
        if seq == 1:
            cpu: float | None = None
        elif seq <= 8:
            cpu = baseline[(seq - 2) % len(baseline)]
        elif seq <= 10:
            cpu = 85.0
        else:
            cpu = 3.5

        report = analyzer.update(
            _snapshot(seq, [ProcessRecord(10, 1.0, "bursty", cpu, 20_000_000)])
        )
        if seq <= 8:
            assert report.summary.anomalous_count == 0
        elif seq <= 10:
            assert report.summary.anomalous_count == 1
            assert [s.kind for s in report.processes[0].signals] == ["cpu_spike"]
            if spike_detected_at is None:
                spike_detected_at = seq
        else:
            assert report.summary.anomalous_count == 0
            assert report.processes == []

    # Detected immediately on the first spike sample (seq 9).
    assert spike_detected_at == 9


def test_eval_sustained_high_constant_cpu_has_zero_false_positives():
    analyzer = SignalAnalyzer()
    high_cpu_pattern = [70.0, 72.0, 71.0, 73.0, 74.0, 71.5]

    for seq in range(1, 21):
        cpu = None if seq == 1 else high_cpu_pattern[(seq - 2) % len(high_cpu_pattern)]
        report = analyzer.update(
            _snapshot(seq, [ProcessRecord(20, 2.0, "heavy-steady", cpu, 64 * 1024 * 1024)])
        )
        assert report.summary.anomalous_count == 0
        assert report.processes == []


def test_eval_rss_single_step_vs_linear_leak():
    analyzer = SignalAnalyzer()
    base_rss = 50 * 1024 * 1024
    step_jump = 10 * 1024 * 1024
    leak_per_tick = 512 * 1024
    first_leak_seq: int | None = None

    for seq in range(1, 13):
        step_rss = base_rss if seq == 1 else base_rss + step_jump
        leak_rss = base_rss + (seq - 1) * leak_per_tick
        cpu = None if seq == 1 else 2.0
        report = analyzer.update(
            _snapshot(
                seq,
                [
                    ProcessRecord(30, 3.0, "step-alloc", cpu, step_rss),
                    ProcessRecord(31, 4.0, "linear-leak", cpu, leak_rss),
                ],
            )
        )
        flagged_pids = [item.pid for item in report.processes]
        assert 30 not in flagged_pids
        if 31 in flagged_pids and first_leak_seq is None:
            first_leak_seq = seq
            assert [s.kind for s in report.processes[0].signals] == ["rss_growth"]

    # First detected as soon as min_rss_samples (6) is reached.
    assert first_leak_seq == 6


def test_eval_scale_500_processes_stays_within_latency_and_size_budgets():
    analyzer = SignalAnalyzer()
    population = 500
    base_rss = 32 * 1024 * 1024
    max_tick_ms = 0.0
    max_payload_bytes = 0
    first_spike_seq: int | None = None
    first_leak_seq: int | None = None

    for seq in range(1, 16):
        records: list[ProcessRecord] = []
        for idx in range(population):
            if seq == 1:
                cpu: float | None = None
            elif idx < 10 and seq == 12:
                cpu = 95.0
            else:
                cpu = 2.0 + float(idx % 5) * 0.5
            rss = base_rss + (idx % 10) * 1024 * 1024
            if 10 <= idx < 20:
                rss += (seq - 1) * 512 * 1024
            records.append(ProcessRecord(idx + 1, 100.0 + idx, f"proc-{idx:03d}", cpu, rss))

        start = time.perf_counter()
        report = analyzer.update(_snapshot(seq, records))
        elapsed_ms = (time.perf_counter() - start) * 1000.0
        payload_bytes = len(report.to_json().encode("utf-8"))

        max_tick_ms = max(max_tick_ms, elapsed_ms)
        max_payload_bytes = max(max_payload_bytes, payload_bytes)
        flagged_pids = {item.pid for item in report.processes}
        if first_leak_seq is None and 11 in flagged_pids:
            first_leak_seq = seq
        if first_spike_seq is None and 1 in flagged_pids:
            first_spike_seq = seq

    assert first_leak_seq == 6
    assert first_spike_seq == 12
    assert max_tick_ms < 500.0
    assert max_payload_bytes < MAX_RESPONSE_BYTES
