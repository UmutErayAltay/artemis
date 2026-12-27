"""İngilizce kip (EN) ve Türkçe değişmezlik (TR) testleri.

Gerçek makineye, ağa veya ses aygıtına dokunulmaz: tüm testler `tmp_path` ve sahte
bağımlılıklar kullanır; her test sonrası dil `"tr"` olarak geri yüklenir.
"""

from __future__ import annotations

import json
import subprocess
import sys
from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

import artemis.i18n as i18n
from artemis.brain.fake import ScriptedProvider
from artemis.brain.models import Completion, ToolCall
from artemis.channels import cli
from artemis.channels.desktop.window_restart import adapt_voice_for_language_switch
from artemis.channels.runtime import create_runtime
from artemis.channels.telegram.channel import telegram_commands
from artemis.channels.voice import factory as voice_factory
from artemis.config.settings import (
    BriefingConfig,
    ProactiveConfig,
    Settings,
    SkillsConfig,
    TelegramConfig,
    VoiceConfig,
)
from artemis.memory.companion import (
    companion_dir,
    ensure_skeleton,
    read_companion,
    write_companion,
)
from artemis.proactive.daily_summary import build_summary
from artemis.proactive.delivery import PRIVATE_WITHHELD, Deliverer
from artemis.proactive.scheduler import ProactiveScheduler
from artemis.safety.audit import AuditLog
from artemis.safety.gate import SafetyGate, TurnState
from artemis.skills import ensure_example, load_skills, parse_bytes, skills_dir, templates
from artemis.tools.base import ToolContext
from artemis.tools.registry import ToolRegistry, discover_tools
from artemis.tools.system_control import SystemControl
from tests.telegram_fake import CHAT_ID, build_harness, make_message, sent_bodies


@pytest.fixture(autouse=True)
def _restore_language() -> Iterator[None]:
    """Her testten önce ve sonra dili varsayılan Türkçeye döndürür."""
    i18n.set_language("tr")
    try:
        yield
    finally:
        i18n.set_language("tr")


# ------------------------------------------------------------------ 1. Proaktif + kapatma


class _FakeRunner:
    def __init__(self) -> None:
        self.calls: list[list[str]] = []

    def __call__(self, args: list[str], **_kwargs: Any) -> subprocess.CompletedProcess[str]:
        self.calls.append(list(args))
        return subprocess.CompletedProcess(args, 0, "", "")


def _audit_line(event: str, hour: int = 10, **fields: Any) -> str:
    stamp = datetime(2026, 10, 15, hour, 0, tzinfo=UTC).isoformat()
    return json.dumps({"event": event, "timestamp": stamp, **fields}, ensure_ascii=False)


def _sample_audit(tmp_path: Path) -> Path:
    audit = tmp_path / "audit.jsonl"
    rows = [
        _audit_line("turn_start", turn_id="t1"),
        _audit_line(
            "tool_requested", turn_id="t1", tool="create_file", arguments={"path": "a.txt"}
        ),
        _audit_line(
            "tool_result",
            turn_id="t1",
            tool="create_file",
            result={"success": True, "status": "ok"},
        ),
        _audit_line("turn_end", turn_id="t1", stop_reason="completed", usage={"cost_usd": "0.01"}),
        _audit_line("code_agent_done", job_id="j1", project="demo", status="completed"),
        _audit_line("routine_run_end", name="morning", completed=True),
        _audit_line("dictation", chars=10),
    ]
    audit.write_text("\n".join(rows) + "\n", encoding="utf-8")
    return audit


