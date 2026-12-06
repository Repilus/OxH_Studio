# -*- coding: utf-8 -*-
"""
core/services/competitor_service.py — 경쟁사 분석 및 차별화 비교 매트릭스 서비스 (Phase 2b)

설계 원칙:
- 경쟁사 백과사전화 금지: 당사 핵심 역량 축(capability_axis) 기준의 경량 비교 포인트 관리
- 데이터 노후화 통제: verified_at(확인일), source_type(출처), confidence(확정/추정) 필수 검증 + 180일(6개월) 경과 시 자동 경고
- 100% 로컬·결정론적 비교표(TSV/Markdown) & 현재 사업 RFP 연계 추천 생성
- 루트 1(채팅창 AI 프롬프트 복사)과 루트 2(향후 Phase 2c 로컬 MCP 호출) 모두 동일 함수 재사용
"""
from __future__ import annotations

import datetime as _dt
import json
import re
import sqlite3
from typing import Dict, List, Optional, Set, Tuple

from core import db as coredb
from core.repositories import base as repo
from core.repositories import project_repo
from core.services import rfp_judge_service
from core.validators.save_validator import parse_date_strict

STALE_DAYS = 180

RECOMMENDED_AXES = [
    "망연계 아키텍처",
    "CDR·악성코드 무해화",
    "인증·컴플라이언스",
    "성능·안정성",
    "운영·관리 편의성",
    "유지보수·도입유연성",
]

VALID_SOURCE_TYPES = ("공개규격서", "조달청", "BMT·POC", "영업제보", "고객미팅", "기타")
VALID_CONFIDENCE = ("확정", "추정")
VALID_ADVANTAGE = ("우위", "동등", "열위")


def _parse_feature_codes(raw: Optional[str]) -> List[str]:
    if not raw:
        return []
    out: List[str] = []
    seen: Set[str] = set()
    for part in re.split(r"[,;\s]+", str(raw).strip()):
        c = part.strip().upper()
        if c and c not in seen:
            seen.add(c)
            out.append(c)
    return out


def _staleness(verified_at: Optional[str], today: Optional[_dt.date] = None) -> Tuple[bool, Optional[int]]:
    t = today or _dt.date.today()
    vdt, ok = parse_date_strict(verified_at or "")
    if not ok or vdt is None:
        return True, None
    days = (t - vdt).days
    return days > STALE_DAYS, days


def _next_competitor_code(conn: sqlite3.Connection) -> str:
    rows = conn.execute("SELECT code FROM competitor").fetchall()
    max_n = 0
    for r in rows:
        m = re.match(r"^COMP-(\d+)$", (r["code"] or "").strip().upper())
        if m:
            max_n = max(max_n, int(m.group(1)))
    return f"COMP-{max_n + 1:03d}"


def list_competitors(conn: sqlite3.Connection, include_deprecated: bool = False) -> List[Dict]:
    today = _dt.date.today()
    sql = "SELECT * FROM competitor"
    if not include_deprecated:
        sql += " WHERE status <> 'deprecated'"
    sql += " ORDER BY code"
    comps = conn.execute(sql).fetchall()

    pts = conn.execute(
        "SELECT competitor_id, advantage, verified_at FROM competitor_point WHERE status <> 'deprecated'"
    ).fetchall()
    stats: Dict[int, Dict] = {}
    for p in pts:
        cid = p["competitor_id"]
        st = stats.setdefault(cid, {"total": 0, "stale": 0, "우위": 0, "동등": 0, "열위": 0})
        st["total"] += 1
        adv = p["advantage"] or "우위"
        if adv in st:
            st[adv] += 1
        is_stale, _ = _staleness(p["verified_at"], today)
        if is_stale:
            st["stale"] += 1

    out: List[Dict] = []
    for c in comps:
        st = stats.get(c["id"], {"total": 0, "stale": 0, "우위": 0, "동등": 0, "열위": 0})
        out.append({
            "id": c["id"],
            "code": c["code"],
            "name": c["name"],
            "product_name": c["product_name"] or "",
            "segment": c["segment"] or "",
            "summary": c["summary"] or "",
            "status": c["status"],
            "updated_at": c["updated_at"],
            "point_count": st["total"],
            "stale_count": st["stale"],
            "advantage_counts": {"우위": st["우위"], "동등": st["동등"], "열위": st["열위"]},
        })
    return out


