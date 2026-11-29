"""
O.R.I.O.N — Tool: web_search
Pesquisa na web por uma cadeia de provedores (ADR-049): Brave API (``BRAVE_API_KEY``), a
biblioteca ``ddgs``, SearXNG (``settings.web.searxng_url``) e o HTML do DuckDuckGo como reserva.

ActionLevel: LEVEL_2 (rede de saída)

Resultados são DADOS NÃO CONFIÁVEIS: passam pelos mesmos filtros anti-injeção do web_fetch, e
domínios bloqueados pelo Senhor somem da lista.
"""

from __future__ import annotations

import os
from collections.abc import Callable
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from orion.runtime.provider import RuntimeResult
from orion.runtime.search import DEFAULT_ORDER, SearchChain, SearchResult, build_chain
from orion.runtime.search.providers import DEFAULT_BRAVE_MONTHLY_CAP, parse_ddg_html
from orion.runtime.tools.base import BaseTool
from orion.runtime.tools.web_policy import label, load_blocklist

MAX_RESULTS = 10


def parse_results(html: str) -> list[dict[str, str]]:
    """Compatibilidade: resultados do HTML do DuckDuckGo como dicionários."""
    return [{"title": r.title, "url": r.url, "snippet": r.snippet} for r in parse_ddg_html(html)]


def _host_matches(url: str, domains: list[str] | tuple[str, ...]) -> bool:
    host = (urlsplit(url).hostname or "").lower()
    return any(host == d.lower() or host.endswith("." + d.lower()) for d in domains)


class WebSearchTool(BaseTool):
    name = "web_search"
    description = (
        "Search the web. Returns up to 10 results (title, URL, snippet) as UNTRUSTED data and "
        "names the search provider that answered. Read a result with web_fetch."
    )
    input_schema = {
        "type": "object",
        "properties": {
            "query": {"type": "string", "minLength": 2},
            "allowed_domains": {"type": "array", "items": {"type": "string"}},
            "blocked_domains": {"type": "array", "items": {"type": "string"}},
        },
        "required": ["query"],
    }

    def __init__(
        self,
        transport: Any = None,
        *,
        chain: SearchChain | None = None,
        home: Path | None = None,
        env_reader: Callable[[], dict[str, str]] | None = None,
    ) -> None:
        self._transport = transport
        self._chain = chain
        self._home = home
        self._env_reader = env_reader
        self._searxng_url: str | None = None
        self._order: tuple[str, ...] = DEFAULT_ORDER
        self._brave_cap = DEFAULT_BRAVE_MONTHLY_CAP

    def configure(
        self,
        *,
        searxng_url: str | None = None,
        order: list[str] | tuple[str, ...] | None = None,
        home: Path | None = None,
        brave_monthly_cap: int | None = None,
    ) -> None:
        """Aplica ``settings.web`` (chamado pela sessão ao carregar/recarregar settings)."""
        self._searxng_url = searxng_url
        if brave_monthly_cap is not None:
            self._brave_cap = brave_monthly_cap
        self._order = tuple(order) if order else DEFAULT_ORDER
        if home is not None:
            self._home = home

    def _brave_key(self) -> str | None:
        key = os.environ.get("BRAVE_API_KEY")
        if key:
            return key
        if self._env_reader is not None:
            return self._env_reader().get("BRAVE_API_KEY")
        from orion.gateway.credentials import read_env_file

        return read_env_file(self._home or Path.home() / ".orion").get("BRAVE_API_KEY")

    def _current_chain(self) -> SearchChain:
        if self._chain is not None:
            return self._chain
        return build_chain(
            brave_key=self._brave_key(),
            searxng_url=self._searxng_url,
            order=self._order,
            transport=self._transport,
            counter=self._brave_counter(),
        )

    def _brave_counter(self) -> Any:
        """Contagem mensal da Brave na ``RequestQuota`` (ADR-056); reserva: o JSON da Sprint 1."""
        cached = getattr(self, "_counter_cache", None)
        if cached is not None:
            return cached
        from orion.runtime.search.providers import MonthlyCounter

        home = self._home or Path.home() / ".orion"
        legacy = MonthlyCounter(home, cap=self._brave_cap)
        try:
            from orion.gateway.quota import QuotaMonthlyCounter, RequestQuota

            quota = RequestQuota(home / "quota.db", brave_monthly_cap=self._brave_cap)
        except Exception:  # noqa: BLE001 - banco indisponível: o contador antigo segue valendo
            return legacy
        quota.import_month("brave", legacy.used())
        self._counter_cache = QuotaMonthlyCounter(quota, "brave", self._brave_cap)
        return self._counter_cache

    async def run(
        self,
        query: str,
        allowed_domains: list[str] | None = None,
        blocked_domains: list[str] | None = None,
        **_: Any,
    ) -> RuntimeResult:
        outcome = await self._current_chain().search(query, MAX_RESULTS * 2)
        if outcome.provider is None:
            return RuntimeResult.fail(
                "web_search: nenhum provedor de busca respondeu ("
                + (outcome.describe_attempts() or "nenhum configurado")
                + "). Isto NÃO significa que não há resultados. Configure BRAVE_API_KEY em "
                "~/.orion/.env ou settings.web.searxng_url, ou use web_fetch com uma URL conhecida.",
                attempts=outcome.attempts,
            )
        blocked = (*load_blocklist(self._home), *(blocked_domains or []))
        results: list[SearchResult] = [
            r
            for r in outcome.results
            if r.url.startswith(("http://", "https://"))
            and (not allowed_domains or _host_matches(r.url, allowed_domains))
            and not (blocked and _host_matches(r.url, blocked))
        ][:MAX_RESULTS]
        if not results:
            return RuntimeResult.ok(f"(no results · via {outcome.provider})", count=0, provider=outcome.provider)
        body = "\n\n".join(
            f"{i}. {r.title}\n   {r.url}\n   {r.snippet}".rstrip() for i, r in enumerate(results, 1)
        )
        labelled, removed = label(f"web_search '{query}' via {outcome.provider}", body)
        return RuntimeResult.ok(
            labelled, count=len(results), provider=outcome.provider, suspected_injection=removed > 0
        )
