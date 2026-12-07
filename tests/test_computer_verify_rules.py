"""Dar kapsamlı kural tabanlı doğrulama vetosu (onay kutusu/anahtar) testleri.

Gerçek makineye, UIA'ya, fare/klavyeye veya canlı modele dokunmaz; saf birim testleri ile
sahte arka uçlu ComputerSession doğrulama, bayat gözlem ve düzeltme turu testlerini içerir.
"""

from __future__ import annotations

from typing import Any

import pytest

from artemis.brain.errors import ProviderError
from artemis.brain.models import Completion, Message
from artemis.computer.verify_rules import (
    check_toggle_rules,
    match_toggle_name,
    parse_toggle_intents,
)
from artemis.computer.windows import UiElement
from artemis.config.settings import ComputerUseConfig
from tests.test_computer_session import (
    DONE,
    NO,
    YES,
    Env,
    FakeBackend,
    act,
)

# --- 1. Dar şablon ayrıştırıcı ve hedef-taraflı Türkçe eşleştirici ---------------------


@pytest.mark.parametrize(
    ("goal", "expected_polarity", "toggle_name"),
    [
        ("Bildirimleri aç", "on", "Bildirimler"),
        ("Bildirimleri açın", "on", "Bildirimler"),
        ("Lütfen bildirimleri aç.", "on", "Bildirimler"),
        ("Bildirimleri aç lütfen!", "on", "Bildirimler"),
        ("Wi-Fi'yi etkinleştir", "on", "Wi-Fi"),
        ("Wi-Fi'yi etkinleştirin", "on", "Wi-Fi"),
        ("Bildirimler kutusunu işaretle", "on", "Bildirimler"),
        ("Bildirimler kutusunu işaretleyin", "on", "Bildirimler"),
        ("KARANLIK TEMAYI AÇ", "on", "Karanlık tema"),
        ("karanlik temayi ac", "on", "Karanlık tema"),
        ("İnternet erişimini etkinleştir", "on", "İnternet erişimi"),
        ("I\u0307nternet erişimini etkinleştir", "on", "İnternet erişimi"),
        ("Koyu modu etkinleştir", "on", "Koyu mod"),
        ("Açık temayı aç", "on", "Açık tema"),
        ("Bildirimleri kapat", "off", "Bildirimler"),
        ("Wi-Fi'yi kapat", "off", "Wi-Fi"),
        ("Wi-Fi'yi kapatın.", "off", "Wi-Fi"),
        ("Wİ-Fİ’Yİ KAPAT", "off", "Wi-Fi"),
        ("Wi-Fi anahtarını kapat", "off", "Wi-Fi"),
        ("Wi-Fi'yi devre dışı bırak", "off", "Wi-Fi"),
        ("Wi-Fi'yi devre dışı bırakın", "off", "Wi-Fi"),
        ("Otomatik güncelleme kutusunun işaretini kaldır", "off", "Otomatik güncelleme"),
        ("E-posta bildirimlerinin işaretini kaldır", "off", "E-posta bildirimleri"),
        ("E-posta bildirimlerinin işaretini kaldırın!", "off", "E-posta bildirimleri"),
    ],
)
def test_parse_and_match_simple_turkish_toggle_intents(
    goal: str, expected_polarity: str, toggle_name: str
) -> None:
    intents = parse_toggle_intents(goal)
    assert len(intents) == 1
    assert intents[0].polarity == expected_polarity
    assert match_toggle_name(intents[0].target, [toggle_name, "Alakasız kutu"]) == toggle_name


