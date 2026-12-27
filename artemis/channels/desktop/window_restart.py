"""Ana pencerenin ayar kaydı ve çalışma zamanını yeniden kurma akışı (DesktopWindow'dan ayrıldı).

Config değişince çalışma zamanını kurmanın tek girişi `request_restart`tir; meşgulken ertelenir.
"""

from __future__ import annotations

import contextlib
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import TYPE_CHECKING, Any

import yaml
from pydantic import ValidationError
from PySide6.QtCore import QProcess, Qt, QTimer
from PySide6.QtWidgets import QApplication, QLabel, QMessageBox, QSystemTrayIcon

from artemis.brain.providers import provider_problem
from artemis.channels.desktop.budget_bar import refresh_budget
from artemis.channels.desktop.hotkey_manager import validate_hotkeys
from artemis.channels.desktop.profile_bar import refresh_profile_button
from artemis.channels.desktop.retranslate import retranslate_widgets
from artemis.channels.desktop.settings_io import SettingPath, save_choices
from artemis.channels.desktop.thread_shutdown import drain_threads
from artemis.channels.desktop.window_events import _restore_after_computer
from artemis.channels.voice.piper_voices import (
    ENGLISH_PIPER_VOICE_MISSING_NOTICE,
    find_installed_english_piper_voice,
    is_shipped_turkish_piper_default,
    piper_voice_search_dirs,
    resolve_english_stt_language,
)
from artemis.config.settings import Settings, load_settings
from artemis.delta_update_client import PreparedLaunch
from artemis.i18n import current_language, set_language, t
from artemis.update_check import current_version

if TYPE_CHECKING:
    from artemis.channels.desktop.app import DesktopWindow


def check_provider(window: DesktopWindow, *, open_settings: bool) -> None:
    """Birincil model çağrılamayacaksa ilk tur patlamadan Ayarlar'ı sağlayıcı bölümünde açar."""
    try:
        reason = provider_problem(load_settings(window._config_path))
    except (OSError, ValueError):
        return
    window.settings_panel.providers.show_problem(reason)
    if reason and open_settings:
        window.tabs.setCurrentWidget(window.settings_scroll)
        # Sağlayıcı eksikse Ayarlar doğrudan Model bölümünde açılır.
        window.settings_panel.select_section("Model")
        QTimer.singleShot(
            0,
            lambda: window.settings_panel.sections.scroll_area.ensureWidgetVisible(
                window.settings_panel.providers
            ),
        )


def providers_changed(window: DesktopWindow) -> None:
    if window.settings_panel.pet.creator is not None:
        window.settings_panel.pet.creator.reload_models()
    window._check_provider(open_settings=False)
    if window._exiting or window._demo:
        window.settings_panel.providers.status.setText(
            t("Kaydedildi; işlem bitince yeni ayarlar devreye girer.")
        )
        return
    window._request_restart(window.settings_panel.providers.status)


def telegram_changed(window: DesktopWindow) -> None:
    """chat_id/token değişti: proaktif Telegram teslimi yeniden kurulumla yeni durumu görür."""
    status = window.settings_panel.telegram.message
    if window._exiting or window._demo:
        window._sync_telegram_service()
        status.setText(
            t("Kaydedildi; işlem bitince uygulama yeniden başlayınca geçerli olur.")
        )
        return
    # Kanal servisi çalışma zamanından bağımsızdır: yeni sohbet/token hemen eşitlenir.
    # Yeniden kurulum hemen yapıldıysa o zaten eşitlemiştir (çift yeniden başlatma olmasın);
    # ertelendiyse (meşgul) ya da sürüyorsa burada eşitlenir.
    window._telegram_resynced = False
    window._request_restart(status)
    if not window._telegram_resynced:
        window._sync_telegram_service()


