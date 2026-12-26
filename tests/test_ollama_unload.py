"""Tur bitince yerel Ollama modellerinin ekran kartından boşaltılması."""

import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import pytest

from artemis.brain import ollama_options
from artemis.brain.ollama_options import load_local_model, unload_local_models
from artemis.channels.runner import CommandRunner
from artemis.config.settings import EndpointConfig, ModelConfig, Settings


def _settings(tmp_path: Path, **extra: Any) -> Settings:
    price = {"input_per_million": 0, "output_per_million": 0}
    return Settings(
        workspace=tmp_path,
        state_dir=tmp_path,
        audit_path=tmp_path / "audit.jsonl",
        endpoints={
            "ollama": EndpointConfig(base_url="http://127.0.0.1:11434/v1"),
            "uzak": EndpointConfig(base_url="https://example.com/v1"),
        },
        models={
            "metin": ModelConfig(
                provider="openai_compatible", model="artemis-4b:latest", endpoint="ollama", **price
            ),
            "gorsel": ModelConfig(provider="ollama", model="artemis-vlm", **price),
            "bulut": ModelConfig(
                provider="openai_compatible", model="baska", endpoint="uzak", **price
            ),
        },
        primary_model="metin",
        **extra,
    )


def _fake_server(monkeypatch: pytest.MonkeyPatch, handler: Any) -> None:
    client = httpx.AsyncClient
    monkeypatch.setattr(
        ollama_options.httpx,
        "AsyncClient",
        lambda **kw: client(transport=httpx.MockTransport(handler), **kw),
    )


async def test_only_our_loaded_models_are_unloaded(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    sent: list[bytes] = []

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.host == "127.0.0.1"
        if request.url.path == "/api/ps":
            return httpx.Response(
                200,
                json={
                    "models": [
                        {"name": "artemis-4b:latest"},
                        {"name": "artemis-vlm:latest"},
                        {"name": "qwen3-coder:30b"},
                    ]
                },
            )
        assert request.url.path == "/api/generate"
        sent.append(request.content)
        return httpx.Response(200, json={"done": True})

    _fake_server(monkeypatch, handler)
    await unload_local_models(_settings(tmp_path))
    assert sent == []
    await unload_local_models(_settings(tmp_path, unload_local_models=True))
    assert len(sent) == 2 and all(b'"keep_alive":0' in body for body in sent)
    assert not any(b"qwen3-coder" in body for body in sent)


async def test_a_stopped_ollama_does_not_break_the_turn(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.path)
        raise httpx.ConnectError("kapalı")

    async def run(*_args: Any, **_kwargs: Any) -> Any:
        assert calls == []
        return SimpleNamespace(text="Tamam.", record=None)

    _fake_server(monkeypatch, handler)
    settings = _settings(tmp_path, unload_local_models=True)
    context = SimpleNamespace(settings=settings, cancelled=SimpleNamespace(clear=lambda: None))
    loop: Any = SimpleNamespace(run=run, context=context, cleanup_pending=False)
    result = await CommandRunner(loop).run("merhaba")
    assert result.text == "Tamam." and calls == ["/api/ps"]


async def test_only_a_local_model_is_loaded_ahead(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    sent: list[Any] = []

    def handler(request: httpx.Request) -> httpx.Response:
        sent.append((request.url.path, json.loads(request.content)))
        raise httpx.ConnectError("kapalı")  # Ollama kapalı: sessizce geçilir

    _fake_server(monkeypatch, handler)
    settings = _settings(tmp_path)
    for name in ("bulut", "metin", "yok", "gorsel"):
        await load_local_model(settings, name)
    window = settings.models["gorsel"].context_window
    # İstem yok (yalnız yükleme) ve bağlam boyu asıl çağrıyla aynı (yoksa yeniden yüklenir).
    assert sent == [("/api/generate", {
        "model": "artemis-vlm", "keep_alive": "10m", "options": {"num_ctx": window},
    })]
