"""
OxH Studio — 마스터 DB [실적_DB] 조건 필터링 & 제안서 양식 엑셀 추출기 (레거시 CLI)
※ pandas 필요: python -m pip install -r requirements-optional.txt
※ 웹 UI [5. 사업 실적] 탭은 이 스크립트가 아닌 web_ui/app.js 로직으로 엑셀을 생성합니다.
   두 구현은 Phase 1(SQLite 기반 지식 구조화)에서 단일 Python 서비스로 통합될 예정입니다.
사용 예시:
  python scripts/export_ref_excel.py --sector PUB --recent-years 3 --product 망연계 --min-amount 50000000
"""
import argparse
import re
import sys
from datetime import datetime
from pathlib import Path

CODE_DIR = Path(__file__).resolve().parent.parent
if str(CODE_DIR) not in sys.path:
    sys.path.insert(0, str(CODE_DIR))
from workspace_resolver import get_target_dirs, find_master_db_file
import pandas as pd
import openpyxl
from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
from openpyxl.utils import get_column_letter

SUFFIX_NOISE = {'구축', '유지보수', '납품', '개발', '구매', '고도화', '교체', '증설', '제안서 작성', '기술지원'}
BUNDLE_IDS = {
    'REF-HMG-005', 'REF-FIN-001', 'REF-FIN-002', 'REF-FIN-004',
    'REF-FIN-005', 'REF-FIN-006', 'REF-FIN-007', 'REF-PUB-001', 'REF-GLB-001'
}

def clean_project_name(proj_str: str) -> str:
    s = str(proj_str or '').strip()
    parts = [p.strip() for p in s.split('/')]
    if len(parts) >= 3 and parts[-1] in SUFFIX_NOISE:
        mid = " / ".join(parts[1:-1]).strip()
        if mid.startswith('(') and ')' not in mid:
            mid = mid[1:].strip()
        return re.sub(r'\s{2,}', ' ', mid)
    if len(parts) == 2 and parts[1] in SUFFIX_NOISE:
        return re.sub(r'\s{2,}', ' ', parts[0])
    return re.sub(r'\s{2,}', ' ', s)

def parse_period(period_str: str):
    s = str(period_str or '').strip()
    ym = re.findall(r'(20\d{2})[.\-/](\d{1,2})', s)
    if ym:
        sy, sm = int(ym[0][0]), int(ym[0][1])
        ey, em = int(ym[-1][0]), int(ym[-1][1])
        norm = f"{sy:04d}-{sm:02d}" if len(ym) == 1 else f"{sy:04d}-{sm:02d} ~ {ey:04d}-{em:02d}"
        return ey, f"{ey:04d}{em:02d}{sy:04d}{sm:02d}", norm
    ys = re.findall(r'(20\d{2})', s)
    if ys:
        ey = int(ys[-1])
        return ey, f"{ey:04d}00000000", s
    return None, "000000000000", s