def code_agent_config_saved(window: DesktopWindow) -> None:
    """Projeler'den yazılan ajan/klasör ayarı çalışma zamanına yeniden kurulumla ulaşır.

    Takma adları çalışma zamanının ayarı çözer; yeniden kurulmazsa yeni klasör taslakta
    "bilinmeyen klasör" olur. Meşgulken sahte bir uygulama iddiası yerine dürüst not düşülür.
    """
    if window._exiting or window._demo:
        window.projects_panel.notice.setText(
            t("Kaydedildi; işlem bitince uygulama yeniden başlayınca geçerli olur.")
        )
        return
    window._request_restart()


def request_restart(window: DesktopWindow, notice: QLabel | None = None) -> None:
    """Config değişince çalışma zamanını kurmanın TEK girişi (Uygula, sağlayıcı, kod ajanı).

    Yeniden kurulum çalışan turu/arka plan işini sessizce iptal eder ve bekleyen onayı
    geçersiz kılar; bu yüzden hepsi boşta olana dek ertelenir (bayrak tek seferliktir).
    Config zaten yazılmıştır: ertelenen yalnız canlı kuruluştur, ayar kaybolmaz.
    """
    # Bu istek o anki config'le kurar; sekmeden çıkış aynı içerik için ikinci kez kurmaz.
    window._runtime_dump = window.settings_panel.config_dump()
    if window._restart_settings:
        # Sürmekte olan kuruluş config'i durma bittikten sonra okur; ikincisi gereksiz.
        return
    window._restart_notice = notice
    window._config_restart_pending = True
    window._config_restart_serial = window.projects_panel.status_serial
    window._maybe_restart_for_config()


def config_restart_blocker(window: DesktopWindow) -> str:
    """Yeniden kurulumu engelleyen neden ('' = boşta)."""
    if window._approval_dialog is not None:
        return t("Kaydedildi; bekleyen onay bitince uygulama yeniden başlayınca geçerli olur.")
    # Panel listesi bayat olabilir (sekme açık değilken yoklanmaz); sohbetten başlayan iş
    # için doğrudan kaynak olan işçi tarafı sayımına da bakılır.
    if window.projects_panel.active_job_count() or window.bridge.active_job_count():
        return t("Kaydedildi; çalışan iş bitince uygulama yeniden başlayınca geçerli olur.")
    if window._busy:
        return t("Kaydedildi; işlem bitince uygulama yeniden başlayınca geçerli olur.")
    return ""


def maybe_restart_for_config(window: DesktopWindow) -> None:
    if not window._config_restart_pending or window._exiting:
        return
    reason = config_restart_blocker(window)
    if reason:
        (window._restart_notice or window.projects_panel.notice).setText(reason)
        return
    window._config_restart_pending = False
    window._restart_runtime()


def github_synced(window: DesktopWindow, report: Any, auto: bool) -> None:
    if not (auto and report.cloned):
        return
    text = t(
        "{count} yeni GitHub reposu çekildi; Ayarlar'dan çıkınca kullanıma girer."
    ).format(count=len(report.cloned))
    window.pet.say(text, "job")
    if window._tray is not None:
        window._tray.showMessage("Artemis", text, QSystemTrayIcon.MessageIcon.Information, 6000)


def _prompt_unsaved(window: DesktopWindow) -> str:
    """Kaydedilmemiş değişiklik sorusu: 'save' | 'discard' | 'cancel' döndürür."""
    box = QMessageBox(window)
    box.setIcon(QMessageBox.Icon.Warning)
    box.setWindowTitle(t("Kaydedilmemiş değişiklikler"))
    box.setText(t("Ayarlarda kaydedilmemiş değişiklikler var. Ne yapılsın?"))
    save_btn = box.addButton(t("Kaydet"), QMessageBox.ButtonRole.AcceptRole)
    discard_btn = box.addButton(t("Değişiklikleri at"), QMessageBox.ButtonRole.DestructiveRole)
    cancel_btn = box.addButton(t("Vazgeç"), QMessageBox.ButtonRole.RejectRole)
    box.setDefaultButton(save_btn)
    box.setEscapeButton(cancel_btn)
    box.exec()
    clicked = box.clickedButton()
    if clicked is save_btn:
        return "save"
    if clicked is discard_btn:
        return "discard"
    return "cancel"


