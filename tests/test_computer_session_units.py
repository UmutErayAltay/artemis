"""session_guard/verify/observe birim testleri: mixin'ler sahte arka uç ve saatle doğrudan sürülür.

Model, gerçek Windows UI'ı ve uyku yok; `ComputerSession` kurulmaz, yalnız mixin alanları verilir.
"""

from __future__ import annotations

import asyncio
import threading
from collections import Counter
from types import SimpleNamespace
from typing import Any

import pytest

from artemis.brain.errors import ProviderError
from artemis.computer.actions import Action as _Action
from artemis.computer.actions import parse_verdict
from artemis.computer.navigation import EpisodeGoal
from artemis.computer.session_guard import InputGuardMixin
from artemis.computer.session_types import _REPEAT_BLOCK, _Layout, _Screen, _Stale
from artemis.computer.session_verify import VerifyMixin
from artemis.computer.windows import UiElement
from artemis.config.settings import ComputerUseConfig

OWN_PID = 4242
WINDOW = (7, (0, 0, 100, 100))


class _Audit:
    def __init__(self) -> None:
        self.events: list[tuple[str, dict[str, Any]]] = []

    def emit(self, event: str, **fields: Any) -> None:
        self.events.append((event, fields))


class _Backend:
    def __init__(self) -> None:
        self.monitor_rects = [(0, 0, 100, 100)]
        self.window = WINDOW
        self.raise_error: Exception | None = None
        self.windows: list[Any] | None = None
        self.uia_elements: list[UiElement] = []
        self.vision: list[UiElement] = []
        self.found: bool | None = True

    def monitors(self) -> list[tuple[int, int, int, int]]:
        if self.raise_error:
            raise self.raise_error
        return list(self.monitor_rects)

    def foreground_window(self) -> tuple[int, tuple[int, int, int, int]]:
        if self.raise_error:
            raise self.raise_error
        return self.window

    def window_rect(self, hwnd: int) -> tuple[int, int, int, int]:
        return self.window[1]

    def focused_name(self, timeout: float) -> str | None:
        return None

    def focused_value_contains(self, expected: str, timeout: float) -> bool | None:
        if self.raise_error:
            raise self.raise_error
        return self.found

    def ui_elements(self, hwnd: int) -> list[UiElement]:
        return list(self.uia_elements)

    def vision_elements(self, hwnd: int, start_id: int) -> list[UiElement]:
        return list(self.vision)

    def visible_windows(self) -> list[Any]:
        if self.windows is None:
            raise OSError("yok")
        return self.windows


class _Session(InputGuardMixin, VerifyMixin):
    def __init__(self, observation: str = "both") -> None:
        self._backend: Any = _Backend()
        self._audit: Any = _Audit()
        self._config = ComputerUseConfig(observation=observation)  # type: ignore[arg-type]
        self._own_pid = OWN_PID
        self._stop = threading.Event()
        self._now = 0.0
        self._clock = lambda: self._now
        self._on_frame = None
        self._layout: _Layout | None = _Layout([(0, 0, 100, 100)], WINDOW)
        self._goal = "dosyaları listele"
        self._user_text: str | None = None
        self._elements: dict[int, UiElement] = {}
        self._step_has_image = False
        self._last_used_vision = False
        self._steps = 3
        self._step_stats: Counter[str] = Counter()
        self._totals: Counter[str] = Counter()
        self._os_issues: dict[tuple[Any, ...], str] = {}
        self._last_typed: tuple[str, int | None] | None = None
        self._episode_goal: EpisodeGoal | None = None
        self._initial_title: str | None = None
        self._toggles_first: dict[str, str] = {}
        self._toggles_last: dict[str, str] = {}
        self._provider_timeout = 5.0
        self._memory: Any = SimpleNamespace(steps=[])


def _el(
    id_: int,
    name: str,
    kind: str = "Button",
    rect: tuple[int, int, int, int] = (10, 10, 20, 10),
    *,
    interactive: bool = True,
    focused: bool = False,
) -> UiElement:
    return UiElement(id_, kind, name, rect, interactive, focused)


def Action(**kwargs: Any) -> _Action:  # noqa: N802
    return _Action(reason="test", **kwargs)


