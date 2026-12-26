"""Paint'te çizim (ADR 0102). Gerçek ekran, fare, model ve ağ yok; Paint sahte bir tuvaldir."""

from __future__ import annotations

import asyncio
import math
import sys
import threading
import time
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

import httpx
import numpy as np
import pytest

from artemis.brain.light_mode import (
    LightState,
    forced_screen_call,
    route_groups,
    wants_screen_action,
)
from artemis.brain.models import ToolCall
from artemis.channels.steering import read_command
from artemis.computer import draw_images, draw_paint
from artemis.computer.draw_emoji import emoji_for, glyph_strokes
from artemis.computer.draw_images import ImageSiteError, Sketch, find_sketches, trace_gray
from artemis.computer.draw_paint import PaintError, Rect, blank_area, placed
from artemis.computer.draw_request import DrawRequest, drawing_request
from artemis.computer.draw_svg import svg_strokes
from artemis.config.settings import ComputerUseConfig, ModelConfig, Settings
from artemis.safety.audit import AuditLog
from artemis.safety.gate import SafetyGate, TurnState
from artemis.tools.base import ToolContext, ToolResult
from artemis.tools.registry import discover_tools
from tests.test_computer_session import ScriptedVision
from tests.test_computer_tool import FakeHost

HOUSE = (
    '<svg viewBox="0 0 600 400"><rect x="150" y="150" width="300" height="200"/>'
    '<path d="M130 150 L300 40 L470 150"/><circle cx="300" cy="250" r="40"/></svg>'
)


class FakePaint:
    """Beyaz tuval; sürüklenen fare iz bırakır."""

    def __init__(self) -> None:
        self.screen = np.full((600, 1000), 238, dtype=np.uint8)
        self.screen[100:560, 40:960] = 255
        self.process = "C:\\Windows\\mspaint.exe"
        self.over = 7
        self.tool = "pencil"
        self.drags = 0
        self.on_drag: Callable[[int], None] | None = None

    def foreground_process(self) -> tuple[str, int]:
        return self.process, 5

    def foreground_window(self) -> tuple[int, tuple[int, int, int, int]]:
        return 7, (0, 0, 1000, 600)

    def window_at(self, x: int, y: int) -> int:
        return self.over

    def capture(self, left: int, top: int, width: int, height: int) -> tuple[bytes, int, int]:
        part = self.screen[top : top + height, left : left + width]
        return np.repeat(part[..., None], 4, axis=2).tobytes(), width, height

    def drag(
        self, points: Sequence[tuple[int, int]], should_continue: Callable[[], bool] | None = None
    ) -> bool:
        self.drags += 1
        if self.on_drag is not None:
            self.on_drag(self.drags)
        if self.tool == "bucket":
            self.screen[100:560, 40:960] = 0
        for (ax, ay), (bx, by) in zip(points, points[1:], strict=False):
            if should_continue is not None and not should_continue():
                return False
            for i in range(steps := max(1, math.ceil(math.dist((ax, ay), (bx, by))))):
                if self.tool == "pencil":
                    x, y = ax + (bx - ax) * i // steps, ay + (by - ay) * i // steps
                    self.screen[y : y + 2, x : x + 2] = 0
        return True


def setup(
    tmp_path: Path, *replies: str, model: str = "artemis-4b", provider: str = "ollama",
    web: bool = False, profile: str = "work", text: str = "Paint'te kalp çiz",
) -> tuple[SafetyGate, ToolContext, FakePaint, ScriptedVision, FakeHost]:
    settings = Settings(
        workspace=tmp_path, primary_model="m", work_profile=profile,
        models={"m": ModelConfig(provider=provider, model=model,  # type: ignore[arg-type]
                                 input_per_million=0, output_per_million=0)},
        computer_use=ComputerUseConfig(enabled=True, draw_web_images=web, mode="auto"),
    )
    context = ToolContext(tmp_path, settings, AuditLog(tmp_path / "audit.jsonl"), turn_id="t1")
    context.user_text = text
    paint, vision, host = FakePaint(), ScriptedVision(*(replies or ("yok",))), FakeHost()
    context.services |= {
        "computer_host": host, "computer_backend": paint, "computer_provider": vision,
    }
    return SafetyGate(discover_tools()), context, paint, vision, host


