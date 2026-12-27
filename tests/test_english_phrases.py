"""Günlük İngilizce sözler: tanınanlar ve izin/kip açmaması gerekenler (yalnız saf fonksiyonlar)."""

from __future__ import annotations

import pytest

from artemis.brain.light_mode import ambiguous_target, route_groups
from artemis.brain.strict_rules import grants_contact, wants_playback
from artemis.channels.steering import _NO, _OPEN_EN, _YES, is_noise, read_command, split_screen
from artemis.channels.voice.audio_routing import continuous_toggle
from artemis.computer.draw_request import drawing_request
from artemis.computer.verify_rules import parse_toggle_intents
from artemis.computer.work_window import in_turkish, is_placement
from artemis.tools.media_time import parse_time_range
from artemis.tools.open_targets import site_asked


@pytest.mark.parametrize("text", [
    "turn computer mode on", "turn on computer mode", "take control", "computer mode on",
    "switch on computer mode", "enable computer mode",
])
def test_computer_mode_on(text: str) -> None:
    assert read_command(text, False) == ("on", "")


@pytest.mark.parametrize(("text", "kind"), [
    ("computer mode off", "off"), ("turn off computer mode", "off"),
    ("turn computer mode off", "off"), ("disable computer mode", "off"),
    ("abort", "stop"), ("forget it", "stop"), ("cancel that", "stop"),
    ("stop the music", "act"), ("forget it and open notepad", "act"),
])
def test_computer_mode_close_and_stop(text: str, kind: str) -> None:
    command = read_command(text, True)
    assert command is not None and command[0] == kind


@pytest.mark.parametrize(("text", "yes", "no"), [
    ("of course", True, False), ("go ahead", True, False),
    ("not now", False, True), ("no thanks", False, True),
    ("of course not", False, False), ("don't go ahead", False, False),
])
def test_yes_no(text: str, yes: bool, no: bool) -> None:
    assert (bool(_YES.fullmatch(text)), bool(_NO.fullmatch(text))) == (yes, no)


@pytest.mark.parametrize("text", [
    "2nd screen", "second monitor", "other screen", "use the 2nd screen",
])
def test_screen_choice(text: str) -> None:
    assert split_screen(text) == (text, "")


@pytest.mark.parametrize("text", ["second screen is broken", "the other screen flickers"])
def test_screen_talk_is_not_a_choice(text: str) -> None:
    assert split_screen(text) is None


@pytest.mark.parametrize(("text", "turkish"), [
    ("move Brave to the 2nd screen", "Brave'i 2nd ekrana al"),
    ("move it to the second monitor", "bunu second ekrana al"),
    ("send this window to the other screen", "bunu other ekrana al"),
])
def test_move_window(text: str, turkish: str) -> None:
    assert in_turkish(text) == turkish and is_placement(text)


@pytest.mark.parametrize("text", ["open Spotify for me", "launch Spotify please"])
def test_open_app_name(text: str) -> None:
    found = _OPEN_EN.match(text)
    assert found is not None and found["name"] == "Spotify"


@pytest.mark.parametrize(("text", "group"), [
    ("what's the weather today", "web"), ("wake me at 7", "reminders_calendar_mail"),
    ("turn it up", "system_media"), ("turn it down", "system_media"),
    ("draw a cat", "screen_computer"),
])
def test_light_routing(text: str, group: str) -> None:
    assert group in route_groups(text)


@pytest.mark.parametrize("text", ["delete that one", "delete it", "remove this"])
def test_ambiguous_delete(text: str) -> None:
    assert ambiguous_target(text)


def test_named_delete_is_not_ambiguous() -> None:
    assert not ambiguous_target("delete that one report.txt")


@pytest.mark.parametrize("text", ["email Bob", "email Bob that I'm late", "please email my boss"])
def test_email_is_contact(text: str) -> None:
    assert grants_contact(text)


@pytest.mark.parametrize("text", [
    "email settings", "open my email", "don't email Bob", "do not email Bob",
    "never email Bob", "read the email from Bob", "did you email Bob?", "email is down",
])
def test_email_is_not_contact(text: str) -> None:
    assert not grants_contact(text)


@pytest.mark.parametrize(("text", "wanted"), [
    ("start the video", True), ("play the video", True), ("don't play the video", False),
    ("do not start the video", False), ("never play that video", False),
    ("go to the start of the video", False),
])
def test_playback(text: str, wanted: bool) -> None:
    assert wants_playback(text) is wanted


@pytest.mark.parametrize(("text", "target", "polarity"), [
    ("turn on dark mode", "dark mode", "on"), ("disable notifications", "notifications", "off"),
    ("switch the bluetooth toggle off", "bluetooth", "off"),
])
def test_toggle(text: str, target: str, polarity: str) -> None:
    (intent,) = parse_toggle_intents(text)
    assert (intent.target, intent.polarity) == (target, polarity)


@pytest.mark.parametrize("text", [
    "don't turn off wifi", "turn it up", "turn off wifi and bluetooth", "should I enable wifi?",
])
def test_no_toggle(text: str) -> None:
    assert parse_toggle_intents(text) == ()


@pytest.mark.parametrize(("text", "site"), [
    ("open youtube", "youtube"), ("launch gmail please", "gmail"),
    ("open youtube for me", "youtube"),
])
def test_site(text: str, site: str) -> None:
    found = site_asked(text)
    assert found is not None and found[0] == site


@pytest.mark.parametrize("text", [
    "don't open youtube", "open youtube video", "open google chrome", "how do I open youtube",
])
def test_not_a_site(text: str) -> None:
    assert site_asked(text) is None


@pytest.mark.parametrize(("text", "expected"), [
    ("artemis continuous listening on", True), ("artemis turn on continuous listening", True),
    ("artemis stop continuous listening", False), ("continuous listening off", False),
    ("turn off continuous listening please", False), ("continuous listening on", None),
    ("artemis don't turn on continuous listening", None), ("artemis stop listening", None),
])
def test_continuous(text: str, expected: bool | None) -> None:
    assert continuous_toggle(
        text, "artemis", awaiting_followup=False, followup_active=False
    ) is expected


@pytest.mark.parametrize(("text", "noise"), [
    ("um", True), ("uh", True), ("got it", True), ("okay", True),
    ("got it open notepad", False),
])
def test_noise(text: str, noise: bool) -> None:
    assert is_noise(text) is noise


@pytest.mark.parametrize("text", ["paint a cat", "sketch a cat", "draw a cat"])
def test_drawing(text: str) -> None:
    request = drawing_request(text)
    assert request is not None and request.subject == "cat"


@pytest.mark.parametrize("text", ["open paint", "paint the wall", "don't paint a cat"])
def test_not_drawing(text: str) -> None:
    assert drawing_request(text) is None


@pytest.mark.parametrize(("text", "seconds"), [
    ("ninety seconds", 90), ("half an hour", 1800), ("an hour and a half", 5400),
])
def test_duration(text: str, seconds: int) -> None:
    assert parse_time_range(text) == (seconds, None)