def _run(coro: Any) -> Any:
    return asyncio.run(coro)


# --- session_verify: veto kuralı ----------------------------------------------------------

_EP_GOAL = EpisodeGoal("explicit", None, 5)


def _verify(model_ok: bool, os_ok: bool | None, goal_ok: bool | None) -> tuple[Any, _Session]:
    s = _Session()

    async def fake_model(goal: str, done: str, limit: float) -> Any:
        title = "Dizi 5. bölüm" if goal_ok else "Dizi 3. bölüm"
        return (model_ok, "model kanıtı"), [], title

    s._verify_with_model = fake_model  # type: ignore[method-assign]
    if os_ok is False:
        s._os_issues[("k",)] = "girdi gitmedi"
    elif os_ok is True:
        s._last_typed = ("abc", WINDOW[0])
        s._backend.found = True
    # os_ok None: yazım yok -> doğrulanamadı
    if goal_ok is not None:
        s._episode_goal = _EP_GOAL
        s._initial_title = "Dizi 4. bölüm"
    result = _run(s._verify("hedef", "t1", "bitti", 100.0))
    return result, s


@pytest.mark.parametrize("model_ok", [True, False])
@pytest.mark.parametrize("os_ok", [True, False, None])
@pytest.mark.parametrize("goal_ok", [True, False, None])
def test_verify_veto_matrix(model_ok: bool, os_ok: bool | None, goal_ok: bool | None) -> None:
    result, s = _verify(model_ok, os_ok, goal_ok)
    expected = model_ok and os_ok is not False and goal_ok is not False
    assert result.reason == "done"
    assert result.verified is expected
    event, fields = s._audit.events[-1]
    assert event == "computer_verify" and fields["verified"] is expected
    if goal_ok is False or os_ok is False:
        assert fields["os_check"] == "contradiction"
    elif os_ok is None or not model_ok:  # model hayır derse OS'e UI sorulmaz (ask_ui=False)
        assert fields["os_check"] == "unknown"
    else:
        assert fields["os_check"] == "ok"


def test_verify_never_upgrades_model_no() -> None:
    result, _ = _verify(False, True, True)
    assert result.verified is False


def test_verify_evidence_combines_model_and_os() -> None:
    result, _ = _verify(True, False, None)
    assert result.evidence.startswith("model kanıtı | OS: çelişki: girdi gitmedi")


def test_verify_goal_contradiction_detail_appended_to_os_text() -> None:
    result, _ = _verify(True, False, False)
    assert "girdi gitmedi" in result.evidence and "hedef bölüm 5" in result.evidence


def test_os_check_branches() -> None:
    s = _Session()
    assert _run(s._os_check(10.0, ask_ui=True)) == (None, "doğrulanamadı")  # yazım yok
    s._last_typed = ("abc", WINDOW[0])
    assert _run(s._os_check(10.0, ask_ui=False)) == (None, "doğrulanamadı")  # model hayır dedi
    assert _run(s._os_check(10.0, ask_ui=True)) == (True, "doğrulandı")
    s._backend.found = False
    assert _run(s._os_check(10.0, ask_ui=True))[0] is False
    s._backend.found = None
    assert _run(s._os_check(10.0, ask_ui=True))[0] is None
    s._backend.found = True
    s._last_typed = ("abc", 99)  # odak başka pencerede
    assert _run(s._os_check(10.0, ask_ui=True))[0] is None
    s._last_typed = ("abc", WINDOW[0])
    s._now = 20.0  # süre doldu
    assert _run(s._os_check(10.0, ask_ui=True))[0] is None
    s._now = 0.0
    s._backend.raise_error = OSError("x")
    assert _run(s._os_check(10.0, ask_ui=True))[0] is None
    s._os_issues[("k",)] = "bozuk"  # OS çelişkisi her şeyden önce gelir
    assert _run(s._os_check(10.0, ask_ui=False)) == (False, "çelişki: bozuk")


class _Provider:
    def __init__(self, *replies: str | Exception) -> None:
        self.replies = list(replies)

    async def complete(self, messages: list[Any], tools: list[Any], *, timeout: float) -> Any:
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        usage = SimpleNamespace(input_tokens=0, output_tokens=0)
        return SimpleNamespace(content=reply, usage=usage)


