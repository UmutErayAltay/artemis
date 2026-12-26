"""Pencere ve sistem kontrolü araçları (ADR 0031).

Windows işleri `SystemControl` servisindedir (sabit PowerShell betikleri); bu dosya yalnız
argüman doğrulaması, risk sınıfı ve dürüst sonuç eşlemesini yapar. Servis
`context.services["system_control"]` ile değiştirilebilir; testler sahte servis kullanır.
"""

from __future__ import annotations

import re
from dataclasses import replace
from typing import Literal, cast

from pydantic import BaseModel, ConfigDict, Field, model_validator

from artemis.tools.base import BaseTool, Risk, ToolContext, ToolResult, run_blocking
from artemis.tools.media_time import format_position, parse_time_range
from artemis.tools.registry import register_tool
from artemis.tools.system_control import SystemControl, SystemOutcome


def _service(context: ToolContext) -> SystemControl:
    service = context.services.get("system_control")
    if service is None:
        service = SystemControl(timeout=context.settings.system_control.timeout_seconds)
        context.services["system_control"] = service
    return cast(SystemControl, service)


def _result(outcome: SystemOutcome, data: dict[str, object] | None = None) -> ToolResult:
    """`sent` başarı değildir: komut verildi ama gerçekleştiği doğrulanamaz (CLAUDE.md 5)."""
    if outcome.status == "ok":
        return ToolResult(success=True, status="ok", message=outcome.message, data=data or {})
    if outcome.status == "sent":
        return ToolResult(success=False, status="sent", message=outcome.message)
    return ToolResult(message=outcome.message)


class NoArguments(BaseModel):
    model_config = ConfigDict(extra="forbid")


@register_tool
class WindowList(BaseTool):
    name = "window_list"
    label = "Pencereleri listele"
    done_label = "Pencereler listelendi"
    description = (
        "Açık uygulama pencerelerini (kimlik, başlık, süreç adı, etkin mi) listeler. "
        "Pencereyi öne getirmek veya yerleştirmek için önce bunu kullanın."
    )
    args_model = NoArguments
    risk = Risk.READ_ONLY
    # Başlıklar e-posta konusu, belge adı, web sayfası başlığı taşır: dış ve gizli içerik.
    external = True
    content_kind = "screen"

    async def execute(self, arguments: BaseModel, context: ToolContext) -> ToolResult:
        outcome = await run_blocking(_service(context).list_windows)
        if outcome.status != "ok":
            return _result(outcome)
        windows = [
            {"id": item.id, "title": item.title, "process": item.process, "active": item.active}
            for item in outcome.windows
        ]
        return ToolResult(
            success=True,
            status="ok",
            message=outcome.message,
            data={"windows": windows, "truncated": outcome.truncated},
            external=True,
            content_kind="screen",
        )


class WindowControlArguments(BaseModel):
    model_config = ConfigDict(extra="forbid")

    window_id: int = Field(gt=0, description="window_list'ten gelen pencere kimliği")
    action: Literal[
        "focus",
        "maximize",
        "minimize",
        "restore",
        "left",
        "right",
        "move_to_screen",
    ]
    # Neden: Pydantic lax modunda True değerini 1'e dönüştürebilir; yanlışlıkla birincil
    # ekranın hedeflenmesini engellemek için ekran numarası gerçek bir tam sayı olmalıdır.
    screen: int | None = Field(
        default=None,
        ge=1,
        le=8,
        strict=True,
        description="move_to_screen için hedef ekran (1 birincil)",
    )

    # Neden: Yanlış ekran seçimini yok saymak yerine şemayı reddetmek, hedef monitörün
    # belirsizleşmesini ve istenmeyen taşımayı engeller.
    @model_validator(mode="after")
    def _screen_matches_action(self) -> WindowControlArguments:
        if self.action == "move_to_screen":
            if self.screen is None:
                raise ValueError("move_to_screen için screen verilmeli")
        elif self.screen is not None:
            raise ValueError("screen yalnız move_to_screen işleminde kullanılabilir")
        return self


