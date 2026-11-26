# Sprint — v0.5.4 Sprint 2: Canal, missões e confiança

> **Status:** ✅ Implementada em 26/11/2026 (manual com bot real e leitura real do `/api/v1/key` pendentes) · **ADRs:** 055, 056, 057, 060 (escopo `org`), 061 (confiança) · **CA:** CA-08 a CA-12

## Objetivo
O ORION roda uma missão de horas sem humano, conta cada requisição, conversa pelo Telegram e aprende, com oferta explícita, o que pode fazer sem perguntar.

## Escopo

1. **Telegram de entrada** (`notify/telegram.py`, ADR-057):
   - `allowed_updates: ["callback_query", "message"]`; só `chat_id` em `daemon.notifications.telegram_chat_id`; outro remetente é ignorado e auditado (`origin=telegram`, `rejected=chat_id`).
   - Texto livre vira prompt na thread "telegram" da daily (ADR-051), com `origin=telegram` no ledger e na cota.
   - Comandos: `/status` (missão, cota, pendências), `/pausar` (para missões e envios; ADR-059 interruptor), `/retomar`, `/hoje` (cartão da daily).
   - Botões de aprovação seguem; **nuclear nunca** pelo Telegram; PRESENÇA pelo Telegram só se `telegram.allow_presence: true` (padrão falso).
   - Resposta longa vira resumo + "ver no terminal"; imagens (`screenshot`) saem por `sendPhoto`.

2. **`RequestQuota`** (`gateway/quota.py`, ADR-056):
   - Contadores por dia UTC e por origem em `~/.orion/quota.db`; token bucket de 20/min compartilhado entre todas as origens free.
   - Teto lido do `/api/v1/key` na partida do daemon e a cada 6 h (sem logar a chave); reserva padrão interativo 300, missão 600, memória+classificador 100; o que sobra de uma reserva não usada depois das 18h UTC vira livre.
   - Antes da rede: sem saldo na reserva da origem → `QuotaExhausted` tipado (missão encerra a etapa, interativo avisa).
   - Também conta Brave (mês) e Google Places (dia) por `provider`.
   - `/doctor` e `/status` mostram uso por origem.

3. **Mission runner** (`daemon/missions.py`, ADR-055):
   - `Mission(goal, window, request_budget, agent, mode, steps)`; estado em `~/.orion/missions.db` com checkpoint por passo.
   - Disparo pelo scheduler (`schedule_create(..., mission=...)`); fora da janela não começa; ao fim da janela para limpo e grava "o que ficou".
   - CLASSIFICADA sem resposta vira pendência na Inbox e a missão segue para o próximo passo; quando o Senhor aprova, o passo pendente volta para a fila (`daemon/app.py`: hoje aprovado não roda de novo).
   - `Schedule.budget_usd` e `Schedule.agent` passam a valer; `autonomy` padrão de missão = `auto`.
   - Crash/suspensão: retoma do último checkpoint se ainda dentro da janela.
   - **Pré-condição:** a missão só liga se o teto diário lido for >= 1000 (ou `missions.allow_low_quota: true`).
   - Relatório de fim de janela no Telegram: feito, pendências, requisições por etapa, erros.

4. **Ambiente gráfico no daemon** (`daemon/service.py`): `systemctl --user import-environment DISPLAY WAYLAND_DISPLAY DBUS_SESSION_BUS_ADDRESS XDG_RUNTIME_DIR` no `enable`; `/doctor` avisa se faltarem.

5. **Escopo `org`** (`memory/tools.py:121`, `memory/steward.py`): `FactScope.ORG` deixa de virar global; fatos ditos dentro de um workspace (`~/.orion/workspaces/<org>/`) ou com o nome da org vão para `org=<nome>`. O core congelado inclui os fatos da org só quando a sessão está no workspace.

6. **Confiança que aprende** (`governance/trust_ledger.py`, ADR-061):
   - Assinatura por classe: programa + subcomando + forma dos argumentos (caminho → escopo projeto/HOME/sistema; números e nomes → curinga) + escopo.
   - Toda aprovação/recusa (TUI, Telegram, Inbox) soma no placar da classe.
   - Com N aprovações (padrão 5) em >= 2 dias, nenhuma recusa e nenhum `/undo`, oferta única com botão: "Sempre permitir `flatpak update`?". Sem aceite, nada muda.
   - Aceito: classe vira `trusted` (roda sem perguntar em `ask` e `auto`), visível e revogável em `/trust`.
   - Rebaixamento: `/undo` de uma ação da classe, falha com dano ou recusa → volta a perguntar; 60 dias sem uso → decai.
   - Teto: só até PRESENÇA. NUCLEAR, blocklist, EXTERNA e estado protegido nunca entram.

## Validação
- Unit com bot falso e relógio falso; lab "missão de 60 passos sem humano em `auto`" e "pendente aprovado volta a rodar".
- Manual: bot de teste, mensagem livre entra, `/pausar` responde.
- Leitura real do `/api/v1/key` (sem custo).