@pytest.mark.parametrize(
    "goal",
    [
        "",
        "   ",
        "Wi-Fi'yi aç\nBluetooth'u aç",
        "Wi-Fi'yi aç?",
        "Wi-Fi'yi aç...",
        "aç",
        "Lütfen aç.",
        "Bir iki üç dört beş aç",
        "Açık olan pencerede değişiklikleri kaydet.",
        "Ayarları aç",
        "Ayarlar'ı aç",
        "Ayarlar uygulamasını aç",
        "Pencereyi kapat",
        "Dosyayı aç",
        "Uygulamayı kapat",
        "Uyarıyı kapat",
        "Belgeler klasöründeki Rapor_Q3.pdf dosyasını aç.",
        "Bildirimler sekmesini aç",
        "sonraki bölümü aç, oynat, tam ekran yap",
        "Arşiv listesinde Fatura_2026-10.pdf dosyasını bul ve aç.",
        "Karanlık temayı açma",
        "Wi-Fi'yi açma",
        "Bildirimleri kapatma",
        "Bildirimleri devre dışı bırakma",
        "Wi-Fi'nin işaretini kaldırma",
        "Kutusunu işaretleme",
        "Kutusunu işaretle",
        "Wi-Fi'yi etkinleştirme",
        "Wi-Fi'yi seç",
        "Ekran görüntüsü al ve Wi-Fi'yi seç",
        "Anlık bildirimlere dokunma",
        "Büyük yazı tipini değiştirme",
        "Wi-Fi'yi ellemeden devam et",
        "Koyu modu etkinleştir ama otomatik güncellemelere dokunma",
        (
            "Bildirimler sekmesinde e-posta bildirimlerini kapat ve kaydet; "
            "anlık bildirimlere dokunma."
        ),
        "Anlık bildirimleri ellemeden e-posta bildirimlerini kapat.",
        "diğer ayarlara dokunma",
        "ayarlara dokunma",
        "Profildeki e-posta adresini umut@ornek.com olarak değiştir ve kaydet.",
    ],
)
def test_parse_toggle_intents_returns_empty_outside_strict_template(goal: str) -> None:
    assert parse_toggle_intents(goal) == ()


def test_match_toggle_name_target_side_only_and_ambiguous() -> None:
    # İki benzer ad -> belirsiz (None).
    assert match_toggle_name("bildirimleri", ["E-posta bildirimleri", "Anlık bildirimler"]) is None
    assert match_toggle_name("bildirimleri", ["Bildirim", "Bildirimler"]) is None
    # Kısmi alt-küme eşleşmesi yok.
    assert match_toggle_name("wi-fi", ["Otomatik Wi-Fi paylaşımı"]) is None
    assert match_toggle_name("bildirimleri", ["E-posta bildirimleri"]) is None
    # Ünsüz sertleşmesi/yumuşaması yok.
    assert match_toggle_name("ışığı", ["Işık"]) is None
    # Aday (UIA) tarafında asla ek soyulmaz ("Mod'u aç" -> "Moda" eşleşmez).
    assert match_toggle_name("mod", ["Moda"]) is None
    assert match_toggle_name("hat", ["Hata"]) is None
    assert match_toggle_name("kur", ["Kuru"]) is None
    assert match_toggle_name("koy", ["Koyu"]) is None
    assert match_toggle_name("wi-fi", ["Wi-Fi'yi"]) is None
    # Tekil hedef-taraflı ek soyma eşleşmesi çalışır.
    assert match_toggle_name("bildirimleri", ["Bildirimler", "E-posta bildirimleri"]) == (
        "Bildirimler"
    )
    assert match_toggle_name("Bildirimler kutusunu", ["Bildirimler"]) == "Bildirimler"
    assert match_toggle_name("anlık bildirimleri", ["Bildirimler"]) is None


# --- 2. Regresyonlar: VERIFY-REPORT.md içindeki tüm yanlış veto hedefleri ---------------


