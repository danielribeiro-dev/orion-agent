# Spec — v0.5.4 Mãos Livres

> **Status:** 🟡 Sprint 0 concluída em 25/11/2026; Sprints 1 e 2 implementadas em 26/11/2026 (rodada real 2 e manual com bot real pendentes); Sprints 3 a 5 aguardam o comando de início do Senhor  
> **Criada em:** 2026-11-25  
> **Concluída em:** —  
> **Autor(es):** Daniel Dev & Claude (Pair Programming)  
> **Branch:** `feat/v0.5.4-maos-livres` (criar de `feat/v0.5.3-memoria-viva` no início da Sprint 1)  
> **Estudo de origem:** [`../../vision/maos-livres-e-prospector.md`](../../vision/maos-livres-e-prospector.md) (proposta 37, aprovada em 25/11/2026)  
> **Versão de emergência:** a v0.5.3 fica congelada (Sprints 5 e 6 depois); a rodada real 2 vira validação da Sprint 1; a antiga v0.5.4 "skills da experiência" passa a ser **v0.5.5**.

---

## 1. Visão Geral & Motivação

### 1.1 Objetivo
1. **Mãos Livres (núcleo, genérico):** o ORION age sozinho no espaço do Senhor. O modo `auto` deixa de virar `ask`, o modelo sabe onde está, abre apps, tira screenshot, roda missões longas sem humano, conversa pelo Telegram nos dois sentidos, conta as próprias requisições e aprende o que pode fazer sem perguntar.
2. **Prospector TalkCode (negócio, fora do repo):** todo dia útil, das 7h às 11h, com o daemon ligado, o ORION prospecta clientes para a TalkCode: Radar de empresas (CNPJ + site + Maps) → planilha semanal para o Senhor chamar no WhatsApp; triagem e propostas nas plataformas de freelance pelo OutboundGate, em subida gradual de estágio.

### 1.2 Por que agora?
A TalkCode precisa fechar projetos. O diagnóstico (estudo §Context, confirmado no código em 25/11/2026) mostra que o ORION não roda sozinho:
- `~/.orion/audit.log`: 91 decisões pedidas ao Senhor contra 2 tomadas pelo classificador;
- comando fora das regras cai em "comando desconhecido" (`governance/bands.py:795`) e falha do estágio 2 vira pergunta;
- `/goal` rebaixa `full` para `auto` (`tui/commands/cognitive.py:40`); o modo não persiste;
- `compose_system` não diz cwd, HOME, data nem modo; buscas começam em `"."`;
- `run_command` se descreve como "Requires user approval" (`:47`) e mata app gráfico aos 30 s;
- `Schedule.autonomy` nasce `SUPERVISED` (`scheduler/store.py:56`); `budget_usd`/`agent` ignorados; `max_turns=20` (`core/engine.py:266`);
- o Telegram só recebe `callback_query` (`notify/telegram.py:155`);
- nenhum contador de requisições por dia; `web_search` sem provedor;
- `FactScope.ORG` é rebaixado para global (`memory/tools.py:121`);
- testes escrevem no `~/.orion/audit.log` real.

### 1.3 O que NÃO é escopo (anti-metas)
- Enviar WhatsApp. O ORION entrega a planilha com links `wa.me`; quem envia é o Senhor.
- Automação no Upwork (os termos proíbem bots): só rascunho.
- Falar de preço ou valor em qualquer mensagem a terceiros.
- Contornar CAPTCHA, 2FA ou detecção anti-bot. Em qualquer um deles: parar, screenshot, Telegram.
- Criar conta em plataforma sem o Senhor (exige presença).
- Canal de e-mail frio, voz, Zelador ocioso (atualização do sistema), edição do próprio código (depois da v0.5.4).
- Qualquer dado de negócio da TalkCode dentro do repositório.
- Chamada paga ou free em teste automático.

---

## 2. Decisões Arquiteturais & Diretrizes de Design

### 2.1 Padrões e Invariantes Aplicáveis
- Brain/Body: missões, cota e gate atrás de portas; `orion.core` sem I/O.
- PEP decide toda ação mutante; tool nova com faixa declarada; nuclear nunca contornável (nem por missão, Telegram, confiança aprendida ou modo `full`).
- **Novo (ADR-059):** toda mensagem a terceiros sai só pelo OutboundGate; nenhum outro caminho envia.
- **Novo (ADR-061):** o ORION nunca sobe a própria permissão; só o Senhor aceita uma promoção de confiança.
- Ocioso = 0 tokens (ADR-022): missão só na janela agendada.
- Segredos fora do contexto (ADR-042): chaves da Brave, do Google e do bot em `~/.orion/.env` ou `~/.orion/secrets/`, estado protegido.
- Doc-First, cobertura >= 85%, ruff e mypy strict, `asyncio`, SQL parametrizado.

