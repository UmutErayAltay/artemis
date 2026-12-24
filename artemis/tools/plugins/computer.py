"""Bilgisayar kullanımı aracı (ADR 0039): tek onayla ekranı görüp fare/klavyeyle iş yapar.

Varsayılan kapalıdır (`computer_use.enabled`). Açıkken çağrı CONFIRM_REQUIRED'dır; oturum
yalnız masaüstü uygulamasında ve gömülü Telegram kanalında (ADR 0053) çalışır çünkü durdurma
(Esc, Telegram'da `/dur`) ve hassas adım onayı orada vardır (`services["computer_host"]`).
Modelin "bitti" demesi işin yapıldığını kanıtlamaz: oturum bitince taze ekran görüntüsüyle
ayrı bir doğrulama yapılır. Yalnız ekranda doğrulanan
`done` `ok`/`success=True` olur; bu bir model yargısıdır, "kesin" değildir (kural 5, ADR 0039
ek karar 3). Doğrulanamayan her sonuç `sent` kalır.
"""

from __future__ import annotations

import asyncio
import os
import re
import threading
from collections.abc import Callable, Sequence
from contextlib import ExitStack
from time import monotonic
from typing import Any, cast

from pydantic import BaseModel, ConfigDict, Field

from artemis.brain.errors import ProviderError, RateLimitedError, RetryableProviderError
from artemis.brain.models import Completion, Message
from artemis.brain.providers import Provider
from artemis.brain.router import ProviderRouter
from artemis.brain.strict_rules import strict_rules_on
from artemis.computer.drawing import draw_in_paint, wanted_drawing
from artemis.computer.planner import monitor_index_for_rect
from artemis.computer.session import (
    ComputerSession,
    ScreenBusyError,
    SessionMemory,
    SessionResult,
)
from artemis.config.settings import Settings
from artemis.config.work_profile import is_local_only_profile
from artemis.i18n import t
from artemis.tools.base import BaseTool, Risk, ToolContext, ToolResult, run_blocking
from artemis.tools.registry import register_tool
from artemis.tools.system_control import SystemControl, WindowInfo

_REASON_TEXT = {
    "done": "Model işi bitirdiğini bildirdi",
    "ask_user": "Model size bir soru soruyor",
    "limit": "Adım sınırına ulaşıldı",
    "timeout": "Süre doldu",
    "rejected": "Hassas adım reddedildi, oturum bitti",
    "stopped": "Oturum durduruldu",
    # Engel kullanıcı reddi değildir: model bunu "reddedildi, tekrarlama" diye okuyup kullanıcı
    # açıkça isteyince bile yeniden denemiyordu.
    "blocked": "Kod kuralı adımı engelledi (kullanıcı reddi değil; pencere değişince yeniden "
    "denenebilir)",
    "invalid": "Model geçerli bir eylem döndürmedi",
    "error": "Oturum hata ile bitti",
}


class ComputerUseArguments(BaseModel):
    model_config = ConfigDict(extra="forbid")

    goal: str = Field(min_length=1, max_length=500)


