"""Masaüstü çökme günlüğü (`faulthandler` + `qInstallMessageHandler`) testleri."""

from __future__ import annotations

import faulthandler
import os
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

import pytest

pytest.importorskip("PySide6")

from PySide6.QtCore import QtMsgType, qDebug, qInfo, qWarning  # noqa: E402

from artemis.channels.desktop.crash_log import (  # noqa: E402
    CRASH_LOG_NAME,
    CrashLogWriter,
    format_qt_message,
    install_crash_diagnostics,
    uninstall_crash_diagnostics,
)

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


def test_crash_log_writer_appends_and_bounds_size(tmp_path: Path) -> None:
    log_path = tmp_path / CRASH_LOG_NAME
    writer = CrashLogWriter(log_path, max_bytes=1024)
    try:
        for idx in range(120):
            writer.write_line(f"satır-{idx:03d} çğıİöşü {'x' * 24}")
    finally:
        writer.close()

    raw = log_path.read_bytes()
    assert len(raw) <= 1024
    text = raw.decode("utf-8")
    assert "satır-119" in text
    assert "satır-000" not in text

    # Yeniden açıldığında önceki veriyi koruyarak ekleme yapar ve sınırı aşmaz.
    writer2 = CrashLogWriter(log_path, max_bytes=1024)
    try:
        writer2.write_line("son-satır-özel")
    finally:
        writer2.close()
    assert len(log_path.read_bytes()) <= 1024
    final_text = log_path.read_text(encoding="utf-8")
    assert "satır-119" in final_text
    assert "son-satır-özel" in final_text


def test_crash_log_writer_redacts_secrets(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    secret_val = "SuperGizliTokenValue987654"
    monkeypatch.setenv("TEST_API_TOKEN", secret_val)
    log_path = tmp_path / CRASH_LOG_NAME
    writer = CrashLogWriter(log_path)
    try:
        writer.write_line(f"bağlantı hatası: {secret_val} ve Bearer gizli-jwt-12345")
    finally:
        writer.close()

    content = log_path.read_text(encoding="utf-8")
    assert secret_val not in content
    assert "gizli-jwt-12345" not in content
    assert "[GİZLENDİ]" in content


def test_format_qt_message_levels_context_and_redaction(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    secret_val = "EnvSecretKey123456789"
    monkeypatch.setenv("MY_SECRET_KEY", secret_val)
    fixed_time = datetime(2026, 12, 7, 6, 30, 0, tzinfo=UTC)

    assert format_qt_message(QtMsgType.QtDebugMsg, None, "debug", now=fixed_time) is None
    assert format_qt_message(QtMsgType.QtInfoMsg, None, "info", now=fixed_time) is None

    ctx = SimpleNamespace(file="src/qthread.cpp", line=412)
    warn = format_qt_message(
        QtMsgType.QtWarningMsg,
        ctx,  # type: ignore[arg-type]
        f"uyarı {secret_val}\nikinci satır",
        now=fixed_time,
    )
    assert warn is not None
    assert warn.startswith("2026-12-07T06:30:00Z [QT WARNING] (src/qthread.cpp:412) ")
    assert secret_val not in warn
    assert "[GİZLENDİ]" in warn
    assert "\n" not in warn

    crit = format_qt_message(QtMsgType.QtCriticalMsg, None, "kritik hata", now=fixed_time)
    assert crit == "2026-12-07T06:30:00Z [QT CRITICAL] kritik hata"

    fatal = format_qt_message(
        QtMsgType.QtFatalMsg,
        SimpleNamespace(file="qcore.cpp", line=0),  # type: ignore[arg-type]
        "Destroyed while thread is still running",
        now=fixed_time,
    )
    assert fatal == (
        "2026-12-07T06:30:00Z [QT FATAL] (qcore.cpp) "
        "Destroyed while thread is still running"
    )


def test_only_the_faulting_thread_is_dumped(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Bütün iş parçacıklarını yazmak, zararsız COM hatasında uygulamayı çökertiyordu (2026-12-24).
    asked: list[bool] = []
    monkeypatch.setattr(
        faulthandler, "enable", lambda file, all_threads: asked.append(all_threads)
    )
    uninstall_crash_diagnostics()
    try:
        install_crash_diagnostics(tmp_path)
        assert asked == [False]
    finally:
        uninstall_crash_diagnostics()


def test_install_crash_diagnostics_once_and_captures_qt_warning(tmp_path: Path) -> None:
    uninstall_crash_diagnostics()
    first_dir = tmp_path / "state1"
    second_dir = tmp_path / "state2"
    try:
        installed_path = install_crash_diagnostics(first_dir, max_bytes=4096)
        assert installed_path == first_dir / CRASH_LOG_NAME
        assert faulthandler.is_enabled()

        # İkinci çağrı süreç başına tek kez kuralı gereği ilk dosyayı korur.
        second_path = install_crash_diagnostics(second_dir, max_bytes=4096)
        assert second_path == installed_path
        assert not (second_dir / CRASH_LOG_NAME).exists()

        qDebug("bu-debug-yazilmamali")
        qInfo("bu-info-yazilmamali")
        qWarning("test-qt-uyari-mesaji")

        content = installed_path.read_text(encoding="utf-8")
        assert "[QT WARNING]" in content
        assert "test-qt-uyari-mesaji" in content
        assert "bu-debug-yazilmamali" not in content
        assert "bu-info-yazilmamali" not in content
    finally:
        uninstall_crash_diagnostics()


def test_install_crash_diagnostics_handles_unwritable_path(tmp_path: Path) -> None:
    uninstall_crash_diagnostics()
    blocker = tmp_path / "not_a_dir"
    blocker.write_text("dosya", encoding="utf-8")
    try:
        result = install_crash_diagnostics(blocker)
        assert result is None
    finally:
        uninstall_crash_diagnostics()