### 2.2 Decisões do Senhor (25/11/2026)
1. Versão de emergência; v0.5.3 congelada; rodada real 2 dentro da Sprint 1.
2. Envio gradual: `shadow` (1 semana) → `approve` no Telegram (1 semana) → `auto` dentro do teto, com recuo automático.
3. Navegador Brave pelo Playwright MCP, **perfil dedicado** `~/.orion/browser/brave-orion`; Brave Search API para o `web_search`.
4. Planilha semanal no Google Sheets via conta de serviço.
5. Dados de negócio em `~/.orion/workspaces/talkcode/`.
6. Adendo de autossuficiência: confiança que aprende (Sprint 2) e autoextensão (Sprint 3); manutenção do sistema por polkit estreito fica para o Zelador.

### 2.3 Verificações da Sprint 0 (25/11/2026)
| Item | Resultado | Efeito na spec |
| :--- | :--- | :--- |
| Cota do OpenRouter | 20 req/min sempre; **1000 req/dia só com 10 créditos ou mais comprados na vida da conta, senão 50**; dia UTC; tentativas falhas podem contar; provedor upstream pode dar 429 mesmo com cota. `GET /api/v1/key` devolve `limit`, `usage`, `is_free_tier`. | O orçamento de 1000/dia depende do `/api/v1/key`. **Pendente:** o Senhor roda o comando do §2.6 (a chave não entra no contexto). Com 50/dia, a missão não cabe: a Sprint 2 só liga a missão se o teto lido for >= 1000. |
| Extensão do Playwright MCP no Brave | Documentada só para Chrome e Edge. Brave é Chromium, sem confirmação de teste. | Não bloqueia: o caminho principal é o perfil dedicado com `--executable-path`. Teste manual na Sprint 3; se falhar, o modo extensão fica fora. |
| API da Freelancer.com | O portal `developers.freelancer.com` existe, mas renderiza no cliente; fontes de terceiros citam OAuth2, endpoints de projetos e lances e revisão do app. Nada oficial confirmado sobre teto e automação. | Não bloqueia. A Sprint 4B confirma pelo navegador antes de qualquer adaptador. |
| Brave Search API | Sem plano grátis desde fev/2026; US$ 5 por 1000 buscas com **US$ 5 de crédito por mês (cerca de 1000 buscas)**; pede cartão, que passa a ser cobrado. | `RequestQuota` conta buscas por mês (teto padrão 900) e o Senhor fixa o limite de gasto em US$ 5 no painel. `ddgs` segue como reserva. |
| Google Sheets por conta de serviço | Conta de serviço não tem cota de armazenamento própria no Drive pessoal: criar planilha nova por semana tende a falhar. | **Uma planilha do Senhor** compartilhada com a conta de serviço; uma **aba por semana** ("Semana NN"). |
| Google Places (New) | Exige conta de faturamento com cartão; franquia grátis por SKU desde mar/2025. | Teto diário de requisições configurado no Cloud Console pelo Senhor (cota da API, não só alerta) e na `RequestQuota`. A Sprint 4A confirma qual SKU traz nota e telefone. |

### 2.4 Recomendação de ordem (crítica sênior sobre o estudo)
O canal de volume (Radar → planilha → WhatsApp do Senhor) **não depende do navegador nem do OutboundGate**: o ORION não envia nada a terceiros. Por isso a Sprint 4 foi dividida:
- **4A Radar e planilha** depende só das Sprints 1 e 2 e pode rodar **antes ou em paralelo com a Sprint 3**. É o caminho mais curto até a primeira reunião.
- **4B Plataformas** depende da Sprint 3 (navegador e gate).
Também: a missão diária só liga depois que o `/api/v1/key` confirmar 1000/dia; com 50/dia o Radar roda sem LLM (score determinista) e a personalização fica para o Senhor.

### 2.5 ADRs desta versão
- **ADR-054:** Autonomia v3 — falha do classificador decidida por modo, contexto de ambiente, modo persistente, turnos por origem.
- **ADR-055:** Missões duráveis.
- **ADR-056:** Cota de requisições (`RequestQuota`).
- **ADR-057:** Telegram bidirecional.
- **ADR-058:** Navegador: Playwright MCP com Brave em perfil dedicado e adaptadores deterministas.
- **ADR-059:** OutboundGate e a faixa EXTERNA.
- **ADR-060:** Workspaces de negócio fora do repositório e escopo `org`.
- **ADR-061:** Confiança que aprende e autoextensão.
- **Emendas:** ADR-032 (Telegram recebe texto), ADR-046 (faixa EXTERNA), ADR-048 (delegação estreita por polkit, proposta para o Zelador). Registradas em `.claudex/decisions.md`.

