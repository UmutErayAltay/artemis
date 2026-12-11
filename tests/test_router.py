"""Yedek ve maliyet kararları sahte yanıtlarla, gerçek SQLite üzerinde ölçülür."""

import asyncio
import json
from decimal import Decimal
from pathlib import Path
from typing import Any
from uuid import uuid4

import httpx
import pytest

from artemis.brain.errors import (
    BudgetExceeded,
    ContextWindowExceededError,
    MediaRejectedError,
    ProviderError,
    RateLimitedError,
    RetryableProviderError,
)
from artemis.brain.models import Completion, Message, Usage
from artemis.brain.providers import _check_status, _post_lines, build_provider
from artemis.brain.router import ProviderRouter
from artemis.config.settings import EndpointConfig, ModelConfig, Settings
from artemis.safety.audit import AuditLog
from artemis.tools.base import ToolDefinition


class Responses:
    def __init__(self, *responses: Completion | ProviderError) -> None:
        self.responses = list(responses)
        self.timeouts: list[float] = []

    async def complete(
        self, messages: list[Message], tools: list[ToolDefinition], *, timeout: float
    ) -> Completion:
        self.timeouts.append(timeout)
        response = self.responses.pop(0)
        if isinstance(response, ProviderError):
            raise response
        return response


@pytest.fixture(autouse=True)
def environment(monkeypatch: pytest.MonkeyPatch) -> None:
    # Test anahtarı kaynakta sabit tutulmaz ve hiçbir dış sunucuya gönderilmez.
    monkeypatch.setenv("OPENROUTER_API_KEY", uuid4().hex)


def settings_for(tmp_path: Path, *, paid: bool = False, budget: str = "1") -> Settings:
    return Settings(
        workspace=tmp_path / "desktop",
        state_dir=tmp_path / "state",
        audit_path=tmp_path / "audit.jsonl",
        primary_model="cloud",
        fallback_model="local",
        daily_budget_usd=Decimal(budget),
        allow_paid=paid,
        max_output_tokens=100,
        models={
            "cloud": ModelConfig(
                provider="openrouter",
                model="fixture-cloud",
                input_per_million=Decimal("1" if paid else "0"),
                output_per_million=Decimal("2" if paid else "0"),
                context_window=1024,
            ),
            "local": ModelConfig(
                provider="ollama",
                model="fixture-local",
                input_per_million=Decimal("0"),
                output_per_million=Decimal("0"),
            ),
        },
    )


async def test_fallback_cooldown_then_cloud_retry(tmp_path: Path) -> None:
    settings = settings_for(tmp_path)
    cloud = Responses(RateLimitedError("Hız sınırı."), Completion(content="Bulut"))
    local = Responses(Completion(content="Yerel 1"), Completion(content="Yerel 2"))
    now = [100.0]
    router = ProviderRouter(
        settings,
        AuditLog(settings.audit_path),
        providers={"cloud": cloud, "local": local},
        clock=lambda: now[0],
    )
    first = await router.complete([], [], timeout=10)
    assert first.local_fallback and first.content == "Yerel 1"
    now[0] = 130.0
    second = await router.complete([], [], timeout=10)
    assert second.local_fallback and second.content == "Yerel 2"
    now[0] = 161.0
    third = await router.complete([], [], timeout=10)
    assert not third.local_fallback and third.content == "Bulut"
    assert len(cloud.timeouts) == 2
    assert len(local.timeouts) == 2
    records = [json.loads(line) for line in settings.audit_path.read_text().splitlines()]
    assert sum(record["event"] == "provider_fallback" for record in records) == 1


@pytest.mark.parametrize("failure", [ProviderError("Kimlik hatası"), BudgetExceeded("Bütçe")])
async def test_auth_and_budget_do_not_trigger_fallback(
    tmp_path: Path, failure: ProviderError
) -> None:
    settings = settings_for(tmp_path)
    local = Responses(Completion())
    router = ProviderRouter(
        settings,
        AuditLog(settings.audit_path),
        providers={"cloud": Responses(failure), "local": local},
    )
    with pytest.raises(type(failure)):
        await router.complete([], [], timeout=10)
    assert local.timeouts == []


