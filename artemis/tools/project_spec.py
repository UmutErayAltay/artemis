"""Onaylanan taslak değişmezdir; yalnız kimlik göstermek yetki kapsamını saklamaz."""

from __future__ import annotations

from typing import Any, Literal, Self
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from artemis.i18n import localize, t

AUTHORITY_BOUNDARY = (
    "Yalnız güvenilen yerel depo; dosya düzenleme ve yerel commit. Claude Code Bash, "
    "alt ajanlar, kullanıcı hooks/MCP ayarları Artemis SafetyGate dışında çalışabilir. "
    "Push yasağı CLI deseni/talimattır; OS izolasyonu veya harcama garantisi değildir. "
    "İptalde yarım değişiklikler kalır; otomatik geri alma yapılmaz."
)


VISIBLE_NOTICE = (
    "Görünür pencerede çalışır; pencereyi kapatırsan iş kesilir. "
    "Artemis bu kipte ajana soru-cevap yapamaz."
)


def approval_text(values: dict[str, Any]) -> str:
    """Onay ekranında görünen ajan/klasör/kip özeti; SafetyGate'e dokunmadan spec ile gider.

    İlk dört satır sabittir (ajan, klasör, repo, kip); sonrakiler uyarıdır (arayüz bunları
    uyarı kutusuna ayırır).
    """
    agent = values.get("agent", "claude")
    workdir = values.get("workdir", "proje")
    repo = values.get("repo_path") or "(çözülmedi)"
    folder = values.get("workdir_path") or repo
    visible = values.get("mode", "background") == "visible"
    lines = [
        f"{t('Ajan')}: {agent}",
        f"{t('Başlangıç klasörü')}: {workdir} -> {folder}",
        f"{t('Hedef repo')}: {repo}",
        f"{t('Çalışma kipi')}: {t('Görünür pencerede') if visible else t('Arka planda')}",
    ]
    if visible:
        lines.append(localize(VISIBLE_NOTICE))
    if workdir != "proje":
        lines.append(localize(
            "Ajan bu klasörde başlar ve oradaki kuralları yükler; "
            f"hedef repo: {repo}. Bu klasördeki dosyaları değiştirebilir."
        ))
    return "\n".join(lines)


class ProjectSpec(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    spec_id: str
    project: str = Field(pattern=r"^[a-z0-9_-]{1,32}$")
    task: str = Field(min_length=1, max_length=4000, repr=False)
    scope: tuple[str, ...] = Field(min_length=1, max_length=16, repr=False)
    acceptance: tuple[str, ...] = Field(min_length=1, max_length=16, repr=False)
    # Ajan ve başlangıç klasörü yalnız yapılandırılmış TAKMA ADLARDIR (ADR 0049); yol
    # alanları onay ekranında çözülmüş mutlak yolu göstermek için hazırlıkta yazılır ve
    # başlatmada yeniden çözülüp karşılaştırılır (ayar değiştiyse iş başlamaz).
    agent: str = Field(default="claude", pattern=r"^[a-z0-9_-]{1,32}$")
    workdir: str = Field(default="proje", pattern=r"^[a-z0-9_-]{1,32}$")
    # Çalışma kipi onaylanan kapsamın parçasıdır; onay metni bundan türetilir.
    mode: Literal["background", "visible"] = "background"
    repo_path: str = Field(default="", max_length=1024)
    workdir_path: str = Field(default="", max_length=1024)
    # Türetilir: model ne yazarsa yazsın doğrulamada yeniden hesaplanır, böylece onay
    # ekranındaki metin ajan/klasör/yol alanlarından ayrışamaz.
    approval_text: str = Field(default="", max_length=2000)

    @model_validator(mode="before")
    @classmethod
    def derive_approval_text(cls, data: Any) -> Any:
        if isinstance(data, dict):
            data = {**data, "approval_text": approval_text(data)}
        return data

    @field_validator("spec_id")
    @classmethod
    def valid_id(cls, value: str) -> str:
        UUID(value)
        return value

    @field_validator("scope", "acceptance")
    @classmethod
    def valid_items(cls, items: tuple[str, ...]) -> tuple[str, ...]:
        if any(not item.strip() or len(item) > 1000 for item in items):
            raise ValueError("Kapsam ve kabul ölçütleri 1-1000 karakter olmalı.")
        return items

    @field_validator("task")
    @classmethod
    def valid_task(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("Görev boş olamaz.")
        return value


class SegmentOutput(BaseModel):
    """Claude structured_output içindeki sabit tamamlanma/soru sözleşmesi."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    kind: Literal["question", "completed"]
    summary: str = Field(max_length=2000, repr=False)
    question: str | None = Field(max_length=4000, repr=False)

    @model_validator(mode="after")
    def consistent(self) -> Self:
        if self.kind == "question" and (self.question is None or not self.question.strip()):
            raise ValueError("Soru metni gerekli.")
        if self.kind == "completed" and self.question is not None:
            raise ValueError("Tamamlanma soru taşıyamaz.")
        return self
