import sys
from pathlib import Path

import pytest

from artemis.channels import cli
from artemis.config import paths
from artemis.config.settings import load_settings


def test_user_config_dir_windows_and_posix(tmp_path: Path) -> None:
    appdata = tmp_path / "RoamingCustom"
    win_dir = paths.user_config_dir(
        env={"APPDATA": str(appdata)}, home=tmp_path, windows=True
    )
    assert win_dir == appdata / "Artemis"

    win_fallback = paths.user_config_dir(env={}, home=tmp_path, windows=True)
    assert win_fallback == tmp_path / "AppData" / "Roaming" / "Artemis"

    xdg = tmp_path / "xdg"
    posix_dir = paths.user_config_dir(
        env={"XDG_CONFIG_HOME": str(xdg)}, home=tmp_path, windows=False
    )
    assert posix_dir == xdg / "artemis"

    posix_fallback = paths.user_config_dir(env={}, home=tmp_path, windows=False)
    assert posix_fallback == tmp_path / ".config" / "artemis"


def test_default_config_path_prefers_dev_checkout(tmp_path: Path) -> None:
    dev_cfg = tmp_path / "config" / "config.yaml"
    dev_cfg.parent.mkdir(parents=True)
    dev_cfg.write_text("primary_model: ''\n", encoding="utf-8")

    chosen = paths.default_config_path(
        cwd=tmp_path, env={"APPDATA": str(tmp_path / "appdata")}, home=tmp_path, windows=True
    )
    assert chosen == dev_cfg

    empty_cwd = tmp_path / "empty"
    empty_cwd.mkdir()
    user_chosen = paths.default_config_path(
        cwd=empty_cwd,
        env={"APPDATA": str(tmp_path / "appdata")},
        home=tmp_path,
        windows=True,
    )
    assert user_chosen == tmp_path / "appdata" / "Artemis" / "config.yaml"


