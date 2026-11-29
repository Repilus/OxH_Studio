import re
import sys
from pathlib import Path
import openpyxl
from openpyxl.styles import Font, PatternFill, Alignment

import os
CODE_DIR = Path(os.path.abspath(__file__)).parent.parent
if str(CODE_DIR) not in sys.path:
    sys.path.insert(0, str(CODE_DIR))
from workspace_resolver import get_target_dirs
DIRS = get_target_dirs()
BASE_DIR = DIRS["workspace_root"]
MASTER_DIR = DIRS["master_db"]
INBOX_DIR = DIRS["design_src"] / "규격서_원본투입함"
STAGING_EXCEL = DIRS["output"] / "기능DB_검수대기장.xlsx"
CHUNKS_DIR = DIRS["output"] / "AI정제용_분할텍스트"


def load_existing_func_index(master_excel: Path) -> list[dict]:
    """기존 기능_DB의 코드·기능명·키워드를 로드하여 중복/유사 여부 대조에 활용"""
    wb = openpyxl.load_workbook(master_excel, data_only=True)
    ws = wb["기능_DB"]
    existing = []
    for r in range(5, ws.max_row + 1):
        fid = str(ws.cell(r, 1).value or "").strip()
        if not fid:
            continue
        cat_m = str(ws.cell(r, 4).value or "").strip()
        kw = str(ws.cell(r, 5).value or "").strip()
        tokens = {t.strip().lower() for t in re.split(r"[,/\s()]+", f"{cat_m} {kw}") if len(t.strip()) >= 2}
        existing.append({"Func_ID": fid, "Category_M": cat_m, "tokens": tokens})
    wb.close()
    return existing


def match_existing_func(title: str, detail: str, existing_index: list[dict]) -> tuple[str, str]:
    """추출된 규격 항목이 기존 기능_DB에 있는지 토큰 유사도로 1차 판별"""
    text_tokens = {t.strip().lower() for t in re.split(r"[,/\s()•\-]+", f"{title} {detail}") if len(t.strip()) >= 2}
    best_id, best_name, best_score = "", "", 0
    for item in existing_index:
        overlap = len(text_tokens & item["tokens"])
        if overlap > best_score:
            best_score = overlap
            best_id = item["Func_ID"]
            best_name = item["Category_M"]
    if best_score >= 3:
        return "유사보유(확인필요)", f"{best_id} ({best_name})"
    return "신규후보", ""


def extract_from_xlsx(fpath: Path) -> list[dict]:
    wb = openpyxl.load_workbook(fpath, read_only=True, data_only=True)
    items = []
    for sname in wb.sheetnames:
        ws = wb[sname]
        for r_idx, row in enumerate(ws.iter_rows(values_only=True), start=1):
            vals = [str(v).strip() for v in row if v is not None and str(v).strip()]
            if len(vals) >= 2 and r_idx > 1:
                items.append({
                    "source": f"{fpath.name} [{sname}]",
                    "raw_cat": vals[0][:40],
                    "title": vals[1][:80],
                    "detail": " / ".join(vals[2:])[:600] if len(vals) > 2 else vals[1],
                })
    wb.close()
    return items


def extract_from_docx(fpath: Path) -> list[dict]:
    import docx
    doc = docx.Document(fpath)
    items = []
    # 워드 내 규격 표 우선 추출
    for t_idx, table in enumerate(doc.tables, start=1):
        for r_idx, row in enumerate(table.rows):
            cells = []
            for c in row.cells:
                txt = re.sub(r"\s+", " ", c.text).strip()
                if not cells or cells[-1] != txt:  # 병합 셀 중복 텍스트 제거
                    if txt:
                        cells.append(txt)
            if len(cells) >= 2 and r_idx > 0:
                items.append({
                    "source": f"{fpath.name} [표{t_idx}]",
                    "raw_cat": cells[0][:40],
                    "title": cells[1][:80],
                    "detail": " / ".join(cells[2:])[:600] if len(cells) > 2 else cells[1],
                })
    return items


def extract_from_pdf(fpath: Path) -> list[dict]:
    import pdfplumber
    items = []
    with pdfplumber.open(fpath) as pdf:
        for p_idx, page in enumerate(pdf.pages, start=1):
            tables = page.extract_tables() or []
            for tbl in tables:
                for row in tbl:
                    cells = [re.sub(r"\s+", " ", str(c or "")).strip() for c in row if c and str(c).strip()]
                    if len(cells) >= 2 and cells[0] not in {"구분", "분류", "요구사항 고유번호", "항목"}:
                        items.append({
                            "source": f"{fpath.name} [p.{p_idx}]",
                            "raw_cat": cells[0][:40],
                            "title": cells[1][:80],
                            "detail": " / ".join(cells[2:])[:600] if len(cells) > 2 else cells[1],
                        })
    return items


