import re
from io import BytesIO
from pathlib import Path
from copy import copy
import openpyxl
from openpyxl.formula.translate import Translator
from pptx import Presentation
from pptx.util import Cm, Pt
from pptx.dml.color import RGBColor
from pptx.enum.text import PP_ALIGN

SHEET_MAP = {
    "func": "기능_DB",
    "hr": "인력_DB",
    "ref": "실적_DB",
    "asset": "자산_대장",
    "rfp": "RFP_요구사항",
    "storyboard": "스토리보드_생성",
}

PROJECT_CONFIG_CELLS = [
    ("Project_Name", 5, "사업명 (Project_Name)"),
    ("Client_Name", 6, "발주처명 (Client_Name)"),
    ("Page_Format", 7, "출력 판형 (가로 A4 / 세로 A4)"),
    ("Target_Product", 8, "주력 제품 (Target_Product)"),
    ("Strict_Precheck", 9, "사전검증 (ON / OFF)"),
    ("Submission_Date", 10, "제출 기준일 (YYYY-MM-DD)"),
    ("Total_Pages", 11, "전체 쪽수 표기 (선택)"),
    ("Binding_Guide", 12, "제본 가이드 표시 (ON / OFF)"),
    ("Build_Only", 13, "지정 장표만 생성 (예: P-015)"),
    ("Font_Check", 14, "글꼴 설치 점검 (ON / OFF)"),
]

STORYBOARD_FORMULA_COLS = {
    "Precheck_Status",
    "Primary_ID",
    "Auto_Governing_Msg",
    "Auto_Asset_Info",
    "Auto_Diagram_Guide",
}

SECTOR_CODE_MAP = {
    "공공": "PUB",
    "지자체": "PUB",
    "금융": "FIN",
    "방산": "DEF",
    "국방": "DEF",
    "학교": "EDU",
    "교육": "EDU",
    "의료": "MED",
    "병원": "MED",
    "기업": "ENT",
    "대기업": "ENT",
}

PRODUCT_NAME_MAP = {
    "망연계": "SecureGate V4.0",
    "접근제어": "PassGuard AM",
    "패스워드": "PassGuard PM",
    "패스워드관리": "PassGuard PM",
    "CDS": "SecureGate CDS",
}


def find_master_excel(master_dir: Path) -> Path:
    candidates = sorted(
        [f for f in master_dir.glob("*마스터_DB*.xlsx") if not f.name.startswith("~$")],
        key=lambda x: x.stat().st_mtime,
        reverse=True,
    )
    if not candidates:
        candidates = sorted(
            [f for f in master_dir.glob("*.xlsx") if not f.name.startswith("~$")],
            key=lambda x: x.stat().st_mtime,
            reverse=True,
        )
    if not candidates:
        raise FileNotFoundError("00_마스터DB_및_템플릿 폴더에서 마스터 엑셀(.xlsx) 파일을 찾을 수 없습니다.")
    return candidates[0]


def get_sheet_headers(ws) -> list[str]:
    headers = []
    for c in range(1, ws.max_column + 1):
        val = ws.cell(3, c).value
        if val is not None and str(val).strip():
            headers.append(str(val).strip())
        else:
            break
    return headers


def _next_seq_for_prefix(existing_ids: list[str], full_prefix: str) -> str:
    pattern = re.compile(rf"^{re.escape(full_prefix)}-(\d+)$", re.IGNORECASE)
    max_num = 0
    for item_id in existing_ids:
        m = pattern.match(item_id.strip())
        if m:
            max_num = max(max_num, int(m.group(1)))
    return f"{full_prefix.upper()}-{max_num + 1:03d}"


def suggest_next_id(master_dir: Path, table_key: str, sub_type: str = "") -> str:
    data = read_table(master_dir, table_key)
    pk_col = data["headers"][0]
    existing_ids = [r[pk_col] for r in data["rows"] if r.get(pk_col)]

    clean_sub = sub_type.strip().upper()
    if table_key == "hr":
        role_code = clean_sub if clean_sub in {"EXEC", "ADV", "PM", "PL", "PE", "ARCH", "ENG", "QA", "CS"} else "PE"
        return _next_seq_for_prefix(existing_ids, f"HR-{role_code}")

    if table_key == "ref":
        sec_code = SECTOR_CODE_MAP.get(sub_type.strip(), "")
        if not sec_code:
            for kor_key, code_val in SECTOR_CODE_MAP.items():
                if kor_key in sub_type:
                    sec_code = code_val
                    break
        if not sec_code:
            sec_code = clean_sub if re.match(r"^[A-Z]{2,5}$", clean_sub) else "GEN"
        return _next_seq_for_prefix(existing_ids, f"REF-{sec_code}")

    if table_key == "func":
        prefix = clean_sub if "-" in clean_sub else f"SG-{clean_sub or 'NEW'}"
        return _next_seq_for_prefix(existing_ids, prefix)

    raise ValueError("자동 채번을 지원하지 않는 테이블입니다.")


