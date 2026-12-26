"""Kullanıcının düzelttiği uygulama adlarını hatırlama (ADR 0044, ADR 0039 ek karar).

"Hayır, Brave'i kastettim" gibi bir düzeltmeden sonra model söylenen adı izinli uygulamaya
bağlar; sonraki turlarda aynı söyleyiş soru sormadan doğru uygulamaya gider. Takma ad izin
listesini genişletmez: hedef ``settings.applications`` içinde tam adla bulunmalıdır ve
başka bir uygulamanın gerçek adı takma ad olamaz ("edge" Brave'e bağlanamaz).

SIDE_EFFECT'tir: temiz turda sormadan, dış içerikle lekeli turda onayla yazılır; böylece
web/dosya metni kullanıcı adına yönlendirme kuramaz. ``computer_use.mode == "auto"`` iken
yalnız ``app_alias_remember`` ``auto_mode_ok = True`` ile onay atlar; kaldırıcı hedefler
``refuse()`` ile otomatik kipte reddedilir (normal kipte onay kuralı değişmez).
``app_alias_forget`` için otomatik kip istisnası yoktur. Kalıcı hafıza kapalıyken yazılmaz.
"""

from typing import cast

from pydantic import BaseModel, ConfigDict, Field

from artemis.i18n import t
from artemis.tools.app_resolver import (
    MAX_ALIAS_CHARS,
    UNINSTALL_WORDS,
    AliasStoreError,
    alias_store,
    normalize,
    resolve_application,
)
from artemis.tools.base import BaseTool, Risk, ToolContext, ToolResult
from artemis.tools.registry import register_tool

_DISABLED = "Kalıcı hafıza kapalı; uygulama takma adı kaydedilmez."


class AliasArguments(BaseModel):
    model_config = ConfigDict(extra="forbid")
    spoken: str = Field(min_length=1, max_length=MAX_ALIAS_CHARS)


class RememberAliasArguments(AliasArguments):
    application: str = Field(min_length=1, max_length=200)


def _error(error: AliasStoreError) -> ToolResult:
    return ToolResult(
        status="error", message=t("Takma ad kaydı başarısız: {error}").format(error=error)
    )


def _is_uninstaller_target(application: str, context: ToolContext) -> bool:
    target = resolve_application(context.settings.applications, {}, application, fuzzy=False)
    if target.name is None:
        return False
    haystack = f"{target.name}\n{target.executable or ''}".casefold()
    return any(word in haystack for word in UNINSTALL_WORDS)


def _names_target(said: str, application: str) -> bool:
    """Kullanıcının mesajı hedef uygulamayı (tam adı ya da ayırt edici bir sözcüğü) anıyor mu."""
    if normalize(application) in said:
        return True
    return any(len(word) >= 4 and word in said for word in map(normalize, application.split()))


@register_tool
class RememberApplicationAlias(BaseTool):
    name = "app_alias_remember"
    label = "Uygulama adını hatırlama"
    done_label = "Uygulama adı hatırlandı"
    description = (
        "Kullanıcı yanlış anlaşılan bir uygulama adını düzeltince (ör. 'breyv' dediğinde "
        "Brave'i kastetmişse) söyleneni (spoken) izinli uygulamanın tam adına (application) "
        "bağlar; sonra aynı söyleyiş doğrudan o uygulamayı açar."
    )
    args_model = RememberAliasArguments
    risk = Risk.SIDE_EFFECT
    auto_mode_ok = True

    def refuse(self, arguments: BaseModel, context: ToolContext) -> str | None:
        if context.settings.computer_use.mode != "auto":
            return None
        args = cast(RememberAliasArguments, arguments)
        if _is_uninstaller_target(args.application, context):
            return t(
                "Kaldırıcı bir uygulamaya takma ad otomatik onayla öğrenilmez; "
                "kullanıcı onayı gerekir."
            )
        return None

    async def execute(self, arguments: BaseModel, context: ToolContext) -> ToolResult:
        args = cast(RememberAliasArguments, arguments)
        if not context.settings.persist_memory:
            return ToolResult(status="error", message=t(_DISABLED))
        applications = context.settings.applications
        key = normalize(args.spoken)
        if not key:
            return ToolResult(
                status="error", message=t("Söylenen ad harf veya rakam içermeli.")
            )
        target = resolve_application(applications, {}, args.application, fuzzy=False)
        if target.name is None:
            return ToolResult(
                status="error",
                message=t("Hedef uygulama izin listesinde tam adla bulunamadı."),
            )
        said = normalize(context.user_text or "")
        if not _names_target(said, target.name):
            # Doğru adı bu mesajda kullanıcı söylemeli: model takma adı kendisi öğrenip yanlış
            # duyma korumasını aşamaz ("Breyv'i kapat" -> Brave) ya da önceki turdaki bir içerik
            # adını uygulamaya bağlayamaz ("5. sekmeyi aç" -> "One Piece" = Brave, 2026-12-21).
            return ToolResult(
                status="error",
                message=t(
                    "Kullanıcı doğru uygulama adını söylemeden takma ad öğrenilmez; "
                    "önce hangi uygulamayı kastettiğini sor."
                ),
            )
        shadowed = resolve_application(applications, {}, args.spoken, fuzzy=False)
        if shadowed.name is not None:
            if shadowed.name == target.name:
                return ToolResult(
                    status="error",
                    message=t("Söylenen ad zaten bu uygulamanın kendi adı."),
                )
            return ToolResult(
                status="error",
                message=t("'{spoken}' başka bir uygulamanın ({name}) adı; bağlanmadı.").format(
                    spoken=args.spoken, name=shadowed.name
                ),
            )
        store = alias_store(context.settings.state_dir)
        try:
            aliases = store.load()
            aliases[key] = target.name
            store.save(aliases)
            saved = store.load().get(key)
        except AliasStoreError as error:
            return _error(error)
        if saved != target.name:
            return ToolResult(
                status="error", message=t("Takma ad yazıldıktan sonra doğrulanamadı.")
            )
        return ToolResult(
            success=True,
            status="ok",
            message=t("'{spoken}' artık {application} olarak anlaşılacak.").format(
                spoken=args.spoken, application=target.name
            ),
            data={"spoken": args.spoken, "application": target.name},
        )


@register_tool
class ForgetApplicationAlias(BaseTool):
    name = "app_alias_forget"
    label = "Uygulama adını unutma"
    done_label = "Uygulama adı unutuldu"
    description = "app_alias_remember ile öğretilmiş bir uygulama takma adını siler."
    args_model = AliasArguments
    risk = Risk.SIDE_EFFECT

    async def execute(self, arguments: BaseModel, context: ToolContext) -> ToolResult:
        args = cast(AliasArguments, arguments)
        if not context.settings.persist_memory:
            return ToolResult(status="error", message=t(_DISABLED))
        key = normalize(args.spoken)
        store = alias_store(context.settings.state_dir)
        try:
            aliases = store.load()
            if key not in aliases:
                return ToolResult(status="error", message=t("Böyle bir takma ad kayıtlı değil."))
            del aliases[key]
            store.save(aliases)
            still = key in store.load()
        except AliasStoreError as error:
            return _error(error)
        if still:
            return ToolResult(
                status="error", message=t("Takma ad silindikten sonra doğrulanamadı.")
            )
        return ToolResult(
            success=True,
            status="ok",
            message=t("'{spoken}' unutuldu.").format(spoken=args.spoken),
        )
