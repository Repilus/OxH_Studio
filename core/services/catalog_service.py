# -*- coding: utf-8 -*-
"""
core/services/catalog_service.py — 공용 마스터 자산(func/hr/ref/asset) CRUD + 변경이력(audit_log)
기존 db_manager.read_table / upsert_record / delete_record 응답 스키마와 100% 호환됩니다.
"""
from __future__ import annotations

import json
import re
import sqlite3
from pathlib import Path
from typing import Dict, List, Optional

from core import db as coredb
from core import seeds
from core import sheet_map as sm
from core.repositories import base as repo
from core.validators.save_validator import validate_record

_PAREN_RE = re.compile(r"\s*[\(（][^\)）]*[\)）]")

TABLE_META = {
    "func": {
        "sheet": "기능_DB",
        "headers": [
            "Func_ID", "Product", "Category_L", "Category_M", "RFP_Keywords",
            "Key_Message", "Detail_Body", "Asset_Type", "Asset_Code", "Valid_Until",
            "Diagram_Guide", "Cert_Ref", "Title_Short", "Body_Short", "Short_Status", "Reco_Layouts",
        ],
        "kor_labels": [
            "기능 고유코드", "대상 솔루션", "대분류", "중분류 (기능명)", "RFP 매칭 키워드",
            "핵심 헤드메시지", "상세 설명 본문", "시각자산 유형", "시각자산 순수코드", "인증 유효기간",
            "작도 / 배치 가이드", "관련 인증 및 규격", "축약 제목", "축약 본문", "축약 본문 검수 상태", "권장 레이아웃",
        ],
    },
    "hr": {
        "sheet": "인력_DB",
        "headers": [
            "HR_ID", "Role_Type", "Grade", "Exp_Years", "Core_Career", "Cert_List", "Assigned_Task",
            "Person_Name", "Affiliation", "Department", "Position", "Age", "Education",
            "Mission", "Part_Period", "Part_Rate", "Input_MM", "Career_Table_Rows",
        ],
        "kor_labels": [
            "인력 고유코드", "담당 역할", "기술 등급", "경력 연차", "핵심 경력", "보유 자격증", "주요 담당 업무",
            "성명", "소속", "소속 부서", "직책", "연령", "최종 학력", "사업참여임무", "사업참여기간", "참여율", "투입 M/M", "상세 경력표",
        ],
    },
    "ref": {
        "sheet": "실적_DB",
        "headers": [
            "Ref_ID", "Sector", "Client_Name", "Project_Name", "Period",
            "Supplied_Product", "Key_Message", "Scope_Detail", "Cert_Status",
        ],
        "kor_labels": [
            "실적 고유코드", "분야 분류", "발주처 (고객사)", "사업명", "수행 기간",
            "적용 솔루션", "핵심 성과 메시지", "구축 범위 및 주요 수행 내용", "실적증명원 유무",
        ],
    },
    "asset": {
        "sheet": "자산_대장",
        "headers": [
            "Asset_Code", "Asset_Type", "Valid_Until", "Used_By", "Source_Location",
            "Candidates", "Selected_File", "Review", "Note",
        ],
        "kor_labels": [
            "시각자산 코드", "유형", "유효기간 만료일", "사용 기능 코드", "원본 위치",
            "추출 후보 파일", "편입할 파일명", "검수", "비고",
        ],
    },
}


def _clean_val(val) -> Optional[str]:
    if val is None:
        return None
    s = str(val).strip()
    return s if s != "" else None


def _match_product_code(conn: sqlite3.Connection, raw: Optional[str]) -> Optional[str]:
    if not raw:
        return None
    s = raw.strip()
    row = conn.execute("SELECT code FROM product WHERE name = ?", (s,)).fetchone()
    if row:
        return row[0]
    base = _PAREN_RE.sub("", s).strip()
    row = conn.execute("SELECT code FROM product WHERE name = ?", (base,)).fetchone()
    return row[0] if row else None


def _log_field_diffs(conn: sqlite3.Connection, at: str, channel: str, entity: str, code: str,
                     old: Optional[Dict], new: Dict, actor: str = "web") -> None:
    if old is None:
        repo.write_audit(conn, at, channel, entity, "insert", entity_code=code, actor=actor)
        return
    changed = 0
    for k, nv in new.items():
        if k in ("updated_at", "updated_by", "revision", "created_at"):
            continue
        ov = old.get(k)
        if (ov or "") != (nv or ""):
            repo.write_audit(
                conn, at, channel, entity, "update", entity_code=code, field=k,
                old_value=None if ov is None else str(ov),
                new_value=None if nv is None else str(nv),
                actor=actor,
            )
            changed += 1
    if changed == 0:
        repo.write_audit(conn, at, channel, entity, "touch", entity_code=code, actor=actor)


