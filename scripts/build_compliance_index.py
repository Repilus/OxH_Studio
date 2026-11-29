# -*- coding: utf-8 -*-
"""
OxH Studio (Engineered by odt.)
Module: scripts/build_compliance_index_v0.2.py
Description: 로컬 보안 컴플라이언스 PDF 전수 추출 및 마스터 DB 자동 색인기
             - 100% 무(無)API 순수 파이썬 규칙 기반 초고속 추출 (로컬 LLM 의존성 완전 제거)
             - 파일명 '(1)' 임의 스킵 제거 -> SHA-256 바이트 해시 기반 실제 완전 동일 바이너리만 판별
             - 표지/첫 페이지 발행연월 자동 탐지 + 실제/표기 페이지 번호 정밀 추출
             - 조항 코드 및 원문 무손실 보존 + (유사) 여부 자동 분류
Version: v0.2
"""

import argparse
import hashlib
import importlib.util
import re
import sys
from pathlib import Path
from typing import Dict, List, Optional, Tuple

# 상위 루트의 compliance_manager 로드
HERE = Path(__file__).resolve().parent
PROJECT_ROOT = HERE.parent if HERE.name == "scripts" else HERE
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))


def _load_compliance_manager():
    candidates = [
        PROJECT_ROOT / "compliance_manager_v0.1.py",
        PROJECT_ROOT / "compliance_manager.py",
        HERE / "compliance_manager_v0.1.py",
    ]
    for path in candidates:
        if path.exists():
            spec = importlib.util.spec_from_file_location("compliance_manager", str(path))
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            return mod
    raise FileNotFoundError(
        "compliance_manager_v0.1.py 파일을 찾을 수 없습니다. OxH Studio 루트 폴더에 배치해 주세요."
    )


cm = _load_compliance_manager()
ComplianceManager = cm.ComplianceManager
COMPLIANCE_DOMAINS = cm.COMPLIANCE_DOMAINS
strip_doc_extension = cm.strip_doc_extension
build_source_line = cm.build_source_line


