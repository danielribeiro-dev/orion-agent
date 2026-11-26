# O.R.I.O.N — Master Evolution Roadmap
*(Operational Reasoning & Intelligence Orchestration Network)*

> **Visão Geral:** Este documento estabelece o roadmap estratégico, tecnológico e executivo do **O.R.I.O.N**, desde a fundação inicial do núcleo de orquestração até a consolidação da plataforma de inteligência pessoal de alta autonomia.  
> **Filosofia:** *Estável antes de ambicioso. Seguro antes de autônomo. Documentado antes de codificado.*


> **Princípio fundacional (ADR-027):** o ORION é a segunda metade do Senhor, vive no computador e não em um projeto. Memória e aprendizado são sua maior virtude; nada se perde, tudo se transforma. Proposta de versões em [`vision/living-memory-and-ambient-jarvis.md`](vision/living-memory-and-ambient-jarvis.md) (aguardando decisão do Senhor).

---

## 🧭 1. O Benchmark Estratégico: Superando o Mercado (2026)

O O.R.I.O.N foi projetado desde o dia zero para **superar estruturalmente** os agentes mais avançados do mercado (**Claude Code, Google Antigravity CLI, OpenHands, Aider e Hermes Agent**) nas 5 dimensões do seu próprio nome:

```
┌─────────────────────────────────────────────────────────────────────────────┐
│                       O.R.I.O.N — O PACTO DO ACRÔNIMO                       │
├─────────────────────────────────────────────────────────────────────────────┤
│  O — Operational    │ Operações reais no SO com PEP determinístico (0 a 3) │
│  R — Reasoning      │ ReAct + Action-Observation Event Stream + Self-Healing│
│  I — Intelligence   │ Linha do Tempo Contínua + Memória Tríplice + Custos   │
│  O — Orchestration  │ Orquestrador Mestre + Artefatos + Subagentes + MCP    │
│  N — Network        │ Presença Ambiente Headless + Resiliência Offline      │
└─────────────────────────────────────────────────────────────────────────────┘
```

### Matriz Comparativa de Superioridade

| Dimensão | Claude Code | Antigravity CLI | OpenHands | Aider | **O.R.I.O.N (Nossa Meta)** |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **Arquitetura Central** | Master Loop síncrono | Loop com Subagentes & MCP | Action-Observation Event Stream | Architect / Editor Loop | **Event Stream Assíncrono com Event Sourcing Imutável** |
| **Manipulação de Código** | `str_replace_editor` (Exact match) | `edit_file` cirúrgico + AST | Edições completas / patch | Unified Diff / Whole File | **Exact-Match Anchored Editor + Tree-sitter AST Fallback** |
| **Sistema de Habilidades (Skills)** | Instruções em `CLAUDE.md` / Commands | Padrão `SKILL.md` com Progressive Disclosure | Microagents (`.agents/skills/`) | Instruções no chat | **Universal Agent Skills Standard (`SKILL.md`) com Auto-Destilação (`/learn`)** |
| **Memória & Continuidade** | Auto-compaction pontual; sem histórico entre sessões | Memory MCP (Grafo de Conhecimento) | Histórico de eventos da sessão | Git commit history | **Linha do Tempo Contínua & As 5 Esferas Cognitivas (FTS5 + ONNX + Fatos) + PCU (< 250 tok) + Telegram HITL** |
| **Interface com Usuário** | Terminal CLI puro | Terminal + Artifacts estruturados | Web UI / Browser | Terminal CLI | **TUI Sob Demanda (Rich/Diffs) + Artifacts + Voz Headless (Boot Daemon)** |
| **Governança & Segurança** | Prompts de confirmação manuais | Modos supervisionado / autônomo | Sandbox de contêiner | Nenhuma (executa no host) | **Deterministic PEP (4 Níveis: 0 a 3) + Bubblewrap Sandboxing** |
| **Consciência de Custos** | Contagem bruta de tokens | Auditoria de tokens e cache | Nenhuma integrada | Estimativa no prompt | **Real-Time Cost Ledger (USD & BRL) + Model Gateway com Auto-Routing** |
| **Tolerância Offline** | Falha sem internet | Falha sem internet | Falha sem internet | Suporte parcial a Ollama | **ORION Imortal: Failover < 2s para LLM Local + Reconciliação sem Conflito** |

