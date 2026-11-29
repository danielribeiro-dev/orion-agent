"""Catálogo vivo do OpenRouter (ADR-053, v0.5.3 Sprint 4.1).

O registro estático (``registry.py``) envelhece: modelos saem do OpenRouter e IDs mudam de formato
(``claude-haiku-5.5`` com ponto). Este módulo lê o catálogo público
``https://openrouter.ai/api/v1/models`` (sem chave, sem nenhum dado do Senhor), guarda uma cópia em
``~/.orion/cache/openrouter-models.json`` e responde três perguntas:

* ``status(id)``: ``ok`` (está no catálogo), ``gone`` (saiu de um catálogo recente) ou ``unknown``
  (sem catálogo recente, ou ID que não é do OpenRouter).
* ``spec_for(id)``: ``ModelSpec`` dinâmico para um ID citado nos settings que o registro não conhece.
* ``mark_gone(id)``: o provider respondeu "ID inválido"; vale até o próximo catálogo.

Nunca levanta exceção para quem chama: catálogo é dica, não dependência. A renovação roda no máximo
uma vez por dia, numa thread de fundo, e nunca atrasa a partida da TUI.
"""

from __future__ import annotations

import json
import logging
import os
import tempfile
import threading
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Literal

from orion.gateway.models import ComplexityTier, ModelSpec, ProviderName

logger = logging.getLogger(__name__)

CATALOG_URL = "https://openrouter.ai/api/v1/models"
#: Renovação no máximo uma vez a cada 24 h.
REFRESH_AFTER = timedelta(hours=24)
#: Catálogo mais velho que isso não serve para declarar um ID ``gone``.
TRUST_WINDOW = timedelta(days=7)
FETCH_TIMEOUT_S = 10.0

CatalogStatus = Literal["ok", "gone", "unknown"]
Fetcher = Callable[[], list[dict[str, Any]]]


@dataclass(frozen=True)
class CatalogEntry:
    """O que o ORION usa de cada modelo do catálogo."""

    id: str
    input_m: float
    output_m: float
    context: int
    tools: bool
    json: bool
    created: int = 0

    @property
    def is_free(self) -> bool:
        return self.id.endswith(":free") or (self.input_m == 0.0 and self.output_m == 0.0)


def _price_m(value: Any) -> float:
    """Preço por token (string do OpenRouter) -> USD por milhão; inválido vira 0."""
    try:
        return round(float(value) * 1_000_000, 6)
    except (TypeError, ValueError):
        return 0.0


def parse_models(data: list[dict[str, Any]]) -> dict[str, CatalogEntry]:
    """Converte a lista ``data`` do endpoint em entradas; itens malformados são ignorados."""
    entries: dict[str, CatalogEntry] = {}
    for item in data:
        if not isinstance(item, dict):
            continue
        model_id = item.get("id")
        if not isinstance(model_id, str) or not model_id:
            continue
        pricing = item.get("pricing") or {}
        params = item.get("supported_parameters") or []
        entries[model_id] = CatalogEntry(
            id=model_id,
            input_m=_price_m(pricing.get("prompt")),
            output_m=_price_m(pricing.get("completion")),
            context=int(item.get("context_length") or 0),
            tools="tools" in params,
            json="response_format" in params or "structured_outputs" in params,
            created=int(item.get("created") or 0),
        )
    return entries


def _http_fetch() -> list[dict[str, Any]]:
    """GET público do catálogo. Sem chave, sem cabeçalho que identifique o Senhor."""
    import httpx

    response = httpx.get(
        CATALOG_URL,
        timeout=FETCH_TIMEOUT_S,
        headers={"User-Agent": "orion-agent", "Accept": "application/json"},
    )
    response.raise_for_status()
    payload = response.json()
    data = payload.get("data") if isinstance(payload, dict) else None
    if not isinstance(data, list):
        raise ValueError("catálogo sem lista 'data'")
    return data


def _is_openrouter_id(model_id: str) -> bool:
    return "/" in model_id


