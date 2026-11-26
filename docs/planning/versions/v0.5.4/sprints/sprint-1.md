# Sprint — v0.5.4 Sprint 1: Destravar a autonomia

> **Status:** 📋 Aguardando o comando de início · **ADR:** 054 · **CA:** CA-01 a CA-07, CA-24 · **Validação:** rodada real 2 (`../../v0.5.3/rodada-real-2.md`)

## Objetivo
O modo `auto` passa a agir de verdade, o modelo sabe onde está e ganha mãos no desktop. Nada de missão ou Telegram ainda.

## Escopo

1. **Contexto de ambiente** (`core/engine.py::compose_system`):
   - Bloco `<ambiente>` curto (<= 120 tokens): cwd, HOME, SO e versão, data e hora local com fuso, modo atual, sessão gráfica (X11/Wayland, `DISPLAY` presente), tools de desktop disponíveis.
   - Montado fora do `orion.core` (porta `EnvironmentPort`) e congelado por sessão, exceto data/hora e modo, que vão no fim para não quebrar o cache de prompt.
   - `glob`, `grep` e `search_files` sem caminho começam no HOME, com poda de `node_modules`, `.git`, `.cache`, `.local/share/Trash` e teto de arquivos visitados.

2. **Falha do classificador decidida pelo modo** (`governance/pep.py`, ADR-054):
   - `ask`: pergunta (como hoje).
   - `auto`: estágio 2 sem resposta + ação **reversível** (snapshot do ADR-047 possível) → executa, grava snapshot e registra `decision_source=fallback:reversible`. Irreversível → pendência na Inbox (interativo: pergunta).
   - `full`: executa tudo que não é PRESENÇA/NUCLEAR/blocklist.
   - `plan`: nada muda.
   - **Estágio 1 ampliado** (`bands.py`): `xdg-open`, `gtk-launch`, `gnome-screenshot`, `wl-copy`/`wl-paste`/`xclip`, `notify-send` → LIVRE; `mkdir`, `cp`, `mv`, `touch`, `ln -s` com destino dentro do HOME (fora do estado protegido) → CLASSIFICADA reversível com decisão local; scripts do Senhor em `~/bin`, `~/.local/bin` e `~/scripts` → CLASSIFICADA; `flatpak --user update`, `pipx upgrade` → CLASSIFICADA reversível-por-versão (vale como reversível).

3. **Modo** (`tui/commands/mode.py`, novo; `tui/session.py`; `tui/completer.py`):
   - `/mode [plan|ask|auto|full]` sem argumento mostra o atual.
   - Shift+Tab e `/mode` gravam em `~/.orion/settings.json` (`governance.mode`) via o caminho do Senhor, não via tool.
   - `/goal` mantém `full` se for o modo atual; só sobe `ask`/`plan` para `auto`.

4. **Tools de desktop** (`runtime/tools/desktop.py`, novo, registro em `runtime/local_provider.py`):
   | Tool | Faixa | Detalhe |
   | :--- | :--- | :--- |
   | `launch_app(name|desktop_id, args?)` | LIVRE para `.desktop` instalado; CLASSIFICADA para binário solto | `setsid`, stdout/stderr para `~/.orion/logs/apps/`, devolve PID em < 2 s, sem timeout |
   | `open_url(url)` | LIVRE (http/https/file no HOME); passa pela blocklist da web (ADR-049) | `xdg-open` desanexado |
   | `screenshot(region?)` | LIVRE; a imagem vai só ao modelo da sessão | Portal `org.freedesktop.portal.Screenshot`, reserva `gnome-screenshot`; PNG em `~/.orion/cache/screens/` (7 dias); lido como imagem se o modelo tem visão, senão diz que não tem |
   | `clipboard_read` / `clipboard_write` | read LIVRE com aviso de segredo (redação de padrões de chave); write CLASSIFICADA | `wl-copy`/`xclip` |
   - `run_command`: descrição sem "Requires user approval" ("Roda um comando de shell; o PEP decide pela faixa"); comando que abre janela gráfica conhecida (`code`, `nautilus`, `firefox`, `brave-browser`...) é recusado com dica para `launch_app`.

5. **Engine** (`core/engine.py`):
   - `max_turns` por origem: interativo 40, `loop`/`cron` 60, missão 150 (configurável em `agent.max_turns`).
   - Detector de laço: hash de (tool, argumentos canônicos). 3 repetições → mensagem de sistema "replaneje"; mais 2 → para com relatório. Ignora tools de leitura de estado que mudam sozinho (`bash_output`, `task_get`).
   - Checkpoint de turno (lista de passos e último resultado) exposto para a missão da Sprint 2.

6. **`web_search`** (`runtime/search/providers.py`): Brave Search API com `BRAVE_API_KEY` de `~/.orion/.env`; contagem mensal em `~/.orion/` (teto padrão 900); sem chave, sem crédito ou 402/429 → `ddgs` (dependência opcional declarada) → SearXNG se configurado. A resposta diz o provedor usado.

7. **Testes isolados** (`tests/conftest.py`): fixture autouse que aponta `HOME` e `XDG_*` para `tmp_path`; guarda que falha a suíte se o `mtime` de `~/.orion/audit.log` real mudar (CA-06).

8. **`CLAUDE.md`:** nada muda nesta sprint (a linha "Segurança" já cobre).

## Fora do escopo
Missões, Telegram de entrada, cota de requisições, navegador (Sprints 2 e 3).

## Validação
- `ruff check src tests && mypy src`; `pytest tests/ --cov=src/orion` (>= 85%); `pytest tests/e2e/test_security_audit.py`.
- Lab novos: "acha notas-reuniao.md sem caminho", "abre a calculadora", "printa a tela" (provider roteirizado).
- Manual no GNOME: `launch_app`, `screenshot` pelo portal.
- **Rodada real 2** (`ORION_LIVE=1`) com o roteiro da v0.5.3 mais três passos: busca sem caminho, abrir app, screenshot. Meta: decisões tomadas pelo classificador/fallback > pedidas ao Senhor no `audit.log`.
