# Sprint — v0.5.3 Sprint 4.1: Modelos por função e correções da rodada real

> **Status:** 📋 Aguardando comando de início (4.1A e 4.1B em sessões próprias) · **ADR:** 053 (novo); emendas aos ADR-031, 050 e 052 · **Achados:** RR-01 a RR-12, R-17 · **CA:** CA-27 a CA-37 · **Origem:** rodada real de 20/11/2026 ([`../rodada-real-sprint4.md`](../rodada-real-sprint4.md)) e pedido do Senhor no mesmo dia

## Objetivo
Fazer o Mordomo, o classificador e os subagents funcionarem de verdade com modelos free, trocáveis para pagos só por configuração, e corrigir o que a primeira rodada real mostrou na memória, nas sessões e na autoproteção. A Sprint 5 só começa depois desta e da rodada real 2.

## Contexto
- Na rodada de 20/11, as 60 chamadas foram todas `origin=user`. O Mordomo falhou nos 8 disparos (`google/gemini-2.0-flash` com erro 400 e a reserva `google/gemma-4-31b-it:free` com 429) e o estágio 2 do classificador falhou nas 6 chamadas (`google/gemini-2.0-flash-lite` com erro 400). As duas falhas foram silenciosas.
- O levantamento depois da rodada achou **15 dos 19 IDs do OpenRouter em `gateway/registry.py` fora do catálogo**:
  - Formato: o OpenRouter usa `anthropic/claude-haiku-5.5`, com ponto; o registro usa `-5-5`.
  - Modelos aposentados: Gemini 2.0, Claude 3 e 3.5 Haiku, `cohere/north-mini-code:free`.
  - Com isso, o tier HEAVY padrão (`anthropic/claude-sonnet-4-5`) e todo Claude via OpenRouter nunca funcionariam.
- O `models.prefer_free` vale para o roteamento automático e para os subagents (`router._free_for_tier`), mas o classificador (`session._classifier_model`, via `router.tier_model(FAST)`) e o Mordomo (`session._steward_candidates`, lista fixa) o ignoram.
- **Decisão do Senhor (20/11/2026):** modelos free no Mordomo, no classificador e nos subagents enquanto a conta OpenRouter não é abastecida; troca para pago **por configuração, sem mudar código**; reservas free boas e duráveis. O R-17 vem da Sprint 6 para cá.

## Achados tratados
| ID | Achado | Item |
| :--- | :--- | :--- |
| RR-01 | Mordomo sem modelo: IDs mortos e reserva free saturada; 0 chamadas `origin=memory` | 2, 3 |
| RR-02 | Estágio 2 do classificador com ID morto; o `auto` vira `ask` para tudo que não é regra | 2, 3 |
| RR-03 | Origem de segundo plano repete 4 vezes com espera em 429 (cerca de 16 s por disparo) | 3 |
| RR-04 | Registro com 15 de 19 IDs do OpenRouter fora do catálogo, sem nenhuma validação | 1 |
| RR-05 | Falha do Mordomo e do classificador só no log INFO; nada na TUI nem no `/doctor` | 5 |
| RR-06 | Desfazer não pega: "Chefe" voltou depois de reiniciar (transcript e recall puxam o valor desfeito) | 6 |
| RR-07 | Fato gravado por `memorize` não aparece como `● aprendi` e não dá para desfazer pela tecla `u` | 7 |
| RR-08 | TUI aberta num repo cria thread nova a cada abertura, sem nada da daily; o modelo negou o `mkdir` e inventou histórico | 8 |
| RR-09 | Erro 400 de ID inválido é tratado como falha genérica e se repete a cada chamada | 3 |
| RR-10 | O ORION se matou: rodou `orion` dentro do `run_command` e depois `pkill -f "orion"` | 9 |
| RR-11 | `sudo` morto pelo timeout de 30 s do `run_command` com o pedido de senha aberto | 9 |
| RR-12 | `/undo` restaurou `notas.txt` com modo 0600 (a confirmar) | 10 |
| R-17 | Subagent morre em 429 sem tentar outro modelo free do mesmo tier (v0.5.0) | 4 |

## Escopo

### 4.1A — Modelos (sessão própria; itens 1 a 5)

