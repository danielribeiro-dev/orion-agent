# Sprint — v0.5.4 Sprint 5: Sombra e subida de estágio

> **Status:** 📋 Aguardando o comando de início · **ADR:** 059 · **CA:** CA-23, CA-24

## Objetivo
Provar com dados reais que o ORION envia certo antes de enviar sozinho.

## Escopo
1. **Semana em `shadow`** (5 dias úteis): tudo é rascunhado e gravado, nada sai. Revisão diária no Telegram (aprovar/reprovar cada rascunho, motivo opcional).
2. **Critério para `approve`:** 0 violações de template e < 10% de rascunhos reprovados. O Senhor sobe o estágio (o ORION só propõe).
3. **Semana em `approve`:** cada envio pede botão no Telegram.
4. **Critério para `auto`:** > 90% aprovados sem edição. Sobe pelo Senhor; tetos do `plataformas.yaml` valem.
5. **Recuo automático** (ADR-059) testado de verdade.
6. **`/prospect stats`** (TUI e Telegram): leads por semana, respostas, reuniões, taxa por canal, requisições por dia, motivos de reprovação.
7. Calibrar pesos do score pelas respostas da planilha.
8. Fechar a versão: `progress.md`, `VERSION.md`, decisão de merge/tag com o Senhor.

## Validação
A semana em sombra é a aceitação final antes de qualquer envio real.
