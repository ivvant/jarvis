# -*- mode: python ; coding: utf-8 -*-
"""Build from Windows x64 Python: python -m PyInstaller --clean -y JARVIS.spec"""

from pathlib import Path
from PyInstaller.utils.hooks import collect_data_files, copy_metadata

root = Path(SPECPATH)
icon = root / "jarvis.ico"
datas = [(str(icon), ".")] if icon.exists() else []
datas += [(str(root / n),n) for n in ['runtime','ru','licenses']]+[(str(root/'start.html'),'.')]
for name in ("certifi", "edge_tts", "google.genai"):
    datas += collect_data_files(name)
for name in ("google-genai", "edge-tts"):
    datas += copy_metadata(name)
a = Analysis(
    [str(root / "jarvis_app.py")],
    pathex=[str(root)],
    binaries=[],
    datas=datas,
    hiddenimports=[
        "pyttsx3.drivers.sapi5",
        "comtypes.client",
        "win32com.client",
        "psutil",
        "sounddevice",
    ],
    hookspath=[],
    runtime_hooks=[],
    excludes=["numpy", "pytest", "IPython", "matplotlib", "scipy"],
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
