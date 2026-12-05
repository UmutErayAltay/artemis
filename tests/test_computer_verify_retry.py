"""Doğrulama başarısız olunca tek düzeltme turu (yalnız sahte arka uç/sağlayıcı)."""

from __future__ import annotations

from typing import Any

from artemis.brain.errors import ProviderError
from artemis.brain.models import Message
from artemis.config.settings import ComputerUseConfig
from tests.test_computer_session import DONE, NO, YES, Env, click


def _prompt(messages: list[Message]) -> str:
    return "\n".join(str(m.content) for m in messages)


async def test_retry_after_failed_verify_then_success() -> None:
    env = Env(DONE, NO, click(), DONE, YES)
    result = await env.run()
    assert (result.reason, result.verified) == ("done", True)
    # 0: done, 1: doğrulama, 2: düzeltme turundaki eylem istemi
    assert "Doğrulama başarısız" in _prompt(env.provider.seen[2])
    assert "Hedef ekranda görünmüyor." in _prompt(env.provider.seen[2])
    assert len(env.audit.named("computer_verify_retry")) == 1


async def test_second_failure_returns_unverified_with_single_retry() -> None:
    env = Env(DONE, NO, DONE, NO)
    result = await env.run()
    assert (result.reason, result.verified) == ("done", False)
    assert len(env.provider.seen) == 4  # eylem+doğrulama, bir düzeltme turu eylem+doğrulama
    assert len(env.audit.named("computer_verify_retry")) == 1


async def test_sensitive_step_blocks_retry() -> None:
    config = ComputerUseConfig(observation="screen", enabled=True, model="m", mode="auto")
    env = Env(click(sensitive=True), DONE, NO, config=config)
    result = await env.run()
    assert result.verified is False
    assert len(env.provider.seen) == 3
    assert env.audit.named("computer_verify_retry") == []


async def test_retry_disabled_by_config() -> None:
    config = ComputerUseConfig(
        observation="screen", enabled=True, model="m", verify_retry=False
    )
    env = Env(DONE, NO, config=config)
    result = await env.run()
    assert result.verified is False
    assert len(env.provider.seen) == 2
    assert env.audit.named("computer_verify_retry") == []


async def test_verification_that_could_not_run_does_not_retry() -> None:
    env = Env(DONE, YES)
    original = env.provider.complete
    calls = 0

    async def flaky(messages: list[Message], tools: list[Any], *, timeout: float):
        nonlocal calls
        calls += 1
        if calls == 2:
            raise ProviderError("ağ koptu")
        return await original(messages, tools, timeout=timeout)

    env.provider.complete = flaky  # type: ignore[method-assign]
    result = await env.run()
    assert result.verified is False and "ağ koptu" in result.evidence
    assert calls == 2
    assert env.audit.named("computer_verify_retry") == []


async def test_retry_respects_max_steps() -> None:
    config = ComputerUseConfig(
        observation="screen", enabled=True, model="m", max_steps=1
    )
    env = Env(click(), DONE, NO, click(), DONE, NO, config=config)
    result = await env.run()
    # Tıklama adım hakkını bitirdi; düzeltme turu fazladan adım açmaz.
    assert result.reason == "limit" and result.steps == 1
    assert len(env.backend.calls) == 1
