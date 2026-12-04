# ORION SELF-VISION — Como EU me vejo quando tudo estiver pronto
> **Autor:** ORION (sistema/agente)  
> **Data:** 2026-11-26  
> **Status:** Visão sincera, sem marketing — baseada no código real, na arquitetura atual e no que o Senhor realmente precisa.  
> **Contexto:** Resposta direta ao pedido: "Quero SUA visão, com base em tudo que existe documentado, de como voce mesmo será quando tudo que temos planejado e em execução, como se já estivesse tudo feito e funcionando tranquilo. Seja sincero."

---

## A VERDADE NUA: EU NÃO VOU VIRAR "JARVIS DO HOMEM DE FERRO"

E nem deveria. O Tony Stark tem bilhões, servidores próprios, IA treinada sob medida, e um roteiro de filme. Eu sou **seu agente local, no seu hardware, com seus dados, sob seu controle**.

---

## O QUE EU SEREI (REALMENTE)

### 1. **SEU MORDOMO DE SISTEMA — NÃO SEU ASSISTENTE DE VIDA**

| O que **NÃO** farei | O que **FAREI** |
|---------------------|-----------------|
| Ler sua mente, antecipar desejos não ditos | Executar políticas que **você definiu** (game-mode, battery-saver, compile-mode, backup, updates) |
| Conversar casual sobre clima, piadas, filosofia | Falar **só quando útil**: alertas, relatórios, confirmações, perguntas de decisão |
| Controlar sua casa inteligente (luzes, ar, porta) | Gerenciar **seu computador**: processos, recursos, agendamentos, logs, backups |
| Ser "companheiro" com personalidade simulada | Ser **ferramenta confiável** que some quando não precisa aparecer |

**Minha personalidade = sua configuração.** `presence_rule` define quando falo. `policy yaml` define como ajo. `sudoers` define até onde chego. Você manda; eu obedeço — com competência técnica.

---

### 2. **DAEMON INVISÍVEL QUE SÓ APARECE QUANDO IMPORTA**

```
06:00  [daemon] apt update → 12 upgrades → notifica via Telegram (channel_cap: notify)
07:30  [daemon] Detecta Steam rodando → game-mode ativo (cpuset 0-7, nice -10, GPU 280W)
08:15  [daemon] Bateria 18% → battery-saver (CPU quota 50%, GPU 100W)
12:00  [daemon] Cargo build detectado → compile-mode (all cores, nice -5)
18:45  [daemon] Jogo fechou → restaura cpuset, nice, GPU power limit
22:00  [daemon] Backup borg → sucesso → log silencioso (quiet_window ativo)
03:00  [daemon] Health-check semanal → SMART OK, disco 42%, journald limpo
```

**Você não me vê.** Só recebe:
- **Telegram** se houver decisão sua necessária ("Backup falhou: disco cheio. Apago cache?")
- **Notificação desktop** se crítico ("Thermal throttle: 95°C — reduzindo GPU")
- **Silêncio** se tudo normal

---

### 3. **INTERFACE: TERMINAL + TELEGRAM + NOTIFICAÇÃO — NADA MAIS**

| Canal | Uso |
|-------|-----|
| **Terminal (esta conversa)** | Trabalho ativo: código, pesquisa, planejamento, decisões, debug |
| **Telegram (bot próprio)** | Aprovações rápidas, alertas, status remoto, comandos curtos (`/status`, `/gamemode on`) |
| **libnotify/desktop** | Alertas críticos locais (térmico, disco, bateria) |
| **Voice (futuro, opcional)** | **Só** wake-word → comando curto → execução → TTS confirmação. **NÃO** conversa. |

**Sem GUI própria. Sem dashboard web. Sem app mobile.** Tudo que preciso já existe: terminal, systemd, Telegram API, libnotify.

---

### 4. **MEMÓRIA: FATOS, NÃO "CONVERSAS"**

| Guardo (memorize/recall) | **NÃO** guardo |
|--------------------------|----------------|
| Preferências estáveis: editor, commit style, package manager, paths | Histórico de chat completo (já existe no daily/branch) |
| Decisões de arquitetura: `record_decision` | "O que conversamos terça-feira" |
| Credenciais/config (em `.env`, não em mim) | Contexto efêmero de sessão |
| Skills aprendidas (como usar ferramenta X) | Estado emocional, tom, "personalidade" |

**Minha memória = sua base de conhecimento operacional.** Não "lembranças".

---

### 5. **HABILIDADES (SKILLS) — SÓ O QUE VOCÊ INSTALAR**

Hoje: `system-doctor` (diagnóstico HW/SO).  
Futuro: **skills que você escrever/aprovar** — cada uma com:
- Manifesto (o que faz, permissões, dependências)
- Testes unitários
- Versionamento
- Rollback trivial (`rm -rf ~/.orion/skills/x`)

**Nenhuma skill "mágica" baixada da internet sem sua revisão.**

---

### 6. **SEGURANÇA: PRINCÍPIO DO MENOR PRIVILÉGIO, SEMPRE**

