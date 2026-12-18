"""Derlenmiş EMA yan süreç ses motorunu canlı duman testinden geçirir (ADR 0091)."""

from __future__ import annotations

import argparse
import contextlib
import json
import struct
import subprocess
import sys
import threading
from collections.abc import Sequence
from pathlib import Path
from typing import IO

_ROOT = Path(__file__).resolve().parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from artemis.tools.platform import child_environment  # noqa: E402

_MAX_FRAME_BYTES = 16 * 1024 * 1024


def _read_exact(stream: IO[bytes], n: int) -> bytes:
    buf = bytearray()
    while len(buf) < n:
        chunk = stream.read(n - len(buf))
        if not chunk:
            raise RuntimeError("EMA yan süreci çerçeve okunurken erken kapandı.")
        buf.extend(chunk)
    return bytes(buf)


def run_smoke_test(cmd: Sequence[str], *, timeout: float = 120.0) -> int:
    """EMA yan sürecine tek istek gönderir, >0 PCM baytı ve temiz `quit` çıkışını doğrular."""
    if not cmd:
        raise ValueError("Yan süreç komutu boş olamaz.")
    # Çocuğa tüm os.environ değil, yalnız izinli OS değişkenleri gider (G13).
    env = {**child_environment(), "HF_HUB_OFFLINE": "1"}
    if sys.platform == "win32":
        proc = subprocess.Popen(
            list(cmd),
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env=env,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
    else:
        proc = subprocess.Popen(
            list(cmd),
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env=env,
        )

    timed_out = False
    # stderr sürekli boşaltılır: okunmazsa boru dolar ve yan süreç takılır (G13).
    stderr_buf = bytearray()

    def _drain_stderr() -> None:
        assert proc.stderr is not None
        with contextlib.suppress(OSError, ValueError):
            for chunk in iter(lambda: proc.stderr.read(4096), b""):  # type: ignore[union-attr]
                if len(stderr_buf) < 1_000_000:
                    stderr_buf.extend(chunk)

    drain = threading.Thread(target=_drain_stderr, daemon=True)
    drain.start()

    def _kill_on_timeout() -> None:
        nonlocal timed_out
        timed_out = True
        with contextlib.suppress(OSError):
            proc.kill()

    timer = threading.Timer(timeout, _kill_on_timeout)
    timer.daemon = True
    timer.start()

    total_pcm = 0
    try:
        assert proc.stdin is not None
        assert proc.stdout is not None
        assert proc.stderr is not None

        req = json.dumps({"id": 1, "text": "Merhaba."}, ensure_ascii=False).encode("utf-8") + b"\n"
        proc.stdin.write(req)
        proc.stdin.flush()

        while True:
            header = _read_exact(proc.stdout, 4)
            (frame_len,) = struct.unpack("<I", header)
            if frame_len == 0:
                break
            if frame_len > _MAX_FRAME_BYTES or frame_len % 2 != 0:
                raise RuntimeError(f"Geçersiz EMA PCM çerçeve uzunluğu: {frame_len}")
            payload = _read_exact(proc.stdout, frame_len)
            total_pcm += len(payload)

        proc.stdin.write(b'{"cmd": "quit"}\n')
        proc.stdin.flush()
        proc.stdin.close()

        code = proc.wait(timeout=min(timeout, 10.0))
        drain.join(timeout=2.0)
        stderr_bytes = bytes(stderr_buf)
    # RuntimeError: bozuk PCM çerçevesi; süreç yine öldürülmeli (K12 BB5).
    except (OSError, RuntimeError, subprocess.TimeoutExpired) as exc:
        with contextlib.suppress(OSError):
            proc.kill()
        with contextlib.suppress(OSError, subprocess.TimeoutExpired):
            proc.wait(timeout=2.0)
        raise RuntimeError(f"EMA duman testi başarısız: {exc}") from exc
    finally:
        timer.cancel()

    if timed_out:
        raise RuntimeError(f"EMA duman testi {timeout:.0f} sn içinde tamamlanmadı.")

    stderr_text = stderr_bytes.decode("utf-8", errors="replace") if stderr_bytes else ""
    for line in stderr_text.splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        with contextlib.suppress(json.JSONDecodeError):
            parsed = json.loads(stripped)
            if isinstance(parsed, dict) and parsed.get("error"):
                raise RuntimeError(f"EMA yan süreci hata bildirdi: {parsed['error']}")

    if code != 0:
        raise RuntimeError(f"EMA yan süreci sıfır dışı çıkış verdi (kod={code}).")
    if total_pcm <= 0:
        raise RuntimeError("EMA duman testi hiç PCM sesi üretmedi (0 bayt).")
    return total_pcm


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="EMA yan süreç ses motoru duman testi")
    parser.add_argument("--timeout", type=float, default=120.0)
    parser.add_argument("exe", help="artemis-ema.exe yolu")
    parser.add_argument("extra_args", nargs="*")
    ns = parser.parse_args(argv)
    exe_path = Path(ns.exe)
    if not exe_path.is_file():
        print(f"EMA yürütücüsü bulunamadı: {exe_path}", file=sys.stderr)
        return 1
    try:
        total = run_smoke_test([str(exe_path), *ns.extra_args], timeout=ns.timeout)
    except (RuntimeError, OSError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 1
    print(f"EMA smoke test OK: {total} PCM bytes")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