def upsert_competitor(
    conn: sqlite3.Connection,
    name: str,
    code: Optional[str] = None,
    product_name: str = "",
    segment: str = "",
    summary: str = "",
    status: str = "active",
    actor: str = "web",
) -> Dict:
    clean_name = (name or "").strip()
    if not clean_name:
        raise ValueError("경쟁사명(name)은 필수입니다.")
    clean_code = (code or "").strip().upper() or _next_competitor_code(conn)
    clean_status = (status or "active").strip()
    if clean_status not in ("active", "deprecated"):
        raise ValueError("status는 active 또는 deprecated만 허용됩니다.")
    now = coredb.now_iso()

    existing = conn.execute("SELECT id FROM competitor WHERE code = ?", (clean_code,)).fetchone()
    with coredb.transaction(conn):
        if existing:
            conn.execute(
                "UPDATE competitor SET name=?, product_name=?, segment=?, summary=?, status=?, updated_at=?, updated_by=? WHERE code=?",
                (clean_name, (product_name or "").strip(), (segment or "").strip(), (summary or "").strip(),
                 clean_status, now, actor, clean_code),
            )
            action = "update"
        else:
            conn.execute(
                "INSERT INTO competitor (code, name, product_name, segment, summary, status, updated_at, updated_by) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (clean_code, clean_name, (product_name or "").strip(), (segment or "").strip(),
                 (summary or "").strip(), clean_status, now, actor),
            )
            action = "create"
        repo.write_audit(conn, now, "web", "competitor", action, entity_code=clean_code, new_value=clean_name, actor=actor)
    return {"status": "saved", "code": clean_code, "name": clean_name, "action": action}


def delete_competitor(conn: sqlite3.Connection, code: str, hard: bool = False, actor: str = "web") -> Dict:
    clean_code = (code or "").strip().upper()
    row = conn.execute("SELECT id, name FROM competitor WHERE code = ?", (clean_code,)).fetchone()
    if row is None:
        raise KeyError(f"경쟁사를 찾을 수 없습니다: {clean_code}")
    now = coredb.now_iso()
    with coredb.transaction(conn):
        if hard:
            conn.execute("DELETE FROM competitor WHERE id = ?", (row["id"],))
        else:
            conn.execute(
                "UPDATE competitor SET status = 'deprecated', updated_at = ?, updated_by = ? WHERE id = ?",
                (now, actor, row["id"]),
            )
        repo.write_audit(
            conn, now, "web", "competitor", "delete" if hard else "deprecate",
            entity_code=clean_code, old_value=row["name"], actor=actor,
        )
    return {"status": "deleted", "code": clean_code}


def list_points(
    conn: sqlite3.Connection,
    competitor_code: Optional[str] = None,
    capability_axis: Optional[str] = None,
    advantage: Optional[str] = None,
    stale_only: bool = False,
) -> List[Dict]:
    today = _dt.date.today()
    sql = (
        "SELECT p.*, c.code AS competitor_code, c.name AS competitor_name, c.product_name AS competitor_product "
        "FROM competitor_point p "
        "JOIN competitor c ON c.id = p.competitor_id "
        "WHERE p.status <> 'deprecated' AND c.status <> 'deprecated'"
    )
    params: List = []
    if competitor_code:
        sql += " AND c.code = ?"
        params.append(competitor_code.strip().upper())
    if capability_axis:
        sql += " AND p.capability_axis = ?"
        params.append(capability_axis.strip())
    if advantage:
        sql += " AND p.advantage = ?"
        params.append(advantage.strip())
    sql += " ORDER BY p.capability_axis, p.topic, c.code, p.id"

    rows = conn.execute(sql, params).fetchall()
    out: List[Dict] = []
    for r in rows:
        is_stale, days = _staleness(r["verified_at"], today)
        if stale_only and not is_stale:
            continue
        out.append({
            "id": r["id"],
            "competitor_code": r["competitor_code"],
            "competitor_name": r["competitor_name"],
            "competitor_product": r["competitor_product"] or "",
            "capability_axis": r["capability_axis"],
            "topic": r["topic"],
            "our_position": r["our_position"] or "",
            "comp_position": r["comp_position"] or "",
            "advantage": r["advantage"],
            "diff_logic": r["diff_logic"] or "",
            "counter_script": r["counter_script"] or "",
            "linked_feature_codes": _parse_feature_codes(r["linked_feature_codes"]),
            "linked_feature_codes_raw": r["linked_feature_codes"] or "",
            "verified_at": r["verified_at"],
            "source_type": r["source_type"],
            "source_detail": r["source_detail"] or "",
            "confidence": r["confidence"],
            "is_stale": is_stale,
            "days_since_verified": days,
            "updated_at": r["updated_at"],
        })
    return out