def extract_from_pptx(fpath: Path) -> list[dict]:
    from pptx import Presentation
    prs = Presentation(fpath)
    items = []
    for s_idx, slide in enumerate(prs.slides, start=1):
        texts = []
        for sh in slide.shapes:
            if sh.has_text_frame:
                t = sh.text_frame.text.strip()
                if t:
                    texts.append(t)
            elif sh.has_table:
                for row in sh.table.rows:
                    r_txt = " | ".join(c.text.strip().replace("\n", " ") for c in row.cells if c.text.strip())
                    if r_txt:
                        texts.append(r_txt)
        if texts:
            title_line = texts[0].splitlines()[0][:80]
            body_joined = "\n".join(texts[1:])[:700]
            if len(body_joined) >= 15:
                items.append({
                    "source": f"{fpath.name} [Slide {s_idx}]",
                    "raw_cat": "제안서추출",
                    "title": title_line,
                    "detail": body_joined,
                })
    return items


def build_staging_workbook():
    INBOX_DIR.mkdir(parents=True, exist_ok=True)
    STAGING_EXCEL.parent.mkdir(parents=True, exist_ok=True)
    CHUNKS_DIR.mkdir(parents=True, exist_ok=True)

    master_candidates = sorted([f for f in MASTER_DIR.glob("*마스터_DB*.xlsx") if not f.name.startswith("~$")])
    if not master_candidates:
        print("[오류] 마스터 DB 엑셀 파일을 찾을 수 없습니다.")
        return
    existing_idx = load_existing_func_index(master_candidates[0])

    files = [f for f in INBOX_DIR.iterdir() if f.is_file() and not f.name.startswith("~$")]
    if not files:
        print(f"[안내] '{INBOX_DIR}' 폴더가 비어 있습니다.")
        print("분석할 규격서/RFP(.xlsx, .docx, .pdf) 또는 최근 제안서(.pptx)를 해당 폴더에 넣고 다시 실행해 주세요.")
        return

    extracted_all = []
    for f in files:
        ext = f.suffix.lower()
        print(f"  - 파싱 중: {f.name}")
        try:
            if ext == ".xlsx":
                extracted_all.extend(extract_from_xlsx(f))
            elif ext == ".docx":
                extracted_all.extend(extract_from_docx(f))
            elif ext == ".pdf":
                extracted_all.extend(extract_from_pdf(f))
            elif ext == ".pptx":
                extracted_all.extend(extract_from_pptx(f))
        except Exception as e:
            print(f"    [건너뜀] {f.name} 처리 중 예외 발생 ({e})")

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "기능DB_검수대기"

    headers = [
        "Review(승인입력)", "판정상태", "기존유사코드(참고)", "추천_Func_ID", "Product",
        "Category_L(대분류)", "Category_M(기능명)", "RFP_Keywords", "Key_Message(거버닝초안)",
        "Detail_Body(원문/초안)", "Asset_Type", "출처파일"
    ]
    ws.append(headers)

    header_fill = PatternFill("solid", fgColor="111111")
    header_font = Font(name="Pretendard", size=10, bold=True, color="FFD400")
    for c_idx in range(1, len(headers) + 1):
        cell = ws.cell(1, c_idx)
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = Alignment(horizontal="center", vertical="center")

    new_candidates_for_ai = []
    seq = 1
    for item in extracted_all:
        status_label, matched_info = match_existing_func(item["title"], item["detail"], existing_idx)
        sug_id = f"SG-NEW-{seq:03d}" if status_label == "신규후보" else ""
        if status_label == "신규후보":
            new_candidates_for_ai.append((sug_id, item["raw_cat"], item["title"], item["detail"]))
            seq += 1

        draft_body = f"[핵심정의] {item['title']}\n• {item['detail']}"
        ws.append([
            "대기",
            status_label,
            matched_info,
            sug_id,
            "SecureGate V4.0",
            item["raw_cat"],
            item["title"],
            item["title"],
            f"{item['title']} 완벽 지원",
            draft_body,
            "UI",
            item["source"],
        ])

    wb.save(STAGING_EXCEL)
    wb.close()

    # AI가 절대 뻗지 않도록 신규 후보만 25개씩 초경량 텍스트 파일로 분할 저장
    for idx in range(0, len(new_candidates_for_ai), 25):
        chunk = new_candidates_for_ai[idx:idx + 25]
        chunk_file = CHUNKS_DIR / f"AI정제용_신규기능묶음_{(idx // 25) + 1:02d}.txt"
        lines = [
            "아래 규격서 원문 항목들을 검토하여 중복은 통합하고, 우리 마스터 [기능_DB] 8열 탭 구분(TSV) 양식으로 다듬어 줘.",
            "출력 컬럼: Func_ID [탭] Product [탭] Category_L [탭] Category_M [탭] RFP_Keywords [탭] Key_Message [탭] Detail_Body(줄바꿈은 // 사용) [탭] Asset_Type\n",
        ]
        for cid, rcat, ctitle, cdet in chunk:
            clean_det = re.sub(r"\s+", " ", cdet)
            lines.append(f"[{cid}] ({rcat}) {ctitle} :: {clean_det}")
        chunk_file.write_text("\n".join(lines), encoding="utf-8")

    print(f"\n[추출 완료] 총 {len(extracted_all)}건 추출됨 (신규 후보 {len(new_candidates_for_ai)}건)")
    print(f"1) 검수 대기 엑셀: {STAGING_EXCEL}")
    print(f"2) AI 초경량 분할본(25건 단위): {CHUNKS_DIR}")


if __name__ == "__main__":
    build_staging_workbook()