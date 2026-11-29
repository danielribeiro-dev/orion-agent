# Sprint — v0.5.4 Sprint 0: Spec e ADRs

> **Status:** ✅ Concluída em 25/11/2026 (uma verificação depende do Senhor, ver abaixo) · **ADRs:** 054 a 061 + emendas 032, 046, 048 · **Estudo:** `../../../vision/maos-livres-e-prospector.md`

## Objetivo
Congelar a v0.5.4 antes de qualquer código: transformar o estudo aprovado (proposta 37) em spec, ADRs e sprints, e verificar as premissas externas que ele deixou abertas.

## Entregáveis
- `VERSION.md`; `sprints/sprint-0.md`, `sprint-1.md`, `sprint-2.md`, `sprint-3.md`, `sprint-4a.md`, `sprint-4b.md`, `sprint-5.md`.
- ADR-054 a 061 e emendas aos ADR-032, 046 e 048 em `.claudex/decisions.md`.
- `.claudex/system_patterns.md` §1.2 (OutboundGate e teto da confiança aprendida).
- `docs/planning/ROADMAP.md`, `.claudex/active_context.md`, `.claudex/progress.md`, linha "Estado" do `CLAUDE.md`.
- Referências da v0.5.3 à antiga v0.5.4 ("skills da experiência") trocadas para v0.5.5.

## Verificações (resultado em `VERSION.md` §2.3)
1. **Cota do OpenRouter:** 1000/dia só com 10 créditos comprados; senão 50. **Pendente do Senhor:** rodar o comando de `VERSION.md` §2.6. A chave não foi lida por esta sessão.
2. **Extensão do Playwright MCP no Brave:** não documentada; teste manual na Sprint 3. Não bloqueia.
3. **API da Freelancer.com:** existe portal, documentação não confirmada; a Sprint 4B decide. Não bloqueia.
4. **Brave Search API:** crédito de US$ 5/mês (~1000 buscas), sem plano grátis, cartão obrigatório.
5. **Achados extras:** conta de serviço do Google sem cota de Drive (uma planilha do Senhor, uma aba por semana); Places exige faturamento (teto de cota no Cloud Console).
6. **Código:** as causas do estudo foram reconferidas em 25/11/2026 (`bands.py:795`, `cognitive.py:40`, `run_command.py:47`, `scheduler/store.py:56`, `engine.py:266`, `telegram.py:155`, `memory/tools.py:121`).

## Desvios em relação ao estudo
- **Sprint 4 dividida em 4A (Radar e planilha) e 4B (plataformas).** A 4A não depende do navegador nem do gate e pode correr antes ou junto da Sprint 3: é o caminho mais curto até a primeira reunião (`VERSION.md` §2.4).
- **Planilha:** uma só, do Senhor, com aba por semana, em vez de um arquivo por semana numa pasta (limite de armazenamento da conta de serviço).
- **Missão condicionada à cota:** só liga com teto >= 1000/dia lido do `/api/v1/key`.
- **Manutenção do sistema (adendo C):** a regra polkit do PackageKit vira emenda proposta ao ADR-048 e sai da v0.5.4; a Sprint 1 só classifica `flatpak --user` e `pipx upgrade` no estágio 1.
- **Faixa EXTERNA:** o estudo chamava de "classe EXTERNA_IRREVERSÍVEL"; virou uma quinta faixa do PEP (emenda ao ADR-046), atendida só pelo OutboundGate.
