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
from artemis.brain.ollama_options import load_local_model, unload_local_models
from artemis.brain.strict_rules import grants_contact, grants_destructive
from artemis.channels.corrections import Corrections
from artemis.computer.draw_request import drawing_request
from artemis.computer.planner import SessionMemory, StepRecord
from artemis.computer.work_window import fold as _fold
from artemis.computer.work_window import front_screen, read_place
from artemis.config.work_profile import effective_settings_for_profile
from artemis.i18n import current_language, t
from artemis.memory.protect import protector_for
from artemis.safety.gate import TurnState
from artemis.tools.app_resolver import UNINSTALL_WORDS
from artemis.tools.base import ToolContext, ToolResult, run_blocking
from artemis.tools.open_targets import about_a_page, site_asked
from artemis.tools.plugins.desktop import application_match

if TYPE_CHECKING:
    from artemis.brain.agent_loop import AgentLoop

IDLE_SECONDS = 300.0

Kind = Literal["on", "off", "stop", "act", "screen"]

_ASK = (
    r"(?:sana|sene|[iu]n(?:[iu]z)?|[iu]ver(?:sene)?|[aeiu]?r m[iu]s[iu]n(?:[iu]z)?|"
    r"y?alim|y?elim)?"
)
# Tanıyıcı "kontrol"ü "Control", "Ctrl" diye yazıyor (2026-12-26: 11 denemenin 7'si).
_CTL = r"(?:[kc]ontrol|ctrl)['’]?"
_ON = re.compile(
    r"^\W*(?:(?:artemis|tamam|hadi|simdi|lutfen|ok|okay|please|now)\W+)*(?:"
    rf"(?:you have (?:the )?control|{_CTL}(?:u|unu)?\s+(?:artik\s+)?sen\s?der?(?:\s+{_CTL})?|"
    rf"{_CTL}(?:u|unu)?\s+sana\s+ver(?:iyorum|dim)|"
    r"(?:you )?take (?:over|control)(?: of (?:the|my) (?:computer|screen))?|"
    r"control (?:the|my) (?:computer|screen)|computer mode on|turn (?:the )?computer mode on|"
    r"(?:turn on|switch on|start|open|enable|enter|activate) (?:the )?computer mode)"
    # "Kontrol sende değil", "take control of the situation" kipi açmaz.
    r"(?=\W*$|\s*[,.;:!]|\s+(?:ve|sonra|ardindan|and|then)(?!\w))|"
    rf"(?:bilgisayar|ekran)(?:i|in)?\s+{_CTL}(?:u|unu)?\s+(?:et|ed|al|ele al|devral){_ASK}|"
    rf"{_CTL}(?:u|unu)\s+(?:al|ele al|devral){_ASK}|"
    rf"(?:bilgisayar|ekran|{_CTL}|yonlendirme)\s+(?:{_CTL}u?\s+)?"
    r"(?:kip|mod)(?:i|u|ini|unu|ine|una)?"
    rf"\s+(?:ac|gec|baslat){_ASK})(?!\w)\W*(?:(?:ve|sonra|ardindan|and|then)\s+)*"
)
_OFF = re.compile(
    r"(?:(?:artemis|tamam|hadi|simdi|artik|ok|okay|now)\W+)*(?:"
    r"i have (?:the )?control|(?:i.?m|we.?re|i am|we are) done|"
    r"(?:give me|release|let go of|give back) (?:the )?(?:control|computer)|"
    r"(?:turn off|switch off|stop|close|exit|leave|disable|deactivate) (?:the )?computer mode|"
    r"(?:turn |switch )?(?:the )?computer mode off|"
    rf"(?:bilgisayar(?:i|in)?\s+|ekran(?:i|in)?\s+)?(?:{_CTL}(?:u|unu)?\s+)?birak{_ASK}|bitti|"
    rf"(?:{_CTL}(?:u|unu)?\s+(?:bana|buna)\s+ver{_ASK}\W+)?"
    rf"{_CTL}(?:u|unu)?\s+(?:artik\s+)?ben\s?de(?:\W+{_CTL})?|"
    rf"{_CTL}(?:u|unu)?\s+(?:bana|buna)\s+ver{_ASK}|"
    rf"(?:bilgisayar|ekran|{_CTL}|yonlendirme)\s+(?:{_CTL}u?\s+)?"
    r"(?:kip|mod)(?:i|u|ini|unu|inden|undan)?"
    rf"\s+(?:kapat|cik|bitir){_ASK})(?:\W+(?:artemis|tesekkurler|sagol))*"
)
_STOP = re.compile(
    r"(?:(?:artemis|tamam|hayir)\W+)*(?:dur(?:sana|sene|un|ur musun)?|bekle(?:sene|r misin)?|"
    r"(?:(?:bu\s+)?(?:isi|islemi|gorevi|komutu|hepsini)\s+)?iptal|(?:isi|islemi|gorevi)\s+durdur|"
    r"vazgec(?:tim)?|yapma|stop|cancel)"
    r"(?:\W+(?:dur|durdur|iptal|et|vazgec|lutfen|artik|biraz|simdi|hemen|artemis))*"
)
_STOP_EN = re.compile(
    r"(?:(?:artemis|no|ok|okay|please)\W+)*"
    r"(?:stop|cancel|abort|forget (?:it|that|about it)|never ?mind|wait|hold on)"
    r"(?:\W+(?:it|that|now|please|stop|artemis|a (?:second|moment|minute)))*"
)
# İş istemeyen söz ve Whisper'ın sessizlikte uydurdukları (2026-12-26 ölçümü). Sözcük sözcük
# bakılır: tek desende uzayan "aaaa" üstel geri izlemeyle ses döngüsünü donduruyordu.
_EMPTY = frozenset({
    "tamam", "tamamdir", "su", "an", "suan", "simdilik", "artemis", "tesekkur", "tesekkurler",
    "ederim", "sagol", "sag", "ol", "eyvallah", "thank", "thanks", "you", "very", "much", "for",
    "watching", "bye", "altyazi", "m", "k", "mk", "izlediginiz", "icin",
    "evet", "hayir", "simdi", "peki", "yani", "iste", "hadi", "olur", "aynen",
    "yes", "yeah", "yep", "no", "ok", "okay", "sure", "right", "so", "well", "now",
    "um", "uh", "uhm",
})
# Sorulan soruya yanıt.
_YES = re.compile(
    r"(?:(?:evet|aynen|olur|tamam|tabii?|elbette|he|artemis|lutfen|yap(?:sana|abilirsin)?|onayliyorum|"
    r"istiyorum|yes|yeah|yep|sure|ok|okay|please|do it|go ahead|of course|correct)(?:\W+|$))+"
)
_YES_THEN = re.compile(r"(?:evet|aynen|olur|yes|yeah|yep|sure)(?!\w)")
_NO = re.compile(
    r"(?:(?:hayir|yok|olmaz|istemiyorum|istemem|gerek yok|bosver|kalsin|artemis|tesekkurler|"
    r"no|nope|don.?t(?: do it)?|not now|not yet|forget (?:it|that|about it)|"
    r"thanks|thank you)(?:\W+|$))+"
)
_HUM = re.compile(r"h*m+|h+i*|e+h*|a+h*")
_ADDRESS = re.compile(r"(?:https?://)?www\.\S+")

