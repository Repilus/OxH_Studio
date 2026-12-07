# -*- coding: utf-8 -*-
"""
core/services/storyboard_design_service.py — 빌드 전 스토리보드 설계·레이아웃 검증 & 추천 엔진 (Phase 3a, Gate 3)

설계 원칙:
- 100% 결정론적 · 오프라인 동작 (외부 AI 없이 빌드 전에 설계 결함 사전 차단)
- RFP 요구사항 커버리지(%) + 슬라이드별 분할수/이미지/만료인증/시각밀도 점검 + 최적 레이아웃 자동 추천
"""
from __future__ import annotations

import datetime as _dt
import json
import re
import sqlite3
from pathlib import Path
from typing import Dict, List, Optional, Set, Tuple

from core import db as coredb
from core.repositories import base as repo
from core.repositories import project_repo
from core.validators.save_validator import parse_date_strict

BENTO_SLOTS = {
    "BENTO-1-ARCH": 1,
    "BENTO-1-DETAIL": 1,
    "BENTO-2-SPLIT": 2,
    "BENTO-3-SPLIT": 3,
    "BENTO-6-GRID": 6,
}
TABLE_LAYOUTS = ("TABLE-COMPLIANCE", "TABLE-HR", "TABLE-REF", "TABLE-COMPETITOR")
ALL_VALID_LAYOUTS = tuple(BENTO_SLOTS.keys()) + TABLE_LAYOUTS
IMAGE_TYPES = ("DIAG", "UI", "CERT")
IMAGE_EXTS = (".png", ".jpg", ".jpeg", ".webp")
_REQ_SPLIT_RE = re.compile(r"[,;\s/|]+")


def _extract_req_tokens(raw: Optional[str]) -> List[str]:
    if not raw:
        return []
    return [t.strip().upper() for t in _REQ_SPLIT_RE.split(str(raw).strip()) if t.strip()]


def _recommend_layout(
    cur_layout: str,
    codes: List[str],
    feat_map: Dict[str, Dict],
) -> Tuple[str, str]:
    """매핑된 코드 유형·개수·이미지 유형을 기반으로 최적 레이아웃과 사유를 결정론적으로 추천합니다."""
    if cur_layout == "TABLE-COMPLIANCE":
        return "TABLE-COMPLIANCE", "요구사항 조견표 자동 생성 레이아웃"
    if not codes:
        return cur_layout or "BENTO-1-DETAIL", "매핑 코드 없음"

    if all(c.startswith("HR-") for c in codes):
        return "TABLE-HR", f"투입 인력 {len(codes)}명 → 인력 표 레이아웃 권장"
    if all(c.startswith("REF-") for c in codes):
        return "TABLE-REF", f"수행 실적 {len(codes)}건 → 실적 표 레이아웃 권장"
    if all(c.startswith("COMP-") for c in codes):
        return "TABLE-COMPETITOR", f"경쟁사 {len(codes)}곳 → 경쟁사 비교표 레이아웃 권장"

    n = len(codes)
    if n == 1:
        f = feat_map.get(codes[0])
        at = (f.get("asset_type") or "").upper() if f else ""
        if at in ("DIAG", "CERT"):
            return "BENTO-1-ARCH", f"단일 기능({at} 도식/인증 강조) → BENTO-1-ARCH 권장"
        return "BENTO-1-DETAIL", "단일 기능 상세 설명 → BENTO-1-DETAIL 권장"
    if n == 2:
        return "BENTO-2-SPLIT", "2개 기능 병렬 비교 → BENTO-2-SPLIT 권장"
    if n == 3:
        return "BENTO-3-SPLIT", "3개 핵심 기능 요약 → BENTO-3-SPLIT 권장"
    if 4 <= n <= 6:
        return "BENTO-6-GRID", f"{n}개 다수 기능 그리드 → BENTO-6-GRID 권장"
    return "BENTO-6-GRID", f"매핑 {n}건 과다(6건 이하로 슬라이드 분할 권장)"


