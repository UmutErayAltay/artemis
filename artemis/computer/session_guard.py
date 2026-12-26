"""Oturumun girdi güvenlik ve uygulama katmanı (session.py'den davranış değişmeden ayrıldı).

Hedef çözümü, yıkıcı öğe kapısı, eskilik denetimi, onaylı pencereye bağlama ve OS girdisinin
gönderilmesi burada durur; `ComputerSession` bu mixin'i devralır.
"""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING

from artemis.brain.strict_rules import (
    close_unrequested,
    closes_one,
    contact_unrequested,
    destructive_unrequested,
    is_close_name,
    is_minimize_name,
    minimize_unrequested,
)
from artemis.computer.actions import (
    Action,
    mask_screen_secrets,
    parse_keys,
    process_block_reason,
    scale_point,
)
from artemis.computer.planner import _LIST_SYNTAX, StepRecord
from artemis.computer.session_core import SessionCore
from artemis.computer.session_types import (
    _NO_COORDS_IN_UIA,
    _POINTER_ACTIONS,
    _REFOCUS_POLL_SECONDS,
    _REFOCUS_SECONDS,
    _REPEAT_BLOCK,
    SessionResult,
    _Layout,
    _Screen,
    _Stale,
)
from artemis.computer.work_window import other_window
from artemis.tools.base import run_blocking

if TYPE_CHECKING:
    from artemis.computer.windows import UiElement


CLOSED_ONCE = (
    "İstenen sekme ya da pencere kapandı; ikinci kapatma başkasını kapatırdı. "
    "Aynı adla görünen ayrı bir sekmedir"
)
_CLOSE_KEYS = ({"ctrl", "w"}, {"ctrl", "f4"}, {"alt", "f4"}, {"ctrl", "shift", "w"})


