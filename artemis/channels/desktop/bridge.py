"""Qt'siz worker, kontrol mesajları ve senkron onay aracısı."""

from __future__ import annotations

import asyncio
import json
import logging
import queue
import threading
from collections.abc import Awaitable, Callable
from concurrent.futures import TimeoutError
from contextlib import suppress
from decimal import Decimal
from pathlib import Path
from time import monotonic
from typing import Any
from uuid import uuid4

from pydantic import BaseModel

from artemis.brain.agent_loop import RunResult
from artemis.brain.models import Completion, Message
from artemis.brain.router import ProviderRouter
from artemis.brain.streaming import ResponseStream
from artemis.channels.desktop import dictation_bridge, profile_bridge, ptt_bridge, speaker_bridge
from artemis.channels.desktop.bridge_events import (
    Activity as Activity,
)
from artemis.channels.desktop.bridge_events import (
    ActivityGap as ActivityGap,
)
from artemis.channels.desktop.bridge_events import (
    Approval as Approval,
)
from artemis.channels.desktop.bridge_events import (
    BridgeEvent as BridgeEvent,
)
from artemis.channels.desktop.bridge_events import (
    Failed as Failed,
)
from artemis.channels.desktop.bridge_events import (
    Finished as Finished,
)
from artemis.channels.desktop.bridge_events import (
    Proactive as Proactive,
)
from artemis.channels.desktop.bridge_events import (
    State as State,
)
from artemis.channels.desktop.bridge_events import (
    ToolFinished as ToolFinished,
)
from artemis.channels.desktop.bridge_events import (
    VoiceCommand as VoiceCommand,
)
from artemis.channels.desktop.bridge_events import (
    _ApprovalBroker as _ApprovalBroker,
)
from artemis.channels.desktop.bridge_events import (
    _PendingApproval as _PendingApproval,
)
from artemis.channels.desktop.computer_host import ComputerHost
from artemis.channels.desktop.dictation import Dictation
from artemis.channels.desktop.dictation import windows_backend as windows_backend
from artemis.channels.desktop.selection import (
    SelectionActions,
    local_chat_alias,
)
from artemis.channels.desktop.selection import (
    windows_selection_backend as windows_selection_backend,
)
from artemis.channels.runtime import (
    Approval as ApprovalCallback,
)
from artemis.channels.runtime import (
    AuditObserver,
    Runtime,
    create_runtime,
)
from artemis.channels.steering import Steering
from artemis.channels.telegram.api import TelegramClient, build_telegram_client
from artemis.channels.voice.adapters import SoundDeviceMicrophone as SoundDeviceMicrophone
from artemis.channels.voice.contracts import VoiceConfigError
from artemis.channels.voice.core import VoiceController
from artemis.channels.voice.ema_pin import EMA_OUTDATED_MSG, EMA_TAMPERED_MSG
from artemis.channels.voice.ema_synthesizer import EMA_NOT_INSTALLED_MSG
from artemis.channels.voice.factory import (
    VOICE_STAGE_MESSAGES,
    build_voice_controller,
    voice_stage_of,
)
from artemis.channels.voice.factory import (
    build_dictation_recognizer as build_dictation_recognizer,
)
from artemis.channels.voice.metrics import EventCollector, collector_report, write_report
from artemis.config.settings import DictationConfig, MemoryConfig
from artemis.i18n import localize, t
from artemis.proactive.delivery import Deliverer
from artemis.proactive.scheduler import ProactiveScheduler
from artemis.proactive.store import ProactiveStore, ProactiveStoreError
from artemis.tools.code_agent_jobs import ACTIVE, CodeAgentJobs

RuntimeFactory = Callable[[Path, ApprovalCallback, AuditObserver], Runtime]
# İşçi döngüsünde çalışır: runtime, köprünün istek modelinden geçen komut çalıştırıcısı
# ve durum bildirimi alır. Testler gerçek mikrofon yerine sahte denetleyici verir.
VoiceFactory = Callable[
    [Runtime, Callable[[str], Awaitable[RunResult]], Callable[[str], None]],
    Awaitable[VoiceController],
]

_BUSY_TEXT = "Şu an başka bir işlem sürüyor; komut çalıştırılmadı."
# Kapanışta temizliği beklemenin üst sınırı. İptali yutan bir görev uygulamayı sonsuza dek
# "Temizleniyor…"da tutmasın; aşılırsa neyin beklendiği denetime yazılıp döngü durdurulur.
SHUTDOWN_CLEANUP_SECONDS = 15.0
SHUTDOWN_EXECUTOR_SECONDS = 5.0
_VOICE_ERROR_TEXT = "Ses açılamadı; ses paketini, model dosyalarını ve mikrofonu kontrol edin."
_VOICE_UNKNOWN_STAGE_MSG = "ses başlatılamadı"
_KNOWN_VOICE_MESSAGES: frozenset[str] = frozenset(
    {
        EMA_NOT_INSTALLED_MSG,
        EMA_OUTDATED_MSG,
        EMA_TAMPERED_MSG,
    }
)


def format_voice_error(
    error: BaseException, *, phase: str = "start"
) -> tuple[str, str, str, str]:
    """Ses hatasından `(stage, error_type, ui_message, audit_message)` üretir.

    Ham istisna metni (yol veya sır içerebilir) ne arayüze ne de denetime yazılır; yalnız
    hata sınıfı adı, bilinen Artemis sabit iletileri ve Artemis'in kendi `VoiceConfigError`
    ayar doğrulama iletileri gösterilir.
    """
    error_type = type(error).__name__
    stage = voice_stage_of(error) or ("voice_session" if phase == "run" else "unknown")
    raw_text = str(error).strip()
    if raw_text in _KNOWN_VOICE_MESSAGES:
        ui_msg = t("Ses açılamadı: {detail}").format(detail=localize(raw_text[:300]))
        return stage, error_type, ui_msg, raw_text
    if phase == "start" and isinstance(error, VoiceConfigError) and raw_text:
        stage_reason = VOICE_STAGE_MESSAGES.get(stage, _VOICE_UNKNOWN_STAGE_MSG)
        ui_msg = t("Ses açılamadı: {detail}").format(detail=localize(raw_text[:300]))
        return stage, error_type, ui_msg, f"{stage_reason} ({error_type})"
    if stage in VOICE_STAGE_MESSAGES:
        reason_tr = VOICE_STAGE_MESSAGES[stage]
        ui_msg = t("Ses açılamadı: {reason} ({error_type})").format(
            reason=t(reason_tr), error_type=error_type
        )
        return stage, error_type, ui_msg, f"{reason_tr} ({error_type})"
    ui_msg = t(
        "Ses açılamadı ({error_type}); ses paketini, model dosyalarını ve mikrofonu kontrol edin."
    ).format(error_type=error_type)
    return stage, error_type, ui_msg, f"{_VOICE_UNKNOWN_STAGE_MSG} ({error_type})"


