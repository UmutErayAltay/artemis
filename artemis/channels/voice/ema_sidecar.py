"""EMA Lightning Türkçe ses motoru yan süreç sunucusu (ADR 0091).

Ana PyInstaller paketine PyTorch gömmeden isteğe bağlı EMA ses sentezi sağlar.
İletişim protokolü:
- `stdin`: UTF-8 JSON satırları (`{"id": n, "text": "..."}` veya `{"cmd": "quit"}`).
- `stdout`: Yalnız ikili çerçeveler (4 bayt little-endian uint32 uzunluk + PCM s16le mono 24 kHz);
  0 uzunluklu çerçeve isteği sonlandırır. Kitaplık yazıları `stderr`'e yönlendirilir.
- Hata: `stdout`'a üst biti (`ERROR_FRAME_FLAG`) açık uzunluklu ve hata türü adını taşıyan çerçeve,
  ardından 0 uzunluklu bitiş çerçevesi. Eski istemciler için `stderr`'e de
  `{"id": n, "error": "<TypeName>"}` JSON satırı yazılır.
"""

from __future__ import annotations

import importlib
import io
import json
import logging
import os
import struct
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any, BinaryIO, TextIO

EMA_SAMPLE_RATE = 24000
EMA_CHANNELS = 1
EMA_SAMPLE_WIDTH = 2
EMA_REPO = "canberkkkkkk/ema-lightning"
ERROR_FRAME_FLAG = 0x80000000
ERROR_NAME_MAX = 64

logger = logging.getLogger(__name__)


def resolve_addon_dir() -> Path:
    """Çalışan yan sürecin eklenti klasörünü (dondurulmuş exe veya ortam değişkeni) çözer."""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    env_dir = os.environ.get("ARTEMIS_EMA_ADDON_DIR", "").strip()
    if env_dir:
        return Path(env_dir)
    return Path(__file__).resolve().parent


def configure_offline_env(addon_dir: Path) -> Path | None:
    """Ağsız çalışma için yerel model/HF önbellek yolunu ortam değişkenlerine ayarlar.

    ``ema_lightning==1.1.2`` ağırlıkları ``hf_hub_download`` ile açtığı için derleme
    sırasında ``<addon>/hf`` önbellek klasörü hazırlanır ve burada ``HF_HOME`` +
    ``HF_HUB_OFFLINE=1`` etkinleştirilir. ``huggingface_hub`` içe aktarılmadan önce
    çağrılmalıdır.
    """
    for hf_dir in (addon_dir / "hf", addon_dir / "_internal" / "hf"):
        if hf_dir.is_dir():
            os.environ["HF_HUB_OFFLINE"] = "1"
            os.environ["HF_HOME"] = str(hf_dir)
            os.environ["HF_HUB_DISABLE_SYMLINKS_WARNING"] = "1"
            os.environ.pop("HF_HUB_CACHE", None)
            os.environ.pop("HUGGINGFACE_HUB_CACHE", None)
            return hf_dir
    model_dir = addon_dir / "model"
    if model_dir.is_dir() and (model_dir / "ema.pt").is_file():
        os.environ["HF_HUB_OFFLINE"] = "1"
        os.environ["HF_HUB_DISABLE_SYMLINKS_WARNING"] = "1"
        return model_dir
    return None


def write_frame(out: BinaryIO, payload: bytes) -> None:
    """Tek bir uzunluk önekli ikili çerçeve yazar ve hemen boşaltır."""
    out.write(struct.pack("<I", len(payload)))
    if payload:
        out.write(payload)
    out.flush()


def write_error(err: TextIO, req_id: object, error: BaseException) -> None:
    """Hata türünü JSON satırı olarak `stderr`'e yazar ve hemen boşaltır."""
    line = json.dumps(
        {"id": req_id, "error": type(error).__name__},
        ensure_ascii=False,
    )
    err.write(line + "\n")
    err.flush()


