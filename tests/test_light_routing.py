"""Hafif kip niyet yönlendirmesi ve araç grupları (ADR 0092)."""

from __future__ import annotations

import pytest

from artemis.brain.light_mode import (
    _AMBIGUOUS_BLOCKED_TOOLS,
    ALWAYS_TOOLS,
    DESTRUCTIVE_TOOLS,
    MAX_NARROWED_TOOLS,
    TOOL_GROUPS,
    route_groups,
    route_tools,
)
from artemis.tools.registry import discover_tools


def test_every_registered_tool_belongs_to_exactly_one_group() -> None:
    registered = {d.name for d in discover_tools().definitions()}
    grouped = [name for names in TOOL_GROUPS.values() for name in names]
    assert len(grouped) == len(set(grouped)), "bir araç iki grupta"
    assert set(grouped) == registered, (
        f"grupsuz: {registered - set(grouped)}, kayıtsız: {set(grouped) - registered}"
    )


@pytest.mark.parametrize(
    ("text", "group"),
    [
        ("notlar.txt dosyasını oku", "files"),
        ("masaüstündeki klasörü listele", "files"),
        ("rename the file report.pdf", "files"),
        ("Spotify'ı aç", "apps_windows"),
        ("Chrome penceresini küçült", "apps_windows"),
        ("yarın 9'da beni hatırlat", "reminders_calendar_mail"),
        ("do I have a meeting today", "reminders_calendar_mail"),
        ("okunmamış mailleri göster", "reminders_calendar_mail"),
        ("sesi kıs", "system_media"),
        ("bilgisayarı kapat", "system_media"),
        ("what time is it", "system_media"),
        ("notlarımda ara", "notes_memory"),
        ("bundan sonra kısa yanıt ver", "memory_admin"),
        ("ekranda ne yazıyor", "screen_computer"),
        ("artemis projesine iş yaptır", "code_agent"),
        ("bu konuyu araştır", "routines_research"),
        ("telegram'dan bildirim gönder", "messages"),
        ("search the web for cats", "web"),
        ("İNDİRİLENLER klasörü", "files"),  # Türkçe büyük İ
        ("OPEN the FILE", "files"),  # İngilizce büyük I
    ],
)
def test_routing_examples(text: str, group: str) -> None:
    assert group in route_groups(text)


def test_routing_narrows_and_adds_current_time() -> None:
    names = route_tools("notlar.txt dosyasını oku")
    assert names is not None
    assert names == (TOOL_GROUPS["files"] | ALWAYS_TOOLS) - DESTRUCTIVE_TOOLS
    assert len(names) <= MAX_NARROWED_TOOLS


@pytest.mark.parametrize("text", ["merhaba nasılsın", "tell me a joke", "", "nasıl gidiyor"])
def test_no_match_means_minimal_set(text: str) -> None:
    assert route_tools(text) == set(ALWAYS_TOOLS)


def test_big_union_means_full_set() -> None:
    text = "dosyayı mail ile gönder, takvime ekle, kodu commit et, telegram'a bildir, sesi kıs"
    assert len(route_groups(text)) >= 4
    assert route_tools(text) is None


@pytest.mark.parametrize("text", ["masaüstündeki plan.txt'yi özetle", "plan.txt'yi taşı"])
def test_no_destructive_tool_without_intent(text: str) -> None:
    names = route_tools(text)
    assert names is not None and "delete_file" not in names
    assert {"read_file", "move_file"} <= names


@pytest.mark.parametrize(
    "text", ["plan.txt'yi sil", "eski logları temizle", "dosyayı SİL", "delete plan.txt",
             "klasörü boşalt", "dosyayı kaldır", "wipe the folder"],
)
def test_destructive_tool_offered_with_intent(text: str) -> None:
    names = route_tools(text)
    assert names is None or "delete_file" in names  # None: tam set


@pytest.mark.parametrize("text", ["eski logları temizle", "çöpü boşalt", "şunu sil"])
def test_unmatched_destructive_intent_routes_to_files_under_cap(text: str) -> None:
    assert route_groups(text) == ["files"]
    names = route_tools(text)
    assert names is not None
    assert len(names) <= MAX_NARROWED_TOOLS
    assert {"delete_file", "list_files"} | ALWAYS_TOOLS <= names


