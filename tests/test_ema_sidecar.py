"""EMA yan süreç ses motoru ve protokol testleri (ADR 0091)."""

from __future__ import annotations

import asyncio
import io
import json
import struct
import sys
import threading
from pathlib import Path

import numpy as np
import pytest

import artemis.channels.voice.adapters as voice_adapters
from artemis.channels.voice import ema_pin, ema_sidecar, ema_synthesizer
from artemis.channels.voice.adapters import (
    EMA_NOT_INSTALLED_MSG,
    EMA_OUTDATED_MSG,
    EmaSynthesizer,
    is_ema_available,
)
from artemis.config.paths import (
    ema_addon_dir,
    ema_addon_version_file,
    ema_sidecar_executable,
)
from artemis.config.settings import VoiceConfig

_FAKE_SIDECAR_SOURCE = """
import json
import os
import struct
import sys
import time
from pathlib import Path

log_dir = Path(sys.argv[1])
hang_on_quit = len(sys.argv) > 2 and sys.argv[2] == "--hang-quit"
(log_dir / "pids.log").open("a", encoding="utf-8").write(f"{os.getpid()}\\n")

def send_frame(payload: bytes) -> None:
    sys.stdout.buffer.write(struct.pack("<I", len(payload)))
    if payload:
        sys.stdout.buffer.write(payload)
    sys.stdout.buffer.flush()

for raw in sys.stdin.buffer:
    line = raw.decode("utf-8").strip()
    if not line:
        continue
    req = json.loads(line)
    if req.get("cmd") == "quit":
        (log_dir / "quit.log").open("a", encoding="utf-8").write(f"{os.getpid()}\\n")
        if hang_on_quit:
            time.sleep(30.0)
        raise SystemExit(0)
    req_id = req.get("id")
    text = req.get("text", "")
    if text == "FAIL":
        sys.stderr.write(json.dumps({"id": req_id, "error": "ValueError"}) + "\\n")
        sys.stderr.flush()
        send_frame(b"")
        continue
    if text == "FAIL_INBAND":
        name = b"OSError"
        sys.stdout.buffer.write(struct.pack("<I", 0x80000000 | len(name)) + name)
        send_frame(b"")
        continue
    if text == "DIE":
        send_frame(b"\\x01\\x00\\x02\\x00")
        os._exit(1)
    if text == "SLOW":
        send_frame(b"\\x10\\x00\\x20\\x00")
        for _ in range(100):
            time.sleep(0.05)
            send_frame(b"\\x30\\x00\\x40\\x00")
        send_frame(b"")
        continue
    send_frame(b"\\x01\\x00\\x02\\x00")
    send_frame(b"\\x03\\x00\\x04\\x00")
    send_frame(b"")
"""


def _write_fake_sidecar(tmp_path: Path) -> tuple[Path, Path]:
    script = tmp_path / "fake_ema_sidecar.py"
    script.write_text(_FAKE_SIDECAR_SOURCE, encoding="utf-8")
    log_dir = tmp_path / "logs"
    log_dir.mkdir(exist_ok=True)
    return script, log_dir


def test_ema_addon_paths_windows_and_linux(tmp_path: Path) -> None:
    win_dir = ema_addon_dir(
        env={"LOCALAPPDATA": str(tmp_path / "LocalApp")},
        home=tmp_path / "home",
        windows=True,
    )
    assert win_dir == tmp_path / "LocalApp" / "Artemis" / "engines" / "ema"
    assert ema_sidecar_executable(win_dir, windows=True) == win_dir / "artemis-ema.exe"
    assert ema_addon_version_file(win_dir, windows=True) == win_dir.parent / "ema.version"

    lin_dir = ema_addon_dir(
        env={"XDG_DATA_HOME": str(tmp_path / "xdg")},
        home=tmp_path / "home",
        windows=False,
    )
    assert lin_dir == tmp_path / "xdg" / "artemis" / "engines" / "ema"
    assert ema_sidecar_executable(lin_dir, windows=False) == lin_dir / "artemis-ema"
    assert ema_addon_version_file(lin_dir, windows=False) == lin_dir.parent / "ema.version"

    fallback_lin = ema_addon_dir(env={}, home=tmp_path / "home", windows=False)
    assert fallback_lin == tmp_path / "home" / ".local" / "share" / "artemis" / "engines" / "ema"


