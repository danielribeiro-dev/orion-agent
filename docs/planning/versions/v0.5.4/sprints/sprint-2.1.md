# v0.5.4 Sprint 2.1 — Mãos em segundo plano (correção da rodada real 2)

> **Status:** ✅ Implementada em 28/11/2026, por comando do Senhor ("pode aplicar agora"). **Origem:** rodada real 2, Fase E, passo 22 (anotações em `../../v0.5.3/rodada-real-2.md`). **ADRs:** 054 (buscas a partir do HOME), 057 (Telegram), 035 (unit do daemon).

## Problema
Pelo Telegram, o pedido "verifique sessões recentes" levou o modelo a chamar `glob("**/.orion/sessions/**/*", path="/home/danieldev")`. Com `path` explícito, o `glob` usava `Path.glob` sem poda nem teto (reproduzido: mais de 240 s no HOME do Senhor) e rodava **dentro do event loop**: o daemon parou de ouvir e de responder o Telegram. A unit com `MemoryHigh=512M` e `IOWeight=20` piorou: o page cache da varredura conta no cgroup e o processo ficou em estado D. Além disso, um pedido que falha no Telegram não devolve nada ao Senhor, e um segundo pedido durante um turno longo espera calado.

## Decisão do Senhor
Pergunta que vira ação **não** é defeito (é autonomia). O ORION nunca pode se calar enquanto executa: ações rodam "em segunda mão", e o Senhor continua conversando (vale para a voz, depois).

## Escopo
1. **Tools pesadas fora do event loop:** `BaseTool.offload` (padrão falso). O `LocalRuntimeProvider` roda tools com `offload = True` numa thread com loop próprio; o PEP, os hooks e a auditoria continuam no loop principal. Marcadas: `glob`, `grep`, `search_files`, `read_file` (só I/O local, sem estado compartilhado).
2. **HOME explícito = HOME implícito:** `home_root(path)` trata o próprio HOME, ou um ancestral dele (`/`, `/home`), como busca a partir do HOME: caminhada podada com teto (ADR-054). Caminho de projeto segue igual. `glob` a partir do HOME inclui pastas ocultas quando o padrão nomeia uma (`**/.config/*`); `~/.orion` continua fora (estado protegido).
3. **Telegram nunca calado:** (a) enquanto o turno roda, `sendChatAction typing` a cada 4 s; (b) pedido que chega com outro em curso recebe na hora "Ainda estou no pedido anterior (há N s); este vem em seguida."; (c) falha inesperada do turno vira resposta legível e `logger.exception`; início e fim de cada turno do Telegram vão para o log (diagnóstico do que sobrou do passo 22).
4. **Unit do daemon:** `MemoryHigh` padrão de 512M para 1G (máquina de 7 GB; o page cache de leitura não pode estrangular o daemon). `CPUWeight`/`IOWeight` seguem 20 (ADR-035).

## Fora do escopo
Conversa simultânea com o mesmo turno (injetar mensagem nova num turno em curso) e cancelar pelo Telegram: ficam para a sprint de voz ou para a Sprint 3, com spec própria.

## Critérios de aceite
- CA-2.1-1: uma tool com `offload` que bloqueia 0,3 s não impede outra task do loop de rodar nesse intervalo.
- CA-2.1-2: `glob` com `path` igual ao HOME poda `node_modules` e para no teto; com `path` de projeto, o resultado é o mesmo de antes.
- CA-2.1-3: turno do Telegram que levanta exceção devolve "Não consegui concluir" ao Senhor; segundo pedido com turno em curso recebe o aviso na hora; durante o turno sai `sendChatAction`.
- CA-2.1-4: `render_unit` gera `MemoryHigh=1G` por padrão.
- Suíte, `ruff`, `mypy` e cobertura >= 85% verdes; nenhuma regressão nos testes existentes.

## Registro da execução
- **1.** `BaseTool.offload` + `LocalRuntimeProvider._dispatch_impl` (`asyncio.to_thread` com `asyncio.run` na thread; o PEP decide antes, no loop principal). Marcadas `glob`, `grep`, `search_files`, `read_file` (o `ref_resolver` do `read_file` só resolve caminho). Limite conhecido: uma tool em thread não é interrompida pelo Esc; ela termina no teto da caminhada.
- **2.** `walk.home_root` trata HOME e ancestrais como busca a partir do HOME; `walk.wants_hidden` liga pastas ocultas quando o padrão as nomeia. Reprodução no HOME real: a chamada do passo 22 passou de mais de 240 s para o teto (20 mil arquivos), fora do loop.
- **3.** `_telegram_prompt`: aviso de fila na hora, `sendChatAction` a cada 4 s (`TELEGRAM_TYPING_EVERY_S`), exceção vira "Não consegui concluir: falha inesperada (...)", log de início e fim do turno (só o tamanho do texto, nunca o conteúdo). `TelegramNotifier.send_chat_action`.
- **4.** `render_unit(memory_high="1G")`; desvio: `ServiceManager.enable` regrava a unit quando o texto difere do atual (sem isso, a unit antiga com 512M ficaria para sempre). Para valer na máquina: `orion-agent daemon disable && orion-agent daemon enable`.
- **Causa residual do passo 22:** a resposta do "Conseguiu?" (turno que terminou às 18:49:23) não saiu, e não houve `getUpdates` registrado depois das 18:45:55. Com o loop livre e o log de início e fim do turno, a próxima rodada mostra se ainda acontece; não fechei a hipótese sem evidência.
- **Validação:** `ruff` e `mypy` limpos; 10 testes novos (`tests/unit/test_sprint21_offload.py`); suíte com cobertura 92,65% (uma falha intermitente em `test_live_memory.py::TestAutoRecallFts::test_facts_by_fts_excluding_the_core`, que passa isolada e na passada seguinte; a suíte inteira passou: 2845, 15 pulados).