_LEADS = (
    r"(?:(?:artemis|tamam|hadi|simdi|artik|bundan sonra|hep|sadece|yalniz|"
    r"ok|okay|now|please)\W+)*"
)
# "2. ekranda çalış", "ikinci ekranı al", "sağdaki ekrana geç": sonraki işlerin ekranı (ADR 0103).
_STAY = re.compile(
    rf"{_LEADS}(?:(?:[123]|ilk|birinci|ikinci|ucuncu)(?:\W+|\s+numarali\s+)|"
    r"(?:sag|sol|diger|obur|oteki)(?:daki)?\s+)(?:ekran|monitor)"
    rf"(?:[dt][ae]\s+(?:calismaya\s+(?:basla|gec|devam et|devam ed)|calis|devam et|devam ed|kal|"
    rf"is yap|islerini yap|islerini hallet)|[ae]\s+gec|i\s+al){_ASK}(?!\w)|"
    rf"{_LEADS}(?:work|stay|continue|start working|switch|go|use)\s+(?:(?:on|to)\s+)?(?:the\s+)?"
    r"(?:(?:first|second|third|1st|2nd|3rd|left|right|other)\s+(?:screen|monitor)|"
    r"(?:screen|monitor)\s+(?:[123]|one|two|three))(?!\w)|"
    # Fiilsiz İngilizce ekran sözü yalnız tek başınaysa seçimdir.
    rf"{_LEADS}(?:the\s+)?(?:second|third|2nd|3rd|other)\s+(?:screen|monitor)(?=\W*$)"
)
_EN_NUMBER = re.compile(r"(?:screen|monitor)\s+([123]|one|two|three)(?!\w)")
_EN_ORDER = {"1": "first", "one": "first", "2": "second", "two": "second"}
# Seçimden sonra söylenen iş: "2. ekranda çalış, ardından videoyu başlat".
_THEN = re.compile(r"(?:\W+(?:ve|sonra|ardindan|and|then))+\W+|\s*[,.;]\s*")
_ANY_SCREEN = re.compile(
    rf"{_LEADS}(?:ekran secimini\s+(?:kaldir|iptal et|iptal ed|sifirla)|"
    r"(?:her|iki|butun|tum)\s+(?:ekran|monitor)(?:lar|ler)?[dt][ae]\s+calis|"
    rf"ondeki pencerede\s+calis){_ASK}(?!\w)|"
    rf"{_LEADS}(?:work\s+(?:on\s+(?:(?:both|all)(?:\s+the)?|any)\s+(?:screen|monitor)s?|"
    r"in\s+the\s+front\s+window)|(?:clear|reset)\s+the\s+screen\s+choice)(?!\w)"
)
# Emir Türkçe harflerle ve cümlecik sonunda aranır: "bu kış çok soğuk", "bir ara konuşuruz" ve
# "kapıyı aç dedi" komut değildir.
_VERBS = (
    "aç|başlat|oynat|izle|izlet|durdur|duraklat|sürdür|kapat|tıkla|bas|gir|geç|geçir|git|gid|getir|"
    "dön|döndür|bul|ara|arat|yaz|seç|kaydır|in|çık|sar|al|büyüt|küçült|indir|yükselt|artır|azalt|"
    "kıs|yenile|kaydet|gönder|işaretle|doldur|sürükle|kopyala|yapıştır|göster|gizle|atla|çal|"
    "değiştir|sil|çiz|çizdir|devam (?:et|ed)|kaldır|onayla|öde|paylaş|yayınla|temizle|sıfırla|"
    "boşalt|yap|yolla|abone ol|(?:mesaj|cevap|sipariş|mail) (?:at|ver)"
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
# İngilizcede emir başta durur.
_COMMAND_EN = re.compile(
    r"(?:^\W*|[.,;:!?…]\s*|(?<!\w)(?:and|then|also|please|now|just|ok|okay|artemis|"
    r"(?:can|could|would|will) you|(?:i want|i.?d like|need) (?:you )?to)\W+)"
    r"(?:open|launch|start|play|pause|resume|stop|close|quit|exit|click|tap|press|hit|go|switch|find|"
    r"search|look up|type|write|enter|select|choose|scroll|move|bring|put|maximi[sz]e|minimi[sz]e|"
    r"make|turn|raise|lower|mute|unmute|refresh|reload|save|send|reply|call|check|fill|drag|copy|"
    r"paste|show|hide|skip|change|delete|remove|buy|pay|order|confirm|accept|submit|share|post|clear|reset|"
    r"publish|subscribe|unsubscribe|purchase|donate|uninstall|erase|wipe|unfriend|place|complete|"
    r"format|empty|sign (?:me )?up|check ?out|"
    r"draw|watch|full ?screen|next|previous|zoom)(?!\w)"
)
_NEGATED_EN = re.compile(
    r"^\W*(?:(?:no|artemis)\W+)*(?:don.?t|do not)\s+(?:open|launch|start|play|pause|close|click|"
    r"press|go|type|write|send|delete|remove|scroll|move|buy|pay|do (?:it|that))(?!\w)"
)
_NEGATED = re.compile(
    r"(?<!\w)(?:ac|baslat|oynat|izle|kapat|tikla|bas|gir|gec|git|yaz|sec|kaydir|al|gonder|sil|indir|"
    r"kaydet|degistir|ciz)m[ae](?:yin(?:iz)?|sana|sene)?(?=\W*$)"
)
# Güvenlik kuralları izni kullanıcının sözünden okur; hoparlördeki ses bu izni veremez.
# `grants_…` o kuralların kendisidir, bu liste onların bakmadığı ödeme/onay düğmelerini ekler.
_CONTACT = re.compile(r"(?<!\w)(?:gonder|yoll[au]|mesaj|yorum|submit|send|"
    # İzin kuralı dar kalır (yalnız cümle başı); burada fazladan sormak güvenli yöndür.
    r"(?:and|then|please|you|to) e[ -]?mail (?=\w))")
_GRAVE = re.compile(
    r"(?<!\w)(?:paylas|yayinla|satin al|siparis|ode(?!v)|oduyor|havale|transfer|"
    r"sil(?!eg)|kaldir|confirm|accept|delete|buy|"
    r"pay(?!las)|bosalt|bicimlendir|onayla|onayli|kabul e[td]|abone ol|hesa[pb](?! makine)|"
    r"temizle|sifirla|"
    r"publish|share(?!\w)|(?:un)?subscribe|deactivate|purchase|check ?out|"
    r"donate|uninstall|erase|wipe|unfriend|"
    r"post (?:it|this|that|the|a|an|my|on|to|comment)(?!\w)|"
    r"(?:place|submit|complete|confirm) (?:\w+ )?order|"
    r"order (?:me|it|this|that|the|a|an|some)(?!\w)|(?<!in )order (?!(?:by|of|in|to)(?!\w))\w|"
    r"cancel (?:\w+ ){0,4}?(?:subscription|order|account|membership|plan)|"
    r"(?:send|wire) (?:\w+ ){0,4}?(?:money|dollars?|bucks|euros?|pounds?|liras?)|"
    r"(?:send|wire) [^,;!?]*[$€£₺]|"
    r"(?:clear|reset|format) (?:\w+ ){0,3}?(?:history|cookies|cache|data|disk|drive|settings|all|"
    r"everything|password|account)|empty (?:\w+ )?(?:trash|recycle)|sign (?:me )?up)"
)
# "Arama kutusuna One Piece yaz", "YouTube'da ara": yazı kişiye değil aramaya gider.
_SPAN = r"(?:(?!görüntülü|sesli|tıkla|(?<!\w)bas|['’]y?[ea](?!\w))[^.,;:!?…])*?(?<!\w)"
_SEARCH = re.compile(
    rf"(?<!\w)(?:arama (?:kutu|çubu|yer){_SPAN}yaz|"
    rf"(?:google|youtube|[iİ]nternet|sitede|sayfada){_SPAN}ara)(?!\w)",
    re.IGNORECASE,
)
_QUESTION = re.compile(
    r"\?\s*$|^\W*(?:what|why|who|when|where|how|is|are|do|does|did)(?!\w|n.?t| not)|"
    r"(?<!\w)(?:nedir|neden|niye|nicin|nasil|kac|kim|ne zaman|hava|hatirlat\w*)(?!\w)"
)

_EDGES = " \t.,;:!?…-"


def _commands(text: str, *, english: bool = True) -> bool:
    if english and _COMMAND_EN.search(_fold(text)):
        return True
    lowered = text.replace("İ", "i").replace("I", "ı").lower()
    return _COMMAND.search(" ".join(lowered.split())) is not None


def is_noise(text: str) -> bool:
    """İş istemeyen ya da Latin harfi içermeyen söz (Japonca dizi sesi); sessizce atlanır."""
    bare = _fold(text).strip(_EDGES)
    words = re.findall(r"\w+", bare)
    return (
        not re.search(r"[a-z0-9]", bare) or _ADDRESS.fullmatch(bare) is not None
        or bare == "got it"
        or all(word in _EMPTY or _HUM.fullmatch(word) for word in words)
    )


def needs_yes(text: str) -> bool:
    """Hoparlördeki ses de olabilir: silme, ödeme, paylaşma ve hesap işi "evet" denince yapılır.

    Mesaj ve arama, açık bir emirse sorulmaz ("Ayşe'ye mesaj gönder")."""
    if _GRAVE.search(_fold(text)) or grants_destructive(text):
        return True
    contact = _CONTACT.search(_fold(text)) or grants_contact(_SEARCH.sub(" ", text))
    return bool(contact) and not _commands(text)


def split_screen(text: str) -> tuple[str, str] | None:
    """"İkinci ekranda çalışmaya başla, ardından videoyu başlat" → (ekran sözü, kalan iş)."""
    folded, start, said = _fold(text), 0, None
    if len(folded) != len(text):
        return None
    while found := _STAY.match(folded, start) or _ANY_SCREEN.match(folded, start):
        said, then = found, _THEN.match(folded, found.end())
        if then is None:
            break
        start = then.end()
    if said is None:
        return None
    rest = text[said.end():] if start < said.end() else text[start:]
    if start < said.end() and rest.strip(_EDGES):
        return None  # "2. ekrana geçen pencereyi kapat"
    return text[said.start():said.end()].strip(), rest.strip(_EDGES)


_VERB_THEN = re.compile(rf"(?<!\w)(?:{_VERBS}){_FORMS}\s+(?:ve|sonra|ardından)(?!\w)")
_DICTATED = re.compile(
    r"^(?P<where>(?:[\w’']+\s+){0,4}?(?:sohbet|mesaj|istem|giriş|yazı|metin)\w*"
    r"(?:\s+(?:kutu|alan|yer)\w*)?(?:(?<=[ae])|(?<=sohbeti)))\s+(?P<text>\S.*?)\s+yaz"
    rf"{_FORMS}(?P<send>\s+(?:(?:ve|sonra)\s+)?(?:gönder|yolla){_FORMS})?\W*$"
)


_DICTATED_EN = re.compile(
    r"^\W*(?:(?:please|artemis|ok|okay)\W+)*(?:type|write) (?P<text>\S.*?) "
    r"(?P<where>(?:in|into|to) (?:the )?(?:[\w’']+ ){0,3}?"
    r"(?:chat|message|prompt|input|text)(?: (?:box|field))?)"
    r"(?P<send>,? (?:and )?(?:then )?send(?: it)?)?\W*$", re.IGNORECASE,
)


def dictated(goal: str) -> str:
    """"Claude sohbetine tamam denedim yaz ve gönder": yazılacak metin tırnağa alınır.

    Tırnaksız cümlede model metnin nerede bittiğini anlamayıp soru soruyordu (2026-12-26)."""
    text = " ".join(goal.split())
    lowered = text.replace("İ", "i").replace("I", "ı").lower()
    if len(lowered) != len(text) or '"' in text:
        return goal
    if found := _DICTATED_EN.match(text):
        words, where = (text[slice(*found.span(name))] for name in ("text", "where"))
        return f'Type this text {where}: "{words}"' + (
            " and send it" if found["send"] else ", do not send it"
        )
    found = _DICTATED.match(lowered)
    if found is None or _commands(found["text"]) or _VERB_THEN.search(found["text"]):
        return goal
    words = text[slice(*found.span("text"))]
    if words.istitle():  # tanıyıcının büyük harfleri
        words = words[0] + found["text"][1:]
    where = text[slice(*found.span("where"))]
    return f'{where} şu metni yaz: "{words}"' + (" ve gönder" if found["send"] else ", gönderme")


_NEXT = re.compile(
    r"[\s,;.]+(?:ve\s+|and\s+)?(?:(?:daha|ondan|bundan)\s+sonra|sonra(?:\s+da)?|ardından|"
    r"then|after\s+that)(?!\w)[\s,]*"
)
_ENDS_IN_VERB = re.compile(rf"(?<!\w)(?:{_VERBS}){_FORMS}\W*$")
# Yazdırılan metnin içindeki "sonra" ve öncekine bağlı "onu gönder" bölünemez.
_TIED = re.compile(
    r"[\"“”«»:]|(?<!\w)yaz\w*\s+(?!(?:ve\s+|and\s+)?(?:daha\s+|ondan\s+|bundan\s+)?"
    r"(?:sonra|ardından)(?!\w))\w|(?<!\w)(?:type|write|say|send|tell|reply)(?!\w)|"
    r"(?<!\w)(?:onu|bunu|şunu|onları|bunları|ona|buna|orada|it|them|there)(?!\w)"
)


_CHAT = re.compile(r"(?<!\w)(?:sohbet|mesaj|cevap|istem|yorum)")


def split_steps(goal: str) -> list[str]:
    """"YouTube'da lofi ara, sonra ilk videoyu aç" → iki iş; emin olunmayan söz bölünmez.

    Uzun işte model erken "bitti" diyordu (24 görevin 5'i, uzun görevler 1/6). Her iş ayrı
    doğrulanır ve izni yalnız kendi sözünden okunur."""
    text = " ".join(goal.split())
    lowered = text.replace("İ", "i").replace("I", "ı").lower()
    if len(lowered) != len(text) or _TIED.search(lowered) or dictated(goal) != goal:
        return [goal]
    parts, start = [], 0
    for found in _NEXT.finditer(lowered):
        parts.append(text[start:found.start()])
        start = found.end()
    parts.append(text[start:])
    clean = [part.strip(_EDGES) for part in parts]
    if _CHAT.search(clean[0].lower()) and re.search(r"(?<!\w)yaz\w*$", clean[-1].lower()):
        return [goal]  # "sohbete eve git sonra ışığı kapat yaz": hepsi yazılacak metin
    whole = all(len(part.split()) > 1 and _commands(part) for part in clean)
    ends = all(
        _ENDS_IN_VERB.search(part.lower()) or _COMMAND_EN.search(_fold(part))
        for part in clean[:-1]
    )
    return clean if len(clean) > 1 and whole and ends else [goal]


def _stops_in_english(text: str) -> bool:
    folded = _fold(text)
    return bool(_STOP_EN.fullmatch(folded.strip(_EDGES)) or _NEGATED_EN.match(folded))


def cancels_running(text: str) -> bool:
    """Süren işi yalnız durdurma, iptal ve kipi kapatma sözü keser; öteki sözler sıraya girer."""
    bare = _fold(text).strip(_EDGES)
    if bare == "durdur":
        return True
    command = read_command(text, True)
    if command is None or command[0] not in ("off", "stop"):
        return False
    # Türkçe arayüzde İngilizce dizi sesi ("wait", "don't go") süren işi kesmesin.
    return (
        command[0] == "off" or current_language() == "en"
        or _STOP.fullmatch(bare) is not None or not _stops_in_english(text)
    )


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
    if _STOP.fullmatch(bare) or _NEGATED.search(folded) or _stops_in_english(text):
        return "stop", ""
    if split_screen(text) is not None:
        return "screen", text.strip()
    if _QUESTION.search(folded) and not _commands(text):
        return None
    return ("act", text.strip()) if bare else None


# Düzeltme öğrenme (ADR 0108): emir kipleri dışındaki fiil çekimleri de komut sözcüğüdür.
_VERB_FORM = re.compile(
    rf"(?:{_VERBS})(?:[ıiuü]?[nl])?(?:m[ae]|[ıiuü]p|[ae]r|[ıiuü]yor|y?[ae]c[ae]k|[dt][ıiuü]|"
    rf"m[ıiuü]ş)\w*|(?:{_VERBS}){_FORMS}"
)
_SCREEN_WORDS = frozenset({"tam", "ekran", "monitor", "kontrol", "screen", "control"})
# Öğrenilen ad yalnız tek ve zararsız gitme/açma emrinde kullanılır: "Selim'i engelle", "arşivle",
# "kapat" gibi sözleri tek tek yasaklamak hep bir fiili dışarıda bırakırdı.
# Yapı da dardır (en çok iki sözcüklük ad, isteğe bağlı "sekme/pencere", tek fiil): virgülsüz
# "Selim'i engelle ayarları aç" iki emirdir.
_TARGET = (
    r"[\w'’]+(?:\s+[\w'’]+)?(?:\s+(?:sekme|pencere|uygulama|sayfa|site|tab|window|app|page)[\w'’]*)?"
)
_NAVIGATION = re.compile(
    rf"\s*{_TARGET}\s+(?:aç|geç|git|gid|getir|göster|dön|başlat|oynat|izle|çal){_FORMS}\W*|"
    r"\s*(?:(?:please|artemis|ok|okay|now)\W+)?(?:open|launch|start|go to|switch to|show|bring|"
    rf"play|watch)\s+(?:the\s+)?{_TARGET}\W*"
)
_CLOSING = re.compile(r"(?<!\w)(?:kapa|close|quit|exit|engel|block|arsiv|archiv|mute|sessiz)")
_LINKED = re.compile(r"(?<!\w)(?:ve|sonra|ardindan|and|then|\w+[iu]p)(?!\w)|sohbet|chat|konusma")
_TYPING = re.compile(r"(?<!\w)(?:yaz(?!i|a(?!\w))\w*|type|write|say|reply|tell)(?!\w)")


def _command_word(word: str) -> bool:
    """Fiil, evet/hayır, durdurma ya da boş söz: bunlar öğrenilmez ve değiştirilmez."""
    lowered, folded = word.replace("İ", "i").replace("I", "ı").lower(), _fold(word)
    return (
        _commands(lowered) or _VERB_FORM.fullmatch(lowered) is not None
        or folded in _EMPTY or folded in _SCREEN_WORDS
        or any(p.fullmatch(folded) for p in (_YES, _NO, _STOP, _STOP_EN))
    )


def _correction_guard(text: str) -> tuple[object, ...] | None:
    """None: riskli, başkasına ulaşan ya da yazdırılan söz; ona hiç dokunulmaz.

    Demet, değiştirmeden önce ve sonra aynı kalmalıdır."""
    if (
        needs_yes(text) or grants_contact(_SEARCH.sub(" ", text)) or _CONTACT.search(_fold(text))
        or re.search(r"[\"“”«»]", text)
        or _TYPING.search(_fold(text))  # `dictated` metinlerini de kapsar
        or _NAVIGATION.fullmatch(text.replace("İ", "i").replace("I", "ı").lower()) is None
        or _LINKED.search(_fold(text))
        or _CLOSING.search(_fold(text))
    ):
        return None
    command = read_command(text, True)
    return (
        cancels_running(text), is_noise(text), command and command[0],
        len(split_steps(text)),
    )


class Opening(NamedTuple):
    said: str
    name: str | None  # None: izinli uygulamalarda yok
    rest: str = ""


_OPEN_EN = re.compile(
    r"^\W*(?:(?:artemis|ok|okay|now|please|can you|could you)\W+)*(?:open|launch|start)(?: up)? "
    r"(?:the )?(?P<name>\w[\w+.-]*(?: [\w+.-]+){0,3}?)(?P<kind> (?:app|application|program))?"
    r"(?P<case>(?!))?(?: (?:for me|please|now))*"
    r"(?:(?:,? (?:and|then)(?: then)?|,) (?P<rest>\w.*))?\W*$",
    re.IGNORECASE,
)
_OPEN = re.compile(
    rf"^\W*(?:(?:artemis|tamam|hadi|şimdi|bana|lütfen)\W+)*(?P<name>\w[\w+.-]*(?:\s+[\w+.-]+){{0,3}}?)"
    rf"(?P<case>\s*['’]\s*[yn]?[ıiuü]|\s+[ıiuü])?(?P<kind>\s+(?:uygulama|program)\w*)?"
    rf"\s+aç(?:ıp|{_FORMS})(?:\W+(?:lütfen|artık|şimdi|hadi))*"
    r"(?:\W+(?:(?:ve|sonra|ardından)\W+)*(?P<rest>\w.*))?\W*$"
)
# Açık sayfadaki düğme de olabilir; "uygulaması" denmedikçe ekranda aranır.
_IN_PAGE = frozenset({"ayarlar", "ayarlari", "takvim", "takvimi", "mesajlar", "mesajlari", "ses",
                      "settings", "calendar", "messages", "sound"})
_PAINT = re.compile(r"(?:resim )?(?:[ck][ie]zme|cizim)|resim yapma")  # "resim kezme" duyulmuştu


def read_opening(goal: str, context: ToolContext) -> Opening | None:
    """"Pint uygulamasını aç", "Brave'i aç, sonra ...": izinli uygulama ekranda aranmaz.

    Görsel model kapalı uygulama için engelli Başlat menüsünü deniyordu (2026-12-26)."""
    text = " ".join(goal.split())
    found = _OPEN.match(text.replace("İ", "i").replace("I", "ı").lower())
    found = found or _OPEN_EN.match(text)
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


class Asked(NamedTuple):
    """Yanıt bekleyen soru; `question` boşsa söylenen işin onayıdır."""

    goal: str
    question: str
    until: float
    rest: tuple[str, ...] = ()  # yanıttan sonra yapılacak adımlar


UNLOAD_AFTER_SECONDS = 5.0
SPEECH_SECONDS = 30.0  # önden yüklenen model, komut hiç gelmezse bu kadar sonra iner
ANSWER_SECONDS = 60.0


def _spoken_question(text: str) -> str:
    """Modelin açıklaması okunmaz, yalnız sorusu."""
    asked = [part for part in re.split(r"(?<=[.!?])\s+", text.strip()) if part.endswith("?")]
    return asked[-1] if asked else text.strip()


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
        self._load: asyncio.Future[None] | None = None
        self._asked: Asked | None = None
        self._answered = ""  # yanıtlanan soru: sıradaki çağrıya not
        self._rest: tuple[str, ...] = ()  # yanıtlanan sorunun bekleyen adımları
        self.unsure = False  # sıradaki söz "Artemis" denmeden duyulan riskli iş
        self.active = False
        self.running = False  # ekran adımı başladı ya da başlamak üzere
        settings = loop.context.settings
        self.corrections = Corrections(
            settings.state_dir, loop.context.audit,
            protector_for(settings.memory.encrypt_at_rest), guard=_correction_guard,
            command_word=_command_word, enabled=settings.persist_memory,
        )

    def set_active(self, on: bool) -> None:
        self.pause()
        if on:
            self._wait_for_next()
        if on == self.active:
            return
        self.active, self._previous, self._asked, self._rest = on, "", None, ()
        self.unsure = False
        # Kip boyunca pencerenin taşındığı ekran (`computer_use` yazar).
        self._loop.context.services["computer_screen"] = [] if on else None
        self._loop.context.audit.emit("steering", active=on)
        self._on_change(on)

    def pause(self) -> None:
        """Tur sürerken boşta kalma süresi işlemez, model boşaltılmaz."""
        if self._unload is not None:
            self._unload.cancel()
            self._unload = None
        if self._timer is not None:
            self._timer.cancel()
            self._timer = None

    def resume(self) -> None:
        if self.active:
            self._wait_for_next()
            self._unload = asyncio.ensure_future(self._free_models())

    def speech_started(self) -> None:
        """Kullanıcı söze girdi: komut bitene dek yerel görsel model yüklenmiş olur.

        Tur sürerken (`pause`, zamanlayıcı yok) dokunmaz. Söz komut çıkmazsa model yine iner."""
        if not self.active or self._timer is None:
            return
        if self._load is not None and not self._load.done():
            return
        from artemis.tools.plugins.computer import vision_models

        settings = self._loop.context.settings
        names = vision_models(settings)
        if not names:
            return
        if self._unload is not None:
            self._unload.cancel()
        # Yükleme iptal edilmez: yarıda kesilen istek Ollama'ya yüklemeyi de bıraktırır.
        self._load = asyncio.ensure_future(self._load_model(names[0]))
        self._unload = asyncio.ensure_future(self._free_models(SPEECH_SECONDS))

    async def _load_model(self, name: str) -> None:
        settings = self._loop.context.settings
        await load_local_model(settings, name)
        if not self.active:  # kip yükleme sürerken kapandı: boşaltma onu henüz göremedi
            await unload_local_models(settings)

    async def _free_models(self, after: float | None = None) -> None:
        """İş bitince görsel model ekran kartından iner; hemen gelen komut onu yüklü bulur."""
        await asyncio.sleep(UNLOAD_AFTER_SECONDS if after is None else after)
        if self._load is not None:
            await asyncio.wait({self._load})  # yüklenmekte olan model listede görünmez
        await unload_local_models(self._loop.context.settings)

    def _wait_for_next(self) -> None:
        self.pause()
        self._timer = asyncio.get_running_loop().call_later(self._idle, self._expire)

    def _expire(self) -> None:
        self.set_active(False)
        self._unload = asyncio.ensure_future(unload_local_models(self._loop.context.settings))

    def answers(self, text: str) -> bool:
        """Bekleyen bir soru var ve söz evet ya da hayır mı."""
        bare = _fold(text).strip(_EDGES)
        return self._waiting() is not None and bool(_YES.fullmatch(bare) or _NO.fullmatch(bare))

    def _waiting(self) -> Asked | None:
        asked = self._asked
        return asked if asked is not None and monotonic() < asked.until else None

    def _read(self, text: str) -> tuple[Kind | Literal["say"], str] | None:
        """`read_command` ve sorulan soruya gelen yanıt; "say": iş yok, yalnız bu söylenir."""
        asked, unsure = self._waiting(), self.unsure
        self.unsure, self._answered, self._rest = False, "", ()
        bare = _fold(text).strip(_EDGES)
        if is_noise(text) and not self.answers(text):
            return "say", t("Seni dinliyorum.")  # bekleyen soru durur: gürültü yanıt değildir
        self._asked = None
        if asked is not None:
            if _NO.fullmatch(bare):
                return "say", t("Tamam, yapmıyorum.")
            yes = _YES.fullmatch(bare) is not None
            if yes and not asked.question:
                self._rest = asked.rest
                return read_command(asked.goal, True)
            # "evet, gönder" yanıttır; "bu dosyayı sil" yeni iştir.
            more = _YES_THEN.match(bare) or not _commands(text)
            act = read_command(text, True) == ("act", text.strip())
            if yes or (asked.question and more and act):
                self._rest = asked.rest
                self._answered = f'Sen sordun: "{asked.question}" Kullanıcı: "{text.strip()}"'
                text = asked.goal if yes else f"{asked.goal}. {text.strip()}"
                if not unsure:
                    return "act", text
        command = read_command(text, True)
        if unsure and command is not None and command[1]:
            if not _commands(text):  # "kabul ediyorum": dizi sesi de olabilir
                return "say", t("Anlamadım, ne yapayım?")
            self._asked = Asked(text, "", monotonic() + ANSWER_SECONDS, self._rest)
            self._rest = ()
            return "say", t("Yapayım mı: {text}?").format(text=text.strip(_EDGES))
        return command

    async def handle(self, text: str, *, history_external: bool) -> RunResult | None:
        """Söz kipi ilgilendiriyorsa turu burada bitirir; değilse None (olağan tur)."""
        heard = text
        if self._waiting() is not None:
            # Yanıt, sorulan işle birleşir ("Ayşe'ye mesaj gönder. Kaan"): koruma yalnız yanıtı
            # görürdü ve öğrenilen ad alıcıyı değiştirebilirdi.
            self.corrections.forget()
        elif self.active:
            # Tek uygulama noktası. İzin kuralları (`context.user_text`) düzeltilmiş sözü okur:
            # koruma, riskli ya da başkasına ulaşan hiçbir sözü değiştirmez (ADR 0108).
            text = self.corrections.apply(text)
        command = self._read(text) if self.active else read_command(text, False)
        settings = effective_settings_for_profile(self._loop.context.settings)
        if command is None or not settings.computer_use.enabled:
            self.corrections.forget()
            return None
        kind, goal = command
        if self._interrupted and _fold(goal).strip(_EDGES) == "durdur":
            kind, goal = "stop", ""  # süren adımı kesti; yeni bir iş istemedi
        self._interrupted = False
        state = TurnState(
            deadline=monotonic() + settings.max_seconds, history_external=history_external
        )
        started, audit = monotonic(), self._loop.context.audit
        audit.emit("turn_start", turn_id=state.turn_id, input=heard, channel="steering")
        self.set_active(kind != "off")
        reason, record = "completed", None
        direct = kind == "act" and goal == text.strip() and not self._answered and not self._rest
        understood = self.corrections.used if direct else ()
        if not direct:
            self.corrections.forget()  # yalnız art arda iki ekran işi eşleştirilir
        if kind == "say":
            answer, goal = goal, ""
        elif kind == "screen":
            chosen, goal = split_screen(goal) or (goal, "")
            answer, applied = await self._choose_screen(chosen)
            goal = goal if applied else ""
        if goal:
            self.pause()
            self.running = True
            try:
                reason, answer, record = await self._act_all(goal, state, settings.max_seconds)
            except asyncio.CancelledError as error:
                self._interrupted = True
                self.corrections.forget()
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
            if direct:  # yanıt ya da birleşik istek başka komutla eşleştirilmez
                last = record.steps[-1] if record is not None else None
                self.corrections.finish(
                    isinstance(last, ToolExchange) and last.result.success
                )
            if understood:  # yanlış öğrenildiyse kullanıcı hemen duysun
                names = ", ".join(meant for _heard, meant in understood)
                answer = f"{t('{name} anladım.').format(name=names)} {answer}"
        elif kind == "on":
            answer = t("Bilgisayar bende. Ne yapayım?")
        elif kind == "off":
            answer = t("Bilgisayarı bıraktım.")
        elif kind == "stop":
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

    def _screen(self) -> int:
        """Çalışılan ekran: pencerenin kipte taşındığı, yoksa ayardaki."""
        moved = self._loop.context.services.get("computer_screen")
        return moved[0] if moved else self._loop.context.settings.computer_use.screen

    async def _screens(self) -> int:
        try:
            return len(await run_blocking(self._backend().monitors))
        except (AttributeError, OSError, RuntimeError):
            return 0

    async def _choose_screen(self, text: str) -> tuple[str, bool]:
        """(yanıt, seçildi mi). Seçimi arayüz uygular ve kaydeder (pet menüsüyle aynı yol)."""
        backend = self._backend()
        notify = self._loop.context.services.get("desktop_state")
        index = 0
        if _ANY_SCREEN.fullmatch(_fold(text).strip(_EDGES)) is None:
            now = self._screen()
            # "screen 2" → "second screen"
            text = _EN_NUMBER.sub(
                lambda m: f"{_EN_ORDER.get(m[1], 'third')} screen", _fold(text)
            )
            try:
                monitors = await run_blocking(backend.monitors)
                if not now:  # "diğer" ekran, öndeki pencerenin bulunmadığı ekrandır
                    now = front_screen(await run_blocking(backend.visible_windows), monitors)
                place = read_place(text, monitors, now)
            except (AttributeError, OSError, RuntimeError):
                place = None
            if place is None or place.index < 1:
                return t("Öyle bir ekran bulamadım."), False
            index = place.index
        if notify is None:
            return t("Ekran seçimini uygulayamadım."), False
        notify("computer_screen", str(index))
        self._loop.context.services["computer_screen"] = [index]  # ayar ardından gelir
        if not index:
            return t("Tamam, öndeki pencerede çalışıyorum."), True
        return t("Tamam, artık {n}. ekranda çalışıyorum.").format(n=index), True

    async def _act_all(
        self, goal: str, state: TurnState, seconds: float
    ) -> tuple[str, str, TurnRecord | None]:
        """İşleri sırayla yapar; biri doğrulanmazsa sıradaki başlamaz ve hangisi olduğu söylenir."""
        parts = [*split_steps(goal), *self._rest]
        self._rest = ()
        records: list[TurnRecord] = []
        reason, answer = "completed", ""
        for index, part in enumerate(parts):
            state.deadline = monotonic() + seconds
            left = tuple(parts[index + 1:])
            reason, answer, record = await self._act(part, state, more=bool(left))
            if record is not None:
                records.append(record)
            if self._previous == part:
                continue
            if self._asked is not None:
                self._asked = self._asked._replace(rest=left)
            elif len(parts) > 1 and reason != "cancelled":
                said = t('"{step}" adımında kaldım, sonrasını yapmadım: {answer}') if left else (
                    t('"{step}" adımında kaldım: {answer}')
                )
                answer = said.format(step=part, answer=answer)
            break
        if not records:
            return reason, answer, None
        last = records[-1]
        return reason, answer, last.model_copy(update={
            "user_text": goal, "answer": answer, "created_at": records[0].created_at,
            "steps": tuple(step for record in records for step in record.steps),
            "tainted": state.tainted,
            "answer_private": any(record.answer_private for record in records),
        })

    async def _act(
        self, goal: str, state: TurnState, *, more: bool = False
    ) -> tuple[str, str, TurnRecord | None]:
        """Önce söylenen uygulama açılır, kalan iş ekranda yapılır. `more`: ardından adım var."""
        if self._loop.cleanup_pending:
            return "cleanup_pending", t("Önceki adım hâlâ duruyor; birazdan yeniden söyle."), None
        context = self._loop.context
        opening = read_opening(goal, context)
        if opening is None:
            return await self._call("computer_use", {"goal": dictated(goal)[:500]}, goal, state)
        if opening.name is None:  # açıksa öne gelir, değilse bulunamadığı söylenir
            done = await self._call(
                "computer_use",
                {"goal": t("{name}'i öne getir").format(name=opening.said)}, goal, state,
            )
        else:
            done = await self._call("open_application", {"name": opening.name}, goal, state)
        if self._previous != goal:  # açılmadı
            return done
        screen = self._screen()
        if opening.name and screen and await self._screens() >= max(screen, 2):
            # Yeni pencere çalışılan ekranda açılmayabilir.
            place = t("{name}'i {screen}. ekrana al").format(name=opening.name, screen=screen)
            moved = await self._call("computer_use", {"goal": place}, goal, state)
            if (opening.rest or more) and self._previous != goal:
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
        if self._answered and tool == "computer_use":
            memory.add(StepRecord(note=self._answered))
            self._answered = ""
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
        question = ""
        if result.success:
            self._previous = goal
            answer = t("Tamam.")
        elif result.data.get("video_idle"):
            answer = t("Denedim ama video oynamıyor.")
        elif result.data.get("reason") == "done":
            answer = t("Denedim ama olduğunu ekranda doğrulayamadım.")
        elif question := str(result.data.get("question") or ""):
            if _commands(goal):
                answer = question = _spoken_question(question)
                self._asked = Asked(goal, question, monotonic() + ANSWER_SECONDS)
            else:
                answer = t("Anlamadım, ne yapayım?")  # "Klaudenin": uzun soru okunmaz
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
            answer_private=private and answer in (result.message, question),
        )
        return "completed", answer, record
