# Spec 002: consumo assíncrono de `/v1/signals` e sinais no Godot

**Status:** Implemented  
**Escopo:** `garden/` (Godot 4.7.2) e esta spec. Sem mudanças nos contratos de `GET /v1/snapshot` e `GET /v1/signals`.

## 1. Objetivo e fora de escopo

Fazer o cliente Godot ler `GET /v1/signals` em loopback sem travar a tela no modo `REAL`, refletindo `anomaly_score`, `cpu_spike` e `rss_growth` nas criaturas visíveis sem mexer no teto de 30.

Fora de escopo:
- Mudanças em `collector/`, `packaging/windows/`, `/v1/snapshot` ou `/v1/signals`.
- LLM ou conta pesada dentro de `_process` / `_physics_process`.
- Alterar os cenários `DEMO` (50, 150, 300, 500 processos), além de mantê-los no estado neutro.
- Passar de 30 criaturas exibidas.

## 2. Como o polling funciona

- Só `127.0.0.1`, na mesma porta do `/v1/snapshot`, via `SignalsClient` herdando de `SnapshotClient` (`HTTPRequest` com `use_threads = true`, uma requisição por vez, limite de 1 MiB, `max_redirects = 0` e timeout de 3s).
- Atraso inicial de `0.5s` em relação ao `SnapshotClient` só para escalonar as requisições locais.
- A correlação usa o par `(pid, create_time)` via `SnapshotParser.identity_key()`.
- Se `/v1/signals` falhar, der timeout, erro HTTP, vier vazio ou inválido, o cliente mantém os últimos sinais válidos (ou `0.0` se nunca recebeu) e não afeta `/v1/snapshot` nem a renderização.
- Em `DEMO`, o polling fica desligado e as criaturas ficam neutras (`anomaly_score = 0.0`).

## 3. Efeito visual nas criaturas

- Cada criatura guarda `anomaly_score` (`0.0` a `1.0`) e `signal_kinds: Array[String]` (`cpu_spike`, `rss_growth`).
- `_reset_for_identity()` zera esses campos. Se um PID for reutilizado com outro `create_time`, ele não herda sinais antigos.
- Com `anomaly_score == 0.0`, o visual fica idêntico ao base em `LEGACY`, `COZY` e `SYNTHETIC_LIFE`.
- Com `anomaly_score > 0.0`, muda só a cor (`self_modulate` / `modulate`) e o pulso: mais rápido e quente para `cpu_spike`, mais lento e violeta para `rss_growth`. Sem nós extras nem shaders.
- Não mexe em seleção, `ProcessRegistry` nem no limite de 30 criaturas.

## 4. Critérios de aceite

1. Importação headless e as 5 suítes do Godot seguem passando.
2. Queda ou erro em `/v1/signals` não trava o Godot nem invalida `/v1/snapshot`.
3. Sinais valem só para o mesmo `(pid, create_time)`.
4. Testes em `garden/tests/run_tests.gd` cobrindo parsing, fallback sem limpar estado, modo `DEMO` neutro e identidade estrita.