def test_ema_serve_protocol_frames_errors_and_quit() -> None:
    class FakeTTS:
        def stream(self, text: str, sample_rate: int):
            assert sample_rate == 24000
            if text == "boom":
                raise RuntimeError("sentez hatası")
            yield np.array([0.0, 0.5], dtype=np.float32)

    stdin = io.BytesIO(
        b'{"id": 1, "text": "merhaba"}\n'
        b'{"id": 2, "text": "   "}\n'
        b'{"id": 3, "text": "boom"}\n'
        b'{"cmd": "quit"}\n'
    )
    stdout = io.BytesIO()
    stderr = io.StringIO()

    code = ema_sidecar.serve(stdin, stdout, stderr, synth_factory=FakeTTS)
    assert code == 0

    raw = stdout.getvalue()
    frames: list[tuple[bool, bytes]] = []
    pos = 0
    while pos < len(raw):
        (length,) = struct.unpack("<I", raw[pos : pos + 4])
        pos += 4
        is_error = bool(length & ema_sidecar.ERROR_FRAME_FLAG)
        length &= ~ema_sidecar.ERROR_FRAME_FLAG
        frames.append((is_error, raw[pos : pos + length]))
        pos += length

    # İstek 1: PCM + bitiş; 2 (boş): bitiş; 3: hata çerçevesi (stdout'ta, sıralı) + bitiş
    assert len(frames) == 5
    assert not frames[0][0] and len(frames[0][1]) == 4
    assert frames[1] == (False, b"")
    assert frames[2] == (False, b"")
    assert frames[3] == (True, b"RuntimeError")
    assert frames[4] == (False, b"")

    err_lines = [json.loads(line) for line in stderr.getvalue().splitlines() if line.strip()]
    assert err_lines == [{"id": 3, "error": "RuntimeError"}]


