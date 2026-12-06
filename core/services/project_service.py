# -*- coding: utf-8 -*-
"""
core/services/project_service.py — 프로젝트 설정 · RFP 요구사항 · 스토리보드 CRUD 및 TSV 일괄 반영
"""
from __future__ import annotations

import json
import re
import sqlite3
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from core import db as coredb
from core import sheet_map as sm
from core.repositories import base as repo
from core.repositories import project_repo
from core.services import catalog_service
from core.validators.save_validator import validate_record

_SPLIT_IDS = re.compile(r"[,，、;；\r\n\t|]+")

PROJECT_TABLE_META = {
    "rfp": {
        "sheet": "RFP_요구사항",
        "headers": ["Req_ID", "Category", "Req_Name", "Req_Detail", "Compliance", "Note"],
        "kor_labels": ["요구사항 고유번호", "구분", "요구사항 명칭", "요구 내용 요약", "수용 여부", "비고"],
    },
    "storyboard": {
        "sheet": "스토리보드_생성",
        "headers": [
            "Slide_No", "Section_Path", "RFP_Req_ID", "RFP_Req_Summary", "Slide_Title",
            "Layout_Code", "Mapped_IDs", "Precheck_Status", "Primary_ID",
            "Auto_Governing_Msg", "Auto_Asset_Info", "Auto_Diagram_Guide",
            "Customized_Content", "Designer_Layout_Spec", "Gov_Override",
        ],
        "kor_labels": [
            "장표 번호", "제안서 목차 분류", "RFP 요구번호", "RFP 요구사항 핵심 요약", "슬라이드 제목",
            "벤토 레이아웃", "매핑 DB 코드", "정합성 상태", "대표 코드",
            "대표 거버닝 메시지", "대표 시각자산", "기본 작도 가이드",
            "보완 메모", "화면 분할 및 작도 지시", "맞춤 거버닝 메시지",
        ],
    },
}


def _clean_val(val) -> Optional[str]:
    if val is None:
        return None
    s = str(val).strip()
    return s if s != "" else None


def evaluate_storyboard_precheck(layout_code: str, mapped_ids: str) -> str:
    layout = (layout_code or "").strip().upper()
    mapped = (mapped_ids or "").strip()
    if not layout and not mapped:
        return ""
    if layout == "TABLE-COMPLIANCE":
        return "정상 (조견표 자동)"
    if not layout or not mapped:
        return "오류: 필수값 누락"
    items = [x.strip() for x in _SPLIT_IDS.split(mapped) if x.strip()]
    cnt = len(items)
    if layout.startswith("TABLE"):
        return f"정상 (표 {cnt}행)"
    expected_map = {
        "BENTO-1-ARCH": 1,
        "BENTO-1-DETAIL": 1,
        "BENTO-2-SPLIT": 2,
        "BENTO-3-SPLIT": 3,
        "BENTO-6-GRID": 6,
    }
    expected = expected_map.get(layout, 1 if layout.startswith("BENTO-1") else 0)
    if cnt == expected:
        return f"정상 ({cnt}개 매핑)"
    return f"오류: 분할수 불일치 ({cnt}개 입력됨)"


def _require_project(conn: sqlite3.Connection, project_code: Optional[str] = None) -> sqlite3.Row:
    proj = project_repo.get_project(conn, project_code)
    if proj is None:
        raise ValueError(f"활성 프로젝트가 없습니다: {project_code or ''}")
    return proj


def read_project_config(conn: sqlite3.Connection, project_code: Optional[str] = None) -> Dict:
    proj = _require_project(conn, project_code)
    cfg_raw = project_repo.get_config(conn, proj["id"])
    config = {key: ("" if cfg_raw.get(key) is None else str(cfg_raw.get(key))) for key, _ in sm.CONFIG_CELLS}
    return {"excel_file": f"oxh.db ({proj['code']})", "project_code": proj["code"], "config": config}


