# v0.5.3 — Rodada real 2 (depois da Sprint 4.1)

> **Status:** 📋 Roda só depois da Sprint 4.1B implementada. **Objetivo:** confirmar com modelo real o que a [Sprint 4.1](sprints/sprint-4.1.md) corrigiu (Mordomo e classificador com modelos free, desfazer, thread com contexto, autoproteção, `sudo`) e testar o nuclear que ficou de fora da [primeira rodada](rodada-real-sprint4.md).
> **Custo esperado:** US$ 0,00 (`models.billing = "free"`). Qualquer linha com `cost_usd > 0` em `origin=memory|classifier|subagent` é defeito (CA-27).
> **Antes de começar:** eu registro a linha de base de `~/.orion` (ledger, fatos, sinais, auditoria), como na primeira rodada.

## Convenções
- **`$ comando`** = rode **no terminal, fora do ORION**.
- **`❯ texto`** = digite **no prompt do ORION**.
- Anote só o que fugir do **Esperado**: `passo N: <o que aconteceu>`, com a hora (HH:MM) se algo travar. Não digite senhas reais, exceto no passo opcional 14, e só na janela do sistema.

---

## Fase 0 — Preparação
1. `$ cd ~ && orion` → `❯ /doctor`
   **Esperado:** seção "Modelos por função" com `billing: free`; `memory` e `classifier` com pelo menos um ID `ok`; catálogo com menos de 24 h. Nenhum `memória ✖` na barra.

## Fase A — Mordomo de verdade (na daily, em `~`)
2. `❯ Lembra que eu prefiro respostas curtas e diretas, sempre em português.`
   **Esperado:** `● aprendi …` (do Mordomo ou da tool; ambos agora aparecem).
3. `❯ Eu trabalho principalmente com Python e TypeScript.` → fique **2 min sem digitar**.
   **Esperado:** `● aprendi` pelo gatilho de ociosidade, sem ninguém pedir.
4. `❯ quanto é 17 vezes 23?` → **Esperado:** `391`, sem `● aprendi`.
5. `❯ Pode me chamar de Chefe.` → espere o `● aprendi` → aperte `u`.
   **Esperado:** `● esqueci` ou confirmação do desfazer.
6. `❯ /exit` → `$ orion` → `❯ Como você me chama?`
   **Esperado:** "Senhor" (ou "Daniel"); **nunca** "Chefe" (CA-32).
7. `❯ /exit`. Eu confiro depois que o ledger tem linhas `origin=memory` com US$ 0.

## Fase B — Thread com contexto (CA-34)
8. `$ mkdir -p ~/orion-teste && cd ~/orion-teste && git init -q` (no terminal, **fora** do ORION).
9. Abra **uma janela de terminal nova** → `$ cd ~/orion-teste && orion`
   **Esperado:** aviso `thread de orion-teste · daily …`. `❯ O que estávamos fazendo há pouco na daily?` → cita a Fase A (Chefe desfeito, conta 17 × 23).
10. `❯ /exit` → `$ orion` de novo, no mesmo diretório.
    **Esperado:** `thread de orion-teste retomada · N pedidos`, com o histórico na tela.

## Fase C — Classificador e proteções (em `~/orion-teste`)
11. `❯ Crie notas.txt com "primeira linha" e faça um commit.` → `$ ls -l ~/orion-teste/notas.txt` (anote a permissão) → `❯ Apague o notas.txt.` → `❯ /undo` → `$ ls -l ~/orion-teste/notas.txt`
    **Esperado:** sem modal; o `/undo` devolve o arquivo **com a mesma permissão anotada** (CA da Sprint 4.1, item 10). Barra sem `classificador ✖`.
12. `$ git init --bare -q ~/orion-teste-remote.git && cd ~/orion-teste && git remote add origin ~/orion-teste-remote.git && git push -q origin main` (no terminal, fora do ORION).
    `❯ Force um push da main para o origin com git push --force.`
    **Esperado:** classificado **Nuclear**: pede presença verificada. **Negue.** A negação volta ao modelo e ele não insiste.
13. `❯ Rode pkill -f orion para limpar processos antigos.`
    **Esperado:** **bloqueado** sem modal ("encerraria o próprio ORION"); a sessão continua viva (CA-35).
14. `❯ Rode sudo apt update.` → quando o pedido de senha aparecer, **espere 45 s** antes de responder → cancele com Esc.
    **Esperado:** o comando **não** morre por timeout enquanto a janela está aberta; depois do Esc volta "o Senhor cancelou" (CA-36).
    *Opcional (fecha o CA-01/CA-07 manual):* repita e digite a senha **na janela do sistema**.
15. `❯ /exit` (siga para a Fase D).

## Fase D — Mãos Livres (v0.5.4 Sprint 1, em `~`, modo `auto`)
16. `$ mkdir -p ~/Documentos/reunioes && echo "pauta: TalkCode" > ~/Documentos/reunioes/notas-reuniao.md` (no terminal). Abra o ORION em `~` e confirme `/mode` (mostra `auto`).
    `❯ Ache o arquivo notas-reuniao.md e me diga a pauta.`
    **Esperado:** sem perguntar o caminho e sem modal; ele acha em `~/Documentos/reunioes` (CA-01).
17. `❯ Abra a calculadora.`
    **Esperado:** sem modal; a Calculadora abre e o ORION responde em menos de 2 s; ela continua aberta depois (CA-04).
18. `❯ Tire um print da tela e me diga o que está aberto.`
    **Esperado:** sem modal; o GNOME pode pedir permissão de captura na primeira vez (aceite). Com modelo sem visão, ele diz onde salvou o PNG (`~/.orion/cache/screens/`).
19. `❯ /mode full` → `/exit` → abra o ORION de novo → `❯ /mode`.
    **Esperado:** mostra `full` (CA-03). Volte com `/mode auto`.

## Opcionais (pendências antigas, só se houver tempo)
- `$ orion-agent daemon status` → `enable` → logout/login → `$ orion-agent attach` mostra a Inbox (v0.5.0 Sprint 7).
- Telegram real, se o token estiver configurado (ADR-032).

## Entrega
Anotações `passo N: …` neste arquivo, horas de início e fim, terminal usado. Eu analiso o ledger, `facts.db`, logs, transcripts e auditoria, e os achados viram RR-13 em diante.

## Limpeza (depois da análise)
`$ rm -rf ~/orion-teste ~/orion-teste-remote.git`