async def _run_reminder_and_briefing(tmp_path: Path) -> tuple[list[tuple[str, str]], list[str]]:
    now = datetime(2026, 10, 15, 6, 10, tzinfo=UTC)  # 09:10 Europe/Istanbul
    due = datetime(2026, 10, 15, 6, 0, tzinfo=UTC)  # 10 dk gecikmeli
    workspace = tmp_path / "ws"
    workspace.mkdir(parents=True, exist_ok=True)
    settings = Settings(
        workspace=workspace,
        state_dir=tmp_path / "state",
        audit_path=tmp_path / "audit.jsonl",
        persist_memory=False,
        proactive=ProactiveConfig(
            enabled=True,
            briefings=(
                BriefingConfig(
                    name="morning",
                    at=datetime(2026, 10, 15, 9, 0).time(),
                    prompt="Status",
                ),
            ),
        ),
        telegram=TelegramConfig(chat_id=CHAT_ID),
    )
    provider = ScriptedProvider([Completion(content="All clear.")])
    runtime = create_runtime(
        tmp_path / "unused.yaml",
        lambda *_: False,
        provider=provider,
        settings=settings,
    )
    panel_items: list[tuple[str, str]] = []
    tg_texts: list[str] = []

    class FakeTg:
        def send_message(self, _chat_id: int, text: str, **_kw: Any) -> None:
            tg_texts.append(text)

    deliverer = Deliverer(
        settings,
        runtime.audit,
        panel=lambda title, body: panel_items.append((title, body)) or True,
        toast=None,
        telegram=FakeTg(),  # type: ignore[arg-type]
    )
    store = runtime.context.services["proactive_store"]
    store.add_reminder(
        "Call doctor", due, tainted=True, private=True, now=due - timedelta(minutes=5)
    )
    scheduler = ProactiveScheduler(runtime, store, deliverer, clock=lambda: now, owner="test")
    await scheduler.tick()
    runtime.shutdown()
    return panel_items, tg_texts


async def test_item1_proactive_daily_summary_and_shutdown_in_en(tmp_path: Path) -> None:
    i18n.set_language("en")
    panel_items, tg_texts = await _run_reminder_and_briefing(tmp_path / "p")
    assert any(
        title == "Reminder" and "Delayed:" in body and "external content" in body
        for title, body in panel_items
    )
    assert any(title == "Briefing · morning" for title, _ in panel_items)
    assert any("private content" in text and "Telegram" in text for text in tg_texts)

    start = datetime(2026, 10, 14, 21, 0, tzinfo=UTC)
    summary = build_summary(
        _sample_audit(tmp_path),
        date(2026, 10, 15),
        start,
        start + timedelta(days=1),
        reminders={"delivered": 2, "missed": 1},
        late_at="2026-10-15 23:00",
    )
    assert summary is not None
    assert "# Daily summary · 2026-10-15" in summary
    assert "## Conversation" in summary and "chat 1" in summary
    assert "## Tools" in summary and "## Files" in summary
    assert "a.txt (created)" in summary
    assert "Code job demo: completed" in summary
    assert "morning: completed" in summary
    assert "delivered 2, missed 1" in summary
    assert "dictation 1" in summary
    assert "Model spend: $0.0100" in summary

    runner = _FakeRunner()
    control = SystemControl(runner=runner, platform="win32")
    control.power("shutdown", delay_seconds=90)
    control.power("restart", delay_seconds=60)
    assert "will shut down in 90 seconds" in runner.calls[0][5]
    assert "shutdown /a" in runner.calls[0][5]
    assert "will restart in 60 seconds" in runner.calls[1][5]


async def test_item1_proactive_daily_summary_and_shutdown_unchanged_in_tr(tmp_path: Path) -> None:
    i18n.set_language("tr")
    panel_items, tg_texts = await _run_reminder_and_briefing(tmp_path / "p")
    assert any(
        title == "Hatırlatma"
        and "(Gecikmeli:" in body
        and "(Bu hatırlatma dış bir içerik okunduktan sonra kuruldu.)" in body
        for title, body in panel_items
    )
    assert any(title == "Brifing · morning" for title, _ in panel_items)
    assert PRIVATE_WITHHELD in tg_texts

    start = datetime(2026, 10, 14, 21, 0, tzinfo=UTC)
    summary = build_summary(
        _sample_audit(tmp_path),
        date(2026, 10, 15),
        start,
        start + timedelta(days=1),
        reminders={"delivered": 2, "missed": 1},
    )
    assert summary is not None
    assert "# Gün özeti · 2026-10-15" in summary
    assert "## Konuşma" in summary and "sohbet 1" in summary
    assert "a.txt (oluşturuldu)" in summary
    assert "Kod işi demo: completed" in summary
    assert "iletildi 2, kaçırıldı 1" in summary
    assert "Model harcaması: $0.0100" in summary

    runner = _FakeRunner()
    control = SystemControl(runner=runner, platform="win32")
    control.power("shutdown", delay_seconds=90)
    assert "90 saniye sonra kapanacak." in runner.calls[0][5]


