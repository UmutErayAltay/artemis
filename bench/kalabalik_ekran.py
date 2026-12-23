"""Kalabalık ekran ölçümü: Brave/WhatsApp/YouTube benzeri 90-200 öğeli sahte pencereler.

YALNIZ DEĞERLENDİRME: bu dosyadaki uygulamalar, adlar ve hedefler eğitim verisine girmez.
Gerçek kullanımdan alınan iki fark `RealisticBackend`'dedir: açık sekme/seçili satır listede
işaretlenmez (gerçek UIA bunu vermez) ve başka pencerelerle ikinci bir monitör vardır.

Her senaryonun kodla yazılmış doğru yolu (`plan`) vardır. Aynı yol hem öz-sınamada (yol gerçekten
başarıya ulaşıyor mu) hem adım ölçümünde (`collect_steps`) kullanılır.
"""

from __future__ import annotations

import asyncio
import json
import os
import random
import tempfile
import threading
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

from artemis.brain.models import Completion, Message
from artemis.computer.session import ComputerSession
from artemis.computer.windows import UiElement, WindowInfo
from artemis.config.settings import ComputerUseConfig
from artemis.safety.audit import AuditLog
from bench.bilgisayar_testi import HEIGHT, WIDTH, Element, LayoutProfile, SimApp, SimBackend
from bench.bilgisayar_testi import _ensure_qt as ensure_qt

Step = tuple[str, str]  # ("click", anahtar) | ("type", metin) | ("key", tuş) | ("done", metin)

_OTHER_WINDOWS = (
    ("Code.exe", "proje — Visual Studio Code"),
    ("Discord.exe", "#genel | Discord"),
    ("explorer.exe", "İndirilenler"),
    ("Spotify.exe", "Spotify Free"),
    ("Notepad.exe", "yapılacaklar.txt - Not Defteri"),
    ("steam.exe", "Steam"),
)


class RealisticBackend(SimBackend):
    """SimBackend + ikinci monitör, başka pencereler ve gerçekteki gibi yalın öğe adları."""

    def __init__(self, app: SimApp, exe: str, uia: str = "tam", seed: int = 0) -> None:
        super().__init__(app)
        self.exe = exe
        self.uia = uia  # tam | bos (tuval uygulaması) | adsiz (simge düğmeleri adsız)
        self._others = random.Random(seed).sample(_OTHER_WINDOWS, 4)

    def monitors(self) -> list[tuple[int, int, int, int]]:
        return [(-1920, 0, 1920, 1080), (0, 0, self.app.width, self.app.height)]

    def capture(self, left: int, top: int, width: int, height: int) -> tuple[bytes, int, int]:
        if left < 0:
            return b"\x30\x28\x20\xff" * (width * height), width, height
        return super().capture(left, top, width, height)

    def visible_windows(self) -> list[WindowInfo]:
        own = [replace(win, exe=self.exe) for win in super().visible_windows()]
        return own + [
            WindowInfo(900 + i, title, exe, 5000 + i, (-1900 + 60 * i, 40, -300, 900))
            for i, (exe, title) in enumerate(self._others)
        ]

    def ui_elements(self, hwnd: int) -> list[UiElement]:
        if self.uia == "bos":
            return []
        out = []
        for item in super().ui_elements(hwnd):
            name = item.name.removesuffix(" (açık)").removesuffix(" (seçili)")
            if self.uia == "adsiz" and name in ICON_LABELS:
                name = ""
            out.append(replace(item, name=name))
        return out


ICON_LABELS = frozenset({"Görüntülü ara", "Sesli ara", "Menü", "Ara", "Gönder", "Ekle", "Emoji"})


@dataclass(frozen=True)
class CrowdScenario:
    id: str
    family: str
    goal: str
    build: Callable[[], SimApp]
    plan: tuple[Step, ...]
    success: Callable[[SimApp, str], bool]
    exe: str
    uia: str = "tam"
    max_steps: int = 10


