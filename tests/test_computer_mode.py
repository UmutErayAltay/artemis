"""Bilgisayar kullanımı kipi: köprü (Qt'siz, sahte döngü) ve üst çubuk düğmesi (offscreen Qt)."""

from __future__ import annotations

import os
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from artemis.channels.desktop.bridge import DesktopBridge
from artemis.config.settings import Settings


class FakeLoop:
    """call_soon_threadsafe'i hemen çalıştırır; `closed` ise gerçek döngü gibi RuntimeError atar."""

    def __init__(self, closed: bool = False) -> None:
        self.closed = closed

    def call_soon_threadsafe(self, callback: Any, *args: Any) -> None:
        if self.closed:
            raise RuntimeError("Event loop is closed")
        callback(*args)


def _bridge(tmp_path: Path, loop: FakeLoop | None, with_runtime: bool = True) -> DesktopBridge:
    bridge = object.__new__(DesktopBridge)  # worker iş parçacığı başlatılmaz
    bridge._loop = loop  # type: ignore[assignment]
    context = SimpleNamespace(settings=Settings(workspace=tmp_path))
    bridge._runtime = SimpleNamespace(context=context) if with_runtime else None  # type: ignore[assignment]
    return bridge


def test_bridge_set_computer_mode_replaces_runtime_settings(tmp_path: Path) -> None:
    bridge = _bridge(tmp_path, FakeLoop())
    runtime: Any = bridge._runtime
    before = runtime.context.settings

    assert bridge.set_computer_mode("auto") is True
    assert runtime.context.settings.computer_use.mode == "auto"
    assert before.computer_use.mode == "accept"  # eski ayar nesnesi değişmez (kopya)

    assert bridge.set_computer_mode("accept") is True
    assert runtime.context.settings.computer_use.mode == "accept"


def test_bridge_set_computer_mode_rejects_bad_mode_and_missing_runtime(tmp_path: Path) -> None:
    bridge = _bridge(tmp_path, FakeLoop())
    assert bridge.set_computer_mode("yolo") is False
    assert bridge._runtime.context.settings.computer_use.mode == "accept"  # type: ignore[union-attr]

    assert _bridge(tmp_path, None).set_computer_mode("auto") is False
    assert _bridge(tmp_path, FakeLoop(), with_runtime=False).set_computer_mode("auto") is False
    assert _bridge(tmp_path, FakeLoop(closed=True)).set_computer_mode("auto") is False


# --- Üst çubuk düğmesi -------------------------------------------------------------------


@pytest.fixture
def window(tmp_path: Path) -> Any:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    pytest.importorskip("PySide6")
    from PySide6.QtWidgets import QApplication

    from tests.test_desktop_gui import _close_cleanly, _window

    current = QApplication.instance()
    app = current if isinstance(current, QApplication) else QApplication([])
    app.setQuitOnLastWindowClosed(False)
    window = _window(app, tmp_path)
    real_bridge = window.bridge
    window._demo = False  # kayıt yolunu denemek için; köprü ve kayıt aşağıda sahte
    calls: list[str] = []
    window.bridge = SimpleNamespace(set_computer_mode=lambda mode: calls.append(mode) or True)
    window.calls = calls
    yield window
    window._demo = True
    window.bridge = real_bridge
    _close_cleanly(app, window)


