# Visão: Mãos Livres, autonomia do ORION e Prospector TalkCode (proposta 37)

> **Status:** APROVADA pelo Senhor em 25/11/2026 como estudo de viabilidade. **Virou spec na Sprint 0 da v0.5.4** (`docs/planning/versions/v0.5.4/`, ADR-054 a 061); a spec prevalece onde diverge (Sprint 4 dividida em 4A/4B, planilha com aba por semana, polkit do adendo C adiado).
> **Data:** 25/11/2026. Fontes da pesquisa de mercado ao final; números de plataformas vêm de terceiros e devem ser revalidados na Sprint 0.
> **Relaciona-se com:** ADR-016 (HITL Telegram), ADR-032 (daemon), ADR-037 (cota free), ADR-046/047/049 (governança, reversibilidade, web), ADR-053 (modelos por função), proposta 36 (telefone), superpoderes #3, #4 e #7.


## Context

A TalkCode precisa fechar projetos. O Senhor quer que o ORION prospecte sozinho, todo dia das 7h às 11h, com o daemon ligado:
- encontra empresas por região;
- lê e responde mensagens nas plataformas de freelance;
- envia propostas montadas a partir de modelos fixos, sempre visando marcar uma reunião e nunca falando de preço;
- entrega uma planilha semanal com as melhores empresas para o Senhor chamar no WhatsApp;
- avisa no Telegram quando alguém responde.

Hoje o ORION não consegue rodar sozinho. As causas, confirmadas no código e no `~/.orion/audit.log` (91 decisões pedidas ao Senhor contra 2 tomadas pelo classificador):

1. **O modo `auto` age como o `ask`.** Quase todo comando fora de leitura cai na faixa CLASSIFICADA (`governance/bands.py:795`, "comando desconhecido"). O estágio 2 do classificador (`governance/classifier.py:154-192`) quase nunca responde com o modelo grátis, e cada falha vira ESCALATE, ou seja, pergunta ao Senhor.
2. **O modo `full` se perde.** O `/goal` rebaixa para `auto` (`tui/commands/cognitive.py:40`) e o Shift+Tab não salva o modo.
3. **O modelo não sabe onde está.** `compose_system` (`core/engine.py:127-176`) não informa cwd, HOME, sistema operacional, data nem modo, e `glob`/`grep`/`search_files` usam `"."` por padrão. Por isso ele não acha arquivos sem receber o caminho.
4. **A descrição do `run_command` diz "Requires user approval"** (`runtime/tools/run_command.py:45`). Apps gráficos rodando em primeiro plano são mortos aos 30 s (`:135-150`). Não existem tools de screenshot, de abrir app nem de navegador.
5. **Um job sem humano nega tudo.** `Schedule.autonomy` começa em SUPERVISED (`scheduler/store.py:56`). Um CLASSIFICADA sem resposta é negado em vez de ficar pendente (`_classified` → `_escalate`), o pendente aprovado depois não volta a rodar (`daemon/app.py:455`), e `budget_usd`/`agent` do schedule são ignorados. Há ainda o limite `max_turns=20` (`engine.py:266`).
6. **O Telegram só envia.** `notify/telegram.py:137` recebe apenas `callback_query`, nenhuma mensagem de texto.
7. **Não há contador de requisições por dia.** O BudgetGuard só conta USD, e o free tier do OpenRouter limita requisições: 1000 por dia (dia UTC) e 20 por minuto.
8. **O `web_search` está quebrado.** Faltam BRAVE_API_KEY e `ddgs`.
9. **Os testes escrevem no `~/.orion/audit.log` real**, o que vaza estado e distorce as métricas.

## Realidade do mercado (pesquisa)

