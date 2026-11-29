"""
O.R.I.O.N — Mordomo da Memória (v0.5.3 Sprint 4, ADR-050)

Escreve a memória em segundo plano, sem depender de o modelo principal chamar ``memorize``.
Padrão sleep-time (Letta) com as operações da Mem0: recebe só o DELTA da conversa desde a última
execução, as observações locais, os sinais implícitos resumidos, até 20 fatos vizinhos e o
core atual; devolve ``ADD | UPDATE | SUPERSEDE | CONFIRM | NOOP``.

As regras duras vivem AQUI, no código, nunca no prompt:

* **Evidência ancorada:** toda op cita ``evidence_refs`` presentes NESTE delta. Fato sobre o
  Senhor (``scope=global``) só com ``user_msg``; ``project|device`` aceita ``tool_obs``;
  ``signal`` sozinho nunca basta. Op sem ref válida é descartada (``steward_rejected``). O
  Mordomo nunca vê ids de evidências antigas: não consegue "reafirmar" sem prova nova.
* Pedido explícito ou correção direta do Senhor => CONFIRMED; o resto nasce PROVISIONAL.
* CONFIRMED nunca é sobrescrito por inferência: vira pergunta pendente ao Senhor.
* PROVISIONAL -> CONFIRMED só com falas do Senhor em 3 sessões distintas (``fact_evidence``).
* Respostas do assistente entram como contexto, nunca como evidência; web e MCP nunca viram
  observação: conteúdo externo não vira fato.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import sqlite3
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Literal, Protocol

from pydantic import BaseModel, Field, ValidationError, field_validator

from orion.memory.facts_store import FactPoisoningAttempt, FactsStore, utc_now
from orion.memory.models import FactCategory, FactEntry, FactScope, FactSource, FactStatus
from orion.memory.observations import LocalObservation
from orion.memory.salience import SalienceDetector
from orion.memory.signals import Signal

logger = logging.getLogger(__name__)

MAX_NEIGHBORS = 20
MAX_ITEM_CHARS = 1200
MAX_DELTA_ITEMS = 60
STEWARD_ORIGIN = "memory"

OpName = Literal["ADD", "UPDATE", "SUPERSEDE", "CONFIRM", "NOOP"]
RefKind = Literal["user_msg", "answer", "tool_obs", "signal"]

StewardModel = Callable[[str, str], Awaitable[str]]
"""``await model(system, user) -> texto`` (JSON com as ops)."""


# ── Saída do modelo (validada) ───────────────────────────────────────────────


class StewardOp(BaseModel):
    """Uma operação proposta pelo Mordomo; o código decide se vale."""

    op: OpName
    key: str = ""
    value: str = ""
    scope: Literal["global", "project", "device", "org"] = "global"
    category: str = ""
    confidence: float = Field(default=0.5, ge=0.0, le=1.0)
    evidence_refs: list[str] = Field(default_factory=list)
    valid_from: str | None = None
    trigger: str | None = None

    @field_validator("op", mode="before")
    @classmethod
    def _upper(cls, value: object) -> object:
        return value.strip().upper() if isinstance(value, str) else value

    @field_validator("key")
    @classmethod
    def _key(cls, value: str) -> str:
        return re.sub(r"[^\w.\-]", "_", value.strip().lower())[:80]


class StewardOutput(BaseModel):
    ops: list[StewardOp] = Field(default_factory=list)


# ── Delta ────────────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class DeltaItem:
    ref: str
    kind: RefKind
    text: str
    session_id: str
    explicit: bool = False
    """Fala do Senhor com pedido explícito ("lembra", "me chame de") ou correção direta."""

    @property
    def ref_id(self) -> str:
        return self.ref.split(":", 1)[1]


@dataclass
class StewardDelta:
    """O que o Mordomo vê numa execução."""

    items: list[DeltaItem]
    neighbors: list[FactEntry]
    core: str
    project: str | None

    def find(self, ref: str) -> DeltaItem | None:
        return next((i for i in self.items if i.ref == ref), None)

    @property
    def evidence(self) -> bool:
        """Há algo que possa sustentar um fato (fala do Senhor ou observação local)?"""
        return any(i.kind in ("user_msg", "tool_obs") for i in self.items)

    def render(self) -> str:
        parts = ["<current_core>", self.core.strip() or "(empty)", "</current_core>", "<known_facts>"]
        for fact in self.neighbors:
            where = fact.scope.value if fact.scope_ref is None else f"{fact.scope.value}"
            parts.append(f"- {fact.key} = {fact.value} [{fact.status.value}, {where}]")
        parts += ["</known_facts>", "<delta>"]
        for item in self.items:
            parts.append(f"[{item.ref}] ({item.kind}) {item.text}")
        parts.append("</delta>")
        if self.project:
            parts.append(f"Current project: {self.project}")
        return "\n".join(parts)


STEWARD_SYSTEM = """You are the memory steward of O.R.I.O.N, a personal assistant. You read a short
delta of a conversation and decide which DURABLE facts are worth keeping: stable preferences of
the user, how to address him, people/places/tools in his life, project decisions, versions,
infrastructure, standing directives ("from now on...", "whenever X, do Y"). Ignore one-off
requests, small talk, and anything only the assistant said.