@register_tool
class ComputerUse(BaseTool):
    name = "computer_use"
    label = "Bilgisayarı kullan"
    done_label = "Bilgisayar oturumu bitti"
    description = (
        "Ekranı görüp fareyle ve klavyeyle verilen hedefi yapar (yalnız masaüstü uygulaması). "
        "Ön planda Artemis varken başka bir uygulamayla (ör. tarayıcı, oynatıcı) etkileşecekse "
        "önce window_list ve window_control ile hedef pencereyi öne getir. "
        "Paint'te çizim de yapar; o zaman hedef yalnız konuyu söyler: \"Paint'te kedi çiz\". "
        "Hassas adımlar ayrıca sorulur, Esc'e iki kez basmak durdurur."
    )
    args_model = ComputerUseArguments
    risk = Risk.CONFIRM_REQUIRED
    external = True
    content_kind = "screen"
    outbound = True
    auto_mode_ok = True

    def risk_for(self, arguments: BaseModel, context: ToolContext) -> Risk:
        # Kapalıyken araç hiçbir şey yapmaz, yalnız "kapalı" der (screen_read ile aynı).
        if not context.settings.computer_use.enabled:
            return Risk.READ_ONLY
        # Otomatik kip (ADR 0039 ek karar): ekran adımı her turu lekeliyor, bu yüzden
        # `computer_use` ve `window_control` (`auto_mode_ok`) lekeli turda bile onaylanmaz;
        # atlama `approval_skipped` olarak denetime yazılır. Diğer araçlar kural 4'le
        # dış içerikten sonra onay beklemeye devam eder.
        if context.settings.computer_use.mode == "auto":
            return Risk.SIDE_EFFECT
        return Risk.CONFIRM_REQUIRED

    async def execute(self, arguments: BaseModel, context: ToolContext) -> ToolResult:
        args = cast(ComputerUseArguments, arguments)
        settings = context.settings
        config = settings.computer_use
        if not config.enabled:
            return ToolResult(
                message=t(
                    "Bilgisayar kullanımı kapalı. Ayarlar'da Bilgisayar Kullanımı bölümünden "
                    "açılır."
                )
            )
        host = context.services.get("computer_host")
        if host is None:
            return ToolResult(
                message=t(
                    "Bilgisayar kullanımı yalnız masaüstü uygulamasında (ve içinde çalışan "
                    "Telegram kanalında) çalışır; durdurma ve adım onayı burada yok."
                )
            )
        backend = context.services.get("computer_backend")
        if backend is None:
            from artemis.computer import windows  # yalnız Windows'ta işe yarar; geç yüklenir

            backend = windows
        drawing = wanted_drawing(args.goal, context)
        if drawing is not None:  # ekran görüntüsü modele gitmez, görsel model gerekmez
            try:
                with host.session() as (stop, on_step, _):
                    return await draw_in_paint(drawing, context, backend, stop, on_step)
            except ScreenBusyError:
                return _screen_busy()
        names = vision_models(settings)
        # Görüntüyü yakalamadan ÖNCE reddedilir: gizli profilde ve izinsiz bulut kullanımında
        # yalnız yerel (ollama) model kalır.
        local_only = is_local_only_profile(settings.work_profile)
        if not settings.perception.allow_cloud_screen or local_only:
            names = tuple(name for name in names if settings.models[name].provider == "ollama")
        if not names:
            if local_only:
                return ToolResult(
                    message=t(
                        "Gizli profilde bilgisayar kullanımı yalnızca yerel (ollama) "
                        "modelle çalışır."
                    )
                )
            return ToolResult(
                message=t(
                    "Ekran görüntüsü bulut modele gönderilemez: yerel (ollama) model seçin "
                    "ya da perception.allow_cloud_screen: true yapın."
                )
            )
        provider = context.services.get("computer_provider")
        if provider is None:
            provider = _build_chain(names, settings, context.audit)
        planner = context.services.get("computer_planner")
        if planner is None and "computer_provider" not in context.services:
            p_names = planner_models(settings)
            if p_names == names:
                planner = provider
            elif p_names:
                planner = _build_chain(p_names, settings, context.audit)

        # Eylem belleği yalnız AYNI kullanıcı mesajı (turn_id) içinde çağrılar arasında taşınır;
        # yeni mesajda taze başlar (kullanıcı kararı). Yalnız RAM'de, services dict'inde durur.
        slot = context.services.get("computer_memory")
        if isinstance(slot, dict) and slot.get("turn_id") == context.turn_id:
            memory = cast(SessionMemory, slot["memory"])
        else:
            memory = SessionMemory()
            context.services["computer_memory"] = {"turn_id": context.turn_id, "memory": memory}

        sink = context.services.get("computer_frame_sink")
        frame_sink = cast(Callable[[tuple[bytes, ...]], None] | None, sink)
        try:
            window = await _named_window(args.goal, context, backend)
        except LookupError:  # öndeki pencerede sürdürmek yanlış ekranda tıklamak olurdu
            return ToolResult(
                message=t(
                    "O ekranda çalışabileceğim açık bir pencere bulamadım. Pencereyi aç ya da "
                    "adını söyle."
                )
            )
        stack = ExitStack()
        try:
            stop, on_step, approve = stack.enter_context(host.session())
        except ScreenBusyError:
            return _screen_busy()
        with stack:
            await _focus_window(window, context)
            session = ComputerSession(
                provider=cast(Provider, provider),
                backend=backend,
                approve=approve,
                audit=context.audit,
                config=config,
                # Köprü context.settings'i değiştirir; kip oradan canlı okunur.
                mode=lambda: context.settings.computer_use.mode,
                own_pid=os.getpid(),
                stop=stop,
                on_step=on_step,
                provider_timeout=settings.provider_timeout_seconds,
                memory=memory,
                # Telegram kanalı son kareyi (yalnız RAM) isteğe bağlı iletmek için kaydeder.
                on_frame=frame_sink,
                strict=any(strict_rules_on(settings.models.get(name)) for name in names),
                planner=cast(Provider | None, planner),
                context_window=min(settings.models[name].context_window for name in names),
                relative_coords=all(settings.models[n].provider == "ollama" for n in names),
            )
            # İptal asyncio.Event'tir, durdurma threading.Event: küçük bir görev köprüler.
            watcher = asyncio.create_task(_relay_cancel(context.cancelled, stop))
            try:
                result = await session.run(
                    _goal_in_front(args.goal) if window else args.goal,
                    context.turn_id,
                    context.deadline,
                    user_text=context.user_text,
                    earlier_text=context.earlier_text,
                )
            finally:
                watcher.cancel()
        return _to_tool_result(result)


