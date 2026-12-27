"""Yerel model (artemis-4b, artemis-vlm-4b) indirme ve kurma kutusu (masaüstü GUI)."""

from __future__ import annotations

import contextlib
import threading
from collections.abc import Callable
from pathlib import Path

from PySide6.QtCore import Qt, QThread, Signal
from PySide6.QtGui import QCloseEvent
from PySide6.QtWidgets import (
    QHBoxLayout,
    QProgressBar,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from artemis.brain import local_model_installer
from artemis.brain.local_model_installer import (
    ARTEMIS_4B_MODEL_NAME,
    ARTEMIS_VLM_4B_MODEL_NAME,
    OLLAMA_DEFAULT_BASE_URL,
    install_artemis_4b,
)
from artemis.channels.desktop.form_kit import _HeightForWidthBox, _WrapLabel, group, meta_label
from artemis.channels.desktop.thread_shutdown import (
    DETACHED,
    is_thread_running,
    shutdown_thread,
    start_unparented,
)
from artemis.i18n import localize, t

_DETACHED = DETACHED
_MIB = 1024 * 1024


class Artemis4BInstallThread(QThread):
    """GGUF indirmesini ve `ollama create` kaydını arka planda yürütür."""

    progress = Signal(object, object)
    status = Signal(str)
    finished_ok = Signal()
    failed = Signal(str)

    def __init__(
        self,
        *,
        dest_dir: Path | None = None,
        base_url: str = OLLAMA_DEFAULT_BASE_URL,
        installer: Callable[..., Path] = install_artemis_4b,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._dest_dir = dest_dir
        self._base_url = base_url
        self._installer = installer
        self._cancel_event = threading.Event()

    def cancel(self) -> None:
        self._cancel_event.set()
        self.requestInterruption()

    def _is_cancelled(self) -> bool:
        return self._cancel_event.is_set() or self.isInterruptionRequested()

    def _emit_progress(self, done: int, total: int | None) -> None:
        if not self._is_cancelled():
            self.progress.emit(done, total)

    def _emit_status(self, message: str) -> None:
        if not self._is_cancelled():
            self.status.emit(message)

    def run(self) -> None:
        try:
            self._installer(
                self._dest_dir,
                base_url=self._base_url,
                progress=self._emit_progress,
                cancelled=self._is_cancelled,
                status=self._emit_status,
            )
        except Exception as exc:  # noqa: BLE001 - İşçi sınırı: tüm kurulum hataları failed sinyaliyle GUI'ye bildirilir.
            if self._is_cancelled():
                self.failed.emit(t("Kurulum iptal edildi."))
            else:
                self.failed.emit(localize(str(exc)) or type(exc).__name__)
            return
        if self._is_cancelled():
            self.failed.emit(t("Kurulum iptal edildi."))
            return
        self.finished_ok.emit()


class Artemis4BCheckThread(QThread):
    """Yerel Ollama'yı (istenirse) uyandırıp `artemis-4b` güncelleme durumunu denetler."""

    outdated = Signal()

    def __init__(
        self,
        *,
        base_url: str = OLLAMA_DEFAULT_BASE_URL,
        ensure_running: bool = False,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._base_url = base_url
        self._ensure_running = ensure_running

    def run(self) -> None:
        if self.isInterruptionRequested():
            return
        if self._ensure_running and not local_model_installer.ensure_ollama_running(
            self._base_url
        ):
            return
        if self.isInterruptionRequested():
            return
        if (
            local_model_installer.is_artemis_4b_up_to_date(self._base_url) is False
            and not self.isInterruptionRequested()
        ):
            self.outdated.emit()


class LocalModelBox(_HeightForWidthBox):
    """Tek tıkla yerel model kurulumu; varsayılanı `artemis-4b`."""

    installed = Signal()
    update_available = Signal()

    def __init__(
        self,
        *,
        demo: bool = False,
        installer: Callable[..., Path] | None = None,
        model: str = ARTEMIS_4B_MODEL_NAME,
        info: str | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._demo = demo
        self._screen = model == ARTEMIS_VLM_4B_MODEL_NAME
        self._installer: Callable[..., Path] = installer or install_artemis_4b
        self._thread: Artemis4BInstallThread | None = None
        self._check_thread: Artemis4BCheckThread | None = None
        self._update_available = False

        # Metinler model başına ayrı yazılır: "{model} kuruldu." gibi şablonlar canlı dil
        # değişiminde başka metinleri de yakalıyordu.
        title = (
            t("Yerel model: artemis-vlm-4b") if self._screen else t("Yerel model: artemis-4b")
        )
        box, inner = group(title, divided=False)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        outer.addWidget(box)

        # Sarılan etiket gerçek yüksekliğini bildirsin (CI'da Segoe UI'sız yazı tipinde sıkışma).
        self.info_label = _WrapLabel(
            info
            or t(
                "Qwen3-4B (QLoRA, Apache-2.0, ~2.5 GB) — "
                "Ollama ile tamamen yerel ve ücretsiz çalışır."
            )
        )
        self.info_label.setObjectName("muted")
        self.info_label.setWordWrap(True)
        self.info_label.setTextFormat(Qt.TextFormat.PlainText)  # hata metni dış veridir
        inner.addWidget(self.info_label)

        self.progress_bar = QProgressBar()
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(0)
        self.progress_bar.setVisible(False)
        inner.addWidget(self.progress_bar)

        self.status_label = meta_label("")
        inner.addWidget(self.status_label)

        actions = QHBoxLayout()
        actions.setSpacing(8)
        self.install_button = QPushButton(self._install_text())
        self.install_button.setObjectName("primary")
        self.install_button.setAutoDefault(False)
        self.install_button.clicked.connect(self.start_install)
        actions.addWidget(self.install_button)

        self.cancel_button = QPushButton(t("İptal"))
        self.cancel_button.setAutoDefault(False)
        self.cancel_button.setVisible(False)
        self.cancel_button.clicked.connect(self.cancel_install)
        actions.addWidget(self.cancel_button)
        actions.addStretch(1)
        inner.addLayout(actions)

        if demo:
            self.install_button.setEnabled(False)
            self.status_label.setText(t("Demo modunda yerel model indirilemez."))
            self.setEnabled(False)

    def hasHeightForWidth(self) -> bool:
        """Sarılan etiketlerin yüksekliği genişliğe bağlıdır; üst yerleşim bunu sormalıdır."""
        return True

    def _install_text(self) -> str:
        if self._screen:
            return t("artemis-vlm-4b indir ve kur")
        return t("artemis-4b indir ve kur")

    def set_update_available(self, available: bool) -> None:
        """Eski `artemis-4b` kurulumu için güncelleme düğmesi ve durumunu gösterir."""
        self._update_available = available
        if self._demo or (self._thread is not None and self._thread.isRunning()):
            return
        if available:
            self.install_button.setText(t("artemis-4b güncelle"))
            self.status_label.setText(t("Yeni artemis-4b sürümü var (~2.5 GB)."))
        else:
            self.install_button.setText(self._install_text())

    def check_for_update(
        self,
        base_url: str = OLLAMA_DEFAULT_BASE_URL,
        *,
        ensure_running: bool = False,
    ) -> None:
        """Arka planda yerel `artemis-4b` özetini denetler; eskiyse güncelleme sunar."""
        if (
            self._demo
            or is_thread_running(self._check_thread)
            or (self._thread is not None and self._thread.isRunning())
        ):
            return
        thread = Artemis4BCheckThread(base_url=base_url, ensure_running=ensure_running)
        self._check_thread = thread
        thread.outdated.connect(self._on_outdated)
        thread.finished.connect(self._on_check_finished)
        start_unparented(thread)

    def _on_outdated(self) -> None:
        self.set_update_available(True)
        self.update_available.emit()

    def _on_check_finished(self) -> None:
        sender = self.sender()
        if sender is None or sender is self._check_thread:
            self._check_thread = None

    def start_install(self) -> None:
        if self._demo or (self._thread is not None and self._thread.isRunning()):
            return
        thread = Artemis4BInstallThread(installer=self._installer, parent=self)
        self._thread = thread
        thread.progress.connect(self._on_progress)
        thread.status.connect(self._on_status)
        thread.finished_ok.connect(self._on_finished_ok)
        thread.failed.connect(self._on_failed)
        self.install_button.setEnabled(False)
        self.cancel_button.setVisible(True)
        self.cancel_button.setEnabled(True)
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(0)
        self.progress_bar.setVisible(True)
        self.status_label.setText(t("Kurulum hazırlanıyor…"))
        thread.start()

    def cancel_install(self) -> None:
        if self._thread is not None:
            self.cancel_button.setEnabled(False)
            self.status_label.setText(t("İptal ediliyor…"))
            self._thread.cancel()

    def _on_progress(self, done: object, total: object) -> None:
        if not isinstance(done, int):
            return
        if isinstance(total, int) and total > 0:
            pct = min(100, max(0, int(done * 100 // total)))
            self.progress_bar.setRange(0, 100)
            self.progress_bar.setValue(pct)
            self.status_label.setText(
                t("Model indiriliyor: {done_mb} / {total_mb} MB (%{pct})").format(
                    done_mb=done // _MIB,
                    total_mb=total // _MIB,
                    pct=pct,
                )
            )
        else:
            self.progress_bar.setRange(0, 0)
            self.status_label.setText(
                t("Model indiriliyor: {done_mb} MB").format(done_mb=done // _MIB)
            )

    def _on_status(self, message: str) -> None:
        self.status_label.setText(message)

    def _retire_thread(self) -> None:
        thread, self._thread = self._thread, None
        if thread is None:
            return
        if shutdown_thread(
            thread,
            ("progress", self._on_progress),
            ("status", self._on_status),
            ("finished_ok", self._on_finished_ok),
            ("failed", self._on_failed),
            wait_ms=2000,
        ):
            finished = getattr(thread, "finished", None)
            if finished is not None:
                finished.connect(thread.deleteLater)
        else:
            thread.deleteLater()

    def _on_finished_ok(self) -> None:
        self._retire_thread()
        self._update_available = False
        self.install_button.setText(self._install_text())
        self.install_button.setEnabled(not self._demo)
        self.cancel_button.setVisible(False)
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(100)
        self.status_label.setText(
            # Kendiliğinden role geçmez; nasıl kullanılacağı kutuda kalıcı yazsın.
            t(
                'Kuruldu. Kullanmak için modeller listesinde seç, "Bilgisayar" '
                "düğmesine bas ve kaydet."
            )
            if self._screen
            else t("artemis-4b kuruldu.")
        )
        self.installed.emit()

    def _on_failed(self, message: str) -> None:
        self._retire_thread()
        self.install_button.setEnabled(not self._demo)
        self.cancel_button.setVisible(False)
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setVisible(False)
        self.status_label.setText(message)

    def shutdown(self) -> None:
        check_thread, self._check_thread = self._check_thread, None
        if check_thread is not None:
            with contextlib.suppress(RuntimeError):
                if check_thread.isRunning():
                    check_thread.requestInterruption()
            with contextlib.suppress(RuntimeError, TypeError):
                check_thread.outdated.disconnect(self._on_outdated)
            with contextlib.suppress(RuntimeError, TypeError):
                check_thread.finished.disconnect(self._on_check_finished)
        thread, self._thread = self._thread, None
        if thread is None:
            return
        thread.cancel()
        if shutdown_thread(
            thread,
            ("progress", self._on_progress),
            ("status", self._on_status),
            ("finished_ok", self._on_finished_ok),
            ("failed", self._on_failed),
            wait_ms=500,
        ):
            finished = getattr(thread, "finished", None)
            if finished is not None:
                finished.connect(thread.deleteLater)
        else:
            thread.deleteLater()

    def closeEvent(self, event: QCloseEvent) -> None:
        self.shutdown()
        super().closeEvent(event)
