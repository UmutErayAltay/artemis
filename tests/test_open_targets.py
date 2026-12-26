""" "X'i aç": açık pencere öne gelir, site adı uygulama sanılmaz (2026-12-24)."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from artemis.config.settings import ComputerUseConfig, ModelConfig, Settings
from artemis.safety.audit import AuditLog
from artemis.tools.base import ToolContext, ToolResult
from artemis.tools.open_targets import about_a_page, open_window_for, site_asked
from artemis.tools.plugins import desktop
from artemis.tools.plugins.desktop import OpenApplication, OpenApplicationArguments
from artemis.tools.system_control import SystemOutcome, WindowInfo

BLANK = WindowInfo(1, "Yeni Sekme - Brave", "brave", False)
ANIME = WindowInfo(2, "One Piece 1088. Bölüm - AnimeciX - Brave", "brave", False)
NOTE = WindowInfo(3, "Adsız - Not Defteri", "notepad", True)


class Desk:
    """Sahte masaüstü + pencere servisi; çağrıları sırayla kaydeder."""

    def __init__(self, *windows: WindowInfo, focus: str = "ok") -> None:
        self.windows, self.focus, self.calls = windows, focus, list[tuple[str, Any]]()

    def open_application(self, executable: str) -> None:
        self.calls.append(("launch", executable))

    def open_browser(self, url: str) -> None:
        self.calls.append(("url", url))

    def list_windows(self) -> SystemOutcome:
        return SystemOutcome("ok", "", windows=self.windows)

    def control_window(self, window_id: int, action: str) -> SystemOutcome:
        self.calls.append((action, window_id))
        return SystemOutcome(self.focus, "")  # type: ignore[arg-type]


async def opened(tmp_path: Path, desk: Desk, name: str, text: str) -> ToolResult:
    model = ModelConfig(provider="ollama", model="m", input_per_million=0, output_per_million=0)
    settings = Settings(
        workspace=tmp_path, state_dir=tmp_path / "s", audit_path=tmp_path / "a.jsonl",
        applications={"brave": r"C:\Apps\brave.exe", "not defteri": "notepad.exe"},
        models={"m": model}, primary_model="m",
        computer_use=ComputerUseConfig(enabled=True, model="m"),
    )
    context = ToolContext(
        workspace=tmp_path, settings=settings, audit=AuditLog(settings.audit_path),
        services={"desktop": desk, "system_control": desk}, user_text=text,
    )
    return await OpenApplication().execute(OpenApplicationArguments(name=name), context)


async def test_open_app_is_focused_on_the_matching_window_not_relaunched(tmp_path: Path) -> None:
    desk = Desk(NOTE, BLANK, ANIME)
    result = await opened(tmp_path, desk, "brave", "brave de açık olan one piece sekmesini aç")
    assert result.success and desk.calls == [("focus", 2)]


@pytest.mark.parametrize(
    ("desk", "text"),
    [
        (Desk(NOTE), "brave'i aç"),
        (Desk(BLANK), "brave'de yeni pencere aç"),
        (Desk(BLANK, focus="error"), "brave'i aç"),
    ],
)
async def test_app_is_launched_when_closed_or_a_new_window_is_asked(
    tmp_path: Path, desk: Desk, text: str
) -> None:
    await opened(tmp_path, desk, "brave", text)
    assert desk.calls[-1] == ("launch", r"C:\Apps\brave.exe")


async def test_site_name_opens_the_site(tmp_path: Path) -> None:
    desk = Desk(BLANK)
    await opened(tmp_path, desk, "YouTube", "youtube u aç ve ana sayfada rastgele videoya tıkla")
    assert desk.calls == [("url", "https://www.youtube.com/")]


@pytest.mark.parametrize("default", [True, False])
async def test_site_opens_in_the_named_browser_only_if_it_is_the_default(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, default: bool
) -> None:
    monkeypatch.setattr(desktop, "is_default_browser", lambda _process: default)
    desk = Desk(BLANK)
    await opened(tmp_path, desk, "brave", "brave de youtube u aç ve rastgele bir videoyu aç")
    url = [("url", "https://www.youtube.com/")] if default else []
    assert desk.calls == [("focus", 1), *url]


async def test_a_site_that_fails_to_open_is_not_reported_as_success(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    class Broken(Desk):
        def open_browser(self, url: str) -> None:
            raise OSError("tarayıcı yok")

    monkeypatch.setattr(desktop, "is_default_browser", lambda _process: True)
    result = await opened(tmp_path, Broken(BLANK), "brave", "brave de youtube u aç")
    assert not result.success and result.status == "error"


async def test_a_show_is_not_an_app_and_a_missing_app_is_still_reported(tmp_path: Path) -> None:
    desk = Desk(BLANK)
    show = await opened(tmp_path, desk, "One Piece", "onepiece animesini aç ve videoyu başlat")
    app = await opened(tmp_path, desk, "Photoshop", "photoshop'u aç")
    browser = await opened(tmp_path, desk, "Firefox", "firefox'u aç")
    assert not browser.success and "computer_use" not in browser.message
    assert not show.success and "computer_use" in show.message
    assert not app.success and "computer_use" not in app.message
    assert desk.calls == []


@pytest.mark.parametrize(
    ("text", "site"),
    [
        ("youtube u aç", "youtube"), ("YouTube'u açar mısın", "youtube"), ("YOUTUBE AÇ", "youtube"),
        ("youtube ana sayfasını aç", "youtube"), ("Instagram'a gir", "instagram"),
        ("brave de youtube u aç ve ana sayfada rastgele bir videoyu aç", "youtube"),
        ("youtube açık olan sekmeye geç", None), ("youtube'u açma", None),
        ("youtube'daki videoyu durdur", None), ("google chrome'u aç", None),
        ("youtube music aç", None), ("brave'i aç", None),
    ],
)
def test_site_asked(text: str, site: str | None) -> None:
    found = site_asked(text)
    assert (found[0] if found else None) == site


def test_window_choice_and_page_words() -> None:
    assert open_window_for("Brave.exe", (BLANK, ANIME), "brave'i aç") is BLANK  # en üstteki
    assert open_window_for("", (WindowInfo(9, "Adsız", "", False),), "x") is None
    assert about_a_page("onepiece animesini aç") and about_a_page("üçüncü sekmeye geç")
    assert not about_a_page("photoshop'u aç ve resmi kırp")


def test_failed_app_name_does_not_stop_page_work() -> None:
    from artemis.brain.light_mode import LightState
    from artemis.brain.models import ToolCall
    from artemis.brain.screen_question import screen_question_due

    def due(text: str, name: str, answer: str) -> bool:
        call = ToolCall(id="1", name=name, arguments={"name": "One Piece"})
        steps = [SimpleNamespace(tool_calls=[call]), SimpleNamespace(result=ToolResult(message=""))]
        turn: Any = SimpleNamespace(
            text=text, light=LightState(groups=[], names=None), record_steps=steps, denied=set(),
            state=SimpleNamespace(tainted=False, history_external=False),
        )
        return screen_question_due(turn, text, answer)

    # 2026-12-24 13:24: iki istek de ekrana hiç geçmeden soruyla bitti.
    assert due(
        "onepiece animesini aç ve videoyu başlat ardından tam ekrana al", "open_application",
        "One Piece için tam olarak hangi uygulamayı kastettin? One Piece - The Animation veya "
        "One Piece: Adventure of the Mysterious Pirate?",
    )
    assert due(
        "brave de açık olan one piece animesini aç ve başlat, ardından tam ekrana al",
        "window_control",
        "Brave penceresini açtım, ancak tam ekrana almak için pencere kimliğini bulamadım. Açık "
        "pencereler arasında Yeni Sekme - Brave ve YouTube - Brave var; hangisini maksimize "
        "etmemi istiyorsunuz?",
    )
    assert not due("photoshop'u aç ve resmi kırp", "open_application", "Açamadım.")
