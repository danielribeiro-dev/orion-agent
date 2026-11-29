"""
O.R.I.O.N — Cognitive Memory Tools (Sprint 3, v0.2.0)

The four cognitive tools that extend the agent's ReAct loop with structured
memory operations:

  1. MemorizeTool        — Persist a new or updated fact to the FactsStore.
  2. RecallTool          — Hybrid-retrieve relevant facts and timeline events.
  3. DeprecateFactTool   — Mark an obsolete fact as DEPRECATED.
  4. InspectEnvironmentTool — Snapshot current hardware telemetry (RAM/CPU/display).

Each tool conforms to the same interface as the 5 primitive native tools
(``supports(name) → bool``, ``execute(params) → RuntimeResult``) so they
plug seamlessly into the existing LocalRuntimeProvider + ReActEngine chain.

ADR-004: Triple Memory Architecture
ADR-013: 5-Sphere Cognitive Architecture
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any

from orion.memory.facts_store import FactPoisoningAttempt, FactsStore
from orion.memory.hybrid_retriever import HybridRetriever
from orion.memory.models import (
    FactCategory,
    FactEntry,
    FactScope,
    FactSource,
    FactStatus,
    normalize_category,
)
from orion.runtime.provider import RuntimeResult

if TYPE_CHECKING:
    pass

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# MemorizeTool
# ---------------------------------------------------------------------------


class MemorizeTool:
    """
    Persist a new or updated structured fact to the FactsStore.

    Tool name: ``memorize``

    Parameters (passed as a dict to execute):
        key         (str, required)  — Unique fact identifier (snake_case).
        value       (str, required)  — The fact's value.
        category    (str, required)  — Texto livre (sugestões: USER_PREFERENCE, PROJECT_ARCHITECTURE,
                                       CODING_STANDARD, INFRASTRUCTURE, IDENTITY, DIRECTIVE).
        status      (str, optional)  — CONFIRMED | PROVISIONAL (INFERRED é aceito; padrão PROVISIONAL).
        confidence  (float, optional)— 0.0–1.0 (default: 0.5).
        scope       (str, optional)  — global | project | device | org (padrão global).
    """

    TOOL_NAME = "memorize"
    name = TOOL_NAME
    description = (
        "Persist a durable fact (user preference, project architecture, coding standard, "
        "infrastructure) to long-term memory. Facts must be stable and worth remembering."
    )
    input_schema = {
        "type": "object",
        "properties": {
            "key": {"type": "string", "description": "Unique snake_case identifier."},
            "value": {"type": "string"},
            "category": {
                "type": "string",
                "description": "Free text; suggestions: USER_PREFERENCE, PROJECT_ARCHITECTURE, "
                "CODING_STANDARD, INFRASTRUCTURE, IDENTITY, DIRECTIVE.",
            },
            "status": {"type": "string", "enum": ["CONFIRMED", "PROVISIONAL", "INFERRED"]},
            "confidence": {"type": "number", "minimum": 0, "maximum": 1},
            "scope": {
                "type": "string",
                "enum": ["global", "project", "device", "org"],
                "description": "org = the business workspace this session is in (~/.orion/workspaces/<org>/).",
            },
        },
        "required": ["key", "value", "category"],
    }

    def __init__(self, facts_store: FactsStore, project: str | None = None, org: str | None = None) -> None:
        self._store = facts_store
        self._project = project
        self._org = org

    def set_context(self, *, project: str | None, org: str | None) -> None:
        """Projeto e org da sessão (escopos ``project`` e ``org``, ADR-060)."""
        self._project = project
        self._org = org

    def supports(self, name: str) -> bool:
        return name == self.TOOL_NAME

    def execute(self, params: dict[str, Any]) -> RuntimeResult:
        """Persist the fact; returns success/failure RuntimeResult."""
        key = str(params.get("key", "")).strip()
        value = str(params.get("value", "")).strip()
        category_raw = str(params.get("category", "")).strip()
        status_raw = str(params.get("status", "PROVISIONAL")).strip().upper()
        confidence = float(params.get("confidence", 0.5))
        scope_raw = str(params.get("scope", "global")).strip().lower()

        if not key:
            return RuntimeResult(success=False, error="'key' is required.")
        if not value:
            return RuntimeResult(success=False, error="'value' is required.")

        category = normalize_category(category_raw or FactCategory.USER_PREFERENCE.value)
        try:
            status = FactStatus(status_raw)
        except ValueError:
            valid_s = ["CONFIRMED", "PROVISIONAL"]
            return RuntimeResult(
                success=False,
                error=f"Invalid status '{status_raw}'. Valid: {valid_s}",
            )
        try:
            scope = FactScope(scope_raw)
        except ValueError:
            return RuntimeResult(success=False, error=f"Invalid scope '{scope_raw}'. Valid: global, project, device, org")
        if self._org and scope == FactScope.PROJECT:
            scope = FactScope.ORG  # dentro do workspace da org, "projeto" é a org (ADR-060)
        if scope == FactScope.ORG and not self._org:
            return RuntimeResult(
                success=False,
                error="scope 'org' needs a session inside a business workspace (~/.orion/workspaces/<org>/).",
            )
        scope_ref = self._project if scope == FactScope.PROJECT else self._org if scope == FactScope.ORG else None

        fact = FactEntry(
            key=key,
            value=value,
            category=category,
            status=status,
            confidence=max(0.0, min(1.0, confidence)),
            source=FactSource.USER.value if status == FactStatus.CONFIRMED else FactSource.STEWARD.value,
            scope=scope,
            scope_ref=scope_ref,
        )

        try:
            saved = self._store.upsert(fact)
            return RuntimeResult(
                success=True,
                output=f"Fact '{saved.key}' ({saved.status.value}) persisted successfully.",
                metadata={
                    "fact_id": saved.id,
                    "key": saved.key,
                    "value": saved.value,
                    "category": saved.category,
                    "scope": saved.scope.value if hasattr(saved.scope, "value") else str(saved.scope),
                    "status": saved.status.value,
                },
            )
        except FactPoisoningAttempt as exc:
            return RuntimeResult(
                success=False,
                error=str(exc),
                metadata={"poisoning_attempt": True, "key": key},
            )


# ---------------------------------------------------------------------------
# RecallTool
# ---------------------------------------------------------------------------


class RecallTool:
    """
    Hybrid-retrieve relevant memory (BM25 + semantic RRF) from the FactsStore
    and Timeline.

    Tool name: ``recall``

    Parameters:
        query  (str, required)  — Natural language or keyword query.
        limit  (int, optional)  — Max results returned (default: 10).
    """

    TOOL_NAME = "recall"
    name = TOOL_NAME
    description = "Search long-term memory (facts and past events) for information relevant to a query."
    input_schema = {
        "type": "object",
        "properties": {
            "query": {"type": "string", "description": "What to look for."},
            "limit": {"type": "integer", "minimum": 1},
        },
        "required": ["query"],
    }
    read_only = True

    def __init__(
        self,
        facts_store: FactsStore,
        retriever: HybridRetriever | None = None,
    ) -> None:
        self._store = facts_store
        self._retriever = retriever

    def supports(self, name: str) -> bool:
        return name == self.TOOL_NAME

    def execute(self, params: dict[str, Any]) -> RuntimeResult:
        """Synchronous facts-only recall (no event loop needed)."""
        return self._build(params, hybrid_text="")

    async def run(self, **params: Any) -> RuntimeResult:
        """Async recall: facts + optional hybrid (BM25 + semantic) retrieval.

        The runtime prefers ``run`` over ``execute``, so this is the path used
        by the agent; it awaits the retriever on the running loop.
        """
        hybrid_text = ""
        query = str(params.get("query", "")).strip()
        if self._retriever is not None and query:
            limit = int(params.get("limit", 10))
            try:
                result = await self._retriever.retrieve(query, limit=limit)
                from orion.memory.auto_recall import is_superseded, undone_patterns

                undone = undone_patterns(self._store)
                snippets = []
                for rec in result.records[:5]:
                    text = getattr(rec, "content", None) or getattr(rec, "text", "") or ""
                    when = getattr(rec, "timestamp", None) or getattr(rec, "created_at", None)
                    mark = "[superado: o Senhor desfez isto] " if is_superseded(str(text), when, undone) else ""
                    snippets.append("  - " + mark + " ".join(str(text).split())[:200])
                if snippets:
                    hybrid_text = (
                        f"\n[Hybrid retrieval: {len(result.records)} records, "
                        f"~{result.total_tokens_estimate} tokens]\n" + "\n".join(snippets)
                    )
            except Exception as exc:
                logger.warning("RecallTool hybrid retrieval failed: %s", exc)
        return self._build(params, hybrid_text=hybrid_text)

    def _build(self, params: dict[str, Any], hybrid_text: str) -> RuntimeResult:
        query = str(params.get("query", "")).strip()
        limit = int(params.get("limit", 10))

        if not query:
            return RuntimeResult(success=False, error="'query' is required for recall.")

        # Scan ALL facts, then rank by how many query words hit key/value.
        words = query.lower().split()
        scored = []
        for fact in self._store.search(limit=10_000):
            haystack = f"{fact.key} {fact.value}".lower()
            hits = sum(1 for w in words if w in haystack)
            if hits:
                scored.append((hits, fact))
        scored.sort(key=lambda pair: pair[0], reverse=True)
        matched_facts = [f for _, f in scored[:limit]]

        if not matched_facts:
            return RuntimeResult(
                success=True,
                output=f"No facts found matching '{query}'.{hybrid_text}",
                metadata={"query": query, "count": 0},
            )

        lines = [f"Found {len(matched_facts)} fact(s) matching '{query}':"]
        for fact in matched_facts:
            lines.append(
                f"  [{fact.status.value}] {fact.key} = {fact.value} "
                f"(confidence: {int(fact.confidence * 100)}%, source: {fact.source})"
            )
        return RuntimeResult(
            success=True,
            output="\n".join(lines) + hybrid_text,
            metadata={"query": query, "count": len(matched_facts)},
        )


# ---------------------------------------------------------------------------
# DeprecateFactTool
# ---------------------------------------------------------------------------


class DeprecateFactTool:
    """
    Mark a fact as DEPRECATED in the FactsStore.

    Once deprecated, a fact can never be re-promoted to CONFIRMED or INFERRED.

    Tool name: ``deprecate_fact``

    Parameters:
        key  (str, required)  — The fact key to deprecate.
    """

    TOOL_NAME = "deprecate_fact"
    name = TOOL_NAME
    description = "Mark an obsolete fact as DEPRECATED so it is no longer used."
    input_schema = {
        "type": "object",
        "properties": {"key": {"type": "string", "description": "Fact key to deprecate."}},
        "required": ["key"],
    }

    def __init__(self, facts_store: FactsStore) -> None:
        self._store = facts_store

    def supports(self, name: str) -> bool:
        return name == self.TOOL_NAME

    def execute(self, params: dict[str, Any]) -> RuntimeResult:
        key = str(params.get("key", "")).strip()
        if not key:
            return RuntimeResult(success=False, error="'key' is required.")

        # Desfazer por tool é pedido do Senhor: vira correção no core (RR-06).
        found = self._store.deprecate(key, source="user")
        if found:
            return RuntimeResult(
                success=True,
                output=f"Fact '{key}' has been deprecated.",
                metadata={"key": key, "deprecated": True},
            )
        return RuntimeResult(
            success=False,
            error=f"Fact '{key}' not found in the store.",
            metadata={"key": key, "deprecated": False},
        )


# ---------------------------------------------------------------------------
# InspectEnvironmentTool
# ---------------------------------------------------------------------------


class InspectEnvironmentTool:
    """
    Capture a hardware telemetry snapshot (Sphere 3 — system_environment).

    Tool name: ``inspect_environment``

    Parameters:
        (none)  — No input parameters required.

    Returns:
        RAM free/total, CPU load, display mode, GPU name, headroom safety flag.
    """

    TOOL_NAME = "inspect_environment"
    name = TOOL_NAME
    description = "Snapshot the machine's RAM, CPU load, display and GPU."
    input_schema = {"type": "object", "properties": {}}
    read_only = True

    def __init__(self, monitor: Any | None = None) -> None:
        if monitor is None:
            from orion.runtime.environment import EnvironmentMonitor

            self._monitor = EnvironmentMonitor()
        else:
            self._monitor = monitor

    def supports(self, name: str) -> bool:
        return name == self.TOOL_NAME

    def execute(self, params: dict[str, Any]) -> RuntimeResult:  # noqa: ARG002
        telemetry = self._monitor.snapshot()

        headroom_icon = "✔" if telemetry.headroom_safe else "!"
        gpu_line = f"GPU      : {telemetry.gpu_name}" if telemetry.gpu_name else "GPU      : not detected"

        output = (
            f"[System Environment Snapshot]\n"
            f"RAM free : {telemetry.ram_free_gb:.2f} GB / {telemetry.ram_total_gb:.2f} GB total\n"
            f"CPU load : {telemetry.cpu_load_percent:.1f}%\n"
            f"Display  : {telemetry.display_mode}\n"
            f"{gpu_line}\n"
            f"Browser  : {headroom_icon} {'safe' if telemetry.headroom_safe else 'BLOCKED (< 1.5 GB free RAM)'}"
        )

        return RuntimeResult(
            success=True,
            output=output,
            metadata={
                "ram_free_gb": telemetry.ram_free_gb,
                "ram_total_gb": telemetry.ram_total_gb,
                "cpu_load_percent": telemetry.cpu_load_percent,
                "display_mode": telemetry.display_mode,
                "headroom_safe": telemetry.headroom_safe,
            },
        )
