# -*- coding: utf-8 -*-
"""
AI 투입용 추출본 생성 (CLI 래퍼 · OxH Studio / Engineered by odt.)
- oxh.db가 존재하면 core.services.export_service(SQLite SSoT)에서 직접 추출합니다.
- oxh.db가 없는 초기 환경에서는 기존 db_manager(Excel)로 자동 폴백합니다.
제외: 인력 실명·나이·학력·경력 상세, 실적 계약 금액·사업 상세, 본문 전문, 자산 대장, deprecated/project_only 기능
"""
import os
import sys

CODE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if CODE_DIR not in sys.path:
    sys.path.insert(0, CODE_DIR)

from core import db as coredb  # noqa: E402
from core.services import export_service  # noqa: E402
from workspace_resolver import get_target_dirs  # noqa: E402


def main():
    dirs = get_target_dirs()
    db_path = coredb.default_db_path()
    if db_path.is_file():
        conn = coredb.connect(db_path)
        try:
            path, st = export_service.generate_ai_request_excel(conn, dirs["output"])
        finally:
            conn.close()
        src_label = f"oxh.db ({db_path.name})"
    else:
        import db_manager  # noqa: E402
        path, st = db_manager.generate_ai_request_excel(dirs["master_db"], dirs["output"], with_stats=True)
        src_label = "마스터 엑셀(폴백)"

    print(f"[완료 | {src_label}] 기능 {st['func']}건 / 인력 {st['hr']}건 / 실적 {st['ref']}건 (원본 {st['ref_raw']}건 중 핵심 압축)\n  -> {path}")
    print("※ 인력 실명·경력, 실적 금액·사업 상세, 본문 전문은 포함하지 않았습니다. 고객사명(실적_목록)은 포함되어 있으니 대외 공개가 곤란한 실적은 행을 지우고 사용하십시오.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
