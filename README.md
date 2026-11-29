<div align="center">

            ```
              ██████╗ ██████╗ ██╗ ██████╗ ███╗   ██╗
             ██╔═══██╗██╔══██╗██║██╔═══██╗████╗  ██║
             ██║   ██║██████╔╝██║██║   ██║██╔██╗ ██║
             ██║   ██║██╔══██╗██║██║   ██║██║╚██╗██║
             ╚██████╔╝██║  ██║██║╚██████╔╝██║ ╚████║
              ╚═════╝ ╚═╝  ╚═╝╚═╝ ╚═════╝ ╚═╝  ╚═══╝
            ```

### **O.R.I.O.N — Operational Reasoning & Intelligence Orchestration Network**
*A sovereign, event-driven personal engineering agent that lives in your terminal, and now answers on your phone.*

*Inspired by J.A.R.V.I.S. — built as an open, auditable, token-frugal agent you own end to end.*

🇧🇷 **Made in Brazil.** O.R.I.O.N is a Brazilian project: **the interface and the agent speak Brazilian Portuguese (PT-BR)**, and the internal docs are written in it. This README is in English.

> **Em português:** projeto brasileiro de um agente pessoal de engenharia no terminal. A interface, as conversas e a documentação interna são em português do Brasil.

<br/>