def _tool_labels(runtime: Runtime) -> dict[str, tuple[str, str]]:
    """Araç sınıflarındaki okunur adları bir kez toplar; işçi kaydı değiştirilmez.

    Kayıt listesi yerine ``definitions()`` ile ad alınır; böylece registry'nin iç
    sözlüğüne dokunulmaz. Etiketi olmayan araç tabloya girmez ve ham adla görünür.
    """
    labels: dict[str, tuple[str, str]] = {}
    for definition in runtime.registry.definitions():
        tool = runtime.registry.get(definition.name)
        if tool is not None and (tool.label or tool.done_label):
            labels[definition.name] = (tool.label, tool.done_label)
    return labels


def _ignore_reset_on_close(loop: asyncio.AbstractEventLoop, context: dict[str, Any]) -> None:
    """Windows Proactor, karşı taraf zaten kopardığı TLS soketini kapatırken
    ConnectionResetError (WinError 10054) basar; bağlantı zaten bitmiştir, gürültüdür."""
    reset = isinstance(context.get("exception"), ConnectionResetError)
    if reset and "_call_connection_lost" in repr(context.get("handle")):
        return
    loop.default_exception_handler(context)


async def _complete_selection(
    provider: Any, messages: list[Message], model: str | None, timeout: float
) -> Completion:
    """Seçili metin için yerel model istendiyse yönlendirici olmadan buluta düşmez."""
    if model is None:
        return await provider.complete(messages, [], timeout=timeout)
    if isinstance(provider, ProviderRouter):
        return await provider.complete(messages, [], timeout=timeout, model=model)
    raise RuntimeError("Seçili yerel model yönlendirilemiyor.")


logger = logging.getLogger(__name__)


def _log_voice_start_failure(future: Any) -> None:
    """Başlatma korutininden sızan hata sessizce kaybolmasın (yalnız tür adı loglanır)."""
    if future.cancelled():
        return
    error = future.exception()
    if error is not None:
        logger.warning("Ses başlatma görevi hatayla bitti (%s).", type(error).__name__)


