"""Kullanıcı tarafından eklenen Piper sesleri (içe aktarma ve kimlikle indirme) testleri."""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest
import yaml

from artemis.channels.voice import silero
from artemis.channels.voice.model_health import (
    download_piper_voice_by_id,
    import_piper_voice_files,
    inventory_voice_models,
)

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

try:  # `checks` işinde PySide6 yok; keşif doğrulaması yalnız masaüstü işinde koşar
    from artemis.channels.desktop import voice_preview
except ImportError:
    voice_preview = None


def _assert_discovered(cfg: Path, name: str) -> None:
    if voice_preview is not None:
        assert name in voice_preview.discover_piper_voices(cfg)


def _write_config(tmp_path: Path) -> Path:
    cfg = tmp_path / "config.yaml"
    cfg.write_text(yaml.safe_dump({}, allow_unicode=True), encoding="utf-8")
    return cfg


def _common_dirs(tmp_path: Path) -> dict[str, object]:
    silero_dir = tmp_path / "silero"
    silero_dir.mkdir(exist_ok=True)
    (silero_dir / silero.SILERO_MODEL_NAME).write_bytes(b"s")
    dfn3_dir = tmp_path / "dfn3"
    dfn3_dir.mkdir(exist_ok=True)
    return {
        "whisper_installed": lambda _n: None,
        "silero_dir": silero_dir,
        "dfn3_dir": dfn3_dir,
        "ema_dir": tmp_path / "ema",
        "hf_cache_roots": (),
    }


def test_import_piper_voice_copies_pair_and_appears_in_discovery(tmp_path: Path) -> None:
    cfg = _write_config(tmp_path)
    src_dir = tmp_path / "imports"
    src_dir.mkdir()
    src_onnx = src_dir / "fr_FR-siwis-medium.onnx"
    src_json = src_dir / "fr_FR-siwis-medium.onnx.json"
    src_onnx.write_bytes(b"onnx-data")
    src_json.write_text('{"audio": {"sample_rate": 22050}}', encoding="utf-8")

    entry = import_piper_voice_files(src_onnx, cfg, **_common_dirs(tmp_path))  # type: ignore[arg-type]
    assert entry.id == "piper:fr_FR-siwis-medium"
    assert entry.status == "ok"
    assert entry.can_clean is True

    models_dir = cfg.parent / "models"
    assert (models_dir / "fr_FR-siwis-medium.onnx").read_bytes() == b"onnx-data"
    json_text = (models_dir / "fr_FR-siwis-medium.onnx.json").read_text(encoding="utf-8")
    assert json.loads(json_text) == {"audio": {"sample_rate": 22050}}
    _assert_discovered(cfg, "fr_FR-siwis-medium")


def test_import_piper_voice_rejects_missing_json(tmp_path: Path) -> None:
    cfg = _write_config(tmp_path)
    src_dir = tmp_path / "imports"
    src_dir.mkdir()
    src_onnx = src_dir / "de_DE-thorsten-medium.onnx"
    src_onnx.write_bytes(b"onnx-only")

    with pytest.raises(FileNotFoundError, match=r"\.onnx\.json"):
        import_piper_voice_files(src_onnx, cfg, **_common_dirs(tmp_path))  # type: ignore[arg-type]

    assert not (cfg.parent / "models" / "de_DE-thorsten-medium.onnx").exists()


@pytest.mark.parametrize(
    "bad_json",
    [
        "{bozuk",
        "[]",
        "{}",
        '{"audio": {}}',
        '{"audio": {"sample_rate": 0}}',
        '{"audio": {"sample_rate": true}}',
    ],
)
def test_import_piper_voice_rejects_bad_json_and_missing_sample_rate(
    tmp_path: Path, bad_json: str
) -> None:
    cfg = _write_config(tmp_path)
    src_dir = tmp_path / "imports"
    src_dir.mkdir()
    src_onnx = src_dir / "es_ES-davefx-medium.onnx"
    src_json = src_dir / "es_ES-davefx-medium.onnx.json"
    src_onnx.write_bytes(b"onnx-data")
    src_json.write_text(bad_json, encoding="utf-8")

    with pytest.raises(ValueError):
        import_piper_voice_files(src_onnx, cfg, **_common_dirs(tmp_path))  # type: ignore[arg-type]

    assert not (cfg.parent / "models" / "es_ES-davefx-medium.onnx").exists()


def test_import_piper_voice_refuses_overwrite_unless_confirmed(tmp_path: Path) -> None:
    cfg = _write_config(tmp_path)
    src_dir = tmp_path / "imports"
    src_dir.mkdir()
    src_onnx = src_dir / "it_IT-riccardo-x_low.onnx"
    src_json = src_dir / "it_IT-riccardo-x_low.onnx.json"
    src_onnx.write_bytes(b"v1-onnx")
    src_json.write_text('{"audio": {"sample_rate": 16000}}', encoding="utf-8")

    common = _common_dirs(tmp_path)
    import_piper_voice_files(src_onnx, cfg, **common)  # type: ignore[arg-type]

    src_onnx.write_bytes(b"v2-onnx")
    with pytest.raises(FileExistsError):
        import_piper_voice_files(src_onnx, cfg, overwrite=False, **common)  # type: ignore[arg-type]
    assert (cfg.parent / "models" / "it_IT-riccardo-x_low.onnx").read_bytes() == b"v1-onnx"

    updated = import_piper_voice_files(src_onnx, cfg, overwrite=True, **common)  # type: ignore[arg-type]
    assert updated.status == "ok"
    assert (cfg.parent / "models" / "it_IT-riccardo-x_low.onnx").read_bytes() == b"v2-onnx"


