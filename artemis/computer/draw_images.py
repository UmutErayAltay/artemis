"""İsteğe bağlı yol: internetten resim bulup çizgiye çevirir (ADR 0102, varsayılan kapalı).

Yalnız çizilecek konu dışarı gider. Kaynaklar anahtarsızdır: ad Türkçe Vikipedi'nin İngilizce
bağlantısından, resimler Wikimedia Commons'tan gelir.
"""

from __future__ import annotations

import asyncio
import math
import re
from dataclasses import dataclass
from typing import Any

import httpx
import numpy as np
from numpy.typing import NDArray

from artemis.computer.draw_emoji import Stroke

Gray = NDArray[np.uint8]
Mask = NDArray[np.bool_]
# Wikimedia iletişim bilgisi olmayan istemciyi 403 ile reddeder (User-Agent Policy).
_AGENT = {"User-Agent": "Artemis/0.2 (https://github.com/UmutErayAltay/artemis)"}
_COMMONS = "https://commons.wikimedia.org/w/api.php"
_THUMBS = ("https://thumb.wikimedia.org/", "https://upload.wikimedia.org/")
_MAX_BYTES = 3_000_000
_MAX_IMAGES = 8
_MAX_STROKES = 120
_WORST = 150.0  # bundan karışık ya da konudan uzak resim çizilmez (10 konulu deneme)
_SIDE = 600  # izleme boyutu; çizim sonra tuvale ölçeklenir
_PLAIN = frozenset({"psf", "icon", "pinhead", "drawing", "line", "art", "clipart", "svg", "the"})
_BUSY_WAITS = (0.0, 1.0, 2.0, 4.0)  # arama yoğunken 200 ile hata döner


class ImageSiteError(RuntimeError):
    """Resim sitesi kullanılamadı; metni kullanıcıya gösterilir."""


_REFUSED = "Resim sitesi isteği reddetti; resim alınamadı."
_UNREACHABLE = "Resim sitesine ulaşılamadı; biraz sonra yeniden dene."


@dataclass(frozen=True)
class Sketch:
    strokes: list[Stroke]
    title: str
    cost: float  # küçük = sade çizim


async def _api(client: httpx.AsyncClient, url: str, **params: str | int) -> dict[str, Any]:
    query = {"action": "query", "format": "json", "formatversion": 2, **params}
    for wait in _BUSY_WAITS:
        await asyncio.sleep(wait)
        try:
            response = await client.get(url, params=query)
            if response.status_code == 403:
                raise ImageSiteError(_REFUSED)
            payload = response.json() if response.status_code == 200 else {}
        except (httpx.HTTPError, ValueError):
            continue
        if isinstance(payload, dict) and isinstance(payload.get("query"), dict):
            return dict(payload["query"])
        if isinstance(payload, dict) and payload and "error" not in payload:
            return {}  # sonuç yok; yoğunluk değil
    raise ImageSiteError(_UNREACHABLE)


async def english_name(client: httpx.AsyncClient, subject: str) -> str:
    """"zürafa" -> "Giraffe" (model "rhea" demişti); sayfa yoksa konunun kendisi."""
    title = ("İ" if subject[0] == "i" else subject[0].upper()) + subject[1:]
    found = await _api(client, "https://tr.wikipedia.org/w/api.php", titles=title, redirects=1,
                       prop="langlinks", lllang="en")
    for page in found.get("pages") or []:
        for link in page.get("langlinks") or []:
            # "Knight (chess)": ayraç içi aramayı daraltır.
            return re.sub(r"[()]", "", str(link.get("title", ""))) or subject
    return subject


