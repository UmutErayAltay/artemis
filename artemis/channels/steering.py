"""Bilgisayar kipi: ekran Artemis'teyken her söz doğrudan görsel modele giden bir adımdır.

"One Piece sekmesini aç" → "animeyi başlat" → "tam ekrana al". Metin modeli araya girmez: hedefi
yeniden yazıyor, isteği soruya çeviriyor ve tur başına 10+ sn ekliyordu (2026-12-24). Komut
`computer_use` çağrısı olarak yine SafetyGate'ten geçer; onay ve engel kuralları değişmez.
Kip yalnız masaüstünde vardır, kullanıcı açar, komut gelmezse kendiliğinden kapanır.
"""

from __future__ import annotations

import asyncio
import re
from collections.abc import Callable
from datetime import UTC, datetime
from time import monotonic
from typing import TYPE_CHECKING, Any, Literal, NamedTuple
from uuid import uuid4

from artemis.brain.agent_loop import (
    RunResult,
    _OuterTaskCancelled,
    _TurnCancelled,
    _wait_for_turn,
)
from artemis.brain.conversation import ToolExchange, TurnRecord
from artemis.brain.models import Message, ToolCall
from artemis.brain.ollama_options import unload_local_models
from artemis.brain.strict_rules import grants_contact, grants_destructive
from artemis.computer.draw_request import drawing_request
from artemis.computer.planner import SessionMemory, StepRecord
from artemis.computer.session_verify import VIDEO_IDLE
from artemis.computer.work_window import fold as _fold
from artemis.computer.work_window import front_screen, is_placement, read_place
from artemis.config.work_profile import effective_settings_for_profile
from artemis.i18n import t
from artemis.safety.gate import TurnState
from artemis.tools.app_resolver import UNINSTALL_WORDS
from artemis.tools.base import ToolContext, ToolResult, run_blocking
from artemis.tools.open_targets import about_a_page, site_asked
from artemis.tools.plugins.desktop import application_match

if TYPE_CHECKING:
    from artemis.brain.agent_loop import AgentLoop

IDLE_SECONDS = 300.0
MAX_COMMAND_WORDS = 15  # daha uzun söz emir sayılmaz: süren işi kesmez

Kind = Literal["on", "off", "stop", "act", "screen"]

_ASK = r"(?:sana|sene|[iu]n(?:[iu]z)?|[iu]ver(?:sene)?|[aeiu]?r m[iu]s[iu]n(?:[iu]z)?|alim|elim)?"
_ON = re.compile(
    r"^\W*(?:(?:artemis|tamam|hadi|simdi|lutfen)\W+)*(?:"
    rf"(?:bilgisayar|ekran)(?:i|in)?\s+kontrol(?:u|unu)?\s+(?:et|ed|al|ele al|devral){_ASK}|"
    rf"kontrol(?:u|unu)\s+(?:al|ele al|devral){_ASK}|"
    r"(?:bilgisayar|ekran|kontrol|yonlendirme)\s+(?:kontrol[u]?\s+)?(?:kip|mod)(?:i|u|ini|unu|ine|una)?"
    rf"\s+(?:ac|gec|baslat){_ASK})(?!\w)\W*(?:(?:ve|sonra|ardindan)\s+)*"
)
_OFF = re.compile(
    r"(?:(?:artemis|tamam|hadi|simdi|artik)\W+)*(?:"
    rf"(?:bilgisayar(?:i|in)?\s+|ekran(?:i|in)?\s+)?(?:kontrol(?:u|unu)?\s+)?birak{_ASK}|bitti|"
    r"(?:bilgisayar|ekran|kontrol|yonlendirme)\s+(?:kontrol[u]?\s+)?(?:kip|mod)(?:i|u|ini|unu|inden|undan)?"
    rf"\s+(?:kapat|cik|bitir){_ASK})(?:\W+(?:artemis|tesekkurler|sagol))*"
)
_STOP = re.compile(
    r"(?:(?:artemis|tamam|hayir)\W+)*(?:dur(?:sana|sene|un|ur musun)?|bekle(?:sene|r misin)?|"
    r"iptal|vazgec(?:tim)?|yapma|stop)"
    r"(?:\W+(?:dur|durdur|iptal|et|vazgec|lutfen|artik|biraz|simdi|hemen|artemis))*"
)
# İş istemeyen söz ve Whisper'ın sessizlikte uydurdukları (2026-12-26 ölçümü). Sözcük sözcük
# bakılır: tek desende uzayan "aaaa" üstel geri izlemeyle ses döngüsünü donduruyordu.
_EMPTY = frozenset({
    "tamam", "tamamdir", "su", "an", "suan", "simdilik", "artemis", "tesekkur", "tesekkurler",
    "ederim", "sagol", "sag", "ol", "eyvallah", "thank", "thanks", "you", "very", "much", "for",
    "watching", "bye", "altyazi", "m", "k", "mk", "izlediginiz", "icin",
})
_HUM = re.compile(r"h*m+|h+i*|e+h*|a+h*")
_ADDRESS = re.compile(r"(?:https?://)?www\.\S+")

