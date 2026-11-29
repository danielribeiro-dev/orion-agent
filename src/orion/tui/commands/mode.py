"""``/mode``: mostra ou troca o modo operacional e grava a escolha (ADR-054, v0.5.4 Sprint 1)."""

from __future__ import annotations

from orion.tui.commands.base import BaseSlashCommand, CommandContext, CommandResult

_DESCRIPTIONS = {
    "plan": "só leitura; propõe um plano antes de mudar qualquer coisa",
    "ask": "pergunta antes de toda mutação",
    "auto": "decide pela faixa; reversível roda com snapshot, irreversível pergunta",
    "full": "roda tudo menos Presença, Nuclear e blocklist",
}


class ModeCommand(BaseSlashCommand):
    name = "/mode"
    description = "Mostrar ou trocar o modo (plan, ask, auto, full); a escolha persiste"
    usage = "/mode [plan|ask|auto|full]"

    async def execute(self, args: str, context: CommandContext) -> CommandResult:
        from orion.tui.session import MODE_CYCLE, AgentMode

        session = context.session
        choice = args.strip().lower()
        if not choice:
            current = session.mode.value
            options = " · ".join(m.value for m in MODE_CYCLE)
            return CommandResult(
                success=True,
                output_message=f"Modo atual: {current} ({_DESCRIPTIONS.get(current, '')}). Opções: {options}",
            )
        try:
            mode = AgentMode(choice)
        except ValueError:
            return CommandResult(success=False, output_message=f"Modo desconhecido: {choice}. Uso: {self.usage}")
        session.persist_mode(mode)
        return CommandResult(
            success=True,
            output_message=f"✔ Modo {mode.value}: {_DESCRIPTIONS.get(mode.value, '')}. Gravado em ~/.orion/settings.json",
        )
