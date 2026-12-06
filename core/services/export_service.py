# -*- coding: utf-8 -*-
"""
core/services/export_service.py — DB 기반 AI 투입용 추출본(.xlsx) & 상세 투입인력 프로필(.pptx) 생성
"""
from __future__ import annotations

import datetime as _dt
import json
import re
import sqlite3
from collections import defaultdict
from pathlib import Path
from typing import Dict, List, Tuple

import openpyxl
from openpyxl.styles import Alignment, Font, PatternFill
from pptx import Presentation
from pptx.dml.color import RGBColor
from pptx.enum.text import PP_ALIGN
from pptx.util import Cm, Pt

from workspace_resolver import get_target_dirs

_PAREN_RE = re.compile(r"\s*[\(（][^\)）]*[\)）]")


def _load_ai_extract_rules() -> list:
    rules_path = get_target_dirs()["prompts"] / "ai_extract_rules.json"
    if rules_path.is_file():
        try:
            return [tuple(r) for r in json.loads(rules_path.read_text(encoding="utf-8"))]
        except Exception:
            pass
    return [
        ("구분 / Layout_Code", "필수 코드 수 / 대상 시트", "용도 및 AI 출력 절대 규칙"),
        ("[안내]", "prompts/ai_extract_rules.json", "규칙 파일을 확인하십시오."),
    ]


def compress_ref_rows(rows: list, per_prefix_limit: int = 8) -> list:
    header, data = rows[0], rows[1:]
    priority, rest = [], []
    seen_pairs = set()

    for idx, row in enumerate(data):
        ref_id = str(row[0] or "").strip()
        client = str(row[2] or "").strip()
        prod = str(row[3] or "").strip()
        if idx < 15 or ref_id.startswith(("REF-HMG-", "REF-GLB-")) or re.search(r"[/·]", client):
            priority.append(row)
            continue
        pair = (client, prod)
        if pair in seen_pairs:
            continue
        seen_pairs.add(pair)
        rest.append(row)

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


def generate_ai_request_excel(conn: sqlite3.Connection, output_dir: Path,
                              per_prefix_limit: int = 8) -> Tuple[Path, Dict[str, int]]:
    """oxh.db 기반 AI 투입용 경량 추출본 생성 (deprecated·project_only·개인정보 제외)."""
    out = openpyxl.Workbook()

    func_keys = ["Func_ID", "Product", "Category_L", "Category_M", "RFP_Keywords", "Key_Message", "Asset_Type", "Reco_Layouts"]
    func_rows = [func_keys]
    for r in conn.execute(
        "SELECT code, product_name, category_l, category_m, rfp_keywords, key_message, asset_type, reco_layouts "
        "FROM feature WHERE status IN ('verified', 'draft') ORDER BY COALESCE(sheet_row, 999999), code"
    ).fetchall():
        func_rows.append([r[0], r[1], r[2], r[3], r[4], r[5], r[6], r[7]])
    ws_f = out.active
    ws_f.title = "기능_목록"
    _write_ai_sheet(ws_f, func_rows)
    n_func = len(func_rows) - 1

    # personnel_private 테이블은 아예 조인하지 않아 개인정보 유출 원천 차단
    hr_rows = [["HR_ID", "Role_Type", "Grade"]]
    for r in conn.execute(
        "SELECT code, role_type, grade FROM personnel WHERE status <> 'deprecated' ORDER BY COALESCE(sheet_row, 999999), code"
    ).fetchall():
        role = _PAREN_RE.sub("", str(r[1] or "")).strip()
        hr_rows.append([r[0], role, r[2]])
    _write_ai_sheet(out.create_sheet("인력_목록"), hr_rows)
    n_hr = len(hr_rows) - 1

    ref_rows = [["Ref_ID", "Sector", "Client_Name", "Supplied_Product"]]
    for r in conn.execute(
        "SELECT code, sector, client_name, supplied_product_raw FROM reference_record "
        "WHERE status <> 'deprecated' ORDER BY COALESCE(sheet_row, 999999), code"
    ).fetchall():
        prod = _PAREN_RE.sub("", str(r[3] or "")).strip()
        ref_rows.append([r[0], r[1], r[2], prod])
    n_ref_raw = len(ref_rows) - 1
    ref_rows = compress_ref_rows(ref_rows, per_prefix_limit=per_prefix_limit)
    _write_ai_sheet(out.create_sheet("실적_목록"), ref_rows)
    n_ref = len(ref_rows) - 1

    _write_ai_sheet(out.create_sheet("작성_규칙"), _load_ai_extract_rules(), col_widths=[28, 28, 78])
    output_dir.mkdir(parents=True, exist_ok=True)
    out_path = output_dir / f"AI투입용_추출본_{_dt.datetime.now():%Y%m%d_%H%M%S}.xlsx"
    out.save(out_path)
    out.close()

    return out_path, {"func": n_func, "hr": n_hr, "ref": n_ref, "ref_raw": n_ref_raw}


