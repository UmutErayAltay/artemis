"""Artemis'in kendi kalıcı hafızası: konuşma geçmişi, öz notlar ve geçmiş arama (ADR 0025).

Obsidian vault'tan ayrıdır: tek SQLite dosyası (`state_dir/memory.sqlite3`). Her işlem kısa
ömürlü bir bağlantı açar; masaüstü köprüsü ve araç iş parçacıkları aynı dosyayı güvenle
kullanır. Ağa çıkmaz, alt süreç başlatmaz.
"""

from __future__ import annotations

import logging
import math
import sqlite3
from collections import Counter
from contextlib import closing, suppress
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

from pydantic import ValidationError

from artemis.brain.conversation import TurnRecord
from artemis.memory.protect import (
    PLAIN_PREFIX,
    PREFIX,
    PlainProtector,
    Protector,
    UnreadableMemory,
)
from artemis.memory.sqlite_schema import ensure_schema, purge_backups
from artemis.memory.vault import tokenize
from artemis.text import turkish_fold

_logger = logging.getLogger(__name__)

# ponytail: arama son N tur üzerinde bellekte yapılır; N'i aşan arşiv için FTS5 veya embedding.
_SEARCH_SCAN_TURNS = 2000

# 1: sürümsüz dönemin şeması (notes.private dahil).
# 2: sütun düzeyinde şifreleme desteği (ADR 0076). Yapı değişince artır ve _migrate'e ekle.
_SCHEMA_VERSION = 2
_SCHEMA = """
CREATE TABLE IF NOT EXISTS history_policy (
    id INTEGER PRIMARY KEY CHECK(id = 1),
    retention_days INTEGER NOT NULL CHECK(retention_days >= 0)
);
INSERT OR IGNORE INTO history_policy VALUES (1, 0);

CREATE TABLE IF NOT EXISTS turns (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    turn_id TEXT NOT NULL,
    created_at TEXT NOT NULL,
    record_json TEXT NOT NULL,
    user_text TEXT NOT NULL,
    answer TEXT NOT NULL,
    search_text TEXT NOT NULL,
    answer_private INTEGER NOT NULL,
    tainted INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS resets (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at TEXT NOT NULL,
    last_turn_id INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS notes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    text TEXT NOT NULL,
    created_at TEXT NOT NULL,
    turn_id TEXT NOT NULL,
    private INTEGER NOT NULL DEFAULT 0
);
"""


def _migrate(db: sqlite3.Connection, from_version: int) -> None:
    # executescript commit ederdi; geçiş tek işlemde kalsın diye deyimler tek tek koşar.
    for statement in _SCHEMA.split(";"):
        if statement.strip():
            db.execute(statement)
    columns = {row[1] for row in db.execute("PRAGMA table_info(notes)")}
    if "private" not in columns:
        # ADR 0056 geçişi: eski notların gizlilik kökeni bilinmez ve notlar lekeyi de
        # saklamadığı için çıkarılamaz. Gizli değil sayılırlar; bu sınır README'de
        # yazılıdır ve kullanıcı şüpheli notu memory_forget ile silebilir.
        # suppress: eşzamanlı bir geçiş sütunu az önce eklediyse hata beklenendir.
        with suppress(sqlite3.OperationalError):
            db.execute("ALTER TABLE notes ADD COLUMN private INTEGER NOT NULL DEFAULT 0")
        # Bastırılan hata gerçek bir başarısızlığı gizleyebilir: sütun yoksa sürüm artmasın.
        if "private" not in {row[1] for row in db.execute("PRAGMA table_info(notes)")}:
            raise sqlite3.OperationalError("notes.private sütunu eklenemedi.")


def _protect_cell(val: str, protector: Protector, prefix: str) -> str:
    if val.startswith(PLAIN_PREFIX):
        return protector.protect(val[len(PLAIN_PREFIX) :])
    if val.startswith(prefix):
        return val
    return protector.protect(val)