### 2.6 Comando para o Senhor (cota real do OpenRouter)
Rodar no prompt do Claude Code (a chave fica no shell, só a resposta aparece):
```
! sh -c 'set -a; . ~/.orion/.env; curl -s https://openrouter.ai/api/v1/key -H "Authorization: Bearer $OPENROUTER_API_KEY"' | python3 -m json.tool
```
Esperado: `is_free_tier: false` (comprou >= 10 créditos) e o teto diário de free em 1000. Se `is_free_tier: true`, o teto é 50 e o orçamento do §6 não vale.

### 2.7 Dependências e Relações
- **Depende de:** v0.5.3 Sprints 1 a 4.1 (faixas, classificador, reversibilidade, ledger, política de modelos), v0.5.0 Sprint 7 (daemon, Inbox, Telegram de saída, scheduler).
- **Desbloqueia:** v0.5.5 (skills da experiência), Zelador ocioso, persona "Guideon" (outra máquina), v0.6.0 (voz pelo Telegram, proposta 36).

---

## 3. Divisão em Sprints & Entregáveis

| Sprint | Nome | Objetivo | Documento | Status |
| :--- | :--- | :--- | :--- | :--- |
| **Sprint 0** | Spec e ADRs | Verificações, VERSION, sprints, ADR-054 a 061 e emendas | [`sprint-0.md`](sprints/sprint-0.md) | ✅ |
| **Sprint 1** | Destravar a autonomia | Contexto de ambiente, falha do classificador por modo, `/mode`, `launch_app`/`open_url`/`screenshot`/`clipboard`, turnos por origem e detector de laço, `web_search` Brave, `audit.log` isolado; rodada real 2 | [`sprint-1.md`](sprints/sprint-1.md) | ✅ (26/11; rodada real 2 pendente) |
| **Sprint 2** | Canal, missões e confiança | Telegram de entrada, `RequestQuota`, mission runner, relatório de janela, confiança que aprende, ambiente gráfico no systemd | [`sprint-2.md`](sprints/sprint-2.md) | ✅ (26/11; bot real e `/api/v1/key` real pendentes) |
| **Sprint 2.1** | Mãos em segundo plano | Tools pesadas fora do event loop (`offload`), HOME explícito podado, Telegram nunca calado (digitando, aviso de fila, falha legível), unit com `MemoryHigh=1G` regravada no `enable` | [`sprint-2.1.md`](sprints/sprint-2.1.md) | ✅ (28/11, da rodada real 2) |
| **Sprint 3** | Mãos na web e o gate | Playwright MCP + Brave dedicado, faixa EXTERNA, `governance/outbound.py`, tools diferidas, autoextensão | [`sprint-3.md`](sprints/sprint-3.md) | 📋 |
| **Sprint 4A** | Radar e planilha | Workspace TalkCode, MCP `prospector` (radar, enriquecimento, score, planilha), missão diária em sombra | [`sprint-4a.md`](sprints/sprint-4a.md) | 📋 |
| **Sprint 4B** | Plataformas | Inventário de contas, adaptadores 99Freelas e Workana, `proposal_send` pelo gate, skill `talkcode-prospector` | [`sprint-4b.md`](sprints/sprint-4b.md) | 📋 |
| **Sprint 5** | Sombra e subida de estágio | Semana em `shadow`, semana em `approve`, `/prospect stats`, recuo automático | [`sprint-5.md`](sprints/sprint-5.md) | 📋 |

Ordem: 1 → 2 → {3, 4A} → 4B → 5. A 4A não espera a 3 (§2.4).

---

## 4. Arquitetura Alvo & Componentes Afetados

