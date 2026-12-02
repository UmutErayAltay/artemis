"""Fareyle metin seçimi algılayıcı ve ayar entegrasyonu testleri (ADR 0062)."""

from __future__ import annotations

import os
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from artemis.channels.desktop.selection_mouse import (
    MouseSnapshot,
    SelectionCandidate,
    SelectionMouseWatcher,
    is_fullscreen_window_rect,
)
from artemis.config.settings import SelectionActionsConfig


def _harness(
    *,
    probe_result: tuple[str | None, bool, bool] = ("Merhaba dünya", False, True),
    own_ui: bool = False,
    is_fullscreen: Callable[[], bool] | None = None,
) -> tuple[
    SelectionMouseWatcher,
    list[SelectionCandidate],
    list[int],
    dict[str, Any],
]:
    candidates: list[SelectionCandidate] = []
    dismisses: list[int] = []
    state: dict[str, Any] = {"probe": probe_result, "own_ui": own_ui}
    watcher = SelectionMouseWatcher(
        on_candidate=candidates.append,
        on_dismiss=lambda: dismisses.append(1),
        is_own_widget_at=lambda _x, _y: bool(state["own_ui"]),
        own_pid=999,
        probe_selection=lambda: state["probe"],
        is_fullscreen=is_fullscreen or (lambda: False),
    )
    return watcher, candidates, dismisses, state


def test_drag_selection_emits_candidate_with_uia_text() -> None:
    watcher, candidates, dismisses, _ = _harness()
    watcher.step(MouseSnapshot(True, 100, 100, hwnd=10, pid=200, exe_path="notepad.exe"), 1.0)
    assert dismisses == [1]
    watcher.step(MouseSnapshot(False, 220, 100, hwnd=10, pid=200, exe_path="notepad.exe"), 1.3)
    assert candidates == [SelectionCandidate(220, 100, 10, pre_text="Merhaba dünya")]


def test_double_click_selection_triggers_single_click_does_not() -> None:
    watcher, candidates, _dismisses, _ = _harness()
    watcher.step(MouseSnapshot(True, 150, 200, hwnd=10, pid=200, exe_path="notepad.exe"), 1.0)
    watcher.step(MouseSnapshot(False, 151, 200, hwnd=10, pid=200, exe_path="notepad.exe"), 1.05)
    assert candidates == []

    watcher.step(MouseSnapshot(True, 151, 201, hwnd=10, pid=200, exe_path="notepad.exe"), 1.25)
    watcher.step(MouseSnapshot(False, 151, 201, hwnd=10, pid=200, exe_path="notepad.exe"), 1.30)
    assert candidates == [SelectionCandidate(151, 201, 10, pre_text="Merhaba dünya")]


def test_double_click_without_selected_text_shows_nothing_but_drag_still_does() -> None:
    watcher, candidates, _dismisses, _ = _harness(probe_result=(None, False, True))
    for t in (1.0, 1.25):
        watcher.step(MouseSnapshot(True, 151, 200, hwnd=10, pid=200, exe_path="app.exe"), t)
        watcher.step(MouseSnapshot(False, 151, 200, hwnd=10, pid=200, exe_path="app.exe"), t + 0.05)
    assert candidates == []  # çift tıklama, seçili metin yok

    watcher.step(MouseSnapshot(True, 100, 100, hwnd=10, pid=200, exe_path="app.exe"), 5.0)
    watcher.step(MouseSnapshot(False, 220, 100, hwnd=10, pid=200, exe_path="app.exe"), 5.3)
    assert candidates == [SelectionCandidate(220, 100, 10, pre_text=None)]


