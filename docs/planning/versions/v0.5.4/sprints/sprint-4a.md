# Sprint — v0.5.4 Sprint 4A: Radar e planilha

> **Status:** 📋 Aguardando o comando de início · **Depende de:** Sprints 1 e 2 (não da 3) · **ADR:** 060 · **CA:** CA-20 a CA-22

## Objetivo
Entregar o canal de volume: toda semana, uma aba com as melhores empresas da região e um link `wa.me` pronto para o Senhor chamar. Nada é enviado pelo ORION.

## Regra da sprint
Nada em `src/`. Tudo em `~/.orion/workspaces/talkcode/` (fora do repo). Se faltar capacidade no núcleo, a sprint para e abre emenda.

## Escopo

1. **Workspace** (modelos para o Senhor preencher): `empresa.md`, `produtos/{site,app,crm,erp,saas,manutencao}.md`, `mensagens/whatsapp-<produto>.md` (com `{{gancho}}`, `{{empresa}}`, linha de opt-out fixa), `plataformas.yaml` (pesos do score, CNAEs-alvo, cidades).

2. **MCP `prospector`** (`mcp/prospector/`, Python + `uv`, stdio), tools deterministas:
   - `radar_refresh()`: baixa a base CNPJ mensal da Receita, filtra por UF/CNAE e grava `radar/cnpj.parquet` (DuckDB). Roda fora da janela, com aviso de espaço em disco.
   - `radar_search(uf, cidade, cnae[], limite)`: ativas, porte, data de abertura.
   - `lead_enrich(ids)`: DNS/HTTP do site, HTTPS, viewport mobile, ano do copyright; PageSpeed só no top 300; Places (New) só no top 50/dia, com teto da `RequestQuota`. Confirmar o SKU que traz nota e telefone.
   - `lead_score(ids)`: 0–100 pelos pesos do `plataformas.yaml`.
   - `sheet_write_week(semana)`: aba "Semana NN" na planilha do Senhor (compartilhada com a conta de serviço; credencial em `~/.orion/secrets/google-sa.json`, 0600, estado protegido).
   - `sheet_read_status()`: lê a coluna status marcada pelo Senhor de volta para o `prospector.db`.
   - `crm_note(lead, texto)`.
3. **LLM só no último passo:** uma requisição por lead do top N gera o gancho e o produto sugerido (origem `mission`).
4. **Missão diária** em sombra para a planilha: 30 empresas/dia nas semanas 1 e 2 (rampa do estudo).
5. **LGPD:** só CNPJ e dados públicos de empresa; lista de supressão no `prospector.db`; opt-out na mensagem.

## Validação
- Testes do MCP com Parquet sintético e Sheets falso; uma rodada real de um dia (`ORION_LIVE=1`) contando requisições (CA-22).
