# -*- coding: utf-8 -*-
"""
OxH Studio · Engineered by odt.
File: app_v0.3.py (app.py 통째 교체본 — 네이티브 [10. 보안 컴플라이언스 DB] 통합 + 캐시 방지 + 파일명 자동탐색)
Version: v0.3
"""

import asyncio
import os
import shutil
import subprocess
import sys
import tempfile
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional
from urllib.parse import quote

from fastapi import FastAPI, File, Form, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse, PlainTextResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

import compliance_manager as _cm_static
from core import db as coredb
from core import sheet_map as sm
from core.services import (
    catalog_service,
    competitor_service,
    data_cleanup_service,
    export_service,
    health_service,
    mcp_service,
    project_service,
    reference_service,
    rfp_judge_service,
    snapshot_service,
    storyboard_design_service,
    sync_service,
    taxonomy_service,
)
from core.validators.save_validator import ValidationError
from workspace_resolver import (
    ensure_workspace_subdirs,
    find_master_db_file,
    get_code_dir,
    get_target_dirs,
    get_workspace_dir,
    is_subpath,
    safe_rel_display,
)

app = FastAPI(title="OxH Studio · Engineered by odt.")

CODE_DIR = get_code_dir()
WORKSPACE_DIR = ensure_workspace_subdirs(get_workspace_dir(CODE_DIR))
BASE_DIR = CODE_DIR  # 하위 호환용 별칭 (코드·web_ui·README 기준)

os.environ.setdefault("OXH_DATA_DIR", str(WORKSPACE_DIR))

TARGET_DIRS = get_target_dirs(CODE_DIR, WORKSPACE_DIR)
TARGET_DIRS["scripts"].mkdir(parents=True, exist_ok=True)
COMPLIANCE_RAW_DIR = WORKSPACE_DIR / "04_컴플라이언스_원본"
COMPLIANCE_RAW_DIR.mkdir(parents=True, exist_ok=True)

ALLOWED_SCRIPTS = {
    "export_diagrams_com.py",
    "import_assets.py",
    "export_ai_extract.py",
    "build_proposal.py",
    "check_final.py",
    "auto_seed_func_db.py",
    "harvest_spec_skeleton.py",
    "export_ref_excel.py",
    "build_compliance_index.py",
}

WEB_UI_DIR = BASE_DIR / "web_ui"
WEB_UI_DIR.mkdir(exist_ok=True)

app.mount("/static", StaticFiles(directory=str(WEB_UI_DIR)), name="static")
app.mount("/assets-preview", StaticFiles(directory=str(TARGET_DIRS["auto_images"])), name="assets_preview")


@contextmanager
def _db_conn():
    """SQLite SSoT 연결 컨텍스트 (OXH_DB_FILE 환경변수 지원)."""
    conn = coredb.connect()
    try:
        yield conn
    finally:
        conn.close()


# =====================================================================
# [10. 보안 컴플라이언스 DB] 매니저 (고정 파일명 compliance_manager.py 정적 임포트)
# =====================================================================
def _load_compliance_manager_instance():
    return _cm_static, _cm_static.ComplianceManager(data_root=str(WORKSPACE_DIR))


_cm_mod, _comp_mgr = _load_compliance_manager_instance()


def _get_comp_mgr():
    global _cm_mod, _comp_mgr
    if _comp_mgr is None:
        _cm_mod, _comp_mgr = _load_compliance_manager_instance()
    return _cm_mod, _comp_mgr


class ComplianceUpsertRequest(BaseModel):
    comp_id: Optional[str] = ""
    control_code: str = Field(..., description="원문 조항/통제 코드")
    title: str = Field(..., description="조항 또는 통제 항목명")
    domain: str = Field(default="① 공공 망분리·N2SF")
    product_tags: List[str] = Field(default_factory=list)
    match_type: str = Field(default="직접근거")
    verbatim_text: str = Field(..., description="요약·변형 없는 원문")
    analysis_point: Optional[str] = Field(default="")
    location: Optional[str] = Field(default="보안 컴플라이언스 정리")
    doc_name: Optional[str] = Field(default="")
    pub_ym: Optional[str] = Field(default="")
    page: Optional[str] = Field(default="")
    section: Optional[str] = Field(default="")
    source_line: Optional[str] = Field(default="")


class ExportMarkdownRequest(BaseModel):
    comp_ids: Optional[List[str]] = None
    keyword: Optional[str] = ""
    domains: Optional[List[str]] = None
    products: Optional[List[str]] = None
    include_similar: bool = True
    doc_title: str = "보안 컴플라이언스 근거 정리"
    version: str = "v0.1"


@app.get("/api/compliance/meta")
async def api_compliance_meta():
    cm_mod, mgr = _get_comp_mgr()
    if hasattr(mgr, "get_stats"):
        stats = mgr.get_stats()
        total_cnt = stats["total_count"]
        direct_cnt = stats["direct_count"]
        sim_cnt = stats["similar_count"]
    else:
        items = mgr.load_items()
        total_cnt = len(items)
        direct_cnt = sum(1 for x in items if x.get("match_type") != "(유사)")
        sim_cnt = total_cnt - direct_cnt
    return {
        "version": getattr(cm_mod, "MODULE_VERSION", "v0.4"),
        "db_path": str(mgr.db_path),
        "pdf_dir": str(mgr.data_dir),
        "total_count": total_cnt,
        "direct_count": direct_cnt,
        "similar_count": sim_cnt,
        "domains": cm_mod.COMPLIANCE_DOMAINS,
        "product_tags": cm_mod.PRODUCT_TAGS,
    }


