"""#112 T2 BB6: kabul betiği (0062) kullanıcının panosunu geri yazar; okunamadıysa boşaltmaz.
Sahte pano ve sahte süreç kullanır; gerçek pano/Notepad yok."""

from __future__ import annotations

from typing import Any

import pytest

from scripts import kabul_0062_secili_metin as kabul


class _FakeProc:
    pid = 1

    def terminate(self) -> None: ...

    def wait(self, timeout: float | None = None) -> int:
        return 0


class _FakeSel:
    def __init__(self, read: Any) -> None:
        self._read = read
        self.written: list[str] = []

    def read_clipboard(self) -> str:
        if isinstance(self._read, Exception):
            raise self._read
        return self._read

    def write_clipboard(self, text: str) -> bool:
        self.written.append(text)
        return True


def _run(monkeypatch: pytest.MonkeyPatch, tmp_path: Any, sel: _FakeSel) -> None:
    monkeypatch.setattr(kabul, "windows_backend", lambda: object())
    monkeypatch.setattr(kabul, "windows_selection_backend", lambda _b: sel)
    monkeypatch.setattr(kabul.subprocess, "Popen", lambda *a, **k: _FakeProc())
    # Notepad hiç odaklanmaz: maddeler FAIL döner, pano yalnız en sondaki geri yazımla değişir.
    monkeypatch.setattr(kabul, "_wait_notepad_foreground", lambda *a, **k: None)
    kabul._masaustu_checks(tmp_path)


def test_original_clipboard_is_written_back(monkeypatch: pytest.MonkeyPatch, tmp_path: Any) -> None:
    sel = _FakeSel("KULLANICI PANOSU")
    _run(monkeypatch, tmp_path, sel)
    assert sel.written == ["KULLANICI PANOSU"]


def test_unreadable_clipboard_is_not_overwritten(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Any
) -> None:
    sel = _FakeSel(OSError("pano kilitli"))
    _run(monkeypatch, tmp_path, sel)
    assert sel.written == []
