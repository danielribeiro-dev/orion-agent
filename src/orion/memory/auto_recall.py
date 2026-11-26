"""
O.R.I.O.N — Auto-Recall (v0.5.0 Sprint 3, CA-03/DoD "recall dentro de 1500 tokens")

Liga o ``HybridRetriever`` (BM25 + vetorial, RRF) e o ``FactsStore`` ao turno: antes de cada
pedido, recupera fatos e episódios relevantes e devolve um bloco curto para o engine anexar
como dado (nunca instrução). Depois do turno, indexa o par pedido/resposta no vector store.

Degrada em silêncio: sem ``fastembed``/modelo, cai no BM25; qualquer falha desliga só o
recall (o turno nunca falha por memória). ``ORION_RECALL=0`` desliga tudo.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import re
import unicodedata
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from orion.memory.facts_store import FactsStore
from orion.memory.hybrid_retriever import HybridRetriever
from orion.memory.models import FactStatus, HybridSearchResult, TimelineRecord, VectorRecord
from orion.memory.timeline import TimelineManager
from orion.memory.vector_store import EmbeddingModelUnavailable, VectorStore

logger = logging.getLogger(__name__)

RECALL_TOKEN_BUDGET = 1_500
_FACTS_SHARE = 0.4
_SNIPPET_CHARS = 300
_WORD = re.compile(r"[^\W_]{3,}", re.UNICODE)
_CHARS_PER_TOKEN = 4

VectorFactory = Callable[[Path], VectorStore]

_MIN_SNIPPET_WORDS = 5
_MIN_TERM_LEN = 4
# Prompts de comando (slash/skills) não são conhecimento: não voltam como "memória".
_COMMAND_PROMPTS = ("destile a solução", "distill the solution")


def _terms(text: str) -> set[str]:
    return {w for w in _WORD.findall(text.lower()) if len(w) >= _MIN_TERM_LEN}


def _is_noise(text: str, query: str) -> bool:
    """Descarta recall curto demais, de prompt de comando ou com pouca sobreposição com o pedido."""
    flat = " ".join(text.split())
    if len(flat.split()) < _MIN_SNIPPET_WORDS:
        return True
    if flat.lower().startswith(_COMMAND_PROMPTS):
        return True
    wanted = _terms(query)
    if not wanted:
        return False
    need = 2 if len(wanted) >= 3 else 1
    return len(wanted & _terms(flat)) < need


def _tokens(text: str) -> int:
    return max(1, len(text) // _CHARS_PER_TOKEN)


def fts_query(text: str, max_terms: int = 12) -> str:
    """Texto livre -> consulta FTS5 segura (termos entre aspas unidos por OR)."""
    seen: dict[str, None] = {}
    for word in _WORD.findall(text.lower()):
        seen.setdefault(word, None)
        if len(seen) >= max_terms:
            break
    return " OR ".join(f'"{w}"' for w in seen)


class _SafeTimeline:
    """Fachada do ``TimelineManager`` cuja busca léxica aceita texto livre."""

    def __init__(self, inner: TimelineManager) -> None:
        self._inner = inner

    async def search_lexical(self, query: str, limit: int = 20) -> list[TimelineRecord]:
        safe = fts_query(query)
        return await self._inner.search_lexical(safe, limit=limit) if safe else []


# ── Correções do Senhor (RR-06) ─────────────────────────────────────────────

#: Trechos anteriores a um desfazer não voltam ao auto-recall por 30 dias.
UNDONE_DAYS = 30
Undone = list[tuple[re.Pattern[str], datetime]]


def _fold_text(text: str) -> str:
    decomposed = unicodedata.normalize("NFKD", text.lower())
    return "".join(c for c in decomposed if not unicodedata.combining(c))


def _aware(moment: datetime) -> datetime:
    return moment if moment.tzinfo is not None else moment.replace(tzinfo=UTC)


def undone_patterns(facts: FactsStore | None, *, days: int = UNDONE_DAYS) -> Undone:
    """Valores que o Senhor desfez (palavra inteira, sem acento nem caixa) e quando."""
    if facts is None:
        return []
    since = (datetime.now(UTC) - timedelta(days=days)).isoformat()
    try:
        corrections = facts.corrections(since)
    except Exception as exc:  # noqa: BLE001 - memória nunca derruba o recall
        logger.info("AutoRecall: correções indisponíveis (%s).", exc)
        return []
    out: Undone = []
    for fact in corrections:
        value = " ".join(_fold_text(fact.value).split())
        if len(value) < 3:
            continue  # "ok", "s": casaria com tudo
        pattern = re.compile(r"(?<!\w)" + re.escape(value) + r"(?!\w)")
        out.append((pattern, _aware(fact.updated_at)))
    return out


def is_superseded(text: str, when: datetime | None, undone: Undone) -> bool:
    """O trecho cita um valor desfeito e é anterior ao desfazer (ou sem data)."""
    if not undone:
        return False
    folded = " ".join(_fold_text(text).split())
    moment = _aware(when) if when is not None else None
    return any(pattern.search(folded) and (moment is None or moment <= at) for pattern, at in undone)


class AutoRecall:
    """Recall por turno e indexação pós-turno."""

    def __init__(
        self,
        db_path: Path,
        facts: FactsStore | None,
        *,
        enabled: bool = True,
        token_budget: int = RECALL_TOKEN_BUDGET,
        timeout_s: float = 8.0,
        vector_factory: VectorFactory | None = None,
    ) -> None:
        self._db_path = db_path
        self._facts = facts
        self._enabled = enabled
        self._budget = token_budget
        self._timeout = timeout_s
        self._vector_factory = vector_factory or (lambda path: VectorStore(path))
        self._model: Any = None  # modelo de embeddings reaproveitado entre turnos
        self._semantic = True
        self._notice: str | None = None
        self._notice_given = False
        self.last_refs: list[str] = []
        """Ids do que o último recall trouxe (o transcript guarda só isto, M-07)."""
        self.project: str | None = None
        #: Org do workspace de negócio (ADR-060).
        self.org: str | None = None
        """Escopo ``project`` dos fatos (os de outros projetos ficam de fora)."""

    @property
    def enabled(self) -> bool:
        return self._enabled

    def _disable_semantic(self, exc: Exception) -> None:
        """Desliga a busca vetorial; se faltar o modelo, prepara um aviso único (ADR-040)."""
        self._semantic = False
        if isinstance(exc, EmbeddingModelUnavailable) and not self._notice_given:
            self._notice = (
                "Memória semântica desligada: o modelo de embeddings não está instalado e o "
                "ORION não baixa nada sem pedir. Busca por palavras (BM25) segue ativa. "
                "Instale com /memory model install."
            )

    def enable_semantic(self) -> None:
        """Religa a busca vetorial (ex.: depois de ``/memory model install``)."""
        self._semantic = True
        self._model = None

    def take_notice(self) -> str | None:
        """Aviso pendente para o Senhor, entregue uma única vez por sessão."""
        notice, self._notice = self._notice, None
        if notice is not None:
            self._notice_given = True
        return notice

    # ── Recall ──

    async def recall(self, query: str, session_id: str = "", exclude: frozenset[int] = frozenset()) -> str:
        """Bloco de memória relevante (<= orçamento) ou ``""``; *exclude*: fatos já no core."""
        self.last_refs = []
        if not self._enabled or not query.strip():
            return ""
        try:
            return await asyncio.wait_for(self._recall(query, session_id, exclude), self._timeout)
        except Exception as exc:  # noqa: BLE001 - memória nunca derruba o turno
            logger.warning("AutoRecall: recall indisponível (%s).", exc)
            return ""

    def _fact_lines(self, query: str, budget: int, exclude: frozenset[int] = frozenset()) -> list[str]:
        """Fatos vigentes por FTS5 (ADR-050 §6), fora os que já estão no core."""
        if self._facts is None:
            return []
        scope_refs = tuple(r for r in (self.project, self.org) if r)
        lines: list[str] = []
        used = 0
        for fact in self._facts.search_text(query, limit=20, scope_refs=scope_refs):
            if fact.status == FactStatus.DEPRECATED or (fact.id is not None and fact.id in exclude):
                continue
            line = f"- [fato {fact.status.value}] {fact.key} = {fact.value}"[:_SNIPPET_CHARS]
            cost = _tokens(line)
            if used + cost > budget:
                break
            lines.append(line)
            used += cost
            self.last_refs.append(f"fact:{fact.id}")
        return lines

    async def _recall(self, query: str, session_id: str, exclude: frozenset[int] = frozenset()) -> str:
        fact_budget = int(self._budget * _FACTS_SHARE)
        fact_lines = self._fact_lines(query, fact_budget, exclude)
        remaining = self._budget - sum(_tokens(line) for line in fact_lines)

        episodes: list[str] = []
        if self._db_path.parent.is_dir() and remaining > 0:
            episodes = await self._episodes(query, session_id, remaining)
        if not fact_lines and not episodes:
            return ""
        return "\n".join(["Memória relevante (recuperada automaticamente):", *fact_lines, *episodes])

    async def retrieve(
        self, query: str, limit: int = 10, token_budget: int | None = None
    ) -> HybridSearchResult:
        """Busca híbrida (BM25 + vetorial; só BM25 se não houver embeddings).

        Mesma assinatura do ``HybridRetriever.retrieve``: serve de retriever ao tool ``recall``.
        """
        budget = token_budget if token_budget is not None else self._budget
        timeline = TimelineManager(self._db_path)
        vectors: VectorStore | None = None
        try:
            await timeline.initialize()
            retriever_vectors: Any = _NoVectors()
            if self._semantic:
                vectors = self._vector_factory(self._db_path)
                if self._model is not None:
                    vectors._model = self._model  # noqa: SLF001 - evita recarregar o ONNX a cada turno
                await vectors.initialize()
                retriever_vectors = vectors
            safe: Any = _SafeTimeline(timeline)
            try:
                result = await HybridRetriever(safe, retriever_vectors, token_budget=budget).retrieve(
                    query, limit=limit, token_budget=budget
                )
            except Exception as exc:  # noqa: BLE001 - sem modelo de embeddings: só BM25
                logger.info("AutoRecall: busca vetorial indisponível (%s); usando BM25.", exc)
                self._disable_semantic(exc)
                result = await HybridRetriever(safe, _NoVectors(), token_budget=budget).retrieve(  # type: ignore[arg-type]
                    query, limit=limit, token_budget=budget
                )
            if vectors is not None and getattr(vectors, "_model", None) is not None:
                self._model = vectors._model  # noqa: SLF001
            return result
        finally:
            await _close(timeline)
            if vectors is not None:
                await _close(vectors)

    async def _episodes(self, query: str, session_id: str, budget: int) -> list[str]:
        result = await self.retrieve(query, limit=10, token_budget=budget)
        undone = undone_patterns(self._facts)
        lines: list[str] = []
        used = 0
        for record in result.records:
            when: datetime | None
            if isinstance(record, TimelineRecord):
                if record.session_id == session_id or record.event_type == "day_marker":
                    continue
                text, tag, ref, when = record.content, "histórico", f"timeline:{record.id}", record.timestamp
            else:
                if session_id and record.metadata.get("session_id") == session_id:
                    continue
                text, tag, ref, when = record.text, "episódio", f"vector:{record.id}", record.created_at
            if _is_noise(text, query) or is_superseded(text, when, undone):
                continue
            line = f"- [{tag}] " + " ".join(text.split())[:_SNIPPET_CHARS]
            cost = _tokens(line)
            if used + cost > budget:
                break
            lines.append(line)
            used += cost
            self.last_refs.append(ref)
        return lines

    # ── Indexação ──

    async def remember(self, text: str, session_id: str) -> None:
        """Indexa o par pedido/resposta para recalls futuros (best effort)."""
        if not self._enabled or not self._semantic or not text.strip():
            return
        vectors = self._vector_factory(self._db_path)
        try:
            if self._model is not None:
                vectors._model = self._model  # noqa: SLF001
            await vectors.initialize()
            await vectors.add(text[:2000], metadata={"session_id": session_id})
            self._model = getattr(vectors, "_model", None)
        except Exception as exc:  # noqa: BLE001
            logger.info("AutoRecall: indexação vetorial desligada (%s).", exc)
            self._disable_semantic(exc)
        finally:
            await _close(vectors)


async def _close(store: Any) -> None:
    """Fecha o store mesmo com o banco corrompido (uma thread aiosqlite aberta trava o processo)."""
    try:
        await store.close()
    except Exception:  # noqa: BLE001
        conn = getattr(store, "_conn", None)
        if conn is not None:
            with contextlib.suppress(Exception):
                await conn.close()
            store._conn = None  # noqa: SLF001


class _NoVectors:
    """Substituto sem embeddings (apenas BM25)."""

    async def search_semantic(self, query: str, limit: int = 20) -> list[VectorRecord]:  # noqa: ARG002
        return []