@app.get("/api/compliance/search")
async def api_compliance_search(
    q: str = Query(default=""),
    domains: Optional[str] = Query(default=""),
    products: Optional[str] = Query(default=""),
    include_similar: bool = Query(default=True),
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=100, ge=1, le=500),
    light: bool = Query(default=True),
):
    _, mgr = _get_comp_mgr()
    dom_list = [d.strip() for d in domains.split(",") if d.strip()] if domains else None
    prod_list = [p.strip() for p in products.split(",") if p.strip()] if products else None

    if hasattr(mgr, "search_items_paged"):
        return mgr.search_items_paged(
            keyword=q,
            domains=dom_list,
            products=prod_list,
            include_similar=include_similar,
            offset=offset,
            limit=limit,
            light=light,
        )

    # 구버전 매니저 폴백
    results = mgr.search_items(
        keyword=q,
        domains=dom_list,
        products=prod_list,
        include_similar=include_similar,
    )
    sliced = results[offset : offset + limit]
    return {
        "total_matched": len(results),
        "offset": offset,
        "limit": limit,
        "count": len(sliced),
        "items": sliced,
    }


@app.get("/api/compliance/item/{comp_id}")
async def api_compliance_get_item(comp_id: str):
    _, mgr = _get_comp_mgr()
    if hasattr(mgr, "get_item_by_id"):
        found = mgr.get_item_by_id(comp_id)
    else:
        found = next((x for x in mgr.load_items() if x.get("comp_id") == comp_id), None)
    if not found:
        raise HTTPException(status_code=404, detail=f"항목을 찾을 수 없습니다: {comp_id}")
    return {"item": found}


@app.post("/api/compliance/item")
async def api_compliance_upsert(req: ComplianceUpsertRequest):
    _, mgr = _get_comp_mgr()
    payload = req.model_dump() if hasattr(req, "model_dump") else req.dict()
    saved = mgr.upsert_item(payload)
    return {"status": "ok", "item": saved, "total_count": len(mgr.load_items())}


@app.delete("/api/compliance/item/{comp_id}")
async def api_compliance_delete(comp_id: str):
    _, mgr = _get_comp_mgr()
    if not mgr.delete_item(comp_id):
        raise HTTPException(status_code=404, detail=f"항목을 찾을 수 없습니다: {comp_id}")
    return {"status": "deleted", "comp_id": comp_id, "total_count": len(mgr.load_items())}


@app.post("/api/compliance/export-md")
async def api_compliance_export_md(req: ExportMarkdownRequest):
    _, mgr = _get_comp_mgr()
    if req.comp_ids:
        id_set = set(req.comp_ids)
        target_items = [x for x in mgr.load_items() if x.get("comp_id") in id_set]
    else:
        target_items = mgr.search_items(
            keyword=req.keyword or "",
            domains=req.domains,
            products=req.products,
            include_similar=req.include_similar,
        )
    md_content = mgr.export_notion_markdown(
        items=target_items,
        doc_title=req.doc_title,
        version=req.version,
    )
    ts = datetime.now().strftime("%Y%m%d_%H%M")
    filename = f"compliance_notion_export_{ts}_{req.version}.md"
    headers = {
        "Content-Disposition": f'attachment; filename="{filename}"',
        "Content-Type": "text/markdown; charset=utf-8",
    }
    return PlainTextResponse(content=md_content, headers=headers)


@app.post("/api/compliance/reindex-stream")
async def api_compliance_reindex_stream(keywords: str = Query(default="")):
    """scripts/build_compliance_index.py (고정 파일명)를 실행해 로컬 PDF를 색인합니다."""
    script_path = TARGET_DIRS["scripts"] / "build_compliance_index.py"
    if not script_path.is_file():
        raise HTTPException(
            status_code=404,
            detail="scripts/ 폴더에서 build_compliance_index.py 파일을 찾을 수 없습니다.",
        )
    cmd = _build_script_command(script_path)
    if keywords.strip():
        cmd.extend(["--keywords", keywords.strip()])

    async def event_generator():
        env = os.environ.copy()
        env["PYTHONIOENCODING"] = "utf-8"
        env["PYTHONUTF8"] = "1"
        env["PYTHONUNBUFFERED"] = "1"
        env["OXH_DATA_DIR"] = str(WORKSPACE_DIR)
        popen_kwargs: Dict[str, Any] = {
            "cwd": str(BASE_DIR),
            "stdout": subprocess.PIPE,
            "stderr": subprocess.STDOUT,
            "stdin": subprocess.DEVNULL,
            "text": True,
            "encoding": "utf-8",
            "errors": "replace",
            "env": env,
        }
        if os.name == "nt":
            popen_kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW

        proc = subprocess.Popen(cmd, **popen_kwargs)
        assert proc.stdout is not None
        for line in proc.stdout:
            yield line
            await asyncio.sleep(0.005)
        rc = proc.wait()
        if _comp_mgr is not None and hasattr(_comp_mgr, "_invalidate_cache"):
            _comp_mgr._invalidate_cache()
        yield f"\n[색인 종료 코드: {rc}]\n"

    return StreamingResponse(event_generator(), media_type="text/plain; charset=utf-8")


# =====================================================================
# 기존 OxH Studio 대시보드 및 1~9번 탭 API (100% 보존)
# =====================================================================
class RunScriptRequest(BaseModel):
    task_id: str
    script_name: str
    extra_args: Optional[List[str]] = None


class DbUpsertRequest(BaseModel):
    record: Dict[str, Any]
    sync_asset: bool = False


class BulkTsvRequest(BaseModel):
    tsv_text: str
    replace_all: bool = False


class ProjectConfigRequest(BaseModel):
    config: Dict[str, Any]


class RegisterMissingFuncsRequest(BaseModel):
    items: List[Dict[str, Any]]


class ExportHrPptxRequest(BaseModel):
    hr_ids: List[str]


class CreateProjectRequest(BaseModel):
    name: str
    client_name: Optional[str] = ""
    target_product: Optional[str] = "SecureGate V4.0"
    page_format: Optional[str] = "세로 A4"


class SwitchProjectRequest(BaseModel):
    project_code: str


class ProjectStatusRequest(BaseModel):
    status: str