def _sweep_encrypted(db: sqlite3.Connection, protector: Protector) -> bool:
    """Açılışta düz metin satırları tek işlemde şifreler (ADR 0076); değişiklik varsa True döner."""
    prefix = getattr(protector, "prefix", getattr(protector, "FAKE_PREFIX", PREFIX))
    changed = False
    try:
        db.execute("PRAGMA secure_delete = ON")
        db.execute("BEGIN IMMEDIATE")
        turn_rows = db.execute(
            "SELECT id, record_json, user_text, answer, search_text FROM turns"
        ).fetchall()
        for row_id, record_json, user_text, answer, search_text in turn_rows:
            new_record = _protect_cell(record_json, protector, prefix)
            new_user = _protect_cell(user_text, protector, prefix)
            new_answer = _protect_cell(answer, protector, prefix)
            new_search = _protect_cell(search_text, protector, prefix)
            if (
                new_record != record_json
                or new_user != user_text
                or new_answer != answer
                or new_search != search_text
            ):
                db.execute(
                    "UPDATE turns SET record_json = ?, user_text = ?, answer = ?, search_text = ?"
                    " WHERE id = ?",
                    (new_record, new_user, new_answer, new_search, row_id),
                )
                changed = True
        note_rows = db.execute("SELECT id, text FROM notes").fetchall()
        for row_id, text in note_rows:
            new_text = _protect_cell(text, protector, prefix)
            if new_text != text:
                db.execute(
                    "UPDATE notes SET text = ? WHERE id = ?",
                    (new_text, row_id),
                )
                changed = True
        db.commit()
    except (UnreadableMemory, ValueError, OSError) as error:
        with suppress(sqlite3.Error):
            db.rollback()
        raise sqlite3.OperationalError("Hafıza şifrelemesi uygulanamadı.") from error
    except sqlite3.Error:
        with suppress(sqlite3.Error):
            db.rollback()
        raise
    return changed


@dataclass(frozen=True)
class Note:
    id: int
    text: str
    created_at: str
    # Gizli (izinsiz dosya/pano/ekran görülen) turda yazıldı: buluta maskeli gider (ADR 0056).
    private: bool = False


@dataclass(frozen=True)
class TurnHit:
    created_at: str
    user_text: str
    answer: str
    answer_private: bool
    tainted: bool
    score: float


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


class ResidueError(RuntimeError):
    """Değişiklik veritabanına işlendi ancak eski izler diskten temizlenemedi."""


def _scrub_residue(path: Path) -> bool:
    # DELETE/UPDATE yalnız satırı işaretler: metin WAL'da ve boş sayfalarda kalır. Kullanıcı
    # "sil" dediğinde veya şifrelemeye geçerken dosyada okunabilir iz bırakmamak için
    # secure_delete açılır, WAL ana dosyaya işlenip kesilir ve dosya VACUUM ile yeniden
    # yazılır. (SSD/yedek kopyalarını kapsamaz.)
    with closing(sqlite3.connect(path, timeout=5)) as db:
        db.execute("PRAGMA secure_delete = ON")
        db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        db.execute("VACUUM")
        # Başka bağlantı okurken kesme hata vermez, yalnız sonuç satırında "meşgul" der.
        row = db.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()
        return row is None or not row[0]


def _cleanup_note_residue(path: Path) -> None:
    """Commit sonrası eski not metni ve yedek izlerini temizler; hata ResidueError olur."""
    try:
        clean = _scrub_residue(path)
        purge_backups(path)
    except (sqlite3.Error, OSError) as error:
        raise ResidueError("Eski not metni izleri diskten temizlenemedi.") from error
    # Kilitli yedek sessizce atlanır; silindiğini varsaymak yerine bakılır.
    if clean is False or any(path.parent.glob(f"{path.name}.bak-v*")):
        raise ResidueError("Eski not metni izleri diskten temizlenemedi.")


