---
name: systematic-debugging
description: Use ao encontrar qualquer bug, teste falhando, erro de mypy/ruff ou comportamento inesperado no ORION, antes de propor qualquer correção. Adaptada do Superpowers (obra).
---

# Depuração sistemática

**Lei de ferro:** nenhuma correção sem causa raiz investigada. Corrigir sintoma é falhar.

Vale principalmente quando parece simples, quando há pressa ou quando uma correção já falhou.

## Fase 1 — Causa raiz (obrigatória antes de editar)
1. **Leia o erro inteiro:** stack trace, linha, tipo da exceção. Com `pytest`, rode só o teste falho com `-x --tb=long`.
2. **Reproduza de forma determinística.** Se é intermitente, junte dados; não chute. No ORION, desconfie primeiro de: ordem de tasks `asyncio`, estado global fixado no import (`Path.home()/.orion`), env vars do `tests/conftest.py` (`ORION_RECALL`, `ORION_CLASSIFIER_MODEL`), `HOME` não isolado.
3. **O que mudou:** `git diff`, `git log -5 --stat`.
4. **Sistema em camadas** (TUI → engine → gateway → provider; PEP → tool → runtime; daemon IPC → servidor): instrumente cada fronteira uma vez (o que entra, o que sai) e descubra **onde** quebra antes de perguntar por quê. Durante o `Live` do Rich, escreva em `sys.__stdout__`.
5. **Rastreie para trás:** de onde veio o valor ruim? Quem chamou com ele? Corrija na origem. Use o LSP (definição/referências) em vez de grep + leitura de arquivo inteiro.

## Fase 2 — Padrão
Ache código parecido que funciona no repositório e liste **todas** as diferenças. Se está implementando um padrão (ex.: tool nova), leia a referência inteira, não por amostragem.

## Fase 3 — Hipótese
Uma hipótese por vez, escrita: "X é a causa porque Y". A menor mudança que a testa. Falhou → nova hipótese, sem empilhar correções.

## Fase 4 — Correção
1. Teste que reproduz o bug, **vermelho antes** (skill `test-driven-development`).
2. Uma correção, na causa. Nada de "já que estou aqui" (Doc-First: fora do escopo da sprint vira nota, não código).
3. Verifique (skill `verification-before-completion`).
4. **3 correções falharam → pare.** É arquitetura, não hipótese. Leve ao Senhor com o que foi investigado antes da quarta tentativa.

## Sinais de que saí do processo
"Só tentar mudar X", "várias mudanças e rodo os testes", "provavelmente é X", "não entendo mas pode funcionar", listar correções sem ter rastreado o fluxo. Todos significam: voltar à Fase 1.

Se a investigação concluir que é ambiental/temporal/externo: documente o que foi investigado, trate (timeout, retry, mensagem legível em tipo de exceção do domínio) e registre em `.claudex/`. Mas 95% dos "sem causa raiz" são investigação incompleta.
