"""#112 T2 (BB4/BB5) ve #113 K2: kabul betiği süreç temizliği PID geri dönüşümünde ilgisiz
süreci öldürmez."""

from __future__ import annotations

import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import pytest

from scripts.kabul_masaustu_checks import processes


class FakeProc:
    """Kendi çocuk sürecimizi taklit eden Popen: terminate/kill sayılır, ağ yok."""

    def __init__(self, pid: int = 1001) -> None:
        self.pid = pid
        self.stdout = None
        self.stderr = None
        self.killed = False

    def poll(self) -> int | None:
        return 0

    def terminate(self) -> None: ...

    def wait(self, timeout: float | None = None) -> int:
        return 0

    def kill(self) -> None:
        self.killed = True


@pytest.fixture
def killed(monkeypatch: pytest.MonkeyPatch) -> list[int]:
    out: list[int] = []
    monkeypatch.setattr(processes, "_terminate_pid", out.append)
    return out


def _tree(monkeypatch: pytest.MonkeyPatch, *snapshots: dict[int, str]) -> None:
    calls = iter(snapshots)
    monkeypatch.setattr(processes, "_collect_tree_exes", lambda roots: next(calls))


def test_recycled_pid_with_other_exe_is_not_killed(
    monkeypatch: pytest.MonkeyPatch, killed: list[int]
) -> None:
    # Çocuk 2002 başta artemis.exe idi; temizlik sırasında PID başka programa geçti.
    _tree(
        monkeypatch,
        {1001: "python.exe", 2002: "artemis.exe"},
        {1001: "python.exe", 2002: "notepad.exe", 3003: "yeni.exe"},
    )
    processes._cleanup_proc(FakeProc())  # type: ignore[arg-type]
    assert 2002 not in killed
    assert set(killed) == {1001, 3003}


def test_fallback_path_after_oserror_also_checks_exe(
    monkeypatch: pytest.MonkeyPatch, killed: list[int]
) -> None:
    calls = {"n": 0}

    def collect(roots: Any) -> dict[int, str]:
        calls["n"] += 1
        if calls["n"] == 1:
            return {1001: "python.exe", 2002: "artemis.exe"}
        if calls["n"] == 2:
            raise OSError("ağaç okunamadı")
        return {1001: "python.exe", 2002: "notepad.exe"}

    monkeypatch.setattr(processes, "_collect_tree_exes", collect)
    proc = FakeProc()
    processes._cleanup_proc(proc)  # type: ignore[arg-type]
    assert 2002 not in killed and killed == [1001]


def test_fallback_without_baseline_kills_nothing_but_own_popen(
    monkeypatch: pytest.MonkeyPatch, killed: list[int]
) -> None:
    def broken(roots: Any) -> dict[int, str]:
        raise subprocess.SubprocessError("liste yok")

    monkeypatch.setattr(processes, "_collect_tree_exes", broken)
    proc = FakeProc()
    processes._cleanup_proc(proc)  # type: ignore[arg-type]
    assert killed == [] and proc.killed


def test_format_proc_exit_survives_communicate_timeout() -> None:
    """BB3: konak çıktı ama torun boruyu tutuyorsa TimeoutExpired mesaja dönüşür."""

    class Stuck:
        returncode = 3

        def communicate(self, timeout: float | None = None) -> tuple[str, str]:
            raise subprocess.TimeoutExpired("konak", timeout or 0)

    text = processes._format_proc_exit(Stuck())  # type: ignore[arg-type]
    assert "kod=3" in text and "okunamadı" in text


def test_smoke_test_kills_sidecar_on_corrupt_pcm_frame(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """BB5: bozuk (tek bayt uzunluklu) PCM çerçevesinde RuntimeError atılır ve süreç öldürülür."""
    from scripts import smoke_test_ema_sidecar as smoke

    script = tmp_path / "bozuk.py"
    script.write_text(
        "import struct, sys, time\n"
        "sys.stdin.buffer.readline()\n"
        "sys.stdout.buffer.write(struct.pack('<I', 3) + b'abc')\n"
        "sys.stdout.buffer.flush()\n"
        "time.sleep(60)\n",
        encoding="utf-8",
    )
    spawned: list[subprocess.Popen[bytes]] = []
    real_popen = subprocess.Popen

    def recording_popen(*args: Any, **kwargs: Any) -> subprocess.Popen[bytes]:
        proc = real_popen(*args, **kwargs)
        spawned.append(proc)
        return proc

    monkeypatch.setattr(smoke.subprocess, "Popen", recording_popen)
    started = time.monotonic()
    with pytest.raises(RuntimeError, match="Geçersiz"):
        smoke.run_smoke_test([sys.executable, str(script)], timeout=30.0)
    assert time.monotonic() - started < 20 and spawned[0].poll() is not None


def test_denoise_rtf_reports_empty_wav_instead_of_crashing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """BB2: boş WAV'da sıfıra bölme yerine hata kodu 1 ve açıklama döner."""
    import wave

    from bench import denoise_rtf

    class FakeDenoiser:
        delay_samples = 0

        def __init__(self, *_a: object, **_k: object) -> None: ...

        def process_frame(self, frame: bytes) -> bytes:
            return frame

        def reset(self) -> None: ...

    monkeypatch.setattr(denoise_rtf, "DeepFilterNetDenoiser", FakeDenoiser)
    wav = tmp_path / "bos.wav"
    with wave.open(str(wav), "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(16000)
    assert denoise_rtf.main(["--wav", str(wav)]) == 1
    assert "kare yok" in capsys.readouterr().out
