"""Yerel artemis-4b ve artemis-vlm-4b: GGUF indirme, SHA-256 doğrulama, Ollama kurulumu."""

from __future__ import annotations

import contextlib
import hashlib
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import httpx
import yaml

from artemis.config.paths import local_models_dir
from artemis.config.settings import Settings, load_settings
from artemis.i18n import t
from artemis.tools.platform import child_environment

ARTEMIS_4B_MODEL_NAME = "artemis-4b"
ARTEMIS_4B_REPO = "ArtemisUmut/artemis-4b-GGUF"
ARTEMIS_4B_FILENAME = "artemis-4b-ft38.Q4_K_M.gguf"
ARTEMIS_4B_URL = f"https://huggingface.co/{ARTEMIS_4B_REPO}/resolve/main/{ARTEMIS_4B_FILENAME}"
ARTEMIS_4B_SHA256 = (
    "ddab97725f976f044948410f85ac2fb055097ab649c3cfb1902d0a96f49427b1"  # ft38
)
ARTEMIS_4B_SIZE_BYTES = 2_497_281_120
ARTEMIS_4B_MAX_BYTES = 4 * 1024**3
# Ekranı kullanan görsel model (ft2). İkinci dosya görüntü kodlayıcıdır; ikisi de gerekir.
ARTEMIS_VLM_4B_MODEL_NAME = "artemis-vlm-4b"
ARTEMIS_VLM_4B_REPO = "ArtemisUmut/artemis-vlm-4b-GGUF"
ARTEMIS_VLM_4B_FILES = (  # ad, SHA-256, bayt
    (
        "artemis-vlm-4b-ft2.Q4_K_M.gguf",
        "4ca9ca2812454d1074dcd875b964b15bfec21a00855b44354891cd6d79c6f07c",
        2_497_289_280,
    ),
    (
        "mmproj-artemis-vlm-4b.F16.gguf",
        "b27607533814a65282bc07c22fdb65ec9ff654b213319fe921c82c9b558d03c8",
        836_180_192,
    ),
)
OLLAMA_DEFAULT_BASE_URL = "http://127.0.0.1:11434"

_ALLOWED_HF_HOSTS = ("huggingface.co", "hf.co")
_LOCAL_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})
_OLLAMA_START_LOCK = threading.Lock()
_CHUNK_BYTES = 1024 * 1024
_OLLAMA_CREATE_POLL_SECONDS = 0.2
_OLLAMA_CREATE_TIMEOUT_SECONDS = 600.0
_OLLAMA_STOP_GRACE_SECONDS = 5.0
_MODELFILE_FROM_SHA256_RE = re.compile(
    r'^\s*FROM\s+(?:["\']?(?:.*[/\\])?)sha256[-:]([0-9a-fA-F]{64})["\']?\s*$',
    re.IGNORECASE,
)

ProgressFn = Callable[[int, int | None], None]
CancelFn = Callable[[], bool]
PhaseFn = Callable[[str], None]


def _require_https_hf_request(request: httpx.Request) -> None:
    """Yalnız HTTPS ve izinli Hugging Face alan adlarına giden isteklere izin verir."""
    if request.url.scheme != "https":
        raise ValueError("Yalnız HTTPS adresleri indirilebilir (yönlendirme reddedildi).")
    host = (request.url.host or "").lower().rstrip(".")
    if not any(host == allowed or host.endswith("." + allowed) for allowed in _ALLOWED_HF_HOSTS):
        raise ValueError(f"İndirme bu sunucuya yönlendirilemez: {host}")


def _format_origin(url: str) -> str | None:
    try:
        parsed = urlsplit(url.strip())
        port = parsed.port
    except ValueError:
        return None
    if parsed.scheme not in {"http", "https"} or parsed.username or parsed.password:
        return None
    host = (parsed.hostname or "").lower()
    if not host:
        return None
    netloc_host = f"[{host}]" if ":" in host else host
    return f"{parsed.scheme}://{netloc_host}:{port}" if port is not None else f"{parsed.scheme}://{netloc_host}"


