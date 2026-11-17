# Sprint — v0.5.3 Sprint 4: Escrita e core

> **Status:** ✅ Implementada em 17/11/2026 · **ADR:** 050 · **Achados:** M-01, M-02, M-04, M-07, M-11 · **CA:** CA-09, CA-10, CA-18, CA-19, CA-20, CA-26 · **Emenda:** 16/11/2026 (evidência ancorada, observações locais, sinais implícitos; histórico visível ao entrar numa sessão, pedido do Senhor após a Sprint 3)

## Objetivo
Fazer a memória ser escrita sem depender do modelo principal e garantir que o essencial esteja sempre presente.

## Escopo
0. **Histórico visível ao entrar numa sessão** (pedido do Senhor em 16/11/2026; independente do resto, implementar primeiro):
   - Problema: ao entrar numa sessão (daily em `~`, `--resume`, `--continue`, `/resume`, `session_branch`/`session_switch`, `/merge`, virada do dia) a conversa é carregada no contexto do modelo, mas a tela mostra só uma linha de aviso. Já existia desde o `--resume` da v0.5.0; a Sprint 3 o tornou constante, porque toda TUI aberta em `~` entra na daily.
   - Alvo: recarregar **tudo**, como Claude Code e Antigravity fazem. A transcrição mostra a sessão inteira desde o primeiro pedido: pedidos do Senhor, respostas, cartões de tool (recolhidos, com a saída do `tool_result` ao abrir), diffs de arquivos, linhas do PEP e avisos. O visual é o mesmo de um turno ao vivo.
   - **Exibição não é contexto:** a tela é montada a partir das entradas cruas do JSONL (`message`, `file_change`, eventos `meta`), não do `replay`. Depois de uma compactação, o que o modelo vê é o resumo, mas na tela os turnos antigos continuam visíveis, com uma linha `· contexto compactado aqui (o modelo vê o resumo)` no ponto do corte. A semente de thread ou daily aparece como bloco recolhido (`› contexto herdado de ...`). O link `thread_opened` na daily aparece como linha `› thread aberta: <título>`.
   - Tela cheia: as células da transcrição são criadas sob demanda (virtualização: só se rasteriza o que entra na janela e o reflow é preguiçoso), para que uma daily com centenas de turnos abra em menos de 300 ms. O Ctrl+O e a busca alcançam todo o histórico.
   - Modo clássico: o histórico é impresso no scrollback antes do prompt, com os mesmos cartões.
   - Custo zero: leitura local do JSONL, nenhuma chamada ao modelo.
   - Arquivos: `sessions/transcript.py` (função de exibição sobre as entradas cruas), `tui/screen/transcript.py` e `app.py` (carga do histórico e virtualização), `tui/sink.py`/`RichSink` (modo clássico) e `AgentSession._apply_switch`/`resume` (um único ponto que redesenha).
1. **Fatos v2** (`memory/facts_store.py`, migração):
   - Colunas novas: `scope global|org|project|device`, `scope_ref`, `status CONFIRMED|PROVISIONAL|DEPRECATED` (INFERRED vira PROVISIONAL), `confidence`, `evidence_count`, `source user|steward|tool|import`, `session_id`, `valid_from`, `valid_to`, `supersedes`, `superseded_by`; horas sempre com fuso (M-11).
   - Categorias abertas (texto livre com sugestões), FTS5 sobre `key + value`.
   - Fato superado ganha `valid_to` e `superseded_by`; nada é apagado (ADR-027), salvo `purge` explícito do Senhor (Sprint 5).
   - Tabela `fact_evidence(fact_id, session_id, ref_kind user_msg|tool_obs|signal, ref_id, created_at)`: cada fato aponta para as provas que o sustentam.
2. **Core** (`memory/core_block.py`, substitui `manifest.py` no prompt):
   - Montado no início da sessão e congelado (cache de prompt). Ordem: identidade do Senhor (nome, tratamento, idioma), diretivas permanentes, fatos CONFIRMED `global` por relevância e recência, fatos CONFIRMED do projeto atual. Teto 1.200 tokens, com corte por prioridade.
   - Inclui uma linha de política: o que lembrar e que o `memorize` existe, sem exigir uso.
   - Mudanças durante a sessão entram no próximo core; no turno corrente, a linha "aprendi" (item 5) já mostra ao modelo.