def upsert_point(
    conn: sqlite3.Connection,
    competitor_code: str,
    capability_axis: str,
    topic: str,
    our_position: str = "",
    comp_position: str = "",
    advantage: str = "우위",
    diff_logic: str = "",
    counter_script: str = "",
    verified_at: str = "",
    source_type: str = "",
    confidence: str = "",
    source_detail: str = "",
    linked_feature_codes: str = "",
    point_id: Optional[int] = None,
    actor: str = "web",
) -> Dict:
    cc = (competitor_code or "").strip().upper()
    comp = conn.execute("SELECT id, name FROM competitor WHERE code = ? AND status <> 'deprecated'", (cc,)).fetchone()
    if comp is None:
        raise ValueError(f"유효한 경쟁사 코드가 아닙니다: {cc}")

    axis = (capability_axis or "").strip()
    top = (topic or "").strip()
    if not axis:
        raise ValueError("역량 축(capability_axis)은 필수입니다.")
    if not top:
        raise ValueError("비교 항목(topic)은 필수입니다.")

    adv = (advantage or "우위").strip()
    if adv not in VALID_ADVANTAGE:
        raise ValueError(f"우열 판정(advantage)은 {VALID_ADVANTAGE} 중 하나여야 합니다.")

    ver = (verified_at or "").strip()
    vdt, ok = parse_date_strict(ver)
    if not ok or vdt is None:
        raise ValueError("확인일(verified_at)은 YYYY-MM-DD 형식의 필수 항목입니다.")
    ver_norm = vdt.strftime("%Y-%m-%d")

    src = (source_type or "").strip()
    if src not in VALID_SOURCE_TYPES:
        raise ValueError(f"출처 구분(source_type)은 {VALID_SOURCE_TYPES} 중 하나여야 합니다.")

    conf = (confidence or "").strip()
    if conf not in VALID_CONFIDENCE:
        raise ValueError(f"확정 여부(confidence)는 {VALID_CONFIDENCE} 중 하나여야 합니다.")

    feat_list = _parse_feature_codes(linked_feature_codes)
    warnings: List[str] = []
    if feat_list:
        placeholders = ",".join("?" for _ in feat_list)
        existing_feats = {
            r["code"] for r in conn.execute(
                f"SELECT code FROM feature WHERE code IN ({placeholders}) AND status <> 'deprecated'", feat_list
            ).fetchall()
        }
        missing_feats = [f for f in feat_list if f not in existing_feats]
        if missing_feats:
            warnings.append(f"마스터 기능 DB에 없는 코드가 포함되어 있습니다: {', '.join(missing_feats)}")
    feat_raw = ",".join(feat_list)

    now = coredb.now_iso()
    with coredb.transaction(conn):
        if point_id:
            row = conn.execute("SELECT id FROM competitor_point WHERE id = ?", (int(point_id),)).fetchone()
            if row is None:
                raise KeyError(f"비교 포인트를 찾을 수 없습니다: {point_id}")
            conn.execute(
                """
                UPDATE competitor_point SET
                  competitor_id=?, capability_axis=?, topic=?, our_position=?, comp_position=?,
                  advantage=?, diff_logic=?, counter_script=?, linked_feature_codes=?,
                  verified_at=?, source_type=?, source_detail=?, confidence=?, updated_at=?, updated_by=?
                WHERE id=?
                """,
                (
                    comp["id"], axis, top, (our_position or "").strip(), (comp_position or "").strip(),
                    adv, (diff_logic or "").strip(), (counter_script or "").strip(), feat_raw,
                    ver_norm, src, (source_detail or "").strip(), conf, now, actor, int(point_id),
                ),
            )
            saved_id = int(point_id)
            action = "update"
        else:
            cur = conn.execute(
                """
                INSERT INTO competitor_point (
                  competitor_id, capability_axis, topic, our_position, comp_position,
                  advantage, diff_logic, counter_script, linked_feature_codes,
                  verified_at, source_type, source_detail, confidence, status, updated_at, updated_by
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'active', ?, ?)
                """,
                (
                    comp["id"], axis, top, (our_position or "").strip(), (comp_position or "").strip(),
                    adv, (diff_logic or "").strip(), (counter_script or "").strip(), feat_raw,
                    ver_norm, src, (source_detail or "").strip(), conf, now, actor,
                ),
            )
            saved_id = int(cur.lastrowid)
            action = "create"
        repo.write_audit(
            conn, now, "web", "competitor_point", action,
            entity_code=f"{cc}:{saved_id}", new_value=f"{axis}/{top} ({adv})", actor=actor,
        )

    is_stale, days = _staleness(ver_norm)
    if is_stale:
        warnings.append(f"확인일이 {days}일 경과하여 재확인 필요(180일 초과) 상태입니다.")
    return {"status": "saved", "id": saved_id, "competitor_code": cc, "is_stale": is_stale, "warnings": warnings}


