# -*- coding: utf-8 -*-
"""
AI 투입용 추출본 생성 (CLI 래퍼 · OxH Studio / Engineered by odt.)
oxh.db(SQLite SSoT)에서 core.services.export_service로 경량 추출본을 생성합니다.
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
    if not db_path.is_file():
        print(f"[오류] oxh.db가 없습니다. 먼저 scripts/migrate_excel_to_db.py를 실행하십시오: {db_path}")
        return 2
    conn = coredb.connect(db_path)
    try:
        path, st = export_service.generate_ai_request_excel(conn, dirs["output"])
    finally:
        conn.close()

    print(f"[완료 | oxh.db] 기능 {st['func']}건 / 인력 {st['hr']}건 / 실적 {st['ref']}건 (원본 {st['ref_raw']}건 중 핵심 압축)\n  -> {path}")
    print("※ 인력 실명·경력, 실적 금액·사업 상세, 본문 전문은 포함하지 않았습니다. 고객사명(실적_목록)은 포함되어 있으니 대외 공개가 곤란한 실적은 행을 지우고 사용하십시오.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
