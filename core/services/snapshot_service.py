# -*- coding: utf-8 -*-
"""
core/services/snapshot_service.py — DB → 빌드용 스냅샷 엑셀 (기존 마스터 엑셀과 같은 시트·열 구조)

- 서식 틀: 보관본 마스터 엑셀(1~4행 제목·라벨, 열 너비, 드롭다운, 조건부 서식 유지)
- 매핑 시트의 데이터 영역(5행~)은 먼저 전부 비운 뒤 DB 값으로 다시 씁니다(틀의 옛 값이 남지 않음).
- 수식 열은 틀의 5행 수식을 행 번호만 바꿔 복원합니다.
"""
from __future__ import annotations

import json
from copy import copy
from pathlib import Path
from typing import Dict, List, Optional

import openpyxl
from openpyxl.formula.translate import Translator
from openpyxl.utils import get_column_letter

from core import sheet_map as sm
from core.repositories import base as repo
from core.repositories import project_repo
from core.services.excel_io import header_map


class SnapshotError(RuntimeError):
    pass


def _template_formulas(ws, headers: Dict[str, int]) -> Dict[str, str]:
    out = {}
    for key, c in headers.items():
        v = ws.cell(sm.DATA_START_ROW, c).value
        if isinstance(v, str) and v.startswith("="):
            out[key] = v
    return out


def _clear_data_area(ws, headers: Dict[str, int]) -> None:
    for r in range(sm.DATA_START_ROW, ws.max_row + 1):
        for c in headers.values():
            ws.cell(r, c).value = None


def _copy_style(ws, src_row: int, dst_row: int, headers: Dict[str, int]) -> None:
    for c in headers.values():
        s, d = ws.cell(src_row, c), ws.cell(dst_row, c)
        if s.has_style:
            d.font, d.border, d.fill = copy(s.font), copy(s.border), copy(s.fill)
            d.alignment, d.number_format = copy(s.alignment), s.number_format


def _assign_rows(records: List[Dict], pos_key: str, template_max: int) -> List[int]:
    """원래 행 위치(sheet_row/sort)를 그대로 쓰고, 위치가 없거나 겹치면 뒤에 붙입니다."""
    used, rows = set(), []
    nxt = max([template_max] + [r.get(pos_key) or 0 for r in records]) + 1
    for rec in records:
        pos = rec.get(pos_key)
        if pos and pos >= sm.DATA_START_ROW and pos not in used:
            rows.append(pos)
            used.add(pos)
        else:
            rows.append(nxt)
            used.add(nxt)
            nxt += 1
    return rows


def _write_sheet(ws, records: List[Dict], cols: Dict[str, str], pos_key: str,
                 derived=None, private: Optional[Dict[str, Dict]] = None,
                 private_cols: Optional[Dict[str, str]] = None) -> int:
    headers = header_map(ws)
    formulas = _template_formulas(ws, headers)
    template_max = ws.max_row
    _clear_data_area(ws, headers)
    rows = _assign_rows(records, pos_key, template_max)
    for rec, r in zip(records, rows):
        if r > template_max:
            _copy_style(ws, sm.DATA_START_ROW, r, headers)
        values: Dict[str, object] = {}
        for key, col in cols.items():
            values[key] = rec.get(col)
        if private is not None and private_cols:
            prow = private.get(rec["code"], {})
            for key, col in private_cols.items():
                values[key] = prow.get(col)
        if derived:
            values.update(derived(rec))
        if rec.get("extra_json"):
            values.update(json.loads(rec["extra_json"]))
        for key, val in values.items():
            c = headers.get(key)
            if c and key not in formulas:
                ws.cell(r, c).value = val
        for key, f in formulas.items():
            col_letter = get_column_letter(headers[key])
            ws.cell(r, headers[key]).value = Translator(
                f, origin=f"{col_letter}{sm.DATA_START_ROW}"
            ).translate_formula(f"{col_letter}{r}")
    return len(records)


