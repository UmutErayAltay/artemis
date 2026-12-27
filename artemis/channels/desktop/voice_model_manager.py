"""Ayarlar > Ses ve Hakkında: ses modeli sağlık yöneticisi bileşeni (ADR 0088)."""

from __future__ import annotations

import contextlib
import inspect
import sys
import threading
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any, cast

import httpx
from PySide6.QtCore import QSize, Qt, QThread, Signal
from PySide6.QtGui import QCloseEvent
from PySide6.QtWidgets import (
    QCheckBox,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from artemis.channels.desktop.form_kit import button_row, meta_label
from artemis.channels.desktop.page_kit import PathHint
from artemis.channels.desktop.thread_shutdown import DETACHED, shutdown_thread, start_unparented
from artemis.channels.voice.ema_addon import (
    EMA_APPROX_DISK_MB,
    EMA_APPROX_DOWNLOAD_MB,
)
from artemis.channels.voice.model_health import (
    _PIPER_VOICE_RE,
    VoiceModelEntry,
    clean_voice_model,
    download_piper_voice_by_id,
    download_voice_model,
    format_size_bytes,
    import_piper_voice_files,
    inventory_voice_models,
    summarize_health,
    verify_voice_model,
)
from artemis.i18n import current_language, localize, t

_DETACHED = DETACHED

InventoryFn = Callable[[Path], list[VoiceModelEntry]]
EntryOpFn = Callable[[str, Path], VoiceModelEntry]
PiperImportFn = Callable[[Path, Path, bool], VoiceModelEntry]
PiperIdDownloadFn = Callable[[str, Path], VoiceModelEntry]


def _status_badge(status: str) -> str:
    if status == "ok":
        return t("Hazır")
    if status == "outdated":
        return t("Güncelleme gerekli")
    if status == "corrupt":
        return t("Bozuk")
    return t("Eksik")


def _family_name(family: str) -> str:
    if family == "whisper":
        return "Whisper"
    if family == "piper":
        return "Piper"
    if family == "silero":
        return "Silero VAD"
    if family == "dfn3":
        return "DeepFilterNet3"
    if family == "ema":
        return "EMA"
    return family


def _ready_message(entry: VoiceModelEntry) -> str:
    """İndirme sonu iletisi; özet/revizyon sabitlenmemiş Piper/Whisper için uyarı ekler (SE7)."""
    msg = t("{label} indirildi ve hazır.").format(label=localize(entry.label))
    if entry.family in ("piper", "whisper") and entry.integrity != "sha256_ok":
        msg += " " + t("Uyarı: bu model için SHA-256 özeti sabitli değil, içerik doğrulanamadı.")
    return msg


class _ModelOpThread(QThread):
    """Envanter, doğrulama, indirme ve temizleme işlerini GUI dışında yürütür."""

    completed = Signal(int, str, object, str)
    failed = Signal(int, str, str)
    progress = Signal(int, object, object)
    phase = Signal(int, str)

    def __init__(
        self,
        generation: int,
        op: str,
        work: Callable[[], tuple[list[VoiceModelEntry], str]],
        parent: QWidget | None = None,
        *,
        progress_work: (
            Callable[[Callable[[int, int | None], None]], tuple[list[VoiceModelEntry], str]]
            | None
        ) = None,
        phase_progress_work: (
            Callable[
                [Callable[[int, int | None], None], Callable[[str], None]],
                tuple[list[VoiceModelEntry], str],
            ]
            | None
        ) = None,
    ) -> None:
        super().__init__(parent)
        self.generation = generation
        self.op = op
        self._work = work
        self._progress_work = progress_work
        self._phase_progress_work = phase_progress_work

    def _emit_progress(self, done: int, total: int | None) -> None:
        if not self.isInterruptionRequested():
            self.progress.emit(self.generation, done, total)

    def _emit_phase(self, stage: str) -> None:
        if not self.isInterruptionRequested():
            self.phase.emit(self.generation, stage)

    def run(self) -> None:
        # BaseException dahil her yolda GUI bir sonuç almalı (durum etiketi takılı kalmasın).
        reported = False
        try:
            if self._phase_progress_work is not None:
                entries, message = self._phase_progress_work(
                    self._emit_progress, self._emit_phase
                )
            elif self._progress_work is not None:
                entries, message = self._progress_work(self._emit_progress)
            else:
                entries, message = self._work()
            if not self.isInterruptionRequested():
                self.completed.emit(self.generation, self.op, entries, message)
            reported = True
        except (OSError, ValueError, RuntimeError, ImportError, httpx.HTTPError) as error:
            reported = True
            self.failed.emit(
                self.generation, self.op, localize(str(error)) or type(error).__name__
            )
        except Exception as error:  # noqa: BLE001 - İşçi iş parçacığı sınırı: beklenmeyen tür de failed sinyaliyle GUI'ye bildirilir, durum etiketi takılı kalmaz.
            reported = True
            self.failed.emit(
                self.generation, self.op, localize(str(error)) or type(error).__name__
            )
        finally:
            if not reported:
                exc_type = sys.exc_info()[0]
                self.failed.emit(
                    self.generation, self.op, exc_type.__name__ if exc_type else "Interrupted"
                )


class VoiceModelManagerWidget(QFrame):
    """Whisper, Piper, Silero VAD ve DFN3 ses modellerini yöneten ortak kart."""

    models_changed = Signal(object)

    def __init__(
        self,
        config_path: Path,
        parent: QWidget | None = None,
        *,
        demo: bool = False,
        defer_load: bool = False,
        inventory_fn: InventoryFn | None = None,
        verify_fn: EntryOpFn | None = None,
        download_fn: EntryOpFn | None = None,
        clean_fn: EntryOpFn | None = None,
        import_piper_fn: PiperImportFn | None = None,
        download_piper_id_fn: PiperIdDownloadFn | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("card")
        self._config_path = Path(config_path)
        self._demo = demo
        self._inventory_fn: InventoryFn = inventory_fn or inventory_voice_models
        self._verify_fn: EntryOpFn = verify_fn or verify_voice_model
        self._custom_download_fn: EntryOpFn | None = download_fn
        self._download_fn: EntryOpFn = download_fn or download_voice_model
        self._clean_fn: EntryOpFn = clean_fn or clean_voice_model
        self._import_piper_fn: PiperImportFn = import_piper_fn or (
            lambda src, cfg, ow: import_piper_voice_files(src, cfg, overwrite=ow)
        )
        self._download_piper_id_fn: PiperIdDownloadFn = download_piper_id_fn or (
            lambda vid, cfg: download_piper_voice_by_id(vid, cfg)
        )
        self._all_entries: list[VoiceModelEntry] = []
        self._entries: list[VoiceModelEntry] = []  # listede görünenler (satır dizini = satır)
        self._thread: _ModelOpThread | None = None
        self._current_op: str = ""
        self._cancel_event = threading.Event()
        self._generation = 0

        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setSpacing(8)

        self.title_label = QLabel(t("Ses modelleri"))
        self.title_label.setObjectName("sectionTitle")
        self.refresh_button = QPushButton(t("Yenile"))
        self.refresh_button.setAccessibleName(t("Ses modellerini yenile"))
        self.refresh_button.setToolTip(
            t("Yerel diskteki Whisper, Piper, Silero VAD ve DFN3 dosyalarını yeniden tarar.")
        )
        self.refresh_button.clicked.connect(self.trigger_refresh)

        self.verify_all_button = QPushButton(t("Tümünü doğrula"))
        self.verify_all_button.setAccessibleName(t("Tüm ses modellerini doğrula"))
        self.verify_all_button.setToolTip(
            t("Kurulu modellerin SHA-256 ve bütünlük denetimini arka planda çalıştırır.")
        )
        self.verify_all_button.clicked.connect(self.trigger_verify_all)
        header = QHBoxLayout()
        header.setSpacing(8)
        header.addWidget(self.title_label, 1)
        header.addWidget(self.refresh_button)
        header.addWidget(self.verify_all_button)
        layout.addLayout(header)

        self.summary_label = meta_label("")
        self.summary_label.setAccessibleName(t("Ses modelleri özeti"))
        layout.addWidget(self.summary_label)

        # Varsayılan liste yalnız uygulama dilindekileri gösterir; tercih yalnız oturumluk.
        self.show_all_check = QCheckBox(t("Tüm dilleri göster"))
        self.show_all_check.setAccessibleName(t("Tüm dillerdeki ses modellerini göster"))
        self.show_all_check.toggled.connect(lambda _on: self.apply_entries(self._all_entries))
        layout.addWidget(self.show_all_check)

        self.model_list = QListWidget()
        self.model_list.setAccessibleName(t("Ses modelleri listesi"))
        self.model_list.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        )
        self.model_list.setTextElideMode(Qt.TextElideMode.ElideRight)
        self.model_list.setMinimumHeight(140)
        self.model_list.setMaximumHeight(190)
        self.model_list.currentRowChanged.connect(self._on_selection_changed)
        layout.addWidget(self.model_list)

        self.detail_label = meta_label("")
        self.detail_label.setAccessibleName(t("Seçili ses modeli ayrıntısı"))
        layout.addWidget(self.detail_label)

        self.path_label = PathHint()
        self.path_label.setAccessibleName(t("Seçili ses modeli yolu"))
        layout.addWidget(self.path_label)

        self.download_button = QPushButton(t("İndir"))
        self.download_button.setObjectName("primary")
        self.download_button.setAccessibleName(t("Seçili ses modelini indir"))
        self.download_button.clicked.connect(lambda: self.trigger_download())

        self.cancel_button = QPushButton(t("İptal"))
        self.cancel_button.setAccessibleName(t("İndirmeyi iptal et"))
        self.cancel_button.setVisible(False)
        self.cancel_button.clicked.connect(self._on_cancel_clicked)

        self.verify_button = QPushButton(t("Doğrula"))
        self.verify_button.setAccessibleName(t("Seçili ses modelini doğrula"))
        self.verify_button.clicked.connect(lambda: self.trigger_verify())

        self.clean_button = QPushButton(t("Temizle"))
        self.clean_button.setAccessibleName(t("Seçili ses modelini temizle"))
        self.clean_button.clicked.connect(lambda: self.trigger_clean())

        layout.addLayout(
            button_row(
                self.download_button,
                self.cancel_button,
                self.verify_button,
                self.clean_button,
            )
        )

        self.import_piper_button = QPushButton(t("Dosyadan Piper sesi ekle…"))
        self.import_piper_button.setAccessibleName(t("Dosyadan Piper sesi ekle…"))
        self.import_piper_button.setToolTip(
            t("Yerel .onnx ve .onnx.json Piper ses dosyalarını modeller klasörüne kopyalar.")
        )
        self.import_piper_button.clicked.connect(self._on_import_piper_clicked)
        layout.addLayout(button_row(self.import_piper_button))

        piper_id_row = QHBoxLayout()
        piper_id_row.setSpacing(8)
        self.piper_id_input = QLineEdit()
        self.piper_id_input.setMaxLength(128)
        self.piper_id_input.setPlaceholderText(t("ör. de_DE-thorsten-medium"))
        self.piper_id_input.setAccessibleName(t("Piper ses kimliği"))
        self.piper_id_input.returnPressed.connect(lambda: self.trigger_download_piper_id())
        self.piper_id_download_button = QPushButton(t("Piper ses kimliği ile indir"))
        self.piper_id_download_button.setToolTip(
            t("Resmi Piper ses kimliğiyle Hugging Face üzerinden ses indirir.")
        )
        self.piper_id_download_button.clicked.connect(
            lambda: self.trigger_download_piper_id()
        )
        piper_id_row.addWidget(self.piper_id_input, 1)
        piper_id_row.addWidget(self.piper_id_download_button)
        layout.addLayout(piper_id_row)

        self.status_label = meta_label("")
        self.status_label.setAccessibleName(t("Ses modeli işlem durumu"))
        layout.addWidget(self.status_label)

        if defer_load:
            # Envanter Piper özetleri/Whisper önbelleği için dosya okur: GUI'yi bekletmesin.
            self.trigger_refresh(quiet=True)
        else:
            self.refresh()

    def heightForWidth(self, width: int) -> int:
        hfw = super().heightForWidth(width)
        min_h = super().minimumSizeHint().height()
        return max(hfw, min_h)

    def minimumSizeHint(self) -> QSize:
        hint = super().minimumSizeHint()
        if self.hasHeightForWidth() and self.width() > 0:
            hfw = super().heightForWidth(self.width())
            if hfw > hint.height():
                hint.setHeight(hfw)
        return hint

    def sizeHint(self) -> QSize:
        return super().sizeHint().expandedTo(self.minimumSizeHint())

    def entries(self) -> list[VoiceModelEntry]:
        return list(self._all_entries)

    def _is_visible(self, entry: VoiceModelEntry) -> bool:
        """Dil eşleşen, dilden bağımsız, kurulu ya da yapılandırılmış modeller her zaman görünür."""
        return (
            self.show_all_check.isChecked()
            or entry.language is None
            or entry.language == current_language()
            or entry.status != "missing"
            or entry.active
        )

    def selected_entry(self) -> VoiceModelEntry | None:
        row = self.model_list.currentRow()
        if 0 <= row < len(self._entries):
            return self._entries[row]
        return None

    def select_entry(self, entry_id: str) -> bool:
        for row, entry in enumerate(self._entries):
            if entry.id == entry_id:
                self.model_list.setCurrentRow(row)
                return True
        return False

    def set_demo(self, demo: bool) -> None:
        self._demo = demo
        self._sync_buttons()

    def refresh(self) -> list[VoiceModelEntry]:
        """Envanteri hemen okur ve arayüzü günceller (açılış/yenileme için hafif)."""
        entries = self._inventory_fn(self._config_path)
        self.apply_entries(entries)
        return entries

    def apply_entries(
        self,
        entries: Sequence[VoiceModelEntry],
        *,
        status_text: str | None = None,
    ) -> None:
        """Hazır envanter listesini sinyal yaymadan arayüze uygular."""
        current = self.selected_entry()
        selected_id = current.id if current is not None else None
        self._all_entries = list(entries)
        self._entries = [e for e in self._all_entries if self._is_visible(e)]
        summary = summarize_health(self._all_entries)
        if summary.outdated_count:
            summary_text = t(
                "{ok}/{total} hazır · Güncelleme: {outdated} · "
                "Eksik: {missing} · Bozuk: {corrupt} · Disk: {size}"
            ).format(
                ok=summary.ok_count,
                total=summary.total,
                outdated=summary.outdated_count,
                missing=summary.missing_count,
                corrupt=summary.corrupt_count,
                size=format_size_bytes(summary.total_size_bytes),
            )
        else:
            summary_text = t(
                "{ok}/{total} hazır · Eksik: {missing} · Bozuk: {corrupt} · Disk: {size}"
            ).format(
                ok=summary.ok_count,
                total=summary.total,
                missing=summary.missing_count,
                corrupt=summary.corrupt_count,
                size=format_size_bytes(summary.total_size_bytes),
            )
        self.summary_label.setText(summary_text)

        was_blocked = self.model_list.blockSignals(True)
        try:
            self.model_list.clear()
            restore_row = 0
            for idx, entry in enumerate(self._entries):
                size_text = (
                    format_size_bytes(entry.size_bytes) if entry.size_bytes > 0 else "—"
                )
                flags: list[str] = [_status_badge(entry.status), size_text]
                if entry.bundled:
                    flags.append(t("paket içi"))
                if entry.active:
                    flags.append(t("etkin"))
                text = f"{localize(entry.label)} · {' · '.join(flags)}"
                item = QListWidgetItem(text)
                item.setData(Qt.ItemDataRole.UserRole, entry.id)
                item.setToolTip(f"{_family_name(entry.family)} · {self._entry_detail_text(entry)}")
                self.model_list.addItem(item)
                if selected_id is not None and entry.id == selected_id:
                    restore_row = idx
            if self._entries:
                self.model_list.setCurrentRow(restore_row)
        finally:
            self.model_list.blockSignals(was_blocked)

        self._update_detail()
        self._sync_buttons()
        if status_text is not None:
            self.status_label.setText(status_text)

    def _on_selection_changed(self, _row: int) -> None:
        self._update_detail()
        self._sync_buttons()

    def _update_detail(self) -> None:
        entry = self.selected_entry()
        if entry is None:
            self.detail_label.setText(t("Listeden bir ses modeli seç."))
            self.path_label.set_full_text("", "")
            return
        detail = self._entry_detail_text(entry)
        self.detail_label.setText(
            f"{_family_name(entry.family)} · {_status_badge(entry.status)} · {detail}"
        )
        if entry.path is not None:
            path_str = str(entry.path)
            self.path_label.set_full_text(path_str, path_str)
        else:
            self.path_label.set_full_text(t("Konum: yerel diskte yok"), "")

    @staticmethod
    def _entry_detail_text(entry: VoiceModelEntry) -> str:
        if entry.family == "ema":
            if entry.status == "ok":
                if entry.size_bytes > 0:
                    size_text = format_size_bytes(entry.size_bytes)
                    return (
                        t("Etkin · Kurulu ({size}).").format(size=size_text)
                        if entry.active
                        else t("Kurulu ({size}).").format(size=size_text)
                    )
                return t("Etkin · Kurulu.") if entry.active else t("Kurulu.")
            if entry.status == "missing":
                return t(
                    "Kurulu değil (İndirme ~{download_mb} MB, diskte ~{disk_mb} MB)."
                ).format(
                    download_mb=EMA_APPROX_DOWNLOAD_MB,
                    disk_mb=EMA_APPROX_DISK_MB,
                )
            if entry.status == "outdated":
                return (
                    t("Etkin · Önceki bir EMA eklenti sürümü için kurulmuş; güncelleme gerekli.")
                    if entry.active
                    else t("Önceki bir EMA eklenti sürümü için kurulmuş; güncelleme gerekli.")
                )
        return localize(entry.detail)

    def _is_thread_running(self) -> bool:
        thread = self._thread
        if thread is None:
            return False
        try:
            return thread.isRunning()
        except RuntimeError:
            self._thread = None
            return False

    def _sync_buttons(self) -> None:
        busy = self._is_thread_running()
        entry = self.selected_entry()
        self.refresh_button.setEnabled(not busy)
        self.verify_all_button.setEnabled(not busy and bool(self._all_entries))
        self.import_piper_button.setEnabled(not busy and not self._demo)
        self.piper_id_input.setEnabled(not busy and not self._demo)
        self.piper_id_download_button.setEnabled(not busy and not self._demo)
        downloading = busy and self._current_op == "download"
        self.cancel_button.setVisible(downloading)
        self.cancel_button.setEnabled(downloading and not self._cancel_event.is_set())
        is_ema = entry is not None and entry.family == "ema"
        if entry is not None and entry.family == "ema" and entry.status == "outdated":
            self.download_button.setText(t("Güncelle"))
        elif is_ema:
            self.download_button.setText(t("Kur"))
        else:
            self.download_button.setText(t("İndir"))
        self.clean_button.setText(t("Kaldır") if is_ema else t("Temizle"))
        if entry is None:
            self.download_button.setEnabled(False)
            self.verify_button.setEnabled(False)
            self.clean_button.setEnabled(False)
            return
        self.download_button.setEnabled(
            not busy and not self._demo and entry.can_download
        )
        self.verify_button.setEnabled(
            not busy and entry.status != "missing"
        )
        self.clean_button.setEnabled(
            not busy and not self._demo and not entry.bundled and entry.can_clean
        )
        if entry.bundled:
            self.clean_button.setToolTip(
                t("Paket içi modeller (Silero VAD, DFN3) korunur ve silinemez.")
            )
        elif not entry.can_clean:
            self.clean_button.setToolTip(
                t("Yalnız indirilen önbellek modelleri temizlenebilir; özel klasörler korunur.")
            )
        else:
            self.clean_button.setToolTip(
                t("İndirilen model dosyalarını diskten temizler.")
            )

    def _start_task(
        self,
        op: str,
        busy_message: str,
        work: Callable[[], tuple[list[VoiceModelEntry], str]],
        *,
        progress_work: (
            Callable[[Callable[[int, int | None], None]], tuple[list[VoiceModelEntry], str]]
            | None
        ) = None,
        phase_progress_work: (
            Callable[
                [Callable[[int, int | None], None], Callable[[str], None]],
                tuple[list[VoiceModelEntry], str],
            ]
            | None
        ) = None,
    ) -> bool:
        if self._is_thread_running():
            return False
        self._generation += 1
        gen = self._generation
        self._current_op = op
        self._cancel_event = threading.Event()
        thread = _ModelOpThread(
            gen,
            op,
            work,
            progress_work=progress_work,
            phase_progress_work=phase_progress_work,
        )
        thread.completed.connect(self._on_task_done)
        thread.failed.connect(self._on_task_failed)
        thread.progress.connect(self._on_task_progress)
        thread.phase.connect(self._on_task_phase)
        thread.finished.connect(self._on_task_finished)
        self._thread = thread
        self.status_label.setText(busy_message)
        self._sync_buttons()
        start_unparented(thread)
        return True

    def _is_interrupted(self) -> bool:
        if self._cancel_event.is_set():
            return True
        current = QThread.currentThread()
        return current is not None and current.isInterruptionRequested()

    def _run_inventory(self) -> list[VoiceModelEntry]:
        fn = self._inventory_fn
        params: Mapping[str, inspect.Parameter]
        try:
            params = inspect.signature(fn).parameters
        except (TypeError, ValueError):
            params = {}
        if "cancelled" in params or any(
            p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values()
        ):
            invoker = cast(Any, fn)
            return cast(
                list[VoiceModelEntry],
                invoker(self._config_path, cancelled=self._is_interrupted),
            )
        return fn(self._config_path)

    def request_cancel(self) -> None:
        """Çalışan arka plan tarama veya indirme işine kesme/iptal bildirir."""
        self._cancel_event.set()
        thread = self._thread
        if thread is not None:
            with contextlib.suppress(RuntimeError):
                if thread.isRunning():
                    thread.requestInterruption()

    def trigger_refresh(self, *, quiet: bool = False) -> bool:
        """`quiet`: açılış/yenileme yüklemesi; modeller değişmediği için sinyal yaymaz."""

        def _work() -> tuple[list[VoiceModelEntry], str]:
            entries = self._run_inventory()
            return entries, "" if quiet else t("Ses modeli listesi güncellendi.")

        op = "load" if quiet else "refresh"
        return self._start_task(op, t("Ses modelleri taranıyor…"), _work)

    def trigger_verify_all(self) -> bool:
        snapshot = list(self._all_entries)

        def _work() -> tuple[list[VoiceModelEntry], str]:
            verified_by_id: dict[str, VoiceModelEntry] = {}
            for entry in snapshot:
                if self._is_interrupted():
                    break
                if entry.status != "missing":
                    verified_by_id[entry.id] = self._verify_fn(entry.id, self._config_path)
            if self._is_interrupted():
                return list(snapshot), ""
            entries = [
                verified_by_id.get(entry.id, entry)
                for entry in self._run_inventory()
            ]
            summary = summarize_health(entries)
            if summary.corrupt_count and summary.outdated_count:
                msg = t(
                    "Doğrulama tamamlandı: {corrupt} bozuk, {outdated} güncelleme gerekli."
                ).format(corrupt=summary.corrupt_count, outdated=summary.outdated_count)
            elif summary.corrupt_count:
                msg = t(
                    "Doğrulama tamamlandı: {corrupt} bozuk model bulundu."
                ).format(corrupt=summary.corrupt_count)
            elif summary.outdated_count:
                msg = t(
                    "Doğrulama tamamlandı: {outdated} model için güncelleme gerekli."
                ).format(outdated=summary.outdated_count)
            else:
                msg = t("Tüm kurulu modeller doğrulandı.")
            return entries, msg

        return self._start_task("verify_all", t("Tüm modeller doğrulanıyor…"), _work)

    def trigger_verify(self, entry_id: str | None = None) -> bool:
        if entry_id is not None:
            self.select_entry(entry_id)
        entry = self.selected_entry()
        if entry is None or entry.status == "missing":
            return False
        target_id = entry.id

        def _work() -> tuple[list[VoiceModelEntry], str]:
            verified = self._verify_fn(target_id, self._config_path)
            entries = [
                verified if item.id == verified.id else item
                for item in self._inventory_fn(self._config_path)
            ]
            if verified.status == "ok":
                msg = t("{label} doğrulandı ({detail}).").format(
                    label=localize(verified.label), detail=localize(verified.detail)
                )
            elif verified.status == "outdated":
                msg = t("{label} için güncelleme gerekli: {detail}").format(
                    label=localize(verified.label), detail=self._entry_detail_text(verified)
                )
            else:
                msg = t("{label} doğrulanamadı: {detail}").format(
                    label=localize(verified.label), detail=localize(verified.detail)
                )
            return entries, msg

        return self._start_task("verify", t("Model doğrulanıyor…"), _work)

    def trigger_download(self, entry_id: str | None = None) -> bool:
        if self._demo:
            return False
        if entry_id is not None:
            self.select_entry(entry_id)
        entry = self.selected_entry()
        if entry is None or not entry.can_download:
            return False
        target_id = entry.id

        def _work() -> tuple[list[VoiceModelEntry], str]:
            downloaded = self._download_fn(target_id, self._config_path)
            entries = self._inventory_fn(self._config_path)
            msg = _ready_message(downloaded)
            return entries, msg

        def _phase_progress_work(
            report: Callable[[int, int | None], None],
            report_phase: Callable[[str], None],
        ) -> tuple[list[VoiceModelEntry], str]:
            if self._custom_download_fn is not None:
                return _work()
            downloaded = download_voice_model(
                target_id,
                self._config_path,
                progress=report,
                phase=report_phase,
                cancelled=self._is_interrupted,
            )
            entries = self._run_inventory()
            msg = _ready_message(downloaded)
            return entries, msg

        return self._start_task(
            "download",
            t("Model indiriliyor…"),
            _work,
            phase_progress_work=_phase_progress_work,
        )

    def _on_cancel_clicked(self) -> None:
        self._cancel_event.set()
        self.cancel_button.setEnabled(False)

    def _on_task_phase(self, generation: int, stage: str) -> None:
        if generation != self._generation:
            return
        if stage == "downloading":
            self.status_label.setText(t("İndiriliyor…"))
        elif stage == "extracting":
            self.status_label.setText(t("Açılıyor…"))
        elif stage == "verifying":
            self.status_label.setText(t("Doğrulanıyor…"))
        elif stage == "installing":
            self.status_label.setText(t("Kuruluyor…"))

    def _on_task_progress(self, generation: int, done: object, total: object) -> None:
        if generation != self._generation or not isinstance(done, int):
            return
        if isinstance(total, int) and total > 0:
            pct = min(100, int(done * 100 // total))
            self.status_label.setText(
                t("İndiriliyor: %{pct} ({done} MB / {total} MB)").format(
                    pct=pct,
                    done=f"{done / 1e6:.1f}",
                    total=f"{total / 1e6:.1f}",
                )
            )
        else:
            self.status_label.setText(
                t("İndiriliyor: {done} MB").format(done=f"{done / 1e6:.1f}")
            )

    def trigger_clean(self, entry_id: str | None = None) -> bool:
        if self._demo:
            return False
        if entry_id is not None:
            self.select_entry(entry_id)
        entry = self.selected_entry()
        if entry is None or entry.bundled or not entry.can_clean:
            return False
        target_id = entry.id

        def _work() -> tuple[list[VoiceModelEntry], str]:
            cleaned = self._clean_fn(target_id, self._config_path)
            entries = self._inventory_fn(self._config_path)
            msg = t("{label} diskten temizlendi.").format(label=localize(cleaned.label))
            return entries, msg

        return self._start_task("clean", t("Model temizleniyor…"), _work)

    def _on_import_piper_clicked(self) -> None:
        if self._demo:
            return
        chosen, _ = QFileDialog.getOpenFileName(
            self,
            t("Piper ses dosyası seç"),
            "",
            t("Piper ses modeli (*.onnx)"),
        )
        if not chosen:
            return
        onnx_path = Path(chosen)
        models_dir = self._config_path.parent / "models"
        dest_onnx = models_dir / f"{onnx_path.stem}.onnx"
        dest_json = models_dir / f"{onnx_path.stem}.onnx.json"
        overwrite = False
        if dest_onnx.exists() or dest_json.exists():
            answer = QMessageBox.question(
                self,
                t("Üzerine yaz"),
                t("Bu Piper sesi zaten kurulu ({voice_id}). Üzerine yazılsın mı?").format(
                    voice_id=onnx_path.stem
                ),
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if answer != QMessageBox.StandardButton.Yes:
                return
            overwrite = True
        self.trigger_import_piper(onnx_path, overwrite=overwrite)

    def trigger_import_piper(self, onnx_source: Path, *, overwrite: bool = False) -> bool:
        if self._demo:
            return False
        src = Path(onnx_source)

        def _work() -> tuple[list[VoiceModelEntry], str]:
            imported = self._import_piper_fn(src, self._config_path, overwrite)
            entries = self._inventory_fn(self._config_path)
            msg = t("{label} eklendi ve kullanıma hazır.").format(label=localize(imported.label))
            return entries, msg

        return self._start_task("import_piper", t("Piper sesi ekleniyor…"), _work)

    def trigger_download_piper_id(self, voice_id: str | None = None) -> bool:
        if self._demo:
            return False
        raw = self.piper_id_input.text() if voice_id is None else voice_id
        cleaned = raw.strip()
        if _PIPER_VOICE_RE.fullmatch(cleaned) is None:
            self.status_label.setText(
                t("Geçersiz Piper ses kimliği (ör. de_DE-thorsten-medium).")
            )
            return False

        def _work() -> tuple[list[VoiceModelEntry], str]:
            downloaded = self._download_piper_id_fn(cleaned, self._config_path)
            entries = self._inventory_fn(self._config_path)
            msg = _ready_message(downloaded)
            return entries, msg

        return self._start_task("download_piper_id", t("Model indiriliyor…"), _work)

    def _on_task_done(
        self, generation: int, op: str, entries: object, message: str
    ) -> None:
        if generation != self._generation or not isinstance(entries, list):
            return
        self.apply_entries(entries, status_text=message)
        if op != "load":
            self.models_changed.emit(entries)

    def _on_task_failed(self, generation: int, _op: str, error_msg: str) -> None:
        if generation != self._generation:
            return
        if _op == "download" and self._cancel_event.is_set():
            # Kullanıcı iptali hata değildir; ayrı mesaj gösterilir (SE5).
            self.status_label.setText(t("İndirme iptal edildi."))
            return
        self.status_label.setText(
            t("İşlem başarısız: {error}").format(error=error_msg)
        )

    def _on_task_finished(self) -> None:
        # Eski iş parçacığının geç gelen finished'ı yeni çalışan işi silmesin.
        sender = self.sender()
        if sender is not None and sender is not self._thread:
            return
        self._thread = None
        self._current_op = ""
        self._sync_buttons()

    def finish(self) -> None:
        self._generation += 1
        self._cancel_event.set()
        thread = self._thread
        self._thread = None
        self._current_op = ""
        if thread is not None:
            with contextlib.suppress(RuntimeError):
                if shutdown_thread(
                    thread,
                    ("completed", self._on_task_done),
                    ("failed", self._on_task_failed),
                    ("progress", self._on_task_progress),
                    ("phase", self._on_task_phase),
                    ("finished", self._on_task_finished),
                ):
                    return
        self._sync_buttons()

    def closeEvent(self, event: QCloseEvent) -> None:
        self.finish()
        super().closeEvent(event)