3. **Detector de saliência** (`memory/salience.py`, determinístico, sem rede):
   - Sinais com pesos: pedido explícito ("lembra", "anota", "a partir de agora", "sempre que", "me chame de") = disparo imediato; correção ("não, é", "na verdade", "errado"); primeira pessoa com preferência ou decisão ("eu prefiro", "vamos usar", "nunca", "sempre"); entidades (caminhos, hosts, versões, nomes próprios); similaridade de embedding com protótipos (quando o modelo local existir).
   - Acumulador por sessão; limiar padrão configurável em `settings.memory.salience_threshold`.
   - Não extrai nada; só decide quando o Mordomo roda.
4. **Mordomo** (`memory/steward.py`, porta `MemoryStewardPort`, roda em task de fundo):
   - Gatilhos: disparo imediato; saliência acima do limiar; a cada 8 turnos com saliência > 0; 2 min ocioso com delta pendente; fechamento da sessão.
   - Entrada: delta do transcript desde a última execução (mensagens do Senhor e respostas finais, cada uma com id estável) + **observações locais** (item 4a) + sinais implícitos pendentes (item 4b, resumidos) + até 20 fatos vizinhos pela busca híbrida + o core atual.
   - Saída JSON validada por Pydantic: lista de `{op: ADD|UPDATE|SUPERSEDE|CONFIRM|NOOP, key, value, scope, confidence, evidence_refs[], valid_from}`.
   - **Evidência ancorada (corrige o risco de autoconfirmação):** toda op diferente de NOOP precisa de `evidence_refs` com ids que existam **neste delta**. O código valida: fato sobre o Senhor (`scope=global`) só aceita `user_msg`; fato `project|device` aceita também `tool_obs`; `signal` sozinho nunca basta (só reforça). Op sem ref válida é descartada e contada em `steward_rejected`. O Mordomo nunca vê o id de evidências antigas, então não consegue "reafirmar" um PROVISIONAL sem prova nova.
   - Regras duras aplicadas no código, não no prompt: pedido explícito do Senhor => CONFIRMED; inferência => PROVISIONAL; nunca sobrescrever CONFIRMED com inferência (vira pergunta pendente ao Senhor); PROVISIONAL vira CONFIRMED só com **refs `user_msg` distintas em 3 sessões distintas** (contadas em `fact_evidence`, não em `evidence_count` declarado pelo modelo); conteúdo vindo de web/MCP nunca vira fato (nem sobre o Senhor, nem sobre projeto).
4a. **Observações locais** (`memory/observations.py`): saídas de tools de leitura local (`read_file`, `search_files`, `list_dir`, `run_command` classificado como leitura: `git log/status/remote`, `cat`, `uname`, `lsblk`, `nvidia-smi`, `python --version`...) geram uma observação compacta por chamada: caminho/comando + até 12 linhas relevantes escolhidas deterministicamente (arquivos de manifesto como `pyproject.toml`, `package.json`, `docker-compose*`, `.env.example` e versões têm prioridade). Entram no delta com id `tool_obs:<id>` e podem fundamentar fatos `scope=project|device` (`source=tool`). Saídas de `web_*` e de MCP nunca viram observação.
4b. **Sinais implícitos** (`memory/signals.py`, determinístico, zero token): tabela `signals(id, kind, subject, detail, session_id, ts)` alimentada por eventos que o ORION já produz:
   - PEP: aprovado, negado, "sempre" (assinatura do comando ou caminho);
   - `/undo` e "desfazer" de uma linha "aprendi";
   - **edição do Senhor sobre escrita do agente:** no fim de cada turno o ORION guarda hash dos arquivos que escreveu; no turno seguinte e no fechamento compara; se mudou sem tool do ORION, grava o diff resumido (até 20 linhas);
   - interrupção (Esc) seguida de reformulação; resposta reescrita pelo Senhor ("mais curto", "sem tabela");
   - horário e duração de atividade por dia (só agregados).
   Sinais entram resumidos no Mordomo (podem fundamentar PROVISIONAL só junto com uma `user_msg`) e alimentam o perfil da Sprint 5. Nunca saem da máquina além do resumo enviado ao Mordomo.
   - Modelo: tier BALANCED-barato (classe Haiku/Flash) via router; reserva free; nunca cair silenciosamente para FAST/local (ADR-031): sem modelo adequado, adia. Teto diário `origin=memory`.
5. **Transparência**: linha `● aprendi: <fato> · desfazer` no fim do turno seguinte (tecla `u` desfaz = DEPRECATED com `source=user`); por voz/daemon, acumula para o cartão da daily ("hoje aprendi").
6. **Diretivas permanentes**: fato `category=directive` com gatilho exato (determinístico, zero token) ou semântico; avaliadas antes do turno; ações mutantes passam pelo PEP.
7. **Recall fora do transcript** (M-07): `<recalled_context>` é injetado na chamada e não persistido; o transcript guarda só a referência (ids).
8. **Auto-recall**: fatos por FTS5 no lugar da substring; exclui o que já está no core.

