"""Tek model cevabındaki devam adımları (ADR 0106): yeni çağrı yok, yeni gözlem var.

Her devam adımı döngünün başından geçer: ekran yeniden okunur ve bütün kapılar (`_act`) o anki
ekranla çalışır. Buradaki koşullar yalnız modele yeniden sormanın atlanabileceğini söyler; biri
tutmazsa kalan adımlar atılır ve karar modele döner.
"""

from __future__ import annotations

from dataclasses import dataclass

from artemis.computer.actions import Action, FollowUp, is_sensitive, parse_keys
from artemis.computer.navigation import BROWSER_PROCESSES
from artemis.computer.session_guard import InputGuardMixin
from artemis.computer.session_types import _StepView
from artemis.computer.windows import UiElement

_TEXT_KINDS = ("Edit", "ComboBox", "Document")


@dataclass
class _Plan:
    steps: tuple[FollowUp, ...]
    reason: str
    hwnd: int
    title: str | None
    browser: bool
    address_bar: bool  # zincir tarayıcıda ctrl+l ile başladı
    point: tuple[int, int] | None  # tıklanan yer


def _above_page(field: UiElement, view: _StepView) -> bool:
    """Alan tarayıcının kendi çubuğunda mı: web sayfasının bütünüyle üstünde.

    Sayfa ctrl+l'yi yakalayabilir, uygulama penceresinde adres çubuğu yoktur; sayfa listede
    yoksa ya da küçük bir çerçeveyse yer bilinmez ve cevap hayırdır."""
    if view.layout is None:
        return False
    left, top, right, bottom = view.layout.window[1]
    pages = [item.rect for item in view.elements if item.kind == "Document"]
    page = max(pages, key=lambda rect: rect[2] * rect[3], default=None)
    if page is None or 2 * page[2] * page[3] < (right - left) * (bottom - top):
        return False
    return field.rect[1] + field.rect[3] <= page[1]


class FollowMixin(InputGuardMixin):
    _follow: _Plan | None = None
    _last_action_window: str | None
    _last_action_hwnd: int
    _last_action_point: tuple[int, int] | None

    def _keep_follow_ups(self, action: Action) -> None:
        """Uygulanan adımın devamını saklar; devam adımının kendisi yeni devam getiremez."""
        if not action.then:
            return
        exe = (self._last_action_window or "").casefold()
        self._follow = _Plan(
            action.then, action.reason, self._last_action_hwnd, self._fg_title,
            browser=exe in BROWSER_PROCESSES,
            point=self._last_action_point if action.type != "key" else None,
            address_bar=exe in BROWSER_PROCESSES
            and action.type == "key" and parse_keys(action.keys or "") == ("ctrl", "l"),
        )

    def _follow_up(self, view: _StepView, turn_id: str) -> Action | None:
        """Sıradaki devam adımı; ekran beklendiği gibi değilse None (modele sorulur)."""
        plan, self._follow = self._follow, None
        if plan is None or not plan.steps:
            return None
        action = plan.steps[0].action(plan.reason)
        problem = self._follow_problem(plan, action, view)
        if problem is not None:
            self._audit.emit(
                "computer_follow_dropped", turn_id=turn_id, action=action.type, reason=problem
            )
            return None
        plan.steps = plan.steps[1:]
        self._follow = plan
        return action

    def _follow_problem(self, plan: _Plan, action: Action, view: _StepView) -> str | None:
        if view.layout is None or view.layout.window[0] != plan.hwnd:
            return "pencere değişti"
        if self._fg_title != plan.title:
            return "sayfa değişti"
        focused = next((item for item in view.elements if item.focused), None)
        if focused is None or focused.kind not in _TEXT_KINDS:
            return "odakta yazı alanı yok"  # yazı kısayol sayılıp başka iş yapardı
        if plan.browser and focused.kind == "Document":
            return "odakta yazı alanı yok"  # sayfanın gövdesi: Gmail'de "#" siler
        if focused.name == "<parola>":
            return "tek başına karar ister"
        if plan.point is not None:
            x, y, width, height = focused.rect
            if not (x <= plan.point[0] < x + width and y <= plan.point[1] < y + height):
                return "odak başka alanda"
        elif plan.browser and not _above_page(focused, view):
            return "odak adres çubuğunda değil"
        if is_sensitive(action) and not (
            plan.address_bar
            and action.type == "key"
            and not action.sensitive
            and parse_keys(action.keys or "") == ("enter",)
        ):
            return "tek başına karar ister"
        return None