_ask_unsaved: Callable[[DesktopWindow], str] = _prompt_unsaved


def leave_settings(window: DesktopWindow) -> bool:
    """Ayarlar'dan çıkarken ya da uygulamadan çıkarken kaydedilmemiş değişiklikleri çözer."""
    panel = window.settings_panel
    if not panel.has_unsaved:
        return True
    choice = _ask_unsaved(window)
    if choice == "save":
        panel.flush()
        return not panel.has_unsaved
    if choice == "discard":
        panel.discard_changes()
        return True
    return False


def adapt_voice_for_language_switch(
    config_path: Path,
    loaded: Settings,
    values: Mapping[SettingPath, Any],
    new_language: str,
) -> tuple[dict[SettingPath, Any], Path | None, Path | None, str | None]:
    """Dil Türkçeden İngilizceye geçerken varsayılan Piper sesi ve STT dilini uyarlar.

    Kullanıcının açıkça seçtiği ses/dil asla ezilmez; İngilizce Piper sesi diskte yoksa mevcut
    ses korunur ve tek satırlık uyarı anahtarı döndürülür (otomatik indirme yapılmaz).
    """
    adjusted = dict(values)
    if new_language != "en" or loaded.language == "en":
        return adjusted, None, None, None
    piper_model_update: Path | None = None
    piper_config_update: Path | None = None
    notice: str | None = None
    submitted_voice = str(adjusted.get(("voice", "piper_voice"), loaded.voice.piper_voice)).strip()
    loaded_voice = loaded.voice.piper_voice.strip()
    if submitted_voice == loaded_voice and is_shipped_turkish_piper_default(
        loaded.voice.piper_voice, loaded.voice.piper_model
    ):
        dirs = piper_voice_search_dirs(
            loaded.voice.piper_model,
            config_path=config_path,
            state_dir=loaded.state_dir,
        )
        installed = find_installed_english_piper_voice(dirs)
        if installed is not None:
            voice_id, onnx_path, json_path = installed
            adjusted[("voice", "piper_voice")] = voice_id
            piper_model_update = onnx_path
            piper_config_update = json_path
        else:
            notice = ENGLISH_PIPER_VOICE_MISSING_NOTICE
    submitted_stt = str(adjusted.get(("voice", "stt_language"), loaded.voice.stt_language))
    loaded_stt = loaded.voice.stt_language
    if submitted_stt == loaded_stt:
        stt_explicit = "stt_language" in loaded.voice.model_fields_set
        resolved_stt = resolve_english_stt_language(loaded_stt, explicitly_set=stt_explicit)
        if resolved_stt != loaded_stt:
            adjusted[("voice", "stt_language")] = resolved_stt
    return adjusted, piper_model_update, piper_config_update, notice


