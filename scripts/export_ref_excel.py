# -*- coding: utf-8 -*-
"""
OxH Studio — oxh.db 기반 [실적_DB] 조건 필터링 & 제안서 양식 엑셀 추출기 (Phase 1d 통합 · pandas 불필요)
사용 예시:
  python scripts/export_ref_excel.py --sector PUB --recent-years 3 --product 망연계 --min-amount 50000000
"""
import argparse
import sys
from pathlib import Path

CODE_DIR = Path(__file__).resolve().parent.parent
if str(CODE_DIR) not in sys.path:
    sys.path.insert(0, str(CODE_DIR))

from core import db as coredb  # noqa: E402
from core.services import reference_service  # noqa: E402
from workspace_resolver import get_target_dirs  # noqa: E402


if __name__ == "__main__":
    dirs = get_target_dirs(ensure_exists=True)
    default_out = str(dirs["output"] / "레퍼런스_추출결과.xlsx")

    parser = argparse.ArgumentParser(description="OxH Studio 실적 엑셀 추출기 (oxh.db 기반)")
    parser.add_argument("--db", default=None, help="DB 경로 (기본: oxh.db)")
    parser.add_argument("--out", default=default_out)
    parser.add_argument("--sector", nargs="*", help="예: PUB FIN DEF ENT")
    parser.add_argument("--product", default="ALL", help="망연계 / 패스워드관리 / ALL")
    parser.add_argument("--recent-years", type=int, default=None)
    parser.add_argument("--min-amount", type=int, default=0)
    parser.add_argument("--keyword", default="")
    parser.add_argument("--scale-mode", choices=["user", "amount"], default="user")
    args = parser.parse_args()

    conn = coredb.connect(Path(args.db) if args.db else None)
    try:
        cnt = reference_service.query_and_export_references(
            conn,
            Path(args.out),
            sectors=args.sector,
            product=args.product,
            recent_years=args.recent_years,
            min_amount=args.min_amount,
            keyword=args.keyword,
            scale_mode=args.scale_mode,
        )
    finally:
        conn.close()
    print(f"[완료] 총 {cnt}건 추출 -> {args.out}")
