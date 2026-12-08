"""EMA eklenti indirme, SHA-256/zip-slip doğrulama, kurulum ve Ayarlar entegrasyon testleri."""

from __future__ import annotations

import hashlib
import io
import os
import stat
import sys
import zipfile
from pathlib import Path

import pytest
import yaml

import artemis.channels.voice.adapters as voice_adapters
from artemis.channels.voice import ema_addon, ema_pin, ema_synthesizer, silero
from artemis.channels.voice.model_health import (
    EMA_ENTRY_ID,
    clean_voice_model,
    download_voice_model,
    inventory_voice_models,
    verify_voice_model,
)
from artemis.config.paths import ema_addon_version_file, ema_sidecar_executable

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


def _write_config(tmp_path: Path) -> Path:
    cfg = tmp_path / "config.yaml"
    cfg.write_text(yaml.safe_dump({}, allow_unicode=True), encoding="utf-8")
    return cfg


def _build_zip_bytes(entries: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for name, data in entries.items():
            zf.writestr(name, data)
    return buf.getvalue()


def _exe_name() -> str:
    return "artemis-ema.exe" if sys.platform == "win32" else "artemis-ema"


def test_ema_release_urls_fixed_repo_and_version_validation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    name, zip_url, manifest_url = ema_addon.ema_release_urls("0.2.7")
    assert name == "Artemis-EMA-0.2.7.zip"
    assert (
        zip_url
        == "https://github.com/UmutErayAltay/artemis/releases/download/v0.2.7/Artemis-EMA-0.2.7.zip"
    )
    assert (
        manifest_url
        == "https://github.com/UmutErayAltay/artemis/releases/download/v0.2.7/SHA256SUMS.txt"
    )

    assert ema_addon.ema_release_urls("v1.2.3")[0] == "Artemis-EMA-1.2.3.zip"

    # Varsayılan sürüm ve etiket ema_pin üzerinden bağımsız yönetilir (örn. ema-v0.2.13).
    monkeypatch.setattr(ema_pin, "EMA_ADDON_VERSION", "0.2.13")
    monkeypatch.setattr(ema_pin, "EMA_RELEASE_TAG", "ema-v0.2.13")
    t_name, t_zip, t_manifest = ema_addon.ema_release_urls()
    assert t_name == "Artemis-EMA-0.2.13.zip"
    assert (
        t_zip
        == "https://github.com/UmutErayAltay/artemis/releases/download/ema-v0.2.13/Artemis-EMA-0.2.13.zip"
    )
    assert (
        t_manifest
        == "https://github.com/UmutErayAltay/artemis/releases/download/ema-v0.2.13/SHA256SUMS.txt"
    )
    # Açık farklı sürüm yine kendi v<sürüm> etiketine çözülür.
    assert ema_addon.ema_release_urls("0.2.7")[1].endswith("/v0.2.7/Artemis-EMA-0.2.7.zip")

    for bad in ("0.0.0", "", "invalid", "1"):
        with pytest.raises(ValueError, match="sürüm"):
            ema_addon.ema_release_urls(bad)


def test_release_tag_allowlist_in_addon_and_packager() -> None:
    """#92: sürüm etiketi kara liste yerine sıkı izinli karakter listesiyle doğrulanır."""
    import importlib.util

    script_path = Path(__file__).resolve().parent.parent / "scripts" / "package_ema_addon.py"
    spec = importlib.util.spec_from_file_location("package_ema_addon", script_path)
    assert spec is not None and spec.loader is not None
    packager = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(packager)

    for valid in ("v0.2.12", "ema-v0.2.13", "release_1.0-rc1"):
        assert ema_addon._normalize_release_tag(valid) == valid
        assert packager._validate_release_tag(valid) == valid
        _, zip_url, manifest_url = ema_addon.ema_release_urls("0.2.12", release_tag=valid)
        assert f"/releases/download/{valid}/" in zip_url
        assert f"/releases/download/{valid}/SHA256SUMS.txt" in manifest_url

    for invalid in (
        "",
        "   ",
        ".",
        "..",
        "v1/../x",
        "v1 x",
        "v1\\x",
        "v1?a=b",
        "v1#frag",
        "v1%2f..",
        "v1..2",
    ):
        with pytest.raises(ValueError, match="etiket"):
            ema_addon._normalize_release_tag(invalid)
        with pytest.raises(ValueError, match="etiket"):
            packager._validate_release_tag(invalid)


def test_parse_sha256sums_valid_missing_and_conflicting() -> None:
    h1 = "a" * 64
    h2 = "b" * 64
    text = (
        f"# release sums\n\n"
        f"{h1}  Artemis-Setup-0.2.7.exe\n"
        f"{h2.upper()} *Artemis-EMA-0.2.7.zip\n"
    )
    assert ema_addon.parse_sha256sums(text, "Artemis-Setup-0.2.7.exe") == h1
    assert ema_addon.parse_sha256sums(text, "Artemis-EMA-0.2.7.zip") == h2

    with pytest.raises(ValueError, match="bulunamadı"):
        ema_addon.parse_sha256sums(text, "missing.zip")

    conflict = f"{h1}  Artemis-EMA-0.2.7.zip\n{h2}  Artemis-EMA-0.2.7.zip\n"
    with pytest.raises(ValueError, match="çakışan"):
        ema_addon.parse_sha256sums(conflict, "Artemis-EMA-0.2.7.zip")


def test_install_rejects_hash_mismatch_and_deletes_temp(tmp_path: Path) -> None:
    addon_dir = tmp_path / "engines" / "ema"
    asset, zip_url, manifest_url = ema_addon.ema_release_urls("0.2.7")
    zip_bytes = _build_zip_bytes({_exe_name(): b"fake-exe"})
    wrong_hash = "0" * 64

    def fake_fetch(url: str) -> bytes:
        if url == manifest_url:
            return f"{wrong_hash}  {asset}\n".encode()
        if url == zip_url:
            return zip_bytes
        raise AssertionError(f"Beklenmeyen URL: {url}")

    with pytest.raises(ValueError, match="SHA-256"):
        ema_addon.install_ema_addon(
            addon_dir=addon_dir,
            version="0.2.7",
            url_fetcher=fake_fetch,
        )

    assert not addon_dir.exists()
    # Kilit dosyası bilerek kalır (süreçler arası kilit yarışını önler).
    leftovers = [p for p in (tmp_path / "engines").iterdir() if p.name != ".ema.install.lock"]
    assert leftovers == []


@pytest.mark.parametrize(
    "evil_name",
    ["../escape.txt", "sub/../../escape.txt", "/abs/evil.txt", "C:\\evil.txt", "C:evil.txt"],
)
def test_install_rejects_zip_slip_paths(tmp_path: Path, evil_name: str) -> None:
    addon_dir = tmp_path / "engines" / "ema"
    asset, zip_url, manifest_url = ema_addon.ema_release_urls("0.2.7")

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr(_exe_name(), b"fake-exe")
        zf.writestr(evil_name, b"pwned")
    zip_bytes = buf.getvalue()
    digest = hashlib.sha256(zip_bytes).hexdigest()

    def fake_fetch(url: str) -> bytes:
        return f"{digest}  {asset}\n".encode() if url == manifest_url else zip_bytes

    with pytest.raises(ValueError):
        ema_addon.install_ema_addon(
            addon_dir=addon_dir,
            version="0.2.7",
            url_fetcher=fake_fetch,
        )

    assert not addon_dir.exists()
    assert not (tmp_path / "escape.txt").exists()


def test_install_rejects_symlink_in_zip(tmp_path: Path) -> None:
    addon_dir = tmp_path / "engines" / "ema"
    asset, zip_url, manifest_url = ema_addon.ema_release_urls("0.2.7")

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr(_exe_name(), b"fake-exe")
        info = zipfile.ZipInfo("link")
        info.create_system = 3
        info.external_attr = (stat.S_IFLNK | 0o777) << 16
        zf.writestr(info, b"/etc/passwd")
    zip_bytes = buf.getvalue()
    digest = hashlib.sha256(zip_bytes).hexdigest()

    def fake_fetch(url: str) -> bytes:
        return f"{digest}  {asset}\n".encode() if url == manifest_url else zip_bytes

    with pytest.raises(ValueError, match="sembolik bağlantı"):
        ema_addon.install_ema_addon(
            addon_dir=addon_dir,
            version="0.2.7",
            url_fetcher=fake_fetch,
        )
    assert not addon_dir.exists()


def test_install_rejects_oversized_download(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(ema_addon, "EMA_MAX_DOWNLOAD_BYTES", 32)
    addon_dir = tmp_path / "engines" / "ema"
    asset, zip_url, manifest_url = ema_addon.ema_release_urls("0.2.7")
    zip_bytes = _build_zip_bytes({_exe_name(): b"x" * 200})
    digest = hashlib.sha256(zip_bytes).hexdigest()

    def fake_fetch(url: str) -> bytes:
        return f"{digest}  {asset}\n".encode() if url == manifest_url else zip_bytes

    with pytest.raises(OSError, match="boyut sınırını"):
        ema_addon.install_ema_addon(
            addon_dir=addon_dir,
            version="0.2.7",
            url_fetcher=fake_fetch,
        )
    assert not addon_dir.exists()
    assert [p for p in (tmp_path / "engines").iterdir() if p.name != ".ema.install.lock"] == []


@pytest.mark.parametrize("prefix", ["", "artemis-ema/"])
def test_install_success_layout_verify_and_remove(tmp_path: Path, prefix: str) -> None:
    cfg = _write_config(tmp_path)
    addon_dir = tmp_path / "engines" / "ema"
    silero_dir = tmp_path / "silero"
    silero_dir.mkdir()
    (silero_dir / silero.SILERO_MODEL_NAME).write_bytes(b"s")
    dfn3_dir = tmp_path / "dfn3"
    dfn3_dir.mkdir()

    exe_name = _exe_name()
    zip_bytes = _build_zip_bytes(
        {
            f"{prefix}{exe_name}": b"fake-ema-binary",
            f"{prefix}hf/hub/config.json": b"{}",
            f"{prefix}licenses/ema-lightning-LICENSE.txt": b"Apache-2.0",
        }
    )
    digest = hashlib.sha256(zip_bytes).hexdigest()
    asset, zip_url, manifest_url = ema_addon.ema_release_urls("0.2.7")

    def fake_fetch(url: str) -> bytes:
        if url == manifest_url:
            return f"{digest}  {asset}\n".encode()
        if url == zip_url:
            return zip_bytes
        raise AssertionError(f"Beklenmeyen URL: {url}")

    common = {
        "whisper_installed": lambda _n: None,
        "piper_models_dir": tmp_path / "models",
        "silero_dir": silero_dir,
        "dfn3_dir": dfn3_dir,
        "ema_dir": addon_dir,
        "hf_cache_roots": (),
    }

    before = {e.id: e for e in inventory_voice_models(cfg, **common)}
    assert before[EMA_ENTRY_ID].status == "missing"
    assert before[EMA_ENTRY_ID].can_download is True
    assert before[EMA_ENTRY_ID].can_clean is False

    installed = download_voice_model(
        EMA_ENTRY_ID,
        cfg,
        url_fetcher=fake_fetch,
        ema_version="0.2.7",
        **common,
    )
    assert installed.status == "ok"
    assert installed.can_download is False
    assert installed.can_clean is True
    assert installed.size_bytes > 0
    assert (addon_dir / exe_name).is_file()
    assert (addon_dir / "hf" / "hub" / "config.json").is_file()
    assert (addon_dir / "licenses" / "ema-lightning-LICENSE.txt").is_file()
    marker = ema_addon_version_file(addon_dir)
    assert marker.is_file()
    assert not marker.is_relative_to(addon_dir)
    assert ema_addon.installed_version(addon_dir) == "0.2.7"

    verified = verify_voice_model(EMA_ENTRY_ID, cfg, **common)
    assert verified.status == "ok"
    assert verified.integrity == "sha256_ok"

    removed = clean_voice_model(EMA_ENTRY_ID, cfg, **common)
    assert removed.status == "missing"
    assert removed.can_clean is False
    assert not addon_dir.exists()
    assert not marker.exists()
    assert ema_addon.installed_version(addon_dir) is None


def test_settings_ema_combo_states_and_manager_sync(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pytest.importorskip("PySide6")
    from PySide6.QtWidgets import QApplication

    from artemis.channels.desktop import voice_preview, voice_settings_section
    from artemis.channels.desktop.settings_panel import SettingsPanel
    from artemis.channels.voice import stt_catalog
    from tests.test_settings_panel import config

    app = QApplication.instance() or QApplication([])
    addon_dir = tmp_path / "engines" / "ema"
    monkeypatch.setattr(stt_catalog, "installed_path", lambda _n: None)
    monkeypatch.setattr(voice_adapters.importlib.util, "find_spec", lambda _name: None)
    monkeypatch.setattr(
        ema_synthesizer,
        "ema_sidecar_executable",
        lambda d=None: ema_sidecar_executable(addon_dir if d is None else d),
    )

    cfg = config(tmp_path)
    panel = SettingsPanel(cfg)
    try:
        ema_idx = panel.tts_combo.findData("ema")
        assert ema_idx >= 0
        model = panel.tts_combo.model()

        # 1) Ne paket ne eklenti varken devre dışı ve yönlendirici metin gösterir.
        assert not model.item(ema_idx).isEnabled()
        assert "kurulu değil" in panel.tts_combo.itemText(ema_idx)
        assert "Modeller ve ölçüm" in panel.tts_combo.itemText(ema_idx)

        panel.tts_combo.setCurrentIndex(ema_idx)
        _req, _ep, _audit, err = voice_preview.validate_preview_request(panel)
        assert err is not None and "Modeller ve ölçüm" in err

        # 2) Eklenti exe oluşunca model yöneticisinden senkronize edilip etkinleşir.
        exe = ema_sidecar_executable(addon_dir)
        exe.parent.mkdir(parents=True, exist_ok=True)
        exe.write_bytes(b"fake-ema")
        voice_settings_section.sync_voice_models_from_manager(panel)
        assert model.item(ema_idx).isEnabled()
        assert panel.tts_combo.itemText(ema_idx) == "EMA (yerel, Türkçe)"

        req, _ep, _audit, err = voice_preview.validate_preview_request(panel)
        assert err is None and req is not None and req.backend == "ema"

        # 3) Kaldırılınca yeniden devre dışı olur.
        exe.unlink()
        voice_settings_section.sync_voice_models_from_manager(panel)
        assert not model.item(ema_idx).isEnabled()
        assert "kurulu değil" in panel.tts_combo.itemText(ema_idx)

        # 4) Süreç içi paket varsa eklenti exe olmasa da etkin olur.
        monkeypatch.setattr(
            voice_adapters.importlib.util,
            "find_spec",
            lambda name: object() if name == "ema_lightning" else None,
        )
        voice_settings_section.sync_ema_tts_option(panel)
        assert model.item(ema_idx).isEnabled()
        assert panel.tts_combo.itemText(ema_idx) == "EMA (yerel, Türkçe)"
    finally:
        panel.finish_inventory()
        panel.deleteLater()
        app.processEvents()


def test_widget_ema_install_and_remove_buttons(tmp_path: Path) -> None:
    pytest.importorskip("PySide6")
    from PySide6.QtWidgets import QApplication

    from artemis.channels.desktop.voice_model_manager import VoiceModelManagerWidget

    app = QApplication.instance() or QApplication([])
    cfg = _write_config(tmp_path)
    addon_dir = tmp_path / "engines" / "ema"
    silero_dir = tmp_path / "silero"
    silero_dir.mkdir()
    (silero_dir / silero.SILERO_MODEL_NAME).write_bytes(b"s")
    dfn3_dir = tmp_path / "dfn3"
    dfn3_dir.mkdir()

    exe_name = _exe_name()
    zip_bytes = _build_zip_bytes({exe_name: b"fake-ema-binary"})
    digest = hashlib.sha256(zip_bytes).hexdigest()
    asset, zip_url, manifest_url = ema_addon.ema_release_urls("0.2.7")

    def fake_fetch(url: str) -> bytes:
        return f"{digest}  {asset}\n".encode() if url == manifest_url else zip_bytes

    common = {
        "whisper_installed": lambda _n: None,
        "piper_models_dir": tmp_path / "models",
        "silero_dir": silero_dir,
        "dfn3_dir": dfn3_dir,
        "ema_dir": addon_dir,
        "hf_cache_roots": (),
    }
    widget = VoiceModelManagerWidget(
        cfg,
        inventory_fn=lambda p: inventory_voice_models(p, **common),
        verify_fn=lambda eid, p: verify_voice_model(eid, p, **common),
        download_fn=lambda eid, p: download_voice_model(
            eid, p, url_fetcher=fake_fetch, ema_version="0.2.7", **common
        ),
        clean_fn=lambda eid, p: clean_voice_model(eid, p, **common),
    )
    try:
        assert widget.select_entry(EMA_ENTRY_ID)
        assert widget.download_button.text() == "Kur"
        assert widget.clean_button.text() == "Kaldır"
        assert widget.download_button.isEnabled()
        assert not widget.clean_button.isEnabled()

        assert widget.trigger_download(EMA_ENTRY_ID)
        assert widget._thread is not None and widget._thread.wait(3000)
        app.processEvents()
        entry = widget.selected_entry()
        assert entry is not None and entry.status == "ok" and entry.can_clean
        assert widget.clean_button.isEnabled()

        assert widget.trigger_clean(EMA_ENTRY_ID)
        assert widget._thread is not None and widget._thread.wait(3000)
        app.processEvents()
        entry = widget.selected_entry()
        assert entry is not None and entry.status == "missing"
    finally:
        widget.finish()
        widget.deleteLater()
        app.processEvents()


def test_remove_ema_addon_locked_exe_leaves_install_intact(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # K9-3: çalışan yan süreç exe'yi kilitlediğinde yarım silme olmaz, açık hata döner.
    from artemis.channels.voice import ema_addon

    addon = tmp_path / "ema"
    (addon / "_internal").mkdir(parents=True)
    (addon / "artemis-ema.exe").write_bytes(b"MZ")
    (addon / "_internal" / "torch.dll").write_bytes(b"x")
    marker = ema_addon_version_file(addon)
    marker.write_text("0.2.9\n", encoding="utf-8")

    def locked(src: object, dst: object) -> None:
        raise PermissionError(32, "kullanımda")

    monkeypatch.setattr(ema_addon.os, "replace", locked)
    with pytest.raises(RuntimeError, match="kullanımda"):
        ema_addon.remove_ema_addon(addon_dir=addon)
    assert (addon / "artemis-ema.exe").is_file()
    assert (addon / "_internal" / "torch.dll").is_file()
    assert sorted(p.name for p in tmp_path.iterdir()) == ["ema", "ema.version"]

    monkeypatch.undo()
    assert ema_addon.remove_ema_addon(addon_dir=addon) is True
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize(
    "bad_name",
    ["artemis-ema.exe:evil", "sub/NUL.txt", "CON", "lib/com1.dll", "bad|name.txt", "trail. "],
)
def test_zip_member_rejects_windows_reserved_and_ads_names(tmp_path: Path, bad_name: str) -> None:
    """#59: ADS (`:`), aygıt adları ve sondaki nokta/boşluk Windows'ta başka dosyaya yazar."""
    with pytest.raises(ValueError, match="Windows'ta geçersiz"):
        ema_addon._validate_zip_member_path(bad_name, tmp_path.resolve())


def test_zip_member_allows_normal_bundle_names(tmp_path: Path) -> None:
    for name in ("_internal/torch/lib/c10.dll", "hf/hub/models--a--b/refs/main", "console.txt"):
        ema_addon._validate_zip_member_path(name, tmp_path.resolve())


def test_version_marker_outside_tree_unchanged_digest_and_edge_cases(tmp_path: Path) -> None:
    addon_dir = tmp_path / "engines" / "ema"
    exe_name = _exe_name()
    zip_bytes = _build_zip_bytes({exe_name: b"fake-ema-binary", "_internal/a.dll": b"dll"})
    digest = hashlib.sha256(zip_bytes).hexdigest()
    asset, zip_url, manifest_url = ema_addon.ema_release_urls("0.2.8")

    def fake_fetch(url: str) -> bytes:
        return f"{digest}  {asset}\n".encode() if url == manifest_url else zip_bytes

    ema_addon.install_ema_addon(addon_dir=addon_dir, version="0.2.8", url_fetcher=fake_fetch)
    marker = ema_addon_version_file(addon_dir)
    assert marker == tmp_path / "engines" / "ema.version"
    assert ema_addon.installed_version(addon_dir) == "0.2.8"

    # İşaretçi eklenti ağacının dışındadır; değişmesi ya da silinmesi ağaç özetini değiştirmez.
    digest_with_marker = ema_pin.tree_digest(addon_dir)
    marker.write_text("0.2.9\n", encoding="utf-8")
    assert ema_pin.tree_digest(addon_dir) == digest_with_marker
    marker.unlink()
    assert ema_pin.tree_digest(addon_dir) == digest_with_marker
    assert ema_addon.installed_version(addon_dir) is None

    # Geçersiz/bozuk işaretçi içerikleri None döner.
    for bad in (b"", b"   ", b"0.0.0\n", b"invalid\n", b"\xff\xfe"):
        marker.write_bytes(bad)
        assert ema_addon.installed_version(addon_dir) is None

    # Kaldırma işaretçiyi de temizler.
    marker.write_text("0.2.8\n", encoding="utf-8")
    assert ema_addon.remove_ema_addon(addon_dir=addon_dir) is True
    assert not marker.exists()


def test_widget_ema_outdated_badge_and_one_click_update(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pytest.importorskip("PySide6")
    from PySide6.QtWidgets import QApplication

    from artemis.channels.desktop.voice_model_manager import VoiceModelManagerWidget
    from artemis.i18n import set_language

    app = QApplication.instance() or QApplication([])
    cfg = _write_config(tmp_path)
    addon_dir = tmp_path / "engines" / "ema"
    silero_dir = tmp_path / "silero"
    silero_dir.mkdir()
    (silero_dir / silero.SILERO_MODEL_NAME).write_bytes(b"s")
    dfn3_dir = tmp_path / "dfn3"
    dfn3_dir.mkdir()

    exe_name = _exe_name()
    old_zip = _build_zip_bytes({exe_name: b"ema-0.2.8"})
    old_sha = hashlib.sha256(old_zip).hexdigest()
    old_asset, old_url, old_manifest = ema_addon.ema_release_urls("0.2.8")
    def fetch_old(url: str) -> bytes:
        return f"{old_sha}  {old_asset}\n".encode() if url == old_manifest else old_zip

    ema_addon.install_ema_addon(
        addon_dir=addon_dir,
        version="0.2.8",
        url_fetcher=fetch_old,
    )

    new_exe = b"ema-0.2.9"
    new_zip = _build_zip_bytes({exe_name: new_exe})
    new_asset, new_url, new_manifest = ema_addon.ema_release_urls("0.2.9")
    stage = tmp_path / "pin_stage"
    stage.mkdir()
    (stage / exe_name).write_bytes(new_exe)
    new_tree_sha = ema_pin.tree_digest(stage)

    monkeypatch.setattr(ema_pin, "EMA_ADDON_VERSION", "0.2.9")
    monkeypatch.setattr(ema_pin, "EMA_RELEASE_TAG", "v0.2.9")
    monkeypatch.setattr(ema_pin, "EMA_ZIP_SHA256", hashlib.sha256(new_zip).hexdigest())
    monkeypatch.setattr(ema_pin, "EMA_EXE_SHA256", hashlib.sha256(new_exe).hexdigest())
    monkeypatch.setattr(ema_pin, "EMA_TREE_SHA256", new_tree_sha)

    def fetch_new(url: str) -> bytes:
        if url == new_url:
            return new_zip
        if url == new_manifest:
            return f"{hashlib.sha256(new_zip).hexdigest()}  {new_asset}\n".encode()
        raise AssertionError(url)

    common = {
        "whisper_installed": lambda _n: None,
        "piper_models_dir": tmp_path / "models",
        "silero_dir": silero_dir,
        "dfn3_dir": dfn3_dir,
        "ema_dir": addon_dir,
        "hf_cache_roots": (),
    }
    widget = VoiceModelManagerWidget(
        cfg,
        inventory_fn=lambda p: inventory_voice_models(p, **common),
        verify_fn=lambda eid, p: verify_voice_model(eid, p, **common),
        download_fn=lambda eid, p: download_voice_model(
            eid, p, url_fetcher=fetch_new, **common
        ),
        clean_fn=lambda eid, p: clean_voice_model(eid, p, **common),
    )
    try:
        assert widget.select_entry(EMA_ENTRY_ID)
        entry = widget.selected_entry()
        assert entry is not None and entry.status == "outdated"
        assert entry.integrity == "version_mismatch"
        assert widget.download_button.text() == "Güncelle"
        assert widget.download_button.isEnabled()
        assert "Güncelleme gerekli" in widget.model_list.currentItem().text()
        assert "Güncelleme: 1" in widget.summary_label.text()

        # İngilizce yerelleştirme rozet ve düğme metinlerini doğrular.
        set_language("en")
        widget.apply_entries(widget.entries())
        assert widget.select_entry(EMA_ENTRY_ID)
        assert widget.download_button.text() == "Update"
        assert "Update required" in widget.model_list.currentItem().text()
        set_language("tr")
        widget.apply_entries(widget.entries())
        assert widget.select_entry(EMA_ENTRY_ID)

        # Tek tıkla Güncelle yeni sürümü indirir ve durumu Hazır yapar.
        assert widget.trigger_download(EMA_ENTRY_ID)
        assert widget._thread is not None and widget._thread.wait(3000)
        app.processEvents()
        updated = widget.selected_entry()
        assert updated is not None and updated.status == "ok"
        assert ema_addon.installed_version(addon_dir) == "0.2.9"
        assert widget.download_button.text() == "Kur"
        assert not widget.download_button.isEnabled()
        assert "Hazır" in widget.model_list.currentItem().text()
    finally:
        set_language("tr")
        widget.finish()
        widget.deleteLater()
        app.processEvents()


def test_install_emits_phases_and_cleans_only_own_stale_temps(tmp_path: Path) -> None:
    """Kurulum aşamaları sırayla bildirilir; yalnız kendi öneklerimizdeki artıklar silinir."""
    engines_dir = tmp_path / "engines"
    engines_dir.mkdir(parents=True)
    addon_dir = engines_dir / "ema"

    # Kendi öneklerimiz (temizlenmeli).
    stale_zip = engines_dir / ".ema-ab12.zip.tmp"
    stale_zip.write_bytes(b"half")
    stale_extract = engines_dir / ".ema-extract-old"
    stale_extract.mkdir()
    (stale_extract / "junk.bin").write_bytes(b"j")
    stale_stage = engines_dir / ".ema-stage-old"
    stale_stage.mkdir()
    stale_bak = engines_dir / ".ema.bak-old"
    stale_bak.mkdir()
    stale_del = engines_dir / ".ema.del-old"
    stale_del.mkdir()

    # Kendi öneğimiz OLMAYAN dosyalar/klasörler (asla dokunulmamalı).
    keep_file = engines_dir / "kullanici-notu.txt"
    keep_file.write_text("sakla", encoding="utf-8")
    keep_dir = engines_dir / "baska-motor"
    keep_dir.mkdir()
    (keep_dir / "veri.bin").write_bytes(b"123")
    keep_partial_prefix = engines_dir / ".ema-not-a-zip.txt"
    keep_partial_prefix.write_text("sakla", encoding="utf-8")

    exe_name = _exe_name()
    zip_bytes = _build_zip_bytes({exe_name: b"fake-ema-binary", "weights.bin": b"w" * 4096})
    digest = hashlib.sha256(zip_bytes).hexdigest()
    asset, zip_url, manifest_url = ema_addon.ema_release_urls("0.2.9")

    def fake_fetch(url: str) -> bytes:
        return f"{digest}  {asset}\n".encode() if url == manifest_url else zip_bytes

    phases: list[str] = []
    ema_addon.install_ema_addon(
        addon_dir=addon_dir,
        version="0.2.9",
        url_fetcher=fake_fetch,
        phase=phases.append,
    )

    assert phases == ["downloading", "extracting", "verifying", "installing"]
    assert not stale_zip.exists()
    assert not stale_extract.exists()
    assert not stale_stage.exists()
    assert not stale_bak.exists()
    assert not stale_del.exists()
    # Yabancı dosyalar tamamen korunur.
    assert keep_file.read_text(encoding="utf-8") == "sakla"
    assert (keep_dir / "veri.bin").read_bytes() == b"123"
    assert keep_partial_prefix.read_text(encoding="utf-8") == "sakla"
    # Kilit dosyası serbest bırakma yarışını önlemek için korunur, ama yeni kurulum kilidi alabilir.
    assert (engines_dir / ema_addon.EMA_INSTALL_LOCK_NAME).exists()
    with ema_addon._ema_install_lock(addon_dir):
        pass


def test_install_exclusive_lock_blocks_concurrent_install(tmp_path: Path) -> None:
    """Bir EMA kurulumu sürerken ikinci kurulum reddedilir ve ilk kurulumu bozmaz."""
    import threading

    engines_dir = tmp_path / "engines"
    addon_dir = engines_dir / "ema"
    exe_name = _exe_name()
    zip_bytes = _build_zip_bytes({exe_name: b"fake-ema-binary"})
    digest = hashlib.sha256(zip_bytes).hexdigest()
    asset, zip_url, manifest_url = ema_addon.ema_release_urls("0.2.9")

    entered = threading.Event()
    release = threading.Event()

    def slow_fetch(url: str) -> bytes:
        if url == manifest_url:
            return f"{digest}  {asset}\n".encode()
        entered.set()
        assert release.wait(5)
        return zip_bytes

    errors: list[BaseException] = []

    def worker() -> None:
        try:
            ema_addon.install_ema_addon(
                addon_dir=addon_dir,
                version="0.2.9",
                url_fetcher=slow_fetch,
            )
        except BaseException as exc:  # noqa: BLE001
            errors.append(exc)

    thread = threading.Thread(target=worker)
    thread.start()
    try:
        assert entered.wait(3)
        assert (engines_dir / ema_addon.EMA_INSTALL_LOCK_NAME).exists()
        with pytest.raises(RuntimeError, match="zaten sürüyor"):
            ema_addon.install_ema_addon(
                addon_dir=addon_dir,
                version="0.2.9",
                url_fetcher=lambda u: f"{digest}  {asset}\n".encode()
                if u == manifest_url
                else zip_bytes,
            )
    finally:
        release.set()
        thread.join(timeout=5)
    assert errors == []
    assert (addon_dir / exe_name).is_file()
    assert (engines_dir / ema_addon.EMA_INSTALL_LOCK_NAME).exists()
    with ema_addon._ema_install_lock(addon_dir):
        pass


def test_install_exclusive_lock_blocks_cross_process_and_does_not_mask_open_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Başka süreç kilidi tutarken kurulum meşguliyet hatası verir; açma OSError'ı maskelenmez."""
    import os
    import subprocess
    import sys

    repo_root = Path(__file__).resolve().parent.parent
    engines_dir = tmp_path / "engines"
    addon_dir = engines_dir / "ema"
    exe_name = _exe_name()
    zip_bytes = _build_zip_bytes({exe_name: b"fake-ema-binary"})
    digest = hashlib.sha256(zip_bytes).hexdigest()
    asset, _zip_url, manifest_url = ema_addon.ema_release_urls("0.2.9")

    holder_code = (
        "import sys\n"
        "from pathlib import Path\n"
        "from artemis.channels.voice.ema_addon import _ema_install_lock\n"
        f"with _ema_install_lock(Path({str(addon_dir)!r})):\n"
        "    print('LOCKED', flush=True)\n"
        "    sys.stdin.readline()\n"
    )
    existing_pp = os.environ.get("PYTHONPATH", "")
    py_path = f"{repo_root}{os.pathsep}{existing_pp}" if existing_pp else str(repo_root)
    env = {**os.environ, "PYTHONUTF8": "1", "PYTHONPATH": py_path}
    proc = subprocess.Popen(
        [sys.executable, "-c", holder_code],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        env=env,
    )
    try:
        assert proc.stdout is not None
        ready = proc.stdout.readline().strip()
        assert ready == "LOCKED", f"alt süreç kilidi alamadı: {ready!r}"
        with pytest.raises(RuntimeError, match="zaten sürüyor"):
            ema_addon.install_ema_addon(
                addon_dir=addon_dir,
                version="0.2.9",
                url_fetcher=lambda u: f"{digest}  {asset}\n".encode()
                if u == manifest_url
                else zip_bytes,
            )
    finally:
        if proc.stdin is not None:
            proc.stdin.write("\n")
            proc.stdin.flush()
            proc.stdin.close()
        out_rc = proc.wait(timeout=10)
    assert out_rc == 0

    # Alt süreç çıktıktan sonra kilit dosyası kalır ama kurulum kilidi yeniden alabilir.
    assert (engines_dir / ema_addon.EMA_INSTALL_LOCK_NAME).exists()
    installed = ema_addon.install_ema_addon(
        addon_dir=addon_dir,
        version="0.2.9",
        url_fetcher=lambda u: f"{digest}  {asset}\n".encode()
        if u == manifest_url
        else zip_bytes,
    )
    assert installed.is_file()

    # Kilit dosyası açma izin hatası (PermissionError) "zaten sürüyor" olarak maskelenmez.
    def deny_open(*_args: object, **_kwargs: object) -> int:
        raise PermissionError("klasör salt okunur")

    monkeypatch.setattr(os, "open", deny_open)
    with (
        pytest.raises(PermissionError, match="salt okunur"),
        ema_addon._ema_install_lock(addon_dir),
    ):
        pass


def test_widget_ema_size_hint_phases_and_double_click_guard(tmp_path: Path) -> None:
    """Öncesinde indirme/disk boyutu, kurulumda aşama/yüzde ve çift tıklama koruması çalışır."""
    import threading

    pytest.importorskip("PySide6")
    from PySide6.QtWidgets import QApplication

    from artemis.channels.desktop.voice_model_manager import VoiceModelManagerWidget
    from artemis.i18n import set_language

    app = QApplication.instance() or QApplication([])
    cfg = _write_config(tmp_path)
    addon_dir = tmp_path / "engines" / "ema"
    silero_dir = tmp_path / "silero"
    silero_dir.mkdir()
    (silero_dir / silero.SILERO_MODEL_NAME).write_bytes(b"s")
    dfn3_dir = tmp_path / "dfn3"
    dfn3_dir.mkdir()

    common = {
        "whisper_installed": lambda _n: None,
        "piper_models_dir": tmp_path / "models",
        "silero_dir": silero_dir,
        "dfn3_dir": dfn3_dir,
        "ema_dir": addon_dir,
        "hf_cache_roots": (),
    }
    widget = VoiceModelManagerWidget(
        cfg,
        inventory_fn=lambda p: inventory_voice_models(p, **common),
    )
    try:
        assert widget.select_entry(EMA_ENTRY_ID)
        assert "İndirme ~280 MB, diskte ~680 MB" in widget.detail_label.text()

        # Yüzde ve aşama metinleri arayüzde görünür (TR ve EN).
        gen = widget._generation
        widget._on_task_progress(gen, 5_000_000, 10_000_000)
        assert "%50" in widget.status_label.text()
        assert "5.0 MB / 10.0 MB" in widget.status_label.text()

        for stage, expected in (
            ("downloading", "İndiriliyor…"),
            ("extracting", "Açılıyor…"),
            ("verifying", "Doğrulanıyor…"),
            ("installing", "Kuruluyor…"),
        ):
            widget._on_task_phase(gen, stage)
            assert widget.status_label.text() == expected

        set_language("en")
        widget.show_all_check.setChecked(True)
        widget.apply_entries(widget.entries())
        assert widget.select_entry(EMA_ENTRY_ID)
        assert "Download ~280 MB, ~680 MB on disk" in widget.detail_label.text()
        widget._on_task_phase(widget._generation, "verifying")
        assert widget.status_label.text() == "Verifying…"
        set_language("tr")
        widget.show_all_check.setChecked(False)

        # İkinci tıklama çalışan kurulumu tekrar başlatmaz.
        started = threading.Event()
        release = threading.Event()

        def slow_download(_eid: str, _cfg: Path):
            started.set()
            release.wait(5)
            return widget.entries()[0]

        widget._custom_download_fn = slow_download
        widget._download_fn = slow_download
        assert widget.trigger_download(EMA_ENTRY_ID) is True
        assert started.wait(3)
        assert widget.trigger_download(EMA_ENTRY_ID) is False
        release.set()
        assert widget._thread is not None and widget._thread.wait(3000)
        app.processEvents()

        # Kurulum sonrası gerçek disk boyutu gösterilir (sabit 680 MB değil).
        addon_dir.mkdir(parents=True, exist_ok=True)
        (addon_dir / _exe_name()).write_bytes(b"X" * 2048)
        widget.refresh()
        assert widget.select_entry(EMA_ENTRY_ID)
        assert "2.0 KB" in widget.detail_label.text()
        assert "680 MB" not in widget.detail_label.text()
    finally:
        set_language("tr")
        widget.finish()
        widget.deleteLater()
        app.processEvents()
