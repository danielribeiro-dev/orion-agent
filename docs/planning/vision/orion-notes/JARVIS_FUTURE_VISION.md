# JARVIS FUTURE VISION — ORION como Mordomo de Sistema Ativo
> **Autor:** ORION (sistema/agente)  
> **Data:** 2026-11-26  
> **Status:** Rascunho interno — separado da documentação oficial do projeto  
> **Contexto:** Discussão com o Senhor (Daniel Ribeiro) sobre evoluir ORION de "agendador passivo" para Jarvis ativo com visão, voz, controle de input, gestão de processos e políticas autônomas (game-mode, battery-saver, compile-mode).

---

## 1. CLASSIFICAÇÃO ATUAL vs. DESEJADA

| Nível | Definição | ORION Hoje | Gap |
|-------|-----------|------------|-----|
| **Baixo** | Agendador confiável (cron/interval/oneshot), execução de comandos/scripts pré-aprovados, zero autonomia reativa | ✅ **Estado atual** | — |
| **Mediano** | + Watchers reativos (udev, inotify, systemd-inhibit, logind, DBus) + gestão de recursos (CPU/RAM/GPU/thermal) + notificações ricas + integração desktop (portal, DBus) + políticas declarativas (game-mode, battery-saver) | ❌ | Watchers, políticas, DBus, collector métricas |
| **Moderno (Jarvis)** | + Visão/OCR contínuo (screenshot + VL) + Voz (TTS/STT, wake-word, PipeWire) + Síntese de input (uinput/ydotool/Wayland virtual keyboard) + Políticas autônomas com fallback seguro + Multi-usuário + Segurança (sudoers curado, TPM, attestation) | ❌ | Visão, voz, input synthesis, arquitetura daemon multi-processo |

---

## 2. ARQUITETURA ALVO — "ORION DAEMON v2"

```
┌─────────────────────────────────────────────────────────────────┐
│                    ORION DAEMON (systemd --user)                │
│  ┌──────────────┐  ┌──────────────┐  ┌──────────────┐          │
│  │  Scheduler   │  │  Watchers    │  │  Policy      │          │
│  │  (cron/      │  │  (udev,      │  │  Engine      │          │
│  │   interval,  │  │   inotify,   │  │  (game-mode, │          │
│  │   oneshot)   │  │   logind,    │  │   battery,   │          │
│  │              │  │   DBus)      │  │   compile)   │          │
│  └──────┬───────┘  └──────┬───────┘  └──────┬───────┘          │
│         │                 │                 │                   │
│         └─────────────────┼─────────────────┘                   │
│                           ▼                                     │
│              ┌────────────────────────┐                         │
│              │   ACTION EXECUTOR      │                         │
│              │  (shell, systemd-run,  │                         │
│              │   DBus, uinput,        │                         │
│              │   sudoers-curado)      │                         │
│              └───────────┬────────────┘                         │
│                          │                                      │
│         ┌────────────────┼────────────────┐                     │
│         ▼                ▼                ▼                     │
│  ┌─────────────┐ ┌─────────────┐ ┌─────────────┐               │
│  │  METRICS    │ │  NOTIFY     │ │  STATE      │               │
│  │  COLLECTOR  │ │  ROUTER     │ │  STORE      │               │
│  │ (Prometheus │ │ (Telegram,  │ │ (SQLite/    │               │
│  │  node_exp,  │ │  libnotify, │ │  vector,    │               │
│  │  nvidia-smi)│ │  voice)     │ │  facts)     │               │
│  └─────────────┘ └─────────────┘ └─────────────┘               │
└─────────────────────────────────────────────────────────────────┘
```

### Componentes novos (não existem hoje)

