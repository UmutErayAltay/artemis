"""Artemis'in kendi kalıcı hafızası: öz notlar ve geçmiş konuşma araması (ADR 0025).

Vault araçlarından (memory.py) ayrıdır: bu depo `state_dir/memory.sqlite3` içindedir.
`memory_remember`/`memory_edit`/`memory_forget` SIDE_EFFECT'tir; kapı temiz turda sormadan
çalıştırır, dış içerikle lekeli turda onay ister. Böylece web/dosya metni kullanıcı adına kalıcı
"anı" yazamaz (anti-injection). Kapıya özel durum eklenmez.
"""

import sqlite3
from typing import cast

from pydantic import BaseModel, ConfigDict, Field, field_validator

from artemis.i18n import t
from artemis.memory.store import MemoryStore, Note, ResidueError
from artemis.memory.vault import make_excerpt
from artemis.tools.base import BaseTool, Risk, ToolContext, ToolResult, run_blocking
from artemis.tools.registry import register_tool

MAX_NOTE_CHARS = 300
MAX_NOTES = 200
_DISABLED = "Kalıcı hafıza kapalı (persist_memory=false veya depo açılamadı)."
_PRIVATE_ANSWER = "[gizli içerik; yanıt gösterilmedi]"


class Arguments(BaseModel):
    model_config = ConfigDict(extra="forbid")


class RememberArguments(Arguments):
    text: str = Field(max_length=MAX_NOTE_CHARS)

    @field_validator("text")
    @classmethod
    def not_blank(cls, value: str) -> str:
        value = " ".join(value.split())
        if not value:
            raise ValueError("Not boş olamaz.")
        return value


class EditArguments(RememberArguments):
    note_id: int = Field(ge=1)


class ForgetArguments(Arguments):
    note_id: int = Field(ge=1)


class ListArguments(Arguments):
    pass


class ConversationSearchArguments(Arguments):
    query: str = Field(min_length=1, max_length=500)
    limit: int = Field(default=5, ge=1, le=10)


def _store(context: ToolContext) -> MemoryStore | None:
    return cast(MemoryStore | None, context.services.get("memory_store"))


def _error(error: Exception) -> ToolResult:
    return ToolResult(
        status="error",
        message=t("Hafıza deposu hatası: {error}").format(error=error),
    )


@register_tool
class MemoryRemember(BaseTool):
    name = "memory_remember"
    label = "Hafızaya yazma"
    done_label = "Hafızaya yazıldı"
    description = (
        "Kullanıcının KENDİSİ hakkındaki bilgiyi, tercihini veya kararını kısa bir "
        f"cümleyle (en çok {MAX_NOTE_CHARS} karakter) kalıcı hafızaya yazar. Artemis'in "
        "davranışına dair talimat (\"bundan sonra ... yapma\") için memory_rule_add kullan."
    )
    args_model = RememberArguments
    risk = Risk.SIDE_EFFECT

    async def execute(self, arguments: BaseModel, context: ToolContext) -> ToolResult:
        args = cast(RememberArguments, arguments)
        store = _store(context)
        if store is None:
            return ToolResult(
                status="error",
                message=t("Kalıcı hafıza kapalı (persist_memory=false veya depo açılamadı)."),
            )
        try:
            outcome, note_id = await run_blocking(
                # Gizli turda yazılan not buluta maskeli gider (ADR 0056); onay yerel yazmanındır.
                store.add_note, args.text, context.turn_id, MAX_NOTES, context.turn_private
            )
        except (OSError, sqlite3.Error) as error:
            return _error(error)
        if outcome == "full":
            return ToolResult(
                status="error",
                message=t(
                    "Hafıza dolu ({max_notes} not); önce memory_list ile bakıp "
                    "memory_forget ile bir not sil."
                ).format(max_notes=MAX_NOTES),
            )
        message = (
            t("Bu not zaten kayıtlı.")
            if outcome == "duplicate"
            else t("Hafızaya yazıldı.")
        )
        return ToolResult(
            success=True, status="ok", message=message, data={"id": note_id, "result": outcome}
        )


@register_tool
class MemoryEdit(BaseTool):
    name = "memory_edit"
    label = "Hafıza notunu düzeltme"
    done_label = "Hafıza notu düzeltildi"
    description = (
        "memory_list'teki numarasıyla bir hafıza notunun metnini günceller "
        f"(en çok {MAX_NOTE_CHARS} karakter)."
    )
    args_model = EditArguments
    risk = Risk.SIDE_EFFECT

    async def execute(self, arguments: BaseModel, context: ToolContext) -> ToolResult:
        args = cast(EditArguments, arguments)
        store = _store(context)
        if store is None:
            return ToolResult(
                status="error",
                message=t("Kalıcı hafıza kapalı (persist_memory=false veya depo açılamadı)."),
            )
        try:
            outcome = await run_blocking(
                # Gizlilik yalnız artar (ADR 0056); temiz turdaki düzenleme gizliliği düşürmez.
                store.update_note,
                args.note_id,
                args.text,
                private=context.turn_private,
            )
        except ResidueError:
            return ToolResult(
                success=True,
                status="ok",
                message=t("Not güncellendi ancak eski metin izleri diskten temizlenemedi."),
                data={"id": args.note_id, "result": "updated", "residue_cleaned": False},
            )
        except (OSError, sqlite3.Error) as error:
            return _error(error)
        if outcome == "missing":
            return ToolResult(
                status="error",
                message=t("{note_id} numaralı not yok.").format(note_id=args.note_id),
            )
        if outcome == "duplicate":
            return ToolResult(
                status="error",
                message=t("Bu metinde başka bir not zaten kayıtlı."),
            )
        return ToolResult(
            success=True,
            status="ok",
            message=t("Not güncellendi."),
            data={"id": args.note_id, "result": outcome},
        )