def test_ask_retries_once_then_gives_up() -> None:
    s = _Session()
    s._provider = _Provider("bozuk", '{"verified": true, "evidence": "ok"}')  # type: ignore[assignment]
    msgs: list[Any] = []
    got = _run(s._ask(msgs, 100.0, parse_verdict))
    assert got is not None and got.verified is True and len(msgs) == 2  # yeniden deneme eklendi
    s._provider = _Provider("bozuk", "yine bozuk")  # type: ignore[assignment]
    assert _run(s._ask([], 100.0, parse_verdict)) is None
    s._stop.set()
    assert _run(s._ask([], 100.0, parse_verdict)) is None


def test_verify_with_model_deadline_and_provider_error() -> None:
    s = _Session("uia")
    (ok, evidence), _, _ = _run(s._verify_with_model("g", "d", -1.0))
    assert ok is False and "süre doldu" in evidence
    s._provider = _Provider(ProviderError("kota"))  # type: ignore[assignment]
    (ok, evidence), _, _ = _run(s._verify_with_model("g", "d", 100.0))
    assert ok is False and "model çağrısı başarısız" in evidence


# --- session_guard -------------------------------------------------------------------------


def test_element_point_rules() -> None:
    s = _Session()
    s._elements = {1: _el(1, "Tamam", rect=(10, 10, 21, 10))}
    assert s._element_point(Action(type="click_element", element=1)) == (20, 15)
    assert s._element_point(Action(type="click_element", element=1, ratio=0.0)) == (10, 15)
    assert "güncel listede yok" in str(s._element_point(Action(type="click_element", element=9)))
    s._elements[2] = _el(2, "Dışarıda", rect=(90, 10, 50, 10))  # pencere sağını aşar
    assert "dışında" in str(s._element_point(Action(type="click_element", element=2)))
    s._elements[3] = _el(3, "Sıfır", rect=(10, 10, 0, 10))
    assert "dışında" in str(s._element_point(Action(type="click_element", element=3)))
    s._layout = None
    assert "doğrulanamadı" in str(s._element_point(Action(type="click_element", element=1)))
    s._layout = _Layout([(500, 500, 10, 10)], WINDOW)  # öğe hiçbir monitörde değil
    assert "hiçbir ekranda değil" in str(
        s._element_point(Action(type="click_element", element=1))
    )


def test_repeat_hint_variants() -> None:
    s = _Session()
    s._elements = {
        1: _el(1, "Aç", kind="ListItem"),
        2: _el(2, "Kaydet"),
        3: _el(3, "Etiket", interactive=False),
    }
    assert "AYNI METİN" in s._repeat_hint(Action(type="type", text="x"))
    assert s._repeat_hint(Action(type="key", keys="enter")) == _REPEAT_BLOCK
    hint = s._repeat_hint(Action(type="click_element", element=1))
    assert hint.startswith(_REPEAT_BLOCK) and "double=true" in hint
    assert '[2] Button "Kaydet"' in hint and "Etiket" not in hint and '"Aç"' not in hint
    double = s._repeat_hint(Action(type="click_element", element=1, double=True))
    assert "double=true" not in double
    s._elements = {1: _el(1, "Tek")}
    assert "Diğer öğeler" not in s._repeat_hint(Action(type="click_element", element=1))
    s._elements = {i: _el(i, f"B{i}") for i in range(1, 12)}
    assert s._repeat_hint(Action(type="click_element", element=1)).count("Button") == 5


def test_element_label() -> None:
    s = _Session()
    s._elements = {1: _el(1, "Kaydet")}
    assert s._element_label(Action(type="click_element", element=1)) == 'Button "Kaydet"'
    assert s._element_label(Action(type="click_element", element=2)) is None
    assert s._element_label(Action(type="key", keys="enter")) is None


