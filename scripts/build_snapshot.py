# -*- coding: utf-8 -*-
"""
DB → 빌드용 스냅샷 엑셀 생성
  python scripts/build_snapshot.py                       # 활성 프로젝트, Output_생성결과물에 저장
  python scripts/build_snapshot.py --project PRJ-2026-001 --out D:/tmp/snap.xlsx
스냅샷은 기존 마스터 엑셀과 같은 구조이므로 build_proposal.py에 그대로 넣을 수 있습니다:
  set OXH_MASTER_DB_FILE=<스냅샷 경로> && python scripts/build_proposal.py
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
from core import sheet_map as sm  # noqa: E402
from core.services.snapshot_service import SnapshotError, build_snapshot  # noqa: E402
from workspace_resolver import get_target_dirs  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser(description="OxH Studio DB → 빌드용 스냅샷 엑셀")
    ap.add_argument("--project", help="프로젝트 코드 (기본: 활성 프로젝트)")
    ap.add_argument("--db", help="DB 경로 (기본: oxh.db)")
    ap.add_argument("--template", help="서식 틀 엑셀 (기본: 00_마스터DB_및_템플릿의 보관본 마스터 엑셀)")
    ap.add_argument("--out", help="출력 경로")
    args = ap.parse_args()

    dirs = get_target_dirs()
    db_path = Path(args.db) if args.db else coredb.default_db_path()
    if not db_path.is_file():
        print(f"[오류] DB가 없습니다. 먼저 scripts/migrate_excel_to_db.py를 실행하십시오: {db_path}")
        return 2
    template = Path(args.template) if args.template else dirs["master_db"] / sm.MASTER_EXCEL_NAME
    conn = coredb.connect(db_path)
    try:
        proj = args.project or ""
        out = Path(args.out) if args.out else dirs["output"] / f"빌드스냅샷_{proj or 'active'}_{datetime.now():%Y%m%d_%H%M%S}.xlsx"
        stats = build_snapshot(conn, template, out, args.project)
    except SnapshotError as e:
        print(f"[오류] {e}")
        return 2
    finally:
        conn.close()
    print(f"[완료] 프로젝트 {stats.pop('project')} 스냅샷 생성 -> {out}")
    print("  " + " / ".join(f"{k} {v}건" for k, v in stats.items()))
    return 0


if __name__ == "__main__":
    sys.exit(main())
