# -*- coding: utf-8 -*-
"""
core/services/sync_service.py — Excel 양방향 동기화 엔진 (Phase 1c · v2 UX)

원칙:
1. 내보내기(export_for_edit): 기존 3~5행 양식 그대로 + 숨김 `_meta` 시트에 (export_id, scope, project_code, 행별 revision) 기록
2. 가져오기(import_from_excel):
   - 반영 직전 자동 백업 (`99_구버전_백업/oxh_YYYYMMDD_HHMMSS_pre_sync.db`)
   - 안전한 변경(신규 추가 · 일반 수정)은 즉시 반영 + audit_log 기록
   - 위험 변경 6종은 반영을 보류하고 pending_risks 목록으로 반환:
     (1) missing_row: _meta에 있었으나 엑셀에서 사라진 행 (deprecated 전환 제안)
     (2) required_cleared: 기존에 값이 있던 필수 필드가 빈칸이 됨
     (3) bulk_column_change: 같은 시트·같은 열에서 20행 이상 일괄 변경
     (4) excel_auto_convert: 비날짜 열에 Excel 날짜 객체(datetime)가 유입됨
     (5) revision_conflict: 내보낸 뒤 웹 UI에서 이미 수정되어 revision이 다름
     (6) validation_error: Gate 1 저장 시점 검증 차단 오류
3. apply_selected_risks(): 사용자가 확인 목록에서 선택한 위험 항목만 반영
4. rollback_sync(): 직전 자동 백업본으로 즉시 원복
"""
from __future__ import annotations

import datetime as _dt
import json
import shutil
import sqlite3
import uuid
from collections import defaultdict
from io import BytesIO
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import openpyxl

from core import db as coredb
from core import sheet_map as sm
from core.repositories import project_repo
from core.services import catalog_service, project_service, snapshot_service
from core.services.excel_io import read_data_rows, to_text
from core.validators.save_validator import ValidationError, validate_record

META_SHEET = "_meta"
BULK_CHANGE_THRESHOLD = 20

SHEET_TO_KEY = {
    "기능_DB": "func",
    "인력_DB": "hr",
    "실적_DB": "ref",
    "자산_대장": "asset",
    "RFP_요구사항": "rfp",
    "스토리보드_생성": "storyboard",
}
KEY_TO_PK = {
    "func": "Func_ID",
    "hr": "HR_ID",
    "ref": "Ref_ID",
    "asset": "Asset_Code",
    "rfp": "Req_ID",
    "storyboard": "Slide_No",
}
REQUIRED_NON_EMPTY = {
    "func": {"Product", "Category_M", "Key_Message", "Detail_Body"},
    "hr": {"Role_Type", "Grade"},
    "ref": {"Client_Name", "Project_Name"},
    "asset": {"Asset_Type"},
    "rfp": {"Req_Name", "Req_Detail"},
    "storyboard": {"Slide_Title", "Layout_Code"},
}
DATE_ALLOWED_FIELDS = {"Valid_Until", "Period", "Part_Period", "Submission_Date"}
SCOPE_SHEETS = {
    "master": ["기능_DB", "인력_DB", "실적_DB", "자산_대장"],
    "project": ["사업_기본설정", "RFP_요구사항", "스토리보드_생성"],
    "all": ["사업_기본설정", "기능_DB", "인력_DB", "실적_DB", "자산_대장", "RFP_요구사항", "스토리보드_생성"],
}


def _current_revisions(conn: sqlite3.Connection, table_key: str) -> Dict[str, int]:
    tbl = {"func": "feature", "hr": "personnel", "ref": "reference_record", "asset": "asset"}.get(table_key)
    if not tbl:
        return {}
    return {r[0]: int(r[1] or 1) for r in conn.execute(f"SELECT code, revision FROM {tbl}").fetchall()}