def find_unregistered_storyboard_ids(master_dir: Path) -> list[dict]:
    excel_path = find_master_excel(master_dir)
    wb = openpyxl.load_workbook(excel_path, read_only=True, data_only=True)

    known_ids = set()
    for sheet_name in ("기능_DB", "인력_DB", "실적_DB"):
        ws = wb[sheet_name]
        for row in ws.iter_rows(min_row=5, max_col=1, values_only=True):
            if row and row[0] is not None and str(row[0]).strip():
                known_ids.add(str(row[0]).strip())

    ws_sb = wb["스토리보드_생성"]
    sb_rows = list(ws_sb.iter_rows(min_row=3, values_only=True))
    wb.close()

    if not sb_rows:
        return []
    sb_headers = [str(x or "").strip() for x in sb_rows[0] if x is not None and str(x).strip()]
    missing_map = {}

    for row_vals in sb_rows[2:]:
        if not row_vals or not row_vals[0]:
            continue
        slide_no = str(row_vals[0]).strip()
        row_dict = {
            sb_headers[i]: ("" if i >= len(row_vals) or row_vals[i] is None else str(row_vals[i]).strip())
            for i in range(len(sb_headers))
        }
        mapped_raw = row_dict.get("Mapped_IDs", "")
        if not mapped_raw:
            continue

        for code in [x.strip() for x in mapped_raw.split(",") if x.strip()]:
            if code not in known_ids and not code.startswith(("HR-", "REF-")):
                if code not in missing_map:
                    missing_map[code] = {
                        "Func_ID": code,
                        "slides": [slide_no],
                        "suggested_title": row_dict.get("Slide_Title", code),
                        "suggested_summary": row_dict.get("RFP_Req_Summary", ""),
                        "rfp_req_id": row_dict.get("RFP_Req_ID", ""),
                    }
                else:
                    missing_map[code]["slides"].append(slide_no)

    return list(missing_map.values())


def _format_krw_amount(raw_val) -> tuple[str, str]:
    if raw_val is None or str(raw_val).strip() == "":
        return "", ""
    try:
        amt = int(round(float(str(raw_val).replace(",", "").strip())))
    except ValueError:
        return "", ""
    if amt <= 0:
        return "", ""

    exact_str = f"{amt:,}원"
    if amt >= 100_000_000:
        eok = amt / 100_000_000
        short_num = f"{eok:.2f}".rstrip("0").rstrip(".")
        short_str = f"{short_num}억 원"
    elif amt >= 10_000:
        man = round(amt / 10_000)
        short_str = f"{man:,}만 원"
    else:
        short_str = exact_str
    return short_str, exact_str