| Canal | Limite com conta grátis | Automação |
|---|---|---|
| 99Freelas | cerca de 10 conexões/mês; projeto novo só depois de 24h | Os termos não proíbem bot, mas punem spam com rebaixamento e bloqueio. Proíbem passar contato. |
| Workana | 1 a 2 conexões/semana, por "conquistas" | Política anti-spam e anti-evasão leva à suspensão |
| Upwork | Connects | **Proíbe bots e scraping, com detecção automática.** Fica fora da automação: o ORION só rascunha, o Senhor envia. |
| Freelancer.com | por plano | Tem API oficial (confirmar na Sprint 0) |
| Radar (CNPJ + site + Maps) → planilha → WhatsApp manual | sem limite técnico | É o canal de volume |

**Conclusão:** 80 a 200 envios por dia **dentro das plataformas não cabem em contas grátis.** O volume das plataformas soma umas 15 a 30 propostas por mês. Elas viram o canal de **precisão**: o ORION gasta cada conexão no melhor projeto. O canal de **volume** é o Radar, que alimenta a planilha do WhatsApp.

**Minha recomendação de rampa:**
- Planilha: 30 empresas/dia nas semanas 1 e 2, com o número do WhatsApp Business aquecendo.
- Semana 3 em diante: 60 a 80/dia, só se a taxa de resposta passar de 5% e não houver bloqueios.
- 200/dia só com um terceiro canal (e-mail com domínio aquecido) ou plano pago. Mandar 200 mensagens frias por dia, à mão, num número novo leva o WhatsApp a banir a conta e toma umas 4 horas do Senhor.

**LGPD:** contatar empresas é permitido por legítimo interesse, desde que cada mensagem traga uma linha de opt-out e exista uma lista de supressão.

## Decisões tomadas com o Senhor

- Versão de emergência **v0.5.4 "Mãos Livres"**. A v0.5.3 fica congelada; a rodada real 2 entra na validação da Sprint 1. As Sprints 5 e 6 da v0.5.3 vêm depois. A v0.5.4 antiga ("skills da experiência") passa a ser v0.5.5.
- Envio **gradual**: uma semana em sombra, depois uma semana com aprovação no Telegram, depois automático dentro do teto, com recuo automático se as métricas piorarem.
- Navegador **Brave**, pelo Playwright MCP, com **perfil dedicado do ORION** (motivo abaixo). A **Brave Search API** conserta o `web_search`.
- Entrega no **Google Sheets**, uma planilha por semana numa pasta do Drive, via conta de serviço.

## Arquitetura (híbrida)

**No repositório `src/orion/` (capacidades do produto):** autonomia, Telegram nos dois sentidos, cota de requisições, missões, navegador, OutboundGate. Tudo genérico, nada da TalkCode.

**Em `~/.orion/workspaces/talkcode/` (negócio, fora do repo):**

```
empresa.md                      quem somos, história, site, portfólio, diferenciais (fonte da verdade)
produtos/*.md                   site, app, crm, erp, saas, manutencao
propostas/<tipo>.md             corpo fixo + {{variaveis}} + regras por plataforma
plataformas.yaml                tetos (dia, mês), regra das 24h, proibições (contato, links)
prospector.db                   CRM: leads, projetos, propostas, conversas, supressão, métricas
radar/cnpj.parquet              base aberta da Receita filtrada por UF/CNAE
skills/talkcode-prospector/SKILL.md      o "como" do fluxo diário
mcp/prospector/                 servidor MCP stdio em Python (uv), tools deterministas
```

**Princípio de economia: o LLM julga e escreve; código determinista navega e conta.**
- Cada plataforma tem um adaptador Playwright próprio (`list_projects`, `read_inbox`, `send_proposal`, `reply`). Assim o ORION não precisa de 15 snapshots de acessibilidade, um por requisição.
- O Playwright MCP genérico fica para exploração e pedidos de conversa ("edita o perfil da empresa no 99Freelas"). Também é o fallback quando um seletor quebra; nesse caso o Senhor recebe um alerta no Telegram.