def save_project_config(conn: sqlite3.Connection, config_data: Dict, project_code: Optional[str] = None,
                        channel: str = "web", actor: str = "web") -> Dict:
    proj = _require_project(conn, project_code)
    pid = proj["id"]
    now = coredb.now_iso()
    valid_keys = {k for k, _ in sm.CONFIG_CELLS}

    with coredb.transaction(conn):
        for key, raw_val in config_data.items():
            if key not in valid_keys:
                continue
            val = _clean_val(raw_val)
            old_row = conn.execute(
                "SELECT value FROM project_config WHERE project_id = ? AND key = ?", (pid, key)
            ).fetchone()
            old_val = old_row[0] if old_row else None
            conn.execute(
                "INSERT INTO project_config(project_id, key, value) VALUES(?, ?, ?) "
                "ON CONFLICT(project_id, key) DO UPDATE SET value = excluded.value",
                (pid, key, val),
            )
            if (old_val or "") != (val or ""):
                repo.write_audit(
                    conn, now, channel, "project_config", "update",
                    entity_code=proj["code"], field=key, old_value=old_val, new_value=val, actor=actor,
                )
        if "Project_Name" in config_data or "Client_Name" in config_data:
            new_name = _clean_val(config_data.get("Project_Name")) or proj["name"]
            new_client = _clean_val(config_data.get("Client_Name")) if "Client_Name" in config_data else proj["client_name"]
            conn.execute(
                "UPDATE project SET name = ?, client_name = ?, updated_at = ? WHERE id = ?",
                (new_name, new_client, now, pid),
            )

    return {"status": "saved", "sheet": "사업_기본설정", "project_code": proj["code"]}


def _known_code_maps(conn: sqlite3.Connection) -> Tuple[Dict[str, str], Dict[str, str], Dict[str, str]]:
    feat = {r[0].upper(): r[0] for r in conn.execute("SELECT code FROM feature WHERE status <> 'deprecated'").fetchall()}
    hr = {r[0].upper(): r[0] for r in conn.execute("SELECT code FROM personnel WHERE status <> 'deprecated'").fetchall()}
    ref = {r[0].upper(): r[0] for r in conn.execute("SELECT code FROM reference_record WHERE status <> 'deprecated'").fetchall()}
    return feat, hr, ref


