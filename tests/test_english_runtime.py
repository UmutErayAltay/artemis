"""İngilizce kipte çalışma anı iletileri, bilgisayar istemleri ve riskli sözler."""

from __future__ import annotations

from collections.abc import Iterator

import pytest

from artemis import i18n
from artemis.brain.strict_rules import grants_contact
from artemis.channels import steering
from artemis.channels.steering import needs_yes
from artemis.computer.actions import (
    COMPACT_ADDENDUM,
    SYSTEM_PROMPT,
    SYSTEM_PROMPT_UIA,
    UIA_ADDENDUM,
    VERIFY_PROMPT,
    VERIFY_PROMPT_UIA,
    in_user_language,
)
from artemis.computer.draw_request import drawing_request
from artemis.computer.planner import STRATEGIST_PROMPT

PROMPTS = (
    SYSTEM_PROMPT, SYSTEM_PROMPT_UIA, UIA_ADDENDUM, COMPACT_ADDENDUM,
    VERIFY_PROMPT, VERIFY_PROMPT_UIA, STRATEGIST_PROMPT,
)


@pytest.fixture
def english(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    entries = {
        "İşlem iptal edildi.": "The action was cancelled.",
        "Sunucu {n} saniye yanıt vermedi.": "The server did not respond for {n} seconds.",
        "Model sağlayıcısı yanıt veremedi: {error}": "The model provider failed: {error}",
        "{a}: {b}": "{a} = {b}",
        "Kopyalanan dosya: {name}": "Copied file: {name}",
        "Rapor": "Report",
    }
    monkeypatch.setattr(i18n, "_load_en_catalog", lambda: entries)
    i18n._template_patterns.cache_clear()
    i18n.set_language("en")
    yield
    i18n.set_language("tr")
    i18n._template_patterns.cache_clear()


def test_localize_translates_fixed_template_and_nested_messages(english: None) -> None:
    assert i18n.localize("İşlem iptal edildi.") == "The action was cancelled."
    assert (
        i18n.localize("Model sağlayıcısı yanıt veremedi: Sunucu 5 saniye yanıt vermedi.")
        == "The model provider failed: The server did not respond for 5 seconds."
    )
    # Kullanıcının verisi çevrilmez; bilinmeyen metin ve boş kalıp dokunulmadan geçer.
    assert i18n.localize("Kopyalanan dosya: Rapor") == "Copied file: Rapor"
    assert i18n.localize("Başlık: değer") == "Başlık: değer"
    lines = i18n.localize("Bilinmeyen\nİşlem iptal edildi.")
    assert lines == "Bilinmeyen\nThe action was cancelled."


def test_localize_leaves_turkish_mode_alone() -> None:
    assert i18n.localize("İşlem iptal edildi.") == "İşlem iptal edildi."


def test_computer_prompts_follow_language() -> None:
    assert [in_user_language(prompt) for prompt in PROMPTS] == list(PROMPTS)
    i18n.set_language("en")
    try:
        for prompt in PROMPTS:
            text = in_user_language(prompt)
            assert "Turkish" not in text
            for word in ("ıyorum", "merhaba", "yazıldı", "tamamlandı", "Arama kutusu", "durdu"):
                assert word not in text
            # Kodun ayrıştırdığı ekran etiketleri değişmez.
            assert text.count("Pencere öğeleri") == prompt.count("Pencere öğeleri")
            assert text.count("Ekran 1") == prompt.count("Ekran 1")
    finally:
        i18n.set_language("tr")


@pytest.mark.parametrize("said", [
    "publish the post", "share it", "place the order", "subscribe", "clear history",
    "clear my browsing history", "order me a pizza", "post it", "complete my order",
    "check out", "empty the recycle bin", "reset all settings", "uninstall Spotify",
])
def test_risky_english_words_ask_first(said: str) -> None:
    assert needs_yes(said)


@pytest.mark.parametrize("said", [
    "open the post office page", "clear the search box", "scroll down",
    "go to the third tab", "open the settings", "play the next episode",
])
def test_harmless_english_words_do_not_ask(said: str) -> None:
    assert not needs_yes(said)


def test_settings_tab_shows_ampersand() -> None:
    pytest.importorskip("PySide6")
    from PySide6.QtWidgets import QApplication, QTabWidget, QWidget

    from artemis.channels.desktop.page_kit import SettingsTabWidget

    app = QApplication.instance() or QApplication([])
    tabs = SettingsTabWidget()
    tabs.addTab(QWidget(), "Models & metrics")
    assert QTabWidget.tabText(tabs, 0) == "Models && metrics"
    assert tabs.tabText(0) == "Models & metrics" and app is not None


@pytest.mark.parametrize(
    "text",
    ["subscribe to this channel", "donate ten dollars", "publish the video", "place the order",
     "sign me up", "uninstall Discord", "wipe the browser cache", "empty the recycle bin"],
)
def test_risky_command_is_understood_and_asked(text: str) -> None:
    """Riskli söz komut sayılmazsa soru yerine "anlamadım" denirdi."""
    assert steering._COMMAND_EN.search(text) and needs_yes(text)


@pytest.mark.parametrize(
    "text",
    ["unsubscribe from this channel", "order pizza", "order two pizzas", "post comment",
     "deactivate my account", "cancel my subscription", "send money to Ali",
     "order toys", "order ink", "order office chairs", "cancel my Netflix premium subscription",
     "send Ali fifty dollars", "wire $50 to Ali", "look at the report and email Bob the numbers",
     "then email Bob the file", "open the report and email Bob the numbers",
     "find the invoice then email Bob the file", "send 1,000 dollars to Ali",
     "wire 12.50 euros to Ali", "send Ali's brother fifty dollars"],
)
def test_more_risky_commands_need_yes(text: str) -> None:
    assert needs_yes(text)


@pytest.mark.parametrize(
    "text",
    ["open sharepoint", "open the shared folder", "sort in ascending order", "sort in order",
     "order by date"],
)
def test_lookalikes_do_not_need_yes(text: str) -> None:
    assert not needs_yes(text)


@pytest.mark.parametrize(
    "text",
    ["check my calendar and email messages", "compare my phone and email history",
     "show my phone and email addresses", "don't open outlook and email Bob"],
)
def test_email_noun_does_not_grant_sending(text: str) -> None:
    assert not grants_contact(text)


@pytest.mark.parametrize(
    "text", ["sketch me an outline of my essay", "paint a picture of the market situation"]
)
def test_figurative_sketch_is_not_a_drawing(text: str) -> None:
    assert drawing_request(text) is None
