"""Hafif model kipi (ADR 0092): otomatik kural ve yerel uç nokta tanıma."""

from __future__ import annotations

import pytest

from artemis.brain.light_mode import is_local_endpoint, light_mode_on
from artemis.config.settings import EndpointConfig, ModelConfig

ENDPOINTS = {
    "yerel": EndpointConfig(base_url="http://127.0.0.1:1234/v1", api_key=False),
    "bulut": EndpointConfig(base_url="https://api.example.com/v1"),
}


def _model(provider: str = "openrouter", name: str = "x/y", **extra: object) -> ModelConfig:
    if provider == "openai_compatible":
        extra.setdefault("endpoint", "bulut")
    return ModelConfig.model_validate(
        {"provider": provider, "model": name, "input_per_million": 0, "output_per_million": 0,
         **extra}
    )


@pytest.mark.parametrize(
    ("model", "expected"),
    [
        (_model("ollama", "qwen3:30b"), True),
        (_model("openai_compatible", "m", endpoint="yerel"), True),
        (_model("openai_compatible", "m", endpoint="bulut"), False),
        (_model("openrouter", "meta/llama:free"), True),
        (_model("openrouter", "anthropic/claude-sonnet"), False),
        (_model("anthropic", "claude-x"), False),
        (_model("claude_cli", "sonnet"), False),
        # Yerel proxy arkasındaki güçlü bulut modeli yerel sayılmaz.
        (_model("openai_compatible", "claude-sonnet-5-5", endpoint="yerel"), False),
        (_model("openai_compatible", "gemini-4-hydrogen", endpoint="yerel"), False),
        (_model("openai_compatible", "gpt-6-luna", endpoint="yerel"), False),
        (_model("openai_compatible", "gpt-oss:20b", endpoint="yerel"), True),
        (_model("ollama", "gemini-local"), True),
        # Açık değer otomatiği ezer: iki yönde.
        (_model("ollama", "q", light_mode=False), False),
        (_model("anthropic", "claude-x", light_mode=True), True),
    ],
)
def test_auto_rule_matrix(model: ModelConfig, expected: bool) -> None:
    assert light_mode_on(model, ENDPOINTS) is expected


def test_missing_model_is_off() -> None:
    assert light_mode_on(None, ENDPOINTS) is False


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        ("http://127.0.0.1:11434/v1", True),
        ("http://localhost:1234", True),
        ("http://[::1]:8000/v1", True),
        ("http://0.0.0.0:8000", True),
        ("http://LOCALHOST/v1", True),
        ("https://api.openai.com/v1", False),
        ("http://192.168.1.5:11434", False),
        ("https://localhost.evil.com/v1", False),
        ("not a url", False),
    ],
)
def test_is_local_endpoint(url: str, expected: bool) -> None:
    assert is_local_endpoint(url) is expected


@pytest.mark.parametrize(
    ("text", "group"),
    [
        ("osmanlida kahve kulturunu arastir", "routines_research"),
        ("renk duzeltme icin kapsamli bi rapor cikar", "routines_research"),
        ("kargo raporu hazır mı", "routines_research"),
        ("visual studio code ac", "apps_windows"),
        ("ekran cok parlak biraz kis", "system_media"),
    ],
)
def test_route_groups_tolerates_ascii_turkish(text: str, group: str) -> None:
    """Sesle/karaktersiz yazan kullanıcı doğru araç grubunu almalı (2026-12-09)."""
    from artemis.brain.light_mode import route_groups

    assert group in route_groups(text)


@pytest.mark.parametrize(
    "text",
    ["Spotify'ı açar mısın", "notepad açabilir misin", "tarayıcıyı açın", "spotify acar misin"],
)
def test_polite_open_requests_route_to_apps(text: str) -> None:
    """"açar mısın" kipi uygulama araçlarını getirmeli (ft30 kapısında 0/5, 2026-12-09)."""
    from artemis.brain.light_mode import route_groups

    assert "apps_windows" in route_groups(text)


def test_explain_does_not_route_to_apps() -> None:
    from artemis.brain.light_mode import route_groups

    assert "apps_windows" not in route_groups("bunu açıkla")


def test_bare_report_file_does_not_route_to_research() -> None:
    from artemis.brain.light_mode import route_groups

    assert "routines_research" not in route_groups("rapor.txt dosyasını taşı")


def test_compound_seek_request_keeps_computer_use() -> None:
    """Arama/açma içeren istekte sarma var diye ekran aracı düşmez."""
    from artemis.brain.light_mode import route_tools

    text = "YouTube'da lofi müzik ara, ilk videoyu aç, 5. dakikaya sar, duraklat"
    names = route_tools(text)
    assert names is None or "computer_use" in names
    pure = route_tools("videoyu 3. dakikaya sar")
    assert pure is not None and "computer_use" not in pure


def test_light_prompts_say_sent_is_not_failure() -> None:
    """Uygulama açma "sent" döner (success=False); hafif istem bunu başarısızlık saymamalı."""
    from artemis.brain import prompts_en
    from artemis.brain.light_mode import LIGHT_SYSTEM_PROMPT

    assert "status=sent başarısızlık değildir" in LIGHT_SYSTEM_PROMPT
    assert "status=sent is not a failure" in prompts_en.LIGHT_SYSTEM_PROMPT


def test_small_window_keeps_light_mode_when_it_is_switched_off() -> None:
    # 6144'te tam istem sığmaz; kapalı kip her komutu "bağlam aşıldı" hatasına çeviriyordu.
    model = ModelConfig(provider="ollama", model="artemis-4b", input_per_million=0,
                        output_per_million=0, light_mode=False, context_window=6144)
    assert light_mode_on(model, ENDPOINTS) is True
    assert light_mode_on(model.model_copy(update={"context_window": 8192}), ENDPOINTS) is False
