"""ADR 0102: çizim isteğinin baştan sona yolu; `computer_use` onayından sonra çalışır.

Güçlü model resmi kendisi çizer (SVG). Hafif kipteki model çizemez; hazır emoji hattı kullanılır.
İnternetten resim arama yalnız `computer_use.draw_web_images` açıkken vardır. Çizgileri fareyle
kod çeker: küçük görsel model sürükleme noktası üretemiyor (2026-12-24 ölçümü).
"""

from __future__ import annotations

import asyncio
import threading
from collections.abc import Callable, Coroutine
from dataclasses import dataclass, field
from time import monotonic
from typing import Any, NamedTuple, cast
from uuid import uuid4

from artemis.brain.errors import ProviderError
from artemis.brain.light_mode import light_mode_on
from artemis.brain.models import Message, ToolCall
from artemis.brain.ollama_options import OLLAMA_CALL_OPTIONS
from artemis.brain.providers import Provider
from artemis.brain.router import ProviderRouter
from artemis.computer import draw_emoji, draw_images, draw_paint
from artemis.computer.draw_emoji import Stroke
from artemis.computer.draw_images import Sketch
from artemis.computer.draw_paint import PaintError
from artemis.computer.draw_request import DrawRequest, drawing_request, lower_tr
from artemis.computer.draw_svg import svg_strokes
from artemis.config.settings import Settings
from artemis.config.work_profile import is_local_only_profile
from artemis.i18n import t
from artemis.tools.base import ToolContext, ToolResult, run_blocking

_SERVICE = "computer_drawing"
_SVG_SECONDS = 90.0  # Haiku 4-23 sn sürdü; varsayılan sağlayıcı sınırı 15 sn
_SVG_TOKENS = 8000
_EMOJI_SECONDS = 30.0
_WEB_SECONDS = 40.0
_NO_ANSWER = "Model yanıt vermedi; çizim hazırlanamadı."
_GOOD_ENOUGH = 0.8  # çizgilerin bu kadarı ekranda görünüyorsa çizim tamamdır

_SVG_PROMPT = (
    'Draw "{subject}" (Turkish) as a clean black line drawing, the way a skilled illustrator '
    'would sketch it with a pen. Return ONLY one <svg viewBox="0 0 600 400"> using path, line, '
    'circle, ellipse, rect, polyline, polygon with fill="none" stroke="black" stroke-width="3". '
    "No text, no fill, at most 40 elements. Plan proportions carefully so that every part "
    "connects and the subject is recognizable."
)
_STOPPED = "Çizim durduruldu."
_ANOTHER_PROMPT = " Use a clearly different pose and composition than the most obvious one."
_EMOJI_PROMPT = (
    "Kullanıcı '{subject}' çizmemi istiyor. Bunu en iyi gösteren TEK bir emoji yaz, başka hiçbir "
    "şey yazma. Uygun emoji yoksa 'yok' yaz."
)


class _Drawing(NamedTuple):
    strokes: list[Stroke]
    source: str  # svg | emoji | web
    nearest: str = ""  # hazır çizim konunun tamamı değilse çizilen şeyin adı


@dataclass
class _Last:
    """Son çizim (yalnız RAM): "başka bir tane çiz" bunun üstünden yürür."""

    turn_id: str
    subject: str
    web: bool = False
    own: bool = False  # konu kullanıcının kendi sözcükleri; yalnız böylesi internete gider
    rest: list[Sketch] = field(default_factory=list)  # aynı konunun denenmemiş resimleri


def wanted_drawing(goal: str, context: ToolContext) -> DrawRequest | None:
    """Hedef ya da kullanıcının kendi cümlesi çizim isteğiyse konusu.

    Büyük model hedefi uzun uzun yazabilir ("kalemi seç, önce çatıyı…"); o durumda cümleye
    bakılır. Bu turda çizim yapıldıysa ikinci çağrı aynı resmi yeniden çizmesin."""
    request = drawing_request(goal)
    last = context.services.get(_SERVICE)
    if request is None and not (isinstance(last, _Last) and last.turn_id == context.turn_id):
        request = drawing_request(context.user_text)
    return request


