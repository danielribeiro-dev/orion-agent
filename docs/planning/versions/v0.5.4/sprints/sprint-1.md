# Sprint — v0.5.4 Sprint 1: Destravar a autonomia

> **Status:** ✅ Implementada em 26/11/2026 (rodada real 2 e manual no GNOME pendentes) · **ADR:** 054 · **CA:** CA-01 a CA-07, CA-24 · **Validação:** rodada real 2 (`../../v0.5.3/rodada-real-2.md`)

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

## Registro de execução (26/11/2026)
Branch `feat/v0.5.4-maos-livres` criada de `feat/v0.5.3-memoria-viva`. Nenhuma chamada paga ou free: tudo com provider roteirizado e HTTP falso.

- **1. Contexto de ambiente:** porta `EnvironmentPort` em `core/engine.py`; implementação `runtime/session_env.py::SessionEnvironment` (cwd, HOME, SO por `/etc/os-release` + kernel, sessão gráfica, tools de desktop registradas). O bloco `<ambiente>` é uma camada congelada por sessão depois do `CLAUDE.md`; `<agora>` (data, hora, fuso, dia da semana, modo) é a última linha antes do `SYSTEM_END`. ~80 palavras no total. `glob`, `grep` e `search_files` sem `path` começam no HOME com caminhada podada (`runtime/tools/walk.py`: `node_modules`, `.git`, `.cache`, `.venv`, `site-packages`, `~/.local/share/Trash`, `~/snap`, `~/.orion`, pastas ocultas por padrão; teto de 20 mil arquivos visitados com aviso). Com `path` explícito, a semântica antiga não muda. O `ripgrep` ganha `--glob !**/<poda>/**` e `--max-filesize 2M` quando parte do HOME.
- **2. Falha do classificador por modo:** `ClassifierVerdict.failed` (sem modelo, exceção, saída ilegível). Em `auto`, falha + `is_reversible` (Livre, estágio 1, volta por versão, ou ops com plano de snapshot) executa com `decision_source=fallback:reversible[+snapshot:<id>]`; irreversível pergunta (interativo) ou vira pendência na Inbox (sem humano). `sudo`, envio para fora e alvos não resolvidos nunca são reversíveis. Estágio 1: `xdg-open`/`gio open`/`gtk-launch`/`gnome-screenshot`/`wl-copy`/`wl-paste`/`xclip`/`xsel`/`notify-send` Livres (URL no `xdg-open` segue a regra de exfiltração da web; `gnome-screenshot -f` segue a zona do destino); scripts em `~/bin`, `~/.local/bin`, `~/scripts` com regra `user_script`; `flatpak --user update` e `pipx upgrade[-all]` reversíveis por versão.
- **3. Modo:** `/mode [plan|ask|auto|full]` (`tui/commands/mode.py`), `AgentSession.persist_mode` usado por `/mode` e Shift+Tab; `/goal` só sobe `plan`/`ask` para `auto` e não grava. Tools (`enter_plan_mode`) e `/goal` usam `set_mode` (só a sessão).
- **4. Tools de desktop** (`runtime/tools/desktop.py`, `governance/desktop_entries.py`): `launch_app` (Exec da entrada `.desktop` ou binário do PATH, `Popen` em sessão nova, log em `~/.orion/logs/apps/`, PID em ~0,4 s, colhido por thread sem timeout), `open_url` (política da web; `file://` só no espaço do Senhor), `screenshot` (portal por Gio no Python do sistema, reserva `gnome-screenshot`; PNG em `~/.orion/cache/screens/` com poda de 7 dias; imagem anexada só se o modelo tem visão), `clipboard_read` (redige chaves e `senha=`) e `clipboard_write`. `run_command` sem "Requires user approval" e recusa app gráfico conhecido em primeiro plano com dica para `launch_app`.
- **5. Engine:** `max_turns_for(origin)` (usuário/daemon/subagent 40, loop/cron 60, missão 150; `agents.max_turns` sobrescreve). Detector de laço por `call_signature` (sha256 de tool + JSON canônico): 3ª repetição recebe aviso de replanejar dentro do `tool_result`; 5ª encerra o `run` com relatório do assistente. `bash_output`, `task_get`, `task_list` e `todo_write` isentos. `TurnCheckpoint` (passos, último resultado, chamadas, `stopped`) exposto em `engine.checkpoint` e `on_checkpoint`.
- **6. `web_search`:** `MonthlyCounter` em `~/.orion/search_usage.json` (0600, mês UTC, conta toda requisição enviada), teto `settings.web.brave_monthly_cap` (900); acima do teto ou com 402 cai no `ddgs`; a resposta já dizia o provedor.
- **7. Testes isolados:** fixture autouse com `HOME` e `XDG_{CONFIG,DATA,CACHE,STATE}_HOME` em temporário, sem `DISPLAY`/`WAYLAND_DISPLAY`; `pytest_sessionfinish` reprova a suíte se o `mtime` do `~/.orion/audit.log` real mudar.

