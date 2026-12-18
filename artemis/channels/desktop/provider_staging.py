"""Bekleyen rol ve düzen değişiklikleri: Kaydet'e basılana dek ayarları bellekte tutar."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING

import yaml
from pydantic import ValidationError

from artemis.brain.light_mode import light_mode_on
from artemis.channels.desktop.provider_layout import ROLE_TEXTS
from artemis.config.settings import (
    EndpointConfig,
    ModelConfig,
    Settings,
    load_settings,
)
from artemis.i18n import t

if TYPE_CHECKING:
    from artemis.channels.desktop.provider_section import ProviderSection


@dataclass
class PendingChanges:
    """Diske yazılmamış yalnız model rolü ve hafif kip değişiklikleri.

    Tam YAML anlık görüntüsü yerine yalnız değişen anahtarlar tutulur; arada başka
    bölümlerin (Telegram, beceri klasörü, artemis-4b kaydı vb.) diske yazdığı ayarlar
    birleştirme sırasında ezilmez.
    """

    roles: dict[str, str | None] = field(default_factory=dict)
    computer_use_model: str | None = None
    computer_use_model_set: bool = False
    light_modes: dict[str, bool | None] = field(default_factory=dict)


def _next_pending(section: ProviderSection) -> PendingChanges:
    if section._pending is None:
        return PendingChanges()
    return PendingChanges(
        roles=dict(section._pending.roles),
        computer_use_model=section._pending.computer_use_model,
        computer_use_model_set=section._pending.computer_use_model_set,
        light_modes=dict(section._pending.light_modes),
    )


def apply_pending(raw: dict[str, object], pending: PendingChanges | None) -> dict[str, object]:
    """Yalnız bekleyen rol/hafif kip değişikliklerini diskteki güncel ham sözlüğe uygular."""
    if pending is None:
        return raw
    for key, value in pending.roles.items():
        if value is None:
            raw.pop(key, None)
        else:
            raw[key] = value
    if pending.computer_use_model_set:
        computer = raw.get("computer_use")
        if not isinstance(computer, dict):
            computer = {}
            raw["computer_use"] = computer
        if pending.computer_use_model is None:
            computer.pop("model", None)
        else:
            computer["model"] = pending.computer_use_model
    if pending.light_modes:
        models = raw.get("models")
        if isinstance(models, dict):
            for alias, mode in pending.light_modes.items():
                entry = models.get(alias)
                if isinstance(entry, dict):
                    if mode is None:
                        entry.pop("light_mode", None)
                    else:
                        entry["light_mode"] = mode
    return raw


def loaded_settings(section: ProviderSection) -> Settings:
    """Kayıtlı ayarları okur; bekleyen rol seçimleri varsa görünüme uygular."""
    settings = load_settings(section.config_path)
    pending = section._pending
    if pending is None:
        return settings
    primary = (
        pending.roles["primary_model"]
        if pending.roles.get("primary_model")
        else settings.primary_model
    )
    hard = pending.roles.get("hard_model", settings.hard_model)
    fallback = pending.roles.get("fallback_model", settings.fallback_model)
    cu_model = (
        (pending.computer_use_model or "")
        if pending.computer_use_model_set
        else settings.computer_use.model
    )
    cu = settings.computer_use.model_copy(update={"model": cu_model})
    return settings.model_copy(
        update={
            "primary_model": primary,
            "hard_model": hard,
            "fallback_model": fallback,
            "computer_use": cu,
        }
    )


def stage(section: ProviderSection, pending: PendingChanges) -> None:
    """Rol değişikliğini diske yazmadan bekletir ve üst paneli kirli işaretler."""
    section._pending = pending
    section.reload()
    section.staged.emit()


def commit_pending(section: ProviderSection) -> bool:
    """Bekleyen rol seçimlerini diskteki güncel sürümle birleştirip doğrulanmış yazar."""
    if section._pending is None:
        return True
    try:
        merged = section._raw()
    except (OSError, yaml.YAMLError):
        section.status.setText(t("Kaydedilemedi; mevcut ayarlar korunuyor."))
        return False
    if not section._write(merged):
        return False
    section.reload()
    section.changed.emit()
    return True


def drop_pending(section: ProviderSection) -> None:
    """Bekleyen rol seçimlerini atar ve görünümü kayıtlı ayardan yeniler."""
    if section._pending is None:
        return
    section._pending = None
    section.reload()


def make_primary(section: ProviderSection) -> None:
    """Seçili sohbet modelini beyin modeli olarak bekletir."""
    alias = section._selected_alias()
    if alias is None:
        return
    try:
        raw = section._raw()
    except (OSError, yaml.YAMLError):
        section.status.setText(t("Ayarlar okunamadı."))
        return
    if any(row[0] == alias and row[5] != "chat" for row in section._model_data):
        msg = t("Resim ve ses modelleri beyin modeli olamaz; sohbet modeli seçin.")
        section.status.setText(msg)
        return
    # Takma ada göre yazılır: aynı model kimliğini paylaşan modeller karışmaz.
    pending = _next_pending(section)
    pending.roles["primary_model"] = alias
    if raw.get("fallback_model") == alias:
        pending.roles["fallback_model"] = None  # beyin olan model kendi arıza yedeği olamaz
    section._stage(pending)
    section.status.setText(
        t("Beyin modeli: {alias} · Kaydet ile uygulanır.").format(alias=alias)
    )


def toggle_role(section: ProviderSection, key: str) -> None:
    """Seçili modele zor işler/yedek/bilgisayar (computer_use.model) rolü; 2. tık kapatır."""
    alias = section._selected_alias()
    if alias is None:
        return
    name, off, on = ROLE_TEXTS[key]
    try:
        settings = section._loaded_settings()
        raw = section._raw()
    except (OSError, ValueError, yaml.YAMLError):
        section.status.setText(t("Ayarlar okunamadı."))
        return
    model = settings.models.get(alias)
    if model is None or model.kind != "chat":
        section.status.setText(
            t("Resim ve ses modelleri {role} modeli olamaz; sohbet modeli seçin.").format(
                role=t(name).lower()
            )
        )
        return
    if key == "fallback_model" and alias == settings.primary_model:
        section.status.setText(
            t("Bu model zaten beyin; {role} için başka bir model seçin.").format(
                role=t(name).lower()
            )
        )
        return
    # computer_use.model iç içe alandır; diğer roller kök anahtardır.
    target = raw.get("computer_use") if key == "computer_use" else raw
    field = "model" if key == "computer_use" else key
    if target is not None and not isinstance(target, dict):
        section.status.setText(t("Ayarlar okunamadı."))
        return
    current = target.get(field) if isinstance(target, dict) else None
    removing = current == alias
    pending = _next_pending(section)
    if key == "computer_use":
        pending.computer_use_model_set = True
        pending.computer_use_model = None if removing else alias
    else:
        pending.roles[key] = None if removing else alias
    section._stage(pending)
    base = t(off) if removing else t(on).format(alias=alias)
    section.status.setText(base.rstrip(".") + t(" · Kaydet ile uygulanır."))


def apply_layout(section: ProviderSection) -> None:
    """Önerilen beyin/zor işler/bilgisayar düzenini bekletir."""
    ana, zor, pc = section._suggested
    if not ana:
        return
    try:
        section._raw()
    except (OSError, yaml.YAMLError):
        section.status.setText(t("Ayarlar okunamadı."))
        return
    pending = _next_pending(section)
    pending.roles["primary_model"] = ana
    pending.roles["hard_model"] = zor or None
    # Boş computer_use.model ana modeli kullanır; öneri ana modelse boş bırakılır.
    pending.computer_use_model_set = True
    pending.computer_use_model = pc or ""
    section._stage(pending)
    section.status.setText(
        t("Düzen seçildi. Beyin: {ana}").format(ana=ana)
        + (t(", zor işler: {zor}").format(zor=zor) if zor else "")
        + (t(", bilgisayar kullanımı: {pc}").format(pc=pc) if pc else "")
        + t(" · Kaydet ile uygulanır.")
    )


def light_mode_of(section: ProviderSection, alias: str | None) -> bool | None:
    """Modelin bekleyen (yoksa kayıtlı) `light_mode` değeri; okunamazsa None (Otomatik)."""
    try:
        models = section._raw().get("models")
    except (OSError, yaml.YAMLError):
        return None
    entry = models.get(alias) if isinstance(models, dict) else None
    value = entry.get("light_mode") if isinstance(entry, dict) else None
    return value if isinstance(value, bool) else None


def auto_light_of(section: ProviderSection, alias: str | None) -> bool | None:
    """Otomatik seçilirse kipin bu modelde açık olup olmayacağı; okunamazsa None."""
    try:
        raw = section._raw()
    except (OSError, yaml.YAMLError):
        return None
    models, endpoints = raw.get("models"), raw.get("endpoints") or {}
    entry = models.get(alias) if isinstance(models, dict) else None
    if not isinstance(entry, dict) or not isinstance(endpoints, dict):
        return None
    try:
        model = ModelConfig.model_validate({**entry, "light_mode": None})
        parsed = {k: EndpointConfig.model_validate(v) for k, v in endpoints.items()}
    except ValidationError:
        return None
    return light_mode_on(model, parsed)


def set_light_mode(section: ProviderSection) -> None:
    """Seçili modelin hafif kip değerini (Otomatik/Açık/Kapalı) bekletir (ADR 0092)."""
    alias = section._selected_alias()
    if alias is None:
        return
    try:
        raw = section._raw()
    except (OSError, yaml.YAMLError):
        section.status.setText(t("Ayarlar okunamadı."))
        return
    models = raw.get("models")
    entry = models.get(alias) if isinstance(models, dict) else None
    if not isinstance(entry, dict):
        section.status.setText(t("Ayarlar okunamadı."))
        return
    value = section.light_combo.currentData()
    pending = _next_pending(section)
    pending.light_modes[alias] = value if isinstance(value, bool) else None
    section._stage(pending)
    section.status.setText(t("Hafif model kipi değişti · Kaydet ile uygulanır."))