def build_snapshot(conn, template_path: Path, out_path: Path, project_code: Optional[str] = None) -> Dict[str, int]:
    template_path = Path(template_path)
    if not template_path.is_file():
        raise SnapshotError(f"서식 틀 엑셀을 찾을 수 없습니다: {template_path}")
    proj = project_repo.get_project(conn, project_code)
    if proj is None:
        raise SnapshotError(f"프로젝트를 찾을 수 없습니다: {project_code or '(활성 프로젝트 없음)'}")

    wb = openpyxl.load_workbook(template_path, data_only=False)
    stats: Dict[str, int] = {}
    try:
        # 공용 자산 (deprecated 제외, project_only는 현재 프로젝트 소속만 포함 + feature_override 합성)
        pid = proj["id"]
        assets = [dict(r) for r in conn.execute("SELECT * FROM asset WHERE status <> 'deprecated' ORDER BY COALESCE(sheet_row, 999999), code").fetchall()]
        valid = {a["code"]: a["valid_until"] for a in assets}
        stats["asset"] = _write_sheet(wb[sm.ASSET["sheet"]], assets, sm.ASSET["cols"], "sheet_row")

        feats = [
            dict(r) for r in conn.execute(
                "SELECT * FROM feature WHERE status IN ('verified', 'draft') "
                "OR (status = 'project_only' AND (origin_project_id IS NULL OR origin_project_id = ?)) "
                "ORDER BY COALESCE(sheet_row, 999999), code",
                (pid,),
            ).fetchall()
        ]
        # 사업별 문구 덮어쓰기(feature_override) 적용 (마스터 DB 원본은 무변경)
        try:
            ov_map = {r["feature_code"]: dict(r) for r in project_repo.list_overrides(conn, pid)}
        except Exception:
            ov_map = {}
        for f in feats:
            ov = ov_map.get(f["code"])
            if ov:
                for col in ("category_m", "key_message", "detail_body", "title_short", "body_short", "diagram_guide"):
                    if ov.get(col) is not None:
                        f[col] = ov[col]

        stats["feature"] = _write_sheet(
            wb[sm.FEATURE["sheet"]], feats, sm.FEATURE["cols"], "sheet_row",
            derived=lambda f: {"Valid_Until": valid.get(f["asset_code"]) if f.get("asset_code") else None},
        )

        pers = [dict(r) for r in conn.execute("SELECT * FROM personnel WHERE status <> 'deprecated' ORDER BY COALESCE(sheet_row, 999999), code").fetchall()]
        priv = {r["code"]: dict(r) for r in repo.fetch_all(conn, "personnel_private")}
        stats["personnel"] = _write_sheet(
            wb[sm.PERSONNEL["sheet"]], pers, sm.PERSONNEL["cols"], "sheet_row",
            private=priv, private_cols=sm.PERSONNEL["private_cols"],
        )

        refs = [dict(r) for r in conn.execute("SELECT * FROM reference_record WHERE status <> 'deprecated' ORDER BY COALESCE(sheet_row, 999999), code").fetchall()]
        stats["reference"] = _write_sheet(wb[sm.REFERENCE["sheet"]], refs, sm.REFERENCE["cols"], "sheet_row")

        # 프로젝트 범위
        reqs = [dict(r) for r in repo.fetch_all(conn, "requirement", {"project_id": pid}, order_by=["sort", "id"])]
        stats["requirement"] = _write_sheet(wb[sm.REQUIREMENT["sheet"]], reqs, sm.REQUIREMENT["cols"], "sort")

        items = project_repo.storyboard_items(conn, pid)

        def mapped_ids(slide: Dict) -> Dict[str, object]:
            seq_codes = []
            for it in items.get(slide["id"], []):
                code = it["feature_code"] or it["personnel_code"] or it["reference_code"] or it["req_code"]
                seq_codes.append((it["seq"], code))
            for u in json.loads(slide.get("unresolved_json") or "[]"):
                seq_codes.append((u["seq"], u["code"]))
            joined = sm.MAPPED_ID_JOINER.join(c for _, c in sorted(seq_codes))
            return {"Mapped_IDs": joined or None}

        slides = [dict(r) for r in repo.fetch_all(conn, "storyboard_slide", {"project_id": pid}, order_by=["sort", "id"])]
        stats["storyboard"] = _write_sheet(
            wb[sm.STORYBOARD["sheet"]], slides, sm.STORYBOARD["cols"], "sort", derived=mapped_ids,
        )

        cfg = project_repo.get_config(conn, pid)
        ws = wb[sm.CONFIG_SHEET]
        for key, row in sm.CONFIG_CELLS:
            if key == "Theme_Preset" and not ws.cell(row, 2).value:
                ws.cell(row, 2).value = "Theme_Preset (PPT 컬러 테마)"
            ws.cell(row, sm.CONFIG_VALUE_COL).value = cfg.get(key)

        # Phase 3b: 경쟁사 비교표 시트(경쟁사_비교) 동적 포함 (TABLE-COMPETITOR용)
        has_comp = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='competitor_point'"
        ).fetchone()
        if has_comp:
            from core.services import competitor_service
            comp_pts = competitor_service.list_points(conn)
            if comp_pts:
                if "경쟁사_비교" in wb.sheetnames:
                    del wb["경쟁사_비교"]
                cws = wb.create_sheet("경쟁사_비교")
                keys = ["Comp_Code", "Comp_Name", "Axis", "Topic", "Our_Pos", "Comp_Pos", "Advantage", "Diff_Logic", "Verified_At", "Is_Stale"]
                labels = ["경쟁사코드", "경쟁사명", "역량축", "비교항목", "당사강점", "경쟁사현황", "우열", "차별화논리", "확인일", "노후여부"]
                for ci, k in enumerate(keys, 1):
                    cws.cell(3, ci).value = k
                    cws.cell(4, ci).value = labels[ci - 1]
                for ri, pt in enumerate(comp_pts, 5):
                    vals = [
                        pt["competitor_code"], pt["competitor_name"], pt["capability_axis"], pt["topic"],
                        pt["our_position"], pt["comp_position"], pt["advantage"], pt["diff_logic"],
                        pt["verified_at"], "Y" if pt["is_stale"] else "N",
                    ]
                    for ci, v in enumerate(vals, 1):
                        cws.cell(ri, ci).value = v
                stats["competitor_points"] = len(comp_pts)

        out_path = Path(out_path)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        wb.save(out_path)
    finally:
        wb.close()
    stats["project"] = proj["code"]
    return stats
