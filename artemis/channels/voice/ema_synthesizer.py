"""EMA Lightning yerel Türkçe ses sentezi adaptörü (süreç içi veya yan süreç, ADR 0091)."""

from __future__ import annotations

import asyncio
import collections
import importlib
import importlib.util
import json
import logging
import struct
import subprocess
import sys
import threading
from collections.abc import AsyncIterator, Sequence
from contextlib import suppress
from pathlib import Path
from typing import Any

from artemis.channels.voice import ema_addon, ema_pin
from artemis.channels.voice.core import PCMChunk
from artemis.channels.voice.ema_pin import EMA_OUTDATED_MSG as EMA_OUTDATED_MSG
from artemis.channels.voice.ema_sidecar import ERROR_FRAME_FLAG, ERROR_NAME_MAX
from artemis.config.paths import ema_sidecar_executable
from artemis.config.settings import VoiceConfig
from artemis.i18n import t
from artemis.tools.platform import child_environment

logger = logging.getLogger(__name__)

EMA_NOT_INSTALLED_MSG = (
    "EMA ses motoru kurulu değil; Ayarlar > Ses > Modeller ve ölçüm'den indir."
)
_EMA_MAX_FRAME_BYTES = 16 * 1024 * 1024
_EMA_CLOSE_TIMEOUT_SECONDS = 2.0


def is_ema_available(addon_dir: Path | None = None) -> bool:
    """Süreç içi `ema_lightning` paketi veya kurulu EMA yan süreç yürütücüsü var mı."""
    return (
        importlib.util.find_spec("ema_lightning") is not None
        or ema_sidecar_executable(addon_dir).is_file()
    )


async def _read_exactly_or_cancel(
    reader: asyncio.StreamReader,
    n: int,
    cancelled: asyncio.Event,
) -> bytes | None:
    """Akıştan tam `n` bayt okur veya `cancelled` tetiklenirse `None` döner."""
    if cancelled.is_set():
        return None
    read_task = asyncio.create_task(reader.readexactly(n))
    cancel_task = asyncio.create_task(cancelled.wait())
    try:
        await asyncio.wait(
            {read_task, cancel_task},
            return_when=asyncio.FIRST_COMPLETED,
        )
    finally:
        for task in (read_task, cancel_task):
            if not task.done():
                task.cancel()
        for task in (read_task, cancel_task):
            if task.cancelled():
                with suppress(asyncio.CancelledError):
                    await task
    if cancelled.is_set():
        if read_task.done() and not read_task.cancelled():
            with suppress(asyncio.IncompleteReadError):
                read_task.result()
        return None
    return read_task.result()


