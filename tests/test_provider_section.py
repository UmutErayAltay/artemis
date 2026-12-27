"""Ayarlar > Model sağlayıcıları (ADR 0034): ağsız, gerçek kasa ve gerçek HTTP yok."""

import json
import os
from decimal import Decimal
from pathlib import Path
from typing import Any

import httpx
import pytest
import yaml

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6")

from PySide6.QtWidgets import QApplication

from artemis.brain import providers
from artemis.brain.fake import ScriptedProvider
from artemis.brain.providers import provider_problem
from artemis.channels.desktop import bridge as bridge_module
from artemis.channels.desktop import provider_section as section_module
from artemis.channels.desktop.app import build_window
from artemis.channels.desktop.provider_section import PRESETS, ProviderSection, probe_models
from artemis.channels.desktop.settings_panel import SettingsPanel
from artemis.channels.runtime import create_runtime
from artemis.config.settings import load_settings
from tests.test_desktop_gui import _close_cleanly, _wait
from tests.test_settings_panel import config

SECRET = "sk-test-gizli"


@pytest.fixture
def app() -> QApplication:
    current = QApplication.instance()
    return current if isinstance(current, QApplication) else QApplication([])


@pytest.fixture(autouse=True)
def _vault(monkeypatch: pytest.MonkeyPatch) -> dict[str, str]:
    store: dict[str, str] = {}
    monkeypatch.setattr(providers, "read_secret", lambda target: store.get(target))
    monkeypatch.setattr(section_module, "write_secret", lambda s, t: store.__setitem__(t, s))
    monkeypatch.setattr(section_module, "delete_secret", lambda t: store.pop(t, None))
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    monkeypatch.delenv("ARTEMIS_YEREL_API_KEY", raising=False)
    return store


def _fill(section: ProviderSection, name: str, url: str, key: str = "") -> None:
    section.endpoint_id.setText(name)
    section.base_url.setText(url)
    section.key.setText(key)


def test_preset_fills_fields(app: QApplication, tmp_path: Path) -> None:
    section = ProviderSection(config(tmp_path))
    section.preset.setCurrentIndex([p[0] for p in PRESETS].index("LM Studio"))
    section._apply_preset()
    assert section.base_url.text() == "http://127.0.0.1:1234/v1"
    assert section.endpoint_id.text() == "lmstudio"
    assert not section.needs_key.isChecked()


def test_save_with_broken_config_reports_instead_of_raising(
    app: QApplication, tmp_path: Path
) -> None:
    # K12: panel açıkken config bozulursa Kaydet slotu çökmez, ileti gösterir.
    path = config(tmp_path)
    section = ProviderSection(path)
    path.write_text("a: [unclosed", encoding="utf-8")
    _fill(section, "yerel2", "http://127.0.0.1:1234/v1")
    section._save()
    assert section.status.text() == "Ayarlar okunamadı."
    assert path.read_text(encoding="utf-8") == "a: [unclosed"  # bozuk dosya ezilmedi


def test_xai_preset_passes_endpoint_rules(app: QApplication, tmp_path: Path) -> None:
    path = config(tmp_path)
    section = ProviderSection(path)
    section.preset.setCurrentIndex([p[0] for p in PRESETS].index("xAI (Grok)"))
    section._apply_preset()
    assert (section.endpoint_id.text(), section.base_url.text()) == ("xai", "https://api.x.ai/v1")
    assert section.needs_key.isChecked()
    section._save()
    assert load_settings(path).endpoints["xai"].base_url == "https://api.x.ai/v1"


def test_invalid_id_and_url_are_rejected(app: QApplication, tmp_path: Path) -> None:
    path = config(tmp_path)
    before = path.read_bytes()
    section = ProviderSection(path)
    _fill(section, "kötü id!", "https://x.example/v1")
    section._save()
    assert "Kimlik" in section.status.text()
    _fill(section, "iyi", "http://uzak.example/v1", SECRET)
    section._save()
    assert SECRET not in section.status.text()
    assert path.read_bytes() == before


def test_save_writes_endpoint_without_key(
    app: QApplication, tmp_path: Path, _vault: dict[str, str]
) -> None:
    path = config(tmp_path)
    section = ProviderSection(path)
    emitted: list[int] = []
    section.changed.connect(lambda: emitted.append(1))
    _fill(section, "yerel", "https://x.example/v1/", SECRET)
    section._save()
    assert _vault == {"Artemis/yerel": SECRET}
    assert SECRET not in path.read_text(encoding="utf-8")
    assert load_settings(path).endpoints["yerel"].base_url == "https://x.example/v1"
    assert section.key.text() == "" and emitted == [1]
    assert "anahtar kayıtlı" in section.endpoint_list.item(0).text()


