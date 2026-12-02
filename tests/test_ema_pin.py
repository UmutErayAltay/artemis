"""K9-5: EMA özeti uygulamaya gömülüdür; indirme, kurulum sonrası ve başlatmada kullanılır."""

from __future__ import annotations

import hashlib
import io
import sys
import zipfile
from pathlib import Path

import pytest
import yaml

from artemis.channels.voice import ema_addon, ema_pin
from artemis.channels.voice.ema_synthesizer import EmaSynthesizer
from artemis.channels.voice.model_health import EMA_ENTRY_ID, verify_voice_model
from artemis.config.settings import VoiceConfig

EXE = "artemis-ema.exe" if sys.platform == "win32" else "artemis-ema"
EXE_BYTES = b"fake-ema-binary"


def _zip(entries: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for name, data in entries.items():
            zf.writestr(name, data)
    return buf.getvalue()


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


@pytest.fixture
def pinned(monkeypatch: pytest.MonkeyPatch) -> bytes:
    zip_bytes = _zip({EXE: EXE_BYTES})
    monkeypatch.setattr(ema_addon, "running_version", lambda: "0.2.7")
    monkeypatch.setattr(ema_pin, "EMA_ZIP_SHA256", _sha(zip_bytes))
    monkeypatch.setattr(ema_pin, "EMA_EXE_SHA256", _sha(EXE_BYTES))
    return zip_bytes


def _fetcher(zip_bytes: bytes):  # type: ignore[no-untyped-def]
    asset, zip_url, manifest_url = ema_addon.ema_release_urls("0.2.7")

    def fetch(url: str) -> bytes:
        if url == manifest_url:
            # Saldırgan release'i değiştirdiyse manifest de onunla uyumludur.
            return f"{_sha(zip_bytes)}  {asset}\n".encode()
        if url == zip_url:
            return zip_bytes
        raise AssertionError(url)

    return fetch


def test_pinned_install_ignores_release_manifest(tmp_path: Path, pinned: bytes) -> None:
    tampered = _zip({EXE: b"evil"})
    with pytest.raises(ValueError, match="SHA-256"):
        ema_addon.install_ema_addon(tmp_path / "ema", url_fetcher=_fetcher(tampered))
    assert not (tmp_path / "ema").exists()

    exe = ema_addon.install_ema_addon(tmp_path / "ema", url_fetcher=_fetcher(pinned))
    assert exe.read_bytes() == EXE_BYTES


def test_pin_applies_only_to_running_version(
    tmp_path: Path, pinned: bytes, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(ema_addon, "running_version", lambda: "0.2.8")
    other = _zip({EXE: EXE_BYTES, "extra.txt": b"x"})
    # Farklı sürüm istenirse gömülü özet değil manifest geçerlidir.
    ema_addon.install_ema_addon(tmp_path / "ema", version="0.2.7", url_fetcher=_fetcher(other))


def test_install_rejects_exe_not_matching_pin(
    tmp_path: Path, pinned: bytes, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(ema_pin, "EMA_EXE_SHA256", "0" * 64)
    with pytest.raises(ValueError, match="doğrulanamadı"):
        ema_addon.install_ema_addon(tmp_path / "ema", url_fetcher=_fetcher(pinned))
    assert not (tmp_path / "ema").exists()


def test_tampered_exe_blocks_start_and_health(tmp_path: Path, pinned: bytes) -> None:
    addon = tmp_path / "ema"
    ema_addon.install_ema_addon(addon, url_fetcher=_fetcher(pinned))
    synth = EmaSynthesizer(VoiceConfig(tts_backend="ema"), addon_dir=addon)
    assert synth._resolve_sidecar_cmd() == (str(addon / EXE),)

    (addon / EXE).write_bytes(b"swapped-after-install")
    fresh = EmaSynthesizer(VoiceConfig(tts_backend="ema"), addon_dir=addon)
    with pytest.raises(RuntimeError, match="doğrulanamadı"):
        fresh._resolve_sidecar_cmd()

    cfg = tmp_path / "config.yaml"
    cfg.write_text(yaml.safe_dump({}), encoding="utf-8")
    entry = verify_voice_model(
        EMA_ENTRY_ID,
        cfg,
        whisper_installed=lambda _n: None,
        piper_models_dir=tmp_path / "models",
        silero_dir=tmp_path / "silero",
        dfn3_dir=tmp_path / "dfn3",
        ema_dir=addon,
        hf_cache_roots=(),
    )
    assert entry.integrity == "sha256_mismatch"
    assert entry.status == "corrupt"


def test_unpinned_source_run_skips_exe_check(tmp_path: Path) -> None:
    exe = tmp_path / EXE
    exe.write_bytes(b"anything")
    ema_pin.verify_ema_executable(exe)  # kaynaktan çalışma: özet yok, kontrol yok
