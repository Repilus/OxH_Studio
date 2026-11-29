import os
import sys
import shutil
import subprocess
from pathlib import Path
from urllib.parse import quote
from typing import Optional, Dict, Any, List
from fastapi import FastAPI, HTTPException, UploadFile, File, Form
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse, StreamingResponse, PlainTextResponse
from pydantic import BaseModel

import db_manager
from workspace_resolver import (
    ensure_workspace_subdirs,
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

TARGET_DIRS = get_target_dirs(CODE_DIR, WORKSPACE_DIR)
TARGET_DIRS["scripts"].mkdir(parents=True, exist_ok=True)

ALLOWED_SCRIPTS = {
    "export_diagrams_com.py",
    "import_assets.py",
    "export_ai_extract.py",
    "build_proposal.py",
    "check_final.py",
    "auto_seed_func_db.py",
    "harvest_spec_skeleton.py",
    "export_ref_excel.py",
}

WEB_UI_DIR = BASE_DIR / "web_ui"
WEB_UI_DIR.mkdir(exist_ok=True)

app.mount("/static", StaticFiles(directory=str(WEB_UI_DIR)), name="static")
app.mount("/assets-preview", StaticFiles(directory=str(TARGET_DIRS["auto_images"])), name="assets_preview")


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


@app.get("/")
async def serve_dashboard():
    index_file = WEB_UI_DIR / "index.html"
    if not index_file.exists():
        return {"error": "web_ui/index.html 파일이 없습니다. (OxH Studio · Engineered by odt.)"}
    return FileResponse(str(index_file))


@app.get("/api/status")
async def get_workspace_status():
    status_data = {}
    for key, path in TARGET_DIRS.items():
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
            db_manager.upsert_record(
                TARGET_DIRS["master_db"],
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
            )
            logs.append(f"자산_대장 [{code_clean}] '승인' 등록")
        except Exception as e:
            logs.append(f"자산_대장 오류: {e}")

    return {
        "status": "uploaded",
        "saved_to": safe_rel_display(auto_save_path, WORKSPACE_DIR),
        "db_msg": " / ".join(logs),
    }


# --- 6번 플로우: AI 요청용 엑셀(지침 시트 포함) 생성 및 다운로드 URL 반환 ---
@app.post("/api/ai-extract-excel")
async def api_create_ai_extract_excel():
    try:
        out_path = db_manager.generate_ai_request_excel(TARGET_DIRS["master_db"], TARGET_DIRS["output"])
        return {
            "status": "created",
            "filename": out_path.name,
            "download_url": f"/api/download/output?rel_path={quote(out_path.name)}",
        }
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


# --- 4번 플로우: 선택 인력 별도 표 페이지 PPTX 생성 ---
@app.post("/api/hr/export-pptx")
async def api_export_hr_profile_pptx(req: ExportHrPptxRequest):
    try:
        out_path = db_manager.generate_hr_profile_pptx(TARGET_DIRS["master_db"], TARGET_DIRS["output"], req.hr_ids)
        return {
            "status": "created",
            "filename": out_path.name,
            "download_url": f"/api/download/output?rel_path={quote(out_path.name)}",
        }
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


# --- 5번 플로우: 사내 계약관리 엑셀 대용량 고속 임포트 ---
@app.post("/api/ref/import-erp")
async def api_import_erp_excel(file: UploadFile = File(...)):
    try:
        content = await file.read()
        return db_manager.import_erp_contracts_excel(TARGET_DIRS["master_db"], content)
    except PermissionError as e:
        raise HTTPException(status_code=423, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


# --- 자동 채번 및 미보유 기능 ID 편입 API ---
@app.get("/api/db-next-id/{table_key}")
async def api_suggest_next_id(table_key: str, sub_type: str = ""):
    try:
        next_id = db_manager.suggest_next_id(TARGET_DIRS["master_db"], table_key, sub_type)
        return {"next_id": next_id}
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.get("/api/storyboard/missing-ids")
async def api_get_missing_storyboard_ids():
    try:
        missing = db_manager.find_unregistered_storyboard_ids(TARGET_DIRS["master_db"])
        return {"count": len(missing), "missing": missing}
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.post("/api/storyboard/register-missing")
async def api_register_missing_funcs(req: RegisterMissingFuncsRequest):
    registered = []
    try:
        cfg = db_manager.read_project_config(TARGET_DIRS["master_db"]).get("config", {})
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
            db_manager.upsert_record(
                TARGET_DIRS["master_db"],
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
            )
            registered.append(fid)
        return {"status": "registered", "count": len(registered), "ids": registered}
    except PermissionError as e:
        raise HTTPException(status_code=423, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


# --- 기본 설정 및 DB CRUD API ---
@app.get("/api/config")
async def api_get_project_config():
    try:
        return db_manager.read_project_config(TARGET_DIRS["master_db"])
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.post("/api/config")
async def api_save_project_config(req: ProjectConfigRequest):
    try:
        return db_manager.save_project_config(TARGET_DIRS["master_db"], req.config)
    except PermissionError as e:
        raise HTTPException(status_code=423, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.get("/api/db/{table_key}")
async def api_read_db(table_key: str):
    try:
        return db_manager.read_table(TARGET_DIRS["master_db"], table_key)
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.post("/api/db/{table_key}")
async def api_upsert_db(table_key: str, req: DbUpsertRequest):
    try:
        return db_manager.upsert_record(TARGET_DIRS["master_db"], table_key, req.record, req.sync_asset)
    except PermissionError as e:
        raise HTTPException(status_code=423, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.post("/api/db/{table_key}/bulk-tsv")
async def api_bulk_tsv_db(table_key: str, req: BulkTsvRequest):
    try:
        return db_manager.bulk_upsert_tsv(TARGET_DIRS["master_db"], table_key, req.tsv_text, req.replace_all)
    except PermissionError as e:
        raise HTTPException(status_code=423, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.delete("/api/db/{table_key}/{pk_val}")
async def api_delete_db(table_key: str, pk_val: str):
    try:
        return db_manager.delete_record(TARGET_DIRS["master_db"], table_key, pk_val)
    except PermissionError as e:
        raise HTTPException(status_code=423, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


def _build_script_command(script_path: Path) -> List[str]:
    if getattr(sys, "frozen", False):
        # 패키징(.exe) 환경: 외부 Python 없이 내장 엔진(Launcher)으로 직접 대리 실행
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

    return StreamingResponse(stream_logs(), media_type="text/plain; charset=utf-8")


@app.post("/api/open-folder")
async def open_local_folder(folder_key: str):
    if folder_key == "code":
        target_path = CODE_DIR
    elif folder_key == "workspace":
        target_path = WORKSPACE_DIR
    else:
        target_path = TARGET_DIRS.get(folder_key, WORKSPACE_DIR)
    if not target_path.exists():
        raise HTTPException(status_code=404, detail="폴더가 존재하지 않습니다.")
    os.startfile(str(target_path))
    return {"status": "opened", "path": str(target_path)}


# 분리된 web_ui 폴더 내 ./style.css, ./app.js 등을 루트 경로에서도 404 없이 서빙
app.mount("/", StaticFiles(directory=str(WEB_UI_DIR)), name="web_ui_root")


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="127.0.0.1", port=8000)