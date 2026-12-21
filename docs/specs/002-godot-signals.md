# Spec 002 — Consumo Assíncrono de `/v1/signals` e Sinais no Godot

**Status:** Approved for Phase 2 implementation  
**Escopo:** `garden/` (cliente Godot 4.7.2) e documentação da spec; sem mudanças no contrato de `GET /v1/snapshot` ou `GET /v1/signals`

## 1. Objetivo e Não-escopo

**Objetivo:** Permitir que o cliente Godot consuma `GET /v1/signals` em loopback de forma não bloqueante no modo `REAL` e reflita o estado de anomalia (`anomaly_score` e tipos de sinal `cpu_spike` / `rss_growth`) nas criaturas visíveis, mantendo a estabilidade do frame rate e o teto de 30 criaturas.

**Não-escopo:**
- Nenhuma alteração em `collector/`, `packaging/windows/`, `GET /v1/snapshot` ou `GET /v1/signals`.
- Nenhuma chamada a LLM ou inferência pesada dentro do loop `_process` / `_physics_process`.
- Nenhuma mudança nos modos `DEMO` (50, 150, 300, 500 processos) além de tratar ausência de sinais de forma limpa/neutra.
- Nenhuma alteração no limite visual máximo de 30 criaturas exibidas.

## 2. Consumo Não Bloqueante de `/v1/signals`

- **Alvo e transporte:** apenas `127.0.0.1` (mesma porta/base do endpoint de snapshot), via `SignalsClient` com `HTTPRequest` assíncrono (`use_threads = true`, uma requisição em voo por vez, `body_size_limit = 1 MiB`, `max_redirects = 0`, timeout de 3s).
- **Defasagem de polling:** atraso inicial de `0.5s` em relação ao `SnapshotClient` para evitar colisão com o rate limit de `0.1s` do coletor.
- **Correlação de identidade:** cruzar entradas de `processes` pelo par `(pid, create_time)` usando `SnapshotParser.identity_key()`.
- **Resiliência e fallback:**
  - Se `GET /v1/signals` falhar, retornar erro HTTP (`4xx`/`5xx`), estourar limite ou vier vazio/inválido: preservar os últimos sinais válidos conhecidos (ou estado neutro `0.0` / sem sinais ativos se nunca recebido) sem derrubar `/v1/snapshot` nem interromper a renderização.
  - Em modo `DEMO` ou quando o coletor não expõe sinais: polling desabilitado e criaturas em estado normal (`anomaly_score = 0.0`, sem sinais ativos) sem erros de rede.

## 3. Representação Visual nas Criaturas

- **Dados por criatura:** `anomaly_score` (`float` em `[0.0, 1.0]`, padrão `0.0`) e `signal_kinds: Array[String]` (`cpu_spike`, `rss_growth`).
- **Reset por identidade:** `_reset_for_identity()` zera `anomaly_score` e `signal_kinds` para garantir que reutilização de PID com outro `create_time` nunca herde sinais antigos.
- **Comportamento visual:**
  - `anomaly_score == 0.0`: aparência base atual preservada (`LEGACY`, `COZY` e `SYNTHETIC_LIFE`).
  - `anomaly_score > 0.0`: modulação leve e determinística via `Color` (`self_modulate` / `modulate`) e pulso proporcional ao `anomaly_score`, distinguindo `cpu_spike` (pulso mais rápido e quente) de `rss_growth` (pulso mais lento em tom violeta), sem nós extras nem shaders.
  - Não altera seleção, registro do `ProcessRegistry` ou teto de 30 criaturas.

## 4. Critérios de Aceite e Compatibilidade

1. Importação headless e todas as 5 suítes existentes do Godot continuam passando.
2. Falha ou indisponibilidade de `/v1/signals` não trava o loop do Godot nem invalida snapshots de `/v1/snapshot`.
3. Sinais aplicam-se apenas ao mesmo `(pid, create_time)`; reutilização de `pid` com outro `create_time` não herda sinais antigos.
4. Cobertura automatizada em `garden/tests/run_tests.gd` para parsing/validação de `/v1/signals`, falha graciosa preservando estado anterior, modo `DEMO` neutro e correspondência estrita `(pid, create_time)`.
