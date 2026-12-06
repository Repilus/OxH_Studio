# -*- coding: utf-8 -*-
"""
core/services/reference_service.py — ERP 계약 엑셀 일괄 편입 + 실적 정제/파싱 단일 규칙
"""
from __future__ import annotations

import re
import sqlite3
from io import BytesIO
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import openpyxl

from core import db as coredb
from core.repositories import base as repo
from core.services import taxonomy_service

PRODUCT_NAME_MAP = {
    "망연계": "SecureGate V4.0",
    "접근제어": "PassGuard AM",
    "패스워드": "PassGuard PM",
    "패스워드관리": "PassGuard PM",
    "CDS": "SecureGate CDS",
}

REF_SUFFIX_NOISE = {"구축", "유지보수", "납품", "개발", "구매", "고도화", "교체", "증설", "제안서 작성", "기술지원"}
REF_BUNDLE_IDS = {
    "REF-HMG-005", "REF-FIN-001", "REF-FIN-002", "REF-FIN-004",
    "REF-FIN-005", "REF-FIN-006", "REF-FIN-007", "REF-PUB-001", "REF-GLB-001",
}


def clean_client_name(raw: Optional[str]) -> str:
    return re.sub(r"^[:\-\s]+", "", str(raw or "").strip())


def clean_project_name(raw: Optional[str], use_slash_clean: bool = True) -> str:
    s = str(raw or "").strip()
    if not use_slash_clean:
        return re.sub(r"\s{2,}", " ", s)
    parts = [p.strip() for p in s.split("/")]
    if len(parts) >= 3 and parts[-1] in REF_SUFFIX_NOISE:
        mid = " / ".join(parts[1:-1]).strip()
        if mid.startswith("(") and ")" not in mid:
            mid = mid[1:].strip()
        return re.sub(r"\s{2,}", " ", mid)
    if len(parts) == 2 and parts[1] in REF_SUFFIX_NOISE:
        return re.sub(r"\s{2,}", " ", parts[0])
    return re.sub(r"\s{2,}", " ", s)


def parse_amount_krw(scope_str: Optional[str]) -> int:
    m = re.search(r"계약\s*규모\s*:\s*([\d,]+)\s*원", str(scope_str or ""))
    return int(m.group(1).replace(",", "")) if m else 0


def parse_user_scale(row: Dict) -> Optional[int]:
    """app.js 최신 규칙과 동일한 사용자 규모(User) 파서."""
    scope = str(row.get("scope_detail") or "")
    m = re.search(r"도입\s*규모\s*:\s*([\d,]+)\s*(?:User|user|USER|유저|명)?", scope)
    if m:
        return int(m.group(1).replace(",", ""))
    combined = f"{row.get('supplied_product_raw') or ''} | {scope} | {row.get('key_message') or ''} | {row.get('project_name') or ''}"
    m_man = re.search(r"([\d.]+)\s*만\s*(?:User|user|USER|유저|명)", combined)
    if m_man:
        return int(round(float(m_man.group(1)) * 10000))
    m_user = re.search(r"([\d,]+)\s*(?:User|user|USER|유저)", combined)
    if m_user:
        return int(m_user.group(1).replace(",", ""))
    return None


def parse_period_meta(period_str: Optional[str]) -> Tuple[Optional[int], str, str]:
    s = str(period_str or "").strip()
    ym = re.findall(r"(20\d{2})[.\-/](\d{1,2})", s)
    if ym:
        sy, sm_ = int(ym[0][0]), int(ym[0][1])
        ey, em = int(ym[-1][0]), int(ym[-1][1])
        norm = f"{sy:04d}-{sm_:02d}" if len(ym) == 1 else f"{sy:04d}-{sm_:02d} ~ {ey:04d}-{em:02d}"
        return ey, f"{ey:04d}{em:02d}{sy:04d}{sm_:02d}", norm
    ys = re.findall(r"(20\d{2})", s)
    if ys:
        ey = int(ys[-1])
        return ey, f"{ey:04d}00000000", s
    return None, "000000000000", s


