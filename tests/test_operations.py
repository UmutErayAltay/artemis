"""Mesaj işlem kartlarının gruplama ve özet kuralları (Qt'siz)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from artemis.channels.desktop.operations import (
    CARDS_KEPT,
    CHIP_TONES,
    Card,
    OperationLog,
    ToolOp,
)

LABELS = {
    "open_application": ("Uygulama açma", "Uygulama açıldı"),
    "computer_use": ("Bilgisayar kullanımı", "Bilgisayar kullanıldı"),
}
SECRET = "«gizli-metin»"


def _log() -> OperationLog:
    return OperationLog(clock=lambda: "12:00")


def _feed(log: OperationLog, request: str, event: str, **fields: Any) -> None:
    log.feed(request, event, fields, LABELS)


def _tool_flow(log: OperationLog, request: str, status: str = "ok", success: bool = True) -> None:
    args = {"app": "notepad", "text": SECRET}
    _feed(log, request, "turn_start", turn_id="t")
    _feed(log, request, "tool_requested", tool="open_application", arguments=args)
    _feed(log, request, "approval", tool="open_application", arguments=args, approved=True)
    _feed(log, request, "tool_dispatch", tool="open_application", arguments=args)
    _feed(
        log, request, "tool_result", tool="open_application", elapsed_seconds=0.25,
        result={"status": status, "success": success, "message": "Notepad açıldı."},
    )
    _feed(log, request, "turn_end", stop_reason="completed")


def test_malformed_url_argument_does_not_raise() -> None:
    # K12: "http://[::1" urlsplit'te ValueError atardı; arayüz kartı çökmesin.
    from artemis.channels.desktop.operations import summarize_arguments

    assert "http://[::1" in summarize_arguments({"url": "http://[::1"})


def test_two_messages_two_cards_newest_first() -> None:
    log = _log()
    log.begin("r1", "ilk mesaj")
    log.begin("r2", "ikinci mesaj")
    _tool_flow(log, "r1")
    _tool_flow(log, "r2")
    assert [c.title for c in log.newest_first()] == ["ikinci mesaj", "ilk mesaj"]
    assert all(len(c.ops) == 1 for c in log.cards.values())


def test_request_dispatch_result_merge_into_one_row() -> None:
    log = _log()
    log.begin("r1", "aç")
    _tool_flow(log, "r1")
    (op,) = log.cards["r1"].ops
    assert op.label == "Uygulama açma" and op.summary.startswith("notepad")
    assert op.state == "ok" and op.state_text == "✓ tamamlandı"
    assert op.message == "Notepad açıldı." and op.duration == "250 ms"
    assert op.approval == "Onay verildi"
    assert log.cards["r1"].chip == "Tamam"


def test_running_until_result_then_chip_changes() -> None:
    log = _log()
    log.begin("r1", "aç")
    _feed(log, "r1", "tool_requested", tool="open_application", arguments={})
    assert log.cards["r1"].chip == "Çalışıyor"
    assert log.cards["r1"].ops[0].state == "running"


def test_sent_status_reads_unverified() -> None:
    log = _log()
    log.begin("r1", "aç")
    _tool_flow(log, "r1", status="sent", success=False)
    card = log.cards["r1"]
    assert card.ops[0].state == "sent" and "doğrulanamadı" in card.ops[0].state_text
    assert "✓" not in card.ops[0].state_text
    assert card.chip == "Doğrulanamadı"


def test_chip_for_cancel_error_and_failure() -> None:
    log = _log()
    for request, reason in (("a", "cancelled"), ("b", "timeout")):
        log.begin(request, request)
        _feed(log, request, "turn_end", stop_reason=reason)
    assert log.cards["a"].chip == "İptal" and log.cards["b"].chip == "Hata"
    log.begin("c", "c")
    log.fail("c")
    assert log.cards["c"].chip == "Hata"
    log.begin("d", "d")
    _tool_flow(log, "d", status="error", success=False)
    assert log.cards["d"].chip == "Hata"


def test_approval_notes() -> None:
    log = _log()
    log.begin("r1", "x")
    _feed(log, "r1", "tool_requested", tool="open_application", arguments={})
    _feed(log, "r1", "approval", tool="open_application", approved=False)
    _feed(log, "r1", "tool_result", tool="open_application",
          result={"status": "denied", "success": False})
    op = log.cards["r1"].ops[0]
    assert op.approval == "Onay reddedildi" and op.state == "denied"
    _feed(log, "r1", "tool_requested", tool="computer_use", arguments={})
    _feed(log, "r1", "approval_skipped", tool="computer_use", auto_mode=True)
    assert log.cards["r1"].ops[1].approval == "Otomatik onay"


def test_typed_text_never_exposed() -> None:
    log = _log()
    log.begin("r1", "yaz")
    _tool_flow(log, "r1")
    card = log.cards["r1"]
    visible = " ".join(
        [card.title, card.chip, *[f"{o.summary} {o.message} {o.state_text}" for o in card.ops]]
    )
    assert SECRET not in visible and SECRET not in "\n".join(card.details)
    assert any("text=" + str(len(SECRET)) + " karakter" in line for line in card.details)


def test_internal_events_hidden_from_rows_but_in_details() -> None:
    log = _log()
    log.begin("r1", "x")
    _feed(log, "r1", "turn_start", turn_id="t")
    _feed(log, "r1", "model_response")
    _feed(log, "r1", "privacy_decision")
    card = log.cards["r1"]
    assert card.ops == []
    assert [line.split(" · ")[0] for line in card.details] == [
        "turn_start", "model_response", "privacy_decision",
    ]


def test_card_cap_drops_oldest() -> None:
    log = _log()
    for index in range(CARDS_KEPT + 5):
        log.begin(f"r{index}", f"m{index}")
    assert len(log.cards) == CARDS_KEPT
    assert "r0" not in log.cards and f"r{CARDS_KEPT + 4}" in log.cards


def test_computer_step_subrows_and_verdict() -> None:
    log = _log()
    log.begin("r1", "bilgisayar")
    _feed(log, "r1", "tool_requested", tool="computer_use", arguments={"goal": "Not defterini aç"})
    _feed(log, "r1", "computer_step", step=3, action="click", reason="Tıklıyorum",
          sensitive=False, auto_approved=True)
    _feed(log, "r1", "computer_step", step=4, action="type", text_length=7, reason="")
    _feed(log, "r1", "computer_verify", verified=False, evidence="pencere görünmüyor")
    _feed(log, "r1", "tool_result", tool="computer_use",
          result={"status": "sent", "success": False, "message": "ekranda doğrulanamadı: x"})
    (op,) = log.cards["r1"].ops
    assert op.summary == "Not defterini aç"
    texts = [sub.text for sub in op.subrows]
    assert texts[0].startswith("Adım 3 · Tıklama — Tıklıyorum")
    assert texts[1] == "Adım 4 · Yazma (7 karakter)"
    assert texts[2] == "Ekranda doğrulanamadı: pencere görünmüyor"
    assert op.message == "ekranda doğrulanamadı: x" and op.state == "sent"


def test_computer_verify_absent_and_orphan_events_are_harmless() -> None:
    log = _log()
    _feed(log, "r1", "computer_step", step=1, action="click")  # araç satırı yok
    _feed(log, "r1", "tool_requested", tool="computer_use", arguments={})
    _feed(log, "r1", "tool_result", tool="computer_use",
          result={"status": "ok", "success": True})
    assert log.cards["r1"].ops[0].subrows == []
    assert log.feed(None, "turn_start", {}, LABELS) is None


def test_summary_truncates_and_reduces_url_and_path() -> None:
    from artemis.channels.desktop.operations import summarize_arguments

    long = "a" * 200
    assert len(summarize_arguments({"goal": long})) <= 80
    assert summarize_arguments({"url": "https://example.com/x?token=1"}) == "example.com"
    assert summarize_arguments({"path": "C:\\a\\b\\rapor.txt"}) == "rapor.txt"
    assert summarize_arguments({"content": SECRET}) == "content: 13 karakter"


def test_computer_step_shows_observed_as_muted_second_line() -> None:
    log = _log()
    _feed(log, "r1", "tool_requested", tool="computer_use", arguments={"goal": "x"})
    _feed(log, "r1", "computer_step", step=2, action="type", text_length=9, reason="yaz",
          observed="video durdu " + "u" * 200)
    _feed(log, "r1", "computer_step", step=3, action="click", reason="", observed="")
    (op,) = log.cards["r1"].ops
    texts = [sub.text for sub in op.subrows]
    assert texts[0] == "Adım 2 · Yazma (9 karakter) — yaz"
    assert texts[1].startswith("↳ sonuç: video durdu") and len(texts[1]) <= len("↳ sonuç: ") + 120
    assert op.subrows[1].kind == "info"
    assert len(texts) == 3 and texts[2] == "Adım 3 · Tıklama"


def test_chip_not_tamam_for_denied_or_interrupted() -> None:
    denied_card = Card(
        "r1", "onay", "12:00", ended=True, stop_reason="completed",
        ops=[ToolOp("open_application", "Uygulama açma", state="denied")],
    )
    interrupted_card = Card(
        "r2", "kesildi", "12:00", ended=True, stop_reason="completed",
        ops=[ToolOp("open_application", "Uygulama açma", state="interrupted")],
    )
    assert denied_card.chip != "Tamam" and denied_card.chip in CHIP_TONES
    assert interrupted_card.chip != "Tamam" and interrupted_card.chip in CHIP_TONES


def test_finish_tool_closes_direct_panel_cards() -> None:
    for status, success, expected_chip in (
        ("ok", True, "Tamam"),
        ("denied", False, "İptal"),
        ("error", False, "Hata"),
        ("sent", False, "Doğrulanamadı"),
    ):
        log = _log()
        log.begin("r1", "Kasa")
        _feed(log, "r1", "tool_requested", tool="open_application", arguments={})
        _feed(
            log,
            "r1",
            "tool_result",
            tool="open_application",
            result={"status": status, "success": success},
        )
        assert log.cards["r1"].chip == "Çalışıyor"
        card = log.finish_tool("r1")
        assert card is not None and card.chip == expected_chip

    empty_log = _log()
    assert empty_log.finish_tool("missing") is None


def test_submit_tool_emits_turn_end_after_tool_result_so_card_closes(tmp_path: Path) -> None:
    import time

    from artemis.brain.fake import ScriptedProvider
    from artemis.channels.desktop.bridge import Activity, DesktopBridge, State, ToolFinished
    from artemis.channels.runtime import create_runtime
    from artemis.config.settings import Settings
    from artemis.safety.audit import AuditLog
    from artemis.tools.plugins.routines import RoutineList
    from artemis.tools.registry import ToolRegistry

    settings = Settings(workspace=tmp_path, persist_memory=False, routines={"enabled": True})  # type: ignore[arg-type]

    def factory(config: Path, approve: Any, on_record: Any) -> Any:
        registry = ToolRegistry()
        registry.register(RoutineList)
        return create_runtime(
            config, approve, settings=settings, provider=ScriptedProvider([]),
            registry=registry, audit=AuditLog(tmp_path / "audit.jsonl", on_record),
        )

    bridge = DesktopBridge(tmp_path / "unused.yaml", factory)
    try:
        deadline = time.monotonic() + 10
        events: list[Any] = []
        while time.monotonic() < deadline:
            events += bridge.poll_events()
            if any(isinstance(e, State) and e.state == "ready" for e in events):
                break
            time.sleep(0.01)

        req_id = bridge.submit_tool("routine_list", RoutineList.args_model())
        assert req_id is not None
        log = _log()
        log.begin(req_id, "Rutinler")
        collected: list[Any] = []
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            batch = bridge.poll_events()
            for ev in batch:
                collected.append(ev)
                if isinstance(ev, Activity):
                    labels = {"routine_list": ("Rutinler", "Rutinler")}
                    log.feed(ev.request_id, ev.event, ev.fields, labels)
            if any(isinstance(ev, Activity) and ev.event == "turn_end" for ev in collected):
                break
            time.sleep(0.01)

        names = [
            ev.event for ev in collected if isinstance(ev, Activity) and ev.request_id == req_id
        ]
        assert names[-2:] == ["tool_result", "turn_end"]
        assert any(isinstance(ev, ToolFinished) and ev.request_id == req_id for ev in collected)
        assert log.cards[req_id].chip == "Tamam"
    finally:
        bridge.shutdown()