def read_project_table(conn: sqlite3.Connection, table_key: str, project_code: Optional[str] = None) -> Dict:
    if table_key not in PROJECT_TABLE_META:
        raise ValueError(f"프로젝트 테이블이 아닙니다: {table_key}")

    proj = _require_project(conn, project_code)
    pid = proj["id"]
    meta = PROJECT_TABLE_META[table_key]
    rows: List[Dict] = []

    if table_key == "rfp":
        db_rows = conn.execute(
            "SELECT * FROM requirement WHERE project_id = ? ORDER BY COALESCE(sort, 999999), id", (pid,)
        ).fetchall()
        for r in db_rows:
            d = dict(r)
            rows.append({k: ("" if d.get(col) is None else str(d.get(col))) for k, col in sm.REQUIREMENT["cols"].items()})

    elif table_key == "storyboard":
        slides = conn.execute(
            "SELECT * FROM storyboard_slide WHERE project_id = ? ORDER BY COALESCE(sort, 999999), id", (pid,)
        ).fetchall()
        items_by_slide = project_repo.storyboard_items(conn, pid)
        feat_info = {
            r["code"]: dict(r)
            for r in conn.execute("SELECT code, key_message, asset_type, asset_code, diagram_guide FROM feature").fetchall()
        }
        hr_info = {r["code"]: dict(r) for r in conn.execute("SELECT code, role_type, grade FROM personnel").fetchall()}
        ref_info = {r["code"]: dict(r) for r in conn.execute("SELECT code, key_message FROM reference_record").fetchall()}

        for s in slides:
            d = dict(s)
            seq_codes = []
            for it in items_by_slide.get(d["id"], []):
                code = it["feature_code"] or it["personnel_code"] or it["reference_code"] or it["req_code"]
                seq_codes.append((it["seq"], code))
            for u in json.loads(d.get("unresolved_json") or "[]"):
                seq_codes.append((u["seq"], u["code"]))
            mapped_str = ", ".join(c for _, c in sorted(seq_codes))
            primary = sorted(seq_codes)[0][1] if seq_codes else ""

            auto_gov, auto_asset, auto_guide = "", "", ""
            if primary:
                if primary in feat_info:
                    fi = feat_info[primary]
                    auto_gov = fi.get("key_message") or ""
                    auto_asset = f"[{fi.get('asset_type') or ''}] {fi.get('asset_code') or ''}".strip()
                    auto_guide = fi.get("diagram_guide") or ""
                elif primary in hr_info:
                    hi = hr_info[primary]
                    auto_gov = f"[{hi.get('role_type') or ''} / {hi.get('grade') or ''}]"
                    auto_asset = "[MANUAL] 수행조직/인력표"
                    auto_guide = "수행조직도 및 역할별 담당업무 표 배치"
                elif primary in ref_info:
                    auto_gov = ref_info[primary].get("key_message") or ""
                    auto_asset = "[MANUAL] 수행실적 카드"
                    auto_guide = "주요 유사 사업 레퍼런스 요약 카드 배치"
                else:
                    auto_gov = "미매칭 코드"

            item = {k: ("" if d.get(col) is None else str(d.get(col))) for k, col in sm.STORYBOARD["cols"].items()}
            item["Mapped_IDs"] = mapped_str
            item["Precheck_Status"] = evaluate_storyboard_precheck(item.get("Layout_Code", ""), mapped_str)
            item["Primary_ID"] = primary
            item["Auto_Governing_Msg"] = auto_gov
            item["Auto_Asset_Info"] = auto_asset
            item["Auto_Diagram_Guide"] = auto_guide
            rows.append(item)

    return {
        "excel_file": f"oxh.db ({proj['code']})",
        "sheet": meta["sheet"],
        "headers": meta["headers"],
        "kor_labels": meta["kor_labels"],
        "count": len(rows),
        "rows": rows,
    }


def _save_storyboard_items(conn: sqlite3.Connection, slide_id: int, layout: str, raw_mapped: Optional[str],
                           feat_map: Dict[str, str], hr_map: Dict[str, str], ref_map: Dict[str, str]) -> Optional[str]:
    conn.execute("DELETE FROM storyboard_item WHERE slide_id = ?", (slide_id,))
    tokens = [t.strip() for t in _SPLIT_IDS.split(raw_mapped or "") if t.strip()]
    items, unresolved = [], []
    lay_up = (layout or "").strip().upper()

    for seq, tok in enumerate(tokens, start=1):
        up = tok.upper()
        row = {"slide_id": slide_id, "seq": seq, "feature_code": None, "personnel_code": None, "reference_code": None, "req_code": None}
        if lay_up == sm.TABLE_COMPLIANCE:
            row["req_code"] = up
        elif up.startswith(sm.PERSONNEL_PREFIX) and up in hr_map:
            row["personnel_code"] = hr_map[up]
        elif up.startswith(sm.REFERENCE_PREFIX) and up in ref_map:
            row["reference_code"] = ref_map[up]
        elif up in feat_map:
            row["feature_code"] = feat_map[up]
        else:
            unresolved.append({"seq": seq, "code": tok})
            continue
        items.append(row)

    repo.insert_rows(conn, "storyboard_item", items)
    return json.dumps(unresolved, ensure_ascii=False) if unresolved else None