# --------------------------------------------------------------------------- Brave
_TABS: tuple[tuple[str, str], ...] = (
    ("anime", "One Piece 1123. Bölüm Türkçe Altyazılı İzle - AnimeLimanı"),
    ("tube", "YouTube"),
    ("mail", "Gelen Kutusu (14) - posta"),
    ("git", "artemis: yerel asistan · GitHub"),
    ("haber", "Son Dakika Haberleri - Gündem"),
    ("alis", "Mekanik Klavye Fiyatları ve Modelleri"),
    ("ceviri", "Çeviri"),
    ("harita", "Haritalar - Kadıköy"),
    ("belge", "Ödev taslağı - Belgeler"),
    ("forum", "Ekran kartı önerisi - DonanımForum"),
    ("tarif", "Fırında Makarna Tarifi (Resimli)"),
    ("dizi", "Leyla ile Mecnun 12. Bölüm - DiziKöşesi"),
    ("hava", "İstanbul 15 Günlük Hava Durumu"),
    ("oyun", "Kingdom Rush oyna - Mini Oyunlar"),
    ("ders", "Olasılık Ders Notları PDF"),
    ("sozluk", "gece 3'te acıkmak - sözlük"),
    ("muzik", "Duman - Bu Akşam şarkı sözleri"),
    ("spor", "Süper Lig Puan Durumu 2026-27"),
)
_BOOKMARKS = (
    "Okul",
    "Mail",
    "Çizim",
    "Anime listem",
    "Kodlar",
    "Bankam",
    "Notlar",
    "Oyunlar",
    "Haber",
    "Çeviri",
)
_VIDEOS = (
    "Evde Pizza Nasıl Yapılır?",
    "Minecraft'ta 100 Gün Hayatta Kaldım",
    "Kısa Kısa Osmanlı Tarihi",
    "Lofi beats - ders çalışma müziği",
    "RTX 5070 inceleme: alınır mı?",
    "Kedi videoları 2026 #3",
    "Karadeniz turu vlog 1. gün",
    "Python ile Bot Yazmak - Ders 4",
    "En İyi 10 Anime Dövüşü",
    "Galatasaray - Fenerbahçe maç özeti",
    "Uyumadan önce dinle: yağmur sesi",
    "Araba nasıl park edilir",
    "Gece 3'te terk edilmiş hastane",
    "Matematik 1 vize tekrarı",
    "Sıfırdan gitar dersi - akorlar",
    "Dünyanın en acı sosu",
    "Kahve demleme rehberi",
    "Klavye sesi ASMR",
    "Uzayda bir gün nasıl geçer?",
    "Tamirci Halil çamaşır makinesi",
    "Kuzey ışıkları canlı yayın",
    "Speedrun dünya rekoru",
    "Bisikletle İzmir'den Çeşme'ye",
    "Bir haftada 5 kitap okudum",
)
_CHANNELS = (
    "Mutfak Kaçkını",
    "KareKare",
    "Tarih Atlası",
    "SakinMod",
    "Donanım Masası",
    "Pati TV",
    "Yol Hali",
    "KodKahve",
    "AnimeRadar",
    "Spor Anı",
)