Return ONLY JSON: {"ops": [ {"op": "ADD|UPDATE|SUPERSEDE|CONFIRM|NOOP", "key": "snake_case.key",
"value": "...", "scope": "global|project|device", "category": "free text",
"confidence": 0.0-1.0, "evidence_refs": ["user_msg:..."], "valid_from": null, "trigger": null} ]}

Rules:
- evidence_refs MUST be ids shown in <delta>. Facts about the user (scope global) need a user_msg.
  Project/device facts may cite tool_obs. A signal alone is never enough. answer:* is context, not evidence.
- ADD for a new key; UPDATE to refine a known key; SUPERSEDE when the user corrects a known fact
  (keep the same key, new value); CONFIRM when the user repeats a known fact; NOOP otherwise.
- Reuse keys from <known_facts> when they mean the same thing. Use user.name, user.call_sign,
  user.language for identity. Directives use category DIRECTIVE and, if conditional, a short trigger.
- Write values in the user's language, short and self-contained. Never invent: no ref, no op."""


# ── Relatório ────────────────────────────────────────────────────────────────


@dataclass
class Learned:
    fact_id: int
    key: str
    value: str
    status: FactStatus
    op: str


@dataclass
class StewardReport:
    reason: str
    ops: int = 0
    applied: list[Learned] = field(default_factory=list)
    rejected: int = 0
    questions: list[str] = field(default_factory=list)
    skipped: str = ""
    error: str = ""


class MemoryStewardPort(Protocol):
    """Contrato do Mordomo (a sessão só conhece isto)."""

    async def run(self, reason: str) -> StewardReport: ...


# ── Mordomo ──────────────────────────────────────────────────────────────────


def parse_output(text: str) -> StewardOutput:
    """JSON das ops (tolera texto em volta e cercas de código)."""
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end <= start:
        raise ValueError("resposta sem JSON")
    return StewardOutput.model_validate(json.loads(text[start : end + 1]))


