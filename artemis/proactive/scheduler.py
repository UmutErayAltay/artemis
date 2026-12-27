"""Hatırlatma ve brifing zamanlayıcısı (ADR 0027).

Yalnız uzun yaşayan süreçte (masaüstü, Telegram kanalı) çalışır. Her oluşum SQLite'ta önce
talep edilir, sonra işlenir: iki süreç aynı anda çalışsa da bir oluşum en fazla bir kez
teslim edilir. Talep edip ölen sürecin oluşumu otomatik tekrar çalıştırılmaz; belirsiz
olarak raporlanır (ADR 0026 ile aynı ilke).

Brifing kendi AgentLoop'unda, boş geçmişle ve `unattended=True` ile çalışır: kullanıcının
yürüyen turunu kilitlemez, panel geçmişine eklenmez, oradaki dış içerikli turları devralmaz.
Yan etki kararı kapıdadır; bu modül onay politikası taşımaz.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
from collections.abc import Callable
from contextlib import suppress
from datetime import UTC, date, datetime, time, timedelta
from typing import Any
from uuid import uuid4
from zoneinfo import ZoneInfo

from artemis.brain.agent_loop import AgentLoop
from artemis.brain.conversation import ConversationContext
from artemis.channels.runner import CommandRunner
from artemis.channels.runtime import Runtime
from artemis.config.settings import BriefingConfig, TriggerConfig
from artemis.i18n import t
from artemis.proactive.daily_summary import build_summary, summary_path, write_summary
from artemis.proactive.delivery import Deliverer, DeliveryOutcome
from artemis.proactive.event_triggers import (
    ActiveAppProvider,
    CalendarEventsProvider,
    ChainMatch,
    EventTriggerTracker,
    ResumeProbe,
    TriggerMatch,
)
from artemis.proactive.routines import RoutinesError, RoutineStore
from artemis.proactive.schedule import (
    briefing_occurrence,
    classify_reminder,
    format_local,
    local_day_bounds,
)
from artemis.proactive.store import (
    ProactiveStore,
    Reminder,
    reminder_event_id,
)
from artemis.proactive.triggers import build_notice, scan_folder, suggest_uses_external
from artemis.safety.gate import SafetyGate
from artemis.tools.base import ToolContext

# Talep eden süreç bu süreden uzun sessiz kalırsa öldüğü varsayılır. Brifing turu en çok
# `max_seconds` sürer; teslim için pay bırakılır.
STALE_MARGIN = timedelta(minutes=5)
# Özet saatinden bu kadar sonra üretilirse "gecikmeli" diye işaretlenir (uygulama kapalıydı).
SUMMARY_LATE_AFTER = timedelta(minutes=5)
MISSED_LIST_LIMIT = 20
# Başarısız tetikleyici teslimlerinde sınırsız deneme ve SQLite satırı birikmesini önler.
TRIGGER_MAX_ATTEMPTS = 3
TRIGGER_RETRY_BACKOFF_SECONDS = (60.0, 300.0)
BRIEFING_PREFIX = (
    "[Gözetimsiz proaktif tur: kullanıcı şu an ekranda olmayabilir ve onay veremez. "
    "Yalnız okuma araçlarını kullan; yan etkili işlemler reddedilir. Kısa, Türkçe bir "
    "özet yaz.]\n"
)


def _refuse(tool_name: str, arguments: dict[str, Any]) -> bool:
    """Gözetimsiz turda kapı onay sormaz; yine de bir çağrı gelirse cevap hayırdır."""
    return False


class ProactiveScheduler:
    def __init__(
        self,
        runtime: Runtime,
        store: ProactiveStore,
        deliverer: Deliverer,
        *,
        clock: Callable[[], datetime] | None = None,
        owner: str | None = None,
        active_app_getter: ActiveAppProvider | None = None,
        calendar_fetcher: CalendarEventsProvider | None = None,
        resume_probe: ResumeProbe | None = None,
        monotonic_clock: Callable[[], float] | None = None,
    ) -> None:
        self.runtime = runtime
        self.store = store
        self.deliverer = deliverer
        self.clock = clock if clock is not None else (lambda: datetime.now(UTC))
        self.owner = owner if owner is not None else uuid4().hex
        self.config = runtime.settings.proactive
        self.tz = ZoneInfo(self.config.timezone)
        self._capped_day: date | None = None
        self._routines_error_reported = False
        self._trigger_errors: set[str] = set()
        self._wake: asyncio.Event | None = None
        self._wake_loop: asyncio.AbstractEventLoop | None = None
        self._wake_pending = False
        self._event_tracker = EventTriggerTracker(
            runtime,
            active_app_getter=active_app_getter,
            calendar_fetcher=calendar_fetcher,
            resume_probe=resume_probe,
            monotonic_clock=monotonic_clock,
            clock_injected=clock is not None,
        )

    def notify_system_resume(self) -> None:
        """İşletim sistemi uykudan uyanma sinyalini (`WM_POWERBROADCAST`) zamanlayıcıya bildirir.

        `serve()` beklemesini hemen keser; böylece uykuda geciken hatırlatma ve uyanma
        tetikleyicileri bir sonraki `poll_seconds` yoklamasını beklemeden çalışır.
        """
        self._event_tracker.notify_resume()
        self._wake_pending = True
        wake = self._wake
        loop = self._wake_loop
        if wake is not None and loop is not None and not loop.is_closed():
            with suppress(RuntimeError):
                loop.call_soon_threadsafe(wake.set)

    async def notify_routine_completed(self, routine_name: str, success: bool = True) -> int:
        """Rutin tamamlandığında koşullu öneri zincirlerini değerlendirir (ADR 0086)."""
        settings = self.runtime.settings
        if not settings.proactive.enabled or not settings.triggers.enabled or not routine_name:
            return 0
        now = self.clock()
        start, end = local_day_bounds(now, self.tz)
        left = self.config.max_events_per_day - self.store.count_finished_between(start, end)
        if left <= 0:
            return 0
        matches = self._event_tracker.evaluate_chains(
            event_kind="routine_completed",
            source_name=routine_name,
            now=now,
            tz=self.tz,
            store=self.store,
            routine_success=success,
        )
        delivered_total = 0
        for match in matches:
            if left <= 0:
                break
            delivered = await self._fire_chain(match, start, now)
            if delivered:
                self._event_tracker.mark_chain_fired(match.chain_name, now)
                left -= delivered
                delivered_total += delivered
        return delivered_total

    async def serve(self, stop: asyncio.Event) -> None:
        """Sınırlı aralıklarla tarar; durdurma veya uyanma sinyali beklemeyi hemen keser."""
        audit = self.runtime.audit
        audit.emit("proactive_started", owner=self.owner, timezone=self.config.timezone)
        wake = asyncio.Event()
        self._wake = wake
        self._wake_loop = asyncio.get_running_loop()
        try:
            while not stop.is_set():
                self._wake_pending = False
                wake.clear()
                try:
                    await self.tick()
                except (OSError, ValueError, RuntimeError) as error:
                    # Depo (ProactiveStoreError bir RuntimeError'dır), saat dilimi veya teslim
                    # arızası zamanlayıcıyı sessizce öldürmemeli: denetime yazılır, sonraki
                    # taramada yeniden denenir. Talep edilmiş oluşum varsa belirsiz kalır.
                    audit.emit("proactive_error", error_type=type(error).__name__)
                if stop.is_set():
                    break
                if self._wake_pending or wake.is_set():
                    continue
                pending: set[asyncio.Task[Any]] = {
                    asyncio.create_task(stop.wait()),
                    asyncio.create_task(wake.wait()),
                }
                try:
                    _done, pending = await asyncio.wait(
                        pending,
                        timeout=self.config.poll_seconds,
                        return_when=asyncio.FIRST_COMPLETED,
                    )
                finally:
                    for task in pending:
                        task.cancel()
                    if pending:
                        await asyncio.gather(*pending, return_exceptions=True)
        finally:
            self._wake = None
            self._wake_loop = None

    async def tick(self) -> int:
        """Bir tarama; teslim edilen veya kapatılan oluşum sayısını döndürür."""
        now = self.clock()
        settings = self.runtime.settings
        stale_before = now - timedelta(seconds=settings.max_seconds) - STALE_MARGIN
        uncertain = self.store.mark_stale_claims(stale_before, now)
        if uncertain:
            self.runtime.audit.emit("proactive_uncertain", count=uncertain)
        start, end = local_day_bounds(now, self.tz)
        left = self.config.max_events_per_day - self.store.count_finished_between(start, end)
        handled = 0
        capped = False
        missed: list[Reminder] = []
        grace = timedelta(hours=self.config.reminder_grace_hours)
        for reminder in self.store.due_reminders(now):
            decision = classify_reminder(reminder.due_at, now, grace)
            event_id = reminder_event_id(reminder.id)
            if decision == "missed":
                if self.store.claim(event_id, reminder.due_at, "reminder", self.owner, now):
                    self.store.finish(
                        event_id, reminder.due_at, "missed", "Gecikme sınırı aşıldı.", now
                    )
                    missed.append(reminder)
                    handled += 1
                continue
            if decision == "wait":
                continue
            if left <= 0:
                capped = True
                continue
            if not self.store.claim(event_id, reminder.due_at, "reminder", self.owner, now):
                continue
            outcome = await self._deliver_reminder(reminder, late=decision == "late")
            self._finish(event_id, reminder.due_at, outcome, "completed")
            left -= int(outcome.delivered)
            handled += 1
        if missed:
            # Özet sınırdan bağımsız gönderilir: kaçırılanlar zaten "missed" kapandı ve
            # başka iz bırakmazdı; tek mesaj olduğu için yine de sınıra sayılır.
            delivered = await self._deliver_missed(missed, now)
            handled += delivered
            left -= delivered
        for briefing in self.config.briefings:
            scheduled = briefing_occurrence(
                briefing.days,
                briefing.at,
                now,
                self.tz,
                timedelta(hours=self.config.briefing_grace_hours),
            )
            if scheduled is None:
                continue
            if left <= 0:
                capped = True
                continue
            event_id = f"briefing:{briefing.name}"
            if not self.store.claim(event_id, scheduled, "briefing", self.owner, now):
                continue
            outcome, stop_reason = await self._run_briefing(briefing, scheduled)
            self._finish(event_id, scheduled, outcome, stop_reason)
            left -= int(outcome.delivered)
            handled += 1
        for name, scheduled in self._due_routines(now):
            if left <= 0:
                capped = True
                continue
            event_id = f"routine:{name}"
            if not self.store.claim(event_id, scheduled, "routine", self.owner, now):
                continue
            # Çalıştırılmaz: yalnız sorulur. Çalıştırma kullanıcının panel tıklamasıyla, onaylı
            # normal turda olur; gözetimsiz kural kapıda olduğu gibi kalır (ADR 0058).
            outcome = await self.deliverer.deliver(
                event_id=event_id,
                scheduled_for=scheduled,
                kind="routine",
                title=t("Rutin zamanı"),
                body=t("{name} rutininin zamanı. Çalıştırılsın mı?").format(name=name),
                private=False,
                routine=name,
            )
            self._finish(event_id, scheduled, outcome, "completed")
            left -= int(outcome.delivered)
            handled += 1
        if self.runtime.settings.daily_summary.enabled:
            if left <= 0:
                capped = True
            else:
                delivered = await self._daily_summary(now)
                left -= delivered
                handled += delivered
        triggers = self.runtime.settings.triggers
        if triggers.enabled:
            self._event_tracker.begin_tick(now)
            t_handled, left, t_capped = await self._run_triggers(triggers.items, start, now, left)
            self._event_tracker.end_tick()
            handled += t_handled
            capped = capped or t_capped
        if capped:
            today = now.astimezone(self.tz).date()
            if self._capped_day != today:
                # Denetim her taramada değil, yerel gün başına bir kez yazılır.
                self._capped_day = today
                self.runtime.audit.emit(
                    "proactive_capped", max_events_per_day=self.config.max_events_per_day
                )
        return handled

    async def _daily_summary(self, now: datetime) -> int:
        """Gün sonu özeti (ADR 0066): LLM'siz, yerel dosya + "hazır" bildirimi. Boş gün yazmaz.

        Özet deterministik olduğundan kapalıyken kaçan gün, süre payı içinde sonraki açılışta
        yine üretilir ("gecikmeli" etiketiyle). Hiçbir hata taramayı düşürmez.
        """
        settings = self.runtime.settings
        grace = timedelta(hours=self.config.briefing_grace_hours)
        scheduled = briefing_occurrence(
            (0, 1, 2, 3, 4, 5, 6),
            time.fromisoformat(settings.daily_summary.at),
            now,
            self.tz,
            grace,
        )
        if scheduled is None:
            return 0
        event_id = "daily_summary"
        if not self.store.claim(event_id, scheduled, "daily_summary", self.owner, now):
            return 0
        day = scheduled.astimezone(self.tz).date()
        start, end = local_day_bounds(scheduled, self.tz)
        try:
            counts = self.store.finished_counts_between(start, end, "reminder")
            text = await asyncio.to_thread(
                build_summary,
                settings.audit_path,
                day,
                start,
                end,
                reminders=counts,
                late_at=format_local(now, self.tz) if now - scheduled > SUMMARY_LATE_AFTER else "",
            )
            if text is not None:
                await asyncio.to_thread(
                    write_summary, summary_path(settings.state_dir, day), text
                )
        except (OSError, ValueError, RuntimeError, ArithmeticError) as error:
            self.runtime.audit.emit("daily_summary_error", error_type=type(error).__name__)
            self._finish(event_id, scheduled, DeliveryOutcome(False, {}), "completed")
            return 0
        if text is None:
            # Boş gün: dosya da bildirim de yok. "missed" yalnız yeniden talep edilmesin diye
            # kapanış durumudur; günlük sınıra sayılmaz.
            self.store.finish(
                event_id, scheduled, "missed", "Boş gün; özet yazılmadı.", self.clock()
            )
            return 0
        outcome = await self.deliverer.deliver(
            event_id=event_id,
            scheduled_for=scheduled,
            kind="daily_summary",
            title=t("Günün özeti hazır"),
            body=t("{day} özeti state_dir/gunluk klasörüne yazıldı.").format(
                day=day.isoformat()
            ),
            private=True,
            summary_day=day.isoformat(),
            local_only=True,  # kullanıcının etkinliği: Telegram'a hiç gitmez
        )
        self._finish(event_id, scheduled, outcome, "completed")
        return int(outcome.delivered)

    async def _poll_trigger(
        self, trigger: TriggerConfig, now: datetime
    ) -> list[str]:
        """Klasörü tarar, durumu yazar; bildirilmeye hazır (boyutu iki yoklamada aynı) dosyaları
        döndürür. İlk tarama yalnız taban çizgisidir. Hazır dosyalar teslim başarılı olana dek
        beklemede kalır; teslim başarısız olursa veya günlük sınır doluysa sonraki taramada
        yeniden bildirilir."""
        found, truncated = await asyncio.to_thread(scan_folder, trigger.folder, trigger.pattern)
        known = self.store.trigger_files(trigger.name)
        if known is None:  # ilk tarama: var olanlar bildirilmez
            baseline = {name: (size, True) for name, size in found.items()}
            self.store.save_trigger_files(trigger.name, baseline, keep_missing=False)
            return []
        rows: dict[str, tuple[int, bool]] = {}
        ready: list[str] = []
        for name, size in found.items():
            before = known.get(name)
            if before is None or (not before[1] and before[0] != size):
                rows[name] = (size, False)  # yeni ya da hâlâ büyüyor
            elif before[1]:
                rows[name] = before
            else:
                ready.append(name)
                # Teslim başarısız olursa kaybolmasın diye görüldü işareti teslim sonrası yazılır.
                rows[name] = (size, False)
        self.store.save_trigger_files(trigger.name, rows, keep_missing=truncated)
        return ready

    def _mark_trigger_seen(self, trigger_name: str, ready: list[str]) -> None:
        # Yalnız başarılı teslimden sonra tetikleyici dosyaları görüldü işaretlenir.
        known = self.store.trigger_files(trigger_name) or {}
        updates = {name: (known[name][0], True) for name in ready if name in known}
        if updates:
            self.store.save_trigger_files(trigger_name, updates, keep_missing=True)

    def _claim_with_retry(
        self, base_id: str, day_start: datetime, kind: str, now: datetime
    ) -> str | None:
        """Başarısız teslimi en fazla `TRIGGER_MAX_ATTEMPTS` kez ve geri çekilmeyle dener."""
        for attempt in range(1, TRIGGER_MAX_ATTEMPTS + 1):
            event_id = base_id if attempt == 1 else f"{base_id}:{attempt}"
            if self.store.claim(event_id, day_start, kind, self.owner, now):
                return event_id
            info = self.store.occurrence_info(event_id, day_start)
            if info is None or info[0] != "failed":
                return None
            if attempt >= TRIGGER_MAX_ATTEMPTS:
                return None
            delay = TRIGGER_RETRY_BACKOFF_SECONDS[
                min(attempt - 1, len(TRIGGER_RETRY_BACKOFF_SECONDS) - 1)
            ]
            finished_at = info[1]
            if finished_at is not None and (now - finished_at).total_seconds() < delay:
                return None
        return None

    async def _fire_trigger(
        self, trigger: TriggerConfig, ready: list[str], day_start: datetime, now: datetime
    ) -> int:
        digest = hashlib.sha1("|".join(sorted(ready)).encode("utf-8")).hexdigest()[:12]
        # Aynı dosya kümesi aynı yerel günde bir kez talep edilir: iki süreç çift bildirmez.
        # Önceki deneme `failed` bittiyse sınırlı sayıda ve geri çekilmeyle yeniden denenir.
        base_id = f"trigger:{trigger.name}:{digest}"
        event_id = self._claim_with_retry(base_id, day_start, "trigger", now)
        if event_id is None:
            return 0
        routine = trigger.routine if self.runtime.settings.routines.enabled else None
        title, body, suggest = build_notice(
            trigger.name, trigger.folder, trigger.message, trigger.suggest, ready
        )
        # Yalnız sorulur; çalıştırma/yazma kullanıcının tıklamasıyla, normal turda olur.
        # Dosya adı kişisel olabilir: Telegram'a gitmez.
        outcome = await self.deliverer.deliver(
            event_id=event_id,
            scheduled_for=day_start,
            kind="trigger",
            title=title,
            body=body,
            private=True,
            routine=routine or "",
            suggest=suggest,
            local_only=True,
            suggest_tainted=suggest_uses_external(trigger.suggest),
        )
        self._finish(event_id, day_start, outcome, "completed")
        return int(outcome.delivered)

    async def _run_triggers(
        self,
        items: Any,
        day_start: datetime,
        now: datetime,
        left: int,
    ) -> tuple[int, int, bool]:
        handled = 0
        capped = False
        for trigger in items:
            kind = getattr(trigger, "kind", "folder")
            try:
                if kind == "folder":
                    ready = await self._poll_trigger(trigger, now)
                    if not ready:
                        continue
                    if left <= 0:
                        capped = True
                        continue
                    delivered = await self._fire_trigger(trigger, ready, day_start, now)
                    if delivered:
                        self._mark_trigger_seen(trigger.name, ready)
                else:
                    match = await self._event_tracker.poll(trigger, now, self.store)
                    if match is None:
                        continue
                    if left <= 0:
                        capped = True
                        continue
                    delivered = await self._fire_event_trigger(trigger, match, day_start, now)
                    if delivered:
                        self._event_tracker.mark_fired(trigger, match, now)
            except (OSError, ValueError, RuntimeError) as error:
                if trigger.name not in self._trigger_errors:
                    self._trigger_errors.add(trigger.name)
                    self.runtime.audit.emit(
                        "trigger_unavailable", trigger=trigger.name, error_type=type(error).__name__
                    )
                continue
            self._trigger_errors.discard(trigger.name)
            left -= delivered
            handled += delivered
            if delivered > 0:
                c_delivered, left, c_capped = await self._deliver_trigger_chains(
                    trigger.name, day_start, now, left
                )
                handled += c_delivered
                capped = capped or c_capped
        return handled, left, capped

    async def _deliver_trigger_chains(
        self, source_name: str, day_start: datetime, now: datetime, left: int
    ) -> tuple[int, int, bool]:
        matches = self._event_tracker.evaluate_chains(
            event_kind="trigger_fired",
            source_name=source_name,
            now=now,
            tz=self.tz,
            store=self.store,
        )
        handled = 0
        capped = False
        for match in matches:
            if left <= 0:
                capped = True
                break
            delivered = await self._fire_chain(match, day_start, now)
            if delivered:
                self._event_tracker.mark_chain_fired(match.chain_name, now)
                left -= delivered
                handled += delivered
        return handled, left, capped

    async def _fire_event_trigger(
        self, trigger: TriggerConfig, match: TriggerMatch, day_start: datetime, now: datetime
    ) -> int:
        digest = hashlib.sha1(match.event_key.encode("utf-8")).hexdigest()[:12]
        base_id = f"trigger:{trigger.name}:{digest}"
        event_id = self._claim_with_retry(base_id, day_start, "trigger", now)
        if event_id is None:
            return 0
        routine = match.routine if self.runtime.settings.routines.enabled else ""
        outcome = await self.deliverer.deliver(
            event_id=event_id,
            scheduled_for=day_start,
            kind="trigger",
            title=match.title,
            body=match.body,
            private=True,
            routine=routine,
            suggest=match.suggest,
            local_only=True,
            suggest_tainted=match.suggest_tainted,
        )
        self._finish(event_id, day_start, outcome, "completed")
        return int(outcome.delivered)

    async def _fire_chain(
        self, match: ChainMatch, day_start: datetime, now: datetime
    ) -> int:
        digest = hashlib.sha1(match.event_key.encode("utf-8")).hexdigest()[:12]
        base_id = f"chain:{match.chain_name}:{digest}"
        event_id = self._claim_with_retry(base_id, day_start, "trigger_chain", now)
        if event_id is None:
            return 0
        routine = match.routine if self.runtime.settings.routines.enabled else ""
        outcome = await self.deliverer.deliver(
            event_id=event_id,
            scheduled_for=day_start,
            kind="trigger_chain",
            title=match.title,
            body=match.body,
            private=True,
            routine=routine,
            suggest=match.suggest,
            local_only=True,
            suggest_tainted=match.suggest_tainted,
        )
        self._finish(event_id, day_start, outcome, "completed")
        return int(outcome.delivered)

    def _due_routines(self, now: datetime) -> list[tuple[str, datetime]]:
        """Zamanı gelen zamanlı rutinler; bozuk dosya zamanlayıcıyı durdurmaz."""
        settings = self.runtime.settings
        if not settings.routines.enabled:
            return []
        try:
            routines = RoutineStore(settings.state_dir / "routines.json").load()
        except RoutinesError:
            if not self._routines_error_reported:
                self._routines_error_reported = True
                self.runtime.audit.emit("routines_unavailable", reason="corrupt_or_unreadable")
            return []
        self._routines_error_reported = False
        grace = timedelta(hours=self.config.briefing_grace_hours)
        due: list[tuple[str, datetime]] = []
        for routine in routines:
            if routine.schedule is None:
                continue
            scheduled = briefing_occurrence(
                routine.schedule.days,
                time.fromisoformat(routine.schedule.at),
                now,
                self.tz,
                grace,
            )
            if scheduled is not None:
                due.append((routine.name, scheduled))
        return due

    def _finish(
        self, event_id: str, scheduled: datetime, outcome: DeliveryOutcome, stop_reason: str
    ) -> None:
        ok = outcome.delivered and stop_reason == "completed"
        detail = json.dumps(
            {"targets": outcome.targets, "stop_reason": stop_reason}, ensure_ascii=False
        )
        self.store.finish(
            event_id, scheduled, "delivered" if ok else "failed", detail, self.clock()
        )

    async def _deliver_reminder(self, reminder: Reminder, *, late: bool) -> DeliveryOutcome:
        body = reminder.text
        if late:
            body += "\n" + t("(Gecikmeli: {due} için kurulmuştu.)").format(
                due=format_local(reminder.due_at, self.tz)
            )
        if reminder.created_tainted:
            body += "\n" + t("(Bu hatırlatma dış bir içerik okunduktan sonra kuruldu.)")
        return await self.deliverer.deliver(
            event_id=reminder_event_id(reminder.id),
            scheduled_for=reminder.due_at,
            kind="reminder",
            title=t("Hatırlatma"),
            body=body,
            private=reminder.created_private,
        )

    async def _deliver_missed(self, missed: list[Reminder], now: datetime) -> int:
        """Kapalıyken kaçırılanlar tek özet olarak, yine talep edilerek bildirilir."""
        event_id = "missed-summary"
        if not self.store.claim(event_id, now, "missed_summary", self.owner, now):
            return 0
        lines = [
            f"- {format_local(item.due_at, self.tz)}: {item.text}"
            for item in missed[:MISSED_LIST_LIMIT]
        ]
        if len(missed) > MISSED_LIST_LIMIT:
            lines.append(
                t("... ve {count} hatırlatma daha.").format(
                    count=len(missed) - MISSED_LIST_LIMIT
                )
            )
        outcome = await self.deliverer.deliver(
            event_id=event_id,
            scheduled_for=now,
            kind="missed_summary",
            title=t("Kaçırılan {count} hatırlatma").format(count=len(missed)),
            body=t("Artemis kapalıyken zamanı geçti:") + "\n" + "\n".join(lines),
            private=any(item.created_private for item in missed),
        )
        self._finish(event_id, now, outcome, "completed")
        return int(outcome.delivered)

    async def _run_briefing(
        self, briefing: BriefingConfig, scheduled: datetime
    ) -> tuple[DeliveryOutcome, str]:
        runtime = self.runtime
        live_settings = runtime.context.settings
        # Ayrı bağlam: iptal sinyali, tur kimliği ve süre kullanıcının turuyla paylaşılmaz.
        context = ToolContext(
            workspace=runtime.context.workspace,
            settings=live_settings,
            audit=runtime.audit,
            services=runtime.context.services,
            user_text=briefing.prompt,
        )
        agent = AgentLoop(runtime.provider, SafetyGate(runtime.registry), context, _refuse)
        runner = CommandRunner(
            agent, ConversationContext(0, live_settings.context_token_budget)
        )
        local = format_local(scheduled, self.tz)
        text = t(BRIEFING_PREFIX) + t("Brifing «{name}» ({local}): {prompt}").format(
            name=briefing.name, local=local, prompt=briefing.prompt
        )
        result = await runner.run(text, unattended=True)
        record = result.record
        if record is None:
            body = t("Brifing tamamlanmadı ({stop_reason}).").format(
                stop_reason=result.stop_reason
            )
            private = False
        else:
            body = result.text or t("(boş yanıt)")
            private = record.answer_private
        outcome = await self.deliverer.deliver(
            event_id=f"briefing:{briefing.name}",
            scheduled_for=scheduled,
            kind="briefing",
            title=t("Brifing · {name}").format(name=briefing.name),
            body=body,
            private=private,
        )
        return outcome, result.stop_reason