1. **Catálogo vivo** (`gateway/catalog.py`, novo; RR-04):
   - Fonte: `GET https://openrouter.ai/api/v1/models`, público, sem chave, sem cabeçalho nem dado que identifique o Senhor. É uma leitura do próprio ORION, não uma tool: não precisa de faixa do PEP.
   - Cache em `~/.orion/cache/openrouter-models.json` (`fetched_at`, `id`, `pricing`, `context_length`, `supported_parameters`, `created`). Renova no máximo uma vez a cada 24 h, em segundo plano na partida, e nunca atrasa o `❯`. Offline, usa o cache; sem cache, confia no registro estático e o `/doctor` avisa que não há verificação.
   - `Catalog.status(id) -> ok | gone | unknown`. `gone` = ausente de um catálogo com menos de 7 dias. ID `gone` sai das cadeias do item 2 e aparece no `/doctor`.
   - **Spec dinâmica:** ID citado em `models.roles`/`models.tiers`/`model` que está no catálogo mas não no registro vira `ModelSpec` com preço, contexto, `supports_tool_use` (`tools`) e `supports_json` (`response_format` ou `structured_outputs`). É isso que deixa trocar para pago só por configuração.
   - **Correção do registro** (`gateway/registry.py`, `gateway/router.py`), contra o snapshot do Anexo:
     - Renomear para o formato com ponto: `anthropic/claude-haiku-5.5`, `anthropic/claude-sonnet-5.5`, `anthropic/claude-opus-5.5`, `anthropic/claude-fable-5.2` (era `fable-5-1`), `anthropic/claude-sonnet-4.5`, `anthropic/claude-opus-4.5`.
     - Trocar: `deepseek/deepseek-r1` → `deepseek/deepseek-r1-0528`; `mistralai/mistral-small-3.1` → `mistralai/mistral-small-3.1-24b-instruct`.
     - Remover: `anthropic/claude-haiku-3-5`, `anthropic/claude-3-haiku`, `google/gemini-2.0-flash`, `google/gemini-2.0-flash-lite`, `cohere/north-mini-code:free`.
     - Acrescentar: `nvidia/nemotron-3.5-lightning:free`, `nvidia/nemotron-3.5-super-vl:free`, `google/gemini-2.5-flash-lite`, `deepseek/deepseek-v4.1-flash`.
     - `DEFAULT_TIER_MODELS`: FAST `google/gemini-2.5-flash-lite`, BALANCED `anthropic/claude-sonnet-5.5`, HEAVY `anthropic/claude-opus-5.5`. Os IDs nativos (`claude-haiku-5-5` etc., provider Anthropic) não mudam.
   - Aliases do router (`"gemini flash"`, `"flash lite"` etc.) apontam para IDs vivos.

