"""``sudo`` sem corte (Sprint 4.1B, RR-11, CA-36): o timeout do ``run_command`` não conta a espera
pelo Senhor no pedido de senha. Na rodada real, ``sudo apt update`` morreu aos 30 s com o diálogo aberto."""

from __future__ import annotations

import asyncio
import time
from pathlib import Path

from orion.governance.askpass import AskpassReport, SecretRequest
from tests.unit.test_askpass import PASSWORD, fake_sudo_env, rundir, tool  # noqa: F401 - fixtures


class SlowPrompter:
    def __init__(self, delay: float, answer: str | None) -> None:
        self.delay = delay
        self.answer = answer

    async def __call__(self, request: SecretRequest) -> str | None:
        await asyncio.sleep(self.delay)
        return self.answer


async def test_password_wait_does_not_count_for_the_timeout(fake_sudo_env: dict[str, str], rundir: Path) -> None:  # noqa: F811
    run = tool(rundir, SlowPrompter(2.0, PASSWORD))  # type: ignore[arg-type]
    started = time.monotonic()
    result = await run.run(command="sudo echo instalado", env=fake_sudo_env, timeout=1.0)
    assert result.success, result.error
    assert "instalado" in result.output and time.monotonic() - started >= 2.0


async def test_cancelled_prompt_still_reports_cancel(fake_sudo_env: dict[str, str], rundir: Path) -> None:  # noqa: F811
    result = await tool(rundir, SlowPrompter(1.5, None)).run(  # type: ignore[arg-type]
        command="sudo echo nunca", env=fake_sudo_env, timeout=1.0
    )
    assert not result.success and "cancelou" in (result.error or "") + result.output


async def test_the_command_itself_still_times_out(fake_sudo_env: dict[str, str], rundir: Path) -> None:  # noqa: F811
    result = await tool(rundir, SlowPrompter(0.0, PASSWORD)).run(  # type: ignore[arg-type]
        command="sudo sleep 5", env=fake_sudo_env, timeout=1.0
    )
    assert not result.success and result.metadata.get("timed_out")


def test_report_counts_an_open_prompt() -> None:
    report = AskpassReport()
    assert report.paused() == 0.0
    report.prompt_started = time.monotonic() - 3
    assert report.paused() >= 3
    report.waited_s, report.prompt_started = 5.0, None
    assert report.paused() == 5.0
