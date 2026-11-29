# -*- coding: utf-8 -*-
"""
AI 투입용 추출본 생성 (v4.2 · OxH Studio / Engineered by odt.)
마스터 DB에서 AI 매핑에 필요한 핵심 열만 골라 경량 추출본 파일로 만듭니다.
제외: 인력 실명·나이·학력·경력 상세, 실적 계약 금액·사업 상세, 본문 전문, 자산 대장

[v4.2 변경사항]
  - 실적_목록 경량화(compress_ref_rows): 1,300건 이상 전체 실적 중 그룹형 요약 코드 전수 보존 + 중복 제거 샘플링(약 60건)으로 AI 타임아웃 방지
  - 작성_규칙(RULES) 최신화: 구버전 텍스트 3개 표 출력 안내를 제거하고 단일 엑셀(RFP_분석결과_통합본.xlsx) 3개 시트 규격으로 통일
"""
import os
import re
import sys
import datetime
from collections import defaultdict
import openpyxl
from openpyxl.styles import Font, PatternFill, Alignment

CODE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if CODE_DIR not in sys.path:
    sys.path.insert(0, CODE_DIR)
from workspace_resolver import get_target_dirs, find_master_db_file
DIRS = get_target_dirs()
WORKSPACE_DIR = str(DIRS["workspace_root"])
BASE_DIR = WORKSPACE_DIR
DB_PATH = str(find_master_db_file(DIRS["master_db"], "제안서_자동화_마스터_DB_v4.xlsx"))
OUT_DIR = str(DIRS["output"])

import json

def _load_extract_rules() -> list:
    rules_path = DIRS["prompts"] / "ai_extract_rules.json"
    if rules_path.is_file():
        try:
            raw = json.loads(rules_path.read_text(encoding="utf-8"))
            return [tuple(r) for r in raw]
        except Exception:
            pass
    return [
        ("구분 / Layout_Code", "필수 코드 수 / 대상 시트", "용도 및 AI 출력 절대 규칙"),
        ("[안내]", "prompts/ai_extract_rules.json", "규칙 파일을 확인하십시오."),
    ]

RULES = _load_extract_rules()


def headers(ws):
    return {str(ws.cell(3, c).value).strip(): c for c in range(1, ws.max_column + 1) if ws.cell(3, c).value}


def compress_ref_rows(rows, per_prefix_limit=8):
    """AI 투입용 실적_목록 경량화: 그룹형 요약 코드 전수 보존 + 기관/제품 중복 제거 후 섹터별 대표 샘플링"""
    header, data = rows[0], rows[1:]
    priority, rest = [], []
    seen_pairs = set()

    for idx, row in enumerate(data):
        ref_id = str(row[0] or "").strip()
        client = str(row[2] or "").strip()
        prod = str(row[3] or "").strip()

        # 1) 상단 요약 그룹(처음 15행), 현대차그룹(HMG)/글로벌(GLB), 복수 고객사 묶음('/', '·' 포함) 전수 보존
        if idx < 15 or ref_id.startswith(("REF-HMG-", "REF-GLB-")) or re.search(r"[/·]", client):
            priority.append(row)
            continue

        # 2) 동일 (고객사명, 공급제품) 반복 납품 중복 제거
        pair = (client, prod)
        if pair in seen_pairs:
            continue
        seen_pairs.add(pair)
        rest.append(row)

    # 3) 타 보안 제품군(PassGuard 등) 제품별 상위 5건 + 주력 제품(SecureGate V4.0) 프리픽스별 상위 N건 추출
    other_prod_counts = defaultdict(int)
    prefix_counts = defaultdict(int)
    sampled = []

    for row in rest:
        ref_id = str(row[0] or "").strip()
        prod = str(row[3] or "").strip()

        if not prod.startswith("SecureGate V4.0"):
            if other_prod_counts[prod] < 5:
                other_prod_counts[prod] += 1
                sampled.append(row)
        else:
            m = re.match(r"^(REF-[A-Z]+)", ref_id)
            prefix = m.group(1) if m else "OTHER"
            if prefix_counts[prefix] < per_prefix_limit:
                prefix_counts[prefix] += 1
                sampled.append(row)

    return [header] + priority + sampled


