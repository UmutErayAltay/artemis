"""Bağımsız güncelleyici süreci (ADR 0094 1. aşama).

Uygulama, bu tek dosyalık çalıştırılabilir dosyayı geçici klasöre kopyalayarak başlatır
ve kendisi kapanır. Güncelleyici bekleyen süreci izler, hazırlık ağacını kurulumla
değiştirir, yeni sürümü kısaca doğrular ve gerekirse yedeği geri yükler.
"""

from __future__ import annotations

import argparse
import ctypes
import importlib
import os
import re
import shutil
import subprocess
import sys
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Protocol

from artemis import update_delta

_VERSION_RE: re.Pattern[str] = re.compile(r"^\d+(\.\d+)*$")
_SYNCHRONIZE: int = 0x00100000
_WAIT_TIMEOUT: int = 0x102
_POLL_INTERVAL_SECONDS: float = 0.5
_SWAP_RETRY_INTERVAL_SECONDS: float = 1.0
_UNINSTALL_SUBKEY: str = (
    r"Software\Microsoft\Windows\CurrentVersion\Uninstall"
    r"\{8D6D4A7E-4D1B-4C9A-9D5F-3B2E7A1C6F04}_is1"
)
# PyInstaller çalışma zamanı değişkenleri: yeni onefile sürecine sızarsa eski sürümün geçici
# klasörünü kullanmaya çalışır; kullanıcı ortamının geri kalanı korunur.
_PYINSTALLER_ENV_PREFIXES: tuple[str, ...] = ("_PYI", "_MEIPASS", "PYI_")


class LaunchedProcess(Protocol):
    """Başlatılan sürecin çıkış kodunu yoklama arabirimi."""

    def poll(self) -> int | None:
        """Süreç sürüyorsa None, bittiyse çıkış kodunu döndürür."""
        ...


@dataclass(frozen=True)
class UpdaterOptions:
    """Güncelleyicinin tek çalışmadaki girdileri."""

    install_dir: Path
    staging_dir: Path
    backup_dir: Path
    failed_dir: Path
    wait_pid: int
    new_version: str
    exe_name: str = "Artemis.exe"
    wait_timeout: float = 60.0
    health_seconds: float = 20.0
    log_path: Path | None = None


@dataclass(frozen=True)
class UpdaterDeps:
    """Testlerde değiştirilebilen gerçek veya sahte bağımlılıklar."""

    pid_alive: Callable[[int], bool]
    launch: Callable[[Path], LaunchedProcess]
    sleep: Callable[[float], None]
    monotonic: Callable[[], float]
    set_display_version: Callable[[str], None]


def _append_log(log_path: Path | None, message: str) -> None:
    """ISO zaman damgasıyla tek satır kaydeder; OSError yok sayılır."""
    if log_path is None:
        return
    timestamp = datetime.now(UTC).isoformat(timespec="seconds")
    try:
        with log_path.open("a", encoding="utf-8") as stream:
            stream.write(f"{timestamp} {message}\n")
    except OSError:
        return


def _validation_error(options: UpdaterOptions) -> str | None:
    """Kurulum değiştirilmeden önce girdilerin güvenliğini denetler."""
    if not options.install_dir.is_dir():
        return f"Kurulum klasörü bulunamadı: {options.install_dir}"
    if not options.staging_dir.is_dir():
        return f"Hazırlık klasörü bulunamadı: {options.staging_dir}"
    if not (options.staging_dir / options.exe_name).is_file():
        return f"Hazırlık içinde yürütülebilir dosya bulunamadı: {options.exe_name}"
    if options.backup_dir.exists() or options.backup_dir.is_symlink():
        return f"Yedek klasörü zaten var: {options.backup_dir}"
    if options.failed_dir.exists() or options.failed_dir.is_symlink():
        return f"Başarısız klasörü zaten var: {options.failed_dir}"
    parent = options.install_dir.parent
    for directory in (options.staging_dir, options.backup_dir, options.failed_dir):
        if directory.parent != parent:
            return (
                "Klasörler kurulumla aynı üst klasörü paylaşmıyor; "
                f"aynı birimde olmalıdır: {directory}"
            )
    return None


def _is_permission_error(error: update_delta.DeltaError) -> bool:
    """DeltaError açıkça bir PermissionError'dan kaynaklanmış mı denetler."""
    cause = error.__cause__
    if cause is not None:
        return isinstance(cause, PermissionError)
    return isinstance(error.__context__, PermissionError)


