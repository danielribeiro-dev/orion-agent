"""RequestQuota (ADR-056, v0.5.4 Sprint 2, CA-09)."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest

from orion.gateway.quota import (
    PAID_TIER_DAILY,
    KeyLimits,
    QuotaExhausted,
    QuotaMonthlyCounter,
    RequestQuota,
    fetch_key_limits,
    is_free_model,
    open_quota,
    parse_key_response,
    pool_of,
    refresh_limits,
)

FREE = "nvidia/nemotron:free"


class Clock:
    def __init__(self, at: datetime | None = None) -> None:
        self.now = at or datetime(2026, 11, 26, 10, 0, tzinfo=UTC)
        self.wall = 1_000_000.0
        self.slept: list[float] = []

    def utc(self) -> datetime:
        return self.now

    def time(self) -> float:
        return self.wall

    async def sleep(self, seconds: float) -> None:
        self.slept.append(seconds)
        self.wall += seconds
        self.now += timedelta(seconds=seconds)


def make(tmp_path: Path, clock: Clock, **kwargs: Any) -> RequestQuota:
    return RequestQuota(tmp_path / "quota.db", clock=clock.utc, wall=clock.time, sleep=clock.sleep, **kwargs)


def test_pools_and_free_detection() -> None:
    assert pool_of("user") == pool_of("telegram") == "interactive"
    assert pool_of("mission") == pool_of("cron") == "mission"
    assert pool_of("memory") == pool_of("classifier") == pool_of("desconhecida") == "background"
    assert is_free_model("openrouter", FREE)
    assert not is_free_model("openrouter", "anthropic/claude-sonnet-4.5")
    assert not is_free_model("anthropic", "x:free")


async def test_reserve_refused_before_network(tmp_path: Path) -> None:
    clock = Clock()
    quota = make(tmp_path, clock, reserves={"interactive": 2, "mission": 3, "background": 1}, fallback_limit=6)
    for _ in range(2):
        await quota.admit("user", "openrouter", FREE)
    with pytest.raises(QuotaExhausted) as info:
        await quota.admit("telegram", "openrouter", FREE)  # mesmo grupo: interativo
    assert "interactive" in str(info.value)
    await quota.admit("mission", "openrouter", FREE)  # outra reserva segue livre
    assert quota.snapshot().by_pool == {"interactive": 2, "mission": 1}


async def test_unreserved_headroom_and_release_after_18h(tmp_path: Path) -> None:
    clock = Clock()
    quota = make(tmp_path, clock, reserves={"interactive": 1, "mission": 1, "background": 1}, fallback_limit=4)
    await quota.admit("user", "openrouter", FREE)
    await quota.admit("user", "openrouter", FREE)  # 1 livre acima da soma das reservas
    with pytest.raises(QuotaExhausted):
        await quota.admit("user", "openrouter", FREE)
    clock.now = clock.now.replace(hour=18)
    await quota.admit("user", "openrouter", FREE)  # sobra das outras reservas vira livre
    await quota.admit("mission", "openrouter", FREE)
    with pytest.raises(QuotaExhausted) as info:
        await quota.admit("memory", "openrouter", FREE)
    assert "teto diário" in str(info.value)


async def test_21st_in_minute_waits(tmp_path: Path) -> None:
    clock = Clock()
    quota = make(tmp_path, clock)
    for _ in range(20):
        await quota.admit("user", "openrouter", FREE)
    assert clock.slept == []
    await quota.admit("mission", "openrouter", FREE)  # janela compartilhada entre origens
    assert len(clock.slept) == 1 and 59 <= clock.slept[0] <= 60.1


async def test_minute_wait_has_ceiling(tmp_path: Path) -> None:
    clock = Clock()
    quota = make(tmp_path, clock, per_minute=1)
    await quota.admit("user", "openrouter", FREE)
    with pytest.raises(QuotaExhausted):
        await quota.admit("user", "openrouter", FREE, max_wait_s=5)


async def test_paid_models_only_counted(tmp_path: Path) -> None:
    clock = Clock()
    quota = make(tmp_path, clock, reserves={"interactive": 0, "mission": 0, "background": 0}, fallback_limit=1)
    for _ in range(30):
        await quota.admit("user", "openrouter", "anthropic/claude-sonnet-4.5")
    assert clock.slept == []
    assert quota.snapshot().by_origin == {"user": 30}


async def test_survives_restart_and_rolls_over_utc_day(tmp_path: Path) -> None:
    clock = Clock(datetime(2026, 11, 26, 23, 59, tzinfo=UTC))
    quota = make(tmp_path, clock, reserves={"interactive": 1, "mission": 0, "background": 0}, fallback_limit=1)
    await quota.admit("user", "openrouter", FREE)
    quota.close()
    again = make(tmp_path, clock, reserves={"interactive": 1, "mission": 0, "background": 0}, fallback_limit=1)
    with pytest.raises(QuotaExhausted):
        await again.admit("user", "openrouter", FREE)
    clock.now = datetime(2026, 11, 27, 0, 1, tzinfo=UTC)
    clock.wall += 120
    await again.admit("user", "openrouter", FREE)
    assert again.snapshot().day == "2026-11-27"


def test_reserves_scale_to_low_limit(tmp_path: Path) -> None:
    clock = Clock()
    quota = make(tmp_path, clock)
    quota.store_limits(KeyLimits(is_free_tier=True, daily_limit=50, read_at=clock.now.isoformat()))
    assert quota.daily_limit == 50 and quota.limit_known
    assert sum(quota.effective_reserves().values()) <= 50
    assert quota.effective_reserves()["mission"] == 30


def test_key_response_parsing() -> None:
    free = parse_key_response({"data": {"is_free_tier": True, "usage": 0, "limit": None}})
    assert free is not None and free.daily_limit == 50
    paid = parse_key_response({"data": {"is_free_tier": False, "usage": 1.5, "limit": 10}})
    assert paid is not None and paid.daily_limit == PAID_TIER_DAILY and paid.credit_limit == 10.0
    assert parse_key_response({"error": "x"}) is None
    assert parse_key_response([]) is None


async def test_fetch_key_never_logs_key(caplog: pytest.LogCaptureFixture) -> None:
    secret = "sk-or-v1-SEGREDO"
    seen: list[str] = []

    def ok(request: httpx.Request) -> httpx.Response:
        seen.append(request.headers["Authorization"])
        return httpx.Response(200, json={"data": {"is_free_tier": False, "usage": 0}})

    async with httpx.AsyncClient(transport=httpx.MockTransport(ok)) as http:
        limits = await fetch_key_limits(secret, http=http)
    assert limits is not None and limits.daily_limit == 1000
    assert seen == [f"Bearer {secret}"]

    def refused(request: httpx.Request) -> httpx.Response:
        return httpx.Response(401, json={})

    async with httpx.AsyncClient(transport=httpx.MockTransport(refused)) as http:
        assert await fetch_key_limits(secret, http=http) is None

    def broken(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("x")

    async with httpx.AsyncClient(transport=httpx.MockTransport(broken)) as http:
        assert await fetch_key_limits(secret, http=http) is None
    assert secret not in caplog.text


async def test_refresh_only_when_stale(tmp_path: Path) -> None:
    clock = Clock()
    quota = make(tmp_path, clock)
    calls: list[int] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(1)
        return httpx.Response(200, json={"data": {"is_free_tier": False}})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        assert await refresh_limits(quota, None, http=http) is None  # sem chave: nada
        first = await refresh_limits(quota, "k", http=http)
        assert first is not None and first.daily_limit == 1000
        assert quota.limits_stale() is False
        await refresh_limits(quota, "k", http=http)
        assert len(calls) == 1
        await refresh_limits(quota, "k", http=http, force=True)
        assert len(calls) == 2


def test_brave_month_places_and_migration(tmp_path: Path) -> None:
    clock = Clock()
    quota = make(tmp_path, clock, brave_monthly_cap=3, places_daily_cap=1)
    quota.import_month("brave", 2)
    quota.import_month("brave", 5)  # só uma vez
    counter = QuotaMonthlyCounter(quota)
    assert counter.used() == 2 and not counter.exhausted()
    counter.add()
    assert counter.exhausted()
    quota.take_places()
    with pytest.raises(QuotaExhausted):
        quota.take_places()
    snap = quota.snapshot()
    assert snap.brave_month == 3 and snap.places_today == 1
    text = "\n".join(snap.lines())
    assert "Brave 3/3" in text and "Places 1/1" in text and "teto não lido" in text


def test_open_quota_reads_settings(tmp_path: Path) -> None:
    from orion.settings.models import QuotaSettings, Settings

    settings = Settings(quota=QuotaSettings(reserves={"interactive": 5, "mission": 6, "background": 7}, per_minute=3))
    quota = open_quota(tmp_path, settings)
    assert quota.reserves == {"interactive": 5, "mission": 6, "background": 7}
    assert quota.per_minute == 3
    assert oct((tmp_path / "quota.db").stat().st_mode & 0o777) == "0o600"


async def test_session_counts_before_network(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A sessão conta a requisição free antes de chamar o provedor e recusa sem saldo."""
    from orion.tui.session import AgentSession
    from tests.unit.test_agent_session import ScriptedProvider

    monkeypatch.setenv("OPENROUTER_API_KEY", "k")
    monkeypatch.setenv("ORION_RECALL", "0")
    home = tmp_path / "home"
    home.mkdir()
    (home / "settings.json").write_text(
        json.dumps({"quota": {"reserves": {"interactive": 1, "mission": 0, "background": 0}, "fallback_limit": 1}})
    )
    provider = ScriptedProvider(["oi", "de novo"])
    session = AgentSession(workspace=tmp_path, home=home, provider_factory=lambda spec: provider, daily=False)
    session.set_model("nvidia/nemotron-3.5-super-vl:free")
    try:
        assert await session.run_turn("oi") == "oi"
        before = len(provider.requests)
        await session.run_turn("de novo")
        assert len(provider.requests) == before  # recusada antes da rede
        assert session.quota.snapshot().by_origin == {"user": 1}
    finally:
        session.shutdown()