**Navegador:**
- Playwright MCP com `--executable-path` apontando para o Brave e `--user-data-dir ~/.orion/browser/brave-orion`, em modo headed e persistente.
- O Senhor faz login uma vez em cada plataforma nessa janela.
- O perfil é separado do pessoal: roda com o Brave pessoal aberto, não expõe banco nem e-mail e não depende do Brave estar aberto às 7h.
- O modo extensão, ligado ao Brave do dia a dia, fica opcional para "olha esta aba"; a Sprint 0 confirma se a extensão funciona no Brave.
- Em CAPTCHA ou 2FA: para, tira um screenshot e manda pelo Telegram. Nunca tenta contornar.

**Memória:** ativar o `FactScope.ORG`, que hoje é rebaixado para global em `memory/tools.py:121` e não existe no `Literal` de `memory/steward.py:65`. Fatos da empresa ditos em conversa vão para org=talkcode. O ORION também pode editar `empresa.md` durante a conversa (faixa CLASSIFICADA reversível, com snapshot em `~/.orion/trash`).

## OutboundGate: tudo que sai para terceiros passa por aqui (núcleo, `governance/outbound.py`)

Nova classe PEP **EXTERNA_IRREVERSÍVEL**. Todo envio a um lead ou cliente passa por validadores deterministas, que o LLM não consegue pular:
1. **Template travado.** O corpo precisa bater com `propostas/<tipo>.md` fora dos `{{slots}}`, por hash do esqueleto. Cada variável tem tamanho máximo.
2. **Proibições.** Nada de preço ou valor (regex de R$, "reais", números com moeda). Nada de contato ou link fora da allowlist da plataforma (o 99Freelas proíbe). Nada de placeholder vazio nem de texto de prompt vazado ("como IA", "{{").
3. **Antiinjeção.** A sessão fica contaminada (ADR-049) depois de ler um projeto ou mensagem. A partir daí, o destino e o tipo do envio vêm só do registro estruturado no `prospector.db`, nunca do texto lido.
4. **Deduplicação e supressão.** No máximo uma proposta por projeto e por empresa a cada 30 dias. Quem pediu opt-out é bloqueado.
5. **Teto e ritmo.** Teto por plataforma, por dia e por mês (contado no `prospector.db`), intervalo aleatório entre envios e envio só em horário comercial.
6. **Estágio.** `shadow`: grava, não envia. `approve`: botão no Telegram (HITL do ADR-016). `auto`: envia. O recuo é automático se mais de 2 propostas forem rejeitadas ou a plataforma der alerta.
7. **Interruptor.** `/pausar` no Telegram ou na TUI para todos os envios na hora.

A configuração do gate fica em estado protegido do PEP: o ORION não consegue subir os próprios tetos.

## Sprints da v0.5.4 (ordem; cada sprint numa sessão própria, Doc-First)

### Sprint 0: spec e ADRs
`docs/planning/versions/v0.5.4/VERSION.md` e `sprints/`, com os ADRs:
- Autonomia v3 (política em que a falha do classificador deixa de virar "pergunte");
- Missões;
- Cota de requisições;
- Telegram bidirecional;
- Navegador Brave;
- OutboundGate e a classe EXTERNA_IRREVERSÍVEL;
- Workspaces de negócio fora do repo.

Atualizar `ROADMAP.md` e `active_context.md`. Na mesma sprint, verificar: Freelancer API, o modo extensão no Brave e a cota real de requisições do Nemotron em `/api/v1/key`.

### Sprint 1: destravar a autonomia (núcleo)
- **Contexto de ambiente** no `compose_system`: cwd, HOME, sistema operacional, data e hora, modo, display e tools de desktop. As buscas passam a começar no HOME quando não há caminho.
- **Política de falha do classificador por modo:**
  - `auto`: ação reversível, coberta por snapshot (ADR-047) → executa e registra. Ação irreversível → pendente.
  - `full`: executa.
  - Só `ask` pergunta.
  - Mais regras no estágio 1 do `bands.py`: `xdg-open`, `gtk-launch`, screenshot, `mkdir`/`cp` dentro do HOME, scripts do usuário.
