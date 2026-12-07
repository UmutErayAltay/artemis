"""Güvenli sayfa okuma (`web_fetch`), metin çıkarımı ve SSRF koruması testleri."""

from __future__ import annotations

import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest

from artemis.brain.models import ToolCall
from artemis.config.settings import Settings
from artemis.safety.audit import AuditLog
from artemis.safety.gate import SITE_NOTICE, SafetyGate, TurnState
from artemis.tools.base import ToolContext
from artemis.tools.plugins.information import WebFetch
from artemis.tools.registry import ToolRegistry
from artemis.tools.web_fetch import (
    MAX_RESPONSE_BYTES,
    FetchError,
    extract_text,
    fetch_page,
    is_unreadable_url,
)


def test_extract_text_strips_noise_and_prefers_main() -> None:
    filler = " ".join(["Anadolu rock 1960'lı yıllarda doğdu."] * 20)
    html = (
        "<html><head><title>  Anadolu   Rock   Tarihi </title>"
        "<style>.x{color:red}</style><script>alert(1)</script></head>"
        "<body><nav>Menü Linkleri</nav><header>Üst Başlık</header>"
        f"<main><h1>Anadolu Rock</h1><p>{filler}</p></main>"
        "<footer>Telif Hakkı</footer></body></html>"
    )
    title, text, truncated = extract_text(html, max_chars=2000)
    assert title == "Anadolu Rock Tarihi"
    assert "Anadolu Rock" in text
    assert "1960'lı yıllarda doğdu" in text
    assert "Menü Linkleri" not in text
    assert "Üst Başlık" not in text
    assert "Telif Hakkı" not in text
    assert "alert(1)" not in text
    assert "color:red" not in text
    assert not truncated


def test_extract_text_falls_back_to_body_and_truncates() -> None:
    body = "<p>" + ("Barış Manço ve Cem Karaca öncülerdendir. " * 30) + "</p>"
    html = f"<html><body><div>{body}</div></body></html>"
    title, text, truncated = extract_text(html, max_chars=500)
    assert title == ""
    assert truncated is True
    assert len(text) <= 500
    assert "Barış Manço" in text


@pytest.mark.parametrize(
    ("url", "expected_skip"),
    [
        ("https://www.youtube.com/watch?v=1dNo6sMwFvE", True),
        ("https://youtu.be/1dNo6sMwFvE", True),
        ("https://prezi.com/p/x_lytnld9vlf/anadolu-rock-tarihi/", True),
        ("https://www.tiktok.com/@user/video/1", True),
        ("https://example.org/rapor.pdf", True),
        ("https://example.org/video.mp4", True),
        ("https://tr.wikipedia.org/wiki/Anadolu_rock", False),
        ("https://blog.do-re.com.tr/anadolu-rock/", False),
    ],
)
def test_is_unreadable_url_filters_media_and_binaries(url: str, expected_skip: bool) -> None:
    reason = is_unreadable_url(url)
    assert (reason is not None) is expected_skip


@pytest.mark.parametrize(
    "url",
    [
        "file:///etc/passwd",
        "ftp://example.org/file.txt",
        "https://user:pass@example.org/",
        "http://localhost/admin",
        "http://sub.localhost/admin",
        "http://127.0.0.1:8080/",
        "http://10.0.0.1/",
        "http://192.168.1.1/",
        "http://169.254.169.254/latest/meta-data/",
        "http://[::1]/",
        "http://[::ffff:127.0.0.1]/",
        "http://100.64.0.1/",
    ],
)
async def test_fetch_page_blocks_ssrf_targets_without_network(url: str) -> None:
    with pytest.raises(FetchError):
        await fetch_page(url, resolve=lambda _host: ["93.184.216.34"])


async def test_fetch_page_blocks_dns_resolving_to_private_ip() -> None:
    with pytest.raises(FetchError, match="yerel veya özel"):
        await fetch_page("https://public-looking.example/page", resolve=lambda _host: ["10.1.2.3"])


