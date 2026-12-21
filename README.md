# Process Garden — Synthetic Life Sanctuary

[![Python validation](https://github.com/tsathler/process-garden/actions/workflows/python.yml/badge.svg)](https://github.com/tsathler/process-garden/actions/workflows/python.yml)

**Languages:** [English](#english) · [Português](#português)

![Process Garden demo — COZY renderer with active signals and ProcessSignals details panel](docs/synthetic-life/captures/process-garden-demo.gif)

## English

Process Garden turns local process activity into creatures in a bioluminescent
pixel-art garden. A standalone Python collector samples process metrics, and a
Godot client renders them through a read-only loopback HTTP API. The current
branch contains the Synthetic Life MVP and a Windows release candidate.

## Current status

The garden supports REAL process data and deterministic DEMO data, with
Synthetic Life as its default visual style. Six procedural families are
available: Wisp, Beetle, Spore, Crystal, Moth, and Larva. LEGACY and COZY remain
selectable renderer fallbacks. The client tracks the complete collected
process set and displays at most 30 creatures; the visual limit does not
restrict collection or registry tracking.

The collector exposes only PID, creation time, process name, CPU percentage,
and RSS memory. It binds to `127.0.0.1` and serves two read-only endpoints:
`GET /v1/snapshot` for point-in-time metrics and `GET /v1/signals` for
deterministic, in-memory anomaly signals (`cpu_spike` via median + MAD and
`rss_growth` via linear RSS trend, no LLM). CPU is sampled without blocking;
the first value for each process identity is `null`, and later values follow
psutil semantics, where 100% represents one fully used logical CPU.

```text
Local OS processes (psutil, read-only)
   │
   ▼
ProcessCollector ──► SignalAnalyzer (deque per (pid, create_time), median/MAD + RSS OLS)
   │                        │
   ▼                        ▼
GET /v1/snapshot       GET /v1/signals   (127.0.0.1 only, read-only, 1 MiB cap, per-path token bucket)
   │                        │
   ▼                        ▼
SnapshotClient         SignalsClient     (Godot 4.7.2, non-blocking HTTPRequest, +0.5s offset)
   │                        │
   ▼                        ▼
ProcessRegistry ─────► GardenController ─► Creature tint + ProcessSignals details inspector
```

The MVP validation record, benchmark details, package evidence, and remaining
review gates are in [docs/synthetic-life/FINAL-MVP.md](docs/synthetic-life/FINAL-MVP.md).
The Windows build has passed native startup, snapshot, and shutdown smoke
checks. Automated Linux/WSL and Windows checks passed. Human visual review on
Windows and artistic approval remain pending. Benchmarks show comparable mean
FPS across renderers, with occasional long frames at high process counts and
higher Synthetic P95 frame times; see the validation record for measurements
and limits.

## Requirements

- Python 3.14 and uv for collector development
- Godot 4.7.2 for the garden and Windows export
- Windows PowerShell and Godot Windows export templates to build the package

## Install and run the collector

From the repository root:

```sh
uv sync --locked
```

Print one process snapshot as JSON:

```sh
uv run --project . --directory collector python -m process_garden.collector --once
```

Run the local API:

```sh
uv run --project . --directory collector python -m process_garden.api
```

The API refreshes snapshots every two seconds, independently of requests. Its
port and sampling interval can be changed, for example:

```sh
uv run --project . --directory collector python -m process_garden.api --port 8766 --interval 1.5
```

Fetch the latest snapshot at `http://127.0.0.1:8765/v1/snapshot` and derived
anomaly signals at `http://127.0.0.1:8765/v1/signals`. Run the collector on
Windows to observe Windows processes; a WSL/Linux run observes processes in
that environment. No administrator privileges are required.

## Run the garden

Open `garden/project.godot` in Godot 4.7.2 or run:

```sh
godot --path garden
```

In the editor, REAL mode connects to the local API. DEMO mode runs without the
collector and offers reproducible synthetic populations of 50, 150, 300, or
500 processes. REAL and DEMO are labeled distinctly. In an exported Windows
application, the app starts its bundled collector on a dynamic loopback port,
stops it cooperatively on close, and restarts it after confirmed unexpected
exit. The collector also watches the exact app process so abrupt app exit does
not leave the helper running. Extract the release ZIP and run
`ProcessGarden.exe`; see
[packaging/windows/README.txt](packaging/windows/README.txt).

The client accepts only loopback HTTP snapshot endpoints, polls one request at
a time, and keeps the last valid state through collection failures. Complete
snapshots remove identities that have exited; partial snapshots retain missing
identities until a complete snapshot arrives. Connection state recovers
automatically when valid samples resume.

## Validate

Python checks:

```sh
uv run ruff check .
uv run ruff format --check .
uv run pytest
```

Godot import and test suites (Godot 4.7.2):

```sh
godot --headless --editor --path garden --quit
godot --headless --path garden --script res://tests/run_tests.gd
godot --headless --path garden --script res://tests/run_sprite_prototype_tests.gd
godot --headless --path garden --script res://tests/run_sprite_resolution_tests.gd
godot --headless --path garden --script res://tests/run_animation_poc_tests.gd
godot --headless --path garden --script res://tests/run_synthetic_wisp_tests.gd
```

To build the Windows folder and ZIP from native PowerShell with uv, Godot
4.7.2, and export templates installed:

```powershell
./packaging/windows/build.ps1 -OutputPath C:\Build\ProcessGarden-MVP
```

The script runs the Python checks and all five Godot suites before packaging.
It refuses to overwrite an existing output directory.

Latest verified local validation (Windows, CPython 3.14.8, Godot 4.7.2):

- `uv run ruff check .` and `uv run ruff format --check .`: clean (23 files).
- `uv run pytest`: **61 passed** (including 8 deterministic eval scenarios in `collector/tests/test_signals_evals.py`).
- Godot headless suites (all 5): **1,965 passed, 0 failed** (`run_tests`: 1,283, `sprite_prototype`: 62, `sprite_resolution`: 273, `animation_poc`: 290, `synthetic_wisp`: 57).
- Live Windows API check (304 processes): `/v1/snapshot` ~34 KiB, `/v1/signals` ~4.3 KiB (0.4% of the 1 MiB cap).

## Documentation

- [docs/README.md](docs/README.md) — full documentation index.
- [docs/e01-contract.md](docs/e01-contract.md) — `GET /v1/snapshot` and `GET /v1/signals` contracts.
- SDD specs: [001](docs/specs/001-process-signals.md) · [002](docs/specs/002-godot-signals.md) · [003](docs/specs/003-signal-evals-expansion.md) · [004](docs/specs/004-signal-inspector.md).
- [docs/synthetic-life/FINAL-MVP.md](docs/synthetic-life/FINAL-MVP.md) — MVP validation record and benchmarks.

## Português

[↑ English](#english)

O Process Garden transforma os processos da sua máquina em criaturas num
jardim de pixel art bioluminescente. Um coletor Python coleta as métricas e o
cliente Godot desenha tudo lendo uma API HTTP somente leitura em loopback. O
repositório traz o MVP Synthetic Life e o candidato de build para Windows.

### Estado atual

O jardim roda com dados reais (REAL) ou simulados de forma determinística
(DEMO). O visual padrão é o Synthetic Life, com seis famílias procedurais:
Wisp, Beetle, Spore, Crystal, Moth e Larva. LEGACY e COZY continuam no menu
como fallbacks. Todos os processos coletados são acompanhados, mas a tela
mostra no máximo 30 criaturas ao mesmo tempo (isso é só um limite visual, não
corta a coleta nem o registro).

O coletor lê apenas PID, horário de criação, nome, CPU e memória RSS. A API
responde em `127.0.0.1` com duas rotas de leitura: `GET /v1/snapshot` (foto
atual das métricas) e `GET /v1/signals` (sinais estatísticos em memória, sem
LLM: `cpu_spike` por mediana/MAD e `rss_growth` por regressão linear de RSS).
No Godot, esses sinais dão um tint discreto às criaturas anômalas e aparecem na
linha `ProcessSignals` do painel de detalhes. A primeira amostra de CPU de cada
identidade vem como `null`.

### Instalar e executar

Use Python 3.14 e uv para instalar e rodar o coletor:

```sh
uv sync --locked
uv run --project . --directory collector python -m process_garden.collector --once
uv run --project . --directory collector python -m process_garden.api
```

No Windows, rode o coletor nativamente para ver processos Windows; no WSL/Linux,
ele enxerga os processos de lá. Para abrir o jardim, use o Godot 4.7.2 com
`godot --path garden`. No pacote exportado para Windows, o coletor embutido
sobe junto com o app.

Os testes Python (61 passaram, contando as 8 evals determinísticas), as cinco
suítes do Godot (1.965 passaram, 0 falhas), as validações do pacote Windows e
os limites conhecidos estão em [docs/README.md](docs/README.md) e
[docs/synthetic-life/FINAL-MVP.md](docs/synthetic-life/FINAL-MVP.md).

### Documentação

- [docs/README.md](docs/README.md): índice completo.
- [docs/e01-contract.md](docs/e01-contract.md): contratos de `/v1/snapshot` e `/v1/signals`.
- Specs SDD: [001](docs/specs/001-process-signals.md) · [002](docs/specs/002-godot-signals.md) · [003](docs/specs/003-signal-evals-expansion.md) · [004](docs/specs/004-signal-inspector.md).
- [docs/synthetic-life/FINAL-MVP.md](docs/synthetic-life/FINAL-MVP.md): registro do MVP e benchmarks.