- **Modo:** criar o comando `/mode`; Shift+Tab passa a salvar; `/goal` deixa de rebaixar o `full`.
- **Tools novas** (com faixa PEP definida):
  - `launch_app` e `open_url`: desanexados, com `setsid`, sem o timeout de 30 s;
  - `screenshot`: portal GNOME ou `gnome-screenshot`, PNG em `~/.orion/cache`, lido como imagem pelo modelo de visão (o super-vl);
  - `clipboard`.
- Corrigir a descrição do `run_command`.
- **Engine:** `max_turns` por origem (interativo 40, missão 150), com detector de laço (a mesma tool com os mesmos argumentos 3 vezes leva a replanejar ou parar) e checkpoint.
- **Testes:** isolar o `audit.log` (fixture de HOME autouse em `tests/conftest.py`).
- **`web_search`:** Brave Search API, com a chave em `~/.orion/.env` colocada pelo Senhor, e `ddgs` como fallback. O crédito grátis é de US$ 5/mês; a Sprint 0 confirma quantas buscas isso dá no painel.
- **Validação:** a rodada real 2 e o cenário de laboratório "acha o arquivo X sem caminho", "abre o app Y", "printa a tela".

### Sprint 2: canal e missões (núcleo)
- **Telegram de entrada.** `getUpdates` passa a aceitar `message`, só do `chat_id` na allowlist. O texto vira um prompt numa sessão do daemon (thread "telegram"). Comandos `/status`, `/pausar`, `/retomar`, `/hoje`. Aprovações por botão continuam. Nuclear nunca é aprovado pelo Telegram (ADR-032).
- **RequestQuota** (`gateway/quota.py`):
  - contador por dia UTC e por origem, persistido em `~/.orion/`;
  - token bucket de 20 por minuto;
  - lê o header ou o `/api/v1/key`.
  - Reserva padrão: interativo 300, missão 600, mordomo e classificador 100.
- **Mission runner** (`daemon/missions.py`):
  - missão = objetivo + janela (7h às 11h) + orçamento de requisições + passos com checkpoint em SQLite;
  - pode ser retomada depois de crash ou suspensão;
  - um CLASSIFICADA sem resposta vira pendente e a missão segue;
  - o pendente aprovado volta a rodar;
  - `Schedule.budget_usd` e `agent` passam a ser respeitados.
- **Relatório de fim de janela** no Telegram.
- **Systemd:** confirmar que `DISPLAY`, `WAYLAND_DISPLAY` e `DBUS_SESSION_BUS_ADDRESS` chegam ao daemon, pela importação do ambiente da sessão.

### Sprint 3: mãos na web e o gate (núcleo)
- Entrada do Playwright MCP no catálogo `mcp_servers.default.json`, desligada por padrão, com o perfil Brave dedicado. Faixas: leitura e navegação são LIVRE. Clicar em "enviar" ou "publicar" só acontece pelo OutboundGate; os adaptadores chamam o gate.
- `governance/outbound.py`, com os validadores, estágios e interruptor descritos acima, mais testes de propriedade com tentativas de injeção.
- Puxado da Sprint 6 da v0.5.3: **tools diferidas** (`tool_search`), para que as cerca de 25 tools do navegador não inchem o prompt.

### Sprint 4: Prospector (em `~/.orion/workspaces/talkcode/`, sem tocar `src/`)
- **Modelos para o Senhor preencher:** `empresa.md`, `produtos/`, `propostas/`.
- **Servidor MCP `prospector`** com as tools:
  - `radar_search(uf, cidade, cnae[], limite)`
  - `lead_enrich`
  - `lead_score`
  - `projects_scan(plataforma)`
  - `inbox_sync`
  - `proposal_draft`
  - `proposal_send` (via gate)
  - `sheet_write_week`
  - `crm_note`