async def find_sketches(subject: str, *, client: httpx.AsyncClient | None = None) -> list[Sketch]:
    """Konunun çizgiye çevrilebilen resimleri, sade olan önce."""
    if client is None:
        async with httpx.AsyncClient(
            timeout=10, headers=_AGENT, follow_redirects=False
        ) as own:
            return await find_sketches(subject, client=own)
    name = await english_name(client, subject)
    images: dict[str, str] = {}
    busy = 0
    # "(PSF)": Pearson Scott Foresman'ın bağışladığı sözlük çizimleri; temiz çizgi resmidir.
    for search in (f"{name} intitle:PSF", f"{name} filetype:drawing", f"{name} line art"):
        try:  # arama sık sık "yoğun" der; biri yanıt verirse yeter
            found = await _api(
                client, _COMMONS, generator="search", gsrnamespace=6, gsrlimit=12,
                gsrsearch=search, prop="imageinfo", iiprop="url", iiurlwidth=500,
            )
        except ImageSiteError as error:
            if str(error) == _REFUSED:
                raise
            busy += 1
            continue
        for page in sorted(found.get("pages") or [], key=lambda p: p.get("index", 0)):
            url = str(((page.get("imageinfo") or [{}])[0]).get("thumburl", ""))
            title = str(page.get("title", "")).removeprefix("File:")
            if url.startswith(_THUMBS) and not title.lower().endswith((".pdf", ".djvu")):
                images.setdefault(url, title)
        if len(images) >= 10:
            break
    # Arama açıklamaya da bakar; yanlış resim çizmektense adında konu geçmeyen elenir.
    words = [w for w in name.lower().split() if len(w) > 2]
    named = {u: t for u, t in images.items() if any(w in t.lower() for w in words)}
    if busy and not named:
        raise ImageSiteError(_UNREACHABLE)
    limit = asyncio.Semaphore(3)

    async def sketch(url: str, title: str) -> tuple[bool, Sketch | None]:
        async with limit:
            data = await _download(client, url)
        return data is not None, await asyncio.to_thread(trace, data, title) if data else None

    done = await asyncio.gather(*(sketch(u, t) for u, t in named.items()))
    if done and not any(arrived for arrived, _ in done):
        raise ImageSiteError(_UNREACHABLE)
    ranked = sorted(
        ((s.cost + _off_topic(s.title, words), s) for _, s in done if s is not None),
        key=lambda pair: pair[0],
    )
    return [s for cost, s in ranked if cost <= _WORST][:_MAX_IMAGES]


def _off_topic(title: str, words: list[str]) -> int:
    """Addaki fazla sözcükler resmin asıl konusunun başka olduğunu gösterir ("... cycle")."""
    # ponytail: yalnız ada bakar; yetmezse adayları görsel modele puanlat (denemede 20/25).
    found = re.findall(r"[^\W\d_]{3,}", title.rsplit(".", 1)[0].lower())
    extra = sum(w not in words and w not in _PLAIN for w in found)
    return 25 * extra + 40 * sum(w not in found for w in words) - 60 * ("psf" in found)


async def _download(client: httpx.AsyncClient, url: str) -> bytes | None:
    """Resim; alınamadıysa None, çok büyükse boş."""
    body = bytearray()
    try:
        async with client.stream("GET", url) as response:
            if response.status_code != 200:
                return None
            async for chunk in response.aiter_bytes():
                body.extend(chunk)
                if len(body) > _MAX_BYTES:
                    return b""
    except httpx.HTTPError:
        return None
    return bytes(body)


def trace(data: bytes, title: str = "") -> Sketch | None:
    """PNG/JPEG baytlarından çizgiler; okunamıyorsa ya da çok karışıksa None."""
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QImage, QPainter

    # Any: PySide6 tür dosyası `bytes` diyor, çalışan sürüm `str` istiyor.
    kind: Any = (
        "PNG" if data.startswith(b"\x89PNG") else "JPEG" if data[:2] == b"\xff\xd8" else ""
    )
    image = QImage.fromData(data, kind) if kind else QImage()
    if image.isNull() or min(image.width(), image.height()) < 32:
        return None
    image = image.scaled(_SIDE, _SIDE, Qt.AspectRatioMode.KeepAspectRatio,
                         Qt.TransformationMode.SmoothTransformation)
    page = QImage(image.width() + 8, image.height() + 8, QImage.Format.Format_RGB32)
    page.fill(Qt.GlobalColor.white)  # saydam zemin beyazdır; kenara değen çizgi açık kalmasın
    painter = QPainter(page)
    painter.drawImage(4, 4, image)
    painter.end()
    flat = page.convertToFormat(QImage.Format.Format_Grayscale8)
    rows = np.frombuffer(flat.constBits(), dtype=np.uint8).reshape(flat.height(), -1)
    return trace_gray(rows[:, : flat.width()].copy(), title)


