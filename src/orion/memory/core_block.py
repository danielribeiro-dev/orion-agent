"""
O.R.I.O.N — Core da memória (v0.5.3 Sprint 4, ADR-050, M-02/M-04)

O essencial sempre presente no system prompt, sem depender de palavras do pedido baterem nem de
o modelo chamar uma tool: identidade do Senhor (nome, tratamento, idioma), diretivas
permanentes, fatos CONFIRMED globais e do projeto atual. Substitui o manifesto que só contava
itens.

**Congelado por sessão** (cache de prompt): montado ao entrar numa sessão e mantido igual até a
próxima. Fatos aprendidos no meio da sessão entram no core seguinte; no turno corrente, a linha
"aprendi" já os mostra ao modelo.

Teto de 1.200 tokens com corte por prioridade: identidade > diretivas > projeto > global
(o que é do trabalho atual sobrevive ao que é antigo e genérico). A exibição segue a ordem do
ADR-050: identidade, diretivas, global, projeto.
"""

from __future__ import annotations

import logging
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

from orion.memory.facts_store import FactsStore
from orion.memory.models import FactCategory, FactEntry, FactScope, FactStatus

logger = logging.getLogger(__name__)

CORE_TOKEN_BUDGET = 1200
CHARS_PER_TOKEN = 4
_VALUE_CHARS = 240
#: Correções do Senhor (fatos desfeitos) ficam no core por 30 dias, até 100 tokens (RR-06).
CORRECTIONS_DAYS = 30
CORRECTIONS_TOKEN_BUDGET = 100

IDENTITY_KEYS = {
    "user.name": "name",
    "user.call_sign": "address as",
    "user.language": "language",
}
#: Chaves que o modelo inventa para o tratamento (rodada real: ``address_user_as``) valem como
#: ``user.call_sign`` (RR-06); sem isso, o fato ia para a lista comum e o core seguia dizendo "Senhor".
IDENTITY_ALIASES = {
    "address_user_as": "user.call_sign",
    "user.address_as": "user.call_sign",
    "call_sign": "user.call_sign",
    "user_call_sign": "user.call_sign",
    "preferred_name": "user.name",
    "user_name": "user.name",
    "preferred_language": "user.language",
}
DEFAULT_NAME = "Daniel"
DEFAULT_CALL_SIGN = "Senhor"
DEFAULT_LANGUAGE = "pt-BR"

POLICY_LINE = (
    "Memory policy: durable preferences, how to address the user, project decisions and "
    "standing directives are learned in the background from what the user says and does. "
    "`memorize` exists for when he explicitly asks you to remember something; you are not "
    "required to call it. Facts below marked CONFIRMED come from him: follow them."
)


