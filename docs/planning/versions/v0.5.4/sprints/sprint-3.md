# Sprint — v0.5.4 Sprint 3: Mãos na web e o gate

> **Status:** 📋 Aguardando o comando de início · **ADRs:** 058, 059, 061 (autoextensão); emenda ao ADR-046 · **CA:** CA-13 a CA-19

## Objetivo
O ORION navega com o Brave num perfil próprio e nenhuma mensagem a terceiros sai sem passar pelo OutboundGate.

## Escopo

1. **Navegador** (`mcp/mcp_servers.default.json`, ADR-058):
   - Entrada `playwright`, desligada por padrão: `npx @playwright/mcp@<versão fixa> --browser chromium --executable-path /usr/bin/brave-browser --user-data-dir ~/.orion/browser/brave-orion`, headed, persistente. Caminho do Brave detectado no `/doctor`.
   - `orion setup browser`: abre o perfil dedicado para o Senhor logar uma vez em cada plataforma.
   - Faixas: `browser_navigate`, `browser_snapshot`, `browser_take_screenshot`, abas, rolagem → LIVRE. `browser_click`, `browser_type`, `browser_fill_form`, `browser_press_key`, `browser_file_upload`, `browser_evaluate` → CLASSIFICADA no interativo; **em missão ou sessão contaminada, em domínio listado em `plataformas.yaml`, viram EXTERNA e são negadas** (só os adaptadores enviam).
   - CAPTCHA, 2FA ou página de "atividade suspeita" (detector por texto/URL nos adaptadores): para, screenshot no Telegram, missão segue sem a plataforma.
   - Teste manual do modo `--extension` no Brave; resultado vai para o ADR-058.

2. **OutboundGate** (`governance/outbound.py`, ADR-059):
   - Porta `OutboundPort.send(request)` onde `request` = (plataforma, alvo estruturado do registro, tipo de modelo, slots). Nenhum texto livre de destino.
   - Validadores na ordem do ADR-059 (template por hash do esqueleto, proibições, origem estruturada, dedupe/supressão, teto/ritmo/horário, estágio, interruptor). Recusa devolve o motivo ao modelo, que pode corrigir os slots.
   - Configuração (`gate.yaml` do workspace: tetos, estágio, allowlist de links) é estado protegido do PEP (ADR-037): o agente não escreve; mudar estágio para cima só pelo Senhor (`/prospect stage` ou botão).
   - Recuo automático: > 2 rejeições/reclamações na semana ou alerta da plataforma → `approve` (de `auto`) ou `shadow` (de `approve`), com aviso.
   - Auditoria própria (`outbound` no `audit.db`): corpo enviado, validadores, estágio, quem aprovou.
   - Testes de propriedade (Hypothesis): corpus de preço ("R$", "reais", "mil", "k", "por 1.5", por extenso), contato (telefone, e-mail, @, links encurtados), vazamento de prompt, injeção de destino.

3. **Tools diferidas** (`runtime/tools/tool_search.py`, puxado da v0.5.3 Sprint 6, ADR-052): tools de MCP entram no prompt só pelo nome; `tool_search(query)` traz o esquema. O Playwright (~25 tools) não pode inchar o primeiro turno.

4. **Autoextensão** (`runtime/tools/extension.py`, ADR-061):
   - `extension_install(kind=mcp|skill, source)`: lê a fonte, mostra os comandos que vão rodar, passa `mcp/spawn_policy.py`, grava em `~/.orion/mcp_servers.json` ou `~/.orion/skills/` com snapshot (ADR-047).
   - Faixa CLASSIFICADA reversível; com classe `trusted` (Sprint 2) para fontes na allowlist (registro oficial MCP, repositórios aprovados), automática.
   - Nunca instala algo que pede segredo sem o Senhor colocar a chave.

## Validação
- Unit do gate (CA-13 a CA-17), e2e de segurança ampliado (`test_security_audit.py`: gate não contornável por tool genérica, por subagent nem por Telegram).
- Manual: perfil dedicado abre com o Brave pessoal aberto; login persiste; CAPTCHA de teste gera screenshot.
