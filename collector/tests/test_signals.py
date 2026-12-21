import json

import pytest
from process_garden.collector import ProcessRecord, Snapshot
from process_garden.signals import SignalAnalyzer


def make_snapshot(
    sequence: int,
    processes: list[ProcessRecord],
    status: str = "ok",
    interval_ms: int = 2000,
) -> Snapshot:
    return Snapshot(
        schema_version=1,
        sequence=sequence,
        collected_at=f"2026-12-21T12:00:{sequence % 60:02d}+00:00",
        interval_ms=interval_ms,
        status=status,
        processes=processes,
        skipped_count=1 if status == "partial" else 0,
    )


def make_proc(
    pid: int = 100,
    create_time: float = 10.0,
    name: str = "worker",
    cpu: float | None = 5.0,
    rss: int = 10_000_000,
) -> ProcessRecord:
    return ProcessRecord(
        pid=pid,
        create_time=create_time,
        name=name,
        cpu_percent=cpu,
        memory_rss_bytes=rss,
    )


def test_parameter_validation():
    with pytest.raises(ValueError, match="window_size"):
        SignalAnalyzer(window_size=1)
    with pytest.raises(ValueError, match="min_cpu_samples"):
        SignalAnalyzer(min_cpu_samples=0)
    with pytest.raises(ValueError, match="min_rss_samples"):
        SignalAnalyzer(min_rss_samples=1)
    with pytest.raises(ValueError, match="cpu_z_threshold"):
        SignalAnalyzer(cpu_z_threshold=0.0)
    with pytest.raises(ValueError, match="cpu_min_delta"):
        SignalAnalyzer(cpu_min_delta=-1.0)
    with pytest.raises(ValueError, match="rss_min_r2"):
        SignalAnalyzer(rss_min_r2=1.5)


def test_first_null_cpu_sample_stays_warming_up_and_is_not_zero():
    analyzer = SignalAnalyzer(min_cpu_samples=2, min_rss_samples=3)

    report1 = analyzer.update(make_snapshot(1, [make_proc(cpu=None)]))
    report2 = analyzer.update(make_snapshot(2, [make_proc(cpu=5.0)]))

    assert report1.summary.tracked_count == 1
    assert report1.summary.warming_up_count == 1
    assert report1.summary.anomalous_count == 0
    assert report1.processes == []
    assert report2.summary.warming_up_count == 1
    assert report2.summary.anomalous_count == 0


def test_cpu_spike_with_positive_mad_reports_modified_z():
    analyzer = SignalAnalyzer(min_cpu_samples=6, min_rss_samples=6, cpu_min_delta=10.0)
    baseline = [4.0, 5.0, 4.5, 5.5, 4.2, 5.2]
    for seq, cpu in enumerate(baseline, start=1):
        report = analyzer.update(make_snapshot(seq, [make_proc(cpu=cpu)]))
        assert report.summary.anomalous_count == 0

    spike_report = analyzer.update(make_snapshot(7, [make_proc(cpu=85.0)]))

    assert spike_report.summary.anomalous_count == 1
    insight = spike_report.processes[0]
    assert insight.status == "anomalous"
    assert 0.5 <= insight.anomaly_score <= 1.0
    assert insight.signals[0].kind == "cpu_spike"
    evidence = insight.signals[0].evidence
    assert evidence["reason"] == "modified_z"
    assert evidence["modified_z"] is not None
    assert evidence["modified_z"] > 3.5
    assert evidence["mad"] > 0.0


def test_cpu_spike_with_zero_mad_handles_step_and_ignores_tiny_jitter():
    analyzer = SignalAnalyzer(min_cpu_samples=6, min_rss_samples=6, cpu_min_delta=10.0)
    for seq in range(1, 7):
        analyzer.update(make_snapshot(seq, [make_proc(cpu=2.0)]))

    tiny = analyzer.update(make_snapshot(7, [make_proc(cpu=2.5)]))
    assert tiny.summary.anomalous_count == 0

    spike = analyzer.update(make_snapshot(8, [make_proc(cpu=30.0)]))
    assert spike.summary.anomalous_count == 1
    evidence = spike.processes[0].signals[0].evidence
    assert evidence["reason"] == "mad_zero_step"
    assert evidence["mad"] == 0.0
    assert evidence["modified_z"] is None
    assert evidence["delta"] == 28.0


def test_rss_step_allocation_does_not_trigger_linear_growth():
    analyzer = SignalAnalyzer(min_cpu_samples=6, min_rss_samples=6)
    # Flat jump at the start followed by stable memory (low R^2).
    rss_series = [10_000_000, 15_000_000, 15_000_000, 15_000_000, 15_000_000, 15_000_000]
    for seq, rss in enumerate(rss_series, start=1):
        report = analyzer.update(make_snapshot(seq, [make_proc(cpu=1.0, rss=rss)]))

    assert report.summary.anomalous_count == 0


def test_pid_reuse_and_partial_snapshot_retention():
    analyzer = SignalAnalyzer(min_cpu_samples=3, min_rss_samples=3)
    for seq in range(1, 5):
        analyzer.update(make_snapshot(seq, [make_proc(pid=42, create_time=100.0, cpu=2.0)]))
    assert analyzer.tracked_count == 1

    # Partial snapshot missing PID 42 retains history.
    partial = analyzer.update(make_snapshot(5, [], status="partial"))
    assert partial.summary.tracked_count == 1
    assert analyzer.tracked_count == 1

    # Complete snapshot with same PID and new create_time prunes old and warms up new.
    reused = analyzer.update(make_snapshot(6, [make_proc(pid=42, create_time=200.0, cpu=None)]))
    assert reused.summary.tracked_count == 1
    assert reused.summary.warming_up_count == 1
    assert reused.summary.anomalous_count == 0


def test_report_serializes_to_expected_json_contract():
    analyzer = SignalAnalyzer(min_cpu_samples=2, min_rss_samples=3)
    report = analyzer.update(make_snapshot(1, [make_proc(pid=0, create_time=0.0, cpu=None)]))
    decoded = json.loads(report.to_json())

    assert decoded == {
        "schema_version": 1,
        "sequence": 1,
        "collected_at": "2026-12-21T12:00:01+00:00",
        "interval_ms": 2000,
        "snapshot_status": "ok",
        "window_size": 30,
        "summary": {
            "tracked_count": 1,
            "warming_up_count": 1,
            "anomalous_count": 0,
        },
        "processes": [],
    }


def test_partial_snapshots_prune_identities_after_window_expires():
    analyzer = SignalAnalyzer(window_size=4, min_cpu_samples=2, min_rss_samples=2)
    analyzer.update(make_snapshot(1, [make_proc(pid=77, create_time=10.0, cpu=None)], "partial"))
    assert analyzer.tracked_count == 1

    # Missing for 3 samples (< window_size=4): still retained.
    for seq in (2, 3, 4):
        analyzer.update(make_snapshot(seq, [], "partial"))
        assert analyzer.tracked_count == 1

    # Missing for 4 samples (== window_size=4): pruned to bound memory.
    report = analyzer.update(make_snapshot(5, [], "partial"))
    assert analyzer.tracked_count == 0
    assert report.summary.tracked_count == 0