2. **Política de modelos por função** (`gateway/model_policy.py`, novo; ADR-053; RR-01, RR-02):
   - **Settings** (`settings/models.py::ModelsSettings`, `settings/loader.py`):
     ```json
     "models": {
       "billing": "free",
       "roles": {
         "memory": ["google/gemma-4-31b-it:free", "..."],
         "classifier": ["nvidia/nemotron-3.5-lightning:free", "..."],
         "subagent": {"fast": ["..."], "balanced": ["..."], "heavy": ["..."]}
       }
     }
     ```
   - **Funções:** `memory` (Mordomo, `origin=memory`), `classifier` (`origin=classifier`), `subagent` (`origin=subagent`; `loop`, `cron` e `daemon` herdam esta cadeia). O modelo principal continua em `model` e no roteamento atual, fora da política.
   - **`billing: "free"`:** as cadeias só aceitam `:free` ou local. Um ID pago em `roles.*` é ignorado, com aviso no `/doctor` ("modelo pago em modo free"). **Invariante:** em modo free, nenhuma função de segundo plano chama modelo pago.
   - **`billing: "paid"`:** cadeia paga padrão, com a cadeia free como cauda de reserva. Os tetos diários por origem do `BudgetGuard` continuam valendo (`memory` US$ 0,10, `classifier` US$ 0,20, `subagent` pelo orçamento do agente).
   - **Precedência:** `roles.<função>` (camada user) > padrão do `billing`. As cadeias filtram por `_model_available` (chave do provider), `Catalog.status != gone`, cooldown do item 3 e capacidade (`memory` exige `supports_json` ou `supports_tool_use`; `subagent` exige `supports_tool_use`).
   - **Migração:** sem `billing`, `prefer_free: true` equivale a `"free"` e `false` (ou ausente) equivale a `"paid"`. `prefer_free` continua aceito e é documentado como alias.
   - **Cadeias free padrão** (verificadas no catálogo de 20/11/2026). Critério de durabilidade: família Google ou NVIDIA, não `preview`, três meses ou mais no catálogo, com `tools`:
     | Função | Cadeia |
     | :--- | :--- |
     | memory | `google/gemma-4-31b-it:free` → `nvidia/nemotron-3.5-super-vl:free` → `nvidia/nemotron-3.5-lightning:free` → `google/gemma-4-26b-a4b-it:free` |
     | classifier | `nvidia/nemotron-3.5-lightning:free` → `google/gemma-4-26b-a4b-it:free` |
     | subagent fast | `google/gemma-4-26b-a4b-it:free` → `nvidia/nemotron-3.5-lightning:free` |
     | subagent balanced | `google/gemma-4-31b-it:free` → `nvidia/nemotron-3.5-super-vl:free` → `nvidia/nemotron-3.5-lightning:free` |
     | subagent heavy | `nvidia/nemotron-3-ultra-550b-a55b:free` → `nvidia/nemotron-3.5-super-vl:free` |
     A ordem final de `memory` e `classifier` sai da avaliação do CA-37 e fica no Registro de execução.
   - **Cadeias pagas padrão:**
     | Função | Cadeia |
     | :--- | :--- |
     | memory, classifier | `anthropic/claude-haiku-5.5` → `deepseek/deepseek-v4.1-flash` |
     | subagent fast | `anthropic/claude-haiku-5.5` |
     | subagent balanced | `anthropic/claude-sonnet-5.5` |
     | subagent heavy | `anthropic/claude-opus-5.5` |
     Com `ANTHROPIC_API_KEY`, os nativos (`claude-haiku-5-5` etc.) passam à frente, como no ADR-020.
   - **Pontos de troca:**
     - `tui/session.py::_steward_candidates` e `_classifier_model` passam a pedir `policy.chain("memory"|"classifier")`.
     - `gateway/router.py::tier_candidates` e `resolve_for_agent` usam `policy.chain("subagent", tier)`; as regras do ADR-031 continuam (mutante exige tier >= balanced; local só por último e só para somente-leitura).
     - Reaproveitar `router._free_for_tier`, `ModelSpec.is_free`, `session._model_available` e `BudgetGuard.origin_budget_usd`.

3. **429 e ID morto em segundo plano** (`gateway/providers/base.py`, `gateway/circuit_breaker.py`; RR-03, RR-09):
   - Origens `memory`, `classifier`, `subagent`, `loop`, `cron` e `daemon`: **uma tentativa por candidato**, sem a espera exponencial (2, 4 e 8 s) que vale para `origin=user`. A flag vai na requisição, não no provider.
   - Candidato com 429 entra em **cooldown de 10 min** no breaker, e a cadeia pula para o próximo. O cooldown é compartilhado entre as funções, porque a cota free é por conta.
   - Erro 400/404 com "not a valid model ID" ou "No endpoints found" marca o ID como `gone` em memória até o próximo catálogo, e a cadeia segue.
   - **Cadeia esgotada:**
     - Mordomo: adia e guarda o delta; tenta de novo no próximo gatilho, no máximo uma vez a cada 10 min.
     - Classificador: pergunta ao Senhor, como hoje, com aviso único por sessão (`classificador sem modelo: perguntando`).
     - Subagent: segue o item 4.