class FeatureOverrideRequest(BaseModel):
    feature_code: str
    fields: Dict[str, Any]


class PromoteFeatureRequest(BaseModel):
    new_code: Optional[str] = None


class SyncExportRequest(BaseModel):
    scope: str = "all"
    project_code: Optional[str] = None


class SyncApplyRisksRequest(BaseModel):
    items: List[Dict[str, Any]]
    project_code: Optional[str] = None


class SyncRollbackRequest(BaseModel):
    backup_file: str


class CertificationUpsertRequest(BaseModel):
    code: str
    name: str
    issuer: Optional[str] = None
    cert_number: Optional[str] = None
    issued_at: Optional[str] = None
    valid_until: Optional[str] = None
    asset_code: Optional[str] = None
    product_code: Optional[str] = None
    status: Optional[str] = "verified"
    note: Optional[str] = None


class JudgeItemsRequest(BaseModel):
    items: List[Dict[str, Any]]


class UpdateJudgmentRequest(BaseModel):
    final_decision: Optional[str] = None
    selected_feature_code: Optional[str] = None
    reviewer_note: Optional[str] = None
    project_code: Optional[str] = None


@app.get("/")
@app.get("/index.html")
async def serve_dashboard():
    index_file = WEB_UI_DIR / "index.html"
    if not index_file.exists():
        return {"error": "web_ui/index.html 파일이 없습니다. (OxH Studio · Engineered by odt.)"}
    return FileResponse(
        str(index_file),
        headers={"Cache-Control": "no-store, no-cache, must-revalidate, max-age=0"},
    )


@app.get("/api/status")
async def get_workspace_status():
    status_data = {}
    all_dirs = {**TARGET_DIRS, "compliance_raw": COMPLIANCE_RAW_DIR}
    for key, path in all_dirs.items():
        exists = path.exists()
        file_count = sum(1 for f in path.rglob("*") if f.is_file() and not f.name.startswith("~$")) if exists else 0
        status_data[key] = {
            "name": path.name,
            "exists": exists,
            "file_count": file_count,
            "path": str(path),
        }

    scripts_dir = TARGET_DIRS["scripts"]
    installed_scripts = [f.name for f in scripts_dir.glob("*.py")] if scripts_dir.exists() else []

    return {
        "base_dir": str(WORKSPACE_DIR),
        "code_dir": str(CODE_DIR),
        "workspace_dir": str(WORKSPACE_DIR),
        "directories": status_data,
        "scripts": sorted(installed_scripts),
    }


@app.get("/api/readme")
async def get_readme_guide():
    candidates = [
        TARGET_DIRS["prompts"] / "README_운영가이드.md",
        TARGET_DIRS["prompts"] / "README_운영가이드.txt",
        BASE_DIR / "README_운영가이드.txt",
        BASE_DIR / "README.md",
    ]
    readme_path = next((p for p in candidates if p.is_file()), None)
    if readme_path is None:
        return PlainTextResponse("prompts/README_운영가이드.md 또는 README.md 파일이 없습니다.")
    for enc in ("utf-8", "cp949"):
        try:
            return PlainTextResponse(readme_path.read_text(encoding=enc))
        except UnicodeDecodeError:
            continue
    return PlainTextResponse(readme_path.read_text(encoding="utf-8", errors="replace"))


@app.get("/api/files/{folder_key}")
async def list_directory_files(folder_key: str, ext_filter: Optional[str] = None, root_only: bool = False):
    if folder_key not in TARGET_DIRS:
        raise HTTPException(status_code=400, detail="유효하지 않은 폴더 키입니다.")

    target_dir = TARGET_DIRS[folder_key]
    iterator = target_dir.iterdir() if root_only else target_dir.rglob("*")
    allowed_exts = {e.strip().lower() for e in ext_filter.split(",")} if ext_filter else None

    files_info = []
    for f in sorted(iterator, key=lambda x: x.stat().st_mtime if x.exists() else 0, reverse=True):
        if f.is_file() and not f.name.startswith("~$"):
            ext = f.suffix.lower()
            if allowed_exts and ext not in allowed_exts:
                continue
            rel_path = f.relative_to(target_dir).as_posix()
            is_image = ext in {".png", ".jpg", ".jpeg", ".webp", ".gif"}
            files_info.append({
                "name": f.name,
                "rel_path": rel_path,
                "size_kb": round(f.stat().st_size / 1024, 1),
                "mtime": f.stat().st_mtime,
                "ext": ext,
                "is_image": is_image,
                "preview_url": f"/assets-preview/{quote(rel_path)}" if (folder_key == "auto_images" and is_image) else None,
                "download_url": f"/api/download/{folder_key}?rel_path={quote(rel_path)}",
            })

    return {"folder": target_dir.name, "files": files_info}


@app.get("/api/download/{folder_key}")
async def download_workspace_file(folder_key: str, rel_path: str):
    if folder_key not in TARGET_DIRS:
        raise HTTPException(status_code=400, detail="허용되지 않은 폴더입니다.")
    base = Path(os.path.abspath(str(TARGET_DIRS[folder_key])))
    full_path = Path(os.path.abspath(str(base / rel_path)))
    if not is_subpath(full_path, base) or not full_path.is_file():
        raise HTTPException(status_code=404, detail=f"파일을 찾을 수 없습니다: {rel_path}")
    return FileResponse(str(full_path), filename=full_path.name)