class _Handler(BaseHTTPRequestHandler):
    routes: dict[str, tuple[int, dict[str, str], bytes]] = {}

    def do_GET(self) -> None:
        entry = self.routes.get(self.path)
        if entry is None:
            self.send_response(404)
            self.end_headers()
            return
        status, headers, payload = entry
        self.send_response(status)
        for key, value in headers.items():
            self.send_header(key, value)
        self.end_headers()
        self.wfile.write(payload)

    def log_message(self, format: str, *args: object) -> None:
        return


def _start_server(
    routes: dict[str, tuple[int, dict[str, str], bytes]],
) -> tuple[ThreadingHTTPServer, str]:
    class BoundHandler(_Handler):
        pass

    BoundHandler.routes = routes
    server = ThreadingHTTPServer(("127.0.0.1", 0), BoundHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    host, port = server.server_address
    return server, f"http://{host}:{port}"


async def test_fetch_page_reads_html_follows_redirect_and_enforces_limits() -> None:
    huge_body = ("<p>" + ("A" * 1000) + "</p>") * ((MAX_RESPONSE_BYTES // 1000) + 50)
    routes = {
        "/start": (302, {"Location": "/article"}, b""),
        "/article": (
            200,
            {"Content-Type": "text/html; charset=utf-8"},
            (
                "<html><head><title>Örnek</title></head>"
                "<body><p>Merhaba Anadolu Rock</p></body></html>"
            ).encode(),
        ),
        "/bad-redirect": (302, {"Location": "file:///C:/Windows/win.ini"}, b""),
        "/pdf": (200, {"Content-Type": "application/pdf"}, b"%PDF-1.4"),
        "/huge": (200, {"Content-Type": "text/html; charset=utf-8"}, huge_body.encode("utf-8")),
    }
    server, base = _start_server(routes)
    try:
        page = await fetch_page(f"{base}/start", allow_local=True)
        assert page["url"] == f"{base}/article"
        assert page["title"] == "Örnek"
        assert "Merhaba Anadolu Rock" in page["text"]

        with pytest.raises(FetchError, match="http ve https"):
            await fetch_page(f"{base}/bad-redirect", allow_local=True)

        with pytest.raises(FetchError, match="düz metin veya HTML değil"):
            await fetch_page(f"{base}/pdf", allow_local=True)

        huge = await fetch_page(f"{base}/huge", max_chars=700, allow_local=True)
        assert huge["truncated"] is True
        assert len(huge["text"]) <= 700
    finally:
        server.shutdown()
        server.server_close()


async def test_web_fetch_tool_requires_site_approval_and_wraps_errors(tmp_path: Path) -> None:
    settings = Settings(
        workspace=tmp_path,
        state_dir=tmp_path / "state",
        audit_path=tmp_path / "audit.jsonl",
        persist_memory=False,
    )
    audit = AuditLog(settings.audit_path)
    registry = ToolRegistry()
    registry.register(WebFetch)
    gate = SafetyGate(registry)

    async def fake_fetch(url: str) -> dict[str, Any]:
        if "broken" in url:
            raise FetchError("Host çözülemedi.")
        return {"url": url, "title": "Başlık", "text": "İçerik", "truncated": False}

    context = ToolContext(tmp_path, settings, audit, services={"web_fetch": fake_fetch})
    asked: list[tuple[str, dict[str, Any], str]] = []

    def approve_once(name: str, arguments: dict[str, Any]) -> bool:
        asked.append((name, arguments, gate.pending_notice))
        return True

    state = TurnState()
    ok = await gate.dispatch(
        ToolCall(id="f1", name="web_fetch", arguments={"url": "https://example.org/a"}),
        context,
        state,
        approve_once,
    )
    assert ok.success and ok.external and ok.content_kind == "web"
    assert state.tainted is True
    assert ok.data["text"] == "İçerik"
    assert asked and asked[0][0] == "web_fetch"
    assert asked[0][2].startswith(SITE_NOTICE)

    err = await gate.dispatch(
        ToolCall(id="f2", name="web_fetch", arguments={"url": "https://example.org/broken"}),
        context,
        state,
        lambda *_: True,
    )
    assert not err.success and err.status == "error"
    assert "Host çözülemedi." in err.message