class MemoryStore:
    def __init__(self, path: Path, protector: Protector | None = None) -> None:
        self.path = path
        self._protector: Protector = protector if protector is not None else PlainProtector()
        path.parent.mkdir(parents=True, exist_ok=True)
        swept = False
        with self._connect() as db:
            ensure_schema(
                db,
                path,
                _SCHEMA_VERSION,
                _migrate,
            )
            if self._protector.encrypts:
                swept = _sweep_encrypted(db, self._protector)
        if swept:
            # Açık bağlantı kapalıyken WAL kesilir ve dosya VACUUM ile temizlenir;
            # şema geçişi sırasında kalan düz metin yedekleri de silinir.
            _scrub_residue(self.path)
            purge_backups(self.path)

    @staticmethod
    def _log_unreadable(table: str, row_id: int, error: UnreadableMemory) -> None:
        _logger.warning(
            "Okunamayan hafıza satırı atlandı: tablo=%s id=%s hata=%s",
            table,
            row_id,
            type(error).__name__,
        )

    def _connect(self) -> closing[sqlite3.Connection]:
        db = sqlite3.connect(self.path, timeout=5)
        db.execute("PRAGMA journal_mode=WAL")
        return closing(db)

    def history_status(self) -> dict[str, int]:
        with self._connect() as db:
            count = db.execute("SELECT COUNT(*) FROM turns").fetchone()[0]
            days = db.execute("SELECT retention_days FROM history_policy WHERE id = 1").fetchone()[
                0
            ]
        return {"turns": int(count), "retention_days": int(days)}

    def set_retention(self, days: int) -> int:
        if not 0 <= days <= 36500:
            raise ValueError("Saklama süresi 0–36500 gün olmalı; 0 otomatik silmeyi kapatır.")
        with self._connect() as db, db:
            db.execute("UPDATE history_policy SET retention_days = ? WHERE id = 1", (days,))
            pruned = self._prune(db, days)
        if pruned:
            _scrub_residue(self.path)
            purge_backups(self.path)
        return pruned

    @staticmethod
    def _prune(db: sqlite3.Connection, days: int) -> int:
        if not days:
            return 0
        cutoff = (datetime.now(UTC) - timedelta(days=days)).isoformat(timespec="seconds")
        return db.execute("DELETE FROM turns WHERE created_at < ?", (cutoff,)).rowcount

    def apply_retention(self) -> int:
        with self._connect() as db, db:
            days = db.execute("SELECT retention_days FROM history_policy WHERE id = 1").fetchone()[
                0
            ]
            pruned = self._prune(db, days)
        if pruned:
            _scrub_residue(self.path)
            purge_backups(self.path)
        return pruned

    def delete_history(self) -> int:
        # Tek transaction: notlara dokunma; sıfırlama işaretleri artık gereksizdir.
        with self._connect() as db, db:
            count = db.execute("DELETE FROM turns").rowcount
            db.execute("DELETE FROM resets")
        _scrub_residue(self.path)
        purge_backups(self.path)  # başarısız geçişten kalan yedek silineni saklamasın
        return count

    def history_page(self, limit: int = 50) -> list[dict[str, str]]:
        with self._connect() as db:
            rows = db.execute(
                "SELECT id, created_at, user_text, answer FROM turns ORDER BY id DESC LIMIT ?",
                (min(max(limit, 1), 100),),
            ).fetchall()
        items: list[dict[str, str]] = []
        for row_id, created_at, user_text, answer in rows:
            try:
                plain_user = self._protector.unprotect(user_text)
                plain_answer = self._protector.unprotect(answer)
            except UnreadableMemory as error:
                self._log_unreadable("turns", int(row_id), error)
                continue
            items.append({"created_at": created_at, "user": plain_user, "answer": plain_answer})
        return items

    # --- katman 1: konuşma geçmişi ---------------------------------------------------

    def add_turn(self, record: TurnRecord) -> None:
        # Özel yanıt içeriği arama dizinine girmez: sıralama bile onu ele vermesin.
        text = record.user_text if record.answer_private else f"{record.user_text} {record.answer}"
        with self._connect() as db, db:
            db.execute(
                "INSERT INTO turns (turn_id, created_at, record_json, user_text, answer,"
                " search_text, answer_private, tainted) VALUES (?,?,?,?,?,?,?,?)",
                (
                    record.turn_id,
                    # Tur başı zamanı: modele giden [tarih saat] öneki geçmişte de aynı kalır.
                    record.created_at or _now(),
                    self._protector.protect(record.model_dump_json()),
                    self._protector.protect(record.user_text),
                    self._protector.protect(record.answer),
                    self._protector.protect(turkish_fold(text)),
                    int(record.answer_private),
                    int(record.tainted),
                ),
            )

    def mark_reset(self) -> None:
        with self._connect() as db, db:
            db.execute(
                "INSERT INTO resets (created_at, last_turn_id)"
                " SELECT ?, COALESCE(MAX(id), 0) FROM turns",
                (_now(),),
            )

    def recent_turns(self, limit: int) -> list[TurnRecord]:
        """Son sıfırlamadan sonraki en çok `limit` tur, eskiden yeniye."""
        if limit <= 0:
            return []
        with self._connect() as db:
            rows = db.execute(
                "SELECT id, record_json, created_at FROM turns WHERE id > "
                "COALESCE((SELECT MAX(last_turn_id) FROM resets), 0) ORDER BY id DESC LIMIT ?",
                (limit,),
            ).fetchall()
        records: list[TurnRecord] = []
        for row_id, raw, created_at in reversed(rows):
            try:
                plain_raw = self._protector.unprotect(raw)
            except UnreadableMemory as error:
                self._log_unreadable("turns", int(row_id), error)
                continue
            try:
                # Sütun kaynaktır: eski kayıtların JSON'unda zaman yoktur.
                record = TurnRecord.model_validate_json(plain_raw)
                records.append(record.model_copy(update={"created_at": created_at}))
            except ValidationError:
                continue  # şeması eskimiş tek bir satır geri kalanını düşürmesin
        return records

    def search_turns(self, query: str, limit: int) -> list[TurnHit]:
        """tf-idf benzeri sözcük sıralaması (vault.lexical_search ile aynı fikir), yeni önde."""
        terms = list(dict.fromkeys(tokenize(query)))
        if not terms or limit <= 0:
            return []
        with self._connect() as db:
            rows = db.execute(
                "SELECT id, created_at, user_text, answer, search_text, answer_private, tainted"
                " FROM turns ORDER BY id DESC LIMIT ?",
                (_SEARCH_SCAN_TURNS,),
            ).fetchall()
        # Önce yalnız arama metni çözülür; eşleşmeyen satırlar için DPAPI çağrısı yapılmaz.
        candidates: list[tuple[int, str, str, str, str, bool, bool]] = []
        for row_id, created_at, user_text, answer, search_text, answer_private, tainted in rows:
            try:
                plain_search = self._protector.unprotect(search_text)
            except UnreadableMemory as error:
                self._log_unreadable("turns", int(row_id), error)
                continue
            candidates.append(
                (
                    int(row_id),
                    created_at,
                    user_text,
                    answer,
                    plain_search,
                    bool(answer_private),
                    bool(tainted),
                )
            )
        counts = [Counter(tokenize(row[4])) for row in candidates]
        frequency = {term: sum(1 for c in counts if c[term]) for term in terms}
        total = len(candidates)
        weights = {
            term: math.log(1 + (total - df + 0.5) / (df + 0.5)) for term, df in frequency.items()
        }
        hits: list[TurnHit] = []
        for row, count in zip(candidates, counts, strict=True):
            score = sum((1 + math.log(count[t])) * weights[t] for t in terms if count[t])
            if score <= 0:
                continue
            row_id, created_at, user_text, answer, _plain_search, answer_private, tainted = row
            try:
                plain_user = self._protector.unprotect(user_text)
                plain_answer = self._protector.unprotect(answer)
            except UnreadableMemory as error:
                self._log_unreadable("turns", row_id, error)
                continue
            hits.append(
                TurnHit(
                    created_at,
                    plain_user,
                    plain_answer,
                    answer_private,
                    tainted,
                    score,
                )
            )
        hits.sort(key=lambda hit: -hit.score)  # kararlı sıralama: eşitlikte yeni tur önde
        return hits[:limit]

    # --- katman 2: öz notlar ---------------------------------------------------------

    def count_notes(self) -> int:
        with self._connect() as db:
            return int(db.execute("SELECT COUNT(*) FROM notes").fetchone()[0])

    def list_notes(self) -> list[Note]:
        """Yeniden eskiye."""
        with self._connect() as db:
            rows = db.execute(
                "SELECT id, text, created_at, private FROM notes ORDER BY id DESC"
            ).fetchall()
        notes: list[Note] = []
        for row_id, text, created_at, private in rows:
            try:
                plain_text = self._protector.unprotect(text)
            except UnreadableMemory as error:
                self._log_unreadable("notes", int(row_id), error)
                continue
            notes.append(Note(row_id, plain_text, created_at, bool(private)))
        return notes

    def add_note(
        self, text: str, turn_id: str, max_notes: int, private: bool = False
    ) -> tuple[str, int | None]:
        """("added", id), ("duplicate", id) veya ("full", None).

        Aynı metin gizli bir turda yeniden yazılırsa var olan not gizli işaretlenir: gizlilik
        yalnız artar, temiz bir tekrar onu düşürmez (ADR 0056)."""
        folded = turkish_fold(text)
        with self._connect() as db, db:
            # SELECT ve INSERT tek yazma kilidinde kalsın: eşzamanlı çağrılar sınırı aşmasın.
            db.execute("BEGIN IMMEDIATE")
            rows = db.execute("SELECT id, text FROM notes").fetchall()
            readable_count = 0
            for note_id, existing in rows:
                try:
                    plain_existing = self._protector.unprotect(existing)
                except UnreadableMemory as error:
                    self._log_unreadable("notes", int(note_id), error)
                    continue
                readable_count += 1
                if turkish_fold(plain_existing) == folded:
                    if private:
                        db.execute("UPDATE notes SET private = 1 WHERE id = ?", (note_id,))
                    return "duplicate", note_id
            if readable_count >= max_notes:
                return "full", None
            cursor = db.execute(
                "INSERT INTO notes (text, created_at, turn_id, private) VALUES (?,?,?,?)",
                (self._protector.protect(text), _now(), turn_id, int(private)),
            )
            return "added", cursor.lastrowid

    def update_note(self, note_id: int, text: str, *, private: bool = False) -> str:
        """Var olan notu günceller: "updated", "missing" veya "duplicate".

        Başka bir okunabilir not aynı `turkish_fold` metnine sahipse "duplicate" döner;
        notun kendisi sayılmaz (yalnız büyük/küçük harf değişikliği çalışır). `private`
        yalnız artar, asla düşmez (ADR 0056); `created_at` ve `turn_id` korunur.
        """
        folded = turkish_fold(text)
        with self._connect() as db, db:
            db.execute("BEGIN IMMEDIATE")
            rows = db.execute("SELECT id, text FROM notes").fetchall()
            if not any(int(existing_id) == note_id for existing_id, _ in rows):
                return "missing"
            for existing_id, existing in rows:
                if int(existing_id) == note_id:
                    continue
                try:
                    plain_existing = self._protector.unprotect(existing)
                except UnreadableMemory as error:
                    self._log_unreadable("notes", int(existing_id), error)
                    continue
                if turkish_fold(plain_existing) == folded:
                    return "duplicate"
            db.execute(
                "UPDATE notes SET text = ?, private = CASE WHEN ? THEN 1 ELSE private END"
                " WHERE id = ?",
                (self._protector.protect(text), int(private), note_id),
            )
        _cleanup_note_residue(self.path)
        return "updated"

    def delete_note(self, note_id: int) -> bool:
        with self._connect() as db, db:
            deleted = db.execute("DELETE FROM notes WHERE id = ?", (note_id,)).rowcount > 0
        if deleted:
            _cleanup_note_residue(self.path)
        return deleted