def _screen_busy() -> ToolResult:
    return ToolResult(
        message=t(
            "Başka bir bilgisayar kullanımı oturumu (masaüstü ya da Telegram) "
            "ekranı kullanıyor; o bitince yeniden deneyin."
        )
    )


_BROWSERS = frozenset({"brave", "chrome", "msedge", "firefox", "opera", "vivaldi"})
_BROWSER_WORDS = re.compile(r"(?<!\w)(?:tarayıcı|you?tub?e|browser)", re.IGNORECASE)
_TAB_WORDS = re.compile(r"(?<!\w)(?:sekme|tab(?!\w))", re.IGNORECASE)
_OTHER_TABBED = re.compile(
    r"(?<!\w)(?:defter|gezgin|terminal|explorer|notepad|kod|code|excel|editör)", re.IGNORECASE
)


def pick_window(goal: str, windows: Sequence[WindowInfo]) -> WindowInfo | None:
    """Hedefte adı geçen uygulamanın açık penceresi; öndeyse, yoksa ya da belirsizse None.

    Küçük model `window_list` + `window_control` zincirini kurmadan `computer_use` çağırıyor;
    oturum da öndeki yanlış pencerede çalışıyordu (`gercek_hayat`, 2026-12-23)."""
    words = set(re.findall(r"\w+", goal.casefold()))

    def app(window: WindowInfo) -> str:
        return re.split(r"[.\s]", window.process.casefold(), maxsplit=1)[0]

    def said(name: str) -> bool:  # ekli yazım da sayılır: "painti", "whatsappta"
        return len(name) > 3 and any(word.startswith(name) for word in words)

    named = {app(w) for w in windows if said(app(w))}
    if not named:  # süreç adı mspaint/ApplicationFrameHost olabilir: "Adsız - Paint" sonu
        windows = [w for w in windows if said(w.title.casefold().rsplit(" - ", 1)[-1])] or windows
        named = {app(w) for w in windows if said(w.title.casefold().rsplit(" - ", 1)[-1])}
    # "Bu sekmeyi kapat" öndeki uygulamayı da anlatabilir; yalnız Artemis öndeyken tarayıcıdır.
    own = any(w.active and w.title.casefold().startswith("artemis") for w in windows)
    tab = own and _TAB_WORDS.search(goal) and not _OTHER_TABBED.search(goal)
    if not named and (tab or _BROWSER_WORDS.search(goal)):
        named = {app(w) for w in windows} & _BROWSERS
    found = [w for w in windows if app(w) in named]
    if len(named) != 1 or any(w.active for w in found):
        return None
    return max(found, key=lambda w: len(words & set(re.findall(r"\w{3,}", w.title.casefold()))))


_ON_SCREEN = re.compile(
    r"(?<!\w)(?:(?P<other>diğer|öbür|öteki|other)|(?P<right>sağ(?:daki)?|right)|"
    r"(?P<left>sol(?:daki)?|left)|"
    r"(?:(?P<n1>1|ilk|birinci|first)|(?P<n2>2|ikinci|second)|(?P<n3>3|üçüncü|third))\.?)\s+"
    # "Diğer ekrana taşı" yer değil hedeftir; o cümlede öndeki pencere kalır.
    r"(?:(?:ekran|monitör)(?:[dt][ae](?P<suffix>\w*)|[ae]\s+(?:geç|bak|dön)\w*)|"
    r"(?:screen|monitor)(?!\w))"
)


