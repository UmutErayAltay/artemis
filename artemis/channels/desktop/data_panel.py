"""Yerel geçmiş ve hatırlatma kontrolleri; tüm işlemler worker'ın tipli araç yolunda."""

from __future__ import annotations

from datetime import datetime
from html import escape
from typing import Any

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QShowEvent, QTextCursor
from PySide6.QtWidgets import (
    QComboBox,
    QFrame,
    QHBoxLayout,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPlainTextEdit,
    QPushButton,
    QSpinBox,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from artemis.channels.desktop.automation_panel import _human_when
from artemis.channels.desktop.page_kit import (
    AutoHideLabel,
    EmptyState,
    make_card,
    make_field,
    make_label,
    make_page_header,
    make_scroll_page,
)
from artemis.channels.desktop.widgets import HelpTip
from artemis.i18n import t
from artemis.text import search_fold
from artemis.tools.base import ToolResult
from artemis.tools.plugins.companion import ChangesArguments, RuleRemoveArguments
from artemis.tools.plugins.history import HistoryArguments
from artemis.tools.plugins.reminders import ReminderCancelArguments, ReminderListArguments

_STATES = {
    "pending": "Bekliyor",
    "claimed": "İşleniyor",
    "delivered": "Teslim edildi",
    "failed": "Başarısız",
    "missed": "Kaçırıldı",
    "uncertain": "Teslim doğrulanamadı",
    "cancelled": "İptal edildi",
}

def _fold(text: str) -> str:
    """Türkçe i/ı/İ/I ayrımını arama için eşitler; salt casefold 'IŞIK' ile 'ışık'ı eşlemez."""
    return search_fold(text)


def _when(created_at: str) -> str:
    """Kayıttaki UTC damgası ('2026-12-25T00:40:12+00:00') yerel 'Bugün 03:40' olur.

    Dilimsiz damga (hatırlatmanın yerel saati) olduğu gibi yerel sayılır."""
    try:
        return _human_when(datetime.fromisoformat(created_at).astimezone(), datetime.now())
    except (ValueError, OSError, OverflowError):  # Windows 1970 öncesinde OSError verir
        return created_at


_HELP_RETENTION = (
    "Süreyi kaydeder ve bundan eski konuşmaları hemen siler; geri gelmez, yedek değildir. 0 "
    "seçiliyse bir şey silinmez. Onay sorar."
)
_HELP_DELETE = (
    "Tüm konuşma arşivini siler ve dosyayı yeniden yazar; geri alınamaz. Öz notlar, denetim "
    "günlüğü ve proje işi kayıtları kalır. SSD/yedek kopyalarını kapsamaz. Onay sorar."
)


class DataPanel(QWidget):
    tool_requested = Signal(str, object)

    def __init__(self, *, demo: bool = False) -> None:
        super().__init__()
        self._demo = demo
        self._busy = True
        self._history_loaded = False
        self._auto_tried = False
        self._loaded_days = 0
        self._turns: list[dict[str, Any]] = []
        self._turn_total = 0
        self._memory_loaded = False
        self._memory_pending = False
        self._reminders_pending = False
        self._history_error = ""
        self._undo_buttons: list[QPushButton] = []
        outer = make_scroll_page(self)
        layout = outer  # genişlik sınırı ve ortalama ortak kabuktan (make_scroll_page) gelir
        layout.setSpacing(16)
        layout.addWidget(
            make_page_header(
                t("Geçmiş"),
                t(
                    "Konuşma geçmişini incele, saklama süresini ayarla, "
                    "hatırlatma teslimlerini izle."
                ),
            )
        )

        # Kart 1: konuşma geçmişi.
        history_card, hist = make_card()
        header = QHBoxLayout()
        header.setSpacing(8)
        header.addWidget(make_label(t("Konuşma geçmişi"), "sectionTitle"))
        header.addStretch()
        self.history = QPushButton(t("Yenile"))
        self.history.setAccessibleName(t("Konuşma geçmişini göster veya yenile"))
        self.history.clicked.connect(self._request_history)
        header.addWidget(self.history)
        hist.addLayout(header)
        self.count_label = AutoHideLabel()
        hist.addWidget(self.count_label)
        # Arama yalnız yüklenmiş satırları süzer; yeni veri kaynağı ya da araç çağrısı yok.
        self.search = QLineEdit()
        self.search.setClearButtonEnabled(True)
        self.search.setPlaceholderText(t("Konuşmalarda ara: bir kelime ya da tarih yaz"))
        self.search.setAccessibleName(t("Geçmişte ara"))
        self.search.textChanged.connect(lambda _: self._render_history())
        hist.addWidget(make_field(t("Geçmişte ara"), self.search))
        self.preview = QPlainTextEdit()
        self.preview.setReadOnly(True)
        self.preview.setAccessibleName(t("Konuşma geçmişi"))
        # "Yüklenmedi" eylem sunar (Yükle); "yüklendi, boş" düz cümledir (_render_history).
        self.history_empty = EmptyState(
            t("Henüz yüklenmedi"),
            t("Konuşma geçmişini görmek için yükle."),
            t("Geçmişi yükle"),
        )
        if self.history_empty.action_button is not None:
            self.history_empty.action_button.clicked.connect(self._request_history)
        self.history_stack = QStackedWidget()
        self.history_stack.setMinimumHeight(160)
        self.history_stack.addWidget(self.preview)
        self.history_stack.addWidget(self.history_empty)
        self.history_stack.setCurrentIndex(1)
        hist.addWidget(self.history_stack, 1)
        layout.addWidget(history_card, 1)

        # Saklama ve silme sayfanın sonunda yan yana durur: ikisi de konuşma siler.
        keep_card, keep = make_card()
        # Etiket üstte, iki kısa satır yardım; Uygula değer değişene dek pasif.
        self.days = QSpinBox()
        self.days.setRange(0, 36500)
        self.days.setSuffix(t(" gün"))
        self.days.setSpecialValueText(t("Otomatik silme kapalı"))
        self.days.setAccessibleName(t("Saklama süresi"))
        # Kutunun iç satırı çerçeveye bitişik başlar (QSS dolgusu ona işlemez): metin diğer
        # girişlerle aynı 8px içeriden başlasın (UX-10).
        self.days.lineEdit().setTextMargins(8, 0, 0, 0)  # type: ignore[union-attr]
        # Ok düğmeleri kutuyu ~39px'e uzatıyordu; tema ölçüsü: 26 + 2*4 dolgu + 2*1 çerçeve = 36.
        self.days.setFixedHeight(36)
        self.days.valueChanged.connect(lambda _: self.set_busy(self._busy))
        self.retention = QPushButton(t("Uygula"))
        self.retention.clicked.connect(
            lambda: self.tool_requested.emit(
                "conversation_history",
                HistoryArguments(action="retention", retention_days=self.days.value()),
            )
        )
        retention_row = QHBoxLayout()
        retention_row.setSpacing(8)
        retention_row.addWidget(make_field(t("Saklama süresi"), self.days, t(_HELP_RETENTION)))
        # Düğme alt kenara hizalı: alan etiketi üstte olsa da düğme kutuyla aynı çizgide durur.
        retention_row.addWidget(self.retention, 0, Qt.AlignmentFlag.AlignBottom)
        retention_row.addStretch()
        keep.addLayout(retention_row)
        self.retention_hint = make_label(
            t(
                "0 yazarsan otomatik silme kapalı kalır.\n"
                "Pozitif süre, daha eski konuşmaları hemen siler; öz notlar kalır."
            ),
            "fieldLabel",
        )
        keep.addWidget(self.retention_hint)

        # Kart 2: hatırlatma teslimleri.
        reminder_card, rem = make_card()
        rem_header = QHBoxLayout()
        rem_header.setSpacing(8)
        rem_header.addWidget(make_label(t("Hatırlatmalar"), "sectionTitle"), 1)
        self.filter = QComboBox()
        self.filter.addItem(t("Tüm teslim durumları"), "all")
        for state, label in _STATES.items():
            self.filter.addItem(t(label), state)
        self.filter.activated.connect(self._request_reminders)
        self.refresh = QPushButton(t("Yenile"))
        self.refresh.setAccessibleName(t("Hatırlatmaları yenile"))
        self.refresh.clicked.connect(self._request_reminders)
        rem_header.addWidget(self.refresh)
        rem.addLayout(rem_header)
        # Kısa etiket + ayrı uyarı satırı: kullanıcı ne olacağını okur, düğme uzun cümle olmaz.
        self.retry = QPushButton(t("Yeniden dene"))
        self.retry.setObjectName("amber")
        # Tek başına neyi yeniden denediği belli olmuyordu: ipucu ve ekran okuyucu adı söyler.
        retry_tip = t(
            "Listede seçili hatırlatma teslimini yeniden dener. "
            "Yalnız başarısız, belirsiz veya kaçırılmış teslimlerde açılır."
        )
        self.retry.setToolTip(retry_tip)
        self.retry.setAccessibleName(t("Seçili hatırlatma teslimini yeniden dene"))
        self.retry.clicked.connect(self._retry)
        self.retry_warning = make_label(t("Çift bildirim olabilir"), "warnNote")
        self.retry_warning.setVisible(False)
        retry_col = QVBoxLayout()
        retry_col.setSpacing(4)
        retry_row = QHBoxLayout()
        retry_row.setSpacing(6)
        retry_row.addWidget(self.retry)
        retry_col.addLayout(retry_row)
        retry_col.addWidget(self.retry_warning, 0, Qt.AlignmentFlag.AlignRight)
        filter_row = QHBoxLayout()
        filter_row.setSpacing(8)
        filter_row.addWidget(make_field(t("Teslim durumu"), self.filter))
        filter_row.addStretch()
        filter_row.addLayout(retry_col)
        filter_row.setAlignment(retry_col, Qt.AlignmentFlag.AlignBottom)
        rem.addLayout(filter_row)
        self.items = QListWidget()
        self.items.setAccessibleName(t("Hatırlatma teslimleri"))
        self.items.currentRowChanged.connect(lambda _: self.set_busy(self._busy))
        self.items_empty = EmptyState(t("Henüz yüklenmedi"), t("Görmek için Yenile'ye bas."))
        self.items_stack = QStackedWidget()
        self.items_stack.setFixedHeight(144)
        self.items_stack.addWidget(self.items)
        self.items_stack.addWidget(self.items_empty)
        self.items_stack.setCurrentIndex(1)
        rem.addWidget(self.items_stack, 1)
        layout.addWidget(reminder_card)

        # Kart 3: Artemis'in kendi hafıza dosyalarına yazdıkları; geri alma araç kapısından geçer.
        memory_card, mem = make_card()
        mem_header = QHBoxLayout()
        mem_header.setSpacing(8)
        mem_header.addWidget(make_label(t("Kurallar"), "sectionTitle"))
        mem_header.addStretch()
        self.memory_refresh = QPushButton(t("Yenile"))
        self.memory_refresh.setAccessibleName(t("Kuralları yenile"))
        self.memory_refresh.clicked.connect(self._request_memory)
        mem_header.addWidget(self.memory_refresh)
        mem.addLayout(mem_header)
        mem.addWidget(
            make_label(
                t("Artemis'in şu an uyduğu kalıcı kurallar. Kaldır onay sorar ve kuralı siler."),
                "fieldLabel",
            )
        )
        self.memory_rows = QVBoxLayout()
        self.memory_rows.setSpacing(8)
        self.memory_rows.setContentsMargins(0, 0, 0, 0)
        rows_box = QWidget()
        rows_box.setLayout(self.memory_rows)
        self.memory_empty = EmptyState(t("Henüz yüklenmedi"), t("Görmek için Yenile'ye bas."))
        self.memory_stack = QStackedWidget()
        self.memory_stack.addWidget(rows_box)
        self.memory_stack.addWidget(self.memory_empty)
        self.memory_stack.setCurrentIndex(1)
        mem.addWidget(self.memory_stack)
        layout.addWidget(memory_card)
        self.notice = AutoHideLabel()
        layout.addWidget(self.notice)
        layout.addWidget(keep_card)

        # Yıkıcı eylem sayfanın en altında kendi bloğunda; onay akışı araç kapısında kalır.
        layout.addWidget(self._build_danger_zone())
        self.set_busy(True)

    def _build_danger_zone(self) -> QFrame:
        self.danger_zone = QFrame()
        self.danger_zone.setObjectName("dangerZone")
        danger = QVBoxLayout(self.danger_zone)
        danger.setContentsMargins(16, 16, 16, 16)
        danger.setSpacing(8)
        danger.addWidget(make_label(t("Tehlikeli işlemler"), "sectionTitle"))
        danger.addWidget(
            make_label(
                t(
                    "Tüm konuşma geçmişini siler; öz notlar kalır. "
                    "Disk ve yedeklerden güvenli silme garantisi vermez."
                ),
                "fieldLabel",
            )
        )
        self.delete = QPushButton(t("Tüm konuşma geçmişini sil…"))
        self.delete.setObjectName("danger")
        self.delete.clicked.connect(
            lambda: self.tool_requested.emit(
                "conversation_history", HistoryArguments(action="delete")
            )
        )
        self.delete_reason = AutoHideLabel()
        delete_row = QHBoxLayout()
        delete_row.setSpacing(12)
        delete_row.addWidget(self.delete, 0, Qt.AlignmentFlag.AlignLeft)
        delete_row.addWidget(HelpTip(t(_HELP_DELETE)), 0, Qt.AlignmentFlag.AlignVCenter)
        delete_row.addWidget(self.delete_reason)
        delete_row.addStretch(1)
        danger.addLayout(delete_row)
        return self.danger_zone

    def _request_history(self) -> None:
        self.tool_requested.emit("conversation_history", HistoryArguments(action="list"))

    def _request_memory(self) -> None:
        self.tool_requested.emit("memory_changes", ChangesArguments(limit=20))

    def _request_reminders(self) -> None:
        self.tool_requested.emit(
            "reminder_list", ReminderListArguments(state=self.filter.currentData())
        )

    def _remove_clicked(self) -> None:
        button = self.sender()
        if button is not None:
            self.tool_requested.emit(
                "memory_rule_remove", RuleRemoveArguments(text=button.property("rule"))
            )

    def _render_memory(self, rules: list[str]) -> None:
        while self.memory_rows.count():
            child = self.memory_rows.takeAt(0)
            widget = child.widget() if child is not None else None
            if widget is not None:
                widget.setParent(None)
                widget.deleteLater()
        self._undo_buttons = []
        for rule in rules:
            row = QFrame()
            row.setObjectName("card")
            lay = QHBoxLayout(row)
            lay.setContentsMargins(12, 8, 12, 8)
            lay.setSpacing(8)
            text = make_label(rule, "rowTitle")
            text.setWordWrap(True)
            lay.addWidget(text, 1)
            remove = QPushButton(t("Kaldır"))
            remove.setAccessibleName(t("Kuralı kaldır: {rule}").format(rule=rule))
            remove.setProperty("rule", rule)
            remove.clicked.connect(self._remove_clicked)
            self._undo_buttons.append(remove)
            lay.addWidget(remove, 0, Qt.AlignmentFlag.AlignTop)
            self.memory_rows.addWidget(row)
        if rules:
            self.memory_stack.setCurrentIndex(0)
        else:
            self.memory_empty.set_text(t("Kural yok"), t("Artemis'e kalıcı bir kural söylemedin."))
            self.memory_stack.setCurrentIndex(1)

    def _flush_memory_request(self) -> None:
        """Sıradaki bekleyen liste; her seferinde bir istek (köprü aynı anda tek iş alır)."""
        if self._busy or self._demo:
            return
        if self._memory_pending:
            self._memory_pending = False
            self._request_memory()
        elif self._reminders_pending:
            self._reminders_pending = False
            self._request_reminders()

    def showEvent(self, event: QShowEvent) -> None:
        super().showEvent(event)
        self._schedule_autoload()

    def _schedule_autoload(self) -> None:
        # Doğrudan emit, çağıran _set_controls'un ortasında yeniden girişe yol açar; olay
        # döngüsüne ertelenir ve koşullar o anda yeniden denetlenir.
        if not self._auto_tried and not self._history_loaded:
            QTimer.singleShot(0, self, self._autoload)

    def _autoload(self) -> None:
        """Sayfa ilk görününce salt-okunur "list" bir kez istenir; demo/meşgulken istenmez.

        Hata olursa tekrar denenmez (döngü yok); elle Yenile her zaman çalışır.
        """
        if (
            self._auto_tried
            or self._history_loaded
            or self._busy
            or self._demo
            or not self.isVisible()
        ):
            return
        self._auto_tried = True
        self._request_history()

    def _render_history(self) -> None:
        """Yüklü turları arama kutusuna göre süz; casefold Türkçe büyük/küçük harf için yeterli."""
        needle = _fold(self.search.text().strip())
        self.count_label.setText(
            t("{total} konuşma turundan {shown} tanesi gösteriliyor.").format(
                total=self._turn_total, shown=len(self._turns)
            )
            if self._turn_total > len(self._turns)
            else ""
        )
        turns = [
            t
            for t in self._turns
            if not needle
            or needle
            in _fold(f"{t['created_at']} {_when(t['created_at'])} {t['user']} {t['answer']}")
        ]
        if not turns:
            if not self._history_loaded:
                self.history_empty.set_text(
                    t("Henüz yüklenmedi"), t("Konuşma geçmişini görmek için yükle.")
                )
            elif needle:
                self.history_empty.set_text(
                    t("Eşleşme yok"), t("Aramayı değiştir veya temizle.")
                )
            elif self._turn_total:
                self.history_empty.set_text(
                    t("Kayıtlar okunamadı"), t("Turlar bu Windows hesabıyla çözülemedi.")
                )
            else:
                self.history_empty.set_text(t("Kayıt yok"), t("Kayıtlı konuşma turu yok."))
            self.history_stack.setCurrentIndex(1)
            return
        self.preview.clear()
        for i, turn in enumerate(turns):  # en yeni üstte
            body = t("Sen: {user}\nArtemis: {answer}").format(
                user=turn["user"], answer=turn["answer"]
            )
            self.preview.appendHtml(
                ("<br>" if i else "")
                + f"<b>{escape(_when(turn['created_at']))}</b><br>"
                + f'<span style="white-space: pre-wrap">{escape(body)}</span>'
            )
        self.preview.moveCursor(QTextCursor.MoveOperation.Start)
        self.history_stack.setCurrentIndex(0)

    def set_busy(self, busy: bool) -> None:
        self._busy = busy
        enabled = not busy and not self._demo
        for widget in (self.history, self.filter, self.refresh):
            widget.setEnabled(enabled)
        action = self.history_empty.action_button
        if action is not None:
            action.setEnabled(enabled)
            # Yalnız "yüklenmedi" eylem sunar; yüklendi-boş durumunda düğme yoktur.
            action.setVisible(not self._history_loaded)
        loaded = enabled and self._history_loaded
        self.days.setEnabled(loaded)
        self.delete.setEnabled(loaded)
        # Uygula yalnız değer yüklü değerden farklıyken anlamlıdır.
        self.retention.setEnabled(loaded and self.days.value() != self._loaded_days)
        if self._demo:
            self.delete_reason.setText(t("Demo modunda kapalı."))
        elif not self._history_loaded:
            self.delete_reason.setText(t("Önce geçmişi yükle."))
        else:
            self.delete_reason.setText("")
        item = self.items.currentItem()
        data = item.data(Qt.ItemDataRole.UserRole) if item is not None else None
        self.retry.setEnabled(
            enabled
            and data is not None
            and data["state"]
            in {
                "failed",
                "uncertain",
                "missed",
            }
        )
        # Yalnız yeniden denenebilen satır seçiliyken görünür; tek başına ne yaptığı belirsizdi.
        self.retry.setVisible(self.retry.isEnabled())
        self.retry_warning.setVisible(self.retry.isEnabled())
        self.memory_refresh.setEnabled(enabled)
        for button in self._undo_buttons:
            button.setEnabled(enabled)
        if enabled:
            self._schedule_autoload()
            if self._memory_pending or self._reminders_pending:
                # Tür/yeniden giriş nedeniyle doğrudan emit yok; olay döngüsüne ertelenir.
                QTimer.singleShot(0, self, self._flush_memory_request)

    def _retry(self) -> None:
        item = self.items.currentItem()
        if item is not None:
            data = item.data(Qt.ItemDataRole.UserRole)
            self.tool_requested.emit(
                "reminder_retry", ReminderCancelArguments(reminder_id=data["reminder_id"])
            )

    def accept_result(self, tool_name: str, result: ToolResult) -> None:
        # Başarılı listeleme kendini gösterir. Hatırlatma ve kural listesinin hatası kendi
        # kartına yazılır: üçü art arda yüklenir, ortak satırda biri ötekini ezerdi.
        empty, stack = {
            "memory_changes": (self.memory_empty, self.memory_stack),
            "reminder_list": (self.items_empty, self.items_stack),
        }.get(tool_name, (None, None))
        if empty is not None and stack is not None:
            if not result.success:
                empty.set_text(t("Yüklenemedi"), result.message)
                stack.setCurrentIndex(1)
        elif not (result.success and "recent_turns" in result.data):
            self.notice.setText(result.message)
            if tool_name == "conversation_history" and not result.success:
                self._history_error = result.message
        if result.success and (
            self.notice.text() == t("Başka işlem sürüyor; istek çalıştırılmadı.")
            or (tool_name == "conversation_history" and self.notice.text() == self._history_error)
        ):
            self.notice.setText("")  # yenileme başardı: eski hata kalmasın
        if tool_name in ("memory_change_undo", "memory_rule_remove", "memory_rule_add"):
            # Çakışma dahil her sonuçta liste tazelenir; iş bitip meşguliyet kalkınca istenir.
            self._memory_pending = True
        if not result.success:
            return
        if tool_name == "conversation_history":
            if not self._memory_loaded:
                self._memory_loaded = True
                self._memory_pending = True
                self._reminders_pending = True
            self._history_loaded = True
            self._loaded_days = result.data["retention_days"]
            self.days.setValue(result.data["retention_days"])
            self._turn_total = result.data["turns"]
            if result.data.get("action") == "retention":
                # Saklama sonucu tur listesi taşımaz; boş liste "Kayıt yok" sanılmasın diye
                # eski liste korunur ve güncel liste yeniden istenir.
                self._render_history()
                self._request_history()
                return
            self._turns = list(result.data.get("recent_turns", []))
            self._render_history()
        elif tool_name == "reminder_list":
            self.items.clear()
            for reminder in result.data.get("reminders", []):
                row: dict[str, Any] = reminder
                raw_state = _STATES.get(row["state"], row["state"])
                state_text = t(raw_state) if isinstance(raw_state, str) else str(raw_state)
                item = QListWidgetItem(
                    t("{state} · {due_local} · {text}").format(
                        state=state_text, due_local=_when(row["due_local"]), text=row["text"]
                    )
                )
                item.setData(Qt.ItemDataRole.UserRole, row)
                self.items.addItem(item)
            if self.items.count() >= 100:
                self.notice.setText(result.message)  # liste son 100 kayıtta kesilir
            if self.items.count():
                self.items_stack.setCurrentIndex(0)
            else:
                self.items_empty.set_text(
                    t("Kayıt yok"), t("Bu filtreye uyan hatırlatma yok.")
                )
                self.items_stack.setCurrentIndex(1)
        elif tool_name == "memory_changes":
            self._render_memory(list(result.data.get("rules", [])))
        elif tool_name == "reminder_retry":
            # Aynı eski kaydı ikinci kez tıklamayı önle; geçmiş yenilenince seçilebilir.
            self.items.setCurrentRow(-1)
        self.set_busy(self._busy)
