# -*- coding: utf-8 -*-
"""
마스터 엑셀 → oxh.db 재구축 (Phase 1a · 재실행 가능)
  python scripts/migrate_excel_to_db.py            # 기존 DB 백업 → 재구축 → 리포트 저장
  python scripts/migrate_excel_to_db.py --dry-run  # DB를 바꾸지 않고 리포트만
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
from core.services.migration_service import MigrationBlocked, run_migration  # noqa: E402
from workspace_resolver import find_master_db_file, get_target_dirs  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser(description="OxH Studio 마스터 엑셀 → SQLite 이관")
    ap.add_argument("--excel", help="원본 엑셀 경로 (기본: 00_마스터DB_및_템플릿의 마스터 엑셀)")
    ap.add_argument("--db", help="대상 DB 경로 (기본: 00_마스터DB_및_템플릿/oxh.db)")
    ap.add_argument("--dry-run", action="store_true", help="DB를 바꾸지 않고 검증·리포트만 수행")
    ap.add_argument("--force", action="store_true", help="DB 전환 이후에도 엑셀 기준으로 강제 재구축")
    ap.add_argument("--report-dir", help="리포트 저장 폴더 (기본: Output_생성결과물)")
    args = ap.parse_args()

    dirs = get_target_dirs()
    excel = Path(args.excel) if args.excel else find_master_db_file(dirs["master_db"], sm.MASTER_EXCEL_NAME)
    db_path = Path(args.db) if args.db else coredb.default_db_path()
    if not excel.is_file():
        print(f"[오류] 원본 엑셀을 찾을 수 없습니다: {excel}")
        return 2
    if Path(excel.parent / ("~$" + excel.name)).exists():
        print("[주의] 엑셀에서 원본 파일이 열려 있습니다. 저장하지 않은 변경은 반영되지 않습니다.")

    try:
        rep = run_migration(excel, db_path, dirs["backup"], dirs["auto_images"], dry_run=args.dry_run, force=args.force)
    except MigrationBlocked as e:
        print(f"[중단] {e}")
        return 3

    lines = rep.lines()
    if args.dry_run:
        lines.insert(3, " ※ DRY-RUN: DB는 변경되지 않았습니다.")
    out_dir = Path(args.report_dir) if args.report_dir else dirs["output"]
    out_dir.mkdir(parents=True, exist_ok=True)
    out = out_dir / f"DB이관_리포트_{datetime.now():%Y%m%d_%H%M%S}{'_dryrun' if args.dry_run else ''}.txt"
    out.write_text("\n".join(lines) + "\n", encoding="utf-8-sig")
    print("\n".join(lines))
    print(f"\n리포트 저장: {out}")
    return 0 if rep.ok() else 1


if __name__ == "__main__":
    sys.exit(main())