def check_storyboard_design(
    conn: sqlite3.Connection,
    project_code: Optional[str] = None,
    auto_images_dir: Optional[Path] = None,
) -> Dict:
    proj = project_repo.get_project(conn, project_code)
    if proj is None:
        raise ValueError(f"활성 프로젝트가 없습니다: {project_code or ''}")
    pid = proj["id"]
    today = _dt.date.today()

    # 기능·자산(만료일) 캐시
    feat_map: Dict[str, Dict] = {
        r["code"].upper(): dict(r)
        for r in conn.execute(
            "SELECT code, category_m, asset_type, asset_code, title_short, body_short, detail_body, status "
            "FROM feature WHERE status <> 'deprecated'"
        ).fetchall()
    }
    asset_valid: Dict[str, Optional[str]] = {
        r["code"].upper(): r["valid_until"]
        for r in conn.execute("SELECT code, valid_until FROM asset").fetchall()
    }

    # RFP 요구사항 전체
    req_rows = conn.execute(
        "SELECT req_code, category, req_name FROM requirement WHERE project_id = ? ORDER BY COALESCE(sort, 999999), id",
        (pid,),
    ).fetchall()
    all_req_codes = [r["req_code"].upper() for r in req_rows]
    req_info = {r["req_code"].upper(): dict(r) for r in req_rows}
    covered_reqs: Set[str] = set()

    # 스토리보드 슬라이드 & 아이템
    slides = conn.execute(
        "SELECT * FROM storyboard_slide WHERE project_id = ? ORDER BY COALESCE(sort, 999999), id",
        (pid,),
    ).fetchall()
    items_by_slide = project_repo.storyboard_items(conn, pid)

    slide_reports: List[Dict] = []
    err_cnt = 0
    warn_cnt = 0
    rec_change_cnt = 0

    for s in slides:
        layout = (s["layout_code"] or "").strip().upper()
        for rc in _extract_req_tokens(s["rfp_req_ref"]):
            if rc in req_info:
                covered_reqs.add(rc)

        raw_items = items_by_slide.get(s["id"], [])
        codes: List[str] = []
        for it in raw_items:
            c = it["feature_code"] or it["personnel_code"] or it["reference_code"] or it["req_code"]
            if c:
                codes.append(c.upper())
        unresolved = []
        try:
            for u in json.loads(s["unresolved_json"] or "[]"):
                uc = (u.get("code") or "").strip().upper()
                if uc:
                    codes.append(uc)
                    if not uc.startswith("COMP-"):
                        unresolved.append(uc)
        except Exception:
            pass

        issues: List[Dict] = []

        if layout not in ALL_VALID_LAYOUTS:
            issues.append({"level": "error", "msg": f"알 수 없는 레이아웃 코드: '{layout or '(비어있음)'}'"})

        if layout in BENTO_SLOTS:
            expected = BENTO_SLOTS[layout]
            if len(codes) != expected:
                issues.append({"level": "error", "msg": f"분할수 불일치: {layout}는 {expected}개 필요, 현재 {len(codes)}개 매핑됨"})
        elif layout in ("TABLE-HR", "TABLE-REF", "TABLE-COMPETITOR") and not codes:
            issues.append({"level": "error", "msg": f"{layout} 레이아웃에 매핑된 코드가 없습니다."})

        if unresolved:
            issues.append({"level": "error", "msg": f"DB에 없는 미등록 코드: {', '.join(unresolved)}"})

        # 기능별 이미지·만료인증·밀도 점검
        missing_imgs: List[str] = []
        expired_certs: List[str] = []
        dense_feats: List[str] = []
        has_visual = False

        for c in codes:
            f = feat_map.get(c)
            if not f:
                continue
            at = (f.get("asset_type") or "").upper()
            ac = (f.get("asset_code") or "").upper()
            if at in IMAGE_TYPES and ac:
                has_visual = True
                if auto_images_dir and not any((auto_images_dir / at / f"{ac}{ext}").is_file() for ext in IMAGE_EXTS):
                    missing_imgs.append(f"{c}({at}/{ac})")
                vu = asset_valid.get(ac)
                if vu:
                    vdt, ok = parse_date_strict(vu)
                    if ok and vdt and vdt < today:
                        expired_certs.append(f"{c}({ac}, {vu} 만료)")
            if layout in ("BENTO-3-SPLIT", "BENTO-6-GRID"):
                ts = (f.get("title_short") or "").strip()
                bs = (f.get("body_short") or "").strip()
                if not ts or len(bs) > 130:
                    dense_feats.append(c)

        if missing_imgs:
            issues.append({"level": "warn", "msg": f"누락 이미지 {len(missing_imgs)}건: {', '.join(missing_imgs[:3])}"})
        if expired_certs:
            issues.append({"level": "warn", "msg": f"만료된 인증 자산 포함: {', '.join(expired_certs)}"})
        if layout == "BENTO-1-ARCH" and codes and not has_visual:
            issues.append({"level": "warn", "msg": "BENTO-1-ARCH(아키텍처 강조)인데 연결된 도식/이미지 자산이 없습니다."})
        if dense_feats:
            issues.append({"level": "warn", "msg": f"고밀도 레이아웃 텍스트 넘침 주의: {', '.join(dense_feats[:3])}"})

        rec_layout, rec_reason = _recommend_layout(layout, codes, feat_map)
        needs_change = rec_layout != layout and layout != "TABLE-COMPLIANCE"
        if needs_change:
            rec_change_cnt += 1

        has_err = any(i["level"] == "error" for i in issues)
        has_warn = any(i["level"] == "warn" for i in issues)
        status = "error" if has_err else ("warn" if has_warn else "ok")
        if has_err:
            err_cnt += 1
        elif has_warn:
            warn_cnt += 1

        slide_reports.append({
            "slide_no": s["slide_no"],
            "section_path": s["section_path"] or "",
            "slide_title": s["slide_title"] or "",
            "layout_code": layout,
            "mapped_codes": codes,
            "mapped_count": len(codes),
            "status": status,
            "issues": issues,
            "recommended_layout": rec_layout,
            "recommend_reason": rec_reason,
            "needs_layout_change": needs_change,
            "wireframe_slots": BENTO_SLOTS.get(layout, 0),
        })

    unmapped_reqs = [req_info[rc] for rc in all_req_codes if rc not in covered_reqs]
    cov_pct = round((len(covered_reqs) / len(all_req_codes)) * 100, 1) if all_req_codes else 100.0

    return {
        "project_code": proj["code"],
        "project_name": proj["name"],
        "summary": {
            "total_slides": len(slide_reports),
            "ok_slides": len(slide_reports) - err_cnt - warn_cnt,
            "warn_slides": warn_cnt,
            "error_slides": err_cnt,
            "recommended_changes": rec_change_cnt,
            "total_reqs": len(all_req_codes),
            "covered_reqs": len(covered_reqs),
            "coverage_pct": cov_pct,
        },
        "unmapped_requirements": unmapped_reqs,
        "slides": slide_reports,
    }


