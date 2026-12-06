# -*- coding: utf-8 -*-
"""
SG-NEW 판정 엑셀 일괄 반영 도구 (Phase 1b)
  python scripts/apply_sgnew_triage.py --file <판정표.xlsx> --dry-run
  python scripts/apply_sgnew_triage.py --file <판정표.xlsx>
"""
import argparse
import os
import sys
from pathlib import Path

CODE_DIR = Path(os.path.abspath(__file__)).parent.parent
if str(CODE_DIR) not in sys.path:
    sys.path.insert(0, str(CODE_DIR))

from core import db as coredb  # noqa: E402
from core.services.triage_service import TriageValidationError, apply_triage  # noqa: E402
from workspace_resolver import get_target_dirs  # noqa: E402


def _latest_triage_file(output_dir: Path) -> Path | None:
    files = sorted(
        [f for f in output_dir.glob("SG-NEW_병합판정_*.xlsx") if not f.name.startswith("~$")],
        key=lambda f: f.stat().st_mtime,
        reverse=True,
    )
    return files[0] if files else None


def main() -> int:
    ap = argparse.ArgumentParser(description="SG-NEW 병합 판정표 일괄 반영")
    ap.add_argument("--file", help="판정표 엑셀 경로 (미지정 시 Output_생성결과물 최신 파일)")
    ap.add_argument("--db", help="대상 DB 경로 (기본: oxh.db)")
    ap.add_argument("--dry-run", action="store_true", help="DB를 변경하지 않고 사전 검증 및 결과 요약만 출력")
    args = ap.parse_args()

    dirs = get_target_dirs()
    triage_path = Path(args.file) if args.file else _latest_triage_file(dirs["output"])
    if not triage_path or not triage_path.is_file():
        print("[오류] SG-NEW 판정표 엑셀 파일을 찾을 수 없습니다.")
        return 2

    db_path = Path(args.db) if args.db else coredb.default_db_path()
    if not db_path.is_file():
        print(f"[오류] DB 파일이 없습니다: {db_path}")
        return 2

    conn = coredb.connect(db_path)
    try:
        res = apply_triage(conn, triage_path, backup_dir=dirs["backup"], dry_run=args.dry_run)
    except TriageValidationError as e:
        print(f"[검증 차단]\n{e}")
        return 1
    finally:
        conn.close()

    tag = "DRY-RUN (DB 미변경)" if args.dry_run else "반영 완료"
    print("=" * 68)
    print(f" [SG-NEW 판정표 {tag}] {triage_path.name}")
    print("=" * 68)
    print(f"  • 병합(deprecated + 참조갱신) : {res['merged']}건")
    print(f"  • 신규 정식 코드 부여         : {res['promoted']}건")
    print(f"  • 프로젝트 전용 전환          : {res['project_only']}건")
    print(f"  • 스토리보드 참조 자동 갱신   : {res['storyboard_refs_updated']}건")
    if res.get("backup_path"):
        print(f"  • 반영 전 자동 백업           : {res['backup_path']}")
    if res["new_code_map"]:
        print("\n[부여된 신규 정식 코드]")
        for old_c, new_c in sorted(res["new_code_map"].items()):
            print(f"  - {old_c} → {new_c}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