def test_toggle_writes_config_first_then_applies_runtime(
    window: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    import artemis.channels.desktop.window_status as window_status_module

    order: list[str] = []
    monkeypatch.setattr(
        window_status_module, "save_computer_mode", lambda path, mode: order.append("save")
    )
    window.bridge = SimpleNamespace(
        set_computer_mode=lambda mode: order.append("runtime") or True
    )

    window.auto_button.setChecked(True)  # üst çubuk düğmesi sinyali tetikler

    assert order == ["save", "runtime"]
    assert window.settings_panel.computer_auto.isChecked() is True
    assert window.auto_button.accessibleDescription() == "Oto onay açık"


def test_failed_save_leaves_runtime_untouched_and_restores_both_controls(
    window: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    import artemis.channels.desktop.window_status as window_status_module

    def broken(path: Path, mode: str) -> None:
        raise OSError("disk dolu")

    monkeypatch.setattr(window_status_module, "save_computer_mode", broken)

    window.auto_button.setChecked(True)

    assert window.calls == []  # config yazılamadı: runtime kipi değişmedi
    assert window.auto_button.isChecked() is False
    assert window.settings_panel.computer_auto.isChecked() is False
    assert window.auto_button.accessibleDescription() == "Oto onay kapalı"


def test_settings_checkbox_keeps_header_button_in_sync(
    window: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    import artemis.channels.desktop.window_status as window_status_module

    monkeypatch.setattr(window_status_module, "save_computer_mode", lambda path, mode: None)

    window.settings_panel.computer_auto.setChecked(True)  # ayar kutusundan

    assert window.auto_button.isChecked() is True
    assert window.calls == ["auto"]


def test_auto_mode_warning_decline_keeps_mode_off(
    window: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    import artemis.channels.desktop.app as app_module
    import artemis.channels.desktop.window_status as window_status_module

    saved: list[str] = []
    monkeypatch.setattr(
        window_status_module, "save_computer_mode", lambda path, mode: saved.append(mode)
    )
    monkeypatch.setattr(app_module.DesktopWindow, "_confirm_auto_mode", lambda self: False)
    window.bridge = SimpleNamespace(
        set_computer_mode=lambda mode: saved.append(f"runtime:{mode}") or True
    )

    window.auto_button.setChecked(True)

    assert saved == ["accept", "runtime:accept"]
    assert window.auto_button.isChecked() is False
    assert window.settings_panel.computer_auto.isChecked() is False
    assert window.auto_button.accessibleDescription() == "Oto onay kapalı"


def test_turning_off_auto_mode_sets_runtime_accept_even_if_save_fails(
    window: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    import artemis.channels.desktop.window_status as window_status_module

    def broken(path: Path, mode: str) -> None:
        raise OSError("disk dolu")

    window._sync_auto_controls(True)
    monkeypatch.setattr(window_status_module, "save_computer_mode", broken)

    window.auto_button.setChecked(False)

    assert window.calls == ["accept"]
    assert window.auto_button.isChecked() is False
    assert window.settings_panel.computer_auto.isChecked() is False
    assert "kaydedilemedi" in window.status_label.text()


def test_runtime_failure_keeps_ui_consistent_and_reports_error(
    window: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    import artemis.channels.desktop.window_status as window_status_module

    saved: list[str] = []
    monkeypatch.setattr(
        window_status_module, "save_computer_mode", lambda path, mode: saved.append(mode)
    )
    window.bridge = SimpleNamespace(set_computer_mode=lambda mode: False)

    window.auto_button.setChecked(True)
    assert saved == ["auto", "accept"]  # çalışma zamanı başarısız olunca config geri alınır
    assert window.auto_button.isChecked() is False
    assert "uygulanamadı" in window.status_label.text()

    window._sync_auto_controls(True)
    window.auto_button.setChecked(False)
    assert window.auto_button.isChecked() is True
    assert "uygulanamadı" in window.status_label.text()


def _real_window(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *, auto: bool = False
) -> tuple[Any, Any, Path, list[Any]]:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    pytest.importorskip("PySide6")
    from PySide6.QtWidgets import QApplication

    import artemis.channels.desktop.bridge as bridge_module
    from artemis.brain.fake import ScriptedProvider
    from artemis.channels.desktop.app import build_window
    from artemis.channels.desktop.settings_io import save_computer_mode
    from artemis.channels.desktop.settings_panel import SettingsPanel
    from artemis.channels.runtime import create_runtime
    from artemis.config.settings import load_settings
    from tests.test_desktop_gui import _wait
    from tests.test_settings_panel import config

    current = QApplication.instance()
    app = current if isinstance(current, QApplication) else QApplication([])
    app.setQuitOnLastWindowClosed(False)
    path = config(tmp_path)
    if auto:
        save_computer_mode(path, "auto")
    runtimes: list[Any] = []

    def factory(config_path: Path, approve: Any, **kwargs: Any) -> Any:
        settings = load_settings(config_path)
        runtime = create_runtime(
            config_path, approve, settings=settings, provider=ScriptedProvider([]), **kwargs
        )
        runtimes.append(runtime)
        return runtime

    monkeypatch.setattr(bridge_module, "create_runtime", factory)
    monkeypatch.setattr(SettingsPanel, "_refresh_devices", lambda *_: None)
    window = build_window(path, app=app)
    _wait(app, lambda: window._worker_ready)
    return app, window, path, runtimes


def test_refresh_and_revert_do_not_trigger_live_auto_mode_handler(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`computer_auto` bağı `quiet=True` olmalı: yenileme/geri alma canlı işleyiciyi tetiklemez."""
    pytest.importorskip("PySide6")
    import artemis.channels.desktop.app as app_module
    from artemis.config.settings import load_settings
    from tests.test_desktop_gui import _close_cleanly, _wait

    app, window, path, runtimes = _real_window(tmp_path, monkeypatch, auto=True)
    prompts = 0

    def reject(_self: Any) -> bool:
        nonlocal prompts
        prompts += 1
        return False

    monkeypatch.setattr(app_module.DesktopWindow, "_confirm_auto_mode", reject)
    try:
        window.tabs.setCurrentWidget(window.settings_scroll)
        # Yenileme sırasında kutu False -> True yazılırken onay diyaloğu açılmamalı.
        window._sync_auto_controls(False)
        window.settings_panel.refresh()
        assert prompts == 0
        assert window.settings_panel.computer_auto.isChecked() is True
        assert load_settings(path).computer_use.mode == "auto"

        # Geri alma (baseline `auto`): önce kapatıp accept yaz, sonra `_revert` et.
        window.settings_panel.computer_auto.setChecked(False)
        _wait(app, lambda: runtimes[0].context.settings.computer_use.mode == "accept")
        assert load_settings(path).computer_use.mode == "accept"

        window.settings_panel._revert()
        assert prompts == 0
        assert window.settings_panel.computer_auto.isChecked() is True
        assert load_settings(path).computer_use.mode == "auto"
    finally:
        _close_cleanly(app, window)


def test_decline_after_refresh_and_revert_persists_accept_in_config_and_runtime(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Yenileme/geri alma sonrası ret config'i ve runtime kipini `accept` bırakır (#114)."""
    pytest.importorskip("PySide6")
    import artemis.channels.desktop.app as app_module
    from artemis.config.settings import load_settings
    from tests.test_desktop_gui import _close_cleanly, _wait

    app, window, path, runtimes = _real_window(tmp_path, monkeypatch, auto=True)
    monkeypatch.setattr(app_module.DesktopWindow, "_confirm_auto_mode", lambda _self: False)
    try:
        window.tabs.setCurrentWidget(window.settings_scroll)
        assert load_settings(path).computer_use.mode == "auto"
        assert runtimes[0].context.settings.computer_use.mode == "auto"

        window.settings_panel.refresh()
        window.settings_panel._revert()

        window._sync_auto_controls(False)
        window.auto_button.setChecked(True)
        _wait(app, lambda: runtimes[0].context.settings.computer_use.mode == "accept")

        assert load_settings(path).computer_use.mode == "accept"
        assert runtimes[0].context.settings.computer_use.mode == "accept"
        assert window.auto_button.isChecked() is False
        assert window.settings_panel.computer_auto.isChecked() is False
    finally:
        _close_cleanly(app, window)


def test_auto_mode_help_and_hint_follow_auto_mode_ok_tools(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """#115 G10: yardım ve ipucu `auto_mode_ok` araçlarından üretilir; ekleme/çıkmayı izler."""
    pytest.importorskip("PySide6")
    from artemis.channels.desktop.window_layout import auto_mode_help_text, auto_mode_tooltip
    from artemis.tools.registry import discover_tools

    registry = discover_tools()
    expected_labels = [
        tool.label or tool.name
        for definition in sorted(registry.definitions(), key=lambda item: item.name)
        if (tool := registry.get(definition.name)) is not None
        and getattr(tool, "auto_mode_ok", False)
    ]
    assert expected_labels

    help_text = auto_mode_help_text(registry)
    tip_on = auto_mode_tooltip(True, registry)
    tip_off = auto_mode_tooltip(False, registry)

    assert len(help_text) <= 260
    assert "Diğer araçlar etkilenmez" not in help_text
    assert "bu üçü" not in help_text
    for label in expected_labels:
        assert label in help_text
        assert label in tip_on
        assert label in tip_off

    # Bir araç `auto_mode_ok` kazanınca metinler kendiliğinden ekler.
    gained = registry.get("write_clipboard")
    assert gained is not None and not getattr(gained, "auto_mode_ok", False)
    gained_label = gained.label or gained.name
    assert gained_label not in help_text
    assert gained_label not in tip_on
    monkeypatch.setattr(type(gained), "auto_mode_ok", True)
    assert gained_label in auto_mode_help_text(registry)
    assert gained_label in auto_mode_tooltip(True, registry)

    # Bir araç `auto_mode_ok` kaybedince metinlerden çıkar.
    lost = registry.get("open_url")
    assert lost is not None and getattr(lost, "auto_mode_ok", False)
    lost_label = lost.label or lost.name
    assert lost_label in auto_mode_help_text(registry)
    monkeypatch.setattr(type(lost), "auto_mode_ok", False)
    assert lost_label not in auto_mode_help_text(registry)
    assert lost_label not in auto_mode_tooltip(True, registry)


def test_window_topbar_uses_generated_auto_mode_help_and_tooltip(window: Any) -> None:
    """Üst çubuktaki `?` baloncuğu ve oto onay ipucu dinamik listeyi taşır."""
    from artemis.channels.desktop.widgets import HelpTip
    from artemis.channels.desktop.window_layout import (
        auto_mode_help_text,
        auto_mode_tool_labels,
        auto_mode_tooltip,
    )

    tips = window._topbar.findChildren(HelpTip)
    assert any(tip.toolTip() == auto_mode_help_text() for tip in tips)
    assert window.auto_button.toolTip() == auto_mode_tooltip(False)
    window._sync_auto_controls(True)
    assert window.auto_button.toolTip() == auto_mode_tooltip(True)
    for label in auto_mode_tool_labels():
        assert label in window.auto_button.toolTip()
