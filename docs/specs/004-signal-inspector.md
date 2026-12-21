# Spec 004 — Inspetor de Sinais no Painel de Detalhes (`main.gd`)

**Status:** Approved  
**Escopo:** `garden/scripts/main.gd`, `garden/tests/run_tests.gd` e esta spec; sem alterações em `collector/`, `packaging/windows/`, `ProcessRegistry`, contratos HTTP ou limite de 30 criaturas.

## 1. Objetivo e Não-escopo

**Objetivo:** Exibir `anomaly_score` e os sinais ativos (`cpu_spike`, `rss_growth`) da criatura selecionada em `_refresh_details()` (`garden/scripts/main.gd`), mantendo o fluxo reativo e zero impacto na coleta ou renderização.

**Não-escopo:**
- Nenhuma alteração em `collector/`, `packaging/windows/`, `GET /v1/snapshot` ou `GET /v1/signals`.
- Nenhuma mudança no limite visual de 30 criaturas, na seleção ou na modulação visual em `creature.gd`.
- Nenhuma chamada de rede ou inferência dentro de `_refresh_details()`.

## 2. Comportamento em `_refresh_details()`

- Adiciona `_details_signals_label` logo abaixo de `_details_metrics_label` em `_build_details_panel()`.
- `_on_signals_received()` chama `_refresh_details()` para atualizar o painel aberto quando novos sinais chegam.
- Sem seleção, sem sinais ativos ou em modo `DEMO`: exibe `"Signal 0.00  ·  none"` em `COLOR_MUTED`.
- Com sinais ativos: exibe `"Signal %.2f  ·  %s"` em `COLOR_STALE` com `signal_kinds` ordenados alfabeticamente (`cpu_spike`, `rss_growth`).

## 3. Critérios de Aceite

1. Python (`ruff check .`, `ruff format --check .`, `pytest`) e as 5 suítes do Godot 4.7.2 continuam passando.
2. Ao trocar de criatura ou reutilizar PID com novo `create_time`, o painel reflete estritamente a identidade selecionada.
3. Em `DEMO` ou após `clear_signals()`, exibe estado neutro sem vazamento de sinais anteriores.
4. Cobertura automatizada em `garden/tests/run_tests.gd`.