## Testes
- `tests/unit/test_session_history_view.py`: exibição montada das entradas cruas (compactação não esconde turnos antigos e marca o corte; semente e link aparecem; tool recolhida com saída); `/resume`, troca por `session_switch` e virada redesenham. Lab: `test_resume.py` estendido (depois de retomar, o primeiro pedido da sessão aparece ao rolar para cima e no Ctrl+O; daily com 300 turnos sintéticos abre em menos de 300 ms).
- `tests/unit/test_facts_v2.py` (migração, linhagem, tempo), `test_core_block.py` (teto, ordem, congelamento), `test_salience.py`, `test_steward.py` (provider roteirizado: correção vira SUPERSEDE; inferência PROVISIONAL; CONFIRMED protegido; web nunca vira fato do Senhor).
- `tests/unit/test_fact_evidence.py` (op sem ref descartada; ref inventada descartada; reafirmação sem prova nova não promove; promoção só com 3 sessões distintas de `user_msg`), `test_observations.py` (seleção determinística de linhas; web/MCP excluídos), `test_signals.py` (PEP, `/undo`, edição do Senhor detectada por hash).
- `tests/memory_eval/` começa aqui: identidade sem tool (CA-09), correção (CA-10), autoconfirmação bloqueada (CA-18), fato de projeto por leitura local (CA-19), preferência por sinal implícito + fala (CA-20).

## Critérios de saída
CA-26, CA-09, CA-10, CA-18, CA-19 e CA-20 verdes; commit `feat(memory): v0.5.3 Sprint 4 — escrita e core`.

## Registro de execução (17/11/2026)
Entregue conforme o escopo, na ordem pedida (item 0 primeiro). Nenhuma chamada paga: provider e Mordomo roteirizados em todos os testes.

- **0. Histórico visível (CA-26).** `sessions/transcript.py::history_view` monta a tela das entradas cruas (pedidos sem menções/recall/eventos de fundo, raciocínio, texto, ferramentas com saída do `tool_result`, diff pelo `file_change` + blobs do `/rewind`, linhas gravadas como `meta {display: ...}`, `· contexto compactado aqui (o modelo vê o resumo)`, `› contexto herdado de ...`, `› thread aberta: ...`, nota recolhida do checkpoint do `/merge`). `tui/history.py` reaplica tudo com os mesmos métodos do renderer (visual de turno ao vivo). Tela cheia: cada turno antigo é uma célula adiada (`Transcript.add_deferred`), montada só quando a janela chega nela; a rolagem passou a medir crescimento pelo fim (células novas, parte viva e abre/fecha), não pelo total estimado. Clássico: histórico no scrollback antes do prompt. Um único ponto redesenha: `AgentSession.show_history` (abertura, `--resume/--continue`, `/resume`, troca de thread, `/merge`, virada).
- **1. Fatos v2** (`memory/facts_store.py`): esquema novo com escopo, proveniência, `evidence_count`, `session_id`, `trigger`, `valid_from/valid_to`, `supersedes/superseded_by`; horas em UTC com fuso; categorias abertas (`normalize_category`); FTS5 sem acento; `fact_evidence`; migração v1 idempotente com backup em `~/.orion/backup/v0.5.2/facts.db`. A "cabeça" de cada linhagem (`superseded_by IS NULL`) é o estado atual; listagens e contagens enxergam só ela.
- **2. Core** (`memory/core_block.py`): `<orion_core>` com identidade (`user.name`, `user.call_sign`, `user.language`), linha de política, diretivas, CONFIRMED global e do projeto; teto 1.200 tokens; congelado por sessão e remontado ao entrar numa sessão (`refresh_core`). Substitui o manifesto no system prompt; o preâmbulo da identidade deixou de mandar chamar `memorize`.
- **3. Saliência** (`memory/salience.py`): regras sem acento (pedido explícito dispara; correção 0,6; preferência/decisão 0,5; entidades até 0,3; similaridade opcional). `settings.memory.salience_threshold` (padrão 1,0).
- **4. Mordomo** (`memory/steward.py`, `memory/live.py`): delta (falas com id `user_msg:<sessão>.<índice do JSONL>`, respostas `answer:*` só como contexto), observações, sinais, 20 vizinhos por FTS e o core; saída Pydantic; regras de evidência ancorada e de status no código; roda num `ThreadExecutor` próprio (sobrevive entre turnos também no modo clássico); gatilhos: imediato, limiar, 8 turnos com saliência, 2 min ocioso (`threading.Timer`) e fechamento. Modelo: `memory.steward_model` ou `claude-haiku-5-5` → `google/gemini-2.0-flash` → `google/gemma-4-31b-it:free`, só os disponíveis; sem nenhum, adia; teto diário `origin=memory` (`memory.steward_budget_usd`, padrão US$ 0,10).
- **4a. Observações** (`memory/observations.py`) e **4b. sinais** (`memory/signals.py`, tabelas `signals` e `activity_days` no `facts.db`): PEP (aprovado/negado/sempre), `/undo`, desfazer da linha "aprendi", edição do Senhor por hash com diff de até 20 linhas, Esc + reformulação, pedido de reescrita, ritmo diário agregado.
- **5. Transparência:** `● aprendi: <fato> · u desfaz` no fim do turno seguinte (gravada no transcript, reaparece ao reabrir); `u` na tela cheia e `/memory undo` em qualquer modo; "hoje aprendi" no cartão da daily.
- **6. Diretivas:** `category=DIRECTIVE`; sem gatilho vão ao core; com gatilho exato ou `~tema` entram no turno que casa, como contexto não persistido.
- **7. Recall fora do transcript (M-07):** `<recalled_context>` só nas chamadas do turno (`engine._with_recall`); o transcript guarda `meta {event: recall, refs: [...]}`. Eventos de tasks de fundo continuam persistidos (são parte da conversa), agora como `<background_events>`.
- **8. Auto-recall:** fatos por FTS5 (`search_text`), escopo do projeto, sem os que já estão no core; `last_refs` alimenta o item 7.

