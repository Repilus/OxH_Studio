# -*- coding: utf-8 -*-
"""
core/services/triage_service.py — SG-NEW 임시 코드 병합 판정 엑셀 생성 (반영은 Phase 1c)

후보 추천(결정론적): 같은 대분류(Category_L)의 정식 기능 중
기능명·RFP 키워드·핵심 메시지·축약 제목 토큰의 자카드 유사도 상위 3건
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Dict, List, Set, Tuple

import openpyxl
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.worksheet.datavalidation import DataValidation

from core import seeds
from core import sheet_map as sm
from core.repositories import base as repo
from core.repositories import project_repo

_TOKEN = re.compile(r"[가-힣A-Za-z0-9]{2,}")
_STOP = {
    "기능", "지원", "제공", "시스템", "솔루션", "구축", "수행", "통한", "대한", "위한", "위해", "있어야",
    "한다", "및", "또는", "관리", "가능", "확보", "보장", "기반", "통합", "securegate", "v4",
}
DECISIONS = ("병합", "신규코드", "프로젝트전용")
MIN_MERGE_SCORE = 0.10  # 이보다 낮으면 병합을 기본값으로 채우지 않음 (오추천 방지)


def tokens(*texts) -> Set[str]:
    out: Set[str] = set()
    for t in texts:
        for w in _TOKEN.findall((t or "").lower()):
            if w not in _STOP:
                out.add(w)
    return out


def _feature_tokens(f: Dict) -> Set[str]:
    return tokens(f.get("category_m"), f.get("rfp_keywords"), f.get("key_message"), f.get("title_short"))


def candidates_for(target: Dict, pool: List[Dict], top: int = 3) -> List[Tuple[str, str, float]]:
    t = _feature_tokens(target)
    scored = []
    for f in pool:
        if f.get("category_l") != target.get("category_l"):
            continue
        o = _feature_tokens(f)
        union = t | o
        score = len(t & o) / len(union) if union else 0.0
        scored.append((score, f["code"], f.get("category_m") or ""))
    scored.sort(key=lambda x: (-x[0], x[1]))  # 동점은 코드 순 → 항상 같은 결과
    return [(code, name, round(score, 2)) for score, code, name in scored[:top]]


def build_triage(conn, out_path: Path) -> Dict[str, int]:
    feats = [dict(r) for r in repo.fetch_all(conn, "feature", order_by=["sheet_row", "code"])]
    targets = [f for f in feats if f["code"].upper().startswith(sm.SG_NEW_PREFIX) and f["status"] != "deprecated"]
    pool = [f for f in feats if not f["code"].upper().startswith(sm.SG_NEW_PREFIX) and f["status"] == "verified"]
    usage = project_repo.feature_usage(conn)

    new_code_seq: Dict[str, int] = {}
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "SG-NEW_병합판정"
    headers = [
        ("SG-NEW 코드", 14, False), ("대분류", 18, False), ("기능명", 32, False), ("핵심 메시지", 36, False),
        ("상세 본문", 48, False), ("사용 장표", 16, False),
        ("후보 1", 34, False), ("후보 2", 34, False), ("후보 3", 34, False),
        ("판정", 12, True), ("병합 대상 코드", 16, True), ("병합 시 보탤 문구", 40, True),
        ("신규 코드", 14, True), ("축약 제목", 24, True), ("축약 본문", 40, True), ("메모", 24, True),
    ]
    head_fill, input_fill = PatternFill("solid", fgColor="334155"), PatternFill("solid", fgColor="FFF7D6")
    for c, (h, w, is_input) in enumerate(headers, start=1):
        cell = ws.cell(1, c, h)
        cell.font = Font(bold=True, color="FFFFFF", name="맑은 고딕", size=10)
        cell.fill = PatternFill("solid", fgColor="8A6D00") if is_input else head_fill
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        ws.column_dimensions[openpyxl.utils.get_column_letter(c)].width = w
    ws.freeze_panes = "B2"

    stats = {"total": 0, "병합": 0, "신규코드": 0, "검토필요": 0}
    for r, f in enumerate(targets, start=2):
        cands = candidates_for(f, pool)
        cat = f.get("category_l") or ""
        prefix = seeds.NEW_CODE_PREFIX_BY_CATEGORY.get(cat)
        decision, merge_to, new_code, memo = "", "", "", ""
        if prefix:
            new_code_seq[prefix] = new_code_seq.get(prefix, 0) + 1
            decision, new_code = "신규코드", f"{prefix}-{new_code_seq[prefix]:03d}"
            memo = "해당 분류에 정식 기능 없음 → 신규 코드 부여(결정 사항)"
        elif cands and cands[0][2] >= MIN_MERGE_SCORE:
            decision, merge_to = "병합", cands[0][0]
        else:
            memo = f"후보 유사도 낮음(<{MIN_MERGE_SCORE:.2f}) — 후보를 참고해 직접 판단"
        stats["total"] += 1
        stats[decision or "검토필요"] += 1
        row = [
            f["code"], cat, f.get("category_m"), f.get("key_message"), f.get("detail_body"),
            ", ".join(s.split(":", 1)[1] for s in usage.get(f["code"], [])),
        ]
        row += [f"{code}::{name} ({score:.2f})" for code, name, score in cands] + [""] * (3 - len(cands))
        row += [decision, merge_to, "", new_code, "", "", memo]
        for c, v in enumerate(row, start=1):
            cell = ws.cell(r, c, v)
            cell.alignment = Alignment(vertical="top", wrap_text=True)
            cell.font = Font(name="맑은 고딕", size=9.5)
            if headers[c - 1][2]:
                cell.fill = input_fill

    dv = DataValidation(type="list", formula1='"' + ",".join(DECISIONS) + '"', allow_blank=True)
    dv.add(f"J2:J{len(targets) + 1}")
    ws.add_data_validation(dv)

    guide = wb.create_sheet("작성_안내")
    for line in [
        ["SG-NEW 임시 코드 병합 판정표 — 노란 열만 입력하십시오. 반영은 Phase 1c 반영 기능에서 일괄 처리됩니다."],
        [""],
        ["판정", "의미"],
        ["병합", "기존 정식 기능에 합칩니다. '병합 대상 코드'(기본: 후보 1)와, 필요하면 기존 본문에 보탤 문구를 적습니다. SG-NEW 코드는 대체 코드로 남아 기존 스토리보드가 깨지지 않습니다."],
        ["신규코드", "정식 코드를 새로 부여합니다. '신규 코드'를 적습니다(09.사업관리/기술지원은 SG-PMO-001~ 미리 채움)."],
        ["프로젝트전용", "이번 사업에만 쓰는 기능으로 남깁니다(공용 마스터에서 숨김)."],
        [""],
        ["후보 표기", "코드::기능명 (유사도 0~1). 같은 대분류 안에서 기능명·RFP 키워드·핵심 메시지 단어가 겹치는 정도입니다."],
        ["축약 제목/본문", "병합·신규 시 3·6분할 카드용 축약본을 함께 검수하면 빌드 경고(본문 넘침·제목 2줄 초과)가 줄어듭니다."],
    ]:
        guide.append(line)
    guide.column_dimensions["A"].width = 18
    guide.column_dimensions["B"].width = 110

    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    wb.save(out_path)
    wb.close()
    return stats


class TriageValidationError(ValueError):
    """판정표 검증 오류 (중복 카드, 누락 판정, 없는 병합 대상 등)."""


def _clean_str(val) -> str:
    return "" if val is None else str(val).strip()


def apply_triage(
    conn,
    triage_xlsx: Path,
    backup_dir: Path | None = None,
    dry_run: bool = False,
    actor: str = "triage",
) -> Dict:
    """
    SG-NEW 판정 엑셀을 검증하고 단일 트랜잭션으로 oxh.db에 반영합니다.
    - 반영 전 장표 내 중복 카드·누락 판정·코드 충돌을 전수 검사하며, 오류가 1건이라도 있으면 반영을 차단합니다.
    - dry_run=False 시 반영 직전 DB 온라인 백업을 생성합니다.
    """
    from collections import defaultdict
    from core import db as coredb
    from core.services import taxonomy_service

    triage_xlsx = Path(triage_xlsx)
    if not triage_xlsx.is_file():
        raise FileNotFoundError(f"판정표 파일을 찾을 수 없습니다: {triage_xlsx}")

    wb = openpyxl.load_workbook(triage_xlsx, data_only=True)
    ws = wb["SG-NEW_병합판정"] if "SG-NEW_병합판정" in wb.sheetnames else wb[wb.sheetnames[0]]
    hdr = [_clean_str(ws.cell(1, c).value) for c in range(1, ws.max_column + 1)]
    rows = []
    for r in range(2, ws.max_row + 1):
        code = _clean_str(ws.cell(r, 1).value)
        if not code:
            continue
        rows.append({hdr[i]: ws.cell(r, i + 1).value for i in range(len(hdr)) if hdr[i]})
    wb.close()

    existing_feats = {r["code"]: dict(r) for r in conn.execute("SELECT * FROM feature").fetchall()}
    used_codes = set(existing_feats.keys())
    problems: List[str] = []
    plan_items: List[Dict] = []

    # 1차 패스: 명시된 신규 코드를 먼저 검증·예약(뒤 행의 명시 코드와 앞 행 자동채번 충돌 방지)
    explicit_new: Dict[str, str] = {}
    for row in rows:
        src_code = _clean_str(row.get("SG-NEW 코드"))
        if src_code not in existing_feats or existing_feats[src_code].get("status") == "deprecated":
            continue
        if _clean_str(row.get("판정")) == "신규코드":
            nc = _clean_str(row.get("신규 코드"))
            if nc:
                if nc in used_codes:
                    problems.append(f"{src_code}: 신규 코드 '{nc}'가 이미 존재하거나 중복 지정되었습니다.")
                else:
                    used_codes.add(nc)
                    explicit_new[src_code] = nc

    for row in rows:
        src_code = _clean_str(row.get("SG-NEW 코드"))
        decision = _clean_str(row.get("판정"))
        cat_l = _clean_str(row.get("대분류"))
        merge_target = _clean_str(row.get("병합 대상 코드"))
        merge_add = _clean_str(row.get("병합 시 보탤 문구"))
        new_code = _clean_str(row.get("신규 코드"))
        t_short = _clean_str(row.get("축약 제목"))
        b_short = _clean_str(row.get("축약 본문"))

        if src_code not in existing_feats:
            problems.append(f"{src_code}: DB feature 테이블에 존재하지 않습니다.")
            continue
        if existing_feats[src_code].get("status") == "deprecated":
            continue  # 이미 이전 반영으로 처리됨 (멱등성)

        if decision not in DECISIONS:
            problems.append(f"{src_code}: 유효하지 않은 판정값 '{decision}' (허용: {', '.join(DECISIONS)})")
            continue

        if decision == "병합":
            if not merge_target:
                problems.append(f"{src_code}: 판정이 '병합'이지만 '병합 대상 코드'가 비어 있습니다.")
                continue
            if merge_target not in existing_feats:
                problems.append(f"{src_code}: 병합 대상 코드 '{merge_target}'가 DB에 존재하지 않습니다.")
                continue
            if existing_feats[merge_target].get("status") == "deprecated":
                problems.append(f"{src_code}: 병합 대상 코드 '{merge_target}'가 이미 폐기(deprecated) 상태입니다.")
                continue
            if merge_target == src_code:
                problems.append(f"{src_code}: 자기 자신으로 병합할 수 없습니다.")
                continue

        elif decision == "신규코드":
            if src_code in explicit_new:
                new_code = explicit_new[src_code]
            elif not new_code:
                prefix = taxonomy_service.resolve_category_prefix(conn, cat_l or existing_feats[src_code].get("category_l", ""))
                new_code = taxonomy_service.next_seq_for_prefix(sorted(used_codes), prefix)
                used_codes.add(new_code)
            else:
                continue  # 1차 패스에서 이미 중복 오류 기록됨

        plan_items.append({
            "src_code": src_code,
            "decision": decision,
            "merge_target": merge_target,
            "merge_add": merge_add,
            "new_code": new_code,
            "title_short": t_short,
            "body_short": b_short,
        })

    # 병합 대상이 동시에 deprecated(병합/신규)로 빠지는 연쇄 오류 검사
    retiring = {it["src_code"] for it in plan_items if it["decision"] in ("병합", "신규코드")}
    for it in plan_items:
        if it["decision"] == "병합" and it["merge_target"] in retiring:
            problems.append(f"{it['src_code']}: 병합 대상 '{it['merge_target']}'도 함께 비활성화 예정입니다.")

    # 스토리보드 장표 내 중복 카드 시뮬레이션
    code_remap = {}
    for it in plan_items:
        if it["decision"] == "병합":
            code_remap[it["src_code"]] = it["merge_target"]
        elif it["decision"] == "신규코드":
            code_remap[it["src_code"]] = it["new_code"]

    slides_map = defaultdict(list)
    for r in conn.execute(
        "SELECT s.slide_no, i.feature_code FROM storyboard_item i "
        "JOIN storyboard_slide s ON s.id = i.slide_id WHERE i.feature_code IS NOT NULL ORDER BY s.sort, i.seq"
    ).fetchall():
        slides_map[r["slide_no"]].append(r["feature_code"])

    sb_updates = 0
    for sno, fcodes in slides_map.items():
        after = [code_remap.get(c, c) for c in fcodes]
        sb_updates += sum(1 for a, b in zip(fcodes, after) if a != b)
        dups = sorted({c for c in after if after.count(c) > 1})
        if dups:
            problems.append(f"장표 {sno}: 병합 후 동일 코드 중복 발생 {dups} ({fcodes} → {after})")

    if problems:
        raise TriageValidationError("판정표 사전 검증 실패:\n  - " + "\n  - ".join(problems))

    summary = {
        "dry_run": dry_run,
        "backup_path": None,
        "merged": sum(1 for it in plan_items if it["decision"] == "병합"),
        "promoted": sum(1 for it in plan_items if it["decision"] == "신규코드"),
        "project_only": sum(1 for it in plan_items if it["decision"] == "프로젝트전용"),
        "storyboard_refs_updated": sb_updates,
        "new_code_map": {it["src_code"]: it["new_code"] for it in plan_items if it["decision"] == "신규코드"},
    }
    if dry_run or not plan_items:
        return summary

    if backup_dir is not None:
        summary["backup_path"] = str(coredb.backup(conn, backup_dir, tag="pre_triage"))

    now = coredb.now_iso()
    with coredb.transaction(conn):
        for it in plan_items:
            src = it["src_code"]
            dec = it["decision"]
            orig = existing_feats[src]

            if dec == "신규코드":
                nc = it["new_code"]
                new_row = {
                    "code": nc,
                    "product_name": orig["product_name"],
                    "product_code": orig["product_code"],
                    "category_l": orig["category_l"],
                    "category_m": orig["category_m"],
                    "rfp_keywords": orig["rfp_keywords"],
                    "key_message": orig["key_message"],
                    "detail_body": orig["detail_body"],
                    "asset_type": orig["asset_type"],
                    "asset_code": orig["asset_code"],
                    "diagram_guide": orig["diagram_guide"],
                    "cert_ref": orig["cert_ref"],
                    "title_short": it["title_short"] or orig["title_short"],
                    "body_short": it["body_short"] or orig["body_short"],
                    "short_status": "검수완료" if it["body_short"] else orig["short_status"],
                    "reco_layouts": orig["reco_layouts"],
                    "origin_project_id": None,
                    "replaced_by": None,
                    "sheet_row": orig["sheet_row"],
                    "status": "verified",
                    "owner": orig["owner"],
                    "source_ref": f"triage:{src}",
                    "verified_at": now[:10],
                    "review_cycle_days": orig["review_cycle_days"],
                    "revision": 1,
                    "extra_json": orig["extra_json"],
                    "created_at": now,
                    "updated_at": now,
                    "updated_by": actor,
                }
                repo.insert_row(conn, "feature", new_row)
                conn.execute(
                    "UPDATE feature SET status='deprecated', replaced_by=?, revision=revision+1, updated_at=?, updated_by=? WHERE code=?",
                    (nc, now, actor, src),
                )
                conn.execute("UPDATE storyboard_item SET feature_code=? WHERE feature_code=?", (nc, src))
                if orig.get("asset_code"):
                    arow = conn.execute("SELECT used_by_raw FROM asset WHERE code=?", (orig["asset_code"],)).fetchone()
                    if arow and arow[0]:
                        parts = [nc if p.strip() == src else p.strip() for p in arow[0].split(",") if p.strip()]
                        conn.execute(
                            "UPDATE asset SET used_by_raw=?, revision=revision+1, updated_at=?, updated_by=? WHERE code=?",
                            (", ".join(dict.fromkeys(parts)), now, actor, orig["asset_code"]),
                        )
                repo.write_audit(conn, now, "triage", "feature", "promote", entity_code=src, new_value=nc, actor=actor)

            elif dec == "병합":
                tgt = it["merge_target"]
                if it["merge_add"] or it["title_short"] or it["body_short"]:
                    trow = conn.execute("SELECT detail_body, title_short, body_short, short_status FROM feature WHERE code=?", (tgt,)).fetchone()
                    new_body = trow["detail_body"] or ""
                    if it["merge_add"]:
                        new_body = (new_body + "\n" + it["merge_add"]).strip()
                    new_ts = it["title_short"] or trow["title_short"]
                    new_bs = it["body_short"] or trow["body_short"]
                    new_ss = "검수완료" if it["body_short"] else trow["short_status"]
                    conn.execute(
                        "UPDATE feature SET detail_body=?, title_short=?, body_short=?, short_status=?, revision=revision+1, updated_at=?, updated_by=? WHERE code=?",
                        (new_body, new_ts, new_bs, new_ss, now, actor, tgt),
                    )
                conn.execute(
                    "UPDATE feature SET status='deprecated', replaced_by=?, revision=revision+1, updated_at=?, updated_by=? WHERE code=?",
                    (tgt, now, actor, src),
                )
                conn.execute("UPDATE storyboard_item SET feature_code=? WHERE feature_code=?", (tgt, src))
                repo.write_audit(conn, now, "triage", "feature", "merge", entity_code=src, new_value=tgt, actor=actor)

            elif dec == "프로젝트전용":
                conn.execute(
                    "UPDATE feature SET status='project_only', title_short=COALESCE(NULLIF(?,''), title_short), "
                    "body_short=COALESCE(NULLIF(?,''), body_short), revision=revision+1, updated_at=?, updated_by=? WHERE code=?",
                    (it["title_short"], it["body_short"], now, actor, src),
                )
                repo.write_audit(conn, now, "triage", "feature", "set_project_only", entity_code=src, new_value="project_only", actor=actor)

    fk = conn.execute("PRAGMA foreign_key_check").fetchall()
    if fk:
        raise RuntimeError(f"판정 반영 후 외래키 위반 발견: {[tuple(x) for x in fk[:5]]}")
    return summary