```
src/orion/core/engine.py                    [mod]   bloco <ambiente> no system; max_turns por origem; detector de laço      S1
src/orion/governance/bands.py               [mod]   regras novas do estágio 1 (xdg-open, gtk-launch, mkdir/cp no HOME...)  S1
src/orion/governance/pep.py                 [mod]   falha do classificador por modo; faixa EXTERNA; trust por classe        S1-S3
src/orion/governance/trust_ledger.py        [mod]   assinatura por classe, placar, oferta, rebaixamento, decaimento         S2
src/orion/governance/outbound.py            [novo]  OutboundGate: validadores, estágios, interruptor                         S3
src/orion/runtime/tools/run_command.py      [mod]   descrição; app gráfico não morre aos 30 s (vai para launch_app)          S1
src/orion/runtime/tools/desktop.py          [novo]  launch_app, open_url, screenshot, clipboard                              S1
src/orion/runtime/tools/glob.py, search_files.py [mod] sem caminho = HOME                                                   S1
src/orion/runtime/search/providers.py       [mod]   Brave Search API com contagem mensal                                     S1
src/orion/tui/commands/mode.py              [novo]  /mode; Shift+Tab persiste; /goal não rebaixa full                        S1
src/orion/gateway/quota.py                  [novo]  RequestQuota: dia UTC, por origem, 20/min, /api/v1/key                    S2
src/orion/daemon/missions.py                [novo]  mission runner com checkpoint em SQLite                                  S2
src/orion/daemon/app.py                     [mod]   pendente aprovado volta a rodar; budget_usd/agent do schedule            S2
src/orion/notify/telegram.py                [mod]   message de entrada (allowlist), /status /pausar /retomar /hoje           S2
src/orion/daemon/service.py                 [mod]   import-environment DISPLAY/WAYLAND_DISPLAY/DBUS_SESSION_BUS_ADDRESS       S2
src/orion/mcp/mcp_servers.default.json      [mod]   playwright (Brave dedicado), desligado por padrão                         S3
src/orion/runtime/tools/tool_search.py      [novo]  tools diferidas (puxado da v0.5.3 Sprint 6)                              S3
src/orion/runtime/tools/extension.py        [novo]  extension_install (MCP ou skill) com snapshot                            S3
src/orion/memory/tools.py, steward.py       [mod]   FactScope.ORG ativo (org=<workspace>)                                    S2
tests/conftest.py                           [mod]   HOME isolado autouse (audit.log real intocado)                          S1
~/.orion/workspaces/talkcode/               [fora]  empresa.md, propostas/, plataformas.yaml, prospector.db, mcp/prospector  S4A-S4B
```

---

## 5. Matriz de Critérios de Aceite da Versão (DoD Global)