def generate_hr_profile_pptx(conn: sqlite3.Connection, output_dir: Path, hr_ids: List[str]) -> Path:
    if not hr_ids:
        raise ValueError("선택된 인력 데이터가 없습니다.")
    placeholders = ",".join("?" for _ in hr_ids)
    rows = conn.execute(
        f"SELECT p.*, pp.person_name, pp.affiliation, pp.department, pp.position, pp.age, pp.education, "
        f"pp.mission, pp.part_period, pp.part_rate, pp.input_mm, pp.career_table_rows "
        f"FROM personnel p LEFT JOIN personnel_private pp ON pp.code = p.code WHERE p.code IN ({placeholders})",
        tuple(hr_ids),
    ).fetchall()
    by_id = {r["code"]: dict(r) for r in rows}
    targets = [by_id[hid] for hid in hr_ids if hid in by_id]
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
        p0.text = f"상세 투입인력 이력사항 — {person.get('person_name') or person.get('role_type') or ''}"
        p0.font.name = "Pretendard"
        p0.font.size = Pt(14)
        p0.font.bold = True

        top_tbl = slide.shapes.add_table(4, 8, Cm(1.3), Cm(3.1), Cm(16.4), Cm(4.2)).table
        for i, w in enumerate([Cm(2.1), Cm(2.2), Cm(1.6), Cm(3.1), Cm(1.8), Cm(1.9), Cm(1.7), Cm(2.0)]):
            top_tbl.columns[i].width = w

        aff_dept = " ".join([x for x in [person.get("affiliation") or "㈜한싹", person.get("department") or ""] if x]).strip()
        style_cell(top_tbl.cell(0, 0), "성명", True)
        style_cell(top_tbl.cell(0, 1), person.get("person_name") or "")
        style_cell(top_tbl.cell(0, 2), "소속", True)
        style_cell(top_tbl.cell(0, 3), aff_dept)
        style_cell(top_tbl.cell(0, 4), "직책", True)
        style_cell(top_tbl.cell(0, 5), person.get("position") or "프로")
        style_cell(top_tbl.cell(0, 6), "연령", True)
        style_cell(top_tbl.cell(0, 7), person.get("age") or "")

        top_tbl.cell(1, 1).merge(top_tbl.cell(1, 3))
        top_tbl.cell(1, 4).merge(top_tbl.cell(1, 5))
        top_tbl.cell(1, 6).merge(top_tbl.cell(1, 7))
        style_cell(top_tbl.cell(1, 0), "학력", True)
        style_cell(top_tbl.cell(1, 1), person.get("education") or "-", False, PP_ALIGN.LEFT)
        style_cell(top_tbl.cell(1, 4), "해당분야 근무경력", True)
        style_cell(top_tbl.cell(1, 6), person.get("exp_years") or "")

        top_tbl.cell(2, 1).merge(top_tbl.cell(2, 3))
        top_tbl.cell(2, 4).merge(top_tbl.cell(2, 5))
        top_tbl.cell(2, 6).merge(top_tbl.cell(2, 7))
        style_cell(top_tbl.cell(2, 0), "기술등급", True)
        style_cell(top_tbl.cell(2, 1), person.get("grade") or "")
        style_cell(top_tbl.cell(2, 4), "보유 자격증", True)
        style_cell(top_tbl.cell(2, 6), person.get("cert_list") or "-")

        style_cell(top_tbl.cell(3, 0), "사업참여임무", True)
        style_cell(top_tbl.cell(3, 1), person.get("mission") or "시스템 구축")
        style_cell(top_tbl.cell(3, 2), "참여기간", True)
        style_cell(top_tbl.cell(3, 3), person.get("part_period") or "-")
        style_cell(top_tbl.cell(3, 4), "참여율", True)
        style_cell(top_tbl.cell(3, 5), person.get("part_rate") or "100%")
        style_cell(top_tbl.cell(3, 6), "투입M/M", True)
        style_cell(top_tbl.cell(3, 7), person.get("input_mm") or "-")

        raw_lines = [ln.strip() for ln in (person.get("career_table_rows") or "").splitlines() if ln.strip()]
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