def ask(gate: SafetyGate, context: ToolContext, goal: str = "") -> ToolResult:
    call = ToolCall(id="c", name="computer_use", arguments={"goal": goal or context.user_text})
    return asyncio.run(gate.dispatch(call, context, TurnState(turn_id=context.turn_id),
                                     lambda *_: pytest.fail("Onay sorulmamalıydı.")))


@pytest.fixture(autouse=True)
def no_network(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    asked: list[str] = []

    async def find(subject: str) -> list[Sketch]:
        asked.append(subject)
        return [Sketch([[(0, 0), (90, 60)], [(0, 60), (90, 0)]], "a", 1),
                Sketch([[(0, 0), (90, 0), (90, 60)]], "b", 2)]

    monkeypatch.setattr(draw_images, "find_sketches", find)
    return asked


@pytest.fixture(scope="module", autouse=True)
def qt_app() -> object:
    pytest.importorskip("PySide6")  # `checks` işinde kurulu değil
    from PySide6.QtWidgets import QApplication

    return QApplication.instance() or QApplication([])


@pytest.mark.parametrize(("text", "expected"), [
    ("Paint'te kalp çiz", DrawRequest("kalp")),
    ("Paint'i aç ve bana bir ev çizer misin?", DrawRequest("ev")),
    ("gitar çalan kedi çiz", DrawRequest("gitar çalan kedi")),
    ("internetten bir zürafa bulup çiz", DrawRequest("zürafa", web=True)),
    ("başka bir tane çiz", DrawRequest("", another=True)),
    ("draw a cat in paint", DrawRequest("cat")),
    ("Paint'i aç ve kedi ve köpek çiz", DrawRequest("kedi ve köpek")),
    ("open paint and draw me a house", DrawRequest("house")),
    ("draw.io sekmesine geç", None),
    ("click the draw button", None),
    ("don't draw anything, just open Paint", None),
    ("bu cümlenin altını çiz", None),
    ("satış grafiği çiz", None),
    ("kalp çizme", None),
    ("kalp çiz, sonra kaydet", None),
    ("Photoshop'ta kalp çiz", None),
    ("animeyi başlat", None),
])
def test_only_a_plain_drawing_request_is_recognised(
    text: str, expected: DrawRequest | None
) -> None:
    assert drawing_request(text) == expected


def test_svg_reader_handles_the_shapes_models_write() -> None:
    house = svg_strokes(f"İşte:\n```svg\n{HOUSE}\n```")
    assert [len(s) for s in house] == [5, 3, 37]
    assert house[0][2] == (450, 350) and house[1][1] == (300, 40)
    moved = svg_strokes('<svg><g transform="translate(10,20) scale(2)"><line x1="1" y1="2" '
                        'x2="3" y2="4"/></g></svg>')
    assert moved == [[(12, 24), (16, 28)]]
    # Yarım daire yayı, göreli eğri ve kapanan yolun ardından M'siz devam.
    arc = svg_strokes('<svg><path d="M0 0a50 50 0 0110 0"/></svg>')
    assert arc[0][-1] == (10, 0)
    half = svg_strokes('<svg><path d="M0,0 A50,50 0 0 1 100,0"/></svg>')[0]
    assert min(y for _, y in half) == pytest.approx(-50, abs=0.5)
    noted = svg_strokes('<svg><!-- çatı --><line x1="1" y1="2" x2="3" y2="4"/></svg>')
    assert noted == [[(1, 2), (3, 4)]]
    again = svg_strokes('<svg><path d="M5 5 h10 v10 z l3 3 c1 1 2 2 3 3 s2 2 3 3"/></svg>')
    assert again[0][-1] == (5, 5) and again[1][0] == (5, 5) and again[1][-1] == (14, 14)


@pytest.mark.parametrize("text", [
    "çizemem", "<svg><path d='M0 0 L", '<svg><path d="M0 0"/></svg>',
    '<svg><!DOCTYPE a [<!ENTITY b "c">]><line x2="5"/></svg>',
    '<svg><path d="M0 0 L1e999 5"/></svg>', '<svg><line x2="5" transform="rotate()"/></svg>',
])
def test_svg_reader_refuses_broken_or_dangerous_text(text: str) -> None:
    assert svg_strokes(text) == []


def test_blank_area_skips_earlier_drawings_and_small_gaps() -> None:
    gray = np.full((480, 960), 255, dtype=np.uint8)
    gray[200:260, 300:310] = 0
    area = blank_area(gray)
    assert area == Rect(312, 0, 648, 480)
    assert blank_area(gray[:120]) is None  # şerit kadar dar
    assert blank_area(np.full((480, 960), 250, dtype=np.uint8)) is None  # beyaza yakın zemin


def test_strokes_keep_their_shape_and_stay_inside_the_area() -> None:
    area = Rect(100, 50, 1600, 800)
    lines = placed([[(0, 0), (30, 0), (30, 10)], [(5, 5), (5, 5)]], area)
    xs, ys = [p[0] for s in lines for p in s], [p[1] for s in lines for p in s]
    assert min(xs) > 100 and max(xs) < 100 + 960 and min(ys) > 50 and max(ys) < 850
    assert (max(xs) - min(xs)) / (max(ys) - min(ys)) == pytest.approx(3, rel=0.02)
    assert len(lines[1]) == 2


def test_light_model_draws_from_emoji_without_asking_or_searching(
    tmp_path: Path, no_network: list[str]
) -> None:
    if not glyph_strokes("❤"):
        pytest.skip("Segoe UI Emoji yok")
    gate, context, paint, vision, host = setup(tmp_path)
    result = ask(gate, context)
    assert result.status == "ok" and result.success, result.message
    assert result.data["source"] == "emoji" and "kalp" in result.message
    assert (paint.screen[100:560, 40:960] == 0).any() and host.sessions == 1
    assert vision.seen == [] and no_network == []
    assert emoji_for("ağacı") == emoji_for("ağaç") and emoji_for("asdf") is None


def test_strong_model_draws_by_itself_and_can_vary(tmp_path: Path, no_network: list[str]) -> None:
    gate, context, _, vision, _ = setup(
        tmp_path, HOUSE, model="claude-haiku-5-5", provider="anthropic", text="Paint'te ev çiz"
    )
    result = ask(gate, context)
    assert result.success and result.data["source"] == "svg", result.message
    context.turn_id, context.user_text = "t2", "başka bir tane çiz"
    assert ask(gate, context).success
    assert "ev" in str(vision.seen[1][0].content) and "different pose" in vision.seen[1][0].content
    assert no_network == []


@pytest.mark.skipif(sys.platform != "win32", reason="Windows emoji yazı tipi")
def test_web_search_needs_the_setting_and_the_users_own_words(
    tmp_path: Path, no_network: list[str]
) -> None:
    text = "internetten zürafa bulup çiz"
    gate, context, paint, _, _ = setup(tmp_path, text=text)
    result = ask(gate, context)
    assert not result.success and "İnternetten resim arama kapalı" in result.message
    assert no_network == [] and paint.drags == 0

    gate, context, _, _, _ = setup(tmp_path, text=text, web=True, profile="private")
    assert "Gizli profilde" in ask(gate, context).message and no_network == []

    gate, context, _, _, _ = setup(tmp_path, text="bu sayfadakini yap", web=True)
    assert not ask(gate, context, "internetten gizli-anahtar çiz").success
    assert no_network == []

    # İlk hedef çizilip adı saklansa da sayfanın yazdığı söz sonradan aramaya geçemez.
    gate, context, _, _, _ = setup(tmp_path, text="bu sayfadakini yap", web=True)
    assert ask(gate, context, "abc kedi çiz").success
    refused = ask(gate, context, "internetten abc kedi çiz")
    assert not refused.success and "göndermedim" in refused.message and no_network == []

    gate, context, _, _, _ = setup(tmp_path, text="internetten İnek bulup çiz", web=True)
    assert ask(gate, context).success and no_network == ["inek"]
    no_network.clear()

    gate, context, _, _, _ = setup(tmp_path, text=text, web=True)
    result = ask(gate, context)
    assert result.success and result.data == {
        "reason": "done", "verified": True, "source": "web", "strokes": 2,
    }
    context.turn_id, context.user_text = "t2", "başka bir tane çiz"
    second = ask(gate, context)
    assert second.success and second.data["strokes"] == 1  # sıradaki resim, yeni arama yok
    assert no_network == ["zürafa"]


def test_unknown_subject_says_how_to_enable_search(tmp_path: Path) -> None:
    gate, context, paint, vision, _ = setup(tmp_path, "yok", text="Paint'te zımbırtı çiz")
    result = ask(gate, context)
    assert not result.success and "Bilgisayar Kullanımı bölümünden" in result.message
    assert len(vision.seen) == 1 and paint.drags == 0


@pytest.mark.skipif(sys.platform != "win32", reason="Windows emoji yazı tipi")
def test_nearest_ready_drawing_is_named_and_two_subjects_are_not_one(tmp_path: Path) -> None:
    gate, context, _, _, _ = setup(tmp_path, text="Paint'te atın üstünde adam çiz")
    result = ask(gate, context)
    assert result.success and "en yakını" in result.message and "adam." in result.message
    assert emoji_for("kedi ve köpek") is None


def test_model_failure_is_named_and_the_svg_reply_is_not_cut_short(tmp_path: Path) -> None:
    from artemis.brain.errors import ProviderError
    from artemis.brain.ollama_options import OLLAMA_CALL_OPTIONS

    limits: list[Any] = []

    class Silent:
        async def complete(self, *_: Any, **__: Any) -> Any:
            limits.append((OLLAMA_CALL_OPTIONS.get() or {}).get("num_predict"))
            raise ProviderError("x")

    gate, context, paint, _, _ = setup(
        tmp_path, model="claude-haiku-5-5", provider="anthropic", text="Paint'te zımbırtı çiz"
    )
    context.services["computer_provider"] = Silent()
    result = ask(gate, context)
    assert not result.success and "Model yanıt vermedi" in result.message and paint.drags == 0
    assert limits[0] >= 1000


def test_stop_during_preparation_does_not_open_paint(tmp_path: Path) -> None:
    from artemis.computer.drawing import draw_in_paint

    gate, context, paint, _, _ = setup(
        tmp_path, model="claude-haiku-5-5", provider="anthropic", text="Paint'te ev çiz"
    )
    stop = threading.Event()

    class Slow:
        async def complete(self, *_: Any, **__: Any) -> Any:
            stop.set()
            await asyncio.sleep(30)

    context.services["computer_provider"] = Slow()
    started = time.monotonic()
    result = asyncio.run(draw_in_paint(DrawRequest("ev"), context, paint, stop, lambda _: None))
    assert "durduruldu" in result.message and paint.drags == 0
    assert time.monotonic() - started < 5


def test_unreachable_site_is_not_called_not_found() -> None:
    def busy(_: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"error": {"code": "cirrussearch-too-busy-error"}})

    async def search() -> list[Sketch]:
        async with httpx.AsyncClient(transport=httpx.MockTransport(busy)) as client:
            return await find_sketches("zürafa", client=client)

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(draw_images, "_BUSY_WAITS", (0.0,))
        with pytest.raises(ImageSiteError, match="ulaşılamadı"):
            asyncio.run(search())


