"""Masaüstü araçları: uygulama adı çözümü."""



def test_english_browser_word_resolves_to_configured_browser_alias(tmp_path) -> None:
    from artemis.config.settings import Settings
    from artemis.safety.audit import AuditLog
    from artemis.tools.base import ToolContext
    from artemis.tools.plugins.desktop import application_match

    settings = Settings(
        workspace=tmp_path, state_dir=tmp_path / "s", audit_path=tmp_path / "a.jsonl",
        applications={"tarayıcı": "C:/b/brave.exe"},
    )
    audit = AuditLog(settings.audit_path)
    context = ToolContext(workspace=tmp_path, settings=settings, audit=audit)
    for word in ("browser", "Web_Browser"):
        assert application_match(context, word, fuzzy=True).executable == "C:/b/brave.exe"