async def test_budget_reserves_before_network_and_persists_cost(tmp_path: Path) -> None:
    settings = settings_for(tmp_path, paid=True, budget="0.0015")
    # Bir sonraki çağrı için gereken .001224, ilk .0004 harcamayla tavana sığmaz.
    cloud = Responses(
        Completion(usage=Usage(input_tokens=200, output_tokens=100, cost_usd=Decimal("0.0004")))
    )
    router = ProviderRouter(settings, AuditLog(settings.audit_path), providers={"cloud": cloud})
    await router.complete([], [], timeout=10)
    assert router.ledger.totals() == (Decimal("0.0004"), Decimal("0"))
    reopened = ProviderRouter(settings, AuditLog(settings.audit_path), providers={"cloud": cloud})
    with pytest.raises(BudgetExceeded):
        await reopened.complete([], [], timeout=10)
    assert len(cloud.timeouts) == 1
    entries = [json.loads(line) for line in settings.audit_path.read_text().splitlines()]
    billed = next(record for record in entries if record["event"] == "provider_call")
    assert billed["input_tokens"] == 200 and billed["output_tokens"] == 100
    assert billed["cost_usd"] == "0.0004"


async def test_uncertain_failure_retains_reservation(tmp_path: Path) -> None:
    settings = settings_for(tmp_path, paid=True)
    router = ProviderRouter(
        settings,
        AuditLog(settings.audit_path),
        providers={
            "cloud": Responses(RetryableProviderError("Sunucu durdu")),
            "local": Responses(Completion(content="Yerel")),
        },
    )
    await router.complete([], [], timeout=10)
    assert router.ledger.reserved == Decimal("0.001224")


async def test_paid_permission_is_checked_before_provider(tmp_path: Path) -> None:
    settings = settings_for(tmp_path, paid=True).model_copy(update={"allow_paid": False})
    cloud = Responses(Completion())
    router = ProviderRouter(settings, AuditLog(settings.audit_path), providers={"cloud": cloud})
    with pytest.raises(BudgetExceeded):
        await router.complete([], [], timeout=10)
    assert cloud.timeouts == []
    assert router.ledger.totals() == (0, 0)