def import_erp_contracts_excel(master_dir: Path, file_bytes: bytes, build_only: bool = True) -> dict:
    src_wb = openpyxl.load_workbook(BytesIO(file_bytes), read_only=True, data_only=True)
    src_ws = src_wb[src_wb.sheetnames[0]]
    rows_iter = src_ws.iter_rows(values_only=True)

    erp_headers = [str(v or "").strip() for v in next(rows_iter, [])]
    if "계약명" not in erp_headers or "고객사" not in erp_headers:
        src_wb.close()
        raise ValueError("계약관리 엑셀 양식('고객사', '계약명' 컬럼 필수)이 아닙니다.")

    col_idx = {name: i for i, name in enumerate(erp_headers) if name}

    excel_path = find_master_excel(master_dir)
    try:
        wb = openpyxl.load_workbook(excel_path, data_only=False)
    except PermissionError:
        src_wb.close()
        raise PermissionError("마스터 DB 엑셀이 열려 있습니다. 창을 닫고 다시 업로드해 주세요.")

    ws_ref = wb["실적_DB"]
    ref_headers = get_sheet_headers(ws_ref)

    seq_tracker = {}
    existing_keys = set()
    last_data_row = 4

    for r in range(5, ws_ref.max_row + 1):
        rid = str(ws_ref.cell(r, 1).value or "").strip()
        cli = str(ws_ref.cell(r, 3).value or "").strip()
        prj = str(ws_ref.cell(r, 4).value or "").strip()
        per = str(ws_ref.cell(r, 5).value or "").strip()
        if rid:
            last_data_row = r
            m = re.match(r"^(REF-[A-Z]+)-(\d+)$", rid.upper())
            if m:
                seq_tracker[m.group(1)] = max(seq_tracker.get(m.group(1), 0), int(m.group(2)))
        if cli or prj:
            existing_keys.add((cli, prj, per))

    tpl_styles = []
    for c in range(1, len(ref_headers) + 1):
        sc = ws_ref.cell(5, c)
        tpl_styles.append((copy(sc.font), copy(sc.fill), copy(sc.border), copy(sc.alignment)))

    inserted_items = []
    skipped_count = 0

    for row_tuple in rows_iter:
        def get_val(col_name: str) -> str:
            idx = col_idx.get(col_name)
            if idx is None or idx >= len(row_tuple):
                return ""
            v = row_tuple[idx]
            if hasattr(v, "strftime"):
                return v.strftime("%Y-%m-%d")
            return "" if v is None else str(v).strip()

        biz_type = get_val("사업유형")
        biz_detail = get_val("사업유형상세") or "구축"
        if build_only and ("유지보수" in biz_type or "유지보수" in biz_detail or biz_detail in {"빌링", "전자팩스"}):
            skipped_count += 1
            continue

        client_name = get_val("고객사") or get_val("주사업자") or get_val("발주처(계산서발행)")
        project_name = get_val("계약명")
        if not client_name and not project_name:
            continue

        contract_period = get_val("계약기간")
        contract_date = get_val("계약일자")
        period_str = ""
        if "~" in contract_period:
            parts = [p.strip()[:7].replace("-", ".") for p in contract_period.split("~")]
            period_str = parts[0] if (len(parts) == 2 and parts[0] == parts[1]) else " ~ ".join(parts)
        elif contract_date:
            period_str = contract_date[:7].replace("-", ".")

        if (client_name, project_name, period_str) in existing_keys:
            skipped_count += 1
            continue

        industry = get_val("산업군") or "기업"
        sec_prefix = f"REF-{SECTOR_CODE_MAP.get(industry, 'ENT')}"
        seq_tracker[sec_prefix] = seq_tracker.get(sec_prefix, 0) + 1
        new_ref_id = f"{sec_prefix}-{seq_tracker[sec_prefix]:03d}"
        existing_keys.add((client_name, project_name, period_str))

        raw_amt = row_tuple[col_idx["계약금액"]] if "계약금액" in col_idx else None
        short_amt, exact_amt = _format_krw_amount(raw_amt)

        supplied_prod = PRODUCT_NAME_MAP.get(biz_type, "") or PRODUCT_NAME_MAP.get(biz_detail, "") or "SecureGate V4.0"
        region = get_val("지역")
        sector_display = f"{industry}/{region}" if (region and region != "기타") else industry
        amt_suffix = f" (계약금액 {short_amt})" if short_amt else ""
        amt_line = f"\n• 계약 규모: {exact_amt} ({short_amt})" if exact_amt else ""

        last_data_row += 1
        vals = [
            new_ref_id,
            sector_display,
            client_name,
            project_name,
            period_str,
            supplied_prod,
            f"{client_name} {biz_type or '보안'} 시스템 {biz_detail} 사업 완수{amt_suffix}",
            f"• {client_name} 대상 {project_name} 수행 ({supplied_prod} 적용){amt_line}\n• 기관 보안 컴플라이언스 준수 및 안정적인 시스템 {biz_detail}·운영 환경 확보",
            "발급가능 (실적보유)",
        ]
        for c_i, val in enumerate(vals, start=1):
            cell = ws_ref.cell(last_data_row, c_i, val)
            fnt, fl, brd, alg = tpl_styles[c_i - 1]
            cell.font = fnt
            cell.fill = fl
            cell.border = brd
            cell.alignment = alg

        inserted_items.append({"Ref_ID": new_ref_id, "Client_Name": client_name, "Project_Name": project_name})

    for sname in ("사업_기본설정", "스토리보드_생성"):
        ws_f = wb[sname]
        for r in range(1, ws_f.max_row + 1):
            for c in range(1, ws_f.max_column + 1):
                v = ws_f.cell(r, c).value
                if isinstance(v, str) and v.startswith("=") and "1000" in v and "10000" not in v:
                    ws_f.cell(r, c).value = v.replace("1000", "10000")

    src_wb.close()
    try:
        wb.save(excel_path)
    except PermissionError:
        wb.close()
        raise PermissionError("마스터 DB 엑셀이 열려 있어 저장할 수 없습니다.")
    finally:
        wb.close()

    return {
        "status": "imported",
        "inserted_count": len(inserted_items),
        "skipped_count": skipped_count,
        "inserted_items": inserted_items[:15],
    }


AI_EXTRACT_FUNC_KEYS = ["Func_ID", "Product", "Category_L", "Category_M", "RFP_Keywords", "Key_Message", "Asset_Type", "Reco_Layouts"]
AI_EXTRACT_HR_KEYS = ["HR_ID", "Role_Type", "Grade"]
AI_EXTRACT_REF_KEYS = ["Ref_ID", "Sector", "Client_Name", "Supplied_Product"]
_PAREN_RE = re.compile(r"\s*[\(（][^\)）]*[\)）]")


def _load_ai_extract_rules() -> list:
    """prompts/ai_extract_rules.json (AI 작성 규칙 단일 원천)"""
    import json as _json
    from workspace_resolver import get_target_dirs as _get_dirs

    rules_path = _get_dirs()["prompts"] / "ai_extract_rules.json"
    if rules_path.is_file():
        try:
            return [tuple(r) for r in _json.loads(rules_path.read_text(encoding="utf-8"))]
        except Exception:
            pass
    return [
        ("구분 / Layout_Code", "필수 코드 수 / 대상 시트", "용도 및 AI 출력 절대 규칙"),
        ("[안내]", "prompts/ai_extract_rules.json", "규칙 파일을 확인하십시오."),
    ]