### Desvios e decisões tomadas na execução
1. **Correção direta conta como fala explícita.** "Não, é Postgres 16" é o Senhor afirmando, não inferência: SUPERSEDE nasce CONFIRMED. Sem isso, o anti-poisoning bloquearia a própria correção do Senhor sobre um fato que ele confirmou. Preferências declaradas ("eu prefiro...") seguem PROVISIONAL (CA-20).
2. **Inferência contra CONFIRMED vira pergunta na tela** (`! memória: 'x' está confirmado como ...; diga "na verdade, ..." e eu atualizo`). A fila de revisão no `/memory` é da Sprint 5.
3. **Tecla `u` com guarda:** só com o input vazio, fora de turno e até 60 s depois da linha "aprendi"; fora disso `u` é texto. `/memory undo` cobre o modo clássico e o resto.
4. **Gatilho semântico de diretiva sem embeddings:** `~tema` casa por sobreposição de palavras (metade dos termos). A similaridade por vetores entra com o modelo multilíngue da Sprint 5; o detector de saliência já aceita a função de similaridade.
5. **Sinais no `facts.db`** (mesma máquina, 0600), não num banco novo.
6. **`INFERRED` virou apelido de `PROVISIONAL`** no enum (mesmo valor): código e linhas antigas continuam válidos; `memorize` aceita os dois e ganhou `scope`.
7. **Modelo do Mordomo:** a tabela Anthropic põe Sonnet em BALANCED; a "classe Haiku/Flash" do escopo foi fixada por lista explícita (Haiku 5.5, Gemini 2.0 Flash, reserva free), nunca Flash Lite nem local.
8. **Teste da Sprint 3 dependia do dia real** (`test_resume_command_lists_filters_and_resumes` falhava a partir de 17/11): o relógio de teste agora também fixa a data do índice.

### Validação
- Suíte: 2574 testes passando (15 pulados), cobertura 93%; `ruff` e `mypy` limpos; auditoria de segurança verde.
- Novos: `test_session_history_view.py` (13), `test_facts_v2.py` (9), `test_core_block.py` (5), `test_salience.py` (20), `test_observations.py` (15), `test_signals.py` (5), `test_steward.py` (7), `test_fact_evidence.py` (6), `test_live_memory.py` (6), `tests/memory_eval/test_memory_eval.py` (6); lab `test_resume.py` estendido (retomada mostra a conversa; daily com 300 turnos rola, Ctrl+O e busca acham o primeiro pedido).
- **CA-09, CA-10, CA-18, CA-19, CA-20 e CA-26 ✅** (roteirizados). Daily de 300 turnos abre em menos de 300 ms (`test_fullscreen_opens_300_turns_fast_and_reaches_the_first`).
- Pendente do Senhor: uma rodada real do Mordomo (`ORION_LIVE=1`, custo `origin=memory`); a avaliação de extração com modelo real é a CA-25 da Sprint 6.
