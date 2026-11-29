"""Permissão de arquivo (Sprint 4.1B, RR-12).

Na rodada real, o ``/undo`` devolveu ``notas.txt`` com ``0600``. A causa era a criação: o
``write_file`` grava por ``tempfile.mkstemp`` (``0600``) e ``os.replace``, ignorando o ``umask``;
o ``edit_file`` também tirava o ``+x`` de scripts. O ``/undo`` já preservava o modo.
"""

from __future__ import annotations

import os
import stat
from pathlib import Path

import pytest

from orion.governance.reversibility import ReversibilityEngine
from orion.runtime.tools.edit_file import EditFileTool
from orion.runtime.tools.file_mode import current_umask, target_mode
from orion.runtime.tools.write_file import WriteFileTool


def _mode(path: Path) -> int:
    return stat.S_IMODE(path.stat().st_mode)


@pytest.fixture
def umask_002():  # type: ignore[no-untyped-def]
    old = os.umask(0o002)
    yield
    os.umask(old)


async def test_new_files_follow_the_umask(tmp_path: Path, umask_002: None) -> None:
    target = tmp_path / "notas.txt"
    result = await WriteFileTool().run(path=str(target), content="primeira linha")
    assert result.success and _mode(target) == 0o664


async def test_overwrite_and_edit_keep_the_existing_mode(tmp_path: Path, umask_002: None) -> None:
    script = tmp_path / "run.sh"
    script.write_text("echo a\n")
    script.chmod(0o755)
    assert (await EditFileTool().run(path=str(script), target="echo a", replacement="echo b")).success
    assert _mode(script) == 0o755 and script.read_text() == "echo b\n"
    assert (await WriteFileTool().run(path=str(script), content="echo c\n", overwrite=True)).success
    assert _mode(script) == 0o755


@pytest.mark.parametrize("mode", [0o664, 0o755, 0o600])
def test_undo_restores_the_mode(tmp_path: Path, mode: int) -> None:
    from orion.governance.bands import DestructiveOp

    home = tmp_path / "orion"
    project = tmp_path / "p"
    project.mkdir()
    target = project / "notas.txt"
    target.write_text("x")
    target.chmod(mode)
    engine = ReversibilityEngine(home)
    plan = engine.plan([DestructiveOp("delete", (str(target),), str(project))])
    assert engine.snapshot(plan, command=f"rm {target}") is not None
    target.unlink()
    assert engine.restore() is not None
    assert _mode(target) == mode


def test_umask_is_read_without_changing_it(umask_002: None) -> None:
    assert current_umask() == 0o002
    assert target_mode(Path("/nao/existe")) == 0o664
