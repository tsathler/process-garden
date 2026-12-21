# Spec 004: inspetor de sinais no painel de detalhes (`main.gd`)

**Status:** Implemented  
**Escopo:** `garden/scripts/main.gd`, `garden/tests/run_tests.gd` e esta spec. Sem mudanças em `collector/`, `packaging/windows/`, `ProcessRegistry`, contratos HTTP ou limite de 30 criaturas.

## 1. Objetivo e fora de escopo

Mostrar `anomaly_score` e os sinais ativos (`cpu_spike`, `rss_growth`) da criatura selecionada dentro de `_refresh_details()`, lendo só o que já está em memória.

Fora de escopo:
- Mudar `collector/`, `packaging/windows/`, `/v1/snapshot` ou `/v1/signals`.
- Alterar o teto de 30 criaturas, a lógica de seleção ou a cor das criaturas em `creature.gd`.
- Disparar requisição HTTP ou cálculo pesado dentro de `_refresh_details()`.

## 2. Comportamento no painel

- Nova label `_details_signals_label` (`ProcessSignals`) logo abaixo de `_details_metrics_label` em `_build_details_panel()`.
- `_on_signals_received()` chama `_refresh_details()` para atualizar o painel na hora se ele estiver aberto.
- Sem seleção, sem sinal ativo ou em `DEMO`, mostra `"Signal 0.00  ·  none"` em `COLOR_MUTED`.
- Com sinal ativo, mostra `"Signal %.2f  ·  %s"` em `COLOR_STALE` com `signal_kinds` em ordem alfabética (`cpu_spike`, `rss_growth`).

## 3. Critérios de aceite

1. Python (`ruff check .`, `ruff format --check .`, `pytest`) e as 5 suítes do Godot 4.7.2 seguem passando.
2. Trocar de criatura ou reusar PID com outro `create_time` mostra só os dados da identidade atual.
3. Em `DEMO` ou após `clear_for_source_change()`, volta ao estado neutro sem vazar texto antigo.
4. Teste automatizado em `garden/tests/run_tests.gd`.
