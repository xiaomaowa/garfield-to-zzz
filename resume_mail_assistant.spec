# PyInstaller 打包配置（Windows 上由 BUILD_WINDOWS.cmd 调用）
# onedir 模式（EXE exclude_binaries + COLLECT）：生成 dist/GarfieldToZZZ/
# 免安装版目录，主程序 GarfieldToZZZ.exe。不用 onefile，启动更快、杀软误报更少。
import sys
from pathlib import Path

from PyInstaller.utils.hooks import collect_data_files, collect_submodules

ROOT = Path(SPECPATH)

datas = [(str(ROOT / "assets" / name), "assets")
         for name in ("icon.png", "arrow-down.png", "check.png")]
# rapidocr 自带 OCR 模型文件，必须一起打包
datas += collect_data_files("rapidocr")
datas += collect_data_files("onnxruntime")

hiddenimports = []
hiddenimports += collect_submodules("rapidocr")
hiddenimports += [
    "keyring.backends.Windows",
    "win32ctypes.core",
    "fitz",
    "docx",
]

a = Analysis(
    [str(ROOT / "run_app.py")],
    pathex=[str(ROOT / "src")],
    binaries=[],
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    runtime_hooks=[],
    excludes=["tkinter"],
    noarchive=False,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="GarfieldToZZZ",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,  # 窗口程序，不弹黑框；日志写到数据目录 logs/app.log
    version=str(ROOT / "version_info.txt") if sys.platform.startswith("win") else None,
    icon=str(ROOT / "assets" / "icon.ico"),
)
coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    name="GarfieldToZZZ",
)
