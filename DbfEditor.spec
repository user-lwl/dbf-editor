# -*- mode: python ; coding: utf-8 -*-
"""
PyInstaller 打包配置：生成单文件绿色版 DbfEditor.exe。

用法：python -m PyInstaller --noconfirm --clean DbfEditor.spec

版本资源文件放在 resources/ 下（不在 build/ 内），避免 --clean 清空构建目录时被一并删除。

@author user-lwl
@Date 2026-12-14 19:50
"""

import os

block_cipher = None

# 项目根目录取 spec 文件所在目录，保证从任意工作目录调用打包命令都能定位到源文件与资源
_ROOT = SPECPATH

a = Analysis(
    [os.path.join(_ROOT, "main.py")],
    pathex=[_ROOT],
    binaries=[],
    datas=[],
    hiddenimports=[
        "PyQt5.QtNetwork",
        "PyQt5.QtPrintSupport",
        "openpyxl",
        "et_xmlfile",
    ],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    # 排除未使用的重型模块，控制体积
    excludes=[
        "tkinter",
        "numpy",
        "pandas",
        "matplotlib",
        "scipy",
        "PIL",
        "IPython",
        "pytest",
        "PyQt5.QtWebEngineWidgets",
        "PyQt5.QtWebEngineCore",
        "PyQt5.QtWebEngine",
        "PyQt5.QtQuick",
        "PyQt5.QtQml",
        "PyQt5.Qt3DCore",
        "PyQt5.Qt3DRender",
        "PyQt5.QtMultimedia",
        "PyQt5.QtMultimediaWidgets",
        "PyQt5.QtBluetooth",
        "PyQt5.QtNfc",
        "PyQt5.QtDesigner",
        "PyQt5.QtHelp",
        "PyQt5.QtTest",
        "PyQt5.QtXmlPatterns",
        "PyQt5.QtSensors",
        "PyQt5.QtSerialPort",
        "PyQt5.QtPositioning",
        "PyQt5.QtLocation",
        "PyQt5.QtSql",
        "PyQt5.QtDBus",
    ],
    noarchive=False,
)

pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.zipfiles,
    a.datas,
    [],
    name="DbfEditor",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=os.path.join(_ROOT, "resources", "app.ico"),
    version=os.path.join(_ROOT, "resources", "version_info.txt"),
)
