"""Ollama'ya çağrı başına ek alanlar (`format`, `num_predict`, `keep_alive`, `think`; #119).

Bilgisayar kullanımı oturumu kurar ve çağrıdan hemen sonra geri alır. Yalnız `OllamaProvider`
okur; ek alan kurulu değilse (sohbet) tekrar cezası eklenir. `Provider.complete` imzası değişmez.
"""

from __future__ import annotations

from contextvars import ContextVar
from typing import Any

import httpx

from artemis.brain.local_model_installer import is_local_ollama_url
from artemis.config.settings import Settings

OLLAMA_CALL_OPTIONS: ContextVar[dict[str, Any] | None] = ContextVar(
    "ollama_call_options", default=None
)


def apply_call_options(payload: dict[str, Any]) -> None:
    """Kurulu ek alanları isteğe işler; `num_predict` mevcut tavanı yalnız düşürür."""
    extra = OLLAMA_CALL_OPTIONS.get() or {}
    payload.update({key: extra[key] for key in ("format", "keep_alive", "think") if key in extra})
    if "num_predict" in extra:
        options = payload["options"]
        options["num_predict"] = min(options["num_predict"], extra["num_predict"])
    if not extra:
        # Sohbette tekrar cezası yoksa küçük model aynı cümlede döngüye giriyor. Şemalı
        # bilgisayar çağrıları hariç: ceza onlarda geçerli JSON ve eylem seçimini bozuyor.
        payload["options"].update(repeat_penalty=1.15, repeat_last_n=256)


async def load_local_model(settings: Settings, name: str) -> None:
    """Yerel Ollama modelini ekran kartına önden yükler; istem göndermez, yanıt üretmez.

    Bağlam boyu çağrıdakiyle aynıdır, farklı olsaydı Ollama modeli yeniden yüklerdi. Hata
    yalnız kazancı yok eder: asıl çağrı modeli kendisi yükler ve sorunu kendisi bildirir."""
    model = settings.models.get(name)
    url = settings.ollama_base_url
    if model is None or model.provider != "ollama" or not is_local_ollama_url(url):
        return
    payload = {
        "model": model.model, "keep_alive": "10m", "options": {"num_ctx": model.context_window},
    }
    try:
        async with httpx.AsyncClient(timeout=30.0) as client:
            await client.post(f"{url.rstrip('/')}/api/generate", json=payload)
    except httpx.HTTPError:
        return


async def unload_local_models(settings: Settings) -> None:
    """Ayarlardaki modellerden yerel Ollama'da yüklü olanları ekran kartından boşaltır.

    Başka programın yüklediği modele dokunmaz. Ollama kapalıysa başlatmaz; hata turu bozmaz."""
    if not settings.unload_local_models:
        return
    ours: dict[str, set[str]] = {}
    for model in settings.models.values():
        endpoint = settings.endpoints.get(model.endpoint or "")
        url = settings.ollama_base_url if endpoint is None else endpoint.base_url
        if (model.provider == "ollama" or endpoint is not None) and is_local_ollama_url(url):
            origin = url.split("/v1")[0].rstrip("/")
            name = model.model if ":" in model.model else f"{model.model}:latest"
            ours.setdefault(origin, set()).add(name)
    try:
        async with httpx.AsyncClient(timeout=2.0) as client:
            for origin, names in ours.items():
                loaded = (await client.get(f"{origin}/api/ps")).json().get("models") or []
                for name in names & {item.get("name") for item in loaded}:
                    await client.post(
                        f"{origin}/api/generate", json={"model": name, "keep_alive": 0}
                    )
    except (httpx.HTTPError, ValueError, AttributeError):
        return
