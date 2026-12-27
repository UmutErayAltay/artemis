"""Ayarlar > Güncelleme bölümü (ADR 0075, ADR 0081).

Kullanıcı isteğiyle ya da (kapatılabilir tercih, varsayılan açık) açılışta bir kez GitHub
release sürümünü denetler; arka plan iş parçacığı arayüzü kilitlemez. İndirme
yalnızca kullanıcının açık tıklamasıyla başlar ve
GitHub API'sinden gelen SHA-256 özetiyle doğrulanır; Authenticode imzası
yoktur (ADR 0096).
"""

from __future__ import annotations

import sys
import threading
from collections.abc import Callable

from PySide6.QtCore import QSettings, Qt, QThread, QUrl, Signal
from PySide6.QtGui import QCloseEvent, QDesktopServices
from PySide6.QtWidgets import (
    QCheckBox,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from artemis import update_delta
from artemis.channels.desktop.form_kit import button_row
from artemis.channels.desktop.thread_shutdown import (
    DETACHED,
    is_thread_running,
    shutdown_thread,
    start_unparented,
)
from artemis.delta_update_client import download_update
from artemis.i18n import localize, t
from artemis.update_check import (
    UpdateDownloadError,
    UpdateResult,
    check_latest,
    current_version,
)

# Süresi dolunca ayrılan iş parçacığı bitene dek GC tarafından toplanmasın diye tutulur.
_DETACHED = DETACHED


class UpdateCheckThread(QThread):
    done = Signal(object)

    def __init__(
        self,
        check: Callable[[], UpdateResult] = check_latest,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._check = check

    def run(self) -> None:
        result = self._check()
        self.done.emit(result)


class UpdateDownloadThread(QThread):
    progress = Signal(int, int)
    done = Signal(object)
    failed = Signal(str)

    def __init__(
        self,
        result: UpdateResult,
        download: Callable[..., object],
        cancel: threading.Event,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._result = result
        self._download = download
        self._cancel = cancel

    def run(self) -> None:
        try:
            path = self._download(
                self._result,
                progress=self.progress.emit,
                cancelled=self._cancel.is_set,
            )
        except (UpdateDownloadError, update_delta.DeltaError, OSError) as exc:
            # OSError de yakalanır: yoksa iş parçacığı ölür, "İndiriliyor…" takılı kalır (K13).
            self.failed.emit(localize(str(exc)))
            return
        self.done.emit(path)


_STARTUP_KEY = "check_on_startup"


def _prefs() -> QSettings:
    return QSettings(QSettings.Format.IniFormat, QSettings.Scope.UserScope, "Artemis", "updates")


class UpdateSection(QWidget):
    install_ready = Signal(object)
    # Yalnız açılış denetimi yeni sürüm bulunca; elle denetimde sonuç bu bölümde görünür.
    update_available = Signal(object)

    def __init__(
        self,
        parent: QWidget | None = None,
        *,
        check: Callable[[], UpdateResult] = check_latest,
        download: Callable[..., object] = download_update,
        frozen: bool | None = None,
        prefs: QSettings | None = None,
    ) -> None:
        super().__init__(parent)
        self.can_install = False  # son denetimde "İndir ve kur" yapılabildi mi (açılış bildirimi)
        self._check = check
        self._download = download
        self._frozen = bool(getattr(sys, "frozen", False)) if frozen is None else frozen
        self._thread: UpdateCheckThread | None = None
        self._download_thread: UpdateDownloadThread | None = None
        self._cancel_event: threading.Event | None = None
        self._release_url = ""
        self._result: UpdateResult | None = None
        self._announce = False
        self._prefs = prefs if prefs is not None else _prefs()

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)

        self.version_label = QLabel(
            t("Kurulu sürüm: {version}").format(version=current_version()), self
        )
        layout.addWidget(self.version_label)

        self.check_button = QPushButton(t("Güncellemeyi denetle"), self)
        self.check_button.setToolTip(t("En son sürümü GitHub üzerinden denetler."))
        self.check_button.clicked.connect(self._on_check_clicked)

        self.open_button = QPushButton(t("Sürüm sayfasını aç"), self)
        self.open_button.setToolTip(t("En son sürüm sayfasını tarayıcıda açar."))
        self.open_button.setVisible(False)
        self.open_button.setEnabled(False)
        self.open_button.clicked.connect(self._on_open_clicked)

        self.install_button = QPushButton(t("İndir ve kur"), self)
        self.install_button.setVisible(False)
        self.install_button.setEnabled(False)
        self.install_button.clicked.connect(self._on_install_clicked)

        self.cancel_button = QPushButton(t("İptal"), self)
        self.cancel_button.setVisible(False)
        self.cancel_button.clicked.connect(self._on_cancel_clicked)

        layout.addLayout(
            button_row(
                self.check_button,
                self.open_button,
                self.install_button,
                self.cancel_button,
            )
        )

        self.startup_check = QCheckBox(t("Açılışta güncellemeyi denetle"), self)
        self.startup_check.setToolTip(
            t(
                "Artemis açılırken GitHub'daki en son sürüme bir kez bakar; "
                "indirme sormadan başlamaz."
            )
        )
        self.startup_check.setChecked(_as_bool(self._prefs.value(_STARTUP_KEY, True)))
        self.startup_check.toggled.connect(self._on_startup_toggled)
        layout.addWidget(self.startup_check)

        self.result_label = QLabel("", self)
        self.result_label.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
        )
        self.result_label.setWordWrap(True)
        layout.addWidget(self.result_label)

        self.url_label = QLabel("", self)
        self.url_label.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
        )
        self.url_label.setWordWrap(True)
        self.url_label.setVisible(False)
        layout.addWidget(self.url_label)

    def _on_startup_toggled(self, checked: bool) -> None:
        self._prefs.setValue(_STARTUP_KEY, checked)
        self._prefs.sync()

    def check_on_startup(self) -> bool:
        """Tercih açıksa ve kurulu sürümde açılış denetimini başlatır; başladıysa True."""
        if not (self._frozen and self.startup_check.isChecked()):
            return False
        if is_thread_running(self._thread):
            return False
        self._on_check_clicked()
        self._announce = True
        return True

    def start_install(self) -> None:
        """Açılış bildirimindeki "Güncelle": bölümdeki "İndir ve kur" ile aynı yol."""
        if self.install_button.isEnabled():
            self._on_install_clicked()

    def _on_check_clicked(self) -> None:
        if is_thread_running(self._thread):
            return
        self._announce = False
        self.check_button.setEnabled(False)
        self.result_label.setText(t("Güncelleme denetleniyor…"))
        self.url_label.setVisible(False)
        self.open_button.setVisible(False)
        self.open_button.setEnabled(False)
        self.install_button.setVisible(False)
        self.install_button.setEnabled(False)
        self._result = None

        self._thread = UpdateCheckThread(self._check)
        self._thread.done.connect(self._on_done)
        self._thread.finished.connect(self._on_thread_finished)
        start_unparented(self._thread)

    def _on_done(self, result: UpdateResult) -> None:
        self.check_button.setEnabled(True)
        self.result_label.setText(result.message)
        self._result = result
        if result.status == "newer" and result.url:
            self._release_url = result.url
            self.url_label.setText(result.url)
            self.url_label.setVisible(True)
            self.open_button.setVisible(True)
            self.open_button.setEnabled(True)
        else:
            self._release_url = ""
            self.url_label.setText("")
            self.url_label.setVisible(False)
            self.open_button.setVisible(False)
            self.open_button.setEnabled(False)

        can_install = (
            result.status == "newer"
            and bool(result.installer_url)
            and bool(result.installer_sha256)
            and result.installer_size > 0
            and self._frozen
        )
        self.can_install = can_install
        self.install_button.setVisible(can_install)
        self.install_button.setEnabled(can_install)
        if self._announce and result.status == "newer":
            self.update_available.emit(result)
        self._announce = False

    def _on_thread_finished(self) -> None:
        sender = self.sender()
        if sender is None or sender is self._thread:
            self._thread = None
        self.check_button.setEnabled(True)

    def _on_open_clicked(self) -> None:
        if self._release_url:
            QDesktopServices.openUrl(QUrl(self._release_url))

    def _on_install_clicked(self) -> None:
        if self._result is None:
            return
        if is_thread_running(self._download_thread):
            return
        self.check_button.setEnabled(False)
        self.install_button.setEnabled(False)
        self.cancel_button.setVisible(True)
        self.cancel_button.setEnabled(True)
        self.result_label.setText(t("İndiriliyor…"))

        self._cancel_event = threading.Event()
        self._download_thread = UpdateDownloadThread(
            self._result, self._download, self._cancel_event
        )
        self._download_thread.progress.connect(self._on_download_progress)
        self._download_thread.done.connect(self._on_download_done)
        self._download_thread.failed.connect(self._on_download_failed)
        self._download_thread.finished.connect(self._on_download_finished)
        start_unparented(self._download_thread)

    def _on_cancel_clicked(self) -> None:
        if self._cancel_event is not None:
            self._cancel_event.set()
        self.cancel_button.setEnabled(False)

    def _on_download_progress(self, done: int, total: int) -> None:
        self.result_label.setText(
            t("İndiriliyor: {done} MB / {total} MB").format(
                done=f"{done / 1e6:.1f}",
                total=f"{total / 1e6:.1f}",
            )
        )

    def _on_download_done(self, path: object) -> None:
        # Kurucu (Path) ya da fark güncelleyicisi (PreparedLaunch): ikisinde de uygulama kapanır.
        self.result_label.setText(
            t("İndirildi ve doğrulandı (SHA-256). Kurulum için Artemis kapanacak.")
        )
        self.cancel_button.setVisible(False)
        self.install_ready.emit(path)

    def _on_download_failed(self, msg: str) -> None:
        self.result_label.setText(t(msg))
        self.cancel_button.setVisible(False)
        self.check_button.setEnabled(True)
        self.install_button.setEnabled(True)

    def _on_download_finished(self) -> None:
        sender = self.sender()
        if sender is None or sender is self._download_thread:
            self._download_thread = None
        self.check_button.setEnabled(True)
        self.install_button.setEnabled(True)

    def finish(self) -> None:
        if self._cancel_event is not None:
            self._cancel_event.set()
        if shutdown_thread(
            self._download_thread,
            ("progress", self._on_download_progress),
            ("done", self._on_download_done),
            ("failed", self._on_download_failed),
            ("finished", self._on_download_finished),
        ):
            self._download_thread = None
        if shutdown_thread(
            self._thread,
            ("done", self._on_done),
            ("finished", self._on_thread_finished),
        ):
            self._thread = None

    def closeEvent(self, event: QCloseEvent) -> None:
        self.finish()
        super().closeEvent(event)


def _as_bool(value: object) -> bool:
    # QSettings ini dosyasından değer "true"/"false" metni olarak döner.
    if isinstance(value, str):
        return value.strip().casefold() not in {"false", "0", "no", ""}
    return bool(value)
