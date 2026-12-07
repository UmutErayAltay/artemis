"""Güvenli hata metinleri kanala ulaşır; ham HTTP gövdeleri burada tutulmaz."""

from __future__ import annotations

from typing import Literal


class ProviderError(Exception):
    """Sağlayıcının doğrulanmış bir tamamlamayı üretemediğini bildirir."""


class RetryableProviderError(ProviderError):
    """Yerel yedeğin denenmesine izin veren bağlantı veya sunucu sorunu."""


class RateLimitedError(RetryableProviderError):
    """HTTP 429: kota/hız sınırı. Yalnız bu hata, çağıranın modeli bir süre atlamasını haklı
    kılar; bağlantı/5xx gibi diğer geçici hatalar bir sonraki çağrıda düzelmiş olabilir."""


class MediaRejectedError(ProviderError):
    """Sağlayıcı ses veya görüntü girdisini reddettiğinde medya düşüşü kararını ayırır."""

    def __init__(
        self,
        message: str,
        *,
        media_kind: Literal["audio", "image", "unknown"] = "unknown",
    ) -> None:
        super().__init__(message)
        self.media_kind = media_kind


class BudgetExceeded(ProviderError):
    """Çağrıdan önce hesaplanan güvenli maliyet sınırı aşıldığında kullanılır."""


class ContextWindowExceededError(ProviderError):
    """İstek modelin bağlam penceresini aştığında; yeniden denenmez ve buluta düşmez."""

    def __init__(
        self,
        message: str,
        *,
        requested_tokens: int | None = None,
        available_tokens: int | None = None,
    ) -> None:
        super().__init__(message)
        self.requested_tokens = requested_tokens
        self.available_tokens = available_tokens


def context_window_exceeded_error(
    requested_tokens: int | None = None,
    available_tokens: int | None = None,
) -> ContextWindowExceededError:
    """Ham gövde sızdırmadan güvenli Türkçe bağlam aşımı hatası üretir."""
    if requested_tokens is not None and available_tokens is not None:
        detail = f" ({requested_tokens} > {available_tokens} token)"
    else:
        detail = ""
    return ContextWindowExceededError(
        f"İstek modelin bağlam penceresini aşıyor{detail}. "
        "Sohbeti kısaltın ya da modelin bağlamını büyütün.",
        requested_tokens=requested_tokens,
        available_tokens=available_tokens,
    )