def map_project_label(row: Dict) -> str:
    prod = str(row.get("supplied_product_raw") or "")
    proj = str(row.get("project_name") or "")
    if re.search(r"PassGuard", prod, re.I) or "패스워드" in proj:
        return "패스워드관리"
    if re.search(r"CDS", prod, re.I) or re.search(r"CDS|단방향", proj, re.I):
        return "망연계(CDS)"
    if re.search(r"SecureGate", prod, re.I) or re.search(r"망연계|자료전송|자료연계", proj):
        return "망연계"
    return prod or "-"


def is_bundle_row(row: Dict) -> bool:
    rid = str(row.get("code") or "").strip()
    client = str(row.get("client_name") or "")
    proj = str(row.get("project_name") or "")
    return rid in REF_BUNDLE_IDS or client.count("/") >= 2 or "외 1," in proj


def query_and_export_references(
    conn: sqlite3.Connection,
    output_xlsx: Path,
    sectors: Optional[List[str]] = None,
    product: str = "ALL",
    recent_years: Optional[int] = None,
    min_amount: int = 0,
    keyword: str = "",
    pinned_ids: Optional[List[str]] = None,
    top_highlight: int = 3,
    scale_mode: str = "user",
) -> int:
    """oxh.db 기반 순수 openpyxl 실적 필터·추출기 (pandas 불필요, app.js 최신 규칙 통일)."""
    from datetime import datetime
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    from openpyxl.utils import get_column_letter

    raw_rows = [
        dict(r) for r in conn.execute(
            "SELECT * FROM reference_record WHERE status <> 'deprecated' ORDER BY COALESCE(sheet_row, 999999), code"
        ).fetchall()
    ]
    items = []
    min_y = (datetime.now().year - recent_years + 1) if recent_years else None
    sec_prefixes = tuple(f"REF-{s.upper()}" for s in sectors) if sectors else None
    kws = [k.strip().lower() for k in (keyword or "").split(",") if k.strip()]

    for r in raw_rows:
        if is_bundle_row(r):
            continue
        clean_cli = clean_client_name(r.get("client_name"))
        clean_prj = clean_project_name(r.get("project_name"))
        end_y, sort_key, period_norm = parse_period_meta(r.get("period"))
        amt = parse_amount_krw(r.get("scope_detail"))
        user_scale = parse_user_scale(r)
        label = map_project_label(r)

        if sec_prefixes and not str(r["code"]).upper().startswith(sec_prefixes):
            continue
        if product != "ALL" and not label.startswith(product):
            continue
        if min_y is not None and (end_y or 0) < min_y:
            continue
        if min_amount > 0 and amt < min_amount:
            continue
        if kws:
            hay = f"{clean_cli} {r.get('project_name') or ''}".lower()
            if not any(k in hay for k in kws):
                continue

        items.append({
            "code": r["code"], "client": clean_cli, "project": clean_prj,
            "label": label, "period": period_norm, "sort_key": sort_key,
            "amount": amt, "user_scale": user_scale,
        })

    pinned_ids = pinned_ids or []
    pin_order = {k: i for i, k in enumerate(pinned_ids)}
    if pinned_ids:
        pinned = sorted([x for x in items if x["code"] in pin_order], key=lambda x: pin_order[x["code"]])
        rest = sorted([x for x in items if x["code"] not in pin_order], key=lambda x: (x["sort_key"], x["amount"]), reverse=True)
        ordered = pinned + rest
        hi_cnt = len(pinned)
    else:
        ordered = sorted(items, key=lambda x: (x["sort_key"], x["amount"]), reverse=True)
        hi_cnt = min(top_highlight, len(ordered))

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "레퍼런스_추출결과"
    fill_h = PatternFill("solid", fgColor="FFF2CC")
    fill_no = PatternFill("solid", fgColor="D9D9D9")
    fill_hi = PatternFill("solid", fgColor="FFE699")
    fill_w = PatternFill("solid", fgColor="FFFFFF")
    font_h = Font(name="맑은 고딕", size=11, bold=True)
    font_b = Font(name="맑은 고딕", size=10)
    font_bb = Font(name="맑은 고딕", size=10, bold=True)
    thin = Side(style="thin", color="BFBFBF")
    olive = Side(style="medium", color="7F6000")

    col6 = "계약규모 (원)" if scale_mode == "amount" else "규모 (User)"
    headers = ["No.", "고객사", "프로젝트 명", "프로젝트", "수행기간", col6]
    ws.row_dimensions[1].height = 12
    ws.row_dimensions[2].height = 28
    for c, h in enumerate(headers, 1):
        cell = ws.cell(2, c, h)
        cell.font, cell.fill = font_h, fill_h
        cell.alignment = Alignment("center", "center")
        cell.border = Border(thin, thin, thin, thin)

    for idx, row in enumerate(ordered):
        rn = idx + 3
        ws.row_dimensions[rn].height = 24
        is_hi = idx < hi_cnt
        s_val = (row["amount"] if row["amount"] > 0 else "-") if scale_mode == "amount" else (row["user_scale"] or "-")
        vals = [idx + 1, row["client"], row["project"], row["label"], row["period"], s_val]
        for c, v in enumerate(vals, 1):
            cell = ws.cell(rn, c, v)
            cell.alignment = Alignment("center", "center")
            if c == 6 and isinstance(v, int):
                cell.number_format = "#,##0"
            cell.fill = fill_no if c == 1 else (fill_hi if is_hi else fill_w)
            cell.font = font_bb if is_hi else font_b
            cell.border = Border(
                left=olive if (is_hi and c == 1) else thin,
                right=olive if (is_hi and c == 6) else thin,
                top=olive if (is_hi and idx == 0) else thin,
                bottom=olive if (is_hi and idx == hi_cnt - 1) else thin,
            )

    for c, w in {1: 8, 2: 26, 3: 48, 4: 16, 5: 25, 6: 18}.items():
        ws.column_dimensions[get_column_letter(c)].width = w
    ws.freeze_panes = "A3"
    output_xlsx = Path(output_xlsx)
    output_xlsx.parent.mkdir(parents=True, exist_ok=True)
    wb.save(output_xlsx)
    wb.close()
    return len(ordered)