def compress_ref_rows(rows: list, per_prefix_limit: int = 8) -> list:
    """AI 투입용 실적_목록 경량화: 그룹형 요약 코드 전수 보존 + 기관/제품 중복 제거 후 섹터별 대표 샘플링"""
    from collections import defaultdict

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

    # 3) 타 제품군은 제품별 상위 5건, 주력 제품(SecureGate V4.0)은 섹터 프리픽스별 상위 N건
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


def _write_ai_sheet(ws, rows: list, col_widths: list | None = None) -> None:
    from openpyxl.styles import Alignment, Font, PatternFill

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


def generate_ai_request_excel(master_dir: Path, output_dir: Path, per_prefix_limit: int = 8, with_stats: bool = False):
    """
    AI 투입용 경량 마스터 DB 추출본 생성 (단일 엔진 · Web API / scripts/export_ai_extract.py 공용)
    - 기능_목록: 매핑 핵심 8열
    - 인력_목록: HR_ID / Role_Type(괄호 안 실명 제거) / Grade  ※ 실명·나이·학력·경력 상세 제외
    - 실적_목록: compress_ref_rows()로 대표 실적만 압축  ※ 금액·사업 상세 제외
    - 작성_규칙: prompts/ai_extract_rules.json
    반환: with_stats=False → 출력 Path / with_stats=True → (Path, 통계 dict)
    """
    import datetime as _dt

    src_excel = find_master_excel(master_dir)
    src = openpyxl.load_workbook(src_excel, data_only=True)
    out = openpyxl.Workbook()

    def _cols(ws) -> dict:
        return {str(ws.cell(3, c).value).strip(): c for c in range(1, ws.max_column + 1) if ws.cell(3, c).value}

    ws = src["기능_DB"]
    h = _cols(ws)
    rows = [AI_EXTRACT_FUNC_KEYS]
    for r in range(5, ws.max_row + 1):
        if ws.cell(r, h["Func_ID"]).value:
            rows.append([ws.cell(r, h[k]).value if k in h else "" for k in AI_EXTRACT_FUNC_KEYS])
    o = out.active
    o.title = "기능_목록"
    _write_ai_sheet(o, rows)
    n_func = len(rows) - 1

    ws = src["인력_DB"]
    h = _cols(ws)
    rows = [AI_EXTRACT_HR_KEYS]
    for r in range(5, ws.max_row + 1):
        if ws.cell(r, h["HR_ID"]).value:
            role = _PAREN_RE.sub("", str(ws.cell(r, h["Role_Type"]).value or "")).strip()
            rows.append([ws.cell(r, h["HR_ID"]).value, role, ws.cell(r, h["Grade"]).value])
    _write_ai_sheet(out.create_sheet("인력_목록"), rows)
    n_hr = len(rows) - 1

    ws = src["실적_DB"]
    h = _cols(ws)
    rows = [AI_EXTRACT_REF_KEYS]
    for r in range(5, ws.max_row + 1):
        if ws.cell(r, h["Ref_ID"]).value:
            prod = _PAREN_RE.sub("", str(ws.cell(r, h["Supplied_Product"]).value or "")).strip()
            rows.append([ws.cell(r, h["Ref_ID"]).value, ws.cell(r, h["Sector"]).value, ws.cell(r, h["Client_Name"]).value, prod])
    n_ref_raw = len(rows) - 1
    rows = compress_ref_rows(rows, per_prefix_limit=per_prefix_limit)
    _write_ai_sheet(out.create_sheet("실적_목록"), rows)
    n_ref = len(rows) - 1

    _write_ai_sheet(out.create_sheet("작성_규칙"), _load_ai_extract_rules(), col_widths=[28, 28, 78])
    src.close()

    output_dir.mkdir(parents=True, exist_ok=True)
    out_path = output_dir / f"AI투입용_추출본_{_dt.datetime.now():%Y%m%d_%H%M%S}.xlsx"
    out.save(out_path)
    out.close()

    stats = {"func": n_func, "hr": n_hr, "ref": n_ref, "ref_raw": n_ref_raw}
    return (out_path, stats) if with_stats else out_path


