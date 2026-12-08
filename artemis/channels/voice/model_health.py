"""Ses modellerinin (Whisper, Piper, Silero VAD, DFN3) Qt'siz sağlık envanteri ve bakımı.

Bu modül PySide6'ya bağımlı değildir: doğrudan birim testlerinde ve masaüstü arayüzünün
arka plan iş parçacıklarında kullanılır (ADR 0088).
"""

from __future__ import annotations

import os as os  # noqa: F401  (testler `model_health.os.replace` yamalar)
import shutil
from collections.abc import Sequence
from dataclasses import replace
from pathlib import Path

import httpx as httpx  # noqa: F401  (testler `model_health.httpx` yamalar)

from artemis.channels.voice import ema_pin, silero, stt_catalog
from artemis.channels.voice.ema_addon import (
    addon_matches_target_version,
    remove_ema_addon,
    target_addon_version,
)
from artemis.channels.voice.model_download import (
    MAX_DOWNLOAD_BYTES as MAX_DOWNLOAD_BYTES,
)
from artemis.channels.voice.model_download import (
    _default_url_fetch as _default_url_fetch,
)
from artemis.channels.voice.model_download import (
    _require_https_request as _require_https_request,
)
from artemis.channels.voice.model_download import (
    download_piper_voice_by_id as download_piper_voice_by_id,
)
from artemis.channels.voice.model_download import (
    download_voice_model as download_voice_model,
)
from artemis.channels.voice.model_download import (
    import_piper_voice_files as import_piper_voice_files,
)
from artemis.channels.voice.model_inventory import (
    _CHUNK_BYTES as _CHUNK_BYTES,
)
from artemis.channels.voice.model_inventory import (
    _PIPER_VOICE_RE as _PIPER_VOICE_RE,
)
from artemis.channels.voice.model_inventory import (
    CURATED_PIPER_VOICES as CURATED_PIPER_VOICES,
)
from artemis.channels.voice.model_inventory import (
    EMA_ENTRY_ID as EMA_ENTRY_ID,
)
from artemis.channels.voice.model_inventory import (
    EMA_ENTRY_LABEL as EMA_ENTRY_LABEL,
)
from artemis.channels.voice.model_inventory import (
    PIPER_VOICE_CATALOG as PIPER_VOICE_CATALOG,
)
from artemis.channels.voice.model_inventory import (
    ModelFamily as ModelFamily,
)
from artemis.channels.voice.model_inventory import (
    ModelStatus as ModelStatus,
)
from artemis.channels.voice.model_inventory import (
    PiperPinMap as PiperPinMap,
)
from artemis.channels.voice.model_inventory import (
    PiperVoiceSpec as PiperVoiceSpec,
)
from artemis.channels.voice.model_inventory import (
    UrlFetchFn as UrlFetchFn,
)
from artemis.channels.voice.model_inventory import (
    VoiceHealthSummary as VoiceHealthSummary,
)
from artemis.channels.voice.model_inventory import (
    VoiceModelEntry as VoiceModelEntry,
)
from artemis.channels.voice.model_inventory import (
    WhisperDownloadFn as WhisperDownloadFn,
)
from artemis.channels.voice.model_inventory import (
    WhisperInstalledFn as WhisperInstalledFn,
)
from artemis.channels.voice.model_inventory import (
    WhisperShaMap as WhisperShaMap,
)
from artemis.channels.voice.model_inventory import (
    _check_piper_pair as _check_piper_pair,
)
from artemis.channels.voice.model_inventory import (
    _default_hf_cache_roots as _default_hf_cache_roots,
)
from artemis.channels.voice.model_inventory import (
    _find_entry as _find_entry,
)
from artemis.channels.voice.model_inventory import (
    _find_whisper_cache_root as _find_whisper_cache_root,
)
from artemis.channels.voice.model_inventory import (
    _managed_piper_roots as _managed_piper_roots,
)
from artemis.channels.voice.model_inventory import (
    _resolve_piper_pair as _resolve_piper_pair,
)
from artemis.channels.voice.model_inventory import (
    _sha256_file as _sha256_file,
)
from artemis.channels.voice.model_inventory import (
    build_piper_voice_spec as build_piper_voice_spec,
)
from artemis.channels.voice.model_inventory import (
    format_size_bytes as format_size_bytes,
)
from artemis.channels.voice.model_inventory import (
    inventory_voice_models as inventory_voice_models,
)
from artemis.channels.voice.model_inventory import (
    summarize_health as summarize_health,
)
from artemis.config.paths import ema_sidecar_executable
from artemis.config.settings import Settings


