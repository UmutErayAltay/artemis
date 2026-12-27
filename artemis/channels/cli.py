"""CLI onay politikasını belirlemez; SafetyGate'in istediği içeriği gösterir."""

import argparse
import asyncio
import contextlib
import json
import signal
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

import yaml
from pydantic import ValidationError

from artemis.brain.errors import ProviderError
from artemis.brain.providers import build_provider
from artemis.channels.autostart import Autostart
from artemis.channels.notice import format_approval_notice
from artemis.channels.runtime import Runtime, create_runtime
from artemis.config.paths import default_config_path, ensure_config, repair_user_model_paths
from artemis.config.settings import load_settings
from artemis.i18n import current_language, set_language, t
from artemis.safety.audit import AuditLog
from artemis.tools.registry import discover_tools

_CLI_EXIT_COMMANDS = frozenset({"/çık", "/cik", "/exit", "/quit"})
_CLI_NEW_COMMANDS = frozenset({"/yeni", "/new"})
_CLI_HELP_COMMANDS = frozenset({"/yardım", "/yardim", "/help"})
_CLI_HISTORY_COMMANDS = frozenset({"/hafıza", "/hafiza", "/history", "/memory"})
_CLI_HISTORY_ACTIONS: dict[str, str] = {
    "durum": "status",
    "status": "status",
    "göster": "list",
    "goster": "list",
    "show": "list",
    "list": "list",
    "sil": "delete",
    "delete": "delete",
    "clear": "delete",
    "sakla": "retention",
    "keep": "retention",
    "retention": "retention",
}
_CLI_BANNER = (
    "Artemis hazır. Çıkmak için /çık, yeni sohbet için /yeni yazın. "
    "Onaylarda varsayılan Hayır."
)
_CLI_HISTORY_USAGE = (
    "/hafıza durum | göster | sil | sakla <gün>; "
    "0 otomatik silmeyi kapatır."
)


def _apply_config_language(config_path: Path) -> None:
    """Config geçerliyse arayüz dilini yükler; okunamazsa mevcut dil korunur."""
    with contextlib.suppress(OSError, ValueError, ValidationError, yaml.YAMLError):
        set_language(load_settings(config_path).language)


def request_approval(
    tool_name: str,
    arguments: dict[str, Any],
    notice: str = "",
    *,
    on_interrupt: Callable[[], Any] | None = None,
) -> bool:
    if notice:
        print(notice)
    print(t("Onay isteniyor: {tool_name}").format(tool_name=tool_name))
    print(json.dumps(arguments, ensure_ascii=False, indent=2))
    try:
        answer = input(t("Onaylıyor musunuz? [evet/Hayır]: "))
    except EOFError:
        print("\n" + t("Onay verilmedi."))
        return False
    except KeyboardInterrupt:
        print("\n" + t("Onay verilmedi; tur iptal ediliyor."))
        if on_interrupt is not None:
            on_interrupt()
        return False
    # Onay sözcüğü: Türkçede yalnız "evet"; İngilizce arayüzde "yes" de (Umut, 2026-11-20).
    # Boş, başka bir sözcük ya da "y" gibi kısaltma her dilde hayırdır.
    accepted = {"evet", "yes"} if current_language() == "en" else {"evet"}
    return answer.strip().casefold() in accepted


async def chat(config_path: Path) -> None:
    settings = load_settings(config_path)
    if not settings.primary_model:
        print(t("Config içinde resmi katalogdan doğrulanmış bir primary_model tanımlayın."))
        return
    approval_active = False
    runtime_ref: list[Runtime] = []

    def approve(name: str, arguments: dict[str, Any]) -> bool:
        nonlocal approval_active
        approval_active = True
        try:
            return request_approval(
                name,
                arguments,
                format_approval_notice(runtime_ref[0].gate.pending_notice),
                on_interrupt=runtime_ref[0].runner.cancel_current,
            )
        finally:
            approval_active = False

    runtime = create_runtime(
        config_path,
        approve,
        settings=settings,
        provider_builder=build_provider,
        registry_builder=discover_tools,
    )
    runtime_ref.append(runtime)
    runner, context = runtime.runner, runtime.context
    loop = asyncio.get_running_loop()
    # Runner'ın SIGINT sayacı ikinci Ctrl+C'de loop'u kapatır. Kendi handler'ımız
    # aktif turu iptal işaretler; onay input'unda KeyboardInterrupt ret yolunu kullanır.
    previous_sigint = signal.getsignal(signal.SIGINT)

    def handle_sigint(_signum: int, _frame: Any) -> None:
        if approval_active:
            raise KeyboardInterrupt
        if runner.cancel_current():
            # Sinyal işleyicisi ana thread'de olsa da self-pipe ile selector uyandırılır.
            loop.call_soon_threadsafe(context.cancelled.set)
            return
        raise KeyboardInterrupt

    signal.signal(signal.SIGINT, handle_sigint)
    try:
        print(t(_CLI_BANNER))
        while True:
            try:
                text = input(t("Siz: "))
            except EOFError:
                break
            stripped = text.strip().casefold()
            parts = stripped.split()
            cmd = parts[0] if parts else ""
            if stripped in _CLI_EXIT_COMMANDS:
                break
            if stripped in _CLI_HELP_COMMANDS:
                print(t(_CLI_BANNER))
                print(t(_CLI_HISTORY_USAGE))
                continue
            if stripped in _CLI_NEW_COMMANDS:
                # Komut tur çalıştırmaz ve modele gitmez; yalnız geçmişi unutturur.
                if runner.reset_context():
                    print(t("Yeni sohbet başladı; kalıcı konuşma arşivi silinmedi."))
                else:
                    print(t("Aktif işlem sürerken sohbet sıfırlanamaz."))
                continue
            if cmd in _CLI_HISTORY_COMMANDS:
                from artemis.tools.plugins.history import HistoryArguments

                action = parts[1] if len(parts) > 1 else "durum"
                mapped = _CLI_HISTORY_ACTIONS.get(action)
                if mapped is None or (
                    mapped == "retention"
                    and (len(parts) != 3 or not parts[2].isdigit() or int(parts[2]) > 36500)
                ):
                    print(t(_CLI_HISTORY_USAGE))
                    continue
                arguments = HistoryArguments.model_validate(
                    {
                        "action": mapped,
                        "retention_days": int(parts[2]) if mapped == "retention" else 0,
                    }
                )
                history_result = await runner.dispatch_tool("conversation_history", arguments)
                print(history_result.message)
                print(json.dumps(history_result.data, ensure_ascii=False, indent=2))
                continue
            turn_task = asyncio.create_task(runner.run(text))
            result = await asyncio.shield(turn_task)
            print(f"Artemis: {result.text}")
    finally:
        signal.signal(signal.SIGINT, previous_sigint)
        runtime.shutdown()


