"""media_control aracı: medya tuşları ve Spotify araması.

Windows'a dokunulmaz; gönderici ve açıcı sahte nesnelerle değiştirilir.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any
from urllib.parse import quote

import pytest
from pydantic import ValidationError

from artemis.brain.light_mode import route_groups, route_tools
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

    def media_session(self, action: str, target: str) -> SystemOutcome:
        self.calls.append(("session", action, target))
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
    assert service.calls == [("session", "next", "auto")]


async def test_media_control_passes_target(tmp_path: Path) -> None:
    service = FakeService(SystemOutcome("ok", "Spotify: duraklatıldı."))
    gate, context = env(tmp_path, service)
    result = await gate.dispatch(
        call("media_control", action="play_pause", target="music"), context, TurnState(), never
    )
    assert result.success is True
    assert service.calls == [("session", "play_pause", "music")]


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


@pytest.mark.parametrize(
    "text",
    ["müziği devam ettir", "videoyu devam ettir", "muzigi duraklat", "videoyu başlat",
     "videoyu oynat", "sıradaki parçaya geç"],
)
def test_more_media_requests_route_to_system_media(text: str) -> None:
    assert "system_media" in route_groups(text)


@pytest.mark.parametrize(
    ("text", "target"),
    [
        ("müziği duraklat", "music"),
        ("şarkıyı geç", "music"),
        ("sarkiyi gec", "music"),
        ("Spotify'ı durdur", "music"),
        ("videoyu durdur", "video"),
        ("YouTube'u duraklat", "video"),
        ("diziyi devam ettir", "video"),
        ("duraklat", "auto"),
        ("müzik videosunu durdur", "auto"),
    ],
)
async def test_media_target_comes_from_user_text_when_model_leaves_auto(
    tmp_path: Path, text: str, target: str
) -> None:
    service = FakeService(SystemOutcome("ok", "Tamam."))
    gate, context = env(tmp_path, service)
    context.user_text = text
    await gate.dispatch(call("media_control", action="next"), context, TurnState(), never)
    assert service.calls[0][2] == target


@pytest.mark.parametrize(
    ("text", "chosen", "expected"),
    [("müziği duraklat", "video", "music"), ("duraklat", "music", "auto")],
)
async def test_user_text_target_wins_over_model_guess(
    tmp_path: Path, text: str, chosen: str, expected: str
) -> None:
    # Kullanıcı hedef söylemediyse model tahminiyle kaynak seçilmez; servis auto'da
    # birden çok çalan varsa hiçbir şey yapmaz ve sorar (bench media_ambiguous_pause_asks).
    service = FakeService(SystemOutcome("ok", "Tamam."))
    gate, context = env(tmp_path, service)
    context.user_text = text
    await gate.dispatch(
        call("media_control", action="play_pause", target=chosen), context, TurnState(), never
    )
    assert service.calls == [("session", "pause", expected)]


@pytest.mark.parametrize(
    ("text", "chosen", "expected"),
    [
        ("müziği duraklat", "play_pause", "pause"),
        ("şarkıyı durdur", "stop", "pause"),
        ("şarkıyı başlat", "play_pause", "play"),
        ("müziği devam ettir", "next", "play"),
        ("sonraki şarkıya geç", "play_pause", "next"),
        ("önceki şarkı", "next", "previous"),
        ("müziği durdur ve sonrakine geç", "next", "next"),  # iki niyet: modelinki kalır
        ("bir şey yap", "play_pause", "play_pause"),
    ],
)
async def test_media_action_comes_from_user_text(
    tmp_path: Path, text: str, chosen: str, expected: str
) -> None:
    service = FakeService(SystemOutcome("ok", "Tamam."))
    gate, context = env(tmp_path, service)
    context.user_text = text
    await gate.dispatch(call("media_control", action=chosen), context, TurnState(), never)
    assert service.calls[0][1] == expected


async def test_spotify_search_is_not_rewritten_by_intent(tmp_path: Path) -> None:
    service = FakeService(SystemOutcome("sent", "Arama açıldı."))
    gate, context = env(tmp_path, service)
    context.user_text = "spotify'dan tarkan başlat"
    await gate.dispatch(
        call("media_control", action="spotify_search", query="tarkan"), context, TurnState(), never
    )
    assert service.calls == [("spotify_search", "tarkan")]


async def test_media_control_approval_shows_normalized_action_and_target(tmp_path: Path) -> None:
    import json

    service = FakeService(SystemOutcome("ok", "Spotify duraklatıldı."))
    gate, context = env(tmp_path, service)
    context.user_text = "müziği duraklat"
    seen: list[tuple[str, dict[str, Any]]] = []

    def approve(name: str, arguments: dict[str, Any]) -> bool:
        seen.append((name, arguments))
        return True

    await gate.dispatch(
        call("media_control", action="play_pause", target="auto"),
        context,
        TurnState(tainted=True),
        approve,
    )
    assert seen == [
        ("media_control", {"action": "pause", "query": None, "target": "music", "position": None})
    ]
    assert service.calls == [("session", "pause", "music")]
    records = [
        json.loads(line)
        for line in (tmp_path / "audit.jsonl").read_text(encoding="utf-8").splitlines()
    ]
    dispatched = [r for r in records if r["event"] == "tool_dispatch"]
    assert dispatched[-1]["arguments"] == {
        "action": "pause", "query": None, "target": "music", "position": None
    }


async def test_media_control_execute_uses_only_validated_arguments(tmp_path: Path) -> None:
    from artemis.tools.plugins.system import MediaControl

    service = FakeService(SystemOutcome("ok", "Tamam."))
    _, context = env(tmp_path, service)
    context.user_text = "müziği duraklat"
    result = await MediaControl().execute(
        MediaArguments(action="play_pause", target="auto"), context
    )
    assert result.success is True
    assert service.calls == [("session", "play_pause", "auto")]


async def test_media_control_control_request_ignores_stale_user_text(tmp_path: Path) -> None:
    service = FakeService(SystemOutcome("ok", "Tamam."))
    gate, context = env(tmp_path, service)
    context.user_text = "müziği duraklat"
    context.control_request = True
    await gate.dispatch(
        call("media_control", action="next", target="auto"), context, TurnState(), never
    )
    assert service.calls == [("session", "next", "auto")]


async def test_routine_media_control_step_is_not_rewritten_by_user_text(tmp_path: Path) -> None:
    from artemis.config.settings import RoutinesConfig
    from artemis.proactive.routines import Routine, RoutineStep, RoutineStore

    service = FakeService(SystemOutcome("ok", "Spotify duraklatıldı."))
    config = Settings(
        workspace=tmp_path,
        state_dir=tmp_path / "state",
        audit_path=tmp_path / "audit.jsonl",
        routines=RoutinesConfig(enabled=True),
    )
    context = ToolContext(tmp_path, config, AuditLog(config.audit_path))
    context.services["system_control"] = service
    context.user_text = "videoyu başlat rutinini çalıştır"
    RoutineStore(config.state_dir / "routines.json").save(
        [
            Routine(
                name="işe başla",
                steps=[RoutineStep(tool="media_control", arguments={"action": "pause"})],
            )
        ]
    )
    gate = SafetyGate(discover_tools())
    result = await gate.dispatch(
        ToolCall(id="c", name="routine_run", arguments={"name": "işe başla"}),
        context,
        TurnState(),
        never,
    )
    assert result.success is True
    assert service.calls == [("session", "pause", "auto")]
    assert context.in_routine is False


@pytest.mark.parametrize(("action", "after", "message"), [
    ("pause", "Paused", "Spotify duraklatıldı."),
    ("play", "Playing", "Spotify devam ettirildi, şu an çalıyor."),
])
def test_media_session_explicit_play_pause(action: str, after: str, message: str) -> None:
    runner = FakeRunner(0, _payload(after=after))
    outcome = SystemControl(platform="win32", runner=runner).media_session(action, "music")
    assert outcome.status == "ok" and outcome.message == message
    assert runner.calls[0][1]["ARTEMIS_MEDIA_ACTION"] == action


def test_media_session_play_falls_back_to_play_pause_key() -> None:
    sent: list[int] = []
    control = SystemControl(platform="win32", runner=FakeRunner(4), key_sender=sent.append)
    assert control.media_session("pause", "auto").status == "sent"
    assert sent == [0xB3]


def test_calistir_does_not_route_to_system_media() -> None:
    assert "system_media" not in route_groups("testleri çalıştır")


class FakeRunner:
    """PowerShell yerine geçer: çıkış kodu ve stdout verir, ortamı kaydeder."""

    def __init__(self, returncode: int, stdout: str = "") -> None:
        self.returncode, self.stdout = returncode, stdout
        self.calls: list[tuple[list[str], dict[str, str]]] = []

    def __call__(self, command: list[str], **kwargs: Any) -> Any:
        import subprocess

        self.calls.append((command, kwargs["env"]))
        return subprocess.CompletedProcess(command, self.returncode, self.stdout, "")


def _payload(**values: object) -> str:
    import json

    base: dict[str, object] = {
        "app": "SpotifyAB.SpotifyMusic_zpdnekdrzrea0!Spotify",
        "before": "Playing",
        "after": "Paused",
        "accepted": True,
        "changed": True,
    }
    return json.dumps({**base, **values})


def test_media_session_verified_change_is_ok_and_values_go_to_env() -> None:
    runner = FakeRunner(0, _payload())
    outcome = SystemControl(platform="win32", runner=runner).media_session("play_pause", "music")
    assert outcome.status == "ok"
    assert outcome.message == "Spotify duraklatıldı."
    command, child_env = runner.calls[0]
    assert child_env["ARTEMIS_MEDIA_ACTION"] == "play_pause"
    assert child_env["ARTEMIS_MEDIA_TARGET"] == "music"
    assert "music" not in " ".join(command)


def test_media_session_unverified_is_sent_not_ok() -> None:
    runner = FakeRunner(0, _payload(app="Brave", changed=False, after="Playing"))
    outcome = SystemControl(platform="win32", runner=runner).media_session("next", "video")
    assert outcome.status == "sent"
    assert outcome.message.startswith("Brave:") and "doğrulanamadı" in outcome.message


def test_media_session_rejected_command_is_error() -> None:
    runner = FakeRunner(0, _payload(accepted=False, changed=False))
    outcome = SystemControl(platform="win32", runner=runner).media_session("next", "music")
    assert outcome.status == "error"


def test_media_session_ambiguous_auto_does_nothing_and_names_apps() -> None:
    runner = FakeRunner(9, '{"apps":["Brave","SpotifyAB.SpotifyMusic_x!Spotify"]}')
    sent: list[int] = []
    control = SystemControl(platform="win32", runner=runner, key_sender=sent.append)
    outcome = control.media_session("play_pause", "auto")
    assert outcome.status == "error"
    assert "Brave, Spotify" in outcome.message and "sor" in outcome.message
    assert sent == []  # belirsizlikte medya tuşuna da düşülmez


def test_media_session_no_session_is_error() -> None:
    outcome = SystemControl(platform="win32", runner=FakeRunner(5)).media_session(
        "next", "video"
    )
    assert outcome.status == "error" and "video" in outcome.message


def test_media_session_api_failure_falls_back_to_key_only_for_auto() -> None:
    sent: list[int] = []
    control = SystemControl(platform="win32", runner=FakeRunner(4), key_sender=sent.append)
    assert control.media_session("next", "auto").status == "sent"
    assert sent == [0xB0]
    # Hedefli komutta tuş yanlış oturuma gidebilir: geri düşülmez.
    assert control.media_session("next", "music").status == "error"
    assert sent == [0xB0]


def test_media_session_rejects_bad_input_and_non_windows() -> None:
    runner = FakeRunner(0, _payload())
    control = SystemControl(platform="win32", runner=runner)
    with pytest.raises(ValueError):
        control.media_session("shuffle", "auto")
    with pytest.raises(ValueError):
        control.media_session("next", "podcast")
    assert runner.calls == []
    off = SystemControl(platform="linux", runner=runner).media_session("next", "auto")
    assert off.status == "unavailable" and runner.calls == []


@pytest.mark.parametrize(("after", "status"), [(True, "ok"), (False, "sent")])
def test_media_seek_is_ok_only_when_position_verified(after: bool, status: str) -> None:
    runner = FakeRunner(0, _payload(changed=after))
    outcome = SystemControl(platform="win32", runner=runner).media_session("seek", "video", 210)
    assert outcome.status == status and "3:30" in outcome.message
    assert runner.calls[0][1]["ARTEMIS_MEDIA_SEEK"] == "210"


@pytest.mark.parametrize(
    ("code", "status"), [(7, "unavailable"), (8, "error"), (4, "error"), (5, "error")]
)
def test_media_seek_failures_are_honest_and_never_send_a_key(code: int, status: str) -> None:
    sent: list[int] = []
    control = SystemControl(platform="win32", runner=FakeRunner(code), key_sender=sent.append)
    assert control.media_session("seek", "auto", 210).status == status
    assert sent == []


def test_media_seek_needs_a_position() -> None:
    runner = FakeRunner(0, _payload())
    with pytest.raises(ValueError):
        SystemControl(platform="win32", runner=runner).media_session("seek", "auto")
    assert runner.calls == []


def test_media_seek_arguments_are_parsed_and_canonical() -> None:
    assert MediaArguments(action="seek", position="üç buçuk dakika").position == "3:30"
    assert MediaArguments(action="seek", position="3.30'dan 5.10'a kadar").position == "3:30-5:10"
    for bad in (None, "3", "10 saniye ileri"):
        with pytest.raises(ValidationError):
            MediaArguments(action="seek", position=bad)
    with pytest.raises(ValidationError):
        MediaArguments(action="pause", position="3:30")


async def test_media_seek_range_seeks_to_start_and_says_end_is_unsupported(
    tmp_path: Path,
) -> None:
    class Service(FakeService):
        def media_session(self, action: str, target: str, seek: int = -1) -> SystemOutcome:
            self.calls.append((action, target, seek))
            return self.outcome

    service = Service(SystemOutcome("ok", "Brave 3:30 konumuna sarıldı."))
    gate, context = env(tmp_path, service)
    context.user_text = "müziği duraklat"  # seek cümleden yeniden yorumlanmaz
    result = await gate.dispatch(
        call("media_control", action="seek", position="3.30'dan 5.10'a"),
        context,
        TurnState(),
        never,
    )
    assert service.calls == [("seek", "auto", 210)]
    assert "desteklenmiyor" in result.message and "5:10" in result.message


@pytest.mark.parametrize(
    "text",
    ["videoyu 3. dakikaya sar", "videoyu 3.30'a sar", "youtube videosunda 3:30'dan oynat",
     "seek the video to 3:30"],
)
def test_seek_requests_route_to_media_not_computer_use(text: str) -> None:
    names = route_tools(text)
    assert names is not None
    assert "media_control" in names and "computer_use" not in names


def test_relative_seek_keeps_the_screen_path() -> None:
    assert "screen_computer" in route_groups("videoyu 10 saniye ileri sar")