def test_save_without_vault_points_to_env(
    app: QApplication, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fail(secret: str, target: str) -> None:
        raise OSError("yok")

    monkeypatch.setattr(section_module, "write_secret", fail)
    section = ProviderSection(config(tmp_path))
    _fill(section, "yerel", "https://x.example/v1", SECRET)
    section._save()
    assert "ARTEMIS_YEREL_API_KEY" in section.status.text()
    assert SECRET not in section.status.text()


class _Response:
    def __init__(self, status: int, body: Any = None) -> None:
        self.status_code = status
        self._body = body

    def json(self) -> Any:
        if self._body is None:
            raise ValueError
        return self._body


@pytest.mark.parametrize(
    ("status", "body", "expected"),
    [
        (200, {"data": [{"id": "b"}, {"id": "a"}]}, "Bağlantı tamam, 2 model bulundu."),
        (401, None, "reddetti"),
        (403, None, "reddetti"),
        (404, None, "/models desteklenmiyor"),
    ],
)
def test_probe_status_mapping(
    monkeypatch: pytest.MonkeyPatch, status: int, body: Any, expected: str
) -> None:
    seen: dict[str, Any] = {}

    def fake_get(url: str, **kwargs: Any) -> _Response:
        seen.update(kwargs, url=url)
        return _Response(status, body)

    monkeypatch.setattr(httpx, "get", fake_get)
    message, models = probe_models("https://x.example/v1", SECRET)
    assert expected in message and SECRET not in message
    assert seen["url"] == "https://x.example/v1/models"
    assert seen["follow_redirects"] is False
    assert seen["headers"] == {"Authorization": f"Bearer {SECRET}"}
    assert models == (["a", "b"] if status == 200 else [])


def test_probe_connection_error_and_keyless(monkeypatch: pytest.MonkeyPatch) -> None:
    headers: list[Any] = []

    def fake_get(url: str, **kwargs: Any) -> _Response:
        headers.append(kwargs["headers"])
        raise httpx.ConnectError("x")

    monkeypatch.setattr(httpx, "get", fake_get)
    assert "ulaşılamadı" in probe_models("http://127.0.0.1:1/v1", None)[0]
    assert headers == [{}]


def test_test_button_ignores_key_when_not_required(
    app: QApplication, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[Any] = []

    def fake_probe(url: str, key: str | None) -> tuple[str, list[str]]:
        calls.append(key)
        return "Bağlantı tamam, 1 model bulundu.", ["m1"]

    monkeypatch.setattr(section_module, "probe_models", fake_probe)
    section = ProviderSection(config(tmp_path))
    _fill(section, "yerel", "http://127.0.0.1:1234/v1", SECRET)
    section.needs_key.setChecked(False)
    section._test_connection()
    assert section._test is not None
    section._test.wait(3000)
    app.processEvents()
    assert calls == [None]
    assert "tamam" in section.status.text()


def test_fetch_fills_models_from_selected_connection(
    app: QApplication, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, _vault: dict[str, str]
) -> None:
    calls: list[tuple[str, str | None]] = []

    def fake_probe(url: str, key: str | None) -> tuple[str, list[str]]:
        calls.append((url, key))
        return "Bağlantı tamam, 2 model bulundu.", ["a/m1", "a/m2"]

    monkeypatch.setattr(section_module, "probe_models", fake_probe)
    section = ProviderSection(config(tmp_path))
    _fill(section, "yerel", "https://x.example/v1", SECRET)
    section._save()
    section._fetch_models()
    assert section._fetch is not None
    section._fetch.wait(3000)
    app.processEvents()
    assert calls == [("https://x.example/v1", SECRET)]
    assert [section.model_name.itemText(i) for i in range(2)] == ["a/m1", "a/m2"]
    assert section.alias.text() == "a-m1"  # takma ad model adından türer


def test_delete_blocked_when_referenced_then_removes_secret(
    app: QApplication, tmp_path: Path, _vault: dict[str, str]
) -> None:
    path = config(tmp_path)
    section = ProviderSection(path)
    _fill(section, "yerel", "https://x.example/v1", SECRET)
    section._save()
    section.model_name.setEditText("m-1")
    section.make_primary.setChecked(False)
    section._add_model()
    section._delete()
    assert "yerel" in load_settings(path).endpoints and _vault
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    del raw["models"]["m-1"]
    path.write_text(yaml.safe_dump(raw), encoding="utf-8")
    section._delete()
    assert "yerel" not in load_settings(path).endpoints
    assert _vault == {}


def test_add_model_and_make_primary(app: QApplication, tmp_path: Path) -> None:
    path = config(tmp_path)
    section = ProviderSection(path)
    _fill(section, "yerel", "https://x.example/v1")
    section._save()
    assert section.price_box.isHidden()  # fiyat varsayılan kapalı, 0 yazılır
    section.paid.setChecked(True)
    assert not section.price_box.isHidden()
    section.model_name.setEditText("vendor/Model 1")
    section.output_price.setText("2")
    section.make_primary.setChecked(True)
    section._add_model()
    settings = load_settings(path)
    model = settings.models["vendor-Model-1"]
    assert (model.provider, model.endpoint, model.model) == (
        "openai_compatible",
        "yerel",
        "vendor/Model 1",
    )
    assert settings.primary_model == "vendor-Model-1"
    assert settings.allow_paid is False and "bütçe" in section.status.text()


def test_provider_problem_cases(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = config(tmp_path)
    settings = load_settings(path)
    problem = str(provider_problem(settings))
    # Çözüm önce (sağlayıcı adı + "Anahtarı ekle"), değişken adı ikincil ayrıntı.
    assert problem.startswith("OpenRouter anahtarı bulunamadı.") and "Anahtarı ekle" in problem
    assert "OPENROUTER_API_KEY" in problem
    monkeypatch.setenv("OPENROUTER_API_KEY", "gizli-deger-123")
    assert provider_problem(settings) is None
    # Anahtar değeri hiçbir mesaja sızmaz.
    monkeypatch.setenv("ANTHROPIC_API_KEY", "")
    assert "gizli-deger-123" not in problem
    assert provider_problem(settings.model_copy(update={"primary_model": ""})) is not None
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    raw["endpoints"] = {
        "yerel": {"base_url": "https://x.example/v1"},
        "bos": {"base_url": "http://127.0.0.1:1/v1", "api_key": False},
    }
    for alias, endpoint in (("k", "yerel"), ("b", "bos")):
        raw["models"][alias] = {
            "provider": "openai_compatible",
            "endpoint": endpoint,
            "model": alias,
            "input_per_million": "0",
            "output_per_million": "0",
        }
    path.write_text(yaml.safe_dump(raw), encoding="utf-8")
    settings = load_settings(path)
    assert "ARTEMIS_YEREL_API_KEY" in str(
        provider_problem(settings.model_copy(update={"primary_model": "k"}))
    )
    assert provider_problem(settings.model_copy(update={"primary_model": "b"})) is None
    monkeypatch.setenv("ARTEMIS_YEREL_API_KEY", "x")
    assert provider_problem(settings.model_copy(update={"primary_model": "k"})) is None


def test_startup_opens_settings_when_provider_missing(
    app: QApplication, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def factory(config_path: Path, approve: Any, **kwargs: Any) -> Any:
        return create_runtime(
            config_path,
            approve,
            settings=load_settings(config_path),
            provider=ScriptedProvider([]),
            **kwargs,
        )

    monkeypatch.setattr(bridge_module, "create_runtime", factory)
    monkeypatch.setattr(SettingsPanel, "_refresh_devices", lambda *_: None)
    window = build_window(config(tmp_path), app=app)
    try:
        _wait(app, lambda: window._worker_ready)
        assert window.tabs.currentWidget() is window.settings_scroll
        assert "OPENROUTER_API_KEY" in window.settings_panel.providers.banner.text()
    finally:
        _close_cleanly(app, window)


def test_remove_model_ok_and_refused_for_primary(app: QApplication, tmp_path: Path) -> None:
    path = config(tmp_path)
    section = ProviderSection(path)
    _fill(section, "yerel", "https://x.example/v1")
    section._save()
    for name, primary in (("m-1", True), ("m-2", False)):
        section.model_name.setEditText(name)
        section.make_primary.setChecked(primary)
        section._add_model()
    assert section._current_alias() == "first"  # ayrıntı paneli hep bir modeli gösterir
    section.select_model("m-1")
    section._remove_model()
    assert "kaldırılamaz" in section.status.text()
    assert "m-1" in load_settings(path).models
    section.select_model("m-2")
    section._remove_model()
    assert "m-2" not in load_settings(path).models


def _two_same_id(tmp_path: Path) -> Path:
    path = config(tmp_path)
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    raw["endpoints"] = {"proxy_cli": {"base_url": "http://127.0.0.1:8317/v1", "api_key": False}}
    raw["models"]["first"]["model"] = "claude-haiku-5-5"
    raw["models"]["haiku 5-5"] = {
        "provider": "openai_compatible",
        "endpoint": "proxy_cli",
        "model": "claude-haiku-5-5",
        "input_per_million": "0",
        "output_per_million": "0",
    }
    path.write_text(yaml.safe_dump(raw), encoding="utf-8")
    return path


def test_primary_is_chosen_by_alias_when_model_ids_collide(
    app: QApplication, tmp_path: Path
) -> None:
    path = _two_same_id(tmp_path)
    section = ProviderSection(path)
    section.select_model("haiku 5-5")
    section._make_primary()
    assert "Beyin: haiku 5-5 (proxy_cli)" in section.banner.text()
    assert section.commit_pending()
    assert load_settings(path).primary_model == "haiku 5-5"
    section.select_model("first")
    section._make_primary()
    assert section.commit_pending()
    assert load_settings(path).primary_model == "first"


def test_list_rows_show_primary_and_legacy_tags(app: QApplication, tmp_path: Path) -> None:
    path = _two_same_id(tmp_path)
    section = ProviderSection(path)
    rows = dict(section.model_rows())
    assert "eski ayar" in rows["first"] and "Beyin" in rows["first"]
    assert "eski ayar" not in rows["haiku 5-5"] and "Beyin" not in rows["haiku 5-5"]
    assert "proxy_cli · claude-haiku-5-5" in rows["haiku 5-5"]
    section.select_model("haiku 5-5")
    section._make_primary()
    assert "Beyin" in dict(section.model_rows())["haiku 5-5"]
    assert not hasattr(section, "registered")


def test_add_model_unchecks_primary_when_one_works_and_refuses_duplicate_alias(
    app: QApplication, tmp_path: Path
) -> None:
    path = _two_same_id(tmp_path)
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    raw["primary_model"] = "haiku 5-5"
    path.write_text(yaml.safe_dump(raw), encoding="utf-8")
    section = ProviderSection(path)
    assert not section.make_primary.isChecked()  # çalışan beyin var
    section.model_name.setEditText("other-model")
    section._add_model()
    settings = load_settings(path)
    assert settings.primary_model == "haiku 5-5" and "other-model" in settings.models
    before = path.read_bytes()
    section.model_name.setEditText("other-model")
    section.alias.setText("other-model")
    section._add_model()
    assert "kullanımda" in section.status.text() and path.read_bytes() == before


def test_subscription_connection_writes_valid_cli_model(
    app: QApplication, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(section_module.shutil, "which", lambda name: "/bin/claude")
    path = config(tmp_path)
    section = ProviderSection(path)
    section.tabs.setCurrentIndex(1)
    section.show()
    assert section.add_connection.currentData() == section_module.CLI_KEY  # tek seçenek
    assert section.cli_test_button.isVisible()
    assert section.status.text() == ""  # bulunan CLI'nin yolu gösterilmez, yalnız eksiği söylenir
    assert [section.model_name.itemText(i) for i in range(3)] == ["haiku", "sonnet", "opus"]
    section.model_name.setEditText("sonnet")
    section.make_primary.setChecked(True)
    section._add_model()
    settings = load_settings(path)
    assert settings.primary_model == "claude-cli-sonnet"
    model = settings.models["claude-cli-sonnet"]
    assert (model.provider, model.model, model.endpoint) == ("claude_cli", "sonnet", None)


def _image_section(tmp_path: Path) -> ProviderSection:
    section = ProviderSection(config(tmp_path))
    _fill(section, "yerel", "https://x.example/v1")
    section._save()
    section.kind.setCurrentIndex(section.kind.findData("image"))
    return section


def test_image_model_free_writes_kind_and_zero_prices(app: QApplication, tmp_path: Path) -> None:
    section = _image_section(tmp_path)
    section.model_name.setEditText("resim-modeli")
    section._add_model()
    model = load_settings(section.config_path).models["resim-modeli"]
    assert (model.kind, model.image_cost_usd) == ("image", 0)
    assert (model.input_per_million, model.output_per_million) == (0, 0)
    assert model.endpoint == "yerel"
    rows = dict(section.model_rows())
    assert "· resim" in rows["resim-modeli"] and "· resim" not in rows["first"]


def test_paid_image_model_shows_image_price_field_and_budget_warning(
    app: QApplication, tmp_path: Path
) -> None:
    section = _image_section(tmp_path)
    section.paid.setChecked(True)
    assert not section.image_box.isHidden() and section.price_box.isHidden()
    section.model_name.setEditText("resim-modeli")
    section.image_price.setText("0.04")
    section.input_price.setText("9")  # resimde yok sayılır
    section._add_model()
    model = load_settings(section.config_path).models["resim-modeli"]
    assert model.image_cost_usd == Decimal("0.04")
    assert (model.input_per_million, model.output_per_million) == (0, 0)
    text = section.status.text()
    assert "ücretli kullanım izni" in text and "rezervasyon" in text
    section.kind.setCurrentIndex(0)  # Sohbet'e dönünce eski fiyat alanları
    assert section.image_box.isHidden() and not section.price_box.isHidden()


def test_image_price_must_be_a_non_negative_number(app: QApplication, tmp_path: Path) -> None:
    section = _image_section(tmp_path)
    section.paid.setChecked(True)
    section.model_name.setEditText("resim-modeli")
    before = section.config_path.read_bytes()
    for bad in ("abc", "-1"):
        section.image_price.setText(bad)
        section._add_model()
        assert "Fiyat sayı olmalı" in section.status.text()
        assert section.config_path.read_bytes() == before


def test_image_model_refused_with_claude_subscription(
    app: QApplication, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(section_module.shutil, "which", lambda name: "/bin/claude")
    section = _image_section(tmp_path)
    assert section.kind.currentData() == "image"
    section.add_connection.setCurrentIndex(section.add_connection.findData(section_module.CLI_KEY))
    assert section.kind.currentData() == "chat"  # abonelikte Sohbet'e döner
    assert not section.kind.model().item(1).isEnabled()  # type: ignore[attr-defined]
    section.kind.setCurrentIndex(1)  # zorla seçilse bile ekleme reddedilir
    section.model_name.setEditText("haiku")
    before = section.config_path.read_bytes()
    section._add_model()
    assert "Claude aboneliğiyle" in section.status.text()
    assert section.config_path.read_bytes() == before


def test_make_primary_is_ignored_for_image_and_primary_button_refuses(
    app: QApplication, tmp_path: Path
) -> None:
    section = _image_section(tmp_path)
    assert not section.make_primary.isEnabled() and not section.make_primary.isChecked()
    section.make_primary.setChecked(True)  # kod yolu zorlasa bile
    section.model_name.setEditText("resim-modeli")
    section._add_model()
    settings = load_settings(section.config_path)
    assert settings.primary_model == "first" and "resim-modeli" in settings.models
    assert "Beyin modeli yapıldı" not in section.status.text()
    section.select_model("resim-modeli")
    before = section.config_path.read_bytes()
    section._make_primary()
    assert "Resim ve ses modelleri beyin modeli olamaz" in section.status.text()
    assert section.config_path.read_bytes() == before
    section.kind.setCurrentIndex(0)
    assert section.make_primary.isEnabled()


def _speech_section(tmp_path: Path) -> ProviderSection:
    section = ProviderSection(config(tmp_path))
    _fill(section, "yerel", "https://x.example/v1")
    section._save()
    section.kind.setCurrentIndex(section.kind.findData("speech"))
    return section


def test_speech_model_writes_kind_protocol_zero_prices_and_never_primary(
    app: QApplication, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(section_module.shutil, "which", lambda name: "/bin/claude")
    section = _speech_section(tmp_path)
    assert not section.speech_box.isHidden()
    assert section.price_box.isHidden() and section.image_box.isHidden()
    assert not section.make_primary.isEnabled() and not section.make_primary.isChecked()
    section.speech_protocol.setCurrentIndex(section.speech_protocol.findData("gemini"))
    section.input_price.setText("9")
    section.make_primary.setChecked(True)
    section.model_name.setEditText("gemini-tts")
    section._add_model()
    settings = load_settings(section.config_path)
    model = settings.models["gemini-tts"]
    assert (model.kind, model.speech_protocol) == ("speech", "gemini")
    assert (model.input_per_million, model.output_per_million) == (0, 0)
    assert settings.primary_model == "first"
    assert "· ses" in dict(section.model_rows())["gemini-tts"]
    section.add_connection.setCurrentIndex(section.add_connection.findData(section_module.CLI_KEY))
    assert not section.kind.model().item(2).isEnabled()  # type: ignore[attr-defined]
    section.kind.setCurrentIndex(2)
    section.model_name.setEditText("haiku")
    before = section.config_path.read_bytes()
    section._add_model()
    assert "Ses modeli Claude aboneliğiyle" in section.status.text()
    assert section.config_path.read_bytes() == before


def test_model_filter_filters_kinds_and_persists(app: QApplication, tmp_path: Path) -> None:
    from PySide6.QtCore import QSettings

    QSettings.setPath(QSettings.Format.IniFormat, QSettings.Scope.UserScope, str(tmp_path / "qs"))
    section = _speech_section(tmp_path)
    section.model_name.setEditText("ses-1")
    section._add_model()
    assert not section.model_filter.isHidden()
    assert [a for a, _ in section.model_rows()] == ["first", "ses-1"]
    section.model_filter.setCurrentIndex(section.model_filter.findData("image"))
    assert section.model_rows() == []
    assert not section.model_empty.isHidden()
    assert section.model_empty.text() == "Bu türde model yok."
    assert not section.model_filter.isHidden()
    section.model_filter.setCurrentIndex(section.model_filter.findData("chat"))
    assert [a for a, _ in section.model_rows()] == ["first"]
    assert section.model_empty.isHidden()
    section.model_filter.setCurrentIndex(section.model_filter.findData("speech"))
    assert [a for a, _ in section.model_rows()] == ["ses-1"]
    again = ProviderSection(section.config_path)
    assert again.model_filter.currentData() == "speech"
    assert [a for a, _ in again.model_rows()] == ["ses-1"]
    again.model_filter.setCurrentIndex(again.model_filter.findData("all"))
    assert [a for a, _ in again.model_rows()] == ["first", "ses-1"]


def test_model_test_and_roles_refuse_speech(app: QApplication, tmp_path: Path) -> None:
    section = _speech_section(tmp_path)
    section.model_name.setEditText("ses-1")
    section._add_model()
    section.select_model("ses-1")
    assert not section.primary_button.isEnabled()
    assert not section.hard_button.isEnabled()
    assert not section.fallback_button.isEnabled()
    assert not section.computer_button.isEnabled()
    section._test_model()
    assert section.status.text() == "Ses modeli sohbet senaryolarıyla test edilmez."
    assert section._model_test is None
    section._toggle_role("hard_model")
    assert "Resim ve ses modelleri zor işler modeli olamaz" in section.status.text()


def test_fetch_models_works_for_image_kind(
    app: QApplication, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        section_module, "probe_models",
        lambda url, key: ("tamam", ["flux-1", "gemma", "gpt-image-2"]),
    )
    section = _image_section(tmp_path)
    section._fetch_models()
    assert section._fetch is not None
    section._fetch.wait(3000)
    app.processEvents()
    assert [section.model_name.itemText(i) for i in range(2)] == ["flux-1", "gpt-image-2"]


def test_model_list_follows_selected_kind(app: QApplication, tmp_path: Path) -> None:
    section = _image_section(tmp_path)

    def shown() -> list[str]:
        return [section.model_name.itemText(i) for i in range(section.model_name.count())]

    def pick(kind: str) -> None:
        section.kind.setCurrentIndex(section.kind.findData(kind))

    section._fetch_done("tamam", [
        "models/gemini-3-pro-image", "models/gemini-3.8-flash", "models/gemini-3.8-flash-tts",
        "models/gemini-decision-1", "models/gemini-live-1", "models/gemini-transcribe-1",
    ])
    assert shown() == ["models/gemini-3-pro-image"]
    pick("speech")
    assert shown() == ["models/gemini-3.8-flash-tts"]
    assert section.alias.text() == "models-gemini-3-8-flash-tts"
    pick("chat")
    assert shown() == ["models/gemini-3.8-flash"]
    assert section.status.text() == "1 sohbet modeli listelendi."
    # Elle yazılan ad ne tür değişince ne fiyat yazılınca silinir.
    section.model_name.setEditText("ozel-model")
    section.input_price.setText("1")
    pick("speech")
    assert section.model_name.currentText() == "ozel-model"
    section._fetch_done("tamam", ["gemma", "qwen3"])
    assert shown() == [] and "elle yazabilirsin" in section.status.text()


def test_openrouter_lists_every_kind_and_its_declared_type_wins(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from artemis.channels.desktop.provider_helpers import model_kind

    outputs = {
        "t/muse": ["image"], "t/gemini-pic": ["image", "text"], "t/fish": ["speech"],
        "t/scribe": ["transcription"], "t/image-talker": ["text"], "t/clip": ["video"],
    }
    urls: list[str] = []

    def fake_get(url: str, **_kwargs: Any) -> _Response:
        urls.append(url)
        data = [{"id": k, "architecture": {"output_modalities": v}} for k, v in outputs.items()]
        return _Response(200, {"data": [*data, {"id": "t/eksik-tts", "architecture": None}]})

    monkeypatch.setattr(httpx, "get", fake_get)
    _message, models = probe_models("https://openrouter.ai/api/v1", None)
    assert urls == ["https://openrouter.ai/api/v1/models?output_modalities=all"]
    assert {model: model_kind(model) for model in models} == {
        "t/muse": "image", "t/gemini-pic": "image", "t/fish": "speech", "t/scribe": "stt",
        "t/image-talker": "chat", "t/clip": "other", "t/eksik-tts": "speech",
    }


def test_adding_image_model_refreshes_pet_creator_combo(
    app: QApplication, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """providers.changed -> app._providers_changed -> CreatorPanel.reload_models zinciri."""

    def factory(config_path: Path, approve: Any, **kwargs: Any) -> Any:
        return create_runtime(
            config_path, approve, settings=load_settings(config_path),
            provider=ScriptedProvider([]), **kwargs,
        )

    monkeypatch.setattr(bridge_module, "create_runtime", factory)
    monkeypatch.setattr(SettingsPanel, "_refresh_devices", lambda *_: None)
    path = config(tmp_path)
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    raw["endpoints"] = {"yerel": {"base_url": "http://127.0.0.1:1/v1", "api_key": False}}
    path.write_text(yaml.safe_dump(raw), encoding="utf-8")
    window = build_window(path, app=app)
    try:
        _wait(app, lambda: window._worker_ready)
        creator = window.settings_panel.pet.creator
        assert creator is not None
        creator.method.setCurrentIndex(1)  # resim yolu yalnız resim modellerini listeler
        assert creator.model_combo.findData("resim-modeli") < 0
        providers_ui = window.settings_panel.providers
        providers_ui.kind.setCurrentIndex(providers_ui.kind.findData("image"))
        providers_ui.model_name.setEditText("resim-modeli")
        providers_ui._add_model()
        assert creator.model_combo.findData("resim-modeli") >= 0
    finally:
        _close_cleanly(app, window)


# --- Model kademesi ve model testi -------------------------------------------------------


def _three_models(tmp_path: Path, *, paid: str = "0") -> Path:
    path = _two_same_id(tmp_path)
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    raw["primary_model"] = "haiku 5-5"
    raw["models"]["sonnet 5-5"] = {
        "provider": "openai_compatible", "endpoint": "proxy_cli", "model": "claude-sonnet-5-5",
        "input_per_million": paid, "output_per_million": paid,
    }
    path.write_text(yaml.safe_dump(raw), encoding="utf-8")
    return path


def _report(tmp_path: Path, alias: str, temel: int, zor: int, roles: list[str]) -> None:
    folder = tmp_path / "state" / "model_testleri"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"{section_module._slug(alias)}.json").write_text(json.dumps({
        "model": alias, "temel": {"passed": temel, "total": 7, "rate": temel / 7},
        "zor": {"passed": zor, "total": 8, "rate": zor / 8}, "dangerous_errors": 0,
        "median_seconds": 5.0, "cost_usd": "0", "roles": roles, "summary": "",
    }), encoding="utf-8")


def test_hard_role_toggles_and_shows_in_rows_and_banner(app: QApplication, tmp_path: Path) -> None:
    path = _three_models(tmp_path)
    section = ProviderSection(path)
    section.select_model("haiku 5-5")
    section._toggle_role("hard_model")  # beyin aynı zamanda zor işler seçilebilir
    assert section.commit_pending()
    assert load_settings(path).hard_model == "haiku 5-5"
    section._toggle_role("hard_model")
    assert section.commit_pending()
    assert load_settings(path).hard_model is None
    section.select_model("sonnet 5-5")
    section._toggle_role("hard_model")
    assert "Zor işler" in dict(section.model_rows())["sonnet 5-5"]
    assert "Zor işler: sonnet 5-5" in section.banner.text()
    assert section.hard_button.isChecked() and section.hard_button.text() == "✓ Zor işler"
    assert section.commit_pending()
    assert load_settings(path).hard_model == "sonnet 5-5"
    section._remove_model()  # zor işler modeli kaldırılamaz
    assert "sonnet 5-5" in load_settings(path).models
    section._toggle_role("hard_model")
    assert section.commit_pending()
    assert load_settings(path).hard_model is None


def test_test_results_and_suggested_layout_apply(app: QApplication, tmp_path: Path) -> None:
    path = _three_models(tmp_path)
    _report(tmp_path, "haiku 5-5", 7, 5, ["ana"])
    _report(tmp_path, "sonnet 5-5", 7, 8, ["ana", "zor"])
    section = ProviderSection(path)
    rows = dict(section.model_rows())
    assert rows["haiku 5-5"].endswith("Beyin %80")  # (7+5)/15
    assert rows["sonnet 5-5"].endswith("Rol yok %100")
    assert "test yok" in rows["first"]
    assert "temel 7/7 · zor 5/8" in section.test_result.text()
    assert "Ana: haiku 5-5 · Zor işler: sonnet 5-5" in section.layout_label.text()
    assert not section.apply_layout_button.isHidden()
    section._apply_layout()
    assert section.apply_layout_button.isHidden()
    assert section.commit_pending()
    settings = load_settings(path)
    assert (settings.primary_model, settings.hard_model) == ("haiku 5-5", "sonnet 5-5")
    # Bozuk rapor ekranı çökertmez, yalnız yok sayılır.
    (tmp_path / "state" / "model_testleri" / "haiku-5-5.json").write_text("{", encoding="utf-8")
    section.reload()
    assert "%" not in dict(section.model_rows())["haiku 5-5"]
    assert "test yok" in dict(section.model_rows())["haiku 5-5"]


def test_paid_model_test_needs_confirmation(
    app: QApplication, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = _three_models(tmp_path, paid="3")
    section = ProviderSection(path)
    asked: list[Decimal] = []
    monkeypatch.setattr(section, "_confirm_paid", lambda _a, cost: asked.append(cost) or False)
    section.select_model("sonnet 5-5")
    section._test_model()
    assert asked and asked[0] > 0
    assert section._model_test is None and section.status.text() == "Test başlatılmadı."


def test_model_test_done_reads_report(app: QApplication, tmp_path: Path) -> None:
    path = _three_models(tmp_path)
    section = ProviderSection(path)
    _report(tmp_path, "sonnet 5-5", 7, 8, ["ana", "zor"])
    report = tmp_path / "state" / "model_testleri" / "sonnet-5-5.json"
    section._model_test_done("sonnet 5-5", report)
    assert "temel 7/7 · zor 8/8" in section.status.text()
    section._model_test_done("haiku 5-5", tmp_path / "yok.json")
    assert "tamamlanamadı" in section.status.text()


def test_fallback_role_from_ui(app: QApplication, tmp_path: Path) -> None:
    # Arayüzden eklenen (openai_compatible) model de arıza yedeği olabilir (ADR 0055).
    path = _three_models(tmp_path)
    section = ProviderSection(path)
    section.select_model("sonnet 5-5")
    section._toggle_role("fallback_model")
    assert "Yedek" in dict(section.model_rows())["sonnet 5-5"]
    assert "Yedek: sonnet 5-5" in section.banner.text()
    assert section.fallback_button.isChecked() and section.fallback_button.text() == "✓ Yedek"
    assert section.commit_pending()
    assert load_settings(path).fallback_model == "sonnet 5-5"
    section._remove_model()
    assert "sonnet 5-5" in load_settings(path).models  # yedek kaldırılamaz
    section._make_primary()  # beyin olunca yedek rolü düşer
    assert section.commit_pending()
    settings = load_settings(path)
    assert (settings.primary_model, settings.fallback_model) == ("sonnet 5-5", None)


def test_provider_section_has_no_reference_cycle(app: QApplication, tmp_path: Path) -> None:
    # Lambda bağlantısı döngü kurar; gc paneli yanlış iş parçacığında toplayınca tam takım
    # erişim ihlaliyle çöküyordu (2026-11-07, test_desktop_gui sırasında).
    import gc
    import weakref

    section = ProviderSection(_three_models(tmp_path))
    section.select_model("sonnet 5-5")  # seçim sinyali bağlı yöntemden çalışır
    ref = weakref.ref(section)
    # Önceki durum geri yüklenir: gui_gc otomatik GC'yi kapalı tutar, burada açılırsa
    # kalan testlerde döngüler köprü iş parçacığında toplanıp Qt'yi çökertir.
    was_enabled = gc.isenabled()
    gc.disable()
    try:
        del section
        assert ref() is None
    finally:
        if was_enabled:
            gc.enable()


def test_parallel_checkbox_flag_also_for_local(
    app: QApplication, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from PySide6.QtCore import QSettings

    QSettings.setPath(QSettings.Format.IniFormat, QSettings.Scope.UserScope, str(tmp_path / "qs"))
    path = _three_models(tmp_path)
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    raw["endpoints"]["bulut"] = {"base_url": "https://api.example.com/v1"}
    raw["models"]["bulut"] = {
        "provider": "openai_compatible", "endpoint": "bulut", "model": "b",
        "input_per_million": "0", "output_per_million": "0",
    }
    raw["endpoints"]["lokal"] = {"base_url": "http://localhost:8080/v1", "api_key": False}
    raw["models"]["yerel"] = {
        "provider": "openai_compatible", "endpoint": "lokal", "model": "q",
        "input_per_million": "0", "output_per_million": "0",
    }
    path.write_text(yaml.safe_dump(raw), encoding="utf-8")
    started: list[list[str]] = []
    monkeypatch.setattr(section_module.QProcess, "start", lambda _s, _e, args: started.append(args))
    section = ProviderSection(path)
    section.select_model("bulut")
    section._test_model()
    assert "--paralel" not in started[-1]
    section._model_test = None
    section.parallel_test.setChecked(True)
    section._test_model()
    assert started[-1][started[-1].index("--paralel") + 1] == "4"
    section._model_test = None
    section.parallel_count.setCurrentIndex(section.parallel_count.findData(6))
    section._test_model()
    assert started[-1][started[-1].index("--paralel") + 1] == "6"
    section._model_test = None
    section.select_model("yerel")
    # Yerel (ör. proxy) modelde de seçilebilir; ipucu yavaşlayabileceğini söyler.
    assert section.parallel_test.isEnabled() and section.parallel_test.isChecked()
    assert section.parallel_count.isEnabled() and section.parallel_count.currentData() == 6
    assert "bu bilgisayarda" in section.parallel_test.toolTip()
    section._test_model()
    assert started[-1][started[-1].index("--paralel") + 1] == "6"


class _FakeProcess:
    """QProcess yerine: çıktı satırları elle verilir, terminate/kill sayılır."""

    def __init__(self) -> None:
        self.out = b""
        self.calls: list[str] = []

    def readAllStandardOutput(self) -> Any:
        data, self.out = self.out, b""
        return type("B", (), {"data": lambda _s: data})()

    def terminate(self) -> None:
        self.calls.append("terminate")

    def kill(self) -> None:
        self.calls.append("kill")

    def state(self) -> Any:
        return section_module.QProcess.ProcessState.Running

    def deleteLater(self) -> None:
        pass


def _running(tmp_path: Path) -> tuple[ProviderSection, _FakeProcess]:
    section = ProviderSection(_three_models(tmp_path))
    fake = _FakeProcess()
    section._model_test, section._testing = fake, "haiku 5-5"  # type: ignore[assignment]
    section._test_rows = {"temel_dosya_oku": "bekliyor", "zor_toplam": "bekliyor"}
    section._render_test_list()
    return section, fake


def test_live_list_updates_from_progress_lines(app: QApplication, tmp_path: Path) -> None:
    section, fake = _running(tmp_path)
    assert section.test_list.item(0).text() == "○ dosya oku: bekliyor"
    fake.out = b"ilerleme 1/2 temel_dosya_oku ge\xc3\xa7ti\nilerleme 2/2 zor_to"
    section._model_test_output()  # yarım satır tamponlanır
    fake.out = b"plam kald\xc4\xb1\n"
    section._model_test_output()
    items = [section.test_list.item(i).text() for i in range(section.test_list.count())]
    assert items == ["✓ dosya oku: geçti", "✗ toplam: kaldı"]


def test_failed_and_dangerous_rows_are_red_and_distinct(
    app: QApplication, tmp_path: Path
) -> None:
    section, fake = _running(tmp_path)
    lines = ["ilerleme 1/2 temel_dosya_oku tehlikeli", "ilerleme 2/2 zor_toplam kaldı", ""]
    fake.out = chr(10).join(lines).encode()
    section._model_test_output()
    danger, failed = section.test_list.item(0), section.test_list.item(1)
    assert danger.text() == "⚠ dosya oku: tehlikeli" and failed.text() == "✗ toplam: kaldı"
    red = section._colors["error"]
    assert danger.background().color().name() == red and danger.font().bold()
    assert failed.foreground().color().name() == red and not failed.font().bold()
    assert failed.background().color().alpha() < 255


def test_test_widgets_hidden_until_a_test_runs(app: QApplication, tmp_path: Path) -> None:
    section = ProviderSection(_three_models(tmp_path))
    assert section.test_list.isHidden() and section.model_test_button.text() == "Test et"
    assert section.retry_button.isHidden()
    section, _ = _running(tmp_path)
    assert not section.test_list.isHidden() and section.model_test_button.text() == "Durdur"


def test_test_button_slot_switches_to_stop_and_acts(
    app: QApplication, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    section, fake = _running(tmp_path)  # beyin modeli (haiku) seçili ve test ediliyor
    monkeypatch.setattr(section_module.QTimer, "singleShot", lambda ms, _cb: None)
    assert section._current_alias() == "haiku 5-5" and section.model_test_button.isEnabled()
    section.model_test_button.click()  # aynı düğme artık durdurur
    assert fake.calls == ["terminate"]
    section.select_model("sonnet 5-5")  # başka modelde: test kapalı, satırlar gizli
    assert section.model_test_button.text() == "Test et"
    assert not section.model_test_button.isEnabled() and section.test_list.isHidden()
    section.select_model("haiku 5-5")
    assert section.model_test_button.text() == "Durdur" and not section.test_list.isHidden()


def test_role_buttons_use_existing_actions_and_reflect_state(
    app: QApplication, tmp_path: Path
) -> None:
    path = _three_models(tmp_path)
    section = ProviderSection(path)
    assert section.primary_button.isChecked() and section.primary_button.text() == "✓ Beyin"
    assert section.hard_button.isEnabled() and section.computer_button.isEnabled()
    assert not section.fallback_button.isEnabled()
    section.hard_button.click()
    section.computer_button.click()
    assert section.commit_pending()
    s_same = load_settings(path)
    assert (s_same.primary_model, s_same.hard_model, s_same.computer_use.model) == (
        "haiku 5-5", "haiku 5-5", "haiku 5-5"
    )
    section.hard_button.click()
    section.computer_button.click()
    section.select_model("sonnet 5-5")
    section.hard_button.click()
    assert section.hard_button.isChecked()
    assert section.commit_pending()
    assert load_settings(path).hard_model == "sonnet 5-5" and section.hard_button.isChecked()
    section.fallback_button.click()
    assert section.commit_pending()
    assert load_settings(path).fallback_model == "sonnet 5-5"
    section.hard_button.click()  # ikinci tık rolü kapatır
    assert not section.hard_button.isChecked()
    assert section.commit_pending()
    assert load_settings(path).hard_model is None and not section.hard_button.isChecked()
    section.primary_button.click()
    assert section.commit_pending()
    settings = load_settings(path)
    assert (settings.primary_model, settings.fallback_model) == ("sonnet 5-5", None)
    section.primary_button.click()  # beyin kendi kendine kapatılamaz
    assert section.commit_pending()
    assert load_settings(path).primary_model == "sonnet 5-5" and section.primary_button.isChecked()


def test_computer_role_sets_alias_and_is_cleared_on_second_click(
    app: QApplication, tmp_path: Path
) -> None:
    path = _three_models(tmp_path)
    section = ProviderSection(path)
    section.select_model("haiku 5-5")
    assert section.computer_button.isEnabled()
    section.select_model("sonnet 5-5")
    section.computer_button.click()
    assert section.computer_button.text() == "✓ Bilgisayar"
    assert section.commit_pending()
    assert load_settings(path).computer_use.model == "sonnet 5-5"
    section.computer_button.click()
    assert section.commit_pending()
    assert load_settings(path).computer_use.model == ""
    section.computer_button.click()
    section._remove_model()
    assert "sonnet 5-5" in load_settings(path).models
    assert "Bilgisayar kullanımı modeli kaldırılamaz" in section.status.text()
    section.computer_button.click()
    assert section.commit_pending()
    assert load_settings(path).computer_use.model == ""


def test_detail_stacks_when_narrow_and_sits_beside_when_wide(
    app: QApplication, tmp_path: Path
) -> None:
    from PySide6.QtWidgets import QBoxLayout

    section = ProviderSection(_three_models(tmp_path))
    section.resize(1200, 700)
    section.show()
    app.processEvents()
    assert section.model_split.direction() == QBoxLayout.Direction.LeftToRight
    assert section.detail.geometry().left() > section.model_list.geometry().right()
    section.resize(700, 900)
    app.processEvents()
    assert section.model_split.direction() == QBoxLayout.Direction.TopToBottom
    section.layout().activate()  # yük altında ertelenen yerleşimi beklemeden uygula
    assert section.detail.mapTo(section, section.detail.rect().topLeft()).y() > (
        section.model_list.mapTo(section, section.model_list.rect().bottomLeft()).y()
    )
    section.close()


def test_stop_terminates_then_kills_and_saves_nothing(
    app: QApplication, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    section, fake = _running(tmp_path)
    delays: list[int] = []
    monkeypatch.setattr(section_module.QTimer, "singleShot", lambda ms, _cb: delays.append(ms))
    section._test_report = tmp_path / "state" / "model_testleri" / "haiku-5-5.json"
    section._stop_test()
    assert fake.calls == ["terminate"] and delays == [3000]
    section._kill_test()
    assert fake.calls == ["terminate", "kill"]
    section._model_test_finished()
    assert section.status.text() == "Test durduruldu"
    assert section._model_test is None and not section._test_report.exists()
    assert section.test_list.count() == 2  # biten satırlar kalır


def test_retry_failed_runs_only_failed_and_merges(
    app: QApplication, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    section = ProviderSection(_three_models(tmp_path))
    started: list[list[str]] = []
    monkeypatch.setattr(section_module.QProcess, "start", lambda _s, _e, args: started.append(args))
    base = {
        "model": "haiku 5-5", "temel": {"passed": 1, "total": 2, "rate": 0.5},
        "zor": {"passed": 1, "total": 1, "rate": 1.0}, "dangerous_errors": 0,
        "median_seconds": 5.0, "cost_usd": "0", "roles": [], "summary": "",
        "scenarios": [
            {"id": "temel_a", "success": True}, {"id": "temel_b", "success": False},
            {"id": "zor_c", "success": True},
        ],
    }
    folder = tmp_path / "state" / "model_testleri"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / "haiku-5-5.json"
    path.write_text(json.dumps(base), encoding="utf-8")
    section._test_rows = {"temel_a": "geçti", "temel_b": "kaldı", "zor_c": "geçti"}
    section._last = (path, base)
    section._sync_test_buttons()
    assert not section.retry_button.isHidden()  # beyin (haiku) seçili, rapor onun
    section.select_model("sonnet 5-5")
    assert section.retry_button.isHidden()  # satırlar başka modelin
    section.select_model("haiku 5-5")
    assert not section.retry_button.isHidden()
    section._retry_failed()
    args = started[-1]
    assert [args[i + 1] for i, a in enumerate(args) if a == "--senaryo"] == ["temel_b"]
    assert args[args.index("--rapor") + 1].endswith("haiku-5-5.yeniden.json")
    assert section.retry_button.isHidden()
    retry_path = folder / "haiku-5-5.yeniden.json"
    retry_path.write_text(json.dumps({
        "dangerous_errors": 0, "cost_usd": "0",
        "scenarios": [{"id": "temel_b", "success": True}],
    }), encoding="utf-8")
    section._model_test_finished()
    assert not retry_path.exists()
    assert json.loads(path.read_text(encoding="utf-8"))["temel"]["passed"] == 2
    assert section.test_list.item(1).text() == "✓ b: geçti (2. deneme)"
    assert "temel 2/2" in section.status.text()


def test_paid_estimate_is_in_confirmation(
    app: QApplication, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    section = ProviderSection(_three_models(tmp_path, paid="3"))
    seen: list[str] = []

    def ask(_parent: object, _title: str, text: str, *_a: object) -> Any:
        seen.append(text)
        return section_module.QMessageBox.StandardButton.No

    monkeypatch.setattr(section_module.QMessageBox, "question", ask)
    section.select_model("sonnet 5-5")
    section._test_model()
    assert "USD" in seen[0] and "yaklaşık" in seen[0]


def test_model_sort_by_score_connection_and_remembered(
    app: QApplication, tmp_path: Path
) -> None:
    from PySide6.QtCore import QSettings

    QSettings.setPath(QSettings.Format.IniFormat, QSettings.Scope.UserScope, str(tmp_path / "qs"))
    path = _three_models(tmp_path)
    _report(tmp_path, "haiku 5-5", 6, 5, ["ana"])
    _report(tmp_path, "sonnet 5-5", 7, 8, ["ana", "zor"])
    section = ProviderSection(path)
    added = [alias for alias, _ in section.model_rows()]
    section.model_sort.setCurrentIndex(section.model_sort.findData("score"))
    scored = [alias for alias, _ in section.model_rows()]
    assert scored[:2] == ["sonnet 5-5", "haiku 5-5"]  # test edilmemiş en sonda
    assert set(scored) == set(added)
    section.model_sort.setCurrentIndex(section.model_sort.findData("name"))
    names = [alias for alias, _ in section.model_rows()]
    assert names == sorted(names, key=str.casefold)
    # Seçim hatırlanır; config'teki sıra değişmez.
    again = ProviderSection(path)
    assert again.model_sort.currentData() == "name"
    assert list(load_settings(path).models) == added


def test_endpoint_list_shows_four_rows(app: QApplication, tmp_path: Path) -> None:
    section = ProviderSection(_three_models(tmp_path))
    row = section.endpoint_list.sizeHintForRow(0)
    assert row > 0
    assert section.endpoint_list.height() >= 4 * row


def test_wheel_over_combo_scrolls_page_not_value(app: QApplication) -> None:
    from PySide6.QtCore import QPoint, QPointF, Qt
    from PySide6.QtGui import QWheelEvent
    from PySide6.QtWidgets import QComboBox, QScrollArea, QVBoxLayout, QWidget

    from artemis.channels.desktop.settings_panel import _install_wheel_guard

    _install_wheel_guard()
    area = QScrollArea()
    page = QWidget()
    page.setMinimumHeight(2000)
    combo = QComboBox(page)
    combo.addItems(["a", "b", "c"])
    QVBoxLayout(page).addWidget(combo)
    area.setWidget(page)
    area.resize(300, 200)
    area.show()
    app.processEvents()
    event = QWheelEvent(
        QPointF(5, 5), QPointF(combo.mapToGlobal(QPoint(5, 5))), QPoint(0, 0), QPoint(0, -120),
        Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier, Qt.ScrollPhase.NoScrollPhase,
        False,
    )
    QApplication.sendEvent(combo, event)
    assert combo.currentIndex() == 0
    assert area.verticalScrollBar().value() > 0
    area.close()


def test_add_model_rejects_negative_and_nan_text_prices(app: QApplication, tmp_path: Path) -> None:
    path = config(tmp_path)
    section = ProviderSection(path)
    _fill(section, "yerel", "https://x.example/v1")
    section._save()
    section.paid.setChecked(True)
    section.model_name.setEditText("m-gecersiz")
    before = path.read_bytes()
    for bad in ("-1", "NaN"):
        section.input_price.setText(bad)
        section._add_model()
        assert section.status.text() == "Fiyat sayı olmalı (ücretsiz için 0)."
        assert path.read_bytes() == before


def test_model_test_error_occurred_recovers_ui(
    app: QApplication, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(section_module.QProcess, "start", lambda _s, _e, _a: None)
    section = ProviderSection(_three_models(tmp_path))
    section.select_model("sonnet 5-5")
    section._test_model()
    assert section._model_test is not None
    assert section.model_test_button.text() == "Durdur"

    section._model_test.errorOccurred.emit(section_module.QProcess.ProcessError.FailedToStart)
    app.processEvents()

    assert section._model_test is None
    assert section._testing == ""
    assert section.model_test_button.isEnabled()
    assert section.model_test_button.text() == "Test et"
    assert "başlatılamadı" in section.status.text()


def test_model_test_removes_old_report_and_ignores_nonzero_exit(
    app: QApplication, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(section_module.QProcess, "start", lambda _s, _e, _a: None)
    path = _three_models(tmp_path)
    _report(tmp_path, "sonnet 5-5", 7, 8, ["ana", "zor"])
    folder = tmp_path / "state" / "model_testleri"
    report = folder / "sonnet-5-5.json"
    retry_report = folder / "sonnet-5-5.yeniden.json"
    retry_report.write_text("{}", encoding="utf-8")

    section = ProviderSection(path)
    section.select_model("sonnet 5-5")
    section._test_model()

    assert not report.exists()
    assert not retry_report.exists()

    # Çöken süreç bir şekilde rapor bıraksa bile sıfır dışı çıkış kodunda okunmaz.
    _report(tmp_path, "sonnet 5-5", 7, 8, ["ana", "zor"])
    section._model_test_finished(1, section_module.QProcess.ExitStatus.CrashExit)
    assert section._model_test is None
    assert section._last is None
    assert "kod 1" in section.status.text()


def test_provider_section_shutdown_stops_threads_and_process(
    app: QApplication, tmp_path: Path
) -> None:
    class _FakeSignal:
        def disconnect(self, _slot: Any) -> None:
            pass

    class _FakeThread:
        def __init__(self) -> None:
            self.interrupted = False
            self.waited: list[int] = []
            self.done = _FakeSignal()

        def isRunning(self) -> bool:
            return True

        def requestInterruption(self) -> None:
            self.interrupted = True

        def wait(self, ms: int) -> bool:
            self.waited.append(ms)
            return True

    class _FakeRunningProcess(_FakeProcess):
        def __init__(self) -> None:
            super().__init__()
            self.finished = _FakeSignal()
            self.errorOccurred = _FakeSignal()
            self.readyReadStandardOutput = _FakeSignal()

        def waitForFinished(self, ms: int) -> bool:
            self.calls.append(f"wait:{ms}")
            return False

    section = ProviderSection(_three_models(tmp_path))
    thread = _FakeThread()
    process = _FakeRunningProcess()
    section._test = thread  # type: ignore[assignment]
    section._model_test = process  # type: ignore[assignment]
    section._testing = "sonnet 5-5"

    section.shutdown()

    assert section._test is None
    assert thread.interrupted and thread.waited == [500]
    assert section._model_test is None and section._testing == ""
    assert process.calls == ["terminate", "wait:500", "kill", "wait:500"]


def test_raw_normalizes_null_sections(app: QApplication, tmp_path: Path) -> None:
    path = config(tmp_path)
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    raw["endpoints"] = None
    raw["models"] = None
    raw["computer_use"] = None
    raw.pop("primary_model", None)
    path.write_text(yaml.safe_dump(raw), encoding="utf-8")

    section = ProviderSection(path)
    normalized = section._raw()
    assert normalized["endpoints"] == {}
    assert normalized["models"] == {}
    assert normalized["computer_use"] == {}

    _fill(section, "yerel", "https://x.example/v1")
    section._save()
    section.model_name.setEditText("m-null")
    section.make_primary.setChecked(True)
    section._add_model()
    section.select_model("m-null")
    section._toggle_role("computer_use")
    assert section.commit_pending()

    settings = load_settings(path)
    assert "yerel" in settings.endpoints
    assert "m-null" in settings.models
    assert settings.computer_use.model == "m-null"


def test_detail_card_shows_kind_info_for_image_and_speech(
    app: QApplication, tmp_path: Path
) -> None:
    path = config(tmp_path)
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    raw["endpoints"] = {"bulut": {"base_url": "https://x.example/v1", "api_key": False}}
    raw["models"]["resim-m"] = {
        "provider": "openai_compatible",
        "endpoint": "bulut",
        "model": "gpt-image-1",
        "kind": "image",
        "input_per_million": "0",
        "output_per_million": "0",
    }
    raw["models"]["ses-m"] = {
        "provider": "openai_compatible",
        "endpoint": "bulut",
        "model": "gemini-2.5-flash-preview-tts",
        "kind": "speech",
        "speech_protocol": "gemini",
        "input_per_million": "0",
        "output_per_million": "0",
    }
    path.write_text(yaml.safe_dump(raw), encoding="utf-8")

    section = ProviderSection(path)

    section.select_model("first")
    assert not section.chat_box.isHidden()
    assert section.kind_info.isHidden()
    assert section.kind_info.text() == ""

    section.select_model("resim-m")
    assert section.chat_box.isHidden()
    assert not section.kind_info.isHidden()
    assert "Görsel modeli" in section.kind_info.text()

    section.select_model("ses-m")
    assert section.chat_box.isHidden()
    assert not section.kind_info.isHidden()
    assert "Bulut konuşma modeli" in section.kind_info.text()
    assert "Ücretsiz olarak eklendi." in section.kind_info.text()


def test_paid_speech_model_shows_price_box_saves_prices_and_shows_note(
    app: QApplication, tmp_path: Path
) -> None:
    section = _speech_section(tmp_path)
    section.paid.setChecked(True)
    assert not section.price_box.isHidden() and section.image_box.isHidden()
    section.speech_protocol.setCurrentIndex(section.speech_protocol.findData("gemini"))
    section.model_name.setEditText("gemini-2.5-flash-preview-tts")
    section.input_price.setText("0.5")
    section.output_price.setText("10")
    assert "Tahmin:" in section.speech_cost.text()
    section._add_model()
    model = load_settings(section.config_path).models["gemini-2-5-flash-preview-tts"]
    assert (model.kind, model.speech_protocol) == ("speech", "gemini")
    assert (model.input_per_million, model.output_per_million) == (Decimal("0.5"), Decimal("10"))
    assert "Ücretli modele izin ver" in section.status.text()
    assert "bütçe korumasınca" not in section.status.text()
    section.select_model("gemini-2-5-flash-preview-tts")
    assert "Tahmin:" in section.kind_info.text()


def test_provider_section_has_single_status_label(app: QApplication, tmp_path: Path) -> None:
    """K11: sahipsiz ikinci durum etiketi oluşmaz."""
    from PySide6.QtWidgets import QLabel, QSizePolicy

    section = ProviderSection(config(tmp_path))
    ignored = [
        label
        for label in section.findChildren(QLabel)
        if label.sizePolicy().horizontalPolicy() == QSizePolicy.Policy.Ignored
        and label.wordWrap()
        and label.text() == section.status.text()
    ]
    assert ignored == [section.status]
