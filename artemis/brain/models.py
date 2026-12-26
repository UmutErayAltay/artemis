"""Sağlayıcılar arasında taşınırken anlamı değişmeyen küçük veri sözleşmeleri."""

from decimal import Decimal
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class ToolCall(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    name: str
    arguments: dict[str, Any] = Field(default_factory=dict)
    # Sağlayıcının araç çağrısına eklediği opak alan (Gemini 3: `extra_content.google.
    # thought_signature`). Sonraki istekte aynen geri gönderilmezse Gemini isteği 400 ile reddeder.
    extra_content: dict[str, Any] | None = None


# Ses eki düşerse bu not da düşer: yoksa model olmayan kaydı duymuş gibi yanıt veriyor.
AUDIO_NOTE = (
    "\n[Doğrudan ses kaydı eklendi: yerel transkriptte özellikle yabancı uygulama/oyun "
    "adlarında yazım hatası olabilir; komutu ekteki ses kaydından anla ve uyandırma "
    "sözcüğünü yoksay.]"
)


class Message(BaseModel):
    model_config = ConfigDict(extra="forbid")

    role: Literal["system", "user", "assistant", "tool"]
    content: str = ""
    tool_calls: list[ToolCall] = Field(default_factory=list)
    tool_call_id: str | None = None
    private: bool = False
    # Bilgisayar kullanımı oturumunun ekran görüntüsü (ADR 0039). exclude=True: model_dump/
    # model_dump_json (hafıza, denetim) görüntüyü asla yazmaz; repr=False: log'a baytlar sızmaz.
    image_png: bytes | None = Field(default=None, repr=False, exclude=True)
    # Doğrudan sesli komut WAV kaydı (opt-in). exclude=True: hafıza ve denetime ham ses
    # baytı asla yazılmaz; repr=False: loglara sızmaz.
    audio_wav: bytes | None = Field(default=None, repr=False, exclude=True)


class Usage(BaseModel):
    model_config = ConfigDict(extra="forbid")

    input_tokens: int = Field(default=0, ge=0)
    output_tokens: int = Field(default=0, ge=0)
    # input_tokens'ın önbellekten okunan kısmı (sağlayıcı bildirirse); ölçüm içindir.
    cached_input_tokens: int = Field(default=0, ge=0)
    cost_usd: Decimal = Field(default=Decimal("0"), ge=0, allow_inf_nan=False)


class Completion(BaseModel):
    model_config = ConfigDict(extra="forbid")

    content: str = ""
    tool_calls: list[ToolCall] = Field(default_factory=list)
    usage: Usage = Field(default_factory=Usage)
    provider: str = ""
    model: str = ""
    # Yerel yedek rolü: tur tek araçla sınırlanır (ADR 0055). Gizlilik için KULLANILMAZ.
    local_fallback: bool = False
    # Yanıtı üreten model girdiyi maskesiz gördü (yerel/ollama): hangi rolle çağrıldığından
    # bağımsızdır (ana, yedek ya da zor işler modeli). Gizli geçmiş gördüyse yanıt da gizlidir
    # (ADR 0056).
    local_model: bool = False
