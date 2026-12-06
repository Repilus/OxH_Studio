# -*- coding: utf-8 -*-
"""
core/services/reference_service.py — ERP 계약 엑셀 일괄 편입 + 실적 정제/파싱 단일 규칙
"""
from __future__ import annotations

import re
import sqlite3
from io import BytesIO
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
