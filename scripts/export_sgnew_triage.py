# -*- coding: utf-8 -*-
"""
SG-NEW 임시 코드 병합 판정 엑셀 생성 (반영은 Phase 1c)
  python scripts/export_sgnew_triage.py [--out <경로>]
"""
import argparse
import os
import sys
from datetime import datetime
from pathlib import Path

CODE_DIR = Path(os.path.abspath(__file__)).parent.parent
if str(CODE_DIR) not in sys.path:
    sys.path.insert(0, str(CODE_DIR))

from core import db as coredb  # noqa: E402
from core.services.triage_service import build_triage  # noqa: E402
from workspace_resolver import get_target_dirs  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--db")
    ap.add_argument("--out")
    args = ap.parse_args()
    db_path = Path(args.db) if args.db else coredb.default_db_path()
    if not db_path.is_file():
        print(f"[오류] DB가 없습니다. 먼저 scripts/migrate_excel_to_db.py를 실행하십시오: {db_path}")
        return 2
    out = Path(args.out) if args.out else get_target_dirs()["output"] / f"SG-NEW_병합판정_{datetime.now():%Y%m%d}.xlsx"
    if out.exists() and not args.out:
        # 실무자가 작성 중인 판정표를 덮어쓰지 않음
        out = out.with_name(f"{out.stem}_{datetime.now():%H%M%S}{out.suffix}")
    conn = coredb.connect(db_path)
    try:
        st = build_triage(conn, out)
    finally:
        conn.close()
    print(f"[완료] SG-NEW {st['total']}건 판정표 생성 -> {out}")
    print(f"  기본값: 병합 {st['병합']}건 / 신규코드 {st['신규코드']}건 / 검토필요 {st['검토필요']}건")
    return 0


if __name__ == "__main__":
    sys.exit(main())
