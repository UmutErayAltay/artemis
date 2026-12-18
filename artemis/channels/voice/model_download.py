"""Ses modeli indirme ve içe aktarma: Piper kimlikle indirme, EMA kurulumu (alt katman)."""

from __future__ import annotations

import shutil
from collections.abc import Sequence
from pathlib import Path

import httpx

from artemis.channels.voice import silero, stt_catalog
from artemis.channels.voice.ema_addon import (
    CancelFn,
    PhaseFn,
    ProgressFn,
    StreamFetchFn,
    install_ema_addon,
)
from artemis.channels.voice.model_inventory import (
    PIPER_VOICE_CATALOG,
    PiperPinMap,
    UrlFetchFn,
    VoiceModelEntry,
    WhisperDownloadFn,
    WhisperInstalledFn,
    WhisperShaMap,
    _find_entry,
    _same_path,
    build_piper_voice_spec,
)
from artemis.channels.voice.piper_voices import (
    _atomic_write_piper_pair,
    _validate_piper_config_json,
    _validate_piper_voice_stem,
    _write_verified_piper_pair,
)
from artemis.config.settings import Settings

# Yönlendirmeler dahil yalnız bu alan adları (ve alt alanları) indirilir (K9-6).
_ALLOWED_DOWNLOAD_HOSTS = ("huggingface.co", "hf.co", "github.com", "githubusercontent.com")


def _require_https_request(request: httpx.Request) -> None:
    if request.url.scheme != "https":
        raise ValueError("Yalnız HTTPS adresleri indirilebilir (yönlendirme reddedildi).")
    host = (request.url.host or "").lower().rstrip(".")
    if not any(host == h or host.endswith("." + h) for h in _ALLOWED_DOWNLOAD_HOSTS):
        raise ValueError(f"İndirme bu sunucuya yönlendirilemez: {host}")


# Tek dosya için üst sınır: sahte/bozuk sunucu belleği şişirmesin (en büyük model ~100 MB).
# Kapsam yalnız Piper indirmeleridir (belleğe okunur). Whisper indirmeleri HF üzerinden
# `stt_catalog.download` ile diske iner (çok GB olabilir) ve bu sınıra tabi değildir.
MAX_DOWNLOAD_BYTES = 200 * 1024 * 1024


def _default_url_fetch(url: str) -> bytes:
    if not url.startswith("https://"):
        raise ValueError("Yalnız HTTPS adresleri indirilebilir.")
    try:
        with httpx.Client(
            follow_redirects=True,
            timeout=60.0,
            event_hooks={"request": [_require_https_request]},
        ) as client, client.stream("GET", url) as response:
            response.raise_for_status()
            body = bytearray()
            for chunk in response.iter_bytes():
                body.extend(chunk)
                if len(body) > MAX_DOWNLOAD_BYTES:
                    raise OSError("Model indirilemedi: dosya boyut sınırını aştı.")
            return bytes(body)
    except httpx.HTTPError as exc:
        # İş parçacığı ve çağıranlar tüm indirme hatalarını OSError/ValueError altında bekler.
        raise OSError(f"Model indirilemedi (ağ hatası): {type(exc).__name__}") from exc


def import_piper_voice_files(
    onnx_source: Path,
    config_path: Path,
    *,
    piper_models_dir: Path | None = None,
    overwrite: bool = False,
    whisper_installed: WhisperInstalledFn = stt_catalog.installed_path,
    piper_pins: PiperPinMap | None = None,
    whisper_sha256: WhisperShaMap | None = None,
    silero_dir: Path = silero.SILERO_MODEL_DIR,
    dfn3_dir: Path | None = None,
    ema_dir: Path | None = None,
    hf_cache_roots: Sequence[Path] | None = None,
) -> VoiceModelEntry:
    """Kullanıcının yerel `.onnx` + `.onnx.json` Piper ses çiftini doğrulayıp kopyalar."""
    src_onnx = Path(onnx_source)
    if not src_onnx.is_file() or src_onnx.suffix.casefold() != ".onnx":
        raise ValueError("Geçerli bir .onnx Piper ses dosyası seçin.")
    if src_onnx.stat().st_size <= 0:
        raise ValueError("Seçilen .onnx dosyası boş.")
    voice_id = _validate_piper_voice_stem(src_onnx.stem)

    src_json = Path(f"{src_onnx}.json")
    if not src_json.is_file():
        raise FileNotFoundError(
            f"Eşleşen .onnx.json dosyası bulunamadı: {src_json.name}"
        )
    json_bytes = src_json.read_bytes()
    _validate_piper_config_json(json_bytes)

    target_dir = piper_models_dir or (config_path.parent / "models")
    onnx_dest = target_dir / f"{voice_id}.onnx"
    json_dest = target_dir / f"{voice_id}.onnx.json"
    if not overwrite and (onnx_dest.exists() or json_dest.exists()):
        raise FileExistsError(f"Bu Piper sesi zaten kurulu: {voice_id}")

    if not (_same_path(src_onnx, onnx_dest) and _same_path(src_json, json_dest)):
        _atomic_write_piper_pair(
            onnx_dest,
            json_dest,
            lambda p: shutil.copyfile(src_onnx, p),
            lambda p: p.write_bytes(json_bytes),
        )

    return _find_entry(
        f"piper:{voice_id}",
        config_path,
        None,
        whisper_installed=whisper_installed,
        piper_models_dir=piper_models_dir,
        piper_pins=piper_pins,
        whisper_sha256=whisper_sha256,
        silero_dir=silero_dir,
        dfn3_dir=dfn3_dir,
        ema_dir=ema_dir,
        hf_cache_roots=hf_cache_roots,
    )