def export_for_edit(
    conn: sqlite3.Connection,
    template_path: Path,
    out_path: Path,
    scope: str = "all",
    project_code: Optional[str] = None,
) -> Dict:
    if scope not in SCOPE_SHEETS:
        raise ValueError(f"허용되지 않는 내보내기 범위입니다: {scope} (master / project / all)")

    proj = project_repo.get_project(conn, project_code)
    pcode = proj["code"] if proj else None
    snapshot_service.build_snapshot(conn, template_path, out_path, project_code=pcode)

    wb = openpyxl.load_workbook(out_path, data_only=False)
    keep = set(SCOPE_SHEETS[scope])
    for name in list(wb.sheetnames):
        if name not in keep:
            del wb[name]

    # 숨김 _meta 시트에 내보내기 정보 + 행별 revision 기록
    meta_rows = {}
    for sname in SCOPE_SHEETS[scope]:
        tkey = SHEET_TO_KEY.get(sname)
        if not tkey:
            continue
        revs = _current_revisions(conn, tkey)
        if tkey in catalog_service.TABLE_META:
            cur = catalog_service.read_catalog_table(conn, tkey)["rows"]
        else:
            cur = project_service.read_project_table(conn, tkey, project_code=pcode)["rows"]
        pk_col = KEY_TO_PK[tkey]
        meta_rows[tkey] = {r[pk_col]: revs.get(r[pk_col], 1) for r in cur if r.get(pk_col)}

    export_id = uuid.uuid4().hex[:10]
    ws_meta = wb.create_sheet(META_SHEET)
    ws_meta.sheet_state = "hidden"
    ws_meta.append(["key", "value"])
    ws_meta.append(["export_id", export_id])
    ws_meta.append(["exported_at", coredb.now_iso()])
    ws_meta.append(["scope", scope])
    ws_meta.append(["project_code", pcode or ""])
    ws_meta.append(["rows_json", json.dumps(meta_rows, ensure_ascii=False)])

    wb.save(out_path)
    wb.close()
    return {
        "export_id": export_id,
        "scope": scope,
        "project_code": pcode,
        "filename": out_path.name,
        "sheets": SCOPE_SHEETS[scope],
    }


def _read_meta(wb) -> Dict:
    if META_SHEET not in wb.sheetnames:
        return {}
    ws = wb[META_SHEET]
    out = {}
    for r in range(2, ws.max_row + 1):
        k = ws.cell(r, 1).value
        v = ws.cell(r, 2).value
        if k:
            out[str(k).strip()] = v
    if "rows_json" in out and isinstance(out["rows_json"], str):
        try:
            out["rows"] = json.loads(out["rows_json"])
        except Exception:
            out["rows"] = {}
    return out


def _norm_compare(v) -> str:
    if v is None:
        return ""
    return str(v).strip()


