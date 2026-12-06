# -*- coding: utf-8 -*-
"""
core/seeds.py — 분류체계·제품 초기값
기존 코드에 흩어진 하드코딩 상수(db_manager.SECTOR_CODE_MAP, PRODUCT_NAME_MAP,
compliance_manager.PRODUCT_TAGS, build_proposal.BENTO_COUNTS 등)를 DB로 옮기기 위한 시드입니다.
Phase 1b부터는 DB의 taxonomy/product 테이블이 원천이 되고, 코드 상수는 제거 대상입니다.
"""

# (code, label, match_keywords) — 기존 SECTOR_CODE_MAP의 한글 키를 match_keywords로 보존
SECTORS = [
    ("PUB", "공공", "공공,지자체"),
    ("FIN", "금융", "금융"),
    ("DEF", "국방·방산", "방산,국방"),
    ("EDU", "교육", "학교,교육"),
    ("MED", "의료", "의료,병원"),
    ("ENT", "기업", "기업,대기업"),
    ("HMG", "현대차그룹", None),
    ("GLB", "글로벌", None),
    ("GEN", "일반", None),
]

ASSET_TYPES = [
    ("UI", "화면 캡처"),
    ("DIAG", "표준 도식"),
    ("CERT", "인증서"),
    ("MANUAL", "수동 작도"),
    ("NONE", "시각자산 없음"),
]

# (code, label, extra) — extra: 필요한 매핑 코드 수
LAYOUTS = [
    ("BENTO-1-ARCH", "좌 요약 + 우 대형 수동 작도", '{"count": 1}'),
    ("BENTO-1-DETAIL", "좌 상세 + 우 대형 도식·성적서", '{"count": 1}'),
    ("BENTO-2-SPLIT", "2분할", '{"count": 2}'),
    ("BENTO-3-SPLIT", "3분할", '{"count": 3}'),
    ("BENTO-6-GRID", "6분할", '{"count": 6}'),
    ("TABLE-COMPLIANCE", "요구사항 조견표", '{"count": 0}'),
    ("TABLE-HR", "투입 인력 총괄표", '{"count_min": 1, "kind": "HR"}'),
    ("TABLE-REF", "수행 실적 총괄표", '{"count_min": 1, "kind": "REF"}'),
]

PRODUCT_TAGS = [
    "망간자료전송", "CDS", "일방향(OW)", "패스워드관리", "시스템접근제어",
    "DB접근제어", "SSL 가시화", "SSL VPN", "공통·인증·제도",
]

# (code, 정식 표기, 제품군 태그)
PRODUCTS = [
    ("SG-V4", "SecureGate V4.0", "망간자료전송"),
    ("SG-CDS", "SecureGate CDS", "CDS"),
    ("PG-PM", "PassGuard PM", "패스워드관리"),
    ("PG-AM", "PassGuard / AM", "시스템접근제어"),
    ("OG", "OfficeGate", None),
]

# 신규 정식 코드 접두어 (SG-NEW 판정용)
NEW_CODE_PREFIX_BY_CATEGORY = {
    "09.사업관리/기술지원": "SG-PMO",
}
