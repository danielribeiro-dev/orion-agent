# Sprint — v0.5.4 Sprint 2: Canal, missões e confiança

> **Status:** 📋 Aguardando o comando de início · **ADRs:** 055, 056, 057, 060 (escopo `org`), 061 (confiança) · **CA:** CA-08 a CA-12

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