@register_tool
class WindowControl(BaseTool):
    name = "window_control"
    label = "Pencereyi düzenle"
    done_label = "Pencere düzenlendi"
    description = (
        "Bir pencereyi öne getirir (focus), büyütür, simge durumuna küçültür, eski boyutuna "
        "döndürür, ekranın sol/sağ yarısına yerleştirir veya pencereyi başka ekrana taşır "
        "(move_to_screen + screen; hedef ekranda büyütür). window_id window_list'ten gelir."
    )
    args_model = WindowControlArguments
    risk = Risk.SIDE_EFFECT
    # Otomatik kip pencereyi ekrana taşımayı/tam ekranı da kapsar (ADR 0039 ek karar):
    # ekran adımı dış içerik ürettiği için pencere işlemi aksi hâlde her seferinde sorardı.
    auto_mode_ok = True

    async def execute(self, arguments: BaseModel, context: ToolContext) -> ToolResult:
        from artemis.computer.work_window import NoWindow, pick_window, right_window, window_names

        args = cast(WindowControlArguments, arguments)
        window_id = args.window_id
        if window_names(context.user_text):  # söylenen ad yanlış yazılmışsa model yanılıyor
            try:
                seen = await run_blocking(_service(context).list_windows)
                if seen.status == "ok" and not seen.truncated:
                    right = right_window(context.user_text, seen.windows, window_id)
                    window_id = window_id if right is None else right.id
            except NoWindow as missing:
                return ToolResult(message=str(missing))
            except (AttributeError, OSError, RuntimeError, ValueError):
                pass  # liste okunamadıysa modelin seçtiği pencereyle sürer
        outcome = await run_blocking(
            _service(context).control_window, window_id, args.action, screen=args.screen
        )
        data: dict[str, object] = {"window_id": window_id, "action": args.action}
        if args.screen is not None:
            data["screen"] = args.screen
        if outcome.status == "error" and "bulunamadı" in outcome.message.casefold():
            # Küçük model bazen window_list çağırmadan ID tahmin eder (ör. 1); açık listeyi
            # hemen iliştir ki ek bir tur harcamadan doğru ID ile tekrar çağırabilsin.
            try:
                listed = await run_blocking(_service(context).list_windows)
            except (AttributeError, OSError, RuntimeError, ValueError):
                listed = None
            if listed is not None and listed.status == "ok" and listed.windows:
                # Kullanıcı pencereyi adıyla söylediyse kod bulur; model listeyi görüp soruyordu.
                named = pick_window(context.user_text, listed.windows)
                if named is not None and named.id != window_id:
                    outcome = await run_blocking(
                        _service(context).control_window, named.id, args.action, screen=args.screen
                    )
                    return _result(outcome, {**data, "window_id": named.id})
                windows = [
                    {
                        "id": item.id,
                        "title": item.title,
                        "process": item.process,
                        "active": item.active,
                    }
                    for item in listed.windows
                ]
                return ToolResult(
                    success=False,
                    status="error",
                    message=(
                        f"{outcome.message} Açık pencereler data.windows içindedir; "
                        "doğru window_id ile tekrar çağır."
                    ),
                    data={**data, "windows": windows, "truncated": listed.truncated},
                    external=True,
                    content_kind="screen",
                )
        return _result(outcome, data)


class VolumeArguments(BaseModel):
    model_config = ConfigDict(extra="forbid")

    level: int | None = Field(default=None, ge=0, le=100, description="Ses düzeyi yüzde")
    muted: bool | None = Field(default=None, description="true sessiz, false sesi aç")

    @model_validator(mode="after")
    def _needs_one(self) -> VolumeArguments:
        if self.level is None and self.muted is None:
            raise ValueError("level veya muted verilmeli")
        return self


@register_tool
class VolumeSet(BaseTool):
    name = "volume_set"
    label = "Sesi ayarla"
    done_label = "Ses ayarlandı"
    description = "Varsayılan hoparlörün ses düzeyini (0-100) ayarlar ya da sesi kapatıp açar."
    args_model = VolumeArguments
    risk = Risk.SIDE_EFFECT
    auto_mode_ok = True

    async def execute(self, arguments: BaseModel, context: ToolContext) -> ToolResult:
        args = cast(VolumeArguments, arguments)
        outcome = await run_blocking(_service(context).set_volume, args.level, args.muted)
        return _result(outcome, {"level": outcome.level, "muted": outcome.muted})


class BrightnessArguments(BaseModel):
    model_config = ConfigDict(extra="forbid")

    level: int = Field(ge=0, le=100, description="Parlaklık yüzde")


@register_tool
class BrightnessSet(BaseTool):
    name = "brightness_set"
    label = "Parlaklığı ayarla"
    done_label = "Parlaklık ayarlandı"
    description = "Dizüstü dahili ekranın parlaklığını (0-100) ayarlar; harici monitörde çalışmaz."
    args_model = BrightnessArguments
    risk = Risk.SIDE_EFFECT
    auto_mode_ok = True

    async def execute(self, arguments: BaseModel, context: ToolContext) -> ToolResult:
        args = cast(BrightnessArguments, arguments)
        outcome = await run_blocking(_service(context).set_brightness, args.level)
        return _result(outcome, {"level": outcome.level})