def delete_point(conn: sqlite3.Connection, point_id: int, actor: str = "web") -> Dict:
    row = conn.execute("SELECT id, topic FROM competitor_point WHERE id = ?", (int(point_id),)).fetchone()
    if row is None:
        raise KeyError(f"비교 포인트를 찾을 수 없습니다: {point_id}")
    now = coredb.now_iso()
    with coredb.transaction(conn):
        conn.execute("DELETE FROM competitor_point WHERE id = ?", (int(point_id),))
        repo.write_audit(conn, now, "web", "competitor_point", "delete", entity_code=str(point_id), old_value=row["topic"], actor=actor)
    return {"status": "deleted", "id": int(point_id)}


def get_stale_points(conn: sqlite3.Connection) -> List[Dict]:
    """자산 건강도(health_service) 연동용: 180일 경과 또는 확인일 오류 비교 포인트 목록."""
    return list_points(conn, stale_only=True)


def _clean_cell(text: str) -> str:
    return re.sub(r"[\t\r\n]+", " ", (text or "").strip())


def build_comparison_matrix(
    conn: sqlite3.Connection,
    competitor_codes: Optional[List[str]] = None,
    capability_axis: Optional[str] = None,
    project_code: Optional[str] = None,
) -> Dict:
    all_comps = list_competitors(conn)
    if competitor_codes:
        want = [c.strip().upper() for c in competitor_codes if str(c).strip()]
        selected_comps = [c for c in all_comps if c["code"] in want]
    else:
        selected_comps = all_comps[:3]

    sel_codes = [c["code"] for c in selected_comps]
    all_pts = list_points(conn, capability_axis=capability_axis)
    filtered_pts = [p for p in all_pts if p["competitor_code"] in sel_codes]

    grouped: Dict[Tuple[str, str], Dict] = {}
    axes_seen: List[str] = []
    for p in filtered_pts:
        ax = p["capability_axis"]
        if ax not in axes_seen:
            axes_seen.append(ax)
        key = (ax, p["topic"])
        row = grouped.setdefault(key, {
            "capability_axis": ax,
            "topic": p["topic"],
            "our_position": p["our_position"],
            "linked_feature_codes": [],
            "cells": {},
        })
        if not row["our_position"] and p["our_position"]:
            row["our_position"] = p["our_position"]
        for fc in p["linked_feature_codes"]:
            if fc not in row["linked_feature_codes"]:
                row["linked_feature_codes"].append(fc)
        row["cells"][p["competitor_code"]] = {
            "point_id": p["id"],
            "comp_position": p["comp_position"],
            "advantage": p["advantage"],
            "diff_logic": p["diff_logic"],
            "counter_script": p["counter_script"],
            "verified_at": p["verified_at"],
            "source_type": p["source_type"],
            "source_detail": p["source_detail"],
            "confidence": p["confidence"],
            "is_stale": p["is_stale"],
            "days_since_verified": p["days_since_verified"],
        }

    rows = list(grouped.values())

    # TSV 생성 (엑셀·PPT 바로 붙여넣기용)
    tsv_headers = ["역량 축", "비교 항목", "당사 강점"]
    for c in selected_comps:
        label = f"{c['name']}({c['product_name']})" if c["product_name"] else c["name"]
        tsv_headers.append(f"{label} 현황")
        tsv_headers.append(f"대 {c['name']} 차별화 논리")
    tsv_headers.append("연결 기능 ID")
    tsv_lines = ["\t".join(tsv_headers)]

    md_headers = ["역량 축", "비교 항목", "당사 강점"] + [c["name"] for c in selected_comps] + ["차별화 포인트"]
    md_lines = [
        "| " + " | ".join(md_headers) + " |",
        "| " + " | ".join(["---"] * len(md_headers)) + " |",
    ]

    for r in rows:
        tsv_row = [_clean_cell(r["capability_axis"]), _clean_cell(r["topic"]), _clean_cell(r["our_position"])]
        md_row = [_clean_cell(r["capability_axis"]), _clean_cell(r["topic"]), _clean_cell(r["our_position"])]
        diffs_for_md: List[str] = []
        for c in selected_comps:
            cell = r["cells"].get(c["code"])
            if cell:
                stale_tag = " [재확인필요]" if cell["is_stale"] else ""
                tsv_row.append(_clean_cell(f"[{cell['advantage']}] {cell['comp_position']}{stale_tag}"))
                tsv_row.append(_clean_cell(cell["diff_logic"]))
                md_row.append(_clean_cell(f"**{cell['advantage']}** · {cell['comp_position']}{stale_tag}"))
                if cell["diff_logic"]:
                    diffs_for_md.append(f"{c['name']}: {cell['diff_logic']}")
            else:
                tsv_row.extend(["-", "-"])
                md_row.append("-")
        tsv_row.append(", ".join(r["linked_feature_codes"]))
        tsv_lines.append("\t".join(tsv_row))
        md_row.append(_clean_cell(" / ".join(diffs_for_md) or "-"))
        md_lines.append("| " + " | ".join(md_row) + " |")

    adv_counts = {"우위": 0, "동등": 0, "열위": 0}
    stale_cnt = 0
    for p in filtered_pts:
        if p["advantage"] in adv_counts:
            adv_counts[p["advantage"]] += 1
        if p["is_stale"]:
            stale_cnt += 1

    ai_prompt = build_diff_ai_prompt(conn, selected_comps, rows, project_code=project_code)

    return {
        "competitors": selected_comps,
        "axes": axes_seen,
        "rows": rows,
        "summary": {
            "competitor_count": len(selected_comps),
            "row_count": len(rows),
            "point_count": len(filtered_pts),
            "stale_count": stale_cnt,
            "advantage_counts": adv_counts,
        },
        "tsv": "\n".join(tsv_lines),
        "markdown": "\n".join(md_lines),
        "ai_prompt": ai_prompt,
    }