def test_resolve_action_point_modes() -> None:
    screens = [_Screen((0, 0), (100, 100), (50, 50), b"")]
    s = _Session("uia")
    click = Action(type="click", x=10, y=10)
    assert "koordinat yok" in str(s._resolve_action_point(click, screens)[1])
    s = _Session("screen")
    assert s._resolve_action_point(click, screens) == ((20, 20), None)  # görüntü -> gerçek ölçek
    assert "Ekran 2 yok" in str(
        s._resolve_action_point(Action(type="click", x=1, y=1, screen=2), screens)[1]
    )
    assert s._resolve_action_point(Action(type="key", keys="enter"), screens) == (None, None)
    # K8: type/key'deki görüntü dışı x/y oturumu "invalid" bitirmez, yok sayılır.
    extra = Action(type="type", text="a", x=999, y=999)
    assert s._resolve_action_point(extra, screens) == (None, None)
    s._elements = {1: _el(1, "Tamam")}
    point, why = s._resolve_action_point(Action(type="click_element", element=1), screens)
    assert why is None and point == (20, 15)
    hybrid = _Session("hybrid")  # görüntüsüz adımda koordinat yok
    assert hybrid._resolve_action_point(click, screens)[1] is not None
    hybrid._step_has_image = True
    assert hybrid._resolve_action_point(click, screens)[1] is None


def test_stale_reason_decisions() -> None:
    s = _Session()
    assert _run(s._stale_reason(s._layout, check_window=True)) is None
    assert _run(s._stale_reason(None, check_window=True)) == "Ekran düzeni doğrulanamadı"
    s._backend.monitor_rects = [(0, 0, 200, 100)]
    out = _run(s._stale_reason(s._layout, check_window=True))
    assert isinstance(out, _Stale) and "Ekran düzeni değişti" in out
    s._backend.monitor_rects = [(0, 0, 100, 100)]
    s._backend.window = (8, (0, 0, 100, 100))
    assert "Ön plandaki pencere değişti" in str(_run(s._stale_reason(s._layout, check_window=True)))
    # onay sonrası: kimlik değil, hedef pencerenin dikdörtgeni karşılaştırılır
    s._backend.window = (7, (5, 5, 100, 100))
    assert "taşındı" in str(_run(s._stale_reason(s._layout, check_window=False)))
    s._backend.raise_error = OSError("kayıp")
    assert "okunamadı" in str(_run(s._stale_reason(s._layout, check_window=True)))


def test_destructive_target_gate() -> None:
    s = _Session()
    s._elements = {1: _el(1, "Dosyayı sil"), 2: _el(2, "Kaydet")}
    s._goal = "not defterini aç"
    blocked = _run(s._destructive_target(Action(type="click_element", element=1), None, "t"))
    assert blocked is not None
    assert s._audit.events[-1][0] == "computer_destructive_blocked"
    assert _run(s._destructive_target(Action(type="click_element", element=2), None, "t")) is None
    s._goal = "dosyayı sil"  # silme açıkça istendi: engel yok
    s._user_text = "dosyayı sil"
    assert _run(s._destructive_target(Action(type="click_element", element=1), None, "t")) is None
    s._goal, s._user_text = "not defterini aç", None  # Delete tuşu tıklamasız siler
    assert _run(s._destructive_target(Action(type="key", keys="delete"), None, "t")) is not None
    s._elements = {}  # öğe listesi boş + odak okunamadı: engel yok, denetim kaydı var
    assert _run(s._destructive_target(Action(type="key", keys="enter"), None, "t")) is None
    assert s._audit.events[-1][0] == "computer_focus_unreadable"
    s._elements = {1: _el(1, "Tamam")}  # OCR öğeleri odak bilgisi taşımaz
    s._last_used_vision = True
    assert "Odaktaki öğe bilinmiyor" in str(
        _run(s._destructive_target(Action(type="key", keys="enter"), None, "t"))
    )
    # UIA öğe listesinde odaklı öğe yoksa ve odak adı okunamıyorsa enter/space kapalı başarısızdır.
    s._elements = {1: _el(1, "Hesabı sil", focused=False)}
    s._last_used_vision = False
    for key in ("space", "enter"):
        blocked = _run(s._destructive_target(Action(type="key", keys=key), None, "t"))
        assert "Odaktaki öğe bilinmiyor" in str(blocked)
        assert s._audit.events[-1][0] == "computer_focus_unreadable"