def upsert_project_record(conn: sqlite3.Connection, table_key: str, record: Dict,
                          project_code: Optional[str] = None, channel: str = "web", actor: str = "web") -> Dict:
    if table_key not in PROJECT_TABLE_META:
        raise ValueError(f"프로젝트 테이블이 아닙니다: {table_key}")

    proj = _require_project(conn, project_code)
    pid = proj["id"]
    feat_map, hr_map, ref_map = _known_code_maps(conn)
    known_codes = set(feat_map) | set(hr_map) | set(ref_map)
    warnings = validate_record(table_key, record, known_codes=known_codes)
    now = coredb.now_iso()

    with coredb.transaction(conn):
        if table_key == "rfp":
            pk = _clean_val(record.get("Req_ID"))
            existing = conn.execute(
                "SELECT id FROM requirement WHERE project_id = ? AND req_code = ?", (pid, pk)
            ).fetchone()
            vals = (
                _clean_val(record.get("Category")),
                _clean_val(record.get("Req_Name")),
                _clean_val(record.get("Req_Detail")),
                _clean_val(record.get("Compliance")),
                _clean_val(record.get("Note")),
            )
            if existing:
                conn.execute(
                    "UPDATE requirement SET category=?, req_name=?, req_detail=?, compliance=?, note=? WHERE id=?",
                    (*vals, existing["id"]),
                )
                mode = "updated"
            else:
                max_sort = conn.execute("SELECT COALESCE(MAX(sort), 4) FROM requirement WHERE project_id = ?", (pid,)).fetchone()[0]
                conn.execute(
                    "INSERT INTO requirement(project_id, req_code, category, req_name, req_detail, compliance, note, sort) "
                    "VALUES(?, ?, ?, ?, ?, ?, ?, ?)",
                    (pid, pk, *vals, max_sort + 1),
                )
                mode = "inserted"
            repo.write_audit(conn, now, channel, "requirement", mode, entity_code=f"{proj['code']}:{pk}", actor=actor)

        elif table_key == "storyboard":
            pk = _clean_val(record.get("Slide_No"))
            existing = conn.execute(
                "SELECT id FROM storyboard_slide WHERE project_id = ? AND slide_no = ?", (pid, pk)
            ).fetchone()
            layout = _clean_val(record.get("Layout_Code"))
            vals = (
                _clean_val(record.get("Section_Path")),
                _clean_val(record.get("RFP_Req_ID")),
                _clean_val(record.get("RFP_Req_Summary")),
                _clean_val(record.get("Slide_Title")),
                layout,
                _clean_val(record.get("Customized_Content")),
                _clean_val(record.get("Designer_Layout_Spec")),
                _clean_val(record.get("Gov_Override")),
            )
            if existing:
                slide_id = existing["id"]
                conn.execute(
                    "UPDATE storyboard_slide SET section_path=?, rfp_req_ref=?, rfp_req_summary=?, slide_title=?, "
                    "layout_code=?, customized_content=?, designer_layout_spec=?, gov_override=? WHERE id=?",
                    (*vals, slide_id),
                )
                mode = "updated"
            else:
                max_sort = conn.execute("SELECT COALESCE(MAX(sort), 4) FROM storyboard_slide WHERE project_id = ?", (pid,)).fetchone()[0]
                slide_id = conn.execute(
                    "INSERT INTO storyboard_slide(project_id, slide_no, section_path, rfp_req_ref, rfp_req_summary, "
                    "slide_title, layout_code, customized_content, designer_layout_spec, gov_override, sort) "
                    "VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (pid, pk, *vals, max_sort + 1),
                ).lastrowid
                mode = "inserted"

            unresolved = _save_storyboard_items(conn, slide_id, layout or "", record.get("Mapped_IDs"), feat_map, hr_map, ref_map)
            conn.execute("UPDATE storyboard_slide SET unresolved_json = ? WHERE id = ?", (unresolved, slide_id))
            repo.write_audit(conn, now, channel, "storyboard_slide", mode, entity_code=f"{proj['code']}:{pk}", actor=actor)

    return {
        "status": "saved",
        "mode": mode,
        "pk": pk,
        "sheet": PROJECT_TABLE_META[table_key]["sheet"],
        "warnings": warnings,
    }