def _format_krw_amount(raw_val) -> Tuple[str, str]:
    if raw_val is None or str(raw_val).strip() == "":
        return "", ""
    try:
        amt = int(round(float(str(raw_val).replace(",", "").strip())))
    except ValueError:
        return "", ""
    if amt <= 0:
        return "", ""
    exact_str = f"{amt:,}원"
    if amt >= 100_000_000:
        eok = amt / 100_000_000
        short_str = f"{eok:.2f}".rstrip("0").rstrip(".") + "억 원"
    elif amt >= 10_000:
        short_str = f"{round(amt / 10_000):,}만 원"
    else:
        short_str = exact_str
    return short_str, exact_str


def import_erp_contracts_excel(conn: sqlite3.Connection, file_bytes: bytes, build_only: bool = True,
                               channel: str = "erp_import", actor: str = "web") -> Dict:
    src_wb = openpyxl.load_workbook(BytesIO(file_bytes), read_only=True, data_only=True)
    src_ws = src_wb[src_wb.sheetnames[0]]
    rows_iter = src_ws.iter_rows(values_only=True)

    erp_headers = [str(v or "").strip() for v in next(rows_iter, [])]
    if "계약명" not in erp_headers or "고객사" not in erp_headers:
        src_wb.close()
        raise ValueError("계약관리 엑셀 양식('고객사', '계약명' 컬럼 필수)이 아닙니다.")

    col_idx = {name: i for i, name in enumerate(erp_headers) if name}
    existing_rows = conn.execute("SELECT code, client_name, project_name, period FROM reference_record").fetchall()
    existing_keys = {(r["client_name"] or "", r["project_name"] or "", r["period"] or "") for r in existing_rows}

    seq_tracker: Dict[str, int] = {}
    for r in existing_rows:
        m = re.match(r"^(REF-[A-Z]+)-(\d+)$", str(r["code"]).upper())
        if m:
            seq_tracker[m.group(1)] = max(seq_tracker.get(m.group(1), 0), int(m.group(2)))

    prod_lookup = {r["name"]: r["code"] for r in conn.execute("SELECT code, name FROM product").fetchall()}
    now = coredb.now_iso()
    inserted_items: List[Dict] = []
    skipped_count = 0
    to_insert: List[Dict] = []

    for row_tuple in rows_iter:
        def get_val(col_name: str) -> str:
            idx = col_idx.get(col_name)
            if idx is None or idx >= len(row_tuple):
                return ""
            v = row_tuple[idx]
            if hasattr(v, "strftime"):
                return v.strftime("%Y-%m-%d")
            return "" if v is None else str(v).strip()

        biz_type = get_val("사업유형")
        biz_detail = get_val("사업유형상세") or "구축"
        if build_only and ("유지보수" in biz_type or "유지보수" in biz_detail or biz_detail in {"빌링", "전자팩스"}):
            skipped_count += 1
            continue

        client_name = get_val("고객사") or get_val("주사업자") or get_val("발주처(계산서발행)")
        project_name = get_val("계약명")
        if not client_name and not project_name:
            continue

        contract_period = get_val("계약기간")
        contract_date = get_val("계약일자")
        period_str = ""
        if "~" in contract_period:
            parts = [p.strip()[:7].replace("-", ".") for p in contract_period.split("~")]
            period_str = parts[0] if (len(parts) == 2 and parts[0] == parts[1]) else " ~ ".join(parts)
        elif contract_date:
            period_str = contract_date[:7].replace("-", ".")

        if (client_name, project_name, period_str) in existing_keys:
            skipped_count += 1
            continue

        industry = get_val("산업군") or "기업"
        sec_code = taxonomy_service.resolve_sector_code(conn, industry)
        sec_prefix = f"REF-{sec_code}"
        seq_tracker[sec_prefix] = seq_tracker.get(sec_prefix, 0) + 1
        new_ref_id = f"{sec_prefix}-{seq_tracker[sec_prefix]:03d}"
        existing_keys.add((client_name, project_name, period_str))

        raw_amt = row_tuple[col_idx["계약금액"]] if "계약금액" in col_idx else None
        short_amt, exact_amt = _format_krw_amount(raw_amt)
        supplied_prod = PRODUCT_NAME_MAP.get(biz_type, "") or PRODUCT_NAME_MAP.get(biz_detail, "") or "SecureGate V4.0"
        region = get_val("지역")
        sector_display = f"{industry}/{region}" if (region and region != "기타") else industry
        amt_suffix = f" (계약금액 {short_amt})" if short_amt else ""
        amt_line = f"\n• 계약 규모: {exact_amt} ({short_amt})" if exact_amt else ""

        to_insert.append({
            "code": new_ref_id,
            "sector": sector_display,
            "client_name": client_name,
            "project_name": project_name,
            "period": period_str,
            "supplied_product_raw": supplied_prod,
            "product_code": prod_lookup.get(supplied_prod),
            "key_message": f"{client_name} {biz_type or '보안'} 시스템 {biz_detail} 사업 완수{amt_suffix}",
            "scope_detail": (
                f"• {client_name} 대상 {project_name} 수행 ({supplied_prod} 적용){amt_line}\n"
                f"• 기관 보안 컴플라이언스 준수 및 안정적인 시스템 {biz_detail}·운영 환경 확보"
            ),
            "cert_status": "발급가능 (실적보유)",
            "status": "verified",
            "revision": 1,
            "created_at": now,
            "updated_at": now,
            "updated_by": actor,
        })
        inserted_items.append({"Ref_ID": new_ref_id, "Client_Name": client_name, "Project_Name": project_name})

    src_wb.close()
    if to_insert:
        with coredb.transaction(conn):
            repo.insert_rows(conn, "reference_record", to_insert)
            repo.write_audit(
                conn, now, channel, "reference_record", "erp_import",
                reason=f"inserted={len(to_insert)}, skipped={skipped_count}", actor=actor,
            )

    return {
        "status": "imported",
        "inserted_count": len(inserted_items),
        "skipped_count": skipped_count,
        "inserted_items": inserted_items[:15],
    }