- **Funil do Radar, tudo determinista exceto o último passo:**
  1. **Base CNPJ** da Receita (dados abertos mensais, DuckDB/Parquet): situação ativa, UF/município, CNAE-alvo, porte, data de abertura.
  2. **Site:** DNS e HTTP; tem site ou não, HTTPS, viewport mobile, idade do copyright. PageSpeed Insights API (grátis) só no top 300.
  3. **Google Places (New)** só no top 50/dia, para nota, número de avaliações, telefone e site, ficando dentro da franquia grátis por SKU.
  4. **Score 0–100.** Pesos em `plataformas.yaml`: sem site ou site ruim, empresa nova, avaliações com volume mas sem presença digital, CNAE com fit. Calibração semanal pelas respostas.
  5. **LLM:** uma requisição por lead do top N, gerando o gancho personalizado e a sugestão de produto.
- **Planilha semanal** "Radar TalkCode – Semana NN" com as colunas: empresa, cidade, score, motivo, produto sugerido, telefone, link `wa.me` com a mensagem preenchida, status (o Senhor marca e o ORION lê de volta).
- **Adaptadores** 99Freelas e Workana primeiro; depois BuscaFreelas e Freelancer (pela API, se existir). Upwork só como rascunho.
- **Inventário de contas:** o ORION verifica em quais plataformas a TalkCode tem conta ou login ativo e lista o que falta criar. Criar conta exige o Senhor (presença).
- **Skill `talkcode-prospector`:** fluxo diário, tom de voz e regras de reunião (propõe horários pela manhã, a partir da agenda).
- **Agendamento:** `schedule_create` diário às 7h, missão "prospecção", modo `auto` e estágio do gate em `shadow`.

### Sprint 5: semana em sombra e subida de estágio
- 5 dias úteis em `shadow`, com revisão diária no Telegram. Critério para subir para `approve`: 0 violações de template e menos de 10% de rascunhos reprovados.
- Depois de 1 semana em `approve` com mais de 90% aprovados, sobe para `auto` com os tetos.
- Métricas em `/prospect stats`.

### Depois da v0.5.4 (não entra agora)
- **Zelador ocioso:** detectar inatividade pelo DBus/logind. Atualizações em espaço de usuário (`flatpak --user`, `pipx`, o próprio ORION) rodam sozinhas. `apt` e atualizações de sistema exigem polkit e presença, então ficam como proposta no Telegram.
- Canal de e-mail com domínio aquecido (necessário para 200/dia), voz e Upwork pela API oficial.

## Orçamento diário das 1000 requisições (missão de 4 h)

| Etapa | Requisições/dia |
|---|---|
| Inbox: triagem e respostas (~15 conversas) | 40 |
| Scan de projetos novos ou liberados (filtro determinista antes; LLM só nos candidatos) | 60 |
| Propostas nas plataformas (rascunho + revisão própria) | 30 |
| Radar: personalização do top 30 a 80 | 80 |
| Planejamento, replanejamento e relatório | 40 |
| Classificador e Mordomo | 100 |
| **Missão** | **~350** |
| Reserva para conversa, Telegram e imprevistos | 650 |

Mesmo a 200 empresas/dia na planilha, a conta continua abaixo de 600 requisições.

## Arquivos críticos