@app.post("/api/upload/{folder_key}")
async def upload_asset_file(
    folder_key: str,
    file: UploadFile = File(...),
    asset_code: Optional[str] = Form(None),
    asset_type: Optional[str] = Form("UI"),
    used_by: Optional[str] = Form(None),
    valid_until: Optional[str] = Form(None),
    create_new_func: Optional[str] = Form("false"),
    new_func_title: Optional[str] = Form(None),
    new_func_msg: Optional[str] = Form(None),
):
    if folder_key not in {"design_src", "auto_images", "output"}:
        raise HTTPException(status_code=400, detail="업로드가 허용되지 않은 폴더입니다.")

    orig_name = Path(file.filename).name
    orig_ext = Path(orig_name).suffix.lower() or ".png"

    if folder_key in {"design_src", "output"}:
        save_path = TARGET_DIRS[folder_key] / orig_name
        with save_path.open("wb") as buffer:
            shutil.copyfileobj(file.file, buffer)
        return {"status": "uploaded", "saved_to": safe_rel_display(save_path, WORKSPACE_DIR), "filename": orig_name}

    clean_type = (asset_type or "UI").strip().upper()
    sub_dir = TARGET_DIRS["auto_images"] / clean_type
    sub_dir.mkdir(parents=True, exist_ok=True)

    code_clean = Path(asset_code.strip()).stem if (asset_code and asset_code.strip()) else Path(orig_name).stem
    auto_save_path = sub_dir / f"{code_clean}{orig_ext}"

    with auto_save_path.open("wb") as buffer:
        shutil.copyfileobj(file.file, buffer)

    inbox_dir = TARGET_DIRS["design_src"] / "추출후보_검수대기" / "웹신규등록"
    inbox_dir.mkdir(parents=True, exist_ok=True)
    inbox_copy_path = inbox_dir / f"{code_clean}{orig_ext}"
    shutil.copy2(auto_save_path, inbox_copy_path)

    logs = []
    func_id_clean = (used_by or "").strip()

    if asset_code and asset_code.strip():
        try:
            with _db_conn() as conn:
                catalog_service.upsert_catalog_record(
                    conn,
                    "asset",
                    {
                        "Asset_Code": code_clean,
                        "Asset_Type": clean_type,
                        "Valid_Until": (valid_until or "").strip(),
                        "Used_By": func_id_clean,
                        "Source_Location": "웹 대시보드 직접 등록",
                        "Selected_File": inbox_copy_path.name,
                        "Review": "승인",
                        "Note": "[웹 등록] 즉시 사용 가능",
                    },
                    auto_images_dir=TARGET_DIRS["auto_images"],
                )
            logs.append(f"자산_대장 [{code_clean}] '승인' 등록")
        except Exception as e:
            logs.append(f"자산_대장 오류: {e}")

    return {
        "status": "uploaded",
        "saved_to": safe_rel_display(auto_save_path, WORKSPACE_DIR),
        "db_msg": " / ".join(logs),
    }


@app.post("/api/ai-extract-excel")
async def api_create_ai_extract_excel():
    try:
        with _db_conn() as conn:
            out_path, stats = export_service.generate_ai_request_excel(conn, TARGET_DIRS["output"])
        return {
            "status": "created",
            "filename": out_path.name,
            "stats": stats,
            "download_url": f"/api/download/output?rel_path={quote(out_path.name)}",
        }
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.post("/api/hr/export-pptx")
async def api_export_hr_profile_pptx(req: ExportHrPptxRequest):
    try:
        with _db_conn() as conn:
            out_path = export_service.generate_hr_profile_pptx(conn, TARGET_DIRS["output"], req.hr_ids)
        return {
            "status": "created",
            "filename": out_path.name,
            "download_url": f"/api/download/output?rel_path={quote(out_path.name)}",
        }
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.post("/api/ref/import-erp")
async def api_import_erp_excel(file: UploadFile = File(...)):
    try:
        content = await file.read()
        with _db_conn() as conn:
            return reference_service.import_erp_contracts_excel(conn, content)
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.get("/api/db-next-id/{table_key}")
async def api_suggest_next_id(table_key: str, sub_type: str = ""):
    try:
        with _db_conn() as conn:
            next_id = taxonomy_service.suggest_next_id(conn, table_key, sub_type)
        return {"next_id": next_id}
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.get("/api/taxonomy")
async def api_get_taxonomy(kind: Optional[str] = Query(default=None)):
    try:
        with _db_conn() as conn:
            items = taxonomy_service.list_taxonomy(conn, kind)
        return {"count": len(items), "items": items}
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.get("/api/audit-log")
async def api_get_audit_log(entity: Optional[str] = Query(default=None), limit: int = Query(default=50, ge=1, le=500)):
    try:
        with _db_conn() as conn:
            items = catalog_service.list_audit_log(conn, entity=entity, limit=limit)
        return {"count": len(items), "items": items}
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


# =====================================================================
# Phase 1c: 다중 프로젝트 관리 · 사업별 Override · 승격 · Excel 양방향 동기화
# =====================================================================
@app.get("/api/projects")
async def api_list_projects(include_archived: bool = Query(default=False)):
    try:
        with _db_conn() as conn:
            return project_service.list_projects(conn, include_archived=include_archived)
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.post("/api/projects")
async def api_create_project(req: CreateProjectRequest):
    try:
        with _db_conn() as conn:
            return project_service.create_project(
                conn,
                name=req.name,
                client_name=req.client_name or "",
                target_product=req.target_product or "SecureGate V4.0",
                page_format=req.page_format or "세로 A4",
                workspace_root=WORKSPACE_DIR,
            )
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.post("/api/projects/active")
async def api_switch_active_project(req: SwitchProjectRequest):
    try:
        with _db_conn() as conn:
            return project_service.switch_active_project(conn, req.project_code)
    except KeyError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.post("/api/projects/{project_code}/status")
async def api_set_project_status(project_code: str, req: ProjectStatusRequest):
    try:
        with _db_conn() as conn:
            return project_service.set_project_status(conn, project_code, req.status)
    except KeyError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.get("/api/projects/overrides")
async def api_list_overrides(project_code: Optional[str] = Query(default=None)):
    try:
        with _db_conn() as conn:
            return project_service.list_feature_overrides(conn, project_code=project_code)
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.post("/api/projects/overrides")
async def api_upsert_override(req: FeatureOverrideRequest):
    try:
        with _db_conn() as conn:
            return project_service.upsert_feature_override(conn, req.feature_code, req.fields)
    except KeyError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.delete("/api/projects/overrides/{feature_code}")
