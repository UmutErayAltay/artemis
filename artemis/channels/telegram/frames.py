"""Bilgisayar kullanımı ekran karelerinin Telegram'a bloklamadan gönderimi (ADR 0053).

Kareler yalnız RAM'dedir, ardışık özdeş kareler gönderilmez, yavaş veya hatalı yükleme olay
döngüsünü ve bilgisayar oturumunu bekletmez, iptal gelince kalan kareler atılır.
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import threading
import time
from collections.abc import Callable
from typing import Any

MAX_FRAMES = 4  # tek adımda en çok bu kadar monitör karesi gönderilir
DEFAULT_DRAIN_SECONDS = 2.0


class FrameSender:
    """Tur içi arka plan kare göndericisi: sıralı, bloklamasız, özdeş kare süzen kuyruk."""

    def __init__(
        self,
        *,
        can_send: Callable[[], bool],
        upload: Callable[[bytes], None],
        stop_flag: threading.Event,
        drain_seconds: float = DEFAULT_DRAIN_SECONDS,
    ) -> None:
        self._can_send = can_send
        self._upload = upload
        self._stop_flag = stop_flag
        self.drain_seconds = drain_seconds
        self._last_digest: tuple[bytes, ...] | None = None
        self._queue: asyncio.Queue[tuple[bytes, ...] | None] | None = None
        self._worker: asyncio.Task[None] | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._cancelled = threading.Event()
        self._cancel_async: asyncio.Event | None = None
        self._uploading = False
        self._notices: list[asyncio.Task[Any]] = []
        self._detached: set[asyncio.Task[Any]] = set()

    @property
    def uploading(self) -> bool:
        return self._uploading

    @property
    def cancelled(self) -> bool:
        return self._cancelled.is_set() or self._stop_flag.is_set()

    def reset_turn(self, *, enabled: bool) -> None:
        """Yeni tur başında durumu sıfırlar; `enabled` ise arka plan göndericiyi başlatır."""
        self._loop = asyncio.get_running_loop()
        self._last_digest = None
        self._cancelled.clear()
        self._cancel_async = asyncio.Event()
        self._uploading = False
        self._notices = []
        if enabled:
            queue: asyncio.Queue[tuple[bytes, ...] | None] = asyncio.Queue()
            self._queue = queue
            self._worker = asyncio.create_task(self._run_worker(queue))
        else:
            self._queue = None
            self._worker = None

    def cancel(self) -> None:
        """Her iş parçacığından çağrılabilir: bekleyen kareleri ve beklemeyi hemen keser."""
        self._cancelled.set()
        loop, event = self._loop, self._cancel_async
        if loop is not None and event is not None:
            with contextlib.suppress(RuntimeError):
                loop.call_soon_threadsafe(event.set)

    def schedule_notice(self, send: Callable[[], None]) -> None:
        """Oturum başlangıç bilgisini bloklamadan, ilk kareden önce gidecek biçimde başlatır."""
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            send()
            return
        task = loop.create_task(asyncio.to_thread(send))
        self._notices.append(task)
        self._detached.add(task)
        task.add_done_callback(self._detached.discard)

    def enqueue(self, pngs: tuple[bytes, ...]) -> None:
        """Taze kareyi doğrular, ardışık tekrarı eler ve bloklamadan kuyruğa koyar."""
        if not pngs or self.cancelled or not self._can_send():
            return
        capped = pngs[:MAX_FRAMES]
        digest = tuple(hashlib.sha256(frame).digest() for frame in capped)
        if digest == self._last_digest:
            return
        self._last_digest = digest
        queue = self._queue
        if queue is not None:
            self._uploading = True
            queue.put_nowait(capped)
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        task = loop.create_task(self._send(capped))
        self._detached.add(task)
        task.add_done_callback(self._detached.discard)

    async def _run_worker(self, queue: asyncio.Queue[tuple[bytes, ...] | None]) -> None:
        while True:
            frames = await queue.get()
            if frames is None:
                self._uploading = False
                return
            self._uploading = True
            try:
                if self.cancelled:
                    continue
                pending = [task for task in self._notices if not task.done()]
                if pending:
                    await asyncio.wait(pending, timeout=self.drain_seconds)
                await self._send(frames)
            finally:
                self._uploading = not queue.empty()

    async def _send(self, frames: tuple[bytes, ...]) -> None:
        """Monitör karelerini tek tek yollar; kapı ve iptal her karede yeniden sınanır.

        İş parçacığı durdurulamaz: ona yalnız tek kare verilir ki tur kesilince kalan kareler
        arkada (ya da sonraki turda) gitmesin."""
        for frame in frames:
            if self.cancelled or not self._can_send():
                return
            await asyncio.to_thread(self._upload, frame)

    async def finish_turn(self, *, drain: bool) -> None:
        """Tur biterken kuyruğu kapatır; normal bitişte sınırlı bekler, iptalde hemen keser."""
        queue, worker = self._queue, self._worker
        self._queue = None
        self._worker = None
        if queue is not None:
            queue.put_nowait(None)
        try:
            if not drain or self.cancelled:
                if worker is not None and not worker.done():
                    worker.cancel()
                    with contextlib.suppress(asyncio.CancelledError):
                        await worker
                return
            await self._drain(worker)
        finally:
            self._last_digest = None
            self._uploading = False
            self._cancel_async = None
            self._notices = []

    async def _drain(self, worker: asyncio.Task[None] | None) -> None:
        pending: set[asyncio.Task[Any]] = {task for task in self._notices if not task.done()}
        if worker is not None and not worker.done():
            pending.add(worker)
        if not pending:
            return
        cancel_event = self._cancel_async
        cancel_task = (
            asyncio.create_task(cancel_event.wait()) if cancel_event is not None else None
        )
        try:
            deadline = time.monotonic() + self.drain_seconds
            while pending:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    break
                wait_set: set[asyncio.Task[Any]] = set(pending)
                if cancel_task is not None:
                    wait_set.add(cancel_task)
                done, _ = await asyncio.wait(
                    wait_set, timeout=remaining, return_when=asyncio.FIRST_COMPLETED
                )
                if cancel_task is not None and cancel_task in done:
                    break
                pending -= done
                if not done:
                    break
        finally:
            if cancel_task is not None:
                cancel_task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await cancel_task
            if worker is not None and worker in pending:
                worker.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await worker