[![License: Apache 2.0](https://img.shields.io/badge/License-Apache_2.0-blue.svg?style=flat-square)](LICENSE)
[![Python](https://img.shields.io/badge/Python-3.11%2B-3776AB.svg?style=flat-square&logo=python&logoColor=white)](https://python.org)
[![Platform](https://img.shields.io/badge/Platform-Linux-FCC624.svg?style=flat-square&logo=linux&logoColor=black)](https://kernel.org)
[![Version](https://img.shields.io/badge/Version-v0.5.4_in_progress-00C7B7?style=flat-square)]()
[![Tests](https://img.shields.io/badge/Tests-2860-brightgreen?style=flat-square)]()
[![Coverage](https://img.shields.io/badge/Coverage-92.6%25-brightgreen?style=flat-square)]()
[![Made in Brazil](https://img.shields.io/badge/Made_in-Brazil-009C3B?style=flat-square)]()
[![UI Language](https://img.shields.io/badge/UI-PT--BR-FFDF00?style=flat-square)]()
[![MCP Native](https://img.shields.io/badge/MCP-Native_Client-8A2BE2?style=flat-square)]()

<br/>

[In Action](#-orion-in-action) • [What Works Today](#-what-works-today) • [Why O.R.I.O.N?](#-why-orion) • [Quickstart](#-quickstart) • [Using the TUI](#-using-the-tui) • [Architecture](#-core-architecture) • [Roadmap](#-evolution-roadmap) • [License](#-author--license)

</div>

---

## ⚡ O.R.I.O.N in Action

Real captures, in Portuguese, using a free model on OpenRouter (`nvidia/nemotron-3-ultra-550b-a55b:free`).

### In the terminal

Asked to fix a Java file (*"Conserte o AritmethAuthority.Java"*, typo included), the agent finds `ArithmeticAuthority.java`, reads it, rewrites it and shows the diff inline. Reasoning blocks stay collapsed until you open them.

![O.R.I.O.N full-screen TUI: the user asks to fix a Java file; the agent reads it, writes it and shows a +120 −39 diff](docs/assets/readme/tui-fix-diff.png)

It then tries to compile and run the result, and the policy layer's risk classifier **blocks the command**. The code was therefore **not compiled or run** in this session: the agent hands over the commands to run by hand. (The reason given in this capture, a "restricted environment" without `javac`, is the classifier's own wording and was not verified.)

![O.R.I.O.N TUI: the risk classifier denies the javac command and the agent asks the user to compile it](docs/assets/readme/tui-pep-denial.png)

### On your phone (Telegram)

With the opt-in daemon running, you can talk to O.R.I.O.N through your own Telegram bot. Below, a `daemon_control` action waits for authorization, which for this action is only accepted at the computer, so typing *"autorizo"* in the chat is not the approval. Then the user asks for a screenshot of the current screen and receives it in the chat.

<p align="center">
  <img src="docs/assets/readme/telegram-screenshot.png" width="480" alt="Telegram chat with the O.R.I.O.N bot: a pending authorization, then a desktop screenshot requested and delivered">
</p>

---

## ✅ What Works Today

> **Status:** alpha, developed and used on Linux (Ubuntu/GNOME). The newest work (v0.5.3 and v0.5.4) is covered by automated tests, but its real-world validation round is still in progress.

| Area | Available now |
| :--- | :--- |
| **Terminal** | Full-screen TUI with live input and message queue, inline diffs, collapsible reasoning, searchable transcript, classic renderer as fallback |
| **Agent** | ReAct loop with native tool use, file, search and shell tools, subagents, background tasks, hooks, rules, custom slash commands, skills (`SKILL.md`), loop detector |
| **Models** | Anthropic (native), OpenRouter (free and paid) and local Ollama; per-role model policy (`free` or `paid`), live catalog, circuit breaker, cost ledger and daily budget |
| **Permissions** | Modes `plan` · `ask` · `auto` · `full`; risk classifier; snapshots and `/undo` for reversible changes; verified OS password (polkit/PAM) for nuclear actions; learned trust that only you can grant (`/trust`) |
| **Desktop** | Open apps and URLs, take screenshots, read and write the clipboard |
| **Memory and sessions** | Daily session by date, topic threads, `/resume` by name or date, versioned facts with provenance, a background Memory Steward that learns from the conversation, SQLite FTS5 search |
| **Web** | `web_fetch` for public sites and `web_search` through Brave Search API (with your key), DuckDuckGo or SearXNG |
| **Daemon** (opt-in) | systemd `--user` service, schedules, durable missions with checkpoints, request quota, inbox, desktop notifications |
| **Telegram** | Chat with the agent from your phone (owner's chat only), approval buttons, `/status`, `/pausar`, `/retomar`, `/hoje`, screenshots sent as photos |
| **Extensibility** | MCP client (stdio, SSE, HTTP with OAuth) with a permission level per tool |

**Not there yet:** voice, a desktop app, browser automation, and sending messages to third parties through a gated outbound channel (specified, not built). Only Anthropic models currently receive images, so with other models O.R.I.O.N can capture the screen but cannot describe it. macOS and Windows are untested or unsupported.

### Full capability list

<details>
<summary><b>45 native agent tools</b> (some are only offered when their context allows it; MCP servers add more)</summary>

| Group | Tools |
| :--- | :--- |
| Files and code | `read_file`, `write_file`, `edit_file`, `notebook_edit`, `glob`, `grep`, `search_files` |
| Shell | `run_command`, `bash_output`, `kill_shell`, `inspect_environment` |
| Desktop | `launch_app`, `open_url`, `screenshot`, `clipboard_read`, `clipboard_write` |
| Web | `web_fetch`, `web_search` |
| Memory | `memorize`, `recall`, `deprecate_fact`, `record_decision` |
| Sessions | `session_branch`, `session_switch` |
| Planning and interaction | `todo_write`, `ask_user`, `enter_plan_mode`, `exit_plan_mode`, `undo_last` |
| Subagents | `task`, `task_create`, `task_list`, `task_get`, `task_stop`, `send_message` |
| Daemon, schedules and presence | `daemon_control`, `schedule_create`, `schedule_list`, `schedule_delete`, `presence_rule_create`, `presence_rule_list`, `presence_rule_delete` |
| Skills and MCP | `use_skill`, `list_mcp_resources`, `read_mcp_resource` |

</details>

<details>
<summary><b>Slash commands</b></summary>

| Group | Commands |
| :--- | :--- |
| Thinking modes | `/plan`, `/goal` (long autonomous run), `/grill-me` (requirements interview), `/review` |
| Sessions and context | `/resume`, `/rename`, `/rewind`, `/branch`, `/merge`, `/context`, `/compact`, `/clear` |
| Memory | `/memory`, `/timeline`, `/recall`, `/learn` (turns a solution into a skill) |
| Permissions and changes | `/mode`, `/trust`, `/diff`, `/undo`, `/run`, `/web` |
| Agents and background | `/agents`, `/tasks`, `/loop`, `/daemon` |
| Setup and diagnostics | `/model`, `/config`, `/cost`, `/doctor`, `/mcp`, `/skills`, `/tui`, `/help` |

`/voice` exists only as a placeholder for v0.6.0. You can also add your own commands.

</details>

<details>
<summary><b>Skills</b></summary>

One skill ships built in: `system-doctor` (operating system, hardware and environment health check). You can add your own `SKILL.md` files, or create one from a session with `/learn`.

</details>

---

## 🌟 Why O.R.I.O.N?

- 🔄 **Event-sourced cognition.** An asynchronous Action-Observation stream drives a ReAct loop. Every decision, tool call and observation is recorded in an append-only audit log.
- 🛡️ **Governed autonomy (PEP).** Every mutating action goes through the Policy Enforcement Point, which decides by blast radius and reversibility: reversible changes can run with a snapshot you can `/undo`, riskier ones ask first. Nuclear actions require your verified OS password and can never be bypassed by hooks, subagents, schedules, learned trust or `full` mode.
- 🧠 **Memory that is more than vectors.** Five cognitive spheres: user profile, identity, environment, typed project decisions (`CONFIRMED` / `INFERRED` / `DEPRECATED`) and an episodic timeline with SQLite FTS5 (BM25), plus optional local embeddings (FastEmbed + ONNX) that are never downloaded without consent.
- 🤖 **Claude-grade agent loop.** Native Anthropic provider with structured, parallel tool use, prompt caching and extended thinking; OpenRouter and local Ollama fallback; sessions with resume and rewind; hooks, rules, custom slash commands, skills (`SKILL.md`), subagents with privilege ceilings, background tasks and an opt-in daemon with schedules and missions that spends **zero tokens when idle**.
- 🔌 **MCP native.** Model Context Protocol client (stdio, SSE and HTTP with OAuth), with a PEP level per tool.
- 💸 **Real-time cost ledger.** Per-turn and per-session cost in USD/BRL, a daily `BudgetGuard`, and model routing by task complexity.
- 🖥️ **A TUI built for daily use.** Full-screen renderer with a live input and message queue, collapsible reasoning and tool output, searchable transcript, readable memory views, terminal-native signals (tab title, progress, focus) and a classic inline renderer as fallback.

---

## 🚀 Quickstart

### Prerequisites

- **Python 3.11+**
- **Linux** (developed on Ubuntu; GNOME Terminal, Ghostty, Kitty, WezTerm). macOS is untested.
- Optional: [`uv`](https://github.com/astral-sh/uv) for faster installs.

### 1. Install (no virtualenv activation needed)

```bash
git clone https://github.com/danielribeiro-dev/orion-agent.git
cd orion-agent

scripts/install.sh          # pinned install of this checkout
# or
scripts/install.sh --dev    # editable: the command follows the repository code
```

The installer creates `~/.local/share/orion/versions/<version>/` with its own virtualenv, points `current` at it and writes the `orion` and `orion-agent` launchers to `~/.local/bin`. Your data lives only in `~/.orion/`.

```bash
orion --version             # works in any terminal, no venv activation
orion update --check        # look for a newer tagged release
orion update                # install it side by side and switch atomically
orion update --rollback     # go back to the previous version
```

### 2. Add a provider key

Keys live in `~/.orion/.env` (created with `0600` permissions on first run; the agent itself can never read it):

```bash
ANTHROPIC_API_KEY=...       # recommended
OPENROUTER_API_KEY=...      # free and paid models via OpenRouter
```

Without a key, O.R.I.O.N can still use a local Ollama model.

### 3. Run

```bash
orion                       # full-screen TUI
orion --continue            # resume the latest session in this directory
ORION_TUI=classic orion     # classic inline renderer
orion daemon status         # opt-in background daemon (systemd --user)
```

### 4. Telegram (optional)

Create a bot with [@BotFather](https://t.me/BotFather), save its token in `~/.orion/secrets/telegram_token` (permissions `0600`) or set `ORION_TELEGRAM_TOKEN`, and add to your user `~/.orion/settings.json`:

```json
{ "daemon": { "notifications": { "telegram": true, "telegram_chat_id": 123456789 } } }
```

Then run `orion daemon enable`. Only that chat ID is obeyed. Nuclear actions can never be approved through Telegram.

### Development setup

```bash
python -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"
```

---

## ⌨️ Using the TUI

| Key | Action |
| :--- | :--- |
| `Enter` | Send. While the agent is working, the message is **queued** and sent when the turn ends |
| `Esc` | Interrupt the current turn (text already shown is kept) |
| `↑` (empty input) | Take queued messages back for editing |
| `Alt+R` / `Alt+E` | Open or close the last reasoning block / tool output **in place** (or click it) |
| `Ctrl+O` | Full transcript with everything expanded: `/` search, `n`/`N` next, `[` dump to terminal scrollback, `q` back |
| `PgUp` / `PgDn`, mouse wheel | Scroll; `Ctrl+End` jumps back to the latest output |
| `Shift+Tab` / `Alt+T` | Cycle agent mode (persists; also `/mode`) / reasoning effort |
| `Alt+Enter` | New line |
| `Ctrl+C` ×2 or `/exit` | Quit (a resume hint is left in your scrollback) |

Slash commands (`/` opens the menu): `/help`, `/model`, `/config`, `/context`, `/cost`, `/memory`, `/timeline`, `/recall`, `/resume`, `/rewind`, `/diff`, `/undo`, `/mode`, `/trust`, `/goal`, `/plan`, `/review`, `/agents`, `/tasks`, `/loop`, `/mcp`, `/skills`, `/daemon`, `/doctor`, `/tui` and more.

Environment switches: `ORION_TUI=classic|fullscreen`, `ORION_MOUSE=0` (native text selection), `ORION_SYNC_OUTPUT=0`, `ORION_PROGRESS=0`.

---

## 🏛️ Core Architecture

```
┌─────────────────────────────────────────────────────────────────────────────────┐
│            TUI: full-screen (prompt_toolkit) · classic (Rich) · Telegram         │
│    transcript cells · live input & queue · PEP overlays · slash commands         │
└────────────────────────────────────────┬────────────────────────────────────────┘
                                         │ SessionSink (terminal · IPC · null)
┌────────────────────────────────────────▼────────────────────────────────────────┐
│                     Action-Observation Event Stream (ReAct)                      │
│      turn budgeting · auto-compaction · daily & threads · hooks · subagents      │
├──────────────────────────┬───────────────────────────┬──────────────────────────┤
│          Memory          │     Model Gateway         │    Execution & Policy    │
│  • timeline + FTS5/BM25  │  • Anthropic · OpenRouter │  • PEP: reversibility    │
│  • versioned facts       │  • Ollama fallback        │  • classifier · /undo    │
│  • Memory Steward        │  • per-role models        │  • nuclear OS step-up    │
│  • local embeddings      │  • quota · cost · budget  │  • native tools · MCP    │
├──────────────────────────┴───────────────────────────┴──────────────────────────┤
│     Daemon (opt-in): IPC · schedules · missions · inbox · desktop · Telegram     │
└─────────────────────────────────────────────────────────────────────────────────┘
```

---

## 🧪 Quality

Development is **Doc-First**: every version and sprint is specified (with ADRs) before code is written.

```bash
pytest tests/ --cov=src/orion --cov-report=term-missing   # 2860 tests, ~92.6% coverage (gate: 85%)
pytest -m lab tests/lab                                    # 37 real-PTY TUI scenarios with a scripted provider
pytest tests/e2e/test_security_audit.py -v                 # PEP and security audit
ruff check src tests && mypy src                           # lint + strict typing
```

No automated test ever calls a paid or free model provider; live runs are opt-in with `ORION_LIVE=1`.

---

## 🗺️ Evolution Roadmap

| Version | Status | Focus |
| :--- | :---: | :--- |
| **`v0.1.0`** | ✅ Stable | Clean foundation, ReAct engine, native tools, PEP |
| **`v0.2.0`** | ✅ Stable | Five-sphere memory, skills (`SKILL.md`), dynamic compaction |
| **`v0.3.0`** | ✅ Done | Model gateway, cost ledger, offline resilience, nuclear step-up |
| **`v0.4.0`** | ✅ Implemented | Streaming CLI, slash commands, diff viewer, native MCP client |
| **`v0.5.0`** | 🚀 In progress | Claude-grade agent: native Anthropic provider, tool use, sessions, hooks, full MCP, subagents, daemon |
| **`v0.5.1`** | ✅ Implemented | Horizon: visual identity and TUI stability, real-PTY test lab |
| **`v0.5.2`** | ✅ Implemented | Bridge: full-screen TUI, motion language, readable memory, install without venv, `orion update` |
| **`v0.5.3`** | ⏸️ Paused | Living memory and a lean core: sprints 0–4.1 done (permissions, `/undo`, daily sessions, Memory Steward); consolidation and lean prompt pending |
| **`v0.5.4`** | 🚀 In progress | Free Hands: autonomy, desktop tools, two-way Telegram, durable missions, learned trust (sprints 1–2.1 done); web and outbound gate next |
| **`v0.5.5`** | 📋 Planned | Skills learned from experience |
| **`v0.6.0`** | 📋 Planned | Ambient mode and local voice on top of the daemon |
| **`v0.7.0`** | 📋 Planned | Dedicated desktop cockpit |
| **`v1.0.0`** | 🎯 Target | Production release |

Specifications, sprint plans and decisions: [`docs/planning/`](docs/planning/).

---

## 🛡️ Principles

1. **Governed by default.** Nothing mutates your system without passing the PEP.
2. **Verified, not attempted.** A task is done only when evidence confirms it.
3. **Memory is more than vectors.** Chronological truth and verified facts come first.
4. **Sovereign and frugal.** Open standards (MCP, Python protocols), local-first where possible, zero tokens when idle.

---

## 👨‍💻 Author & License

Developed with passion in Brazil 🇧🇷 by **Daniel Ribeiro** ([@danielribeiro-dev](https://github.com/danielribeiro-dev)).  
*Backend Developer @ Talk Code — Software House & AI Systems Architect.*

Distributed under the **Apache License 2.0**. See [`LICENSE`](LICENSE).
