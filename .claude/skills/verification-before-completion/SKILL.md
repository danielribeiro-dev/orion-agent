---
name: verification-before-completion
description: Use antes de afirmar que algo está pronto, corrigido ou passando, e antes de qualquer commit de sprint ou atualização de progress.md/VERSION.md no ORION. Evidência antes de afirmação. Adaptada do Superpowers (obra).
---

# Verificar antes de concluir

**Lei de ferro:** nenhuma afirmação de conclusão sem evidência nova, produzida nesta mensagem.

## Portão
1. **Qual comando prova a afirmação?**
2. **Rode-o completo e agora** (não vale execução anterior nem parcial).
3. **Leia a saída:** código de saída, número de falhas, cobertura.
4. Confirma? Afirme **com** a evidência. Não confirma? Diga o estado real com a evidência.

| Afirmação | Exige | Não basta |
|---|---|---|
| Testes passam | `pytest tests/ --cov=src/orion` com 0 falhas e cobertura ≥ 85% | Só o arquivo novo; "deve passar" |
| Lint/tipos ok | `ruff check src tests` e `mypy src` com 0 erros | Diagnóstico do LSP; um dos dois |
| Bug corrigido | Teste do sintoma original passa, e falhava sem a correção | "Mudei o código" |
| Segurança ok | `pytest tests/e2e/test_security_audit.py` + agente `pep-auditor` | Leitura rápida do diff |
| Sprint completa | Agente `spec-checker` contra `sprint-N.md`, item a item | Testes verdes |
| TUI ok | Cenário em `tests/lab/` ou captura via `ptywright`/`tui-mcp` | "O código parece certo" |
| Subagent concluiu | `git diff` mostra a mudança e eu conferi | Relatório de sucesso do agente |

Use o agente `quality-gate` para rodar os três comandos de qualidade sem encher o contexto; o resumo dele é a evidência.

## Sinais de alerta
"Deve funcionar", "provavelmente", "parece", satisfação antes de rodar ("Pronto!", "Perfeito!"), commitar sem rodar, confiar no relatório de um agente, verificação parcial. Todos significam: rode o portão.

Ao relatar ao Senhor: falha que apareceu (mesmo que não causada por mim) é citada pelo nome. Omitir um teste vermelho é relatório falso.
