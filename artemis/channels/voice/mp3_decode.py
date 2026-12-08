"""Edge TTS MP3 çözücüleri: süreç içi PyAV ile 24 kHz tek kanallı s16le PCM üretir.

`adapters.py` dosya boyu sınırına yaklaştığı için taşındı (davranış aynıdır). ffmpeg alt süreç
yolu ve MP3 girdi sınırı `EdgeTTSynthesizer` içinde kalır.
"""

from __future__ import annotations

import importlib
import io
from collections.abc import Iterable, Iterator
from typing import Any

from artemis.channels.voice.core import PCMChunk
from artemis.i18n import t

# Bellek sınırı: hatalı ya da kötü niyetli bir yanıt PCM tamponunu şişirmesin.
_EDGE_PCM_MAX_BYTES = 24000 * 2 * 600  # 10 dakikalık 24 kHz mono s16



class Mp3SizeLimitError(RuntimeError):
    """Çözülen PCM sınırı aşıldı; çözüm hatasından (bozuk veri) ayrı bildirilir."""


def _pyav_error_types() -> tuple[type[Exception], ...]:
    """PyAV içe aktarıldığında FFmpegError tabanını güvenli biçimde döndürür."""
    try:
        av = importlib.import_module("av")
    except ImportError:
        return ()
    candidates: list[type[Exception]] = []
    for obj in (av, getattr(av, "error", None)):
        err = getattr(obj, "FFmpegError", None)
        if isinstance(err, type) and issubclass(err, Exception) and err not in candidates:
            candidates.append(err)
    return tuple(candidates)


def _decode_mp3_with_pyav(mp3_bytes: bytes) -> bytes:
    """Edge MP3 baytlarını ffmpeg olmadan PyAV ile 24 kHz tek kanallı s16le PCM'e çözer."""
    try:
        av = importlib.import_module("av")
    except ImportError as error:
        raise RuntimeError(t("Edge sesi için ffmpeg ya da PyAV gerekli.")) from error
    if not mp3_bytes:
        return b""
    pyav_errors = _pyav_error_types() + (OSError, ValueError)
    pcm = bytearray()
    too_big = False
    try:
        with av.open(io.BytesIO(mp3_bytes), format="mp3") as container:
            resampler = av.AudioResampler(format="s16", layout="mono", rate=24000)
            for frame in container.decode(audio=0):
                for resampled in resampler.resample(frame):
                    pcm.extend(bytes(resampled.planes[0])[: resampled.samples * 2])
                if len(pcm) > _EDGE_PCM_MAX_BYTES:
                    too_big = True
                    break
            else:
                for resampled in resampler.resample(None):
                    pcm.extend(bytes(resampled.planes[0])[: resampled.samples * 2])
    except pyav_errors as error:
        raise RuntimeError(t("PyAV MP3 çözümleyemedi.")) from error
    if too_big or len(pcm) > _EDGE_PCM_MAX_BYTES:
        raise Mp3SizeLimitError(t("Edge sesi beklenenden büyük; durduruldu."))
    return bytes(pcm)


def _drain_pcm(pending: bytearray, *, final: bool) -> Iterator[PCMChunk]:
    """Biriken PCM'den 4096 B bloklar keser; yarım örnek (tek bayt) asla gönderilmez."""
    while len(pending) >= 4096 or (final and len(pending) >= 2):
        size = 4096 if len(pending) >= 4096 else len(pending) - (len(pending) & 1)
        chunk = bytes(pending[:size])
        del pending[:size]
        yield PCMChunk(chunk, 24000, 1, 2)
    if final:
        pending.clear()


class _PyAVMp3Stream:
    """Edge MP3 paketlerini geldikçe çözer (K9-8): ilk ses tüm yanıtı beklemez."""

    def __init__(self) -> None:
        try:
            av = importlib.import_module("av")
        except ImportError as error:
            raise RuntimeError(t("Edge sesi için ffmpeg ya da PyAV gerekli.")) from error
        self._errors = _pyav_error_types() + (OSError, ValueError)
        self._invalid = getattr(getattr(av, "error", None), "InvalidDataError", ValueError)
        self._codec = av.CodecContext.create("mp3", "r")
        self._resampler = av.AudioResampler(format="s16", layout="mono", rate=24000)
        self.total = 0

    def _frames_to_pcm(self, frames: Iterable[Any]) -> bytes:
        pcm = bytearray()
        for frame in frames:
            for resampled in self._resampler.resample(frame):
                pcm.extend(bytes(resampled.planes[0])[: resampled.samples * 2])
        self.total += len(pcm)
        if self.total > _EDGE_PCM_MAX_BYTES:
            raise Mp3SizeLimitError(t("Edge sesi beklenenden büyük; durduruldu."))
        return bytes(pcm)

    def feed(self, data: bytes | None) -> bytes:
        """MP3 baytı ekler; ``None`` akışı bitirip kalan örnekleri döndürür."""
        try:
            frames: list[Any] = []
            for packet in self._codec.parse(data if data is not None else b""):
                try:
                    frames.extend(self._codec.decode(packet))
                except self._invalid:
                    # ID3/Xing başlığı ya da bozuk çerçeve: ffmpeg gibi atla; hiç ses
                    # çıkmazsa akış sonunda boş ses hatası verilir.
                    continue
            if data is None:
                frames.extend(self._codec.decode(None))
                frames.append(None)  # yeniden örnekleyiciyi boşalt
            return self._frames_to_pcm(frames)
        except self._errors as error:
            raise RuntimeError(t("PyAV MP3 çözümleyemedi.")) from error
