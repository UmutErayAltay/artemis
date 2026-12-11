"""media_control aracı: medya tuşları ve Spotify araması.

Windows'a dokunulmaz; gönderici ve açıcı sahte nesnelerle değiştirilir.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any
from urllib.parse import quote

import pytest
from pydantic import ValidationError

from artemis.brain.light_mode import route_groups
from artemis.brain.models import ToolCall
from artemis.config.settings import Settings
from artemis.safety.audit import AuditLog
from artemis.safety.gate import SafetyGate, TurnState
from artemis.tools.base import ToolContext
from artemis.tools.plugins.system import MediaArguments
from artemis.tools.registry import discover_tools
from artemis.tools.system_control import SystemControl, SystemOutcome

_MEDIA_KEYS: dict[str, int] = {
    "play_pause": 0xB3,
    "next": 0xB0,
    "previous": 0xB1,
    "stop": 0xB2,
}


class FakeService:
    def __init__(self, outcome: SystemOutcome | None = None) -> None:
        self.outcome = outcome or SystemOutcome("sent", "Medya komutu gönderildi.")
        self.calls: list[tuple[Any, ...]] = []

    def media_key(self, action: str) -> SystemOutcome:
        self.calls.append(("media", action))
        return self.outcome

    def spotify_search(self, query: str) -> SystemOutcome:
        self.calls.append(("spotify_search", query))
        return self.outcome


def env(tmp_path: Path, service: FakeService) -> tuple[SafetyGate, ToolContext]:
    config = Settings(workspace=tmp_path)
    context = ToolContext(tmp_path, config, AuditLog(tmp_path / "audit.jsonl"))
    context.services["system_control"] = service
    return SafetyGate(discover_tools()), context


def never(name: str, arguments: dict[str, Any]) -> bool:
    pytest.fail("Onay sorulmamalıydı.")


def call(name: str, **arguments: Any) -> ToolCall:
    return ToolCall(id="c", name=name, arguments=arguments)


@pytest.mark.parametrize(("action", "expected_vk"), list(_MEDIA_KEYS.items()))
def test_media_key_sends_virtual_key_code(action: str, expected_vk: int) -> None:
    sent: list[int] = []
    control = SystemControl(platform="win32", key_sender=sent.append)
    outcome = control.media_key(action)
    assert outcome.status == "sent"
    assert sent == [expected_vk]
    assert "komut gönderildi" in outcome.message
    assert "doğrulanamadı" in outcome.message


@pytest.mark.parametrize("action", list(_MEDIA_KEYS))
def test_media_key_unavailable_off_windows(action: str) -> None:
    sent: list[int] = []
    control = SystemControl(platform="linux", key_sender=sent.append)
    outcome = control.media_key(action)
    assert outcome.status == "unavailable"
    assert sent == []


def test_media_key_rejects_unknown_action() -> None:
    sent: list[int] = []
    control = SystemControl(platform="win32", key_sender=sent.append)
    with pytest.raises(ValueError):
        control.media_key("shuffle")
    assert sent == []


def test_media_key_sender_error_is_reported() -> None:
    def failing_sender(vk: int) -> None:
        raise OSError(f"tuş gönderilemedi: {vk}")

    control = SystemControl(platform="win32", key_sender=failing_sender)
    outcome = control.media_key("next")
    assert outcome.status == "error"


def test_spotify_search_opens_quoted_uri() -> None:
    opened: list[str] = []
    control = SystemControl(platform="win32", uri_opener=opened.append)
    outcome = control.spotify_search("Tarkan Şımarık")
    assert outcome.status == "sent"
    assert opened == ["spotify:search:Tarkan%20%C5%9E%C4%B1mar%C4%B1k"]
    assert opened[0].startswith("spotify:search:")
    assert opened[0] == f"spotify:search:{quote('Tarkan Şımarık')}"
    assert "Tarkan Şımarık" in outcome.message
    assert "doğrulanamadı" in outcome.message


def test_spotify_search_strips_query() -> None:
    opened: list[str] = []
    control = SystemControl(platform="win32", uri_opener=opened.append)
    outcome = control.spotify_search("  Tarkan  ")
    assert outcome.status == "sent"
    assert opened == ["spotify:search:Tarkan"]
    assert "'Tarkan'" in outcome.message


@pytest.mark.parametrize("query", ["", "   ", "a" * 201])
def test_spotify_search_rejects_bad_query(query: str) -> None:
    opened: list[str] = []
    control = SystemControl(platform="win32", uri_opener=opened.append)
    with pytest.raises(ValueError):
        control.spotify_search(query)
    assert opened == []


def test_spotify_search_opener_error_is_reported() -> None:
    def failing_opener(uri: str) -> None:
        raise OSError(uri)

    control = SystemControl(platform="win32", uri_opener=failing_opener)
    outcome = control.spotify_search("Tarkan")
    assert outcome.status == "error"
    assert outcome.message == "Spotify açılamadı; uygulama kurulu olmayabilir."


def test_spotify_search_unavailable_off_windows() -> None:
    opened: list[str] = []
    control = SystemControl(platform="linux", uri_opener=opened.append)
    outcome = control.spotify_search("Tarkan")
    assert outcome.status == "unavailable"
    assert opened == []


def test_media_control_tool_is_registered() -> None:
    tool = discover_tools().get("media_control")
    assert tool is not None
    assert getattr(tool, "auto_mode_ok", False) is False
    assert tool.outbound is True


def test_media_arguments_query_rules() -> None:
    with pytest.raises(ValidationError):
        MediaArguments(action="spotify_search")
    with pytest.raises(ValidationError):
        MediaArguments(action="spotify_search", query="   ")
    with pytest.raises(ValidationError):
        MediaArguments(action="spotify_search", query="a" * 201)
    with pytest.raises(ValidationError):
        MediaArguments(action="next", query="Tarkan")
    assert MediaArguments(action="next").query is None
    assert MediaArguments(action="spotify_search", query="Tarkan").query == "Tarkan"


async def test_media_control_sent_is_not_success(tmp_path: Path) -> None:
    outcome = SystemOutcome("sent", "Sonraki parça komutu gönderildi.")
    service = FakeService(outcome)
    gate, context = env(tmp_path, service)
    result = await gate.dispatch(
        call("media_control", action="next"), context, TurnState(), never
    )
    assert result.success is False
    assert result.status == "sent"
    assert result.message == outcome.message
    assert service.calls == [("media", "next")]


async def test_media_control_spotify_search_dispatches(tmp_path: Path) -> None:
    service = FakeService(SystemOutcome("sent", "Arama açıldı."))
    gate, context = env(tmp_path, service)
    result = await gate.dispatch(
        call("media_control", action="spotify_search", query="Tarkan"),
        context,
        TurnState(),
        never,
    )
    assert result.success is False
    assert result.status == "sent"
    assert service.calls == [("spotify_search", "Tarkan")]


@pytest.mark.parametrize(
    "text",
    ["müziği durdur", "sonraki şarkıya geç", "Spotify'da Tarkan çal"],
)
def test_media_requests_route_to_system_media(text: str) -> None:
    assert "system_media" in route_groups(text)


def test_calistir_does_not_route_to_system_media() -> None:
    assert "system_media" not in route_groups("testleri çalıştır")