def test_ensure_config_copies_once_and_never_overwrites(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    example = tmp_path / "bundled" / "config.example.yaml"
    example.parent.mkdir(parents=True)
    example.write_text("# ornek\nprimary_model: ''\n", encoding="utf-8")
    monkeypatch.setattr(paths, "bundled_example_config", lambda: example)

    target = tmp_path / "user" / "Artemis" / "config.yaml"
    assert paths.ensure_config(target) is True
    assert target.read_text(encoding="utf-8") == "# ornek\nprimary_model: ''\n"

    target.write_text("# kullanici degistirdi\n", encoding="utf-8")
    assert paths.ensure_config(target) is False
    assert target.read_text(encoding="utf-8") == "# kullanici degistirdi\n"


def test_ensure_config_missing_example_raises(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    missing = tmp_path / "yok" / "config.example.yaml"
    monkeypatch.setattr(paths, "bundled_example_config", lambda: missing)

    with pytest.raises(FileNotFoundError, match="Örnek ayar dosyası bulunamadı"):
        paths.ensure_config(tmp_path / "out" / "config.yaml")


def test_bundled_example_config_frozen_branch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "_MEIPASS", str(tmp_path), raising=False)
    assert paths.bundled_example_config() == tmp_path / "config" / "config.example.yaml"


def test_cli_default_config_flows_through_and_prints_first_run(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    default_cfg = tmp_path / "Artemis" / "config.yaml"
    ensured: list[Path] = []
    seen: list[ tuple[Path, str] ] = []

    monkeypatch.setattr(cli, "default_config_path", lambda: default_cfg)
    monkeypatch.setattr(
        cli,
        "ensure_config",
        lambda p: ensured.append(p) is None and True,
    )
    monkeypatch.setattr("artemis.tools.credentials.load_into_environment", lambda: None)
    monkeypatch.setattr(
        cli,
        "autostart",
        lambda cfg, action: seen.append((cfg, action)) is None and 0,
    )
    monkeypatch.setattr(sys, "argv", ["artemis", "autostart", "durum"])

    with pytest.raises(SystemExit) as exc:
        cli.main()
    assert exc.value.code == 0
    assert ensured == [default_cfg]
    assert seen == [(default_cfg, "durum")]
    err = capsys.readouterr().err
    assert f"İlk açılış: ayarlar {default_cfg} konumunda oluşturuldu;" in err


def test_cli_explicit_missing_config_does_not_call_ensure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    missing_cfg = tmp_path / "olmayan.yaml"
    ensured: list[Path] = []

    monkeypatch.setattr(cli, "ensure_config", lambda p: ensured.append(p) is None and True)
    monkeypatch.setattr("artemis.tools.credentials.load_into_environment", lambda: None)
    monkeypatch.setattr(
        sys, "argv", ["artemis", "autostart", "durum", "--config", str(missing_cfg)]
    )

    with pytest.raises(SystemExit) as exc:
        cli.main()
    assert exc.value.code == 1
    assert ensured == []


def test_frozen_app_never_loads_config_from_working_directory(tmp_path: Path) -> None:
    # Paketli uygulama bulunduğu klasördeki config/config.yaml'ı yüklememeli (MCP komutu vb.).
    planted = tmp_path / "config" / "config.yaml"
    planted.parent.mkdir(parents=True)
    planted.write_text("primary_model: ''\n", encoding="utf-8")
    chosen = paths.default_config_path(
        cwd=tmp_path,
        env={"APPDATA": str(tmp_path / "appdata")},
        home=tmp_path,
        windows=True,
        frozen=True,
    )
    assert chosen != planted
    assert chosen.parent.parent == tmp_path / "appdata"


_EXAMPLE = (
    "# ../models/ yorum satırı\n"
    "voice:\n"
    "  stt_model: ../models/whisper-small\n"
    "  piper_model: ../models/tr_TR-dfki-medium.onnx\n"
    "  # noise_model_dir: ../models/dfn3\n"
    "  other: keep\n"
)


def _user_env(tmp_path: Path) -> dict[str, object]:
    return {"env": {"APPDATA": str(tmp_path / "appdata")}, "home": tmp_path, "windows": True}


def test_ensure_config_in_user_dir_rewrites_models_prefix(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    example = tmp_path / "bundled" / "config.example.yaml"
    example.parent.mkdir(parents=True)
    example.write_text(_EXAMPLE, encoding="utf-8")
    monkeypatch.setattr(paths, "bundled_example_config", lambda: example)
    kw = _user_env(tmp_path)
    user_cfg = paths.user_config_dir(**kw) / "config.yaml"  # type: ignore[arg-type]
    assert paths.ensure_config(user_cfg, **kw) is True  # type: ignore[arg-type]
    text = user_cfg.read_text(encoding="utf-8")
    assert "stt_model: models/whisper-small" in text
    assert "../models/" not in text.replace("# ../models/ yorum", "")

    other = tmp_path / "repo" / "config.yaml"
    assert paths.ensure_config(other, **kw) is True  # type: ignore[arg-type]
    assert "../models/whisper-small" in other.read_text(encoding="utf-8")


def test_repair_user_model_paths_rewrites_with_backup(tmp_path: Path) -> None:
    kw = _user_env(tmp_path)
    cfg_dir = paths.user_config_dir(**kw)  # type: ignore[arg-type]
    (cfg_dir / "models").mkdir(parents=True)
    cfg = cfg_dir / "config.yaml"
    cfg.write_text(_EXAMPLE, encoding="utf-8")
    assert paths.repair_user_model_paths(cfg, **kw) is True  # type: ignore[arg-type]
    fixed = cfg.read_text(encoding="utf-8")
    assert "  stt_model: models/whisper-small\n" in fixed
    assert "  # noise_model_dir: ../models/dfn3\n" in fixed  # yorum dokunulmaz
    assert "  other: keep\n" in fixed
    backup = cfg.with_name("config.yaml.bak-models")
    assert backup.read_text(encoding="utf-8") == _EXAMPLE
    # Zaten onarılmış dosya ve mevcut yedek değişmez.
    assert paths.repair_user_model_paths(cfg, **kw) is False  # type: ignore[arg-type]
    assert backup.read_text(encoding="utf-8") == _EXAMPLE


def test_repair_user_model_paths_leaves_repo_and_valid_layouts(tmp_path: Path) -> None:
    kw = _user_env(tmp_path)
    repo_cfg = tmp_path / "repo" / "config" / "config.yaml"
    repo_cfg.parent.mkdir(parents=True)
    (repo_cfg.parent / "models").mkdir()
    repo_cfg.write_text(_EXAMPLE, encoding="utf-8")
    assert paths.repair_user_model_paths(repo_cfg, **kw) is False  # type: ignore[arg-type]
    assert repo_cfg.read_text(encoding="utf-8") == _EXAMPLE

    cfg_dir = paths.user_config_dir(**kw)  # type: ignore[arg-type]
    (cfg_dir / "models").mkdir(parents=True)
    (cfg_dir.parent / "models").mkdir()  # ../models gerçekten var: dokunma
    cfg = cfg_dir / "config.yaml"
    cfg.write_text(_EXAMPLE, encoding="utf-8")
    assert paths.repair_user_model_paths(cfg, **kw) is False  # type: ignore[arg-type]
    assert cfg.read_text(encoding="utf-8") == _EXAMPLE


def test_load_settings_bozuk_yaml_value_error_ve_yaml_error(tmp_path: Path) -> None:
    """K11: arayüz `except ValueError` ile de, `except yaml.YAMLError` ile de yakalar."""
    import yaml

    bozuk = tmp_path / "c.yaml"
    bozuk.write_text("voice: [unclosed", encoding="utf-8")
    for tur in (ValueError, yaml.YAMLError):
        with pytest.raises(tur):
            load_settings(bozuk)


def test_load_settings_cuda_library_dirs_config_dizinine_gore(tmp_path: Path) -> None:
    cfg = tmp_path / "c.yaml"
    cfg.write_text("voice:\n  cuda_library_dirs: ['relib']\n", encoding="utf-8")
    assert load_settings(cfg).voice.cuda_library_dirs == [(tmp_path / "relib").resolve()]