def download_piper_voice_by_id(
    voice_id: str,
    config_path: Path,
    settings: Settings | None = None,
    *,
    url_fetcher: UrlFetchFn | None = None,
    piper_models_dir: Path | None = None,
    piper_pins: PiperPinMap | None = None,
    whisper_installed: WhisperInstalledFn = stt_catalog.installed_path,
    whisper_sha256: WhisperShaMap | None = None,
    silero_dir: Path = silero.SILERO_MODEL_DIR,
    dfn3_dir: Path | None = None,
    ema_dir: Path | None = None,
    hf_cache_roots: Sequence[Path] | None = None,
) -> VoiceModelEntry:
    """Resmi Piper ses kimliğiyle (örn. `de_DE-thorsten-medium`) ses çiftini indirir."""
    spec = build_piper_voice_spec(voice_id)
    target_dir = piper_models_dir or (config_path.parent / "models")
    fetcher = url_fetcher or _default_url_fetch
    pinned = piper_pins.get(spec.voice_id) if piper_pins else None
    exp_onnx = pinned[0] if pinned is not None else spec.onnx_sha256
    exp_json = pinned[1] if pinned is not None else spec.json_sha256

    onnx_bytes = fetcher(spec.onnx_url)
    json_bytes = fetcher(spec.json_url)
    onnx_dest = target_dir / f"{spec.voice_id}.onnx"
    json_dest = target_dir / f"{spec.voice_id}.onnx.json"
    _write_verified_piper_pair(
        onnx_dest,
        onnx_bytes,
        exp_onnx,
        json_dest,
        json_bytes,
        exp_json,
    )
    return _find_entry(
        f"piper:{spec.voice_id}",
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


def download_voice_model(
    entry_id: str,
    config_path: Path,
    settings: Settings | None = None,
    *,
    whisper_installed: WhisperInstalledFn = stt_catalog.installed_path,
    whisper_downloader: WhisperDownloadFn = stt_catalog.download,
    url_fetcher: UrlFetchFn | None = None,
    piper_models_dir: Path | None = None,
    piper_pins: PiperPinMap | None = None,
    whisper_sha256: WhisperShaMap | None = None,
    silero_dir: Path = silero.SILERO_MODEL_DIR,
    dfn3_dir: Path | None = None,
    ema_dir: Path | None = None,
    ema_version: str | None = None,
    ema_stream_fetcher: StreamFetchFn | None = None,
    progress: ProgressFn | None = None,
    phase: PhaseFn | None = None,
    cancelled: CancelFn | None = None,
    hf_cache_roots: Sequence[Path] | None = None,
) -> VoiceModelEntry:
    """İndirilebilir Whisper, Piper veya EMA ses modelini atomik olarak indirir."""

    def check_cancelled() -> None:
        # Adımlar arasında iptal bakılır; yazılmamış bir şey varken "hazır" denmez (SE5).
        if cancelled is not None and cancelled():
            raise ValueError("Model indirmesi iptal edildi.")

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
    if entry.bundled:
        raise ValueError("Paket içi modeller ayrıca indirilemez.")
    if entry.family == "dfn3":
        raise ValueError("DeepFilterNet3 modeli indirme desteklemiyor.")
    if entry.family == "whisper":
        if entry_id.startswith("whisper:custom:"):
            raise ValueError("Özel Whisper model yolu indirilemez.")
        check_cancelled()
        whisper_downloader(entry.name)
    elif entry.family == "piper":
        spec = PIPER_VOICE_CATALOG.get(entry.name)
        if spec is None:
            raise ValueError(f"İndirilebilir Piper kataloğunda yok: {entry.name}")
        target_dir = piper_models_dir or (config_path.parent / "models")
        fetcher = url_fetcher or _default_url_fetch
        pinned = piper_pins.get(entry.name) if piper_pins else None
        exp_onnx = pinned[0] if pinned is not None else spec.onnx_sha256
        exp_json = pinned[1] if pinned is not None else spec.json_sha256

        check_cancelled()
        onnx_bytes = fetcher(spec.onnx_url)
        check_cancelled()
        json_bytes = fetcher(spec.json_url)
        check_cancelled()
        onnx_dest = target_dir / f"{entry.name}.onnx"
        json_dest = target_dir / f"{entry.name}.onnx.json"
        _write_verified_piper_pair(
            onnx_dest,
            onnx_bytes,
            exp_onnx,
            json_dest,
            json_bytes,
            exp_json,
        )
    elif entry.family == "ema":
        install_ema_addon(
            addon_dir=ema_dir,
            version=ema_version,
            url_fetcher=url_fetcher,
            stream_fetcher=ema_stream_fetcher,
            progress=progress,
            phase=phase,
            cancelled=cancelled,
        )
    else:
        raise ValueError(f"Bu model türü indirilemez: {entry.family}")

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
        hf_cache_roots=hf_cache_roots,
    )