def read_catalog_table(conn: sqlite3.Connection, table_key: str, include_deprecated: bool = False) -> Dict:
    if table_key not in TABLE_META:
        raise ValueError(f"공용 자산 테이블이 아닙니다: {table_key}")

    meta = TABLE_META[table_key]
    rows: List[Dict] = []
    where_sql = "" if include_deprecated else " WHERE status <> 'deprecated'"

    if table_key == "func":
        asset_valid = {
            r["code"]: r["valid_until"]
            for r in conn.execute("SELECT code, valid_until FROM asset").fetchall()
        }
        db_rows = conn.execute(
            f"SELECT * FROM feature{where_sql} ORDER BY COALESCE(sheet_row, 999999), code"
        ).fetchall()
        for r in db_rows:
            d = dict(r)
            item = {k: ("" if d.get(col) is None else str(d.get(col))) for k, col in sm.FEATURE["cols"].items()}
            vu = asset_valid.get(d["asset_code"]) if d.get("asset_code") else None
            if not vu and d.get("extra_json"):
                vu = json.loads(d["extra_json"]).get("Valid_Until")
            item["Valid_Until"] = "" if vu is None else str(vu)
            item["_status"] = d.get("status", "verified")
            item["_revision"] = d.get("revision", 1)
            rows.append(item)

    elif table_key == "hr":
        db_rows = conn.execute(
            f"SELECT p.*, pp.person_name, pp.affiliation, pp.department, pp.position, pp.age, pp.education, "
            f"pp.mission, pp.part_period, pp.part_rate, pp.input_mm, pp.career_table_rows "
            f"FROM personnel p LEFT JOIN personnel_private pp ON pp.code = p.code"
            f"{where_sql.replace('status', 'p.status')} ORDER BY COALESCE(p.sheet_row, 999999), p.code"
        ).fetchall()
        all_cols = {**sm.PERSONNEL["cols"], **sm.PERSONNEL["private_cols"]}
        for r in db_rows:
            d = dict(r)
            item = {k: ("" if d.get(col) is None else str(d.get(col))) for k, col in all_cols.items()}
            item["_status"] = d.get("status", "verified")
            rows.append(item)

    elif table_key == "ref":
        db_rows = conn.execute(
            f"SELECT * FROM reference_record{where_sql} ORDER BY COALESCE(sheet_row, 999999), code"
        ).fetchall()
        for r in db_rows:
            d = dict(r)
            item = {k: ("" if d.get(col) is None else str(d.get(col))) for k, col in sm.REFERENCE["cols"].items()}
            item["_status"] = d.get("status", "verified")
            rows.append(item)

    elif table_key == "asset":
        db_rows = conn.execute(
            f"SELECT * FROM asset{where_sql} ORDER BY COALESCE(sheet_row, 999999), code"
        ).fetchall()
        for r in db_rows:
            d = dict(r)
            item = {k: ("" if d.get(col) is None else str(d.get(col))) for k, col in sm.ASSET["cols"].items()}
            item["_status"] = d.get("status", "verified")
            rows.append(item)

    return {
        "excel_file": "oxh.db (SQLite SSoT)",
        "sheet": meta["sheet"],
        "headers": meta["headers"],
        "kor_labels": meta["kor_labels"],
        "count": len(rows),
        "rows": rows,
    }