def _pid_alive_windows(pid: int) -> bool:
    """Windows'ta süreci SYNCHRONIZE bekleme ile yoklar."""
    windll: Any = getattr(ctypes, "windll", None)
    if windll is None:
        return False
    kernel32 = windll.kernel32
    kernel32.OpenProcess.argtypes = [ctypes.c_ulong, ctypes.c_bool, ctypes.c_ulong]
    kernel32.OpenProcess.restype = ctypes.c_void_p
    kernel32.WaitForSingleObject.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
    kernel32.WaitForSingleObject.restype = ctypes.c_ulong
    kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
    kernel32.CloseHandle.restype = ctypes.c_bool
    handle = kernel32.OpenProcess(_SYNCHRONIZE, False, pid)
    if not handle:
        return False
    try:
        return int(kernel32.WaitForSingleObject(handle, 0)) == _WAIT_TIMEOUT
    finally:
        kernel32.CloseHandle(handle)


def _pid_alive(pid: int) -> bool:
    """Sürecin hâlâ çalıştığını platforma uygun biçimde bildirir."""
    if sys.platform == "win32":
        return _pid_alive_windows(pid)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OverflowError:
        return False
    return True


def restart_env() -> dict[str, str]:
    """Yeniden başlatılan uygulamaya kullanıcı ortamını (API anahtarları, token'lar) korur.

    Güncelleyici uygulamanın ortamını zaten devralmıştır; daraltmak yalnız güncellemeden sonra
    ortamdaki anahtarların sessizce kaybolmasına yol açıyordu. Yalnız PyInstaller'ın kendi
    iç değişkenleri çıkarılır.
    """
    return {
        key: value
        for key, value in os.environ.items()
        if not key.upper().startswith(_PYINSTALLER_ENV_PREFIXES)
    }


def _launch(exe: Path) -> subprocess.Popen[bytes]:
    """Uygulamayı ayrık biçimde, kullanıcı ortamıyla başlatır."""
    creationflags = 0
    if sys.platform == "win32":
        detached_process = int(getattr(subprocess, "DETACHED_PROCESS", 0) or 0)
        new_process_group = int(getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0) or 0)
        creationflags = detached_process | new_process_group
    return subprocess.Popen(
        [str(exe)],
        cwd=str(exe.parent),
        close_fds=True,
        env=restart_env(),
        creationflags=creationflags,
    )


def _set_display_version(version: str) -> None:
    """Kayıt defterindeki görüntülenen sürümü anahtar varsa günceller."""
    if sys.platform != "win32":
        return
    # winreg yalnız Windows'ta bulunur; gecikmeli içe aktarılır.
    winreg: Any = importlib.import_module("winreg")
    try:
        key = winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            _UNINSTALL_SUBKEY,
            0,
            winreg.KEY_SET_VALUE,
        )
    except FileNotFoundError:
        return
    with key:
        winreg.SetValueEx(key, "DisplayVersion", 0, winreg.REG_SZ, version)


def default_deps() -> UpdaterDeps:
    """Gerçek süreç, saat ve kayıt defteri bağımlılıklarını döndürür."""
    return UpdaterDeps(
        pid_alive=_pid_alive,
        launch=_launch,
        sleep=time.sleep,
        monotonic=time.monotonic,
        set_display_version=_set_display_version,
    )