class InputGuardMixin(SessionCore):
    """Girdi göndermeden önceki kapılar ve girdinin kendisi."""

    def _element_point(self, action: Action) -> tuple[int, int] | str:
        """Öğenin tıklama noktası ya da engel nedeni. Dikdörtgen UIA'dan (başka sürecin
        bildirdiği veri) gelir: ön plan penceresinin içinde ve bir monitörde olmalıdır, yoksa
        bozuk/kötü niyetli bir dikdörtgen tıklamayı pencere dışına taşırdı."""
        element = self._elements.get(action.element or 0)
        if element is None:
            return f"Öğe {action.element} güncel listede yok"
        layout = self._layout
        if layout is None:
            return "Pencere düzeni doğrulanamadı; öğeye tıklanmadı"
        ex, ey, ew, eh = element.rect
        left, top, right, bottom = layout.window[1]
        if ew <= 0 or eh <= 0 or ex < left or ey < top or ex + ew > right or ey + eh > bottom:
            return f"Öğe {action.element} ön plan penceresinin dışında; tıklanmadı"
        tx = ex + (
            round((ew - 1) * action.ratio) if action.ratio is not None else ew // 2
        )
        point = (tx, ey + eh // 2)
        if not any(
            mx <= point[0] < mx + mw and my <= point[1] < my + mh
            for mx, my, mw, mh in layout.monitors
        ):
            return f"Öğe {action.element} hiçbir ekranda değil; tıklanmadı"
        return point

    async def _destructive_target(
        self, action: Action, point: tuple[int, int] | None, turn_id: str
    ) -> str | None:
        """ADR 0078 kapısı; öğeye, koordinata ya da odaktaki öğeye giden her girdide çalışır.

        Öğe: click_element'te seçilen öğe; koordinatlı tıklamada noktayı içeren en küçük öğe
        (both kipinde UIA listesi vardır); onaylayan tuşta (enter/space) ya da odağı tetikleyen
        yazımda (satır sonu veya yalnız boşluk) odaktaki öğe. Odak listede yoksa `focused_name`
        ile okunur; okunamazsa `computer_focus_unreadable` denetime yazılır ve UIA listesi varken
        kapalı başarısız (fail-closed) engellenir, screen kipinde onaya (`is_sensitive`) düşer."""
        element: UiElement | None = None
        typed_text = action.text or ""
        activates_focused = (
            action.type == "key"
            and bool(set(parse_keys(action.keys or "")) & {"enter", "space"})
        ) or (
            action.type == "type"
            and (
                "\r" in typed_text
                or "\n" in typed_text
                or (bool(typed_text) and typed_text.isspace())
            )
        )
        if action.type == "click_element":
            element = self._elements.get(action.element or 0)
        elif action.type in ("click", "scroll") and point is not None:
            hits = [
                item for item in self._elements.values()
                if item.rect[0] <= point[0] < item.rect[0] + item.rect[2]
                and item.rect[1] <= point[1] < item.rect[1] + item.rect[3]
            ]
            element = min(hits, key=lambda item: item.rect[2] * item.rect[3], default=None)
        elif action.type == "key" and (
            "delete" in (keys := parse_keys(action.keys or "")) or set(keys) == {"ctrl", "d"}
        ):
            # Delete/Shift+Delete ve Gezgin'in Ctrl+D'si seçili dosyayı tıklamasız siler: hedef
            # silme istemiyorsa odaktaki öğeden bağımsız engellenir (metin düzeltmede backspace).
            from artemis.computer.windows import UiElement as _Key

            element = _Key(0, "Key", "Sil", (0, 0, 0, 0), interactive=True, focused=False)
        elif activates_focused:
            if self._elements:
                element = next((item for item in self._elements.values() if item.focused), None)
                if element is None and self._last_used_vision:
                    # OCR öğelerinde odak bilgisi yoktur (focused=False): enter/boşluk veya satır
                    # sonu yazımı farkında olmadan yıkıcı bir denetimi etkinleştirebilir.
                    return (
                        "Odaktaki öğe bilinmiyor (görsel öğe listesi); "
                        "enter/boşluk yerine hedef öğeye click_element ile tıkla."
                    )
            if element is None:
                # screen kipinde, boş UIA sonucunda veya UIA listesinde odaklı öğe yoksa odak
                # adı UIA'dan (focused_name) okunup yıkıcı öğeye basılmasını engeller (ADR 0078).
                focus_reader = getattr(self._backend, "focused_name", None)
                focus_name: str | None = None
                if callable(focus_reader):
                    try:
                        raw_focus = await asyncio.to_thread(focus_reader, 3.0)
                        focus_name = raw_focus if isinstance(raw_focus, str) else None
                    except (OSError, RuntimeError):
                        focus_name = None
                if not focus_name:
                    self._audit.emit("computer_focus_unreadable", turn_id=turn_id)
                    if self._elements:
                        # UIA öğe listesi varken odak bilinmiyorsa kapalı başarısız ol
                        # (fail-closed): listede "Hesabı sil" gibi yıkıcı bir öğe odakta olabilir.
                        return (
                            "Odaktaki öğe bilinmiyor; enter/boşluk yerine hedef öğeye "
                            "click_element ile tıkla ya da ask_user ile kullanıcıya sor."
                        )
                    return None
                from artemis.computer.windows import UiElement as _Focus

                element = _Focus(
                    0, "Focus", focus_name, (0, 0, 0, 0), interactive=True, focused=True
                )
        if action.type == "key" and set(parse_keys(action.keys or "")) in _CLOSE_KEYS:
            return await self._may_close()
        if element is None:
            return None
        # Sekme şeridindeki/başlık çubuğundaki "Kapat"; sayfa içi pencerenin "Kapat"ı serbesttir.
        # ponytail: şerit = listenin en üst öğesinden 90 piksel, ölçekli ekranda ayar gerekebilir.
        top = min((item.rect[1] for item in self._elements.values()), default=0)
        bare = element.name.strip().casefold() in ("kapat", "close")
        if is_minimize_name(element.name) and element.rect[1] - top < 90:
            reason = minimize_unrequested(self._goal, self._user_text)
            reason = reason or await self._not_named("shrink")
            if reason is not None:
                return _Stale(reason)  # pencere yasak değil: model aynı pencerede sürdürür
        if (is_close_name(element.name) and (not bare or element.rect[1] - top < 90)) or (
            element.kind == "TabItem" and action.button == "middle"  # orta tık sekmeyi kapatır
        ):
            reason = await self._may_close()
            if reason is not None:
                self._audit.emit("computer_close_blocked", turn_id=turn_id)
                return reason
        safe_name = mask_screen_secrets(_LIST_SYNTAX.sub(" ", element.name))
        # Mesaj kutusuna tıklamak serbest; kutudayken enter gönderir.
        if element.kind not in ("Edit", "Document") or activates_focused:
            reason = contact_unrequested(
                safe_name, self._goal, self._user_text, self._earlier_text
            )
            if reason is not None:
                self._audit.emit("computer_contact_blocked", turn_id=turn_id)
                return reason
        reason = destructive_unrequested(safe_name, self._goal, self._user_text)
        if reason is not None:
            self._audit.emit(
                "computer_destructive_blocked", turn_id=turn_id, element_kind=element.kind
            )
        return reason

    async def _may_close(self) -> str | None:
        """Kapatma istendi mi, doğru pencerede mi ve istenen tek sekme zaten kapanmadı mı."""
        reason = close_unrequested(self._goal, self._user_text) or await self._not_named("close")
        if reason is None and self._memory.closed and closes_one(self._goal, self._user_text):
            return _Stale(CLOSED_ONCE)  # pencere yasak değil: model bitirebilir
        self._closing = reason is None
        return reason

    def _tab_state(self) -> tuple[int, str | None, int]:
        return self._layout.window[0] if self._layout else 0, self._fg_title, self._tab_count

    def _note_close(self) -> None:
        """Yeni gözlemde kapatmanın etkisi görülürse ikincisine izin kalmaz.

        Sekmeler sayılıyor ve değişmediyse hak harcanmaz (tuş boşa gitti), ama geç kapanan sekme
        için izleme sürer. Sayılamıyorsa aynı adlı komşu sekme kapanışı gizler: hak harcanır."""
        before = self._closed_from
        if before is None or (before[2] and before == self._tab_state()):
            return
        self._closed_from = None
        self._memory.closed = True
        if closes_one(self._goal, self._user_text):
            self._memory.add(StepRecord(note=f"{CLOSED_ONCE}. Başka iş kalmadıysa done de."))

    async def _not_named(self, does: str) -> _Stale | None:
        """"Discord'u kapat" denmişken öndeki pencere Discord değilse atlama nedeni."""
        try:
            exe, _ = await asyncio.to_thread(self._backend.foreground_process)
        except (OSError, RuntimeError):
            exe = ""
        text = self._goal if self._user_text is None else self._user_text
        if not other_window(text, does, self._fg_title or "", exe):
            return None
        return _Stale(
            "Öndeki pencere kullanıcının adını söylediği pencere değil. "
            "Söylenen bir sekmeyse önce ona tıkla; açık değilse bunu söyle"
        )

    def _repeat_hint(self, action: Action) -> str:
        """Tekrar engeli notu; click_element için alternatif etkileşimli öğeler ve klavye önerir."""
        if action.type == "type":
            return (
                "AYNI METİN TEKRARLANMADI (type): Bu metni az önce yazdın; tekrar yazma. "
                "Aramayı/formu tetiklemek için enter bas veya listeden bir öğeye tıkla."
            )
        if action.type != "click_element":
            return _REPEAT_BLOCK
        repeated = self._elements.get(action.element or 0)
        repeated_name = repeated.name if repeated is not None else None
        list_hint = (
            " Liste öğesini açmak için double=true veya enter dene; "
            "hedef görünmüyorsa pagedown/end kullan."
            if repeated is not None and repeated.kind == "ListItem" and not action.double
            else ""
        )
        alternatives: list[str] = []
        for item in self._elements.values():
            if not item.interactive or item.name == repeated_name:
                continue
            name = mask_screen_secrets(_LIST_SYNTAX.sub(" ", item.name))
            kind = " ".join(_LIST_SYNTAX.sub(" ", item.kind).split())[:40]
            alternatives.append(f'[{item.id}] {kind} "{name}"')
            if len(alternatives) >= 5:
                break
        if alternatives:
            return (
                f"{_REPEAT_BLOCK}{list_hint} Diğer öğeler: {', '.join(alternatives)}. "
                "Klavye dene: tab, enter, ctrl+s, alt+f."
            )
        return f"{_REPEAT_BLOCK}{list_hint} Klavye dene: tab, enter, ctrl+s, alt+f."

    def _element_label(self, action: Action) -> str | None:
        """Onay penceresi için öğe türü ve (maskeli) adı; kullanıcı neye tıklanacağını görür."""
        if action.type != "click_element":
            return None
        element = self._elements.get(action.element or 0)
        if element is None:
            return None
        name = mask_screen_secrets(_LIST_SYNTAX.sub(" ", element.name))
        kind = " ".join(_LIST_SYNTAX.sub(" ", element.kind).split())[:40]
        return f'{kind} "{name}"'

    def _resolve_action_point(
        self, action: Action, screens: list[_Screen]
    ) -> tuple[tuple[int, int] | None, SessionResult | str | None]:
        """İşaretçi/öğe eyleminin hedef ekran noktasını ve varsa kip/koordinat engelini döner."""
        # Koordinat yalnız görüntülü adımda anlamlıdır ve görüntü koordinatıdır (ölçeklenir). Öğe
        # listesi sanal masaüstü koordinatı gösterir; o öğeye click_element ile gidilir. İki sistemi
        # öğe dikdörtgenine bakarak karıştırmak, pencereyi kaplayan Pane yüzünden her koordinatı
        # ölçeksiz bırakıyordu.
        if (
            self._config.observation == "uia"
            or (self._config.observation == "hybrid" and not self._step_has_image)
        ) and action.type in _POINTER_ACTIONS:
            return None, _NO_COORDS_IN_UIA
        if action.type in _POINTER_ACTIONS and action.screen > len(screens):
            return None, f"Ekran {action.screen} yok; {len(screens)} ekran görülüyor"
        if action.type == "click_element":
            resolved = self._element_point(action)
            return (None, resolved) if isinstance(resolved, str) else (resolved, None)
        # type/key gibi işaretçisiz eylemlerde fazladan x/y yok sayılır (oturumu bitirmez).
        if action.type in _POINTER_ACTIONS and action.x is not None and action.y is not None:
            screen = screens[min(action.screen, len(screens)) - 1]
            try:
                x, y = action.x, action.y
                if self._relative_coords:  # 0-1000 ölçeğinde tam kenar 1000 yazılabiliyor
                    x, y = (999 if value == 1000 else value for value in (x, y))
                scaled = scale_point(x, y, screen.shot, screen.size)
                return (scaled[0] + screen.origin[0], scaled[1] + screen.origin[1]), None
            except ValueError as error:
                # Görüntü dışındaki nokta başka bir monitörün sanal koordinatıysa (model listedeki
                # 2. monitör konumunu screen=1 ile verdi) oraya gidilir; değilse geçersizdir.
                if action.screen == 1 and any(
                    item is not screen
                    and item.origin[0] <= action.x < item.origin[0] + item.size[0]
                    and item.origin[1] <= action.y < item.origin[1] + item.size[1]
                    for item in screens
                ):
                    return (action.x, action.y), None
                return None, self._result("invalid", str(error))
        return None, None

    async def _stale_reason(
        self,
        layout: _Layout | None,
        *,
        check_window: bool,
        point: tuple[int, int] | None = None,
    ) -> str | None:
        """Görüntü alındıktan beri ekran düzeni/ön plan değiştiyse engel nedeni döner.

        Model saniyelerce düşünür; bu sürede monitör çıkarılmış/taşınmış, DPI değişmiş, bir
        açılır pencere odağı almış ya da hedef pencere kaymış olabilir. Koordinatlar yakalama
        anındaki düzene göre ölçeklendiği için girdi modelin görmediği yere düşerdi; süreç
        denylist'i bunu yakalamaz (pencere hâlâ "izinli"). Okunamıyorsa güvenli sayılmaz.
        """
        if layout is None:
            return _Stale("Ekran düzeni doğrulanamadı")
        try:
            monitors = await asyncio.to_thread(self._backend.monitors)
            window = (
                await asyncio.to_thread(self._backend.foreground_window)
                if check_window
                else None
            )
            # Onay diyalogu odağı çaldığı için kimlik değişimi atlanır; ancak aynı pencere
            # onay sırasında taşınmış/boyutlanmışsa koordinatlar eskimiş demektir.
            current_rect = (
                None
                if check_window
                else await asyncio.to_thread(self._backend.window_rect, layout.window[0])
            )
        except (OSError, RuntimeError) as error:
            return _Stale(f"Ekran düzeni okunamadı ({error})")
        if monitors != layout.monitors:
            return _Stale("Ekran düzeni değişti")
        if check_window and window != layout.window:
            # Yalnız işaretçi eyleminde, odağı Artemis'in kendi kaplama/durum penceresi
            # aldıysa ve hedef pencere yerinden oynamadan tıklama noktasında duruyorsa
            # gereksiz stale engeli verme. Üçüncü parti pencereler ve klavye eylemleri
            # yine sıkı denetlenir.
            if window is not None and window[0] != layout.window[0] and point is not None:
                try:
                    _, fg_pid = await asyncio.to_thread(self._backend.foreground_process)
                    target_rect = await asyncio.to_thread(
                        self._backend.window_rect, layout.window[0]
                    )
                    target_at_point = await asyncio.to_thread(
                        self._backend.window_at, point[0], point[1]
                    )
                except (OSError, RuntimeError):
                    fg_pid, target_rect, target_at_point = -1, None, None
                if (
                    fg_pid == self._own_pid
                    and target_rect == layout.window[1]
                    and target_at_point == layout.window[0]
                ):
                    return None
            return _Stale("Ön plandaki pencere değişti veya taşındı")
        if not check_window and current_rect != layout.window[1]:
            return _Stale("Hedef pencere onay sırasında taşındı veya boyutu değişti")
        return None

    def _holder(self, action_type: str, point: tuple[int, int] | None) -> tuple[str, int]:
        """Girdiyi alacak pencerenin (exe, pid): tıklama/kaydırma noktaya, yazma/tuş ön plana."""
        if action_type in _POINTER_ACTIONS and point is not None:
            return self._backend.process_at(point[0], point[1])
        return self._backend.foreground_process()

    def _current_window(self, action_type: str, point: tuple[int, int] | None) -> int | None:
        """Girdiyi alacak pencerenin kimliği; okunamazsa None (güvenli sayılmaz)."""
        try:
            if action_type in _POINTER_ACTIONS and point is not None:
                return self._backend.window_at(point[0], point[1])
            return self._backend.foreground_window()[0]
        except (OSError, RuntimeError):
            return None

    async def _await_approved_target(
        self, action_type: str, point: tuple[int, int] | None, approved: int | None, limit: float
    ) -> str | None:
        """Onaylanan pencere yeniden girdi hedefi olana dek (kısa süre) bekler.

        Artemis'in kendi penceresi (onay penceresi/panel) önde kaldıkça beklenir; bütün pencere
        denetimini kaldırmak yerine yalnız bu geçici odak tanınır. Başka bir pencere öne geçtiyse
        ya da süre dolduysa adım `_Stale` ile yeniden planlanır: sonraki adım yine onaya gelir.
        """
        give_up = min(limit, self._clock() + _REFOCUS_SECONDS)
        while not self._stop.is_set():
            try:
                exe, pid = await asyncio.to_thread(self._holder, action_type, point)
            except (OSError, RuntimeError):
                return "Hedef pencere belirlenemedi."
            current = await asyncio.to_thread(self._current_window, action_type, point)
            if pid == self._own_pid:
                if self._clock() >= give_up:
                    return _Stale("Onaylanan pencere yeniden öne gelmedi; girdi gönderilmedi")
                await self._sleep(_REFOCUS_POLL_SECONDS)
                continue
            if current is None or current != approved:
                return _Stale(
                    "Onay verilen pencere değişti; girdi gönderilmedi, adım yeniden onaya gelir"
                )
            return process_block_reason(exe, pid, self._own_pid)
        return None  # durdurma çağıranda denetlenir

    async def _target(
        self, action_type: str, point: tuple[int, int] | None
    ) -> tuple[str | None, str | None, int | None]:
        """(engel nedeni, pencere adı, pencere kimliği): girdinin düşeceği pencere denetlenir.

        Tıklama/kaydırma noktadaki pencereye gider (ve onu öne getirir); yazma/tuş ön plana.
        Tıklamada ön plana bakmak yanlıştı: panelden komut verilince ön plan hep Artemis'ti ve
        ilk tıklama Brave'e olsa da oturum engelleniyordu.
        """
        # Seçim eylem türüne göredir, koordinatın varlığına göre değil: doğrulayıcı type/key
        # eyleminde x/y'yi reddetmiyor; modelin verdiği zararsız bir nokta yazmanın gittiği
        # ön planı (ör. terminal) denetimden kaçırmasın.
        if action_type in _POINTER_ACTIONS and point is None:
            return "İşaretçi eyleminde konum yok.", None, None
        exe, pid = await asyncio.to_thread(self._holder, action_type, point)
        if not exe:
            return "Hedef pencere belirlenemedi.", None, None
        blocked = process_block_reason(exe, pid, self._own_pid)
        if blocked:
            return blocked, None, None
        target_id = await asyncio.to_thread(self._current_window, action_type, point)
        if target_id is None:
            return "Hedef pencere belirlenemedi.", None, None
        return None, exe.replace("\\", "/").rsplit("/", 1)[-1], target_id

    async def _execute(
        self,
        action: Action,
        point: tuple[int, int] | None,
        limit: float,
        target_id: int | None,
    ) -> tuple[str, int, bool]:
        """(sonuç, yazılan kod noktası, alan boşaltıldı mı): "sent", "stopped", "timeout" ya da
        "target". Üçüncü değer `clear` ile backspace gönderildiyse True: yazım sonra kesilse bile
        eski değer silinmiştir ve "girdi gönderilmedi" denemez.

        Son denetim OS girdisinden hemen önce, girdiyi gönderen thread'dedir (executor
        kuyruğunda beklenmiş olabilir): iptal, mutlak süre ve hedef pencere kimliği. Yazımda
        aynı denetim her karakterden önce yinelenir: Esc/süre sonrası ya da odak başka pencereye
        geçince kalan metin gönderilmez (ADR 0056).
        """

        target_kind = "click" if action.type == "click_element" else action.type

        def check() -> str | None:
            if self._stop.is_set():
                return "stopped"
            if self._clock() >= limit:
                return "timeout"
            if target_id is not None and self._current_window(target_kind, point) != target_id:
                return "target"
            return None

        def send() -> tuple[str, int, bool]:
            early = check()
            if early:
                return early, 0, False
            backend = self._backend
            if action.type in ("click", "click_element") and point:
                backend.click(point[0], point[1], action.button, action.double)
            elif action.type == "hover" and point:
                hover_fn = getattr(backend, "hover", None)
                if not callable(hover_fn):
                    return "unsupported", 0, False
                hover_fn(point[0], point[1])
            elif action.type == "scroll" and point:
                backend.scroll(point[0], point[1], action.dy or 0)
            elif action.type == "type":
                why: list[str] = []
                asked = [0]  # OSError'da yazılan sayı kaybolmasın: izin verilen kod noktası sayısı

                def should_continue() -> bool:
                    reason = check()
                    if reason:
                        why.append(reason)
                    else:
                        asked[0] += 1
                    return reason is None

                if action.clear:
                    # Temizleme yazımın parçasıdır: her tuştan önce aynı iptal/süre/hedef denetimi.
                    for combo in (("ctrl", "a"), ("backspace",)):
                        reason = check()
                        if reason:
                            return reason, 0, False
                        backend.press_keys(combo)
                try:
                    typed = backend.type_text(action.text or "", should_continue)
                except OSError:
                    # Yazım ortasında hata: son karakter gitmiş olabilir; üst sınır bildirilir.
                    return "oserror", asked[0], action.clear
                return (why[0] if why else "sent"), typed, action.clear
            elif action.type == "key":
                parsed = parse_keys(action.keys or "")
                for index in range(action.repeat):
                    if index > 0:
                        reason = check()
                        if reason:
                            return reason, 0, False
                    backend.press_keys(parsed)
            return "sent", 0, False

        # İptalde de girdi thread'i bitene dek görev açık kalır (temizlik sürüyor sayılır).
        return await run_blocking(send)
