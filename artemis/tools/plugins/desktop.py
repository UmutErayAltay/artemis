"""Görünür masaüstü eylemlerinde doğrulanmış başarı ile isteği ayırır."""

import re
import subprocess
import webbrowser
from typing import cast
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field

from artemis.i18n import t
from artemis.safety.paths import safe_join
from artemis.tools.app_resolver import (
    CANDIDATE_SCORE,
    UNINSTALL_WORDS,
    AliasStoreError,
    AppMatch,
    alias_store,
    normalize,
    resolve_application,
    similarity,
)
from artemis.tools.base import BaseTool, ContentKind, Risk, ToolContext, ToolResult, run_blocking
from artemis.tools.open_targets import (
    about_a_page,
    is_default_browser,
    names_browser,
    names_site,
    open_window_for,
    site_asked,
)
from artemis.tools.platform import UnsupportedPlatformError, WindowsDesktop, desktop_service
from artemis.tools.processes import DesktopProcessResult, run_desktop_action
from artemis.tools.registry import register_tool
from artemis.tools.system_control import SystemControl


class EmptyArguments(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ApplicationArguments(EmptyArguments):
    name: str = Field(min_length=1)


def application_aliases(context: ToolContext) -> dict[str, str]:
    """Kullanıcının öğrettiği takma adlar; kalıcı hafıza kapalıyken hiç okunmaz (ADR 0044)."""
    if not context.settings.persist_memory:
        return {}
    try:
        return alias_store(context.settings.state_dir).load()
    except AliasStoreError as error:
        # Bozuk dosya uygulama açmayı engellemez; takma adsız çözülür ve iz bırakılır.
        context.audit.emit("app_alias_unavailable", reason=str(error))
        return {}


_BROWSER_WORDS = frozenset({"browser", "web browser", "internet browser"})


def application_match(context: ToolContext, name: str, *, fuzzy: bool) -> AppMatch:
    # Kurulu adlar boşluk/büyük harf farklarıyla söylenebilir; yol olarak yorumlanmaz.
    # Yerel model "tarayıcı" yerine İngilizce "browser" diyebiliyor (2026-12-15 ölçüm).
    if name.strip().casefold().replace("_", " ") in _BROWSER_WORDS:
        known = context.settings.applications
        name = next((n for n in ("tarayıcı", "browser") if n in known), name)
    return resolve_application(
        context.settings.applications, application_aliases(context), name, fuzzy=fuzzy
    )


def application_executable(context: ToolContext, name: str) -> str | None:
    """Yalnız kesin eşleşme (ad ya da öğretilmiş takma ad); yakın eşleşme dahil değil."""
    return application_match(context, name, fuzzy=False).executable


def _misheard(context: ToolContext, match: AppMatch) -> tuple[str, AppMatch] | None:
    """Model, kullanıcının söylemediği adı kendisi mi tamamladı ("Breyv" -> "Brave")?

    Öyleyse kesin eşleşme modelindir, kullanıcının değil: söylenen sözcük ve onun yakın
    eşleşmesi döner. Ad metinde geçiyorsa ya da hiçbir sözcük benzemiyorsa ("evet") None."""
    if match.kind != "exact" or match.name is None or not context.user_text:
        return None
    said = normalize(context.user_text)
    other_words = {
        normalize(word)
        for app_name in context.settings.applications
        if app_name != match.name and not _uninstaller(app_name)
        for word in app_name.split()
        if len(normalize(word)) >= 3
    }
    parts = [
        match.name,
        *(
            word
            for word in match.name.split()
            if len(normalize(word)) >= 3 and normalize(word) not in other_words
        ),
    ]
    # Öğretilmiş takma ad ayrı yazılabilir ("VS kod" -> "vskod"); sözcük sözcük aranmaz.
    parts += [
        alias
        for alias, target in application_aliases(context).items()
        if target == match.name and len(alias) >= 3
    ]
    if any(normalize(part) in said for part in parts):
        return None
    suspect: tuple[str, AppMatch] | None = None
    for word in re.findall(r"[^\W_]{3,}", context.user_text):
        heard = application_match(context, word, fuzzy=True)
        if (heard.kind == "fuzzy" and heard.name == match.name) or (
            heard.kind == "ambiguous"
            and (
                match.name in heard.candidates
                or similarity(word, match.name) >= CANDIDATE_SCORE
            )
        ):
            suspect = suspect or (word, heard)
    return suspect


def _unresolved(name: str, match: AppMatch, *, action: str) -> ToolResult:
    """Kesin olmayan eşleşmede işlem yapılmaz; model kullanıcıya sorar."""
    if match.kind == "none":
        return ToolResult(status="error", message=t("Uygulama izin listesinde yok."))
    candidates = list(match.candidates) if match.kind == "ambiguous" else [match.name or ""]
    listed = ", ".join(candidates)
    return ToolResult(
        status="error",
        message=t(
            "'{name}' tam eşleşmedi; olası uygulamalar: {listed}. Tahminle {action}; "
            "kullanıcıya hangisini kastettiğini sor ve tam adla yeniden iste."
        ).format(name=name, listed=listed, action=action),
        data={"requested": name, "candidates": candidates},
    )


def _process_name(executable: str) -> str:
    try:
        return WindowsDesktop._application_process_name(executable)
    except ValueError:  # süreç adı bilinmiyor: açık pencere aranamaz
        return ""


def _uninstaller(name: str | None) -> bool:
    return name is not None and any(word in name.casefold() for word in UNINSTALL_WORDS)


class OpenApplicationArguments(ApplicationArguments):
    file_path: str | None = None


class ClipboardArguments(EmptyArguments):
    text: str = Field(max_length=1_000_000)


class URLArguments(EmptyArguments):
    url: str = Field(min_length=1, max_length=8192)


def desktop_error(error: Exception) -> ToolResult:
    # Exception metinleri komut satırı veya süreç ayrıntısı taşıyabilir; kullanıcıya
    # ham repr/argv sızdırmadan hatayı dürüstçe bildir.
    if isinstance(error, UnsupportedPlatformError):
        message = t("Bu masaüstü işlemi yalnız Windows'ta destekleniyor.")
    else:
        message = t("Masaüstü işlemi yapılamadı.")
    return ToolResult(status="error", message=message)


async def run_default_action(
    action: str, arguments: dict[str, object], context: ToolContext
) -> DesktopProcessResult:
    return await run_desktop_action(
        action,
        arguments,
        cancelled=context.cancelled,
        deadline=context.deadline,
    )


def process_result(
    result: DesktopProcessResult,
    *,
    external: bool = False,
    content_kind: ContentKind = "text",
) -> ToolResult:
    return ToolResult(
        success=result.status == "ok",
        status=result.status,
        message=result.message,
        data=result.data,
        external=external,
        content_kind=content_kind,
    )

# open_application file_path için izinli metin türleri (betik/çalıştırılabilir değil).
_TEXT_DOCUMENT_SUFFIXES = frozenset(
    {".txt", ".md", ".log", ".csv", ".json", ".yaml", ".yml", ".ini", ".xml"}
)


@register_tool
class OpenApplication(BaseTool):
    name = "open_application"
    label = "Uygulama açma"
    done_label = "Uygulama açıldı"
    description = (
        "İzinli uygulamayı açar ve görünür pencereyi doğrular. Not Defteri için file_path ile "
        "çalışma klasöründeki mevcut metin dosyasını açabilir; metin yazmak için önce "
        "create_file kullan."
    )
    args_model = OpenApplicationArguments
    risk = Risk.SIDE_EFFECT

    def risk_for(self, arguments: BaseModel, context: ToolContext) -> Risk:
        name = cast(OpenApplicationArguments, arguments).name
        # Söylenen ad da, takma adın bağlandığı uygulama da kaldırıcıysa onay sorulur.
        if _uninstaller(name) or _uninstaller(application_match(context, name, fuzzy=False).name):
            return Risk.CONFIRM_REQUIRED
        return self.risk

    def auto_mode_allowed(self, arguments: BaseModel, context: ToolContext) -> bool:
        return self.risk_for(arguments, context) is not Risk.CONFIRM_REQUIRED

    async def execute(self, arguments: BaseModel, context: ToolContext) -> ToolResult:
        args = cast(OpenApplicationArguments, arguments)
        match = application_match(context, args.name, fuzzy=True)
        # Adres sabit listeden, kullanıcının kendi sözüyle seçilir: veri taşıyamadığı için
        # `open_url`'deki lekeli tur sorusu (ADR 0077) burada gerekmez.
        site = site_asked(context.user_text) if args.file_path is None else None
        if site is not None and match.kind != "exact" and names_site(args.name, site[0]):
            return await OpenURL().execute(URLArguments(url=site[1]), context)
        screen = context.settings.computer_use.enabled
        content = about_a_page(context.user_text) and not names_browser(args.name)
        if match.kind == "none" and screen and content:
            return ToolResult(status="error", message=t(
                "Bu adda bir uygulama yok. Site, video ya da dizi adıysa işi computer_use ile "
                "tarayıcıda yap."
            ))
        misheard = _misheard(context, match)
        if misheard is not None and misheard[1].kind == "ambiguous":
            return _unresolved(*misheard, action=t("açma"))
        # Yakın eşleşme yalnız temiz turda ve kaldırıcı olmayan uygulamada açılır. Lekeli
        # turda kullanıcı onayda söylenen adı gördü, yakın eşleşmenin seçtiği uygulamayı değil;
        # kaldırıcıya yakın eşleşmede de onay sorulmadığı için tam adla yeniden istenir.
        if match.executable is None or (
            match.kind == "fuzzy"
            and (
                context.turn_tainted
                or _uninstaller(match.name)
                or _uninstaller(match.executable)
            )
        ):
            return _unresolved(args.name, match, action=t("açma"))
        executable = match.executable
        if match.kind == "fuzzy":
            context.audit.emit(
                "app_resolution", turn_id=context.turn_id, application=match.name, kind="fuzzy"
            )
        focused = args.file_path is None and await self._focus_open(executable, context)
        if focused:
            result = ToolResult(
                success=True, status="ok", data={"window_verified": True, "already_open": True},
                message=t("Uygulama zaten açıktı; penceresi öne getirildi."),
            )
        else:
            result = await self._open(args, executable, context)
        if focused and site is not None and is_default_browser(_process_name(executable)):
            page = await OpenURL().execute(URLArguments(url=site[1]), context)
            result = result.model_copy(update={
                "success": page.success, "status": page.status,
                "message": f"{result.message} {page.message}",
            })
        if match.kind != "fuzzy":
            return result
        return result.model_copy(update={
            "message": t("'{requested}' için en yakın uygulama {application}. {message}").format(
                requested=args.name, application=match.name, message=result.message
            ),
            "data": {**result.data, "application": match.name, "requested": args.name},
        })

    async def _focus_open(self, executable: str, context: ToolContext) -> bool:
        """Zaten açık uygulamanın penceresini öne alır; açık değilse ya da olmazsa False."""
        control = context.services.get("system_control")
        if control is None:
            if "desktop" in context.services:  # sahte masaüstü gerçek pencerelere dokunmaz
                return False
            control = SystemControl(timeout=context.settings.system_control.timeout_seconds)
        process = _process_name(executable)
        try:
            listed = await run_blocking(control.list_windows)
            window = open_window_for(process, listed.windows, context.user_text)
            if window is None:
                return False
            outcome = await run_blocking(control.control_window, window.id, "focus")
        except (AttributeError, OSError, RuntimeError, ValueError):
            return False
        return bool(outcome.status == "ok")

    async def _open(
        self, args: OpenApplicationArguments, executable: str, context: ToolContext
    ) -> ToolResult:
        try:
            payload: dict[str, object] = {"executable": executable}
            document: str | None = None
            if args.file_path is not None:
                target = safe_join(context.workspace, args.file_path)
                # Yalnız metin dosyası: aksi hâlde model çalışma klasörüne yazdığı .py/.vbs/.ps1'i
                # python/wscript/powershell'e "açtırıp" onaysız kod çalıştırabilirdi (2026-11-18).
                if target.suffix.lower() not in _TEXT_DOCUMENT_SUFFIXES:
                    return ToolResult(
                        message=t("Yalnız metin dosyaları (.txt, .md …) açılabilir.")
                    )
                if not target.is_file():
                    return ToolResult(message=t("Açılacak metin dosyası bulunamadı."))
                document = str(target)
                payload["file_path"] = document
            if "desktop" in context.services:
                if document is None:
                    await run_blocking(
                        desktop_service(context.services).open_application, executable
                    )
                else:
                    await run_blocking(
                        desktop_service(context.services).open_document, executable, document
                    )
            else:
                return process_result(
                    await run_default_action(
                        "open_application", payload, context
                    )
                )
            return ToolResult(
                status="sent", message=t("Uygulama açma komutu gönderildi; açıldığı doğrulanmadı.")
            )
        except (OSError, UnsupportedPlatformError, ValueError, subprocess.SubprocessError) as error:
            return desktop_error(error)


@register_tool
class CloseApplication(BaseTool):
    name = "close_application"
    label = "Uygulama kapatma"
    done_label = "Uygulama kapatıldı"
    description = (
        "Uygulamanın adıyla eşleşen tüm süreçlerini kapatır; kaydedilmemiş işler kaybolabilir."
    )
    args_model = ApplicationArguments
    risk = Risk.CONFIRM_REQUIRED
    auto_mode_ok = True

    def risk_for(self, arguments: BaseModel, context: ToolContext) -> Risk:
        args = cast(ApplicationArguments, arguments)
        match = application_match(context, args.name, fuzzy=False)
        executable = match.executable
        # Takma ad, bağlandığı uygulamanın onaysız kapatma tercihini taşır.
        if (
            match.name is not None
            and match.name.casefold() in {
                name.casefold() for name in context.settings.close_without_confirmation
            }
        ):
            return Risk.SIDE_EFFECT
        if context.settings.allow_all_applications and executable is not None:
            try:
                process = WindowsDesktop._application_process_name(executable).casefold()
            except ValueError:
                return Risk.CONFIRM_REQUIRED
            # Kaydedilmemiş belge/kod veya çalışan shell işi içeren uygulamalar hassastır.
            protected = {
                "notepad.exe", "notepad++.exe", "winword.exe", "excel.exe",
                "powerpnt.exe", "code.exe", "devenv.exe", "regedit.exe",
                "cmd.exe", "powershell.exe", "pwsh.exe", "windowsterminal.exe",
            }
            if process not in protected:
                return Risk.SIDE_EFFECT
        return self.risk

    async def execute(self, arguments: BaseModel, context: ToolContext) -> ToolResult:
        args = cast(ApplicationArguments, arguments)
        executable = application_executable(context, args.name)
        if executable is None:
            # Kapatma yakın eşleşmeyle asla yapılmaz; yalnız öneri döner.
            return _unresolved(
                args.name, application_match(context, args.name, fuzzy=True), action=t("kapatma")
            )
        misheard = _misheard(context, application_match(context, args.name, fuzzy=False))
        if misheard is not None:
            return _unresolved(*misheard, action=t("kapatma"))
        try:
            if "desktop" in context.services:
                closed = await run_blocking(
                    desktop_service(context.services).close_application, executable
                )
            else:
                return process_result(
                    await run_default_action(
                        "close_application", {"executable": executable}, context
                    )
                )
            if not closed:
                return ToolResult(
                    status="error", message=t("Uygulamanın kapandığı doğrulanamadı.")
                )
            return ToolResult(
                success=True,
                status="ok",
                message=t("Uygulamanın adıyla eşleşen tüm süreçler kapandı."),
            )
        except (OSError, UnsupportedPlatformError, ValueError, subprocess.SubprocessError) as error:
            return desktop_error(error)


@register_tool
class ReadClipboard(BaseTool):
    name = "read_clipboard"
    label = "Panoyu okuma"
    done_label = "Pano okundu"
    description = "Windows panosundaki metni okur; içerik dış veri olarak işaretlenir."
    args_model = EmptyArguments
    risk = Risk.READ_ONLY
    external = True
    content_kind = "clipboard"

    async def execute(self, arguments: BaseModel, context: ToolContext) -> ToolResult:
        try:
            if "desktop" in context.services:
                value = await run_blocking(desktop_service(context.services).read_clipboard)
            else:
                return process_result(
                    await run_default_action("read_clipboard", {}, context),
                    external=True,
                    content_kind="clipboard",
                )
            return ToolResult(
                success=True,
                status="ok",
                message=t("Pano okundu."),
                data={"text": value},
                external=True,
                content_kind="clipboard",
            )
        except (OSError, UnsupportedPlatformError) as error:
            return desktop_error(error)


@register_tool
class WriteClipboard(BaseTool):
    name = "write_clipboard"
    label = "Panoya yazma"
    done_label = "Panoya yazıldı"
    description = "Windows panosuna metin yazar ve geri okuyarak doğrular."
    args_model = ClipboardArguments
    risk = Risk.SIDE_EFFECT

    async def execute(self, arguments: BaseModel, context: ToolContext) -> ToolResult:
        args = cast(ClipboardArguments, arguments)
        try:
            if "desktop" in context.services:
                written = await run_blocking(
                    desktop_service(context.services).write_clipboard, args.text
                )
            else:
                return process_result(
                    await run_default_action("write_clipboard", {"text": args.text}, context)
                )
            if not written:
                return ToolResult(status="error", message=t("Panoya yazma doğrulanamadı."))
            return ToolResult(success=True, status="ok", message=t("Pano metni yazıldı."))
        except (OSError, UnsupportedPlatformError, ValueError) as error:
            return desktop_error(error)


@register_tool
class OpenURL(BaseTool):
    name = "open_url"
    label = "Bağlantı açma"
    done_label = "Bağlantı tarayıcıya gönderildi"
    description = "Yalnız http/https adresini tarayıcıya gönderir; sayfanın açıldığını iddia etmez."
    args_model = URLArguments
    risk = Risk.SIDE_EFFECT
    outbound = True
    # ADR 0077: otomatik onay kipinde lekeli turdaki adres sorulmaz (kullanıcının bilerek
    # açtığı kip); normal kipte sorulur.
    auto_mode_ok = True

    def risk_for(self, arguments: BaseModel, context: ToolContext) -> Risk:
        # Kullanıcı kararı (ADR 0036): temiz turda site açmak sorulmaz. ADR 0077: bağlamda dış
        # içerik varken her adres sorulur. Yalnız `?`/`#` sormak yolda (site.com/GIZLI) ve alt
        # alan adında (GIZLI.site.com) taşınan veriyi kaçırıyordu; tarayıcı isteği gönderdiği
        # anda veri karşı sunucunun kaydına düşer.
        if context.turn_tainted:
            return Risk.SIDE_EFFECT
        return Risk.READ_ONLY

    async def execute(self, arguments: BaseModel, context: ToolContext) -> ToolResult:
        args = cast(URLArguments, arguments)
        try:
            parsed = urlsplit(args.url)
            if parsed.scheme not in {"http", "https"} or not parsed.hostname:
                raise ValueError("Yalnız geçerli http/https adresleri açılabilir.")
            if parsed.username or parsed.password or any(ord(char) < 32 for char in args.url):
                raise ValueError("URL kimlik bilgisi veya kontrol karakteri içeremez.")
            opener = context.services.get("url_opener")
            if opener is None:
                if "desktop" in context.services:
                    await run_blocking(
                        desktop_service(context.services).open_browser, args.url
                    )
                else:
                    return process_result(
                        await run_default_action("open_browser", {"url": args.url}, context)
                    )
            else:
                submitted = await run_blocking(opener, args.url)
                if not submitted:
                    return ToolResult(
                        status="error", message=t("Tarayıcı açma isteğini kabul etmedi.")
                    )
            return ToolResult(
                status="sent",
                message=t("URL tarayıcıya gönderildi; sayfanın açıldığı doğrulanmadı."),
            )
        except (
            OSError,
            RuntimeError,
            ValueError,
            subprocess.SubprocessError,
            webbrowser.Error,
        ) as error:
            return desktop_error(error)
