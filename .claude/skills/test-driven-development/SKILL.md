---
name: test-driven-development
description: Use ao implementar qualquer item de sprint, correção de bug ou mudança de comportamento no ORION, antes de escrever código em src/. Adaptada do Superpowers (obra).
---

# TDD no ORION

**Lei de ferro:** nenhum código de produção sem um teste que falhou antes. Se não viu falhar, não sabe se testa a coisa certa.

Exceções só com aval do Senhor: protótipo descartável, código gerado, arquivos de configuração.

## Ciclo
1. **Vermelho:** um teste mínimo, um comportamento, nome que descreve o comportamento. Antes de escrever, diga qual mudança em produção o faria falhar.
2. **Ver falhar (obrigatório):** `pytest tests/<arquivo>::<teste> -x`. Tem que **falhar** (não dar erro de import/typo) e pela razão esperada. Passou de cara → está testando o que já existe; conserte o teste.
3. **Verde:** o mínimo que passa. Sem opções, parâmetros ou abstrações que o teste não pede.
4. **Ver passar:** o arquivo e depois a suíte (`quality-gate`). Teste falhou → conserte o código, não o teste.
5. **Refatorar** só no verde, sem comportamento novo.

## Regras do ORION nos testes
- `asyncio` em tudo: testes `async def` com o padrão já usado no arquivo vizinho.
- **Isole `HOME`/`tmp_path`**: defaults de `~/.orion` são fixados no import; nunca toque o `~/.orion` real.
- **Zero chamada paga/free a provedor:** use provider roteirizado/falso; teste real só `@pytest.mark.live` + `ORION_LIVE=1` com autorização.
- Mock só quando inevitável e depois de entender o efeito colateral da dependência; asserte comportamento real, nunca o mock. Código só de teste fica em utilitários de teste, não em `src/`.
- Ação mutante nova: teste também a decisão do PEP (faixa, reversibilidade, nuclear não contornável).
- Mudança de interface: cenário no `tests/lab/` (ADR-041).
- SQL novo: teste com entrada hostil (aspas, `;`) para provar parametrização.

## Checklist antes de dizer pronto
- [ ] Cada função/método novo tem teste que vi falhar pela razão certa
- [ ] Código mínimo; suíte inteira verde; saída sem avisos novos
- [ ] Casos de borda e erros cobertos; cobertura global ≥ 85%

Escreveu código antes do teste? Apague e recomece a partir do teste. Teste difícil de escrever é design ruim: simplifique a interface ou injete a dependência.