# =====================================================================
# 1. PDF 리더 백엔드 & 파일 바이너리 해시 검증기
# =====================================================================
def compute_file_sha256(file_path: Path) -> str:
    """파일명이 '(1)' 등으로 비슷해도 내용이 다르면 절대 누락되지 않도록 실제 바이트 SHA-256 해시를 계산합니다."""
    hasher = hashlib.sha256()
    with open(file_path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            hasher.update(chunk)
    return hasher.hexdigest()


def extract_pdf_pages(pdf_path: Path) -> List[str]:
    """PDF 파일에서 1페이지부터 끝까지 텍스트 리스트를 추출합니다."""
    try:
        import fitz  # PyMuPDF
        pages = []
        with fitz.open(str(pdf_path)) as doc:
            for page in doc:
                pages.append(page.get_text("text") or "")
        return pages
    except ImportError:
        pass

    try:
        import pypdf
        reader = pypdf.PdfReader(str(pdf_path))
        return [(p.extract_text() or "") for p in reader.pages]
    except ImportError:
        raise RuntimeError(
            "PDF 텍스트 추출 라이브러리가 없습니다. 'pip install pymupdf' 또는 'pip install pypdf'를 설치해 주세요."
        )


def resolve_document_title(pages: List[str], pdf_filename: str) -> str:
    """
    파일명이 '전자금융감독규정 (1).pdf'처럼 되어 있어도
    실제로는 개정본·별표·시행세칙 등 다른 문서일 수 있으므로 파일명(확장자 제외)을 기본 보존하되,
    뒤에 '(1)'이 붙어 있는 경우 표지/첫 페이지 첫 줄의 공식 제목 단서를 병기해 구분성을 높입니다.
    """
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
# 2. 표지·첫 페이지 발행연월 & 페이지 번호 정밀 탐지기
# =====================================================================
DATE_PATTERNS = [
    re.compile(r"(20[12]\d)\s*[.\-/]\s*(0?[1-9]|1[0-2])(?:\s*[.\-/]|\b)"),
    re.compile(r"(20[12]\d)\s*년\s*(0?[1-9]|1[0-2])\s*월"),
]

FILENAME_DATE_PATTERN = re.compile(r"(20[12]\d)[.\-_ ]?(0[1-9]|1[0-2])")


def detect_pub_year_month(pages: List[str], doc_name: str) -> str:
    """
    1순위: 파일명에 명시된 발행연월 (예: 2026.05 국가사이버보안기본지침)
    2순위: 표지 ~ 앞 5페이지(개정이력·시행일 포함) 내 최신 연월
    3순위: 판권 페이지(마지막 2페이지) 내 연월
    4순위: 표지 연도 단독 표기 (예: 2025)
    """
    fn_match = FILENAME_DATE_PATTERN.search(doc_name)
    if fn_match:
        return f"{fn_match.group(1)}.{int(fn_match.group(2)):02d}"

    inspect_chunks = pages[:5] + (pages[-2:] if len(pages) > 5 else [])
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

    cover_text = "\n".join(pages[:2])
    yr_only = re.findall(r"\b(20[12]\d)\s*년?\b", cover_text)
    valid_yrs = [int(y) for y in yr_only if 2010 <= int(y) <= 2030]
    if valid_yrs:
        return f"{max(valid_yrs)}"

    return "초판기준"


FOOTER_PAGE_PATTERNS = [
    re.compile(r"^[-–—\s]*(\d{1,4})[-–—\s]*$"),
    re.compile(r"^\d{1,4}\s*/\s*\d{1,4}$"),
    re.compile(r"^[pP]\.?\s*(\d{1,4})$"),
]


def detect_page_number(page_text: str, pdf_page_idx_1based: int) -> str:
    """
    머리말/꼬리말에 인쇄된 문서 페이지 번호를 우선 확인하고,
    인쇄 번호가 없는 표지/간지/법령 원문은 PDF 물리 페이지를 직접 세어 반환합니다.
    """
    lines = [ln.strip() for ln in page_text.splitlines() if ln.strip()]
    if lines:
        edge_lines = lines[:2] + lines[-2:]
        for ln in edge_lines:
            for pat in FOOTER_PAGE_PATTERNS:
                m = pat.match(ln)
                if m:
                    num_str = m.group(1) if m.groups() else ln.split("/")[0].strip()
                    if num_str.isdigit():
                        printed_num = int(num_str)
                        if 1 <= printed_num <= 1500 and not (2010 <= printed_num <= 2035 and pdf_page_idx_1based < 100):
                            return str(printed_num)
    return str(pdf_page_idx_1based)


# =====================================================================
# 3. 도메인 · 한싹 제품군 · (유사) 태그 자동 분류 규칙
# =====================================================================
def classify_domain_by_docname(doc_name: str) -> str:
    name = doc_name.upper()
    if any(k in name for k in ["N2SF", "국가 망 보안체계", "국가망보안체계", "망분리 예외", "모델"]):
        return COMPLIANCE_DOMAINS[0]  # ① 공공 망분리·N2SF
    if any(k in name for k in ["보안요구사항", "보안적합성", "일몰", "암호", "양자", "CBOM", "KCMVP"]):
        return COMPLIANCE_DOMAINS[1]  # ② 보안적합성·KCMVP·암호
    if any(k in name for k in ["전자금융", "금융권", "금융보안"]):
        return COMPLIANCE_DOMAINS[2]  # ③ 금융권 망분리·전자금융
    if any(k in name for k in ["클라우드", "제로트러스트", "ZERO TRUST", "공급망", "사이버보안기본지침", "기반시설", "백서"]):
        return COMPLIANCE_DOMAINS[3]  # ④ 클라우드·제로트러스트·공급망
    if any(k in name for k in ["개인정보", "ISMS", "정보통신망", "패스워드", "비밀번호", "CPO", "병원", "내부회계"]):
        return COMPLIANCE_DOMAINS[4]  # ⑤ 개인정보·ISMS-P·패스워드
    return COMPLIANCE_DOMAINS[5]      # ⑥ 국방·공공사업 참고


def tag_products_and_match_type(doc_name: str, clause_text: str) -> Tuple[List[str], str]:
    """조항 본문 키워드를 기반으로 한싹 관련 제품군과 직접근거/(유사) 여부를 판별합니다."""
    combined = f"{doc_name} {clause_text}"
    tags = []

    if any(k in combined for k in ["망간", "자료전송", "망연계", "망분리", "스트리밍", "간접연동", "중계서버"]):
        tags.append("망연계(SecureGate)")
    if any(k in combined for k in ["CDS", "Cross Domain", "등급간", "도메인 간", "보안등급 간", "모델 11", "모델11"]):
        tags.append("CDS")
    if any(k in combined for k in ["패스워드", "비밀번호", "접근권한", "계정", "인증정보", "특권계정", "최고관리자"]):
        tags.append("패스워드(PassGuard)")
    if any(k in combined for k in ["암호모듈", "KCMVP", "검증필", "보안적합성", "보안기능확인서", "로그", "감사기록"]):
        tags.append("공통·인프라")

    direct_signals = [
        "망간", "자료전송", "망연계", "CDS", "Cross Domain",
        "구간보안", "패스워드", "비밀번호", "암호모듈", "보안기능확인서", "보안적합성"
    ]
    is_direct = any(sig in combined for sig in direct_signals)

    if not tags:
        tags.append("공통·인프라")

    match_type = "직접근거" if is_direct else "(유사)"
    return tags, match_type


# =====================================================================
# 4. 조항 코드 & 원문 무손실 청킹 파서
# =====================================================================
SECTION_HEADER_RE = re.compile(
    r"^(제\s*\d+\s*[장절편]|부록\s*\d*|별표\s*\d*|[ⅠⅡⅢⅣⅤⅥⅦⅧⅨⅩ]+\.\s*.+|\d+\.\s+[가-힣A-Za-z].{2,40})$"
)

CLAUSE_START_RE = re.compile(
    r"^(?:"
    r"(제\s*\d+\s*조(?:의\s*\d+)?)\s*(?:\(([^)]+)\))?"                 # 법령/훈령/규정: 제15조(해킹 등 방지대책)
    r"|(\[별표\s*\d+(?:의\s*\d+)?\])\s*(.*)"                           # 별표 서식/기준: [별표 2] ...
    r"|(\[[A-Z]{2,6}[-._]\d{1,3}(?:[-._]\d{1,3})?\])\s*(.+)"             # [AC-01] 통제항목명
    r"|([A-Z]{2,6}[-._]\d{1,3}(?:[-._]\d{1,3})?)\s+([가-힣A-Za-z].+)"      # N2SF/보안요구사항 코드: IA-02 식별 및 인증
    r"|(\d+\.\d+\.\d+)\s+([가-힣A-Za-z].{2,50})"                         # ISMS-P / 가이드 세부항목: 2.5.1 패스워드 관리
    r")"
)


def parse_clauses_from_pages(
    pages: List[str],
    doc_title: str,
    file_hash_short: str,
    pub_ym: str,
    location_label: str = "보안 컴플라이언스 정리",
    keyword_filter: Optional[List[str]] = None,
) -> List[Dict]:
    """페이지별 텍스트를 순회하며 조항 코드·제목·축약 없는 원문·정확한 페이지 번호를 추출합니다."""
    clean_doc = strip_doc_extension(doc_title)
    domain = classify_domain_by_docname(clean_doc)
    extracted: List[Dict] = []

    current_section = ""
    active_clause: Optional[Dict] = None

    def _flush_clause(clause_obj: Optional[Dict]):
        if not clause_obj:
            return
        verbatim = "\n".join(clause_obj["lines"]).strip()
        if len(verbatim) < 35 or "····" in verbatim or "...." in verbatim:
            return

        if keyword_filter:
            hay = f"{clause_obj['code']} {clause_obj['title']} {verbatim}".lower()
            if not any(k.lower() in hay for k in keyword_filter):
                return

        prod_tags, match_type = tag_products_and_match_type(clean_doc, verbatim)
        # 파일 해시 앞자리를 포함시켜 파일명이 유사한 별개 문서 간 ID 덮어쓰기 원천 방지
        raw_id_seed = f"{file_hash_short}|{clean_doc}|{clause_obj['code']}|{clause_obj['page']}"
        raw_hash = hashlib.md5(raw_id_seed.encode("utf-8")).hexdigest()[:8].upper()
        comp_id = f"AUTO-{raw_hash}"

        source_line = build_source_line(
            location=location_label,
            doc_name=clean_doc,
            pub_ym=pub_ym,
            page=clause_obj["page"],
            section=clause_obj["section"] or clause_obj["code"],
        )

        extracted.append({
            "comp_id": comp_id,
            "control_code": clause_obj["code"],
            "title": clause_obj["title"] or clause_obj["code"],
            "domain": domain,
            "product_tags": prod_tags,
            "match_type": match_type,
            "verbatim_text": verbatim,
            "analysis_point": "",
            "location": location_label,
            "doc_name": clean_doc,
            "pub_ym": pub_ym,
            "page": clause_obj["page"],
            "section": clause_obj["section"],
            "source_line": source_line,
        })

    for idx0, page_text in enumerate(pages):
        pdf_page_num = idx0 + 1
        page_label = detect_page_number(page_text, pdf_page_num)

        for raw_line in page_text.splitlines():
            line = raw_line.strip()
            if not line:
                continue

            sec_m = SECTION_HEADER_RE.match(line)
            if sec_m and len(line) <= 50 and ".." not in line:
                current_section = line

            cl_m = CLAUSE_START_RE.match(line)
            if cl_m:
                _flush_clause(active_clause)
                groups = cl_m.groups()
                if groups[0]:
                    code, title = groups[0].replace(" ", ""), (groups[1] or "").strip()
                elif groups[2]:
                    code, title = groups[2].strip(), (groups[3] or "").strip()
                elif groups[4]:
                    code, title = groups[4].strip("[]"), (groups[5] or "").strip()
                elif groups[6]:
                    code, title = groups[6].strip(), (groups[7] or "").strip()
                else:
                    code, title = groups[8].strip(), (groups[9] or "").strip()

                active_clause = {
                    "code": code,
                    "title": title[:80],
                    "page": page_label,
                    "section": current_section,
                    "lines": [line],
                }
            elif active_clause is not None:
                if sum(len(x) for x in active_clause["lines"]) < 3000:
                    active_clause["lines"].append(line)
                else:
                    _flush_clause(active_clause)
                    active_clause = None

    _flush_clause(active_clause)
    return extracted


# =====================================================================
# 5. CLI 메인 실행부 (100% 무API 순수 로컬 처리)
# =====================================================================
def main():
    parser = argparse.ArgumentParser(
        description="OxH Studio 로컬 보안 컴플라이언스 PDF 전수 추출 및 색인기 (v0.2 - 무API 순수 규칙 기반)"
    )
    parser.add_argument(
        "--pdf-dir",
        type=str,
        default=None,
        help="컴플라이언스 원본 PDF 폴더 경로 (미지정 시 OxH_Studio_Data/04_컴플라이언스_원본 자동 탐색)",
    )
    parser.add_argument(
        "--db-file",
        type=str,
        default="compliance_master_v0.1.json",
        help="저장할 마스터 JSON 파일명 (기본값: compliance_master_v0.1.json)",
    )
    parser.add_argument(
        "--location-label",
        type=str,
        default="보안 컴플라이언스 정리",
        help="한 줄 출처의 [위치] 항목 표기명 (기본값: 보안 컴플라이언스 정리)",
    )
    parser.add_argument(
        "--keywords",
        type=str,
        default="",
        help="특정 키워드가 포함된 조항만 선별 적재할 때 쉼표로 구분 (예: 망간,자료전송,암호모듈,패스워드,CDS)",
    )
    parser.add_argument(
        "--keep-identical-bytes",
        action="store_true",
        help="바이트 해시(SHA-256)가 100%% 일치하는 완전 복제 파일도 강제로 중복 색인할 때만 사용",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="DB에 실제 저장하지 않고 문서별 발행연월·해시·추출 건수만 점검 출력",
    )
    parser.add_argument(
        "--export-md",
        type=str,
        default="",
        help="색인 완료 후 노션 임포트용 마크다운(.md) 파일도 함께 생성할 경로",
    )
    args = parser.parse_args()

    mgr = ComplianceManager(db_filename=args.db_file)
    pdf_dir = Path(args.pdf_dir) if args.pdf_dir else mgr.data_dir

    if not pdf_dir.exists():
        print(f"[안내] 원본 폴더가 아직 없어 생성합니다: {pdf_dir}")
        pdf_dir.mkdir(parents=True, exist_ok=True)

    pdf_files = sorted(pdf_dir.rglob("*.pdf"))
    if not pdf_files:
        print(f"[알림] '{pdf_dir}' 경로에 PDF 파일이 없습니다. PDF 파일을 넣고 다시 실행해 주세요.")
        return

    # 중요: '(1)' 등 파일명 패턴으로는 절대 건너뛰지 않음!
    # 오직 SHA-256 바이트 해시가 100% 일치하는 완전 동일 파일만 안내 후 중복 방지
    target_pdfs: List[Tuple[Path, str]] = []
    seen_hashes: Dict[str, str] = {}

    for p in pdf_files:
        file_sha = compute_file_sha256(p)
        if not args.keep_identical_bytes and file_sha in seen_hashes:
            print(f"[완전 동일 바이트 제외] '{p.name}' == '{seen_hashes[file_sha]}' (SHA-256 100% 일치)")
            continue
        seen_hashes[file_sha] = p.name
        target_pdfs.append((p, file_sha[:8]))

    kw_list = [k.strip() for k in args.keywords.split(",") if k.strip()] if args.keywords else None
    all_extracted: List[Dict] = []

    print(f"=== OxH Studio 보안 컴플라이언스 로컬 색인 시작 (v0.2 | 대상 PDF: {len(target_pdfs)}개) ===")
    for idx, (pdf_path, short_hash) in enumerate(target_pdfs, start=1):
        try:
            pages = extract_pdf_pages(pdf_path)
            doc_title = resolve_document_title(pages, pdf_path.name)
            pub_ym = detect_pub_year_month(pages, pdf_path.name)
            clauses = parse_clauses_from_pages(
                pages=pages,
                doc_title=doc_title,
                file_hash_short=short_hash,
                pub_ym=pub_ym,
                location_label=args.location_label,
                keyword_filter=kw_list,
            )
            print(f"[{idx:02d}/{len(target_pdfs):02d}] {doc_title} ({pub_ym}) [해시:{short_hash}] -> {len(clauses)}개 조항 추출")
            all_extracted.extend(clauses)
        except Exception as e:
            print(f"[오류] {pdf_path.name} 처리 실패: {e}")

    if args.dry_run:
        print(f"\n[Dry-Run 완료] 총 {len(all_extracted)}건 추출됨 (DB 미반영)")
        for sample in all_extracted[:3]:
            print(" -", sample["control_code"], "|", sample["source_line"])
        return

    total_after = mgr.bulk_upsert(all_extracted)
    print(f"\n[저장 완료] 신규/갱신 {len(all_extracted)}건 반영 -> 마스터 DB 총 {total_after}건 ({mgr.db_path})")

    if args.export_md:
        md_text = mgr.export_notion_markdown(mgr.load_items(), version="v0.2")
        md_out_path = Path(args.export_md)
        md_out_path.write_text(md_text, encoding="utf-8")
        print(f"[마크다운 내보내기 완료] {md_out_path}")


if __name__ == "__main__":
    main()