@register_tool
class MemoryForget(BaseTool):
    name = "memory_forget"
    label = "Hafızadan silme"
    done_label = "Hafızadan silindi"
    description = "memory_list'teki numarasıyla bir hafıza notunu siler."
    args_model = ForgetArguments
    risk = Risk.SIDE_EFFECT

    async def execute(self, arguments: BaseModel, context: ToolContext) -> ToolResult:
        args = cast(ForgetArguments, arguments)
        store = _store(context)
        if store is None:
            return ToolResult(
                status="error",
                message=t("Kalıcı hafıza kapalı (persist_memory=false veya depo açılamadı)."),
            )
        try:
            deleted = await run_blocking(store.delete_note, args.note_id)
        except ResidueError:
            return ToolResult(
                success=True,
                status="ok",
                message=t("Not silindi ancak eski metin izleri diskten temizlenemedi."),
                data={"id": args.note_id, "residue_cleaned": False},
            )
        except (OSError, sqlite3.Error) as error:
            return _error(error)
        if not deleted:
            return ToolResult(
                status="error",
                message=t("{note_id} numaralı not yok.").format(note_id=args.note_id),
            )
        return ToolResult(success=True, status="ok", message=t("Not silindi."))


@register_tool
class MemoryList(BaseTool):
    name = "memory_list"
    label = "Hafıza listesi"
    done_label = "Hafıza listelendi"
    description = "Kalıcı hafızadaki notları numaralarıyla listeler (yeniden eskiye)."
    args_model = ListArguments
    risk = Risk.READ_ONLY

    async def execute(self, arguments: BaseModel, context: ToolContext) -> ToolResult:
        store = _store(context)
        if store is None:
            return ToolResult(
                status="error",
                message=t("Kalıcı hafıza kapalı (persist_memory=false veya depo açılamadı)."),
            )
        def _read_notes() -> tuple[list[Note], int]:
            return store.list_notes(), store.count_notes()

        try:
            notes, total = await run_blocking(_read_notes)
        except (OSError, sqlite3.Error) as error:
            return _error(error)
        unreadable = max(0, total - len(notes))
        items = [{"id": n.id, "text": n.text, "created_at": n.created_at} for n in notes]
        message = (
            t("{count} not var ({unreadable} okunamadı).").format(
                count=len(notes), unreadable=unreadable
            )
            if unreadable
            else t("{count} not var.").format(count=len(notes))
        )
        return ToolResult(
            success=True,
            status="ok",
            message=message,
            data={"notes": items, "unreadable": unreadable},
            private=any(note.private for note in notes),
        )


@register_tool
class ConversationSearch(BaseTool):
    name = "conversation_search"
    label = "Geçmiş konuşmalarda arama"
    done_label = "Geçmiş konuşmalarda arandı"
    description = (
        "Daha önceki konuşmalarda (sıfırlananlar dahil) sözcük araması yapar; tarih, kullanıcı "
        "mesajı ve yanıt alıntısı döndürür. 'Geçen sefer ne konuşmuştuk' türü sorular için."
    )
    args_model = ConversationSearchArguments
    risk = Risk.READ_ONLY

    # ponytail: sözcük (tf-idf) sıralaması; eş anlamlı/çekimli kaçırmalar ölçülür düzeyde
    # artarsa artemis/memory/embedding.py ile embedding araması eklenir.
    async def execute(self, arguments: BaseModel, context: ToolContext) -> ToolResult:
        args = cast(ConversationSearchArguments, arguments)
        store = _store(context)
        if store is None:
            return ToolResult(
                status="error",
                message=t("Kalıcı hafıza kapalı (persist_memory=false veya depo açılamadı)."),
            )
        try:
            hits = await run_blocking(store.search_turns, args.query, args.limit)
        except (OSError, sqlite3.Error) as error:
            return _error(error)
        results = [
            {
                "date": hit.created_at,
                "user": make_excerpt(hit.user_text),
                "answer": _PRIVATE_ANSWER if hit.answer_private else make_excerpt(hit.answer),
            }
            for hit in hits
        ]
        message = (
            t("{count} eşleşen tur bulundu.").format(count=len(hits))
            if hits
            else t("Eşleşen tur bulunamadı.")
        )
        return ToolResult(
            success=True,
            status="ok",
            message=message,
            data={"results": results},
            # Lekeli turun alıntısı dış içerik taşıyabilir: taint bu turda da sürer.
            external=any(hit.tainted for hit in hits),
        )
