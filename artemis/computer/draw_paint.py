"""Kalem çizgilerini Paint'in boş yerine fareyle çizer ve ekranda doğrular (ADR 0102)."""

from __future__ import annotations

import math
import time
from collections.abc import Callable, Sequence
from itertools import pairwise
from typing import Any, NamedTuple, Protocol

import numpy as np
from numpy.typing import NDArray

from artemis.computer.draw_emoji import Stroke

PAINT = "mspaint.exe"
_CELL = 8  # boş yer bu boyda karelerle aranır
_MIN_SIDE = 160
_MARGIN = 0.05
_MAX_STEP = 24  # iki fare noktası arası en çok bu kadar piksel
_WHITE = 255  # tuval tam beyazdır; Windows 11 şeridi ve zemini değildir
_INK = 200


class Backend(Protocol):
    def foreground_window(self) -> tuple[int, tuple[int, int, int, int]]: ...
    def foreground_process(self) -> tuple[str, int]: ...
    def window_at(self, x: int, y: int) -> int: ...
    def capture(self, left: int, top: int, width: int, height: int) -> tuple[bytes, int, int]: ...
    def drag(
        self, points: Sequence[tuple[int, int]], should_continue: Callable[[], bool] | None = None
    ) -> bool: ...


class Rect(NamedTuple):
    left: int
    top: int
    width: int
    height: int


class PaintError(Exception):
    """Kullanıcıya söylenecek neden (Türkçe, çeviri anahtarı)."""


def _gray(backend: Backend, rect: Rect) -> NDArray[np.uint8]:
    """En koyu kanal: renkli kalem de mürekkep sayılır."""
    raw, width, height = backend.capture(*rect)
    pixels = np.frombuffer(raw, dtype=np.uint8).reshape(height, width, 4)
    result: NDArray[np.uint8] = pixels[..., :3].min(axis=2)
    return result


def blank_area(gray: NDArray[np.uint8]) -> Rect | None:
    """Bütünüyle beyaz en büyük dikdörtgen; dolu tuvalde var olan çizimin üstüne çizilmez."""
    rows, columns = gray.shape[0] // _CELL, gray.shape[1] // _CELL
    if not rows or not columns:
        return None
    cells = gray[: rows * _CELL, : columns * _CELL].reshape(rows, _CELL, columns, _CELL)
    white = cells.min(axis=(1, 3)) >= _WHITE
    best, found = 0, None
    heights = [0] * columns
    for row in range(rows):
        heights = [h + 1 if w else 0 for h, w in zip(heights, white[row], strict=True)]
        stack: list[tuple[int, int]] = []  # (başlangıç sütunu, yükseklik)
        for column, height in enumerate([*heights, 0]):
            start = column
            while stack and stack[-1][1] >= height:
                start, tall = stack.pop()
                if tall * (column - start) > best:
                    best = tall * (column - start)
                    found = Rect(start * _CELL, (row - tall + 1) * _CELL,
                                 (column - start) * _CELL, tall * _CELL)
            stack.append((start, height))
    if found is None or min(found.width, found.height) < _MIN_SIDE:
        return None
    return found


def placed(strokes: Sequence[Stroke], area: Rect) -> list[list[tuple[int, int]]]:
    """Çizgileri oranı bozmadan alana sığdırır; yanına ikinci çizim sığsın diye sola yaslar."""
    xs = [x for s in strokes for x, _ in s]
    ys = [y for s in strokes for _, y in s]
    width = area.width if area.width < 700 else max(700, round(area.width * 0.6))
    gap = round(min(width, area.height) * _MARGIN) + 4
    scale = min(
        (width - 2 * gap) / max(max(xs) - min(xs), 1e-6),
        (area.height - 2 * gap) / max(max(ys) - min(ys), 1e-6),
    )
    top = area.top + (area.height - scale * (max(ys) - min(ys))) / 2
    result = []
    for stroke in strokes:
        points: list[tuple[int, int]] = []
        for x, y in stroke:
            spot = (round(area.left + gap + scale * (x - min(xs))),
                    round(top + scale * (y - min(ys))))
            if not points or spot != points[-1]:
                points.append(spot)
        if len(points) == 1:  # nokta kadar kalan çizgi de iz bıraksın
            points.append((points[0][0] + 1, points[0][1]))
        result.append(points)
    return result