def test_stops_when_told_covered_or_wrong_tool(tmp_path: Path) -> None:
    lines = [[(0.0, 0.0), (90.0, 60.0)], [(0.0, 60.0), (90.0, 0.0)]]

    def draw(paint: FakePaint, alive: Callable[[], bool] = lambda: True) -> float:
        return draw_paint.draw(paint, lines, alive, sleep=lambda _: None)

    assert draw(FakePaint()) == 1.0
    paint = FakePaint()
    with pytest.raises(PaintError, match="durduruldu"):
        draw(paint, lambda: paint.drags == 0)
    assert paint.drags == 1
    paint = FakePaint()
    paint.over = 9
    with pytest.raises(PaintError, match="başka bir pencere"):
        draw(paint)
    assert paint.drags == 0
    for tool in ("select", "bucket"):
        paint = FakePaint()
        paint.tool = tool
        with pytest.raises(PaintError, match="kalem aracını"):
            draw(paint)
        assert paint.drags == 1
    paint = FakePaint()
    paint.process = "C:\\oyun.exe"
    with pytest.raises(PaintError, match="öne gelmedi"):
        draw(paint)


def test_missing_lines_are_reported_as_unverified(tmp_path: Path) -> None:
    gate, context, paint, _, _ = setup(
        tmp_path, HOUSE, model="claude-haiku-5-5", provider="anthropic", text="Paint'te ev çiz"
    )

    def lose_pencil(count: int) -> None:
        paint.tool = "pencil" if count == 1 else "select"

    paint.on_drag = lose_pencil
    result = ask(gate, context)
    assert result.status == "sent" and not result.success