def _upsert_asset_in_tx(conn: sqlite3.Connection, record: Dict, now: str, channel: str, actor: str) -> str:
    code = _clean_val(record.get("Asset_Code"))
    if not code:
        raise ValueError("필수 고유코드(Asset_Code) 값이 비어 있습니다.")
    code = code.upper()
    existing_row = conn.execute("SELECT * FROM asset WHERE code = ?", (code,)).fetchone()
    existing = dict(existing_row) if existing_row else None

    if existing:
        # Used_By는 기존 목록에 추가 병합
        new_used = _clean_val(record.get("Used_By"))
        used_raw = existing.get("used_by_raw")
        if new_used:
            parts = [x.strip() for x in (used_raw or "").split(",") if x.strip()]
            if new_used not in parts:
                parts.append(new_used)
            used_raw = ", ".join(parts)

        updated = {
            "asset_type": (_clean_val(record.get("Asset_Type")) or existing["asset_type"]).upper(),
            "valid_until": _clean_val(record.get("Valid_Until")) if "Valid_Until" in record else existing.get("valid_until"),
            "used_by_raw": used_raw,
            "source_location": _clean_val(record.get("Source_Location")) if record.get("Source_Location") else existing.get("source_location"),
            "candidates": _clean_val(record.get("Candidates")) if "Candidates" in record else existing.get("candidates"),
            "selected_file": _clean_val(record.get("Selected_File")) if record.get("Selected_File") else existing.get("selected_file"),
            "review_status": _clean_val(record.get("Review")) if record.get("Review") else existing.get("review_status"),
            "note": _clean_val(record.get("Note")) if record.get("Note") else existing.get("note"),
            "revision": int(existing.get("revision") or 1) + 1,
            "updated_at": now,
            "updated_by": actor,
        }
        conn.execute(
            "UPDATE asset SET asset_type=?, valid_until=?, used_by_raw=?, source_location=?, candidates=?, "
            "selected_file=?, review_status=?, note=?, revision=?, updated_at=?, updated_by=? WHERE code=?",
            (
                updated["asset_type"], updated["valid_until"], updated["used_by_raw"], updated["source_location"],
                updated["candidates"], updated["selected_file"], updated["review_status"], updated["note"],
                updated["revision"], updated["updated_at"], updated["updated_by"], code,
            ),
        )
        _log_field_diffs(conn, now, channel, "asset", code, existing, updated, actor)
        return "updated"

    new_row = {
        "code": code,
        "asset_type": (_clean_val(record.get("Asset_Type")) or "UI").upper(),
        "valid_until": _clean_val(record.get("Valid_Until")),
        "used_by_raw": _clean_val(record.get("Used_By")),
        "source_location": _clean_val(record.get("Source_Location")),
        "candidates": _clean_val(record.get("Candidates")),
        "selected_file": _clean_val(record.get("Selected_File")),
        "review_status": _clean_val(record.get("Review")),
        "note": _clean_val(record.get("Note")),
        "status": "verified",
        "revision": 1,
        "created_at": now,
        "updated_at": now,
        "updated_by": actor,
    }
    repo.insert_row(conn, "asset", new_row)
    _log_field_diffs(conn, now, channel, "asset", code, None, new_row, actor)
    return "inserted"


