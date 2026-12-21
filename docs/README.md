# Documentation Index — Process Garden

Overview of specifications, contracts, architecture guides, and validation records.

## SDD Specs (Deterministic Signals, No LLM)

| Spec | Scope | Status |
| --- | --- | --- |
| [001-process-signals.md](specs/001-process-signals.md) | In-memory sliding window `(pid, create_time)`, median/MAD CPU spike detection, linear RSS trend, and `GET /v1/signals` | Implemented (`collector/`) |
| [002-godot-signals.md](specs/002-godot-signals.md) | Non-blocking loopback polling of `/v1/signals` and subtle creature tinting in Godot | Implemented (`garden/`) |
| [003-signal-evals-expansion.md](specs/003-signal-evals-expansion.md) | Deterministic evals: short CPU burst recovery, high steady CPU, single-step vs. linear RSS leak, and 500-process scale budget | Implemented (`collector/tests/`) |
| [004-signal-inspector.md](specs/004-signal-inspector.md) | Live `ProcessSignals` row (`anomaly_score` + sorted active signals) in the details panel | Implemented (`garden/scripts/main.gd`) |
| [005-ewma-eval-comparison.md](specs/005-ewma-eval-comparison.md) | Experimental stdlib-only `EwmaSignalDetector` compared side-by-side against `SignalAnalyzer` (median/MAD + OLS) | Implemented (`collector/tests/test_ewma_evals.py`) |

## Contracts and Architecture

- [e01-contract.md](e01-contract.md) — `GET /v1/snapshot` and additive `GET /v1/signals` HTTP contracts, metric semantics, and identity rules.
- [../DESIGN.md](../DESIGN.md) — Visual style guide, species direction, color tokens, and Field Observatory interface rules.
- [habitat-layout.md](habitat-layout.md) — Surface/support geometry and creature placement rules.
- [creature-sprite-pipeline.md](creature-sprite-pipeline.md) — Sprite pipeline and prototype notes.

## MVP, Benchmarks, and Historical Validation

- [synthetic-life/FINAL-MVP.md](synthetic-life/FINAL-MVP.md) — Closed Synthetic Life MVP scope, architecture decisions, benchmarks, and Windows package evidence.
- [e03.2-benchmark.md](e03.2-benchmark.md) — Benchmark methodology and limitations.
- [validation/E05.2.md](validation/E05.2.md) — E05.2 validation log and Windows script reference.