@pytest.mark.parametrize(
    ("goal", "toggles"),
    [
        # Diyalog / uygulama / sekme / tekrar / çok adımlı
        ("Uyarıyı kapat", {"Uyarı": "işaretli"}),
        ("Wi-Fi'yi kapat ve sonra tekrar aç", {"Wi-Fi": "işaretli"}),
        ("Wi-Fi'yi yeniden aç", {"Wi-Fi": "işaretsiz"}),
        ("Bluetooth'u aç ve kapat", {"Bluetooth": "işaretsiz"}),
        ("Bluetooth'u aç ve kapat", {"Bluetooth": "işaretli"}),
        ("Wi-Fi'yi aç; Wi-Fi'yi kapat", {"Wi-Fi": "işaretsiz"}),
        ("Uçak modunu aç, 10 saniye bekle, sonra kapat", {"Uçak modu": "işaretsiz"}),
        ("Wi-Fi'yi kapatıp hemen aç", {"Wi-Fi": "işaretli"}),
        ("Wi-Fi'yi kapat ve hemen geri aç", {"Wi-Fi": "işaretli"}),
        ("Bluetooth'u aç ve sonra tamamen kapat", {"Bluetooth": "işaretsiz"}),
        ("Uçak modunu aç, 10 saniye bekle ve hemen kapat", {"Uçak modu": "işaretsiz"}),
        ("Wi-Fi'yi açıp kapatmayı dene", {"Wi-Fi": "işaretsiz"}),
        ("Wi-Fi'yi kapatıp açtığında internet geliyor mu bak", {"Wi-Fi": "işaretli"}),
        ("Wi-Fi'yi aç, hız testi yap, sonra kablosuz ağı kapat", {"Wi-Fi": "işaretsiz"}),
        (
            "Bluetooth'u aç, cihazı bağla, sonra Bluetooth özelliğini kapat",
            {"Bluetooth": "işaretsiz"},
        ),
        (
            "Bildirimler kutusunu kapat, test et, sonra tüm bildirimleri aç",
            {"Bildirimler": "işaretli"},
        ),
        (
            "Koyu modu açıp nasıl göründüğüne bak, beğenmezsen kapat",
            {"Koyu mod": "işaretsiz"},
        ),
        ("Wi-Fi'yi seç ve ayrıntılarını oku", {"Wi-Fi": "işaretsiz"}),
        # Olumsuzlama ve zaman sözcüğü
        (
            "Wi-Fi'yi kapatmak yerine Bluetooth'u aç",
            {"Wi-Fi": "işaretli", "Bluetooth": "işaretsiz"},
        ),
        ("Wi-Fi'yi aç değil, Bluetooth'u aç", {"Wi-Fi": "işaretsiz", "Bluetooth": "işaretli"}),
        ("Wi-Fi'yi aç değil Bluetooth'u aç", {"Wi-Fi": "işaretsiz", "Bluetooth": "işaretli"}),
        ("Wi-Fi'yi aç mı dedim, Bluetooth'u aç", {"Wi-Fi": "işaretsiz", "Bluetooth": "işaretli"}),
        ("Wi-Fi'yi aç mı Bluetooth'u aç", {"Wi-Fi": "işaretsiz", "Bluetooth": "işaretli"}),
        (
            "Wi-Fi'yi değiştirmeden önce yedeklemeyi aç",
            {"Wi-Fi": "işaretli", "Yedekleme": "işaretsiz"},
        ),
        # Seçenek ve koşul cümleleri
        ("Wi-Fi'yi aç veya Bluetooth'u aç", {"Wi-Fi": "işaretsiz", "Bluetooth": "işaretli"}),
        ("Wi-Fi'yi aç ya da Bluetooth'u kapat", {"Wi-Fi": "işaretsiz", "Bluetooth": "işaretsiz"}),
        ("Bluetooth açıksa, Wi-Fi'yi kapat", {"Bluetooth": "işaretsiz", "Wi-Fi": "işaretli"}),
        ("Bluetooth açıksa Wi-Fi'yi kapat", {"Bluetooth": "işaretsiz", "Wi-Fi": "işaretli"}),
        ("Gerekirse, Wi-Fi'yi aç", {"Wi-Fi": "işaretsiz"}),
        ("Gerekirse Wi-Fi'yi aç", {"Wi-Fi": "işaretsiz"}),
        (
            "Eğer hata çıkarsa, Otomatik yedeklemeyi kapat",
            {"Otomatik yedekleme": "işaretli"},
        ),
        ("Wi-Fi'yi kapat (eğer Bluetooth açıksa)", {"Bluetooth": "işaretsiz", "Wi-Fi": "işaretli"}),
        ("VPN'i aç (gerekirse)", {"VPN": "işaretsiz"}),
        ("Wi-Fi'yi aç ama gerekirse kapat", {"Wi-Fi": "işaretsiz"}),
        ("Koyu modu aç, olmazsa kapat", {"Koyu mod": "işaretsiz"}),
        ("VPN'i kapat, bağlanmazsa aç", {"VPN": "işaretli"}),
        # AC kısaltması ve soru
        ("Klima AC modunu ayarla", {"Klima": "işaretsiz"}),
        ("Laptop AC güç planını değiştir", {"Laptop": "işaretsiz"}),
        ("Wi-Fi açık mı kontrol et", {"Wi-Fi": "işaretsiz"}),
        # Aday-taraflı ek çakışması (adaydan ek soyulmaz)
        ("Mod'u aç", {"Moda": "işaretsiz"}),
        ("Hat'ı kapat", {"Hata": "işaretli"}),
        ("Kur'u aç", {"Kuru": "işaretsiz"}),
        ("Koy'u aç", {"Koyu": "işaretsiz"}),
    ],
)
def test_regression_verify_report_false_vetoes_never_veto(
    goal: str, toggles: dict[str, str]
) -> None:
    assert check_toggle_rules(goal, toggles) == (None, "")


@pytest.mark.parametrize("state", ["belirsiz", "ara", "bilinmiyor", ""])
def test_regression_non_binary_final_state_never_vetoes(state: str) -> None:
    assert check_toggle_rules("Wi-Fi'yi kapat", {"Wi-Fi": state}) == (None, "")
    assert check_toggle_rules("Wi-Fi'yi aç", {"Wi-Fi": state}) == (None, "")