def is_local_ollama_url(url: str) -> bool:
    """Adres yerel Ollama varsayılan portunu (11434) HTTP ile gösteriyorsa True döner."""
    try:
        parsed = urlsplit(url.strip())
        port = parsed.port
    except ValueError:
        return False
    if parsed.scheme != "http" or parsed.username or parsed.password:
        return False
    host = (parsed.hostname or "").lower()
    return host in _LOCAL_HOSTS and port == 11434


def _local_ollama_origin(url: str) -> str | None:
    if not is_local_ollama_url(url):
        return None
    return _format_origin(url)


def _ollama_environment() -> dict[str, str]:
    """Ollama'ya sağlayıcı/bot sırları gitmez (#88); yalnız OS değişkenleri ve kullanıcının
    `OLLAMA_*` ayarları (model klasörü, adres, bağlam) geçer. Adı sır gibi duran `OLLAMA_*`
    değişkeni de geçmez."""
    env = child_environment()
    for name, value in os.environ.items():
        upper = name.upper()
        if upper.startswith("OLLAMA_") and not any(
            word in upper for word in ("KEY", "TOKEN", "SECRET", "PASSWORD")
        ):
            env[name] = value
    return env


def is_ollama_running(base_url: str = OLLAMA_DEFAULT_BASE_URL, timeout: float = 1.0) -> bool:
    """Ollama sunucusu `/api/tags` yanıtı 200 veriyorsa True döner."""
    origin = _format_origin(base_url)
    if origin is None:
        return False
    try:
        response = httpx.get(f"{origin}/api/tags", timeout=timeout, follow_redirects=False)
    except httpx.HTTPError:
        return False
    return response.status_code == 200


def find_ollama_executable() -> Path | None:
    """Kurulu `ollama` ikilisini PATH ve standart Windows kurulum yollarında arar."""
    found = shutil.which("ollama")
    if found:
        return Path(found)
    if sys.platform == "win32":
        candidates: list[Path] = []
        localappdata = os.environ.get("LOCALAPPDATA")
        if localappdata:
            candidates.append(Path(localappdata) / "Programs" / "Ollama" / "ollama.exe")
        candidates.append(Path.home() / "AppData" / "Local" / "Programs" / "Ollama" / "ollama.exe")
        program_files = os.environ.get("PROGRAMFILES")
        if program_files:
            candidates.append(Path(program_files) / "Ollama" / "ollama.exe")
        candidates.append(Path(r"C:\Program Files\Ollama\ollama.exe"))
        for candidate in candidates:
            if candidate.is_file():
                return candidate
    return None


