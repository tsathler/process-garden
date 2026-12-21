"""Deterministic scenario evaluations for SignalAnalyzer.

Each scenario feeds synthetic snapshots with zero randomness and asserts
explicit detection and false-positive expectations.
"""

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