async def test_missing_key_does_not_reserve(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("OPENROUTER_API_KEY")
    settings = settings_for(tmp_path, paid=True)
    cloud = Responses(Completion())
    router = ProviderRouter(settings, AuditLog(settings.audit_path), providers={"cloud": cloud})
    with pytest.raises(ProviderError, match="ortam değişkeni"):
        await router.complete([], [], timeout=10)
    assert cloud.timeouts == []
    assert router.ledger.totals() == (0, 0)


async def test_fallback_receives_remaining_time(tmp_path: Path) -> None:
    settings = settings_for(tmp_path)
    now = [100.0]

    class SlowFailure:
        async def complete(
            self, messages: list[Message], tools: list[ToolDefinition], *, timeout: float
        ) -> Completion:
            now[0] += 4
            raise RetryableProviderError("Süre tüketildi")

    local = Responses(Completion())
    router = ProviderRouter(
        settings,
        AuditLog(settings.audit_path),
        providers={"cloud": SlowFailure(), "local": local},
        clock=lambda: now[0],
    )
    await router.complete([], [], timeout=10)
    assert local.timeouts == [6]


async def test_provider_timeout_uses_remaining_time_for_fallback(tmp_path: Path) -> None:
    settings = settings_for(tmp_path).model_copy(update={"provider_timeout_seconds": 0.02})

    class SlowCloud:
        async def complete(
            self, messages: list[Message], tools: list[ToolDefinition], *, timeout: float
        ) -> Completion:
            await asyncio.sleep(1)
            return Completion(content="Gecikmiş yanıt")

    local = Responses(Completion(content="Yedek"))
    router = ProviderRouter(
        settings,
        AuditLog(settings.audit_path),
        providers={"cloud": SlowCloud(), "local": local},
        clock=lambda: 0.0,
    )

    result = await router.complete([], [], timeout=2)

    assert result.local_fallback and result.content == "Yedek"
    # ADR 0092: yerel yedekte istek sınırı yok; kalan tur bütçesi verilir (sağlayıcı
    # sınırı 0.02 değil). Sabit saat: yavaş CI makinesinde gerçek saat kayması testi bozmasın.
    assert local.timeouts == [2]
    assert router._fallback_until == 0


async def test_external_cancellation_does_not_start_fallback(tmp_path: Path) -> None:
    settings = settings_for(tmp_path)

    class WaitingCloud:
        async def complete(
            self, messages: list[Message], tools: list[ToolDefinition], *, timeout: float
        ) -> Completion:
            await asyncio.Event().wait()
            return Completion()

    local = Responses(Completion())
    router = ProviderRouter(
        settings,
        AuditLog(settings.audit_path),
        providers={"cloud": WaitingCloud(), "local": local},
    )
    task = asyncio.create_task(router.complete([], [], timeout=10))
    await asyncio.sleep(0)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert local.timeouts == []


async def test_cloud_privacy_decision_is_audited(tmp_path: Path) -> None:
    settings = settings_for(tmp_path)
    router = ProviderRouter(
        settings, AuditLog(settings.audit_path), providers={"cloud": Responses(Completion())}
    )
    await router.complete([Message(role="tool", content="Özel not", private=True)], [], timeout=10)
    records = [json.loads(line) for line in settings.audit_path.read_text().splitlines()]
    transfer = next(record for record in records if record["event"] == "cloud_transfer")
    assert transfer["masked_messages"] == 1
    assert transfer["allow_cloud_file_content"] is False
    assert "Özel not" not in settings.audit_path.read_text()


async def test_cloud_transfer_audit_failure_releases_unsent_reservation(
    tmp_path: Path,
) -> None:
    settings = settings_for(tmp_path, paid=True)
    provider = Responses(Completion())
    audit = AuditLog(settings.audit_path)
    router = ProviderRouter(settings, audit, providers={"cloud": provider})

    def fail_transfer(event: str, **fields: object) -> None:
        if event == "cloud_transfer":
            raise OSError("synthetic disk error")

    audit.emit = fail_transfer  # type: ignore[method-assign]
    with pytest.raises(ProviderError, match="denetim kaydı"):
        await router.complete([], [], timeout=5)

    assert provider.timeouts == []
    assert router.ledger.totals() == (Decimal(0), Decimal(0))


async def test_cancellation_retains_budget_and_audits(tmp_path: Path) -> None:
    settings = settings_for(tmp_path, paid=True)

    class CancelledProvider:
        async def complete(
            self, messages: list[Message], tools: list[ToolDefinition], *, timeout: float
        ) -> Completion:
            raise asyncio.CancelledError

    router = ProviderRouter(
        settings, AuditLog(settings.audit_path), providers={"cloud": CancelledProvider()}
    )
    with pytest.raises(asyncio.CancelledError):
        await router.complete([], [], timeout=10)
    assert router.ledger.reserved == Decimal("0.001224")
    assert "CancelledError" in settings.audit_path.read_text()


def test_build_provider_requires_explicit_model(tmp_path: Path) -> None:
    with pytest.raises(ProviderError, match="Birincil model"):
        build_provider(Settings(), AuditLog(tmp_path / "audit.jsonl"))
    settings = settings_for(tmp_path)
    assert isinstance(build_provider(settings, AuditLog(settings.audit_path)), ProviderRouter)


async def test_connection_error_does_not_pin_fallback(tmp_path: Path) -> None:
    settings = settings_for(tmp_path)
    cloud = Responses(RetryableProviderError("Bağlantı yok."), Completion(content="Bulut"))
    local = Responses(Completion(content="Yerel"), Completion(content="Yerel 2"))
    now = [100.0]
    router = ProviderRouter(
        settings,
        AuditLog(settings.audit_path),
        providers={"cloud": cloud, "local": local},
        clock=lambda: now[0],
    )
    first = await router.complete([], [], timeout=10)
    assert first.local_fallback and first.content == "Yerel"
    now[0] = 110.0  # fallback_seconds içinde kalsa da bağlantı hatası birincili kilitlemez
    second = await router.complete([], [], timeout=10)
    assert not second.local_fallback and second.content == "Bulut"
    assert len(cloud.timeouts) == 2
    assert len(local.timeouts) == 1


async def test_rate_limit_pins_fallback(tmp_path: Path) -> None:
    settings = settings_for(tmp_path)
    cloud = Responses(RateLimitedError("429 hız sınırı"), Completion(content="Bulut"))
    local = Responses(Completion(content="Yerel 1"), Completion(content="Yerel 2"))
    now = [100.0]
    router = ProviderRouter(
        settings,
        AuditLog(settings.audit_path),
        providers={"cloud": cloud, "local": local},
        clock=lambda: now[0],
    )
    first = await router.complete([], [], timeout=10)
    assert first.local_fallback and first.content == "Yerel 1"
    now[0] = 110.0
    second = await router.complete([], [], timeout=10)
    assert second.local_fallback and second.content == "Yerel 2"
    assert len(cloud.timeouts) == 1
    assert len(local.timeouts) == 2


async def test_private_messages_on_local_model_do_not_tier_fallback_to_cloud(
    tmp_path: Path,
) -> None:
    settings = settings_for(tmp_path)
    cloud = Responses(Completion(content="Bulut"))
    local = Responses(ProviderError("Yerel Ollama kapalı"))
    router = ProviderRouter(
        settings,
        AuditLog(settings.audit_path),
        providers={"cloud": cloud, "local": local},
    )
    messages = [
        Message(role="system", content="Sistem"),
        Message(role="user", content="Gizli dikte metni", private=True),
    ]
    with pytest.raises(ProviderError, match="Ollama"):
        await router.complete(messages, [], timeout=10, model="local")
    assert cloud.timeouts == []
    assert len(local.timeouts) == 1
    events = [json.loads(line)["event"] for line in settings.audit_path.read_text().splitlines()]
    assert "model_tier_fallback" not in events
    assert "cloud_transfer" not in events


class _CaptureMediaProvider:
    def __init__(self, *responses: Completion | ProviderError) -> None:
        self.responses = list(responses)
        self.seen_messages: list[list[Message]] = []

    async def complete(
        self, messages: list[Message], tools: list[ToolDefinition], *, timeout: float
    ) -> Completion:
        self.seen_messages.append(list(messages))
        response = self.responses.pop(0)
        if isinstance(response, ProviderError):
            raise response
        return response


async def test_non_media_400_context_length_does_not_strip_images_or_fallback(
    tmp_path: Path,
) -> None:
    response = httpx.Response(
        400,
        json={
            "error": {
                "type": "invalid_request_error",
                "code": "context_length_exceeded",
                "message": "This model's maximum context length is 8192 tokens.",
            }
        },
    )
    with pytest.raises(ProviderError) as exc_info:
        _check_status(response)
    assert not isinstance(exc_info.value, MediaRejectedError)

    settings = settings_for(tmp_path)
    cloud = _CaptureMediaProvider(exc_info.value, Completion(content="olmamalı"))
    local = _CaptureMediaProvider(Completion(content="yerel olmamalı"))
    router = ProviderRouter(
        settings,
        AuditLog(settings.audit_path),
        providers={"cloud": cloud, "local": local},
    )
    msg = Message(role="user", content="ekrana bak", image_png=b"\x89PNG\r\n\x1a\n")
    with pytest.raises(ProviderError) as router_exc:
        await router.complete([msg], [], timeout=10)
    assert not isinstance(router_exc.value, MediaRejectedError)
    assert len(cloud.seen_messages) == 1
    assert cloud.seen_messages[0][0].image_png is not None
    assert local.seen_messages == []
    events = [json.loads(line)["event"] for line in settings.audit_path.read_text().splitlines()]
    assert "image_input_fallback" not in events
    assert "audio_input_fallback" not in events


async def test_media_400_image_rejection_classifies_hides_body_and_respects_flag(
    tmp_path: Path,
) -> None:
    secret_body = "model does not support image_url secret-token-xyz"
    response = httpx.Response(
        400,
        json={"error": {"message": secret_body, "type": "invalid_request_error"}},
    )
    with pytest.raises(MediaRejectedError) as exc_info:
        _check_status(response)
    assert exc_info.value.media_kind == "image"
    assert "secret-token-xyz" not in str(exc_info.value)
    assert "image_url" not in str(exc_info.value)

    msg = Message(role="user", content="ekranda ne var", image_png=b"\x89PNG\r\n\x1a\n")

    # allow_image_fallback=True (varsayılan): görüntüyü düşürüp bir kez yeniden dener.
    settings = settings_for(tmp_path / "allow")
    cloud_allow = _CaptureMediaProvider(
        exc_info.value, Completion(content="metinle devam"), Completion(content="metinle devam")
    )
    router_allow = ProviderRouter(
        settings, AuditLog(settings.audit_path), providers={"cloud": cloud_allow}
    )
    comp = await router_allow.complete([msg], [], timeout=10)
    assert comp.content == "metinle devam"
    assert len(cloud_allow.seen_messages) == 2
    assert cloud_allow.seen_messages[0][0].image_png is not None
    assert cloud_allow.seen_messages[1][0].image_png is None
    events = [json.loads(line)["event"] for line in settings.audit_path.read_text().splitlines()]
    assert "image_input_fallback" in events

    # Reddi hatırlar: sonraki istekte görüntü baştan düşer, reddedilen deneme tekrarlanmaz.
    comp = await router_allow.complete([msg], [], timeout=10)
    assert len(cloud_allow.seen_messages) == 3
    assert cloud_allow.seen_messages[2][0].image_png is None
    lines = settings.audit_path.read_text().splitlines()
    reasons = [json.loads(line).get("reason") for line in lines]
    assert "remembered_rejection" in reasons

    # allow_image_fallback=False: görüntüyü düşürmeden başarısız olur.
    deny_settings = settings_for(tmp_path / "deny")
    cloud_deny = _CaptureMediaProvider(exc_info.value, Completion(content="olmamalı"))
    router_deny = ProviderRouter(
        deny_settings,
        AuditLog(deny_settings.audit_path),
        providers={"cloud": cloud_deny},
        allow_image_fallback=False,
    )
    with pytest.raises(MediaRejectedError) as deny_exc:
        await router_deny.complete([msg], [], timeout=10)
    assert deny_exc.value.media_kind == "image"
    assert len(cloud_deny.seen_messages) == 1
    deny_events = [
        json.loads(line)["event"] for line in deny_settings.audit_path.read_text().splitlines()
    ]
    assert "image_input_fallback" not in deny_events


async def test_streaming_post_lines_reads_400_body_to_classify_media_rejection(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            422,
            json={"detail": "This model does not support input_audio payloads."},
        )

    transport = httpx.MockTransport(handler)
    real_async_client = httpx.AsyncClient

    def client_factory(*args: Any, **kwargs: Any) -> httpx.AsyncClient:
        kwargs["transport"] = transport
        return real_async_client(*args, **kwargs)

    monkeypatch.setattr("artemis.brain.providers.httpx.AsyncClient", client_factory)
    with pytest.raises(MediaRejectedError) as exc_info:
        await _post_lines("https://example.invalid/v1/chat/completions", {}, {}, timeout=5,
                          on_line=lambda _line: None)
    assert exc_info.value.media_kind == "audio"
    assert "input_audio" not in str(exc_info.value)


async def test_disallow_image_fallback_rejects_claude_cli_before_call(tmp_path: Path) -> None:
    settings = Settings(
        workspace=tmp_path / "desktop",
        state_dir=tmp_path / "state",
        audit_path=tmp_path / "audit.jsonl",
        primary_model="cli",
        models={
            "cli": ModelConfig(
                provider="claude_cli",
                model="sonnet",
                input_per_million=Decimal("0"),
                output_per_million=Decimal("0"),
            )
        },
    )
    cli_provider = _CaptureMediaProvider(Completion(content="olmamalı"))
    router = ProviderRouter(
        settings,
        AuditLog(settings.audit_path),
        providers={"cli": cli_provider},
        allow_image_fallback=False,
    )
    msg = Message(role="user", content="ekran", image_png=b"\x89PNG\r\n\x1a\n")
    with pytest.raises(MediaRejectedError) as exc_info:
        await router.complete([msg], [], timeout=10)
    assert exc_info.value.media_kind == "image"
    assert cli_provider.seen_messages == []


def test_ollama_500_image_rejection_is_media_rejection() -> None:
    from artemis.brain.providers import _classify_media_rejection

    body = {"error": "image input is not supported - hint: if this is unexpected, "
                     "you may need to provide the mmproj"}
    assert _classify_media_rejection(httpx.Response(500, json=body)) == "image"
    generic = httpx.Response(500, json={"error": "multimodal crash"})
    assert _classify_media_rejection(generic) is None
    assert _classify_media_rejection(httpx.Response(500, json={"error": "out of memory"})) is None
    echoed = httpx.Response(500, json={"error": "crash", "request": "image_url input_audio"})
    assert _classify_media_rejection(echoed) is None  # yansıyan istek gövdesi eşleşmez
    audio = httpx.Response(500, json={"error": "audio input is not supported - hint: ..."})
    assert _classify_media_rejection(audio) == "audio"
    audio_nested = httpx.Response(
        500, json={"error": {"message": "audio input is not supported - hint: ..."}}
    )
    assert _classify_media_rejection(audio_nested) == "audio"
    non_prefix = httpx.Response(500, json={"error": "crash: audio input is not supported"})
    assert _classify_media_rejection(non_prefix) is None  # yalnız önek eşleşir
    from artemis.brain.providers import _check_status

    with pytest.raises(MediaRejectedError) as img_exc:  # 500 genel sunucu hatası sanılmamalı
        _check_status(httpx.Response(500, json=body))
    assert img_exc.value.media_kind == "image"
    with pytest.raises(MediaRejectedError) as aud_exc:
        _check_status(audio_nested)
    assert aud_exc.value.media_kind == "audio"


async def test_ollama_500_audio_rejection_strips_audio_and_retries_same_model(
    tmp_path: Path,
) -> None:
    ollama_500 = httpx.Response(
        500, json={"error": {"message": "audio input is not supported - hint: ..."}}
    )
    with pytest.raises(MediaRejectedError) as exc_info:
        _check_status(ollama_500)
    assert exc_info.value.media_kind == "audio"

    settings = Settings(
        workspace=tmp_path / "desktop",
        state_dir=tmp_path / "state",
        audit_path=tmp_path / "audit.jsonl",
        primary_model="local",
        fallback_model="cloud",
        endpoints={
            "ollama": EndpointConfig(base_url="http://127.0.0.1:11434/v1", api_key=False),
        },
        models={
            "local": ModelConfig(
                provider="openai_compatible",
                endpoint="ollama",
                model="artemis-4b:latest",
                input_per_million=Decimal("0"),
                output_per_million=Decimal("0"),
                context_window=6144,
            ),
            "cloud": ModelConfig(
                provider="openrouter",
                model="fixture-cloud",
                input_per_million=Decimal("0"),
                output_per_million=Decimal("0"),
            ),
        },
    )
    local = _CaptureMediaProvider(exc_info.value, Completion(content="yerel yanıt"))
    cloud = _CaptureMediaProvider(Completion(content="buluta düşmemeli"))
    router = ProviderRouter(
        settings,
        AuditLog(settings.audit_path),
        providers={"local": local, "cloud": cloud},
    )
    msg = Message(role="user", content="merhaba", audio_wav=b"RIFF-sahte")
    comp = await router.complete([msg], [], timeout=10)
    assert comp.content == "yerel yanıt"
    assert len(local.seen_messages) == 2
    assert local.seen_messages[0][0].audio_wav is not None
    assert local.seen_messages[1][0].audio_wav is None
    assert cloud.seen_messages == []
    events = [json.loads(line)["event"] for line in settings.audit_path.read_text().splitlines()]
    assert "audio_input_fallback" in events
    assert "provider_fallback" not in events


@pytest.mark.parametrize(
    ("message", "expected_kind"),
    [
        ("No endpoints found that support input audio", "audio"),
        ("NO ENDPOINTS FOUND THAT SUPPORT INPUT AUDIO.", "audio"),
        ("No endpoints found that support audio input", "audio"),
        ("No endpoints found that support image input", "image"),
        ("No endpoints found that support input image", "image"),
        ("no endpoints found that support IMAGE INPUT", "image"),
    ],
)
def test_openrouter_404_media_rejection_classifies_kind(
    message: str, expected_kind: str
) -> None:
    response = httpx.Response(404, json={"error": {"message": message, "code": 404}})
    with pytest.raises(MediaRejectedError) as exc_info:
        _check_status(response)
    assert exc_info.value.media_kind == expected_kind
    assert "No endpoints found" not in str(exc_info.value)


@pytest.mark.parametrize(
    "response",
    [
        httpx.Response(404, json={"error": {"message": "No endpoints found for yok/model"}}),
        httpx.Response(404, json={"error": {"message": "Not Found"}}),
        httpx.Response(404, text="No endpoints found that support input audio"),
        httpx.Response(
            404,
            json={
                "error": {"message": "Not Found"},
                "request": "No endpoints found that support input audio",
            },
        ),
    ],
)
def test_other_404_keeps_model_not_found_message(response: httpx.Response) -> None:
    with pytest.raises(ProviderError, match="adresi veya model bulunamadı") as exc_info:
        _check_status(response)
    assert not isinstance(exc_info.value, MediaRejectedError)


async def test_context_overflow_400_classifies_clearly_and_never_falls_back(
    tmp_path: Path,
) -> None:
    response = httpx.Response(
        400,
        json={
            "error": {
                "message": (
                    "gizli-ic-metin request (14550 tokens) exceeds the available "
                    "context size (6144 tokens)"
                ),
                "type": "exceed_context_size_error",
            }
        },
    )
    with pytest.raises(ContextWindowExceededError) as exc_info:
        _check_status(response)
    err = exc_info.value
    assert not isinstance(err, RetryableProviderError)
    assert not isinstance(err, MediaRejectedError)
    assert err.requested_tokens == 14550
    assert err.available_tokens == 6144
    assert "14550 > 6144" in str(err)
    assert "bağlam penceresini aşıyor" in str(err)
    assert "gizli-ic-metin" not in str(err)

    # Sayısız varyant da aynı sınıfa düşer ve ham gövdeyi yansıtmaz.
    no_nums = httpx.Response(
        400, json={"error": "secret-xyz exceeds the available context size"}
    )
    with pytest.raises(ContextWindowExceededError) as no_nums_exc:
        _check_status(no_nums)
    assert no_nums_exc.value.requested_tokens is None
    assert "secret-xyz" not in str(no_nums_exc.value)

    # Yalnız ayrıştırılmış error/error.message alanına bakılır; dış alanlar eşleşmez.
    unparsed = httpx.Response(
        400,
        json={
            "error": {"message": "invalid parameter"},
            "raw": "request (14550 tokens) exceeds the available context size (6144 tokens)",
        },
    )
    with pytest.raises(ProviderError) as other_exc:
        _check_status(unparsed)
    assert not isinstance(other_exc.value, ContextWindowExceededError)

    # Router bu hatada bulut/yedek modele düşmez.
    settings = Settings(
        workspace=tmp_path / "desktop",
        state_dir=tmp_path / "state",
        audit_path=tmp_path / "audit.jsonl",
        primary_model="local",
        fallback_model="cloud",
        models={
            "local": ModelConfig(
                provider="ollama",
                model="artemis-4b:latest",
                input_per_million=Decimal("0"),
                output_per_million=Decimal("0"),
                context_window=6144,
            ),
            "cloud": ModelConfig(
                provider="openrouter",
                model="fixture-cloud",
                input_per_million=Decimal("0"),
                output_per_million=Decimal("0"),
            ),
        },
    )
    cloud = Responses(Completion(content="buluta düşmemeli"))
    router = ProviderRouter(
        settings,
        AuditLog(settings.audit_path),
        providers={"local": Responses(err), "cloud": cloud},
    )
    with pytest.raises(ContextWindowExceededError):
        await router.complete([Message(role="user", content="merhaba")], [], timeout=10)
    assert cloud.timeouts == []
    events = [json.loads(line)["event"] for line in settings.audit_path.read_text().splitlines()]
    assert "provider_fallback" not in events


async def test_hard_model_tier_context_overflow_never_falls_back_to_primary(
    tmp_path: Path,
) -> None:
    overflow = ContextWindowExceededError(
        "İstek modelin bağlam penceresini aşıyor (14550 > 6144 token).",
        requested_tokens=14550,
        available_tokens=6144,
    )
    settings = Settings(
        workspace=tmp_path / "desktop",
        state_dir=tmp_path / "state",
        audit_path=tmp_path / "audit.jsonl",
        primary_model="cloud",
        hard_model="hard",
        models={
            "cloud": ModelConfig(
                provider="openrouter",
                model="fixture-cloud",
                input_per_million=Decimal("0"),
                output_per_million=Decimal("0"),
            ),
            "hard": ModelConfig(
                provider="ollama",
                model="artemis-4b:latest",
                input_per_million=Decimal("0"),
                output_per_million=Decimal("0"),
                context_window=6144,
            ),
        },
    )
    hard = Responses(overflow)
    primary = Responses(Completion(content="ana modele düşmemeli"))
    router = ProviderRouter(
        settings,
        AuditLog(settings.audit_path),
        providers={"hard": hard, "cloud": primary},
    )
    with pytest.raises(ContextWindowExceededError):
        await router.complete(
            [Message(role="user", content="merhaba")], [], timeout=10, model="hard"
        )
    assert len(hard.timeouts) == 1
    assert primary.timeouts == []
    events = [json.loads(line)["event"] for line in settings.audit_path.read_text().splitlines()]
    assert "model_tier_fallback" not in events
