"""Kural tabanlı doğrulama vetosu (onay kutusu/anahtar ve alan değeri) testleri.

Gerçek makineye, UIA'ya, fare/klavyeye veya canlı modele dokunmaz; saf birim testleri ile
sahte arka uçlu ComputerSession doğrulama ve düzeltme turu testlerini içerir.
"""

from __future__ import annotations

import threading
from typing import Any

import pytest

from artemis.brain.errors import ProviderError
from artemis.brain.models import Completion, Message
from artemis.computer.session import ComputerSession
from artemis.computer.verify_rules import (
    FieldValueIntent,
    check_field_value_rule,
    check_toggle_rules,
    match_toggle_name,
    parse_field_value_intents,
    parse_toggle_intents,
)
from artemis.computer.windows import UiElement
from artemis.config.settings import ComputerUseConfig
from bench import bilgisayar_testi as sim
from tests.test_computer_session import (
    DONE,
    NO,
    OWN_PID,
    YES,
    Audit,
    Clock,
    Env,
    FakeBackend,
    ScriptedVision,
    act,
)

# --- 1. Onay kutusu/anahtar niyeti ayrıştırıcı ve Türkçe eşleştirici -------------------


@pytest.mark.parametrize(
    ("goal", "expected_polarity", "toggle_name"),
    [
        ("Bildirimleri aç", "on", "Bildirimler"),
        ("Wi-Fi'yi etkinleştir", "on", "Wi-Fi"),
        ("Bildirimler kutusunu işaretle", "on", "Bildirimler"),
        ("Karanlık tema seçeneğini seç", "on", "Karanlık tema"),
        ("KARANLIK TEMAYI AÇ", "on", "Karanlık tema"),
        ("karanlik temayi ac", "on", "Karanlık tema"),
        ("İnternet erişimini etkinleştir", "on", "İnternet erişimi"),
        ("Işığı aç", "on", "Işık"),
        ("Bildirimleri kapat", "off", "Bildirimler"),
        ("Wi-Fi'yi devre dışı bırak", "off", "Wi-Fi"),
        ("Otomatik güncelleme kutusunun işaretini kaldır", "off", "Otomatik güncelleme"),
        ("E-posta bildirimlerinin işaretini kaldır", "off", "E-posta bildirimleri"),
        ("Anlık bildirimlere dokunma", "unchanged", "Anlık bildirimler"),
        ("Büyük yazı tipini değiştirme", "unchanged", "Büyük yazı tipi"),
        ("Wi-Fi'yi ellemeden devam et", "unchanged", "Wi-Fi"),
        ("Konum ayarını değiştirmeden kaydet", "unchanged", "Konum"),
    ],
)
def test_parse_and_match_turkish_toggle_intents(
    goal: str, expected_polarity: str, toggle_name: str
) -> None:
    intents = parse_toggle_intents(goal)
    assert len(intents) == 1
    assert intents[0].polarity == expected_polarity
    assert match_toggle_name(intents[0].target, [toggle_name, "Alakasız kutu"]) == toggle_name


def test_parse_multi_clause_bench_goals() -> None:
    sekme_goal = (
        "Bildirimler sekmesinde e-posta bildirimlerini kapat ve kaydet; "
        "anlık bildirimlere dokunma."
    )
    sekme_intents = parse_toggle_intents(sekme_goal)
    assert [(i.polarity, match_toggle_name(i.target, ["E-posta bildirimleri", "Anlık bildirimler"]))
            for i in sekme_intents] == [
        ("off", "E-posta bildirimleri"),
        ("unchanged", "Anlık bildirimler"),
    ]

    tema_goal = "Karanlık temayı aç ve ayarı uygula; diğer ayarlara dokunma."
    tema_intents = parse_toggle_intents(tema_goal)
    assert len(tema_intents) == 1
    assert tema_intents[0].polarity == "on"
    assert match_toggle_name(tema_intents[0].target, ["Karanlık tema", "Büyük yazı tipi"]) == (
        "Karanlık tema"
    )

    adverbial = "Anlık bildirimleri ellemeden e-posta bildirimlerini kapat."
    adv_intents = parse_toggle_intents(adverbial)
    assert [(i.polarity, match_toggle_name(i.target, ["E-posta bildirimleri", "Anlık bildirimler"]))
            for i in adv_intents] == [
        ("unchanged", "Anlık bildirimler"),
        ("off", "E-posta bildirimleri"),
    ]