def build_diff_ai_prompt(
    conn: sqlite3.Connection,
    selected_comps: List[Dict],
    rows: List[Dict],
    project_code: Optional[str] = None,
) -> str:
    if not rows:
        return "선택된 경쟁사 비교 포인트가 없습니다. 먼저 경쟁사와 비교 항목을 등록해 주세요."
    proj = project_repo.get_project(conn, project_code)
    proj_line = f"{proj['code']} ({proj['name']})" if proj else "현재 입찰 사업"
    comp_names = ", ".join(c["name"] for c in selected_comps)

    lines = [
        f"당신은 B2B 보안 솔루션 제안 전략 컨설턴트입니다. 아래는 '{proj_line}' 입찰에서 예상 경쟁사({comp_names}) 대비 당사의 검증된 비교 매트릭스입니다.",
        "사실에 없는 스펙을 지어내지 말고, 아래 근거만 활용하여 제안서 [경쟁사 대비 차별화 전략] 장표에 들어갈 핵심 메시지 3가지와 평가위원 질의응답(Q&A) 예상 방어 논리를 작성해 주세요.",
        "",
        "## 검증된 경쟁사 비교 매트릭스",
    ]
    for idx, r in enumerate(rows, 1):
        lines.append(f"{idx}. [{r['capability_axis']}] {r['topic']}")
        lines.append(f"   - 당사 강점: {r['our_position'] or '-'}")
        if r["linked_feature_codes"]:
            lines.append(f"   - 근거 기능 ID: {', '.join(r['linked_feature_codes'])}")
        for c in selected_comps:
            cell = r["cells"].get(c["code"])
            if not cell:
                continue
            warn = " (⚠️ 6개월 경과 재확인 필요)" if cell["is_stale"] else ""
            lines.append(
                f"   - vs {c['name']} [{cell['advantage']} / {cell['confidence']} / {cell['source_type']} {cell['verified_at']}{warn}]: "
                f"{cell['comp_position'] or '-'} | 차별화: {cell['diff_logic'] or '-'}"
            )
            if cell["counter_script"]:
                lines.append(f"     · 방어 멘트: {cell['counter_script']}")
    lines.extend([
        "",
        "## 출력 형식",
        "1. 핵심 차별화 메시지 3줄 (평가위원 관점, 정량/인증/아키텍처 근거 우선)",
        "2. PPT 비교표 요약 문구 (항목당 1줄 이내)",
        "3. 경쟁사 공격 예상 포인트별 방어 답변 (Q&A 형식)",
    ])
    return "\n".join(lines)