### Desvios e decisões tomadas na execução
1. **`full` e Presença (emenda o item 4 do ADR-046).** O ADR-046 dizia "Presença vira Classificada" em `full`; o ADR-054 diz que `full` executa tudo menos Presença, Nuclear e blocklist. Segui o ADR-054: em `full`, Presença passa por grant do plano, pergunta ao Senhor ou vira pendência. O teste `test_sensitive_write_escalates_even_inside_scope` foi atualizado.
2. **Modo gravado em `mode`, não em `governance.mode`:** o `settings.json` já tinha a chave `mode` (carregada por `_load_settings`, gravada pelo `/config`). Uma segunda chave criaria duas verdades.
3. **`mkdir`/`cp`/`mv`/`touch`/`ln` no HOME já eram Livres** (o escopo é o espaço do usuário desde o ADR-046); só a sobrescrita vira Classificada com estágio 1. Nada mudou ali; os testes do CA-02 confirmam.
4. **Pastas de apps viraram sensíveis:** `launch_app` de entrada instalada é Livre, então gravar em `~/.local/share/applications` ou `~/.local/share/flatpak/exports` passou a ser Presença (senão o agente gravaria um `.desktop` com `Exec` arbitrário e o lançaria como Livre).
5. **Busca sem caminho em subagent confinado** conta como leitura do HOME (fora do escopo isolado), para o HOME padrão não abrir uma fuga.
6. **Defaults de caminho na importação:** `audit.py`, `trust_ledger.py`, `timeline.py`, `vector_store.py`, `skills/loader.py` e `core/identity.py` calculavam `Path.home()` ao importar; com isso, a guarda do CA-06 pegou a suíte escrevendo no `audit.log` real na primeira rodada. Agora são lidos na hora.
7. **Módulo novo `runtime/session_env.py`** (não `runtime/environment.py`, que já guarda o `EnvironmentMonitor` do `inspect_environment`).
8. **Visão:** só modelos Anthropic recebem imagem hoje (o caminho OpenAI/OpenRouter não leva bloco de imagem); o `screenshot` diz isso ao modelo em vez de anexar.
9. **`XDG_RUNTIME_DIR` não é isolado** nos testes (sockets Unix têm teto de 107 bytes no caminho); os testes do daemon já usam diretório próprio.
10. **`ddgs`** já era dependência obrigatória (`ddgs>=9.0`); ficou assim.

### Validação
- `ruff check src tests` e `mypy src` (216 arquivos) limpos.
- 2783 testes coletados (86 novos: `test_autonomy_v3.py`, `test_engine_loop.py`, `test_desktop_tools.py`, `test_maos_livres_s1.py`), suíte verde sem cobertura; cobertura global **93%** medida em duas passadas (`test_screen_app.py` à parte, pendência antiga). Sob cobertura, `test_sprint1_freedom_ui.py::test_fullscreen_secret_is_masked_and_never_saved` estoura o mesmo timeout de 5 s do harness de tela cheia; sem cobertura passa 3 de 3.
- `tests/e2e/test_security_audit.py` verde; lab completo verde (37 cenários, 3 novos em `tests/lab/scenarios/test_maos_livres.py`: busca sem caminho, abre a calculadora, printa a tela).
- CA-06: a guarda pegou a suíte escrevendo no `audit.log` real na primeira rodada (desvio 6); depois da correção, o `mtime` real não mudou em nenhuma rodada.

### Pendente do Senhor
- Manual no GNOME (CA-04): `launch_app` da Calculadora e `screenshot` pelo portal (o diálogo de permissão do GNOME pode aparecer na primeira vez).
- **Rodada real 2** (`../../v0.5.3/rodada-real-2.md`, `ORION_LIVE=1`) com os três passos novos: busca sem caminho, abrir app, screenshot. Meta: no `audit.log`, decisões do classificador ou `fallback:reversible` acima das pedidas ao Senhor.
- Chave da Brave Search em `~/.orion/.env` (`BRAVE_API_KEY`) com limite de gasto de US$ 5 no painel.