def desktop_import_message(error: ImportError) -> str:
    """Masaüstü içe aktarma hatasını dürüst iletiye çevirir.

    Yalnız PySide6 eksikse "kurulu değil" denir; başka bir modül eksikse (ör. paketlenmiş
    exe'de unutulmuş `numpy._core._exceptions`, v0.2.5) gerçek modül adı söylenir.
    """
    missing = error.name or ""
    if missing.split(".")[0] == "PySide6":
        return t(
            "Masaüstü bileşeni kurulu değil. `pip install 'artemis-tr[desktop]'` "
            "komutuyla isteğe bağlı GUI paketini kurun. Ses de masaüstü içinde çalışır."
        )
    return t(
        "Masaüstü açılamadı: `{module}` modülü yüklenemedi. Kurulum eksik ya da bozuk; "
        "Artemis'i son sürümle yeniden kurun."
    ).format(module=missing or type(error).__name__)


def _report_startup_error(message: str) -> None:
    """Konsol varsa yazar; pencereli paketli exe'de (stdout yok) Windows ileti kutusu gösterir."""
    if sys.stdout is not None:
        print(message)
        return
    if sys.platform == "win32":
        import ctypes

        # 0x10 = MB_ICONERROR. Konsolsuz Artemis.exe aksi halde hiçbir şey göstermeden kapanırdı.
        ctypes.windll.user32.MessageBoxW(None, message, "Artemis", 0x10)


def autostart(config_path: Path, action: str) -> int:
    """Kayıt yalnız bu komutla veya tepsi menüsüyle değişir; model araçla değiştiremez."""
    settings = load_settings(config_path)
    manager = Autostart(config_path, emit=AuditLog(settings.audit_path).emit)
    if action in {"ac", "enable", "on"}:
        result = manager.enable()
    elif action in {"kapat", "disable", "off"}:
        result = manager.disable()
    else:
        result = manager.status()
    print(result.message)
    return 0 if result.success else 1