_LEADS = r"(?:(?:artemis|tamam|hadi|simdi|artik|bundan sonra|hep|sadece|yalniz)\W+)*"
# "2. ekranda çalış", "sağdaki ekrana geç": sonraki komutların ekranı (ADR 0103).
_STAY = re.compile(
    rf"{_LEADS}(?:(?:[123]|ilk|birinci|ikinci|ucuncu)(?:\W+|\s+numarali\s+)|"
    r"(?:sag|sol|diger|obur|oteki)(?:daki)?\s+)(?:ekran|monitor)"
    rf"(?:[dt][ae]\s+(?:calis|devam et|devam ed|kal|is yap|islerini yap|islerini hallet)|"
    rf"[ae]\s+gec){_ASK}"
)
_ANY_SCREEN = re.compile(
    rf"{_LEADS}(?:ekran secimini\s+(?:kaldir|iptal et|iptal ed|sifirla)|"
    r"(?:her|iki|butun|tum)\s+(?:ekran|monitor)(?:lar|ler)?[dt][ae]\s+calis|"
    rf"ondeki pencerede\s+calis){_ASK}"
)
# Süren işi kesmez, bitince başlar: "Bir de tam ekrana al".
_ALSO = re.compile(
    r"\W*(?:artemis\W+)?"
    r"(?:bir? de|(?:(?:on|bun)dan\s+|daha\s+)?sonra|ardindan|bitince|ayrica)(?!\w)"
)