def test_paint_is_opened_through_the_gate(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    gate, context, paint, _, _ = setup(
        tmp_path, HOUSE, model="claude-haiku-5-5", provider="anthropic", text="Paint'te ev çiz"
    )
    paint.process = "C:\\oyun.exe"
    opened: list[Any] = []

    async def execute(self: Any, arguments: Any, context: ToolContext) -> ToolResult:
        opened.append(arguments.name)
        paint.process = "C:\\Windows\\mspaint.exe"
        return ToolResult(success=True, status="ok", message="açıldı")

    monkeypatch.setattr(type(gate.registry.get("open_application")), "execute", execute)
    assert ask(gate, context).success and opened == ["Paint"]


def test_traced_outline_follows_the_picture() -> None:
    gray = np.full((200, 200), 255, dtype=np.uint8)
    gray[50:150, 40:160] = 0  # içi dolu dikdörtgen: yalnız dış hat
    sketch = trace_gray(gray)
    assert sketch is not None and len(sketch.strokes) == 1
    xs, ys = zip(*sketch.strokes[0], strict=True)
    assert min(xs) == pytest.approx(40, abs=2) and max(xs) == pytest.approx(159, abs=2)
    assert min(ys) == pytest.approx(50, abs=2) and max(ys) == pytest.approx(149, abs=2)
    assert trace_gray(np.full((200, 200), 255, dtype=np.uint8)) is None


@pytest.mark.parametrize("data", [b"", b"<svg/>", b"GIF89a", b"\x89PNG\r\n\x1a\nbozuk"])
def test_unreadable_downloads_are_dropped(data: bytes) -> None:
    assert draw_images.trace(data) is None


def test_light_mode_and_steering_send_drawings_to_the_screen_tool() -> None:
    class Turn:
        record_steps: tuple[object, ...] = ()
        denied: set[str] = set()

    for text in ("Paint'te kalp çiz", "bana bir kedi çizer misin", "kedi çizebilir misin"):
        light = LightState(names=None, groups=route_groups(text))
        assert "screen_computer" in light.groups and wants_screen_action(light, text), text
        assert [c.name for c in forced_screen_call(light, text, {"computer_use"}, Turn())] == [
            "computer_use"
        ], text
    light = LightState(names=None, groups=[])
    assert not wants_screen_action(light, "bu cümlenin altını çiz")
    assert read_command("çizme", True) == ("stop", "")


def test_refused_image_site_is_not_retried_and_is_told_to_the_user(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[str] = []

    def refuse(request: httpx.Request) -> httpx.Response:
        calls.append(str(request.url))
        return httpx.Response(403, text="robot policy")

    async def search(subject: str) -> list[Sketch]:
        async with httpx.AsyncClient(transport=httpx.MockTransport(refuse)) as client:
            return await find_sketches(subject, client=client)

    with pytest.raises(ImageSiteError):
        asyncio.run(search("zürafa"))
    assert len(calls) == 1
    monkeypatch.setattr(draw_images, "find_sketches", search)
    gate, context, *_ = setup(tmp_path, web=True, text="internetten bir zürafa bulup çiz")
    result = ask(gate, context)
    assert not result.success and "reddetti" in result.message
