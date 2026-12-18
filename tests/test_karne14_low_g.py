"""Karne 14 düşük öncelikli bulgular (#117): G14 vb. regresyon testleri."""

from __future__ import annotations

import os
import time
from pathlib import Path

import pytest

from artemis.channels.telegram.channel import sweep_stale_photo_temps


def test_sweep_removes_only_old_photo_temps(tmp_path: Path) -> None:
    old = tmp_path / "artemis-tg-old.jpg"
    new = tmp_path / "artemis-tg-new.jpg"
    other = tmp_path / "baska.jpg"
    for f in (old, new, other):
        f.write_bytes(b"x")
    past = time.time() - 3600
    os.utime(old, (past, past))
    os.utime(other, (past, past))
    assert sweep_stale_photo_temps(tmp_path) == 1
    assert not old.exists() and new.exists() and other.exists()


def test_every_terminal_reason_in_voice_core_is_known_to_metrics() -> None:
    """SE3: core.py'deki her terminal neden metrik REASONS listesinde olmalı."""
    import re

    from artemis.channels.voice import core
    from artemis.channels.voice.metrics import REASONS

    source = Path(core.__file__).read_text(encoding="utf-8")
    used = set(re.findall(r'"terminal"[^\n]*?reason="([a-z_]+)"', source))
    assert "no_wake_kws" in used
    assert used <= REASONS, used - REASONS


def test_device_snapshot_rescan_restarts_portaudio(monkeypatch) -> None:
    """SE6: yenilemede PortAudio yeniden başlatılır; normal sorguda başlatılmaz."""
    import sys
    from types import SimpleNamespace

    from artemis.channels.desktop.settings_io import query_device_snapshot

    calls: list[str] = []
    fake = SimpleNamespace(
        default=SimpleNamespace(device=(0, 0)),
        query_devices=lambda: [],
        query_hostapis=lambda: [],
        _terminate=lambda: calls.append("t"),
        _initialize=lambda: calls.append("i"),
    )
    monkeypatch.setitem(sys.modules, "sounddevice", fake)
    query_device_snapshot()
    assert calls == []
    query_device_snapshot(True)
    assert calls == ["t", "i"]


def test_ready_message_warns_only_when_digest_not_pinned() -> None:
    """SE7: özet sabitli değilse uyarı; hash uydurulmaz."""
    pytest.importorskip("PySide6")
    from types import SimpleNamespace

    from artemis.channels.desktop.voice_model_manager import _ready_message

    pinned = SimpleNamespace(label="X", family="piper", integrity="sha256_ok")
    free = SimpleNamespace(label="X", family="piper", integrity="ok")
    assert "SHA-256" not in _ready_message(pinned)  # type: ignore[arg-type]
    assert "SHA-256" in _ready_message(free)  # type: ignore[arg-type]


def test_probe_models_reports_non_ascii_key_and_invalid_url() -> None:
    """K10: ASCII olmayan anahtar ya da geçersiz adres yoklamayı çökertmez."""
    pytest.importorskip("PySide6")
    from artemis.channels.desktop.provider_helpers import probe_models
    from artemis.channels.desktop.tts_cloud_box import fetch_tts_models

    message, models = probe_models("http://localhost:1", "anahtar-ğ")
    assert models == [] and "geçersiz karakter" in message
    message, models = fetch_tts_models("http://localhost:1", "openai", "anahtar-ğ")
    assert models == [] and "geçersiz karakter" in message
    message, models = probe_models("http://localhost:abc", None)
    assert models == [] and "geçersiz" in message


def test_demo_budget_target_ignores_real_config(tmp_path: Path) -> None:
    """U6: demo penceresi gerçek config'in bütçe veritabanını kullanmaz."""
    pytest.importorskip("PySide6")
    from decimal import Decimal
    from types import SimpleNamespace

    from artemis.channels.desktop.budget_bar import _resolve_budget_target

    cfg = tmp_path / "config.yaml"
    cfg.write_text("{}\n", encoding="utf-8")
    temp_db = (tmp_path / "demo" / "budget.sqlite3", Decimal(1))
    bridge = SimpleNamespace(budget_target=lambda: temp_db)
    demo = SimpleNamespace(_config_path=cfg, _demo=True, bridge=bridge)
    assert _resolve_budget_target(demo) == temp_db  # type: ignore[arg-type]
    real = SimpleNamespace(_config_path=cfg, _demo=False, bridge=bridge)
    target = _resolve_budget_target(real)  # type: ignore[arg-type]
    assert target is not None and target != temp_db


def test_unreadable_summary_uses_error_tone(tmp_path: Path, monkeypatch) -> None:
    """K16: gün sonu özeti okunamazsa durum "error" tonuyla gösterilir."""
    pytest.importorskip("PySide6")
    from types import SimpleNamespace

    from artemis.channels.desktop import window_events

    calls: list[tuple[str, str]] = []
    window = SimpleNamespace(
        routine_bar=SimpleNamespace(hide=lambda: None),
        _set_status=lambda text, tone: calls.append((text, tone)),
    )
    monkeypatch.setattr(window_events, "summary_file", lambda _w: tmp_path / "yok.md")
    monkeypatch.setattr(window_events, "vault_note", lambda _w: "not.md")
    window_events.append_summary_to_vault(window)  # type: ignore[arg-type]
    assert calls and calls[0][1] == "error"


def test_pid_helpers_identify_own_python_and_missing_pid() -> None:
    """K17: öldürmeden önce PID'in görüntü adı doğrulanır."""
    import sys

    if sys.platform != "win32":
        pytest.skip("tasklist yalnız Windows'ta")
    from scripts.kabul_guvenilirlik import _is_own_python, _pid_alive

    assert _is_own_python(os.getpid())
    assert not _pid_alive(999999) and not _is_own_python(999999)
