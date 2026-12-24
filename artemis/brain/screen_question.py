"""Yerel modele "bu iş pencerenin içinde mi yapılır?" sorusu (hafif kip).

`artemis-4b` `computer_use`'u kendiliğinden çok az seçiyor (2026-12-24: sunulan 36 koşunun 7'si).
`forced_screen_call` yalnız bilinen kalıplarda devreye girer; yeni bir söyleyişte model işi
yapmadan bitiriyorsa aynı modele tek evet/hayır sorusu sorulur. 257 cümlede 136/137 ekran işi
yakalandı, 12/120 yanlış; kalıplar 22/137 ve 0/120. Soru şemasız sorulur: `format` ile model
neredeyse her şeye "evet" diyor. Çağrı yine SafetyGate'ten geçer.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from typing import Any, Protocol

from artemis.brain.light_mode import (
    _CONSENT,
    _FOLD,
    _PREPARES_SCREEN,
    LightState,
    _new_call_id,
    _texts,
    _wants_destructive,
    names_only_screen_tool,
)
from artemis.brain.local_model_installer import is_local_ollama_url
from artemis.brain.models import Completion, Message, ToolCall
from artemis.brain.ollama_options import OLLAMA_CALL_OPTIONS
from artemis.brain.providers import OllamaProvider, Provider, ProviderError
from artemis.tools.base import ToolContext
from artemis.tools.open_targets import about_a_page

QUESTION_TIMEOUT = 5.0  # model az önce yanıt verdi, yüklüdür; iptal en çok bu kadar gecikir
QUESTION_PROMPT = """\
Kullanıcının isteğini sınıflandır. Soru: Bu iş, bir uygulamanın ya da web sayfasının İÇİNDE \
tıklama, yazma, kaydırma veya gezinme gerektiriyor mu?
evet: sekmeye geçme, düğmeye basma, sayfadaki videoyu/animeyi başlatma, sohbeti açıp mesaj yazma, \
formu doldurma, uygulamanın içinde bir şey seçme.
hayır: yalnız uygulama ya da site açma/kapatma, pencereyi küçültme/büyütme, ses, müzik \
duraklatma/sonraki şarkı, dosya taşıma/okuma/oluşturma, hatırlatma, takvim, not, web araştırması, \
kod işi, bilgi sorusu, sohbet; ya da kullanıcı yapma/gerekmiyor diyorsa.
Örnekler:
"sayfadaki kabul et düğmesine bas" -> evet
"bana bu akşam için bir film öner" -> hayır
"telegramda ali'ye geliyorum yaz" -> evet
"telegramı aç" -> hayır
"formdaki ad alanına Umut yaz" -> evet
"toplantıyı yarın 10'a hatırlat" -> hayır
"spotifyda çalma listemi aç" -> evet
"şarkıyı durdur" -> hayır"""

# Kesin engeller: model "evet" dese de kod başlatmaz. Fiilin olumsuzu Türkçede cümle sonundadır
# ("animeyi başlatma"); ortadaki "-ma" çoğunlukla addır ("yazma alanına tıkla").
# Kalıplar `_folded` metne bakar: küçük harf, Türkçe harfsiz.
_DECLINED = re.compile(
    r"(?<!\w)(?:sakin|bos ?ver\w*|vazgec\w*|iptal|gerek(?:mi|me|siz)\w*|gerek yok|lazim degil|"
    r"istemi\w*|istemem|neden|niye|nicin|nasil|nedir|neler|how|what|why|don.?t|do not|never|stop|"
    r"\w+[ae]yim mi|\w+[ae]lim mi|\w+[dt][iu]n(?:[iu]z)? m[iu]|"
    r"\w+m[ae](?:yin(?:iz)?)?"
    r"(?=\s*(?:$|[.,;!?]|(?:sakin|lutfen|artik|tamam|henuz|simdi|dedim|demistim|diyorum)(?!\w))))(?!\w)"
)
# Model evet/hayır ya da kişi soruyorsa kod onun yerine karar vermez. "Hangi oynatıcı?" engel
# değildir: model ekran işlerinin çoğunda gereksiz yere seçenek soruyor.
_ASKS_FIRST = re.compile(
    r"(?<!\w)(?:\w+[ae]yim mi|\w+[ae]lim mi|kim(?:e|i|den|in)?)(?!\w)|"
    r"^(?!.*(?<!\w)hangi).*(?<!\w)m[iu](?:s[iu]n(?:[iu]z)?|y[iu]m|y[iu]z)?(?!\w)[^.!?]*\?",
    re.DOTALL,
)
# "Ayşe'ye yaz: geç kalma": iki noktadan sonraki ilk cümle dikte edilen metindir, vazgeçme değil.
_DICTATED = re.compile(r"((?<!\w)(?:yaz|de|sor|gonder|at|birak)(?:ar misin)?\s*:)[^.!?\n]*")
# Uygulama sanılan site/dizi açılamayınca gelen gereksiz soru; kullanıcı işi zaten istemiştir.
_OFFERS_BROWSER = re.compile(
    r"(?<!\w)(?:web|tarayici|sekme|computer.?use|brave|chrome|edge|firefox)[^.!?]*"
    r"(?<!\w)(?:ac|ara|bak|yap)[aei]?y?[aei]yim mi(?!\w)"
)
_OPENERS = frozenset({"open_application", "open_url"})
_OPEN_WORDS = re.compile(
    r"(?:ac|baslat|calistir|git|gir|getir|goster|bak|ver|uygulama|program|site|misin)\w*|"
    r"lutfen|bana|sunu|bir|hemen|simdi|tamam|hadi|haydi|artemis|open|launch|start|please"
)


def _folded(text: str) -> str:
    return _texts(text)[0].translate(_FOLD)


class _Turn(Protocol):
    text: str
    route: dict[str, str]
    light: LightState | None
    record_steps: list[Any]

    @property
    def denied(self) -> set[str]: ...

    @property
    def state(self) -> Any: ...

    def remaining(self) -> float: ...


def _only_opened(text: str, calls: Sequence[ToolCall]) -> bool:
    """İstek yalnız "X'i aç" idi ve X açıldı: iş bitti, soru sorulmaz."""
    names = {
        n
        for c in calls
        if c.name in _OPENERS
        for v in c.arguments.values()
        for n in re.findall(r"\w{3,}", _folded(str(v)))
    }
    words = [w for w in re.findall(r"\w{3,}", _folded(text)) if not _OPEN_WORDS.fullmatch(w)]
    return bool(names) and all(
        any(w.startswith(n) or n.startswith(w) for n in names) for w in words
    )


def screen_question_due(turn: _Turn, request: str, answer: str) -> bool:
    """Soru sorulabilir mi: iş hâlâ açık, kullanıcı vazgeçmemiş ve başka bir araç yapmamış."""
    light = turn.light
    calls = [c for s in turn.record_steps for c in getattr(s, "tool_calls", ())]
    results = [s.result for s in turn.record_steps if hasattr(s, "result")]
    failed = bool(results) and not (results[-1].success or results[-1].status == "sent")
    return not (
        light is None
        or light.screen_forced
        or light.screen_asked
        or turn.denied
        # Pencere başlıkları turu lekeler ama ne soruya ne hedefe girer; ikisi de kullanıcının sözü.
        or light.external_start
        or light.ambiguous_target  # "şunu sil": hedef belli değil
        or _wants_destructive(f"{request} {turn.text}")
        or (light.retried_text and turn.state.history_external)
        or "code_agent" in light.groups  # kod ve depo işinin kendi ajanı var
        or any(c.name not in _PREPARES_SCREEN for c in calls)
        # "One Piece" uygulama sanılıp açılamadıysa ya da pencere numarası uydurulduysa iş sayfada
        # sürer; uygulama işinde ("photoshop'u aç") başarısızlık kullanıcıya söylenir.
        or (failed and not about_a_page(request))
        or (not light.retried_text and names_only_screen_tool(request))
        or _CONSENT.search(answer)
        or _ASKS_FIRST.search(
            _OFFERS_BROWSER.sub("", _folded(answer)) if failed else _folded(answer)
        )
        # "Tekrar deneme" önceki isteği hedef yapar; vazgeçme sözü bu turun metnindedir.
        or any(_DECLINED.search(_DICTATED.sub(r"\1", _folded(t))) for t in (request, turn.text))
        or _only_opened(request, calls)
    )


def _question_provider(
    provider: Provider, turn: _Turn, completion: Completion, context: ToolContext
) -> tuple[Provider, dict[str, Any]] | None:
    """Soruyu yanıtlayacak yerel model; bulut modelinde None (ek ücretli çağrı olurdu).

    Yerel Ollama `openai_compatible` uç noktası olarak da eklenebiliyor. O yol `think` ve
    `num_predict` taşımaz, yanıt boş döner (2026-12-24); soru doğrudan `/api/chat`'e gider."""
    settings = context.settings
    route: dict[str, Any] = {"model": turn.route["model"]} if turn.route else {}
    if completion.local_model:
        return provider, route
    model = settings.models.get(route.get("model") or settings.primary_model or "")
    endpoint = settings.endpoints.get(model.endpoint or "") if model is not None else None
    if (
        model is None
        or endpoint is None
        or completion.model != model.model  # yanıt yedek modelden geldi
        or not is_local_ollama_url(endpoint.base_url)
    ):
        return None
    origin = endpoint.base_url.split("/v1")[0].rstrip("/")
    return OllamaProvider(settings.model_copy(update={"ollama_base_url": origin}), model), {}


