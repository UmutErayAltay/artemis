# -*- mode: python ; coding: utf-8 -*-
"""EMA ses motoru yan süreç PyInstaller reçetesi (ADR 0091)."""

import importlib.metadata
from pathlib import Path

from PyInstaller.utils.hooks import collect_all

ROOT = Path(SPECPATH).resolve().parent

datas = []
binaries = []
hiddenimports = []

for _pkg in ("ema_lightning", "normalizer_tr", "torch", "huggingface_hub", "numpy"):
    try:
        _datas, _binaries, _hidden = collect_all(_pkg)
    except ImportError:
        continue
    datas += _datas
    binaries += _binaries
    hiddenimports += _hidden

# Üçüncü taraf lisans metinleri eklenti klasöründeki `licenses/` altına yerleştirilir.
_LICENSE_TARGETS = (
    ("ema-lightning", "licenses/LICENSE", "ema-lightning-LICENSE.txt"),
    ("normalizer-tr", "licenses/LICENSE-PROJECT", "normalizer-tr-LICENSE.txt"),
    ("normalizer-tr", "licenses/THIRD_PARTY_NOTICES-PROJECT.md", "normalizer-tr-THIRD_PARTY_NOTICES.md"),
    ("torch", "licenses/LICENSE", "torch-LICENSE.txt"),
)
for _dist_name, _suffix, _dest_name in _LICENSE_TARGETS:
    try:
        _dist_files = importlib.metadata.files(_dist_name) or []
    except importlib.metadata.PackageNotFoundError:
        continue
    for _rel in _dist_files:
        _rel_posix = str(_rel).replace("\\", "/")
        if _rel_posix.endswith(_suffix):
            _src = Path(str(_rel.locate()))
            if _src.is_file():
                _staged = ROOT / "build" / "ema_licenses" / _dest_name
                _staged.parent.mkdir(parents=True, exist_ok=True)
                _staged.write_bytes(_src.read_bytes())
                datas.append((str(_staged), "licenses"))
            break

excludes = [
    "PySide6",
    "shiboken6",
    "faster_whisper",
    "ctranslate2",
    "onnxruntime",
    "piper",
    "piper_tts",
    "sounddevice",
    "webrtcvad",
    "livekit",
    "edge_tts",
    "playwright",
    "pyarrow",
    "fastembed",
    "sherpa_onnx",
    "tests",
    "pytest",
    "mypy",
    "ruff",
    "tkinter",
    "matplotlib",
    "scipy",
]

a = Analysis(
    [str(ROOT / "packaging" / "ema_sidecar_entry.py")],
    pathex=[str(ROOT)],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=excludes,
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="artemis-ema",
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

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="artemis-ema",
)