def generate_hr_profile_pptx(master_dir: Path, output_dir: Path, hr_ids: list[str]) -> Path:
    table_data = read_table(master_dir, "hr")
    rows_by_id = {r["HR_ID"]: r for r in table_data["rows"]}
    targets = [rows_by_id[hid] for hid in hr_ids if hid in rows_by_id]
    if not targets:
        raise ValueError("선택된 인력 데이터가 없습니다.")

    prs = Presentation()
    prs.slide_width = Cm(19.05)
    prs.slide_height = Cm(27.52)
    blank_layout = prs.slide_layouts[6]

    def style_cell(cell, text: str, is_header: bool = False, align=PP_ALIGN.CENTER, size_pt: float = 9.0):
        cell.text = text or ""
        if is_header:
            cell.fill.solid()
            cell.fill.fore_color.rgb = RGBColor(241, 245, 249)
        for p in cell.text_frame.paragraphs:
            p.alignment = align
            for run in p.runs:
                run.font.name = "Pretendard"
                run.font.size = Pt(size_pt)
                run.font.bold = is_header
                run.font.color.rgb = RGBColor(17, 17, 17)

    for person in targets:
        slide = prs.slides.add_slide(blank_layout)
        title_box = slide.shapes.add_textbox(Cm(1.3), Cm(1.6), Cm(16.4), Cm(1.2))
        p0 = title_box.text_frame.paragraphs[0]
        p0.text = f"상세 투입인력 이력사항 — {person.get('Person_Name') or person.get('Role_Type', '')}"
        p0.font.name = "Pretendard"
        p0.font.size = Pt(14)
        p0.font.bold = True

        top_tbl = slide.shapes.add_table(4, 8, Cm(1.3), Cm(3.1), Cm(16.4), Cm(4.2)).table
        col_w = [Cm(2.1), Cm(2.2), Cm(1.6), Cm(3.1), Cm(1.8), Cm(1.9), Cm(1.7), Cm(2.0)]
        for i, w in enumerate(col_w):
            top_tbl.columns[i].width = w

        aff_dept = " ".join([x for x in [person.get("Affiliation", "㈜한싹"), person.get("Department", "")] if x]).strip()
        style_cell(top_tbl.cell(0, 0), "성명", True)
        style_cell(top_tbl.cell(0, 1), person.get("Person_Name", ""))
        style_cell(top_tbl.cell(0, 2), "소속", True)
        style_cell(top_tbl.cell(0, 3), aff_dept)
        style_cell(top_tbl.cell(0, 4), "직책", True)
        style_cell(top_tbl.cell(0, 5), person.get("Position") or "프로")
        style_cell(top_tbl.cell(0, 6), "연령", True)
        style_cell(top_tbl.cell(0, 7), person.get("Age", ""))

        top_tbl.cell(1, 1).merge(top_tbl.cell(1, 3))
        top_tbl.cell(1, 4).merge(top_tbl.cell(1, 5))
        top_tbl.cell(1, 6).merge(top_tbl.cell(1, 7))
        style_cell(top_tbl.cell(1, 0), "학력", True)
        style_cell(top_tbl.cell(1, 1), person.get("Education", "-"), False, PP_ALIGN.LEFT)
        style_cell(top_tbl.cell(1, 4), "해당분야 근무경력", True)
        style_cell(top_tbl.cell(1, 6), person.get("Exp_Years", ""))

        top_tbl.cell(2, 1).merge(top_tbl.cell(2, 3))
        top_tbl.cell(2, 4).merge(top_tbl.cell(2, 5))
        top_tbl.cell(2, 6).merge(top_tbl.cell(2, 7))
        style_cell(top_tbl.cell(2, 0), "기술등급", True)
        style_cell(top_tbl.cell(2, 1), person.get("Grade", ""))
        style_cell(top_tbl.cell(2, 4), "보유 자격증", True)
        style_cell(top_tbl.cell(2, 6), person.get("Cert_List", "-"))

        style_cell(top_tbl.cell(3, 0), "사업참여임무", True)
        style_cell(top_tbl.cell(3, 1), person.get("Mission") or "시스템 구축")
        style_cell(top_tbl.cell(3, 2), "참여기간", True)
        style_cell(top_tbl.cell(3, 3), person.get("Part_Period") or "-")
        style_cell(top_tbl.cell(3, 4), "참여율", True)
        style_cell(top_tbl.cell(3, 5), person.get("Part_Rate") or "100%")
        style_cell(top_tbl.cell(3, 6), "투입M/M", True)
        style_cell(top_tbl.cell(3, 7), person.get("Input_MM") or "-")

        raw_lines = [ln.strip() for ln in (person.get("Career_Table_Rows") or "").splitlines() if ln.strip()]
        parsed_rows = [[c.strip() for c in ln.split("|")] for ln in raw_lines]
        display_rows = parsed_rows[:13] if parsed_rows else [["", "", "", "", ""] for _ in range(6)]

        total_r = 2 + len(display_rows)
        bot_tbl = slide.shapes.add_table(total_r, 5, Cm(1.3), Cm(7.8), Cm(16.4), Cm(1.1 * total_r)).table
        for i, w in enumerate([Cm(5.2), Cm(3.9), Cm(2.3), Cm(3.6), Cm(1.4)]):
            bot_tbl.columns[i].width = w

        bot_tbl.cell(0, 0).merge(bot_tbl.cell(0, 4))
        style_cell(bot_tbl.cell(0, 0), "주 요  수 행  경 력", True, PP_ALIGN.CENTER, 9.5)

        for idx, h_txt in enumerate(["사업명", "참여기간 (연월~연월)", "담당업무", "발주처", "비고"]):
            style_cell(bot_tbl.cell(1, idx), h_txt, True, PP_ALIGN.CENTER, 8.5)

        for r_i, r_vals in enumerate(display_rows, start=2):
            for c_i in range(5):
                val = r_vals[c_i] if c_i < len(r_vals) else ""
                align = PP_ALIGN.LEFT if c_i in (0, 3) else PP_ALIGN.CENTER
                style_cell(bot_tbl.cell(r_i, c_i), val, False, align, 8.5)

    output_dir.mkdir(parents=True, exist_ok=True)
    out_file = output_dir / "상세투입인력_프로필표_별도장표.pptx"
    prs.save(out_file)
    return out_file