## Registro de execução (26/11/2026)
Comando do Senhor "Inicie a sprint 2 da v0.5.4" em 26/11/2026, antes da rodada real 2 (que segue pendente). Nenhuma chamada paga ou free: provider roteirizado, bot e `/api/v1/key` falsos.

- **1. Telegram de entrada** (`notify/telegram.py`, `daemon/app.py`): um único laço de `getUpdates` (`TelegramNotifier.run_updates`, `allowed_updates: ["callback_query", "message"]`) despacha texto e botões; um `ask` em curso só espera o seu toque (dois long polls no mesmo bot dariam 409). Remetente fora do `telegram_chat_id` é ignorado e auditado (`telegram_rejected`, `origin=telegram`, `rejected=chat_id`). Texto livre vira turno na thread fixa "telegram" da daily (`SessionNavigator.named_thread`) com `origin=telegram`, em task própria (as aprovações do pedido chegam pelo mesmo laço). `/status`, `/pausar`, `/retomar`, `/hoje`, `/start`. Resposta acima de 3500 caracteres vira trecho + "ver no terminal" e o texto completo fica na Inbox; segredos redigidos antes de sair (`redact_secrets`); screenshots do pedido saem por `sendPhoto` (até 3). Presença pelo Telegram só com `daemon.notifications.telegram_allow_presence: true` (sem opt-in a mensagem sai sem botões); Nuclear nunca. Interruptor em `governance/pause.py` (`~/.orion/paused`, estado protegido).
- **2. `RequestQuota`** (`gateway/quota.py`, `~/.orion/quota.db`): conta por dia UTC, origem e provedor antes da rede (sessão: `_llm`, `_role_call`, `_summarize`; subagents: `AgentGateway(admit=...)` no grupo da sessão-mãe). Grupos: interativo (user, telegram, daemon, subagent) 300, missão (mission, cron, loop) 600, fundo (memory, classifier) 100; o teto acima da soma é livre; depois das 18h UTC a sobra vira livre; com teto lido de 50 as reservas escalam. Limite e janela de 20/min só para `:free` do OpenRouter, em janela deslizante no banco (vale entre TUI e daemon). `QuotaExhausted` tipado: o turno mostra "Cota de requisições", a missão para a etapa (`status=quota`). `/api/v1/key` lido na partida do daemon e a cada 6 h (`refresh_limits`; a chave nunca é registrada). Brave mensal passou para a cota (`QuotaMonthlyCounter`, migra o `search_usage.json` do mês uma vez); Places diário (`quota.places_daily_cap`, 0 = desligado). `/doctor` e `/status` mostram uso por origem.
- **3. Missões** (`daemon/missions.py`, `daemon/mission_port.py`, `~/.orion/missions.db`): `Mission` (objetivo, janela local, `request_budget`, `budget_usd`, agente, modo, passos) e `MissionRun` por dia com checkpoint por passo (e o `TurnCheckpoint` do engine). Disparo por `Schedule.mission_id` (`schedule_create(mission={...})`, modo nunca acima da sessão) em segundo plano: o agendador não fica preso 4 h. Fora da janela não começa; no fim para limpo com relatório determinístico (feito, pendências, requisições por passo, erros, o que ficou) enviado com prioridade alta (Telegram). Pendência vira item da Inbox com botões e a missão segue; aprovada (IPC ou Telegram), o passo volta à fila com grant exato da ação e roda na janela atual ou na próxima (carry-over). Crash: o passo `running` volta à fila na partida do daemon se ainda há janela; fora dela, fecha e relata. Pré-condição: teto lido >= 1000 (`missions.allow_low_quota` para forçar). `/pausar` cancela a missão na hora (`pause_all`), `/retomar` religa (`resume_paused`). `Schedule.budget_usd` vale por disparo e `Schedule.agent` roda o prompt num subagent.
- **4. Ambiente gráfico** (`daemon/service.py`): `enable` roda `systemctl --user import-environment` das variáveis presentes (`DISPLAY`, `WAYLAND_DISPLAY`, `DBUS_SESSION_BUS_ADDRESS`, `XDG_RUNTIME_DIR`); `/doctor` avisa as que faltam (`missing_graphic_env`).
- **5. Escopo `org`** (`memory/org.py`): sessão dentro de `~/.orion/workspaces/<org>/` tem `org_ref`; `memorize` aceita `scope=org` (e "project" ali vira org); o Mordomo mapeia projeto para org no workspace e recusa `org` fora dele (nunca vira global); o core inclui os fatos da org só dentro do workspace ("This organization (<org>)"); recall e diretivas consideram a org.
- **6. Confiança que aprende** (`governance/trust_ledger.py::ClassTrust`, `class_signature`; `governance/pep.py`; `/trust`): assinatura por classe (programa + subcomando + flags + forma: `<projeto>/<home>/<sistema>`, `#`, `*`; interpretadores mantêm o literal; composto, destrutivo e `sudo` nunca). Toda decisão humana no `_ask_user` (TUI e aprovação remota) e na Inbox da missão soma no placar. 5 aprovações em >= 2 dias sem recusa nem `/undo` levam a uma oferta única ("Sempre permitir `<classe>`?": modal na TUI, botões no daemon/Telegram sem bloquear o turno; sem canal, fica pendente em `/trust`). Aceita, roda sem perguntar em `ask`, `auto` e `full` (`decision_source=trust:<classe>`). Recusa, `/undo` (gancho `ReversibilityEngine.on_restore`) ou falha com snapshot rebaixam e zeram a sequência; 60 dias sem uso decaem. Teto: Presença; nunca Nuclear, blocklist, `sudo`, arquivo sensível, sessão contaminada ou subagent.

