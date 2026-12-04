# -*- mode: python ; coding: utf-8 -*-
from PyInstaller.utils.hooks import collect_all

datas = [("kdproxy/static", "kdproxy/static")]
hiddenimports = ["uvicorn", "uvicorn.logging", "uvicorn.loops", "uvicorn.loops.auto",
                 "uvicorn.protocols", "uvicorn.protocols.http", "uvicorn.protocols.http.auto",
                 "uvicorn.lifespan", "uvicorn.lifespan.on",
                 "fastapi", "starlette", "httpx", "httpcore", "h11", "anyio", "sniffio"]

for pkg in ("uvicorn", "httpx", "httpcore", "anyio", "h11"):
    d, b, h = collect_all(pkg)
    datas += d
    hiddenimports += h

a = Analysis(
    ["main.py"],
    pathex=["."],
    binaries=[],
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    runtime_hooks=[],
    excludes=["tkinter", "pytest", "numpy", "PIL"],
    noarchive=False,
)
pyz = PYZ(a.pure, a.zipped_data)
exe = EXE(
    pyz, a.scripts, a.binaries, a.zipfiles, a.datas, [],
    name="kuaidui-proxy",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=True,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)