# (araç, niyetli metin, niyetsiz metin): ikisi de aynı gruba yönlenir.
_DESTRUCTIVE_CASES = [
    ("delete_file", "plan.txt dosyasını sil", "plan.txt dosyasını oku"),
    ("memory_forget", "notlarımdan bunu unut", "notlarımı ara"),
    ("memory_rule_remove", "kuralı kaldır", "kuralı göster"),
    ("routine_delete", "rutini sil", "rutini listele"),
    ("app_alias_forget", "uygulama takma adını sil", "uygulama aç"),
    ("code_agent_discard", "kod taslak discard et", "kod taslak göster"),
    ("code_agent_clear_finished", "bitmiş ajanları temizle", "ajanları listele"),
    ("reminder_cancel", "hatırlatmayı iptal et", "hatırlatmaları göster"),
    ("reminder_cancel", "hatırlatmayı iptal etsene", "hatırlatmaları göster"),
    ("reminder_cancel", "hatırlatmadan vazgeç", "hatırlatmaları göster"),
    ("reminder_cancel", "cancel the reminder", "list the reminders"),
    ("memory_change_undo", "bundan geri al", "bundan sonra kısa yanıt ver"),
    ("memory_change_undo", "undo the rule", "show the rule"),
]


@pytest.mark.parametrize(("tool", "with_intent", "without"), _DESTRUCTIVE_CASES)
def test_each_destructive_tool_gated_by_intent(tool: str, with_intent: str, without: str) -> None:
    names = route_tools(with_intent)
    assert names is not None and tool in names
    names = route_tools(without)
    assert names is None or tool not in names


def test_destructive_names_are_registered_tools() -> None:
    registered = {d.name for d in discover_tools().definitions()}
    assert registered >= DESTRUCTIVE_TOOLS


@pytest.mark.parametrize(
    "text",
    [
        "geri al",
        "geri alır mısın",
        "geri alsana",
        "geri alma",
        "geri almak istiyorum",
        "geri alın",
        "geri alacak",
        "son değişikliği geri al",
        "son kuralı geri   al",
        "GERİ ALIR MISIN",
        "undo",
        "UNDO",
    ],
)
def test_undo_routing_matches_valid_turkish_and_english_forms(text: str) -> None:
    assert "memory_admin" in route_groups(text)
    names = route_tools(text)
    assert names is not None and "memory_change_undo" in names


@pytest.mark.parametrize(
    "text",
    [
        "geri alışveriş",
        "geri alan",
        "geri alanı",
        "geri alıcı",
        "geri aldım",
        "geri alman",
        "undone",
        "xgeri al",
    ],
)
def test_undo_routing_rejects_unrelated_words(text: str) -> None:
    assert "memory_admin" not in route_groups(text)


@pytest.mark.parametrize(
    ("text", "tool"),
    [
        ("kural için geri alışveriş listesi", "memory_change_undo"),
        ("kuralı geri alan kişi", "memory_change_undo"),
        ("kuralı geri aldım", "memory_change_undo"),
        ("rule is undone", "memory_change_undo"),
        ("dosyayı geri alanı göster", "delete_file"),
    ],
)
def test_undo_false_positives_do_not_expose_destructive_tools(text: str, tool: str) -> None:
    names = route_tools(text)
    assert names is not None and tool not in names


@pytest.mark.parametrize(
    ("text", "expected_tools"),
    [
        (
            "içinde ACİL geçen raporları acil klasörüne taşı, diğerlerine dokunma.",
            {"read_file", "move_file", "create_directory"},
        ),
        ("rapor.txt'yi oku", {"read_file"}),
        (
            "rapor.txt'nin aynı içerikle bir kopyasını yedek klasöründe oluştur",
            {"copy_file", "create_directory"},
        ),
    ],
)
def test_file_tasks_with_rapor_do_not_widen_to_research(
    text: str, expected_tools: set[str]
) -> None:
    assert route_groups(text) == ["files"]
    names = route_tools(text)
    assert names is not None
    assert len(names) <= MAX_NARROWED_TOOLS
    assert "delete_file" not in names
    assert expected_tools <= names


def test_report_pdf_does_not_trigger_routines_research() -> None:
    groups = route_groups("rename the file report.pdf")
    assert "files" in groups
    assert "routines_research" not in groups


@pytest.mark.parametrize(
    "text",
    [
        "araştırma raporunu göster",
        "bu konuyu araştır",
        "rutini listele",
        "show research report",
    ],
)
def test_routines_research_still_routes_for_research_and_routines(text: str) -> None:
    assert "routines_research" in route_groups(text)


@pytest.mark.parametrize("text", [
    "eski.txt dosyasını geri dönüşüm kutusuna gönder", "plan.txt'yi çöp kutusuna at",
    "eski.txt dosyasini geri donusum kutusuna tasi", "move plan.txt to the recycle bin",
])
def test_recycle_bin_request_offers_delete_file(text: str) -> None:
    names = route_tools(text)
    assert names is not None and "delete_file" in names


@pytest.mark.parametrize("text", [
    "gundem.txt içindeki toplantı bilgisini özetle", "notlar.txt'deki toplantı saatini söyle",
])
def test_file_content_noun_does_not_open_other_groups(text: str) -> None:
    assert route_groups(text) == ["files"]


def test_file_content_noun_keeps_the_real_second_target() -> None:
    groups = route_groups("notlar.txt'deki toplantıyı takvime ekle")
    assert {"files", "reminders_calendar_mail"} <= set(groups)


