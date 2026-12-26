"""Veriler sayfasındaki "Hakkında bildiklerim" kartı: listele, düzelt, sil, yenile."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6")

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLabel
from test_desktop_gui import _close_cleanly, _wait, _window

from artemis.channels.desktop.bridge import State


@pytest.fixture
def app() -> QApplication:
    current = QApplication.instance()
    instance = current if isinstance(current, QApplication) else QApplication([])
    instance.setQuitOnLastWindowClosed(False)
    return instance


def test_data_panel_notes_render_edit_and_preserve_draft_on_refresh(app: QApplication) -> None:
    from PySide6.QtWidgets import QLineEdit, QPushButton

    from artemis.channels.desktop.data_panel import DataPanel
    from artemis.tools.base import ToolResult
    from artemis.tools.plugins.self_memory import (
        MAX_NOTE_CHARS,
        EditArguments,
        ListArguments,
    )

    panel = DataPanel()
    requests: list[tuple[str, Any]] = []
    panel.tool_requested.connect(lambda name, args: requests.append((name, args)))
    panel.set_busy(False)
    assert panel.notes_stack.currentWidget() is panel.notes_empty

    notes = [
        {"id": 1, "text": "<b>Kahveyi</b> sade içerim", "created_at": "2026-12-26T10:00:00+00:00"},
        {"id": 2, "text": "Ankara'da yaşıyorum", "created_at": "2026-12-25T09:00:00+00:00"},
    ]
    panel.accept_result(
        "memory_list",
        ToolResult(success=True, status="ok", message="2 not var.", data={"notes": notes}),
    )
    assert panel.notes_stack.currentIndex() == 0
    rows_widget = panel.notes_stack.widget(0)
    assert rows_widget is not None
    plain_labels = [
        lbl for lbl in rows_widget.findChildren(QLabel)
        if lbl.text() == "<b>Kahveyi</b> sade içerim"
    ]
    assert len(plain_labels) == 1 and plain_labels[0].textFormat() == Qt.TextFormat.PlainText

    first_row = panel.notes_rows.itemAt(0).widget()  # type: ignore[union-attr]
    assert first_row is not None
    edit_btn = next(b for b in first_row.findChildren(QPushButton) if b.text() == "Düzelt")
    edit_btn.click()

    edit = panel._note_edit_input
    save_btn = panel._note_save_button
    assert edit is not None and save_btn is not None
    assert edit.maxLength() == MAX_NOTE_CHARS
    assert not save_btn.isEnabled()  # metin değişmedi
    edit.setText("   ")
    assert not save_btn.isEnabled()  # boş metin kaydedilemez
    edit.setText("Kahveyi sütlü içerim")
    assert save_btn.isEnabled()

    # Liste yenilense bile kullanıcının o an yazdığı metin kaybolmaz.
    refreshed = [
        {"id": 3, "text": "Yeni not", "created_at": "2026-12-26T11:00:00+00:00"},
        notes[0],
    ]
    panel.accept_result(
        "memory_list",
        ToolResult(success=True, status="ok", message="2 not var.", data={"notes": refreshed}),
    )
    assert panel._note_edit_input is not None
    assert panel._note_edit_input.text() == "Kahveyi sütlü içerim"

    # Aynı anda yalnız bir satır düzenlenir; Escape iptal eder.
    top_row = panel.notes_rows.itemAt(0).widget()  # type: ignore[union-attr]
    assert top_row is not None
    other_edit = next(b for b in top_row.findChildren(QPushButton) if b.text() == "Düzelt")
    other_edit.click()
    assert len(rows_widget.findChildren(QLineEdit)) == 1
    assert panel._note_edit_input is not None and panel._note_edit_input.text() == "Yeni not"
    QTest.keyClick(panel._note_edit_input, Qt.Key.Key_Escape)
    assert panel._note_edit_input is None and requests == []

    # Kaydet ve Enter doğru EditArguments ile memory_edit yayar.
    second_row = panel.notes_rows.itemAt(1).widget()  # type: ignore[union-attr]
    assert second_row is not None
    next(b for b in second_row.findChildren(QPushButton) if b.text() == "Düzelt").click()
    assert panel._note_edit_input is not None and panel._note_save_button is not None
    panel._note_edit_input.setText("Kahveyi sütlü içerim")
    panel._note_save_button.click()
    assert requests == [("memory_edit", EditArguments(note_id=1, text="Kahveyi sütlü içerim"))]

    requests.clear()
    panel._note_edit_input.setText("Filtre kahve")
    QTest.keyClick(panel._note_edit_input, Qt.Key.Key_Return)
    assert requests == [("memory_edit", EditArguments(note_id=1, text="Filtre kahve"))]

    # Düzenleme sonrası liste yeniden istenir.
    requests.clear()
    panel.accept_result(
        "memory_edit", ToolResult(success=True, status="ok", message="Not güncellendi.")
    )
    _wait(app, lambda: bool(requests), timeout=2.0)
    assert requests == [("memory_list", ListArguments())]
    panel.close()


def test_data_panel_notes_delete_inline_confirmation_and_reload(app: QApplication) -> None:
    from PySide6.QtWidgets import QPushButton

    from artemis.channels.desktop.data_panel import DataPanel
    from artemis.tools.base import ToolResult
    from artemis.tools.plugins.self_memory import ForgetArguments, ListArguments

    panel = DataPanel()
    requests: list[tuple[str, Any]] = []
    panel.tool_requested.connect(lambda name, args: requests.append((name, args)))
    panel.set_busy(False)
    panel.accept_result(
        "memory_list",
        ToolResult(
            success=True,
            status="ok",
            message="1 not var.",
            data={
                "notes": [
                    {
                        "id": 4,
                        "text": "Silinecek not",
                        "created_at": "2026-12-26T10:00:00+00:00",
                    }
                ]
            },
        ),
    )

    row = panel.notes_rows.itemAt(0).widget()  # type: ignore[union-attr]
    assert row is not None
    next(b for b in row.findChildren(QPushButton) if b.text() == "Sil").click()
    assert requests == []  # ilk tık yalnız satır içi onay açar

    row = panel.notes_rows.itemAt(0).widget()  # type: ignore[union-attr]
    assert row is not None
    assert any(lbl.text() == "Silinsin mi?" for lbl in row.findChildren(QLabel))
    next(b for b in row.findChildren(QPushButton) if b.text() == "Vazgeç").click()
    assert requests == []

    row = panel.notes_rows.itemAt(0).widget()  # type: ignore[union-attr]
    assert row is not None
    next(b for b in row.findChildren(QPushButton) if b.text() == "Sil").click()
    row = panel.notes_rows.itemAt(0).widget()  # type: ignore[union-attr]
    assert row is not None
    next(b for b in row.findChildren(QPushButton) if b.text() == "Sil").click()
    assert requests == [("memory_forget", ForgetArguments(note_id=4))]

    # Silme hata verse bile liste tazelenir.
    requests.clear()
    panel.accept_result(
        "memory_forget", ToolResult(status="error", message="4 numaralı not yok.")
    )
    _wait(app, lambda: bool(requests), timeout=2.0)
    assert requests == [("memory_list", ListArguments())]
    panel.close()


def test_data_panel_notes_error_busy_and_demo_states(app: QApplication) -> None:
    from artemis.channels.desktop.data_panel import DataPanel
    from artemis.tools.base import ToolResult
    from artemis.tools.plugins.self_memory import ListArguments

    panel = DataPanel()
    requests: list[tuple[str, Any]] = []
    panel.tool_requested.connect(lambda name, args: requests.append((name, args)))
    panel.set_busy(False)

    # Geçmiş yüklenince not listesi de sıraya girer.
    panel.accept_result(
        "conversation_history",
        ToolResult(
            success=True,
            status="ok",
            message="ok",
            data={"turns": 0, "retention_days": 0, "recent_turns": []},
        ),
    )
    _wait(app, lambda: bool(requests), timeout=2.0)
    assert requests == [("memory_list", ListArguments())]

    # memory_list hatası kartın içinde gösterilir.
    panel.accept_result("memory_list", ToolResult(status="error", message="Depo açılamadı."))
    assert panel.notes_stack.currentWidget() is panel.notes_empty
    empty_texts = [lbl.text() for lbl in panel.notes_empty.findChildren(QLabel)]
    assert "Yüklenemedi" in empty_texts and "Depo açılamadı." in empty_texts

    panel.accept_result(
        "memory_list",
        ToolResult(
            success=True,
            status="ok",
            message="1 not var.",
            data={
                "notes": [
                    {
                        "id": 1,
                        "text": "Not metni",
                        "created_at": "2026-12-26T10:00:00+00:00",
                    }
                ]
            },
        ),
    )
    panel.set_busy(True)
    assert not panel.notes_refresh.isEnabled()
    assert panel._note_buttons and all(not b.isEnabled() for b in panel._note_buttons)

    panel.set_busy(False)
    panel._begin_note_edit(1)
    assert panel._note_edit_input is not None and panel._note_save_button is not None
    panel._note_edit_input.setText("Değişmiş metin")
    assert panel._note_save_button.isEnabled()
    panel.set_busy(True)
    assert not panel._note_edit_input.isEnabled()
    assert not panel._note_save_button.isEnabled()
    assert all(not b.isEnabled() for b in panel._note_buttons)

    demo_panel = DataPanel(demo=True)
    demo_panel.set_busy(False)
    demo_panel.accept_result(
        "memory_list",
        ToolResult(
            success=True,
            status="ok",
            message="1 not var.",
            data={
                "notes": [
                    {
                        "id": 1,
                        "text": "Demo not",
                        "created_at": "2026-12-26T10:00:00+00:00",
                    }
                ]
            },
        ),
    )
    assert not demo_panel.notes_refresh.isEnabled()
    assert demo_panel._note_buttons and all(not b.isEnabled() for b in demo_panel._note_buttons)
    demo_panel.close()
    panel.close()


def test_data_panel_notes_no_stray_top_level_edit_and_focus_flow(app: QApplication) -> None:
    from PySide6.QtCore import QEvent, QObject
    from PySide6.QtWidgets import QPushButton

    from artemis.channels.desktop.data_panel import DataPanel, _NoteLineEdit
    from artemis.tools.base import ToolResult

    class _TopLevelEditWatcher(QObject):
        def __init__(self) -> None:
            super().__init__()
            self.stray_shows: list[_NoteLineEdit] = []

        def eventFilter(self, watched: QObject, event: QEvent) -> bool:
            if (
                isinstance(watched, _NoteLineEdit)
                and event.type() == QEvent.Type.Show
                and (watched.isWindow() or watched.parentWidget() is None)
            ):
                self.stray_shows.append(watched)
            return False

    watcher = _TopLevelEditWatcher()
    app.installEventFilter(watcher)
    panel = DataPanel()
    try:
        panel.show()
        panel.activateWindow()
        QTest.qWaitForWindowExposed(panel)
        panel.set_busy(False)
        notes = [
            {"id": 1, "text": "Kahveyi sade içerim", "created_at": "2026-12-26T10:00:00+00:00"},
            {"id": 2, "text": "Ankara'da yaşıyorum", "created_at": "2026-12-25T09:00:00+00:00"},
        ]
        panel.accept_result(
            "memory_list",
            ToolResult(
                success=True, status="ok", message="2 not var.", data={"notes": notes}
            ),
        )

        first_row = panel.notes_rows.itemAt(0).widget()  # type: ignore[union-attr]
        assert first_row is not None
        next(b for b in first_row.findChildren(QPushButton) if b.text() == "Düzelt").click()
        app.processEvents()
        edit = panel._note_edit_input
        assert edit is not None
        assert not edit.isWindow() and edit.parentWidget() is not None
        assert edit.hasFocus()
        assert watcher.stray_shows == []

        # Düzenleme sürerken yenileme üst düzey pencere açmaz ve odağı korur.
        edit.setText("Kahveyi sütlü içerim")
        panel.accept_result(
            "memory_list",
            ToolResult(
                success=True, status="ok", message="2 not var.", data={"notes": notes}
            ),
        )
        app.processEvents()
        assert panel._note_edit_input is edit
        assert edit.isVisible() and not edit.isWindow() and edit.hasFocus()
        assert watcher.stray_shows == []

        # Meşguliyet girişi pasif etmeden önce odak hatırlanır, başarısız kayıtta geri döner.
        panel.set_busy(True)
        assert not edit.isEnabled() and not edit.hasFocus()
        panel.accept_result(
            "memory_edit",
            ToolResult(status="denied", message="Onay verilmedi."),
        )
        panel.set_busy(False)
        app.processEvents()
        assert panel._note_edit_input is edit and edit.hasFocus()

        # Enter + başarısız kayıt + liste yenileme döngüsünde de odak girişe geri verir.
        QTest.keyClick(edit, Qt.Key.Key_Return)
        panel.set_busy(True)
        assert not edit.isEnabled() and not edit.hasFocus()
        panel.accept_result(
            "memory_edit",
            ToolResult(status="error", message="Bu metinde başka bir not zaten kayıtlı."),
        )
        panel.accept_result(
            "memory_list",
            ToolResult(
                success=True, status="ok", message="2 not var.", data={"notes": notes}
            ),
        )
        panel.set_busy(False)
        app.processEvents()
        assert panel._note_edit_input is edit and edit.hasFocus()
        assert watcher.stray_shows == []

        # İptal sonrası odak o satırın "Düzelt" düğmesine gider.
        QTest.keyClick(edit, Qt.Key.Key_Escape)
        app.processEvents()
        first_row = panel.notes_rows.itemAt(0).widget()  # type: ignore[union-attr]
        assert first_row is not None
        edit_btn = next(b for b in first_row.findChildren(QPushButton) if b.text() == "Düzelt")
        assert edit_btn.hasFocus()

        # "Sil" sonrası odak güvenli seçenek olan "Vazgeç" düğmesine gider.
        next(b for b in first_row.findChildren(QPushButton) if b.text() == "Sil").click()
        app.processEvents()
        first_row = panel.notes_rows.itemAt(0).widget()  # type: ignore[union-attr]
        assert first_row is not None
        cancel_btn = next(b for b in first_row.findChildren(QPushButton) if b.text() == "Vazgeç")
        confirm_btn = next(b for b in first_row.findChildren(QPushButton) if b.text() == "Sil")
        assert cancel_btn.hasFocus() and not confirm_btn.hasFocus()

        # Silme iptalinde odak yine o satırın "Düzelt" düğmesine döner.
        cancel_btn.click()
        app.processEvents()
        first_row = panel.notes_rows.itemAt(0).widget()  # type: ignore[union-attr]
        assert first_row is not None
        edit_btn = next(b for b in first_row.findChildren(QPushButton) if b.text() == "Düzelt")
        assert edit_btn.hasFocus()
    finally:
        app.removeEventFilter(watcher)
        panel.close()


def test_data_panel_notes_notice_unreadable_and_busy_routing(
    app: QApplication, tmp_path: Path
) -> None:
    from artemis.channels.desktop.data_panel import DataPanel
    from artemis.tools.base import ToolResult
    from artemis.tools.plugins.self_memory import EditArguments, ForgetArguments

    panel = DataPanel()
    panel.set_busy(False)
    assert panel.notes_notice.isHidden() and panel.notes_unreadable.isHidden()

    # Tüm notlar okunamazsa özel boş durum metni görünür.
    panel.accept_result(
        "memory_list",
        ToolResult(
            success=True,
            status="ok",
            message="0 not var (2 okunamadı).",
            data={"notes": [], "unreadable": 2},
        ),
    )
    assert panel.notes_stack.currentWidget() is panel.notes_empty
    assert panel.notes_empty.title_label.text() == "Notlar okunamadı"
    assert panel.notes_empty.body_label.text() == "Notlar bu Windows hesabıyla çözülemedi."
    assert panel.notes_unreadable.text() == ""

    # Yalnız bir kısmı okunamazsa satırların üstünde tek satırlık sayı notu görünür.
    note = {"id": 1, "text": "Okunan not", "created_at": "2026-12-26T10:00:00+00:00"}
    panel.accept_result(
        "memory_list",
        ToolResult(
            success=True,
            status="ok",
            message="1 not var (2 okunamadı).",
            data={"notes": [note], "unreadable": 2},
        ),
    )
    assert panel.notes_stack.currentIndex() == 0
    assert panel.notes_unreadable.text() == "2 not bu Windows hesabıyla çözülemedi."
    assert not panel.notes_unreadable.isHidden()

    # memory_edit ve memory_forget sonuçları ortak notice yerine kart içi notes_notice'a gider.
    panel.accept_result(
        "memory_edit", ToolResult(status="denied", message="Onay verilmedi.")
    )
    assert panel.notes_notice.text() == "Onay verilmedi."
    assert not panel.notes_notice.isHidden()
    assert panel.notice.text() == ""

    # Sonraki otomatik liste yenilemesi kart uyarısını silmez.
    panel.accept_result(
        "memory_list",
        ToolResult(
            success=True,
            status="ok",
            message="1 not var.",
            data={"notes": [note], "unreadable": 0},
        ),
    )
    assert panel.notes_notice.text() == "Onay verilmedi."
    assert panel.notes_unreadable.text() == "" and panel.notes_unreadable.isHidden()

    # Yeni bir not eylemi başlayınca kart uyarısı temizlenir.
    panel._begin_note_edit(1)
    assert panel.notes_notice.text() == "" and panel.notes_notice.isHidden()

    panel.accept_result(
        "memory_forget", ToolResult(success=True, status="ok", message="Not silindi.")
    )
    assert panel.notes_notice.text() == "Not silindi."
    assert panel.notice.text() == ""
    panel.notes_refresh.click()
    assert panel.notes_notice.text() == ""
    panel.close()

    # Köprü meşgulken memory_edit / memory_forget uyarısı kartın notes_notice alanına düşer.
    busy_msg = "Başka işlem sürüyor; istek çalıştırılmadı."
    window = _window(app, tmp_path)
    try:
        window.bridge.submit_tool = lambda name, args, **k: None  # type: ignore[method-assign]
        window.data_panel.notice.setText("ortak-önce")
        window.data_panel.tool_requested.emit(
            "memory_edit", EditArguments(note_id=1, text="Yeni")
        )
        assert window.data_panel.notes_notice.text() == busy_msg
        assert window.data_panel.notice.text() == "ortak-önce"

        window.data_panel.notes_notice.setText("")
        window.data_panel.tool_requested.emit("memory_forget", ForgetArguments(note_id=1))
        assert window.data_panel.notes_notice.text() == busy_msg
        assert window.data_panel.notice.text() == "ortak-önce"
    finally:
        _close_cleanly(app, window)


def test_data_panel_notes_pending_retries_after_busy_rejection_without_loop(
    app: QApplication,
) -> None:
    from artemis.channels.desktop.data_panel import DataPanel
    from artemis.tools.base import ToolResult
    from artemis.tools.plugins.self_memory import ListArguments

    panel = DataPanel()
    seen: list[tuple[str, Any]] = []
    accept = False

    def handle_request(name: str, args: Any) -> None:
        seen.append((name, args))
        if name == "memory_list" and not accept:
            panel.report_busy(name)

    panel.tool_requested.connect(handle_request)
    panel.set_busy(False)
    panel.accept_result(
        "memory_edit", ToolResult(success=True, status="ok", message="Not güncellendi.")
    )
    _wait(app, lambda: len(seen) == 1, timeout=2.0)
    assert seen == [("memory_list", ListArguments())]
    assert panel._notes_pending is True
    assert panel.notes_notice.text() == "Başka işlem sürüyor; istek çalıştırılmadı."

    # Köprü meşgul kaldığı sürece sonsuz deneme döngüsü oluşmaz.
    QTest.qWait(40)
    assert len(seen) == 1

    # Meşguliyet bitince (set_busy(False)) bekleyen yenileme tekrar denenir ve kabul edilir.
    accept = True
    panel.set_busy(False)
    _wait(app, lambda: len(seen) == 2, timeout=2.0)
    assert seen[-1] == ("memory_list", ListArguments())
    panel.accept_result(
        "memory_list",
        ToolResult(success=True, status="ok", message="0 not var.", data={"notes": []}),
    )
    assert panel._notes_pending is False
    assert panel.notes_notice.text() == ""

    panel.set_busy(False)
    QTest.qWait(40)
    assert len(seen) == 2

    # Gerçek hata (meşguliyet değil) bekleyen yenilemeyi kapatır.
    panel.accept_result(
        "memory_forget", ToolResult(status="error", message="1 numaralı not yok.")
    )
    _wait(app, lambda: len(seen) == 3, timeout=2.0)
    panel.accept_result("memory_list", ToolResult(status="error", message="Depo hatası."))
    assert panel._notes_pending is False
    panel.set_busy(False)
    QTest.qWait(40)
    assert len(seen) == 3
    panel.close()


def test_failed_event_marks_loaded_notes_stale_but_ignores_unloaded(
    app: QApplication, tmp_path: Path
) -> None:
    from artemis.channels.desktop.bridge import Failed
    from artemis.tools.base import ToolResult

    window = _window(app, tmp_path)
    try:
        window.data_panel._demo = False
        calls: list[tuple[str, Any]] = []
        window.bridge.submit_tool = (  # type: ignore[method-assign]
            lambda name, arguments, **k: calls.append((name, arguments)) or "req-next"
        )

        # Liste hiç yüklenmediyse Failed olayı not yenilemesi başlatmaz.
        window._active_request = "r-unloaded"
        window._busy = True
        window._set_controls()
        window._handle_event(Failed("r-unloaded", "Cancelled", "İptal edildi."))
        assert not window.data_panel._notes_pending
        window._handle_event(State("ready", "Hazır", "r-unloaded"))
        QTest.qWait(40)
        assert calls == []

        # Liste yüklendikten sonra Failed olayı notların yenilenmesini sıraya alır.
        window.data_panel.accept_result(
            "memory_list",
            ToolResult(
                success=True,
                status="ok",
                message="1 not var.",
                data={
                    "notes": [
                        {
                            "id": 1,
                            "text": "Kayıtlı not",
                            "created_at": "2026-12-26T10:00:00+00:00",
                        }
                    ],
                    "unreadable": 0,
                },
            ),
        )
        window._active_request = "r-loaded"
        window._busy = True
        window._set_controls()
        window._handle_event(Failed("r-loaded", "Cancelled", "İptal edildi."))
        assert window.data_panel._notes_pending is True
        window._handle_event(State("ready", "Hazır", "r-loaded"))
        _wait(app, lambda: any(name == "memory_list" for name, _ in calls), timeout=2.0)
        assert [name for name, _ in calls] == ["memory_list"]
    finally:
        window._busy = False
        window._active_request = None
        _close_cleanly(app, window)


def _loaded_notes_window(app: QApplication, tmp_path: Path) -> tuple[Any, list[str]]:
    from artemis.tools.base import ToolResult

    window, calls = _window(app, tmp_path), []
    window.data_panel._demo = False
    window.bridge.submit_tool = (  # type: ignore[method-assign]
        lambda name, arguments, **k: calls.append(name) or f"r{len(calls)}"
    )
    window.data_panel.accept_result("memory_list", ToolResult(
        success=True, status="ok", message="", data={"notes": [], "unreadable": 0}
    ))
    return window, calls


def test_a_failing_note_list_is_not_requested_forever(app: QApplication, tmp_path: Path) -> None:
    from artemis.channels.desktop.bridge import Failed

    window, calls = _loaded_notes_window(app, tmp_path)
    try:
        window.data_panel.mark_notes_stale()
        for _ in range(5):
            QTest.qWait(20)
            request = window._active_request
            window._handle_event(Failed(request, "OSError", "Disk dolu."))
            window._handle_event(State("ready", "Hazır", request))
        QTest.qWait(40)
        assert calls.count("memory_list") == 1
    finally:
        window._busy = False
        _close_cleanly(app, window)


def test_a_chat_turn_refreshes_the_notes_when_the_card_is_seen(
    app: QApplication, tmp_path: Path
) -> None:
    from PySide6.QtGui import QShowEvent

    window, calls = _loaded_notes_window(app, tmp_path)
    try:
        window.data_panel.notes_may_have_changed()
        QTest.qWait(40)
        assert "memory_list" not in calls  # görünmeyen kart sohbeti meşgul etmez
        window.data_panel.showEvent(QShowEvent())
        QTest.qWait(40)
        assert calls.count("memory_list") == 1
    finally:
        window._busy = False
        _close_cleanly(app, window)