def _ema_mismatch_result(
    resolved_dir: Path,
    *,
    active: bool,
    bad_exe_digest: str | None = None,
) -> tuple[ModelStatus, str, str]:
    """EMA özet uyuşmazlığını sürüm işaretçisine göre eski sürüm veya bozuk olarak ayırır."""
    if not addon_matches_target_version(resolved_dir):
        detail = (
            f"Önceki bir EMA eklenti sürümü için kurulmuş "
            f"(gerekli: {target_addon_version()}); güncelleme gerekli."
        )
        if active:
            detail = f"Etkin · {detail}"
        return "outdated", "version_mismatch", detail
    if bad_exe_digest:
        detail = f"SHA-256 uyuşmuyor ({bad_exe_digest[:12]}…); yeniden kurun."
    else:
        detail = "EMA eklenti dosyası doğrulanamadı; yeniden kurun."
    if active:
        detail = f"Etkin · {detail}"
    return "corrupt", "sha256_mismatch", detail


def _verify_ema_installation(
    resolved_dir: Path, exe: Path, *, active: bool
) -> tuple[ModelStatus, str, str]:
    """Kurulu EMA eklentisini gömülü özetlerle doğrular; gereksiz ek dosya okuması yapmaz."""
    pinned_exe = ema_pin.EMA_EXE_SHA256
    pinned_tree = ema_pin.EMA_TREE_SHA256
    if not (pinned_exe or pinned_tree):
        try:
            digest = ema_pin.sha256_file(exe)
        except OSError:
            detail = "EMA eklenti dosyası okunamadı."
            if active:
                detail = f"Etkin · {detail}"
            return "corrupt", "corrupt", detail
        return "ok", "sha256_ok", f"SHA-256 hesaplandı ({digest[:12]}…)."

    exe_digest: str | None = None
    if pinned_exe:
        try:
            exe_digest = ema_pin.sha256_file(exe)
        except OSError:
            return _ema_mismatch_result(resolved_dir, active=active)
        if exe_digest != pinned_exe.lower():
            return _ema_mismatch_result(
                resolved_dir, active=active, bad_exe_digest=exe_digest
            )

    if pinned_tree:
        try:
            ema_pin.verify_ema_tree(resolved_dir)
        except RuntimeError:
            return _ema_mismatch_result(resolved_dir, active=active)

    shown = exe_digest or (pinned_tree.lower() if pinned_tree else "")
    return "ok", "sha256_ok", f"SHA-256 doğrulandı ({shown[:12]}…)."


