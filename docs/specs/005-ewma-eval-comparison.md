# Spec 005 — Deterministic Detector Comparison (EWMA vs. Median/MAD + OLS)

**Status:** Implemented  
**Scope:** `collector/tests/test_ewma_evals.py` and this spec. No changes to `collector/process_garden/`, `SignalAnalyzer`, `GET /v1/snapshot`, `GET /v1/signals`, `garden/`, `packaging/windows/`, or runtime dependencies.

## 1. Objective

Add a lightweight, stdlib-only `EwmaSignalDetector` (Exponentially Weighted Moving Average + exponential variance for CPU, EWMA of per-tick deltas for RSS) so it can be benchmarked side by side against the production baseline (`SignalAnalyzer`: median/MAD + linear OLS) on the same deterministic synthetic scenarios.

Out of scope:
- No LLMs or heavy libraries (`numpy`, `scipy`, `scikit-learn`).
- No HTTP contract changes; `SignalAnalyzer` remains the sole production detector in `CollectorAPI`.
- No changes to `garden/` or `packaging/windows/`.

## 2. Detector Design (`EwmaSignalDetector`)

- O(1) state per identity `(pid, create_time)` using Python stdlib (`math.sqrt`, dataclasses) only.
- Parameters: `alpha=0.2`, `window_size=30`, `min_samples=6`, `cpu_z_threshold=3.5`, `cpu_min_delta=10.0`, `rss_min_ewma_delta_bytes=65_536.0`.
- CPU spike: compares current value against prior EWMA mean/std before updating state, and skips updating `cpu_mean`/`cpu_var` on flagged spike ticks (prevents spike contamination of its own baseline).
- RSS growth: tracks EWMA of tick-to-tick RSS deltas (`rss[t] - rss[t-1]`).
- Pruning: same rule as `SignalAnalyzer` (drop absent identities on `ok`; drop identities missing for `>= window_size` ticks on `partial`).

## 3. Comparative Scenarios and Acceptance Criteria

Run both `SignalAnalyzer` and `EwmaSignalDetector` on:
1. **Stable baseline:** zero false positives for both detectors.
2. **Sustained high constant CPU (70–74%):** zero false positives for both detectors.
3. **Short CPU spike (2 ticks) and recovery:** both detect on the first spike tick (`seq == 9`) and clear immediately on return to baseline.
4. **Single RSS step vs. linear leak:** both detect the linear leak at tick 6; demonstrates the concrete trade-off that EWMA falsely flags the single early +10 MiB step (decayed delta stays above 64 KiB/tick) while OLS rejects it due to low `r2`.
5. **Scale (500 processes, 15 ticks):** both finish well below 500 ms per tick and keep serialized JSON under 1 MiB.
6. **Quality checks:** `uv run ruff check .`, `uv run ruff format --check .`, and `uv run pytest` all pass.