---

## 🗺️ 2. Mapa Completo de Versões do O.R.I.O.N

```text
v0.1.0  ── Clean Foundation & Core ReAct Engine ────────────────── [VERSÃO CONCLUÍDA: 210 testes passando]
  │        (5 Ferramentas Nativas, Action-Observation, PEP e Artefatos)
v0.2.0  ── Cognitive Continuity: The 5-Sphere Memory, Universal Skills & Compaction [VERSÃO CONCLUÍDA: 412 testes passando]
  │        (As 5 Esferas Cognitivas, PCU Manifest < 250 tok, Environment Guard, Telegram HITL, SKILL.md, Compactor)
v0.3.0  ── Model Gateway, Real-Time Cost Ledger, Offline Resilience & Nuclear Safety [VERSÃO CONCLUÍDA: 838 testes passando]
  │        (Prioridade OpenRouter, Dynamic Auto-Routing, metrics.db, Failover < 2s Qwen Coder 1.5B/3B, Popup do SO)
v0.4.0  ── High-Performance Stream CLI, Slash Commands (/) & Native MCP [IMPLEMENTADA: 1119 testes]
  │        (orion-agent CLI puro, prompt_toolkit + Rich, Banner Mão Cósmica, 23 Slash Commands, MCP)
v0.5.0  ── Claude-Grade Agent: paridade com Claude Code [EM EXECUÇÃO]
  │        (Provider Anthropic nativo, tool_use, contexto/sessões, hooks, MCP completo, subagents, daemon/scheduler)
v0.5.1  ── Horizon: identidade visual e estabilidade da TUI [EM EXECUÇÃO]
  │        (tokens rule/faint/sel, banner lateral, menu, PEP; harness tests/lab e bugs V-05, V-06, V-09 a V-17)
v0.5.2  ── Bridge: tela cheia, movimento do agente e instalação sem venv [IMPLEMENTADA; rodada real pendente]
  │        (fullscreen com input vivo e fila, pensamento recolhível, memória legível, orion update)
v0.5.3  ── Memória Viva e Núcleo Livre [CONGELADA: Sprints 0 a 4.1 implementadas; 5 e 6 depois da v0.5.4] — docs/planning/versions/v0.5.3/
  │        (ADR-046 a 053; governança por reversibilidade, sessões e daily, Mordomo, modelos por função)
v0.5.4  ── Mãos Livres [SPEC, versão de emergência] — docs/planning/versions/v0.5.4/
  │        (ADR-054 a 061; autonomia v3, missões, cota de requisições, Telegram bidirecional, Brave, OutboundGate; Prospector TalkCode fora do repo)
v0.5.5  ── Skills da experiência (antiga v0.5.4)
  │
v0.6.0  ── Ambient Mode & Headless Voice Pipeline
  │        (openWakeWord, Faster-Whisper, Piper TTS sobre o daemon, "Senhor, posso executar...")
v0.7.0  ── Dedicated Desktop App & Sci-Fi Cockpit (eDEX-UI Standalone)
  │        (Figma Design Tokens, Tauri v2 / WebGL, 4 Quadrantes, Árvore Tátil e Mission Control)
v1.0.0  ── Production Release: Autonomous Personal Operating Intelligence
  │        (Blindagem de Segurança Militar, Pacotes Binários e Multiplataforma)
v1.5.0  ── Self-Healing Engine, Bubblewrap Sandboxing & Dynamic Subagents
v0.5.x+ ─ [PROPOSTO, ADR-027] Memória Viva · Diretivas e Skills por Intenção · Interface (F-09+) · Protocolos (= skills dinâmicas)
  │        (detalhes e ordem em vision/living-memory-and-ambient-jarvis.md; aguardando spec de versão)
v1.6.0  ── Code Copilot Mode & Provedores Nativos adicionais [FUTURO]
  │        (provider Anthropic e tool use nativos foram antecipados para a v0.5.0 pelo ADR-020)
v2.0.0  ── Ghost Input (/dev/uinput), Chrome CDP Automation & Zero-Knowledge Vault
v2.5.0  ── Spatial Interaction & Hands-Free Burst Vision (Ray Casting & AT-SPI2)
v3.0.0  ── Full Ambient Symbiosis & Multi-Device Distributed Coordination
```