# ------------------------------------------------------------------ 2. Telegram + CLI takma adlar


async def test_item2_telegram_and_cli_english_aliases_and_menu_in_en(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    i18n.set_language("en")
    menu = telegram_commands()
    assert [item["command"] for item in menu] == ["new", "stop", "cancel", "help"]

    harness = build_harness(tmp_path / "tg", monkeypatch)
    try:
        provider = ScriptedProvider([])
        channel, runtime = harness.channel(provider, ToolRegistry())
        try:
            # Yetkisiz gönderici İngilizce takma adla da reddedilir (aynı yetki kapısı).
            await channel.handle_update(make_message(1, "/new", from_id=999, chat_id=999))
            assert sent_bodies(harness.fake) == []

            await channel.handle_update(make_message(2, "/help"))
            await channel.handle_update(make_message(3, "/new"))
            await channel.handle_update(make_message(4, "/stop"))
            await channel.handle_update(make_message(5, "/cancel"))
            # Türkçe komutlar İngilizce modda da çalışmaya devam eder.
            await channel.handle_update(make_message(6, "/yeni"))
            texts = [body["text"] for body in sent_bodies(harness.fake)]
            assert "/new" in texts[0] and "/stop" in texts[0]
            assert texts[1] == "New chat started."
            assert texts[2] == "No computer-use session is running."
            assert texts[3] == "No computer-use session is running."
            assert texts[4] == "New chat started."
        finally:
            runtime.shutdown()
    finally:
        harness.close()

    # CLI: /help, /new, /history status, /quit ve autostart status takma adları
    cfg = tmp_path / "cli-cfg.yaml"
    cfg.write_text("workspace: ws\nlanguage: en\n", encoding="utf-8")
    monkeypatch.setattr("artemis.channels.autostart.Autostart._windows_store", lambda _s: None)
    monkeypatch.setattr(sys, "argv", ["artemis", "autostart", "status", "--config", str(cfg)])
    with pytest.raises(SystemExit) as exc_info:
        cli.main()
    assert exc_info.value.code == 1
    assert "Autostart is only available on Windows." in capsys.readouterr().out

    dispatched: list[tuple[str, dict[str, Any]]] = []
    resets: list[bool] = []

    class FakeRunnerObj:
        def reset_context(self) -> bool:
            resets.append(True)
            return True

        def cancel_current(self) -> bool:
            return False

        async def dispatch_tool(self, name: str, args: Any) -> Any:
            dispatched.append((name, args.model_dump()))
            return SimpleNamespace(message="ok", data={"action": args.action})

    fake_runtime = SimpleNamespace(
        runner=FakeRunnerObj(),
        context=SimpleNamespace(cancelled=SimpleNamespace(set=lambda: None)),
        gate=SimpleNamespace(pending_notice=""),
        shutdown=lambda: None,
    )
    monkeypatch.setattr(cli, "create_runtime", lambda *_a, **_kw: fake_runtime)
    monkeypatch.setattr(
        cli,
        "load_settings",
        lambda _p: SimpleNamespace(primary_model="fake", language="en"),
    )
    inputs = iter(["/help", "/new", "/history status", "/history keep 7", "/quit"])
    monkeypatch.setattr("builtins.input", lambda _prompt: next(inputs))
    await cli.chat(cfg)
    out = capsys.readouterr().out
    assert "/new" in out and "/history status" in out
    assert len(resets) == 1
    assert dispatched == [
        ("conversation_history", {"action": "status", "retention_days": 0}),
        ("conversation_history", {"action": "retention", "retention_days": 7}),
    ]


async def test_item2_telegram_and_cli_turkish_commands_unchanged_in_tr(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    i18n.set_language("tr")
    menu = telegram_commands()
    assert [item["command"] for item in menu] == ["yeni", "dur", "iptal", "yardim"]

    harness = build_harness(tmp_path / "tg-tr", monkeypatch)
    try:
        channel, runtime = harness.channel(ScriptedProvider([]), ToolRegistry())
        try:
            await channel.handle_update(make_message(10, "/yardim"))
            await channel.handle_update(make_message(11, "/yeni"))
            await channel.handle_update(make_message(12, "/dur"))
            # İngilizce takma ad Türkçe modda da aynı işleyiciden geçer.
            await channel.handle_update(make_message(13, "/new"))
            texts = [body["text"] for body in sent_bodies(harness.fake)]
            assert "/yeni" in texts[0] and "/dur" in texts[0] and "/iptal" in texts[0]
            assert texts[1] == "Yeni sohbet başladı."
            assert texts[2] == "Çalışan bir bilgisayar kullanımı oturumu yok."
            assert texts[3] == "Yeni sohbet başladı."
        finally:
            runtime.shutdown()
    finally:
        harness.close()


# ------------------------------------------------------------------ 3. Ses (Piper + STT)


def _write_fake_piper(models_dir: Path, voice_id: str) -> tuple[Path, Path]:
    models_dir.mkdir(parents=True, exist_ok=True)
    onnx = models_dir / f"{voice_id}.onnx"
    cfg = models_dir / f"{voice_id}.onnx.json"
    onnx.write_bytes(b"fake-onnx")
    cfg.write_text('{"audio": {"sample_rate": 22050}}', encoding="utf-8")
    return onnx, cfg


def test_item3_english_voice_switch_picks_installed_or_notifies_and_respects_explicit(
    tmp_path: Path,
) -> None:
    i18n.set_language("en")
    models_dir = tmp_path / "models"
    tr_onnx, tr_json = _write_fake_piper(models_dir, "tr_TR-dfki-medium")
    cfg_path = tmp_path / "config.yaml"

    # 1) İngilizce Piper kurulu değilken mevcut ses korunur, indirme yok, tek satır uyarı verilir.
    settings_default = Settings(
        language="en",
        state_dir=tmp_path / "state",
        voice=VoiceConfig(
            tts_backend="piper",
            piper_voice="tr_TR-dfki-medium",
            piper_model=tr_onnx,
            piper_config=tr_json,
            stt_language="tr_en",
        ),
    )
    resolved_missing, notice = voice_factory.resolve_voice_for_language(
        settings_default, config_path=cfg_path
    )
    assert resolved_missing.piper_voice == "tr_TR-dfki-medium"
    assert resolved_missing.piper_model == tr_onnx
    assert resolved_missing.stt_language == "en"
    assert notice is not None and "Settings > Voice" in notice

    # 2) Katalogdaki İngilizce Piper diskte kuruluysa otomatik seçilir ve uyarı gerekmez.
    en_onnx, en_json = _write_fake_piper(models_dir, "en_US-lessac-medium")
    resolved_installed, notice_installed = voice_factory.resolve_voice_for_language(
        settings_default, config_path=cfg_path
    )
    assert resolved_installed.piper_voice == "en_US-lessac-medium"
    assert resolved_installed.piper_model == en_onnx
    assert resolved_installed.piper_config == en_json
    assert resolved_installed.stt_language == "en"
    assert notice_installed is None

    # 3) Kullanıcının açık ses/STT seçimi asla ezilmez.
    custom_onnx, custom_json = _write_fake_piper(models_dir, "tr_TR-fahrettin-medium")
    settings_explicit = Settings(
        language="en",
        state_dir=tmp_path / "state",
        voice=VoiceConfig(
            tts_backend="piper",
            piper_voice="tr_TR-fahrettin-medium",
            piper_model=custom_onnx,
            piper_config=custom_json,
            stt_language="tr",
        ),
    )
    resolved_explicit, notice_explicit = voice_factory.resolve_voice_for_language(
        settings_explicit, config_path=cfg_path
    )
    assert resolved_explicit.piper_voice == "tr_TR-fahrettin-medium"
    assert resolved_explicit.piper_model == custom_onnx
    assert resolved_explicit.stt_language == "tr"
    assert notice_explicit is None

    # 4) Ayarlar dil geçişi yardımcısı (`window_restart`) da aynı kuralı uygular.
    loaded_tr = Settings(
        language="tr",
        state_dir=tmp_path / "state",
        voice=VoiceConfig(
            tts_backend="piper",
            piper_voice="tr_TR-dfki-medium",
            piper_model=tr_onnx,
            piper_config=tr_json,
            stt_language="tr_en",
        ),
    )
    adjusted, model_upd, cfg_upd, sw_notice = adapt_voice_for_language_switch(
        cfg_path,
        loaded_tr,
        {
            ("language",): "en",
            ("voice", "piper_voice"): "tr_TR-dfki-medium",
            ("voice", "stt_language"): "tr_en",
        },
        "en",
    )
    assert adjusted[("voice", "piper_voice")] == "en_US-lessac-medium"
    assert adjusted[("voice", "stt_language")] == "en"
    assert model_upd == en_onnx and cfg_upd == en_json and sw_notice is None


def test_item3_turkish_mode_keeps_turkish_voice_and_stt_unchanged(tmp_path: Path) -> None:
    i18n.set_language("tr")
    models_dir = tmp_path / "models"
    tr_onnx, tr_json = _write_fake_piper(models_dir, "tr_TR-dfki-medium")
    _write_fake_piper(models_dir, "en_US-lessac-medium")
    settings_tr = Settings(
        language="tr",
        state_dir=tmp_path / "state",
        voice=VoiceConfig(
            tts_backend="piper",
            piper_voice="tr_TR-dfki-medium",
            piper_model=tr_onnx,
            piper_config=tr_json,
            stt_language="tr_en",
        ),
    )
    resolved, notice = voice_factory.resolve_voice_for_language(
        settings_tr, config_path=tmp_path / "config.yaml"
    )
    assert resolved.piper_voice == "tr_TR-dfki-medium"
    assert resolved.piper_model == tr_onnx
    assert resolved.stt_language == "tr_en"
    assert notice is None


# ------------------------------------------------------------------ 4. Companion + şablonlar


async def _dispatch_tool(
    state_dir: Path, tmp_path: Path, name: str, **arguments: Any
) -> Any:
    workspace = tmp_path / "ws"
    workspace.mkdir(exist_ok=True)
    settings = Settings(
        workspace=workspace,
        state_dir=state_dir,
        audit_path=tmp_path / "audit.jsonl",
    )
    context = ToolContext(workspace, settings, AuditLog(settings.audit_path))
    gate = SafetyGate(discover_tools())
    return await gate.dispatch(
        ToolCall(id="c1", name=name, arguments=arguments),
        context,
        TurnState(),
        lambda *_: True,
    )


async def test_item4_companion_and_skill_templates_in_en_and_legacy_tr_compat(
    tmp_path: Path,
) -> None:
    i18n.set_language("en")
    # Yeni oluşturulan companion dosyaları İngilizce başlık alır.
    en_state = tmp_path / "en_state"
    ensure_skeleton(en_state)
    assert read_companion(en_state, "kimlik", 200).startswith("# Identity\n")
    assert read_companion(en_state, "isler", 200).startswith("# Open work\n")
    assert read_companion(en_state, "son_oturum", 200).startswith("# Last session\n")

    added = await _dispatch_tool(en_state, tmp_path, "memory_rule_add", text="Be concise.")
    assert added.success is True
    kimlik_en = read_companion(en_state, "kimlik", 1000)
    assert "## Rules\n- Be concise.\n" in kimlik_en
    listed = await _dispatch_tool(en_state, tmp_path, "memory_changes")
    assert listed.data["rules"] == ["Be concise."]

    # Var olan Türkçe başlıklı dosya İngilizce modda okunur, güncellenir, çoğaltılmaz.
    tr_state = tmp_path / "tr_state"
    ensure_skeleton(tr_state, language="tr")
    write_companion(
        tr_state,
        "kimlik",
        "# Kimlik\n\n## Kurallar\n- Türkçe kural.\n",
        source="t",
        turn_id="1",
        tainted=False,
    )
    write_companion(
        tr_state,
        "isler",
        "# Açık işler\n- a\n\n## Tamamlanan kod işleri\n- eski makbuz\n",
        source="t",
        turn_id="2",
        tainted=False,
    )
    assert (
        await _dispatch_tool(tr_state, tmp_path, "memory_changes")
    ).data["rules"] == ["Türkçe kural."]
    await _dispatch_tool(tr_state, tmp_path, "memory_rule_add", text="English rule.")
    kimlik_legacy = read_companion(tr_state, "kimlik", 2000)
    assert kimlik_legacy.count("## Kurallar") == 1
    assert "## Rules" not in kimlik_legacy
    assert "- Türkçe kural." in kimlik_legacy and "- English rule." in kimlik_legacy
    removed = await _dispatch_tool(
        tr_state, tmp_path, "memory_rule_remove", text="Türkçe kural."
    )
    assert removed.success is True
    assert "- Türkçe kural." not in read_companion(tr_state, "kimlik", 2000)

    # Isler.md oturum güncellemesi var olan Türkçe makbuz bölümünü bozmaz/çoğaltmaz.
    upd = await _dispatch_tool(
        tr_state, tmp_path, "memory_session_update", isler="# Open work\n- new item"
    )
    assert upd.success is True
    isler_legacy = read_companion(tr_state, "isler", 2000)
    assert isler_legacy.count("## Tamamlanan kod işleri") == 1
    assert "## Completed code jobs" not in isler_legacy
    assert "- eski makbuz" in isler_legacy

    # İngilizce beceri şablonları: 8 dosya, hepsi geçerli YAML+frontmatter.
    en_templates = templates()
    assert len(en_templates) == 8
    en_names = [name for name, _ in en_templates]
    assert "example-daily-summary" in en_names and "weekly-report" in en_names
    for name, text in en_templates:
        parsed = parse_bytes(text.encode("utf-8"), name)
        assert parsed.name == name

    en_skills_settings = Settings(
        language="en",
        workspace=tmp_path / "ws_sk",
        state_dir=tmp_path / "st_sk",
        audit_path=tmp_path / "sk.jsonl",
        skills=SkillsConfig(enabled=True, folder=tmp_path / "en_skills"),
    )
    ensure_example(en_skills_settings)
    loaded_en = load_skills(en_skills_settings)
    assert sorted(s.name for s in loaded_en.skills) == sorted(en_names)
    assert loaded_en.invalid == []

    # Var olan Türkçe beceri klasörüne dokunulmaz, İngilizce kopya eklenmez.
    tr_skills_folder = tmp_path / "tr_skills"
    tr_skills_settings = Settings(
        language="tr",
        workspace=tmp_path / "ws_sk2",
        state_dir=tmp_path / "st_sk2",
        audit_path=tmp_path / "sk2.jsonl",
        skills=SkillsConfig(enabled=True, folder=tr_skills_folder),
    )
    ensure_example(tr_skills_settings)
    before_files = sorted(p.name for p in skills_dir(tr_skills_settings).iterdir())
    ensure_example(tr_skills_settings.model_copy(update={"language": "en"}))
    assert sorted(p.name for p in skills_dir(tr_skills_settings).iterdir()) == before_files


async def test_item4_companion_and_skill_templates_unchanged_in_tr(tmp_path: Path) -> None:
    i18n.set_language("tr")
    tr_state = tmp_path / "tr_only"
    ensure_skeleton(tr_state)
    assert (companion_dir(tr_state) / "Kimlik.md").read_text(encoding="utf-8") == (
        "# Kimlik\n\nKullanıcının adı, hitabı ve çalışma tercihleri buraya yazılır.\n"
    )
    assert (companion_dir(tr_state) / "Isler.md").read_text(encoding="utf-8") == (
        "# Açık işler\n\nHenüz kayıtlı açık iş yok.\n"
    )
    assert (companion_dir(tr_state) / "SonOturum.md").read_text(encoding="utf-8") == (
        "# Son oturum\n\nSon oturumun kısa özeti ve kaldığımız yer buraya yazılır.\n"
    )
    added = await _dispatch_tool(tr_state, tmp_path, "memory_rule_add", text="Kısa yaz.")
    assert added.success is True
    assert "## Kurallar\n- Kısa yaz.\n" in read_companion(tr_state, "kimlik", 1000)

    tr_templates = templates()
    assert len(tr_templates) == 8
    tr_names = [name for name, _ in tr_templates]
    assert "ornek-gunluk-ozet" in tr_names and "haftalik-rapor" in tr_names