- **Governança:** `src/orion/governance/pep.py` (`_decide_auto` :945, `_classified` :727, `_escalate`), `bands.py` (:512, :665, :795), `classifier.py`, novo `outbound.py`.
- **Engine:** `src/orion/core/engine.py` (`compose_system` :127, `max_turns` :266).
- **Tools:** `src/orion/runtime/tools/run_command.py`, `glob.py`, `search_files.py`, tools novas em `runtime/tools/`, registro em `runtime/local_provider.py:90-126`.
- **TUI:** `src/orion/tui/session.py` (`set_mode` :984, `cycle_mode` :993), `tui/commands/cognitive.py:40`, novo `tui/commands/mode.py` e `tui/completer.py`.
- **Daemon e scheduler:** `src/orion/daemon/app.py` (`fire` :404, `_remote_approval` :495), `daemon/service.py`, `scheduler/store.py:56`, `runtime/tools/schedule.py:101`, novo `daemon/missions.py`.
- **Telegram:** `src/orion/notify/telegram.py`.
- **Gateway:** novo `src/orion/gateway/quota.py`; `gateway/providers/openrouter.py`.
- **Memória:** `src/orion/memory/tools.py:121`, `memory/steward.py:65`, `memory/core_block.py:168`.
- **MCP:** `src/orion/mcp/mcp_servers.default.json`, `mcp/adapter.py:30`.
- **Reuso:** HITL do ADR-016, snapshots e `/undo` do ADR-047, contaminação do ADR-049, `model_policy.py` (ADR-053) para os papéis `mission`/`subagent`, `scheduler/` e notify router.

## Verificação

- Por sprint: `ruff check src tests && mypy src` e `pytest tests/ --cov=src/orion` (cobertura ≥ 85%), sem chamadas pagas. Testes do gate com corpus de injeção e de vazamento de preço ou contato.
- `pytest -m lab tests/lab` com cenários novos: busca sem caminho, `launch_app`, screenshot, missão de 60 passos sem humano em `auto`, pendente aprovado volta a rodar.
- Telegram: bot de teste, mensagem livre entra, `/pausar` corta envios.
- Rodada real com `ORION_LIVE=1`: a rodada real 2 mais um dia de missão em `shadow` (contar requisições contra o orçamento acima).
- Sprint 5: a semana em sombra é a aceitação final antes de qualquer envio real.

## Fontes

- OpenRouter, limites: https://openrouter.ai/docs/api-reference/limits
- Upwork, bots e automação: https://support.upwork.com/hc/en-us/articles/43342677368467-Use-bots-and-other-automation-properly
- 99Freelas, termos: https://www.99freelas.com.br/termos
- TabNews, 99Freelas grátis e janela de 24h: https://www.tabnews.com.br/megbr/febd042e-6311-41d7-b71b-b94410ea208e
- Mobills, Workana: https://www.mobills.com.br/blog/ganhar-dinheiro/ganhar-dinheiro-na-workana/
- Quasa, Workana x 99Freelas: https://quasa.io/pt/media/a-recorrencia-torna-a-workana-mais-barata-que-o-99freelas
- Workana, política de segurança: https://help.workana.com/hc/en-us/articles/38945543921175-Security-Verification-and-Compliance-Policy
- Playwright MCP, opções e perfis: https://playwright.dev/mcp/configuration/options e https://playwright.dev/mcp/configuration/user-profile
- Brave Search API: https://brave.com/search/api
- Google Maps Platform, preços desde março de 2025: https://developers.google.com/maps/billing-and-pricing/march-2025
- Dados abertos CNPJ: https://github.com/jonathands/dados-abertos-receita-cnpj e https://pypi.org/project/rfbpy

## Adendo de 25/11/2026: autossuficiência (pedido do Senhor)

O Senhor quer um ORION que se estenda sozinho, aprenda o quanto pode agir sem perguntar e, no futuro, cuide do PC de outra pessoa (a "Guideon" da mãe do Senhor). Três itens entram na v0.5.4; o quarto fica para depois. A Sprint 0 encaixa os três primeiros nas sprints.

### A. Confiança que aprende (proposta 4 puxada da v0.6.x; Sprint 2)