# Emir Türkçe harflerle ve cümlecik sonunda aranır: "bu kış çok soğuk", "bir ara konuşuruz" ve
# "kapıyı aç dedi" komut değildir.
_VERBS = (
    "aç|başlat|oynat|izle|izlet|durdur|duraklat|sürdür|kapat|tıkla|bas|gir|geç|geçir|git|gid|getir|"
    "dön|döndür|bul|ara|arat|yaz|seç|kaydır|in|çık|sar|al|büyüt|küçült|indir|yükselt|artır|azalt|"
    "kıs|yenile|kaydet|gönder|işaretle|doldur|sürükle|kopyala|yapıştır|göster|gizle|atla|çal|"
    "değiştir|sil|çiz|çizdir|devam (?:et|ed)"
)
_FORMS = (
    r"(?:sana|sene|y?[ıiuü]n(?:[ıiuü]z)?|y?[ıiuü]ver(?:sene)?|y?[ae]l[ıi]m|"
    r"(?:[aeıiuü]?r|y?[ae]bilir) m[ıiuü]s[ıiuü]n(?:[ıiuü]z)?)?"
)
_COMMAND = re.compile(
    rf"(?<!\w)(?:(?:{_VERBS}){_FORMS}|tam ekran|(?:biraz |daha )*(?:geri|ileri|aşağı|yukarı)|"
    r"(?:sonraki|önceki) (?:bölüm|video|sayfa|sekme|şarkı|parça)\w*)"
    r"(?:\s+(?:lütfen|artık|şimdi|hadi|tamam|artemis))*\s*(?=$|[.,;:!?…])"
)
_NEGATED = re.compile(
    r"(?<!\w)(?:ac|baslat|oynat|izle|kapat|tikla|bas|gir|gec|git|yaz|sec|kaydir|al|gonder|sil|indir|"
    r"kaydet|degistir|ciz)m[ae](?:yin(?:iz)?|sana|sene)?(?=\W*$)"
)
# Güvenlik kuralları izni kullanıcının sözünden okur; hoparlördeki ses bu izni veremez.
# `grants_…` o kuralların kendisidir, bu liste onların bakmadığı ödeme/onay düğmelerini ekler.
_RISKY = re.compile(
    r"(?<!\w)(?:gonder|paylas|yayinla|satin al|siparis|ode(?!v)|oduyor|havale|transfer|"
    r"yoll[au]|mesaj|yorum|sil(?!eg)|kaldir|confirm|accept|submit|send|delete|buy|"
    r"pay(?!las)|bosalt|bicimlendir|onayla|onayli|kabul e[td]|abone ol|hesa[pb](?! makine)|"
    r"temizle|sifirla)"
)
# "Arama kutusuna One Piece yaz", "YouTube'da ara": yazı kişiye değil aramaya gider.
_SPAN = r"(?:(?!görüntülü|sesli|tıkla|(?<!\w)bas|['’]y?[ea](?!\w))[^.,;:!?…])*?(?<!\w)"
_SEARCH = re.compile(
    rf"(?<!\w)(?:arama (?:kutu|çubu|yer){_SPAN}yaz|"
    rf"(?:google|youtube|[iİ]nternet|sitede|sayfada){_SPAN}ara)(?!\w)",
    re.IGNORECASE,
)
_QUESTION = re.compile(
    r"\?\s*$|(?<!\w)(?:nedir|neden|niye|nicin|nasil|kac|kim|ne zaman|hava|hatirlat\w*)(?!\w)"
)

_EDGES = " \t.,;:!?…-"


def _commands(text: str) -> bool:
    lowered = text.replace("İ", "i").replace("I", "ı").lower()
    return _COMMAND.search(" ".join(lowered.split())) is not None


def is_noise(text: str) -> bool:
    """İş istemeyen ya da Latin harfi içermeyen söz (Japonca dizi sesi); sessizce atlanır."""
    bare = _fold(text).strip(_EDGES)
    words = re.findall(r"\w+", bare)
    return (
        not re.search(r"[a-z0-9]", bare) or _ADDRESS.fullmatch(bare) is not None
        or all(word in _EMPTY or _HUM.fullmatch(word) for word in words)
    )


def needs_wake(text: str) -> bool:
    """Silme, mesaj, ödeme gibi iş: hoparlördeki ses isteyemesin diye "Artemis" denmelidir."""
    return bool(
        _RISKY.search(_fold(text)) or grants_destructive(text)
        or grants_contact(_SEARCH.sub(" ", text))
    )


def is_command(text: str) -> bool:
    """Kısa ve emir biçiminde mi; öyleyse süren işin yerine geçer."""
    folded = _fold(text)
    if len(re.findall(r"\w+", folded)) > MAX_COMMAND_WORDS:
        return False
    command = read_command(text, True)
    if command is not None and command[0] in ("off", "stop", "screen"):
        return True
    return (_commands(text) or is_placement(text)) and not needs_wake(text)


def adds_to_running(text: str) -> bool:
    return _ALSO.match(_fold(text)) is not None


def read_command(text: str, active: bool) -> tuple[Kind, str] | None:
    """(tür, yapılacak iş); kipi ilgilendirmeyen söz None döner ve metin modeline gider."""
    folded = _fold(text)
    found = _ON.match(folded) if len(folded) == len(text) else None
    if found is not None:
        rest = text[found.end():].strip()
        # "Ekranı kontrol et, ne yazıyor?" bakma isteğidir, kipi açmaz.
        return None if _QUESTION.search(_fold(rest)) and not _commands(rest) else ("on", rest)
    if not active:
        return None
    bare = folded.strip(_EDGES)
    if _OFF.fullmatch(bare):
        return "off", ""
    if _STOP.fullmatch(bare) or _NEGATED.search(folded):
        return "stop", ""
    if _STAY.fullmatch(bare) or _ANY_SCREEN.fullmatch(bare):
        return "screen", text.strip()
    if _QUESTION.search(folded) and not _commands(text):
        return None
    return ("act", text.strip()) if bare else None


