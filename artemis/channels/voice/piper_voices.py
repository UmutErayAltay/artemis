"""Piper TTS ses kataloğu, kimlik/JSON doğrulama ve atomik çift yazım yardımcıları."""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import re
import shutil
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

CURATED_PIPER_VOICES: tuple[str, ...] = (
    "tr_TR-dfki-medium",
    "en_US-lessac-medium",
    "en_GB-alba-medium",
)
SHIPPED_DEFAULT_PIPER_VOICE = "tr_TR-dfki-medium"
ENGLISH_PIPER_VOICE_MISSING_NOTICE = (
    "İngilizce Piper sesi kurulu değil; Ayarlar > Ses bölümünden indirebilirsin."
)

_PIPER_VOICE_RE = re.compile(
    r"^(?P<lang_family>[a-z]{2})_(?P<lang_region>[A-Z]{2})-"
    r"(?P<voice_name>[a-zA-Z0-9_]+)-(?P<voice_quality>[a-zA-Z0-9_]+)$"
)
_PIPER_STEM_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9._-]{0,127}$")
_PIPER_URL_TEMPLATE = (
    "https://huggingface.co/rhasspy/piper-voices/resolve/main/"
    "{lang_family}/{lang_code}/{voice_name}/{voice_quality}/"
    "{voice_id}{extension}?download=true"
)


@dataclass(frozen=True)
class PiperVoiceSpec:
    """Küratörlü Piper TTS ses paketi tanımı."""

    voice_id: str
    label: str
    onnx_url: str
    json_url: str
    approx_size_mb: int
    onnx_sha256: str | None = None
    json_sha256: str | None = None


def _build_piper_spec(
    voice_id: str,
    label: str,
    approx_size_mb: int,
    *,
    onnx_sha256: str | None = None,
    json_sha256: str | None = None,
) -> PiperVoiceSpec:
    match = _PIPER_VOICE_RE.fullmatch(voice_id)
    if match is None:
        raise ValueError(f"Geçersiz Piper ses kimliği: {voice_id}")
    lang_family = match.group("lang_family")
    lang_code = f"{lang_family}_{match.group('lang_region')}"
    args = {
        "lang_family": lang_family,
        "lang_code": lang_code,
        "voice_name": match.group("voice_name"),
        "voice_quality": match.group("voice_quality"),
        "voice_id": voice_id,
    }
    return PiperVoiceSpec(
        voice_id=voice_id,
        label=label,
        onnx_url=_PIPER_URL_TEMPLATE.format(extension=".onnx", **args),
        json_url=_PIPER_URL_TEMPLATE.format(extension=".onnx.json", **args),
        approx_size_mb=approx_size_mb,
        onnx_sha256=onnx_sha256,
        json_sha256=json_sha256,
    )


PIPER_VOICE_CATALOG: dict[str, PiperVoiceSpec] = {
    "tr_TR-dfki-medium": _build_piper_spec(
        "tr_TR-dfki-medium",
        "Türkçe · DFKI Medium",
        63,
        onnx_sha256="2844717f524ab965d3fe86e60562cbb601d3e456836efcc2196cc3a14112a8fb",
        json_sha256="13ebd7810f1b61b5027583cf3131a0a233b6ea81c38f2200ebc4ff41c3cca039",
    ),
    "en_US-lessac-medium": _build_piper_spec(
        "en_US-lessac-medium",
        "English (US) · Lessac Medium",
        63,
        onnx_sha256="5efe09e69902187827af646e1a6e9d269dee769f9877d17b16b1b46eeaaf019f",
        json_sha256="efe19c417bed055f2d69908248c6ba650fa135bc868b0e6abb3da181dab690a0",
    ),
    "en_GB-alba-medium": _build_piper_spec(
        "en_GB-alba-medium",
        "English (UK) · Alba Medium",
        63,
        onnx_sha256="1f9da809b6da1ef4190bb5dd6cce4f4af803274539e9cf9e0693085150bac3d7",
        json_sha256="ed4b1f015a8aae5eb26d4bdeed7b712c660f5698a0dd954aa6df9c8be60b900b",
    ),
}


def _validate_downloaded_payload(
    filename: str, data: bytes, expected_sha256: str | None
) -> None:
    if not data:
        raise ValueError(f"İndirilen dosya boş: {filename}")
    actual = hashlib.sha256(data).hexdigest()
    if expected_sha256 and actual.lower() != expected_sha256.lower():
        raise ValueError(
            f"SHA-256 doğrulaması başarısız ({filename}): {actual[:12]}…"
        )


def _validate_piper_voice_stem(stem: str) -> str:
    cleaned = stem.strip()
    if not cleaned or ".." in cleaned or _PIPER_STEM_RE.fullmatch(cleaned) is None:
        raise ValueError(f"Geçersiz Piper ses dosya adı: {stem!r}")
    return cleaned


def _validate_piper_config_json(raw_bytes: bytes) -> dict[str, Any]:
    try:
        parsed = json.loads(raw_bytes.decode("utf-8"))
    except (UnicodeError, json.JSONDecodeError) as exc:
        raise ValueError("Piper yapılandırması geçerli JSON değil.") from exc
    if not isinstance(parsed, dict):
        raise ValueError("Piper yapılandırması JSON nesnesi olmalı.")
    audio = parsed.get("audio")
    if not isinstance(audio, dict):
        raise ValueError("Piper yapılandırmasında audio bölümü eksik.")
    sample_rate = audio.get("sample_rate")
    if isinstance(sample_rate, bool) or not isinstance(sample_rate, int) or sample_rate <= 0:
        raise ValueError("Piper yapılandırmasında geçerli audio.sample_rate bulunamadı.")
    return parsed