- **Hoje:** o trust ledger (`governance/trust_ledger.py`) guarda só comandos exatos já canonizados e é consultado só no modo `auto`. Não generaliza ("aprovei `npm install x` 10 vezes" não vale para `npm install y`) nem aprende com as aprovações dadas pelo Telegram.
- **Proposta:**
  - **Assinatura por classe:** programa + subcomando + forma dos argumentos + escopo (projeto, HOME, sistema). Toda aprovação ou recusa do Senhor, na TUI ou no Telegram, alimenta um placar por classe.
  - **Promoção com um toque:** depois de N aprovações sem nenhum `/undo` nem incidente, o ORION oferece um botão ("Sempre permitir `flatpak update` ?"). O aprendizado nunca é silencioso. Aceita a oferta, a classe passa a rodar sem perguntar e fica visível e revogável em `/trust`.
  - **Rebaixamento automático:** um `/undo`, uma falha grave ou a reprovação de uma ação daquela classe devolvem a classe a "perguntar". A confiança também decai sem uso.
  - **Limites que não se aprendem:** a confiança aprendida cobre até a faixa PRESENÇA. NUCLEAR continua exigindo presença verificada (polkit/PAM). Os arquivos de governança continuam protegidos (`governance/paths.py::is_protected_state_path`): o ORION nunca sobe a própria permissão por conta própria, só o Senhor sobe.

### B. Autoextensão: instalar MCPs e skills sozinho (Sprint 3)

- Tool `extension_install` (MCP ou skill):
  1. busca e lê a fonte;
  2. mostra os comandos que o servidor MCP vai rodar;
  3. passa o `mcp/spawn_policy.py`;
  4. instala em `~/.orion/mcp_servers.json` ou `~/.orion/skills/` com snapshot e `/undo`.
- **Faixa:** CLASSIFICADA reversível. Com a confiança do item A, vira automática para fontes já aprovadas (registro oficial do MCP, repositórios na allowlist).
- Skills criadas pelo próprio ORION a partir do que deu certo continuam na v0.5.5 ("skills da experiência").

### C. Manutenção do sistema sem entregar a senha ao agente (Sprint 1 prepara, Zelador depois)

- **Hoje:** atualizar o sistema operacional exige root. O daemon roda com `NoNewPrivileges` e a senha nunca entra no contexto (ADR-048).
- **Proposta:** delegar o privilégio a um mecanismo estreito, em vez de dar `sudo` ao agente.
  - Na instalação, com o dono presente uma única vez, o ORION grava uma regra polkit que libera só o PackageKit (`pkcon refresh/update`) para aquele usuário, além de `flatpak --user` e `fwupd`.
  - A partir daí, o Zelador atualiza o sistema sozinho quando o PC fica ocioso, com relatório e reinício só com permissão.
  - Instalar pacotes novos continua na faixa PRESENÇA, e a confiança aprendida (item A) pode liberar com o tempo.

### D. Editar o próprio código (proposta 30; v0.5.5 ou depois)

- O ORION trabalha numa branch do próprio repositório, roda `ruff`, `mypy` e `pytest`, faz o commit e avisa o Senhor.
- O merge em `main` e o `orion update` exigem o Senhor; existe o rollback do `orion update --rollback`.
- O ORION nunca edita o código instalado em uso nem o próprio PEP fora desse fluxo. É o único ponto em que a autonomia é deliberadamente supervisionada para sempre: um agente que reescreve o próprio freio pode removê-lo.

### Personas e outras máquinas (registro)

- **Nome:** o nome do assistente ("Guideon") vira configuração de persona (nome, tratamento, voz). O núcleo continua sendo o ORION. Cada instalação tem a própria memória e o próprio ledger de confiança.
- **Dona leiga:** para uma pessoa sem conhecimento técnico, o padrão é o inverso do Senhor: começa em `auto`, com a confiança aprendida mais lenta e um relatório simples.
- **Pendência:** confirmar o que é o "opencore" e em que sistema a máquina da mãe do Senhor roda. O ORION hoje só roda em Linux (systemd, polkit, GNOME). O OpenCore (Legacy Patcher) é para macOS.