def upsert_catalog_record(
    conn: sqlite3.Connection,
    table_key: str,
    record: Dict,
    sync_asset: bool = False,
    auto_images_dir: Optional[Path] = None,
    channel: str = "web",
    actor: str = "web",
) -> Dict:
    if table_key not in TABLE_META:
        raise ValueError(f"공용 자산 테이블이 아닙니다: {table_key}")

    warnings = validate_record(table_key, record, auto_images_dir=auto_images_dir)
    now = coredb.now_iso()

    with coredb.transaction(conn):
        if table_key == "asset":
            pk = _clean_val(record.get("Asset_Code")).upper()
            mode = _upsert_asset_in_tx(conn, record, now, channel, actor)

        elif table_key == "func":
            pk = _clean_val(record.get("Func_ID"))
            existing_row = conn.execute("SELECT * FROM feature WHERE code = ?", (pk,)).fetchone()
            existing = dict(existing_row) if existing_row else None

            a_code = _clean_val(record.get("Asset_Code"))
            a_code_up = a_code.upper() if a_code and a_code.upper() != "NONE" else None
            a_type = (_clean_val(record.get("Asset_Type")) or "NONE").upper()

            if a_code_up and (sync_asset or conn.execute("SELECT 1 FROM asset WHERE code = ?", (a_code_up,)).fetchone() is None):
                _upsert_asset_in_tx(
                    conn,
                    {
                        "Asset_Code": a_code_up,
                        "Asset_Type": a_type if a_type in ("UI", "DIAG", "CERT") else "UI",
                        "Valid_Until": record.get("Valid_Until"),
                        "Used_By": pk,
                        "Note": f"[웹 기능_DB 연동] {record.get('Category_M', '')}",
                    },
                    now, channel, actor,
                )
            elif a_code_up and "Valid_Until" in record:
                # Valid_Until은 asset이 단일 원천
                conn.execute(
                    "UPDATE asset SET valid_until = ?, updated_at = ?, updated_by = ? WHERE code = ?",
                    (_clean_val(record.get("Valid_Until")), now, actor, a_code_up),
                )

            prod_name = _clean_val(record.get("Product")) or ""
            prod_code = _match_product_code(conn, prod_name)

            fields = {
                "product_name": prod_name,
                "product_code": prod_code,
                "category_l": _clean_val(record.get("Category_L")),
                "category_m": _clean_val(record.get("Category_M")),
                "rfp_keywords": _clean_val(record.get("RFP_Keywords")),
                "key_message": _clean_val(record.get("Key_Message")),
                "detail_body": _clean_val(record.get("Detail_Body")),
                "asset_type": a_type,
                "asset_code": a_code_up,
                "diagram_guide": _clean_val(record.get("Diagram_Guide")),
                "cert_ref": _clean_val(record.get("Cert_Ref")),
                "title_short": _clean_val(record.get("Title_Short")),
                "body_short": _clean_val(record.get("Body_Short")),
                "short_status": _clean_val(record.get("Short_Status")),
                "reco_layouts": _clean_val(record.get("Reco_Layouts")),
            }

            if existing:
                rev = int(existing.get("revision") or 1) + 1
                fields.update(revision=rev, updated_at=now, updated_by=actor)
                conn.execute(
                    "UPDATE feature SET product_name=?, product_code=?, category_l=?, category_m=?, rfp_keywords=?, "
                    "key_message=?, detail_body=?, asset_type=?, asset_code=?, diagram_guide=?, cert_ref=?, "
                    "title_short=?, body_short=?, short_status=?, reco_layouts=?, revision=?, updated_at=?, updated_by=? "
                    "WHERE code=?",
                    (
                        fields["product_name"], fields["product_code"], fields["category_l"], fields["category_m"],
                        fields["rfp_keywords"], fields["key_message"], fields["detail_body"], fields["asset_type"],
                        fields["asset_code"], fields["diagram_guide"], fields["cert_ref"], fields["title_short"],
                        fields["body_short"], fields["short_status"], fields["reco_layouts"], rev, now, actor, pk,
                    ),
                )
                mode = "updated"
            else:
                status = "draft" if pk.upper().startswith(sm.SG_NEW_PREFIX) else "verified"
                fields.update(code=pk, status=status, revision=1, created_at=now, updated_at=now, updated_by=actor)
                repo.insert_row(conn, "feature", fields)
                mode = "inserted"
            _log_field_diffs(conn, now, channel, "feature", pk, existing, fields, actor)

        elif table_key == "hr":
            pk = _clean_val(record.get("HR_ID"))
            existing_row = conn.execute("SELECT * FROM personnel WHERE code = ?", (pk,)).fetchone()
            existing = dict(existing_row) if existing_row else None
            pub_fields = {col: _clean_val(record.get(k)) for k, col in sm.PERSONNEL["cols"].items() if k != "HR_ID"}
            priv_fields = {col: _clean_val(record.get(k)) for k, col in sm.PERSONNEL["private_cols"].items()}

            if existing:
                rev = int(existing.get("revision") or 1) + 1
                conn.execute(
                    "UPDATE personnel SET role_type=?, grade=?, exp_years=?, core_career=?, cert_list=?, assigned_task=?, "
                    "revision=?, updated_at=?, updated_by=? WHERE code=?",
                    (
                        pub_fields["role_type"], pub_fields["grade"], pub_fields["exp_years"],
                        pub_fields["core_career"], pub_fields["cert_list"], pub_fields["assigned_task"],
                        rev, now, actor, pk,
                    ),
                )
                conn.execute(
                    "INSERT INTO personnel_private (code, person_name, affiliation, department, position, age, education, "
                    "mission, part_period, part_rate, input_mm, career_table_rows) VALUES (?,?,?,?,?,?,?,?,?,?,?,?) "
                    "ON CONFLICT(code) DO UPDATE SET person_name=excluded.person_name, affiliation=excluded.affiliation, "
                    "department=excluded.department, position=excluded.position, age=excluded.age, education=excluded.education, "
                    "mission=excluded.mission, part_period=excluded.part_period, part_rate=excluded.part_rate, "
                    "input_mm=excluded.input_mm, career_table_rows=excluded.career_table_rows",
                    (
                        pk, priv_fields["person_name"], priv_fields["affiliation"], priv_fields["department"],
                        priv_fields["position"], priv_fields["age"], priv_fields["education"], priv_fields["mission"],
                        priv_fields["part_period"], priv_fields["part_rate"], priv_fields["input_mm"],
                        priv_fields["career_table_rows"],
                    ),
                )
                mode = "updated"
            else:
                repo.insert_row(conn, "personnel", {
                    "code": pk, **pub_fields, "status": "verified", "revision": 1,
                    "created_at": now, "updated_at": now, "updated_by": actor,
                })
                repo.insert_row(conn, "personnel_private", {"code": pk, **priv_fields})
                mode = "inserted"
            _log_field_diffs(conn, now, channel, "personnel", pk, existing, pub_fields, actor)

        elif table_key == "ref":
            pk = _clean_val(record.get("Ref_ID"))
            existing_row = conn.execute("SELECT * FROM reference_record WHERE code = ?", (pk,)).fetchone()
            existing = dict(existing_row) if existing_row else None
            fields = {col: _clean_val(record.get(k)) for k, col in sm.REFERENCE["cols"].items() if k != "Ref_ID"}
            fields["product_code"] = _match_product_code(conn, fields.get("supplied_product_raw"))

            if existing:
                rev = int(existing.get("revision") or 1) + 1
                conn.execute(
                    "UPDATE reference_record SET sector=?, client_name=?, project_name=?, period=?, "
                    "supplied_product_raw=?, product_code=?, key_message=?, scope_detail=?, cert_status=?, "
                    "revision=?, updated_at=?, updated_by=? WHERE code=?",
                    (
                        fields["sector"], fields["client_name"], fields["project_name"], fields["period"],
                        fields["supplied_product_raw"], fields["product_code"], fields["key_message"],
                        fields["scope_detail"], fields["cert_status"], rev, now, actor, pk,
                    ),
                )
                mode = "updated"
            else:
                repo.insert_row(conn, "reference_record", {
                    "code": pk, **fields, "status": "verified", "revision": 1,
                    "created_at": now, "updated_at": now, "updated_by": actor,
                })
                mode = "inserted"
            _log_field_diffs(conn, now, channel, "reference_record", pk, existing, fields, actor)

    return {
        "status": "saved",
        "mode": mode,
        "pk": pk,
        "sheet": TABLE_META[table_key]["sheet"],
        "warnings": warnings,
    }