def evaluate_storyboard_precheck(layout_code: str, mapped_ids: str) -> str:
    layout = (layout_code or "").strip()
    mapped = (mapped_ids or "").strip()
    if not layout and not mapped:
        return ""
    if layout == "TABLE-COMPLIANCE":
        return "정상 (조견표 자동)"
    if not layout or not mapped:
        return "오류: 필수값 누락"
    items = [x.strip() for x in mapped.split(",") if x.strip()]
    cnt = len(items)
    if layout.startswith("TABLE"):
        return f"정상 (표 {cnt}행)"
    expected_map = {
        "BENTO-1-ARCH": 1,
        "BENTO-1-DETAIL": 1,
        "BENTO-2-SPLIT": 2,
        "BENTO-3-SPLIT": 3,
        "BENTO-6-GRID": 6,
    }
    expected = expected_map.get(layout, 1 if layout.startswith("BENTO-1") else 0)
    if cnt == expected:
        return f"정상 ({cnt}개 매핑)"
    return f"오류: 분할수 불일치 ({cnt}개 입력됨)"


def read_project_config(master_dir: Path) -> dict:
    excel_path = find_master_excel(master_dir)
    wb = openpyxl.load_workbook(excel_path, read_only=True, data_only=True)
    ws = wb["사업_기본설정"]
    rows_cache = list(ws.iter_rows(min_row=1, max_row=15, max_col=4, values_only=True))
    wb.close()

    config = {}
    for key, row_idx, _ in PROJECT_CONFIG_CELLS:
        val = rows_cache[row_idx - 1][2] if (row_idx - 1 < len(rows_cache) and len(rows_cache[row_idx - 1]) >= 3) else None
        if hasattr(val, "strftime"):
            config[key] = val.strftime("%Y-%m-%d")
        else:
            config[key] = "" if val is None else str(val)
    return {"excel_file": excel_path.name, "config": config}


def save_project_config(master_dir: Path, config_data: dict) -> dict:
    excel_path = find_master_excel(master_dir)
    try:
        wb = openpyxl.load_workbook(excel_path, data_only=False)
    except PermissionError:
        raise PermissionError("엑셀 파일이 열려 있습니다. 엑셀을 닫고 다시 저장해 주세요.")

    ws = wb["사업_기본설정"]
    for key, row_idx, _ in PROJECT_CONFIG_CELLS:
        if key in config_data:
            raw = str(config_data[key]).strip()
            ws.cell(row_idx, 3).value = None if raw == "" else raw

    try:
        wb.save(excel_path)
    except PermissionError:
        wb.close()
        raise PermissionError("엑셀 파일이 열려 있어 저장할 수 없습니다.")
    finally:
        wb.close()

    return {"status": "saved", "sheet": "사업_기본설정"}


def read_table(master_dir: Path, table_key: str) -> dict:
    if table_key not in SHEET_MAP:
        raise ValueError(f"지원하지 않는 테이블 키입니다: {table_key}")

    excel_path = find_master_excel(master_dir)
    wb = openpyxl.load_workbook(excel_path, read_only=True, data_only=True)
    sheet_name = SHEET_MAP[table_key]
    ws = wb[sheet_name]

    iter_rows = ws.iter_rows(min_row=3, values_only=True)
    row3 = next(iter_rows, ())
    row4 = next(iter_rows, ())

    headers = []
    for val in row3:
        if val is not None and str(val).strip():
            headers.append(str(val).strip())
        else:
            break

    kor_labels = [str(row4[i] or "") if i < len(row4) else "" for i in range(len(headers))]

    rows = []
    for r_tuple in iter_rows:
        if not r_tuple or r_tuple[0] is None or str(r_tuple[0]).strip() == "":
            continue
        item = {}
        for idx, h in enumerate(headers):
            cell_val = r_tuple[idx] if idx < len(r_tuple) else None
            if hasattr(cell_val, "strftime"):
                item[h] = cell_val.strftime("%Y-%m-%d")
            else:
                item[h] = "" if cell_val is None else str(cell_val)

        if table_key == "storyboard":
            item["Precheck_Status"] = evaluate_storyboard_precheck(
                item.get("Layout_Code", ""), item.get("Mapped_IDs", "")
            )
            if not item.get("Primary_ID") and item.get("Mapped_IDs"):
                item["Primary_ID"] = item["Mapped_IDs"].split(",")[0].strip()

        rows.append(item)

    wb.close()
    return {
        "excel_file": excel_path.name,
        "sheet": sheet_name,
        "headers": headers,
        "kor_labels": kor_labels,
        "count": len(rows),
        "rows": rows,
    }


