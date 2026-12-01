# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller 打包配置 - 在 Windows 上运行 build_windows.bat 生成 exe"""
import sys
from pathlib import Path

from PyInstaller.utils.hooks import collect_data_files, collect_submodules

ROOT = Path(SPECPATH).parent
BACKEND = ROOT / "backend"
FRONTEND_DIST = ROOT / "frontend" / "dist"

block_cipher = None

# 打包数据文件
datas = [
    (str(FRONTEND_DIST), "frontend/dist"),
    (str(BACKEND / "app"), "backend/app"),
    (str(BACKEND / "seed.py"), "backend"),
    (str(ROOT / "packaging" / "icon.ico"), "."),
]

# 隐式导入
hiddenimports = [
    "uvicorn",
    "uvicorn.logging",
    "uvicorn.server",
    "uvicorn.config",
    "uvicorn.loops",
    "uvicorn.loops.auto",
    "uvicorn.loops.asyncio",
    "uvicorn.protocols",
    "uvicorn.protocols.http",
    "uvicorn.protocols.http.auto",
    "uvicorn.protocols.http.h11_impl",
    "uvicorn.protocols.http.httptools_impl",
    "uvicorn.protocols.websockets",
    "uvicorn.protocols.websockets.auto",
    "uvicorn.protocols.websockets.wsproto_impl",
    "uvicorn.lifespan",
    "uvicorn.lifespan.on",
    "uvicorn.lifespan.off",
    "fastapi",
    "starlette",
    "starlette.routing",
    "starlette.responses",
    "starlette.staticfiles",
    "starlette.middleware",
    "starlette.middleware.cors",
    "sqlalchemy",
    "sqlalchemy.sql.default_comparator",
    "pydantic",
    "pydantic.deprecated",
    "pydantic.deprecated.decorator",
    "jose",
    "jose.jwt",
    "passlib",
    "passlib.handlers",
    "passlib.handlers.bcrypt",
    "bcrypt",
    "multipart",
    "email_validator",
    "app",
    "app.main",
    "app.database",
    "app.models",
    "app.schemas",
    "app.auth",
    "app.paths",
    "app.typing_utils",
    "app.import_utils",
    "app.routers",
    "app.routers.auth",
    "app.routers.users",
    "app.routers.exams",
    "app.routers.stats",
    "app.routers.typing",
    "app.permissions",
    "app.routers.classes",
    "app.routers.export_data",
    "app.routers.import_data",
    "app.routers.presence",
    "h11",
    "httptools",
    "anyio",
    "anyio._backends",
    "anyio._backends._asyncio",
    "sniffio",
    "click",
    "openpyxl",
    "tkinter",
    "tkinter.ttk",
    "tkinter.messagebox",
    "zoneinfo",
    "app.timeutil",
    "app.sync_pack",
    "app.license_check",
    "app.routers.license",
    "cryptography",
    "cryptography.hazmat.primitives.asymmetric.ed25519",
]
try:
    hiddenimports += collect_submodules("cryptography")
except ImportError as exc:
    raise SystemExit("未安装 cryptography。请先安装 backend/requirements.txt 再打包。") from exc

# Windows 没有系统 IANA 时区库。zoneinfo 运行时用 importlib.resources 按字符串
# 读取 tzdata 里的数据文件，PyInstaller 跟踪不到这些隐式导入，必须显式收集。
tzdata_datas = collect_data_files("tzdata")
if not any(src.replace("\\", "/").endswith("Asia/Shanghai") for src, _dest in tzdata_datas):
    raise SystemExit(
        "未找到 tzdata 的 Asia/Shanghai 数据文件。请先安装 backend/requirements.txt 再打包。"
    )
datas += tzdata_datas
hiddenimports += collect_submodules("tzdata")

a = Analysis(
    [str(ROOT / "packaging" / "launcher.py")],
    pathex=[str(BACKEND), str(ROOT / "packaging")],
    binaries=[],
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["matplotlib", "numpy", "pandas", "scipy", "PIL"],
    win_no_prefer_redirects=False,
    win_private_assemblies=False,
    cipher=block_cipher,
    noarchive=False,
)

pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="ExamSystem",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    # 压缩后的 exe 再拉起自身 --serve，UPX 解压可能在启动完成前死锁
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=str(ROOT / "packaging" / "icon.ico"),
)

coll = COLLECT(
    exe,
    a.binaries,
    a.zipfiles,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="ExamSystem",
)