def delete_project_record(conn: sqlite3.Connection, table_key: str, pk_val: str,
                          project_code: Optional[str] = None, channel: str = "web", actor: str = "web") -> Dict:
    if table_key not in PROJECT_TABLE_META:
        raise ValueError(f"프로젝트 테이블이 아닙니다: {table_key}")

    proj = _require_project(conn, project_code)
    pid = proj["id"]
    pk = (pk_val or "").strip()
    now = coredb.now_iso()

    with coredb.transaction(conn):
        if table_key == "rfp":
            cur = conn.execute("DELETE FROM requirement WHERE project_id = ? AND req_code = ?", (pid, pk))
            entity = "requirement"
        else:
            cur = conn.execute("DELETE FROM storyboard_slide WHERE project_id = ? AND slide_no = ?", (pid, pk))
            entity = "storyboard_slide"
        if cur.rowcount == 0:
            raise KeyError(f"삭제할 코드({pk})를 찾을 수 없습니다.")
        repo.write_audit(conn, now, channel, entity, "delete", entity_code=f"{proj['code']}:{pk}", actor=actor)

    return {"status": "deleted", "pk": pk, "sheet": PROJECT_TABLE_META[table_key]["sheet"]}


def bulk_upsert_tsv(conn: sqlite3.Connection, table_key: str, tsv_text: str, replace_all: bool = False,
                    project_code: Optional[str] = None, auto_images_dir: Optional[Path] = None) -> Dict:
    if table_key not in {"rfp", "storyboard", "func"}:
        raise ValueError("일괄 붙여넣기는 rfp, storyboard, func 테이블만 지원합니다.")

    lines = [ln for ln in (tsv_text or "").splitlines() if ln.strip()]
    if not lines:
        raise ValueError("붙여넣은 데이터가 비어 있습니다.")

    skip_headers = {"Req_ID", "Slide_No", "Func_ID", "요구사항 고유번호", "장표 번호", "신규 기능코드"}
    if table_key == "storyboard":
        editable = ["Slide_No", "Section_Path", "RFP_Req_ID", "RFP_Req_Summary", "Slide_Title", "Layout_Code", "Mapped_IDs"]
    elif table_key == "func":
        editable = ["Func_ID", "Product", "Category_L", "Category_M", "RFP_Keywords", "Key_Message", "Detail_Body", "Asset_Type"]
    else:
        editable = PROJECT_TABLE_META["rfp"]["headers"]

    proj = _require_project(conn, project_code)
    pid = proj["id"]

    if replace_all and table_key in {"rfp", "storyboard"}:
        with coredb.transaction(conn):
            if table_key == "rfp":
                conn.execute("DELETE FROM requirement WHERE project_id = ?", (pid,))
            else:
                conn.execute("DELETE FROM storyboard_slide WHERE project_id = ?", (pid,))

    saved_count = 0
    for line in lines:
        cols = [c.strip() for c in line.split("\t")]
        if not cols or not cols[0] or cols[0] in skip_headers:
            continue
        rec = {}
        for i, h_name in enumerate(editable):
            if i < len(cols):
                rec[h_name] = cols[i].replace(" // ", "\n").replace("//", "\n").strip()

        if table_key == "func":
            pk_val = rec["Func_ID"]
            a_type = (rec.get("Asset_Type") or "UI").strip().upper()
            rec["Asset_Type"] = a_type
            rec["Asset_Code"] = f"{a_type}_{pk_val.replace('-', '_')}"
            rec["Body_Short"] = rec.get("Detail_Body", "")
            rec["Short_Status"] = "자동초안(검수 필요)"
            rec["Reco_Layouts"] = "BENTO-3-SPLIT, BENTO-6-GRID"
            catalog_service.upsert_catalog_record(
                conn, "func", rec, sync_asset=True, auto_images_dir=auto_images_dir, channel="bulk_tsv"
            )
        else:
            upsert_project_record(conn, table_key, rec, project_code=proj["code"], channel="bulk_tsv")
        saved_count += 1

    sheet = catalog_service.TABLE_META["func"]["sheet"] if table_key == "func" else PROJECT_TABLE_META[table_key]["sheet"]
    return {"status": "bulk_saved", "count": saved_count, "sheet": sheet}