def test_download_piper_voice_by_id_validation_and_urls(tmp_path: Path) -> None:
    cfg = _write_config(tmp_path)
    seen_urls: list[str] = []
    expected_onnx = (
        "https://huggingface.co/rhasspy/piper-voices/resolve/main/"
        "de/de_DE/thorsten/medium/de_DE-thorsten-medium.onnx?download=true"
    )
    expected_json = (
        "https://huggingface.co/rhasspy/piper-voices/resolve/main/"
        "de/de_DE/thorsten/medium/de_DE-thorsten-medium.onnx.json?download=true"
    )

    def fake_fetch(url: str) -> bytes:
        seen_urls.append(url)
        if url == expected_onnx:
            return b"de-onnx-bytes"
        if url == expected_json:
            return b'{"audio": {"sample_rate": 22050}}'
        raise AssertionError(f"Beklenmeyen URL: {url}")

    common = _common_dirs(tmp_path)
    for bad_id in ("", "../evil", "invalid", "de_DE", "tr_TR-onlyone", "DE_de-name-low"):
        with pytest.raises(ValueError, match="Geçersiz Piper"):
            download_piper_voice_by_id(bad_id, cfg, url_fetcher=fake_fetch, **common)  # type: ignore[arg-type]
    assert seen_urls == []

    entry = download_piper_voice_by_id(
        "de_DE-thorsten-medium",
        cfg,
        url_fetcher=fake_fetch,
        **common,  # type: ignore[arg-type]
    )
    assert seen_urls == [expected_onnx, expected_json]
    assert entry.id == "piper:de_DE-thorsten-medium"
    assert entry.status == "ok"
    _assert_discovered(cfg, "de_DE-thorsten-medium")


def test_widget_import_and_id_download_updates_settings_piper_combo(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pytest.importorskip("PySide6")
    from PySide6.QtWidgets import QApplication

    from artemis.channels.desktop import voice_settings_section
    from artemis.channels.desktop.settings_panel import SettingsPanel
    from artemis.channels.desktop.voice_model_manager import VoiceModelManagerWidget
    from artemis.channels.voice import stt_catalog
    from tests.test_settings_panel import config

    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(stt_catalog, "installed_path", lambda _n: None)
    cfg = config(tmp_path)
    common = _common_dirs(tmp_path)

    src_dir = tmp_path / "imports"
    src_dir.mkdir()
    src_onnx = src_dir / "fr_FR-siwis-medium.onnx"
    src_json = src_dir / "fr_FR-siwis-medium.onnx.json"
    src_onnx.write_bytes(b"fr-onnx")
    src_json.write_text('{"audio": {"sample_rate": 22050}}', encoding="utf-8")

    def fake_fetch(url: str) -> bytes:
        if url.endswith(".onnx.json?download=true"):
            return b'{"audio": {"sample_rate": 22050}}'
        return b"de-onnx"

    panel = SettingsPanel(cfg)
    widget = VoiceModelManagerWidget(
        cfg,
        inventory_fn=lambda p: inventory_voice_models(p, **common),  # type: ignore[arg-type]
        import_piper_fn=lambda s, p, ow: import_piper_voice_files(
            s, p, overwrite=ow, **common  # type: ignore[arg-type]
        ),
        download_piper_id_fn=lambda vid, p: download_piper_voice_by_id(
            vid, p, url_fetcher=fake_fetch, **common  # type: ignore[arg-type]
        ),
    )
    widget.models_changed.connect(
        lambda entries: voice_settings_section.sync_voice_models_from_manager(panel, entries)
    )
    try:
        # Geçersiz kimlik arka plan işi başlatmadan durum etiketinde reddedilir.
        widget.piper_id_input.setText("bad-id")
        assert not widget.trigger_download_piper_id()
        assert "Geçersiz Piper" in widget.status_label.text()

        # Dosyadan içe aktarma Piper açılır listesine hemen yansır.
        assert widget.trigger_import_piper(src_onnx)
        assert widget._thread is not None and widget._thread.wait(3000)
        app.processEvents()
        piper_items = [
            panel.piper_voice_combo.itemText(i)
            for i in range(panel.piper_voice_combo.count())
        ]
        assert "fr_FR-siwis-medium" in piper_items

        # Resmi kimlikle indirme Piper açılır listesine hemen yansır.
        widget.piper_id_input.setText("de_DE-thorsten-medium")
        assert widget.trigger_download_piper_id()
        assert widget._thread is not None and widget._thread.wait(3000)
        app.processEvents()
        piper_items = [
            panel.piper_voice_combo.itemText(i)
            for i in range(panel.piper_voice_combo.count())
        ]
        assert "de_DE-thorsten-medium" in piper_items

        # Demo kipinde yeni kontroller devre dışı kalır.
        widget.set_demo(True)
        assert not widget.import_piper_button.isEnabled()
        assert not widget.piper_id_input.isEnabled()
        assert not widget.piper_id_download_button.isEnabled()
    finally:
        widget.finish()
        widget.deleteLater()
        panel.finish_inventory()
        panel.deleteLater()
        app.processEvents()