def apply_settings(window: DesktopWindow, device: int | str | None) -> None:
    """Ayar kaydı: doğrular ve yazar, yeniden kurmaz (Kaydet ya da sekmeden çıkınca kurulur)."""
    panel = window.settings_panel
    if window._demo or window._exiting:
        panel.save_failed(t("Ayarları değiştirmek için işlemin bitmesini bekle."))
        return
    values = panel.values()
    old_language = current_language()
    loaded: Settings | None = None
    hotkey_error: str | None = None
    try:
        loaded = load_settings(window._config_path)
        old_language = loaded.language
        voice_key = str(values.get(("voice", "listening_hotkey"), loaded.voice.listening_hotkey))
        dictation_key = str(values.get(("dictation", "hotkey"), loaded.dictation.hotkey))
        selection_key = str(
            values.get(("selection_actions", "hotkey"), loaded.selection_actions.hotkey)
        )
        ptt_key = str(values.get(("voice", "ptt_hotkey"), loaded.voice.ptt_hotkey))
        hotkey_error = validate_hotkeys(
            listening=voice_key,
            dictation=dictation_key,
            selection=selection_key,
            ptt=ptt_key,
        )
    except (OSError, ValueError, KeyError, ValidationError, yaml.YAMLError):
        hotkey_error = None  # okunamayan config aşağıdaki kayıtta yakalanır
    if hotkey_error:
        panel.save_failed(hotkey_error)
        return
    new = str(values.get(("language",), old_language))
    piper_model_update: Path | None = None
    piper_config_update: Path | None = None
    voice_notice: str | None = None
    if loaded is not None:
        values, piper_model_update, piper_config_update, voice_notice = (
            adapt_voice_for_language_switch(window._config_path, loaded, values, new)
        )
    try:
        mcp_getter = getattr(panel, "mcp_values", None)
        written = save_choices(
            window._config_path,
            device,
            values=values,
            applications=panel.applications,
            code_agent=panel.code_agent_values(),
            stt_model=panel.stt_model_path(),
            piper_model=piper_model_update,
            piper_config=piper_config_update,
            mcp_servers=mcp_getter() if callable(mcp_getter) else None,
        )
    except (OSError, ValueError, KeyError, TypeError):
        panel.save_failed(t("Ayarlar kaydedilemedi; mevcut ayarlar korunuyor."))
        return
    panel.mark_saved(written)
    reload_dictation = getattr(
        getattr(window, "bridge", None), "reload_dictation_settings", None
    )
    if written and callable(reload_dictation):
        with contextlib.suppress(OSError, ValueError, ValidationError, yaml.YAMLError):
            reload_dictation(load_settings(window._config_path).dictation)
    reload_memory = getattr(
        getattr(window, "bridge", None), "reload_memory_settings", None
    )
    if written and callable(reload_memory):
        with contextlib.suppress(OSError, ValueError, ValidationError, yaml.YAMLError):
            reload_memory(load_settings(window._config_path).memory)
    reload_hotkeys = getattr(window, "_reload_hotkeys", None)
    if written and not window._demo and callable(reload_hotkeys):
        reload_hotkeys()
    if new != current_language():
        set_language(new)
        roots: list[Any] = list(QApplication.topLevelWidgets())
        if window._tray is not None and window._tray.contextMenu() is not None:
            roots.append(window._tray.contextMenu())
        retranslate_widgets(roots, new)
    if piper_model_update is not None or (
        loaded is not None and values.get(("voice", "stt_language")) != loaded.voice.stt_language
    ):
        refresh = getattr(panel, "refresh", None)
        if callable(refresh):
            refresh()
    if voice_notice is not None:
        panel.notice.setText(t(voice_notice))
    refresh_budget(window)


def install_update(window: DesktopWindow, path: object) -> None:
    """İndirilmiş ve SHA-256 ile doğrulanmış kurucuyu başlatır; önce kaydedilmemiş ayar sorulur.

    Neden: kurucu ayrı süreçte açılır ve uygulama kapanır; kaydedilmemiş ayarlar kaybolmasın
    diye Ayarlar'dan çıkış kontrolü önce yapılır.
    """
    if not leave_settings(window):
        return
    # Statik startDetached (başarı, pid) ikilisi döndürür; ikili her zaman doğru sayıldığı için
    # yalnız ilk öğe denetlenir. Çalışma klasörü programın klasörüdür: kurulum klasöründe
    # kalırsa güncelleyici kurulumu kendisi kilitler.
    if isinstance(path, PreparedLaunch):
        started, _pid = QProcess.startDetached(
            str(path.program), path.args, str(path.program.parent)
        )
    else:
        launched = Path(str(path))
        started, _pid = QProcess.startDetached(str(launched), [], str(launched.parent))
    if not started:
        window.settings_panel.update_section.result_label.setText(t("Kurucu başlatılamadı."))
        return
    window._request_exit()


