"""Cota de requisições por dia UTC, por origem e por provedor (ADR-056, v0.5.4 Sprint 2).

O ``BudgetGuard`` conta dólares; modelos ``:free`` do OpenRouter custam zero e são limitados por
**requisição**: 20 por minuto e, por dia UTC, 1000 (conta com 10 créditos comprados) ou 50. A
``RequestQuota`` conta cada tentativa **antes** da rede (tentativas falhas também contam no
OpenRouter) e recusa com :class:`QuotaExhausted` quando a reserva da origem acabou.

Reservas (padrão 300 interativo, 600 missão, 100 fundo): cada grupo tem a sua; o que o teto tem
acima da soma das reservas é livre para qualquer grupo; depois das 18h UTC o que sobrou de uma
reserva também vira livre. O teto vem do ``GET /api/v1/key`` (sem registrar a chave), lido na
partida do daemon e a cada 6 h; sem leitura, vale ``fallback_limit`` e a missão não liga.

O limite por minuto é uma janela deslizante gravada no banco, então vale entre processos (TUI e
daemon). Brave (mês) e Google Places (dia) são contados aqui também, por ``provider``.

Banco: ``~/.orion/quota.db`` (0600, WAL, SQL parametrizado).
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import sqlite3
import threading
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

logger = logging.getLogger(__name__)

Pool = Literal["interactive", "mission", "background"]
POOLS: tuple[Pool, ...] = ("interactive", "mission", "background")

#: Origem do ledger/sessão -> grupo de reserva.
ORIGIN_POOL: dict[str, Pool] = {
    "user": "interactive",
    "telegram": "interactive",
    "daemon": "interactive",
    "subagent": "interactive",
    "mission": "mission",
    "cron": "mission",
    "loop": "mission",
    "memory": "background",
    "classifier": "background",
}

DEFAULT_RESERVES: dict[str, int] = {"interactive": 300, "mission": 600, "background": 100}
DEFAULT_PER_MINUTE = 20
FREE_TIER_DAILY = 50
PAID_TIER_DAILY = 1000
#: Hora UTC a partir da qual a sobra de uma reserva vira livre.
RELEASE_HOUR_UTC = 18
#: Releitura do ``/api/v1/key``.
KEY_REFRESH_S = 6 * 3600
OPENROUTER = "openrouter"
KEY_ENDPOINT = "https://openrouter.ai/api/v1/key"

_SCHEMA = """
CREATE TABLE IF NOT EXISTS usage (
    day TEXT NOT NULL,
    provider TEXT NOT NULL,
    origin TEXT NOT NULL,
    pool TEXT NOT NULL,
    count INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (day, provider, origin)
);
CREATE TABLE IF NOT EXISTS recent (
    provider TEXT NOT NULL,
    at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_recent ON recent(provider, at);
CREATE TABLE IF NOT EXISTS meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
"""


class QuotaExhausted(Exception):
    """A reserva da origem (ou o teto do provedor) acabou: a requisição não sai."""

    def __init__(self, origin: str, provider: str, used: int, cap: int, detail: str = "") -> None:
        self.origin = origin
        self.provider = provider
        self.used = used
        self.cap = cap
        message = f"cota de requisições esgotada para '{origin}' em {provider}: {used}/{cap}"
        super().__init__(f"{message} ({detail})" if detail else message)


@dataclass(frozen=True)
class KeyLimits:
    """O que o ``/api/v1/key`` disse (sem a chave)."""

    is_free_tier: bool
    daily_limit: int
    usage: float | None = None
    credit_limit: float | None = None
    read_at: str = ""


@dataclass
class QuotaSnapshot:
    """Uso do dia para ``/doctor``, ``/status`` e o relatório da missão."""

    day: str
    limit: int
    limit_known: bool
    used: int
    by_pool: dict[str, int] = field(default_factory=dict)
    by_origin: dict[str, int] = field(default_factory=dict)
    reserves: dict[str, int] = field(default_factory=dict)
    brave_month: int = 0
    brave_cap: int = 0
    places_today: int = 0
    places_cap: int = 0

    def lines(self) -> list[str]:
        head = f"{self.used}/{self.limit} req hoje (UTC)" + ("" if self.limit_known else " · teto não lido")
        pools = " · ".join(f"{p} {self.by_pool.get(p, 0)}/{self.reserves.get(p, 0)}" for p in POOLS)
        out = [head, pools]
        if self.by_origin:
            out.append("por origem: " + ", ".join(f"{k} {v}" for k, v in sorted(self.by_origin.items())))
        if self.brave_cap:
            out.append(f"Brave {self.brave_month}/{self.brave_cap} no mês")
        if self.places_cap:
            out.append(f"Places {self.places_today}/{self.places_cap} hoje")
        return out


def pool_of(origin: str) -> Pool:
    return ORIGIN_POOL.get(origin, "background")


def is_free_model(provider: str, model_id: str) -> bool:
    """Só modelos ``:free`` do OpenRouter entram no limite diário de requisições."""
    return provider == OPENROUTER and model_id.endswith(":free")


def _utcnow() -> datetime:
    return datetime.now(UTC)


class RequestQuota:
    """Contador persistente com reservas por grupo e limite por minuto (ADR-056)."""

    def __init__(
        self,
        db_path: Path,
        *,
        reserves: dict[str, int] | None = None,
        per_minute: int = DEFAULT_PER_MINUTE,
        fallback_limit: int = PAID_TIER_DAILY,
        brave_monthly_cap: int = 900,
        places_daily_cap: int = 0,
        clock: Callable[[], datetime] = _utcnow,
        wall: Callable[[], float] = time.time,
        sleep: Callable[[float], Awaitable[Any]] = asyncio.sleep,
    ) -> None:
        self._path = Path(db_path)
        self.reserves: dict[str, int] = {p: int((reserves or DEFAULT_RESERVES).get(p, DEFAULT_RESERVES[p])) for p in POOLS}
        self.per_minute = max(1, per_minute)
        self.fallback_limit = fallback_limit
        self.brave_monthly_cap = brave_monthly_cap
        self.places_daily_cap = places_daily_cap
        self._clock = clock
        self._wall = wall
        self._sleep = sleep
        self._lock = threading.RLock()
        self._path.parent.mkdir(parents=True, exist_ok=True)
        if not self._path.exists():
            os.close(os.open(self._path, os.O_CREAT | os.O_WRONLY, 0o600))
        os.chmod(self._path, 0o600)
        self._db = sqlite3.connect(str(self._path), check_same_thread=False, timeout=10.0, isolation_level=None)
        self._db.execute("PRAGMA journal_mode=WAL")
        self._db.executescript(_SCHEMA)

    def close(self) -> None:
        with self._lock:
            self._db.close()

    # ── Teto diário ──

    def _meta(self, key: str) -> str | None:
        row = self._db.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
        return str(row[0]) if row else None

    def _set_meta(self, key: str, value: str) -> None:
        self._db.execute("INSERT OR REPLACE INTO meta (key, value) VALUES (?, ?)", (key, value))

    def limits(self) -> KeyLimits | None:
        """Última leitura do ``/api/v1/key`` (None se nunca lido)."""
        with self._lock:
            raw = self._meta("key_limits")
        if not raw:
            return None
        try:
            data = json.loads(raw)
            return KeyLimits(**data)
        except (ValueError, TypeError):
            return None

    def store_limits(self, limits: KeyLimits) -> None:
        with self._lock:
            self._set_meta("key_limits", json.dumps(limits.__dict__))

    def limits_stale(self, max_age_s: float = KEY_REFRESH_S) -> bool:
        current = self.limits()
        if current is None or not current.read_at:
            return True
        try:
            read = datetime.fromisoformat(current.read_at)
        except ValueError:
            return True
        return (self._clock() - read).total_seconds() >= max_age_s

    @property
    def daily_limit(self) -> int:
        current = self.limits()
        return current.daily_limit if current is not None else self.fallback_limit

    @property
    def limit_known(self) -> bool:
        return self.limits() is not None

    def effective_reserves(self) -> dict[str, int]:
        """Reservas escaladas para caber no teto (com 50/dia, cada grupo fica com a proporção)."""
        limit = self.daily_limit
        total = sum(self.reserves.values())
        if total <= limit or total == 0:
            return dict(self.reserves)
        return {str(p): (self.reserves[p] * limit) // total for p in POOLS}

    # ── Contagem ──

    def _day(self) -> str:
        return self._clock().strftime("%Y-%m-%d")

    def _used_by_pool(self, day: str, provider: str) -> dict[str, int]:
        rows = self._db.execute(
            "SELECT pool, SUM(count) FROM usage WHERE day = ? AND provider = ? GROUP BY pool", (day, provider)
        ).fetchall()
        return {str(r[0]): int(r[1] or 0) for r in rows}

    def _check_daily(self, origin: str, used: dict[str, int]) -> None:
        pool = pool_of(origin)
        limit = self.daily_limit
        total = sum(used.values())
        if total >= limit:
            raise QuotaExhausted(origin, OPENROUTER, total, limit, "teto diário da conta")
        reserves = self.effective_reserves()
        mine = used.get(pool, 0)
        if mine < reserves[pool]:
            return
        if self._clock().hour >= RELEASE_HOUR_UTC:
            return  # depois das 18h UTC a sobra das outras reservas é livre (total < limite)
        free = max(0, limit - sum(reserves.values()))
        overflow = sum(max(0, used.get(p, 0) - reserves[p]) for p in POOLS)
        if overflow < free:
            return
        raise QuotaExhausted(origin, OPENROUTER, mine, reserves[pool], f"reserva '{pool}'")

    def _bump(self, day: str, provider: str, origin: str) -> None:
        self._db.execute(
            "INSERT INTO usage (day, provider, origin, pool, count) VALUES (?, ?, ?, ?, 1) "
            "ON CONFLICT(day, provider, origin) DO UPDATE SET count = count + 1",
            (day, provider, origin, pool_of(origin)),
        )

    def _try_admit(self, origin: str, provider: str, model_id: str) -> float:
        """Conta a requisição e devolve 0, ou devolve quantos segundos esperar (minuto cheio)."""
        free = is_free_model(provider, model_id)
        now = self._wall()
        with self._lock:
            self._db.execute("BEGIN IMMEDIATE")
            try:
                day = self._day()
                if free:
                    self._check_daily(origin, self._used_by_pool(day, provider))
                    self._db.execute("DELETE FROM recent WHERE provider = ? AND at <= ?", (provider, now - 60.0))
                    rows = self._db.execute(
                        "SELECT at FROM recent WHERE provider = ? ORDER BY at", (provider,)
                    ).fetchall()
                    if len(rows) >= self.per_minute:
                        self._db.execute("COMMIT")
                        return max(0.05, float(rows[0][0]) + 60.0 - now)
                    self._db.execute("INSERT INTO recent (provider, at) VALUES (?, ?)", (provider, now))
                self._bump(day, provider, origin)
                self._db.execute("COMMIT")
            except BaseException:
                self._db.execute("ROLLBACK")
                raise
        return 0.0

    async def admit(self, origin: str, provider: str, model_id: str, *, max_wait_s: float = 120.0) -> None:
        """Antes da rede: conta a requisição; espera o minuto virar; ``QuotaExhausted`` sem saldo."""
        waited = 0.0
        while True:
            wait = self._try_admit(origin, str(provider), model_id)
            if wait <= 0:
                return
            if waited + wait > max_wait_s:
                raise QuotaExhausted(origin, str(provider), self.per_minute, self.per_minute, "limite por minuto")
            await self._sleep(wait)
            waited += wait

    # ── Brave (mês) e Places (dia) ──

    def count_month(self, provider: str) -> int:
        prefix = self._clock().strftime("%Y-%m-")
        with self._lock:
            row = self._db.execute(
                "SELECT SUM(count) FROM usage WHERE provider = ? AND day LIKE ?", (provider, prefix + "%")
            ).fetchone()
        return int(row[0] or 0) if row else 0

    def count_today(self, provider: str, origin: str | None = None) -> int:
        sql = "SELECT SUM(count) FROM usage WHERE provider = ? AND day = ?"
        params: list[Any] = [provider, self._day()]
        if origin is not None:
            sql += " AND origin = ?"
            params.append(origin)
        with self._lock:
            row = self._db.execute(sql, params).fetchone()
        return int(row[0] or 0) if row else 0

    def record(self, provider: str, origin: str = "tool", n: int = 1) -> None:
        """Conta uma requisição a um provedor sem reserva (Brave, Places)."""
        with self._lock:
            day = self._day()
            for _ in range(max(0, n)):
                self._bump(day, provider, origin)

    def take_places(self, origin: str = "tool") -> None:
        """Google Places: teto diário (0 = desligado); conta antes da rede."""
        used = self.count_today("google_places")
        if used >= self.places_daily_cap:
            raise QuotaExhausted(origin, "google_places", used, self.places_daily_cap, "teto diário")
        self.record("google_places", origin)

    def import_month(self, provider: str, count: int) -> None:
        """Migra um contador antigo (``search_usage.json``) para o mês corrente, uma vez."""
        if count <= 0 or self.count_month(provider) > 0:
            return
        self.record(provider, "import", count)

    # ── Leitura ──

    def snapshot(self) -> QuotaSnapshot:
        day = self._day()
        with self._lock:
            pools = self._used_by_pool(day, OPENROUTER)
            rows = self._db.execute(
                "SELECT origin, count FROM usage WHERE day = ? AND provider = ?", (day, OPENROUTER)
            ).fetchall()
        return QuotaSnapshot(
            day=day,
            limit=self.daily_limit,
            limit_known=self.limit_known,
            used=sum(pools.values()),
            by_pool=pools,
            by_origin={str(r[0]): int(r[1]) for r in rows},
            reserves=self.effective_reserves(),
            brave_month=self.count_month("brave"),
            brave_cap=self.brave_monthly_cap,
            places_today=self.count_today("google_places"),
            places_cap=self.places_daily_cap,
        )

    def used_by_origin(self, origin: str) -> int:
        """Requisições de modelo de *origin* hoje, em qualquer provedor (orçamento da missão)."""
        with self._lock:
            row = self._db.execute(
                "SELECT SUM(count) FROM usage WHERE day = ? AND origin = ? AND provider NOT IN (?, ?)",
                (self._day(), origin, "brave", "google_places"),
            ).fetchone()
        return int(row[0] or 0) if row else 0


class QuotaMonthlyCounter:
    """Contador mensal da Brave sobre a ``RequestQuota`` (mesma interface do ``MonthlyCounter``)."""

    def __init__(self, quota: RequestQuota, provider: str = "brave", cap: int | None = None) -> None:
        self._quota = quota
        self._provider = provider
        self.cap = quota.brave_monthly_cap if cap is None else cap

    def used(self) -> int:
        return self._quota.count_month(self._provider)

    def exhausted(self) -> bool:
        return self.used() >= self.cap

    def add(self, n: int = 1) -> int:
        self._quota.record(self._provider, "tool", n)
        return self.used()


def parse_key_response(payload: Any, *, now: datetime | None = None) -> KeyLimits | None:
    """``{"data": {"is_free_tier": bool, "usage": ..., "limit": ...}}`` -> :class:`KeyLimits`."""
    data = payload.get("data") if isinstance(payload, dict) else None
    if not isinstance(data, dict) or not isinstance(data.get("is_free_tier"), bool):
        return None
    free_tier = bool(data["is_free_tier"])
    usage = data.get("usage")
    limit = data.get("limit")
    return KeyLimits(
        is_free_tier=free_tier,
        daily_limit=FREE_TIER_DAILY if free_tier else PAID_TIER_DAILY,
        usage=float(usage) if isinstance(usage, int | float) else None,
        credit_limit=float(limit) if isinstance(limit, int | float) else None,
        read_at=(now or _utcnow()).isoformat(),
    )


async def fetch_key_limits(api_key: str, *, http: Any = None, timeout_s: float = 10.0) -> KeyLimits | None:
    """Lê o ``/api/v1/key`` (custo zero). Nunca registra a chave; falha vira None."""
    import httpx

    client = http or httpx.AsyncClient()
    try:
        resp = await client.get(KEY_ENDPOINT, headers={"Authorization": f"Bearer {api_key}"}, timeout=timeout_s)
        if resp.status_code != 200:
            logger.warning("quota: /api/v1/key recusado: HTTP %s", resp.status_code)
            return None
        return parse_key_response(resp.json())
    except (httpx.HTTPError, ValueError) as exc:
        logger.warning("quota: /api/v1/key falhou: %s", type(exc).__name__)
        return None
    finally:
        if http is None:
            await client.aclose()


async def refresh_limits(quota: RequestQuota, api_key: str | None, *, http: Any = None, force: bool = False) -> KeyLimits | None:
    """Relê o teto se a leitura tem mais de 6 h (ou *force*)."""
    if not api_key or (not force and not quota.limits_stale()):
        return quota.limits()
    limits = await fetch_key_limits(api_key, http=http)
    if limits is not None:
        quota.store_limits(limits)
    return limits or quota.limits()


def open_quota(home: Path, settings: Any = None, **kwargs: Any) -> RequestQuota:
    """``RequestQuota`` com os valores de ``settings.quota``/``settings.web`` (Settings efetivos)."""
    q = getattr(settings, "quota", None)
    web = getattr(settings, "web", None)
    return RequestQuota(
        home / "quota.db",
        reserves=dict(q.reserves) if q is not None else None,
        per_minute=q.per_minute if q is not None else DEFAULT_PER_MINUTE,
        fallback_limit=q.fallback_limit if q is not None else PAID_TIER_DAILY,
        brave_monthly_cap=web.brave_monthly_cap if web is not None else 900,
        places_daily_cap=q.places_daily_cap if q is not None else 0,
        **kwargs,
    )
