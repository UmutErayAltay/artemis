"""Güncelleme başlatıcısı: startDetached ikilisi ve çalışma klasörü."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

pytest.importorskip("PySide6")

from artemis.channels.desktop import window_restart  # noqa: E402
from artemis.delta_update_client import PreparedLaunch  # noqa: E402


class _Label:
    def __init__(self) -> None:
        self.text = ""

    def setText(self, text: str) -> None:  # noqa: N802 - Qt adı
        self.text = text


def _window() -> Any:
    label = _Label()
    window = SimpleNamespace(
        settings_panel=SimpleNamespace(update_section=SimpleNamespace(result_label=label)),
        exits=0,
    )

    def request_exit() -> None:
        window.exits += 1

    window._request_exit = request_exit
    return window


def _patch(monkeypatch: pytest.MonkeyPatch, result: tuple[bool, int]) -> list[tuple[Any, ...]]:
    calls: list[tuple[Any, ...]] = []

    def fake_start(*args: Any) -> tuple[bool, int]:
        calls.append(args)
        return result

    monkeypatch.setattr(window_restart, "leave_settings", lambda _w: True)
    monkeypatch.setattr(window_restart.QProcess, "startDetached", fake_start)
    return calls


def test_failed_launch_keeps_app_open(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    # (False, -1) ikilisi doğru sayılıyordu: başlatılamayan güncelleyicide uygulama kapanıyordu.
    _patch(monkeypatch, (False, -1))
    window = _window()

    window_restart.install_update(window, tmp_path / "Artemis-Setup.exe")

    assert window.exits == 0
    assert window.settings_panel.update_section.result_label.text


def test_updater_starts_outside_install_dir(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    calls = _patch(monkeypatch, (True, 42))
    window = _window()
    launch = PreparedLaunch(program=tmp_path / "work" / "artemis-updater.exe", args=["--x"])

    window_restart.install_update(window, launch)

    assert window.exits == 1
    assert calls == [(str(launch.program), ["--x"], str(tmp_path / "work"))]
