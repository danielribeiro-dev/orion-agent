"""``/trust``: confiança aprendida por classe (ADR-061, v0.5.4 Sprint 2).

Lista as classes (confiáveis, ofertas pendentes, aprendendo), aceita uma oferta e revoga. É o
caminho do Senhor: nenhuma tool altera o placar (``command_trust.db`` é estado protegido).
"""

from __future__ import annotations

from typing import Any

from orion.tui.commands.base import BaseSlashCommand, CommandContext, CommandResult


def _pick(classes: list[Any], ref: str) -> Any | None:
    ref = ref.strip().strip("`")
    if ref.isdigit():
        index = int(ref) - 1
        return classes[index] if 0 <= index < len(classes) else None
    return next((c for c in classes if c.signature == ref), None)


class TrustCommand(BaseSlashCommand):
    name = "/trust"
    description = "Confiança aprendida: listar, aceitar oferta, revogar"
    usage = "/trust [accept <n|classe> | revoke <n|classe>]"

    async def execute(self, args: str, context: CommandContext) -> CommandResult:
        trust = getattr(context.session, "class_trust", None)
        if trust is None:
            return CommandResult(success=False, output_message="Placar de confiança indisponível nesta sessão.")
        classes = trust.classes()
        verb, _, ref = args.strip().partition(" ")
        verb = verb.lower()
        if not verb or verb == "list":
            if not classes:
                return CommandResult(
                    success=True,
                    output_message="Nenhuma classe ainda. Cada aprovação sua soma; com 5 em 2 dias ofereço "
                    "\"sempre permitir\".",
                )
            lines = ["Confiança por classe (ADR-061):"]
            for i, tc in enumerate(classes, start=1):
                mark = "✔" if tc.trusted else ("!" if tc.status == "offered" else "·")
                lines.append(f"  {i:>2} {mark} {tc.signature}  │ {tc.describe()}")
            lines.append("  /trust accept <n> aceita uma oferta · /trust revoke <n> volta a perguntar")
            return CommandResult(success=True, output_message="\n".join(lines))
        target = _pick(classes, ref)
        if target is None:
            return CommandResult(success=False, output_message=f"Classe não encontrada: {ref or '(vazio)'}. Uso: {self.usage}")
        if verb == "accept":
            if target.status not in ("offered", "declined") and not target.offer_due:
                return CommandResult(
                    success=False,
                    output_message=f"`{target.signature}` ainda não tem oferta ({target.describe()}).",
                )
            trust.accept(target.signature)
            return CommandResult(success=True, output_message=f"✔ `{target.signature}` roda sem perguntar em ask e auto.")
        if verb == "revoke":
            trust.revoke(target.signature)
            return CommandResult(success=True, output_message=f"✔ `{target.signature}` revogada: volto a perguntar.")
        return CommandResult(success=False, output_message=f"Uso: {self.usage}")