### Desvios e decisões tomadas na execução
1. **Sprint 2 antes da rodada real 2:** por comando do Senhor; a rodada real 2 (Fases A a D) continua pendente e agora pode exercitar também o Telegram e a cota.
2. **Grant cobre Classificada:** o grant do plano (e o novo grant da pendência aprovada) passou a valer também em `_classified`, não só em Presença. Sem isso, o passo aprovado na Inbox voltaria a virar pendência. O grant continua exato (tokens iguais) e nunca cobre Nuclear nem a blocklist.
3. **Chaves de configuração:** `daemon.notifications.telegram_allow_presence` e `telegram_inbound` (o texto da spec dizia `telegram.allow_presence`; o Telegram já mora em `daemon.notifications`). Novas seções `quota` e `missions` no `settings.json` (camada do usuário).
4. **Ledger exato do ADR-017 continua:** o cache de comandos aprovados usado pelo estágio 1 do classificador em `auto` segue como estava; a confiança por classe é um mecanismo novo por cima. **Crítica para o Senhor:** o ledger exato aprende depois de uma aprovação, o que o ADR-061 chama de "aprendizado silencioso"; recomendo aposentá-lo numa próxima sprint quando o placar por classe tiver uso real (hoje removê-lo aumentaria perguntas no `auto`).
5. **Trust só para `run_command`:** tools de escrita já são Livres no espaço do Senhor; classe para elas traria risco (escrever em caminho sensível) sem ganho.
6. **Pendência aprovada de `cron` (agendamento comum) não volta a rodar:** o retorno à fila vale para missões, que têm passos e checkpoint. Para o `cron` o Senhor reexecuta o agendamento.
7. **Lab:** "missão de 60 passos sem humano" e "pendente aprovado volta a rodar" viraram teste de integração com `AgentSession` real e provider roteirizado (`tests/unit/test_daemon_s2.py`), não cenário de `tests/lab/` (que dirige a TUI; a missão roda no daemon, sem tela).
8. **Proteção:** `command_trust.db*`, `quota.db*`, `missions.db*` e `paused` entram no estado protegido (`governance/paths.py`): nenhuma tool altera o placar, a cota ou o interruptor.
9. **Testes nunca leem o `/api/v1/key` real:** `ORION_KEY_REFRESH=0` no `tests/conftest.py`.
10. **Laço do Telegram cede a vez** (`asyncio.sleep(0)` depois de cada `getUpdates`): com resposta instantânea o laço monopolizava o event loop (achado no teste com bot falso).

### Validação
- `ruff check src tests` e `mypy src` (222 arquivos) limpos.
- 2848 testes coletados (novos: `test_quota.py`, `test_trust_classes.py`, `test_org_scope.py`, `test_missions.py`, `test_daemon_s2.py`, `test_maos_livres_s2.py`); suíte padrão verde sem cobertura (dois testes antigos ajustados ao novo comportamento: `/trust` no catálogo e `import-environment` no `enable`).
- Cobertura global **92%** (sem `test_screen_app.py` e o teste de segredo em tela cheia, pendência antiga); sob cobertura, `test_sprint1_freedom_ui.py::test_fullscreen_secret_escape_cancels` estoura o timeout do harness (passa sem cobertura). Módulos novos: `quota` 97%, `missions` 95%, `mission_port` 85%, `pause`/`org`/`/trust` 100%, `telegram` 90%, `daemon/app` 82%.
- `tests/e2e/test_security_audit.py` verde. Lab: 36 de 37; `test_stream.py::test_long_answer_cadence` falha igual na linha de base sem as mudanças (sonda de CPU desta máquina), não é regressão.

### Pendente do Senhor
- Bot de teste real: `ORION_TELEGRAM_TOKEN` ou `~/.orion/secrets/telegram_token` (0600), `daemon.notifications.{telegram: true, telegram_chat_id}`; mandar texto livre, `/status`, `/pausar`, `/retomar`.
- Leitura real do `/api/v1/key` (custo zero): o daemon faz na partida; `/doctor` mostra o teto lido. Sem `is_free_tier: false` a missão não liga.
- `/daemon enable` de novo numa sessão gráfica (importa `DISPLAY`/`WAYLAND_DISPLAY` para a unit).
- Rodada real 2 (`../../v0.5.3/rodada-real-2.md`).