def find_unregistered_storyboard_ids(conn: sqlite3.Connection, project_code: Optional[str] = None) -> List[Dict]:
    proj = _require_project(conn, project_code)
    slides = conn.execute(
        "SELECT slide_no, slide_title, rfp_req_summary, rfp_req_ref, unresolved_json "
        "FROM storyboard_slide WHERE project_id = ? AND unresolved_json IS NOT NULL ORDER BY sort",
        (proj["id"],),
    ).fetchall()
    missing_map: Dict[str, Dict] = {}
    for s in slides:
        for u in json.loads(s["unresolved_json"] or "[]"):
            code = str(u.get("code") or "").strip()
            if not code or code.upper().startswith((sm.PERSONNEL_PREFIX, sm.REFERENCE_PREFIX)):
                continue
            if code not in missing_map:
                missing_map[code] = {
                    "Func_ID": code,
                    "slides": [s["slide_no"]],
                    "suggested_title": s["slide_title"] or code,
                    "suggested_summary": s["rfp_req_summary"] or "",
                    "rfp_req_id": s["rfp_req_ref"] or "",
                }
            elif s["slide_no"] not in missing_map[code]["slides"]:
                missing_map[code]["slides"].append(s["slide_no"])
    return list(missing_map.values())


# =====================================================================
# Phase 1c: 다중 프로젝트 관리 · Override · project_only 승격
# =====================================================================
def _safe_folder_slug(name: str) -> str:
    cleaned = re.sub(r'[\\/:*?"<>|]+', "_", (name or "").strip())
    return cleaned[:40] or "project"


def list_projects(conn: sqlite3.Connection, include_archived: bool = False) -> Dict:
    active = project_repo.get_project(conn)
    active_code = active["code"] if active else None
    rows = [dict(r) for r in project_repo.list_projects(conn, include_archived=include_archived)]
    for r in rows:
        r["is_active"] = (r["code"] == active_code)
    return {"active_project_code": active_code, "count": len(rows), "projects": rows}


def switch_active_project(conn: sqlite3.Connection, project_code: str, actor: str = "web") -> Dict:
    code = (project_code or "").strip()
    proj = project_repo.get_project(conn, code)
    if proj is None:
        raise KeyError(f"프로젝트를 찾을 수 없습니다: {code}")
    now = coredb.now_iso()
    with coredb.transaction(conn):
        coredb.set_meta(conn, "active_project_code", proj["code"])
        repo.write_audit(conn, now, "web", "project", "switch_active", entity_code=proj["code"], actor=actor)
    return {"status": "switched", "active_project_code": proj["code"], "project": dict(proj)}


def create_project(
    conn: sqlite3.Connection,
    name: str,
    client_name: str = "",
    target_product: str = "SecureGate V4.0",
    page_format: str = "세로 A4",
    workspace_root: Optional[Path] = None,
    actor: str = "web",
) -> Dict:
    clean_name = (name or "").strip()
    if not clean_name:
        raise ValueError("사업명(name)은 필수입니다.")

    from datetime import datetime
    year = datetime.now().year
    prefix = f"PRJ-{year}-"
    existing_codes = [r[0] for r in conn.execute("SELECT code FROM project WHERE code LIKE ?", (f"{prefix}%",)).fetchall()]
    nums = [int(c[len(prefix):]) for c in existing_codes if c[len(prefix):].isdigit()]
    new_code = f"{prefix}{(max(nums) + 1) if nums else 1:03d}"

    now = coredb.now_iso()
    clean_client = _clean_val(client_name)
    defaults = {
        "Project_Name": clean_name,
        "Client_Name": clean_client,
        "Page_Format": (page_format or "세로 A4").strip(),
        "Target_Product": (target_product or "SecureGate V4.0").strip(),
        "Strict_Precheck": "ON",
        "Submission_Date": None,
        "Total_Pages": None,
        "Binding_Guide": "OFF",
        "Build_Only": None,
        "Font_Check": "ON",
    }

    with coredb.transaction(conn):
        pid = repo.insert_row(conn, "project", {
            "code": new_code,
            "name": clean_name,
            "client_name": clean_client,
            "status": "active",
            "created_at": now,
            "updated_at": now,
        })
        repo.insert_rows(conn, "project_config", [{"project_id": pid, "key": k, "value": v} for k, v in defaults.items()])
        coredb.set_meta(conn, "active_project_code", new_code)
        repo.write_audit(conn, now, "web", "project", "create", entity_code=new_code, new_value=clean_name, actor=actor)

    project_dir = None
    if workspace_root:
        project_dir = Path(workspace_root) / "projects" / f"{new_code}_{_safe_folder_slug(clean_name)}"
        for sub in ("00_원본", "10_편집용엑셀", "90_결과물"):
            (project_dir / sub).mkdir(parents=True, exist_ok=True)

    return {
        "status": "created",
        "project_code": new_code,
        "project_dir": str(project_dir) if project_dir else None,
    }