def recommend_for_project(
    conn: sqlite3.Connection,
    project_code: Optional[str] = None,
    competitor_codes: Optional[List[str]] = None,
    limit: int = 12,
) -> Dict:
    """현재 활성 사업의 RFP 요구사항·1차 판단 기능 ID를 기반으로 강조할 차별화 포인트를 결정론적으로 추천합니다."""
    proj = project_repo.get_project(conn, project_code)
    if proj is None:
        raise ValueError(f"활성 프로젝트가 없습니다: {project_code or ''}")

    syn_map = rfp_judge_service.load_synonym_map()
    reqs = conn.execute(
        "SELECT req_code, req_name, req_detail FROM requirement WHERE project_id = ? ORDER BY COALESCE(sort, 999999), id",
        (proj["id"],),
    ).fetchall()
    req_token_map: Dict[str, Set[str]] = {}
    for r in reqs:
        req_token_map[r["req_code"]] = rfp_judge_service.tokenize_and_expand(
            f"{r['req_name'] or ''} {r['req_detail'] or ''}", syn_map
        )

    # Phase 2a 판정 결과에서 연결된 기능 코드 수집
    judgments = conn.execute(
        "SELECT req_code, selected_feature_code, candidates_json FROM rfp_judgment WHERE project_id = ?",
        (proj["id"],),
    ).fetchall()
    feat_to_reqs: Dict[str, Set[str]] = {}
    for j in judgments:
        rc = j["req_code"]
        if j["selected_feature_code"]:
            feat_to_reqs.setdefault(j["selected_feature_code"].upper(), set()).add(rc)
        try:
            cands = json.loads(j["candidates_json"] or "[]")
            for c in cands[:2]:
                fc = (c.get("code") or "").upper()
                if fc:
                    feat_to_reqs.setdefault(fc, set()).add(rc)
        except Exception:
            pass

    pts = list_points(conn)
    if competitor_codes:
        want = {c.strip().upper() for c in competitor_codes if str(c).strip()}
        pts = [p for p in pts if p["competitor_code"] in want]

    ranked: List[Dict] = []
    for p in pts:
        score = 0.0
        matched_feats: List[str] = []
        matched_reqs: Set[str] = set()

        for fc in p["linked_feature_codes"]:
            if fc in feat_to_reqs:
                matched_feats.append(fc)
                matched_reqs.update(feat_to_reqs[fc])
                score += 3.0

        pt_tokens = rfp_judge_service.tokenize_and_expand(
            f"{p['capability_axis']} {p['topic']} {p['our_position']} {p['diff_logic']}", syn_map
        )
        kw_hits = 0
        if pt_tokens:
            for rc, rtoks in req_token_map.items():
                inter = pt_tokens & rtoks
                if len(inter) >= 2:
                    matched_reqs.add(rc)
                    kw_hits += len(inter)
        score += min(kw_hits * 0.35, 3.5)

        if score <= 0:
            continue

        if p["advantage"] == "우위":
            score += 0.5
        elif p["advantage"] == "열위":
            score -= 0.2
        if p["confidence"] == "확정":
            score += 0.3
        if p["is_stale"]:
            score -= 0.3

        reasons: List[str] = []
        if matched_feats:
            reasons.append(f"RFP 판정 기능 일치({', '.join(matched_feats)})")
        if kw_hits > 0:
            reasons.append(f"요구사항 키워드 연관({len(matched_reqs)}건)")
        if p["is_stale"]:
            reasons.append("6개월 경과 재확인 필요")

        ranked.append({
            **p,
            "recommend_score": round(score, 2),
            "matched_feature_codes": matched_feats,
            "matched_req_codes": sorted(matched_reqs)[:6],
            "recommend_reason": " · ".join(reasons),
        })

    ranked.sort(key=lambda x: (-x["recommend_score"], x["competitor_code"], x["id"]))
    return {
        "project_code": proj["code"],
        "project_name": proj["name"],
        "total_matched": len(ranked),
        "items": ranked[:limit],
    }


# ==============================================================================
# 로컬 AI(Gemma 등) / 엑셀 호환 일괄 추출 프롬프트 & TSV/Markdown 파서 (Phase 2b 보강)
# ==============================================================================
BULK_COLUMNS = [
    "역량축", "비교항목", "당사강점", "경쟁사현황", "우열",
    "차별화논리", "방어멘트", "연결기능ID", "출처구분", "확정여부",
]


