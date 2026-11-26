# O.R.I.O.N — System Patterns & Invariantes de Arquitetura
*(Operational Reasoning & Intelligence Orchestration Network)*

Este documento estabelece as **regras imutáveis de engenharia** do `orion-agent`. Todo desenvolvedor ou agente de IA que trabalhar nesta base de código deve respeitar estes padrões sem exceção.

---

## 1. Princípios Fundamentais

1. **Separação Cérebro × Corpo (Brain × Body)**:
   - O núcleo cognitivo (`orion.core`) nunca executa chamadas diretas de I/O de baixo nível (`os.system`, `subprocess.Popen`, manipulação crua de sockets ou arquivos fora de contratos).
   - Toda execução física no sistema operacional passa obrigatoriamente pelo `LocalRuntimeProvider` e pelas 5 ferramentas primitivas.
2. **Nenhuma Ação sem Governança Determinística (Policy Enforcement Point - PEP)**:
   - Nenhuma ferramenta mutante de sistema (gravar arquivo, executar script, abrir porta de rede, matar processo) pode ser disparada sem passar pela validação determinística do PEP.
   - O PEP opera com "Deny by Default" e 4 níveis estritos (`LEVEL_0` a `LEVEL_3`).
   - **A partir da v0.5.3 (ADR-046 a 048):** o PEP decide por **raio de destruição e reversibilidade** em quatro faixas (`LIVRE`, `CLASSIFICADA`, `PRESENÇA`, `NUCLEAR`) mais uma blocklist rígida; escopo = espaço do usuário, não o cwd. "Deny by default" passa a significar: tool sem faixa declarada é `NUCLEAR`, e sem humano, Presença e Nuclear viram pendência na Inbox, nunca execução. Nuclear exige presença verificada (polkit/PAM/fprintd) e nenhum modo, hook, regra, subagent ou agendamento o contorna. A senha do SO nunca entra no contexto do modelo, no transcript, na auditoria ou nos logs.
   - **A partir da v0.5.4 (ADR-054, 059, 061):** falha do classificador é decidida pelo modo (`auto` executa o reversível com snapshot); quinta faixa `EXTERNA` (mensagem a terceiros) atendida só pelo OutboundGate, com configuração protegida; confiança aprendida só por oferta aceita pelo Senhor e nunca acima de PRESENÇA.
3. **Padrão Action-Observation Event Stream**:
   - Todo o loop cognitivo do agente emite instâncias imutáveis de `Action` e processa retornos encapsulados em `Observation` via `EventBus`.
   - Limite estrito de turn budgeting (teto máximo de 20 passos por tarefa).
4. **Soberania das 5 Ferramentas Primitivas Nativas**:
   - As 5 ferramentas fundamentais (`run_command`, `read_file`, `write_file`, `edit_file`, `search_files`) vivem nativamente no núcleo do ORION com implementação pura e independente de agentes externos.
   - `edit_file` utiliza substituição exata por correspondência ancorada de bloco (`exact string target replacement`) com verificação de unicidade.
5. **Subsistema de Artefatos Estruturados**:
   - Planos técnicos, relatórios de auditoria e análises densas são emitidos como artefatos markdown estruturados com metadados (`RequestFeedback`, `Summary`, `UserFacing`) com persistência dual (`~/.orion/brain/` global e `.orion/artifacts/` local).
6. **Consciência de Custos & Dynamic Auto-Routing**:
   - Observabilidade de tokens e custos em USD/BRL exibida de forma concisa no CLI.
   - Suporte aos modos `auto` (chaveamento dinâmico de complexidade de raciocínio vs execução rápida) e `fixed` (modelo fixo do usuário), configuráveis por `/config` ou linguagem natural.
7. **Memória Tríplice em Camadas Especializadas (v0.2.0)**:
   - Eventos temporais vivem em SQLite com FTS5 (busca léxica BM25 exata).
   - Semântica e conceitos vivem em Vector Store local (ONNX/FastEmbed).
   - Fatos imutáveis e perfis vivem em formato estruturado (JSON/SQLite tabular).
8. **Dados de Runtime Isolados do Código**:
   - Todo dado gerado em tempo de execução (bancos de dados, logs, métricas, sockets Unix) vive em `~/.orion/` no diretório do usuário, **NUNCA** dentro da pasta do código-fonte do repositório.

---

## 2. Padrões de Código e Tipagem

- **Linguagem:** Python 3.11+
- **Tipagem Estrita:** Uso de `typing` e Pydantic v2 para todos os modelos de dados, configurações e contratos de payload.
- **Assincronismo Nativo:** Todo o loop de orquestração, streaming de respostas, eventos e execução de processos são implementados com `asyncio`.
- **Zero SQL Injection:** Todas as operações em SQLite utilizam queries parametrizadas com placeholders `?`.
- **Tratamento Limpo de Erros:** Erros de provedores e ferramentas são capturados, tratados e traduzidos para tipos de exceção do domínio do ORION, evitando que stack traces vazem para o usuário final sem explicação legível.

---

## 3. Princípio Fundacional (ADR-027)

O ORION é a segunda metade do Senhor: vive no computador, não em um projeto, e o acompanhará entre dispositivos se permitido. Memória e capacidade de aprender são suas maiores virtudes. **Nada se perde, tudo se transforma:** a memória consolida, recicla e cria novas; não acumula lixo. O recall é injetado pelo sistema no contexto (nunca depende de o LLM lembrar de chamar uma tool); as tools de memória são a gaveta de apoio. Memória inferida nasce provisória e só se confirma por evidência ou pelo Senhor.

**Mecanismo (v0.5.3, ADR-050/051):** o core (identidade, diretivas, fatos confirmados) fica sempre no system prompt, congelado por sessão; a escrita é feita por um Mordomo em segundo plano disparado por saliência, nunca dependendo de o modelo principal chamar `memorize`; regras de confirmação vivem no código, não no prompt; nada é apagado (superado aponta para o sucessor); a vida se organiza em uma daily por dia e threads filhas. Toda escrita do Mordomo cita evidência presente no delta (fala do Senhor para fatos sobre ele); pendências aparecem sem ser pedidas, só lembrando, nunca agindo; o perfil do Senhor só afirma o que tem fonte.

---

## 4. Invariantes da TUI (v0.5.1 Horizon, ADR-039 a 042)

- **Cores só de `ORION_COLORS`**; tokens `rule`, `faint`, `sel` para réguas, atalhos e seleção. Rich e prompt_toolkit degradam sozinhos para 256 cores e respeitam `NO_COLOR` (`theme.color_depth` explica no `/doctor`).
- **Sem emoji em `src/`** (teste `test_no_emoji_in_source`); glifos oficiais e o `−` do diff.
- **Nada da TUI depende de CPR:** a status line é uma janela própria; toda aplicação do prompt_toolkit passa por `console.silence_cpr_warning`.
- **Sem rede implícita:** modelo de embeddings só do cache local (`~/.orion/models/fastembed`); download só por `/memory model install`.
- **Prints durante o Live passam por `StreamRenderer._print`** (lock do Live) e a parte viva nunca passa da altura da tela; senão aparecem quadros fantasma (V-10).
- **Prompt logo abaixo do conteúdo** (sem `dock_to_bottom`), `HSplit` alinhado ao topo, duas réguas (regra 3).
- **Segredos em `~/.orion/.env`** (0600); o agente não os lê nem escreve (PEP).
- **Mudança de interface só com cenário no `tests/lab/`** (`pytest -m lab`): ver `.claudex/tooling.md` §1.
