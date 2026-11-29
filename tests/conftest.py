"""
Shared pytest fixtures for ORION test suite.
Provides async utilities, config mocks and CLI test runner.
"""

from __future__ import annotations

import os
from collections.abc import Iterator
from pathlib import Path

import pytest
from typer.testing import CliRunner

from orion.cli import app
from orion.config import (
    AutonomyLevel,
    OrionConfig,
    PathsConfig,
    ProviderConfig,
    ProviderName,
    RoutingMode,
)

# ---------------------------------------------------------------------------
# HOME isolado (v0.5.4 Sprint 1, CA-06)
# ---------------------------------------------------------------------------

#: HOME real do Senhor, lido antes de qualquer fixture trocar a variável.
_REAL_HOME = Path(os.path.expanduser("~"))
_REAL_AUDIT = _REAL_HOME / ".orion" / "audit.log"
_XDG_DIRS = {
    "XDG_CONFIG_HOME": ".config",
    "XDG_DATA_HOME": ".local/share",
    "XDG_CACHE_HOME": ".cache",
    "XDG_STATE_HOME": ".local/state",
}


def _audit_mtime() -> float | None:
    try:
        return _REAL_AUDIT.stat().st_mtime
    except OSError:
        return None


def pytest_sessionstart(session: pytest.Session) -> None:
    session.config.stash[_AUDIT_KEY] = _audit_mtime()


def pytest_sessionfinish(session: pytest.Session, exitstatus: int) -> None:
    """CA-06: a suíte nunca toca o ``~/.orion/audit.log`` real do Senhor."""
    before = session.config.stash.get(_AUDIT_KEY, None)
    after = _audit_mtime()
    if before != after:
        reporter = session.config.pluginmanager.get_plugin("terminalreporter")
        message = f"CA-06: a suíte alterou o audit.log real ({_REAL_AUDIT}): mtime {before} -> {after}"
        if reporter is not None:
            reporter.write_line(message, red=True, bold=True)
        session.exitstatus = pytest.ExitCode.TESTS_FAILED


_AUDIT_KEY = pytest.StashKey[float | None]()


@pytest.fixture(autouse=True)
def _isolated_home(tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    """Todo teste roda com ``HOME`` e ``XDG_*`` num diretório temporário (nunca o ``~/.orion`` real).

    ``XDG_RUNTIME_DIR`` fica: sockets Unix têm limite de 107 bytes no caminho. ``DISPLAY`` e
    ``WAYLAND_DISPLAY`` somem: nenhum teste abre janela, captura a tela ou usa o clipboard real.
    """
    home = tmp_path_factory.mktemp("home")
    monkeypatch.setenv("HOME", str(home))
    for var, rel in _XDG_DIRS.items():
        monkeypatch.setenv(var, str(home / rel))
    monkeypatch.delenv("DISPLAY", raising=False)
    monkeypatch.delenv("WAYLAND_DISPLAY", raising=False)
    yield home


# ---------------------------------------------------------------------------
# CLI Runner
# ---------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def _never_open_real_os_auth(
    monkeypatch: pytest.MonkeyPatch, request: pytest.FixtureRequest
) -> None:
    """Nenhum teste pode abrir a autenticação real do SO (polkit, PAM, popup de senha).

    Testes que exercitam o gate fazem ``patch.object`` na instância, que tem
    precedência sobre este patch de classe.
    """
    from orion.tui import modal

    async def _no_popup(title: str, detail: str) -> None:
        return None

    monkeypatch.setattr(modal, "_graphical_secret", _no_popup)
    if request.module.__name__.endswith(("test_nuclear", "test_nuclear_auth")):
        return  # exercita as primitivas com subprocess/PAM simulados
    from orion.governance.nuclear import NuclearSafetyGate

    async def _blocked(self: object, _arg: str) -> tuple[str, bool]:
        return ("blocked_in_tests", False)

    monkeypatch.setattr(NuclearSafetyGate, "_try_polkit", _blocked)
    monkeypatch.setattr(NuclearSafetyGate, "_try_pam", _blocked)


@pytest.fixture(autouse=True)
def _no_real_web_search(monkeypatch: pytest.MonkeyPatch) -> None:
    """A biblioteca ddgs faria rede de verdade: em teste, só com ``factory`` injetada."""
    from orion.runtime.search import SearchUnavailable
    from orion.runtime.search.providers import DdgsSearch

    original = DdgsSearch._make

    def guarded(self: DdgsSearch) -> object:
        if self._factory is None:
            raise SearchUnavailable("ddgs desligado nos testes")
        return original(self)

    monkeypatch.setattr(DdgsSearch, "_make", guarded)