class PowerArguments(BaseModel):
    model_config = ConfigDict(extra="forbid")

    action: Literal["lock", "sleep", "shutdown", "restart", "cancel_shutdown"]


# Kapatma ve yeniden başlatma açık iş/oturumu sonlandırdığı için her kipte onay ister;
# kilit, uyku ve iptal temiz turda onaysız çalışır (Umut 2026-11-20 kararı).
_CONFIRMED_POWER_ACTIONS = frozenset({"shutdown", "restart"})


@register_tool
class Power(BaseTool):
    name = "power"
    label = "Güç işlemi"
    done_label = "Güç komutu verildi"
    description = (
        "Bilgisayarı kilitler (lock), uyku moduna alır (sleep), kapatır (shutdown) ya da yeniden "
        "başlatır (restart); kapatma/yeniden başlatma gecikmelidir ve cancel_shutdown ile "
        "iptal edilebilir. Kullanıcı açıkça istediğinde metinle tekrar onay sorma, aracı "
        "doğrudan çağır; kapatma ve yeniden başlatma için gereken onay penceresini sistem açar."
    )
    args_model = PowerArguments
    risk = Risk.CONFIRM_REQUIRED

    def risk_for(self, arguments: BaseModel, context: ToolContext) -> Risk:
        args = cast(PowerArguments, arguments)
        if args.action in _CONFIRMED_POWER_ACTIONS:
            return Risk.CONFIRM_REQUIRED
        return Risk.SIDE_EFFECT

    def auto_mode_allowed(self, arguments: BaseModel, context: ToolContext) -> bool:
        return cast(PowerArguments, arguments).action not in _CONFIRMED_POWER_ACTIONS

    async def execute(self, arguments: BaseModel, context: ToolContext) -> ToolResult:
        args = cast(PowerArguments, arguments)
        delay = context.settings.system_control.shutdown_delay_seconds
        service = _service(context)
        outcome = await run_blocking(lambda: service.power(args.action, delay_seconds=delay))
        context.audit.emit(
            "power",
            turn_id=context.turn_id,
            action=args.action,
            delay_seconds=delay if args.action in ("shutdown", "restart") else None,
            status=outcome.status,
        )
        return _result(outcome, {"action": args.action})


# Küçük yerel model target'ı çoğu kez auto bırakır (2026-12-11 canlı: 7/7 auto). Kullanıcının
# bu turdaki kendi cümlesi ("müziği duraklat", "videoyu durdur") hedefi açıkça söylüyorsa onu
# kullan; ikisi birden ya da hiçbiri geçmiyorsa auto kalır (birden çok çalan varsa sorulur).
_MUSIC_WORDS = re.compile(r"m[üu]zi[kğg]|[şs]ark[ıi]|par[çc]a|spotify|alb[üu]m|music|song|track",
                          re.IGNORECASE)
_VIDEO_WORDS = re.compile(r"video|youtube|dizi|film|yay[ıi]n|movie|episode", re.IGNORECASE)


MediaAction = Literal[
    "play_pause", "play", "pause", "next", "previous", "stop", "spotify_search", "seek"
]

# Eylem de aynı nedenle kullanıcının cümlesinden onay ÖNCESİ argümana dönüştürülür: model
# "müziği devam ettir"e next, "duraklat"a geçiş seçebiliyor. Cümle tek bir niyet söylüyorsa
# o kazanır; sabit rutin adımları ve doğrudan kontrol istekleri yeniden yorumlanmaz.
_MEDIA_INTENTS: tuple[tuple[Literal["pause", "play", "next", "previous"], re.Pattern[str]], ...] = (
    ("pause", re.compile(r"duraklat|durdur|pause|stop", re.IGNORECASE)),
    ("play", re.compile(r"ba[şs]lat|devam|oynat|resume|play(?!\w)", re.IGNORECASE)),
    ("next", re.compile(r"sonraki|atla|next|skip", re.IGNORECASE)),
    ("previous", re.compile(r"[öo]nceki|previous", re.IGNORECASE)),
)


def _media_action_from(text: str, chosen: MediaAction) -> MediaAction:
    found = [action for action, pattern in _MEDIA_INTENTS if pattern.search(text)]
    return found[0] if len(found) == 1 else chosen


def _media_target_from(text: str) -> Literal["auto", "music", "video"]:
    music, video = bool(_MUSIC_WORDS.search(text)), bool(_VIDEO_WORDS.search(text))
    if music == video:
        return "auto"
    return "music" if music else "video"


