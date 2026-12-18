"""#117 T7: `approve(...) is True` kuralı ve execute ile denenmeyen üç araç."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from test_code_agent import make_jobs
from test_gate import setup_gate  # noqa: F401  (fixture)

from artemis.brain.models import ToolCall
from artemis.config.settings import Settings
from artemis.proactive.store import ProactiveStore
from artemis.safety.audit import AuditLog
from artemis.safety.gate import SafetyGate, TurnState
from artemis.tools.base import ToolContext
from artemis.tools.plugins.code_agent import CancelArguments, CodeAgentCancel
from artemis.tools.plugins.reminders import ReminderCancelArguments, ReminderRetry


@pytest.mark.parametrize("truthy", [1, "evet", "true", [1], object()])
async def test_truthy_non_true_approval_is_denied(
    setup_gate: tuple[SafetyGate, ToolContext, TurnState], truthy: Any  # noqa: F811
) -> None:
    """Onay yalnız gerçek `True` ile geçer; doğru-benzeri dönüş reddedilir (bool() mutantı)."""
    gate, context, state = setup_gate
    result = await gate.dispatch(
        ToolCall(id="c", name="confirm_test", arguments={"path": "yeni.txt"}),
        context,
        state,
        lambda name, arguments: truthy,
    )
    assert result.status == "denied" and not result.success
    assert not (context.workspace / "yeni.txt").exists()


def _context(tmp_path: Path, **services: Any) -> ToolContext:
    return ToolContext(
        tmp_path,
        Settings(workspace=tmp_path),
        AuditLog(tmp_path / "audit.jsonl"),
        services=services,
    )


async def test_code_agent_cancel_execute(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    args = CancelArguments(job_id="yok")
    missing = await CodeAgentCancel().execute(args, _context(tmp_path))
    assert not missing.success and "bulunamadı" in missing.message
    jobs, _ = make_jobs(tmp_path, "")
    context = _context(tmp_path, code_agent_jobs=jobs)
    assert "bulunamadı" in (await CodeAgentCancel().execute(args, context)).message
    monkeypatch.setattr(jobs, "cancel", lambda job_id: job_id == "var")
    sent = await CodeAgentCancel().execute(CancelArguments(job_id="var"), context)
    assert sent.status == "sent" and "var" in sent.message


async def test_reminder_retry_execute(tmp_path: Path) -> None:
    args = ReminderCancelArguments(reminder_id=1)
    off = await ReminderRetry().execute(args, _context(tmp_path))
    assert not off.success and "kapalı" in off.message
    store = ProactiveStore(tmp_path / "proactive.sqlite3")
    context = _context(tmp_path, proactive_store=store)
    assert "bulunamadı" in (await ReminderRetry().execute(args, context)).message
    now = datetime(2026, 12, 14, 9, tzinfo=UTC)
    store.add_reminder("su iç", now + timedelta(hours=1), tainted=False, now=now)
    # Teslim girişimi olmayan hatırlatma yeniden denenmez; hata mesajı dürüstçe döner.
    pending = await ReminderRetry().execute(args, context)
    assert not pending.success and pending.status != "ok"