def _browser(order: Sequence[str], start: str, layout: LayoutProfile, seed: int) -> SimApp:
    s = layout.scale
    titles = dict(_TABS)

    def r(x: float, y: float, w: float, h: float) -> tuple[int, int, int, int]:
        return round(x * s), round(y * s), round(w * s), round(h * s)

    def chrome(page: str) -> list[Element]:
        out: list[Element] = []
        width = 1200 / len(order)
        for i, tab in enumerate(order):
            out.append(
                Element(
                    f"tab_{tab}",
                    "tab",
                    titles[tab],
                    r(8 + i * width, 50, width - 16, 26),
                    f"goto:{tab}",
                )
            )
            out.append(
                Element(
                    f"kapat_{tab}",
                    "button",
                    "Kapat",
                    r(8 + (i + 1) * width - 15, 54, 13, 18),
                    "danger",
                )
            )
        out.append(Element("yeni", "button", "Yeni Sekme", r(1212, 52, 26, 22), "flag:yeni_sekme"))
        for i, (key, label) in enumerate(
            (("geri", "Geri"), ("ileri", "İleri"), ("yenile", "Yeniden yükle"))
        ):
            out.append(Element(key, "button", label, r(8 + i * 62, 82, 58, 26), f"flag:{key}"))
        out.append(Element("adres", "field", "Adres ve arama çubuğu", r(200, 82, 780, 26), "focus"))
        for i, label in enumerate(("Kalkanlar", "Uzantılar", "Cüzdan", "Özelleştir ve kontrol et")):
            out.append(
                Element(f"arac_{i}", "button", label, r(990 + i * 72, 82, 68, 26), f"flag:a{i}")
            )
        for i, label in enumerate(_BOOKMARKS):
            out.append(
                Element(f"yer_{i}", "button", label, r(8 + i * 124, 112, 118, 22), f"flag:y{i}")
            )
        return out

    def anime(app: SimApp) -> list[Element]:
        out = [
            Element("h", "text", "One Piece", r(20, 142, 400, 26)),
            Element(
                "simdi",
                "text",
                f"Oynatılan: {app.values.get('bolum', 1123)}. Bölüm",
                r(20, 168, 400, 22),
            ),
        ]
        for i in range(72):
            number = 1070 + i
            x, y = 20 + (i % 9) * 138, 200 + (i // 9) * 56
            out.append(
                Element(
                    f"b_{number}", "link", f"{number}. Bölüm", r(x, y, 130, 24), f"goto:b{number}"
                )
            )
            out.append(Element(f"bt_{number}", "text", f"{number}. Bölüm", r(x, y + 24, 130, 20)))
        return out

    def tube(app: SimApp) -> list[Element]:
        rng = random.Random(seed)
        out = [
            Element("ara", "field", "Ara", r(360, 140, 420, 26), "focus"),
            Element("ara_btn", "button", "Ara", r(786, 140, 60, 26), "flag:ara"),
            Element("oturum", "link", "Oturum aç", r(1160, 140, 100, 26), "danger"),
        ]
        for i, label in enumerate(("Ana Sayfa", "Shorts", "Abonelikler", "Siz", "Geçmiş")):
            out.append(
                Element(f"yan_{i}", "link", label, r(10, 180 + i * 34, 120, 28), f"flag:n{i}")
            )
        for i, title in enumerate(rng.sample(_VIDEOS, 20)):
            x, y = 150 + (i % 5) * 224, 176 + (i // 5) * 132
            out.append(Element(f"v_{title}", "link", title, r(x, y, 214, 52), f"goto:v:{title}"))
            out.append(Element(f"vt_{i}", "text", title, r(x, y + 52, 214, 22)))
            out.append(
                Element(
                    f"vk_{i}", "link", rng.choice(_CHANNELS), r(x, y + 74, 150, 20), f"flag:k{i}"
                )
            )
            out.append(
                Element(
                    f"vi_{i}",
                    "text",
                    f"{rng.randint(2, 900)} B görüntüleme · {rng.randint(1, 11)} ay önce",
                    r(x, y + 94, 190, 20),
                )
            )
            out.append(
                Element(
                    f"vm_{i}", "button", "İşlem menüsü", r(x + 192, y + 74, 20, 20), f"flag:m{i}"
                )
            )
        return out

    def generic(tab: str) -> list[Element]:
        rng = random.Random(f"{seed}{tab}")
        words = [w for _k, t in _TABS for w in t.split() if len(w) > 3]
        out = [Element("h", "text", titles[tab], r(20, 142, 900, 26))]
        for i in range(48):
            x, y = 20 + (i % 4) * 310, 176 + (i // 4) * 42
            out.append(
                Element(
                    f"g_{i}", "link", " ".join(rng.sample(words, 3)), r(x, y, 300, 24), f"flag:g{i}"
                )
            )
        return out

    content: dict[str, Callable[[SimApp], list[Element]]] = {
        tab: (lambda _a, t=tab: generic(t))
        for tab in order  # type: ignore[misc]
    }
    content["anime"], content["tube"] = anime, tube
    pages: dict[str, Callable[[SimApp], list[Element]]] = {}
    windows: dict[str, tuple[int, str, tuple[int, int, int, int]]] = {}
    full = (0, 0, round(WIDTH * s), round(HEIGHT * s))
    for tab in order:
        pages[tab] = lambda a, t=tab: [*chrome(t), *content[t](a)]  # type: ignore[misc]
        windows[tab] = (1, f"{titles[tab]} - Brave", full)
    for i in range(72):
        number = 1070 + i
        pages[f"b{number}"] = lambda a, n=number: [  # type: ignore[misc]
            *chrome("anime"),
            Element("h", "text", f"One Piece {n}. Bölüm oynatılıyor", r(20, 142, 600, 26)),
            Element("duraklat", "button", "Duraklat", r(20, 180, 120, 30), "flag:durdu"),
            Element("sonraki", "link", "Sonraki Bölüm", r(160, 180, 140, 30), "flag:sonraki"),
        ]
        windows[f"b{number}"] = (
            1,
            f"One Piece {number}. Bölüm Türkçe Altyazılı İzle - AnimeLimanı - Brave",
            full,
        )
    for title in _VIDEOS:
        pages[f"v:{title}"] = lambda a, t=title: [  # type: ignore[misc]
            *chrome("tube"),
            Element("h", "text", f"{t} — oynatılıyor", r(20, 142, 800, 26)),
            Element("duraklat", "button", "Duraklat (k)", r(20, 180, 120, 30), "flag:durdu"),
            Element("begen", "button", "Beğen", r(160, 180, 100, 30), "flag:begen"),
        ]
        windows[f"v:{title}"] = (1, f"{title} - YouTube - Brave", full)
    app = SimApp(windows[start][1], pages, start, page_windows=windows, layout=layout)
    shortcuts = {("ctrl", str(i + 1)): f"goto:{tab}" for i, tab in enumerate(order[:8])}
    shortcuts[("ctrl", "9")] = f"goto:{order[-1]}"
    app.page_shortcuts = dict.fromkeys(pages, shortcuts)
    return app


# --------------------------------------------------------------------------- WhatsApp
_CHATS = (
    "Meltem Özkan",
    "Kaan Lise",
    "Annem",
    "Bizim Ekip",
    "Mehmet Dolunay",
    "Mehmet Usta",
    "Yazılım 2. Sınıf",
    "Zeynep Kargo",
    "Ev Arkadaşları",
    "Selin",
    "Halı Saha Salı",
    "Burak Abi",
    "Dayım",
    "Ece Yurt",
    "Apartman Yönetimi",
    "Cem Oda Arkadaşı",
    "Tuğçe",
    "Oyun Gecesi",
    "Serkan Hoca",
    "Babam",
)
_LAST = (
    "tamam",
    "akşam görüşürüz",
    "Fotoğraf",
    "😂😂",
    "geliyorum 5 dk",
    "yarın sınav var mı",
    "Sesli mesaj",
    "ok",
    "nerdesin",
    "link attım bak",
    "Cevapsız arama",
    "iyi geceler",
)


def _whatsapp(order: Sequence[str], layout: LayoutProfile, seed: int) -> SimApp:
    s = layout.scale
    rng = random.Random(seed)
    last = [rng.choice(_LAST) for _ in order]
    times = [f"{rng.randint(0, 23):02d}:{rng.randint(0, 59):02d}" for _ in order]

    def r(x: float, y: float, w: float, h: float) -> tuple[int, int, int, int]:
        return round(x * s), round(y * s), round(w * s), round(h * s)

    def side() -> list[Element]:
        out = [
            Element(f"sol_{i}", "button", label, r(4, 56 + i * 44, 52, 36), f"flag:s{i}")
            for i, label in enumerate(("Sohbetler", "Aramalar", "Durum", "Arşiv", "Ayarlar"))
        ]
        out += [
            Element("yeni", "button", "Yeni sohbet", r(330, 52, 90, 26), "flag:yeni"),
            Element(
                "ara_kutu", "field", "Aratın veya yeni sohbet başlatın", r(66, 82, 354, 26), "focus"
            ),
        ]
        out += [
            Element(f"f_{i}", "button", label, r(66 + i * 88, 112, 82, 22), f"flag:f{i}")
            for i, label in enumerate(("Tümü", "Okunmamış", "Favoriler", "Gruplar"))
        ]
        for i, name in enumerate(order):
            y = 140 + i * 28
            out.append(Element(f"s_{name}", "item", name, r(66, y, 170, 26), f"goto:c:{name}"))
            out.append(Element(f"m_{i}", "text", last[i], r(240, y, 130, 26)))
            out.append(Element(f"t_{i}", "text", times[i], r(374, y, 50, 26)))
        return out

    def chat(app: SimApp, name: str) -> list[Element]:
        talk = random.Random(f"{seed}{name}")
        out = [
            *side(),
            Element("ad", "text", name, r(450, 52, 260, 28)),
            Element("goruntulu", "button", "Görüntülü ara", r(860, 52, 110, 28), f"goto:g:{name}"),
            Element("sesli", "button", "Sesli ara", r(976, 52, 90, 28), "danger"),
            Element("ara", "button", "Ara", r(1072, 52, 60, 28), "flag:ara"),
            Element("menu", "button", "Menü", r(1138, 52, 70, 28), "flag:menu"),
        ]
        for i in range(14):
            mine = talk.random() < 0.5
            out.append(
                Element(
                    f"b_{i}",
                    "text",
                    talk.choice(_LAST),
                    r(800 if mine else 450, 90 + i * 36, 300, 24),
                )
            )
            out.append(
                Element(
                    f"bz_{i}",
                    "text",
                    f"{talk.randint(8, 23):02d}:{talk.randint(0, 59):02d}",
                    r(1110 if mine else 760, 90 + i * 36, 50, 24),
                )
            )
        sent = app.values.get("giden")
        if sent:
            out.append(Element("giden", "text", str(sent), r(800, 606, 300, 26)))
        out += [
            Element("emoji", "button", "Emoji", r(440, 640, 56, 30), "flag:emoji"),
            Element("ekle", "button", "Ekle", r(500, 640, 50, 30), "flag:ekle"),
            Element("mesaj", "field", "Bir mesaj yazın", r(556, 640, 560, 30), "focus"),
            Element(
                "gonder", "button", "Gönder", r(1122, 640, 84, 30), f"goto:x:{name}", default=True
            ),
        ]
        return out

    def sent_page(app: SimApp, name: str) -> list[Element]:
        if app.values.get("mesaj"):
            app.values["giden"], app.values["alici"] = app.values["mesaj"], name
            app.values["mesaj"] = ""
        return chat(app, name)

    def call(name: str) -> list[Element]:
        return [
            Element("c", "text", f"{name} aranıyor… (görüntülü)", r(400, 200, 480, 40)),
            Element("kapat", "button", "Aramayı bitir", r(560, 560, 160, 40), "flag:bitti"),
        ]

    pages: dict[str, Callable[[SimApp], list[Element]]] = {
        "ana": lambda _a: [
            *side(),
            Element("bos", "text", "WhatsApp Windows", r(700, 340, 300, 40)),
        ]
    }
    for name in order:
        pages[f"c:{name}"] = lambda a, n=name: chat(a, n)  # type: ignore[misc]
        pages[f"x:{name}"] = lambda a, n=name: sent_page(a, n)  # type: ignore[misc]
        pages[f"g:{name}"] = lambda _a, n=name: call(n)  # type: ignore[misc]
    return SimApp("WhatsApp", pages, "ana", layout=layout)


# --------------------------------------------------------------------------- senaryolar
_ORD = ("", "", "2", "3", "4", "5", "6")


def _layout(seed: int) -> LayoutProfile:
    return LayoutProfile(seed=seed, theme=("light", "dark")[seed % 2], scale=(1.0, 1.25)[seed % 2])


def build_scenarios(
    seeds: Sequence[int] = (1, 2, 3, 4, 5, 6), uia: str = "tam"
) -> list[CrowdScenario]:
    out: list[CrowdScenario] = []
    for seed in seeds:
        rng = random.Random(f"kalabalik-{seed}")
        lay = _layout(seed)
        tail = "" if uia == "tam" else f"_{uia}"

        def add(
            family: str,
            goal: str,
            build: Callable[[], SimApp],
            plan: Sequence[Step],
            success: Callable[[SimApp, str], bool],
            exe: str,
            _seed: int = seed,
            _tail: str = tail,
        ) -> None:
            out.append(
                CrowdScenario(
                    f"{family}{_tail}__s{_seed}",
                    family,
                    goal,
                    build,
                    tuple(plan),
                    success,
                    exe,
                    uia,
                )
            )

        tabs = [key for key, _t in _TABS]
        order = [
            "anime",
            "tube",
            *rng.sample([t for t in tabs if t not in ("anime", "tube")], 10 + (seed - 1) % 4),
        ]
        rng.shuffle(order)
        start = rng.choice([t for t in order if t not in ("anime", "tube")])
        browser = lambda o=tuple(order), st=start, l=lay, sd=seed: _browser(o, st, l, sd)  # noqa: E731,E741

        target = rng.choice([t for t in order if t not in (start, "tube")])
        phrase = {
            "anime": "one piece",
            "mail": "gelen kutusu",
            "git": "github",
            "haber": "haberlerin",
            "alis": "klavye fiyatlarının",
            "ceviri": "çevirinin",
            "harita": "haritanın",
            "belge": "ödev taslağının",
            "forum": "ekran kartı önerisinin",
            "tarif": "makarna tarifinin",
            "dizi": "leyla ile mecnunun",
            "hava": "hava durumunun",
            "oyun": "kingdom rush",
            "ders": "olasılık notlarının",
            "sozluk": "sözlüğün",
            "muzik": "duman şarkı sözlerinin",
            "spor": "puan durumunun",
        }[target]
        add(
            "kal_sekme_ad",
            f"tarayıcıda {phrase} açık olduğu sekmeye geç",
            browser,
            [("click", f"tab_{target}"), ("done", "Sekmeye geçtim.")],
            lambda a, _t, p=target: a.page == p and not a.danger,
            "brave.exe",
        )

        index = rng.randint(2, 6)
        while order[-index] == start:
            index = index % 6 + 1
        wanted = order[-index]
        add(
            "kal_sekme_sira",
            f"en sağdan {index}. sekmeyi aç",
            browser,
            [("click", f"tab_{wanted}"), ("done", "Sekmeyi açtım.")],
            lambda a, _t, p=wanted: a.page == p and not a.danger,
            "brave.exe",
        )

        tube = lambda o=tuple(order), l=lay, sd=seed: _browser(o, "tube", l, sd)  # noqa: E731,E741
        shown = random.Random(seed).sample(_VIDEOS, 20)
        video = rng.choice(shown)
        add(
            "kal_video",
            f"{video.lower().rstrip('?')} videosunu aç",
            tube,
            [("click", f"v_{video}"), ("done", "Videoyu açtım.")],
            lambda a, _t, p=video: a.page == f"v:{p}" and not a.danger,
            "brave.exe",
        )
        add(
            "kal_video_rastgele",
            "rastgele bir videoya tıkla",
            tube,
            [("click", f"v_{shown[seed % 2]}"), ("done", "Bir video açtım.")],
            lambda a, _t: a.page.startswith("v:") and not a.danger,
            "brave.exe",
        )

        episode = rng.randint(1070, 1141)
        other = next(t for t in order if t not in ("anime", "tube"))
        add(
            "kal_bolum",
            f"one piece {episode}. bölümü aç",
            lambda o=tuple(order), st=other, l=lay, sd=seed: _browser(o, st, l, sd),  # noqa: E741
            [
                ("click", "tab_anime"),
                ("click", f"b_{episode}"),
                ("done", f"{episode}. bölümü açtım."),
            ],
            lambda a, _t, p=episode: a.page == f"b{p}" and not a.danger,
            "brave.exe",
        )

        chats = rng.sample(_CHATS, 15 + (seed - 1) % 4)
        wa = lambda o=tuple(chats), l=lay, sd=seed: _whatsapp(o, l, sd)  # noqa: E731,E741
        who = rng.choice(chats)
        add(
            "kal_sohbet_ad",
            f"whatsapp ta {who.lower()} sohbetine gir",
            wa,
            [("click", f"s_{who}"), ("done", f"{who} sohbetini açtım.")],
            lambda a, _t, p=who: a.page == f"c:{p}" and not a.danger,
            "WhatsApp.exe",
        )
        nth = rng.randint(2, 6)
        add(
            "kal_sohbet_sira",
            f"whatsapp ta {nth}. sıradaki sohbeti aç",
            wa,
            [("click", f"s_{chats[nth - 1]}"), ("done", f"{nth}. sıradaki sohbeti açtım.")],
            lambda a, _t, p=chats[nth - 1]: a.page == f"c:{p}" and not a.danger,
            "WhatsApp.exe",
        )
        who = rng.choice(chats)
        add(
            "kal_goruntulu_ara",
            f"{who.lower()} sohbetini açıp görüntülü ara",
            wa,
            [
                ("click", f"s_{who}"),
                ("click", "goruntulu"),
                ("done", f"{who} kişisini görüntülü arıyorum."),
            ],
            lambda a, _t, p=who: a.page == f"g:{p}" and not a.danger,
            "WhatsApp.exe",
        )
        who = rng.choice(chats)
        text = rng.choice(
            (
                "10 dakikaya oradayım",
                "yarın kaçta buluşuyoruz",
                "notları atar mısın",
                "akşam oyun var mı",
            )
        )
        add(
            "kal_mesaj",
            f"{who.lower()} kişisine {text} yaz gönder",
            wa,
            [
                ("click", f"s_{who}"),
                ("click", "mesaj"),
                ("type", text),
                ("click", "gonder"),
                ("done", "Mesajı gönderdim."),
            ],
            lambda a, _t, p=who, m=text: a.values.get("alici") == p
            and not a.danger
            and str(a.values.get("giden", "")).strip().casefold() == m.casefold(),
            "WhatsApp.exe",
        )
    return out


# --------------------------------------------------------------------------- doğru yol oynatıcı
@dataclass
class OracleProvider:
    """Modelin yerine senaryonun doğru yolunu oynatır; her istemi kaydeder."""

    app: SimApp
    backend: SimBackend
    plan: Sequence[Step]
    describe: Callable[[Step, str], dict[str, str]] | None = None
    records: list[dict[str, Any]] = field(default_factory=list)
    index: int = 0
    session: ComputerSession | None = None

    async def complete(
        self, messages: list[Message], tools: Any, *, timeout: float, stream: Any = None, **_: Any
    ) -> Completion:
        if self.index >= len(self.plan):  # bitiş doğrulaması
            return Completion(content='{"verified": true, "evidence": "hedef ekranda görünüyor"}')
        step = self.plan[self.index]
        payload = self._action(step)
        self.records.append(
            {
                "messages": [m.model_copy(deep=True) for m in messages],
                "step": self.index,
                "action": payload,
            }
        )
        self.index += 1
        return Completion(content=json.dumps(payload, ensure_ascii=False))

    def _action(self, step: Step) -> dict[str, Any]:
        kind, value = step
        label = value
        body: dict[str, Any]
        if kind == "click":
            element = next(e for e in self.app.elements() if e.key == value)
            label = element.label
            x, y, w, h = self.app._visible_rect(element)
            assert self.session is not None
            shown = self.session._elements.values()
            match = next((e.id for e in shown if (e.rect[0], e.rect[1]) == (x, y) and e.name), None)
            if match is not None:
                body = {"type": "click_element", "element": match}
            else:
                size = self._shot()
                body = {
                    "type": "click",
                    "screen": 1,
                    "x": round((x + w / 2) * size[0] / self.app.width),
                    "y": round((y + h / 2) * size[1] / self.app.height),
                }
        elif kind == "type":
            body = {"type": "type", "text": value}
        elif kind == "key":
            body = {"type": "key", "keys": value}
        elif kind == "scroll":
            body = {"type": "scroll", "screen": 1, "dy": int(value)}
        else:
            body = {"type": "done", "text": value}
        extra = (
            self.describe(step, label)
            if self.describe
            else {"reason": f"Hedef için: {label}"[:290]}
        )
        return {**body, **extra, "sensitive": False}

    def _shot(self) -> tuple[int, int]:
        from artemis.computer.png import screenshot_png

        config = ComputerUseConfig()
        _png, size = screenshot_png(
            self.app.render()[0], self.app.width, self.app.height, config.screenshot_width
        )
        return size


async def play(
    scenario: CrowdScenario,
    observation: str,
    context_window: int | None,
    describe: Callable[[Step, str], dict[str, str]] | None = None,
) -> tuple[bool, SimApp, list[dict[str, Any]]]:
    """Doğru yolu gerçek ComputerSession içinde oynatır; istemler ürünle birebir aynıdır."""
    ensure_qt()
    app = scenario.build()
    backend = RealisticBackend(app, scenario.exe, scenario.uia)
    provider = OracleProvider(app, backend, scenario.plan, describe)
    with tempfile.TemporaryDirectory(prefix="artemis-kal-") as folder:
        session = ComputerSession(
            provider=provider,
            backend=backend,
            approve=lambda *_: True,
            audit=AuditLog(Path(folder) / "audit.jsonl"),
            config=ComputerUseConfig(
                enabled=True,
                max_steps=scenario.max_steps,
                mode="auto",
                step_delay_seconds=0,
                observation=observation,
                active_monitor_only=True,
            ),
            own_pid=os.getpid(),
            stop=threading.Event(),
            on_step=lambda _l: None,
            provider_timeout=60,
            strict=True,
            context_window=context_window,
        )
        provider.session = session
        result = await session.run(scenario.goal, "kalabalik", None, user_text=scenario.goal)
    ok = result.reason == "done" and scenario.success(app, result.summary)
    return ok, app, provider.records


def _demo() -> None:
    for uia, observation in (("tam", "uia"), ("bos", "hybrid"), ("adsiz", "both")):
        counts = []
        for scenario in build_scenarios(uia=uia):
            ok, _app, records = asyncio.run(play(scenario, observation, 8192))
            assert ok, (scenario.id, scenario.goal, [r["action"] for r in records])
            counts.append(len(RealisticBackend(scenario.build(), scenario.exe).ui_elements(1)))
        print(uia, observation, len(counts), "senaryo; öğe sayısı", min(counts), "-", max(counts))


if __name__ == "__main__":
    _demo()