async def api_delete_override(feature_code: str):
    try:
        with _db_conn() as conn:
            return project_service.delete_feature_override(conn, feature_code)
    except KeyError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.post("/api/features/{feature_code}/promote")
async def api_promote_feature(feature_code: str, req: PromoteFeatureRequest):
    try:
        with _db_conn() as conn:
            return project_service.promote_feature(conn, feature_code, new_code=req.new_code)
    except KeyError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.post("/api/sync/export")
async def api_sync_export(req: SyncExportRequest):
    try:
        tpl_path = find_master_db_file(TARGET_DIRS["master_db"], sm.MASTER_EXCEL_NAME)
        ts = datetime.now().strftime("%Y%m%d_%H%M%S")
        out_name = f"편집용_동기화_{req.scope}_{ts}.xlsx"
        out_path = TARGET_DIRS["output"] / out_name
        with _db_conn() as conn:
            info = sync_service.export_for_edit(
                conn, tpl_path, out_path, scope=req.scope, project_code=req.project_code
            )
        info["download_url"] = f"/api/download/output?rel_path={quote(out_path.name)}"
        return info
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.post("/api/sync/import")
async def api_sync_import(file: UploadFile = File(...), project_code: Optional[str] = Form(None)):
    try:
        content = await file.read()
        with _db_conn() as conn:
            return sync_service.import_from_excel(
                conn,
                content,
                backup_dir=TARGET_DIRS["backup"],
                auto_images_dir=TARGET_DIRS["auto_images"],
                project_code=project_code,
            )
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.post("/api/sync/apply-risks")
async def api_sync_apply_risks(req: SyncApplyRisksRequest):
    try:
        with _db_conn() as conn:
            return sync_service.apply_selected_risks(
                conn,
                req.items,
                backup_dir=TARGET_DIRS["backup"],
                auto_images_dir=TARGET_DIRS["auto_images"],
                project_code=req.project_code,
            )
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.post("/api/sync/rollback")
async def api_sync_rollback(req: SyncRollbackRequest):
    try:
        return sync_service.rollback_sync(
            coredb.default_db_path(), TARGET_DIRS["backup"], req.backup_file
        )
    except FileNotFoundError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


# =====================================================================
# Phase 1d: 자산 건강도 진단 & 인증(certification) 관리
# =====================================================================
@app.get("/api/health/assets")
async def api_asset_health():
    try:
        with _db_conn() as conn:
            return health_service.evaluate_asset_health(conn, auto_images_dir=TARGET_DIRS["auto_images"])
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.get("/api/certifications")
async def api_list_certifications():
    try:
        with _db_conn() as conn:
            items = health_service.list_certifications(conn)
        return {"count": len(items), "items": items}
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.post("/api/certifications")
async def api_upsert_certification(req: CertificationUpsertRequest):
    try:
        payload = req.model_dump() if hasattr(req, "model_dump") else req.dict()
        with _db_conn() as conn:
            return health_service.upsert_certification(conn, payload)
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


# =====================================================================
# Phase 2a: 결정론적 RFP 1차 판단 엔진 (외부 AI 없이 로컬 실행 · MCP 공용 서비스)
# =====================================================================
@app.post("/api/rfp/judge-project")
async def api_rfp_judge_project(project_code: Optional[str] = Query(default=None)):
    try:
        with _db_conn() as conn:
            return rfp_judge_service.judge_project_requirements(conn, project_code=project_code, save=True)
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.post("/api/rfp/judge-items")
async def api_rfp_judge_items(req: JudgeItemsRequest):
    try:
        with _db_conn() as conn:
            return rfp_judge_service.judge_raw_items(conn, req.items)
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.get("/api/rfp/judgments")
async def api_rfp_list_judgments(project_code: Optional[str] = Query(default=None)):
    try:
        with _db_conn() as conn:
            return rfp_judge_service.list_project_judgments(conn, project_code=project_code)
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.post("/api/rfp/judgments/{req_code}")
async def api_rfp_update_judgment(req_code: str, req: UpdateJudgmentRequest):
    try:
        with _db_conn() as conn:
            return rfp_judge_service.update_judgment(
                conn,
                req_code=req_code,
                final_decision=req.final_decision,
                selected_feature_code=req.selected_feature_code,
                reviewer_note=req.reviewer_note,
                project_code=req.project_code,
            )
    except KeyError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.get("/api/storyboard/missing-ids")