def set_project_status(conn: sqlite3.Connection, project_code: str, status: str, actor: str = "web") -> Dict:
    if status not in ("active", "submitted", "archived"):
        raise ValueError(f"허용되지 않는 프로젝트 상태입니다: {status}")
    proj = project_repo.get_project(conn, project_code)
    if proj is None:
        raise KeyError(f"프로젝트를 찾을 수 없습니다: {project_code}")
    now = coredb.now_iso()
    with coredb.transaction(conn):
        conn.execute("UPDATE project SET status = ?, updated_at = ? WHERE id = ?", (status, now, proj["id"]))
        repo.write_audit(
            conn, now, "web", "project", "status_change",
            entity_code=proj["code"], old_value=proj["status"], new_value=status, actor=actor,
        )
        # 활성 프로젝트를 보관 처리하면 다른 active 프로젝트로 전환
        if status == "archived" and coredb.get_meta(conn, "active_project_code") == proj["code"]:
            fallback = conn.execute("SELECT code FROM project WHERE status = 'active' ORDER BY id LIMIT 1").fetchone()
            coredb.set_meta(conn, "active_project_code", fallback[0] if fallback else None)
    return {"status": "updated", "project_code": proj["code"], "project_status": status}


def list_feature_overrides(conn: sqlite3.Connection, project_code: Optional[str] = None) -> Dict:
    proj = _require_project(conn, project_code)
    items = [dict(r) for r in project_repo.list_overrides(conn, proj["id"])]
    return {"project_code": proj["code"], "count": len(items), "overrides": items}


def upsert_feature_override(
    conn: sqlite3.Connection,
    feature_code: str,
    fields: Dict,
    project_code: Optional[str] = None,
    actor: str = "web",
) -> Dict:
    proj = _require_project(conn, project_code)
    fcode = (feature_code or "").strip()
    if not conn.execute("SELECT 1 FROM feature WHERE code = ?", (fcode,)).fetchone():
        raise KeyError(f"마스터 기능을 찾을 수 없습니다: {fcode}")
    now = coredb.now_iso()
    vals = (
        proj["id"],
        fcode,
        _clean_val(fields.get("Category_M") if "Category_M" in fields else fields.get("category_m")),
        _clean_val(fields.get("Key_Message") if "Key_Message" in fields else fields.get("key_message")),
        _clean_val(fields.get("Detail_Body") if "Detail_Body" in fields else fields.get("detail_body")),
        _clean_val(fields.get("Title_Short") if "Title_Short" in fields else fields.get("title_short")),
        _clean_val(fields.get("Body_Short") if "Body_Short" in fields else fields.get("body_short")),
        _clean_val(fields.get("Diagram_Guide") if "Diagram_Guide" in fields else fields.get("diagram_guide")),
        now,
        actor,
    )
    with coredb.transaction(conn):
        conn.execute(
            "INSERT INTO feature_override (project_id, feature_code, category_m, key_message, detail_body, "
            "title_short, body_short, diagram_guide, updated_at, updated_by) VALUES (?,?,?,?,?,?,?,?,?,?) "
            "ON CONFLICT(project_id, feature_code) DO UPDATE SET category_m=excluded.category_m, "
            "key_message=excluded.key_message, detail_body=excluded.detail_body, title_short=excluded.title_short, "
            "body_short=excluded.body_short, diagram_guide=excluded.diagram_guide, "
            "updated_at=excluded.updated_at, updated_by=excluded.updated_by",
            vals,
        )
        repo.write_audit(
            conn, now, "web", "feature_override", "upsert",
            entity_code=f"{proj['code']}:{fcode}", actor=actor,
        )
    return {"status": "saved", "project_code": proj["code"], "feature_code": fcode}


