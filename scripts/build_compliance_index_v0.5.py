# -*- coding: utf-8 -*-
"""
OxH Studio (Engineered by odt.)
Module: scripts/build_compliance_index_v0.5.py
Description: 로컬 보안 컴플라이언스 PDF 고품질 정제 색인기 (표 파편화·짧은 자투리 노이즈 제거 버전)
             - [핵심 개선 1] 하위 호·목·개조식(1., 가., ①, □, <표>) 강제 병합: 조항 내부의 세부 항목과 표가 낱개로 쪼개지지 않고 상위 조항 1건으로 온전히 묶임
             - [핵심 개선 2] 세로로 찢어진 단순 수치표·보정계수표·기능점수(FP) 계산표·목차·개정이력·삭제 조문 자동 필터링
             - [핵심 개선 3] 최소 본문 분량 및 문장 밀도 검증 도입으로 무의미한 단답형/소제목 자투리 완벽 제거
             - [빠른 정제 옵션] --clean-db-only 실행 시 PDF 재파싱 없이 기존 JSON 내 자투리·표 노이즈만 1초 만에 즉시 정리 가능
Version: v0.5
"""

import argparse
import hashlib
import importlib.util
import re
import sys
from pathlib import Path
from typing import Dict, List, Optional, Tuple

HERE = Path(__file__).resolve().parent
PROJECT_ROOT = HERE.parent if HERE.name == "scripts" else HERE
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))


def _load_compliance_manager():
    candidates = sorted(
        list(PROJECT_ROOT.glob("compliance_manager*.py")) + list(HERE.glob("compliance_manager*.py")),
        key=lambda p: (p.name, p.stat().st_mtime),
        reverse=True,
    )
    if not candidates:
        raise FileNotFoundError(
            "compliance_manager_v0.4.py (또는 상위 버전) 파일을 찾을 수 없습니다. OxH Studio 루트 폴더에 배치해 주세요."
        )
    target = candidates[0]
    spec = importlib.util.spec_from_file_location("compliance_manager", str(target))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


cm = _load_compliance_manager()
ComplianceManager = cm.ComplianceManager
COMPLIANCE_DOMAINS = cm.COMPLIANCE_DOMAINS
strip_doc_extension = cm.strip_doc_extension
build_source_line = cm.build_source_line


