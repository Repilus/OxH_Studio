# -*- coding: utf-8 -*-
"""
AI 투입용 추출본 생성 (CLI 래퍼 · OxH Studio / Engineered by odt.)
실제 추출 로직은 db_manager.generate_ai_request_excel() 단일 엔진에 있으며,
웹 API(/api/ai-extract-excel)와 이 스크립트가 동일한 결과물을 만듭니다.
제외: 인력 실명·나이·학력·경력 상세, 실적 계약 금액·사업 상세, 본문 전문, 자산 대장
"""
import os
import sys

CODE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if CODE_DIR not in sys.path:
    sys.path.insert(0, CODE_DIR)

import db_manager  # noqa: E402
from workspace_resolver import get_target_dirs  # noqa: E402


def main():
    dirs = get_target_dirs()
    path, st = db_manager.generate_ai_request_excel(dirs["master_db"], dirs["output"], with_stats=True)
    print(f"[완료] 기능 {st['func']}건 / 인력 {st['hr']}건 / 실적 {st['ref']}건 (원본 {st['ref_raw']}건 중 핵심 압축)\n  -> {path}")
    print("※ 인력 실명·경력, 실적 금액·사업 상세, 본문 전문은 포함하지 않았습니다. 고객사명(실적_목록)은 포함되어 있으니 대외 공개가 곤란한 실적은 행을 지우고 사용하십시오.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