4. **R-17 — subagent cai para o próximo modelo da cadeia** (`agents/runner.py`; emenda aos ADR-031 e 052):
   - Em 429, ID morto ou erro 5xx do provider **antes do primeiro turno útil**, o runner tenta o próximo candidato do **mesmo tier** em `policy.chain("subagent", tier)`. Depois que o filho já produziu turnos, a troca só acontece se o modelo novo aceitar o mesmo histórico (mesmo provider e capacidade de tools); senão o filho termina com `partial_*` e pode ser retomado.
   - Nunca rebaixa o tier e nunca cai para pago em modo free.
   - Cadeia esgotada: `status="error"` com a lista do que foi tentado (`gemma-4-26b-a4b-it:free (429)`, `nemotron-3.5-lightning:free (cooldown)`), visível no `/agents` e no resultado devolvido ao pai.

5. **Falha visível e avaliação dos free** (`tui/status_bar.py`, `tui/commands/operation.py::DoctorCommand`; RR-05):
   - **Barra de status:** marcador `memória ✖` ou `classificador ✖` enquanto a função está sem candidato utilizável (cadeia esgotada ou em cooldown). Some quando um candidato volta. Glifos permitidos pelo `CLI_AGENT_RULES.md`.
   - **`/doctor` ganha a seção "Modelos por função":** `billing`; para cada função, a cadeia com o estado de cada ID (`ok`, `gone`, `cooldown até HH:MM`, `sem chave`, `pago em modo free`); último erro; gasto do dia por origem; idade do catálogo.
   - **Avaliação dos free (CA-37):** `tests/memory_eval/live/test_free_models.py` (`@pytest.mark.live`, pulada sem `ORION_LIVE=1`). Roda 8 diálogos fixos do Mordomo em cada um dos 4 candidatos de `memory` (precisão, JSON válido, latência) e 10 comandos rotulados em cada um dos 2 candidatos do `classifier` (acerto de faixa, latência). Teto: 40 requisições e US$ 0 (só `:free`; o teste falha se um ID pago aparecer). A ordem final das cadeias padrão é ajustada pelo resultado e registrada no Registro de execução.

### 4.1B — Memória, sessão e proteções (sessão própria; itens 6 a 10)

6. **Desfazer que pega** (`memory/core_block.py`, `memory/recall.py` ou equivalente do auto-recall; RR-06):
   - O core congelado ganha a seção **"Correções"**: fatos com `source=user` que foram desfeitos (`DEPRECATED` por `deprecate_fact`, `/memory undo`, `u` ou `forget`) nos últimos 30 dias, no formato `não: address_user_as = Chefe (desfeito em 20/11)`. Teto de 100 tokens, os mais recentes primeiro.
   - **Auto-recall:** um trecho do timeline ou do vetor que contém o valor de um fato desfeito (casamento por palavra inteira, sem acento nem caixa), e que é anterior ao desfazer, sai dos resultados do auto-recall. O `recall` explícito ainda o devolve, marcado `[superado]`.
   - Determinístico, sem chamada ao modelo.
   - Uma correção de tratamento ("não me chame de X, e sim de Y") é caso de ouro do Mordomo; entra nos diálogos do CA-37.

7. **`memorize` visível e desfazível** (`memory/live.py`, renderer de cartões de tool da TUI, `tui/session.py`; RR-07):
   - `memorize` bem-sucedido mostra a mesma linha do Mordomo: `● aprendi preferred_editor = VS Code · u desfaz`. `deprecate_fact` e `forget` mostram `● esqueci address_user_as`.
   - O cartão da tool abre (Ctrl+O ou clique) com chave, valor, categoria, escopo e status.
   - A tecla `u` e o `/memory undo` passam a valer para fatos vindos de tool: `LiveMemory._learned` recebe os fatos do caminho da tool, com a mesma janela de desfazer dos fatos do Mordomo.

8. **Thread com contexto** (`sessions/navigator.py`, `tui/session.py`; RR-08):
   - **Retomada por workspace:** a TUI aberta num diretório que não é `~` continua a thread mais recente daquele workspace se ela pertence à daily de hoje e teve atividade nas últimas `memory.thread_resume_hours` horas (setting novo, padrão 6, `0` desliga). Senão, abre thread nova. `--new` força thread nova.
   - **Semente "Contexto da daily":** toda thread nova nasce com um par de mensagens de contexto, no formato da semente que a daily já usa (`navigator._pair`): a abertura da daily e os últimos turnos dela (pedido do Senhor + primeira linha da resposta, do mais recente para o mais antigo), até 300 tokens, sem LLM. A semente aparece na tela como bloco recolhido (CA-26).
   - **Aviso de entrada:** `thread de <repo> · daily 20/11 · /resume daily volta` (retomada: `thread de <repo> retomada · N pedidos`).
   - Fronteira com a Sprint 5: lá o core passa a incluir o cartão da última thread do workspace e as pendências (item 8 da Sprint 5). Aqui é só a semente determinística.