def build_piper_voice_spec(voice_id: str) -> PiperVoiceSpec:
    """Küratörlü veya resmi bir Piper ses kimliği için indirme tanımını döndürür."""
    cleaned = voice_id.strip()
    if cleaned in PIPER_VOICE_CATALOG:
        return PIPER_VOICE_CATALOG[cleaned]
    return _build_piper_spec(cleaned, cleaned, 0)


def is_shipped_turkish_piper_default(
    piper_voice: str, piper_model: Path | None
) -> bool:
    """Piper seçimi paketle gelen Türkçe varsayılanıysa True; açık kullanıcı seçiminde False."""
    voice_id = piper_voice.strip()
    if voice_id and voice_id != SHIPPED_DEFAULT_PIPER_VOICE:
        return False
    return not (piper_model is not None and piper_model.stem != SHIPPED_DEFAULT_PIPER_VOICE)


def piper_voice_search_dirs(
    configured_model: Path | None = None,
    *,
    config_path: Path | None = None,
    state_dir: Path | None = None,
    extra_dirs: Sequence[Path] = (),
) -> list[Path]:
    """Kurulu Piper .onnx/.onnx.json çiftlerinin aranacağı tekilleştirilmiş klasörler."""
    candidates: list[Path] = list(extra_dirs)
    if configured_model is not None:
        candidates.append(configured_model.parent)
    if config_path is not None:
        candidates.extend([config_path.parent / "models", config_path.parent.parent / "models"])
    if state_dir is not None:
        candidates.extend([state_dir.parent / "models", state_dir.parent.parent / "models"])
    unique: list[Path] = []
    seen: set[Path] = set()
    for directory in candidates:
        key = directory
        with contextlib.suppress(OSError):
            key = directory.resolve()
        if key not in seen:
            seen.add(key)
            unique.append(directory)
    return unique


def find_installed_english_piper_voice(
    search_dirs: Sequence[Path],
) -> tuple[str, Path, Path] | None:
    """Katalogdaki İngilizce Piper seslerinden diskte kurulu ilk çifti döndürür; asla indirmez."""
    for voice_id in CURATED_PIPER_VOICES:
        if not voice_id.startswith("en_"):
            continue
        for directory in search_dirs:
            if not directory.is_dir():
                continue
            onnx_path = directory / f"{voice_id}.onnx"
            json_path = Path(f"{onnx_path}.json")
            if onnx_path.is_file() and json_path.is_file():
                return voice_id, onnx_path, json_path
    return None


def resolve_english_stt_language(stt_language: str, *, explicitly_set: bool) -> str:
    """İngilizce kipte Türkçe-öncelikli varsayılan STT dilini 'en' yapar; açık seçimi korur."""
    if stt_language == "tr_en":
        return "en"
    if stt_language == "tr" and not explicitly_set:
        return "en"
    return stt_language


def _atomic_write_piper_pair(
    onnx_dest: Path,
    json_dest: Path,
    write_onnx_part: Callable[[Path], Any],
    write_json_part: Callable[[Path], Any],
) -> None:
    """ONNX ve JSON hedeflerini geçici parçalar ve yedek geri alma ile atomik yazar."""
    onnx_dest.parent.mkdir(parents=True, exist_ok=True)
    json_part = json_dest.with_name(f"{json_dest.name}.part")
    onnx_part = onnx_dest.with_name(f"{onnx_dest.name}.part")
    json_bak = json_dest.with_name(f"{json_dest.name}.bak")
    had_json = json_dest.is_file()
    try:
        write_json_part(json_part)
        write_onnx_part(onnx_part)
        if had_json:
            shutil.copyfile(json_dest, json_bak)
        os.replace(json_part, json_dest)
        try:
            os.replace(onnx_part, onnx_dest)
        except OSError:
            if had_json and json_bak.is_file():
                with contextlib.suppress(OSError):
                    os.replace(json_bak, json_dest)
            elif not had_json:
                with contextlib.suppress(OSError):
                    json_dest.unlink(missing_ok=True)
            raise
    finally:
        for tmp_file in (json_part, onnx_part, json_bak):
            with contextlib.suppress(OSError):
                tmp_file.unlink(missing_ok=True)


def _write_verified_piper_pair(
    onnx_dest: Path,
    onnx_bytes: bytes,
    expected_onnx_sha256: str | None,
    json_dest: Path,
    json_bytes: bytes,
    expected_json_sha256: str | None,
) -> None:
    """ONNX ve JSON yüklerini önce doğrular, sonra iki aşamada atomik yazar."""
    _validate_downloaded_payload(json_dest.name, json_bytes, expected_json_sha256)
    _validate_piper_config_json(json_bytes)
    _validate_downloaded_payload(onnx_dest.name, onnx_bytes, expected_onnx_sha256)
    _atomic_write_piper_pair(
        onnx_dest,
        json_dest,
        lambda p: p.write_bytes(onnx_bytes),
        lambda p: p.write_bytes(json_bytes),
    )
