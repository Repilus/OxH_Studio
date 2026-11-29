import re
import shutil
from datetime import datetime
from pathlib import Path
from copy import copy
import openpyxl

import os
import sys
CODE_DIR = Path(os.path.abspath(__file__)).parent.parent
if str(CODE_DIR) not in sys.path:
    sys.path.insert(0, str(CODE_DIR))
from workspace_resolver import get_target_dirs, safe_rel_display
DIRS = get_target_dirs()
BASE_DIR = DIRS["workspace_root"]
MASTER_DIR = DIRS["master_db"]
BACKUP_DIR = DIRS["backup"]
INBOX_DIR = DIRS["design_src"] / "규격서_원본투입함"

# 행정/사업관리성 노이즈 문구 자동 배제 키워드
NOISE_PATTERNS = re.compile(
    r"(목차|표지|제안개요|일반현황|수행조직|투입인력|일정계획|교육훈련|기술지원|하자보수|무상유지|"
    r"보안서약|비밀유지|산출물|검수|계약조건|입찰참가|제출서류|품질보증|비상연락망|추진배경)",
    re.IGNORECASE,
)

# 키워드 기반 대분류 및 코드 접두어 자동 매핑 규칙
CATEGORY_RULES = [
    ("PG-FUNC", "PassGuard AM", "08.시스템접근제어", ["접근제어", "권한제어", "명령어통제", "세션로깅", "텔넷", "SSH", "게이트웨이"]),
    ("SG-COM", "SecureGate V4.0", "01.공통/인증", ["보안기능확인서", "GS인증", "암호모듈", "KCMVP", "ARIA", "인피니밴드", "이중화", "HA", "성능", "무결성"]),
    ("SG-STR", "SecureGate V4.0", "02.스트림연계", ["스트림", "스트리밍", "실시간연계", "프로토콜", "TCP", "포트", "세션", "NAT", "DB연계"]),
    ("SG-FILE", "SecureGate V4.0", "03.자료연계(파일전송)", ["파일전송", "자료전송", "반출", "반입", "클립보드", "백신", "악성코드", "확장자", "대용량", "에이전트"]),
    ("SG-APPR", "SecureGate V4.0", "04.결재/외부연동", ["결재", "승인", "인사연동", "조직도", "SSO", "DRM", "DLP", "그룹웨어"]),
    ("SG-S2S", "SecureGate V4.0", "05.서버간전송(S2S)", ["서버간", "S2S", "배치전송", "스케줄전송", "디렉토리감시"]),
    ("SG-MAIL", "SecureGate V4.0", "06.메일연계", ["메일연계", "SMTP", "POP3", "웹메일", "외부메일"]),
    ("SG-ADM", "SecureGate V4.0", "07.운영/관리/감사", ["관리자", "모니터링", "감사로그", "통계", "리포트", "백업", "정책관리", "계정관리", "대시보드"]),
    ("SG-EXT", "SecureGate V4.0", "08.클라우드/확장솔루션", ["클라우드", "가상화", "VDI", "컨테이너", "SaaS", "멀티클라우드", "단방향", "CDS"]),
]


def classify_item(title: str, detail: str) -> tuple[str, str, str]:
    blob = f"{title} {detail}"
    best_rule = ("SG-ETC", "SecureGate V4.0", "09.기타/실전보정대상")
    best_hits = 0
    for prefix, prod, cat_l, kws in CATEGORY_RULES:
        hits = sum(1 for k in kws if k.lower() in blob.lower())
        if hits > best_hits:
            best_hits = hits
            best_rule = (prefix, prod, cat_l)
    return best_rule


def tokenize_ko(text: str) -> set[str]:
    words = re.findall(r"[가-힣A-Za-z0-9]{2,}", text.lower())
    stopwords = {"기능", "지원", "제공", "시스템", "솔루션", "구축", "수행", "통한", "대한", "위해", "및", "또는", "있어야", "한다"}
    return {w for w in words if w not in stopwords}