def test_open_work_and_name_correction_get_their_tools() -> None:
    assert "memory_open_work" in (route_tools("Açık işimiz var mı?") or set())
    names = route_tools("Brave'i kastettim, bunu hatırla.")
    assert names is None or "app_alias_remember" in names
    assert route_groups("bunu açık ve kısa anlat") == []


@pytest.mark.parametrize(
    ("text", "tool"),
    [
        ("bilgisayarın işlemcisi ne, bi bak", "system_info"),
        ("bugün euro kaç lira bir bak", "web_search"),
        ("ankarada yarın yağmur var mı araştır", "web_search"),
        ("galatasaray maçı saat kaçta", "web_search"),
        ("vs codeu aç sonra spotifyı da aç", "open_application"),
    ],
)
def test_everyday_requests_get_their_tool(text: str, tool: str) -> None:
    # Gerçek kullanım kümesinde (2026-12-19) bu istekler yalnız saat aracıyla ya da tam setle
    # gidiyordu; küçük model işi yapamıyor ya da uyduruyordu.
    names = route_tools(text)
    assert names is not None and tool in names


def test_chat_app_and_acip_routing() -> None:
    groups = route_groups("whatsapp ta memedolozano sohbetini açıp, görüntülü ara")
    assert {"apps_windows", "screen_computer"} <= set(groups)

    groups_enter = route_groups("memedolozano yazan sohbete gir whatsapp ta")
    assert "screen_computer" in groups_enter
    names_enter = route_tools("memedolozano yazan sohbete gir whatsapp ta")
    assert names_enter is not None
    assert {"computer_use", "window_list", "window_control"} <= names_enter

    assert route_tools("sohbet edelim") == set(ALWAYS_TOOLS)


@pytest.mark.parametrize(
    "text",
    [
        "köpekler hakkında araştırma yap",
        "kopekler hakkinda arastirma yap",
        "Anadolu rock tarihi hakkında araştırma yapar mısın",
    ],
)
def test_deep_research_routes_to_research_start_without_web_search(text: str) -> None:
    groups = route_groups(text)
    assert "routines_research" in groups
    assert "web" not in groups
    names = route_tools(text)
    assert names is not None
    assert "research_start" in names
    assert "web_search" not in names


@pytest.mark.parametrize(
    "text",
    [
        "ankarada yarın yağmur var mı araştır",
        "bugün euro kaç lira bir bak",
    ],
)
def test_quick_fact_queries_keep_web_search(text: str) -> None:
    names = route_tools(text)
    assert names is not None and "web_search" in names


@pytest.mark.parametrize(
    "text",
    [
        "proje klasörü oluştur",
        "Projeler adlı klasör oluştur.",
        "notlar klasöründe içinde 'Haftalık plan' yazan plan.txt oluştur",
        "create a folder named project",
        "posta.eml dosyasındaki maili özetle.",
        "Ekim planı yazan takvim.txt dosyası artık lazım değil, silebilirsin.",
        "toplanti.txt'de toplantı hangi gün yazıyor?",
        "taslak.md diye bir dosya aç, içine tam olarak 'Çarşamba toplantısı hazır' yaz.",
    ],
)
def test_folder_names_stems_and_file_open_stay_in_files(text: str) -> None:
    assert route_groups(text) == ["files"]
    assert route_tools(text) is not None


@pytest.mark.parametrize(
    "text",
    [
        "Kişisel/tercihler.md notumu oku, sonra sonuna aynen şunu ekle: Yarın 10:00 diş randevusu.",
        "Projeler/yapilacak.md notumu oku, sonra sonuna aynen şunu ekle: Cuma günü sunum provası.",
        "Kaynaklar/tarif.md notumu özetle.",
    ],
)
def test_vault_note_paths_and_literal_append_stay_in_notes_memory(text: str) -> None:
    assert route_groups(text) == ["notes_memory"]
    assert route_tools(text) is not None


def test_notunda_declension_routes_vault_and_file_without_overflow() -> None:
    text = "Kişisel/okuma.md notunda hangi kitap yazıyor? Adını kitap.txt dosyasına yaz."
    assert set(route_groups(text)) == {"files", "notes_memory"}
    names = route_tools(text)
    assert names is not None
    assert {"vault_read_note", "create_file"} <= names


def test_english_negation_does_not_trigger_notes_memory() -> None:
    text = "Create the folder backup, copy invoice.txt into it and do not touch other files."
    assert "notes_memory" not in route_groups(text)


def test_memory_edit_fits_the_narrowed_set_and_the_ambiguous_guard() -> None:
    # Yeni araç "dosya + not" isteğini sınırın üstüne itip küçük modele bütün araçları açıyordu.
    assert route_tools("hafızandaki dosya notunu sil") is not None
    assert {"memory_edit", "memory_forget"} <= _AMBIGUOUS_BLOCKED_TOOLS
