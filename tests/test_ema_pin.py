"""K9-5: EMA özeti uygulamaya gömülüdür; indirme, kurulum sonrası ve başlatmada kullanılır."""

from __future__ import annotations

import asyncio
import hashlib
import io
import sys
import zipfile
from pathlib import Path

import pytest
import yaml

from artemis.channels.voice import ema_addon, ema_pin
from artemis.channels.voice.ema_synthesizer import EmaSynthesizer
from artemis.channels.voice.model_health import (
    EMA_ENTRY_ID,
    inventory_voice_models,
    verify_voice_model,
)
from artemis.config.paths import ema_addon_version_file
from artemis.config.settings import VoiceConfig

EXE = "artemis-ema.exe" if sys.platform == "win32" else "artemis-ema"
EXE_BYTES = b"fake-ema-binary"


_FILES = {EXE: EXE_BYTES, "_internal/a.dll": b"dll", "_internal/m/model.bin": b"model"}


def _write_tree(root: Path, files: dict[str, bytes]) -> None:
    for name, data in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)


def _digest_of(files: dict[str, bytes]) -> str:
    import tempfile

    with tempfile.TemporaryDirectory() as tmp:
        _write_tree(Path(tmp), files)
        return ema_pin.tree_digest(Path(tmp))


_TREE_DIGEST = _digest_of(_FILES)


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
    zip_bytes = _zip(_FILES)
    monkeypatch.setattr(ema_pin, "EMA_ADDON_VERSION", "0.2.7")
    monkeypatch.setattr(ema_pin, "EMA_RELEASE_TAG", "v0.2.7")
    monkeypatch.setattr(ema_pin, "EMA_ZIP_SHA256", _sha(zip_bytes))
    monkeypatch.setattr(ema_pin, "EMA_EXE_SHA256", _sha(EXE_BYTES))
    monkeypatch.setattr(ema_pin, "EMA_TREE_SHA256", _TREE_DIGEST)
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
    tampered = _zip({**_FILES, EXE: b"evil"})
    with pytest.raises(ValueError, match="SHA-256"):
        ema_addon.install_ema_addon(tmp_path / "ema", url_fetcher=_fetcher(tampered))
    assert not (tmp_path / "ema").exists()

    exe = ema_addon.install_ema_addon(tmp_path / "ema", url_fetcher=_fetcher(pinned))
    assert exe.read_bytes() == EXE_BYTES