def _copy_row_style_and_formulas(ws, src_row: int, dst_row: int, headers: list[str], copy_formulas: bool = False):
    for c, h in enumerate(headers, start=1):
        src_cell = ws.cell(src_row, c)
        dst_cell = ws.cell(dst_row, c)
        if src_cell.has_style:
            dst_cell.font = copy(src_cell.font)
            dst_cell.border = copy(src_cell.border)
            dst_cell.fill = copy(src_cell.fill)
            dst_cell.alignment = copy(src_cell.alignment)
            dst_cell.number_format = src_cell.number_format
        if copy_formulas and h in STORYBOARD_FORMULA_COLS:
            f_val = src_cell.value
            if isinstance(f_val, str) and f_val.startswith("="):
                col_letter = openpyxl.utils.get_column_letter(c)
                dst_cell.value = Translator(
                    f_val, origin=f"{col_letter}{src_row}"
                ).translate_formula(f"{col_letter}{dst_row}")


def upsert_record(master_dir: Path, table_key: str, record: dict, sync_asset: bool = False) -> dict:
    if table_key not in SHEET_MAP:
        raise ValueError(f"지원하지 않는 테이블 키입니다: {table_key}")

    excel_path = find_master_excel(master_dir)
    try:
        wb = openpyxl.load_workbook(excel_path, data_only=False)
    except PermissionError:
        raise PermissionError("엑셀 파일이 열려 있습니다. 엑셀을 닫고 다시 저장해 주세요.")

    ws = wb[SHEET_MAP[table_key]]
    headers = get_sheet_headers(ws)
    pk_field = headers[0]
    pk_val = str(record.get(pk_field, "")).strip()
    if not pk_val:
        wb.close()
        raise ValueError(f"필수 고유코드({pk_field}) 값이 비어 있습니다.")

    target_row = None
    first_empty_row = None
    for r in range(5, ws.max_row + 2):
        cell_pk = ws.cell(r, 1).value
        if cell_pk is not None and str(cell_pk).strip() == pk_val:
            target_row = r
            break
        if first_empty_row is None and (cell_pk is None or str(cell_pk).strip() == ""):
            first_empty_row = r

    mode = "updated" if target_row else "inserted"
    write_row = target_row if target_row else (first_empty_row or ws.max_row + 1)

    if mode == "inserted" and ws.max_row >= 5:
        _copy_row_style_and_formulas(
            ws, 5, write_row, headers, copy_formulas=(table_key == "storyboard")
        )

    for idx, h in enumerate(headers, start=1):
        if table_key == "storyboard" and h in STORYBOARD_FORMULA_COLS:
            continue
        val = record.get(h, "")
        ws.cell(write_row, idx).value = None if (val is None or str(val).strip() == "") else str(val).strip()

    if table_key == "func" and sync_asset:
        asset_code = str(record.get("Asset_Code", "")).strip()
        asset_type = str(record.get("Asset_Type", "")).strip()
        if asset_code and asset_code.upper() != "NONE":
            _upsert_asset_sheet_in_wb(
                wb,
                {
                    "Asset_Code": asset_code,
                    "Asset_Type": asset_type or "UI",
                    "Valid_Until": str(record.get("Valid_Until", "")).strip(),
                    "Used_By": pk_val,
                    "Note": f"[웹 기능_DB 연동] {record.get('Category_M', '')}",
                },
            )

    try:
        wb.save(excel_path)
    except PermissionError:
        wb.close()
        raise PermissionError("엑셀 파일이 열려 있어 저장할 수 없습니다.")
    finally:
        wb.close()

    return {"status": "saved", "mode": mode, "pk": pk_val, "sheet": SHEET_MAP[table_key]}


