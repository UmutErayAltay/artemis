"""Genel HTTP/HTTPS sayfalarından güvenli ve sınırlı düz metin okuma (ADR 0063)."""

from __future__ import annotations

import zlib
from html.parser import HTMLParser
from typing import Any
from urllib.parse import urljoin, urlsplit

import httpx

from artemis.i18n import t
from artemis.mcp_servers.browser import Resolver, check_url, make_resolver

DEFAULT_MAX_CHARS = 2200
MIN_MAX_CHARS = 500
MAX_MAX_CHARS = 3400
MAX_RESPONSE_BYTES = 512_000
MAX_REDIRECTS = 5
FETCH_TIMEOUT_SECONDS = 10.0
_RAW_CHUNK_SIZE = 16_384

_ALLOWED_CONTENT_TYPES = frozenset({"text/html", "application/xhtml+xml", "text/plain"})
_SKIP_HOSTS = frozenset(
    {"youtube.com", "youtu.be", "vimeo.com", "tiktok.com", "instagram.com", "prezi.com"}
)
_BINARY_EXTENSIONS = frozenset(
    {
        ".pdf",
        ".zip",
        ".tar",
        ".gz",
        ".rar",
        ".7z",
        ".mp4",
        ".mp3",
        ".wav",
        ".avi",
        ".mov",
        ".mkv",
        ".png",
        ".jpg",
        ".jpeg",
        ".gif",
        ".webp",
        ".svg",
        ".ico",
        ".exe",
        ".msi",
        ".dmg",
        ".apk",
    }
)
_SKIP_TAGS = frozenset(
    {
        "script",
        "style",
        "noscript",
        "svg",
        "nav",
        "header",
        "footer",
        "aside",
        "form",
        "iframe",
        "template",
    }
)
_BLOCK_TAGS = frozenset(
    {
        "p",
        "h1",
        "h2",
        "h3",
        "h4",
        "h5",
        "h6",
        "li",
        "tr",
        "blockquote",
        "section",
        "article",
        "div",
        "br",
        "dd",
        "dt",
    }
)


class FetchError(Exception):
    """Kullanıcıya güvenle gösterilebilecek beklenen sayfa okuma hatası."""


def is_unreadable_url(url: str) -> str | None:
    """Video, sunum ve ikili dosya adreslerini ağ isteği açmadan eler."""
    try:
        parts = urlsplit(url)
    except ValueError:
        return "Adres ayrıştırılamadı."
    host = (parts.hostname or "").rstrip(".").lower()
    if any(host == domain or host.endswith(f".{domain}") for domain in _SKIP_HOSTS):
        return "Bu adres metin içeriği okunabilen bir web sayfası değil."
    path = parts.path.lower()
    if any(path.endswith(ext) for ext in _BINARY_EXTENSIONS):
        return "Bu adres metin içeriği okunabilen bir web sayfası değil."
    return None


