"""Kullanıcı başına config ve paketlenmiş örnek dosya yolları (ADR 0075)."""

import contextlib
import logging
import os
import re
import sys
import tempfile
from collections.abc import Mapping
from pathlib import Path

logger = logging.getLogger(__name__)


def user_config_dir(
    env: Mapping[str, str] | None = None,
    home: Path | None = None,
    windows: bool | None = None,
) -> Path:
    """Paketlenmiş kurulumda config ve göreli durum dosyalarının tutulduğu kullanıcı klasörü."""
    actual_env = os.environ if env is None else env
    actual_home = Path.home() if home is None else Path(home)
    is_windows = (sys.platform == "win32") if windows is None else windows
    if is_windows:
        appdata = actual_env.get("APPDATA")
        base = Path(appdata) if appdata else actual_home / "AppData" / "Roaming"
        return base / "Artemis"
    xdg = actual_env.get("XDG_CONFIG_HOME")
    base = Path(xdg) if xdg else actual_home / ".config"
    return base / "artemis"


def ema_addon_dir(
    env: Mapping[str, str] | None = None,
    home: Path | None = None,
    windows: bool | None = None,
) -> Path:
    """İsteğe bağlı EMA ses motoru yan süreç eklentisinin kurulduğu klasör (ADR 0091)."""
    actual_env = os.environ if env is None else env
    actual_home = Path.home() if home is None else Path(home)
    is_windows = (sys.platform == "win32") if windows is None else windows
    if is_windows:
        localappdata = actual_env.get("LOCALAPPDATA")
        base = Path(localappdata) if localappdata else actual_home / "AppData" / "Local"
        return base / "Artemis" / "engines" / "ema"
    xdg_data = actual_env.get("XDG_DATA_HOME")
    base = Path(xdg_data) if xdg_data else actual_home / ".local" / "share"
    return base / "artemis" / "engines" / "ema"


def local_models_dir(
    env: Mapping[str, str] | None = None,
    home: Path | None = None,
    windows: bool | None = None,
) -> Path:
    """Yerel GGUF model dosyalarının indirildiği kullanıcı klasörü."""
    actual_env = os.environ if env is None else env
    actual_home = Path.home() if home is None else Path(home)
    is_windows = (sys.platform == "win32") if windows is None else windows
    if is_windows:
        localappdata = actual_env.get("LOCALAPPDATA")
        base = Path(localappdata) if localappdata else actual_home / "AppData" / "Local"
        return base / "Artemis" / "models"
    xdg_data = actual_env.get("XDG_DATA_HOME")
    base = Path(xdg_data) if xdg_data else actual_home / ".local" / "share"
    return base / "artemis" / "models"


def ema_sidecar_executable(
    addon_dir: Path | None = None,
    *,
    env: Mapping[str, str] | None = None,
    home: Path | None = None,
    windows: bool | None = None,
) -> Path:
    """EMA ses motoru yan süreç yürütülebilir dosya yolu (Windows `.exe`, diğerleri ikili)."""
    is_windows = (sys.platform == "win32") if windows is None else windows
    base = (
        ema_addon_dir(env=env, home=home, windows=is_windows)
        if addon_dir is None
        else Path(addon_dir)
    )
    return base / ("artemis-ema.exe" if is_windows else "artemis-ema")


def ema_addon_version_file(
    addon_dir: Path | None = None,
    *,
    env: Mapping[str, str] | None = None,
    home: Path | None = None,
    windows: bool | None = None,
) -> Path:
    """Kurulu EMA eklentisinin sürüm işaretçisi yolu (`ema_addon_dir()` dışında kardeş dosya).

    Ağaç özeti (`tree_digest`) eklenti klasörü altındaki her dosyayı kapsadığı için işaretçi
    klasörün içine değil, üst klasörüne (`<ad>.version`) yazılır.
    """
    base = (
        ema_addon_dir(env=env, home=home, windows=windows)
        if addon_dir is None
        else Path(addon_dir)
    )
    name = base.name or "ema"
    return base.parent / f"{name}.version"


def ema_addon_size_file(
    addon_dir: Path | None = None,
    *,
    env: Mapping[str, str] | None = None,
    home: Path | None = None,
    windows: bool | None = None,
) -> Path:
    """Kurulu EMA eklentisinin disk boyutu önbellek dosyası (`<ad>.size`, ağaç dışı).

    Neden: ~680 MB / binlerce dosyalık eklenti ağacını her Ayarlar yenilemesinde baştan
    yürümek saniyeler sürer; önbellek `tree_digest` kapsamına girmemesi için kardeş dosyadır.
    """
    base = (
        ema_addon_dir(env=env, home=home, windows=windows)
        if addon_dir is None
        else Path(addon_dir)
    )
    name = base.name or "ema"
    return base.parent / f"{name}.size"


