# Spec 003 — Expansion of Deterministic Signal Evals

**Status:** Implemented  
**Scope:** `docs/specs/003-signal-evals-expansion.md` and `collector/tests/test_signals_evals.py` only.  
**Out of scope:** No changes to `collector/process_garden/`, `garden/`, `packaging/windows/`, `pyproject.toml`, `uv.lock`, `GET /v1/snapshot`, or `GET /v1/signals`.

## 1. Objective

Expand the deterministic evaluation suite for `SignalAnalyzer` to cover burst recovery, high-but-stable workloads, step vs. linear memory patterns, and DEMO-scale populations (500 processes) with explicit latency, runtime, and payload-size assertions.

## 2. New Deterministic Scenarios

All scenarios use pure, deterministic generators with zero randomness and zero real `psutil` calls:

1. **Short CPU spike and recovery:** A process establishes a low baseline, spikes for 2 ticks, then returns to baseline. Asserts `cpu_spike` triggers on the first spike tick (latency = 1 spike tick) and clears immediately on return with zero spurious follow-up alerts.
2. **Sustained high constant CPU:** A process stays near 70–74% CPU from startup (after its initial `None` sample). Asserts zero `cpu_spike` false positives across the entire window.
3. **RSS single step vs. continuous linear leak:** Side-by-side comparison of a process making one +10 MiB allocation early in the window (`step`) and a process growing linearly by +512 KiB/tick (`linear`). Asserts `step` never triggers `rss_growth` and `linear` first triggers at tick 6 (`min_rss_samples`), staying flagged thereafter.
4. **Scale (500 processes):** 500 synthetic processes over 15 ticks (including 10 spiking and 10 leaking identities). Measures per-tick `SignalAnalyzer.update()` wall time via `time.perf_counter()` and serialized JSON payload size of `SignalsReport`.

## 3. Acceptance Criteria

- Existing 4 eval scenarios remain intact and passing.
- Zero false positives in stable, high-constant-CPU, recovery, and single-step RSS cases.
- Explicit detection latency asserted for CPU spike (tick 9 / 1st spike tick) and linear RSS leak (tick 6).
- Scale evaluation stays well below the 2,000 ms default collection interval (`< 500 ms` per tick) and serialized JSON stays under 1 MiB (`1_048_576` bytes).
- `uv run ruff check .`, `uv run ruff format --check .`, and `uv run pytest` all pass.