def announce_update(window: DesktopWindow, result: object) -> None:
    """Açılış denetimi yeni sürüm bulunca pencere üstünde sorar; indirme yalnız "Güncelle" ile.

    Neden: güncelleme Ayarlar'ın en altında kalınca görülmüyordu. Pencere kipsizdir, açılışı
    bekletmez; varsayılan düğme "Sonra"dır (ADR 0081: indirme yalnız açık tıklamayla).
    """
    latest = str(getattr(result, "latest", ""))
    box = QMessageBox(window)
    box.setIcon(QMessageBox.Icon.Information)
    box.setWindowTitle(t("Güncelleme var"))
    box.setText(
        t("Artemis {latest} yayımlandı (kurulu: {current}).").format(
            latest=latest, current=current_version()
        )
    )
    can_install = window.settings_panel.update_section.can_install
    box.setInformativeText(
        t("Şimdi indirip kurmak ister misin? Kurulum için Artemis kapanır.")
        if can_install
        else t("Bu sürüm uygulama içinden kurulamıyor; indirme sayfasını açabilirsin.")
    )
    update_button = box.addButton(
        t("Güncelle") if can_install else t("İndirme sayfası"), QMessageBox.ButtonRole.AcceptRole
    )
    later_button = box.addButton(t("Sonra"), QMessageBox.ButtonRole.RejectRole)
    box.setDefaultButton(later_button)

    def on_clicked(button: object) -> None:
        if button is update_button:
            window._open_settings_section(t("Hakkında ve Güncelleme"))
            if can_install:
                window.settings_panel.update_section.start_install()

    box.buttonClicked.connect(on_clicked)
    box.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
    box.open()


def announce_local_model_update(window: DesktopWindow) -> None:
    """Açılışta eski `artemis-4b` yapısı bulunursa sorar; indirme yalnız "Güncelle" ile.

    Kipsizdir, açılışı bekletmez; varsayılan düğme "Sonra"dır (2.5 GB indirme sessizce başlamaz).
    """
    if window._exiting or window._demo:
        return
    box = QMessageBox(window)
    box.setIcon(QMessageBox.Icon.Information)
    box.setWindowTitle(t("Yerel model güncellemesi"))
    box.setText(t("Yeni artemis-4b sürümü yayımlandı (~2.5 GB)."))
    box.setInformativeText(t("Şimdi indirip güncellemek ister misin?"))
    update_button = box.addButton(t("Güncelle"), QMessageBox.ButtonRole.AcceptRole)
    later_button = box.addButton(t("Sonra"), QMessageBox.ButtonRole.RejectRole)
    box.setDefaultButton(later_button)

    def on_clicked(button: object) -> None:
        if button is update_button:
            window._open_settings_section("Model")
            QTimer.singleShot(
                0,
                lambda: window.settings_panel.sections.scroll_area.ensureWidgetVisible(
                    window.settings_panel.providers.local_model_box
                ),
            )
            window.settings_panel.providers.local_model_box.start_install()

    box.buttonClicked.connect(on_clicked)
    box.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
    box.open()


def restart_runtime(window: DesktopWindow) -> None:
    """Config değişince çalışma zamanını yeniden kurar (Uygula ve sağlayıcı kaydı)."""
    if window.settings_panel.pet.creator is not None:
        window.settings_panel.pet.creator.reload_models()
    # Gömülü Telegram kanalı kendi runtime'ını açılışta okunan ayarla kurmuştu (örn. izinli
    # uygulamalar); yeniden kurulmazsa eski, gevşek politikayla çalışmaya devam ederdi.
    window._sync_telegram_service()
    window._telegram_resynced = True
    window._voice_on_ready = window.bridge.voice_active
    window._restart_settings = True
    window._worker_ready = False
    window._busy = True
    window.bridge.shutdown()
    window._set_status(t("Ayarlar uygulanıyor…"), "running")
    window._set_controls()