def write(ws, rows, col_widths=None):
    for r, row in enumerate(rows, start=1):
        for c, v in enumerate(row, start=1):
            cell = ws.cell(r, c, v)
            cell.alignment = Alignment(wrap_text=True, vertical="top")
            cell.font = Font(name="맑은 고딕", size=9.5, bold=(r == 1), color="FFFFFF" if r == 1 else "000000")
            if r == 1:
                cell.fill = PatternFill("solid", fgColor="334155")
    for c in range(1, len(rows[0]) + 1):
        w = col_widths[c - 1] if col_widths and c - 1 < len(col_widths) else 28
        ws.column_dimensions[openpyxl.utils.get_column_letter(c)].width = w
    ws.freeze_panes = "A2"


def main():
    src = openpyxl.load_workbook(DB_PATH, data_only=True)
    out = openpyxl.Workbook()

    ws = src["기능_DB"]; h = headers(ws)
    keys = ["Func_ID", "Product", "Category_L", "Category_M", "RFP_Keywords", "Key_Message", "Asset_Type", "Reco_Layouts"]
    rows = [keys]
    for r in range(5, ws.max_row + 1):
        if ws.cell(r, h["Func_ID"]).value:
            rows.append([ws.cell(r, h[k]).value if k in h else "" for k in keys])
    o = out.active; o.title = "기능_목록"; write(o, rows); n_func = len(rows) - 1

    ws = src["인력_DB"]; h = headers(ws)
    rows = [["HR_ID", "Role_Type", "Grade"]]
    for r in range(5, ws.max_row + 1):
        if ws.cell(r, h["HR_ID"]).value:
            role = re.sub(r"\s*[\(（][^\)）]*[\)）]", "", str(ws.cell(r, h["Role_Type"]).value or "")).strip()   # 괄호 안 실명 제거
            rows.append([ws.cell(r, h["HR_ID"]).value, role, ws.cell(r, h["Grade"]).value])
    write(out.create_sheet("인력_목록"), rows); n_hr = len(rows) - 1

    ws = src["실적_DB"]; h = headers(ws)
    rows = [["Ref_ID", "Sector", "Client_Name", "Supplied_Product"]]
    for r in range(5, ws.max_row + 1):
        if ws.cell(r, h["Ref_ID"]).value:
            prod = re.sub(r"\s*[\(（][^\)）]*[\)）]", "", str(ws.cell(r, h["Supplied_Product"]).value or "")).strip()
            rows.append([ws.cell(r, h["Ref_ID"]).value, ws.cell(r, h["Sector"]).value, ws.cell(r, h["Client_Name"]).value, prod])
    n_ref_raw = len(rows) - 1
    rows = compress_ref_rows(rows, per_prefix_limit=8)  # AI 타임아웃 방지를 위한 대표 실적 압축
    write(out.create_sheet("실적_목록"), rows); n_ref = len(rows) - 1

    write(out.create_sheet("작성_규칙"), RULES, col_widths=[28, 28, 78])
    os.makedirs(OUT_DIR, exist_ok=True)
    path = os.path.join(OUT_DIR, f"AI투입용_추출본_{datetime.datetime.now():%Y%m%d_%H%M%S}.xlsx")
    out.save(path)
    print(f"[완료] 기능 {n_func}건 / 인력 {n_hr}건 / 실적 {n_ref}건 (원본 {n_ref_raw}건 중 핵심 압축)\n  -> {path}")
    print("※ 인력 실명·경력, 실적 금액·사업 상세, 본문 전문은 포함하지 않았습니다. 고객사명(실적_목록)은 포함되어 있으니 대외 공개가 곤란한 실적은 행을 지우고 사용하십시오.")
    return 0


if __name__ == "__main__":
    sys.exit(main())