@pytest.mark.parametrize(
    "goal",
    [
        "",
        "Açık olan pencerede değişiklikleri kaydet.",
        "Belgeler klasöründeki Rapor_Q3.pdf dosyasını aç.",
        "Bildirimler sekmesini aç",
        "sonraki bölümü aç, oynat, tam ekran yap",
        "Arşiv listesinde Fatura_2026-10.pdf dosyasını bul ve aç.",
        "Karanlık temayı açma",
        "Bildirimleri kapatma",
        "Kutusunu işaretleme",
        "Wi-Fi'yi etkinleştirme",
        "diğer ayarlara dokunma",
        "ayarlara dokunma",
        "Profildeki e-posta adresini umut@ornek.com olarak değiştir ve kaydet.",
    ],
)
def test_parse_toggle_intents_returns_empty_for_non_intents(goal: str) -> None:
    assert parse_toggle_intents(goal) == ()


def test_match_toggle_name_rejects_ambiguous_item() -> None:
    toggles = ["E-posta bildirimleri", "Anlık bildirimler"]
    assert match_toggle_name("bildirimleri", toggles) is None
    assert match_toggle_name("bildirimler", toggles) is None
    # Tekil tam eşleşme varsa belirsizlik oluşmaz.
    assert match_toggle_name("bildirimleri", ["Bildirimler", "E-posta bildirimleri"]) == (
        "Bildirimler"
    )
    # "Anlık bildirimleri" hedefi yalnızca "Bildirimler" kutusuna yanlış eşleşmez.
    assert match_toggle_name("anlık bildirimleri", ["Bildirimler"]) is None


def test_check_toggle_rules_pure_cases() -> None:
    # UIA verisi yok -> görüş yok (None).
    assert check_toggle_rules("Wi-Fi'yi aç", {}, {}) == (None, "")
    # Niyet yok -> görüş yok (None).
    assert check_toggle_rules("Sayfayı oku", {"Wi-Fi": "işaretsiz"}, {"Wi-Fi": "işaretsiz"}) == (
        None,
        "",
    )
    # Belirsiz ad -> görüş yok (None).
    both = {"E-posta bildirimleri": "işaretli", "Anlık bildirimler": "işaretli"}
    assert check_toggle_rules("Bildirimleri kapat", both, both) == (None, "")
    # Çelişki -> veto (False) + öğe adı ve durumlar.
    ok, text = check_toggle_rules("Wi-Fi'yi aç", {"Wi-Fi": "işaretsiz"}, {"Wi-Fi": "işaretsiz"})
    assert ok is False
    assert "Wi-Fi" in text and "işaretsiz" in text and "işaretli" in text
    # Uyumlu -> True.
    ok_agree, _ = check_toggle_rules("Wi-Fi'yi aç", {"Wi-Fi": "işaretsiz"}, {"Wi-Fi": "işaretli"})
    assert ok_agree is True
    # "dokunma" değişti -> veto (False).
    ok_touch, touch_text = check_toggle_rules(
        "Anlık bildirimlere dokunma",
        {"Anlık bildirimler": "işaretli"},
        {"Anlık bildirimler": "işaretsiz"},
    )
    assert ok_touch is False
    assert "Anlık bildirimler" in touch_text and "işaretli → işaretsiz" in touch_text
    # "dokunma" değişmedi -> True.
    ok_same, _ = check_toggle_rules(
        "Anlık bildirimlere dokunma",
        {"Anlık bildirimler": "işaretli"},
        {"Anlık bildirimler": "işaretli"},
    )
    assert ok_same is True
    # Aynı öğede çelişkili iki niyet -> belirsiz (None).
    assert check_toggle_rules(
        "Wi-Fi'yi aç; Wi-Fi'yi kapat",
        {"Wi-Fi": "işaretsiz"},
        {"Wi-Fi": "işaretsiz"},
    ) == (None, "")


def test_check_toggle_rules_masks_secrets_in_element_name() -> None:
    secret = "-".join(("s" + "k", "proj", "Z" * 20))
    name = f"Wi-Fi {secret}"
    ok, text = check_toggle_rules(f"{name} aç", {name: "işaretsiz"}, {name: "işaretsiz"})
    assert ok is False
    assert secret not in text and "[GİZLENDİ]" in text


# --- 2. Alan değeri kuralı ayrıştırıcı ve saf denetim ------------------------------------