def verify_voice_model(
    entry_id: str,
    config_path: Path,
    settings: Settings | None = None,
    *,
    whisper_installed: WhisperInstalledFn = stt_catalog.installed_path,
    piper_models_dir: Path | None = None,
    piper_pins: PiperPinMap | None = None,
    whisper_sha256: WhisperShaMap | None = None,
    silero_dir: Path = silero.SILERO_MODEL_DIR,
    dfn3_dir: Path | None = None,
    ema_dir: Path | None = None,
    hf_cache_roots: Sequence[Path] | None = None,
) -> VoiceModelEntry:
    """Seçili ses modelinin bütünlüğünü ve SHA-256 özetini doğrular."""
    entry = _find_entry(
        entry_id,
        config_path,
        settings,
        whisper_installed=whisper_installed,
        piper_models_dir=piper_models_dir,
        piper_pins=piper_pins,
        whisper_sha256=whisper_sha256,
        silero_dir=silero_dir,
        dfn3_dir=dfn3_dir,
        ema_dir=ema_dir,
        hf_cache_roots=hf_cache_roots,
    )
    # Whisper model.bin açıkça doğrulanırken SHA manifesti yoksa da dosya özetini hesapla.
    if (
        entry.family == "whisper"
        and entry.status == "ok"
        and entry.integrity == "ok"
        and entry.path is not None
        and (entry.path / "model.bin").is_file()
    ):
        digest = _sha256_file(entry.path / "model.bin")
        return VoiceModelEntry(
            id=entry.id,
            family=entry.family,
            name=entry.name,
            label=entry.label,
            path=entry.path,
            size_bytes=entry.size_bytes,
            status="ok",
            integrity="sha256_ok",
            bundled=entry.bundled,
            can_download=entry.can_download,
            can_clean=entry.can_clean,
            active=entry.active,
            detail=f"SHA-256 hesaplandı ({digest[:12]}…).",
            language=entry.language,
        )
    if (
        entry.family == "ema"
        and entry.status in ("ok", "outdated")
        and entry.path is not None
        and ema_sidecar_executable(entry.path).is_file()
    ):
        exe = ema_sidecar_executable(entry.path)
        status, integrity, detail = _verify_ema_installation(
            entry.path, exe, active=entry.active
        )
        return replace(
            entry,
            status=status,
            integrity=integrity,
            can_download=(status != "ok"),
            detail=detail,
        )
    return entry


def clean_voice_model(
    entry_id: str,
    config_path: Path,
    settings: Settings | None = None,
    *,
    whisper_installed: WhisperInstalledFn = stt_catalog.installed_path,
    piper_models_dir: Path | None = None,
    piper_pins: PiperPinMap | None = None,
    whisper_sha256: WhisperShaMap | None = None,
    silero_dir: Path = silero.SILERO_MODEL_DIR,
    dfn3_dir: Path | None = None,
    ema_dir: Path | None = None,
    hf_cache_roots: Sequence[Path] | None = None,
) -> VoiceModelEntry:
    """Yalnız indirilebilir önbellek/model/eklenti dosyalarını siler; özel yolları korur."""
    cache_roots = tuple(hf_cache_roots) if hf_cache_roots is not None else _default_hf_cache_roots()
    entry = _find_entry(
        entry_id,
        config_path,
        settings,
        whisper_installed=whisper_installed,
        piper_models_dir=piper_models_dir,
        piper_pins=piper_pins,
        whisper_sha256=whisper_sha256,
        silero_dir=silero_dir,
        dfn3_dir=dfn3_dir,
        ema_dir=ema_dir,
        hf_cache_roots=cache_roots,
    )
    if entry.bundled:
        raise ValueError("Paket içi modeller silinemez.")
    if not entry.can_clean or entry.path is None:
        raise ValueError("Bu model dosyası temizlenemez (özel konum veya kurulu değil).")

    if entry.family == "whisper":
        cache_dir = _find_whisper_cache_root(entry.path, entry.name, cache_roots)
        if cache_dir is None:
            raise ValueError("Özel Whisper klasörü güvenlik nedeniyle silinmez.")
        shutil.rmtree(cache_dir)
    elif entry.family == "piper":
        managed_roots = _managed_piper_roots(config_path, piper_models_dir)
        if not any(root == entry.path.parent.resolve() for root in managed_roots):
            raise ValueError("Özel Piper konumu güvenlik nedeniyle silinmez.")
        json_sibling = Path(f"{entry.path}.json")
        entry.path.unlink(missing_ok=True)
        json_sibling.unlink(missing_ok=True)
    elif entry.family == "ema":
        remove_ema_addon(addon_dir=ema_dir)
    else:
        raise ValueError("Bu model türü temizlenemez.")

    return _find_entry(
        entry_id,
        config_path,
        settings,
        whisper_installed=whisper_installed,
        piper_models_dir=piper_models_dir,
        piper_pins=piper_pins,
        whisper_sha256=whisper_sha256,
        silero_dir=silero_dir,
        dfn3_dir=dfn3_dir,
        ema_dir=ema_dir,
        hf_cache_roots=cache_roots,
    )