def test_security_exclusions_ignore_own_blocked_password_and_nontext() -> None:
    watcher, candidates, _dismisses, state = _harness()

    # 1) Artemis'in kendi penceresi (own_pid=999) yok sayılır.
    watcher.step(MouseSnapshot(True, 10, 10, hwnd=10, pid=999, exe_path="python.exe"), 1.0)
    watcher.step(MouseSnapshot(False, 80, 10, hwnd=10, pid=999, exe_path="python.exe"), 1.2)
    assert candidates == []

    # 2) Engelli süreçler (terminal / parola yöneticisi) yok sayılır.
    for blocked in (r"C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe", "KeePass.exe"):
        watcher.step(MouseSnapshot(True, 10, 10, hwnd=20, pid=300, exe_path=blocked), 2.0)
        watcher.step(MouseSnapshot(False, 90, 10, hwnd=20, pid=300, exe_path=blocked), 2.2)
        assert candidates == []

    # 3) Parola alanı yok sayılır.
    state["probe"] = ("gizli-parola", True, True)
    watcher.step(MouseSnapshot(True, 10, 10, hwnd=30, pid=400, exe_path="chrome.exe"), 3.0)
    watcher.step(MouseSnapshot(False, 90, 10, hwnd=30, pid=400, exe_path="chrome.exe"), 3.2)
    assert candidates == []

    # 4) Metin dışı UIA denetimi + boş metin yok sayılır.
    state["probe"] = (None, False, False)
    watcher.step(MouseSnapshot(True, 10, 10, hwnd=30, pid=400, exe_path="chrome.exe"), 4.0)
    watcher.step(MouseSnapshot(False, 90, 10, hwnd=30, pid=400, exe_path="chrome.exe"), 4.2)
    assert candidates == []

    # 5) Metin benzeri UIA denetimi (TextPattern boş) `pre_text=None` adayı üretir.
    state["probe"] = (None, False, True)
    watcher.step(MouseSnapshot(True, 10, 10, hwnd=30, pid=400, exe_path="chrome.exe"), 5.0)
    watcher.step(MouseSnapshot(False, 90, 10, hwnd=30, pid=400, exe_path="chrome.exe"), 5.2)
    assert candidates == [SelectionCandidate(90, 10, 30, pre_text=None)]


def test_clicking_own_badge_does_not_dismiss() -> None:
    watcher, candidates, dismisses, state = _harness(own_ui=True)
    watcher.step(MouseSnapshot(True, 300, 200, hwnd=10, pid=200, exe_path="notepad.exe"), 1.0)
    watcher.step(MouseSnapshot(False, 300, 200, hwnd=10, pid=200, exe_path="notepad.exe"), 1.1)
    assert dismisses == []
    assert candidates == []

    state["own_ui"] = False
    watcher.step(MouseSnapshot(True, 50, 50, hwnd=10, pid=200, exe_path="notepad.exe"), 2.0)
    assert dismisses == [1]


def test_mouse_popup_setting_defaults_and_settings_panel_sync(tmp_path: Path) -> None:
    assert SelectionActionsConfig().mouse_popup is True

    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    pytest.importorskip("PySide6")
    from PySide6.QtWidgets import QApplication

    from artemis.channels.desktop.settings_io import save_choices
    from artemis.channels.desktop.settings_panel import SettingsPanel
    from artemis.config.settings import load_settings
    from tests.test_settings_panel import config

    app = QApplication.instance() or QApplication([])
    cfg = config(tmp_path)
    panel = SettingsPanel(cfg)
    try:
        assert panel.selection_mouse_popup.isChecked() is True
        assert not panel.selection_mouse_popup.isEnabled()
        panel.selection_enabled.setChecked(True)
        assert panel.selection_mouse_popup.isEnabled()
        panel.selection_mouse_popup.setChecked(False)
        assert save_choices(cfg, None, values=panel.values()) is True
        loaded = load_settings(cfg).selection_actions
        assert loaded.enabled is True
        assert loaded.mouse_popup is False
        panel.refresh()
        assert panel.selection_mouse_popup.isEnabled()
        assert panel.selection_mouse_popup.isChecked() is False
    finally:
        panel.finish_inventory()
        panel.deleteLater()
        app.processEvents()