def format_auto_bodies(title: str, raw_detail: str) -> tuple[str, str, str]:
    """날것의 규격 문장을 거버닝 메시지 / 상세본문 / 3·6분할 축약본으로 자동 성형"""
    clean_title = re.sub(r"^[\d.\-①-⑳()\s]+", "", title).strip()[:55]
    sentences = [
        s.strip() for s in re.split(r"[\n•\-·/]+|(?<=다)\.\s+", raw_detail)
        if len(s.strip()) >= 6
    ]
    core_def = sentences[0] if sentences else f"{clean_title} 요구규격 완벽 충족"
    bullets = sentences[1:4] if len(sentences) > 1 else [f"발주처 보안 정책에 맞춘 {clean_title} 세부 설정 및 운영 지원"]

    key_msg = f"{clean_title} 지원을 통한 보안성 및 운영 효율성 확보"
    detail_lines = [f"[핵심정의] {core_def}"] + [f"• {b}" for b in bullets]
    short_lines = [f"[핵심정의] {core_def}", f"• {bullets[0]}"]
    return key_msg[:70], "\n".join(detail_lines), "\n".join(short_lines)


def extract_raw_candidates(fpath: Path) -> list[tuple[str, str]]:
    ext = fpath.suffix.lower()
    results = []
    if ext == ".xlsx":
        wb = openpyxl.load_workbook(fpath, read_only=True, data_only=True)
        for s in wb.sheetnames:
            for r_i, row in enumerate(wb[s].iter_rows(values_only=True), 1):
                vals = [str(v).strip() for v in row if v is not None and str(v).strip()]
                if r_i > 1 and len(vals) >= 2:
                    results.append((vals[1], " ".join(vals[2:]) if len(vals) > 2 else vals[0]))
        wb.close()
    elif ext == ".pptx":
        from pptx import Presentation
        prs = Presentation(fpath)
        for sl in prs.slides:
            txts = []
            for sh in sl.shapes:
                if sh.has_text_frame and sh.text_frame.text.strip():
                    txts.append(sh.text_frame.text.strip())
                elif sh.has_table:
                    for row in sh.table.rows:
                        c_txt = " ".join(c.text.strip() for c in row.cells if c.text.strip())
                        if c_txt:
                            txts.append(c_txt)
            if len(txts) >= 2:
                results.append((txts[0].splitlines()[0], "\n".join(txts[1:])))
    elif ext == ".docx":
        import docx
        doc = docx.Document(fpath)
        for tbl in doc.tables:
            for r_i, row in enumerate(tbl.rows):
                cells = []
                for c in row.cells:
                    t = re.sub(r"\s+", " ", c.text).strip()
                    if t and (not cells or cells[-1] != t):
                        cells.append(t)
                if r_i > 0 and len(cells) >= 2:
                    results.append((cells[1], " ".join(cells[2:])))
    elif ext == ".pdf":
        import pdfplumber
        with pdfplumber.open(fpath) as pdf:
            for p in pdf.pages:
                for tbl in (p.extract_tables() or []):
                    for row in tbl:
                        cells = [re.sub(r"\s+", " ", str(c or "")).strip() for c in row if c and str(c).strip()]
                        if len(cells) >= 2:
                            results.append((cells[1], " ".join(cells[2:])))
    elif ext == ".txt":
        for line in fpath.read_text(encoding="utf-8", errors="replace").splitlines():
            if ":" in line or "\t" in line:
                parts = re.split(r"[\t:]+", line, maxsplit=1)
                if len(parts) == 2:
                    results.append((parts[0].strip(), parts[1].strip()))
    return results