def run_update(options: UpdaterOptions, deps: UpdaterDeps) -> int:
    """Güncellemeyi uygular; 0 başarılı, 1 uygulanmadı, 2 geri alındı."""

    def log(message: str) -> None:
        _append_log(options.log_path, message)

    def rollback_and_relaunch() -> int:
        try:
            update_delta.rollback_install(
                options.install_dir,
                options.backup_dir,
                options.failed_dir,
            )
        except update_delta.DeltaError as error:
            log(f"Sağlıksız yeni sürüm geri alınamadı: {error}")
            return 2
        try:
            deps.launch(options.install_dir / options.exe_name)
        except OSError as error:
            log(f"Eski sürüm yeniden başlatılamadı: {error}")
        log("Yeni sürüm sağlıksız bulundu; eski sürüme dönüldü.")
        return 2

    def relaunch_old(message: str) -> int:
        # Uygulama güncelleme için kapandı; kurulum değişmediyse kullanıcı uygulamasız kalmasın.
        log(message)
        try:
            deps.launch(options.install_dir / options.exe_name)
        except OSError as error:
            log(f"Eski sürüm yeniden başlatılamadı: {error}")
        return 1

    wait_deadline = deps.monotonic() + options.wait_timeout
    while deps.pid_alive(options.wait_pid):
        if deps.monotonic() >= wait_deadline:
            # Eski süreç hâlâ açık: ikinci bir kopya başlatılmaz.
            log(f"Beklenen süreç zaman aşımında kapanmadı: pid={options.wait_pid}")
            return 1
        deps.sleep(_POLL_INTERVAL_SECONDS)

    validation_error = _validation_error(options)
    if validation_error is not None:
        return relaunch_old(f"Doğrulama başarısız oldu: {validation_error}")

    while True:
        try:
            update_delta.swap_install(
                options.install_dir,
                options.staging_dir,
                options.backup_dir,
            )
            break
        except update_delta.DeltaError as error:
            if not _is_permission_error(error):
                return relaunch_old(f"Kurulum değiştirilemedi: {error}")
            # Toplam wait_timeout süresi aşılmamalıdır.
            if deps.monotonic() >= wait_deadline:
                return relaunch_old(f"Kurulum değiştirilemedi; dosyalar kilitli kaldı: {error}")
            deps.sleep(_SWAP_RETRY_INTERVAL_SECONDS)

    try:
        proc = deps.launch(options.install_dir / options.exe_name)
    except OSError as error:
        log(f"Yeni sürüm başlatılamadı: {error}")
        return rollback_and_relaunch()

    health_deadline = deps.monotonic() + options.health_seconds
    while True:
        exit_code = proc.poll()
        if exit_code is not None:
            if exit_code != 0:
                log(f"Yeni sürüm beklenmedik kodla kapandı: {exit_code}")
                return rollback_and_relaunch()
            break
        if deps.monotonic() >= health_deadline:
            break
        deps.sleep(_POLL_INTERVAL_SECONDS)

    try:
        shutil.rmtree(options.backup_dir)
    except OSError as error:
        log(f"Yedek klasör silinemedi: {error}")
    try:
        deps.set_display_version(options.new_version)
    except OSError as error:
        log(f"Görüntülenen sürüm yazılamadı: {error}")
    log(f"Güncelleme başarıyla tamamlandı: sürüm={options.new_version}")
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    """Komut satırı girdilerini ayrıştırır ve güncellemeyi çalıştırır."""
    parser = argparse.ArgumentParser(
        prog="artemis-updater",
        description="Artemis bağımsız güncelleyicisi.",
    )
    parser.add_argument("--install-dir", required=True, help="Mevcut kurulum klasörü")
    parser.add_argument("--staging-dir", required=True, help="Hazırlık klasörü")
    parser.add_argument("--backup-dir", required=True, help="Yedek klasörü")
    parser.add_argument(
        "--failed-dir",
        required=True,
        help="Başarısız sürüm için ayrılacak klasör",
    )
    parser.add_argument(
        "--wait-pid",
        required=True,
        type=int,
        help="Kapanması beklenecek sürecin kimliği",
    )
    parser.add_argument("--new-version", required=True, help="Yeni sürüm (ör. 1.2.3)")
    parser.add_argument(
        "--exe-name",
        default="Artemis.exe",
        help="Çalıştırılacak dosyanın adı",
    )
    parser.add_argument(
        "--wait-timeout",
        type=float,
        default=60.0,
        help="Toplam bekleme ve değiştirme zaman aşımı (sn)",
    )
    parser.add_argument(
        "--health-seconds",
        type=float,
        default=20.0,
        help="Sağlık yoklaması süresi (sn)",
    )
    parser.add_argument("--log", help="Günlük dosyası yolu")
    args = parser.parse_args(argv)

    if not _VERSION_RE.fullmatch(args.new_version):
        print(f"Geçersiz yeni sürüm: {args.new_version}", file=sys.stderr)
        return 1

    options = UpdaterOptions(
        install_dir=Path(args.install_dir),
        staging_dir=Path(args.staging_dir),
        backup_dir=Path(args.backup_dir),
        failed_dir=Path(args.failed_dir),
        wait_pid=args.wait_pid,
        new_version=args.new_version,
        exe_name=args.exe_name,
        wait_timeout=args.wait_timeout,
        health_seconds=args.health_seconds,
        log_path=Path(args.log) if args.log else None,
    )
    # Uygulama güncelleyiciyi kendi çalışma klasörüyle (kurulum klasörü) başlatır. Windows,
    # bir sürecin çalışma klasörü olan klasörün taşınmasına izin vermez; içeride kalırsak
    # kurulumu kendimiz kilitleriz (0.2.15 ilk fark güncellemesinde böyle başarısız oldu).
    try:
        os.chdir(options.install_dir.parent)
    except OSError as error:
        _append_log(options.log_path, f"Çalışma klasörü değiştirilemedi: {error}")
    return run_update(options, default_deps())


if __name__ == "__main__":
    raise SystemExit(main())
