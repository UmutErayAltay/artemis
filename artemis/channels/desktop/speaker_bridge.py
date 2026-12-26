"""DesktopBridge için ses izi (ADR 0107) eşgüdümü."""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from artemis.channels.desktop.bridge import DesktopBridge


def reset_speaker_print(bridge: DesktopBridge) -> bool:
    """Çalışan ses denetleyicisindeki bellek içi ses izini sıfırlar (GUI thread'i)."""
    loop = bridge._loop
    if loop is None or not bridge.voice_active:
        return False
    try:
        loop.call_soon_threadsafe(_reset_on_worker, bridge)
    except RuntimeError:
        return False
    return True


def _reset_on_worker(bridge: DesktopBridge) -> None:
    controller = bridge._voice_controller
    if controller is not None:
        controller.reset_speaker_print()
