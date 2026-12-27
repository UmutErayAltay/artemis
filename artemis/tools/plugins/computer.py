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
from collections.abc import Callable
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
from artemis.computer.quick import media_request
from artemis.computer.session import (
    ComputerSession,
    ScreenBusyError,
    SessionMemory,
    SessionResult,
)
from artemis.computer.session_verify import VIDEO_IDLE
from artemis.computer.work_window import NoWindow, Target, bring, choose_target, screen_keeper
from artemis.config.settings import Settings
from artemis.config.work_profile import is_local_only_profile
from artemis.i18n import t
from artemis.tools.base import BaseTool, Risk, ToolContext, ToolResult, run_blocking
from artemis.tools.registry import register_tool
from artemis.tools.system_control import SystemControl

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
        control = _window_control(context)
        if (media := media_request(args.goal)) is not None and control is not None:
            # Doğrudan oynatıcıya gider; oynatıcı yanıt vermezse ekranda denenir.
            outcome = await run_blocking(control.media_session, *media)
            if outcome.status == "ok":
                return ToolResult(success=True, status="ok", message=outcome.message)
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
            # Kipte "Brave'i 2. ekrana al" dendiyse sonraki iş onu geri çekmesin.
            box = context.services.get("computer_screen")
            screen = cast(int, box[0]) if box else config.screen
            target = await choose_target(args.goal, screen, backend, control)
        except NoWindow as missing:  # öndeki pencerede sürdürmek yanlış yerde tıklamak olurdu
            return ToolResult(message=str(missing))
        if target.pet:
            notify = context.services.get("desktop_state")
            if notify is None:
                return ToolResult(message=t("Pet yalnız masaüstü uygulamasında taşınır."))
            cast(Callable[[str, str], object], notify)("pet_screen", str(target.pet))
        elif _DRAG.search(target.goal) and not _SLIDER.search(target.goal):
            # Sürükleme eylemi yok; model başka yere tıklayıp "bitti" diyordu (2026-12-25).
            return ToolResult(message=t("Ekranda bir şeyi sürükleyemiyorum."))
        if not target.goal:  # "Brave'i öne getir": oturum açılırsa sonunda Artemis öne gelirdi
            if problem := await _bring(target, control, context):
                return ToolResult(message=problem)
            index = target.pet or target.screen
            where = t("{n}. ekranda.").format(n=index) if index else t("Öne getirdim.")
            return ToolResult(success=True, status="ok", message=where)
        stack = ExitStack()
        try:
            stop, on_step, approve = stack.enter_context(host.session())
        except ScreenBusyError:
            return _screen_busy()
        with stack:
            if problem := await _bring(target, control, context):
                return ToolResult(message=problem)
            if target.screen:
                config = config.model_copy(
                    update={"screen": target.screen, "active_monitor_only": True}
                )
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
                keep_front=screen_keeper(target, backend, control) if control else None,
                context_window=min(settings.models[name].context_window for name in names),
                relative_coords=all(settings.models[n].relative_coords for n in names),
            )
            # İptal asyncio.Event'tir, durdurma threading.Event: küçük bir görev köprüler.
            watcher = asyncio.create_task(_relay_cancel(context.cancelled, stop))
            try:
                result = await session.run(
                    target.goal,
                    context.turn_id,
                    context.deadline,
                    user_text=context.user_text,
                    earlier_text=context.earlier_text,
                )
            finally:
                watcher.cancel()
        return _to_tool_result(result)


async def _bring(
    target: Target, control: SystemControl | None, context: ToolContext
) -> str | None:
    if control is None or target.window is None:
        return None
    problem = await bring(target, control)
    box = context.services.get("computer_screen")
    chosen = box or context.settings.computer_use.screen  # seçim yoksa öndeki pencere izlenir
    if problem is None and target.asked and isinstance(box, list) and chosen:
        box[:] = [target.screen]
    context.audit.emit(
        "computer_window_focus", turn_id=context.turn_id, screen=target.screen,
        moved=target.move, status="error" if problem else "ok",
        **({"reason": target.problem or problem} if problem else {}),
    )
    return problem


def _screen_busy() -> ToolResult:
    return ToolResult(
        message=t(
            "Başka bir bilgisayar kullanımı oturumu (masaüstü ya da Telegram) "
            "ekranı kullanıyor; o bitince yeniden deneyin."
        )
    )


def _window_control(context: ToolContext) -> SystemControl | None:
    service = context.services.get("system_control")
    if service is None and "computer_backend" not in context.services:
        service = SystemControl(timeout=context.settings.system_control.timeout_seconds)
    return cast(SystemControl | None, service)  # None: sahte ekranlı ölçüm gerçek pencere görmez


_DRAG = re.compile(r"(?<!\w)sürükle(?!me|yici)", re.IGNORECASE)
_SLIDER = re.compile(r"(?<!\w)(?:çubu|kaydırıcı|slider|ses(?!s))", re.IGNORECASE)  # tıkla da olur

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
            data={
                "reason": "done", "steps": result.steps, "verified": verified,
                # Kanıt yazısı çevrilebilir; sesli yanıt bu işarete bakar.
                **({"video_idle": True} if VIDEO_IDLE in (result.evidence or "") else {}),
            },
            external=True,
            content_kind="screen",
        )
    return ToolResult(
        success=False,
        status="sent",
        message=t("{text} ({steps} adım).{detail}").format(
            text=t(_REASON_TEXT[result.reason]), steps=result.steps, detail=detail
        ),
        data={
            "reason": result.reason, "steps": result.steps,
            **({"question": result.summary} if result.reason == "ask_user" else {}),
        },
        external=True,
        content_kind="screen",
    )