def run_auto_seed():
    INBOX_DIR.mkdir(parents=True, exist_ok=True)
    BACKUP_DIR.mkdir(parents=True, exist_ok=True)

    master_files = sorted([f for f in MASTER_DIR.glob("*마스터_DB*.xlsx") if not f.name.startswith("~$")])
    if not master_files:
        print("[오류] 00_마스터DB_및_템플릿 폴더에 마스터 엑셀이 없습니다.")
        return
    master_path = master_files[0]

    docs = [f for f in INBOX_DIR.iterdir() if f.is_file() and not f.name.startswith("~$")]
    if not docs:
        print(f"[대기] '{safe_rel_display(INBOX_DIR, BASE_DIR)}' 폴더에 규격서/RFP/제안서 파일을 넣어주세요.")
        return

    # 1) 안전을 위해 자동 편입 전 마스터 DB 백업 생성
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    backup_path = BACKUP_DIR / f"{master_path.stem}_자동편입전백업_{ts}.xlsx"
    shutil.copy2(master_path, backup_path)
    print(f"[백업 완료] 99_구버전_백업/{backup_path.name}")

    wb = openpyxl.load_workbook(master_path, data_only=False)
    ws = wb["기능_DB"]

    # 기존 기능 인덱스 및 시퀀스 파악
    existing_items = []
    seq_map = {}
    last_row = 4
    for r in range(5, ws.max_row + 1):
        fid = str(ws.cell(r, 1).value or "").strip()
        if not fid:
            continue
        last_row = r
        m = re.match(r"^([A-Z]+-[A-Z]+)-(\d+)$", fid.upper())
        if m:
            seq_map[m.group(1)] = max(seq_map.get(m.group(1), 0), int(m.group(2)))
        cat_m = str(ws.cell(r, 4).value or "")
        kws = str(ws.cell(r, 5).value or "")
        existing_items.append({"row": r, "id": fid, "tokens": tokenize_ko(f"{cat_m} {kws}")})

    tpl_styles = [
        (copy(ws.cell(5, c).font), copy(ws.cell(5, c).fill), copy(ws.cell(5, c).border), copy(ws.cell(5, c).alignment))
        for c in range(1, 17)
    ]

    added_cnt = 0
    merged_cnt = 0
    noise_cnt = 0

    for doc in docs:
        print(f"[분석 중] {doc.name} ...")
        try:
            pairs = extract_raw_candidates(doc)
        except Exception as e:
            print(f"  ! 파일 읽기 건너뜀 ({e})")
            continue

        for raw_title, raw_detail in pairs:
            if len(raw_title.strip()) < 3 or len(raw_detail.strip()) < 10:
                continue
            if NOISE_PATTERNS.search(raw_title):
                noise_cnt += 1
                continue

            cand_tokens = tokenize_ko(f"{raw_title} {raw_detail[:120]}")
            if len(cand_tokens) < 2:
                continue

            # 유사도 검사 (기존 기능과 핵심 단어 60% 이상 또는 4단어 이상 겹치면 중복 병합)
            is_dup = False
            for ex in existing_items:
                overlap = len(cand_tokens & ex["tokens"])
                ratio = overlap / max(len(cand_tokens), 1)
                if overlap >= 4 or (overlap >= 2 and ratio >= 0.65):
                    is_dup = True
                    merged_cnt += 1
                    break
            if is_dup:
                continue

            prefix, prod, cat_l = classify_item(raw_title, raw_detail)
            seq_map[prefix] = seq_map.get(prefix, 0) + 1
            new_fid = f"{prefix}-{seq_map[prefix]:03d}"

            clean_title = re.sub(r"^[\d.\-①-⑳()\s]+", "", raw_title).strip()[:55]
            key_msg, detail_body, short_body = format_auto_bodies(clean_title, raw_detail)
            kw_str = ", ".join(sorted(list(cand_tokens))[:6])
            asset_code = f"UI_{new_fid.replace('-', '_')}"

            last_row += 1
            row_vals = [
                new_fid, prod, cat_l, clean_title, kw_str, key_msg, detail_body,
                "UI", asset_code, None, f"{clean_title} 관련 화면 또는 개념도 배치", None,
                clean_title[:25], short_body, "실전보정대기", "BENTO-3-SPLIT, BENTO-6-GRID"
            ]
            for c_i, val in enumerate(row_vals, 1):
                cell = ws.cell(last_row, c_i, val)
                fnt, fl, brd, alg = tpl_styles[c_i - 1]
                cell.font, cell.fill, cell.border, cell.alignment = fnt, fl, brd, alg

            existing_items.append({"row": last_row, "id": new_fid, "tokens": cand_tokens})
            added_cnt += 1

    wb.save(master_path)
    wb.close()
    print("-" * 56)
    print(f"[자동 구축 완료] 신규 편입: {added_cnt}건 | 중복 자동병합: {merged_cnt}건 | 비기능 노이즈 제거: {noise_cnt}건")
    print("이제 웹 대시보드 [1. 기능 ID DB 관리] 탭에서 '실전보정대기' 항목들을 쓰시면서 필요할 때만 다듬으시면 됩니다.")


if __name__ == "__main__":
    run_auto_seed()