class EmaSynthesizer:
    """EMA Lightning ile yerel Türkçe PCM blokları üretir (süreç içi veya yan süreç)."""

    def __init__(
        self,
        config: VoiceConfig,
        *,
        sidecar_cmd: Sequence[str] | None = None,
        addon_dir: Path | None = None,
    ) -> None:
        self.config = config
        self._tts: Any = None
        self._inference_lock = threading.Lock()
        self._sidecar_cmd: tuple[str, ...] | None = (
            tuple(sidecar_cmd) if sidecar_cmd is not None else None
        )
        self._addon_dir = addon_dir
        self._exe_verified = False
        self._proc: asyncio.subprocess.Process | None = None
        self._stderr_task: asyncio.Task[None] | None = None
        self._stderr_tail: collections.deque[str] = collections.deque(maxlen=5)
        self._sidecar_errors: dict[int, str] = {}
        self._sidecar_lock = asyncio.Lock()
        self._req_id = 0
        self._keep_warm = False
        self._warm_task: asyncio.Task[None] | None = None
        self._verify_stop = threading.Event()

    def _load(self) -> Any:
        if self._tts is None:
            ema_module = importlib.import_module("ema_lightning")
            self._tts = ema_module.EMA()
        return self._tts

    def _resolve_sidecar_cmd(self) -> tuple[str, ...]:
        if self._sidecar_cmd is not None:
            return self._sidecar_cmd
        exe = ema_sidecar_executable(self._addon_dir)
        if exe.is_file():
            if not self._exe_verified:
                # K9-5/K10-1: kurulumdan sonra exe veya _internal ağacı değişti mi.
                # Her (yeniden) başlatmada tekrarlanır: _kill_sidecar bayrağı sıfırlar.
                # Doğrulama başarısızsa sürüm işaretçisine bakılmaksızın exe asla çalışmaz.
                stop = self._verify_stop = threading.Event()
                try:
                    ema_pin.verify_ema_executable(exe)
                    ema_pin.verify_ema_tree(exe.parent, stop=stop)
                except RuntimeError as error:
                    if not ema_addon.addon_matches_target_version(exe.parent):
                        raise RuntimeError(EMA_OUTDATED_MSG) from error
                    raise
                self._exe_verified = True
            return (str(exe),)
        raise RuntimeError(EMA_NOT_INSTALLED_MSG)

    def prepare(self) -> None:
        """Süreç içi EMA varsa yükleyip ısınır; yan süreç ilk akışta tembel başlar."""
        if self._sidecar_cmd is not None:
            return
        try:
            self._load()
        except ImportError as error:
            if ema_sidecar_executable(self._addon_dir).is_file():
                return
            raise RuntimeError(EMA_NOT_INSTALLED_MSG) from error
        with self._inference_lock:
            self._tts.say(t("Merhaba."))

    def keep_warm(self) -> None:
        """Sesli oturumda yan süreci önden yükler; söz kesilip kapanınca yeniden hazırlar.

        İlk isteğe kalınca eklentinin özet denetimi (soğukta 89 sn) ve PyTorch açılışı (2,6 sn)
        ilk yanıtı geciktiriyordu; hazırken ilk ses 0,2 sn'de geliyor (2026-12-24).
        """
        self._keep_warm = True
        self._schedule_warm()

    def _schedule_warm(self) -> None:
        if self._keep_warm and (self._warm_task is None or self._warm_task.done()):
            self._warm_task = asyncio.create_task(self._warm())

    async def _warm(self) -> None:
        try:
            async for _ in self.stream(t("Merhaba."), asyncio.Event()):
                pass
        except (OSError, RuntimeError) as error:
            # Aynı hatayı ilk gerçek istek kullanıcıya bildirir.
            logger.warning("EMA önden hazırlanamadı (%s).", type(error).__name__)

    async def stream(self, text: str, cancelled: asyncio.Event) -> AsyncIterator[PCMChunk]:
        if not text.strip():
            return
        if self._sidecar_cmd is None:
            try:
                self._load()
            except ImportError:
                pass  # paketli uygulama: yan süreç kullanılır
            else:
                async for chunk in self._stream_in_process(text, cancelled):
                    yield chunk
                return
        async for chunk in self._stream_sidecar(text, cancelled):
            yield chunk

    async def _stream_in_process(
        self, text: str, cancelled: asyncio.Event
    ) -> AsyncIterator[PCMChunk]:
        import queue

        chunks: queue.Queue[PCMChunk | None] = queue.Queue(maxsize=4)
        failure: list[BaseException] = []

        def produce() -> None:
            with self._inference_lock:
                try:
                    if cancelled.is_set():
                        return
                    numpy = importlib.import_module("numpy")
                    for chunk in self._load().stream(text, sample_rate=24000):
                        if cancelled.is_set():
                            break
                        x = numpy.clip(chunk, -1.0, 1.0)
                        pcm = (x * 32767).astype("<i2").tobytes()
                        item = PCMChunk(pcm, 24000, 1, 2)
                        while not cancelled.is_set():
                            try:
                                chunks.put(item, timeout=0.1)
                                break
                            except queue.Full:
                                continue
                except (OSError, RuntimeError, ValueError) as error:
                    failure.append(error)
                finally:
                    with suppress(queue.Full):
                        chunks.put_nowait(None)

        worker = asyncio.create_task(asyncio.to_thread(produce))
        try:
            while True:
                try:
                    item = await asyncio.to_thread(chunks.get, True, 0.1)
                except queue.Empty:
                    if worker.done() or cancelled.is_set():
                        break
                    continue
                if item is None:
                    break
                if not cancelled.is_set():
                    yield item
            await asyncio.shield(worker)
            if failure:
                raise RuntimeError("EMA sesi üretilemedi.") from failure[0]
        finally:
            if not worker.done():
                # Generator kapanınca üreticiye iptal aktar; yerel inference
                # bittiği ve thread lock bırakıldığı doğrulanana kadar bekle.
                cancelled.set()
                await asyncio.shield(worker)

    async def _drain_stderr(self, stderr: asyncio.StreamReader) -> None:
        while True:
            try:
                raw = await stderr.readline()
            except (OSError, ValueError):
                return
            if not raw:
                return
            line = raw.decode("utf-8", errors="replace").strip()
            if not line:
                continue
            try:
                parsed = json.loads(line)
            except ValueError:
                logger.debug("EMA yan süreç stderr: %s", line)
                self._stderr_tail.append(line[:200])
                continue
            if (
                isinstance(parsed, dict)
                and isinstance(parsed.get("id"), int)
                and isinstance(parsed.get("error"), str)
            ):
                self._sidecar_errors[parsed["id"]] = parsed["error"]

    async def _crash_message(self) -> str:
        """Çökme mesajı oluşturur; stderr kuyruğundan son hatayı ekler."""
        if self._stderr_task is not None and not self._stderr_task.done():
            await asyncio.wait({self._stderr_task}, timeout=0.2)
        msg = "EMA ses motoru beklenmedik biçimde kapandı."
        if self._stderr_tail:
            logger.warning("EMA yan süreç kapandı; son stderr: %s", " | ".join(self._stderr_tail))
            msg += " Son hata: " + self._stderr_tail[-1]
        return msg

    async def _ensure_sidecar(self, cmd: tuple[str, ...]) -> asyncio.subprocess.Process:
        if self._proc is not None and self._proc.returncode is None:
            return self._proc
        await self._kill_sidecar()
        self._sidecar_errors.clear()
        self._stderr_tail.clear()
        env = child_environment()
        if sys.platform == "win32":
            proc = await asyncio.create_subprocess_exec(
                *cmd,
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                env=env,
                creationflags=subprocess.CREATE_NO_WINDOW,
            )
        else:
            proc = await asyncio.create_subprocess_exec(
                *cmd,
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                env=env,
            )
        if proc.stdin is None or proc.stdout is None or proc.stderr is None:
            with suppress(ProcessLookupError):
                proc.kill()
            await proc.wait()
            raise RuntimeError("EMA ses motoru boruları açılamadı.")
        self._proc = proc
        self._stderr_task = asyncio.create_task(self._drain_stderr(proc.stderr))
        return proc

    async def _kill_sidecar(self) -> None:
        proc, self._proc = self._proc, None
        self._exe_verified = False
        stderr_task, self._stderr_task = self._stderr_task, None
        if proc is not None:
            if proc.stdin is not None:
                with suppress(BrokenPipeError, ConnectionResetError, OSError):
                    proc.stdin.close()
            if proc.returncode is None:
                with suppress(ProcessLookupError):
                    proc.kill()
                with suppress(TimeoutError, OSError):
                    await asyncio.wait_for(proc.wait(), 2.0)
        if stderr_task is not None:
            if not stderr_task.done():
                stderr_task.cancel()
            with suppress(asyncio.CancelledError, OSError):
                await stderr_task
        self._sidecar_errors.clear()

    async def _stream_sidecar(
        self,
        text: str,
        cancelled: asyncio.Event,
    ) -> AsyncIterator[PCMChunk]:
        if cancelled.is_set():
            return
        async with self._sidecar_lock:
            if cancelled.is_set():
                return
            cmd: tuple[str, ...] = ()
            if self._proc is None or self._proc.returncode is not None:
                # Yalnız yeni süreç açılırken doğrulanır. Kilidin içinde: ısınma sürerken gelen
                # istek ikinci bir özet başlatmaz. Özet event loop dışında hesaplanır.
                cmd = await asyncio.to_thread(self._resolve_sidecar_cmd)
                if cancelled.is_set():
                    return
            proc = await self._ensure_sidecar(cmd)
            assert proc.stdin is not None and proc.stdout is not None
            self._req_id += 1
            req_id = self._req_id
            self._sidecar_errors.pop(req_id, None)
            request_line = (
                json.dumps({"id": req_id, "text": text}, ensure_ascii=False) + "\n"
            ).encode("utf-8")
            completed = False
            inband_error: str | None = None
            try:
                try:
                    proc.stdin.write(request_line)
                    await proc.stdin.drain()
                except (BrokenPipeError, ConnectionResetError, OSError) as error:
                    msg = await self._crash_message()
                    await self._kill_sidecar()
                    raise RuntimeError(msg) from error

                while not cancelled.is_set():
                    try:
                        header = await _read_exactly_or_cancel(proc.stdout, 4, cancelled)
                    except asyncio.IncompleteReadError as error:
                        msg = await self._crash_message()
                        await self._kill_sidecar()
                        raise RuntimeError(msg) from error
                    if header is None:
                        await self._kill_sidecar()
                        return
                    (frame_len,) = struct.unpack("<I", header)
                    if frame_len & ERROR_FRAME_FLAG:
                        # Hata adı stdout'ta, bitiş çerçevesinden önce gelir (sıra garantili).
                        name_len = frame_len & ~ERROR_FRAME_FLAG
                        if name_len > ERROR_NAME_MAX:
                            await self._kill_sidecar()
                            raise RuntimeError("EMA ses motoru geçersiz kare üretti.")
                        try:
                            raw_name = await _read_exactly_or_cancel(
                                proc.stdout, name_len, cancelled
                            )
                        except asyncio.IncompleteReadError as error:
                            msg = await self._crash_message()
                            await self._kill_sidecar()
                            raise RuntimeError(msg) from error
                        if raw_name is None:
                            await self._kill_sidecar()
                            return
                        inband_error = raw_name.decode("ascii", "replace") or "Error"
                        continue
                    if frame_len == 0:
                        err_name = inband_error
                        if err_name is None:
                            # Eski yan süreç hatayı yalnız stderr'e yazar; okuyucuya kısa süre ver.
                            await asyncio.sleep(0.01)
                            err_name = self._sidecar_errors.pop(req_id, None)
                        self._sidecar_errors.pop(req_id, None)
                        completed = True
                        if err_name is not None:
                            raise RuntimeError(f"EMA sesi üretilemedi ({err_name}).")
                        break
                    if frame_len > _EMA_MAX_FRAME_BYTES or frame_len % 2 != 0:
                        await self._kill_sidecar()
                        raise RuntimeError("EMA ses motoru geçersiz kare üretti.")
                    try:
                        payload = await _read_exactly_or_cancel(
                            proc.stdout, frame_len, cancelled
                        )
                    except asyncio.IncompleteReadError as error:
                        msg = await self._crash_message()
                        await self._kill_sidecar()
                        raise RuntimeError(msg) from error
                    if payload is None:
                        await self._kill_sidecar()
                        return
                    yield PCMChunk(payload, 24000, 1, 2)
                if cancelled.is_set() and not completed:
                    await self._kill_sidecar()
            finally:
                if not completed and self._proc is proc:
                    # İstek bitmeden çıkıldı (iptal veya erken durdurma): yan süreç yeniden kurulur.
                    await self._kill_sidecar()
                if not completed:
                    self._schedule_warm()

    async def release(self) -> None:
        """Yan süreci bırakır ama oturum sürer: sonraki başarılı kullanımda yine hazır tutulur."""
        keep_warm = self._keep_warm
        await self.close()
        self._keep_warm = keep_warm

    async def close(self) -> None:
        self._keep_warm = False
        self._verify_stop.set()
        warm, self._warm_task = self._warm_task, None
        if warm is not None and not warm.done():
            warm.cancel()
            with suppress(asyncio.CancelledError):
                await warm
        proc = self._proc
        if proc is None:
            return
        if proc.returncode is None and proc.stdin is not None:
            with suppress(BrokenPipeError, ConnectionResetError, OSError):
                proc.stdin.write(b'{"cmd": "quit"}\n')
                await proc.stdin.drain()
                proc.stdin.close()
            with suppress(TimeoutError):
                await asyncio.wait_for(proc.wait(), _EMA_CLOSE_TIMEOUT_SECONDS)
        await self._kill_sidecar()