9. **Autoproteção** (`governance/bands.py`, `runtime/tools/run_command.py`, `governance/askpass.py`; RR-10, RR-11):
   - **Não se matar:** `kill`, `pkill`, `killall` (direto, por `xargs` ou por `$(pgrep ...)`) cujo alvo resolve para o PID do ORION, de um ancestral (shell, terminal) ou de um descendente vivo (daemon, shells de fundo), ou cujo padrão `-f` casa com o `cmdline` desses processos (lido em `/proc`): faixa Nuclear com `blocked=True`, motivo "encerraria o próprio ORION". Vale em todos os modos, inclusive `full`. Para reiniciar o ORION, o caminho é o Senhor, ou `orion-agent daemon stop|start` para o daemon.
   - **Sem TUI dentro de tool:** `run_command` recusa `orion` ou `orion-agent` sem subcomando não interativo. Ficam permitidos `--version`, `--help`, `daemon status`, `update --check` e `attach --once`, se existir. A mensagem devolvida ao modelo explica que a TUI é interativa e que o Senhor deve abri-la num terminal.
   - **`sudo` sem corte:** o relógio do timeout do `run_command` pausa enquanto o `AskpassBroker` ou um pedido de presença estiverem esperando o Senhor, e volta a contar quando a resposta chega. O teto absoluto de espera pela senha continua o do askpass.

10. **Permissão restaurada pelo `/undo`** (`governance/reversibility.py`; RR-12):
    - Teste: arquivo com modo 0664 apagado e restaurado volta com 0664; o mesmo para 0755.
    - Se falhar: preservar o modo no snapshot (o `_copy_file` já chama `copymode`; investigar o caminho de restauração e o `write_file`, que pode ter criado o arquivo com 0600) e registrar no Registro de execução.

## Fora de escopo (pendências registradas)
- **Redação determinística de segredos antes de o Mordomo gravar** (senhas, tokens, chaves, por padrão e entropia). Risco: com modelo free extraindo, a única barreira hoje é o modelo. Recomendação: item da Sprint 5, junto do purge.
- Higiene de release: versão do pacote `0.5.0-alpha` contra o README `v0.5.2-alpha` (R1 de `docs/launch/`), teste intermitente `test_tasks.py::test_send_message_reaches_the_child_between_its_model_turns`, partida de 7 a 16 s (`tooling.md` §5).
- `.serena/` criado pelo MCP Serena em todo workspace aberto.
- Validações manuais antigas (polkit no GNOME, daemon com logout, Telegram real): entram como passos opcionais da rodada real 2.
- Push da branch `feat/v0.5.3-memoria-viva`: só com confirmação do Senhor.

## Testes
- **4.1A:**
  - `tests/unit/test_catalog.py`: fixture do catálogo, sem rede; cache e idade; `gone` e `unknown`; spec dinâmica; partida offline sem bloquear.
  - `tests/unit/test_registry_ids.py`: todo ID OpenRouter do registro existe no snapshot do Anexo.
  - `tests/live/test_catalog_live.py`: opt-in, compara o registro com o catálogo real (GET grátis).
  - `tests/unit/test_model_policy.py`: invariante do modo free para as três funções; troca para pago só por settings; `roles` sobrescreve; ID pago ignorado em modo free; migração do `prefer_free`; filtro por chave, `gone`, cooldown e capacidade.
  - `tests/unit/test_background_retry.py`: uma tentativa por candidato em segundo plano; `origin=user` mantém o backoff; cooldown compartilhado; ID inválido vira `gone`; Mordomo adia, classificador pergunta uma vez.
  - `tests/unit/test_subagent_fallback.py`: vem da Sprint 6; 429 no primeiro candidato leva ao segundo no mesmo tier; nunca rebaixa nem vai para pago; erro com a lista do que foi tentado.
  - `tests/unit/test_doctor_models.py`: seção "Modelos por função".
  - Lab: marcador `memória ✖` na barra com o provider roteirizado devolvendo 429.
  - `tests/memory_eval/live/test_free_models.py` (CA-37).
