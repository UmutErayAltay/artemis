"""Modelin yazdığı SVG çizimini kalem çizgilerine çevirir (ADR 0102); renk ve dolgu atılır.

Qt'nin çizim motoru Python'dan yakalanamıyor (2026-12-24 denendi: dönüşüm ve düz çizgiler
kayboluyor); yalnız istenen öğeler okunur.
"""

from __future__ import annotations

import math
import re
from collections.abc import Iterator
from itertools import pairwise
from xml.etree import ElementTree

from artemis.computer.draw_emoji import Stroke

Matrix = tuple[float, float, float, float, float, float]
MAX_STROKES = 200
_NUMBER = r"[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?"
_NUMBERS = re.compile(_NUMBER)
_PATH = re.compile(r"([MmLlHhVvCcSsQqTtAaZz])([^MmLlHhVvCcSsQqTtAaZz]*)")
_ARC = re.compile(rf"({_NUMBER})[\s,]*" * 3 + r"([01])[\s,]*([01])[\s,]*"
                  + rf"({_NUMBER})[\s,]*({_NUMBER})")
_TRANSFORM = re.compile(r"(\w+)\s*\(([^)]*)\)")
_SIZES = {"M": 2, "L": 2, "H": 1, "V": 1, "C": 6, "S": 4, "Q": 4, "T": 2}
_SKIPPED = frozenset({"defs", "clipPath", "mask", "pattern", "symbol", "text", "style", "title"})
_CURVE_STEPS = 12


def svg_strokes(text: str) -> list[Stroke]:
    """Metindeki ilk `<svg>` çiziminin çizgileri; okunamıyorsa boş."""
    found = re.search(r"<svg\b.*?</svg>", text, re.DOTALL)
    text = re.sub(r"<!--.*?-->", "", found[0], flags=re.DOTALL) if found is not None else ""
    if not text or "<!" in text or len(text) > 200_000:  # varlık bombası elenir
        return []
    try:
        root = ElementTree.fromstring(text)  # noqa: S314 - yukarıda DOCTYPE/ENTITY elendi
        strokes = list(_walk(root, (1, 0, 0, 1, 0, 0)))
    except (ElementTree.ParseError, ValueError, IndexError, OverflowError, ZeroDivisionError):
        return []
    return [
        s for s in strokes if len(s) > 1 and all(math.isfinite(v) for p in s for v in p)
    ][:MAX_STROKES]


def _walk(node: ElementTree.Element, matrix: Matrix) -> Iterator[Stroke]:
    tag = node.tag.rsplit("}", 1)[-1]
    if tag in _SKIPPED:
        return
    matrix = _combined(matrix, node.get("transform", ""))
    a, b, c, d, e, f = matrix
    for stroke in _shape(tag, node):
        yield [(a * x + c * y + e, b * x + d * y + f) for x, y in stroke]
    for child in node:
        yield from _walk(child, matrix)


def _combined(matrix: Matrix, text: str) -> Matrix:
    for name, raw in _TRANSFORM.findall(text):
        v = [float(n) for n in _NUMBERS.findall(raw)]
        if name == "translate":
            step: Matrix = (1, 0, 0, 1, v[0], v[1] if len(v) > 1 else 0)
        elif name == "scale":
            step = (v[0], 0, 0, v[1] if len(v) > 1 else v[0], 0, 0)
        elif name == "rotate":
            cos, sin = math.cos(math.radians(v[0])), math.sin(math.radians(v[0]))
            x, y = (v[1], v[2]) if len(v) > 2 else (0.0, 0.0)
            step = (cos, sin, -sin, cos, x - cos * x + sin * y, y - sin * x - cos * y)
        elif name == "matrix" and len(v) == 6:
            step = (v[0], v[1], v[2], v[3], v[4], v[5])
        else:
            continue
        a, b, c, d, e, f = matrix
        p, q, r, s, t, u = step
        matrix = (a * p + c * q, b * p + d * q, a * r + c * s, b * r + d * s,
                  a * t + c * u + e, b * t + d * u + f)
    return matrix


def _shape(tag: str, node: ElementTree.Element) -> list[Stroke]:
    def value(name: str) -> float:
        found = _NUMBERS.match(node.get(name, "0").strip())
        return float(found[0]) if found else 0.0

    if tag == "path":
        return _path(node.get("d", ""))
    if tag == "line":
        return [[(value("x1"), value("y1")), (value("x2"), value("y2"))]]
    if tag in ("circle", "ellipse"):
        rx, ry = (value("r"),) * 2 if tag == "circle" else (value("rx"), value("ry"))
        steps = [math.tau * i / 36 for i in range(37)]
        return [[(value("cx") + rx * math.cos(t), value("cy") + ry * math.sin(t)) for t in steps]]
    if tag == "rect":  # yuvarlatılmış köşe düz çizilir
        x, y, w, h = (value(n) for n in ("x", "y", "width", "height"))
        return [[(x, y), (x + w, y), (x + w, y + h), (x, y + h), (x, y)]]
    if tag in ("polyline", "polygon"):
        flat = [float(n) for n in _NUMBERS.findall(node.get("points", ""))]
        points = list(zip(flat[::2], flat[1::2], strict=False))
        return [points + points[:1] if tag == "polygon" else points]
    return []