async def api_get_missing_storyboard_ids():
    try:
        with _db_conn() as conn:
            missing = project_service.find_unregistered_storyboard_ids(conn)
        return {"count": len(missing), "missing": missing}
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.post("/api/storyboard/register-missing")
async def api_register_missing_funcs(req: RegisterMissingFuncsRequest):
    registered = []
    try:
        with _db_conn() as conn:
            cfg = project_service.read_project_config(conn).get("config", {})
            default_prod = cfg.get("Target_Product") or "SecureGate V4.0"

            for item in req.items:
                fid = str(item.get("Func_ID", "")).strip()
                if not fid:
                    continue
                title = str(item.get("suggested_title") or fid).strip()
                summary = str(item.get("suggested_summary") or f"{title} 요구사항 충족 기능 제공").strip()
                body_draft = (
                    f"[핵심정의] {summary}\n"
                    f"• 발주처 규격서({item.get('rfp_req_id', '신규')}) 대응 신규 편입 기능 모듈\n"
                    f"  - 세부 스펙은 [1. 기능 ID DB 관리] 탭에서 검수·보완해 주십시오."
                )
                asset_code = f"UI_{fid.replace('-', '_')}"
                catalog_service.upsert_catalog_record(
                    conn,
                    "func",
                    {
                        "Func_ID": fid,
                        "Product": default_prod,
                        "Category_L": "99.규격서_신규편입",
                        "Category_M": title,
                        "RFP_Keywords": item.get("rfp_req_id", ""),
                        "Key_Message": summary,
                        "Detail_Body": body_draft,
                        "Asset_Type": "UI",
                        "Asset_Code": asset_code,
                        "Body_Short": body_draft,
                        "Short_Status": "자동초안(검수 필요)",
                        "Reco_Layouts": "BENTO-3-SPLIT, BENTO-6-GRID",
                    },
                    sync_asset=True,
                    auto_images_dir=TARGET_DIRS["auto_images"],
                )
                registered.append(fid)
        return {"status": "registered", "count": len(registered), "ids": registered}
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.get("/api/config")
async def api_get_project_config():
    try:
        with _db_conn() as conn:
            return project_service.read_project_config(conn)
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.post("/api/config")
async def api_save_project_config(req: ProjectConfigRequest):
    try:
        with _db_conn() as conn:
            return project_service.save_project_config(conn, req.config)
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.get("/api/db/{table_key}")
async def api_read_db(table_key: str, include_deprecated: bool = Query(default=False)):
    try:
        with _db_conn() as conn:
            if table_key in catalog_service.TABLE_META:
                return catalog_service.read_catalog_table(conn, table_key, include_deprecated=include_deprecated)
            if table_key in project_service.PROJECT_TABLE_META:
                return project_service.read_project_table(conn, table_key)
        raise ValueError(f"지원하지 않는 테이블 키입니다: {table_key}")
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.post("/api/db/{table_key}")
async def api_upsert_db(table_key: str, req: DbUpsertRequest):
    try:
        with _db_conn() as conn:
            if table_key in catalog_service.TABLE_META:
                return catalog_service.upsert_catalog_record(
                    conn, table_key, req.record, sync_asset=req.sync_asset,
                    auto_images_dir=TARGET_DIRS["auto_images"],
                )
            if table_key in project_service.PROJECT_TABLE_META:
                return project_service.upsert_project_record(conn, table_key, req.record)
        raise ValueError(f"지원하지 않는 테이블 키입니다: {table_key}")
    except ValidationError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.post("/api/db/{table_key}/bulk-tsv")
async def api_bulk_tsv_db(table_key: str, req: BulkTsvRequest):
    try:
        with _db_conn() as conn:
            return project_service.bulk_upsert_tsv(
                conn, table_key, req.tsv_text, replace_all=req.replace_all,
                auto_images_dir=TARGET_DIRS["auto_images"],
            )
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.delete("/api/db/{table_key}/{pk_val}")
async def api_delete_db(table_key: str, pk_val: str):
    try:
        with _db_conn() as conn:
            if table_key in catalog_service.TABLE_META:
                return catalog_service.delete_catalog_record(conn, table_key, pk_val)
            if table_key in project_service.PROJECT_TABLE_META:
                return project_service.delete_project_record(conn, table_key, pk_val)
        raise ValueError(f"지원하지 않는 테이블 키입니다: {table_key}")
    except KeyError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


def _build_script_command(script_path: Path) -> List[str]:
    if getattr(sys, "frozen", False):
        return [sys.executable, "--run-script", str(script_path)]
    return [sys.executable, "-u", str(script_path)]


@app.post("/api/run")
async def run_python_script(req: RunScriptRequest):
    if req.script_name not in ALLOWED_SCRIPTS:
        raise HTTPException(status_code=400, detail=f"허용되지 않은 스크립트입니다: {req.script_name}")

    script_path = TARGET_DIRS["scripts"] / req.script_name
    if not script_path.exists():
        raise HTTPException(status_code=404, detail=f"스크립트 파일을 찾을 수 없습니다: scripts/{req.script_name}")

    cmd = _build_script_command(script_path)

    if req.extra_args:
        out_base = Path(os.path.abspath(str(TARGET_DIRS["output"])))
        for arg in req.extra_args:
            candidate = Path(os.path.abspath(str(out_base / arg)))
            if is_subpath(candidate, out_base) and candidate.exists():
                cmd.append(str(candidate))

    def stream_logs():
        env = os.environ.copy()
        env["PYTHONIOENCODING"] = "utf-8"
        env["PYTHONUTF8"] = "1"
        env["PYTHONUNBUFFERED"] = "1"
        env["OXH_CODE_DIR"] = str(CODE_DIR)
        env["OXH_WORKSPACE_DIR"] = str(WORKSPACE_DIR)
        env["OXH_DATA_DIR"] = str(WORKSPACE_DIR)

        snap_tmp_dir: Optional[Path] = None
        if req.script_name in {"build_proposal.py", "import_assets.py"} and coredb.default_db_path().is_file():
            try:
                snap_tmp_dir = Path(tempfile.mkdtemp(prefix="oxh_snap_"))
                snap_path = snap_tmp_dir / "build_snapshot.xlsx"
                tpl_path = find_master_db_file(TARGET_DIRS["master_db"], sm.MASTER_EXCEL_NAME)
                with _db_conn() as conn:
                    snapshot_service.build_snapshot(conn, tpl_path, snap_path)
                env["OXH_MASTER_DB_FILE"] = str(snap_path)
                yield f"[DB SYNC] oxh.db 최신 데이터로 빌드 스냅샷을 자동 생성했습니다.\n"
            except Exception as e:
                yield f"[WARN] 스냅샷 자동 생성 실패(기존 엑셀로 폴백): {e}\n"

        arg_str = " ".join(req.extra_args) if req.extra_args else ""
        yield f"[SYSTEM] 스크립트 실행 시작: scripts/{req.script_name} {arg_str}\n"
        yield f"[WORKSPACE] {WORKSPACE_DIR}\n"
        yield "-" * 58 + "\n"

        popen_kwargs: Dict[str, Any] = {
            "cwd": str(BASE_DIR),
            "stdout": subprocess.PIPE,
            "stderr": subprocess.STDOUT,
            "stdin": subprocess.DEVNULL,
            "text": True,
            "encoding": "utf-8",
            "errors": "replace",
            "env": env,
        }
        if os.name == "nt":
            popen_kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW

        try:
            process = subprocess.Popen(cmd, **popen_kwargs)

            for line in iter(process.stdout.readline, ""):
                yield line

            process.stdout.close()
            return_code = process.wait()
            yield "-" * 58 + "\n"
            if return_code == 0:
                yield f"[SUCCESS] scripts/{req.script_name} 실행이 완료되었습니다.\n"
            else:
                yield f"[ERROR] 스크립트 실행 중 오류가 발생했습니다. (종료 코드: {return_code})\n"
        finally:
            if snap_tmp_dir is not None:
                shutil.rmtree(snap_tmp_dir, ignore_errors=True)

    return StreamingResponse(stream_logs(), media_type="text/plain; charset=utf-8")


