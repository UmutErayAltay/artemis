import json
from decimal import Decimal
from pathlib import Path

import pytest

from artemis.safety.audit import AuditLog, redact


def test_nested_secrets_and_environment_values_are_redacted(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Bu değer bir kimlik bilgisi değil, yalnız redaksiyon testinin işaretidir.
    marker = "synthetic-redaction-marker"
    monkeypatch.setenv("TEST_SERVICE_API_KEY", marker)
    path = tmp_path / "nested" / "audit.jsonl"
    audit = AuditLog(path)
    audit.emit(
        "test",
        message=f"prefix {marker} suffix",
        arguments={"authorization": "unknown-marker", "nested": [{"bot_token": marker}]},
        input_tokens=123,
        output_tokens=7,
        cost_usd=Decimal("0.01"),
    )
    raw = path.read_text(encoding="utf-8")
    assert marker not in raw
    assert "unknown-marker" not in raw
    assert marker not in repr(audit)
    record = json.loads(raw)
    assert record["input_tokens"] == 123
    assert record["output_tokens"] == 7
    assert record["cost_usd"] == "0.01"
    assert record["arguments"]["authorization"] == "[GİZLENDİ]"
    assert record["timestamp"].endswith("+00:00")


def test_pwd_and_webhook_env_values_are_redacted_but_oldpwd_is_not(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # K12 G4: `DB_PWD` ve `*_WEBHOOK_URL` sır sayılır; `OLDPWD` (önceki dizin) sayılmaz.
    monkeypatch.setenv("DB_PWD", "hunter2-hunter2")
    monkeypatch.setenv("SLACK_WEBHOOK_URL", "https://hooks.example/T000/B000/xyz")
    monkeypatch.setenv("OLDPWD", "C:/Users/biri/eski-dizin")
    out = redact(
        "a hunter2-hunter2 b https://hooks.example/T000/B000/xyz c C:/Users/biri/eski-dizin"
    )
    assert "hunter2" not in out and "hooks.example" not in out
    assert "C:/Users/biri/eski-dizin" in out


def test_environment_secrets_added_after_construction_are_redacted(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    audit = AuditLog(tmp_path / "audit.jsonl")
    monkeypatch.setenv("LATE_SECRET", "late-synthetic-marker")
    audit.emit("late", value="late-synthetic-marker")
    assert "late-synthetic-marker" not in audit.path.read_text(encoding="utf-8")


def test_audit_is_one_json_object_per_line_and_preserves_turkish(tmp_path: Path) -> None:
    audit = AuditLog(tmp_path / "audit.jsonl")
    audit.emit("first", value="Türkçe\nikinci satır")
    audit.emit("second", value=tmp_path)
    lines = audit.path.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 2
    assert json.loads(lines[0])["value"] == "Türkçe\nikinci satır"
    assert json.loads(lines[1])["event"] == "second"


def test_unknown_object_repr_is_never_evaluated() -> None:
    class Sensitive:
        def __repr__(self) -> str:
            raise AssertionError("Repr sır içerebilir.")

    assert redact(Sensitive()) == "<Sensitive>"
    assert redact("Authorization: Bearer unknown-marker") == "Authorization: Bearer [GİZLENDİ]"


def test_audit_write_failure_is_not_swallowed(tmp_path: Path) -> None:
    audit = AuditLog(tmp_path)
    with pytest.raises(OSError):
        audit.emit("unwritable")


def test_audit_rotates_by_size_without_deleting_records(tmp_path: Path) -> None:
    """Sınırsız büyüyen tek dosya yerine boyutla döner; eski kayıt SİLİNMEZ (izinsiz silme yok)."""
    path = tmp_path / "audit.jsonl"
    log = AuditLog(path, max_bytes=200)
    for index in range(20):
        log.emit("tick", index=index)
    rotated = sorted(tmp_path.glob("audit-*.jsonl"))
    assert rotated, "boyut sınırı aşılınca dosya döndürülmeli"
    indexes = [
        json.loads(line)["index"]
        for file in [*rotated, path]
        for line in file.read_text(encoding="utf-8").splitlines()
    ]
    assert sorted(indexes) == list(range(20))
    assert path.stat().st_size <= 200 + 200  # en çok bir kayıt taşar


def test_audit_rotation_failure_keeps_appending(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Windows'ta başka süreç dosyayı açık tutarsa yeniden adlandırma başarısız olur;
    kayıt kaybolmamalı, eski dosyaya yazılmaya devam edilmeli."""
    import os

    def locked(*_args: object) -> None:
        raise PermissionError("in use")

    monkeypatch.setattr(os, "rename", locked)
    path = tmp_path / "audit.jsonl"
    log = AuditLog(path, max_bytes=50)
    for index in range(5):
        log.emit("tick", index=index)
    assert len(path.read_text(encoding="utf-8").splitlines()) == 5


def test_short_env_secret_values_do_not_corrupt_unrelated_text(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("TEST_SHORT_TOKEN", "false")
    audit = AuditLog(tmp_path / "audit.jsonl")
    audit.emit("short_secret", flag="false", note="ok false")
    raw = audit.path.read_text(encoding="utf-8")
    record = json.loads(raw)
    assert record["flag"] == "false"
    assert record["note"] == "ok false"
    assert '"ok false"' in raw


def test_event_and_timestamp_are_never_redacted(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    marker = "synthetic-event-marker"
    monkeypatch.setenv("TEST_EVENT_SECRET", marker)
    audit = AuditLog(tmp_path / "audit.jsonl")
    audit.emit(f"event-{marker}", payload=marker)
    audit.emit("false", payload="false")
    lines = audit.path.read_text(encoding="utf-8").splitlines()
    first = json.loads(lines[0])
    second = json.loads(lines[1])
    assert first["event"] == f"event-{marker}"
    assert first["payload"] == "[GİZLENDİ]"
    assert first["timestamp"].endswith("+00:00")
    assert second["event"] == "false"
    assert second["timestamp"].endswith("+00:00")


def test_estimated_tokens_count_is_preserved_as_int(tmp_path: Path) -> None:
    audit = AuditLog(tmp_path / "audit.jsonl")
    audit.emit(
        "tool_budget_trim",
        estimated_tokens=7200,
        context_estimated_tokens=512,
        api_token="synthetic-secret-token",
    )
    record = json.loads(audit.path.read_text(encoding="utf-8"))
    assert record["estimated_tokens"] == 7200
    assert isinstance(record["estimated_tokens"], int)
    assert record["context_estimated_tokens"] == 512
    assert record["api_token"] == "[GİZLENDİ]"