def ensure_ollama_running(
    base_url: str = OLLAMA_DEFAULT_BASE_URL, timeout_s: float = 8.0
) -> bool:
    """Yerel Ollama çalışmıyorsa arka planda `ollama serve` başlatır ve hazır olmasını bekler."""
    origin = _local_ollama_origin(base_url)
    if origin is None:
        return False
    if is_ollama_running(origin):
        return True
    with _OLLAMA_START_LOCK:
        if is_ollama_running(origin):
            return True
        exe = find_ollama_executable()
        if exe is None:
            return False
        spawn_kwargs: dict[str, Any] = (
            # DETACHED_PROCESS eklenmez: CREATE_NO_WINDOW'u geçersiz kılar, konsolsuz kalan
            # Ollama'nın her alt süreci kendi cmd penceresini açar.
            {"creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0)}
            if os.name == "nt"
            else {"start_new_session": True}
        )
        try:
            subprocess.Popen(
                [str(exe), "serve"],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                env=_ollama_environment(),
                **spawn_kwargs,
            )
        except OSError:
            return False
        deadline = time.monotonic() + max(0.0, timeout_s)
        while True:
            if is_ollama_running(origin):
                return True
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return False
            time.sleep(min(0.25, remaining))


def _extract_modelfile_gguf_sha256(modelfile: str) -> str | None:
    """Ollama `/api/show` Modelfile içeriğindeki `FROM .../sha256-<hex>` özetini çıkarır."""
    for line in modelfile.splitlines():
        match = _MODELFILE_FROM_SHA256_RE.match(line)
        if match is not None:
            return match.group(1).lower()
    return None


def is_artemis_4b_up_to_date(base_url: str = OLLAMA_DEFAULT_BASE_URL) -> bool | None:
    """Yerel Ollama'daki `artemis-4b` GGUF özetini `ARTEMIS_4B_SHA256` ile karşılaştırır.

    Eşleşirse `True`, farklı bir GGUF özetiyse `False`, ağ/Ollama/ayrıştırma hatasında veya
    yerel olmayan adreste bilinmiyor anlamında `None` döner (hata eski sürüm sayılmaz).
    """
    origin = _local_ollama_origin(base_url)
    if origin is None:
        return None
    try:
        response = httpx.post(
            f"{origin}/api/show",
            json={"model": ARTEMIS_4B_MODEL_NAME},
            timeout=2.0,
            follow_redirects=False,
        )
        if response.status_code != 200:
            return None
        payload = response.json()
    except (httpx.HTTPError, ValueError):
        return None
    if not isinstance(payload, dict):
        return None
    modelfile = payload.get("modelfile")
    if not isinstance(modelfile, str):
        return None
    installed_sha = _extract_modelfile_gguf_sha256(modelfile)
    if installed_sha is None:
        return None
    return installed_sha == ARTEMIS_4B_SHA256.strip().lower()


def is_artemis_4b_installed_in_ollama(base_url: str = OLLAMA_DEFAULT_BASE_URL) -> bool:
    """Ollama `/api/tags` listesinde `artemis-4b` kayıtlıysa ve güncel olmayan bir GGUF yapısı
    olarak tespit edilmediyse True döner."""
    origin = _format_origin(base_url)
    if origin is None:
        return False
    try:
        response = httpx.get(f"{origin}/api/tags", timeout=2.0, follow_redirects=False)
        if response.status_code != 200:
            return False
        payload = response.json()
    except (httpx.HTTPError, ValueError):
        return False
    models = payload.get("models") if isinstance(payload, dict) else None
    if not isinstance(models, list):
        return False
    expected = {ARTEMIS_4B_MODEL_NAME, f"{ARTEMIS_4B_MODEL_NAME}:latest"}
    for item in models:
        if not isinstance(item, dict):
            continue
        for key in ("name", "model"):
            val = item.get(key)
            if isinstance(val, str) and val.strip() in expected:
                return is_artemis_4b_up_to_date(base_url) is not False
    return False


def _from_line(gguf_path: Path) -> str:
    posix_path = Path(gguf_path).resolve().as_posix()
    if "\n" in posix_path or "\r" in posix_path:
        raise ValueError("Model dosya yolunda geçersiz satır sonu karakteri var.")
    escaped = posix_path.replace("\\", "\\\\").replace('"', '\\"')
    return f'FROM "{escaped}"'


def render_vlm_modelfile(gguf_paths: list[Path]) -> str:
    """`artemis-vlm-4b` için Modelfile; değerler kabul ölçümündekiyle aynıdır."""
    return "\n".join(
        [
            *map(_from_line, gguf_paths),
            'TEMPLATE "{{ .Prompt }}"',
            "RENDERER qwen3-vl-instruct",
            "PARSER qwen3-vl-instruct",
            "PARAMETER temperature 0",
            "PARAMETER top_k 20",
            "PARAMETER top_p 0.95",
            "PARAMETER num_ctx 8192",
            "",
        ]
    )


def render_modelfile(gguf_path: Path) -> str:
    """`artemis-4b` GGUF dosyası için Ollama Modelfile içeriğini üretir."""
    return "\n".join(
        [
            _from_line(gguf_path),
            'TEMPLATE "{{ .Prompt }}"',
            "PARAMETER temperature 0.25",
            "PARAMETER top_p 0.9",
            "PARAMETER num_ctx 6144",
            'PARAMETER stop "<|im_end|>"',
            "",
        ]
    )


def _parse_content_length(value: str | None) -> int | None:
    if not value:
        return None
    stripped = value.strip()
    if not stripped.isdecimal():
        return None
    parsed = int(stripped)
    return parsed if parsed > 0 else None


def _file_sha256(path: Path, *, cancelled: CancelFn | None = None) -> str:
    hasher = hashlib.sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(_CHUNK_BYTES):
            if cancelled is not None and cancelled():
                raise ValueError("Model indirmesi iptal edildi.")
            hasher.update(chunk)
    return hasher.hexdigest().lower()


def download_artemis_4b_gguf(
    dest_dir: Path | None = None,
    *,
    progress: ProgressFn | None = None,
    cancelled: CancelFn | None = None,
) -> Path:
    """`artemis-4b` GGUF dosyasını indirir, SHA-256 ile doğrular ve hedef klasöre yazar."""
    target_dir = (
        Path(dest_dir) if dest_dir is not None else local_models_dir() / ARTEMIS_4B_MODEL_NAME
    )
    return _download_gguf(
        ARTEMIS_4B_URL,
        target_dir / ARTEMIS_4B_FILENAME,
        ARTEMIS_4B_SHA256,
        progress=progress,
        cancelled=cancelled,
    )


def _download_gguf(
    url: str,
    dest_path: Path,
    sha256: str,
    *,
    progress: ProgressFn | None,
    cancelled: CancelFn | None,
) -> Path:
    if cancelled is not None and cancelled():
        raise ValueError("Model indirmesi iptal edildi.")
    target_dir = dest_path.parent
    target_dir.mkdir(parents=True, exist_ok=True)
    expected_sha = sha256.lower()
    if dest_path.is_file() and _file_sha256(dest_path, cancelled=cancelled) == expected_sha:
        if progress is not None:
            size = dest_path.stat().st_size
            progress(size, size)
        return dest_path

    fd, tmp_name = tempfile.mkstemp(
        dir=target_dir, prefix=f".{dest_path.name}.", suffix=".tmp"
    )
    tmp_path = Path(tmp_name)
    hasher = hashlib.sha256()
    downloaded = 0
    try:
        os.close(fd)
        try:
            with (
                httpx.Client(
                    follow_redirects=True,
                    timeout=httpx.Timeout(30.0, read=120.0),
                    event_hooks={"request": [_require_https_hf_request]},
                ) as client,
                client.stream("GET", url) as response,
            ):
                response.raise_for_status()
                total = _parse_content_length(response.headers.get("content-length"))
                if total is not None and total > ARTEMIS_4B_MAX_BYTES:
                    raise OSError("Model dosyası izin verilen boyut sınırını aştı.")
                with tmp_path.open("wb") as handle:
                    for chunk in response.iter_bytes(_CHUNK_BYTES):
                        if cancelled is not None and cancelled():
                            raise ValueError("Model indirmesi iptal edildi.")
                        if not chunk:
                            continue
                        downloaded += len(chunk)
                        if downloaded > ARTEMIS_4B_MAX_BYTES:
                            raise OSError("Model dosyası izin verilen boyut sınırını aştı.")
                        handle.write(chunk)
                        hasher.update(chunk)
                        if progress is not None:
                            progress(downloaded, total)
        except httpx.HTTPError as exc:
            raise OSError(f"Model indirilemedi (ağ hatası): {type(exc).__name__}") from exc

        actual = hasher.hexdigest().lower()
        if actual != expected_sha:
            raise ValueError("İndirilen model dosyasının SHA-256 doğrulaması başarısız.")
        os.replace(tmp_path, dest_path)
        return dest_path
    except BaseException:
        with contextlib.suppress(OSError):
            tmp_path.unlink(missing_ok=True)
        raise


def _terminate_process(
    proc: subprocess.Popen[Any], grace_s: float = _OLLAMA_STOP_GRACE_SECONDS
) -> None:
    """Alt süreci nazikçe sonlandırır, kısa süre içinde çıkmazsa zorla kapatır."""
    with contextlib.suppress(OSError):
        proc.terminate()
    try:
        proc.wait(timeout=grace_s)
    except subprocess.TimeoutExpired:
        with contextlib.suppress(OSError):
            proc.kill()
        with contextlib.suppress(OSError, subprocess.TimeoutExpired):
            proc.wait(timeout=grace_s)


def install_artemis_4b(
    dest_dir: Path | None = None,
    *,
    base_url: str = OLLAMA_DEFAULT_BASE_URL,
    progress: ProgressFn | None = None,
    cancelled: CancelFn | None = None,
    status: PhaseFn | None = None,
) -> Path:
    """`artemis-4b` modelini indirir, Ollama'yı başlatır ve `ollama create` ile kaydeder."""
    if cancelled is not None and cancelled():
        raise ValueError("Kurulum iptal edildi.")
    if status is not None:
        status(t("Model indiriliyor..."))
    gguf_path = download_artemis_4b_gguf(dest_dir, progress=progress, cancelled=cancelled)
    _create_in_ollama(
        ARTEMIS_4B_MODEL_NAME, gguf_path.parent, render_modelfile(gguf_path),
        base_url=base_url, cancelled=cancelled, status=status,
    )
    return gguf_path


def install_artemis_vlm_4b(
    dest_dir: Path | None = None,
    *,
    base_url: str = OLLAMA_DEFAULT_BASE_URL,
    progress: ProgressFn | None = None,
    cancelled: CancelFn | None = None,
    status: PhaseFn | None = None,
) -> Path:
    """`artemis-vlm-4b` modelinin iki dosyasını indirir ve `ollama create` ile kaydeder."""
    target_dir = (
        Path(dest_dir) if dest_dir is not None else local_models_dir() / ARTEMIS_VLM_4B_MODEL_NAME
    )
    if status is not None:
        status(t("Model indiriliyor..."))
    total = sum(size for _name, _sha, size in ARTEMIS_VLM_4B_FILES)
    before = 0
    paths: list[Path] = []
    for filename, sha256, size in ARTEMIS_VLM_4B_FILES:

        def report(done: int, _file_total: int | None, before: int = before) -> None:
            if progress is not None:
                progress(before + done, total)

        url = f"https://huggingface.co/{ARTEMIS_VLM_4B_REPO}/resolve/main/{filename}"
        paths.append(
            _download_gguf(
                url, target_dir / filename, sha256, progress=report, cancelled=cancelled
            )
        )
        before += size
    _create_in_ollama(
        ARTEMIS_VLM_4B_MODEL_NAME, target_dir, render_vlm_modelfile(paths),
        base_url=base_url, cancelled=cancelled, status=status,
    )
    return paths[0]


def _create_in_ollama(
    name: str,
    model_dir: Path,
    modelfile: str,
    *,
    base_url: str,
    cancelled: CancelFn | None,
    status: PhaseFn | None,
) -> None:
    if cancelled is not None and cancelled():
        raise ValueError("Kurulum iptal edildi.")
    exe = find_ollama_executable()
    if exe is None:
        raise RuntimeError(
            t("Ollama kurulu değil. İndirmek için: https://ollama.com/download")
        )
    if not ensure_ollama_running(base_url):
        raise RuntimeError(
            t("Ollama başlatılamadı; lütfen Ollama'yı açıp tekrar deneyin.")
        )
    if status is not None:
        status(t("Ollama'ya kaydediliyor..."))
    modelfile_path = model_dir / "Modelfile"
    modelfile_path.write_text(modelfile, encoding="utf-8")
    run_kwargs: dict[str, Any] = (
        {"creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0)} if os.name == "nt" else {}
    )
    proc = subprocess.Popen(
        [str(exe), "create", name, "-f", str(modelfile_path)],
        shell=False,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        env=_ollama_environment(),
        **run_kwargs,
    )
    deadline = time.monotonic() + _OLLAMA_CREATE_TIMEOUT_SECONDS
    terminated = False
    try:
        while True:
            code = proc.poll()
            if code is not None:
                break
            if cancelled is not None and cancelled():
                _terminate_process(proc)
                terminated = True
                raise ValueError("Kurulum iptal edildi.")
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                _terminate_process(proc)
                terminated = True
                raise RuntimeError(t("Ollama model kaydı zaman aşımına uğradı."))
            time.sleep(min(_OLLAMA_CREATE_POLL_SECONDS, remaining))
    except BaseException:
        if not terminated:
            _terminate_process(proc)
        raise
    if code != 0:
        raise RuntimeError(
            t(
                "Ollama modeli kaydedemedi (çıkış kodu {code}). "
                "Boş disk alanını ve Ollama sürümünü kontrol et."
            ).format(code=code)
        )


def register_artemis_vlm_4b_in_config(config_path: Path) -> None:
    """`artemis-vlm-4b` modelini listeye ekler; hiçbir role atamaz (deneysel).

    Kullanıcının aynı adlı kaydı varsa ona dokunulmaz."""
    raw = _load_raw_config(config_path)
    models = raw.get("models")
    if not isinstance(models, dict):
        models = raw["models"] = {}
    if ARTEMIS_VLM_4B_MODEL_NAME in models:
        return
    entry: dict[str, Any] = {
        "provider": "ollama",
        "model": ARTEMIS_VLM_4B_MODEL_NAME,
        "context_window": 8192,
        "input_per_million": "0",
        "output_per_million": "0",
    }
    if not is_local_ollama_url(str(raw.get("ollama_base_url") or OLLAMA_DEFAULT_BASE_URL)):
        # `provider: ollama` kullanıcının başka makinedeki adresine giderdi; model burada kurulu.
        entry.update(provider="openai_compatible", endpoint="ollama")
        _add_local_endpoint(raw)
    models[ARTEMIS_VLM_4B_MODEL_NAME] = entry
    _save_raw_config(config_path, raw)


def _add_local_endpoint(raw: dict[str, Any]) -> None:
    endpoints = raw.get("endpoints")
    if not isinstance(endpoints, dict):
        endpoints = raw["endpoints"] = {}
    endpoints["ollama"] = {"base_url": f"{OLLAMA_DEFAULT_BASE_URL}/v1", "api_key": False}


def _load_raw_config(config_path: Path) -> dict[str, Any]:
    if config_path.exists():
        loaded = yaml.safe_load(config_path.read_text(encoding="utf-8"))
        if isinstance(loaded, dict):
            return loaded
    return {}


def register_artemis_4b_in_config(config_path: Path, *, set_primary: bool = True) -> None:
    """`artemis-4b` modelini ve yerel Ollama ucunu config.yaml dosyasına doğrulanmış yazar."""
    raw = _load_raw_config(config_path)
    _add_local_endpoint(raw)
    models = raw.get("models")
    if not isinstance(models, dict):
        models = {}
        raw["models"] = models
    models[ARTEMIS_4B_MODEL_NAME] = {
        "provider": "openai_compatible",
        "endpoint": "ollama",
        "model": f"{ARTEMIS_4B_MODEL_NAME}:latest",
        "input_per_million": "0",
        "output_per_million": "0",
    }
    if set_primary or not str(raw.get("primary_model") or "").strip():
        raw["primary_model"] = ARTEMIS_4B_MODEL_NAME
    _save_raw_config(config_path, raw)


def _save_raw_config(config_path: Path, raw: dict[str, Any]) -> None:
    Settings.model_validate(raw)
    config_path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary = tempfile.mkstemp(
        prefix=".settings-", suffix=".yaml", dir=config_path.parent
    )
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
            yaml.safe_dump(raw, stream, allow_unicode=True, sort_keys=False)
        load_settings(Path(temporary))
        os.replace(temporary, config_path)
    finally:
        Path(temporary).unlink(missing_ok=True)


def local_ollama_startup_url(config_path: Path) -> str | None:
    """Bir rolde (beyin, zor işler, bilgisayar, yedek) yerel Ollama modeli varsa açılışta
    uyandırılacak adresi döner. Yalnız listede duran model Ollama'yı açtırmaz: kullanıcı onu
    seçmedi, boşuna süreç ve bellek harcanır."""
    try:
        settings = load_settings(config_path)
    except (OSError, ValueError, yaml.YAMLError):
        return None
    computer = settings.computer_use
    roles = (
        settings.primary_model, settings.hard_model, settings.fallback_model,
        computer.model, computer.planner_model, *computer.fallback_models,
    )
    for alias in roles:
        model = settings.models.get(alias or "")
        if model is None:
            continue
        if model.provider == "ollama" and is_local_ollama_url(str(settings.ollama_base_url)):
            return str(settings.ollama_base_url)
        if model.endpoint:
            endpoint = settings.endpoints.get(model.endpoint)
            if endpoint is not None and is_local_ollama_url(endpoint.base_url):
                return endpoint.base_url
    return None