async def draw_in_paint(
    request: DrawRequest, context: ToolContext, backend: Any,
    stop: threading.Event, on_step: Callable[[str], None],
) -> ToolResult:
    """Açık ekran oturumu içinde çizer; `ok` yalnız çizgiler ekranda görülünce döner."""
    deadline = min(
        context.deadline or float("inf"),
        monotonic() + context.settings.computer_use.max_minutes * 60,
    )

    def alive() -> bool:
        return not stop.is_set() and monotonic() < deadline

    watcher = asyncio.create_task(_relay_cancel(context.cancelled, stop))
    try:
        saved = context.services.get(_SERVICE)
        last = saved if isinstance(saved, _Last) else None
        subject = request.subject or (last.subject if last is not None else "")
        if not subject:
            raise PaintError("Önce ne çizeceğimi söyle.")
        on_step(t("Çizim hazırlanıyor: {subject}").format(subject=subject))
        drawing = await _unless_stopped(
            _sketch(request._replace(subject=subject), last, context, deadline), alive
        )
        if not backend.foreground_process()[0].lower().endswith(draw_paint.PAINT):
            opened = await _open_paint(context)
            if opened.status not in ("ok", "sent"):  # "sent": açıldı, pencere daha görülmedi
                return opened
        on_step(t("Çiziliyor: {subject}").format(subject=subject))
        ratio = await run_blocking(draw_paint.draw, backend, drawing.strokes, alive)
    except PaintError as error:
        late = monotonic() >= deadline
        return ToolResult(message=t("Süre doldu; çizim yarıda kaldı.") if late else t(str(error)))
    except OSError as error:
        context.audit.emit(
            "computer_drawing_error", turn_id=context.turn_id, error=str(error)[:200]
        )
        return ToolResult(message=t("Ekran ya da fare kullanılamadı; çizim tamamlanamadı."))
    finally:
        watcher.cancel()
    done = ratio >= _GOOD_ENOUGH
    context.audit.emit(
        "computer_drawing", turn_id=context.turn_id, source=drawing.source,
        strokes=len(drawing.strokes), seen=round(ratio, 2),
    )
    message = (
        t("Tam hazır çizimi yoktu; Paint'e en yakını çizildi: {subject}.")
        if done and drawing.nearest
        else t("Paint'e çizildi, çizgiler ekranda görüldü: {subject}.") if done
        else t("Paint'e çizildi ama çizgilerin bir kısmı ekranda görünmüyor: {subject}.")
    )
    return ToolResult(
        success=done, status="ok" if done else "sent",
        message=message.format(subject=drawing.nearest or subject),
        data={"reason": "done", "verified": done, "source": drawing.source,
              "strokes": len(drawing.strokes)},
    )


async def _unless_stopped(
    work: Coroutine[Any, Any, _Drawing], alive: Callable[[], bool]
) -> _Drawing:
    """Hazırlık uzun sürebilir (model 90 sn); Esc onu da keser, Paint sonradan açılmaz."""
    task = asyncio.ensure_future(work)
    try:
        while not (await asyncio.wait({task}, timeout=0.1))[0]:
            if not alive():
                raise PaintError(_STOPPED)
        if not alive():
            raise PaintError(_STOPPED)
        return task.result()
    finally:
        task.cancel()


async def _open_paint(context: ToolContext) -> ToolResult:
    """Paint izinli uygulama listesinden ve kapıdan geçerek açılır."""
    if context.gate_handle is None:
        return ToolResult(message=t("Paint yalnız güvenlik kapısı üzerinden açılır."))
    return await context.gate_handle.dispatch(
        ToolCall(id=str(uuid4()), name="open_application", arguments={"name": "Paint"})
    )