def _said_screen(goal: str) -> re.Match[str] | None:
    # Uzunluk değişmez: eşleşme yeri özgün cümlede de geçerlidir.
    return _ON_SCREEN.search(goal.replace("İ", "i").replace("I", "ı").lower())


def _goal_in_front(goal: str) -> str:
    """Pencere öne alındıktan sonra "diğer ekran" artık öbür taraftır; model geri dönmesin."""
    said = _said_screen(goal)
    if said is None:
        return goal
    suffix = said["suffix"]  # None: "ekrana geç"
    front = "öndeki pencereye geç" if suffix is None else "öndeki pencerede" + suffix
    if said.group().endswith(("screen", "monitor")):
        front = "front window"
    return goal[: said.start()] + front + goal[said.end() :]


def pick_on_screen(
    goal: str, windows: Sequence[Any], monitors: list[tuple[int, int, int, int]], own_pid: int
) -> WindowInfo | None:
    """"Diğer ekranda ...": o ekranın en üstteki penceresi; adı geçen uygulama varsa o.

    İki ekranın öğeleri tek listede verilmez: 200 öğe yerel modelin bağlamını tek başına
    dolduruyor. Pencere burada seçilir, model yine tek pencere görür."""
    said = _said_screen(goal)
    others = [w for w in windows if w.pid != own_pid]  # EnumWindows: üstteki önce
    if said is None or len(monitors) < 2 or not others:
        return None
    if said["other"]:
        if len(monitors) != 2:
            return None  # hangisi olduğu belirsiz
        index = 3 - monitor_index_for_rect(others[0].rect, monitors)
    elif said["right"] or said["left"]:
        edge = (max if said["right"] else min)(monitors, key=lambda m: m[0])
        index = monitors.index(edge) + 1
    else:
        index = next(n for n in (1, 2, 3) if said[f"n{n}"])
    there = [w for w in others if monitor_index_for_rect(w.rect, monitors) == index]
    words = re.findall(r"\w+", goal.casefold())

    def app(window: Any) -> str:
        return str(window.exe).replace("\\", "/").rsplit("/", 1)[-1].split(".")[0].casefold()

    there.sort(key=lambda w: not (len(app(w)) > 3 and any(x.startswith(app(w)) for x in words)))
    if not there or index > len(monitors):
        return None
    return WindowInfo(id=there[0].hwnd, title=there[0].title, process=app(there[0]), active=False)


def _window_control(context: ToolContext) -> SystemControl | None:
    service = context.services.get("system_control")
    if service is None and "computer_backend" not in context.services:
        service = SystemControl(timeout=context.settings.system_control.timeout_seconds)
    return cast(SystemControl | None, service)  # None: sahte ekranlı ölçüm gerçek pencere görmez


async def _named_window(goal: str, context: ToolContext, backend: Any) -> WindowInfo | None:
    """Hedefte adı ya da ekranı geçen pencere; oturum Artemis'i gizlemeden önce aranır."""
    control = _window_control(context)
    if control is None:
        return None
    try:
        if _said_screen(goal) and len(screens := await run_blocking(backend.monitors)) > 1:
            seen = await run_blocking(backend.visible_windows)
            found = pick_on_screen(goal, seen, screens, os.getpid())
            if found is None:
                raise LookupError(goal)
            return found
        return pick_window(goal, (await run_blocking(control.list_windows)).windows)
    except (AttributeError, OSError, RuntimeError, ValueError):
        return None


async def _focus_window(window: WindowInfo | None, context: ToolContext) -> None:
    """Ekran kilidi alındıktan sonra pencereyi öne alır; olmazsa oturum yine başlar."""
    control = _window_control(context)
    if control is None or window is None:
        return
    try:
        outcome = await run_blocking(control.control_window, window.id, "focus")
    except (AttributeError, OSError, RuntimeError, ValueError):
        return
    context.audit.emit("computer_window_focus", turn_id=context.turn_id, status=outcome.status)


# 429 sonrası model bu süre boyunca atlanır; oturum genelde bundan kısa sürer.
_COOLDOWN_SECONDS = 120.0


