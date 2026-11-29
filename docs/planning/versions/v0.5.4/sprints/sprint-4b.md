# Sprint — v0.5.4 Sprint 4B: Plataformas

> **Status:** 📋 Aguardando o comando de início · **Depende de:** Sprints 3 e 4A · **ADRs:** 058, 059, 060

## Objetivo
Canal de precisão: gastar cada conexão das plataformas no melhor projeto, com proposta montada do modelo fixo, visando reunião e nunca falando de preço.

## Regra da sprint
Nada em `src/`; adaptadores e skill no workspace. Todo envio passa por `OutboundPort` (Sprint 3).

## Escopo
1. **Inventário de contas:** o ORION abre o perfil dedicado e lista em quais plataformas a TalkCode está logada e o que falta criar. Criar conta é do Senhor.
2. **Revalidar termos e limites** de 99Freelas e Workana (o estudo usou fontes de terceiros) e confirmar a API da Freelancer.com. Resultado em `plataformas.yaml` e aqui.
3. **Modelos de proposta** `propostas/<tipo>.md`: corpo fixo + `{{slots}}` com tamanho máximo, regras por plataforma (sem contato, sem link fora da allowlist).
4. **Adaptadores Playwright** (99Freelas e Workana primeiro): `list_projects`, `read_inbox`, `send_proposal`, `reply`. Seletores versionados; quebra → falha fechada + Telegram.
5. **Tools do `prospector`:** `projects_scan(plataforma)` (filtro determinista antes do LLM), `inbox_sync`, `proposal_draft`, `proposal_send` (via gate).
6. **Skill `talkcode-prospector`:** fluxo diário, tom, regra de reunião (propor horários de manhã a partir da agenda).
7. Upwork: só `proposal_draft`, nunca envio. BuscaFreelas e Freelancer depois das duas primeiras, se a API ou os termos permitirem.
8. **Agendamento:** missão "prospecção" diária às 7h, modo `auto`, gate em `shadow`.

## Validação
Adaptadores contra páginas salvas (fixtures HTML); um dia real em `shadow`.
