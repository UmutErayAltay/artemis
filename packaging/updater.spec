# -*- mode: python ; coding: utf-8 -*-
"""Bağımsız fark güncelleyicisi (ADR 0094): tek dosya, yalnız standart kütüphane.

Tek dosya olması gerekir: uygulama onu kurulum klasörünün dışına kopyalayıp çalıştırır, çünkü
güncelleyici değiştirdiği klasörün içinden çalışamaz.
"""

from pathlib import Path

ROOT = Path(SPECPATH).resolve().parent

a = Analysis(
    [str(ROOT / "artemis" / "updater_main.py")],
    pathex=[str(ROOT)],
    binaries=[],
    datas=[],
    hiddenimports=[],
    hookspath=[],
    runtime_hooks=[],
    excludes=["tkinter", "unittest", "pydoc", "PySide6", "httpx", "pydantic", "numpy"],
    noarchive=False,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name="artemis-updater",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)