def fail_request(
    stdout: BinaryIO, stderr: TextIO, req_id: object, error: BaseException
) -> None:
    """Hatayı stderr'e ve sıralı olarak stdout'a (hata + bitiş çerçevesi) bildirir."""
    write_error(stderr, req_id, error)
    name = type(error).__name__.encode("ascii", "replace")[:ERROR_NAME_MAX]
    stdout.write(struct.pack("<I", ERROR_FRAME_FLAG | len(name)))
    stdout.write(name)
    write_frame(stdout, b"")


def _chunk_to_pcm16(chunk: Any) -> bytes:
    """EMA float32 parçasını (veya ham baytları) 16-bit signed little-endian PCM'e çevirir."""
    if isinstance(chunk, bytes | bytearray):
        return bytes(chunk)
    numpy = importlib.import_module("numpy")
    clipped = numpy.clip(chunk, -1.0, 1.0)
    return bytes((clipped * 32767).astype("<i2").tobytes())


def _default_synth_factory() -> Any:
    """CPU üzerinde `ema_lightning.EMA` örneği kurar."""
    ema_module = importlib.import_module("ema_lightning")
    return ema_module.EMA(device="cpu")


def serve(
    stdin: BinaryIO,
    stdout: BinaryIO,
    stderr: TextIO,
    *,
    synth_factory: Callable[[], Any] | None = None,
) -> int:
    """Stdio üzerinden JSON istek satırlarını okuyup PCM çerçeveleri üretir."""
    factory = synth_factory or _default_synth_factory
    tts: Any = None

    for raw_line in stdin:
        try:
            text_line = raw_line.decode("utf-8").strip()
        except UnicodeDecodeError as error:
            fail_request(stdout, stderr, None, error)
            continue
        if not text_line:
            continue
        try:
            payload = json.loads(text_line)
        except json.JSONDecodeError as error:
            fail_request(stdout, stderr, None, error)
            continue
        if not isinstance(payload, dict):
            fail_request(stdout, stderr, None, ValueError("İstek JSON nesnesi olmalı."))
            continue
        if payload.get("cmd") == "quit":
            return 0

        req_id = payload.get("id")
        text = payload.get("text")
        if not isinstance(text, str):
            fail_request(stdout, stderr, req_id, ValueError("text alanı metin olmalı."))
            continue
        if not text.strip():
            write_frame(stdout, b"")
            continue

        try:
            if tts is None:
                tts = factory()
            for chunk in tts.stream(text, sample_rate=EMA_SAMPLE_RATE):
                pcm = _chunk_to_pcm16(chunk)
                if pcm:
                    write_frame(stdout, pcm)
        except (OSError, RuntimeError, ValueError, TypeError, ImportError) as error:
            logger.warning("EMA sentezi başarısız (%s).", type(error).__name__)
            fail_request(stdout, stderr, req_id, error)
            continue
        write_frame(stdout, b"")
    return 0


def _run_main(raw_in: BinaryIO, raw_out: BinaryIO, err_stream: TextIO) -> int:
    if isinstance(err_stream, io.TextIOWrapper):
        err_stream.reconfigure(errors="replace")
    # Kitaplık print/uyarı çıktıları ikili PCM çerçevelerini bozmasın diye stdout -> stderr.
    sys.stdout = err_stream
    logging.basicConfig(stream=err_stream, level=logging.WARNING, force=True)
    configure_offline_env(resolve_addon_dir())
    return serve(raw_in, raw_out, err_stream)


def main() -> int:
    """Yan süreç giriş noktası: stdout'u ikili ayırır, uyarıları stderr'e yönlendirir."""
    raw_in = getattr(sys.stdin, "buffer", None)
    raw_out = getattr(sys.stdout, "buffer", None)
    if raw_in is None or raw_out is None:
        return 1
    if sys.stderr is None:
        with open(os.devnull, "w", encoding="utf-8") as err_stream:
            return _run_main(raw_in, raw_out, err_stream)
    return _run_main(raw_in, raw_out, sys.stderr)


if __name__ == "__main__":
    raise SystemExit(main())