def _dense(points: Sequence[tuple[int, int]]) -> list[tuple[int, int]]:
    out = [points[0]]
    for a, b in pairwise(points):
        count = max(1, math.ceil(math.dist(a, b) / _MAX_STEP))
        out += [
            (round(a[0] + (b[0] - a[0]) * i / count), round(a[1] + (b[1] - a[1]) * i / count))
            for i in range(1, count + 1)
        ]
    return out


def inked(
    gray: NDArray[np.uint8], area: Rect, strokes: Sequence[Sequence[tuple[int, int]]]
) -> float:
    """Çizilmesi gereken noktaların ne kadarında gerçekten iz var (0-1)."""
    hits = total = 0
    for x, y in (point for stroke in strokes for point in _dense(stroke)):
        column, row = x - area.left, y - area.top
        spot = gray[max(0, row - 3) : row + 4, max(0, column - 3) : column + 4]
        total += 1
        hits += bool(spot.size and spot.min() < _INK)
    return hits / total if total else 0.0


def _paint_window(backend: Backend) -> tuple[int, Rect] | None:
    if not backend.foreground_process()[0].lower().endswith(PAINT):
        return None
    handle, (left, top, right, bottom) = backend.foreground_window()
    return handle, Rect(left, top, right - left, bottom - top)


def find_canvas(
    backend: Backend, alive: Callable[[], bool], *, wait: float = 8.0,
    sleep: Callable[[float], Any] = time.sleep,
) -> tuple[int, Rect]:
    """Öndeki Paint penceresindeki boş alan. Açılış canlandırması bitene dek (iki aynı okuma)."""
    last: Rect | None = None
    window = None
    for _ in range(max(1, round(wait / 0.4))):
        if not alive():
            raise PaintError("Çizim durduruldu.")
        window = _paint_window(backend)
        if window is not None:
            handle, frame = window
            blank = blank_area(_gray(backend, frame))
            if blank is not None:
                area = Rect(frame.left + blank.left, frame.top + blank.top, *blank[2:])
                if area == last:
                    return handle, area
                last = area
        sleep(0.4)
    if window is None:
        raise PaintError("Paint penceresi öne gelmedi.")
    raise PaintError("Paint'te boş yer kalmadı; yeni bir sayfa açıp yeniden söyle.")


def draw(
    backend: Backend, strokes: Sequence[Stroke], alive: Callable[[], bool],
    *, sleep: Callable[[float], Any] = time.sleep,
) -> float:
    """Çizer ve iz oranını döndürür; pencere değişirse ya da kalem iz bırakmıyorsa PaintError."""
    handle, area = find_canvas(backend, alive, sleep=sleep)
    lines = placed(strokes, area)

    def ready() -> bool:
        try:
            return alive() and backend.foreground_window()[0] == handle
        except OSError:  # o an önde pencere yok
            return False

    for index, line in enumerate(lines):
        # Artemis'in kendi balonu ya da bir bildirim tuvalin üstüne gelmiş olabilir.
        if not all(backend.window_at(*line[i]) == handle for i in (0, len(line) // 2, -1)):
            raise PaintError("Paint'in üstünde başka bir pencere var; çizim yarıda kaldı.")
        if not backend.drag(_dense(line), ready):
            raise PaintError(
                "Paint arka plana geçti; çizim yarıda kaldı." if alive() else "Çizim durduruldu."
            )
        if index == 0:
            sleep(0.15)
            first = _gray(backend, area)
            # Boya kovası seçiliyse tuval kararır ve her nokta "iz" görünür.
            if inked(first, area, lines[:1]) < 0.3 or (first >= _WHITE).mean() < 0.5:
                raise PaintError("Kalem iz bırakmadı; Paint'te kalem aracını seçip yeniden söyle.")
    sleep(0.25)
    final = _gray(backend, area)
    if (final >= _WHITE).mean() < 0.5:  # üstü kapanmış tuvalde her nokta "iz" görünür
        return 0.0
    return inked(final, area, lines)