def test_pin_applies_only_to_target_addon_version(
    tmp_path: Path, pinned: bytes, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(ema_pin, "EMA_ADDON_VERSION", "0.2.8")
    monkeypatch.setattr(ema_pin, "EMA_RELEASE_TAG", "v0.2.8")
    monkeypatch.setattr(ema_pin, "EMA_TREE_SHA256", None)
    other = _zip({**_FILES, "extra.txt": b"x"})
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


def test_tree_verify_unpinned_is_noop(tmp_path: Path) -> None:
    _write_tree(tmp_path, _FILES)
    (tmp_path / "extra.txt").write_bytes(b"x")
    ema_pin.verify_ema_tree(tmp_path)  # özet yok: kontrol yok


def test_tree_verify_accepts_exact_tree(tmp_path: Path) -> None:
    _write_tree(tmp_path, _FILES)
    ema_pin.verify_ema_tree(tmp_path, _TREE_DIGEST)


@pytest.mark.parametrize("mutation", ["extra", "modified_dll", "missing", "renamed"])
def test_tree_verify_rejects_changes(tmp_path: Path, mutation: str) -> None:
    _write_tree(tmp_path, _FILES)
    if mutation == "extra":
        (tmp_path / "_internal" / "evil.pyd").write_bytes(b"x")
    elif mutation == "modified_dll":
        (tmp_path / "_internal" / "a.dll").write_bytes(b"evil")
    elif mutation == "missing":
        (tmp_path / "_internal" / "m" / "model.bin").unlink()
    else:
        (tmp_path / "_internal" / "a.dll").rename(tmp_path / "_internal" / "b.dll")
    with pytest.raises(RuntimeError, match="doğrulanamadı"):
        ema_pin.verify_ema_tree(tmp_path, _TREE_DIGEST)


def test_install_rejects_tampered_internal_file(
    tmp_path: Path, pinned: bytes, monkeypatch: pytest.MonkeyPatch
) -> None:
    evil = _zip({**_FILES, "_internal/a.dll": b"evil"})
    monkeypatch.setattr(ema_pin, "EMA_ZIP_SHA256", _sha(evil))  # zip özeti geçer, ağaç geçmez
    with pytest.raises(ValueError, match="doğrulanamadı"):
        ema_addon.install_ema_addon(tmp_path / "ema", url_fetcher=_fetcher(evil))
    assert not (tmp_path / "ema").exists()


def test_tree_tamper_after_install_blocks_resolve(tmp_path: Path, pinned: bytes) -> None:
    addon = tmp_path / "ema"
    ema_addon.install_ema_addon(addon, url_fetcher=_fetcher(pinned))
    (addon / "_internal" / "a.dll").write_bytes(b"swapped")
    with pytest.raises(RuntimeError, match="doğrulanamadı"):
        EmaSynthesizer(VoiceConfig(tts_backend="ema"), addon_dir=addon)._resolve_sidecar_cmd()


def test_exe_reverified_after_sidecar_kill(tmp_path: Path, pinned: bytes) -> None:
    addon = tmp_path / "ema"
    ema_addon.install_ema_addon(addon, url_fetcher=_fetcher(pinned))
    synth = EmaSynthesizer(VoiceConfig(tts_backend="ema"), addon_dir=addon)
    assert synth._resolve_sidecar_cmd() == (str(addon / EXE),)
    assert synth._exe_verified
    (addon / EXE).write_bytes(b"swapped-while-running")
    # Önbellek sürerken (sidecar yaşıyor) yeniden kontrol yok; ölünce zorunlu.
    assert synth._resolve_sidecar_cmd() == (str(addon / EXE),)
    asyncio.run(synth._kill_sidecar())
    assert not synth._exe_verified
    with pytest.raises(RuntimeError, match="doğrulanamadı"):
        synth._resolve_sidecar_cmd()


@pytest.mark.parametrize("marker_mode", ["missing", "older"])
def test_version_update_pin_mismatch_reports_outdated_and_never_starts_sidecar(
    tmp_path: Path,
    pinned: bytes,
    monkeypatch: pytest.MonkeyPatch,
    marker_mode: str,
) -> None:
    addon = tmp_path / "ema"
    ema_addon.install_ema_addon(addon, url_fetcher=_fetcher(pinned))
    marker = ema_addon_version_file(addon)
    assert marker.read_text(encoding="utf-8").strip() == "0.2.7"
    if marker_mode == "missing":
        # 0.2.8 kurulumlarında sürüm işaretçisi yoktur.
        marker.unlink()

    # Eklenti 0.2.8 hedefleniyor ve yeni sürümün gömülü özetleri farklı.
    monkeypatch.setattr(ema_pin, "EMA_ADDON_VERSION", "0.2.8")
    monkeypatch.setattr(ema_pin, "EMA_RELEASE_TAG", "v0.2.8")
    monkeypatch.setattr(ema_pin, "EMA_EXE_SHA256", "1" * 64)
    monkeypatch.setattr(ema_pin, "EMA_TREE_SHA256", "2" * 64)

    spawned: list[object] = []

    async def fail_if_spawned(*args: object, **kwargs: object) -> object:
        spawned.append((args, kwargs))
        raise AssertionError("Doğrulanmayan yan süreç asla başlatılmamalı.")

    monkeypatch.setattr(asyncio, "create_subprocess_exec", fail_if_spawned)
    import importlib

    real_import = importlib.import_module
    monkeypatch.setattr(
        "artemis.channels.voice.ema_synthesizer.importlib.import_module",
        lambda name: (_ for _ in ()).throw(ImportError(name))
        if name == "ema_lightning"
        else real_import(name),
    )

    synth = EmaSynthesizer(VoiceConfig(tts_backend="ema"), addon_dir=addon)
    with pytest.raises(RuntimeError) as resolve_err:
        synth._resolve_sidecar_cmd()
    assert str(resolve_err.value) == ema_pin.EMA_OUTDATED_MSG

    async def _run_stream() -> None:
        async for _chunk in synth.stream("Merhaba", asyncio.Event()):
            pass

    with pytest.raises(RuntimeError) as stream_err:
        asyncio.run(_run_stream())
    assert str(stream_err.value) == ema_pin.EMA_OUTDATED_MSG
    assert spawned == []

    cfg = tmp_path / "config.yaml"
    cfg.write_text(yaml.safe_dump({}), encoding="utf-8")
    common = {
        "whisper_installed": lambda _n: None,
        "piper_models_dir": tmp_path / "models",
        "silero_dir": tmp_path / "silero",
        "dfn3_dir": tmp_path / "dfn3",
        "ema_dir": addon,
        "hf_cache_roots": (),
    }
    inv = {e.id: e for e in inventory_voice_models(cfg, **common)}
    assert inv[EMA_ENTRY_ID].status == "outdated"
    assert inv[EMA_ENTRY_ID].integrity == "version_mismatch"
    assert inv[EMA_ENTRY_ID].can_download is True
    assert inv[EMA_ENTRY_ID].can_clean is True

    verified = verify_voice_model(EMA_ENTRY_ID, cfg, **common)
    assert verified.status == "outdated"
    assert verified.integrity == "version_mismatch"
    assert verified.can_download is True


@pytest.mark.parametrize("marker_mode", ["missing", "older"])
def test_marker_differs_but_digests_match_is_ok(
    tmp_path: Path,
    pinned: bytes,
    monkeypatch: pytest.MonkeyPatch,
    marker_mode: str,
) -> None:
    addon = tmp_path / "ema"
    ema_addon.install_ema_addon(addon, url_fetcher=_fetcher(pinned))
    marker = ema_addon_version_file(addon)
    if marker_mode == "missing":
        marker.unlink()

    # Hedef sürüm arttı ancak gömülü özetler aynı kaldı (aynı derleme).
    monkeypatch.setattr(ema_pin, "EMA_ADDON_VERSION", "0.2.8")
    monkeypatch.setattr(ema_pin, "EMA_RELEASE_TAG", "v0.2.8")
    synth = EmaSynthesizer(VoiceConfig(tts_backend="ema"), addon_dir=addon)
    assert synth._resolve_sidecar_cmd() == (str(addon / EXE),)

    cfg = tmp_path / "config.yaml"
    cfg.write_text(yaml.safe_dump({}), encoding="utf-8")
    common = {
        "whisper_installed": lambda _n: None,
        "piper_models_dir": tmp_path / "models",
        "silero_dir": tmp_path / "silero",
        "dfn3_dir": tmp_path / "dfn3",
        "ema_dir": addon,
        "hf_cache_roots": (),
    }
    inv = {e.id: e for e in inventory_voice_models(cfg, **common)}
    # Envanter özet hesaplamadan yalnız sürüm işaretçisine bakar.
    assert inv[EMA_ENTRY_ID].status == "outdated"
    assert inv[EMA_ENTRY_ID].integrity == "version_mismatch"
    assert inv[EMA_ENTRY_ID].can_download is True
    verified = verify_voice_model(EMA_ENTRY_ID, cfg, **common)
    assert verified.status == "ok"
    assert verified.integrity == "sha256_ok"
    assert verified.can_download is False


def test_tree_only_mismatch_distinguishes_outdated_from_tampered(
    tmp_path: Path, pinned: bytes, monkeypatch: pytest.MonkeyPatch
) -> None:
    addon = tmp_path / "ema"
    ema_addon.install_ema_addon(addon, url_fetcher=_fetcher(pinned))
    # Exe aynı, yalnız _internal/a.dll değişti.
    (addon / "_internal" / "a.dll").write_bytes(b"different-dll")

    cfg = tmp_path / "config.yaml"
    cfg.write_text(yaml.safe_dump({}), encoding="utf-8")
    common = {
        "whisper_installed": lambda _n: None,
        "piper_models_dir": tmp_path / "models",
        "silero_dir": tmp_path / "silero",
        "dfn3_dir": tmp_path / "dfn3",
        "ema_dir": addon,
        "hf_cache_roots": (),
    }

    # Aynı sürüm -> bozuk/müdahale.
    same_ver = verify_voice_model(EMA_ENTRY_ID, cfg, **common)
    assert same_ver.status == "corrupt"
    assert same_ver.integrity == "sha256_mismatch"

    # Yeni hedef sürüm -> güncelleme gerekli.
    monkeypatch.setattr(ema_pin, "EMA_ADDON_VERSION", "0.2.8")
    monkeypatch.setattr(ema_pin, "EMA_RELEASE_TAG", "v0.2.8")
    with pytest.raises(RuntimeError) as err:
        EmaSynthesizer(VoiceConfig(tts_backend="ema"), addon_dir=addon)._resolve_sidecar_cmd()
    assert str(err.value) == ema_pin.EMA_OUTDATED_MSG
    newer_ver = verify_voice_model(EMA_ENTRY_ID, cfg, **common)
    assert newer_ver.status == "outdated"
    assert newer_ver.integrity == "version_mismatch"


def test_inventory_skips_ema_hashing_and_verify_hashes_tree_once(
    tmp_path: Path, pinned: bytes, monkeypatch: pytest.MonkeyPatch
) -> None:
    from artemis.channels.voice import model_health, model_inventory

    addon = tmp_path / "ema"
    ema_addon.install_ema_addon(addon, url_fetcher=_fetcher(pinned))
    cfg = tmp_path / "config.yaml"
    cfg.write_text(yaml.safe_dump({}), encoding="utf-8")
    common = {
        "whisper_installed": lambda _n: None,
        "piper_models_dir": tmp_path / "models",
        "silero_dir": tmp_path / "silero",
        "dfn3_dir": tmp_path / "dfn3",
        "ema_dir": addon,
        "hf_cache_roots": (),
    }

    def forbid_hash(*_args: object, **_kwargs: object) -> str:
        raise AssertionError("Envanter EMA dosyalarını özetlememeli.")

    real_tree_digest = ema_pin.tree_digest
    real_sha256 = ema_pin.sha256_file
    real_inv_sha256 = model_inventory._sha256_file

    monkeypatch.setattr(ema_pin, "tree_digest", forbid_hash)
    monkeypatch.setattr(ema_pin, "sha256_file", forbid_hash)
    monkeypatch.setattr(model_inventory, "_sha256_file", forbid_hash)

    # Eşleşen sürüm işaretçisi -> özetleme olmadan ok.
    inv_ok = {e.id: e for e in inventory_voice_models(cfg, **common)}
    assert inv_ok[EMA_ENTRY_ID].status == "ok"
    assert inv_ok[EMA_ENTRY_ID].integrity == "ok"
    assert inv_ok[EMA_ENTRY_ID].can_download is False
    assert inv_ok[EMA_ENTRY_ID].can_clean is True

    # Farklı sürüm veya eksik işaretçi -> özetleme olmadan outdated.
    monkeypatch.setattr(ema_pin, "EMA_ADDON_VERSION", "0.2.8")
    monkeypatch.setattr(ema_pin, "EMA_RELEASE_TAG", "v0.2.8")
    inv_older = {e.id: e for e in inventory_voice_models(cfg, **common)}
    assert inv_older[EMA_ENTRY_ID].status == "outdated"
    assert inv_older[EMA_ENTRY_ID].integrity == "version_mismatch"
    assert inv_older[EMA_ENTRY_ID].can_download is True
    assert inv_older[EMA_ENTRY_ID].can_clean is True

    marker = ema_addon_version_file(addon)
    marker.unlink()
    inv_missing_marker = {e.id: e for e in inventory_voice_models(cfg, **common)}
    assert inv_missing_marker[EMA_ENTRY_ID].status == "outdated"
    assert inv_missing_marker[EMA_ENTRY_ID].integrity == "version_mismatch"

    # Açık doğrulama tree_digest'i tam 1 kez çağırır, ek _sha256_file yapmaz.
    marker.write_text("0.2.7\n", encoding="utf-8")
    monkeypatch.setattr(ema_pin, "EMA_ADDON_VERSION", "0.2.7")
    monkeypatch.setattr(ema_pin, "EMA_RELEASE_TAG", "v0.2.7")
    tree_calls: list[Path] = []
    extra_sha_calls: list[Path] = []

    def spy_tree_digest(root: Path, _stop: object = None) -> str:
        tree_calls.append(root)
        return real_tree_digest(root)

    def spy_extra_sha(path: Path) -> str:
        extra_sha_calls.append(path)
        return real_inv_sha256(path)

    monkeypatch.setattr(ema_pin, "tree_digest", spy_tree_digest)
    monkeypatch.setattr(ema_pin, "sha256_file", real_sha256)
    monkeypatch.setattr(model_inventory, "_sha256_file", spy_extra_sha)
    monkeypatch.setattr(model_health, "_sha256_file", spy_extra_sha)

    verified = verify_voice_model(EMA_ENTRY_ID, cfg, **common)
    assert verified.status == "ok"
    assert verified.integrity == "sha256_ok"
    assert verified.can_download is False
    assert tree_calls == [addon]
    assert extra_sha_calls == []


def test_app_version_bump_with_unchanged_ema_addon_version_stays_ok(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import artemis.update_check as update_check

    zip_bytes = _zip(_FILES)
    monkeypatch.setattr(ema_pin, "EMA_ADDON_VERSION", "0.2.12")
    monkeypatch.setattr(ema_pin, "EMA_RELEASE_TAG", "v0.2.12")
    monkeypatch.setattr(ema_pin, "EMA_ZIP_SHA256", _sha(zip_bytes))
    monkeypatch.setattr(ema_pin, "EMA_EXE_SHA256", _sha(EXE_BYTES))
    monkeypatch.setattr(ema_pin, "EMA_TREE_SHA256", _TREE_DIGEST)

    asset, zip_url, manifest_url = ema_addon.ema_release_urls()
    assert asset == "Artemis-EMA-0.2.12.zip"

    def fetch(url: str) -> bytes:
        if url == manifest_url:
            return f"{_sha(zip_bytes)}  {asset}\n".encode()
        if url == zip_url:
            return zip_bytes
        raise AssertionError(url)

    addon = tmp_path / "ema"
    ema_addon.install_ema_addon(addon, url_fetcher=fetch)
    assert ema_addon.installed_version(addon) == "0.2.12"

    # Ana uygulama 0.2.12 -> 0.2.13'e yükseldi ama EMA_ADDON_VERSION 0.2.12 kaldı.
    monkeypatch.setattr(update_check, "current_version", lambda: "0.2.13")

    cfg = tmp_path / "config.yaml"
    cfg.write_text(yaml.safe_dump({}), encoding="utf-8")
    common = {
        "whisper_installed": lambda _n: None,
        "piper_models_dir": tmp_path / "models",
        "silero_dir": tmp_path / "silero",
        "dfn3_dir": tmp_path / "dfn3",
        "ema_dir": addon,
        "hf_cache_roots": (),
    }
    inv = {e.id: e for e in inventory_voice_models(cfg, **common)}
    assert inv[EMA_ENTRY_ID].status == "ok"
    assert inv[EMA_ENTRY_ID].integrity == "ok"
    assert inv[EMA_ENTRY_ID].can_download is False

    verified = verify_voice_model(EMA_ENTRY_ID, cfg, **common)
    assert verified.status == "ok"
    assert verified.integrity == "sha256_ok"

    synth = EmaSynthesizer(VoiceConfig(tts_backend="ema"), addon_dir=addon)
    assert synth._resolve_sidecar_cmd() == (str(addon / EXE),)



def test_tree_digest_format_is_unchanged_and_links_are_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "ema"
    (root / "b" / "c").mkdir(parents=True)
    for rel in ("z.txt", "b/a.dll", "b/c/ş.bin", "b.txt"):
        (root / rel).write_bytes(rel.encode())
    # Yayımlanmış eklentinin gömülü özeti bu biçimle hesaplandı; değişirse eklenti açılmaz.
    lines = "".join(
        f"{rel}\0{hashlib.sha256(rel.encode()).hexdigest()}\n"
        for rel in sorted(("z.txt", "b/a.dll", "b/c/ş.bin", "b.txt"))
    )
    assert ema_pin.tree_digest(root) == hashlib.sha256(lines.encode()).hexdigest()

    monkeypatch.setattr(ema_pin.os.path, "isjunction", lambda path: path.endswith("c"))
    with pytest.raises(RuntimeError):
        ema_pin.verify_ema_tree(root, "0" * 64)
    with pytest.raises(OSError):
        ema_pin.tree_digest(root)