@app.post("/api/open-folder")
async def open_local_folder(folder_key: str):
    if folder_key == "code":
        target_path = CODE_DIR
    elif folder_key == "workspace":
        target_path = WORKSPACE_DIR
    elif folder_key == "compliance_raw":
        target_path = COMPLIANCE_RAW_DIR
    else:
        target_path = TARGET_DIRS.get(folder_key, WORKSPACE_DIR)
    if not target_path.exists():
        raise HTTPException(status_code=404, detail="폴더가 존재하지 않습니다.")
    os.startfile(str(target_path))
    return {"status": "opened", "path": str(target_path)}


# ==============================================================================
# [Phase 2b] 경쟁사 분석 및 차별화 비교 매트릭스 API
# ==============================================================================
class CompetitorUpsertRequest(BaseModel):
    code: Optional[str] = None
    name: str
    product_name: str = ""
    segment: str = ""
    summary: str = ""
    status: str = "active"


class CompetitorPointUpsertRequest(BaseModel):
    point_id: Optional[int] = None
    competitor_code: str
    capability_axis: str
    topic: str
    our_position: str = ""
    comp_position: str = ""
    advantage: str = "우위"
    diff_logic: str = ""
    counter_script: str = ""
    linked_feature_codes: str = ""
    verified_at: str
    source_type: str
    source_detail: str = ""
    confidence: str = "추정"


class CompetitorMatrixRequest(BaseModel):
    competitor_codes: Optional[List[str]] = None
    capability_axis: Optional[str] = None
    project_code: Optional[str] = None


class CompetitorBulkImportRequest(BaseModel):
    competitor_code: str
    raw_text: str
    dry_run: bool = True
    verified_at: Optional[str] = None
    source_type: str = "공개규격서"
    confidence: str = "추정"
    source_detail: str = ""


@app.get("/api/competitors")
async def api_list_competitors(include_deprecated: bool = False):
    with _db_conn() as conn:
        return {
            "items": competitor_service.list_competitors(conn, include_deprecated=include_deprecated),
            "recommended_axes": competitor_service.RECOMMENDED_AXES,
            "source_types": list(competitor_service.VALID_SOURCE_TYPES),
            "confidences": list(competitor_service.VALID_CONFIDENCE),
            "advantages": list(competitor_service.VALID_ADVANTAGE),
        }


@app.post("/api/competitors")
async def api_upsert_competitor(req: CompetitorUpsertRequest):
    try:
        with _db_conn() as conn:
            return competitor_service.upsert_competitor(
                conn,
                name=req.name,
                code=req.code,
                product_name=req.product_name,
                segment=req.segment,
                summary=req.summary,
                status=req.status,
            )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.delete("/api/competitors/{code}")
async def api_delete_competitor(code: str, hard: bool = False):
    try:
        with _db_conn() as conn:
            return competitor_service.delete_competitor(conn, code, hard=hard)
    except KeyError as e:
        raise HTTPException(status_code=404, detail=str(e))


@app.get("/api/competitors/points")
async def api_list_competitor_points(
    competitor_code: Optional[str] = None,
    capability_axis: Optional[str] = None,
    advantage: Optional[str] = None,
    stale_only: bool = False,
):
    with _db_conn() as conn:
        return {
            "items": competitor_service.list_points(
                conn,
                competitor_code=competitor_code,
                capability_axis=capability_axis,
                advantage=advantage,
                stale_only=stale_only,
            )
        }


@app.post("/api/competitors/points")
async def api_upsert_competitor_point(req: CompetitorPointUpsertRequest):
    try:
        with _db_conn() as conn:
            return competitor_service.upsert_point(
                conn,
                competitor_code=req.competitor_code,
                capability_axis=req.capability_axis,
                topic=req.topic,
                our_position=req.our_position,
                comp_position=req.comp_position,
                advantage=req.advantage,
                diff_logic=req.diff_logic,
                counter_script=req.counter_script,
                verified_at=req.verified_at,
                source_type=req.source_type,
                confidence=req.confidence,
                source_detail=req.source_detail,
                linked_feature_codes=req.linked_feature_codes,
                point_id=req.point_id,
            )
    except KeyError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.delete("/api/competitors/points/{point_id}")
async def api_delete_competitor_point(point_id: int):
    try:
        with _db_conn() as conn:
            return competitor_service.delete_point(conn, point_id)
    except KeyError as e:
        raise HTTPException(status_code=404, detail=str(e))


@app.post("/api/competitors/matrix")
async def api_competitor_matrix(req: CompetitorMatrixRequest):
    with _db_conn() as conn:
        return competitor_service.build_comparison_matrix(
            conn,
            competitor_codes=req.competitor_codes,
            capability_axis=req.capability_axis,
            project_code=req.project_code,
        )