def estimate_tokens(text: str) -> int:
    return max(1, len(text) // CHARS_PER_TOKEN) if text else 0


@dataclass
class CoreSnapshot:
    """O core montado (texto congelado + o que entrou, para o auto-recall não repetir)."""

    text: str
    fact_ids: frozenset[int] = field(default_factory=frozenset)
    tokens: int = 0
    dropped: int = 0
    built_at: str = ""


def _line(fact: FactEntry) -> str:
    value = " ".join(fact.value.split())
    if len(value) > _VALUE_CHARS:
        value = value[: _VALUE_CHARS - 1] + "…"
    return f"- {fact.key}: {value}"


def _directive_line(fact: FactEntry) -> str:
    text = " ".join(fact.value.split())[:_VALUE_CHARS]
    trigger = (fact.trigger or "").strip()
    if not trigger:
        return f"- {text}"
    if trigger.startswith("~"):
        return f"- when the request is about \"{trigger[1:].strip()}\": {text}"
    return f"- when the request mentions \"{trigger}\": {text}"


def _correction_line(fact: FactEntry) -> str:
    value = " ".join(fact.value.split())[:120]
    when = fact.updated_at.astimezone().strftime("%d/%m") if fact.updated_at else ""
    return f"- not: {fact.key} = {value}" + (f" (undone on {when})" if when else "")


def _rank(facts: Iterable[FactEntry]) -> list[FactEntry]:
    """Relevância (evidência e confiança) e recência."""
    epoch = datetime(1970, 1, 1, tzinfo=UTC)
    return sorted(
        facts,
        key=lambda f: (f.evidence_count, f.confidence, f.updated_at or epoch),
        reverse=True,
    )


class CoreBlock:
    """Monta e congela o bloco ``<orion_core>`` de uma sessão."""

    def __init__(
        self,
        facts: FactsStore | None,
        *,
        project: str | None = None,
        budget: int = CORE_TOKEN_BUDGET,
        extra_lines: Iterable[str] = (),
        org: str | None = None,
    ) -> None:
        self._facts = facts
        self._project = project
        #: Org do workspace de negócio (ADR-060): seus fatos só entram quando a sessão está nele.
        self._org = org
        self._budget = budget
        self._extra = list(extra_lines)
        self._frozen: CoreSnapshot | None = None

    # ── Congelamento ──

    @property
    def snapshot(self) -> CoreSnapshot:
        if self._frozen is None:
            self._frozen = self.build()
        return self._frozen

    def refresh(self, project: str | None = None) -> CoreSnapshot:
        """Novo core (entrada numa sessão); o anterior deixa de valer."""
        if project is not None:
            self._project = project
        self._frozen = self.build()
        return self._frozen

    def render(self) -> str:
        """Texto congelado para o system prompt (camada estável, cacheável)."""
        return self.snapshot.text

    @property
    def fact_ids(self) -> frozenset[int]:
        return self.snapshot.fact_ids

    # ── Montagem ──

    def _load(self) -> tuple[dict[str, FactEntry], list[FactEntry], list[FactEntry], list[FactEntry]]:
        identity: dict[str, FactEntry] = {}
        directives: list[FactEntry] = []
        global_facts: list[FactEntry] = []
        project_facts: list[FactEntry] = []
        if self._facts is None:
            return identity, directives, global_facts, project_facts
        try:
            confirmed = self._facts.current(status=FactStatus.CONFIRMED, limit=2000)
        except Exception as exc:  # memória indisponível nunca derruba a sessão
            logger.warning("CoreBlock: fatos indisponíveis (%s).", exc)
            return identity, directives, global_facts, project_facts
        for fact in confirmed:
            in_project = (fact.scope == FactScope.PROJECT and fact.scope_ref == self._project) or (
                fact.scope == FactScope.ORG and self._org is not None and fact.scope_ref == self._org
            )
            if fact.scope in (FactScope.PROJECT, FactScope.ORG) and not in_project:
                continue
            key = IDENTITY_ALIASES.get(fact.key, fact.key)
            if key in IDENTITY_KEYS and fact.scope == FactScope.GLOBAL:
                current = identity.get(key)
                if current is None or (fact.updated_at or datetime.min.replace(tzinfo=UTC)) > (
                    current.updated_at or datetime.min.replace(tzinfo=UTC)
                ):
                    identity[key] = fact
            elif fact.category == FactCategory.DIRECTIVE.value:
                directives.append(fact)
            elif in_project:
                project_facts.append(fact)
            else:
                global_facts.append(fact)
        return identity, directives, _rank(global_facts), _rank(project_facts)

    def _corrections(self, current: Iterable[FactEntry]) -> list[FactEntry]:
        """Desfeitos recentes que nenhum fato vigente reafirma (mesma chave e valor)."""
        if self._facts is None:
            return []
        since = (datetime.now(UTC) - timedelta(days=CORRECTIONS_DAYS)).isoformat()
        try:
            undone = self._facts.corrections(since)
        except Exception as exc:  # memória indisponível nunca derruba a sessão
            logger.warning("CoreBlock: correções indisponíveis (%s).", exc)
            return []
        alive = {(f.key, " ".join(f.value.split()).lower()) for f in current}
        out: list[FactEntry] = []
        seen: set[tuple[str, str]] = set()
        for fact in undone:
            sig = (fact.key, " ".join(fact.value.split()).lower())
            if sig in alive or sig in seen:
                continue
            seen.add(sig)
            out.append(fact)
        return out

    def build(self) -> CoreSnapshot:
        identity, directives, global_facts, project_facts = self._load()
        name = identity["user.name"].value if "user.name" in identity else DEFAULT_NAME
        call_sign = identity["user.call_sign"].value if "user.call_sign" in identity else DEFAULT_CALL_SIGN
        language = identity["user.language"].value if "user.language" in identity else DEFAULT_LANGUAGE
        head = [
            "<orion_core>",
            f"User: {name}. Address him as \"{call_sign}\". Answer in {language} unless he writes in another language.",
            POLICY_LINE,
            *self._extra,
        ]
        used = estimate_tokens("\n".join(head)) + estimate_tokens("</orion_core>")
        ids = {int(f.id) for f in identity.values() if f.id is not None}
        chosen: dict[str, list[FactEntry]] = {"directive": [], "global": [], "project": []}
        dropped = 0
        # Correções do Senhor vêm antes de tudo (até 100 tokens): sem elas o valor desfeito volta.
        corrections: list[FactEntry] = []
        spent = 0
        for fact in self._corrections([*identity.values(), *directives, *global_facts, *project_facts]):
            cost = estimate_tokens(_correction_line(fact)) + 1
            if spent + cost > CORRECTIONS_TOKEN_BUDGET or used + cost > self._budget:
                break
            spent += cost
            used += cost
            corrections.append(fact)
        # Prioridade do corte: diretivas > projeto > global.
        for bucket, facts, render in (
            ("directive", directives, _directive_line),
            ("project", project_facts, _line),
            ("global", global_facts, _line),
        ):
            for fact in facts:
                cost = estimate_tokens(render(fact)) + 1
                if used + cost > self._budget:
                    dropped += 1
                    continue
                used += cost
                chosen[bucket].append(fact)
                if fact.id is not None:
                    ids.add(int(fact.id))
        lines = list(head)
        if corrections:
            lines += [
                "Corrected by the user (he undid these; never use them again):",
                *(_correction_line(f) for f in corrections),
            ]
        if chosen["directive"]:
            lines += ["Standing directives (CONFIRMED):", *(_directive_line(f) for f in chosen["directive"])]
        if chosen["global"]:
            lines += ["About the user and his world (CONFIRMED):", *(_line(f) for f in chosen["global"])]
        if chosen["project"]:
            where = f"This organization ({self._org})" if self._org else f"This project ({self._project})"
            lines += [f"{where} (CONFIRMED):", *(_line(f) for f in chosen["project"])]
        lines.append("</orion_core>")
        text = "\n".join(lines)
        if dropped:
            logger.info("CoreBlock: %d fato(s) fora do core pelo teto de %d tokens.", dropped, self._budget)
        return CoreSnapshot(
            text=text,
            fact_ids=frozenset(ids),
            tokens=estimate_tokens(text),
            dropped=dropped,
            built_at=datetime.now(UTC).isoformat(),
        )
