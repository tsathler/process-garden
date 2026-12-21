# Spec 001 — Deterministic Process Signals (`GET /v1/signals`)

**Status:** Implemented  
**Scope:** `collector/` only (no changes to `garden/` or the `/v1/snapshot` contract)

## 1. Objective and Non-Scope

**Objective:** Derive simple, deterministic, explainable statistical signals from
already collected process snapshots and expose them via an additive read-only
loopback endpoint (`GET /v1/signals`), using only the Python standard library
and existing `psutil` runtime dependency.

**Non-scope:**
- No LLM, embedding, or external model calls.
- No disk persistence (bounded in-memory history only).
- No changes to `GET /v1/snapshot` (schema, semantics, and limits remain intact).
- No new process fields collected (keeps only `pid`, `create_time`, `name`,
  `cpu_percent`, `memory_rss_bytes`).
- No process-control commands, write methods, or administrator privileges.
- No visual or parser integration in `garden/` during Phase 1.

## 2. In-Memory State (Sliding Window)

- Process identity key: `(pid, create_time)`. A reused PID with a different
  `create_time` starts a new independent history.
- History structure per identity: `collections.deque(maxlen=window_size)` with
  default `window_size = 30` (~60s at the default 2s interval).
- Each entry stores `(sequence, cpu_percent, memory_rss_bytes)`. Samples with
  `cpu_percent is None` (first observation per identity) are recorded for RSS
  tracking and excluded from CPU statistics.
- **Pruning (churn):** When processing a snapshot with `status == "ok"`,
  identities absent from that snapshot are removed. When `status == "partial"`,
  absent identities are retained briefly but pruned once absent for
  `>= window_size` consecutive snapshots to bound memory on restricted Windows
  hosts.

## 3. Statistical Detection

Default parameters (configurable via constructor for tests/evals):
- `window_size = 30`
- `min_cpu_samples = 6` (prior non-`None` samples required for CPU baseline)
- `min_rss_samples = 6` (samples required for RSS linear trend)
- `cpu_z_threshold = 3.5` (modified z-score via median + MAD)
- `cpu_min_delta = 10.0` (minimum percentage points above median)
- `rss_min_slope_bytes_per_sample = 65_536.0` (64 KiB/sample)
- `rss_min_total_growth_bytes = 1_048_576` (1 MiB across the window)
- `rss_min_r2 = 0.7` (linear fit consistency threshold)

### 3.1 CPU Spike (Median + MAD)
- Filters non-`None` CPU values in the window; uses all values before the
  current sample as baseline when at least `min_cpu_samples` prior values exist.
- Computes `baseline_median` and `mad = median(|x - baseline_median|)`.
- If `mad > 0`: `modified_z = 0.6745 * (current - baseline_median) / mad`.
  Triggers `cpu_spike` when `delta >= cpu_min_delta` and
  `modified_z >= cpu_z_threshold` (`reason: "modified_z"`).
- If `mad == 0`: `modified_z = null`. Triggers `cpu_spike` when
  `delta >= cpu_min_delta` (`reason: "mad_zero_step"`). No division by zero.
- Score is bounded to `[0.5, 1.0]` when triggered.

### 3.2 RSS Trend (Simple Linear Regression)
- Fits ordinary least squares over `(index, memory_rss_bytes)` for `index = 0..n-1`
  in the window (immune to clock jitter).
- Computes `slope_bytes_per_sample`, `total_growth_bytes = rss[-1] - rss[0]`,
  and `r2`.
- Triggers `rss_growth` when `slope_bytes_per_sample >= rss_min_slope_bytes_per_sample`,
  `total_growth_bytes >= rss_min_total_growth_bytes`, and `r2 >= rss_min_r2`.
- Score is bounded to `[0.5, 1.0]` when triggered.

### 3.3 Process Status and Score
- `anomaly_score`: `max` score across active signals, rounded to 4 decimals, in
  `[0.0, 1.0]`.
- `status`:
  - `anomalous` when at least one signal is active (`anomaly_score >= 0.5`).
  - `normal` when CPU or RSS has enough samples and no signal is active.
  - `warming_up` otherwise.

## 4. Additive HTTP Contract (`GET /v1/signals`)

Shares all protections of `GET /v1/snapshot`:
- Bound exclusively to `127.0.0.1`.
- Read-only `GET` only (`405` for write methods, `Allow: GET`).
- No request body (`400` if `Transfer-Encoding` or non-zero `Content-Length`).
- Independent per-path token-bucket rate limit (10 req/s, burst 8, `429`),
  shared concurrency cap (`503`), and `1 MiB` response cap
  (`503` with `{"error":"signals_too_large"}`).
- Updated atomically with the snapshot in the collector background thread. If
  collection fails, both the last valid snapshot and last valid signals report
  are preserved.

Response payload (`schema_version: 1`):
- `processes` contains only processes with active signals (`status == "anomalous"`),
  sorted deterministically by `(-anomaly_score, pid, create_time)` to keep the
  payload compact even with hundreds of processes.
- `summary` reports `tracked_count`, `warming_up_count`, and `anomalous_count`.

```json
{
  "schema_version": 1,
  "sequence": 12,
  "collected_at": "2026-12-21T15:00:00+00:00",
  "interval_ms": 2000,
  "snapshot_status": "ok",
  "window_size": 30,
  "summary": {
    "tracked_count": 42,
    "warming_up_count": 3,
    "anomalous_count": 1
  },
  "processes": [
    {
      "pid": 1234,
      "create_time": 1700000000.5,
      "name": "worker",
      "status": "anomalous",
      "anomaly_score": 0.85,
      "samples_seen": 12,
      "cpu_samples": 11,
      "signals": [
        {
          "kind": "cpu_spike",
          "score": 0.85,
          "evidence": {
            "current": 92.0,
            "median": 4.0,
            "mad": 1.5,
            "modified_z": 39.57,
            "delta": 88.0,
            "reason": "modified_z"
          }
        }
      ]
    }
  ]
}
```

## 5. Acceptance Criteria and Deterministic Evals

1. **Stable baseline:** Gentle CPU noise and constant RSS produce zero false
   positives (`anomalous_count == 0`).
2. **CPU spike:**
   - `MAD > 0`: detects `cpu_spike` with `reason == "modified_z"`.
   - `MAD == 0` with jump `>= cpu_min_delta`: detects `cpu_spike` with
     `reason == "mad_zero_step"` and `modified_z is None`.
   - `MAD == 0` with tiny variation `< cpu_min_delta`: no false positive.
3. **First sample / `cpu_percent == null`:** Handled safely; `null` is not
   coerced to `0.0`; status stays `warming_up` until enough samples arrive.
4. **Linear memory leak:** Steady linear RSS growth triggers `rss_growth` with
   accurate `slope_bytes_per_sample` and `r2`. Step allocation or flat jitter
   does not trigger `rss_growth`.
5. **Process churn and PID reuse:** Exited processes are pruned on `ok`
   snapshots, retained on `partial` snapshots, and reused PIDs with a new
   `create_time` reset to `warming_up`.
6. **HTTP contract:** `GET /v1/snapshot` is unchanged; `GET /v1/signals` serves
   valid JSON on loopback, rejects write methods and bodies, enforces rate
   limiting and the 1 MiB response limit.