def test_parse_field_value_intents_handles_turkish_patterns() -> None:
    assert parse_field_value_intents('Ad alanına "Ayşe" yaz') == (
        FieldValueIntent(field_name="Ad", expected_value="Ayşe"),
    )
    assert parse_field_value_intents(
        'Formdaki E-posta kutusuna "ayse@ornek.com" gir ve kaydet'
    ) == (FieldValueIntent(field_name="E-posta", expected_value="ayse@ornek.com"),)
    assert parse_field_value_intents('"Ad" alanına "Ayşe" yazın') == (
        FieldValueIntent(field_name="Ad", expected_value="Ayşe"),
    )
    assert parse_field_value_intents(
        'Profildeki E-posta alanını "umut@ornek.com" olarak değiştir'
    ) == (FieldValueIntent(field_name="E-posta", expected_value="umut@ornek.com"),)
    assert parse_field_value_intents('"Ayşe" değerini Ad alanına yaz') == (
        FieldValueIntent(field_name="Ad", expected_value="Ayşe"),
    )
    assert parse_field_value_intents('"Merhaba" yaz') == (
        FieldValueIntent(field_name=None, expected_value="Merhaba"),
    )
    # Negatif veya yazma dışı eylemler boş döner.
    assert parse_field_value_intents('Ad alanına "Ayşe" yazma') == ()
    assert parse_field_value_intents('"Kaydet" düğmesine tıkla') == ()
    assert parse_field_value_intents("Formdaki Ad alanına Umut yaz") == ()


def test_check_field_value_rule_pure_cases() -> None:
    wrong_el = [UiElement(1, "Edit", "Ad: Fatma", (0, 0, 200, 30), True, True)]
    ok, text = check_field_value_rule('Ad alanına "Ayşe" yaz', wrong_el)
    assert ok is False
    assert "Ad" in text
    assert "Fatma" not in text  # ham alan içeriği denetime/kanıta sızmaz

    right_el = [UiElement(1, "Edit", "Ad: Ayşe", (0, 0, 200, 30), True, True)]
    assert check_field_value_rule('Ad alanına "Ayşe" yaz', right_el)[0] is True

    # UIA değer sunmuyorsa (gerçek Windows UIA Edit adı gibi) veya form kapandıysa -> None.
    no_value_el = [UiElement(1, "Edit", "Ad", (0, 0, 200, 30), True, True)]
    assert check_field_value_rule('Ad alanına "Ayşe" yaz', no_value_el) == (None, "")
    assert check_field_value_rule('Ad alanına "Ayşe" yaz', []) == (None, "")

    # Parola alanına asla dokunulmaz.
    pw_el = [UiElement(1, "Edit", "<parola>", (0, 0, 200, 30), True, True)]
    assert check_field_value_rule('"<parola>" alanına "x" yaz', pw_el) == (None, "")


# --- 3. ComputerSession._verify entegrasyonu ve düzeltme turu ----------------------------


class _UiaElementsBackend(FakeBackend):
    """Sabit/dinamik UIA öğe listesi dönen sahte arka uç."""

    def __init__(self, elements: list[UiElement]) -> None:
        super().__init__(size=(800, 600))
        self.elements = list(elements)

    def ui_elements(self, hwnd: int) -> list[UiElement]:
        return list(self.elements)

    def vision_elements(self, hwnd: int, start_id: int) -> list[UiElement]:
        return []


def _uia_env(
    elements: list[UiElement],
    *contents: str,
    verify_retry: bool = False,
) -> tuple[Env, _UiaElementsBackend]:
    backend = _UiaElementsBackend(elements)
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


