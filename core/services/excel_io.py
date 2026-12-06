# -*- coding: utf-8 -*-
"""
core/services/excel_io.py — 마스터 엑셀 읽기 공용 유틸 (이관·검증 공용)
"""
from __future__ import annotations

import datetime as _dt
import json
from typing import Dict, List, Optional, Set, Tuple

from core.sheet_map import DATA_START_ROW, HEADER_ROW


def header_map(ws) -> Dict[str, int]:
    """3행 영문 키 → 열 번호 (중복 키는 첫 번째)"""
    out: Dict[str, int] = {}
    for c in range(1, ws.max_column + 1):
        v = ws.cell(HEADER_ROW, c).value
        if v is not None and str(v).strip():
            key = str(v).strip()
            out.setdefault(key, c)
    return out


def formula_columns(ws, headers: Dict[str, int]) -> Set[str]:
    """5행 값이 수식인 열 = 수식 열"""
    out = set()
    for key, c in headers.items():
        v = ws.cell(DATA_START_ROW, c).value
        if isinstance(v, str) and v.startswith("="):
            out.add(key)
    return out


def to_text(v) -> Tuple[Optional[str], bool]:
    """셀 값 → DB 저장용 텍스트. (값, 형 변환 여부) — 문자열은 공백까지 그대로 보존"""
    if v is None:
        return None, False
    if isinstance(v, str):
        return v, False
    if isinstance(v, _dt.datetime):
        if v.time() == _dt.time(0, 0):
            return v.strftime("%Y-%m-%d"), True
        return v.strftime("%Y-%m-%d %H:%M:%S"), True
    if isinstance(v, _dt.date):
        return v.strftime("%Y-%m-%d"), True
    if isinstance(v, float) and v.is_integer():
        return str(int(v)), True
    return str(v), True


def json_safe(v):
    if isinstance(v, (_dt.datetime, _dt.date)):
        return v.isoformat()
    if isinstance(v, (str, int, float, bool)) or v is None:
        return v
    return str(v)


def read_data_rows(ws) -> Tuple[Dict[str, int], Set[str], List[Tuple[int, Dict[str, object]]]]:
    """(헤더, 수식 열, [(엑셀 행번호, {키: 원값})]) — 1열(코드)이 비어 있는 행은 제외"""
    headers = header_map(ws)
    f_cols = formula_columns(ws, headers)
    rows = []
    for r in range(DATA_START_ROW, ws.max_row + 1):
        first = ws.cell(r, 1).value
        if first is None or (isinstance(first, str) and not first.strip()):
            continue
        rows.append((r, {k: ws.cell(r, c).value for k, c in headers.items()}))
    return headers, f_cols, rows


def dumps(obj) -> Optional[str]:
    if not obj:
        return None
    return json.dumps(obj, ensure_ascii=False, sort_keys=True)