class Opening(NamedTuple):
    said: str
    name: str | None  # None: izinli uygulamalarda yok
    rest: str = ""


_OPEN = re.compile(
    rf"^\W*(?:(?:artemis|tamam|hadi|şimdi|bana|lütfen)\W+)*(?P<name>\w[\w+.-]*(?:\s+[\w+.-]+){{0,3}}?)"
    rf"(?P<case>\s*['’]\s*[yn]?[ıiuü]|\s+[ıiuü])?(?P<kind>\s+(?:uygulama|program)\w*)?"
    rf"\s+aç(?:ıp|{_FORMS})(?:\W+(?:lütfen|artık|şimdi|hadi))*"
    r"(?:\W+(?:(?:ve|sonra|ardından)\W+)*(?P<rest>\w.*))?\W*$"
)
# Açık sayfadaki düğme de olabilir; "uygulaması" denmedikçe ekranda aranır.
_IN_PAGE = frozenset({"ayarlar", "ayarlari", "takvim", "takvimi", "mesajlar", "mesajlari", "ses"})
_PAINT = re.compile(r"(?:resim )?(?:[ck][ie]zme|cizim)|resim yapma")  # "resim kezme" duyulmuştu


def read_opening(goal: str, context: ToolContext) -> Opening | None:
    """"Pint uygulamasını aç", "Brave'i aç, sonra ...": izinli uygulama ekranda aranmaz.

    Görsel model kapalı uygulama için engelli Başlat menüsünü deniyordu (2026-12-26)."""
    text = " ".join(goal.split())
    found = _OPEN.match(text.replace("İ", "i").replace("I", "ı").lower())
    if found is None or site_asked(goal) or drawing_request(goal):
        return None
    said, kind = text[slice(*found.span("name"))], bool(found["kind"])
    rest = text[slice(*found.span("rest"))] if found["rest"] else ""
    if not kind and _fold(said) in _IN_PAGE:
        return None
    bare = re.sub(r"(?<=\w{3})[yn]?[ıiuü]$", "", said)
    sure = kind or found["case"] is not None
    for fuzzy in (False, True) if sure and not about_a_page(said) else (False,):
        for name in dict.fromkeys((said, bare)):
            match = application_match(context, name, fuzzy=fuzzy)
            if match.name is None:
                continue
            if match.kind == "fuzzy":
                if any(word in (match.executable or "").casefold() for word in UNINSTALL_WORDS):
                    return None
                context.audit.emit(
                    "app_resolution", turn_id=context.turn_id, application=match.name, kind="fuzzy"
                )
            return Opening(said, match.name, rest)
    if not kind or about_a_page(said) or _WHICH_APP.search(_fold(said)):
        return None
    paint = _PAINT.fullmatch(_fold(said)) is not None
    return Opening(said, application_match(context, "Paint", fuzzy=False).name if paint else None,
                   rest)


# "Şu uygulamayı aç", "ikinci uygulamayı aç" ekranda görüneni anlatır.
_WHICH_APP = re.compile(
    r"(?<!\w)(?:bu|su|o|son|ilk|diger|obur|birinci|ikinci|ucuncu|yeni|\d+)(?!\w)"
)