def delete_feature_override(conn: sqlite3.Connection, feature_code: str,
                            project_code: Optional[str] = None, actor: str = "web") -> Dict:
    proj = _require_project(conn, project_code)
    fcode = (feature_code or "").strip()
    now = coredb.now_iso()
    with coredb.transaction(conn):
        cur = conn.execute(
            "DELETE FROM feature_override WHERE project_id = ? AND feature_code = ?",
            (proj["id"], fcode),
        )
        if cur.rowcount == 0:
            raise KeyError(f"해당 사업에 덮어쓰기 설정이 없습니다: {fcode}")
        repo.write_audit(conn, now, "web", "feature_override", "delete", entity_code=f"{proj['code']}:{fcode}", actor=actor)
    return {"status": "deleted", "project_code": proj["code"], "feature_code": fcode}


def promote_feature(conn: sqlite3.Connection, src_code: str, new_code: Optional[str] = None, actor: str = "web") -> Dict:
    """project_only(또는 draft) 기능을 공용 마스터(verified)로 승격합니다."""
    from core.services import taxonomy_service

    src = (src_code or "").strip()
    orig_row = conn.execute("SELECT * FROM feature WHERE code = ?", (src,)).fetchone()
    if orig_row is None:
        raise KeyError(f"기능 코드를 찾을 수 없습니다: {src}")
    orig = dict(orig_row)
    if orig["status"] == "deprecated":
        raise ValueError(f"이미 폐기된 기능입니다: {src}")

    now = coredb.now_iso()
    target_code = (new_code or "").strip()
    if not target_code:
        if src.upper().startswith(sm.SG_NEW_PREFIX):
            prefix = taxonomy_service.resolve_category_prefix(conn, orig.get("category_l") or "")
            all_codes = [r[0] for r in conn.execute("SELECT code FROM feature").fetchall()]
            target_code = taxonomy_service.next_seq_for_prefix(all_codes, prefix)
        else:
            target_code = src

    with coredb.transaction(conn):
        if target_code == src:
            conn.execute(
                "UPDATE feature SET status='verified', origin_project_id=NULL, verified_at=?, "
                "revision=revision+1, updated_at=?, updated_by=? WHERE code=?",
                (now[:10], now, actor, src),
            )
            repo.write_audit(conn, now, "promote", "feature", "promote", entity_code=src, new_value="verified", actor=actor)
        else:
            if conn.execute("SELECT 1 FROM feature WHERE code = ?", (target_code,)).fetchone():
                raise ValueError(f"대상 코드가 이미 존재합니다: {target_code}")
            new_row = dict(orig)
            new_row.update(
                code=target_code, status="verified", origin_project_id=None, replaced_by=None,
                source_ref=f"promote:{src}", verified_at=now[:10], revision=1,
                created_at=now, updated_at=now, updated_by=actor,
            )
            repo.insert_row(conn, "feature", new_row)
            conn.execute(
                "UPDATE feature SET status='deprecated', replaced_by=?, revision=revision+1, updated_at=?, updated_by=? WHERE code=?",
                (target_code, now, actor, src),
            )
            conn.execute("UPDATE storyboard_item SET feature_code=? WHERE feature_code=?", (target_code, src))
            repo.write_audit(conn, now, "promote", "feature", "promote", entity_code=src, new_value=target_code, actor=actor)

    return {"status": "promoted", "src_code": src, "new_code": target_code}