class MediaArguments(BaseModel):
    model_config = ConfigDict(extra="forbid")

    action: MediaAction
    query: str | None = Field(default=None, max_length=200)
    target: Literal["auto", "music", "video"] = "auto"
    position: str | None = Field(
        default=None,
        max_length=80,
        description=(
            "Yalnız seek: kullanıcının zaman ifadesi, hesap yapmadan olduğu gibi "
            "(\"3.30\", \"3. dakika\", \"1 saat 2 dakika\", \"3.30'dan 5.10'a\")."
        ),
    )

    @model_validator(mode="after")
    def _position_matches_action(self) -> MediaArguments:
        if self.action != "seek":
            if self.position is not None:
                raise ValueError("position yalnız seek işleminde kullanılabilir")
            return self
        parsed = parse_time_range(self.position or "")
        if parsed is None:
            raise ValueError(
                "seek için position anlaşılır bir an olmalı (ör. 3:30); göreli sarma desteklenmez"
            )
        # Onay penceresi ve denetim kodun anladığı biçimi gösterir.
        self.position = "-".join(format_position(p) for p in parsed if p is not None)
        return self

    @model_validator(mode="after")
    def _query_matches_action(self) -> MediaArguments:
        if self.action == "spotify_search":
            if self.query is None or not self.query.strip():
                raise ValueError("spotify_search için query verilmeli")
        elif self.query is not None:
            raise ValueError("query yalnız spotify_search işleminde kullanılabilir")
        return self


@register_tool
class MediaControl(BaseTool):
    name = "media_control"
    label = "Medyayı denetle"
    done_label = "Medya komutu gönderildi"
    description = (
        "Müziği ya da videoyu başlatır/devam ettirir (play), duraklatır (pause), ikisi arasında "
        "geçer (play_pause), sonrakine geçirir (next), "
        "öncekine döndürür (previous) ya da durdurur (stop). target: kullanıcı müzik/şarkı/"
        "parça/Spotify derse music, video/YouTube/dizi derse video, belirtmezse auto (tek "
        "çalan kaynak; birden çok çalıyorsa hangisi olduğunu sor). spotify_search, verilen "
        "query ile Spotify'da arama açar; parçanın çalacağını garanti etmez. Kullanıcı bir "
        "sanatçı/şarkı adı verip çalmasını isterse (\"spotify'dan tarkan çal\") "
        "spotify_search kullan, play_pause değil. Videoyu/şarkıyı belli bir ana sarmak için "
        "(\"3. dakikaya sar\") computer_use DEĞİL, seek ve position kullan."
    )
    args_model = MediaArguments
    risk = Risk.SIDE_EFFECT
    # spotify_search arama metnini Spotify'a (ağa) gönderir; dış içerik bağlamdayken sorulsun.
    outbound = True

    def normalize_arguments(self, arguments: BaseModel, context: ToolContext) -> BaseModel:
        args = cast(MediaArguments, arguments)
        if (
            args.action in ("spotify_search", "seek")
            or context.in_routine
            or context.control_request
            or not context.user_text
        ):
            return args
        # Hedefi modelin tahmini değil kullanıcının sözü belirler: "duraklat" deyip iki kaynak
        # çalarken model music seçerse yanlış kaynak durur; auto ise servis hangisi diye sorar.
        target = _media_target_from(context.user_text)
        action = _media_action_from(context.user_text, args.action)
        if action == args.action and target == args.target:
            return args
        return args.model_copy(update={"action": action, "target": target})

    async def execute(self, arguments: BaseModel, context: ToolContext) -> ToolResult:
        args = cast(MediaArguments, arguments)
        service = _service(context)
        if args.action == "spotify_search":
            query = args.query or ""
            outcome = await run_blocking(service.spotify_search, query)
            return _result(outcome, {"action": args.action, "query": query})
        if args.action == "seek":
            parsed = parse_time_range(args.position or "")
            assert parsed is not None  # doğrulayıcı garanti eder
            start, end = parsed
            outcome = await run_blocking(service.media_session, "seek", args.target, start)
            if end is not None:
                note = (
                    f" Bitiş anında ({format_position(end)}) otomatik duraklatma "
                    "desteklenmiyor; kullanıcıya söyle."
                )
                outcome = replace(outcome, message=outcome.message + note)
            return _result(
                outcome,
                {"action": args.action, "target": args.target, "position": args.position},
            )
        outcome = await run_blocking(service.media_session, args.action, args.target)
        return _result(outcome, {"action": args.action, "target": args.target})
