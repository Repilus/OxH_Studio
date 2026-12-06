# -*- coding: utf-8 -*-
"""
엑셀 → DB → 스냅샷 왕복 무손실 검증
  python scripts/verify_roundtrip.py --snapshot <스냅샷.xlsx> [--excel <원본.xlsx>] [--db <oxh.db>]
- 데이터 시트 6종: 3행 키 기준 모든 행·열 값(수식은 수식 문자열) 비교
- 사업_기본설정 C5:C14, 보조 시트 3종(DB 원형 보관본 ↔ 원본) 비교
종료 코드 0 = 차이 없음
"""
import argparse
import json
import os
import sys
from pathlib import Path

CODE_DIR = Path(os.path.abspath(__file__)).parent.parent
if str(CODE_DIR) not in sys.path:
    sys.path.insert(0, str(CODE_DIR))

import openpyxl  # noqa: E402

from core import db as coredb  # noqa: E402
from core import sheet_map as sm  # noqa: E402
from core.services.excel_io import header_map, json_safe  # noqa: E402
from workspace_resolver import find_master_db_file, get_target_dirs  # noqa: E402

DATA_SHEETS = [e["sheet"] for e in sm.MASTER_ENTITIES + sm.PROJECT_ENTITIES]


def compare_sheet(a_ws, b_ws, name):
    diffs = []
    ha, hb = header_map(a_ws), header_map(b_ws)
    if list(ha) != list(hb):
        diffs.append(f"{name}: 3행 헤더가 다릅니다 {list(ha)} vs {list(hb)}")
    for r in range(1, sm.DATA_START_ROW):  # 제목·라벨 행
        for c in range(1, max(a_ws.max_column, b_ws.max_column) + 1):
            if a_ws.cell(r, c).value != b_ws.cell(r, c).value:
                diffs.append(f"{name} {r}행 {c}열(머리글): {a_ws.cell(r, c).value!r} → {b_ws.cell(r, c).value!r}")
    last = max(a_ws.max_row, b_ws.max_row)
    for r in range(sm.DATA_START_ROW, last + 1):
        for key, c in ha.items():
            va, vb = a_ws.cell(r, c).value, b_ws.cell(r, hb.get(key, c)).value
            if va != vb:
                diffs.append(f"{name} {r}행 {key}: {str(va)[:60]!r} → {str(vb)[:60]!r}")
    return diffs


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--snapshot", required=True)
    ap.add_argument("--excel")
    ap.add_argument("--db")
    args = ap.parse_args()

    dirs = get_target_dirs()
    excel = Path(args.excel) if args.excel else find_master_db_file(dirs["master_db"], sm.MASTER_EXCEL_NAME)
    a = openpyxl.load_workbook(excel, data_only=False)
    b = openpyxl.load_workbook(args.snapshot, data_only=False)
    diffs = []
    for name in DATA_SHEETS:
        d = compare_sheet(a[name], b[name], name)
        print(f"  - {name}: 차이 {len(d)}건")
        diffs += d
    cfg_d = [f"{sm.CONFIG_SHEET} C{row} {key}: {a[sm.CONFIG_SHEET].cell(row, 3).value!r} → {b[sm.CONFIG_SHEET].cell(row, 3).value!r}"
             for key, row in sm.CONFIG_CELLS
             if a[sm.CONFIG_SHEET].cell(row, 3).value != b[sm.CONFIG_SHEET].cell(row, 3).value]
    print(f"  - {sm.CONFIG_SHEET}: 차이 {len(cfg_d)}건")
    diffs += cfg_d

    conn = coredb.connect(Path(args.db) if args.db else coredb.default_db_path())
    try:
        for sname in sm.LEGACY_SHEETS:
            ws = a[sname]
            stored = {r["row_no"]: json.loads(r["cells_json"]) for r in conn.execute(
                "SELECT row_no, cells_json FROM legacy_sheet_row WHERE sheet_name = ?", (sname,))}
            ld = []
            for r in range(1, ws.max_row + 1):
                cells = [json_safe(ws.cell(r, c).value) for c in range(1, ws.max_column + 1)]
                while cells and cells[-1] is None:
                    cells.pop()
                if cells != stored.get(r, []):
                    ld.append(f"{sname} {r}행 원형 보관 불일치")
            print(f"  - {sname} (DB 원형 보관): 차이 {len(ld)}건")
            diffs += ld
    finally:
        conn.close()
    a.close()
    b.close()

    print(f"\n[왕복 검증] 총 차이 {len(diffs)}건")
    for d in diffs[:40]:
        print("   ", d)
    return 0 if not diffs else 1


if __name__ == "__main__":
    sys.exit(main())