def vision_models(settings: Settings) -> tuple[str, ...]:
    """Bilgisayar kullanımının deneyeceği model adları, sırasıyla.

    Boş `computer_use.model` "ana beyni kullan" demektir: o an seçili ana model görüntüyü alır.
    Görüntü gönderen kiplerde `claude_cli` (görsel eki soyulduğu için) dışarıda tutulur.
    """
    config = settings.computer_use
    raw = tuple(dict.fromkeys((config.model or settings.primary_model, *config.fallback_models)))
    if config.observation == "uia":
        return raw
    return tuple(
        name
        for name in raw
        if name not in settings.models or settings.models[name].provider != "claude_cli"
    )


def planner_models(settings: Settings) -> tuple[str, ...]:
    """Düşünme katmanı (stratejist) için güçlü model adaylarını sırasıyla döndürür."""
    config = settings.computer_use
    candidates = tuple(
        name
        for name in dict.fromkeys(
            (
                config.planner_model,
                settings.hard_model or "",
                settings.primary_model,
                *vision_models(settings),
            )
        )
        if name and name in settings.models
    )
    if not settings.perception.allow_cloud_screen or is_local_only_profile(settings.work_profile):
        return tuple(name for name in candidates if settings.models[name].provider == "ollama")
    return tuple(name for name in candidates if settings.models[name].provider != "claude_cli")


def _build_chain(names: tuple[str, ...], settings: Settings, audit: Any) -> _ModelChain:
    return _ModelChain(
        [
            ProviderRouter(
                settings.model_copy(update={"primary_model": name, "fallback_model": None}),
                audit,
                allow_image_fallback=False,
            )
            for name in names
        ]
    )


class _ModelChain:
    """Görsel modelleri sırayla dener: biri hız sınırına (429) takılırsa sıradakine geçer.

    Aynı oturumda görüntü ve istem yeniden kullanılır, bu yüzden ikinci modelin cevabı
    geçerlidir. Kalıcı hata (401, 404, bozuk yanıt) zinciri durdurur: yedeğe geçmek onu
    gizlemez.
    """

    def __init__(self, providers: list[Provider]) -> None:
        self._providers = providers
        self._skip_until: list[float] = [0.0] * len(providers)

    async def complete(
        self, messages: list[Message], tools: list[Any], *, timeout: float
    ) -> Completion:
        last: RetryableProviderError | None = None
        for index, provider in enumerate(self._providers):
            # Hız sınırına takılan model bir süre denenmez: aksi hâlde her adımda boşa bir
            # istek atılıp yedeğe düşülür (ve kota dakikada bir tazelenir, ölçüldü).
            if monotonic() < self._skip_until[index]:
                continue
            try:
                return await provider.complete(messages, tools, timeout=timeout)
            except RetryableProviderError as error:
                # Bekleme yalnız 429'da: bağlantı/5xx tek seferlik olabilir, modeli 2 dk
                # dışlamak sağlam bir modeli boşuna elerdi. Saat hata anında alınır; yavaş
                # bir istekten sonra bekleme süresi eksik kalmasın.
                if isinstance(error, RateLimitedError):
                    self._skip_until[index] = monotonic() + _COOLDOWN_SECONDS
                last = error
        if last is not None:
            raise last
        raise ProviderError(
            "Görsel modellerin hepsi hız sınırında; birkaç dakika sonra yeniden deneyin."
        )


async def _relay_cancel(cancelled: asyncio.Event, stop: threading.Event) -> None:
    await cancelled.wait()
    stop.set()


def _to_tool_result(result: SessionResult) -> ToolResult:
    detail = f" {result.summary}" if result.summary else ""
    if result.reason == "done":
        verified = result.verified is True
        head = (
            t("Ekranda doğrulandı: {evidence}").format(evidence=result.evidence)
            if verified
            else t("Model bitirdi ama ekranda doğrulanamadı: {evidence}").format(
                evidence=result.evidence
            )
        )
        return ToolResult(
            success=verified,
            status="ok" if verified else "sent",
            message=t("{text} ({steps} adım).{detail}").format(
                text=head, steps=result.steps, detail=detail
            ),
            data={"reason": "done", "steps": result.steps, "verified": verified},
            external=True,
            content_kind="screen",
        )
    return ToolResult(
        success=False,
        status="sent",
        message=t("{text} ({steps} adım).{detail}").format(
            text=t(_REASON_TEXT[result.reason]), steps=result.steps, detail=detail
        ),
        data={"reason": result.reason, "steps": result.steps},
        external=True,
        content_kind="screen",
    )