def import_from_excel(
    conn: sqlite3.Connection,
    file_bytes: bytes,
    backup_dir: Path,
    auto_images_dir: Optional[Path] = None,
    project_code: Optional[str] = None,
    actor: str = "excel_import",
) -> Dict:
    wb = openpyxl.load_workbook(BytesIO(file_bytes), data_only=True)
    meta = _read_meta(wb)
    target_proj = project_code or (meta.get("project_code") or None)
    meta_rows_by_table = meta.get("rows") or {}

    # 1단계: 시트별 변경분 수집 및 위험 판별
    safe_ops: List[Dict] = []
    pending_risks: List[Dict] = []
    config_changes: Dict[str, str] = {}

    if sm.CONFIG_SHEET in wb.sheetnames:
        cur_cfg = project_service.read_project_config(conn, project_code=target_proj)["config"]
        ws_cfg = wb[sm.CONFIG_SHEET]
        for key, row_idx in sm.CONFIG_CELLS:
            val_txt, _ = to_text(ws_cfg.cell(row_idx, sm.CONFIG_VALUE_COL).value)
            val_clean = (val_txt or "").strip()
            if val_clean != _norm_compare(cur_cfg.get(key)):
                config_changes[key] = val_clean

    # 현재 스토리보드 검증용 알려진 코드 집합
    known_codes = None
    if "스토리보드_생성" in wb.sheetnames:
        f_set = {r[0].upper() for r in conn.execute("SELECT code FROM feature WHERE status <> 'deprecated'").fetchall()}
        h_set = {r[0].upper() for r in conn.execute("SELECT code FROM personnel WHERE status <> 'deprecated'").fetchall()}
        r_set = {r[0].upper() for r in conn.execute("SELECT code FROM reference_record WHERE status <> 'deprecated'").fetchall()}
        known_codes = f_set | h_set | r_set

    for sname, tkey in SHEET_TO_KEY.items():
        if sname not in wb.sheetnames:
            continue
        ws = wb[sname]
        headers, f_cols, excel_rows = read_data_rows(ws)
        pk_col = KEY_TO_PK[tkey]
        if pk_col not in headers:
            continue

        if tkey in catalog_service.TABLE_META:
            cur_list = catalog_service.read_catalog_table(conn, tkey)["rows"]
            compare_fields = [h for h in catalog_service.TABLE_META[tkey]["headers"] if h in headers and h not in f_cols]
        else:
            cur_list = project_service.read_project_table(conn, tkey, project_code=target_proj)["rows"]
            compare_fields = [h for h in project_service.PROJECT_TABLE_META[tkey]["headers"] if h in headers and h not in f_cols]
            if tkey == "storyboard":
                # 자동 계산 열 제외
                compare_fields = [h for h in compare_fields if h not in {
                    "Precheck_Status", "Primary_ID", "Auto_Governing_Msg", "Auto_Asset_Info", "Auto_Diagram_Guide"
                }]

        cur_by_pk = {r[pk_col]: r for r in cur_list if r.get(pk_col)}
        cur_revs = _current_revisions(conn, tkey)
        exported_revs = meta_rows_by_table.get(tkey) or {}
        seen_pks = set()

        # 먼저 모든 행의 변경 필드를 계산해 대량 동일 열 변경(>=20행) 감지
        row_candidates: List[Dict] = []
        col_change_counts = defaultdict(int)

        for excel_row_no, raw_vals in excel_rows:
            pk_txt, _ = to_text(raw_vals.get(pk_col))
            pk = (pk_txt or "").strip()
            if not pk:
                continue
            seen_pks.add(pk)

            record = {}
            auto_convert_cols = []
            for h in compare_fields:
                rv = raw_vals.get(h)
                if isinstance(rv, (_dt.datetime, _dt.date)) and h not in DATE_ALLOWED_FIELDS:
                    auto_convert_cols.append(h)
                txt, _ = to_text(rv)
                record[h] = "" if txt is None else txt.strip()

            old = cur_by_pk.get(pk)
            if old is None:
                row_candidates.append({
                    "action": "insert", "table_key": tkey, "sheet": sname, "pk": pk,
                    "record": record, "changed_fields": list(record.keys()),
                    "auto_convert_cols": auto_convert_cols, "excel_row": excel_row_no,
                })
            else:
                changed = [h for h in compare_fields if _norm_compare(old.get(h)) != _norm_compare(record.get(h))]
                if not changed:
                    continue
                for h in changed:
                    col_change_counts[h] += 1
                row_candidates.append({
                    "action": "update", "table_key": tkey, "sheet": sname, "pk": pk,
                    "record": record, "old": old, "changed_fields": changed,
                    "auto_convert_cols": auto_convert_cols, "excel_row": excel_row_no,
                })

        bulk_cols = {h for h, cnt in col_change_counts.items() if cnt >= BULK_CHANGE_THRESHOLD}

        for cand in row_candidates:
            reasons = []
            pk = cand["pk"]
            rec = cand["record"]

            # 1) Gate 1 검증
            try:
                validate_record(tkey, rec, auto_images_dir=auto_images_dir, known_codes=known_codes)
            except ValidationError as ve:
                reasons.append({"type": "validation_error", "msg": str(ve)})

            # 2) 엑셀 자동 날짜 변환 의심
            if cand["auto_convert_cols"]:
                reasons.append({
                    "type": "excel_auto_convert",
                    "msg": f"비날짜 열에 엑셀 날짜 형식이 감지됨: {', '.join(cand['auto_convert_cols'])}",
                })

            if cand["action"] == "update":
                old = cand["old"]
                # 3) 필수값 공백화
                cleared = [
                    h for h in REQUIRED_NON_EMPTY.get(tkey, set())
                    if h in cand["changed_fields"] and _norm_compare(old.get(h)) and not _norm_compare(rec.get(h))
                ]
                if cleared:
                    reasons.append({
                        "type": "required_cleared",
                        "msg": f"기존 값이 있던 필수 열이 비워짐: {', '.join(cleared)}",
                    })

                # 4) 대량 동일 열 변경
                hit_bulk = [h for h in cand["changed_fields"] if h in bulk_cols]
                if hit_bulk:
                    reasons.append({
                        "type": "bulk_column_change",
                        "msg": f"동일 열 {BULK_CHANGE_THRESHOLD}행 이상 일괄 변경됨: {', '.join(hit_bulk)}",
                    })

                # 5) revision 충돌 (내보낸 뒤 웹 UI에서 이미 수정됨)
                if pk in exported_revs and pk in cur_revs and int(cur_revs[pk]) != int(exported_revs[pk]):
                    reasons.append({
                        "type": "revision_conflict",
                        "msg": f"내보내기 이후 웹에서 이미 수정됨 (엑셀 기준 rev.{exported_revs[pk]} ≠ 현재 rev.{cur_revs[pk]})",
                    })

            if reasons:
                diff_preview = {}
                if cand["action"] == "update":
                    for h in cand["changed_fields"][:5]:
                        diff_preview[h] = {
                            "old": _norm_compare(cand["old"].get(h))[:80],
                            "new": _norm_compare(rec.get(h))[:80],
                        }
                pending_risks.append({
                    "id": f"{tkey}:{pk}:{cand['action']}",
                    "table_key": tkey,
                    "sheet": sname,
                    "pk": pk,
                    "action": cand["action"],
                    "reasons": reasons,
                    "diff_preview": diff_preview,
                    "record": rec,
                })
            else:
                safe_ops.append(cand)

        # 6) missing_row: _meta에 있던 행이 엑셀에서 사라짐 → deprecated 전환 제안
        for exp_pk in exported_revs:
            if exp_pk in cur_by_pk and exp_pk not in seen_pks:
                pending_risks.append({
                    "id": f"{tkey}:{exp_pk}:missing_row",
                    "table_key": tkey,
                    "sheet": sname,
                    "pk": exp_pk,
                    "action": "deprecate",
                    "reasons": [{
                        "type": "missing_row",
                        "msg": "내보낸 엑셀에 있던 행이 사라졌습니다 (반영 시 삭제 대신 비활성화/제거 처리).",
                    }],
                    "diff_preview": {},
                    "record": None,
                })

    wb.close()

    # 2단계: 안전한 변경이 있으면 자동 백업 후 즉시 반영
    backup_file = None
    applied_inserted = 0
    applied_updated = 0
    all_warnings: List[str] = []

    if safe_ops or config_changes:
        backup_path = coredb.backup(conn, backup_dir, tag="pre_sync")
        backup_file = backup_path.name

        if config_changes:
            project_service.save_project_config(conn, config_changes, project_code=target_proj, channel="excel_import", actor=actor)
            applied_updated += len(config_changes)

        for op in safe_ops:
            tkey = op["table_key"]
            if tkey in catalog_service.TABLE_META:
                res = catalog_service.upsert_catalog_record(
                    conn, tkey, op["record"], sync_asset=(tkey == "func"),
                    auto_images_dir=auto_images_dir, channel="excel_import", actor=actor,
                )
            else:
                res = project_service.upsert_project_record(
                    conn, tkey, op["record"], project_code=target_proj, channel="excel_import", actor=actor,
                )
            if res.get("mode") == "inserted":
                applied_inserted += 1
            else:
                applied_updated += 1
            all_warnings.extend(res.get("warnings") or [])

    return {
        "status": "synced",
        "project_code": target_proj,
        "backup_file": backup_file,
        "applied": {
            "inserted": applied_inserted,
            "updated": applied_updated,
            "config_fields": len(config_changes),
        },
        "pending_risks": pending_risks,
        "warnings": all_warnings[:30],
    }