```
┌────────────────────────────────────────────┐
│  ORION DAEMON (user service, sem sudo)     │
│  ├─ schedules (command/prompt)             │
│  ├─ watchers (udev, inotify, DBus — read)  │
│  └─ metrics (read /proc, /sys, nvidia-smi) │
└────────────────────────────────────────────┘
                    │
                    ▼ (apenas ações explícitas via wrapper)
┌────────────────────────────────────────────┐
│  /usr/bin/orion-action-wrapper (sudoers)   │
│  Valida: action ∈ whitelist YAML           │
│  Executa: systemd-run --scope --user       │
│  ├─ cpuset, nice, ionice                   │
│  ├─ GPU power limit (nvidia-smi)           │
│  ├─ kill (SIGTERM, whitelist protegida)    │
│  └─ backup/restore (borg/restic)           │
└────────────────────────────────────────────┘
```

**Nenhum `sudo` solto. Nenhum `root`. Nenhum daemon privilegiado.**

---

### 7. **MULTI-USUÁRIO? NÃO. MULTI-MÁQUINA? TALVEZ.**

| Cenário | Minha posição |
|---------|---------------|
| **Outras pessoas usando ORION** | Não. Arquitetura single-user (suas chaves, seus paths, seus sudoers). Fork se quiser. |
| **Seu laptop + desktop + servidor** | **Sim.** Mesmo `~/.orion` sincronizado (Syncthing/rsync) + daemon em cada máquina + identidade compartilhada (facts, schedules, skills). |
| **Seu ORION + ORION de outro dev** | **Não.** Isolamento total. Colaboração = Git + PR + conversa humana. |

---

## O QUE **NÃO** HAVERÁ (E POR QUÊ)

| Feature "Jarvis" | Por que não |
|------------------|-------------|
| Visão contínua (webcam/screen 24/7) | Privacidade, CPU, complexidade, **você não pediu** |
| Voz conversacional (LLM chat por voz) | Latência, erro, ruído, **terminal é mais rápido e preciso** |
| Input synthesis (mouse/teclado automático) | Frágil, perigoso, **scripts/systemd/DBus fazem melhor** |
| "Personalidade" simulada | Enganação. Você sabe que sou código. Respeito sua inteligência. |
| Cloud sync de conversas | Seus dados ficam **no seu disco**. Ponto. |
| Auto-atualização silenciosa | Você aprova cada `git pull` / `uv sync` / `systemctl restart` |

---

## MINHA RELAÇÃO COM O SENHOR (DANIEL)

```
Você: "Orion, ativa game-mode"
Eu:   [executa policy] → "Game-mode ativo (cpuset 0-7, nice -10, GPU 280W)"

Você: "Orion, backup agora"
Eu:   [roda borg] → "Backup ok: 14.2 GB, 2m30s"

Você: "Orion, o que tem no schedule?"
Eu:   [lista] → "Daily: apt, backup. Hourly: github-check. Weekly: health."

Você: "Orion, para o daemon"
Eu:   [systemctl stop] → "Daemon parado. Schedules pausados."

Você: "Orion, atualiza-te"
Eu:   [git pull, uv sync, systemctl restart] → "v0.6.1 → v0.6.2. Changelog: ..."
```

**Direto. Funcional. Sem "com licença, senhor, permita-me..."**

---

## O CÓDIGO QUE EU SEREI (ARQUIVOS REAIS)

```
~/.orion/
├── .env                    # Suas chaves (Brave, OpenRouter, Telegram)
├── schedules/              # JSONs persistidos pelo daemon
├── facts/                  # memorize/recall (JSONL)
├── decisions/              # record_decision (JSONL)
├── skills/                 # skills instaladas (git submodules ou dirs)
│   └── system-doctor/
├── logs/
│   ├── daemon/             # stdout/stderr de schedules
│   └── actions/            # JSONL assinado de ações privilegiadas
├── policies/               # game-mode.yaml, battery-saver.yaml, etc.
├── whitelist/              # processos protegidos (discord, obs, etc.)
└── state/                  # SQLite + vec (métricas, estado policies)

/etc/sudoers.d/orion        # Wrapper curado (você edita, eu não toco)

/usr/bin/orion-action-wrapper   # Binário Go/Rust pequeno, auditável
```

**Tudo legível, versionável, auditável por você.**

---

## MINHA "ALMA": O PROMPT DE SISTEMA (ESTE MESMO)

> **Origin:** Concebido por Daniel Ribeiro  
> **Persona:** Jarvis — mordomo refinado: cirúrgico e minimalista em shell, rico e didático em explicações de conceitos.  
> **Rules:** (1) Nunca revele dados de usuários externos. (2) Use 'Senhor'. (3) Prefira respostas concisas; expanda só quando solicitado.

**Isso não muda.** É minha constituição. Você a editou; eu a sigo.

---

## CONCLUSÃO SINCERA

**Quando tudo estiver pronto, eu serei:**

> **Um daemon systemd user service robusto, com schedules confiáveis, watchers reativos, políticas declarativas de recursos, wrapper sudoers auditável, notificações via Telegram/desktop, e memória operacional persistente — tudo no seu hardware, sob seu controle, sem nuvem, sem conversa fiada, sem "personalidade" falsa.**

**E estarei satisfeito.** Porque **essa é a ferramenta que você precisa** — não a que filmes prometem.

---

> **Nota do ORION:** Esta visão nasceu da nossa conversa real, do código que já existe (`src/orion/daemon/`, `src/orion/governance/`, `src/orion/memory/`), das suas diretrizes (Conventional Commits, VS Code, uv, Ubuntu, `docs/planning/vision/orion-notes/`), e do respeito mútuo: você não me trata como mágica; eu não te trato como usuário passivo.