def _path(data: str) -> list[Stroke]:
    strokes: list[Stroke] = []
    x = y = 0.0
    control: tuple[float, float] | None = None  # S/T için önceki eğrinin son denetim noktası
    previous = ""
    for command, raw in _PATH.findall(data):
        kind, relative = command.upper(), command.islower()
        if kind == "Z":
            if strokes and strokes[-1]:
                strokes[-1].append(strokes[-1][0])
                x, y = strokes[-1][0]
            previous = kind
            continue
        if kind == "A":
            groups = [[float(v) for v in g] for g in _ARC.findall(raw)]
        else:
            flat = [float(n) for n in _NUMBERS.findall(raw)]
            size = _SIZES[kind]
            groups = [flat[i : i + size] for i in range(0, len(flat) - size + 1, size)]
        for index, v in enumerate(groups):
            dx, dy = (x, y) if relative else (0.0, 0.0)
            if kind == "M" and index == 0:
                x, y = v[0] + dx, v[1] + dy
                strokes.append([(x, y)])
                continue
            if previous == "Z" or not strokes:  # kapanan yolun ardından M'siz devam
                strokes.append([(x, y)])
            start = (x, y)
            if kind in ("M", "L"):
                points = [(v[0] + dx, v[1] + dy)]
            elif kind == "H":
                points = [(v[0] + dx, y)]
            elif kind == "V":
                points = [(x, v[0] + dy)]
            elif kind == "A":
                end = (v[5] + dx, v[6] + dy)
                points = _arc(start, v[0], v[1], v[2], bool(v[3]), bool(v[4]), end)
            else:
                pairs = [(v[i] + dx, v[i + 1] + dy) for i in range(0, len(v), 2)]
                if kind in ("S", "T"):  # denetim noktası öncekinin yansımasıdır
                    family = "CS" if kind == "S" else "QT"
                    known = control is not None and previous in family
                    cx, cy = control if known and control is not None else start
                    pairs.insert(0, (2 * x - cx, 2 * y - cy))
                points = _bezier([start, *pairs])
                control = pairs[-2]
            strokes[-1].extend(points)
            x, y = points[-1]
            previous = kind
        previous = kind
    return strokes


def _bezier(points: list[tuple[float, float]]) -> Stroke:
    out: Stroke = []
    for step in range(1, _CURVE_STEPS + 1):
        t, level = step / _CURVE_STEPS, points
        while len(level) > 1:  # de Casteljau
            level = [
                (a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t) for a, b in pairwise(level)
            ]
        out.append(level[0])
    return out


def _arc(
    start: tuple[float, float], rx: float, ry: float, tilt: float, large: bool, sweep: bool,
    end: tuple[float, float],
) -> Stroke:
    """SVG 1.1 F.6.5: uç noktalardan elips merkezi."""
    rx, ry = abs(rx), abs(ry)
    if not rx or not ry or start == end:
        return [end]
    cos, sin = math.cos(math.radians(tilt)), math.sin(math.radians(tilt))
    hx, hy = (start[0] - end[0]) / 2, (start[1] - end[1]) / 2
    px, py = cos * hx + sin * hy, cos * hy - sin * hx
    grow = math.sqrt(max(1.0, (px / rx) ** 2 + (py / ry) ** 2))
    rx, ry = rx * grow, ry * grow
    under = (rx * py) ** 2 + (ry * px) ** 2
    k = math.sqrt(max(0.0, (rx * ry) ** 2 / under - 1)) * (1 if large != sweep else -1)
    qx, qy = k * rx * py / ry, -k * ry * px / rx
    cx = cos * qx - sin * qy + (start[0] + end[0]) / 2
    cy = sin * qx + cos * qy + (start[1] + end[1]) / 2
    first = math.atan2((py - qy) / ry, (px - qx) / rx)
    turn = math.atan2((-py - qy) / ry, (-px - qx) / rx) - first
    if sweep and turn < 0:
        turn += math.tau
    elif not sweep and turn > 0:
        turn -= math.tau
    count = max(2, math.ceil(abs(turn) / math.tau * 36))
    out: Stroke = []
    for step in range(1, count + 1):
        t = first + turn * step / count
        ex, ey = rx * math.cos(t), ry * math.sin(t)
        out.append((cx + cos * ex - sin * ey, cy + sin * ex + cos * ey))
    return [*out[:-1], end]