async def _sketch(
    request: DrawRequest, last: _Last | None, context: ToolContext, deadline: float
) -> _Drawing:
    """Çizim ya da kullanıcıya söylenecek nedenle PaintError."""
    settings, subject = context.settings, request.subject
    private = is_local_only_profile(settings.work_profile)
    allowed = settings.computer_use.draw_web_images and not private
    same = last if last is not None and last.subject == subject else None
    asked_web = request.web or bool(request.another and same is not None and same.web)
    said = lower_tr(f"{context.user_text} {context.earlier_text}")
    now = _Last(context.turn_id, subject, own=(same is not None and same.own) or all(
        word in said for word in subject.split()
    ))
    why = ""  # başarısız olan son yolun nedeni; hiçbir yol tutmazsa kullanıcı bunu duyar

    async def from_web() -> _Drawing | None:
        nonlocal why
        # Dışarı yalnız kullanıcının kendi sözcükleri çıkar: hedefi okunan bir sayfa yazmışsa
        # arama kutusu veri sızdırma yolu olurdu.
        if not now.own:
            why = "Aranacak adı senin cümlende bulamadım; internete bir şey göndermedim."
            return None
        found = same.rest if same is not None and same.web else None
        if found is None:
            try:
                async with asyncio.timeout(max(0.0, min(_WEB_SECONDS, deadline - monotonic()))):
                    found = await draw_images.find_sketches(subject)
            except TimeoutError:
                why = "Resim araması zamanında bitmedi."
            except draw_images.ImageSiteError as error:
                why = str(error)
            if why:
                context.audit.emit("computer_drawing_web_error", turn_id=context.turn_id, error=why)
        if not found:
            return None
        now.web, now.rest = True, found[1:]
        return _Drawing(found[0].strokes, "web")

    result: _Drawing | None = None
    if asked_web and not allowed:
        raise PaintError(
            "Gizli profilde internetten resim aranmaz." if private
            else "İnternetten resim arama kapalı. Ayarlar'da Bilgisayar Kullanımı bölümünden "
            "açabilirsin."
        )
    if asked_web:
        result = await from_web()
        if result is None:
            raise PaintError(why or "İnternette çizilebilecek bir resim bulamadım.")
    model = settings.models.get(settings.primary_model or "")
    usable = model is not None and (not private or model.provider == "ollama")
    light = light_mode_on(model, settings.endpoints)
    if result is None and usable and not light:
        prompt = _SVG_PROMPT.format(subject=subject)
        reply = await _ask(
            prompt + (_ANOTHER_PROMPT if request.another else ""), context, deadline, _SVG_SECONDS
        )
        strokes = svg_strokes(reply or "")
        result = _Drawing(strokes, "svg") if strokes else None
        if result is None:
            why = _NO_ANSWER if reply is None else "Modelin çizimi okunamadı; yeniden dene."
    if result is None:
        known = draw_emoji.emoji_name(subject)
        if request.another and same is not None:
            known = None  # emojinin tek hâli var, aynısı yeniden çizilmez
        if known is not None:
            result = _emoji(draw_emoji.emoji_for(known) or "",
                            known if len(known.split()) < len(subject.split()) else "")
        elif allowed:
            result = await from_web()
        if result is None and usable and light and not request.another:
            # ponytail: sözlükte olmayan ad için ana model sorulur; kipte görsel model yüklüyse
            # bir model değişimi sürer. Sık görülürse yüklü olan sorulur.
            reply = await _ask(
                _EMOJI_PROMPT.format(subject=subject), context, deadline, _EMOJI_SECONDS, tokens=8
            )
            picked = draw_emoji.picked_emoji(reply or "")
            result = _emoji(picked, f"{subject} {picked}") if picked else None
            if reply is None:
                why = _NO_ANSWER
    if result is None:
        raise PaintError(
            why or (
                "Bunun çizimini bulamadım." if allowed or private
                else "Bunun hazır çizimi yok. Ayarlar'da Bilgisayar Kullanımı bölümünden "
                "internetten resim aramayı açarsan deneyebilirim."
            )
        )
    context.services[_SERVICE] = now
    return result


def _emoji(char: str, nearest: str) -> _Drawing:
    strokes = draw_emoji.glyph_strokes(char)
    if not strokes:
        raise PaintError("Windows'un emoji yazı tipi okunamadı; hazır çizim yapılamadı.")
    return _Drawing(strokes, "emoji", nearest)


async def _ask(
    prompt: str, context: ToolContext, deadline: float, seconds: float, tokens: int = _SVG_TOKENS
) -> str | None:
    """Ana modele tek soru; yanıt alınamazsa None (çağıran sıradaki yola geçer)."""
    limit = min(seconds, deadline - monotonic())
    if limit <= 0:
        return None
    provider = context.services.get("computer_provider") or _router(context.settings, context)
    options = OLLAMA_CALL_OPTIONS.set({"num_predict": tokens, "think": False})
    try:
        reply = await cast(Provider, provider).complete(
            [Message(role="user", content=prompt)], [], timeout=limit
        )
    except ProviderError as error:
        context.audit.emit(
            "computer_drawing_model_error", turn_id=context.turn_id, error=type(error).__name__
        )
        return None
    finally:
        OLLAMA_CALL_OPTIONS.reset(options)
    return reply.content


def _router(settings: Settings, context: ToolContext) -> ProviderRouter:
    return ProviderRouter(
        settings.model_copy(update={
            "fallback_model": None,
            "provider_timeout_seconds": max(settings.provider_timeout_seconds, _SVG_SECONDS),
            "max_output_tokens": max(settings.max_output_tokens, _SVG_TOKENS),
        }),
        context.audit,
        allow_image_fallback=False,
    )


async def _relay_cancel(cancelled: asyncio.Event, stop: threading.Event) -> None:
    await cancelled.wait()
    stop.set()
