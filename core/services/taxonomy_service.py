# -*- coding: utf-8 -*-
"""
core/services/taxonomy_service.py — 분류체계 조회 및 단일 자동 채번 엔진
기존 db_manager.py / web_ui/app.js에 흩어져 있던 SECTOR_CODE_MAP·채번 규칙을 DB taxonomy 기준으로 통일합니다.
"""
from __future__ import annotations

import re
import sqlite3
from typing import Dict, List, Optional

HR_ROLES = {"EXEC", "ADV", "PM", "PL", "PE", "ARCH", "ENG", "QA", "CS"}

DEFAULT_CATEGORY_PREFIX = {
    "01.공통/인증": "SG-COM",
    "02.스트림연계": "SG-STR",
    "03.자료연계(파일전송)": "SG-FILE",
    "04.결재/외부연동": "SG-APPR",
    "05.서버간전송(S2S)": "SG-S2S",
    "06.메일연계": "SG-MAIL",
    "07.운영/관리/감사": "SG-ADM",
    "08.클라우드/확장솔루션": "SG-EXT",
    "09.사업관리/기술지원": "SG-PMO",
}


def list_taxonomy(conn: sqlite3.Connection, kind: Optional[str] = None) -> List[Dict]:
    if kind:
        rows = conn.execute(
            "SELECT kind, code, label, sort, match_keywords, extra_json FROM taxonomy WHERE kind = ? ORDER BY sort, code",
            (kind,),
        ).fetchall()
    else:
        rows = conn.execute(
            "SELECT kind, code, label, sort, match_keywords, extra_json FROM taxonomy ORDER BY kind, sort, code"
        ).fetchall()
    return [dict(r) for r in rows]


def resolve_sector_code(conn: sqlite3.Connection, raw_sector: str) -> str:
    """한글/영문 섹터 입력을 DB taxonomy(kind='sector') 기준으로 표준 섹터 코드(PUB/FIN/...)로 변환."""
    s = (raw_sector or "").strip()
    if not s:
        return "GEN"
    up = s.upper()
    rows = list_taxonomy(conn, "sector")
    # 1) 정확히 코드 일치
    for r in rows:
        if r["code"].upper() == up:
            return r["code"].upper()
    # 2) 키워드/라벨 일치
    for r in rows:
        kws = [k.strip() for k in (r.get("match_keywords") or "").split(",") if k.strip()]
        if s == r["label"] or s in kws:
            return r["code"].upper()
    for r in rows:
        kws = [k.strip() for k in (r.get("match_keywords") or "").split(",") if k.strip()]
        if any(k in s for k in kws) or (r["label"] and r["label"] in s):
            return r["code"].upper()
    return up if re.match(r"^[A-Z]{2,5}$", up) else "GEN"


def next_seq_for_prefix(existing_ids: List[str], full_prefix: str) -> str:
    pattern = re.compile(rf"^{re.escape(full_prefix)}-(\d+)$", re.IGNORECASE)
    max_num = 0
    for item_id in existing_ids:
        m = pattern.match(str(item_id or "").strip())
        if m:
            max_num = max(max_num, int(m.group(1)))
    return f"{full_prefix.upper()}-{max_num + 1:03d}"


def resolve_category_prefix(conn: sqlite3.Connection, category_l: str) -> str:
    """대분류(Category_L)에서 표준 기능 코드 접두어(예: SG-ADM)를 결정합니다."""
    cat = (category_l or "").strip()
    if cat in DEFAULT_CATEGORY_PREFIX:
        return DEFAULT_CATEGORY_PREFIX[cat]
    # DB의 기존 정식 기능에서 해당 대분류의 대표 접두어 탐색
    rows = conn.execute(
        "SELECT code FROM feature WHERE category_l = ? AND code NOT LIKE 'SG-NEW-%' ORDER BY code",
        (cat,),
    ).fetchall()
    for r in rows:
        m = re.match(r"^([A-Z]+-[A-Z0-9]+)-\d+$", r[0])
        if m:
            return m.group(1)
    return "SG-ETC"


def suggest_next_id(conn: sqlite3.Connection, table_key: str, sub_type: str = "") -> str:
    clean_sub = (sub_type or "").strip().upper()

    if table_key == "hr":
        ids = [r[0] for r in conn.execute("SELECT code FROM personnel").fetchall()]
        role_code = clean_sub if clean_sub in HR_ROLES else "PE"
        return next_seq_for_prefix(ids, f"HR-{role_code}")

    if table_key == "ref":
        ids = [r[0] for r in conn.execute("SELECT code FROM reference_record").fetchall()]
        sec_code = resolve_sector_code(conn, sub_type)
        return next_seq_for_prefix(ids, f"REF-{sec_code}")

    if table_key == "func":
        ids = [r[0] for r in conn.execute("SELECT code FROM feature").fetchall()]
        if sub_type and sub_type.strip() in DEFAULT_CATEGORY_PREFIX:
            prefix = DEFAULT_CATEGORY_PREFIX[sub_type.strip()]
        else:
            prefix = clean_sub if "-" in clean_sub else f"SG-{clean_sub or 'NEW'}"
        return next_seq_for_prefix(ids, prefix)

    raise ValueError("자동 채번을 지원하지 않는 테이블입니다.")