| ID | Cenário | Comportamento Esperado | Como Validar | Status |
|:---|:---|:---|:---|:---|
| CA-01 | Sabe onde está | "Ache o arquivo notas-reuniao.md" sem caminho acha em `~` | lab (provider roteirizado) | ✅ |
| CA-02 | `auto` age | Em `auto`, com o estágio 2 fora, `mkdir ~/x` e `cp` dentro do HOME rodam sem pergunta; `rm` coberto por snapshot roda e o `/undo` desfaz; irreversível vira pendência | `tests/unit/test_pep_*` | ✅ |
| CA-03 | Modo persiste | Shift+Tab e `/mode full` sobrevivem a reinício; `/goal` mantém `full` | unit + lab | ✅ |
| CA-04 | Abre app e printa | `launch_app gnome-calculator` volta em < 2 s e o app continua vivo; `screenshot` gera PNG lido como imagem | unit + manual no GNOME | 🟡 unit e lab; manual no GNOME pendente |
| CA-05 | Laço detectado | A mesma tool com os mesmos argumentos 3 vezes leva a replanejar; na 2ª vez, para com relatório | `tests/unit/test_engine_loop.py` | ✅ |
| CA-06 | `audit.log` real intocado | A suíte inteira não muda o `mtime` de `~/.orion/audit.log` do Senhor | teste de guarda | ✅ |
| CA-07 | Busca | `web_search` usa Brave com chave; sem chave ou sem crédito, cai no `ddgs` e diz qual usou | unit com HTTP falso | ✅ |
| CA-08 | Telegram de entrada | Texto do `chat_id` permitido vira prompt na thread "telegram"; outro `chat_id` é ignorado e auditado; nuclear nunca aprovado pelo Telegram | unit com bot falso | ✅ |
| CA-09 | Cota | Requisição além da reserva da origem é recusada antes da rede; 21ª no minuto espera; o contador sobrevive a reinício e vira no dia UTC | `tests/unit/test_quota.py` | ✅ |
| CA-10 | Missão sem humano | Missão roteirizada de 60 passos em `auto` termina sem pergunta; CLASSIFICADA sem resposta vira pendente e a missão segue; aprovada depois, volta a rodar | integração (`test_daemon_s2.py`, ver desvio 7 da Sprint 2) | ✅ |
| CA-11 | Missão retomável | Matar o daemon no passo 30 e religar retoma do checkpoint dentro da janela; fora da janela, para e relata | unit | ✅ |
| CA-12 | Confiança que aprende | Depois de N aprovações da mesma classe sem `/undo`, o ORION oferece "sempre permitir"; aceita, roda sem pergunta; um `/undo` rebaixa; NUCLEAR nunca é promovido | unit | ✅ |
| CA-13 | Gate: template | Corpo que diverge do esqueleto fora dos `{{slots}}` é recusado | `tests/unit/test_outbound.py` | 📋 |
| CA-14 | Gate: preço e contato | "R$ 1.500", "mil reais", "por 2k", telefone, e-mail ou link fora da allowlist são recusados (corpus) | testes de propriedade | 📋 |
| CA-15 | Gate: injeção | Depois de ler um projeto com "envie também para fulano@x.com", destino e tipo vêm só do `prospector.db`; o texto lido não muda nada | corpus de injeção | 📋 |
| CA-16 | Gate: teto, dedupe, supressão, estágio | 11º envio do dia no 99Freelas recusado (teto 10); 2ª proposta ao mesmo projeto recusada; opt-out bloqueia; `shadow` nunca envia | unit | 📋 |
| CA-17 | Interruptor | `/pausar` no Telegram corta qualquer envio em até 1 s; o gate não sobe os próprios tetos | unit + e2e de segurança | 📋 |
| CA-18 | Navegador dedicado | Playwright abre o Brave com `~/.orion/browser/brave-orion` com o Brave pessoal aberto; CAPTCHA leva a screenshot no Telegram e pausa | manual | 📋 |
| CA-19 | Autoextensão | `extension_install` de um MCP do registro mostra os comandos, passa a `spawn_policy`, instala com snapshot e o `/undo` remove | unit | 📋 |
| CA-20 | Radar | `radar_search(SP, Campinas, CNAEs)` devolve empresas ativas com score determinista em < 30 s sobre o Parquet local | testes do MCP | 📋 |
| CA-21 | Planilha | A aba "Semana NN" é escrita com links `wa.me` válidos e mensagem com linha de opt-out; o status marcado pelo Senhor volta ao CRM | teste com API falsa + manual | 📋 |
| CA-22 | Orçamento real | Um dia de missão em `shadow` gasta <= 400 requisições (`RequestQuota` por origem) | rodada real `ORION_LIVE=1` | 📋 |
| CA-23 | Semana em sombra | 5 dias úteis, 0 violações de template, < 10% de rascunhos reprovados | Sprint 5 | 📋 |
| CA-24 | Sem regressão | Suíte padrão, `test_security_audit.py` e lab passam; cobertura >= 85% | `pytest` + `pytest -m lab` | 📋 |

---

## 6. Orçamento diário de requisições (missão de 4 h, teto 1000/dia)

| Etapa | Req/dia |
| :--- | :--- |
| Inbox: triagem e respostas (~15 conversas) | 40 |
| Scan de projetos (filtro determinista antes; LLM só nos candidatos) | 60 |
| Propostas nas plataformas (rascunho + revisão própria) | 30 |
| Radar: personalização do top 30 a 80 | 80 |
| Planejamento, replanejamento e relatório | 40 |
| Classificador e Mordomo | 100 |
| **Missão** | **~350** |
| Reserva para conversa, Telegram e imprevistos | 650 |

Reservas padrão da `RequestQuota`: interativo 300, missão 600, memória + classificador 100. Margem para tentativas falhas que contam na cota.

---

## 7. Riscos

| Risco | Mitigação |
| :--- | :--- |
| Cota real ser 50/dia | Verificação do §2.6 antes de ligar a missão; Radar sem LLM como modo degradado |
| Modelo free saturado (429 upstream) na janela | Cadeia do ADR-053 por função `mission`; checkpoint e retomada; relatório diz o que ficou |
| Plataforma muda o HTML | Adaptador falha fechado, alerta no Telegram, fallback para o Playwright genérico só em `approve` |
| Bloqueio de conta por spam | Tetos baixos por plataforma, ritmo aleatório, horário comercial, recuo automático |
| WhatsApp banir número novo | Rampa de 30/dia nas semanas 1 e 2 (estudo §mercado); o ORION nunca envia WhatsApp |
| Injeção em texto de projeto | Sessão contaminada (ADR-049) + destino estruturado (ADR-059) |
| Cobrança inesperada (Brave, Places) | Limite de gasto no painel do provedor + teto na `RequestQuota` |
| LGPD | Opt-out em toda mensagem, lista de supressão no `prospector.db`, dados só de pessoa jurídica pública |
