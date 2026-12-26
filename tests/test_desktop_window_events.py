"""Masaüstü pencere olay ve yeniden başlatma kenar durumları (ağsız, Qt döngüsüz)."""

from __future__ import annotations

import os
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
import yaml

pytest.importorskip("PySide6")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from artemis.channels.desktop import window_events, window_restart


def test_notify_job_ignores_runtime_error_when_window_destroyed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class _SyncThread:
        def __init__(self, *, target: Any, **_kwargs: Any) -> None:
            self._target = target

        def start(self) -> None:
            self._target()

    class _DeletedSignal:
        def emit(self, _message: str) -> None:
            raise RuntimeError("Internal C++ object already deleted.")

    monkeypatch.setattr(window_events.threading, "Thread", _SyncThread)
    window = SimpleNamespace(
        _notified_jobs=set(),
        _append_chat=lambda *_args: None,
        _toast=lambda *_args: SimpleNamespace(status="failed", message="bildirim kapalı"),
        _toast_failed=_DeletedSignal(),
    )
    fields = {
        "status": "done",
        "job_id": "job-1",
        "project": "artemis",
        "summary": "tamamlandı",
    }

    window_events.notify_job(window, fields)  # type: ignore[arg-type]
    assert ("job-1", "done", "") in window._notified_jobs


def test_apply_settings_handles_missing_hotkey_keys_and_calls_save_choices(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config_path = tmp_path / "config.yaml"
    config_path.write_text(
        yaml.safe_dump({
            "workspace": "desktop",
            "state_dir": "state",
            "audit_path": "audit.jsonl",
            "primary_model": "first",
            "models": {
                "first": {
                    "provider": "openrouter",
                    "model": "first-model",
                    "input_per_million": "0",
                    "output_per_million": "0",
                }
            },
        }),
        encoding="utf-8",
    )
    saved_calls: list[tuple[Path, Any, dict[Any, Any] | None]] = []

    def fake_save_choices(path: Path, device: Any, **kwargs: Any) -> bool:
        saved_calls.append((path, device, kwargs.get("values")))
        return True

    monkeypatch.setattr(window_restart, "save_choices", fake_save_choices)
    marked: list[bool] = []
    failed: list[str] = []
    panel = SimpleNamespace(
        values=lambda: {},
        applications={},
        code_agent_values=lambda: {},
        stt_model_path=lambda: None,
        mark_saved=lambda written: marked.append(written),
        save_failed=lambda text: failed.append(text),
    )
    reloaded: list[Any] = []
    window = SimpleNamespace(
        settings_panel=panel,
        bridge=SimpleNamespace(reload_dictation_settings=lambda cfg: reloaded.append(cfg) or True),
        _demo=False,
        _exiting=False,
        _config_path=config_path,
    )

    window_restart.apply_settings(window, None)  # type: ignore[arg-type]
    assert failed == []
    assert saved_calls == [(config_path, None, {})]
    assert marked == [True]
    assert len(reloaded) == 1 and reloaded[0].max_seconds == 120.0

    # bridge olmadan sahte/basit pencerede de güvenle tamamlanır.
    bare = SimpleNamespace(
        settings_panel=panel,
        _demo=False,
        _exiting=False,
        _config_path=config_path,
    )
    window_restart.apply_settings(bare, None)  # type: ignore[arg-type]


def test_prompt_taint_survives_new_chat_and_settings_restart_until_prompt_cleared(
    tmp_path: Path,
) -> None:
    from artemis.channels.desktop.app import DesktopWindow

    class _FakePrompt:
        def __init__(self, text: str = "") -> None:
            self._text = text

        def setPlainText(self, text: str) -> None:
            self._text = text

        def toPlainText(self) -> str:
            return self._text

        def setFocus(self) -> None:
            pass

    class _FakeBridge:
        def __init__(self, *_args: Any) -> None:
            pass

    prompt = _FakePrompt()
    window: Any = SimpleNamespace(
        _turn_steps={"r1": object()},
        _reset_cards=lambda: None,
        chat=SimpleNamespace(clear=lambda: None),
        _busy=False,
        _set_status=lambda *_args: None,
        _set_controls=lambda: None,
        _prompt_tainted=False,
        _routine_name="",
        _routine_suggest="Sync için not hazırla",
        _routine_suggest_tainted=True,
        _summary_day="",
        routine_bar=SimpleNamespace(hide=lambda: None),
        prompt=prompt,
        bridge=SimpleNamespace(reset_conversation=lambda: True),
        new_chat_button=SimpleNamespace(setEnabled=lambda *_args: None),
        _restart_settings=True,
        _active_request="r1",
        _append_chat=lambda *_args: None,
        _show_steering=lambda *_args: None,
        _show_voice_state=lambda *_args: None,
        pet=SimpleNamespace(set_busy=lambda *_args: None),
        _demo=True,
        _config_path=tmp_path / "config.yaml",
        _runtime_factory=None,
        settings_panel=SimpleNamespace(
            refresh=lambda: None,
            notice=SimpleNamespace(setText=lambda *_args: None),
        ),
    )

    # Tetikleyici önerisi kutuya yazılınca dış içerik bayrağı açılır.
    window_events.run_routine_notice(window)
    assert prompt.toPlainText() == "Sync için not hazırla"
    assert window._prompt_tainted is True

    # Yeni sohbet ve context_reset kutuyu boşaltmaz; bayrak korunmalıdır.
    DesktopWindow._new_chat(window)
    assert window._prompt_tainted is True
    window_events.clear_chat_view(window)
    assert window._prompt_tainted is True

    # Ayar yeniden başlatması da kutudaki metni ve açık öneri bayrağını silmez.
    window_restart.finish_settings_restart(window, _FakeBridge)
    assert window._prompt_tainted is True
    assert window._routine_suggest_tainted is True

    # Kutu kısmen düzenlense de boşalmadıkça bayrak kalır; yalnız boşalınca temizlenir.
    prompt.setPlainText("Sync için not")
    DesktopWindow._on_prompt_changed(window)
    assert window._prompt_tainted is True

    prompt.setPlainText("   ")
    DesktopWindow._on_prompt_changed(window)
    assert window._prompt_tainted is False

    # Yeniden başlatma sonrasında aynı öneri tekrar yazılırsa bayrak yine açılır.
    window_events.run_routine_notice(window)
    assert window._prompt_tainted is True
