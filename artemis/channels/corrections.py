"""Bilgisayar kipi: kullanıcının kendi düzeltmesinden "duyulan -> kastedilen" öğrenme (ADR 0108).

Tanıyıcı aynı adı hep aynı biçimde yanlış yazar ("Claude" yerine "Laude"). Komut tutmayıp
30 saniye içinde tek sözcüğü farklı hâli tutunca çift aday olur; iki kez görülünce uygulanır.
Model çağrısı yoktur. Güvenlik kararları (`guard`, `command_word`) kipin kendi kurallarından
enjekte edilir: burada ikinci bir risk listesi tutulmaz.
"""

from __future__ import annotations

import json
import logging
import os
import re
import tempfile
from collections.abc import Callable, Hashable
from difflib import SequenceMatcher
from pathlib import Path
from time import monotonic
from typing import NamedTuple

from artemis.computer.work_window import fold
from artemis.memory.protect import Protector
from artemis.safety.audit import AuditLog

WINDOW_SECONDS = 30.0
SIMILARITY = 0.6
MAX_PAIRS = 100
NEEDED = 2  # bir çift bu kadar görülmeden uygulanmaz
_MAX_WORDS = 3
_MIN_CHARS = 3  # "bu", "şu" gibi kısa sözcükler her yerde geçer

_logger = logging.getLogger(__name__)
_TOKEN = re.compile(r"[^\W_]+(?:['’][^\W_]+)*")
# `fold` edilmiş biçimler: olumsuzluk, sayı ve sıra sözcükleri hiçbir zaman öğrenilmez.
_NEVER = frozenset(re.findall(r"\w+",
    "degil yok not no never dont without asla sakin hic "
    "sifir bir iki uc dort bes alti yedi sekiz dokuz on yirmi otuz kirk elli altmis yetmis "
    "seksen doksan yuz bin milyon yarim ceyrek "
    "zero one two three four five six seven eight nine ten eleven twelve twenty thirty forty "
    "fifty hundred thousand half "
    "ilk son first second third fourth fifth last next previous"
))
_ORDINAL = re.compile(
    r"(?:bir|iki|uc|dord|bes|alt|yed|sekiz|dokuz|on|yirm|otuz|kirk|ell|yuz|bin)\w?nc[iu]\w*"
)


class _Word(NamedTuple):
    said: str  # ek hariç yazılış ("Laude'u" -> "Laude")
    start: int
    end: int


class _Turn(NamedTuple):
    raw: str
    applied: tuple[tuple[str, str], ...]  # bu turda uygulanan çiftler
    skipped: tuple[tuple[str, str], ...]  # yinelemede bilerek uygulanmayanlar
    started: float


def _words(text: str) -> list[_Word]:
    found = []
    for match in _TOKEN.finditer(text):
        said = re.split(r"['’]", match[0])[0]
        found.append(_Word(said, match.start(), match.start() + len(said)))
    return found


def _key(words: list[_Word]) -> list[str]:
    return [fold(word.said) for word in words]