---

## 📋 3. Detalhamento das Versões Iniciais Especificadas

### 🚀 v0.1.0 — Clean Foundation & Core ReAct Engine
* **Status:** ✅ VERSÃO ESTÁVEL — Todas as 4 Sprints Concluídas (210 testes unitários passando)  
* **Foco:** Base de código limpa em Python 3.11+, tipagem Pydantic v2, loop assíncrono ReAct baseado em **Action-Observation Event Stream**, delimitação estrita de prompts, 5 Ferramentas Primitivas Nativas de SO (`run_command`, `read_file`, `write_file`, `edit_file`, `search_files`), governança determinística (PEP) e subsistema inicial de Artefatos.
* **Documentação:** [`docs/planning/versions/v0.1.0/VERSION.md`](versions/v0.1.0/VERSION.md)

### 🧠 v0.2.0 — Cognitive Continuity: The 5-Sphere Memory, Universal Skills Standard & Dynamic Compaction
* **Status:** ✅ VERSÃO ESTÁVEL — Todas as 4 Sprints Concluídas (412 testes unitários passando)  
* **Foco:** Arquitetura das 5 Esferas Cognitivas (`user_profile` com tratamento "Senhor" e matriz de maestria técnica, `system_identity` com Origem Imutável Daniel Ribeiro e Persona Modular Jarvis, `system_environment` com telemetria passiva e Headroom Guard, `project_decisions` com blindagem anti-envenenamento `CONFIRMED`/`DEPRECATED` e `timeline_episodic`), Progressive Cognitive Unpacking com Cognitive Manifest ($< 250$ tokens), conector out-of-band Telegram HITL para autorização remota de PEP, Padrão Universal `Agent Skills` (`SKILL.md`) com Progressive Disclosure em 3 fases e Dynamic Context Compactor (auto-compaction a 80% e comando `/compact`).
* **Documentação:** [`docs/planning/versions/v0.2.0/VERSION.md`](versions/v0.2.0/VERSION.md)

### ⚡ v0.3.0 — Model Gateway, Real-Time Cost Ledger, Offline Resilience & Nuclear Safety
* **Status:** ✅ VERSÃO ESTÁVEL — Todas as 4 Sprints Concluídas (838 testes unitários passando)  
* **Foco:** Abstração agnóstica de modelos com provedor prioritário OpenRouter, Dynamic Auto-Routing por complexidade de turno (Fast/Lite, Balanced, Heavy Frontier), Livro-Razão de Custos em tempo real em SQLite WAL (`~/.orion/metrics.db`) com cálculo USD/BRL e teto orçamentário diário, **ORION Imortal** (failover offline $< 2$s para `qwen2.5-coder:1.5b/3b` local no Ollama), e **Autonomia Adaptativa com Nuclear Step-Up Auth** (cache de comandos conhecidos no PEP + popup obrigatório de senha do SO para ações destrutivas).
* **Documentação:** [`docs/planning/versions/v0.3.0/VERSION.md`](versions/v0.3.0/VERSION.md)

### 🖥️ v0.4.0 — High-Performance Stream CLI, Slash Commands & Native MCP
* **Status:** ✅ IMPLEMENTADA (5 sprints; 1119 testes, 93,70% de cobertura). Tags e merge pendentes; turno com provedor real ainda não validado  
* **Foco:** Ponto de entrada oficial `orion-agent` (CLI de terminal de altíssima performance, com rolagem nativa e sem flickering), Design System Cósmico Glacial, banimento total de emojis com geometria monospace precisa, `prompt_toolkit` (prompt dinâmico minimalista `❯ `, autocomplete flutuante `/` com busca difusa e expansão `@` com `.gitignore`), `Rich.Live` (streaming token a token, diffs cirúrgicos syntax-highlighted e banner adaptativo da Mão Cósmica com Buraco Negro), Catálogo Oficial dos 23 Slash Commands e Cliente nativo MCP (stdio e SSE).
* **Documentação:** [`docs/planning/versions/v0.4.0/VERSION.md`](versions/v0.4.0/VERSION.md)

