# -*- mode: python ; coding: utf-8 -*-
"""Build from Windows x64 Python: python -m PyInstaller --clean -y JARVIS.spec

JARVIS 3.0: модели голоса/распознавания НЕ встраиваются в EXE — они скачиваются
при первом использовании в %APPDATA%\\JARVIS (voices, models). Браузер для
ChatGPT — установленный Edge/Chrome (или «python -m playwright install chromium»).
"""

from pathlib import Path
from PyInstaller.utils.hooks import collect_all, collect_data_files, copy_metadata

root = Path(SPECPATH)
icon = root / "jarvis.ico"
datas = [(str(icon), ".")] if icon.exists() else []
# Необязательные папки старой сборки 2.3 (встроенный Vosk) — только если есть.
for n in ["runtime", "ru", "licenses"]:
    if (root / n).exists():
        datas.append((str(root / n), n))
datas.append((str(root / "start.html"), "."))
binaries = []
hiddenimports = [
    "pyttsx3.drivers.sapi5",
    "comtypes.client",
    "win32com.client",
    "psutil",
    "sounddevice",
    "keyring.backends.Windows",
    "pycaw.pycaw",
]
for name in ("certifi", "edge_tts", "google.genai"):
    datas += collect_data_files(name)
for name in ("google-genai", "edge-tts"):
    datas += copy_metadata(name)
# Тяжёлые пакеты с нативными библиотеками и данными (espeak-ng, onnxruntime, ctranslate2, vosk, playwright).
for pkg in ("piper_tts", "onnxruntime", "vosk", "faster_whisper", "ctranslate2", "miniaudio", "soundfile", "playwright"):
    try:
        d, b, h = collect_all(pkg)
        datas += d
        binaries += b
        hiddenimports += h
    except Exception as exc:  # пакет не установлен — функция будет недоступна
        print("skip", pkg, exc)

a = Analysis(
    [str(root / "jarvis_app.py")],
    pathex=[str(root)],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    runtime_hooks=[],
    excludes=["pytest", "IPython", "matplotlib", "scipy", "torch", "tensorflow"],
    noarchive=False,
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name="JARVIS",
    debug=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    icon=str(icon) if icon.exists() else None,
)