async def asked_screen_call(
    provider: Provider, turn: _Turn, completion: Completion, context: ToolContext
) -> list[ToolCall]:
    """Model işi yapmadan bitiriyorsa sorar; yanıt "evet" ise tek `computer_use` çağrısı döner."""
    light = turn.light
    if light is None or not context.settings.computer_use.enabled:
        return []
    asked = _question_provider(provider, turn, completion, context)
    if asked is None:
        return []
    request = (light.retried_text or turn.text).strip()[:500]
    if not request or not screen_question_due(turn, request, completion.content):
        return []
    messages = [
        Message(role="system", content=QUESTION_PROMPT),
        Message(role="user", content=f'İstek: "{request}"\nYalnız evet ya da hayır yaz.'),
    ]
    light.screen_asked = True
    # Düşünme kapatılmazsa dört token görünmeyen düşünceye gider ve yanıt boş döner.
    options = OLLAMA_CALL_OPTIONS.set({"num_predict": 4, "think": False})
    local, route = asked
    try:
        reply = await local.complete(
            messages, [], timeout=min(turn.remaining(), QUESTION_TIMEOUT), **route
        )
    except ProviderError:
        return []  # soru yardımcıdır: yanıt alınamazsa tur eskisi gibi biter
    finally:
        OLLAMA_CALL_OPTIONS.reset(options)
    yes = reply.content.strip().lower().startswith("evet")
    context.audit.emit("screen_question", turn_id=turn.state.turn_id, needs_screen=yes)
    if not yes:
        return []
    light.screen_forced = True
    if "screen_computer" not in light.groups:
        light.groups = [*light.groups, "screen_computer"]  # yarım kalırsa yanıta not düşülür
    if light.names is not None:
        light.names = light.names | {"computer_use"}  # daraltmada elenmiş olabilir
    return [ToolCall(id=_new_call_id(), name="computer_use", arguments={"goal": request})]