class PageTextParser(HTMLParser):
    """HTML'den gezinme/betik alanlarını atlayıp başlık ve ana gövde metnini çıkarır."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._skip_stack: list[str] = []
        self._in_title = False
        self._title_parts: list[str] = []
        self._main_depth = 0
        self._body_chunks: list[str] = []
        self._main_chunks: list[str] = []

    def _append_chunk(self, text: str) -> None:
        self._body_chunks.append(text)
        if self._main_depth > 0:
            self._main_chunks.append(text)

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        name = tag.lower()
        if name in _SKIP_TAGS:
            self._skip_stack.append(name)
            return
        if self._skip_stack:
            return
        if name == "title":
            self._in_title = True
            return
        if name in {"main", "article"}:
            self._main_depth += 1
        if name in _BLOCK_TAGS:
            self._append_chunk("\n")

    def handle_endtag(self, tag: str) -> None:
        name = tag.lower()
        if name in _SKIP_TAGS:
            for index in range(len(self._skip_stack) - 1, -1, -1):
                if self._skip_stack[index] == name:
                    del self._skip_stack[index:]
                    break
            return
        if self._skip_stack:
            return
        if name == "title":
            self._in_title = False
            return
        if name in {"main", "article"}:
            self._main_depth = max(0, self._main_depth - 1)
        if name in _BLOCK_TAGS:
            self._append_chunk("\n")

    def handle_data(self, data: str) -> None:
        if self._skip_stack:
            return
        if self._in_title:
            self._title_parts.append(data)
            return
        self._append_chunk(data)


def _normalize_text(chunks: list[str]) -> str:
    raw = "".join(chunks)
    lines = [" ".join(line.split()) for line in raw.splitlines()]
    return "\n".join(line for line in lines if line)


def extract_text(html_body: str, max_chars: int = DEFAULT_MAX_CHARS) -> tuple[str, str, bool]:
    """HTML gövdesinden `(başlık, düz metin, kırpıldı mı)` döndürür."""
    limit = max(MIN_MAX_CHARS, min(max_chars, MAX_MAX_CHARS))
    parser = PageTextParser()
    parser.feed(html_body)
    parser.close()
    main_text = _normalize_text(parser._main_chunks)
    full_text = _normalize_text(parser._body_chunks)
    chosen = main_text if len(main_text) >= 400 else full_text
    title = " ".join("".join(parser._title_parts).split())[:200]
    truncated = len(chosen) > limit
    text = chosen[:limit].rstrip() if truncated else chosen
    return title, text, truncated


def _has_control_chars(value: str) -> bool:
    return any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in value)


async def _read_response_body(
    response: httpx.Response, limit: int = MAX_RESPONSE_BYTES
) -> bytes:
    """Yanıt gövdesini ham ve sıkıştırması açılmış bayt sınırıyla okur."""
    header = (response.headers.get("content-encoding") or "").strip().lower()
    encodings = [part.strip() for part in header.split(",") if part.strip()]
    if encodings and (
        len(encodings) != 1 or encodings[0] not in {"identity", "gzip", "x-gzip", "deflate"}
    ):
        raise FetchError(t("Sayfa sıkıştırma biçimi desteklenmiyor."))

    body = bytearray()
    if not encodings or encodings == ["identity"]:
        async for chunk in response.aiter_raw(chunk_size=_RAW_CHUNK_SIZE):
            remaining = limit - len(body)
            if remaining <= 0:
                break
            body.extend(chunk[:remaining])
            if len(body) >= limit:
                break
        return bytes(body)

    encoding = encodings[0]
    wbits = 16 + zlib.MAX_WBITS if encoding in {"gzip", "x-gzip"} else zlib.MAX_WBITS
    decompressor = zlib.decompressobj(wbits)
    tried_raw_deflate = False
    raw_read = 0
    capped = False
    async for raw_chunk in response.aiter_raw(chunk_size=_RAW_CHUNK_SIZE):
        raw_read += len(raw_chunk)
        remaining = limit - len(body)
        if remaining <= 0:
            capped = True
            break
        try:
            piece = decompressor.decompress(raw_chunk, remaining + 1)
        except zlib.error as error:
            if encoding == "deflate" and not tried_raw_deflate and not body:
                tried_raw_deflate = True
                decompressor = zlib.decompressobj(-zlib.MAX_WBITS)
                try:
                    piece = decompressor.decompress(raw_chunk, remaining + 1)
                except zlib.error as raw_error:
                    raise FetchError(t("Sayfa gövdesi çözülemedi.")) from raw_error
            else:
                raise FetchError(t("Sayfa gövdesi çözülemedi.")) from error
        body.extend(piece[:remaining])
        if (
            len(piece) > remaining
            or len(body) >= limit
            or decompressor.unconsumed_tail
            or raw_read >= limit
        ):
            capped = True
            break

    if not capped and len(body) < limit:
        try:
            tail = decompressor.flush()
        except zlib.error as error:
            raise FetchError(t("Sayfa gövdesi çözülemedi.")) from error
        body.extend(tail[: limit - len(body)])
    return bytes(body)


async def fetch_page(
    url: str,
    *,
    max_chars: int = DEFAULT_MAX_CHARS,
    resolve: Resolver | None = None,
    allow_local: bool = False,
    timeout: float = FETCH_TIMEOUT_SECONDS,
    transport: httpx.AsyncBaseTransport | None = None,
) -> dict[str, Any]:
    """Genel bir web sayfasını SSRF denetiminden geçirerek düz metin olarak okur."""
    resolver = resolve if resolve is not None else make_resolver()
    current = url.strip(" ")
    limit = max(MIN_MAX_CHARS, min(max_chars, MAX_MAX_CHARS))
    headers = {
        "User-Agent": "Artemis/0.2 personal-assistant",
        "Accept": "text/html, text/plain;q=0.9, */*;q=0.1",
        "Accept-Language": "tr,en;q=0.8",
        "Accept-Encoding": "identity",
    }

    async with httpx.AsyncClient(
        timeout=timeout, follow_redirects=False, transport=transport
    ) as client:
        for _ in range(MAX_REDIRECTS + 1):
            reason = check_url(current, resolver, allow_local=allow_local)
            if reason is not None:
                raise FetchError(t(reason))
            unreadable = is_unreadable_url(current)
            if unreadable is not None:
                raise FetchError(unreadable)

            try:
                async with client.stream("GET", current, headers=headers) as response:
                    if response.status_code in {301, 302, 303, 307, 308}:
                        location = response.headers.get("location")
                        if location:
                            if _has_control_chars(location):
                                raise FetchError(t("Adres ayrıştırılamadı."))
                            try:
                                current = urljoin(current, location)
                            except ValueError as error:
                                raise FetchError(t("Adres ayrıştırılamadı.")) from error
                            continue
                    response.raise_for_status()

                    content_type = (
                        (response.headers.get("content-type") or "")
                        .split(";", 1)[0]
                        .strip()
                        .lower()
                    )
                    if content_type and content_type not in _ALLOWED_CONTENT_TYPES:
                        raise FetchError("Sayfa düz metin veya HTML değil.")

                    raw_body = await _read_response_body(response, MAX_RESPONSE_BYTES)
                    decoded = raw_body.decode(response.encoding or "utf-8", errors="replace")
                    if content_type == "text/plain":
                        chosen = _normalize_text([decoded])
                        truncated = len(chosen) > limit
                        title = ""
                        text = chosen[:limit].rstrip() if truncated else chosen
                    else:
                        title, text, truncated = extract_text(decoded, max_chars=limit)

                    if not text.strip():
                        raise FetchError("Sayfadan okunabilir metin çıkarılamadı.")

                    return {
                        "url": current,
                        "title": title,
                        "text": text,
                        "truncated": truncated,
                    }
            except httpx.InvalidURL as error:
                raise FetchError(t("Adres ayrıştırılamadı.")) from error
            except httpx.RemoteProtocolError as error:
                # httpx `follow_redirects=False` iken bile Location'ı URL() ile ayrıştırıp
                # InvalidURL hatasını RemoteProtocolError içine sarar.
                if isinstance(error.__cause__ or error.__context__, httpx.InvalidURL):
                    raise FetchError(t("Adres ayrıştırılamadı.")) from error
                raise

    raise FetchError("Çok fazla yönlendirme.")