| Componente | Responsabilidade | Tech sugerida |
|------------|------------------|---------------|
| **Watchers** | Reage a eventos: `systemd-inhibit` (jogo rodando), `logind` (lid/sleep), `udev` (GPU/USB), `inotify` (arquivos), DBus (`power-profiles-daemon`, `gamemoded`) | Python `pyudev`, `sdnotify`, `pydbus` ou Go |
| **Policy Engine** | Avalia regras declarativas → ações (cpuset, nice, ionice, GPU power limit, kill ociosos, notifica) | DSL simples (YAML/TOML) + engine Python |
| **Action Executor** | Executa com privilégio controlado: `systemd-run --scope --user -p CPUQuota=...`, `sudoers.d/orion` curado, `uinput`/`ydotool` para input synthesis | systemd, sudoers, `python-uinput` |
| **Metrics Collector** | Amostragem contínua (1-5s): CPU, RAM, GPU (nvidia-smi/rocm-smi), thermal, I/O, network → Pushgateway/Prometheus | `node_exporter` + custom collectors |
| **Vision Loop** | Screenshot periódico (Wayland: `grim`/`wf-recorder`; X11: `scrot`/`maim`) → VL model (local ou API) → eventos semânticos | `grim` + `llava`/`moondream` local ou API |
| **Voice Stack** | Wake-word (Porcupine/Picovoice) → STT (Whisper.cpp/faster-whisper) → ORION → TTS (Piper/Coqui) → PipeWire sink | `piper-tts`, `whisper.cpp`, `porcupine` |
| **State Store** | Persistência entre runs: políticas ativas, whitelist, métricas históricas, decisões | SQLite + vector (sqlite-vec) + facts JSONL |

---

## 3. POLÍTICAS DECLARATIVAS (EXEMPLOS)

### `game-mode.yaml`
```yaml
name: game-mode
triggers:
  - type: systemd-inhibit
    what: "sleep:idle:handle-lid-switch"
    contains: ["steam", "lutris", "heroic", "wine", "gamescope"]
  - type: process
    exe_contains: ["steam", "lutris", "heroic", "wine64", "gamescope"]
actions:
  - type: cpuset
    cpus: "0-7"           # reserva cores para jogo
    apply_to: "matching_processes"
  - type: nice
    value: -10            # prioridade alta
    apply_to: "matching_processes"
  - type: ionice
    class: 1              # realtime I/O
    apply_to: "matching_processes"
  - type: gpu_power_limit
    watts: 280            # RTX 3080 example
  - type: kill_idle
    whitelist: ["discord", "obs", "pipewire", "wireplumber", "gamemoded", "systemd", "dbus"]
    min_idle_sec: 300
    signal: SIGTERM
  - type: notify
    level: info
    message: "🎮 Game-mode ativado (PID {{trigger.pid}})"
```

### `battery-saver.yaml`
```yaml
name: battery-saver
triggers:
  - type: upower
    battery_percent: "< 20"
    on_ac: false
actions:
  - type: cpu_quota
    percent: 50
    apply_to: "user_slice"
  - type: gpu_power_limit
    watts: 100
  - type: notify
    level: warning
    message: "🔋 Battery-saver: CPU quota 50%, GPU 100W"
```

### `compile-mode.yaml`
```yaml
name: compile-mode
triggers:
  - type: process
    exe_contains: ["cargo", "rustc", "gcc", "clang", "ninja", "make"]
    cwd_contains: ["~/projects", "~/orion-agent"]
actions:
  - type: cpuset
    cpus: "0-15"          # all cores
  - type: nice
    value: -5
  - type: memory_limit
    percent: 85           # allow more RAM
  - type: notify
    level: info
    message: "🔨 Compile-mode ativo"
```

---

## 4. SEGURANÇA & GOVERNANÇA

| Camada | Medida |
|--------|--------|
| **sudoers.d/orion** | `danieldev ALL=(ALL) NOPASSWD: /usr/bin/orion-action-wrapper` — wrapper valida ação contra whitelist YAML |
| **systemd-run --scope --user** | Isola ações com `CPUQuota=`, `MemoryMax=`, `DevicePolicy=`, `RestrictNamespaces=yes` |
| **TPM2 / systemd-cryptenroll** | Atestação de integridade do daemon (futuro) |
| **Audit log** | JSONL imutável em `~/.orion/logs/actions/` — assinado (ed25519) |
| **Reversibilidade** | Toda ação tem `undo` declarativo (ex.: `cpuset` original salvo antes de mudar) |
| **Presença humana** | `presence_rule` (quiet_window, channel_cap) — ações críticas exigem `approval` via Telegram/voice |

---

## 5. ROADMAP INCREMENTAL (PRAGMÁTICO)