class ModelCatalog:
    """Cópia local do catálogo do OpenRouter, com renovação diária em segundo plano."""

    def __init__(
        self,
        path: Path,
        *,
        fetcher: Fetcher | None = None,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self.path = path
        self._fetcher = fetcher or _http_fetch
        self._clock = clock or (lambda: datetime.now(UTC))
        self._lock = threading.Lock()
        self._entries: dict[str, CatalogEntry] = {}
        self._fetched_at: datetime | None = None
        self._gone_runtime: set[str] = set()
        self._thread: threading.Thread | None = None
        self.last_error: str | None = None
        self._load()

    # ── Estado ──

    @property
    def fetched_at(self) -> datetime | None:
        return self._fetched_at

    @property
    def age(self) -> timedelta | None:
        return None if self._fetched_at is None else self._clock() - self._fetched_at

    @property
    def trusted(self) -> bool:
        """Há um catálogo com menos de 7 dias para julgar IDs."""
        age = self.age
        return age is not None and age <= TRUST_WINDOW and bool(self._entries)

    def __len__(self) -> int:
        return len(self._entries)

    def entry(self, model_id: str) -> CatalogEntry | None:
        with self._lock:
            return self._entries.get(model_id)

    def status(self, model_id: str) -> CatalogStatus:
        """``ok``, ``gone`` ou ``unknown`` (ver docstring do módulo)."""
        if not _is_openrouter_id(model_id):
            return "unknown"
        with self._lock:
            if model_id in self._gone_runtime:
                return "gone"
            if model_id in self._entries:
                return "ok"
        return "gone" if self.trusted else "unknown"

    def mark_gone(self, model_id: str) -> None:
        """O provider recusou o ID; vale até o próximo catálogo renovado."""
        with self._lock:
            self._gone_runtime.add(model_id)

    def spec_for(self, model_id: str) -> ModelSpec | None:
        """``ModelSpec`` dinâmico de um ID do catálogo (para IDs citados nos settings)."""
        entry = self.entry(model_id)
        if entry is None:
            return None
        if entry.is_free:
            tier = ComplexityTier.BALANCED
        elif entry.output_m < 1.0:
            tier = ComplexityTier.FAST
        elif entry.output_m <= 12.0:
            tier = ComplexityTier.BALANCED
        else:
            tier = ComplexityTier.HEAVY
        return ModelSpec(
            id=entry.id,
            name=f"{entry.id} (catálogo)",
            provider=ProviderName.OPENROUTER,
            context_window=max(entry.context, 1024),
            cost_input_m=0.0 if entry.is_free else entry.input_m,
            cost_output_m=0.0 if entry.is_free else entry.output_m,
            default_tier=tier,
            supports_tool_use=entry.tools,
            supports_json=entry.json,
        )

    # ── Persistência ──

    def _load(self) -> None:
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
            fetched = datetime.fromisoformat(raw["fetched_at"])
            entries = parse_models(raw["data"])
        except FileNotFoundError:
            return
        except (OSError, ValueError, KeyError, TypeError) as exc:
            logger.info("Catálogo: cache ilegível (%s); ignorado", exc)
            return
        with self._lock:
            self._entries = entries
            self._fetched_at = fetched if fetched.tzinfo else fetched.replace(tzinfo=UTC)

    def _save(self, data: list[dict[str, Any]], fetched: datetime) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = json.dumps({"fetched_at": fetched.isoformat(), "data": data}, ensure_ascii=False)
        fd, tmp = tempfile.mkstemp(dir=self.path.parent, prefix=".catalog-", suffix=".json")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write(payload)
            os.replace(tmp, self.path)
        except OSError:
            Path(tmp).unlink(missing_ok=True)
            raise

    # ── Renovação ──

    def due(self) -> bool:
        age = self.age
        return age is None or age >= REFRESH_AFTER

    def refresh(self, *, force: bool = False) -> bool:
        """Baixa o catálogo se estiver vencido. Devolve se renovou; nunca levanta."""
        if not force and not self.due():
            return False
        try:
            data = self._fetcher()
            entries = parse_models(data)
            if not entries:
                raise ValueError("catálogo vazio")
            fetched = self._clock()
            self._save(data, fetched)
        except Exception as exc:  # rede, JSON, disco: catálogo é dica, não dependência
            self.last_error = str(exc)[:200]
            logger.info("Catálogo: renovação falhou (%s); seguindo com o cache", self.last_error)
            return False
        with self._lock:
            self._entries = entries
            self._fetched_at = fetched
            self._gone_runtime.clear()
        self.last_error = None
        logger.info("Catálogo: %d modelos do OpenRouter", len(entries))
        return True

    def start_refresh(self) -> threading.Thread | None:
        """Renova numa thread de fundo, se vencido. Nunca bloqueia quem chama."""
        if not self.due() or (self._thread is not None and self._thread.is_alive()):
            return None
        thread = threading.Thread(target=self.refresh, name="orion-catalog", daemon=True)
        self._thread = thread
        thread.start()
        return thread