def test_check_toggle_rules_pure_cases() -> None:
    # UIA verisi yok -> görüş yok (None).
    assert check_toggle_rules("Wi-Fi'yi aç", {}) == (None, "")
    # Niyet yok -> görüş yok (None).
    assert check_toggle_rules("Sayfayı oku", {"Wi-Fi": "işaretsiz"}) == (None, "")
    # Belirsiz ad -> görüş yok (None).
    both = {"Bildirim": "işaretli", "Bildirimler": "işaretli"}
    assert check_toggle_rules("Bildirimleri kapat", both) == (None, "")
    # Çelişki -> veto (False) + öğe adı ve durumlar.
    ok, text = check_toggle_rules("Wi-Fi'yi aç", {"Wi-Fi": "işaretsiz"})
    assert ok is False
    assert "Wi-Fi" in text and "işaretsiz" in text and "işaretli" in text
    # Uyumlu -> True.
    ok_agree, _ = check_toggle_rules("Wi-Fi'yi aç", {"Wi-Fi": "işaretli"})
    assert ok_agree is True
    # Kapalı niyeti + işaretli durum -> veto.
    ok_off, off_text = check_toggle_rules("Wi-Fi'yi kapat", {"Wi-Fi": "işaretli"})
    assert ok_off is False
    assert "Wi-Fi" in off_text and "işaretli" in off_text and "işaretsiz" in off_text


def test_check_toggle_rules_masks_secrets_in_element_name() -> None:
    secret = "-".join(("s" + "k", "proj", "Z" * 20))
    name = f"Wi-Fi {secret}"
    ok, text = check_toggle_rules(f"{name} aç", {name: "işaretsiz"})
    assert ok is False
    assert secret not in text and "[GİZLENDİ]" in text


# --- 3. ComputerSession._verify entegrasyonu, bayat gözlem ve düzeltme turu ------------


class _UiaElementsBackend(FakeBackend):
    """Sabit veya adım bazında değişebilen UIA öğe listesi dönen sahte arka uç."""

    def __init__(
        self, elements: list[UiElement], *, on_click: list[UiElement] | None = None
    ) -> None:
        super().__init__(size=(800, 600))
        self.elements = list(elements)
        self._after_click = list(on_click) if on_click is not None else None

    def ui_elements(self, hwnd: int) -> list[UiElement]:
        return list(self.elements)

    def vision_elements(self, hwnd: int, start_id: int) -> list[UiElement]:
        return []

    def click(self, x: int, y: int, button: str = "left", double: bool = False) -> None:
        super().click(x, y, button=button, double=double)
        if self._after_click is not None:
            self.elements = list(self._after_click)


def _uia_env(
    elements: list[UiElement],
    *contents: str,
    verify_retry: bool = False,
    on_click: list[UiElement] | None = None,
) -> tuple[Env, _UiaElementsBackend]:
    backend = _UiaElementsBackend(elements, on_click=on_click)
    config = ComputerUseConfig(
        observation="uia",
        enabled=True,
        model="m",
        mode="auto",
        step_delay_seconds=0,
        verify_retry=verify_retry,
    )
    return Env(*contents, backend=backend, config=config), backend


async def test_session_toggle_contradiction_vetoes_model_yes() -> None:
    """Mutasyon yakalayıcı: session_verify kuralı yok sayarsa bu test düşer."""
    elements = [
        UiElement(1, "CheckBox", "Wi-Fi (işaretsiz)", (10, 10, 120, 30), True, False, "işaretsiz"),
    ]
    env, _backend = _uia_env(elements, DONE, YES)
    result = await env.run("Wi-Fi'yi aç")

    assert result.reason == "done"
    assert result.verified is False
    assert "Wi-Fi" in result.evidence and "işaretsiz" in result.evidence
    verify_event = env.audit.named("computer_verify")[0]
    assert verify_event["verified"] is False
    assert verify_event["os_check"] == "contradiction"
    assert "Wi-Fi" in verify_event["evidence"]


async def test_session_toggle_agree_does_not_veto_and_never_rescues_model_no() -> None:
    elements = [
        UiElement(1, "CheckBox", "Wi-Fi (işaretli)", (10, 10, 120, 30), True, False, "işaretli"),
    ]
    env_yes, _ = _uia_env(elements, DONE, YES)
    res_yes = await env_yes.run("Wi-Fi'yi aç")
    assert res_yes.verified is True
    assert env_yes.audit.named("computer_verify")[0]["os_check"] == "unknown"

    # Model "hayır" dediyse uyumlu kural bunu asla başarıya çevirmez.
    env_no, _ = _uia_env(elements, DONE, NO)
    res_no = await env_no.run("Wi-Fi'yi aç")
    assert res_no.verified is False