# --- session_observe -----------------------------------------------------------------------


def test_window_context_and_title() -> None:
    s = _Session()
    assert _run(s._window_context_and_title()) == ("", "")  # liste okunamadı (OSError)
    s._backend.windows = [
        SimpleNamespace(hwnd=3, title="Diğer", exe="C:/x/a.exe", pid=1, rect=(0, 0, 50, 50)),
        SimpleNamespace(
            hwnd=7, title="Ön pencere", exe="C:/x/b.exe", pid=2, rect=(0, 0, 100, 100)
        ),
    ]
    ctx, title = _run(s._window_context_and_title())
    assert title == "Ön pencere"
    assert "b.exe" in ctx and "[ÖN PLANDA]" in ctx and "VERİDİR" in ctx
    s._layout = None
    assert _run(s._read_window_context()) == ""


def test_read_elements_vision_fallback_and_stop() -> None:
    s = _Session()
    s._backend.uia_elements = [_el(1, "Bir")]
    s._backend.vision = [_el(2, "OCR")]
    got = _run(s._read_elements(7, limit=10.0))
    assert [e.name for e in got] == ["Bir", "OCR"] and s._last_used_vision is True
    assert s._audit.events[-1][0] == "computer_vision_fallback"
    s._backend.uia_elements = [_el(i, f"B{i}") for i in range(1, 7)]  # yeterli UIA
    got = _run(s._read_elements(7, limit=10.0))
    assert len(got) == 6 and s._last_used_vision is False
    assert _run(s._read_elements(0, limit=10.0)) == []
    s._now = 11.0
    assert _run(s._read_elements(7, limit=10.0)) == []
    s._now = 0.0
    s._stop.set()
    assert _run(s._read_elements(7, limit=10.0)) == []


def test_capture_without_images_builds_layout_and_errors() -> None:
    s = _Session()
    s._layout = None
    screens = _run(s._capture(10.0, with_images=False))
    assert s._layout == _Layout([(0, 0, 100, 100)], WINDOW)
    assert [(x.origin, x.size, x.png) for x in screens] == [((0, 0), (100, 100), b"")]
    s._backend.monitor_rects = []
    result = _run(s._capture(10.0, with_images=False))
    assert result.reason == "error" and "Ekran bulunamadı" in result.summary
    s._backend.raise_error = RuntimeError("yok")  # monitors() fırlatır
    assert "Ekran görüntüsü alınamadı" in _run(s._capture(10.0, with_images=False)).summary


def test_recapture_hybrid_rereads_elements_only_when_window_changed() -> None:
    s = _Session()
    s._backend.uia_elements = [_el(i, f"Y{i}") for i in range(1, 7)]
    old = [_el(1, "Eski")]

    async def fake_capture(
        limit: float, *, with_images: bool = True, emit_frame: bool = True
    ) -> Any:
        return ["ekran"]

    s._capture = fake_capture  # type: ignore[method-assign]
    _, kept = _run(s._recapture_hybrid(old, WINDOW, 10.0))
    assert kept is old
    _, fresh = _run(s._recapture_hybrid(old, (9, (0, 0, 1, 1)), 10.0))
    assert fresh[0].name == "Y1"


def test_signature_hwnd_reads_window_id_for_every_action_type() -> None:
    """hwnd her imza türünde doğru sıradan okunur (click_element'te öğe kimliği değil)."""
    from artemis.computer.session_types import _signature, _signature_hwnd

    tag = ("button", 123)
    assert _signature_hwnd(_signature(_Action(type="click", x=40, y=40, reason="r"), hwnd=7)) == 7
    assert _signature_hwnd(_signature(_Action(type="hover", x=40, y=40, reason="r"), hwnd=7)) == 7
    element = _signature(
        _Action(type="click_element", element=1, reason="r"), (80, 80), hwnd=7, element_tag=tag
    )
    assert element is not None and _signature_hwnd(element) == 7
    assert _signature_hwnd(_signature(_Action(type="type", text="a", reason="r"), hwnd=7)) == 7
    assert _signature_hwnd(_signature(_Action(type="key", keys="enter", reason="r"), hwnd=7)) == 7