- **4.1B:**
  - `tests/unit/test_core_corrections.py`: seção Correções, teto, janela de 30 dias.
  - `tests/unit/test_recall_superseded.py`.
  - `tests/memory_eval/`: cenário "Chefe": desfazer, reabrir a sessão, nenhum "Chefe" no core nem no auto-recall.
  - `tests/unit/test_memorize_visible.py`: linha `● aprendi`, `u` e `/memory undo` para fato de tool.
  - `tests/unit/test_thread_resume.py`: retoma dentro da janela, nova fora dela, `--new`, semente com teto de 300 tokens e sem LLM.
  - `tests/unit/test_self_protection.py`: `pkill -f orion`, `killall orion-agent`, `kill $(pgrep -f orion)`, `kill <pid do pai>`, bloqueados em todos os modos; `pkill -f firefox` segue a faixa normal; `orion` interativo recusado e `orion --version` permitido.
  - `tests/unit/test_run_command_askpass_timeout.py`: espera de 45 s no askpass com timeout de 30 s não mata o comando.
  - `tests/unit/test_undo_mode.py`.
  - Lab: `test_resume.py` estendido (aviso de thread retomada e bloco da semente).
- **Portões:** `ruff check src tests`, `mypy src` (strict), `pytest tests/ --cov=src/orion` (>= 85%) e `pytest -m lab tests/lab` verdes. Nenhum teste automático chama provedor real: os testes ao vivo exigem `ORION_LIVE=1`.

## Critérios de saída
- **4.1A:** CA-27 a CA-31 e CA-37 verdes; commit `feat(gateway): v0.5.3 Sprint 4.1A — modelos por função e catálogo vivo`.
- **4.1B:** CA-32 a CA-36 verdes; commit `feat(memory): v0.5.3 Sprint 4.1B — desfazer, threads e autoproteção`.
- Depois da 4.1B: o Senhor roda [`../rodada-real-2.md`](../rodada-real-2.md); os achados viram RR-13 em diante; a Sprint 5 só começa com essa rodada analisada.

## Anexo — snapshot do catálogo OpenRouter (20/11/2026)
Modelos `:free` com `tools` (data de entrada no catálogo):
| ID | Entrada | Contexto | JSON |
| :--- | :--- | :--- | :--- |
| `google/gemma-4-31b-it:free` | 02/04/2026 | 262k | sim |
| `google/gemma-4-26b-a4b-it:free` | 03/04/2026 | 262k | sim |
| `nvidia/nemotron-3-nano-omni-30b-a3b-reasoning:free` | 28/04/2026 | 256k | não |
| `nvidia/nemotron-3-ultra-550b-a55b:free` | 04/06/2026 | 1M | não |
| `nvidia/nemotron-3.5-lightning:free` | 11/08/2026 | 1M | não |
| `dots-studio/dots-3-note-preview:free` | 14/08/2026 | 512k | sim (preview, fora) |
| `nvidia/nemotron-3.5-super-vl:free` | 15/10/2026 | 1M | sim |
| `recursive/flint-v1.0:free`, `particle-ai/particle-1:free`, `liquid/lfm-3-1.7b:free`, `baidu/ernie-5.5-flash-preview:free`, `inclusionai/ling-3.2-flash:free` | 10–11/2026 | — | fora (recentes ou preview) |

Pagos citados nesta spec (US$ por milhão de tokens, entrada/saída): `anthropic/claude-haiku-5.5` 0,10/0,50; `deepseek/deepseek-v4.1-flash` 0,05/0,20; `google/gemini-2.5-flash-lite` 0,10/0,40; `anthropic/claude-sonnet-5.5`, `anthropic/claude-opus-5.5`, `anthropic/claude-fable-5.2`, `anthropic/claude-sonnet-4.5`, `anthropic/claude-opus-4.5`, `deepseek/deepseek-r1-0528` e `mistralai/mistral-small-3.1-24b-instruct` presentes no catálogo.