# =====================================================================
# 1. PDF 리더 백엔드
# =====================================================================
def compute_file_sha256(file_path: Path) -> str:
    hasher = hashlib.sha256()
    with open(file_path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            hasher.update(chunk)
    return hasher.hexdigest()


def extract_pdf_pages(pdf_path: Path) -> Tuple[List[str], str]:
    try:
        import fitz  # PyMuPDF
        pages = []
        with fitz.open(str(pdf_path)) as doc:
            if doc.needs_pass:
                doc.authenticate("")
            for page in doc:
                pages.append(page.get_text("text") or "")
        if sum(len(x.strip()) for x in pages) > 0:
            return pages, "pymupdf"
    except ImportError:
        pass
    except Exception:
        pass

    try:
        import pypdf
        reader = pypdf.PdfReader(str(pdf_path))
        if getattr(reader, "is_encrypted", False):
            try:
                reader.decrypt("")
            except Exception:
                pass
        pages = []
        for p in reader.pages:
            try:
                txt = p.extract_text() or ""
            except Exception:
                txt = ""
            pages.append(txt)
        return pages, "pypdf"
    except ImportError:
        raise RuntimeError(
            "PDF 텍스트 추출 라이브러리가 없습니다. 'pip install pymupdf' 또는 'pip install pypdf'를 설치해 주세요."
        )


def resolve_document_title(pages: List[str], pdf_filename: str) -> str:
    clean_stem = strip_doc_extension(pdf_filename)
    if re.search(r"\(\d+\)$", clean_stem) and pages:
        first_lines = [
            ln.strip() for ln in pages[0].splitlines()
            if 4 <= len(ln.strip()) <= 50 and not re.match(r"^[-–—\d\s./]+$", ln.strip())
        ]
        if first_lines:
            cover_hint = first_lines[0]
            base_without_num = re.sub(r"\s*\(\d+\)$", "", clean_stem).strip()
            if cover_hint and cover_hint != base_without_num:
                return f"{clean_stem} [{cover_hint}]"
    return clean_stem


# =====================================================================
# 2. 표지·첫 페이지 발행연월 & 페이지 번호 탐지기
# =====================================================================
DATE_PATTERNS = [
    re.compile(r"(20[12]\d)\s*[.\-/]\s*(0?[1-9]|1[0-2])(?:\s*[.\-/]|\b)"),
    re.compile(r"(20[12]\d)\s*년\s*(0?[1-9]|1[0-2])\s*월"),
]
FILENAME_DATE_PATTERN = re.compile(r"(20[12]\d)[.\-_ ]?(0[1-9]|1[0-2])")


def detect_pub_year_month(pages: List[str], doc_name: str) -> str:
    fn_match = FILENAME_DATE_PATTERN.search(doc_name)
    if fn_match:
        return f"{fn_match.group(1)}.{int(fn_match.group(2)):02d}"

    inspect_chunks = pages[:6] + (pages[-2:] if len(pages) > 6 else [])
    found_ym: List[Tuple[int, int]] = []
    for text in inspect_chunks:
        for pat in DATE_PATTERNS:
            for m in pat.finditer(text):
                yr, mo = int(m.group(1)), int(m.group(2))
                if 2010 <= yr <= 2030:
                    found_ym.append((yr, mo))

    if found_ym:
        yr, mo = max(found_ym)
        return f"{yr}.{mo:02d}"

    cover_text = "\n".join(pages[:3])
    yr_only = re.findall(r"\b(20[12]\d)\s*년?\b", cover_text)
    valid_yrs = [int(y) for y in yr_only if 2010 <= int(y) <= 2030]
    if valid_yrs:
        return f"{max(valid_yrs)}"

    return "초판기준"


FOOTER_PAGE_PATTERNS = [
    re.compile(r"^[-–—\s]*(\d{1,4})[-–—\s]*$"),
    re.compile(r"^(\d{1,4})\s*/\s*\d{1,4}$"),
    re.compile(r"^[pP]\.?\s*(\d{1,4})$"),
]


def detect_page_number(page_text: str, pdf_page_idx_1based: int) -> str:
    lines = [ln.strip() for ln in page_text.splitlines() if ln.strip()]
    if lines:
        edge_lines = lines[:2] + lines[-2:]
        for ln in edge_lines:
            for pat in FOOTER_PAGE_PATTERNS:
                m = pat.match(ln)
                if m:
                    num_str = m.group(1)
                    if num_str.isdigit():
                        printed_num = int(num_str)
                        if 1 <= printed_num <= 1800 and not (2010 <= printed_num <= 2035 and pdf_page_idx_1based < 100):
                            return str(printed_num)
    return str(pdf_page_idx_1based)


# =====================================================================
# 3. 도메인 & 8대 전략 제품군 정밀 다중 분류기
# =====================================================================
def classify_domain_by_docname(doc_name: str) -> str:
    name = doc_name.upper()
    if any(k in name for k in ["N2SF", "국가 망 보안체계", "국가망보안체계", "망분리 예외", "모델", "보안통제_항목", "보안통제 항목"]):
        return COMPLIANCE_DOMAINS[0]
    if any(k in name for k in ["보안요구사항", "보안적합성", "일몰", "암호", "양자", "CBOM", "KCMVP"]):
        return COMPLIANCE_DOMAINS[1]
    if any(k in name for k in ["전자금융", "금융권", "금융보안"]):
        return COMPLIANCE_DOMAINS[2]
    if any(k in name for k in ["클라우드", "제로트러스트", "ZERO TRUST", "공급망", "사이버보안기본지침", "기반시설", "백서"]):
        return COMPLIANCE_DOMAINS[3]
    if any(k in name for k in ["개인정보", "ISMS", "정보통신망", "패스워드", "비밀번호", "CPO", "병원", "내부회계"]):
        return COMPLIANCE_DOMAINS[4]
    return COMPLIANCE_DOMAINS[5]


PRODUCT_LINE_RULES: List[Tuple[str, List[str]]] = [
    ("망간자료전송", [
        "망간 자료전송", "망간자료전송", "자료전송제품", "스트림연계제품", "스트림 망연계",
        "전송통제서버", "망연계", "망 연계", "간접연동", "중계서버", "망분리 예외",
        "파일 전송 통제", "스트림 전송 통제", "반출·반입", "반출입"
    ]),
    ("CDS", [
        "CDS", "CROSS DOMAIN", "크로스 도메인", "TRANSFER CDS", "ACCESS CDS", "MLS CDS",
        "다중등급보안", "상이한 보안 등급", "서로 다른 보안등급", "도메인 간", "보안등급 간",
        "모델11", "모델 11", "체계연동", "중요도 레이블", "SENSITIVITY LABEL"
    ]),
    ("일방향(OW)", [
        "일방향 전송", "일방향 정보흐름", "일방향 매체", "일방향 데이터", "단방향 전송",
        "단방향", "DATA DIODE", "데이터 다이오드", "DUAL DIODE", "ONE-WAY",
        "제어시스템망", "제어망", "일방향성 유지"
    ]),
    ("패스워드관리", [
        "패스워드관리제품", "패스워드 관리", "패스워드 정책", "패스워드 발급",
        "패스워드 선택", "패스워드 생성", "패스워드 등록", "패스워드 변경", "패스워드 재사용",
        "비밀번호 작성규칙", "비밀번호 관리", "초기 패스워드", "일회용 비밀번호", "특권계정 패스워드",
        "최고관리자 패스워드", "안전하게 저장"
    ]),
    ("시스템접근제어", [
        "시스템접근관리", "시스템 접근관리", "운영체제(서버) 접근통제", "서버 접근통제",
        "시스템 접근통제", "시스템 접근제어", "관리대상시스템", "강제적 접근통제", "강제적 접근 통제",
        "역할기반 접근통제", "역할기반 접근 통제", "RBAC", "임의적 접근통제", "직무분리",
        "원격 터미널", "명령어 통제", "세션 통제", "세션 감사", "특권접근", "접근권한 차등",
        "서버·네트워크·보안장비", "접근권한의 관리"
    ]),
    ("DB접근제어", [
        "데이터베이스 접근통제", "데이터베이스 접근제어", "DB접근제어", "DB 접근통제", "DB 접근제어",
        "DB 사용자", "데이터베이스 관리자", "DBA", "SQL문", "DCL", "DDL", "DML",
        "관계형 데이터베이스", "쿼리 통제", "DB암호화", "데이터베이스 작업"
    ]),
    ("SSL 가시화", [
        "SSL 가시성", "SSL 가시화", "TLS 가시성", "복호화 프록시", "SSL/TLS 복호화",
        "INLINE SSL", "SSL VISIBILITY", "암호화된 트래픽", "암호화된 정보흐름",
        "트래픽 복호화", "암호화 패킷 가시성", "가시성 장비"
    ]),
    ("SSL VPN", [
        "가상사설망", "SSL VPN", "IPSEC VPN", "VPN게이트웨이", "VPN 게이트웨이",
        "VPN 클라이언트", "가상채널", "터널링", "분할 터널링", "원격접속 보안",
        "원격 근무", "원격지 접속", "이동통신망", "모바일 연계체계"
    ]),
]

COMMON_CERT_KEYWORDS = [
    "암호모듈", "KCMVP", "검증필 암호", "보안적합성", "보안기능 확인서", "보안기능확인서",
    "CC인증", "사전인증", "신속확인서", "양자내성", "PQC", "CBOM", "SBOM",
    "공급망", "CSAP", "K-RMF", "ISMS-P", "감사기록", "자체보호", "과업심의", "대가산정"
]


def tag_product_lines(doc_name: str, section_str: str, clause_title: str, clause_text: str) -> List[str]:
    local_context = f"{section_str} {clause_title} {clause_text}".upper()
    doc_upper = doc_name.upper()
    matched: List[str] = []

    for prod_tag, keywords in PRODUCT_LINE_RULES:
        if any(kw.upper() in local_context for kw in keywords):
            matched.append(prod_tag)

    if not matched:
        if "CDS" in doc_upper or "모델11" in doc_upper or "모델 11" in doc_upper:
            matched.append("CDS")
        elif "패스워드" in doc_upper or "비밀번호" in doc_upper:
            matched.append("패스워드관리")
        elif "망간" in doc_upper or "망연계" in doc_upper:
            matched.append("망간자료전송")

    if not matched or any(ck.upper() in local_context for ck in COMMON_CERT_KEYWORDS):
        if "공통·인증·제도" not in matched:
            matched.append("공통·인증·제도")

    return matched


# =====================================================================
# 4. 표 파편화 & 자투리 노이즈 정밀 판별기 (핵심 품질 필터)
# =====================================================================
RUNNING_DATE_HEADER_RE = re.compile(r"^20[12]\d\.\s*\d{1,2}\.\s*\d{1,2}\.?\s+.+$")
TOC_DOT_LEADER_RE = re.compile(r"(?:\.\s*){4,}|[·…]{4,}|─{4,}")
SENTENCE_ENDING_RE = re.compile(r"(?:다|요|임|함|음|됨|봄|줌|큼|뜸)[.!?]?$")

# 삭제된 법령 조문 ('제15조의2 삭제 <2023. 6. 30.>')
DELETED_ARTICLE_RE = re.compile(r"^제\s*\d+\s*조(?:의\s*\d+)?\s*삭제\b")

# 목차·개정이력·집필진·판권 등 비본문 페이지/섹션 감지
BOILERPLATE_TITLE_RE = re.compile(
    r"^(?:목\s*차|표\s*목\s*차|그\s*림\s*목\s*차|CONTENTS|개정\s*이력|제\s*·?\s*개정\s*이력|"
    r"문서\s*이력|집필진|작성자\s*명단|참여\s*연구진|발간사|머리말|참고\s*문헌|찾아보기|저작권\s*안내)$",
    re.IGNORECASE,
)

# 규범적·해설적 서술어 단서 (실제 컴플라이언스 문장인지 vs 단순 단어/수치 나열 표인지 판별)
NORMATIVE_PROSE_CUES = [
    "한다", "해야", "하여야", "금지", "제한", "준수", "적용", "수행", "제공", "관리",
    "보호", "검증", "확인", "차단", "분리", "허용", "통제", "수립", "운영", "보관",
    "포함", "권고", "의미", "말한다", "경우", "위하여", "따라", "기준", "원칙", "가능하다", "필요하다",
]


def is_boilerplate_page(page_text: str) -> bool:
    """목차(TOC), 개정이력, 판권 페이지 전체를 사전에 건너뛰어 목차 줄이 수백 개 조항으로 쪼개지는 현상을 차단합니다."""
    lines = [ln.strip() for ln in page_text.splitlines() if ln.strip()]
    if not lines:
        return True

    top_lines = lines[:5]
    for tl in top_lines:
        cleaned_tl = re.sub(r"^[ⅠⅡⅢⅣⅤⅥⅦⅧⅨⅩ\d.\-\s\[\]()]+", "", tl).strip()
        if BOILERPLATE_TITLE_RE.match(cleaned_tl):
            return True

    # 페이지 내 점선 리더(......) 또는 '제목 + 끝 페이지 숫자' 패턴이 다수면 목차 페이지로 판정
    dot_lines = sum(1 for ln in lines if TOC_DOT_LEADER_RE.search(ln))
    if dot_lines >= 4:
        return True

    toc_num_end = sum(1 for ln in lines if re.search(r"\s+\d{1,3}$", ln) and len(ln) <= 55)
    if len(lines) >= 8 and (toc_num_end / len(lines)) >= 0.55:
        return True

    return False


def is_high_quality_clause(
    code: str,
    title: str,
    verbatim: str,
    is_strict_code: bool,
    min_chars: int = 90,
) -> Tuple[bool, str]:
    """
    잘게 쪼개진 표 조각, 보정계수/단가 숫자 나열, 1~2줄짜리 짧은 소제목을 걸러냅니다.
    반환값: (통과 여부, 제외 사유 코드)
    """
    text = (verbatim or "").strip()
    if not text:
        return False, "empty"

    # 1. 법령 삭제 조문 제외 ('제14조 삭제 <2022.12.1>')
    first_line = text.splitlines()[0].strip()
    if DELETED_ARTICLE_RE.match(first_line):
        return False, "deleted_article"

    if BOILERPLATE_TITLE_RE.match(title.strip()):
        return False, "boilerplate"

    if TOC_DOT_LEADER_RE.search(text[:160]):
        return False, "toc_line"

    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    body_lines = lines[1:] if len(lines) > 1 else lines
    body_text = "\n".join(body_lines).strip()

    # 2. 최소 글자수 기준 (법령/명시적 통제코드도 본문이 너무 짧으면 제외, 일반 항목은 더 엄격히 적용)
    effective_min = max(65, min_chars - 25) if is_strict_code else min_chars
    if len(text) < effective_min:
        return False, "too_short"

    # 제목 줄을 뺀 순수 본문이 35자 미만인 껍데기 헤더 제외
    if len(lines) > 1 and len(body_text) < 35:
        return False, "header_only"

    # 3. 세로로 찢어진 PDF 표 파편(단어/숫자 셀 나열) 검사
    # 예: 보정계수 표 ['단순', '한국어', '0.62', '0.82', '1.00', '한자', '1.24' ...]
    hangul_chars = len(re.findall(r"[가-힣]", text))
    alpha_chars = len(re.findall(r"[A-Za-z]", text))
    digit_punc_chars = len(re.findall(r"[0-9.,%\-~/|()<>\[\]]", text))
    meaningful_letters = hangul_chars + alpha_chars

    # 한글이 거의 없거나 숫자·기호가 글자보다 비정상적으로 많은 단순 수치표 제외
    if hangul_chars < 20:
        return False, "low_hangul"
    if digit_punc_chars > meaningful_letters * 1.15:
        return False, "numeric_table"

    # 줄당 평균 길이 및 문장형 줄(20자 이상) 존재 여부 검사
    short_cell_lines = sum(1 for ln in lines if len(ln) <= 10)
    long_sentence_lines = sum(1 for ln in lines if len(ln) >= 22)
    has_normative_cue = any(cue in text for cue in NORMATIVE_PROSE_CUES)

    if len(lines) >= 6:
        short_ratio = short_cell_lines / len(lines)
        # 짧은 표 셀이 55% 이상이면서 긴 서술 문장이 거의 없는 순수 표 조각 제거
        if short_ratio >= 0.55 and long_sentence_lines < 2:
            return False, "shredded_table"
        if short_ratio >= 0.70 and not has_normative_cue:
            return False, "shredded_table"

    # 비정형 항목(일반 가이드라인 섹션 등)인데 서술어 단서도 없고 긴 문장도 없는 단순 목록/표 제외
    if not is_strict_code and long_sentence_lines == 0 and not has_normative_cue:
        return False, "non_sentence_fragment"

    # SW 대가산정 가이드 등의 비보안 순수 공수/보정계수 계산 예시표 노이즈 억제
    if any(k in text for k in ["보정계수", "1일작업량", "1일 작업량", "탈초", "해서체", "행서체"]) and not any(
        sk in text for sk in ["보안", "암호", "인증", "접근", "취약점", "개인정보", "과업심의", "유지관리"]
    ):
        return False, "non_security_cost_table"

    return True, "ok"


def compact_table_cell_lines(lines: List[str]) -> List[str]:
    """
    조항 내부에 포함된 표 셀이 1단어씩 세로로 찢어진 경우(8자 이하 단답 줄 연속),
    가독성을 해치지 않게 ' | '로 한 줄에 묶어 깔끔하게 정돈합니다.
    """
    compacted: List[str] = []
    cell_buf: List[str] = []

    def _flush_buf():
        nonlocal cell_buf
        if not cell_buf:
            return
        if len(cell_buf) >= 3:
            compacted.append(" | ".join(cell_buf))
        else:
            compacted.extend(cell_buf)
        cell_buf = []

    for ln in lines:
        if len(ln) <= 9 and not SENTENCE_ENDING_RE.search(ln) and not re.match(r"^[①②③④⑤⑥⑦⑧⑨⑩\-•*]", ln):
            cell_buf.append(ln)
            if len(cell_buf) >= 8:
                _flush_buf()
        else:
            _flush_buf()
            compacted.append(ln)

    _flush_buf()
    return compacted


# =====================================================================
# 5. 응집형(Cohesive) 조항 파서 — 하위 호·목·개조식·내장 표 분리 금지!
# =====================================================================
CHAPTER_SECTION_RE = re.compile(
    r"^(?:#+\s*)?(제\s*\d+\s*[편장절관]|\d{1,2}\s*[장절]|부록\s*\d*|PART\s*\d+|[ⅠⅡⅢⅣⅤⅥⅦⅧⅨⅩ]+\.\s*[^.]+|"
    r"(?:가상사설망|네트워크 접근통제|망간\s*자료전송|시스템\s*접근관리|데이터베이스 접근통제|운영체제\(서버\) 접근통제|패스워드관리)제품.*)$",
    re.IGNORECASE,
)

# [Tier 1: 엄격한 독립 조항 코드] -> 언제나 독립 조항으로 분리 (내부의 1., 가., □, <표>는 모두 이 조항 안으로 흡수!)
P_LAW_ARTICLE = re.compile(r"^(제\s*\d+\s*조(?:의\s*\d+)?)\s*(?:\(([^)]+)\))?(?:\s*(.*))?$")
P_BYULPYO = re.compile(r"^([\[<〈]\s*(?:별표|별지)\s*\d+(?:의\s*\d+)?\s*[\]>〉])\s*(.*)$")
P_CONTROL_CODE = re.compile(
    r"^\[?((?:N2SF|K-RMF|ISMS)-[A-Z0-9]{1,5}(?:-[A-Z0-9]{1,5})?|(?:AC|IA|SC|AU|CM|SI|MP|PE|PS|RA|CA|PL|IR|MA|AT|CP|SA|PM)-\d{1,3}(?:-\d{1,2})?|활동-\d+-\d+)\]?(?:\s+(.+))?$"
)
P_MULTI_NUM_CODE = re.compile(
    r"^(?!20[12]\d\.)(\d{1,2}\.\d{1,2}\.\d{1,3}(?:\.\d{1,2})?)(?:\s+(.+))?$"
)

# [Tier 2: 가이드라인·해설서 상위 절 제목] -> '1.', '가.', '<표>' 같은 세부 항목은 더 이상 쪼개지 않고 오직 '1.2 절제목' 또는 'Ⅰ. 대제목' 수준에서만 분리!
P_TWO_NUM_HEADING = re.compile(
    r"^(?!20[12]\d\.)(\d{1,2}\.\d{1,2})\s+([가-힣A-Za-z\[(<「『].{2,62})$"
)
P_ROMAN_OR_MAJOR_SYM = re.compile(
    r"^(?:#+\s*)?(?:([ⅠⅡⅢⅣⅤⅥⅦⅧⅨⅩ]+)\.|([□■]))\s*([가-힣A-Za-z\[(<「『‘'].{3,58})$"
)
P_TABLE_CAPTION = re.compile(
    r"^(?:[<\[]\s*표\s*([\d\-.]+)\s*[>\]]|표\s*(\d+(?:[-.]\d+)*))\s*(.{2,65})$"
)


def detect_clause_boundary(
    line: str,
    active_is_strict: bool,
    active_char_len: int,
    active_text_preview: str = "",
) -> Optional[Tuple[str, str, bool, bool]]:
    """
    새 조항 경계인지 판별합니다.
    반환값: (code, title, needs_next_line_title, is_strict_code)
    - 핵심 원칙: 현재 엄격한 조항(제N조, 1.1.1, N2SF-코드 등)이 열려 있고 분량이 2,400자 미만이면,
      하위 개조식(□, 1., 가., <표>)에서 절대 쪼개지 않고 부모 조항 본문으로 통합합니다!
    """
    if RUNNING_DATE_HEADER_RE.match(line) or TOC_DOT_LEADER_RE.search(line):
        return None

    # --- Tier 1: 법령 조문 / 별표 / 명시적 통제코드 / 3단 요구사항 번호(1.1.1) ---
    m = P_LAW_ARTICLE.match(line)
    if m:
        code = re.sub(r"\s+", "", m.group(1))
        paren_title = (m.group(2) or "").strip()
        rest = (m.group(3) or "").strip()
        title = paren_title or (rest[:55] if rest else "")
        return code, title, (not title), True

    m = P_BYULPYO.match(line)
    if m and len(line) <= 80:
        code = re.sub(r"\s+", " ", m.group(1)).strip("[]<>〈〉 ")
        title = (m.group(2) or "").strip()[:65]
        return code, title, (not title), True

    m = P_CONTROL_CODE.match(line)
    if m and len(line) <= 90:
        code = m.group(1).strip()
        title = (m.group(2) or "").strip()[:70]
        return code, title, (not title), True

    m = P_MULTI_NUM_CODE.match(line)
    if m and len(line) <= 95:
        code = m.group(1).strip()
        title = (m.group(2) or "").strip()[:70]
        return code, title, (not title), True

    # --- Tier 2: 가이드라인 상위 절 제목 (단, 엄격 조항 내부의 세부 설명일 때는 쪼개지 않음) ---
    m = P_TWO_NUM_HEADING.match(line)
    if m:
        code, title = m.group(1).strip(), m.group(2).strip()
        # 소수점 수치(예: '1.00 보통', '0.62 한국어') 오인식 완벽 차단: 소수 둘째자리 00 등 배제
        if not re.match(r"^\d+\.\d{2}$", code) and not SENTENCE_ENDING_RE.search(title):
            return code, title, False, False

    # 표 캡션('<표 1>', '표 5-14'): 현재 조항 본문에서 직접 언급한 표('<표 1>' 등)면 현재 조항에 그대로 통합하고,
    # 언급하지 않은 별개의 독립 표라면 앞 조항 오염 방지를 위해 새 블록으로 분리한 뒤 수치표 노이즈 필터로 검증
    m = P_TABLE_CAPTION.match(line)
    if m:
        tbl_num = (m.group(1) or m.group(2) or "").strip()
        tbl_title = m.group(3).strip()
        if tbl_num and re.search(rf"표\s*{re.escape(tbl_num)}\b", active_text_preview):
            return None  # 부모 조항이 참조 중인 표이므로 쪼개지 않고 본문에 유지!
        return f"표 {tbl_num}".strip(), tbl_title, False, False

    # 로마자 대제목(Ⅰ., Ⅱ.) 또는 대항목(□)은 기존 조항이 엄격 코드가 아니거나 충분히 길 때만 새 블록으로 분리
    if not active_is_strict or active_char_len >= 1200:
        m = P_ROMAN_OR_MAJOR_SYM.match(line)
        if m:
            roman_tok, sym_tok, title = m.group(1), m.group(2), m.group(3).strip()
            if not SENTENCE_ENDING_RE.search(title):
                if roman_tok or active_char_len >= 320 or active_char_len == 0:
                    code = f"{roman_tok}." if roman_tok else "주요항목"
                    return code, title, False, False

    return None


def parse_clauses_from_pages(
    pages: List[str],
    doc_title: str,
    file_hash_short: str,
    pub_ym: str,
    location_label: str = "보안 컴플라이언스 정리",
    keyword_filter: Optional[List[str]] = None,
    min_chars: int = 95,
) -> Tuple[List[Dict], int]:
    """
    반환값: (정제 통과한 고품질 조항 리스트, 노이즈로 걸러낸 파편 건수)
    """
    clean_doc = strip_doc_extension(doc_title)
    domain = classify_domain_by_docname(clean_doc)
    extracted: List[Dict] = []
    filtered_noise_cnt = 0

    current_section = ""
    active_clause: Optional[Dict] = None

    def _build_and_validate(
        code: str,
        title: str,
        page_str: str,
        section_str: str,
        raw_lines: List[str],
        is_strict: bool,
    ) -> Optional[Dict]:
        nonlocal filtered_noise_cnt
        tidy_lines = compact_table_cell_lines(raw_lines)
        verbatim = "\n".join(tidy_lines).strip()

        ok, _reason = is_high_quality_clause(
            code=code,
            title=title,
            verbatim=verbatim,
            is_strict_code=is_strict,
            min_chars=min_chars,
        )
        if not ok:
            filtered_noise_cnt += 1
            return None

        if keyword_filter:
            hay = f"{code} {title} {verbatim}".lower()
            if not any(k.lower() in hay for k in keyword_filter):
                return None

        prod_tags = tag_product_lines(clean_doc, section_str, title, verbatim)
        raw_id_seed = f"{file_hash_short}|{clean_doc}|{code}|{page_str}|{title[:30]}|{verbatim[:40]}"
        raw_hash = hashlib.md5(raw_id_seed.encode("utf-8")).hexdigest()[:10].upper()
        comp_id = f"AUTO-{raw_hash}"

        sec_display = section_str if (section_str and section_str != title) else code
        source_line = build_source_line(
            location=location_label,
            doc_name=clean_doc,
            pub_ym=pub_ym,
            page=page_str,
            section=sec_display,
        )

        return {
            "comp_id": comp_id,
            "control_code": code,
            "title": title or code,
            "domain": domain,
            "product_tags": prod_tags,
            "match_type": "직접근거",
            "verbatim_text": verbatim,
            "analysis_point": "",
            "location": location_label,
            "doc_name": clean_doc,
            "pub_ym": pub_ym,
            "page": page_str,
            "section": section_str,
            "source_line": source_line,
        }

    def _flush_clause(clause_obj: Optional[Dict]):
        if not clause_obj:
            return
        rec = _build_and_validate(
            code=clause_obj["code"],
            title=clause_obj["title"] or clause_obj["section"] or clause_obj["code"],
            page_str=clause_obj["page"],
            section_str=clause_obj["section"],
            raw_lines=clause_obj["lines"],
            is_strict=clause_obj.get("is_strict", False),
        )
        if rec:
            extracted.append(rec)

    for idx0, page_text in enumerate(pages):
        if is_boilerplate_page(page_text):
            continue

        pdf_page_num = idx0 + 1
        page_label = detect_page_number(page_text, pdf_page_num)

        for raw_line in page_text.splitlines():
            line = raw_line.strip()
            if not line:
                continue

            if any(pat.match(line) for pat in FOOTER_PAGE_PATTERNS):
                continue

            if CHAPTER_SECTION_RE.match(line) and len(line) <= 65 and not TOC_DOT_LEADER_RE.search(line):
                current_section = re.sub(r"^#+\s*", "", line).strip()

            # 삭제된 법령 조문('제76조 삭제 <...>')이 나오면 앞 조항만 마감하고 즉시 건너뜀
            if DELETED_ARTICLE_RE.match(line):
                _flush_clause(active_clause)
                active_clause = None
                filtered_noise_cnt += 1
                continue

            cur_len = sum(len(x) for x in active_clause["lines"]) if active_clause else 0
            cur_strict = bool(active_clause.get("is_strict")) if active_clause else False
            cur_preview = "\n".join(active_clause["lines"][:6]) if active_clause else ""

            hdr = detect_clause_boundary(
                line,
                active_is_strict=cur_strict,
                active_char_len=cur_len,
                active_text_preview=cur_preview,
            )
            if hdr is not None:
                code, title, needs_title, is_strict = hdr
                # '1.4 절제목' 직후 본문 없이 바로 '1.4.1'이 이어지면 절제목만 상위 컨텍스트로 넘김
                if (
                    active_clause is not None
                    and not active_clause.get("is_strict")
                    and len(active_clause["lines"]) == 1
                    and len(active_clause["lines"][0]) < 75
                ):
                    current_section = active_clause["lines"][0]
                else:
                    _flush_clause(active_clause)

                active_clause = {
                    "code": code,
                    "title": title,
                    "needs_title": needs_title,
                    "is_strict": is_strict,
                    "page": page_label,
                    "section": current_section,
                    "lines": [line],
                }
            elif active_clause is not None:
                if active_clause.get("needs_title") and line not in ("필수", "조건부 필수", "선택", "요구항목", "정의"):
                    if not RUNNING_DATE_HEADER_RE.match(line):
                        active_clause["title"] = line[:72]
                        active_clause["needs_title"] = False

                if RUNNING_DATE_HEADER_RE.match(line):
                    continue

                if cur_len < 3800:
                    active_clause["lines"].append(line)
                else:
                    prev_code = active_clause["code"]
                    prev_title = active_clause["title"]
                    prev_strict = active_clause["is_strict"]
                    _flush_clause(active_clause)
                    active_clause = {
                        "code": prev_code,
                        "title": f"{prev_title} (계속)",
                        "needs_title": False,
                        "is_strict": prev_strict,
                        "page": page_label,
                        "section": current_section,
                        "lines": [line],
                    }

    _flush_clause(active_clause)

    # 슬라이드·도식형 가이드북 등 정형 코드가 없는 문서는 의미 있는 본문 페이지 단위로 정제 적재
    if len(extracted) == 0:
        for idx0, page_text in enumerate(pages):
            if is_boilerplate_page(page_text):
                continue
            clean_lines = [
                ln.strip() for ln in page_text.splitlines()
                if ln.strip() and not TOC_DOT_LEADER_RE.search(ln) and not RUNNING_DATE_HEADER_RE.match(ln)
            ]
            if not clean_lines:
                continue
            page_label = detect_page_number(page_text, idx0 + 1)
            first_title = clean_lines[0][:65]
            rec = _build_and_validate(
                code=f"p.{page_label}",
                title=first_title,
                page_str=page_label,
                section_str="페이지 핵심본문",
                raw_lines=clean_lines,
                is_strict=False,
            )
            if rec:
                extracted.append(rec)

    return extracted, filtered_noise_cnt


# =====================================================================
# 6. 기존 마스터 DB 즉시 정제 모드 (--clean-db-only) & CLI 메인 실행부
# =====================================================================
def clean_existing_db(mgr: ComplianceManager, min_chars: int = 95) -> Tuple[int, int]:
    """PDF를 다시 읽지 않고도 현재 compliance_master_v0.1.json 내 AUTO-* 파편만 1초 만에 정제할 때 사용"""
    items = mgr.load_items()
    before_cnt = len(items)
    kept: List[Dict] = []

    for it in items:
        cid = str(it.get("comp_id", ""))
        # 수동 등록(COMP-*) 및 핵심 시드(SEED-*) 또는 사용자가 직접 해설을 단 항목은 무조건 보존
        if not cid.startswith("AUTO-") or (it.get("analysis_point") or "").strip():
            kept.append(it)
            continue

        code = str(it.get("control_code", ""))
        is_strict = bool(
            P_LAW_ARTICLE.match(code)
            or P_MULTI_NUM_CODE.match(code)
            or P_CONTROL_CODE.match(code)
            or code.startswith("별표")
        )
        # 과거 v0.3/v0.4에서 '1.', '가.', '핵심항목'으로 잘게 쪼개진 단편 정리
        ok, _ = is_high_quality_clause(
            code=code,
            title=str(it.get("title", "")),
            verbatim=str(it.get("verbatim_text", "")),
            is_strict_code=is_strict,
            min_chars=min_chars,
        )
        if ok:
            kept.append(it)

    mgr.bulk_upsert(kept, replace_auto=True)
    return before_cnt, len(kept)


def main():
    parser = argparse.ArgumentParser(
        description="OxH Studio 로컬 보안 컴플라이언스 고품질 정제 색인기 (v0.5 - 표 파편화·자투리 제거)"
    )
    parser.add_argument("--pdf-dir", type=str, default=None, help="컴플라이언스 원본 PDF 폴더 경로")
    parser.add_argument("--db-file", type=str, default="compliance_master_v0.1.json", help="마스터 JSON 파일명")
    parser.add_argument("--location-label", type=str, default="보안 컴플라이언스 정리", help="출처 위치 표기명")
    parser.add_argument("--keywords", type=str, default="", help="특정 키워드 포함 조항만 선별 시 지정")
    parser.add_argument("--min-chars", type=int, default=95, help="일반 항목 최소 글자수 기준 (기본값: 95자)")
    parser.add_argument("--clean-db-only", action="store_true", help="PDF 재추출 없이 현재 JSON의 자투리·표 파편만 즉시 제거")
    parser.add_argument("--keep-identical-bytes", action="store_true", help="SHA-256 완전 동일 복제본도 강제 포함")
    parser.add_argument("--keep-old-auto", action="store_true", help="이전 버전 AUTO-* 항목을 지우지 않고 유지할 때만 지정")
    parser.add_argument("--dry-run", action="store_true", help="DB 저장 없이 추출·필터링 건수만 점검")
    args = parser.parse_args()

    mgr = ComplianceManager(db_filename=args.db_file)

    if args.clean_db_only:
        before_c, after_c = clean_existing_db(mgr, min_chars=args.min_chars)
        print(f"[기존 DB 즉시 정제 완료] {before_c:,}건 -> {after_c:,}건 (표 파편·자투리 {before_c - after_c:,}건 제거됨)")
        return

    pdf_dir = Path(args.pdf_dir) if args.pdf_dir else mgr.data_dir
    if not pdf_dir.exists():
        pdf_dir.mkdir(parents=True, exist_ok=True)

    pdf_files = sorted(pdf_dir.rglob("*.pdf"))
    if not pdf_files:
        print(f"[알림] '{pdf_dir}' 경로에 PDF 파일이 없어 기존 DB 정제 모드로 전환합니다.")
        before_c, after_c = clean_existing_db(mgr, min_chars=args.min_chars)
        print(f"[기존 DB 정제 완료] {before_c:,}건 -> {after_c:,}건 (자투리 {before_c - after_c:,}건 제거됨)")
        return

    target_pdfs: List[Tuple[Path, str]] = []
    seen_hashes: Dict[str, str] = {}
    for p in pdf_files:
        file_sha = compute_file_sha256(p)
        if not args.keep_identical_bytes and file_sha in seen_hashes:
            print(f"[완전 동일 바이트 제외] '{p.name}' == '{seen_hashes[file_sha]}'")
            continue
        seen_hashes[file_sha] = p.name
        target_pdfs.append((p, file_sha[:8]))

    kw_list = [k.strip() for k in args.keywords.split(",") if k.strip()] if args.keywords else None
    all_extracted: List[Dict] = []
    total_filtered_noise = 0

    print(f"=== OxH Studio 고품질 컴플라이언스 정밀 색인 시작 (v0.5 | 대상 PDF: {len(target_pdfs)}개) ===")
    for idx, (pdf_path, short_hash) in enumerate(target_pdfs, start=1):
        try:
            pages, engine_used = extract_pdf_pages(pdf_path)
            total_chars = sum(len(pg.strip()) for pg in pages)
            doc_title = resolve_document_title(pages, pdf_path.name)
            pub_ym = detect_pub_year_month(pages, pdf_path.name)

            if total_chars < 30:
                print(f"[{idx:02d}/{len(target_pdfs):02d}] {doc_title} -> [건너뜀] 텍스트 레이어 없음 (스캔본)")
                continue

            clauses, noise_cnt = parse_clauses_from_pages(
                pages=pages,
                doc_title=doc_title,
                file_hash_short=short_hash,
                pub_ym=pub_ym,
                location_label=args.location_label,
                keyword_filter=kw_list,
                min_chars=args.min_chars,
            )
            total_filtered_noise += noise_cnt
            print(
                f"[{idx:02d}/{len(target_pdfs):02d}] {doc_title} ({pub_ym} | {len(pages)}p) "
                f"-> 알짜 조항 {len(clauses)}건 적재 (표 파편·자투리 {noise_cnt}건 자동 제외)"
            )
            all_extracted.extend(clauses)
        except Exception as e:
            print(f"[오류] {pdf_path.name} 처리 실패: {e}")

    if args.dry_run:
        print(f"\n[Dry-Run 완료] 알짜 조항 {len(all_extracted):,}건 / 제외된 노이즈 {total_filtered_noise:,}건")
        return

    replace_auto_flag = not args.keep_old_auto
    total_after = mgr.bulk_upsert(all_extracted, replace_auto=replace_auto_flag)

    loaded = mgr.load_items()
    tag_stats = {t: 0 for t in getattr(cm, "PRODUCT_TAGS", [])}
    for it in loaded:
        for t in it.get("product_tags", []):
            tag_stats[t] = tag_stats.get(t, 0) + 1

    print("-" * 62)
    print(
        f"[정제 색인 완료] 알짜 조항 {len(all_extracted):,}건 반영 (불필요 표·자투리 {total_filtered_noise:,}건 걸러냄) "
        f"-> 최종 마스터 DB 총 {total_after:,}건"
    )
    print("[8대 제품군 + 공통 분류 현황]")
    for t_name, cnt in tag_stats.items():
        print(f"  • {t_name}: {cnt:,}건")


if __name__ == "__main__":
    main()