def test_configure_offline_env_prefers_hf_dir(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("HF_HUB_OFFLINE", raising=False)
    monkeypatch.delenv("HF_HOME", raising=False)
    monkeypatch.setenv("HF_HUB_CACHE", str(tmp_path / "stale-cache"))
    monkeypatch.setenv("HUGGINGFACE_HUB_CACHE", str(tmp_path / "stale-hub-cache"))
    hf_dir = tmp_path / "hf"
    hf_dir.mkdir()

    selected = ema_sidecar.configure_offline_env(tmp_path)
    assert selected == hf_dir
    assert ema_sidecar.os.environ["HF_HUB_OFFLINE"] == "1"
    assert ema_sidecar.os.environ["HF_HOME"] == str(hf_dir)
    assert "HF_HUB_CACHE" not in ema_sidecar.os.environ
    assert "HUGGINGFACE_HUB_CACHE" not in ema_sidecar.os.environ


def test_configure_offline_env_falls_back_to_internal_hf_dir(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("HF_HUB_OFFLINE", raising=False)
    monkeypatch.delenv("HF_HOME", raising=False)
    internal_hf = tmp_path / "_internal" / "hf"
    internal_hf.mkdir(parents=True)

    selected = ema_sidecar.configure_offline_env(tmp_path)
    assert selected == internal_hf
    assert ema_sidecar.os.environ["HF_HUB_OFFLINE"] == "1"
    assert ema_sidecar.os.environ["HF_HOME"] == str(internal_hf)


async def test_sidecar_normal_stream_reuses_process_and_closes_cleanly(tmp_path: Path) -> None:
    script, log_dir = _write_fake_sidecar(tmp_path)
    synth = EmaSynthesizer(
        VoiceConfig(tts_backend="ema"),
        sidecar_cmd=(sys.executable, str(script), str(log_dir)),
    )
    try:
        synth.prepare()
        first = await asyncio.wait_for(_collect_chunks(synth, "Merhaba"), timeout=10.0)
        second = await asyncio.wait_for(_collect_chunks(synth, "Tekrar"), timeout=10.0)
    finally:
        await asyncio.wait_for(synth.close(), timeout=5.0)

    assert [c.pcm for c in first] == [b"\x01\x00\x02\x00", b"\x03\x00\x04\x00"]
    assert all((c.sample_rate, c.channels, c.sample_width) == (24000, 1, 2) for c in first)
    assert [c.pcm for c in second] == [b"\x01\x00\x02\x00", b"\x03\x00\x04\x00"]

    pids = (log_dir / "pids.log").read_text(encoding="utf-8").splitlines()
    quits = (log_dir / "quit.log").read_text(encoding="utf-8").splitlines()
    assert len(pids) == 1
    assert quits == pids


async def test_sidecar_error_frame_raises_and_recovers_for_next_request(tmp_path: Path) -> None:
    script, log_dir = _write_fake_sidecar(tmp_path)
    synth = EmaSynthesizer(
        VoiceConfig(tts_backend="ema"),
        sidecar_cmd=(sys.executable, str(script), str(log_dir)),
    )
    try:
        with pytest.raises(RuntimeError, match="ValueError"):
            await asyncio.wait_for(_collect_chunks(synth, "FAIL"), timeout=10.0)
        ok = await asyncio.wait_for(_collect_chunks(synth, "Sonraki"), timeout=10.0)
        assert [c.pcm for c in ok] == [b"\x01\x00\x02\x00", b"\x03\x00\x04\x00"]
    finally:
        await asyncio.wait_for(synth.close(), timeout=5.0)


async def test_sidecar_inband_error_raises_without_stderr(tmp_path: Path) -> None:
    # K9-2: hata stdout'ta sıralı geldiği için stderr okuma görevinin hızına bağlı değil.
    script, log_dir = _write_fake_sidecar(tmp_path)
    synth = EmaSynthesizer(
        VoiceConfig(tts_backend="ema"),
        sidecar_cmd=(sys.executable, str(script), str(log_dir)),
    )
    try:
        with pytest.raises(RuntimeError, match="OSError"):
            await asyncio.wait_for(_collect_chunks(synth, "FAIL_INBAND"), timeout=10.0)
        ok = await asyncio.wait_for(_collect_chunks(synth, "Sonraki"), timeout=10.0)
        assert [c.pcm for c in ok] == [b"\x01\x00\x02\x00", b"\x03\x00\x04\x00"]
    finally:
        await asyncio.wait_for(synth.close(), timeout=5.0)


async def test_sidecar_cancel_mid_stream_kills_and_restarts_lazily(tmp_path: Path) -> None:
    script, log_dir = _write_fake_sidecar(tmp_path)
    synth = EmaSynthesizer(
        VoiceConfig(tts_backend="ema"),
        sidecar_cmd=(sys.executable, str(script), str(log_dir)),
    )
    try:
        cancelled = asyncio.Event()
        received: list[bytes] = []

        async def _consume_and_cancel() -> None:
            async for chunk in synth.stream("SLOW", cancelled):
                received.append(chunk.pcm)
                cancelled.set()

        await asyncio.wait_for(_consume_and_cancel(), timeout=10.0)
        assert received == [b"\x10\x00\x20\x00"]
        assert synth._proc is None

        # İptal sonrası bir sonraki istek yeni yan süreç başlatır.
        recovered = await asyncio.wait_for(_collect_chunks(synth, "Yeni"), timeout=10.0)
        assert [c.pcm for c in recovered] == [b"\x01\x00\x02\x00", b"\x03\x00\x04\x00"]
        pids = (log_dir / "pids.log").read_text(encoding="utf-8").splitlines()
        assert len(pids) == 2
        assert pids[0] != pids[1]
    finally:
        await asyncio.wait_for(synth.close(), timeout=5.0)


async def test_kept_warm_sidecar_is_ready_before_and_after_an_interrupted_answer(
    tmp_path: Path,
) -> None:
    script, log_dir = _write_fake_sidecar(tmp_path)
    synth = EmaSynthesizer(
        VoiceConfig(tts_backend="ema"),
        sidecar_cmd=(sys.executable, str(script), str(log_dir)),
    )

    def pids() -> list[str]:
        return (log_dir / "pids.log").read_text(encoding="utf-8").splitlines()

    async def warmed() -> None:
        task = synth._warm_task
        assert task is not None
        await asyncio.wait_for(asyncio.shield(task), timeout=10.0)

    try:
        synth.keep_warm()
        await warmed()
        assert len(pids()) == 1  # hiç istek gelmeden açıldı
        await asyncio.wait_for(_collect_chunks(synth, "Merhaba"), timeout=10.0)
        assert len(pids()) == 1

        cancelled = asyncio.Event()
        async for _ in synth.stream("SLOW", cancelled):
            cancelled.set()
        await warmed()
        assert len(pids()) == 2  # söz kesildikten sonra kendiliğinden hazır
    finally:
        await asyncio.wait_for(synth.close(), timeout=5.0)
    assert synth._warm_task is None and synth._proc is None


async def test_failing_warm_up_is_tried_once_and_close_stops_it(tmp_path: Path) -> None:
    script, log_dir = _write_fake_sidecar(tmp_path)
    broken = EmaSynthesizer(
        VoiceConfig(tts_backend="ema"), sidecar_cmd=(sys.executable, "-c", "raise SystemExit(1)")
    )
    broken.keep_warm()
    task = broken._warm_task
    assert task is not None
    await asyncio.wait_for(asyncio.shield(task), timeout=10.0)  # hata dışarı sızmaz
    assert broken._warm_task is task  # kendini yeniden kurup döngüye girmez
    await broken.close()

    closing = EmaSynthesizer(
        VoiceConfig(tts_backend="ema"),
        sidecar_cmd=(sys.executable, str(script), str(log_dir)),
    )
    closing.keep_warm()
    await asyncio.wait_for(closing.close(), timeout=5.0)
    assert closing._warm_task is None and closing._proc is None


async def test_sidecar_unexpected_exit_raises_without_hanging(tmp_path: Path) -> None:
    script, log_dir = _write_fake_sidecar(tmp_path)
    synth = EmaSynthesizer(
        VoiceConfig(tts_backend="ema"),
        sidecar_cmd=(sys.executable, str(script), str(log_dir)),
    )
    try:
        with pytest.raises(RuntimeError, match="beklenmedik biçimde kapandı"):
            await asyncio.wait_for(
                _collect_all(synth, "DIE"),
                timeout=10.0,
            )
        assert synth._proc is None
    finally:
        await asyncio.wait_for(synth.close(), timeout=5.0)


async def _collect_chunks(synth: EmaSynthesizer, text: str) -> list[voice_adapters.PCMChunk]:
    return [c async for c in synth.stream(text, asyncio.Event())]


async def _collect_all(synth: EmaSynthesizer, text: str) -> list[bytes]:
    return [c.pcm async for c in synth.stream(text, asyncio.Event())]


async def test_sidecar_close_kills_unresponsive_process(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    script, log_dir = _write_fake_sidecar(tmp_path)
    monkeypatch.setattr(ema_synthesizer, "_EMA_CLOSE_TIMEOUT_SECONDS", 0.2)
    synth = EmaSynthesizer(
        VoiceConfig(tts_backend="ema"),
        sidecar_cmd=(sys.executable, str(script), str(log_dir), "--hang-quit"),
    )
    _ = await asyncio.wait_for(_collect_chunks(synth, "Merhaba"), timeout=10.0)
    proc = synth._proc
    assert proc is not None and proc.returncode is None

    await asyncio.wait_for(synth.close(), timeout=5.0)
    assert synth._proc is None
    assert proc.returncode is not None


def test_is_ema_available_and_missing_error_message(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(voice_adapters.importlib.util, "find_spec", lambda _name: None)
    assert not is_ema_available(tmp_path)

    original_import = voice_adapters.importlib.import_module

    def no_ema(name: str):
        if name == "ema_lightning":
            raise ImportError("no ema")
        return original_import(name)

    monkeypatch.setattr(voice_adapters.importlib, "import_module", no_ema)
    synth = EmaSynthesizer(VoiceConfig(tts_backend="ema"), addon_dir=tmp_path)
    with pytest.raises(RuntimeError, match="Modeller ve ölçüm"):
        synth.prepare()
    assert EMA_NOT_INSTALLED_MSG == (
        "EMA ses motoru kurulu değil; Ayarlar > Ses > Modeller ve ölçüm'den indir."
    )

    exe = ema_sidecar_executable(tmp_path)
    exe.parent.mkdir(parents=True, exist_ok=True)
    exe.write_bytes(b"stub")
    assert is_ema_available(tmp_path)
    synth.prepare()


async def test_sidecar_crash_reports_last_stderr_line(tmp_path: Path) -> None:
    # Yan süreç stderr'a hata yazıp çökse, hata mesajı RuntimeError'a dahil olmalı.
    crash_script = tmp_path / "crash_sidecar.py"
    crash_script.write_text(
        "import sys\n"
        "sys.stdin.readline()\n"
        'sys.stderr.write("Traceback boom: CUDA out of memory\\n")\n'
        "sys.stderr.flush()\n"
        "sys.exit(1)\n",
        encoding="utf-8",
    )
    synth = EmaSynthesizer(
        VoiceConfig(tts_backend="ema"),
        sidecar_cmd=(sys.executable, str(crash_script)),
    )
    try:
        with pytest.raises(RuntimeError, match="CUDA out of memory"):
            await asyncio.wait_for(
                _collect_chunks(synth, "Merhaba"),
                timeout=10.0,
            )
    finally:
        await asyncio.wait_for(synth.close(), timeout=5.0)


async def test_stream_refuses_to_start_outdated_addon(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    addon_dir = tmp_path / "engines" / "ema"
    exe = ema_sidecar_executable(addon_dir)
    exe.parent.mkdir(parents=True, exist_ok=True)
    exe.write_bytes(b"old-ema-binary")

    monkeypatch.setattr(ema_pin, "EMA_ADDON_VERSION", "0.2.9")
    monkeypatch.setattr(ema_pin, "EMA_EXE_SHA256", "a" * 64)
    real_import = ema_synthesizer.importlib.import_module
    monkeypatch.setattr(
        ema_synthesizer.importlib,
        "import_module",
        lambda name: (_ for _ in ()).throw(ImportError(name))
        if name == "ema_lightning"
        else real_import(name),
    )

    started = False

    async def fail_spawn(*_args: object, **_kwargs: object) -> object:
        nonlocal started
        started = True
        raise AssertionError("Eski sürüm EMA yürütücüsü başlatılmamalı.")

    monkeypatch.setattr(asyncio, "create_subprocess_exec", fail_spawn)

    synth = EmaSynthesizer(VoiceConfig(tts_backend="ema"), addon_dir=addon_dir)
    with pytest.raises(RuntimeError) as error:
        await _collect_chunks(synth, "Merhaba")
    assert str(error.value) == EMA_OUTDATED_MSG
    assert not started


async def test_addon_is_verified_once_per_started_process(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Açılıştan sonraki ikinci istek 13.535 dosyayı boşuna yeniden özetliyordu (2026-12-24).
    script, log_dir = _write_fake_sidecar(tmp_path)
    synth = EmaSynthesizer(VoiceConfig(tts_backend="ema"), addon_dir=tmp_path)
    checks: list[int] = []

    def no_ema() -> None:
        raise ImportError

    def resolve() -> tuple[str, ...]:
        checks.append(1)
        return (sys.executable, str(script), str(log_dir))

    monkeypatch.setattr(synth, "_load", no_ema)
    monkeypatch.setattr(synth, "_resolve_sidecar_cmd", resolve)
    try:
        synth.keep_warm()
        for text in ("Bir", "İki", "Üç"):  # ilki ısınma sürerken gelir
            await asyncio.wait_for(_collect_chunks(synth, text), timeout=10.0)
        assert len(checks) == 1

        await synth.release()
        await asyncio.wait_for(_collect_chunks(synth, "Dört"), timeout=10.0)
        assert len(checks) == 2 and synth._keep_warm
    finally:
        await asyncio.wait_for(synth.close(), timeout=5.0)


def test_verification_stops_when_the_app_closes(tmp_path: Path) -> None:
    (tmp_path / "a.txt").write_bytes(b"a")
    stop = threading.Event()
    stop.set()
    with pytest.raises(InterruptedError):
        ema_pin.tree_digest(tmp_path, stop)