def stay_in_settings(window: DesktopWindow) -> None:
    """Çıkış iptal edildi: Ayarlar sekmesine, sekme değişimi işleyicisini tetiklemeden dönülür."""
    blocked = window.tabs.blockSignals(True)
    window.tabs.setCurrentWidget(window.settings_scroll)
    window.tabs.blockSignals(blocked)
    window._settings_open = True
    window._sync_navigation()


def finish_exit(window: DesktopWindow) -> None:
    """Çıkış onaylandıktan ve köprü durduktan sonra tüm pencere kaynaklarını kapatır."""
    if not window._exiting:
        return
    # Kanal kendi runtime'ını kapatır; iş parçacığı çıkıştan sonra kalmasın.
    window._telegram_service.stop()
    window._timer.stop()
    if window._hotkey is not None:
        window._hotkey.stop()
        window._hotkey = None
    if window._dictation_hotkey is not None:
        window._dictation_hotkey.stop()
        window._dictation_hotkey = None
    if window._selection_hotkey is not None:
        window._selection_hotkey.stop()
        window._selection_hotkey = None
    selection_mouse = getattr(window, "_selection_mouse", None)
    if selection_mouse is not None:
        selection_mouse.stop()
        window._selection_mouse = None
    ptt_hotkey = getattr(window, "_ptt_hotkey", None)
    if ptt_hotkey is not None:
        ptt_hotkey.stop()
        window._ptt_hotkey = None
    if hasattr(window, "selection_badge"):
        window.selection_badge.close()
    window.selection_popup.close()
    history = getattr(window, "_dictation_history", None)
    if history is not None:
        history.clear()
    history_menu = getattr(window, "dictation_history_menu", None)
    if history_menu is not None:
        history_menu.clear()
    window.settings_panel.finish_inventory()
    window.settings_panel.providers.shutdown()
    drain_threads()
    if window._tray is not None:
        window._tray.hide()
    window.overlay.close()
    window.pet.close()
    if window._temporary is not None:
        window._temporary.cleanup()
        window._temporary = None
    window._allow_close = True
    window.close()
    window._app.quit()


def finish_settings_restart(window: DesktopWindow, bridge_cls: type[Any]) -> None:
    """Ayarlar uygulandıktan sonra köprüyü ve sohbet oturumunu yeniden başlatır."""
    window._restart_settings = False
    window._busy = False
    window._active_request = None
    # Kutu ve bildirim şeridi metinleri korunduğundan dış içerik bayrakları silinmez;
    # `_prompt_tainted` yalnız kutu boşaldığında veya gönderildiğinde temizlenir.
    window._turn_steps.clear()
    window._reset_cards()
    window.chat.clear()
    window._append_chat("Sistem", t("Ayarlar uygulandı; yeni sohbet başladı."))
    window._show_voice_state("off")
    window.pet.set_busy(False)
    # Yeni köprüde bilgisayar kipi kapalı başlar; pet ve pencere de öyle görünmeli.
    window._show_steering(False)
    _restore_after_computer(window)
    # Demo kipi yeniden kurulumda da demo fabrikasını korur; gerçek runtime açılmaz.
    window.bridge = bridge_cls(window._config_path, window._runtime_factory)
    if not window._demo:
        window._refresh_welcome()
        window._reload_hotkeys()
        with contextlib.suppress(OSError, ValueError, ValidationError, yaml.YAMLError):
            refresh_profile_button(window, load_settings(window._config_path).work_profile)
    window.settings_panel.refresh()
    window.settings_panel.notice.setText(
        t("Ayarlar uygulandı; seçilen model ve mikrofon kullanılıyor.")
    )