def install_local_model(config_path: Path, target: str = "artemis-4b") -> int:
    """Yerel modeli indirir, Ollama'ya kaydeder ve config.yaml içine yazar."""
    from artemis.brain import local_model_installer

    screen = target == local_model_installer.ARTEMIS_VLM_4B_MODEL_NAME
    if not screen and target != local_model_installer.ARTEMIS_4B_MODEL_NAME:
        print(t("Bilinmeyen model: {target}").format(target=target), file=sys.stderr)
        return 2
    last_pct = -1

    def on_progress(done: int, total: int | None) -> None:
        nonlocal last_pct
        if total and total > 0:
            pct = int(done * 100 // total)
            if pct >= last_pct + 10 or pct == 100:
                last_pct = pct
                print(f"  %{pct} ({done // (1024 * 1024)} / {total // (1024 * 1024)} MB)")

    try:
        if screen:
            local_model_installer.install_artemis_vlm_4b(progress=on_progress, status=print)
            local_model_installer.register_artemis_vlm_4b_in_config(config_path)
        else:
            local_model_installer.install_artemis_4b(progress=on_progress, status=print)
            local_model_installer.register_artemis_4b_in_config(config_path, set_primary=True)
    except (ValidationError, yaml.YAMLError) as error:
        # Config doğrulama/YAML hatasının ham metni kullanıcı yanlışlıkla sır yazmış olabilir.
        print(
            t(
                "Yapılandırma doğrulanamadı ({error_type}). Ayar dosyasını kontrol edin."
            ).format(error_type=type(error).__name__),
            file=sys.stderr,
        )
        return 1
    except (OSError, ValueError, RuntimeError) as error:
        print(str(error), file=sys.stderr)
        return 1
    if screen:
        print(t("artemis-vlm-4b kuruldu ve yapılandırmaya eklendi."))
    else:
        print(t("artemis-4b kuruldu ve yapılandırmaya eklendi."))
    return 0


def main() -> None:
    parser = argparse.ArgumentParser(description="Türkçe güvenli masaüstü asistanı")
    commands = parser.add_subparsers(dest="command", required=True)
    chat_parser = commands.add_parser("chat", help="CLI sohbetini başlat")
    chat_parser.add_argument("--config", type=Path, default=None)
    voice_parser = commands.add_parser(
        "voice", help="Masaüstünü ses açık başlatır (`desktop --ses` ile aynı)"
    )
    voice_parser.add_argument("--config", type=Path, default=None)
    desktop_parser = commands.add_parser("desktop", help="Masaüstü panelini başlat")
    desktop_parser.add_argument("--config", type=Path, default=None)
    desktop_parser.add_argument(
        "--demo", action="store_true", help="Gerçek araç kullanmayan çevrimdışı demoyu aç"
    )
    desktop_parser.add_argument(
        "--ses",
        "--voice",
        dest="ses",
        action="store_true",
        help="Panel açılınca sesi de aç (mikrofon yalnız bu bayrakla veya Ses düğmesiyle açılır)",
    )
    desktop_parser.add_argument(
        "--arka-plan",
        "--background",
        dest="background",
        action="store_true",
        help="Paneli açmadan tepside başlat (Windows açılışı bunu kullanır, ADR 0030)",
    )
    autostart_parser = commands.add_parser(
        "autostart", help="Windows açılışında tepside başlamayı aç/kapat (ADR 0030)"
    )
    autostart_parser.add_argument(
        "action",
        choices=["ac", "kapat", "durum", "enable", "on", "disable", "off", "status"],
    )
    autostart_parser.add_argument("--config", type=Path, default=None)
    telegram_parser = commands.add_parser(
        "telegram", help="Telegram kanalını başlat (yalnız yapılandırılmış özel sohbet, ADR 0016)"
    )
    telegram_parser.add_argument("--config", type=Path, default=None)
    model_parser = commands.add_parser("model", help="Yerel modelleri yönet")
    model_commands = model_parser.add_subparsers(dest="model_command", required=True)
    model_install_parser = model_commands.add_parser(
        "install", help="Yerel modeli indir ve Ollama'ya kaydet"
    )
    model_install_parser.add_argument(
        "target", nargs="?", default="artemis-4b", choices=["artemis-4b", "artemis-vlm-4b"]
    )
    model_install_parser.add_argument("--config", type=Path, default=None)
    args = parser.parse_args()
    from artemis.tools.credentials import load_into_environment

    load_into_environment()
    try:
        config = args.config or default_config_path()
        created = args.config is None and ensure_config(config)
        if args.config is None:
            repair_user_model_paths(config)
        _apply_config_language(config)
        if created:
            print(
                t(
                    "İlk açılış: ayarlar {config} konumunda oluşturuldu; "
                    "modeli Ayarlar > Model > Bağlantılar'dan ekleyin."
                ).format(config=config),
                file=sys.stderr,
            )
        if args.command in {"voice", "desktop"}:
            try:
                from artemis.channels.desktop.app import run_desktop
            except ImportError as error:
                _report_startup_error(desktop_import_message(error))
                raise SystemExit(2) from None
            # Ses artık ayrı terminal döngüsü değil; onay yalnız ekrandaki pencereden gelir
            # (ADR 0014). `artemis voice`, `artemis desktop --ses` ile aynı yoldur.
            use_voice = args.command == "voice" or args.ses
            demo = args.command == "desktop" and args.demo
            background = args.command == "desktop" and args.background
            raise SystemExit(
                run_desktop(config, demo=demo, voice=use_voice, background=background)
            )
        elif args.command == "autostart":
            raise SystemExit(autostart(config, args.action))
        elif args.command == "telegram":
            # Lazy import: sohbet/ses kullanıcıları Telegram modüllerini yüklemez.
            from artemis.channels.telegram.channel import run_telegram

            raise SystemExit(asyncio.run(run_telegram(config)))
        elif args.command == "model":
            if args.model_command == "install":
                raise SystemExit(install_local_model(config, args.target))
        else:
            asyncio.run(chat(config))
    except (OSError, ValueError, ValidationError, yaml.YAMLError, ProviderError) as error:
        # Config doğrulama hatasının ham metni kullanıcı yanlışlıkla sır yazmış olabilir.
        print(
            t(
                "Başlatma/çalıştırma başarısız ({error_type}). Ayar ve erişimi kontrol edin."
            ).format(error_type=type(error).__name__)
        )
        raise SystemExit(1) from None
    except KeyboardInterrupt:
        print("\n" + t("Artemis durduruldu."))