class Steering:
    """Kipin durumu ve komut turu. Yalnız işçi döngüsünde kullanılır (kilitsiz)."""

    def __init__(
        self, loop: AgentLoop, on_change: Callable[[bool], object], *, idle: float = IDLE_SECONDS
    ) -> None:
        self._loop = loop
        self._on_change = on_change
        self._idle = idle
        self._timer: asyncio.TimerHandle | None = None
        # Yalnız biten komut; durdurulan iş sonraki komuta not ya da izin olarak taşınmaz.
        self._previous = ""
        self._interrupted = False
        self._unload: asyncio.Future[None] | None = None  # çöp toplayıcı görevi yarıda bırakmasın
        self.active = False
        self.running = False  # ekran adımı başladı ya da başlamak üzere

    def set_active(self, on: bool) -> None:
        self.pause()
        if on:
            self._wait_for_next()
        if on == self.active:
            return
        self.active, self._previous = on, ""
        self._loop.context.audit.emit("steering", active=on)
        self._on_change(on)

    def pause(self) -> None:
        """Tur sürerken boşta kalma süresi işlemez."""
        if self._timer is not None:
            self._timer.cancel()
            self._timer = None

    def resume(self) -> None:
        if self.active:
            self._wait_for_next()

    def _wait_for_next(self) -> None:
        self.pause()
        self._timer = asyncio.get_running_loop().call_later(self._idle, self._expire)

    def _expire(self) -> None:
        self.set_active(False)
        self._unload = asyncio.ensure_future(unload_local_models(self._loop.context.settings))

    async def handle(self, text: str, *, history_external: bool) -> RunResult | None:
        """Söz kipi ilgilendiriyorsa turu burada bitirir; değilse None (olağan tur)."""
        command = read_command(text, self.active)
        settings = effective_settings_for_profile(self._loop.context.settings)
        if command is None or not settings.computer_use.enabled:
            return None
        kind, goal = command
        if self._interrupted and _fold(goal).strip(_EDGES) == "durdur":
            kind, goal = "stop", ""  # süren adımı kesti; yeni bir iş istemedi
        self._interrupted = False
        state = TurnState(
            deadline=monotonic() + settings.max_seconds, history_external=history_external
        )
        started, audit = monotonic(), self._loop.context.audit
        audit.emit("turn_start", turn_id=state.turn_id, input=text, channel="steering")
        self.set_active(kind != "off")
        reason, record = "completed", None
        if kind == "screen":
            answer, goal = await self._choose_screen(goal), ""
        elif goal:
            self.pause()
            self.running = True
            try:
                reason, answer, record = await self._act(goal, state)
            except asyncio.CancelledError as error:
                self._interrupted = True
                pending = isinstance(error, _OuterTaskCancelled) and error.cleanup_pending
                audit.emit("turn_cancelled", turn_id=state.turn_id, cleanup_pending=pending)
                stopped = RunResult(
                    text=t("Durdum."), stop_reason="cancelled", turn_id=state.turn_id,
                    tool_calls=1, elapsed_seconds=monotonic() - started,
                )
                audit.emit("turn_end", **stopped.model_dump(mode="json"))
                raise
            finally:
                self.running = False
        elif kind == "on":
            answer = t("Bilgisayar bende. Ne yapayım?")
        elif kind == "off":
            answer = t("Bilgisayarı bıraktım.")
        else:
            answer = t("Durdum.")
        result = RunResult(
            text=answer, stop_reason=reason, turn_id=state.turn_id, tool_calls=int(bool(goal)),
            elapsed_seconds=monotonic() - started, record=record,
        )
        audit.emit("turn_end", **result.model_dump(mode="json"))
        return result

    def _backend(self) -> Any:
        backend = self._loop.context.services.get("computer_backend")
        if backend is None:
            from artemis.computer import windows  # yalnız Windows'ta işe yarar; geç yüklenir

            backend = windows
        return backend

    async def _screens(self) -> int:
        try:
            return len(await run_blocking(self._backend().monitors))
        except (AttributeError, OSError, RuntimeError):
            return 0

    async def _choose_screen(self, text: str) -> str:
        """Seçimi arayüz uygular ve kaydeder (pet menüsüyle aynı yol)."""
        backend = self._backend()
        notify = self._loop.context.services.get("desktop_state")
        index = 0
        if _ANY_SCREEN.fullmatch(_fold(text).strip(_EDGES)) is None:
            now = self._loop.context.settings.computer_use.screen
            try:
                monitors = await run_blocking(backend.monitors)
                if not now:  # "diğer" ekran, öndeki pencerenin bulunmadığı ekrandır
                    now = front_screen(await run_blocking(backend.visible_windows), monitors)
                place = read_place(text, monitors, now)
            except (AttributeError, OSError, RuntimeError):
                place = None
            if place is None or place.index < 1:
                return t("Öyle bir ekran bulamadım.")
            index = place.index
        if notify is None:
            return t("Ekran seçimini uygulayamadım.")
        notify("computer_screen", str(index))
        if not index:
            return t("Tamam, öndeki pencerede çalışıyorum.")
        return t("Tamam, artık {n}. ekranda çalışıyorum.").format(n=index)

    async def _act(self, goal: str, state: TurnState) -> tuple[str, str, TurnRecord | None]:
        """Önce söylenen uygulama açılır, kalan iş ekranda yapılır."""
        if self._loop.cleanup_pending:
            return "cleanup_pending", t("Önceki adım hâlâ duruyor; birazdan yeniden söyle."), None
        context = self._loop.context
        opening = read_opening(goal, context)
        if opening is None:
            return await self._call("computer_use", {"goal": goal[:500]}, goal, state)
        if opening.name is None:  # açıksa öne gelir, değilse bulunamadığı söylenir
            done = await self._call(
                "computer_use", {"goal": f"{opening.said}'i öne getir"}, goal, state
            )
        else:
            done = await self._call("open_application", {"name": opening.name}, goal, state)
        if self._previous != goal:  # açılmadı
            return done
        screen = context.settings.computer_use.screen
        if opening.name and screen and await self._screens() >= max(screen, 2):
            # Yeni pencere çalışılan ekranda açılmayabilir.
            place = f"{opening.name}'i {screen}. ekrana al"
            moved = await self._call("computer_use", {"goal": place}, goal, state)
            if opening.rest and self._previous != goal:
                return moved  # kalan iş o ekrandaki başka pencerede yapılırdı
        self._previous = goal
        if opening.rest:
            self._previous = f"{opening.name or opening.said}'i aç"  # kalan iş bitmiş görünmesin
            return await self._call("computer_use", {"goal": opening.rest[:500]}, goal, state)
        return done

    async def _call(
        self, tool: str, arguments: dict[str, Any], goal: str, state: TurnState
    ) -> tuple[str, str, TurnRecord | None]:
        """Tek araç çağrısı: (bitiş nedeni, yanıt, geçmiş kaydı)."""
        loop, context = self._loop, self._loop.context
        previous, self._previous = self._previous, ""
        memory = SessionMemory()
        if previous:
            memory.add(StepRecord(note=f'Önceki komut (bitti): "{previous}"'))
        context.services["computer_memory"] = {"turn_id": state.turn_id, "memory": memory}
        context.user_text, context.earlier_text = goal, ""
        call = ToolCall(id=str(uuid4()), name=tool, arguments=arguments)
        created_at = datetime.now(UTC).isoformat(timespec="seconds")
        try:
            result: ToolResult = await _wait_for_turn(
                loop.gate.dispatch(call, context, state, loop.approve),
                context.cancelled,
                (state.deadline or 0.0) - monotonic(),
                loop._pending_cleanup,
            )
        except _TurnCancelled:
            return "cancelled", t("Durdum."), None
        except TimeoutError:
            return "timeout", t("Süre doldu; adım yarıda kaldı."), None
        if result.success:
            self._previous = goal
            answer = t("Tamam.")
        elif VIDEO_IDLE in result.message:
            answer = t("Denedim ama video oynamıyor.")
        elif result.data.get("reason") == "done":
            answer = t("Denedim ama olduğunu ekranda doğrulayamadım.")
        else:
            answer = result.message
        private = loop._result_private(result)
        record = TurnRecord(
            created_at=created_at, turn_id=state.turn_id, user_text=goal,
            steps=(
                Message(role="assistant", content="", tool_calls=[call], private=private),
                ToolExchange(call_id=call.id, result=result, private=private),
            ),
            answer=answer, tainted=state.tainted,
            # Sabit cümle ekran metni taşımaz; bulut sesine kapatılmasın.
            answer_private=private and answer == result.message,
        )
        return "completed", answer, record