def bundled_example_config() -> Path:
    """Depo kökündeki veya dondurulmuş paketin içindeki `config.example.yaml` yolu."""
    if getattr(sys, "frozen", False):
        meipass = getattr(sys, "_MEIPASS", None)
        if meipass is not None:
            return Path(meipass) / "config" / "config.example.yaml"
    return Path(__file__).resolve().parents[2] / "config" / "config.example.yaml"


def default_config_path(
    cwd: Path | None = None,
    *,
    env: Mapping[str, str] | None = None,
    home: Path | None = None,
    windows: bool | None = None,
    frozen: bool | None = None,
) -> Path:
    """Depo içinden çalışırken `./config/config.yaml`, değilse kullanıcı config yolu.

    Paketli uygulamada çalışma dizini hiç denenmez: kötü niyetli bir klasörden açılan Artemis
    oradaki config'i (ör. MCP sunucu komutu) yükleyip çalıştırabilirdi (2026-11-18)."""
    is_frozen = bool(getattr(sys, "frozen", False)) if frozen is None else frozen
    local = (
        Path("config") / "config.yaml"
        if cwd is None
        else Path(cwd) / "config" / "config.yaml"
    )
    if not is_frozen and local.exists():
        return local
    return user_config_dir(env=env, home=home, windows=windows) / "config.yaml"


def _is_user_config(
    path: Path, env: Mapping[str, str] | None, home: Path | None, windows: bool | None
) -> bool:
    return path.parent == user_config_dir(env=env, home=home, windows=windows)


def ensure_config(
    path: Path,
    *,
    env: Mapping[str, str] | None = None,
    home: Path | None = None,
    windows: bool | None = None,
) -> bool:
    """Hedef config yoksa örnek dosyayı kopyalar; var olan dosyanın üzerine asla yazmaz.

    Kullanıcı klasörüne kopyalanırken `../models/` → `models/` olur: indirici modelleri
    `<config klasörü>/models` altına kaydeder; `../models` burada yanlış yeri gösterirdi."""
    if path.exists():
        return False
    example = bundled_example_config()
    if not example.is_file():
        raise FileNotFoundError(f"Örnek ayar dosyası bulunamadı: {example}")
    path.parent.mkdir(parents=True, exist_ok=True)
    # Önce geçici dosyaya tam kopya, sonra üzerine yazmayan bağla yerine koyma: kopya yarıda
    # kesilirse 0 baytlık config kalıp sonraki açılışta "var" sayılmaz.
    fd, temp_name = tempfile.mkstemp(
        dir=path.parent, prefix=f".{path.name}.", suffix=".tmp"
    )
    os.close(fd)
    temp = Path(temp_name)
    try:
        data = example.read_bytes()
        if _is_user_config(path, env, home, windows):
            data = data.replace(b"../models/", b"models/")
        temp.write_bytes(data)
        try:
            os.link(temp, path)
        except FileExistsError:
            return False
        except OSError:
            # FAT32/exFAT gibi sabit bağ desteklemeyen dosya sistemlerinde 'xb' ile
            # atomik oluşturmaya düş; yarım kalan dosyayı bırakmamak için hatada sil.
            try:
                with path.open("xb") as out:
                    out.write(data)
            except FileExistsError:
                return False
            except OSError:
                with contextlib.suppress(OSError):
                    path.unlink()
                raise
    finally:
        temp.unlink(missing_ok=True)
    return True


_LEGACY_MODEL_LINE = re.compile(r"^(\s*[A-Za-z_][\w-]*:\s*[\"']?)\.\./models/")


def repair_user_model_paths(
    path: Path,
    *,
    env: Mapping[str, str] | None = None,
    home: Path | None = None,
    windows: bool | None = None,
) -> bool:
    """Eski kurulumların `../models/` değerlerini `models/` yapar (yalnız kullanıcı config'i).

    Eski kopya `%APPDATA%/models` klasörünü gösteriyordu; indirici `Artemis/models` kullanır.
    Yalnız `../models` yoksa ve `models` varsa dokunulur; yorum ve diğer satırlar korunur."""
    if not path.is_file() or not _is_user_config(path, env, home, windows):
        return False
    if (path.parent.parent / "models").exists() or not (path.parent / "models").is_dir():
        return False
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return False
    lines = text.splitlines(keepends=True)
    fixed = [_LEGACY_MODEL_LINE.sub(r"\g<1>models/", line) for line in lines]
    if fixed == lines:
        return False
    backup = path.with_name(path.name + ".bak-models")
    try:
        if not backup.exists():
            backup.write_bytes(path.read_bytes())
        fd, temp_name = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
        os.close(fd)
        temp = Path(temp_name)
        try:
            temp.write_bytes("".join(fixed).encode("utf-8"))
            os.replace(temp, path)
        finally:
            temp.unlink(missing_ok=True)
    except OSError:
        logger.warning("Model yolları onarılamadı (config yazılamadı).")
        return False
    logger.info("Config model yolları models/ olarak onarıldı; yedek: %s", backup.name)
    return True