### 🤖 v0.5.0 — Claude-Grade Agent
* **Status:** 🚀 EM EXECUÇÃO — Sprint 0 concluída
* **Foco:** Rodar Claude (API key Anthropic) como cérebro do ORION com paridade ao Claude Code: provider nativo com caching e thinking, `tool_use` estruturado e paralelo, auto-compactação, sessões com resume/rewind, memória e skills ligadas, ferramentas de paridade, hooks e regras, MCP completo, subagents, daemon com scheduler e jobs em segundo plano (zero token em idle). Dogfooding a partir da Sprint 4.
* **Documentação:** [`docs/planning/versions/v0.5.0/VERSION.md`](versions/v0.5.0/VERSION.md)

### 🌌 v0.5.1 — Horizon (TUI)
* **Status:** 🔄 Sprints 1 e 2 implementadas (11/11/2026); falta a rodada com modelo real
* **Foco:** Identidade visual Horizon e eliminação dos bugs de TUI que só aparecem em movimento, no mesmo pacote. Sprint 1: harness `tests/lab/` e correções de comportamento; Sprint 2: visual.
* **Documentação:** [`docs/planning/versions/v0.5.1/VERSION.md`](versions/v0.5.1/VERSION.md)

### 🛰️ v0.5.2 — Bridge (TUI em tela cheia)
* **Status:** 🔄 Sprints 0 a 4 implementadas (16/11/2026); falta a rodada com modelo real
* **Foco:** Renderizador em tela cheia como padrão (input sempre vivo, fila, rolagem, reflow), linguagem de movimento (pensamento e ferramentas), memória legível e instalação fora da venv com `orion update`/`--rollback`.
* **Documentação:** [`docs/planning/versions/v0.5.2/VERSION.md`](versions/v0.5.2/VERSION.md)

### 🎙️ v0.6.0 — Ambient Mode & Headless Voice Pipeline
* **Status:** 📋 Planejado
* **Foco:** Wake word, STT/TTS e Tone-Mirroring sobre o daemon criado na v0.5.0.

### 🌌 v0.7.0 — Dedicated Desktop App & Sci-Fi Cockpit (eDEX-UI Standalone)
* **Status:** 📋 Planejado (Versão Gráfica Dedicada)  
* **Foco:** Centro de comando sci-fi imersivo executado como app de desktop independente (Tauri v2 + WebGL/Canvas), alimentado por Design Tokens do Figma, sequência cinematográfica de boot, cockpit de 4 quadrantes, tacômetros de hardware e telemetria gráfica em tempo real.
* **Documentação:** [`docs/design/TUI_DESIGN_SYSTEM.md`](../design/TUI_DESIGN_SYSTEM.md)

### 🧊 v1.6.0 — Code Copilot Mode
* **Status:** 🧊 FUTURO — O provider Anthropic nativo, `tool_use`, caching e thinking foram antecipados para a v0.5.0 (ADR-020). Permanecem aqui o modo copiloto de código e provedores nativos adicionais, sujeitos aos gates de prontidão restantes.
* **Documentação:** [`docs/planning/versions/v1.6.0/VERSION.md`](versions/v1.6.0/VERSION.md)

---

## 👥 4. Guia para Desenvolvedores e Contribuidores

1. **Entenda onde estamos:** Consulte o status da versão ativa em [`docs/planning/versions/`](versions/) e o backlog em `.claudex/progress.md`.
2. **Respeite o fluxo de Sprints:** Cada versão é dividida em sprints atômicas em `docs/planning/versions/<versao>/sprints/`. Cada sprint tem seu escopo estrito, contratos de código e critérios de aceite (Definition of Done).
3. **Padrão Doc-First:** Nenhuma linha de código em `src/` é escrita sem antes atualizar ou criar a especificação correspondente.
4. **Zero Código não Testado:** Qualquer alteração no Core ou Runtime deve ser acompanhada de testes automatizados com meta global de cobertura $\ge 85\%$.