def apply_recommended_layout(
    conn: sqlite3.Connection,
    slide_no: str,
    layout_code: str,
    project_code: Optional[str] = None,
    actor: str = "web",
) -> Dict:
    proj = project_repo.get_project(conn, project_code)
    if proj is None:
        raise ValueError("활성 프로젝트가 없습니다.")
    clean_layout = (layout_code or "").strip().upper()
    if clean_layout not in ALL_VALID_LAYOUTS:
        raise ValueError(f"허용되지 않는 레이아웃 코드입니다: {clean_layout}")

    sn = (slide_no or "").strip()
    row = conn.execute(
        "SELECT id, layout_code FROM storyboard_slide WHERE project_id = ? AND slide_no = ?",
        (proj["id"], sn),
    ).fetchone()
    if row is None:
        raise KeyError(f"슬라이드를 찾을 수 없습니다: {sn}")

    now = coredb.now_iso()
    with coredb.transaction(conn):
        conn.execute(
            "UPDATE storyboard_slide SET layout_code = ? WHERE id = ?",
            (clean_layout, row["id"]),
        )
        repo.write_audit(
            conn, now, "web", "storyboard_slide", "apply_layout",
            entity_code=f"{proj['code']}:{sn}", old_value=row["layout_code"], new_value=clean_layout, actor=actor,
        )
    return {"status": "saved", "slide_no": sn, "layout_code": clean_layout}