@app.get("/api/competitors/recommend")
async def api_competitor_recommend(
    project_code: Optional[str] = None,
    competitor_codes: Optional[str] = None,
    limit: int = 12,
):
    codes = [c.strip() for c in competitor_codes.split(",") if c.strip()] if competitor_codes else None
    try:
        with _db_conn() as conn:
            return competitor_service.recommend_for_project(
                conn, project_code=project_code, competitor_codes=codes, limit=limit
            )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.get("/api/competitors/extract-prompt")
async def api_competitor_extract_prompt(competitor_name: str = "", product_name: str = ""):
    return {
        "prompt": competitor_service.build_extract_prompt(
            competitor_name=competitor_name, product_name=product_name
        )
    }


@app.post("/api/competitors/points/bulk-import")
async def api_competitor_bulk_import(req: CompetitorBulkImportRequest):
    try:
        with _db_conn() as conn:
            return competitor_service.bulk_import_points(
                conn,
                competitor_code=req.competitor_code,
                raw_text=req.raw_text,
                dry_run=req.dry_run,
                verified_at=req.verified_at,
                source_type=req.source_type,
                confidence=req.confidence,
                source_detail=req.source_detail,
            )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


# ==============================================================================
# [Phase 2c] 선택형 로컬 MCP 서버 설정 · 자가 점검 · 초안 검수함(Staging) API
# ==============================================================================
class McpModeRequest(BaseModel):
    mode: str


class McpReviewRequest(BaseModel):
    reviewer_note: str = ""


@app.get("/api/mcp/config")
async def api_mcp_config():
    with _db_conn() as conn:
        return mcp_service.get_mcp_config_payload(conn)


@app.post("/api/mcp/mode")
async def api_mcp_set_mode(req: McpModeRequest):
    try:
        with _db_conn() as conn:
            return mcp_service.set_mcp_mode(conn, req.mode)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.post("/api/mcp/self-test")
async def api_mcp_self_test():
    return mcp_service.run_mcp_self_test(db_path=coredb.default_db_path())


@app.get("/api/mcp/staging")
async def api_mcp_list_staging(status: str = "pending"):
    with _db_conn() as conn:
        return {"items": mcp_service.list_staging_items(conn, status=status)}


@app.post("/api/mcp/staging/{staging_id}/approve")
async def api_mcp_approve_staging(staging_id: int, req: McpReviewRequest):
    try:
        with _db_conn() as conn:
            return mcp_service.approve_staging_item(conn, staging_id, reviewer_note=req.reviewer_note)
    except KeyError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.post("/api/mcp/staging/{staging_id}/reject")
async def api_mcp_reject_staging(staging_id: int, req: McpReviewRequest):
    try:
        with _db_conn() as conn:
            return mcp_service.reject_staging_item(conn, staging_id, reviewer_note=req.reviewer_note)
    except KeyError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


# ==============================================================================
# [Phase 3a] 빌드 전 스토리보드 설계 검증 & 레이아웃 추천 API (Gate 3)
# ==============================================================================
class ApplyLayoutRequest(BaseModel):
    slide_no: str
    layout_code: str
    project_code: Optional[str] = None


@app.get("/api/storyboard/design-check")
async def api_storyboard_design_check(project_code: Optional[str] = None):
    try:
        with _db_conn() as conn:
            return storyboard_design_service.check_storyboard_design(
                conn, project_code=project_code, auto_images_dir=TARGET_DIRS["auto_images"]
            )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.post("/api/storyboard/apply-layout")
async def api_storyboard_apply_layout(req: ApplyLayoutRequest):
    try:
        with _db_conn() as conn:
            return storyboard_design_service.apply_recommended_layout(
                conn, slide_no=req.slide_no, layout_code=req.layout_code, project_code=req.project_code
            )
    except KeyError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


# ==============================================================================
# [Phase 4] 데이터 정합성 정리(고아 이미지 격리 · 누락 제작요청표 · 실존 자산 일괄 검수) API
# ==============================================================================
class ArchiveOrphansRequest(BaseModel):
    categories: List[str] = Field(default_factory=lambda: ["deprecated_ref"])
    dry_run: bool = True


class ConfirmAssetsRequest(BaseModel):
    dry_run: bool = True


@app.get("/api/cleanup/summary")
async def api_cleanup_summary(project_code: Optional[str] = None):
    with _db_conn() as conn:
        return {
            "orphans": data_cleanup_service.analyze_orphan_images(conn, TARGET_DIRS["auto_images"]),
            "missing": data_cleanup_service.analyze_missing_images_priority(conn, TARGET_DIRS["auto_images"], project_code=project_code),
            "assets": data_cleanup_service.auto_confirm_existing_assets(conn, TARGET_DIRS["auto_images"], dry_run=True),
        }


@app.post("/api/cleanup/archive-orphans")
async def api_cleanup_archive_orphans(req: ArchiveOrphansRequest):
    with _db_conn() as conn:
        return data_cleanup_service.archive_orphan_images(
            conn, TARGET_DIRS["auto_images"], TARGET_DIRS["backup"],
            categories=req.categories, dry_run=req.dry_run,
        )


@app.post("/api/cleanup/export-missing-excel")
async def api_cleanup_export_missing_excel(project_code: Optional[str] = None):
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    out_path = TARGET_DIRS["output"] / f"누락이미지_제작요청표_{ts}.xlsx"
    with _db_conn() as conn:
        return data_cleanup_service.export_missing_images_excel(
            conn, TARGET_DIRS["auto_images"], out_path, project_code=project_code
        )


@app.post("/api/cleanup/confirm-existing-assets")
async def api_cleanup_confirm_assets(req: ConfirmAssetsRequest):
    with _db_conn() as conn:
        return data_cleanup_service.auto_confirm_existing_assets(
            conn, TARGET_DIRS["auto_images"], dry_run=req.dry_run
        )


# 분리된 web_ui 폴더 내 ./style.css, ./app.js 등을 루트 경로에서도 404 없이 서빙
app.mount("/", StaticFiles(directory=str(WEB_UI_DIR)), name="web_ui_root")


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="127.0.0.1", port=8000)
