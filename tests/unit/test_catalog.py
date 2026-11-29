"""Catálogo vivo do OpenRouter (ADR-053, Sprint 4.1A, CA-29): cache, idade, gone, spec dinâmica."""

from __future__ import annotations

import json
import shutil
import threading
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from orion.gateway.catalog import REFRESH_AFTER, ModelCatalog, parse_models
from orion.gateway.models import ComplexityTier, ProviderName

FIXTURE = Path(__file__).resolve().parents[1] / "fixtures" / "openrouter_models_20261120.json"
SNAPSHOT_AT = datetime(2026, 11, 20, 23, 0, tzinfo=UTC)


def _data() -> list[dict[str, Any]]:
    return list(json.loads(FIXTURE.read_text(encoding="utf-8"))["data"])


class Clock:
    def __init__(self, now: datetime) -> None:
        self.now = now

    def __call__(self) -> datetime:
        return self.now


@pytest.fixture
def cached(tmp_path: Path) -> Path:
    path = tmp_path / "cache" / "openrouter-models.json"
    path.parent.mkdir()
    shutil.copy(FIXTURE, path)
    return path


def test_parse_reads_prices_context_and_capabilities() -> None:
    entries = parse_models(_data())
    haiku = entries["anthropic/claude-haiku-5.5"]
    assert (haiku.input_m, haiku.output_m, haiku.tools, haiku.json) == (0.1, 0.5, True, True)
    lightning = entries["nvidia/nemotron-3.5-lightning:free"]
    assert lightning.is_free and lightning.tools and not lightning.json
    assert parse_models([{"id": ""}, {"nope": 1}, "x"]) == {}  # type: ignore[list-item]


def test_status_with_a_recent_cache(cached: Path) -> None:
    catalog = ModelCatalog(cached, clock=Clock(SNAPSHOT_AT + timedelta(hours=1)))
    assert catalog.trusted and len(catalog) > 10
    assert catalog.status("google/gemma-4-31b-it:free") == "ok"
    assert catalog.status("google/gemini-2.0-flash") == "gone"  # aposentado
    assert catalog.status("anthropic/claude-haiku-5-5") == "gone"  # formato com hífen
    assert catalog.status("claude-haiku-5-5") == "unknown"  # nativo: não é do OpenRouter
    assert catalog.status("qwen2.5-coder:3b") == "unknown"  # local


def test_old_cache_never_declares_gone(cached: Path) -> None:
    catalog = ModelCatalog(cached, clock=Clock(SNAPSHOT_AT + timedelta(days=8)))
    assert not catalog.trusted
    assert catalog.status("google/gemini-2.0-flash") == "unknown"
    assert catalog.status("google/gemma-4-31b-it:free") == "ok"


def test_without_cache_everything_is_unknown(tmp_path: Path) -> None:
    catalog = ModelCatalog(tmp_path / "none.json")
    assert catalog.fetched_at is None and catalog.age is None and catalog.due()
    assert catalog.status("google/gemma-4-31b-it:free") == "unknown"
    assert catalog.spec_for("google/gemma-4-31b-it:free") is None


def test_corrupt_cache_is_ignored(tmp_path: Path) -> None:
    path = tmp_path / "c.json"
    path.write_text("{ not json", encoding="utf-8")
    assert len(ModelCatalog(path)) == 0


def test_mark_gone_lasts_until_the_next_refresh(cached: Path) -> None:
    clock = Clock(SNAPSHOT_AT + timedelta(days=2))
    catalog = ModelCatalog(cached, fetcher=_data, clock=clock)
    catalog.mark_gone("google/gemma-4-31b-it:free")
    assert catalog.status("google/gemma-4-31b-it:free") == "gone"
    assert catalog.refresh() is True  # vencido (> 24 h)
    assert catalog.status("google/gemma-4-31b-it:free") == "ok"


def test_dynamic_spec_for_ids_only_in_the_catalog(cached: Path) -> None:
    catalog = ModelCatalog(cached, clock=Clock(SNAPSHOT_AT))
    spec = catalog.spec_for("google/gemini-3.1-flash-lite")
    assert spec is not None and spec.provider == ProviderName.OPENROUTER
    assert (spec.cost_input_m, spec.cost_output_m) == (0.25, 1.5)
    assert spec.default_tier == ComplexityTier.BALANCED and spec.supports_tool_use
    free = catalog.spec_for("nvidia/nemotron-3.5-lightning:free")
    assert free is not None and free.is_free and not free.supports_json
    opus = catalog.spec_for("anthropic/claude-opus-5.5")
    assert opus is not None and opus.default_tier == ComplexityTier.HEAVY
    cheap = catalog.spec_for("deepseek/deepseek-v4.1-flash")
    assert cheap is not None and cheap.default_tier == ComplexityTier.FAST
    assert catalog.spec_for("nao/existe") is None


def test_refresh_respects_the_daily_window(cached: Path) -> None:
    calls: list[int] = []

    def fetch() -> list[dict[str, Any]]:
        calls.append(1)
        return _data()

    clock = Clock(SNAPSHOT_AT + timedelta(hours=2))
    catalog = ModelCatalog(cached, fetcher=fetch, clock=clock)
    assert catalog.refresh() is False and calls == []
    assert catalog.refresh(force=True) is True and calls == [1]
    clock.now += REFRESH_AFTER
    assert catalog.refresh() is True and len(calls) == 2
    saved = json.loads(cached.read_text(encoding="utf-8"))
    assert saved["fetched_at"] == clock.now.isoformat() and saved["data"]


def test_failed_refresh_keeps_the_cache_and_never_raises(cached: Path) -> None:
    def offline() -> list[dict[str, Any]]:
        raise OSError("sem rede")

    catalog = ModelCatalog(cached, fetcher=offline, clock=Clock(SNAPSHOT_AT + timedelta(days=3)))
    assert catalog.refresh() is False
    assert catalog.last_error == "sem rede"
    assert catalog.status("google/gemma-4-31b-it:free") == "ok"
    assert ModelCatalog(cached, fetcher=lambda: [], clock=Clock(SNAPSHOT_AT)).refresh(force=True) is False


def test_start_refresh_runs_in_the_background(tmp_path: Path) -> None:
    gate = threading.Event()

    def slow() -> list[dict[str, Any]]:
        gate.wait(5)
        return _data()

    catalog = ModelCatalog(tmp_path / "c.json", fetcher=slow)
    thread = catalog.start_refresh()
    assert thread is not None and thread.is_alive()  # quem chamou não esperou
    assert catalog.start_refresh() is None  # uma renovação por vez
    gate.set()
    thread.join(5)
    assert len(catalog) > 10 and (tmp_path / "c.json").exists()
    assert catalog.start_refresh() is None  # renovado: só amanhã


def test_tests_never_hit_the_network(tmp_path: Path) -> None:
    catalog = ModelCatalog(tmp_path / "c.json")  # fetcher padrão, bloqueado pelo conftest
    assert catalog.refresh(force=True) is False
    assert "bloqueada" in (catalog.last_error or "")