def trace_gray(gray: Gray, title: str = "") -> Sketch | None:
    level = _otsu(gray)
    mask = gray <= level
    if mask.mean() > 0.5:
        mask = ~mask
    if not mask.any():
        return None
    middle = float(np.mean((gray > level - 45) & (gray < level + 45)))
    core = mask
    for _ in range(6):
        core = _eroded(core)
    if middle > 0.22:  # tonlu resim (fotoğraf): kenarlar
        lines, penalty = _edges(gray), 120.0
    elif core.sum() > 0.25 * mask.sum():  # içi dolu şekil: dış hat
        lines, penalty = mask & ~_eroded(mask), 40.0
    else:  # çizgi resmi: orta hat
        lines, penalty = mask, 0.0
    found = sorted((_simplified(p) for p in _walked(_thinned(lines))), key=_length, reverse=True)
    found = [p for p in found if _length(p) > 12 and not _is_frame(p, gray.shape)]
    total = sum(map(_length, found))
    strokes = found[:_MAX_STROKES]
    if not strokes:
        return None
    lost = 1 - sum(map(_length, strokes)) / total
    return Sketch(strokes, title, penalty + len(strokes) + 200 * lost)


def _is_frame(path: Stroke, shape: tuple[int, ...]) -> bool:
    """Resmin kenarını dolanan dört köşe: çizim değil, resmin çerçevesi."""
    xs, ys = [x for x, _ in path], [y for _, y in path]
    return (
        len(path) <= 8 and max(xs) - min(xs) > 0.9 * shape[1] and max(ys) - min(ys) > 0.9 * shape[0]
    )


def _otsu(gray: Gray) -> int:
    counts = np.bincount(gray.ravel(), minlength=256).astype(float)
    weight, mean = np.cumsum(counts), np.cumsum(counts * np.arange(256))
    with np.errstate(divide="ignore", invalid="ignore"):
        spread = (mean[-1] * weight / weight[-1] - mean) ** 2 / (weight * (weight[-1] - weight))
    return int(np.nanargmax(np.where(np.isfinite(spread), spread, -1)))


def _shifted(mask: Mask, dx: int, dy: int) -> Mask:
    out = np.zeros_like(mask)
    h, w = mask.shape
    out[max(0, -dy) : h - max(0, dy), max(0, -dx) : w - max(0, dx)] = mask[
        max(0, dy) : h - max(0, -dy), max(0, dx) : w - max(0, -dx)
    ]
    return out


def _eroded(mask: Mask) -> Mask:
    result: Mask = (
        mask & _shifted(mask, 1, 0) & _shifted(mask, -1, 0) & _shifted(mask, 0, 1)
        & _shifted(mask, 0, -1)
    )
    return result


def _edges(gray: Gray) -> Mask:
    g = gray.astype(float)
    for _ in range(3):  # gren ve doku kenar sayılmasın
        g[1:-1, 1:-1] = (g[1:-1, 1:-1] * 2 + g[:-2, 1:-1] + g[2:, 1:-1] + g[1:-1, :-2]
                         + g[1:-1, 2:]) / 6
    slope = np.hypot(*np.gradient(g))
    result: Mask = slope > max(8.0, float(np.quantile(slope, 0.93)))
    return result