def test_fullscreen_skips_probe_on_drag_and_double_click() -> None:
    fullscreen_flag = {"active": True}
    probe_calls = 0
    candidates: list[SelectionCandidate] = []

    def counting_probe() -> tuple[str | None, bool, bool]:
        nonlocal probe_calls
        probe_calls += 1
        return ("Seçili metin", False, True)

    watcher = SelectionMouseWatcher(
        on_candidate=candidates.append,
        on_dismiss=lambda: None,
        own_pid=999,
        probe_selection=counting_probe,
        is_fullscreen=lambda: fullscreen_flag["active"],
    )

    # Tam ekran etkinken sürükleme aday üretmez ve _probe_selection çağrılmaz.
    watcher.step(MouseSnapshot(True, 100, 100, hwnd=10, pid=200, exe_path="game.exe"), 1.0)
    watcher.step(MouseSnapshot(False, 250, 100, hwnd=10, pid=200, exe_path="game.exe"), 1.2)
    assert candidates == []
    assert probe_calls == 0

    # Tam ekran etkinken çift tıklama da aday üretmez ve _probe_selection çağrılmaz.
    watcher.step(MouseSnapshot(True, 300, 300, hwnd=10, pid=200, exe_path="game.exe"), 3.0)
    watcher.step(MouseSnapshot(False, 300, 300, hwnd=10, pid=200, exe_path="game.exe"), 3.05)
    watcher.step(MouseSnapshot(True, 301, 300, hwnd=10, pid=200, exe_path="game.exe"), 3.2)
    watcher.step(MouseSnapshot(False, 301, 300, hwnd=10, pid=200, exe_path="game.exe"), 3.25)
    assert candidates == []
    assert probe_calls == 0

    # Tam ekran kapanınca (önbellek süresi sonrası) normal seçim akışı çalışır.
    fullscreen_flag["active"] = False
    watcher.step(MouseSnapshot(True, 100, 100, hwnd=10, pid=200, exe_path="notepad.exe"), 5.0)
    watcher.step(MouseSnapshot(False, 220, 100, hwnd=10, pid=200, exe_path="notepad.exe"), 5.2)
    assert candidates == [SelectionCandidate(220, 100, 10, pre_text="Seçili metin")]
    assert probe_calls == 1


def test_fullscreen_check_is_cached_within_window() -> None:
    calls = 0
    candidates: list[SelectionCandidate] = []

    def counting_fullscreen() -> bool:
        nonlocal calls
        calls += 1
        return False

    watcher = SelectionMouseWatcher(
        on_candidate=candidates.append,
        on_dismiss=lambda: None,
        own_pid=999,
        probe_selection=lambda: ("Metin", False, True),
        is_fullscreen=counting_fullscreen,
        fullscreen_cache_seconds=1.0,
    )

    # Aynı hwnd ve 1 sn içinde iki tetiklemede tam ekran kontrolü yalnızca 1 kez çalışır.
    watcher.step(MouseSnapshot(True, 10, 10, hwnd=42, pid=200, exe_path="app.exe"), 10.0)
    watcher.step(MouseSnapshot(False, 90, 10, hwnd=42, pid=200, exe_path="app.exe"), 10.1)
    watcher.step(MouseSnapshot(True, 10, 10, hwnd=42, pid=200, exe_path="app.exe"), 10.4)
    watcher.step(MouseSnapshot(False, 90, 10, hwnd=42, pid=200, exe_path="app.exe"), 10.5)
    assert calls == 1
    assert len(candidates) == 2

    # 1 sn geçince veya hwnd değişince yeniden yoklanır.
    watcher.step(MouseSnapshot(True, 10, 10, hwnd=42, pid=200, exe_path="app.exe"), 11.6)
    watcher.step(MouseSnapshot(False, 90, 10, hwnd=42, pid=200, exe_path="app.exe"), 11.7)
    assert calls == 2

    watcher.step(MouseSnapshot(True, 10, 10, hwnd=43, pid=200, exe_path="app.exe"), 11.8)
    watcher.step(MouseSnapshot(False, 90, 10, hwnd=43, pid=200, exe_path="app.exe"), 11.9)
    assert calls == 3


def test_is_fullscreen_window_rect_excludes_desktop_and_detects_borderless() -> None:
    primary = (0, 0, 1920, 1080)
    secondary = (1920, 0, 1920, 1080)

    assert is_fullscreen_window_rect("Progman", (0, 0, 1920, 1080), primary) is False
    assert is_fullscreen_window_rect("WorkerW", (0, 0, 1920, 1080), primary) is False
    assert is_fullscreen_window_rect("UnrealWindow", (0, 0, 1920, 1080), primary) is True
    assert is_fullscreen_window_rect("Notepad", (100, 100, 1200, 800), primary) is False
    assert is_fullscreen_window_rect("UnityWndClass", (1920, 0, 3840, 1080), secondary) is True