def build_extract_prompt(competitor_name: str = "", product_name: str = "", today_str: Optional[str] = None) -> str:
    """로컬 SLM(Gemma 등)과 상용 AI 모두에서 포맷 깨짐을 최소화하는 경쟁사 비교 포인트 추출 프롬프트."""
    target = competitor_name.strip() or "대상 경쟁사"
    if product_name.strip():
        target = f"{target} ({product_name.strip()})"
    axes_str = " / ".join(RECOMMENDED_AXES)
    src_str = " / ".join(VALID_SOURCE_TYPES)
    return "\n".join([
        f"아래 붙여넣은 문서(경쟁사 브로슈어·조달청 규격서·BMT 메모)에서 '{target}'의 핵심 비교 포인트를 추출해 주세요.",
        "문서에 없는 사실은 절대 지어내지 말고, 불확실한 내용은 확정여부를 '추정'으로 표시하세요.",
        "",
        "## 출력 형식 (마크다운 표 또는 탭 구분 TSV — 아래 10개 컬럼 순서 고정)",
        "| 역량축 | 비교항목 | 당사강점 | 경쟁사현황 | 우열 | 차별화논리 | 방어멘트 | 연결기능ID | 출처구분 | 확정여부 |",
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |",
        "| CDR·악성코드 무해화 | 대용량 첨부파일 무해화 | 자체 고속 스트리밍 CDR | 외산 OEM 모듈 연동, 대용량 지연 | 우위 | 단일 벤더 기술지원 및 고속 처리 | BMT 실측 결과 기준 답변 | SG-FILE-001 | 공개규격서 | 확정 |",
        "",
        "## 작성 규칙",
        f"- 역량축 권장값: {axes_str} (필요 시 짧은 새 이름 사용 가능)",
        "- 우열: 반드시 '우위', '동등', '열위' 중 하나만 기재",
        f"- 출처구분: 반드시 {src_str} 중 하나만 기재",
        "- 확정여부: 문서에 명시된 사실은 '확정', 간접 정황은 '추정'",
        "- 연결기능ID: 모르면 비워두거나 '-'로 기재",
        "- 설명 문장 없이 표만 출력하세요.",
        "",
        "---",
        "[여기에 경쟁사 규격서·브로슈어·BMT 메모 텍스트를 붙여넣으세요]",
    ])


def _split_row_cells(line: str) -> List[str]:
    """TSV(탭) 또는 Markdown 표(| ... |) 한 줄을 셀 리스트로 분리합니다."""
    s = line.strip()
    if "\t" in s:
        return [c.strip() for c in s.split("\t")]
    if "|" in s:
        if s.startswith("|"):
            s = s[1:]
        if s.endswith("|"):
            s = s[:-1]
        return [c.strip() for c in s.split("|")]
    return [s]


def _is_separator_or_header(cells: List[str]) -> bool:
    joined = "".join(cells).replace(" ", "")
    if not joined:
        return True
    if all(re.fullmatch(r":?-{2,}:?", c.strip()) for c in cells if c.strip()):
        return True
    first = cells[0].replace(" ", "") if cells else ""
    second = cells[1].replace(" ", "") if len(cells) > 1 else ""
    if first in ("역량축", "역량", "capability_axis") and second in ("비교항목", "항목", "topic"):
        return True
    return False