def delete_catalog_record(conn: sqlite3.Connection, table_key: str, pk_val: str,
                          channel: str = "web", actor: str = "web") -> Dict:
    if table_key not in TABLE_META:
        raise ValueError(f"공용 자산 테이블이 아닙니다: {table_key}")

    table_name = {"func": "feature", "hr": "personnel", "ref": "reference_record", "asset": "asset"}[table_key]
    pk = (pk_val or "").strip()
    row = conn.execute(f"SELECT code, status FROM {table_name} WHERE code = ?", (pk,)).fetchone()
    if not row:
        raise KeyError(f"삭제할 코드({pk})를 찾을 수 없습니다.")

    now = coredb.now_iso()
    with coredb.transaction(conn):
        # 참조 중인 자산은 외래키 무결성을 깨뜨리지 않도록 soft-delete(deprecated)로 전환
        referenced = False
        if table_key == "func":
            referenced = conn.execute(
                "SELECT 1 FROM storyboard_item WHERE feature_code = ? LIMIT 1", (pk,)
            ).fetchone() is not None
        elif table_key == "hr":
            referenced = conn.execute(
                "SELECT 1 FROM storyboard_item WHERE personnel_code = ? LIMIT 1", (pk,)
            ).fetchone() is not None
        elif table_key == "ref":
            referenced = conn.execute(
                "SELECT 1 FROM storyboard_item WHERE reference_code = ? LIMIT 1", (pk,)
            ).fetchone() is not None
        elif table_key == "asset":
            referenced = conn.execute(
                "SELECT 1 FROM feature WHERE asset_code = ? LIMIT 1", (pk,)
            ).fetchone() is not None

        if referenced:
            conn.execute(
                f"UPDATE {table_name} SET status = 'deprecated', revision = revision + 1, updated_at = ?, updated_by = ? WHERE code = ?",
                (now, actor, pk),
            )
            action = "deprecate"
        else:
            conn.execute(f"DELETE FROM {table_name} WHERE code = ?", (pk,))
            action = "delete"
        repo.write_audit(conn, now, channel, table_name, action, entity_code=pk, actor=actor)

    return {"status": "deleted", "mode": action, "pk": pk, "sheet": TABLE_META[table_key]["sheet"]}


def list_audit_log(conn: sqlite3.Connection, entity: Optional[str] = None, limit: int = 50) -> List[Dict]:
    safe_limit = max(1, min(int(limit), 500))
    if entity:
        rows = conn.execute(
            "SELECT * FROM audit_log WHERE entity = ? ORDER BY id DESC LIMIT ?", (entity, safe_limit)
        ).fetchall()
    else:
        rows = conn.execute("SELECT * FROM audit_log ORDER BY id DESC LIMIT ?", (safe_limit,)).fetchall()
    return [dict(r) for r in rows]