class DesktopBridge:
    """Tek işçi loop'u yönetir; GUI thread'i hiçbir asyncio nesnesine dokunmaz."""

    def __init__(
        self,
        config_path: Path,
        runtime_factory: RuntimeFactory | None = None,
        voice_factory: VoiceFactory | None = None,
    ) -> None:
        self._config_path = config_path
        self._runtime_factory = runtime_factory
        self._voice_factory: VoiceFactory = (
            voice_factory if voice_factory is not None else build_voice_controller
        )
        self._events: queue.SimpleQueue[BridgeEvent] = queue.SimpleQueue()
        self._audit_queue: queue.Queue[Activity] = queue.Queue(maxsize=256)
        self._audit_lock = threading.Lock()
        self._audit_dropped = 0
        self._audit_seq = 0
        self._turn_requests: dict[str, str] = {}
        self._lock = threading.RLock()
        self._broker = _ApprovalBroker(self)
        self._loop: asyncio.AbstractEventLoop | None = None
        self._runtime: Runtime | None = None
        # Araç etiketleri runtime kurulunca bir kez dolar; GUI yalnız kopya okur.
        self._labels: dict[str, tuple[str, str]] = {}
        self._active_request: str | None = None
        self._active_task: asyncio.Task[Any] | None = None
        self._cleanup_task: asyncio.Task[None] | None = None
        self._cleanup_pending = False
        self._shutdown = False
        self._shutdown_deadline: float | None = None
        self._loop_stopping = False
        # Ses durumu _lock altında okunur/yazılır; mikrofon yalnız start_voice ile açılır.
        self._voice_starting = False
        self._voice_stop_requested = False
        self._voice_controller: VoiceController | None = None
        self._voice_task: asyncio.Task[None] | None = None
        self._ptt_holding = False
        self._ptt_auto_voice = False
        self._ptt_drain_task: asyncio.Task[None] | None = None
        # Dikte (ADR 0057) ilk kısayol basışında kurulur; ayar imzası değişince yenilenir.
        self._dictation: Dictation | None = None
        self._dictation_override: DictationConfig | None = None
        self._dictation_signature: tuple[float, int | str | None, str, str, bool] | None = None
        # Seçili metin eylemleri (ADR 0062) de ilk kısayol basışında işçi döngüsünde kurulur.
        self._selection: SelectionActions | None = None
        # Proaktif zamanlayıcı (ADR 0027) yalnız işçi döngüsünde yaşar.
        self._proactive_stop: asyncio.Event | None = None
        self._proactive_task: asyncio.Task[None] | None = None
        self._proactive_telegram: TelegramClient | None = None
        self._proactive_scheduler: ProactiveScheduler | None = None
        self._background_tasks: set[asyncio.Task[Any]] = set()
        self._ready = threading.Event()
        self._stopped = threading.Event()
        self._computer_minimize_event = threading.Event()
        self._thread = threading.Thread(
            target=self._thread_main, name="artemis-desktop", daemon=True
        )
        self._thread.start()

    @property
    def stopped(self) -> bool:
        return self._stopped.is_set()

    def active_job_count(self) -> int:
        """Sürmekte olan kod ajanı işi sayısı; GUI listesi bayatken doğrudan kaynaktır.

        `status()` kilit altında kopya verir, GUI thread'inden çağırmak güvenlidir.
        """
        runtime = self._runtime
        jobs = runtime.context.services.get("code_agent_jobs") if runtime is not None else None
        if not isinstance(jobs, CodeAgentJobs):
            return 0
        return sum(
            1 for job in jobs.status() if job["status"] in ACTIVE or job.get("cleanup_pending")
        )

    def labels(self) -> dict[str, tuple[str, str]]:
        """Araç adından (onay başlığı, adım satırı) çiftine kopya; GUI bunu değiştiremez."""
        return dict(self._labels)

    @property
    def voice_active(self) -> bool:
        with self._lock:
            return self._voice_starting or self._voice_task is not None

    def start_voice(self) -> bool:
        """Sesi açar (GUI thread'i); mikrofonu yalnız kullanıcının bu çağrısı açar."""
        with self._lock:
            if (
                not self._ready.is_set()
                or self._stopped.is_set()
                or self._shutdown
                or self._voice_starting
                or self._voice_task is not None
            ):
                return False
            self._voice_starting = True
            self._voice_stop_requested = False
            # Önce kendi bayrağı, sonra dikteye bakış: dikte de tersini yapar (aynı anda
            # iki mikrofon açılmaz, dikte sesi asistan komutu sayılmaz).
            dictation = self._dictation
            if dictation is not None and dictation.busy:
                self._voice_starting = False
                self._events.put(State("dictation_message", t("Dikte sürerken ses açılamaz.")))
                return False
        loop = self._loop
        try:
            if loop is None:
                raise RuntimeError("İşçi döngüsü yok.")
            future = asyncio.run_coroutine_threadsafe(self._start_voice_on_worker(), loop)
            future.add_done_callback(_log_voice_start_failure)
        except RuntimeError:
            # Döngü kapanmışsa ses başlamaz; bayrak takılı kalıp yeni denemeyi engellemesin.
            with self._lock:
                self._voice_starting = False
            return False
        return True

    def stop_voice(self) -> bool:
        """Sesi kapatır; "off" olayını denetleyicinin kendi kapanışı yayımlar."""
        with self._lock:
            if not (self._voice_starting or self._voice_task is not None):
                return False
            self._voice_stop_requested = True
        loop = self._loop
        if loop is None:
            return False
        try:
            loop.call_soon_threadsafe(self._stop_voice_on_worker)
        except RuntimeError:
            return False
        return True

    def ptt_press(self) -> bool:
        """Bas-konuş başlangıcı (GUI thread'i): aktif sese bağlanır veya geçici ses başlatır."""
        return ptt_bridge.ptt_press(self, State)

    def ptt_release(self) -> bool:
        """Bas-konuş bitişi (GUI thread'i): biriken sesi komut olarak işler."""
        return ptt_bridge.ptt_release(self)

    def toggle_dictation(self) -> bool:
        """Dikte kısayolu (GUI thread'i): kayıt başlatır ya da durdurup yazdırır (ADR 0057)."""
        loop = self._loop
        if loop is None or not self._ready.is_set() or self._shutdown:
            return False
        try:
            loop.call_soon_threadsafe(self._toggle_dictation_on_worker)
        except RuntimeError:
            return False
        return True

    def ack_computer_session(self) -> None:
        """GUI ana pencereyi simge durumuna küçültünce işçi beklemeyi bitirir."""
        self._computer_minimize_event.set()

    def _on_computer_session_start(self) -> None:
        self._computer_minimize_event.clear()
        self._events.put(State("computer_session", "start"))
        self._computer_minimize_event.wait(0.35)

    def _on_computer_session_end(self) -> None:
        self._events.put(State("computer_session", "end"))

    def reload_memory_settings(self, memory: MemoryConfig) -> bool:
        """Ayarlar kaydedilince modele geçmiş gizleme tercihini canlıya alır.

        `encrypt_at_rest` yeniden başlatma ister; yalnız `hide_history_from_model` güncellenir.
        """
        loop = self._loop
        if loop is None or not self._ready.is_set() or self._shutdown:
            return False
        try:
            loop.call_soon_threadsafe(self._reload_memory_settings_on_worker, memory)
        except RuntimeError:
            return False
        return True

    def _reload_memory_settings_on_worker(self, memory: MemoryConfig) -> None:
        runtime = self._runtime
        if runtime is None or self._shutdown:
            return
        updated = runtime.context.settings.memory.model_copy(
            update={"hide_history_from_model": memory.hide_history_from_model}
        )
        runtime.context.settings = runtime.context.settings.model_copy(update={"memory": updated})

    def reload_dictation_settings(self, dictation: DictationConfig) -> bool:
        """Ayarlar kaydedilince dikte ayarlarını sekme açıkken de canlıya alır."""
        loop = self._loop
        if loop is None or not self._ready.is_set() or self._shutdown:
            return False
        try:
            loop.call_soon_threadsafe(self._reload_dictation_settings_on_worker, dictation)
        except RuntimeError:
            return False
        return True

    def _reload_dictation_settings_on_worker(self, dictation: DictationConfig) -> None:
        dictation_bridge.reload_dictation_settings_on_worker(self, dictation)

    def _toggle_dictation_on_worker(self) -> None:
        dictation_bridge.toggle_dictation_on_worker(self)

    def selection_hotkey(self) -> bool:
        """Seçili metin kısayolu (GUI thread'i): seçimi yakalar (ADR 0062)."""
        return self._selection_call(lambda actions: actions.start_capture())

    def selection_capture_mouse(self, hwnd: int, pre_text: str | None) -> bool:
        """Fare seçimi sonrası simge tıklamasıyla yakalama başlatır."""
        if pre_text is not None and pre_text.strip():
            return self._selection_call(lambda actions: actions.accept_selection(hwnd, pre_text))
        return self._selection_call(lambda actions: actions.start_capture(skip_key_wait=True))

    def selection_run(self, action: str) -> bool:
        return self._selection_call(lambda actions: actions.start_run(action))

    def selection_write_back(self) -> bool:
        return self._selection_call(lambda actions: actions.start_write_back())

    def budget_target(self) -> tuple[Path, Decimal] | None:
        """Aktif çalışma zamanının bütçe veritabanı yolunu ve günlük sınırını döndürür."""
        runtime = self._runtime
        if runtime is None:
            return None
        return runtime.settings.state_dir / "budget.sqlite3", runtime.settings.daily_budget_usd

    def _selection_call(self, call: Callable[[SelectionActions], None]) -> bool:
        loop = self._loop
        if loop is None or not self._ready.is_set() or self._shutdown:
            return False
        try:
            loop.call_soon_threadsafe(self._selection_on_worker, call)
        except RuntimeError:
            return False
        return True

    def _selection_on_worker(self, call: Callable[[SelectionActions], None]) -> None:
        runtime = self._runtime
        if runtime is None or self._shutdown or not runtime.settings.selection_actions.enabled:
            return
        if self._selection is None:
            settings = runtime.settings

            async def complete(
                messages: list[Message], model: str | None, timeout: float
            ) -> Completion:
                # ARAÇSIZ: seçili metin dış veridir, hiçbir araç çağrısı açılmaz (ADR 0062).
                return await _complete_selection(runtime.provider, messages, model, timeout)

            self._selection = SelectionActions(
                audit=runtime.audit,
                backend=windows_selection_backend(windows_backend()),
                complete=complete,
                emit=lambda kind, text: self._events.put(State(f"selection_{kind}", text)),
                translate_to=settings.selection_actions.translate_to,
                cloud_allowed=settings.allow_cloud_clipboard,
                local_alias=local_chat_alias(settings),
                profile_getter=lambda: runtime.context.settings.work_profile,
                other_busy=lambda: self._dictation is not None and self._dictation.busy,
                timeout=min(settings.provider_timeout_seconds * 2, settings.max_seconds),
            )
        call(self._selection)

    def _post(self, callback: Callable[..., None], *args: Any) -> bool:
        loop = self._loop
        if loop is None:
            return False
        try:
            loop.call_soon_threadsafe(callback, *args)
        except RuntimeError:
            return False
        return True

    def submit(self, text: str, *, tainted: bool = False) -> str | None:
        request_id = str(uuid4())
        with self._lock:
            if (
                not self._ready.is_set()
                or self._stopped.is_set()
                or self._shutdown
                or self._active_request is not None
            ):
                return None
            if self._cleanup_pending:
                return None
            self._active_request = request_id
            self._broker.begin_request(request_id)
        if not self._post(self._start_turn, request_id, text, tainted):
            with self._lock:
                if self._active_request == request_id:
                    self._active_request = None
            return None
        return request_id

    def submit_tool(self, name: str, arguments: BaseModel, quiet: bool = False) -> str | None:
        """Tipli GUI isteği aynı worker ve onay aracısından geçer; model çağrılmaz.

        `quiet` arka plan yoklaması içindir: "Çalışıyor" durumu yayınlanmaz, böylece
        pet ve düğmeler her yoklamada meşgule dönmez."""
        if len(arguments.model_dump_json().encode("utf-8")) > 32 * 1024:
            return None
        request_id = str(uuid4())
        with self._lock:
            if (
                not self._ready.is_set()
                or self._stopped.is_set()
                or self._shutdown
                or self._active_request is not None
                or self._cleanup_pending
            ):
                return None
            self._active_request = request_id
            self._broker.begin_request(request_id)
        if not self._post(
            self._start_tool, request_id, name, arguments.model_copy(deep=True), quiet
        ):
            with self._lock:
                if self._active_request == request_id:
                    self._active_request = None
            return None
        return request_id

    def _start_tool(
        self, request_id: str, name: str, arguments: BaseModel, quiet: bool = False
    ) -> None:
        if not quiet:
            self._events.put(State("running", t("Araç isteği çalışıyor."), request_id))
        self._active_task = asyncio.create_task(self._run_tool(request_id, name, arguments))

    async def _run_tool(self, request_id: str, name: str, arguments: BaseModel) -> None:
        runtime = self._runtime
        delivered = False
        try:
            if runtime is None or self._shutdown or self._broker.is_cancelled():
                self._events.put(
                    Failed(request_id, "Cancelled", t("Araç başlamadan iptal edildi."))
                )
                delivered = True
                return
            result = await runtime.runner.dispatch_tool(name, arguments)
            self._enqueue_activity(request_id, "turn_end", {"stop_reason": "completed"})
            self._events.put(ToolFinished(request_id, name, result))
            delivered = True
        except (OSError, ValueError, RuntimeError, TypeError) as error:
            self._events.put(Failed(request_id, type(error).__name__, t("Araç tamamlanamadı.")))
            delivered = True
        finally:
            # Beklenmeyen hata yukarı çıkarken GUI'nin takılı kalmaması için olay üretilir.
            if not delivered:
                self._events.put(Failed(request_id, "Interrupted", t("Araç tamamlanamadı.")))
            self._finish_request(request_id)

    def cancel(self, request_id: str) -> bool:
        with self._lock:
            if self._active_request != request_id or self._shutdown:
                return False
            # İptal kilidi kilit içinde alınır; aksi halde araya giren yeni isteği iptal ederdi.
            self._broker.invalidate()
        return self._post(self._cancel_on_worker, request_id)

    def cancel_active(self) -> bool:
        """Kimliği bilmeyen çağıran (Esc kısayolu) için o an yürüyen isteği iptal eder."""
        with self._lock:
            request_id = self._active_request
        return request_id is not None and self.cancel(request_id)

    def reset_conversation(self) -> bool:
        """Yeni sohbeti başlatır; runner'a yalnız işçi loop'u dokunur (GUI thread'i değil)."""
        with self._lock:
            if (
                not self._ready.is_set()
                or self._stopped.is_set()
                or self._shutdown
                or self._active_request is not None
                or self._cleanup_pending
            ):
                return False
        return self._post(self._reset_on_worker)

    def decide(
        self,
        request_id: str,
        turn_id: str,
        approval_id: str,
        approved: bool,
        remember_site: bool = False,
    ) -> bool:
        return self._broker.decide(request_id, turn_id, approval_id, approved, remember_site)

    def shutdown(self) -> None:
        with self._lock:
            if self._shutdown or self._stopped.is_set():
                return
            self._shutdown = True
            request_id = self._active_request
        self._events.put(State("stopping", t("Temizleniyor.")))
        self._broker.invalidate()
        self._post(self._shutdown_on_worker, request_id)

    def poll_events(self, limit: int = 64) -> list[BridgeEvent]:
        result: list[BridgeEvent] = []
        for _ in range(max(0, limit)):
            try:
                result.append(self._events.get_nowait())
            except queue.Empty:
                break
        with self._audit_lock:
            dropped, self._audit_dropped = self._audit_dropped, 0
        if dropped:
            result.append(ActivityGap(dropped))
        while len(result) < limit:
            try:
                result.append(self._audit_queue.get_nowait())
            except queue.Empty:
                break
        return result

    def _enqueue_activity(
        self,
        request_id: str | None,
        event_name: str,
        fields: dict[str, Any],
        turn_id: str | None = None,
    ) -> None:
        with self._audit_lock:
            self._audit_seq += 1
            event = Activity(
                request_id=request_id,
                turn_id=turn_id,
                seq=self._audit_seq,
                event=event_name,
                fields=fields,
            )
            try:
                self._audit_queue.put_nowait(event)
            except queue.Full:
                with suppress(queue.Empty):
                    self._audit_queue.get_nowait()
                self._audit_queue.put_nowait(event)
                self._audit_dropped += 1

    def _on_record(self, record: dict[str, Any]) -> None:
        event_name = str(record.get("event", "unknown"))
        fields = {key: value for key, value in record.items() if key not in {"event", "timestamp"}}
        serialized = json.dumps(fields, ensure_ascii=False, separators=(",", ":"))
        if len(serialized.encode("utf-8")) > 16 * 1024:
            summary: dict[str, Any] = {
                "summary": t("Denetim olayı görünüm için kısaltıldı."),
                "original_bytes": len(serialized.encode("utf-8")),
            }
            for key in ("turn_id", "tool"):
                if isinstance(fields.get(key), (str, int, float)):
                    summary[key] = fields[key]
            result = fields.get("result")
            if event_name == "tool_result" and isinstance(result, dict):
                summary["result"] = {
                    key: result[key] for key in ("status", "success", "message") if key in result
                }
            fields = summary
        with self._audit_lock:
            turn = record.get("turn_id")
            if record.get("event") == "turn_start" and turn is not None:
                # Gözetimsiz brifing turu, o sırada yürüyen kullanıcı isteğine yazılmaz.
                owner = "" if record.get("unattended") else self._broker.request_id or ""
                self._turn_requests[str(turn)] = owner
                if len(self._turn_requests) > 64:
                    self._turn_requests.pop(next(iter(self._turn_requests)))
        turn_id = str(record["turn_id"]) if record.get("turn_id") is not None else None
        if event_name == "routine_run_end" and self._proactive_scheduler is not None:
            loop = self._loop
            if loop is not None and not self._loop_stopping:
                with suppress(RuntimeError):
                    loop.call_soon_threadsafe(
                        self._notify_routine_chain,
                        str(fields.get("name", "")),
                        bool(fields.get("completed", False)),
                    )
        self._enqueue_activity(
            self._request_for_turn(record.get("turn_id")),
            event_name,
            fields,
            turn_id=turn_id,
        )

    def _request_for_turn(self, turn_id: object) -> str | None:
        with self._audit_lock:
            if turn_id is not None:
                return self._turn_requests.get(str(turn_id))
            return self._broker.request_id

    def _thread_main(self) -> None:
        loop = asyncio.new_event_loop()
        loop.set_exception_handler(_ignore_reset_on_close)
        asyncio.set_event_loop(loop)
        self._loop = loop
        try:
            factory = self._runtime_factory
            if factory is None:
                self._runtime = create_runtime(
                    self._config_path, self._approve, on_record=self._on_record
                )
            else:
                self._runtime = factory(self._config_path, self._approve, self._on_record)
            self._labels = _tool_labels(self._runtime)
            # Esc ve hassas adım onayı yalnız masaüstünde var; computer_use başka yerde reddeder.
            self._runtime.context.services["computer_host"] = ComputerHost(
                self._approve,
                lambda text: self._events.put(State("computer", text)),
                on_escape=self.cancel_active,
                on_session_start=self._on_computer_session_start,
                on_session_end=self._on_computer_session_end,
            )
            self._runtime.context.services["desktop_state"] = (
                lambda state, message: self._events.put(State(state, message))
            )
            self._runtime.runner.steering = Steering(
                self._runtime.agent,
                lambda on: self._events.put(State("steering", "on" if on else "off")),
            )
        except Exception as error:  # noqa: BLE001 - İşçi sınırında traceback/sır sızdırmadan arızayı GUI'ye taşır.
            self._events.put(
                Failed(
                    "",
                    type(error).__name__,
                    t("Runtime başlatılamadı; ayarları kontrol edin."),
                )
            )
            loop.close()
            self._stopped.set()
            self._events.put(State("stopped", t("İşçi durdu.")))
            return
        self._ready.set()
        configured = self._runtime.settings
        model = configured.models.get(configured.primary_model)
        display_model = model.model if model is not None else configured.primary_model
        self._events.put(State("ready", t("Hazır · {model}").format(model=display_model)))
        loop.call_soon(self._start_proactive)
        if self._shutdown:
            loop.call_soon(loop.stop)
        try:
            loop.run_forever()
        finally:
            # Kalan _stop_loop_when_clean çağrıları run_until_complete'i kesmesin.
            self._loop_stopping = True
            loop.run_until_complete(loop.shutdown_asyncgens())
            # Takılmış bir thread işçinin "durdu" demesini sonsuza dek engellemesin. Araç
            # thread'leri kendi zaman aşımlarıyla biter; süre aşılırsa join edilmeden geçilir.
            with suppress(TimeoutError):
                loop.run_until_complete(
                    asyncio.wait_for(loop.shutdown_default_executor(), SHUTDOWN_EXECUTOR_SECONDS)
                )
            loop.close()
            self._stopped.set()
            self._events.put(State("stopped", t("İşçi durdu.")))

    def _start_proactive(self) -> None:
        runtime = self._runtime
        if runtime is None or self._shutdown or not runtime.settings.proactive.enabled:
            return
        store = runtime.context.services.get("proactive_store")
        if not isinstance(store, ProactiveStore):
            return
        self._proactive_telegram = build_telegram_client(runtime.settings, runtime.audit)
        deliverer = Deliverer(
            runtime.settings,
            runtime.audit,
            panel=self._proactive_panel,
            routine_panel=self._proactive_routine_panel,
            telegram=self._proactive_telegram,
            profile_getter=lambda: runtime.context.settings.work_profile,
        )
        scheduler = ProactiveScheduler(runtime, store, deliverer)
        self._proactive_scheduler = scheduler
        self._proactive_stop = asyncio.Event()
        self._proactive_task = asyncio.get_running_loop().create_task(
            scheduler.serve(self._proactive_stop)
        )

    def notify_system_resume(self) -> None:
        """Sistem uykudan uyandığında (`WM_POWERBROADCAST`) zamanlayıcıya haber verir."""
        scheduler, loop = self._proactive_scheduler, self._loop
        if scheduler is not None and loop is not None and not self._loop_stopping:
            with suppress(RuntimeError):
                loop.call_soon_threadsafe(scheduler.notify_system_resume)

    async def _run_routine_chain(
        self, scheduler: ProactiveScheduler, routine_name: str, completed: bool
    ) -> None:
        try:
            await scheduler.notify_routine_completed(routine_name, completed)
        except asyncio.CancelledError:
            raise
        except (OSError, RuntimeError, ValueError, ProactiveStoreError) as error:
            if self._runtime is not None:
                with suppress(OSError):
                    self._runtime.audit.emit(
                        "proactive_chain_error",
                        routine=routine_name,
                        error_type=type(error).__name__,
                    )

    def _notify_routine_chain(self, routine_name: str, completed: bool) -> None:
        scheduler = self._proactive_scheduler
        if scheduler is not None and not self._shutdown:
            # Görev referansını sakla ki çöp toplayıcı bitmeden toplamasın.
            task = asyncio.create_task(
                self._run_routine_chain(scheduler, routine_name, completed)
            )
            self._background_tasks.add(task)
            task.add_done_callback(self._background_tasks.discard)

    def _proactive_panel(self, title: str, body: str) -> bool:
        if self._shutdown:
            return False
        self._events.put(Proactive(title, body))
        return True

    def _proactive_routine_panel(
        self, title: str, body: str, routine: str, suggest: str, summary_day: str,
        suggest_tainted: bool = False,
    ) -> bool:
        if self._shutdown:
            return False
        self._events.put(
            Proactive(title, body, routine, suggest, summary_day, suggest_tainted)
        )
        return True

    def _stop_proactive(self) -> None:
        self._proactive_scheduler = None
        if self._proactive_stop is not None:
            self._proactive_stop.set()
        task = self._proactive_task
        if task is not None and not task.done():
            # Yürüyen brifing iptal edilir; talep edilmiş oluşum sonradan belirsiz raporlanır.
            task.cancel()
        for bg_task in list(self._background_tasks):
            if not bg_task.done():
                bg_task.cancel()

    def _close_proactive_client(self) -> None:
        client, self._proactive_telegram = self._proactive_telegram, None
        if client is not None:
            client.close()

    def _start_turn(self, request_id: str, text: str, tainted: bool = False) -> None:
        if self._shutdown or self._runtime is None or self._runtime.agent.cleanup_pending:
            self._events.put(Failed(request_id, "CleanupPending", t("Önceki işlem temizleniyor.")))
            self._finish_request(request_id)
            return
        if self._broker.is_cancelled():
            self._events.put(State("cancelled", t("İstek başlamadan iptal edildi."), request_id))
            self._finish_request(request_id)
            return
        self._events.put(State("running", t("İstek çalışıyor."), request_id))
        self._active_task = asyncio.create_task(self._run_turn(request_id, text, tainted=tainted))

    async def _run_turn(self, request_id: str, text: str, *, tainted: bool = False) -> None:
        # Yazılı yolda iptal, görev bitişi sayılır; ses yolu ise iptali yukarı taşır.
        with suppress(asyncio.CancelledError):
            await self._execute_request(request_id, text, tainted=tainted)

    async def _execute_request(
        self, request_id: str, text: str, stream: ResponseStream | None = None,
        audio_wav: bytes | None = None,
        image_png: bytes | None = None,
        *,
        tainted: bool = False,
    ) -> RunResult | None:
        """Yazılı ve sesli isteğin ortak turu: aynı olaylar, aynı temizlik, aynı bitiş."""
        runtime = self._runtime
        if runtime is None:
            return None
        if self._broker.is_cancelled():
            self._events.put(State("cancelled", t("İstek başlamadan iptal edildi."), request_id))
            self._finish_request(request_id)
            return None
        result: RunResult | None = None
        try:
            kwargs: dict[str, Any] = {
                k: v for k, v in (
                    ("stream", stream), ("audio_wav", audio_wav),
                    ("image_png", image_png), ("tainted", tainted or None),
                ) if v is not None
            }
            result = await runtime.runner.run(text, **kwargs)
            with self._audit_lock:
                self._turn_requests[result.turn_id] = request_id
            self._events.put(Finished(request_id, result))
        except Exception as error:  # noqa: BLE001 - İşçi sınırı: sır/traceback sızdırmadan GUI'ye bildirilir.
            self._events.put(Failed(request_id, type(error).__name__, t("İstek tamamlanamadı.")))
        except asyncio.CancelledError as error:
            self._events.put(Failed(request_id, type(error).__name__, t("İstek tamamlanamadı.")))
            raise
        finally:
            if runtime.agent.cleanup_pending:
                with self._lock:
                    self._cleanup_pending = True
                self._events.put(
                    State("cleanup_pending", t("Önceki işlem temizleniyor."), request_id)
                )
                self._cleanup_task = asyncio.create_task(self._finish_cleanup(request_id))
            else:
                self._finish_request(request_id)
        return result

    async def _run_voice_command(
        self, text: str, *, stream: ResponseStream | None = None,
        audio_wav: bytes | None = None,
        image_png: bytes | None = None,
    ) -> RunResult:
        """Sesli komut, yazılı istekle aynı anda yürümez; meşgulse runner'a hiç gitmez."""
        with self._lock:
            if self._active_request is not None or self._cleanup_pending or self._shutdown:
                return RunResult(text=t(_BUSY_TEXT), stop_reason="busy", turn_id="")
            request_id = str(uuid4())
            self._active_request = request_id
            self._broker.begin_request(request_id)
        self._events.put(VoiceCommand(request_id, text))
        self._events.put(State("running", t("Sesli istek çalışıyor."), request_id))
        # Söz kesme bu görevi iptal eder; CancelledError temizlikten sonra yukarı çıkar.
        result = await self._execute_request(
            request_id, text, stream, audio_wav=audio_wav, image_png=image_png
        )
        if result is not None:
            return result
        if self._broker.is_cancelled():
            return RunResult(text="", stop_reason="cancelled", turn_id="")
        return RunResult(text=t("İstek tamamlanamadı."), stop_reason="error", turn_id="")

    async def _finish_cleanup(self, request_id: str) -> None:
        runtime = self._runtime
        # Kapanışta bekleme `_stop_loop_when_clean`'e devredilir: o hâlâ temizliği bekler ama
        # üst süreyle sınırlıdır; burada sınırsız döngü uygulamayı kapanmaz bırakırdı.
        while runtime is not None and runtime.agent.cleanup_pending and not self._shutdown:
            await asyncio.sleep(0.05)
        with self._lock:
            self._cleanup_pending = False
        self._finish_request(request_id)

    def _finish_request(self, request_id: str) -> None:
        with self._lock:
            if self._active_request == request_id:
                self._active_request = None
        self._active_task = None
        if self._shutdown:
            asyncio.get_running_loop().call_soon(self._stop_loop_when_clean)
        else:
            self._events.put(State("ready", t("Hazır."), request_id))

    def _cancel_on_worker(self, request_id: str) -> None:
        with self._lock:
            active_request = self._active_request
        if active_request != request_id or self._runtime is None:
            return
        self._runtime.runner.cancel_current()
        self._events.put(
            State(
                "cancelling",
                t("İptal ediliyor; başlayan sistem işlemleri geri alınmaz."),
                request_id,
            )
        )

    def _reset_on_worker(self) -> None:
        runtime = self._runtime
        if runtime is None or not runtime.runner.reset_context():
            self._events.put(State("ready", t("Aktif işlem sürerken sohbet sıfırlanamaz.")))
        else:
            self._events.put(State("context_reset", t("Yeni sohbet başladı.")))

    def _run_voice_on_loop(self, action: Callable[[VoiceController], None]) -> None:
        """Ses denetleyicisine dokunan çağrıyı işçi olay döngüsü iş parçacığında yürütür.

        `_approve` `asyncio.to_thread` üzerinden çağrılır; `VoiceController` içindeki
        `asyncio.Queue` ve `Task.cancel` çağrıları döngü dışından güvenli değildir.
        """
        if self._voice_controller is None:
            return
        loop = self._loop
        if loop is None or self._loop_stopping or loop.is_closed():
            return
        try:
            running = asyncio.get_running_loop()
        except RuntimeError:
            running = None
        if running is loop:
            controller = self._voice_controller
            if controller is not None:
                action(controller)
            return
        if not loop.is_running():
            return
        done = threading.Event()

        def _invoke() -> None:
            try:
                controller = self._voice_controller
                if controller is not None:
                    action(controller)
            finally:
                done.set()

        try:
            loop.call_soon_threadsafe(_invoke)
        except RuntimeError:
            return
        done.wait(timeout=2.0)

    def _approve(self, tool_name: str, arguments: dict[str, Any]) -> bool:
        """Onay yalnız ekrandaki penceredir; ses açıksa onay boyunca mikrofon duraklar.

        İmza `(tool_name, arguments) -> bool` kalır. Duraklatma, onay bekleyen kullanıcının
        konuşması veya hoparlör sesi sonradan komut/"evet" olarak işlenmesin diye
        biriken sesi atar; sesli bir cevap hiçbir yoldan onay üretemez.
        """
        self._run_voice_on_loop(lambda ctrl: ctrl.pause_for_approval())
        try:
            return self._broker.approve(tool_name, arguments)
        finally:
            self._run_voice_on_loop(lambda ctrl: ctrl.resume_after_approval())

    def _emit_voice_state(self, state: str) -> None:
        self._events.put(State("voice", state))

    def _on_voice_state(self, state: str) -> None:
        if state.startswith("level:"):
            self._events.put(State("voice_level", state.removeprefix("level:")))
            return
        if state.startswith("mode:"):
            self._events.put(State("voice_mode", state.removeprefix("mode:")))
            return
        if state.startswith("denoise:"):
            self._events.put(State("voice_denoise", state.removeprefix("denoise:")))
            return
        if state.startswith("live:unavailable:"):
            self._events.put(
                State("voice_live_unavailable", state.removeprefix("live:unavailable:"))
            )
            return
        if state.startswith("speaker:unavailable:"):
            self._events.put(
                State("voice_speaker_unavailable", state.removeprefix("speaker:unavailable:"))
            )
            return
        if state.startswith("live:"):
            self._events.put(State("voice_live", state.removeprefix("live:")))
            return
        if state.startswith("echo:"):
            self._events.put(State("voice_echo", state.removeprefix("echo:")))
            return
        if state.startswith("game:"):
            self._events.put(State("voice_game", state.removeprefix("game:")))
            return
        if state.startswith("direct:"):
            self._events.put(State("voice_direct", state.removeprefix("direct:")))
            return
        if state.startswith("tts:"):
            self._events.put(State("voice_tts_notice", state.removeprefix("tts:")))
            return
        if state.startswith("heard:"):
            self._events.put(State("voice_heard", state.removeprefix("heard:")))
            return
        # "off" burada iletilmez: kapanışı _run_voice sonlandırır, böylece hata iletisi
        # her zaman "off"tan önce gelir ve referanslar temizlendikten sonra görünür.
        if state != "off":
            self._emit_voice_state(state)

    def _report_voice_failure(self, error: BaseException, *, phase: str) -> None:
        stage, error_type, ui_message, audit_message = format_voice_error(error, phase=phase)
        runtime = self._runtime
        if runtime is not None:
            with suppress(OSError):
                runtime.audit.emit(
                    "voice_start_failed",
                    stage=stage,
                    error_type=error_type,
                    message=audit_message,
                    phase=phase,
                )
        self._events.put(State("voice_error", ui_message))

    async def _start_voice_on_worker(self) -> None:
        runtime = self._runtime
        if runtime is None or self._shutdown:
            with self._lock:
                self._voice_starting = False
            return
        handed_over = False
        self._emit_voice_state("preparing")
        try:
            try:
                controller = await self._voice_factory(
                    runtime, self._run_voice_command, self._on_voice_state
                )
            except (ValueError, OSError, RuntimeError, ImportError) as error:
                self._report_voice_failure(error, phase="start")
                return
            except Exception as error:  # noqa: BLE001 - Ses başlatma işçi sınırı: beklenmeyen tür de kullanıcıya hata olarak görünür, arayüz sessizce "kapalı"ya düşmez.
                logger.warning(
                    "Ses hazırlığı beklenmeyen hatayla bitti (%s).", type(error).__name__
                )
                self._report_voice_failure(error, phase="start")
                return
            # Ölçüm isteğe bağlıdır; factory imzası değişmesin diye toplayıcı sonradan bağlanır.
            collector = EventCollector() if runtime.settings.voice.telemetry_report else None
            if collector is not None:
                controller.on_event = collector
            with self._lock:
                abandoned = (
                    self._voice_stop_requested
                    or self._shutdown
                    or (self._ptt_auto_voice and not self._ptt_holding)
                )
                if not abandoned:
                    self._voice_controller = controller
                    # Model `voice_continuous` aracıyla kipi değiştirebilsin;
                    # yalnız ses çalışırken var.
                    runtime.context.services["voice_controller"] = controller
                    self._voice_task = asyncio.create_task(self._run_voice(controller, collector))
                    handed_over = True
                    if self._ptt_holding:
                        controller.ptt_press()
                else:
                    self._ptt_auto_voice = False
            if abandoned:
                # Hazırlık sürerken kapatıldı: mikrofon hiç açılmadan kaynaklar bırakılır.
                await controller.close()
        finally:
            # Beklenmeyen hata veya close() arızasında başlangıç bayrağı takılı kalmasın.
            with self._lock:
                self._voice_starting = False
                if not handed_over:
                    self._ptt_auto_voice = False
                    self._ptt_holding = False
            if not handed_over:
                self._emit_voice_state("off")

    async def _run_voice(
        self, controller: VoiceController, collector: EventCollector | None = None,
    ) -> None:
        try:
            await controller.run()
        except (OSError, RuntimeError, ValueError, ImportError) as error:
            self._report_voice_failure(error, phase="run")
        except Exception as error:  # noqa: BLE001 - Ses görevi sınırı: beklenmeyen tür de kullanıcıya hata olarak görünür, arayüz sessizce "kapalı"ya düşmez.
            logger.warning("Ses oturumu beklenmeyen hatayla bitti (%s).", type(error).__name__)
            self._report_voice_failure(error, phase="run")
        finally:
            with self._lock:
                self._voice_task = None
                self._voice_controller = None
                if self._runtime is not None:
                    self._runtime.context.services.pop("voice_controller", None)
                self._voice_stop_requested = False
                self._ptt_auto_voice = False
                self._ptt_holding = False
                self._ptt_drain_task = None
            if collector is not None:
                await self._export_voice_telemetry(controller, collector)
            self._emit_voice_state("off")

    async def _export_voice_telemetry(
        self, controller: VoiceController, collector: EventCollector,
    ) -> None:
        """Ses kapanınca içeriksiz rapor yazılır; yazılamazsa ses kapanışı bozulmaz."""
        runtime = self._runtime
        if runtime is None:
            return
        report = collector_report(collector, "masaustu")
        # Yalnız gerçek sounddevice çıkışı bu bilgiyi taşır; başka sink için null kalır.
        output = getattr(getattr(controller, "sink", None), "output_info", None)
        report["hardware"] = {"output": output}
        try:
            path = await asyncio.to_thread(
                write_report, report, runtime.settings.state_dir / "voice-telemetry"
            )
        except (OSError, ValueError) as error:
            runtime.audit.emit("voice_telemetry", written=False, error_type=type(error).__name__)
            return
        runtime.audit.emit("voice_telemetry", written=True, path=str(path))

    def set_continuous(self, enabled: bool) -> bool:
        """Çalışan ses denetleyicisinin kesintisiz kipini değiştirir (GUI thread'i)."""
        loop = self._loop
        if loop is None or not self.voice_active:
            return False
        try:
            loop.call_soon_threadsafe(self._set_continuous_on_worker, enabled)
        except RuntimeError:
            return False
        return True

    def set_steering(self, on: bool) -> bool:
        """Bilgisayar kipini açar/kapatır (GUI thread'i); kapatmak süren ekran adımını da keser."""
        runtime, loop = self._runtime, self._loop
        if runtime is None or loop is None or not self._ready.is_set() or self._shutdown:
            return False
        if on and not runtime.context.settings.computer_use.enabled:
            return False
        host = runtime.context.services.get("computer_host")
        steering = runtime.runner.steering
        running = steering is not None and steering.running
        if not on and (running or isinstance(host, ComputerHost) and host.active):
            self.cancel_active()
        try:
            asyncio.run_coroutine_threadsafe(runtime.runner.set_steering(on), loop)
        except RuntimeError:
            return False
        return True

    def _set_continuous_on_worker(self, enabled: bool) -> None:
        controller = self._voice_controller
        if controller is not None:
            controller.set_continuous(enabled)

    def reset_speaker_print(self) -> bool:
        return speaker_bridge.reset_speaker_print(self)

    def set_computer_mode(self, mode: str) -> bool:
        """Bilgisayar kullanımı kipini çalışan runtime'da değiştirir; Uygula beklemez.

        Kip yalnız araç bağlamının ayarında tutulur: sonraki her tur yeni bağlam kurar,
        dolayısıyla değişiklik config'e yazılana kadar da geçerlidir. Kabul edilen değerler
        `ComputerUseConfig.mode` ile aynıdır (accept | auto); başka değer reddedilir.
        """
        return profile_bridge.set_computer_mode(self, mode)

    def set_computer_screen(self, screen: int) -> bool:
        """Bilgisayar kullanımının ekranı (0: öndeki pencere); Uygula beklemez."""
        return profile_bridge.update_computer_use(self, {"screen": screen})

    def set_work_profile(self, profile: str) -> bool:
        """Çalışma profilini çalışan runtime'da günceller; Uygula beklemez."""
        return profile_bridge.set_work_profile(self, profile)

    def _stop_voice_on_worker(self) -> None:
        if self._ptt_drain_task is not None and not self._ptt_drain_task.done():
            self._ptt_drain_task.cancel()
        controller = self._voice_controller
        if controller is not None:
            controller.request_stop()

    def _shutdown_on_worker(self, request_id: str | None) -> None:
        self._stop_voice_on_worker()
        if self._dictation is not None:
            self._dictation.shutdown()
        if self._selection is not None:
            self._selection.shutdown()
        self._stop_proactive()
        # Çalışan kod ajanı süreçleri panelle birlikte durur; yetim kalıp commit atmasın.
        if self._runtime is not None:
            self._runtime.shutdown()
        if request_id is not None:
            self._cancel_on_worker(request_id)
        # İptal yoksayılsa da kapanış üst süresi her durumda işlemelidir.
        asyncio.get_running_loop().call_soon(self._stop_loop_when_clean)

    def _stop_loop_when_clean(self) -> None:
        if self._loop_stopping:
            return
        runtime = self._runtime
        with self._lock:
            active_request = self._active_request
            voice_busy = self._voice_starting or self._voice_task is not None
        proactive = self._proactive_task
        proactive_busy = proactive is not None and not proactive.done()
        busy = {
            "turn_cleanup": runtime is not None and runtime.agent.cleanup_pending,
            "active_request": active_request is not None,
            "voice": voice_busy,
            "dictation": self._dictation is not None and self._dictation.busy,
            "selection": self._selection is not None and self._selection.busy,
            "proactive": proactive_busy,
        }
        if runtime is not None and any(busy.values()):
            if self._shutdown_deadline is None:
                self._shutdown_deadline = monotonic() + SHUTDOWN_CLEANUP_SECONDS
            if monotonic() < self._shutdown_deadline:
                asyncio.get_running_loop().call_later(0.05, self._stop_loop_when_clean)
                return
            # Temizlik doğrulanamadan çıkılıyor: "temiz kapandı" denmez, bekleyen parçalar
            # kayda geçer. Süreç çıkınca thread'ler de biter; OS'ye gitmiş işlem geri alınmaz.
            with suppress(OSError):
                runtime.audit.emit(
                    "shutdown_cleanup_timeout",
                    seconds=SHUTDOWN_CLEANUP_SECONDS,
                    pending=sorted(name for name, value in busy.items() if value),
                )
        self._loop_stopping = True
        self._close_proactive_client()
        asyncio.get_running_loop().stop()