def export_references(
    master_xlsx: Path,
    output_xlsx: Path,
    sectors: list[str] | None = None,
    product: str = "ALL",
    recent_years: int | None = None,
    min_amount: int = 0,
    keyword: str = "",
    pinned_ids: list[str] | None = None,
    top_highlight: int = 3,
    scale_mode: str = "user",
) -> int:
    df_raw = pd.read_excel(master_xlsx, sheet_name="실적_DB", header=2)
    df = df_raw.iloc[1:].reset_index(drop=True)

    df = df[~df['Ref_ID'].isin(BUNDLE_IDS)].copy()
    df['Clean_Client'] = df['Client_Name'].astype(str).str.strip().str.replace(r'^[:\-\s]+', '', regex=True)
    df['Clean_Project'] = df['Project_Name'].apply(clean_project_name)

    p_parsed = df['Period'].apply(parse_period)
    df['End_Year'] = [x[0] for x in p_parsed]
    df['Sort_Key'] = [x[1] for x in p_parsed]
    df['Period_Norm'] = [x[2] for x in p_parsed]

    df['Amount_KRW'] = df['Scope_Detail'].fillna('').astype(str).str.extract(r'계약 규모:\s*([\d,]+)원')[0].str.replace(',', '', regex=False).fillna(0).astype(int)
    df['User_Scale'] = df['Scope_Detail'].fillna('').astype(str).str.extract(r'도입\s*규모\s*:\s*([\d,]+)')[0].str.replace(',', '', regex=False)

    def get_label(r):
        prod, proj = str(r.get('Supplied_Product', '')), str(r.get('Project_Name', ''))
        if 'PassGuard' in prod or '패스워드' in proj:
            return '패스워드관리'
        if 'CDS' in prod or 'CDS' in proj or '단방향' in proj:
            return '망연계(CDS)'
        return '망연계'

    df['Proj_Label'] = df.apply(get_label, axis=1)

    if sectors:
        prefixes = tuple(f"REF-{s.upper()}" for s in sectors)
        df = df[df['Ref_ID'].astype(str).str.startswith(prefixes)]

    if product != "ALL":
        df = df[df['Proj_Label'].str.startswith(product)]

    if recent_years:
        min_y = datetime.now().year - recent_years + 1
        df = df[df['End_Year'].fillna(0) >= min_y]

    if min_amount > 0:
        df = df[df['Amount_KRW'] >= min_amount]

    if keyword:
        kws = [k.strip() for k in keyword.split(',') if k.strip()]
        pattern = '|'.join(map(re.escape, kws))
        mask = df['Clean_Client'].str.contains(pattern, case=False, na=False) | df['Project_Name'].astype(str).str.contains(pattern, case=False, na=False)
        df = df[mask]

    pinned_ids = pinned_ids or []
    if pinned_ids:
        df_pin = df[df['Ref_ID'].isin(pinned_ids)].copy()
        df_pin['_ord'] = df_pin['Ref_ID'].map({k: i for i, k in enumerate(pinned_ids)})
        df_pin = df_pin.sort_values('_ord').drop(columns=['_ord'])
        df_rest = df[~df['Ref_ID'].isin(pinned_ids)].sort_values(['Sort_Key', 'Amount_KRW'], ascending=[False, False])
        df = pd.concat([df_pin, df_rest], ignore_index=True)
        hi_cnt = len(df_pin)
    else:
        df = df.sort_values(['Sort_Key', 'Amount_KRW'], ascending=[False, False]).reset_index(drop=True)
        hi_cnt = min(top_highlight, len(df))

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "레퍼런스_추출결과"

    fill_h = PatternFill("solid", fgColor="FFF2CC")
    fill_no = PatternFill("solid", fgColor="D9D9D9")
    fill_hi = PatternFill("solid", fgColor="FFE699")
    fill_w = PatternFill("solid", fgColor="FFFFFF")
    font_h = Font(name="맑은 고딕", size=11, bold=True)
    font_b = Font(name="맑은 고딕", size=10)
    font_bb = Font(name="맑은 고딕", size=10, bold=True)
    thin = Side(style="thin", color="BFBFBF")
    olive = Side(style="medium", color="7F6000")

    col6 = "계약규모 (원)" if scale_mode == "amount" else "규모 (User)"
    headers = ["No.", "고객사", "프로젝트 명", "프로젝트", "수행기간", col6]
    ws.row_dimensions[1].height = 12
    ws.row_dimensions[2].height = 28

    for c, h in enumerate(headers, 1):
        cell = ws.cell(2, c, h)
        cell.font, cell.fill = font_h, fill_h
        cell.alignment = Alignment("center", "center")
        cell.border = Border(thin, thin, thin, thin)

    for idx, row in df.iterrows():
        rn = idx + 3
        ws.row_dimensions[rn].height = 24
        is_hi = idx < hi_cnt
        if scale_mode == "amount":
            s_val = int(row['Amount_KRW']) if row['Amount_KRW'] > 0 else "-"
        else:
            s_val = int(row['User_Scale']) if pd.notna(row['User_Scale']) and str(row['User_Scale']).isdigit() else "-"

        vals = [idx + 1, row['Clean_Client'], row['Clean_Project'], row['Proj_Label'], row['Period_Norm'], s_val]
        for c, v in enumerate(vals, 1):
            cell = ws.cell(rn, c, v)
            cell.alignment = Alignment("center", "center")
            if c == 6 and isinstance(v, int):
                cell.number_format = "#,##0"
            cell.fill = fill_no if c == 1 else (fill_hi if is_hi else fill_w)
            cell.font = font_bb if is_hi else font_b
            cell.border = Border(
                left=olive if (is_hi and c == 1) else thin,
                right=olive if (is_hi and c == 6) else thin,
                top=olive if (is_hi and idx == 0) else thin,
                bottom=olive if (is_hi and idx == hi_cnt - 1) else thin,
            )

    for c, w in {1: 8, 2: 26, 3: 48, 4: 16, 5: 25, 6: 18}.items():
        ws.column_dimensions[get_column_letter(c)].width = w
    ws.freeze_panes = "A3"
    wb.save(output_xlsx)
    return len(df)

if __name__ == "__main__":
    _dirs = get_target_dirs(ensure_exists=True)
    _default_master = str(find_master_db_file(_dirs["master_db"], "제안서_자동화_마스터_DB_v4.xlsx"))
    _default_out = str(_dirs["output"] / "레퍼런스_추출결과.xlsx")

    parser = argparse.ArgumentParser()
    parser.add_argument("--master", default=_default_master)
    parser.add_argument("--out", default=_default_out)
    parser.add_argument("--sector", nargs="*", help="예: PUB FIN DEF ENT")
    parser.add_argument("--product", default="ALL", help="망연계 / 패스워드관리 / ALL")
    parser.add_argument("--recent-years", type=int, default=None)
    parser.add_argument("--min-amount", type=int, default=0)
    parser.add_argument("--keyword", default="")
    parser.add_argument("--scale-mode", choices=["user", "amount"], default="user")
    args = parser.parse_args()

    cnt = export_references(
        Path(args.master), Path(args.out),
        sectors=args.sector, product=args.product,
        recent_years=args.recent_years, min_amount=args.min_amount,
        keyword=args.keyword, scale_mode=args.scale_mode
    )
    print(f"[완료] 총 {cnt}건 추출 -> {args.out}")
