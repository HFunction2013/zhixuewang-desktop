# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec: one-file windowed executable for Windows (x64)."""

import os

from PyInstaller.utils.hooks import collect_all

ROOT = os.path.abspath(os.getcwd())
SRC = os.path.join(ROOT, "src")

pw_datas, pw_binaries, pw_hidden = collect_all("playwright")
wv_datas, wv_binaries, wv_hidden = collect_all("webview")
pn_datas, pn_binaries, pn_hidden = collect_all("pythonnet")
cl_datas, cl_binaries, cl_hidden = collect_all("clr_loader")

web_datas = [(os.path.join(SRC, "zhixue_scores", "web"), os.path.join("zhixue_scores", "web"))]

hiddenimports = pw_hidden + wv_hidden + pn_hidden + cl_hidden + [
    "webview.platforms.edgechromium",
    "webview.platforms.winforms",
    "clr",
    "pythonnet",
    "clr_loader",
]

a = Analysis(
    [os.path.join(ROOT, "packaging", "launcher.py")],
    pathex=[SRC],
    binaries=pw_binaries + wv_binaries + pn_binaries + cl_binaries,
    datas=pw_datas + wv_datas + pn_datas + cl_datas + web_datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["tkinter", "matplotlib", "numpy", "PIL", "pytest"],
    noarchive=False,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name="ZhixueScores",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    icon=os.path.join(ROOT, "packaging", "icon.ico"),
)