async def test_session_no_uia_toggle_data_never_vetoes() -> None:
    # screen kipinde UIA öğesi yok -> görüş yok (None), model kararı korunur.
    env = Env(DONE, YES)
    result = await env.run("Wi-Fi'yi aç")
    assert result.verified is True
    assert env.audit.named("computer_verify")[0]["os_check"] == "unknown"


async def test_session_stale_toggle_from_earlier_observation_never_vetoes() -> None:
    """Önceki ekranda görülen ama doğrulama anında artık ekranda olmayan kutu veto üretmez."""
    first_screen = [
        UiElement(1, "CheckBox", "Chrome (işaretsiz)", (10, 10, 120, 30), True, False, "işaretsiz"),
        UiElement(2, "Button", "Chrome aç", (10, 50, 120, 30), True, False),
    ]
    chrome_screen = [
        UiElement(1, "Button", "Yeni sekme", (10, 10, 120, 30), True, False),
        UiElement(
            2, "CheckBox", "Yer imleri (işaretli)", (10, 50, 120, 30), True, False, "işaretli"
        ),
    ]
    env, _ = _uia_env(
        first_screen,
        act(type="click_element", element=2, reason="Chrome'u aç"),
        DONE,
        YES,
        on_click=chrome_screen,
    )
    result = await env.run("Chrome'u aç")

    assert result.reason == "done"
    assert result.verified is True
    verify_event = env.audit.named("computer_verify")[0]
    assert verify_event["verified"] is True
    assert verify_event["os_check"] == "unknown"


async def test_session_toggle_veto_and_verify_retry_recovery() -> None:
    """4B doğrulayıcı yanlışlıkla evet dediğinde kural veto eder, tek düzeltme turu somut
    gerekçeyi görüp onay kutusunu açar ve ikinci doğrulamada oturum başarılı biter."""
    initial = [
        UiElement(1, "CheckBox", "Wi-Fi (işaretsiz)", (10, 10, 120, 30), True, False, "işaretsiz"),
    ]
    after_toggle = [
        UiElement(1, "CheckBox", "Wi-Fi (işaretli)", (10, 10, 120, 30), True, False, "işaretli"),
    ]
    env, _ = _uia_env(
        initial,
        DONE,
        YES,  # 4B doğrulayıcı yanlışlıkla "evet" der -> kural vetosu yakalar!
        act(type="click_element", element=1, reason="Wi-Fi kutusunu aç"),
        DONE,
        YES,
        verify_retry=True,
        on_click=after_toggle,
    )

    result = await env.run("Wi-Fi'yi aç")

    assert result.reason == "done" and result.verified is True

    verifies = env.audit.named("computer_verify")
    assert len(verifies) == 2
    assert verifies[0]["verified"] is False
    assert verifies[0]["os_check"] == "contradiction"
    assert "Wi-Fi" in verifies[0]["evidence"] and "işaretsiz" in verifies[0]["evidence"]
    assert verifies[1]["verified"] is True

    retries = env.audit.named("computer_verify_retry")
    assert len(retries) == 1
    assert "Wi-Fi" in retries[0]["evidence"]
    # Düzeltme turundaki yürütücü istemi somut veto nedenini gördü.
    retry_prompt = "\n".join(str(m.content) for m in env.provider.seen[2])
    assert "Doğrulama başarısız" in retry_prompt
    assert "Wi-Fi" in retry_prompt


async def test_verify_not_run_does_not_report_rule_contradiction() -> None:
    elements = [
        UiElement(1, "CheckBox", "Wi-Fi (işaretsiz)", (10, 10, 120, 30), True, False, "işaretsiz"),
    ]
    env, _ = _uia_env(elements, DONE, YES, verify_retry=True)
    original = env.provider.complete
    calls = 0

    async def flaky(messages: list[Message], tools: list[Any], *, timeout: float) -> Completion:
        nonlocal calls
        calls += 1
        if calls == 2:
            raise ProviderError("ağ koptu")
        return await original(messages, tools, timeout=timeout)

    env.provider.complete = flaky  # type: ignore[method-assign]
    result = await env.run("Wi-Fi'yi aç")
    assert result.verified is False
    assert env.audit.named("computer_verify")[0]["os_check"] == "unknown"
    assert env.audit.named("computer_verify_retry") == []