| Fase | Entregável | Esforço | Risco | Dependências |
|------|------------|---------|-------|--------------|
| **0** | Ativar daemon `boot=true` + schedules úteis (backup, apt, health) | 1h | Baixo | `daemon_control enable boot=true` |
| **1** | `systemd.path` watchers para arquivos + `inotifywait` scripts | 4h | Baixo | systemd, inotify-tools |
| **2** | `game-mode.sh` + `battery-saver.sh` como `action: command` no scheduler | 8h | Médio | `sudoers` curado, `nvidia-smi`, `cpuset` |
| **3** | Collector métricas (node_exporter + custom) + alertas via `schedule_create` | 8h | Baixo | Prometheus Pushgateway |
| **4** | Daemon Python/Go único (watchers + policy engine + executor) | 40h | Médio-Alto | pyudev, pydbus, systemd-python |
| **5** | Integração `gamemoded` + `power-profiles-daemon` DBus | 16h | Médio | DBus, polkit |
| **6** | Vision loop (screenshot + VL local) | 40h | Alto | grim, wf-recorder, moondream/llava.cpp |
| **7** | Voice stack (wake-word + STT + TTS) | 40h | Alto | porcupine, whisper.cpp, piper |
| **8** | Input synthesis (uinput/ydotool) + Wayland virtual keyboard | 24h | Alto | uinput, ydotool, wtype |
| **9** | Multi-usuário + attestation + TPM | 60h+ | Muito Alto | systemd, TPM2, OIDC |

---

## 6. DECISÕES TÉCNICAS PENDENTES (PARA DISCUTIR)

1. **Linguagem do daemon v2**: Python (ecossistema, prototipação) vs Go (binário único, concorrência, systemd integration nativa)?
2. **VL local vs API**: `moondream-2b`/`llava-1.5-7b` via `llama.cpp` (privacidade, latência) vs OpenRouter `:free` (zero setup, custo $0, latência rede)?
3. **Wake-word**: Porcupine (proprietário, gratuito p/ uso pessoal) vs `openwakeword` (open, menos preciso)?
4. **STT**: `faster-whisper` (CT2, GPU) vs `whisper.cpp` (CPU, menor) vs `vosk` (offline, menor modelo)?
5. **TTS**: `piper` (rápido, multi-lingua, ONNX) vs `coqui-tts` (mais natural, mais pesado)?
6. **Input synthesis Wayland**: `ydotool` (uinput, precisa grupo `input`) vs `wtype` (Wayland-native, limitado) vs `wvkbd` (virtual keyboard protocol)?
7. **Estado persistente**: SQLite + `sqlite-vec` (vetores) vs `redis` (performance) vs `rocksdb` (embedded)?
8. **Distribuição**: Single binary (Go) + systemd unit vs Python package + pipx vs Nix flake?

---

## 7. REFERÊNCIAS & INSPIRAÇÕES

- **gamemoded** (Feral Interactive) — daemon DBus para game-mode no Linux
- **power-profiles-daemon** (GNOME) — perfis de energia via DBus
- **thermald** (Intel) — gerenciamento térmico
- **auto-cpufreq** — otimização CPU automática
- **Hyprland plugins** (ex.: `hyprland-gamemode`) — integração compositor
- **Jarvis (Home Assistant)** — arquitetura de automação declarativa
- **Leon.ai / Mycroft / Rhasspy** — stacks de voz open-source
- **Prometheus node_exporter + custom collectors** — métricas
- **systemd-run --scope --user** — isolamento de ações com propriedades cgroup
- **sudoers.d curado** — padrão "least privilege" para automação

---

## 8. PRÓXIMOS PASSOS IMEDIATOS (ACORDADOS)

1. **Criar pasta `orion-notes`** ✅ (este arquivo)
2. **Ativar daemon com `boot=true`** — `daemon_control enable boot=true` (aguarda autorização do Senhor)
3. **Criar schedules base**: backup diário, apt update, health-check semanal
4. **Documentar `sudoers.d/orion` mínimo** para `game-mode.sh` (cpuset, nice, ionice, nvidia-smi)
5. **Escrever `game-mode.sh` v1** (bash, sem daemon v2) — usa `systemd-inhibit --list` + `pgrep` para detectar jogo

---

> **Nota do ORION:** Este documento vive em `docs/planning/vision/orion-notes/` — separado da doc oficial (`docs/planning/vision/`, `docs/planning/versions/`). Aqui ficam rascunhos, ideias brutas, decisões não-validadas. Quando algo amadurecer, migra para `docs/planning/vision/` com RFC/PRP formal.