async def test_session_unchanged_toggle_veto_and_verify_retry_recovery_on_pc_sekme() -> None:
    """pc_sekme: model yanlışlıkla 'Anlık bildirimler' kutusunu da kapatır, 4B doğrulayıcı
    yanlışlıkla evet der; kural vetosu reddeder, düzeltme turu somut nedeni alır ve düzeltir."""
    app = sim._settings_tabs()
    audit = Audit()
    clock = Clock()

    class _Spy:
        def __init__(self, *items: str) -> None:
            self._inner = ScriptedVision(*items)
            self.seen: list[list[Message]] = []

        async def complete(
            self, messages: list[Message], tools: list[Any], *, timeout: float
        ) -> Completion:
            self.seen.append(list(messages))
            return await self._inner.complete(messages, tools, timeout=timeout)

    # general: [1] Genel, [2] Bildirimler, [3] Açılışta başlat
    # notify:  [1] Genel, [2] Bildirimler, [3] E-posta bildirimleri,
    #          [4] Anlık bildirimler, [5] Kaydet
    provider = _Spy(
        act(type="click_element", element=2, reason="Bildirimler sekmesine geç"),
        act(type="click_element", element=3, reason="E-posta bildirimlerini kapat"),
        act(type="click_element", element=4, reason="Yanlışlıkla anlık bildirimlere tıkla"),
        act(type="click_element", element=5, reason="Kaydet"),
        DONE,
        YES,  # 4B doğrulayıcı yanlışlıkla "evet" der -> kural vetosu yakalar!
        act(type="click_element", element=4, reason="Anlık bildirimleri geri aç"),
        act(type="click_element", element=5, reason="Tekrar kaydet"),
        DONE,
        YES,
    )
    session = ComputerSession(
        provider=provider,
        backend=sim.SimBackend(app),
        approve=lambda *_: True,
        audit=audit,
        config=ComputerUseConfig(
            enabled=True,
            model="m",
            mode="auto",
            observation="uia",
            step_delay_seconds=0,
            verify_retry=True,
        ),
        own_pid=OWN_PID,
        stop=threading.Event(),
        on_step=lambda _line: None,
        provider_timeout=15.0,
        clock=clock,
        sleep=clock.sleep,
    )
    goal = sim.SCENARIOS[5].goal  # pc_sekme
    result = await session.run(goal, "t-sekme-veto", None)

    assert result.reason == "done" and result.verified is True
    assert sim.SCENARIOS[5].success(app, result.summary)

    verifies = audit.named("computer_verify")
    assert len(verifies) == 2
    assert verifies[0]["verified"] is False
    assert verifies[0]["os_check"] == "contradiction"
    assert "Anlık bildirimler" in verifies[0]["evidence"]
    assert "işaretli → işaretsiz" in verifies[0]["evidence"]
    assert verifies[1]["verified"] is True

    retries = audit.named("computer_verify_retry")
    assert len(retries) == 1
    assert "Anlık bildirimler" in retries[0]["evidence"]
    # Düzeltme turundaki yürütücü istemi somut veto nedenini gördü.
    retry_prompt = "\n".join(str(m.content) for m in provider.seen[6])
    assert "Doğrulama başarısız" in retry_prompt
    assert "Anlık bildirimler" in retry_prompt


async def test_session_field_value_uia_mismatch_vetoes_and_match_passes() -> None:
    wrong_el = [UiElement(1, "Edit", "Ad: Fatma", (10, 10, 200, 30), True, True)]
    env_bad, _ = _uia_env(wrong_el, DONE, YES)
    res_bad = await env_bad.run('Ad alanına "Ayşe" yaz')
    assert res_bad.verified is False
    assert "Ad" in res_bad.evidence
    assert env_bad.audit.named("computer_verify")[0]["os_check"] == "contradiction"
    assert "Fatma" not in repr(env_bad.audit.events)

    right_el = [UiElement(1, "Edit", "Ad: Ayşe", (10, 10, 200, 30), True, True)]
    env_ok, _ = _uia_env(right_el, DONE, YES)
    res_ok = await env_ok.run('Ad alanına "Ayşe" yaz')
    assert res_ok.verified is True


async def test_os_check_vetoes_when_typed_value_differs_from_quoted_goal() -> None:
    class _SelectiveFocusBackend(FakeBackend):
        def __init__(self, actual: str) -> None:
            super().__init__()
            self.actual = actual

        def focused_value_contains(self, expected: str, timeout: float) -> bool | None:
            self.uia_asked.append(expected)
            return expected in self.actual

    backend = _SelectiveFocusBackend("Fatma")
    config = ComputerUseConfig(
        observation="screen", enabled=True, model="m", step_delay_seconds=0, verify_retry=False
    )
    env = Env(act(type="type", text="Fatma"), DONE, YES, backend=backend, config=config)
    result = await env.run('Ad alanına "Ayşe" yaz')

    assert result.verified is False
    assert "hedefteki beklenen metin bulunamadı" in result.evidence
    assert env.audit.named("computer_verify")[0]["os_check"] == "contradiction"
    assert backend.uia_asked == ["Fatma", "Ayşe"]
    assert "Fatma" not in repr(env.audit.events)
    assert "Ayşe" not in repr(env.audit.events)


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