def _thinned(mask: Mask) -> Mask:
    """Zhang-Suen inceltme."""
    mask = mask.copy()
    mask[[0, -1]] = False
    mask[:, [0, -1]] = False
    around = ((0, -1), (1, -1), (1, 0), (1, 1), (0, 1), (-1, 1), (-1, 0), (-1, -1))
    while True:
        changed = False
        for first in (True, False):
            n = [_shifted(mask, dx, dy) for dx, dy in around]
            count = np.sum(n, axis=0)
            turns = np.sum([~n[i] & n[(i + 1) % 8] for i in range(8)], axis=0)
            a, b = ((0, 2, 4), (2, 4, 6)) if first else ((0, 2, 6), (0, 4, 6))
            drop = (mask & (count >= 2) & (count <= 6) & (turns == 1)
                    & ~(n[a[0]] & n[a[1]] & n[a[2]]) & ~(n[b[0]] & n[b[1]] & n[b[2]]))
            if drop.any():
                mask &= ~drop
                changed = True
        if not changed:
            return mask


_STEPS = ((1, 0), (0, 1), (-1, 0), (0, -1), (1, 1), (-1, 1), (-1, -1), (1, -1))


def _walked(thin: Mask) -> list[Stroke]:
    """Tek piksellik hatları çizgilere böler; kavşakta en düz giden kol izlenir."""
    ys, xs = np.nonzero(thin)
    left = set(zip(xs.tolist(), ys.tolist(), strict=True))

    def arms(p: tuple[int, int]) -> int:
        return sum((p[0] + dx, p[1] + dy) in left for dx, dy in _STEPS)

    def walk(p: tuple[int, int]) -> list[tuple[int, int]]:
        path, way = [p], (0.0, 0.0)
        while True:
            options = [(dx, dy) for dx, dy in _STEPS if (p[0] + dx, p[1] + dy) in left]
            if not options:
                return path
            dx, dy = max(
                options, key=lambda d: d[0] * way[0] + d[1] * way[1] - (0.1 if d[0] and d[1] else 0)
            )
            p = (p[0] + dx, p[1] + dy)
            left.discard(p)
            path.append(p)
            back = path[max(0, len(path) - 6)]
            size = math.dist(p, back) or 1
            way = ((p[0] - back[0]) / size, (p[1] - back[1]) / size)

    out: list[Stroke] = []
    for start in sorted(left, key=arms):  # uçlardan başlanır; kalan halkalar sona kalır
        if start not in left:
            continue
        left.discard(start)
        ahead, behind = walk(start), walk(start)
        path = behind[:0:-1] + ahead
        if len(path) > 8 and max(abs(path[0][0] - path[-1][0]), abs(path[0][1] - path[-1][1])) < 3:
            path.append(path[0])
        out.append([(float(x), float(y)) for x, y in path])
    return out


def _length(path: Stroke) -> float:
    return sum(math.dist(a, b) for a, b in zip(path, path[1:], strict=False))


def _simplified(path: Stroke, limit: float = 1.0) -> Stroke:
    """Douglas-Peucker: hattan `limit` pikselden az sapan noktalar atılır."""
    points = np.array(path)
    keep = np.zeros(len(points), dtype=bool)
    keep[[0, -1]] = True
    stack = [(0, len(points) - 1)]
    while stack:
        a, b = stack.pop()
        if b - a < 2:
            continue
        line, rest = points[b] - points[a], points[a + 1 : b] - points[a]
        size = float(np.hypot(*line))
        far = (np.abs(line[0] * rest[:, 1] - line[1] * rest[:, 0]) / size if size
               else np.hypot(rest[:, 0], rest[:, 1]))
        i = int(np.argmax(far))
        if far[i] > limit:
            keep[a + 1 + i] = True
            stack += [(a, a + 1 + i), (a + 1 + i, b)]
    return [(float(x), float(y)) for x, y in points[keep]]