def apply_selected_risks(
    conn: sqlite3.Connection,
    items: List[Dict],
    backup_dir: Path,
    auto_images_dir: Optional[Path] = None,
    project_code: Optional[str] = None,
    actor: str = "excel_import_confirmed",
) -> Dict:
    if not items:
        return {"status": "noop", "applied_count": 0, "backup_file": None}

    backup_path = coredb.backup(conn, backup_dir, tag="pre_risk_apply")
    applied = 0
    errors = []

    for it in items:
        tkey = it.get("table_key")
        action = it.get("action")
        pk = it.get("pk")
        try:
            if action == "deprecate":
                if tkey in catalog_service.TABLE_META:
                    catalog_service.delete_catalog_record(conn, tkey, pk, channel="excel_import", actor=actor)
                else:
                    project_service.delete_project_record(conn, tkey, pk, project_code=project_code, channel="excel_import", actor=actor)
            else:
                rec = it.get("record") or {}
                if tkey in catalog_service.TABLE_META:
                    catalog_service.upsert_catalog_record(
                        conn, tkey, rec, sync_asset=(tkey == "func"),
                        auto_images_dir=auto_images_dir, channel="excel_import", actor=actor,
                    )
                else:
                    project_service.upsert_project_record(
                        conn, tkey, rec, project_code=project_code, channel="excel_import", actor=actor,
                    )
            applied += 1
        except Exception as e:
            errors.append(f"{tkey}:{pk}: {e}")

    return {
        "status": "applied",
        "applied_count": applied,
        "errors": errors,
        "backup_file": backup_path.name,
    }


def rollback_sync(db_path: Path, backup_dir: Path, backup_file: str) -> Dict:
    """직전 pre_sync 백업본으로 oxh.db를 안전 복구합니다."""
    clean_name = Path(backup_file).name
    src = backup_dir / clean_name
    if not src.is_file() or not clean_name.endswith(".db"):
        raise FileNotFoundError(f"백업 파일을 찾을 수 없습니다: {clean_name}")

    # 복구 전 현재 상태도 안전 백업
    if db_path.is_file():
        coredb.backup(db_path, backup_dir, tag="pre_rollback")

    for suffix in ("-wal", "-shm"):
        p = Path(str(db_path) + suffix)
        if p.exists():
            p.unlink()
    shutil.copy2(src, db_path)
    return {"status": "rolled_back", "restored_from": clean_name}
