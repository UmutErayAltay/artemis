"""`artemis.updater_main` için birim testleri.

Testler sahte saat ve sahte başlatıcı kullanır; gerçek süreç başlatılmaz ve
kayıt defterine dokunulmaz.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import replace
from pathlib import Path

import pytest

from artemis import update_delta, updater_main
from artemis.updater_main import UpdaterDeps, UpdaterOptions

_OLD_FILES: dict[str, str] = {
    "Artemis.exe": "eski",
    "data.txt": "eski veri",
}
_NEW_FILES: dict[str, str] = {
    "Artemis.exe": "yeni",
    "data.txt": "yeni veri",
    "yeni.txt": "yeni dosya",
}


def _write_tree(root: Path, files: Mapping[str, str]) -> None:
    for rel, content in files.items():
        target = root.joinpath(*rel.split("/"))
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")


def _read_tree(root: Path) -> dict[str, str]:
    result: dict[str, str] = {}
    for path in sorted(root.rglob("*")):
        if path.is_file():
            result[path.relative_to(root).as_posix()] = path.read_text(encoding="utf-8")
    return result


class _FakeClock:
    """Uyku çağrılarının ilerlettiği tek düze sahte saat."""

    def __init__(self) -> None:
        self.now = 0.0
        self.sleeps: list[float] = []

    def monotonic(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += seconds


class _FakeProcess:
    """Önceden yazılı yoklama sonuçlarını sırayla döndürür."""

    def __init__(self, results: list[int | None]) -> None:
        self._results = list(results)
        self.poll_calls = 0

    def poll(self) -> int | None:
        self.poll_calls += 1
        if self._results:
            return self._results.pop(0)
        return None


class _FakeLauncher:
    """Başlatma çağrılarını kaydeder; istenirse ilk çağrılarda OSError verir."""

    def __init__(
        self,
        processes: list[_FakeProcess] | None = None,
        *,
        launch_failures: int = 0,
    ) -> None:
        self._processes = list(processes) if processes is not None else []
        self._launch_failures = launch_failures
        self.calls: list[Path] = []

    def __call__(self, exe: Path) -> _FakeProcess:
        self.calls.append(exe)
        if self._launch_failures > 0:
            self._launch_failures -= 1
            raise OSError("yürütülebilir başlatılamadı")
        if self._processes:
            return self._processes.pop(0)
        return _FakeProcess([])


class _Harness:
    """Sahte saat, başlatıcı ve sürüm kaydını tek yerde toplar."""

    def __init__(
        self,
        *,
        pid_alive_value: bool = False,
        processes: list[_FakeProcess] | None = None,
        launch_failures: int = 0,
    ) -> None:
        self.clock = _FakeClock()
        self.launcher = _FakeLauncher(
            processes,
            launch_failures=launch_failures,
        )
        self.display_versions: list[str] = []
        self._pid_alive_value = pid_alive_value
        self.pid_calls: list[int] = []

    def pid_alive(self, pid: int) -> bool:
        self.pid_calls.append(pid)
        return self._pid_alive_value

    def deps(self) -> UpdaterDeps:
        return UpdaterDeps(
            pid_alive=self.pid_alive,
            launch=self.launcher,
            sleep=self.clock.sleep,
            monotonic=self.clock.monotonic,
            set_display_version=self.display_versions.append,
        )


def _make_layout(tmp_path: Path) -> UpdaterOptions:
    _write_tree(tmp_path / "install", _OLD_FILES)
    _write_tree(tmp_path / "staging", _NEW_FILES)
    return UpdaterOptions(
        install_dir=tmp_path / "install",
        staging_dir=tmp_path / "staging",
        backup_dir=tmp_path / "backup",
        failed_dir=tmp_path / "failed",
        wait_pid=4321,
        new_version="2.0.0",
        wait_timeout=5.0,
        health_seconds=2.0,
        log_path=tmp_path / "updater.log",
    )


def test_run_update_success(tmp_path: Path) -> None:
    options = _make_layout(tmp_path)
    staging_before = _read_tree(options.staging_dir)
    harness = _Harness(processes=[_FakeProcess([None, 0])])

    result = updater_main.run_update(options, harness.deps())

    assert result == 0
    assert _read_tree(options.install_dir) == staging_before
    assert not options.backup_dir.exists()
    assert not options.staging_dir.exists()
    assert harness.display_versions == ["2.0.0"]
    assert harness.launcher.calls == [options.install_dir / "Artemis.exe"]
    log_text = (tmp_path / "updater.log").read_text(encoding="utf-8")
    assert "başarıyla tamamlandı" in log_text


def test_run_update_pid_never_exits(tmp_path: Path) -> None:
    options = _make_layout(tmp_path)
    harness = _Harness(pid_alive_value=True)

    result = updater_main.run_update(options, harness.deps())

    assert result == 1
    assert _read_tree(options.install_dir) == _OLD_FILES
    assert _read_tree(options.staging_dir) == _NEW_FILES
    assert not options.backup_dir.exists()
    assert harness.launcher.calls == []
    assert harness.display_versions == []
    assert harness.clock.now >= options.wait_timeout


def test_swap_retried_on_permission_error_then_succeeds(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    options = _make_layout(tmp_path)
    real_swap = update_delta.swap_install
    attempts = 0

    def flaky_swap(install_dir: Path, staging_dir: Path, backup_dir: Path) -> None:
        nonlocal attempts
        attempts += 1
        if attempts <= 2:
            cause = PermissionError("dosya kilitli")
            raise update_delta.DeltaError("Kurulum değiştirilemedi.") from cause
        real_swap(install_dir, staging_dir, backup_dir)

    monkeypatch.setattr(update_delta, "swap_install", flaky_swap)
    harness = _Harness(processes=[_FakeProcess([])])

    result = updater_main.run_update(options, harness.deps())

    assert result == 0
    assert attempts == 3
    assert _read_tree(options.install_dir) == _NEW_FILES
    assert not options.backup_dir.exists()
    assert harness.display_versions == ["2.0.0"]


def test_new_exe_nonzero_rolls_back(tmp_path: Path) -> None:
    options = _make_layout(tmp_path)
    harness = _Harness(
        processes=[_FakeProcess([None, 7]), _FakeProcess([])],
    )

    result = updater_main.run_update(options, harness.deps())

    assert result == 2
    assert _read_tree(options.install_dir) == _OLD_FILES
    assert _read_tree(options.failed_dir) == _NEW_FILES
    assert not options.backup_dir.exists()
    assert harness.launcher.calls == [
        options.install_dir / "Artemis.exe",
        options.install_dir / "Artemis.exe",
    ]
    assert harness.display_versions == []


def test_launch_oserror_rolls_back(tmp_path: Path) -> None:
    options = _make_layout(tmp_path)
    harness = _Harness(
        processes=[_FakeProcess([])],
        launch_failures=1,
    )

    result = updater_main.run_update(options, harness.deps())

    assert result == 2
    assert _read_tree(options.install_dir) == _OLD_FILES
    assert _read_tree(options.failed_dir) == _NEW_FILES
    assert not options.backup_dir.exists()
    assert len(harness.launcher.calls) == 2
    assert harness.display_versions == []


def test_validation_missing_exe_in_staging(tmp_path: Path) -> None:
    options = _make_layout(tmp_path)
    (options.staging_dir / "Artemis.exe").unlink()
    harness = _Harness()

    result = updater_main.run_update(options, harness.deps())

    assert result == 1
    assert _read_tree(options.install_dir) == _OLD_FILES
    assert harness.launcher.calls == [options.install_dir / "Artemis.exe"]
    assert harness.display_versions == []


def test_validation_backup_exists(tmp_path: Path) -> None:
    options = _make_layout(tmp_path)
    options.backup_dir.mkdir()
    harness = _Harness()

    result = updater_main.run_update(options, harness.deps())

    assert result == 1
    assert _read_tree(options.install_dir) == _OLD_FILES
    assert _read_tree(options.staging_dir) == _NEW_FILES
    assert harness.launcher.calls == [options.install_dir / "Artemis.exe"]


def test_validation_different_parent(tmp_path: Path) -> None:
    options = _make_layout(tmp_path)
    other_staging = tmp_path / "elsewhere" / "staging"
    _write_tree(other_staging, _NEW_FILES)
    changed_options = replace(options, staging_dir=other_staging)
    harness = _Harness()

    result = updater_main.run_update(changed_options, harness.deps())

    assert result == 1
    assert _read_tree(options.install_dir) == _OLD_FILES
    assert _read_tree(other_staging) == _NEW_FILES
    assert harness.launcher.calls == [options.install_dir / "Artemis.exe"]


def test_locked_install_relaunches_old_version(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # 0.2.15: kurulum kilitli kalınca güncelleyici çıkıyor, uygulama kapalı kalıyordu.
    options = _make_layout(tmp_path)

    def locked_swap(install_dir: Path, staging_dir: Path, backup_dir: Path) -> None:
        raise update_delta.DeltaError("Mevcut kurulum yedeğe taşınamadı.") from PermissionError()

    monkeypatch.setattr(update_delta, "swap_install", locked_swap)
    harness = _Harness(processes=[_FakeProcess([])])

    result = updater_main.run_update(options, harness.deps())

    assert result == 1
    assert _read_tree(options.install_dir) == _OLD_FILES
    assert harness.launcher.calls == [options.install_dir / "Artemis.exe"]
    assert harness.display_versions == []
    log_text = (tmp_path / "updater.log").read_text(encoding="utf-8")
    assert "kilitli kaldı" in log_text


def test_main_rejects_bad_version(tmp_path: Path) -> None:
    result = updater_main.main(
        [
            "--install-dir",
            str(tmp_path / "install"),
            "--staging-dir",
            str(tmp_path / "staging"),
            "--backup-dir",
            str(tmp_path / "backup"),
            "--failed-dir",
            str(tmp_path / "failed"),
            "--wait-pid",
            "123",
            "--new-version",
            "v1.2",
            "--log",
            str(tmp_path / "updater.log"),
        ]
    )

    assert result == 1


def test_main_success_with_fake_deps(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    options = _make_layout(tmp_path)
    harness = _Harness(processes=[_FakeProcess([0])])

    def fake_default_deps() -> UpdaterDeps:
        return harness.deps()

    monkeypatch.setattr(updater_main, "default_deps", fake_default_deps)

    result = updater_main.main(
        [
            "--install-dir",
            str(options.install_dir),
            "--staging-dir",
            str(options.staging_dir),
            "--backup-dir",
            str(options.backup_dir),
            "--failed-dir",
            str(options.failed_dir),
            "--wait-pid",
            "99",
            "--new-version",
            "2.0.0",
            "--wait-timeout",
            "5",
            "--health-seconds",
            "1",
            "--log",
            str(tmp_path / "updater.log"),
        ]
    )

    assert result == 0
    assert _read_tree(options.install_dir) == _NEW_FILES
    assert harness.pid_calls == [99]
    assert harness.display_versions == ["2.0.0"]


def test_restart_env_keeps_user_env_but_drops_pyinstaller_internals(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # U1: güncellemeden sonra yeniden başlayan uygulama API anahtarlarını kaybetmemeli.
    monkeypatch.setenv("OPENROUTER_API_KEY", "gizli-deger")
    monkeypatch.setenv("ARTEMIS_TELEGRAM_BOT_TOKEN", "123:abc")
    monkeypatch.setenv("_PYI_APPLICATION_HOME_DIR", r"C:\Temp\_MEI1")
    monkeypatch.setenv("_MEIPASS2", r"C:\Temp\_MEI1")

    env = updater_main.restart_env()

    assert env["OPENROUTER_API_KEY"] == "gizli-deger"
    assert env["ARTEMIS_TELEGRAM_BOT_TOKEN"] == "123:abc"
    assert not [key for key in env if key.upper().startswith(("_PYI", "_MEIPASS"))]


def test_main_leaves_install_dir_as_working_directory(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Uygulama güncelleyiciyi kurulum klasöründe başlatır; Windows'ta çalışma klasörü olan
    # klasör taşınamaz. main bu klasörden çıkmazsa gerçek swap kilitli kalır.
    options = _make_layout(tmp_path)
    harness = _Harness(processes=[_FakeProcess([0])])
    monkeypatch.setattr(updater_main, "default_deps", harness.deps)
    monkeypatch.chdir(options.install_dir)

    result = updater_main.main(
        [
            "--install-dir",
            str(options.install_dir),
            "--staging-dir",
            str(options.staging_dir),
            "--backup-dir",
            str(options.backup_dir),
            "--failed-dir",
            str(options.failed_dir),
            "--wait-pid",
            "99",
            "--new-version",
            "2.0.0",
            "--wait-timeout",
            "5",
            "--log",
            str(tmp_path / "updater.log"),
        ]
    )

    assert Path.cwd() == options.install_dir.parent
    assert result == 0
    assert _read_tree(options.install_dir) == _NEW_FILES