class MemorySteward:
    """Acumula o delta, roda o modelo e aplica as ops com as regras do código."""

    def __init__(
        self,
        facts: FactsStore,
        model: StewardModel | None,
        *,
        project: str | None = None,
        core: Callable[[], str] = lambda: "",
        signals: Callable[[int], list[Signal]] | None = None,
        detector: SalienceDetector | None = None,
    ) -> None:
        self.facts = facts
        self._model = model
        self.project = project
        #: Org do workspace de negócio da sessão (ADR-060): fatos de projeto viram ``org``.
        self.org: str | None = None
        self._core = core
        self._signals = signals
        self._detector = detector or SalienceDetector()
        self._items: list[DeltaItem] = []
        self._signal_cursor = 0
        self._lock = asyncio.Lock()
        self.rejected_total = 0
        self.runs = 0

    # ── Entrada ──

    def observe_user(self, text: str, *, session_id: str, index: int) -> DeltaItem:
        score = self._detector.score(text)
        item = DeltaItem(
            ref=f"user_msg:{session_id[:8]}.{index}",
            kind="user_msg",
            text=" ".join(text.split())[:MAX_ITEM_CHARS],
            session_id=session_id,
            explicit=bool({"explicit", "correction"} & set(score.reasons)),
        )
        self._items.append(item)
        return item

    def observe_answer(self, text: str, *, session_id: str, index: int) -> None:
        if text.strip():
            self._items.append(
                DeltaItem(
                    ref=f"answer:{session_id[:8]}.{index}",
                    kind="answer",
                    text=" ".join(text.split())[:MAX_ITEM_CHARS],
                    session_id=session_id,
                )
            )

    def observe_tool(self, observation: LocalObservation) -> None:
        self._items.append(
            DeltaItem(
                ref=observation.ref,
                kind="tool_obs",
                text=observation.render()[:MAX_ITEM_CHARS],
                session_id=observation.session_id,
            )
        )

    def start_signals_at(self, last_id: int) -> None:
        self._signal_cursor = last_id

    @property
    def has_delta(self) -> bool:
        return any(i.kind in ("user_msg", "tool_obs") for i in self._items)

    def _take_delta(self) -> StewardDelta:
        items = self._items[-MAX_DELTA_ITEMS:]
        self._items = []
        if self._signals is not None:
            signals = self._signals(self._signal_cursor)
            if signals:
                self._signal_cursor = max(s.id for s in signals)
            items += [
                DeltaItem(ref=s.ref, kind="signal", text=s.render()[:MAX_ITEM_CHARS], session_id=s.session_id)
                for s in signals
            ]
        query = " ".join(i.text for i in items if i.kind in ("user_msg", "tool_obs"))
        refs = tuple(r for r in (self.project, self.org) if r)
        neighbors = self.facts.search_text(query, limit=MAX_NEIGHBORS, scope_refs=refs) if query else []
        return StewardDelta(items=items, neighbors=neighbors, core=self._core(), project=self.project)

    # ── Execução ──

    async def run(self, reason: str) -> StewardReport:
        """Uma execução (a sessão chama em task de fundo). Nunca levanta."""
        async with self._lock:
            if not self.has_delta:
                self._items = []
                return StewardReport(reason, skipped="sem delta")
            if self._model is None:
                return StewardReport(reason, skipped="sem modelo adequado (adiado)")
            cursor = self._signal_cursor
            delta = self._take_delta()
            self.runs += 1
            try:
                raw = await self._model(STEWARD_SYSTEM, delta.render())
                output = parse_output(raw)
            except (ValueError, ValidationError, json.JSONDecodeError) as exc:
                logger.info("Mordomo: resposta inválida (%s).", exc)
                return StewardReport(reason, error=f"resposta inválida: {exc}")
            except Exception as exc:  # noqa: BLE001 - rede, cota, orçamento: adia, nunca derruba
                logger.info("Mordomo: modelo indisponível (%s).", exc)
                # Devolve o delta (e o cursor dos sinais) para a próxima execução.
                self._items = [i for i in delta.items if i.kind != "signal"] + self._items
                self._signal_cursor = cursor
                return StewardReport(reason, skipped=f"modelo indisponível: {exc}")
            report = self.apply(output.ops, delta, reason)
            self.rejected_total += report.rejected
            return report

    # ── Regras (código, não prompt) ──

    def _valid_refs(self, op: StewardOp, delta: StewardDelta) -> list[DeltaItem] | None:
        items = [item for ref in dict.fromkeys(op.evidence_refs) if (item := delta.find(ref)) is not None]
        evidence = [i for i in items if i.kind in ("user_msg", "tool_obs", "signal")]
        kinds = {i.kind for i in evidence}
        if not kinds - {"signal"}:
            return None  # sem ref, ref inventada, só resposta do assistente ou só sinal
        if op.scope == "global" and "user_msg" not in kinds:
            return None  # fato sobre o Senhor só com fala dele
        return evidence

    def apply(self, ops: list[StewardOp], delta: StewardDelta, reason: str = "") -> StewardReport:
        report = StewardReport(reason, ops=len(ops))
        for op in ops:
            if op.op == "NOOP":
                continue
            if self.org and op.scope == "project":
                op = op.model_copy(update={"scope": "org"})  # no workspace da org, projeto = org
            if op.scope == "org" and not self.org:
                report.rejected += 1  # fato de negócio fora do workspace nunca vira global
                continue
            if op.scope == "project" and not self.project:
                op = op.model_copy(update={"scope": "global"})  # em ``~`` não há projeto
            if not op.key or (op.op != "CONFIRM" and not op.value.strip()):
                report.rejected += 1
                continue
            evidence = self._valid_refs(op, delta)
            if evidence is None:
                report.rejected += 1
                logger.info("Mordomo: op %s '%s' descartada (sem evidência válida no delta).", op.op, op.key)
                continue
            try:
                self._apply_one(op, evidence, delta, report)
            except sqlite3.Error as exc:
                logger.warning("Mordomo: falha ao gravar '%s': %s", op.key, exc)
                report.rejected += 1
        return report

    def _scope(self, op: StewardOp) -> tuple[FactScope, str | None]:
        if op.scope == "org" and self.org:
            return FactScope.ORG, self.org
        if op.scope == "project" and self.project:
            return FactScope.PROJECT, self.project
        if op.scope == "device":
            return FactScope.DEVICE, None
        return FactScope.GLOBAL, None

    def _apply_one(self, op: StewardOp, evidence: list[DeltaItem], delta: StewardDelta, report: StewardReport) -> None:
        scope, scope_ref = self._scope(op)
        user_items = [i for i in evidence if i.kind == "user_msg"]
        explicit = any(i.explicit for i in user_items)
        head = self.facts.get(op.key, scope=scope.value, scope_ref=scope_ref or "")
        if op.op == "CONFIRM" or (head is not None and head.status != FactStatus.DEPRECATED and head.value == op.value):
            if head is None:
                report.rejected += 1
                return
            self._attach(int(head.id or 0), evidence)
            promoted = (explicit and self.facts.confirm(int(head.id or 0))) or self.facts.promote_if_earned(int(head.id or 0))
            if promoted:
                report.applied.append(Learned(int(head.id or 0), head.key, head.value, FactStatus.CONFIRMED, "CONFIRM"))
            return
        status = FactStatus.CONFIRMED if explicit else FactStatus.PROVISIONAL
        source = FactSource.USER if explicit else (FactSource.STEWARD if user_items else FactSource.TOOL)
        if head is not None and head.status == FactStatus.CONFIRMED and status == FactStatus.PROVISIONAL:
            # Inferência nunca sobrescreve o que o Senhor confirmou: vira pergunta.
            report.questions.append(
                f"'{head.key}' está confirmado como \"{head.value}\"; na conversa apareceu \"{op.value}\". "
                "Se mudou, diga \"na verdade, ...\" e eu atualizo."
            )
            self._attach(int(head.id or 0), [i for i in evidence if i.kind == "signal"])
            return
        valid_from = _parse_when(op.valid_from)
        fact = FactEntry(
            key=op.key,
            value=" ".join(op.value.split())[:500],
            category=op.category or _default_category(op),
            status=status,
            confidence=max(op.confidence, 0.9) if explicit else min(op.confidence, 0.8),
            source=source.value,
            scope=scope,
            scope_ref=scope_ref,
            session_id=(user_items[0].session_id if user_items else evidence[0].session_id) or None,
            trigger=(op.trigger or None) if (op.category or "").upper() == FactCategory.DIRECTIVE.value else None,
            valid_from=valid_from,
        )
        try:
            saved = self.facts.upsert(fact)
        except FactPoisoningAttempt:
            report.rejected += 1
            return
        fact_id = int(saved.id or 0)
        self._attach(fact_id, evidence)
        if saved.status == FactStatus.PROVISIONAL and self.facts.promote_if_earned(fact_id):
            saved = self.facts.get_by_id(fact_id) or saved
        report.applied.append(Learned(fact_id, saved.key, saved.value, saved.status, op.op))

    def _attach(self, fact_id: int, evidence: list[DeltaItem]) -> None:
        for item in evidence:
            if item.kind == "answer":
                continue
            self.facts.add_evidence(fact_id, item.session_id or "", item.kind, item.ref_id)


def _default_category(op: StewardOp) -> str:
    if op.key.startswith("user."):
        return FactCategory.IDENTITY.value
    if op.scope in ("project", "org"):
        return FactCategory.PROJECT_ARCHITECTURE.value
    if op.scope == "device":
        return FactCategory.INFRASTRUCTURE.value
    return FactCategory.USER_PREFERENCE.value


def _parse_when(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        moment = datetime.fromisoformat(value)
    except ValueError:
        return None
    return moment if moment.tzinfo is not None else moment.replace(tzinfo=UTC)


__all__ = [
    "STEWARD_ORIGIN",
    "STEWARD_SYSTEM",
    "DeltaItem",
    "Learned",
    "MemorySteward",
    "MemoryStewardPort",
    "StewardDelta",
    "StewardOp",
    "StewardOutput",
    "StewardReport",
    "parse_output",
    "utc_now",
]