def bulk_upsert_tsv(master_dir: Path, table_key: str, tsv_text: str, replace_all: bool = False) -> dict:
    if table_key not in {"rfp", "storyboard", "func"}:
        raise ValueError("일괄 붙여넣기는 rfp, storyboard, func 테이블만 지원합니다.")

    lines = [ln for ln in tsv_text.splitlines() if ln.strip()]
    if not lines:
        raise ValueError("붙여넣은 데이터가 비어 있습니다.")

    excel_path = find_master_excel(master_dir)
    try:
        wb = openpyxl.load_workbook(excel_path, data_only=False)
    except PermissionError:
        raise PermissionError("엑셀 파일이 열려 있습니다. 엑셀을 닫고 다시 시도해 주세요.")

    ws = wb[SHEET_MAP[table_key]]
    headers = get_sheet_headers(ws)

    template_row_idx = 5
    if replace_all and table_key in {"rfp", "storyboard"} and ws.max_row > 5:
        ws.delete_rows(6, ws.max_row - 5)
        for c, h in enumerate(headers, start=1):
            if table_key == "storyboard" and h in STORYBOARD_FORMULA_COLS:
                continue
            ws.cell(5, c).value = None

    if table_key == "storyboard":
        editable_headers = ["Slide_No", "Section_Path", "RFP_Req_ID", "RFP_Req_Summary", "Slide_Title", "Layout_Code", "Mapped_IDs"]
    elif table_key == "func":
        editable_headers = ["Func_ID", "Product", "Category_L", "Category_M", "RFP_Keywords", "Key_Message", "Detail_Body", "Asset_Type"]
    else:
        editable_headers = headers

    saved_count = 0
    for line in lines:
        cols = [c.strip() for c in line.split("\t")]
        if not cols or not cols[0] or cols[0] in {"Req_ID", "Slide_No", "Func_ID", "요구사항 고유번호", "장표 번호", "신규 기능코드"}:
            continue

        pk_val = cols[0]
        target_row = None
        first_empty = None
        for r in range(5, ws.max_row + 2):
            v = ws.cell(r, 1).value
            if v is not None and str(v).strip() == pk_val:
                target_row = r
                break
            if first_empty is None and (v is None or str(v).strip() == ""):
                first_empty = r

        write_row = target_row if target_row else (first_empty or ws.max_row + 1)
        if not target_row and write_row != template_row_idx:
            _copy_row_style_and_formulas(
                ws, template_row_idx, write_row, headers, copy_formulas=(table_key == "storyboard")
            )

        for i, h_name in enumerate(editable_headers):
            if i < len(cols):
                col_idx = headers.index(h_name) + 1
                clean_v = cols[i].replace(" // ", "\n").replace("//", "\n").strip()
                ws.cell(write_row, col_idx).value = clean_v if clean_v != "" else None

        if table_key == "func":
            a_type = (cols[7].strip().upper() if len(cols) > 7 and cols[7].strip() else "UI")
            a_code = f"{a_type}_{pk_val.replace('-', '_')}"
            detail_v = (cols[6].replace(" // ", "\n").replace("//", "\n").strip() if len(cols) > 6 else "")
            ws.cell(write_row, headers.index("Asset_Code") + 1).value = a_code
            ws.cell(write_row, headers.index("Body_Short") + 1).value = detail_v
            ws.cell(write_row, headers.index("Short_Status") + 1).value = "자동초안(검수 필요)"
            ws.cell(write_row, headers.index("Reco_Layouts") + 1).value = "BENTO-3-SPLIT, BENTO-6-GRID"
            _upsert_asset_sheet_in_wb(
                wb,
                {
                    "Asset_Code": a_code,
                    "Asset_Type": a_type,
                    "Used_By": pk_val,
                    "Note": f"[AI 신규기능 등록요청] {cols[3] if len(cols) > 3 else ''}",
                },
            )

        saved_count += 1

    try:
        wb.save(excel_path)
    except PermissionError:
        wb.close()
        raise PermissionError("엑셀 파일이 열려 있어 저장할 수 없습니다.")
    finally:
        wb.close()

    return {"status": "bulk_saved", "count": saved_count, "sheet": SHEET_MAP[table_key]}


def _upsert_asset_sheet_in_wb(wb, asset_info: dict):
    ws = wb["자산_대장"]
    headers = get_sheet_headers(ws)
    code = str(asset_info.get("Asset_Code", "")).strip()
    if not code:
        return

    target_row = None
    first_empty = None
    for r in range(5, ws.max_row + 2):
        v = ws.cell(r, 1).value
        if v is not None and str(v).strip() == code:
            target_row = r
            break
        if first_empty is None and (v is None or str(v).strip() == ""):
            first_empty = r

    row_idx = target_row if target_row else (first_empty or ws.max_row + 1)
    if not target_row and ws.max_row >= 5:
        _copy_row_style_and_formulas(ws, 5, row_idx, headers, copy_formulas=False)

    for idx, h in enumerate(headers, start=1):
        new_val = asset_info.get(h)
        if new_val is not None and str(new_val).strip() != "":
            if h == "Used_By" and target_row:
                existing = str(ws.cell(row_idx, idx).value or "").strip()
                used_list = [x.strip() for x in existing.split(",") if x.strip()]
                if new_val not in used_list:
                    used_list.append(new_val)
                ws.cell(row_idx, idx).value = ", ".join(used_list)
            else:
                ws.cell(row_idx, idx).value = str(new_val).strip()


def delete_record(master_dir: Path, table_key: str, pk_val: str) -> dict:
    if table_key not in SHEET_MAP:
        raise ValueError(f"지원하지 않는 테이블 키입니다: {table_key}")

    excel_path = find_master_excel(master_dir)
    try:
        wb = openpyxl.load_workbook(excel_path, data_only=False)
    except PermissionError:
        raise PermissionError("엑셀 파일이 열려 있어 삭제할 수 없습니다.")

    ws = wb[SHEET_MAP[table_key]]
    target_row = None
    for r in range(5, ws.max_row + 1):
        v = ws.cell(r, 1).value
        if v is not None and str(v).strip() == pk_val.strip():
            target_row = r
            break

    if not target_row:
        wb.close()
        raise KeyError(f"삭제할 코드({pk_val})를 찾을 수 없습니다.")

    headers = get_sheet_headers(ws)
    if table_key == "storyboard" and target_row == 5 and ws.max_row <= 5:
        for idx, h in enumerate(headers, start=1):
            if h not in STORYBOARD_FORMULA_COLS:
                ws.cell(5, idx).value = None
    else:
        ws.delete_rows(target_row, 1)

    try:
        wb.save(excel_path)
    except PermissionError:
        wb.close()
        raise PermissionError("엑셀 파일이 열려 있어 저장할 수 없습니다.")
    finally:
        wb.close()

    return {"status": "deleted", "pk": pk_val, "sheet": SHEET_MAP[table_key]}