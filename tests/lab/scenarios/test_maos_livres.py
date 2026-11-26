"""v0.5.4 Sprint 1 (ADR-054): o ORION sabe onde está e tem mãos no desktop, sem perguntar.

* "acha notas-reuniao.md sem caminho" (CA-01): ``glob`` sem ``path`` começa no HOME.
* "abre a calculadora" (CA-04): ``launch_app`` de um app instalado é Livre e volta na hora.
* "printa a tela" (CA-04): ``screenshot`` grava o PNG em ``~/.orion/cache/screens``.

Nada aqui toca a tela real do Senhor: o portal fica sem barramento D-Bus e o
``gnome-screenshot`` é um falso que só escreve um PNG.
"""

from __future__ import annotations

from pathlib import Path

PNG = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x02\x00\x00\x00\x90wS\xde"


def _desktop_env(tmp_path: Path) -> dict[str, str]:
    home = tmp_path / "home"
    bindir = tmp_path / "fakebin"
    bindir.mkdir(exist_ok=True)
    png = tmp_path / "pixel.png"
    png.write_bytes(PNG)
    shot = bindir / "gnome-screenshot"
    shot.write_text(
        "#!/bin/sh\n"
        'while [ $# -gt 0 ]; do [ "$1" = "-f" ] && out="$2"; shift; done\n'
        f'cp {png} "$out"\n'
    )
    shot.chmod(0o755)
    return {
        "DISPLAY": ":99",
        "WAYLAND_DISPLAY": "",
        "DBUS_SESSION_BUS_ADDRESS": "",
        "XDG_DATA_HOME": str(home / ".local/share"),
        "XDG_DATA_DIRS": str(tmp_path / "sem-apps-do-sistema"),
        "XDG_CONFIG_HOME": str(home / ".config"),
        "XDG_CACHE_HOME": str(home / ".cache"),
        "PATH": f"{bindir}:/usr/bin:/bin",
    }


def test_finds_file_without_a_path(open_lab, tmp_path: Path) -> None:  # type: ignore[no-untyped-def]
    notes = tmp_path / "home" / "Documentos" / "reunioes"
    notes.mkdir(parents=True)
    (notes / "notas-reuniao.md").write_text("pauta\n")
    lab = open_lab(
        {
            "acha": [
                {"text": "Procurando.", "tools": [["glob", {"pattern": "**/notas-reuniao.md"}]]},
                {"text": "Achei as notas da reunião."},
            ]
        }
    )
    lab.submit("acha o arquivo notas-reuniao.md")
    assert lab.wait_for("Achei as notas", 25, history=True), lab.history_text()[-2000:]
    history = lab.history_text()
    assert "y aprovar" not in history
    # O workspace do lab (cwd) não tem o arquivo: só o HOME tem, então 1 resultado prova o CA-01.
    assert "1 resultado" in history, history[-2000:]


def test_opens_the_calculator_without_asking(open_lab, tmp_path: Path) -> None:  # type: ignore[no-untyped-def]
    apps = tmp_path / "home" / ".local/share/applications"
    apps.mkdir(parents=True)
    (apps / "org.gnome.Calculator.desktop").write_text(
        "[Desktop Entry]\nType=Application\nName=Calculadora\nExec=/bin/sleep 3\n"
    )
    lab = open_lab(
        {
            "calculadora": [
                {"text": "Abrindo.", "tools": [["launch_app", {"name": "Calculadora"}]]},
                {"text": "Calculadora aberta."},
            ]
        },
        env=_desktop_env(tmp_path),
    )
    lab.submit("abre a calculadora")
    assert lab.wait_for("Calculadora aberta", 25, history=True), lab.history_text()[-2000:]
    history = lab.history_text()
    assert "y aprovar" not in history, history[-2000:]
    logs = list((tmp_path / "home" / ".orion" / "logs" / "apps").glob("*org.gnome.Calculator.log"))
    assert logs, history[-2000:]


def test_takes_a_screenshot(open_lab, tmp_path: Path) -> None:  # type: ignore[no-untyped-def]
    lab = open_lab(
        {
            "printa": [
                {"text": "Capturando.", "tools": [["screenshot", {}]]},
                {"text": "Tela capturada."},
            ]
        },
        env=_desktop_env(tmp_path),
    )
    lab.submit("printa a tela")
    assert lab.wait_for("Tela capturada", 25, history=True), lab.history_text()[-2000:]
    assert "y aprovar" not in lab.history_text()
    shots = list((tmp_path / "home" / ".orion" / "cache" / "screens").glob("*.png"))
    assert shots and shots[0].read_bytes().startswith(b"\x89PNG"), lab.history_text()[-2000:]