@pytest.fixture()
def cli_runner() -> CliRunner:
    """Typer CLI test runner (isolated, no sys.exit)."""
    return CliRunner()


@pytest.fixture()
def invoke(cli_runner: CliRunner):  # type: ignore[no-untyped-def]
    """Helper that invokes the ORION CLI and returns the Result."""

    def _invoke(*args: str):  # type: ignore[no-untyped-def]
        return cli_runner.invoke(app, list(args))

    return _invoke


# ---------------------------------------------------------------------------
# Config fixtures
# ---------------------------------------------------------------------------


@pytest.fixture()
def default_config() -> OrionConfig:
    """Minimal safe default config."""
    return OrionConfig.default()


@pytest.fixture()
def fixed_config() -> OrionConfig:
    """Config with FIXED routing mode pointing to Ollama."""
    return OrionConfig(
        routing_mode=RoutingMode.FIXED,
        fixed_provider=ProviderName.OLLAMA,
        autonomy_level=AutonomyLevel.SUPERVISED,
        max_turns=10,
    )


@pytest.fixture()
def anthropic_provider() -> ProviderConfig:
    """Sample Anthropic provider config."""
    return ProviderConfig(
        name=ProviderName.ANTHROPIC,
        default_model="claude-sonnet-4-5",
        api_key="test-key-anthropic",
    )


@pytest.fixture()
def ollama_provider() -> ProviderConfig:
    """Sample Ollama (local) provider config."""
    return ProviderConfig(
        name=ProviderName.OLLAMA,
        default_model="qwen2.5-coder:7b",
        base_url="http://localhost:11434",
    )


@pytest.fixture()
def tmp_paths(tmp_path: pytest.TempPathFactory) -> PathsConfig:
    """PathsConfig pointing to pytest's tmp_path for isolation."""
    return PathsConfig(
        global_home=tmp_path / ".orion_global",
        local_home=tmp_path / ".orion_local",
    )


@pytest.fixture(autouse=True)
def _no_live_recall(monkeypatch: pytest.MonkeyPatch) -> None:
    """Recall por turno baixaria o modelo de embeddings; os testes o ligam explicitamente."""
    monkeypatch.setenv("ORION_RECALL", "0")
    # Estágio 2 do classificador (ADR-046) desligado: não consome o provider roteirizado.
    monkeypatch.setenv("ORION_CLASSIFIER_MODEL", "0")
    # Mordomo da Memória (ADR-050) sem modelo: não consome o provider roteirizado nem a rede.
    # Testes do Mordomo injetam um modelo falso (``steward_model=``).
    monkeypatch.setenv("ORION_STEWARD_MODEL", "0")
    # Cota (ADR-056): o daemon nunca lê o /api/v1/key real em teste; os testes ligam explicitamente.
    monkeypatch.setenv("ORION_KEY_REFRESH", "0")


@pytest.fixture(autouse=True)
def _close_agent_sessions(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Fecha as conexões SQLite de toda ``AgentSession`` criada no teste (28/11/2026).

    Sessões não encerradas deixavam ``quota.db``, ``facts.db`` e ``sessions.db`` abertos até
    o GC; com ``--cov`` o processo passava de 1023 descritores e o ``select()`` do
    prompt_toolkit nos testes da tela cheia deixava de ler o pipe (suíte travada).
    """
    from orion.tui.session import AgentSession

    created: list[AgentSession] = []
    original = AgentSession.__init__

    def tracking(self: AgentSession, *args: object, **kwargs: object) -> None:
        created.append(self)
        original(self, *args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(AgentSession, "__init__", tracking)
    yield
    for session in created:
        session.close_stores()


@pytest.fixture(autouse=True)
def _no_real_catalog(monkeypatch: pytest.MonkeyPatch) -> None:
    """Catálogo do OpenRouter (ADR-053): nunca baixado em teste; os testes injetam ``fetcher``."""
    monkeypatch.setenv("ORION_CATALOG", "0")
    from orion.gateway import catalog

    def _blocked() -> list[dict[str, object]]:
        raise RuntimeError("rede bloqueada em teste (catálogo do OpenRouter)")

    monkeypatch.setattr(catalog, "_http_fetch", _blocked)
