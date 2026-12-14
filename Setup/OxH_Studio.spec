# -*- mode: python ; coding: utf-8 -*-
"""
OxH Studio 무설치 포터블(--onedir) PyInstaller 빌드 스펙
실행 방법: Setup/01. 포터블_EXE_빌드.bat 또는 Setup/build_portable.ps1
"""
import os
from pathlib import Path

SPEC_DIR = Path(SPECPATH).resolve()
ROOT_DIR = SPEC_DIR.parent

# 아이콘 파일이 루트에 존재하면 자동 적용
_icon_candidates = [
    ROOT_DIR / "oxh_pp_icon_v0.2.ico",
    ROOT_DIR / "Setup" / "oxh_pp_icon_v0.2.ico",
]
ICON_PATH = next((str(p) for p in _icon_candidates if p.is_file()), None)

# _internal/ 내부로 번들링할 데이터 (core/db.py가 Path(__file__).parent / "migrations"로 읽음)
datas = [
    (str(ROOT_DIR / "core" / "migrations"), os.path.join("core", "migrations")),
]

# 외부 scripts/*.py(runpy) 및 동적 임포트 누락 방지용 hiddenimports
hiddenimports = [
    # 웹 서버 (FastAPI / Uvicorn)
    "uvicorn.logging",
    "uvicorn.loops",
    "uvicorn.loops.auto",
    "uvicorn.protocols",
    "uvicorn.protocols.http",
    "uvicorn.protocols.http.auto",
    "uvicorn.protocols.http.h11_impl",
    "uvicorn.protocols.websockets",
    "uvicorn.protocols.websockets.auto",
    "uvicorn.lifespan",
    "uvicorn.lifespan.on",
    "multipart",
    "python_multipart",
    # OxH Studio 내부 모듈 및 스크립트 의존 모듈
    "app",
    "compliance_manager",
    "workspace_resolver",
    "mcp_server",
    "core",
    "core.db",
    "core.sheet_map",
    "core.validators.save_validator",
    "core.services.catalog_service",
    "core.services.competitor_service",
    "core.services.data_cleanup_service",
    "core.services.excel_io",
    "core.services.export_service",
    "core.services.health_service",
    "core.services.mcp_service",
    "core.services.migration_service",
    "core.services.project_service",
    "core.services.reference_service",
    "core.services.rfp_judge_service",
    "core.services.snapshot_service",
    "core.services.storyboard_design_service",
    "core.services.sync_service",
    "core.services.taxonomy_service",
    "core.services.triage_service",
    # 외부 scripts/ 전용 라이브러리
    "openpyxl",
    "pptx",
    "PIL",
    "PIL.Image",
    "lxml",
    "lxml.etree",
    "pypdf",
    "win32com",
    "win32com.client",
    "pythoncom",
    "pywintypes",
]

# 선택 패키지(requirements-optional.txt)가 빌드 PC에 설치되어 있으면 자동으로 함께 번들링
for _opt_mod in ("docx", "pdfplumber", "fitz"):
    try:
        __import__(_opt_mod)
        hiddenimports.append(_opt_mod)
    except Exception:
        pass

a = Analysis(
    [str(ROOT_DIR / "Launcher.py")],
    pathex=[str(ROOT_DIR)],
    binaries=[],
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[
        "tkinter",
        "matplotlib",
        "scipy",
        "pytest",
        "IPython",
        "notebook",
    ],
    noarchive=False,
    optimize=0,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="OxH_Studio",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=os.environ.get("OXH_BUILD_NOCONSOLE", "0") != "1",
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=ICON_PATH,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="OxH_Studio",
)