class Corrections:
    """Öğrenilen çiftler ve son iki komutun izi. Yalnız işçi döngüsünde kullanılır."""

    def __init__(
        self,
        state_dir: Path,
        audit: AuditLog,
        protector: Protector,
        *,
        guard: Callable[[str], Hashable | None],
        command_word: Callable[[str], bool],
        enabled: bool = True,
    ) -> None:
        self.path = state_dir / "corrections.json"
        self._audit = audit
        self._protector = protector
        self._guard = guard  # None: metne dokunulmaz; değilse değiştirme sonrası aynı kalmalı
        self._command_word = command_word
        self._enabled = enabled
        self._loaded: list[dict[str, str | int]] | None = None
        self._broken = False
        self._turn: _Turn | None = None
        self._last: tuple[_Turn, bool, float] | None = None  # (tur, başarılı mı, bitiş)

    # -- depo --

    def _pairs(self) -> list[dict[str, str | int]]:
        if self._loaded is not None:
            return self._loaded
        self._loaded = []
        try:
            text = self.path.read_text(encoding="utf-8")
            data = json.loads(self._protector.unprotect(text))
            if not isinstance(data, list) or not all(
                isinstance(item, dict)
                and isinstance(item.get("heard"), str)
                and isinstance(item.get("meant"), str)
                and isinstance(item.get("seen"), int)
                for item in data
            ):
                raise ValueError("beklenmeyen biçim")
            self._loaded = data[-MAX_PAIRS:]
        except FileNotFoundError:
            pass
        except (OSError, ValueError) as error:  # UnreadableMemory ve JSON hatası ValueError'dır
            self._broken = True
            _logger.warning("Düzeltme dosyası okunamadı, yok sayılıyor: %s", type(error).__name__)
        return self._loaded

    def _save(self) -> None:
        if self._broken:  # bozuk dosyanın üstüne yazılmaz; yalnız clear() sıfırlar
            return
        temporary = ""
        try:
            data = self._protector.protect(json.dumps(self._pairs(), ensure_ascii=False))
            self.path.parent.mkdir(parents=True, exist_ok=True)
            handle, temporary = tempfile.mkstemp(dir=self.path.parent, suffix=".tmp")
            with os.fdopen(handle, "w", encoding="utf-8") as stream:
                stream.write(data)
            os.replace(temporary, self.path)
        except (OSError, ValueError) as error:
            if temporary:
                Path(temporary).unlink(missing_ok=True)
            _logger.warning("Düzeltme dosyası yazılamadı: %s", type(error).__name__)

    def clear(self) -> None:
        self.path.unlink(missing_ok=True)
        self._loaded, self._broken, self._turn, self._last = [], False, None, None

    @property
    def count(self) -> int:
        """Uygulanan (iki kez görülmüş) çift sayısı."""
        return sum(1 for pair in self._pairs() if int(pair["seen"]) >= NEEDED)

    # -- uygulama --

    def _protected(self, words: list[_Word]) -> bool:
        return any(
            (key := fold(word.said)) in _NEVER
            or any(char.isdigit() for char in key)
            or _ORDINAL.fullmatch(key) is not None
            or self._command_word(word.said)
            for word in words
        )

    def _replace(self, text: str) -> tuple[str, tuple[tuple[str, str], ...]]:
        pairs = {
            tuple(str(p["heard"]).split()): str(p["meant"])
            for p in self._pairs()
            if int(p["seen"]) >= NEEDED
        }
        words, used = _words(text), []
        keys, parts, done, index = _key(words), [], 0, 0
        while index < len(words):
            for size in range(_MAX_WORDS, 0, -1):
                heard = tuple(keys[index:index + size])
                meant = pairs.get(heard) if len(heard) == size else None
                if meant is None or self._protected(words[index:index + size]) or (
                    self._protected(_words(meant))
                ):
                    continue
                parts += [text[done:words[index].start], meant]
                done = words[index + size - 1].end
                used.append((" ".join(heard), meant))
                index += size
                break
            else:
                index += 1
        return "".join([*parts, text[done:]]), tuple(used)

    def apply(self, text: str) -> str:
        """Komutun başında tek uygulama noktası; güvenlik sonucu değişecekse özgün metin kalır."""
        self._turn = None
        if not self._enabled:
            return text
        now = monotonic()
        before = self._guard(text)
        said, used = self._replace(text) if before is not None else (text, ())
        if used and self._guard(said) != before:
            said, used = text, ()
        skipped: tuple[tuple[str, str], ...] = ()
        if used and self._last is not None:
            turn, _ok, ended = self._last
            # Düzeltilmiş hâlinden sonra aynı söz yinelendi: bu kez duyulduğu gibi denenir. Yanlış
            # ada giden komut da "başarılı" biter, o yüzden sonuca bakılmaz.
            if (
                turn.applied and now - ended <= WINDOW_SECONDS
                and _key(_words(turn.raw)) == _key(_words(text))
            ):
                said, used, skipped = text, (), used
        self._turn = _Turn(text, used, skipped, now)
        for heard, meant in used:
            self._audit.emit("correction_applied", heard=heard, meant=meant)
        return said

    @property
    def used(self) -> tuple[tuple[str, str], ...]:
        """Süren komutta uygulanan çiftler."""
        return self._turn.applied if self._turn is not None else ()

    # -- öğrenme --

    def forget(self) -> None:
        """Komut yarıda kaldı ya da araya başka iş girdi: sıradaki öncekiyle eşleştirilmez."""
        self._turn = self._last = None

    def finish(self, ok: bool) -> None:
        """`apply` edilen komutun sonucu."""
        turn, self._turn = self._turn, None
        if turn is None:
            self._last = None
            return
        last, self._last = self._last, (turn, ok, monotonic())
        if not ok:
            return
        if turn.skipped:  # özgün söz tuttu: öğrenilen çift yanlıştı
            self._drop(turn.skipped)
        elif last is not None and not last[1] and turn.started - last[2] <= WINDOW_SECONDS:
            self._observe(last[0].raw, turn.raw)

    def _drop(self, dropped: tuple[tuple[str, str], ...]) -> None:
        pairs = self._pairs()
        pairs[:] = [p for p in pairs if (p["heard"], p["meant"]) not in dropped]
        self._save()

    def _observe(self, failed: str, worked: str) -> None:
        if self._guard(failed) is None or self._guard(worked) is None:
            return
        old, new = _words(failed), _words(worked)
        a, b = _key(old), _key(new)
        head = 0
        while head < min(len(a), len(b)) and a[head] == b[head]:
            head += 1
        tail = 0
        while tail < min(len(a), len(b)) - head and a[-1 - tail] == b[-1 - tail]:
            tail += 1
        wrong, right = old[head:len(old) - tail], new[head:len(new) - tail]
        if not (head + tail and 0 < len(wrong) <= _MAX_WORDS and 0 < len(right) <= _MAX_WORDS):
            return
        if set(_key(wrong)) & set(_key(right)):  # arada ortak sözcük: iki ayrı değişiklik
            return
        heard, meant = " ".join(_key(wrong)), " ".join(word.said for word in right)
        x, y = heard.replace(" ", ""), fold(meant).replace(" ", "")
        if (
            x == y or min(len(x), len(y)) < _MIN_CHARS
            or SequenceMatcher(None, x, y).ratio() < SIMILARITY
            or self._protected(wrong) or self._protected(right)
        ):
            return
        self._record(heard, meant)

    def _record(self, heard: str, meant: str) -> None:
        pairs = self._pairs()
        reverse = [p for p in pairs if (p["heard"], fold(str(p["meant"]))) == (fold(meant), heard)]
        same = [p for p in pairs if p["heard"] == heard]
        if reverse or any(fold(str(p["meant"])) != fold(meant) for p in same):
            pairs[:] = [p for p in pairs if p not in reverse and p not in same]  # çelişki
        elif same:
            same[0]["seen"] = int(same[0]["seen"]) + 1
            if same[0]["seen"] == NEEDED:
                self._audit.emit("correction_learned", heard=heard, meant=meant)
        else:
            if len(pairs) >= MAX_PAIRS:  # önce henüz doğrulanmamış en eski aday gider
                pairs.remove(next((p for p in pairs if int(p["seen"]) < NEEDED), pairs[0]))
            pairs.append({"heard": heard, "meant": meant, "seen": 1})
        self._save()
