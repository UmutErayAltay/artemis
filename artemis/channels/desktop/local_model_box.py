"""Yerel artemis-4b modeli indirme ve Ollama kurulumu kutusu (masaüstü GUI)."""

from __future__ import annotations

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

from artemis.brain.local_model_installer import (
    OLLAMA_DEFAULT_BASE_URL,
    install_artemis_4b,
)
from artemis.channels.desktop.form_kit import _HeightForWidthBox, _WrapLabel, group
from artemis.channels.desktop.thread_shutdown import DETACHED, shutdown_thread
from artemis.i18n import t

_DETACHED = DETACHED
_MIB = 1024 * 1024


class Artemis4BInstallThread(QThread):
    """`artemis-4b` GGUF indirmesini ve `ollama create` kaydını arka planda yürütür."""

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
                self.failed.emit(str(exc) or type(exc).__name__)
            return
        if self._is_cancelled():
            self.failed.emit(t("Kurulum iptal edildi."))
            return
        self.finished_ok.emit()


class LocalModelBox(_HeightForWidthBox):
    """Ayarlar ve ilk kurulum sihirbazında tek tıkla `artemis-4b` kurulumu."""

    installed = Signal()

    def __init__(
        self,
        *,
        demo: bool = False,
        installer: Callable[..., Path] | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._demo = demo
        self._installer: Callable[..., Path] = installer or install_artemis_4b
        self._thread: Artemis4BInstallThread | None = None

        box, inner = group(t("Yerel model: artemis-4b"))
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        outer.addWidget(box)

        # Sarılan etiket gerçek yüksekliğini bildirsin (CI'da Segoe UI'sız yazı tipinde sıkışma).
        self.info_label = _WrapLabel(
            t(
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

        self.status_label = _WrapLabel()
        self.status_label.setObjectName("hint")
        self.status_label.setWordWrap(True)
        self.status_label.setTextFormat(Qt.TextFormat.PlainText)  # hata metni dış veridir
        inner.addWidget(self.status_label)

        actions = QHBoxLayout()
        actions.setSpacing(8)
        self.install_button = QPushButton(t("artemis-4b indir ve kur"))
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
        self.install_button.setEnabled(not self._demo)
        self.cancel_button.setVisible(False)
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(100)
        self.status_label.setText(t("artemis-4b kuruldu."))
        self.installed.emit()

    def _on_failed(self, message: str) -> None:
        self._retire_thread()
        self.install_button.setEnabled(not self._demo)
        self.cancel_button.setVisible(False)
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setVisible(False)
        self.status_label.setText(message)

    def shutdown(self) -> None:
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