def parse_bulk_points_text(
    raw_text: str,
    default_verified_at: Optional[str] = None,
    default_source_type: str = "공개규격서",
    default_confidence: str = "추정",
    default_source_detail: str = "",
) -> Dict:
    """AI 출력(마크다운 표 / TSV / 코드펜스 포함)을 관대하게 파싱하고 행별 유효성을 검증합니다."""
    today_str = default_verified_at or _dt.date.today().strftime("%Y-%m-%d")
    vdt, ok_date = parse_date_strict(today_str)
    norm_date = vdt.strftime("%Y-%m-%d") if (ok_date and vdt) else ""

    rows: List[Dict] = []
    valid_cnt = 0
    error_cnt = 0

    for line_no, raw_line in enumerate((raw_text or "").splitlines(), 1):
        s = raw_line.strip()
        if not s or s.startswith("```"):
            continue
        cells = _split_row_cells(s)
        if _is_separator_or_header(cells):
            continue
        if len(cells) < 2:
            continue

        # 10개 컬럼으로 패딩
        padded = (cells + [""] * 10)[:10]
        clean = [("" if c in ("-", "없음", "N/A", "n/a") else c.strip()) for c in padded]
        axis, topic, our_pos, comp_pos, adv_raw, diff_logic, counter_script, feat_raw, src_raw, conf_raw = clean

        errors: List[str] = []
        warnings: List[str] = []

        if not axis:
            errors.append("역량축 누락")
        if not topic:
            errors.append("비교항목 누락")
        if not norm_date:
            errors.append("기본 확인일(YYYY-MM-DD) 형식 오류")

        adv = adv_raw or "우위"
        if adv not in VALID_ADVANTAGE:
            if "우위" in adv or "강점" in adv:
                adv = "우위"
                warnings.append(f"우열 '{adv_raw}' → '우위'로 보정")
            elif "열위" in adv or "약점" in adv:
                adv = "열위"
                warnings.append(f"우열 '{adv_raw}' → '열위'로 보정")
            elif "동등" in adv or "유사" in adv:
                adv = "동등"
                warnings.append(f"우열 '{adv_raw}' → '동등'으로 보정")
            else:
                errors.append(f"우열 값 오류('{adv_raw}')")

        src = src_raw or default_source_type
        if src not in VALID_SOURCE_TYPES:
            warnings.append(f"출처 '{src_raw}' → '{default_source_type}'로 보정")
            src = default_source_type if default_source_type in VALID_SOURCE_TYPES else "기타"

        conf = conf_raw or default_confidence
        if conf not in VALID_CONFIDENCE:
            warnings.append(f"확정여부 '{conf_raw}' → '{default_confidence}'로 보정")
            conf = default_confidence if default_confidence in VALID_CONFIDENCE else "추정"

        is_valid = len(errors) == 0
        if is_valid:
            valid_cnt += 1
        else:
            error_cnt += 1

        rows.append({
            "line_no": line_no,
            "valid": is_valid,
            "errors": errors,
            "warnings": warnings,
            "capability_axis": axis,
            "topic": topic,
            "our_position": our_pos,
            "comp_position": comp_pos,
            "advantage": adv,
            "diff_logic": diff_logic,
            "counter_script": counter_script,
            "linked_feature_codes": ",".join(_parse_feature_codes(feat_raw)),
            "verified_at": norm_date,
            "source_type": src,
            "source_detail": default_source_detail,
            "confidence": conf,
        })

    return {
        "total": len(rows),
        "valid_count": valid_cnt,
        "error_count": error_cnt,
        "rows": rows,
    }


def bulk_import_points(
    conn: sqlite3.Connection,
    competitor_code: str,
    raw_text: str,
    dry_run: bool = True,
    verified_at: Optional[str] = None,
    source_type: str = "공개규격서",
    confidence: str = "추정",
    source_detail: str = "",
    actor: str = "web",
) -> Dict:
    """경쟁사 비교 포인트 일괄 미리보기 검증(dry_run=True) 또는 정상 행 일괄 저장(dry_run=False)."""
    cc = (competitor_code or "").strip().upper()
    comp = conn.execute("SELECT id, name FROM competitor WHERE code = ? AND status <> 'deprecated'", (cc,)).fetchone()
    if comp is None:
        raise ValueError(f"유효한 경쟁사 코드가 아닙니다: {cc}")

    parsed = parse_bulk_points_text(
        raw_text,
        default_verified_at=verified_at,
        default_source_type=source_type,
        default_confidence=confidence,
        default_source_detail=source_detail,
    )
    if dry_run:
        return {"status": "preview", "competitor_code": cc, "competitor_name": comp["name"], **parsed}

    saved_ids: List[int] = []
    all_warnings: List[str] = []
    for r in parsed["rows"]:
        if not r["valid"]:
            continue
        res = upsert_point(
            conn,
            competitor_code=cc,
            capability_axis=r["capability_axis"],
            topic=r["topic"],
            our_position=r["our_position"],
            comp_position=r["comp_position"],
            advantage=r["advantage"],
            diff_logic=r["diff_logic"],
            counter_script=r["counter_script"],
            verified_at=r["verified_at"],
            source_type=r["source_type"],
            confidence=r["confidence"],
            source_detail=r["source_detail"],
            linked_feature_codes=r["linked_feature_codes"],
            actor=actor,
        )
        saved_ids.append(res["id"])
        all_warnings.extend(res.get("warnings") or [])

    return {
        "status": "imported",
        "competitor_code": cc,
        "competitor_name": comp["name"],
        "saved_count": len(saved_ids),
        "skipped_error_count": parsed["error_count"],
        "saved_ids": saved_ids,
        "warnings": all_warnings[:20],
    }
