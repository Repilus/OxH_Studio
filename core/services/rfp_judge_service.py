# -*- coding: utf-8 -*-
"""
core/services/rfp_judge_service.py — 결정론적 RFP 1차 판단 및 4중 근거 연결 엔진 (Phase 2a)

설계 원칙:
- 외부 AI/네트워크 없이 100% 로컬·결정론적으로 동작 (동일 입력 → 동일 출력)
- 동의어 사전(rules/rfp_synonyms.json)과 독소조항 룰북(rules/rfp_risk_rules.json)을 외부 설정으로 분리
- 4중 근거 자동 연결: 기능 후보 Top 3 + 컴플라이언스 조항 Top 2 + 인증 보유/만료 점검 + 실적 건수/대표사례
- 신뢰도가 낮거나 위험 요소가 있는 항목만 AI 후순위 보완 대상(needs_ai_review=1)으로 선별
- Phase 2c 로컬 MCP 서버에서도 그대로 호출할 수 있는 순수 dict 입출력 인터페이스
"""
from __future__ import annotations

import json
import re
import sqlite3
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Optional, Set, Tuple

from core import db as coredb
from core.repositories import base as repo
from core.repositories import project_repo
from core.services import health_service, reference_service
from workspace_resolver import get_code_dir

_TOKEN_RE = re.compile(r"[가-힣A-Za-z0-9][가-힣A-Za-z0-9.\-/+]{1,}")
_STOPWORDS = {
    "기능", "지원", "제공", "시스템", "솔루션", "구축", "수행", "통한", "대한", "위한", "위해",
    "있어야", "한다", "해야", "하여야", "및", "또는", "관리", "가능", "확보", "보장", "기반",
    "통합", "적용", "기준", "방안", "제시", "요구", "요구사항", "확인", "자료", "제출", "수립",
}

CERT_TRIGGER_KEYWORDS = ("cc인증", "eal4", "보안기능확인서", "kcmvp", "검증필 암호", "암호모듈", "gs인증", "gs 1등급", "ipv6", "인증서")
REF_TRIGGER_KEYWORDS = ("실적", "레퍼런스", "구축사례", "납품실적", "유사사업", "수행경험")
SECTOR_HINTS = {
    "FIN": ("금융", "은행", "증권", "보험", "카드", "전자금융", "핀테크", "pg"),
    "PUB": ("공공", "기관", "지자체", "중앙부처", "행안부", "공사", "공단", "정부"),
    "DEF": ("국방", "방산", "군", "국방부"),
    "MED": ("병원", "의료", "보건"),
    "EDU": ("대학", "학교", "교육"),
    "ENT": ("기업", "대기업", "민간", "그룹사"),
}


def _rules_dir() -> Path:
    return get_code_dir() / "rules"


def load_synonym_map(rules_dir: Optional[Path] = None) -> Dict[str, str]:
    """각 동의어 토큰을 대표 정규화 토큰(그룹 첫 원소)으로 매핑하는 사전을 로드합니다."""
    rdir = rules_dir or _rules_dir()
    p = rdir / "rfp_synonyms.json"
    syn_map: Dict[str, str] = {}
    if not p.is_file():
        return syn_map
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        for grp in data.get("groups") or []:
            cleaned = [re.sub(r"\s+", "", str(w).lower()) for w in grp if str(w).strip()]
            if not cleaned:
                continue
            canon = f"SYN:{cleaned[0]}"
            for w in cleaned:
                syn_map[w] = canon
    except Exception:
        pass
    return syn_map


def load_risk_rules(rules_dir: Optional[Path] = None) -> List[Dict]:
    rdir = rules_dir or _rules_dir()
    p = rdir / "rfp_risk_rules.json"
    if not p.is_file():
        return []
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        return list(data.get("rules") or [])
    except Exception:
        return []


def tokenize_and_expand(text: str, syn_map: Dict[str, str]) -> Set[str]:
    """토큰 추출 + 동의어 정규화 확장 (부분 문자열 동의어 포함)."""
    raw = (text or "").lower()
    compact = re.sub(r"\s+", "", raw)
    toks: Set[str] = set()
    for w in _TOKEN_RE.findall(raw):
        w_clean = w.strip(".,()/[]")
        if len(w_clean) < 2 or w_clean in _STOPWORDS:
            continue
        toks.add(w_clean)
        if w_clean in syn_map:
            toks.add(syn_map[w_clean])
    # 복합 한글/영문 구문 동의어 보강
    for k, canon in syn_map.items():
        if len(k) >= 2 and k in compact:
            toks.add(canon)
    return toks


def _score_feature_candidates(
    req_tokens: Set[str],
    features: List[Dict],
    syn_map: Dict[str, str],
    top_n: int = 3,
) -> List[Dict]:
    if not req_tokens:
        return []
    scored: List[Tuple[float, str, str, str]] = []
    req_len = max(len(req_tokens), 1)

    for f in features:
        t_title = f["_tok_title"]
        t_kw = f["_tok_kw"]
        t_msg = f["_tok_msg"]
        t_body = f["_tok_body"]

        h_title = len(req_tokens & t_title)
        h_kw = len(req_tokens & t_kw)
        h_msg = len(req_tokens & t_msg)
        h_body = len(req_tokens & t_body)
        if (h_title + h_kw + h_msg + h_body) == 0:
            continue

        # 가중 정밀도·재현율 조화 점수 (0.0 ~ 1.0 범위 정규화)
        weighted_hits = h_title * 3.0 + h_kw * 2.5 + h_msg * 1.5 + h_body * 1.0
        union_all = req_tokens | t_title | t_kw | t_msg
        jaccard = len(req_tokens & (t_title | t_kw | t_msg | t_body)) / max(len(union_all), 1)
        coverage = min(weighted_hits / (req_len * 3.2), 1.0)
        score = round(min(coverage * 0.65 + jaccard * 0.35, 1.0), 3)
        scored.append((score, f["code"], f.get("category_m") or f["code"], f.get("category_l") or ""))

    scored.sort(key=lambda x: (-x[0], x[1]))  # 동점 시 코드 오름차순(결정론 보장)
    return [
        {"code": code, "title": title, "category_l": cat_l, "score": sc}
        for sc, code, title, cat_l in scored[:top_n]
    ]


def _match_compliance(req_tokens: Set[str], clauses: List[Dict], top_n: int = 2) -> List[Dict]:
    if not req_tokens or not clauses:
        return []
    scored = []
    for cl in clauses:
        overlap = len(req_tokens & cl["_tokens"])
        if overlap < 2:
            continue
        score = round(overlap / max(len(req_tokens), 1), 3)
        scored.append((score, cl["comp_id"], cl))
    scored.sort(key=lambda x: (-x[0], x[1]))
    return [
        {
            "comp_id": cl["comp_id"],
            "control_code": cl["control_code"],
            "title": cl["title"],
            "domain": cl["domain"],
            "source_line": cl["source_line"],
            "score": sc,
        }
        for sc, _, cl in scored[:top_n]
    ]


def _evaluate_cert_evidence(req_text_lower: str, certs: List[Dict]) -> Tuple[List[Dict], List[Dict]]:
    if not any(kw in req_text_lower for kw in CERT_TRIGGER_KEYWORDS):
        return [], []
    matched = []
    extra_risks = []
    for c in certs:
        hay = f"{c.get('code', '')} {c.get('name', '')} {c.get('cert_number', '')}".lower()
        hit = (
            ("cc" in req_text_lower and "cc" in hay)
            or ("eal4" in req_text_lower and "eal4" in hay)
            or ("kcmvp" in req_text_lower and ("kcmvp" in hay or "magic" in hay or "암호" in hay))
            or ("보안기능확인서" in req_text_lower and ("vsft" in hay or "보안기능" in hay))
            or ("gs" in req_text_lower and "gs" in hay)
            or ("ipv6" in req_text_lower and "ipv6" in hay)
        )
        if hit:
            matched.append({
                "code": c["code"],
                "name": c["name"],
                "valid_until": c.get("valid_until") or "(미입력)",
                "expiry_status": c.get("expiry_status"),
            })
            if c.get("expiry_status") == "expired":
                extra_risks.append({
                    "rule_id": "CERT-EXPIRED",
                    "level": "위험",
                    "reason": f"요구 인증서 '{c['code']}' 만료일({c.get('valid_until')}) 경과 — 갱신본 확인 필수",
                })
            elif c.get("expiry_status") in ("missing", "expiring"):
                extra_risks.append({
                    "rule_id": "CERT-CHECK",
                    "level": "주의",
                    "reason": f"요구 인증서 '{c['code']}' 만료일 상태({c.get('expiry_status')}: {c.get('valid_until') or '미입력'}) 점검 필요",
                })
    if not matched:
        # 인증 키워드는 있으나 구체적 매칭이 안 되면 보유 인증 요약 3건 참고 제공
        matched = [
            {"code": c["code"], "name": c["name"], "valid_until": c.get("valid_until") or "(미입력)", "expiry_status": c.get("expiry_status")}
            for c in certs[:3]
        ]
    return matched, extra_risks


def _evaluate_ref_evidence(req_text_lower: str, refs: List[Dict]) -> Optional[Dict]:
    if not any(kw in req_text_lower for kw in REF_TRIGGER_KEYWORDS):
        return None
    target_sectors = [sec for sec, kws in SECTOR_HINTS.items() if any(k in req_text_lower for k in kws)]
    min_year = datetime.now().year - 2  # 최근 3년 기준
    matched = []
    for r in refs:
        if reference_service.is_bundle_row(r):
            continue
        if target_sectors and not any(str(r["code"]).upper().startswith(f"REF-{s}") for s in target_sectors):
            continue
        end_y, sort_key, period_norm = reference_service.parse_period_meta(r.get("period"))
        if "3년" in req_text_lower and (end_y or 0) < min_year:
            continue
        matched.append((sort_key, r, period_norm))
    matched.sort(key=lambda x: (-int(x[0]) if x[0].isdigit() else 0, x[1]["code"]))
    return {
        "sectors": target_sectors or ["ALL"],
        "recent_3yr_filter": "3년" in req_text_lower,
        "matched_count": len(matched),
        "samples": [
            {
                "code": r["code"],
                "client": reference_service.clean_client_name(r.get("client_name")),
                "project": reference_service.clean_project_name(r.get("project_name")),
                "period": pnorm,
            }
            for _, r, pnorm in matched[:3]
        ],
    }


def _evaluate_risks(req_text_lower: str, risk_rules: List[Dict]) -> Tuple[str, List[Dict]]:
    hits = []
    for rule in risk_rules:
        kws_any = [k.lower() for k in (rule.get("keywords_any") or [])]
        kws_all = [k.lower() for k in (rule.get("keywords_all") or [])]
        matched_kw = [k for k in kws_any if k in req_text_lower]
        if kws_any and not matched_kw:
            continue
        if kws_all and not all(k in req_text_lower for k in kws_all):
            continue
        hits.append({
            "rule_id": rule.get("id", "RULE"),
            "level": rule.get("level", "주의"),
            "category": rule.get("category", ""),
            "matched": matched_kw[:3],
            "reason": rule.get("reason", ""),
        })
    if any(h["level"] == "위험" for h in hits):
        return "위험", hits
    if hits:
        return "주의", hits
    return "안전", []


def _prepare_pools(conn: sqlite3.Connection, syn_map: Dict[str, str]):
    features = []
    for r in conn.execute(
        "SELECT code, product_name, category_l, category_m, rfp_keywords, key_message, detail_body "
        "FROM feature WHERE status IN ('verified', 'draft') ORDER BY code"
    ).fetchall():
        d = dict(r)
        d["_tok_title"] = tokenize_and_expand(d.get("category_m") or "", syn_map)
        d["_tok_kw"] = tokenize_and_expand(d.get("rfp_keywords") or "", syn_map)
        d["_tok_msg"] = tokenize_and_expand(d.get("key_message") or "", syn_map)
        d["_tok_body"] = tokenize_and_expand((d.get("detail_body") or "")[:300], syn_map)
        features.append(d)

    clauses = []
    for r in conn.execute(
        "SELECT comp_id, control_code, title, domain, source_line, search_blob FROM compliance_clause ORDER BY comp_id"
    ).fetchall():
        d = dict(r)
        d["_tokens"] = tokenize_and_expand(f"{d['control_code']} {d['title']} {(d['search_blob'] or '')[:400]}", syn_map)
        clauses.append(d)

    certs = health_service.list_certifications(conn)
    refs = [
        dict(r) for r in conn.execute(
            "SELECT code, sector, client_name, project_name, period, supplied_product_raw, key_message, scope_detail "
            "FROM reference_record WHERE status <> 'deprecated' ORDER BY code"
        ).fetchall()
    ]
    return features, clauses, certs, refs


def judge_raw_items(
    conn: sqlite3.Connection,
    items: List[Dict],
    rules_dir: Optional[Path] = None,
) -> Dict:
    """요구사항 목록을 로컬 룰북 + DB 4중 근거로 결정론적 1차 판정합니다 (DB 미변경)."""
    syn_map = load_synonym_map(rules_dir)
    risk_rules = load_risk_rules(rules_dir)
    features, clauses, certs, refs = _prepare_pools(conn, syn_map)

    results = []
    for idx, it in enumerate(items, start=1):
        req_code = str(it.get("req_code") or it.get("Req_ID") or it.get("Req_No") or f"REQ-{idx:03d}").strip()
        category = str(it.get("category") or it.get("Category") or "").strip()
        req_name = str(it.get("req_name") or it.get("Req_Name") or it.get("Req_Title") or "").strip()
        req_detail = str(it.get("req_detail") or it.get("Req_Detail") or it.get("Req_Summary") or "").strip()

        full_text = f"{category} {req_name} {req_detail}".strip()
        full_lower = full_text.lower()
        req_tokens = tokenize_and_expand(full_text, syn_map)

        candidates = _score_feature_candidates(req_tokens, features, syn_map, top_n=3)
        top_score = candidates[0]["score"] if candidates else 0.0
        comp_refs = _match_compliance(req_tokens, clauses, top_n=2)
        cert_refs, cert_risks = _evaluate_cert_evidence(full_lower, certs)
        ref_evidence = _evaluate_ref_evidence(full_lower, refs)

        risk_level, risk_hits = _evaluate_risks(full_lower, risk_rules)
        if cert_risks:
            risk_hits.extend(cert_risks)
            if any(x["level"] == "위험" for x in cert_risks):
                risk_level = "위험"
            elif risk_level == "안전":
                risk_level = "주의"

        # 1차 판정 및 신뢰도·AI 후순위 여부 결정
        if top_score >= 0.25:
            confidence = "높음"
        elif top_score >= 0.12:
            confidence = "보통"
        else:
            confidence = "낮음"

        # 실적 요구사항이고 매칭 실적이 충분하면 기능 매칭이 낮아도 수용 가능
        if ref_evidence and ref_evidence["matched_count"] >= 3 and top_score < 0.12:
            local_decision = "수용" if risk_level != "위험" else "협의필요"
            confidence = "보통"
            needs_ai = 1 if risk_level == "위험" else 0
        elif risk_level == "위험":
            local_decision = "협의필요"
            needs_ai = 1
        elif top_score >= 0.25:
            local_decision = "수용"
            needs_ai = 0
        elif top_score >= 0.12:
            local_decision = "부분수용"
            needs_ai = 0
        else:
            local_decision = "미지원(검토필요)"
            needs_ai = 1

        results.append({
            "req_code": req_code,
            "category": category,
            "req_name": req_name,
            "req_detail": req_detail,
            "local_decision": local_decision,
            "final_decision": None,
            "confidence": confidence,
            "top_score": top_score,
            "risk_level": risk_level,
            "risk_reasons": risk_hits,
            "candidates": candidates,
            "selected_feature_code": candidates[0]["code"] if candidates and top_score >= 0.12 else None,
            "compliance_refs": comp_refs,
            "cert_refs": cert_refs,
            "ref_evidence": ref_evidence,
            "needs_ai_review": needs_ai,
            "reviewer_note": "",
        })

    summary = _summarize_results(results)
    return {
        "summary": summary,
        "items": results,
        "rfi_tsv": export_judgment_as_rfi_tsv(results),
        "ai_followup_prompt": build_ai_followup_prompt(results),
    }


def _summarize_results(items: List[Dict]) -> Dict:
    return {
        "total": len(items),
        "수용": sum(1 for x in items if (x.get("final_decision") or x["local_decision"]) == "수용"),
        "부분수용": sum(1 for x in items if (x.get("final_decision") or x["local_decision"]) == "부분수용"),
        "협의필요": sum(1 for x in items if (x.get("final_decision") or x["local_decision"]) == "협의필요"),
        "미지원": sum(1 for x in items if "미지원" in (x.get("final_decision") or x["local_decision"])),
        "risk_high": sum(1 for x in items if x.get("risk_level") == "위험"),
        "risk_warn": sum(1 for x in items if x.get("risk_level") == "주의"),
        "needs_ai_review": sum(1 for x in items if x.get("needs_ai_review")),
    }


def export_judgment_as_rfi_tsv(items: List[Dict]) -> str:
    """기존 Tab 6 2단계 테이블이 바로 파싱하는 10열 TSV 형식으로 출력합니다."""
    header = "\t".join(["Req_No", "Category", "Req_Title", "Req_Summary", "Risk_Level", "Risk_Reason", "AI_Decision", "Cand_1", "Cand_2", "Cand_3"])
    lines = [header]
    for it in items:
        def _clean(s: str) -> str:
            return re.sub(r"[\t\r\n]+", " ", str(s or "")).strip()

        cands = it.get("candidates") or []
        c_strs = [f"{c['code']}::{c['title']}" for c in cands[:3]]
        while len(c_strs) < 3:
            c_strs.append("없음")
        reasons = "; ".join(r.get("reason", "") for r in (it.get("risk_reasons") or [])) or "-"
        decision = it.get("final_decision") or it["local_decision"]
        if "미지원" in decision:
            decision = "미지원"
        lines.append("\t".join([
            _clean(it["req_code"]),
            _clean(it.get("category", "")),
            _clean(it.get("req_name", "")),
            _clean((it.get("req_detail") or it.get("req_name") or "")[:180]),
            _clean(it.get("risk_level", "안전")),
            _clean(reasons),
            _clean(decision),
            _clean(c_strs[0]),
            _clean(c_strs[1]),
            _clean(c_strs[2]),
        ]))
    return "\n".join(lines)


def build_ai_followup_prompt(items: List[Dict]) -> str:
    """신뢰도가 낮거나 위험 요소가 있는 항목만 추려 AI 채팅창에 보낼 경량 보완 프롬프트를 생성합니다."""
    targets = [x for x in items if x.get("needs_ai_review")]
    if not targets:
        return "모든 요구사항이 로컬 1차 판단에서 높은/보통 신뢰도로 매핑되었습니다. 추가 AI 검토 대상이 없습니다."
    lines = [
        "[AI 후순위 정밀 검토 요청 — 로컬 1차 판단에서 모호·위험으로 분류된 항목만 선별]",
        f"전체 {len(items)}건 중 로컬 엔진이 자동 처리한 {len(items) - len(targets)}건은 제외하고, 아래 {len(targets)}건만 정밀 검토해 줘.",
        "각 항목에 대해 ① 수용/부분수용/협의필요/미지원 판정, ② 독소조항 대응 멘트(해당 시), ③ 첨부된 당사 기능_DB 중 가장 적합한 코드(없으면 '신규필요')를 10열 TSV로 출력해 줘.",
        "헤더: Req_No\tCategory\tReq_Title\tReq_Summary\tRisk_Level\tRisk_Reason\tAI_Decision\tCand_1\tCand_2\tCand_3",
        "",
    ]
    for it in targets:
        risk_txt = "; ".join(r.get("reason", "") for r in (it.get("risk_reasons") or [])) or "-"
        top_c = it["candidates"][0]["code"] if it.get("candidates") else "없음"
        lines.append(
            f"- [{it['req_code']}] ({it.get('category', '')}) {it.get('req_name', '')} | "
            f"로컬판정={it['local_decision']} / 위험={it['risk_level']}({risk_txt}) / 1순위후보={top_c} :: "
            f"{re.sub(r'\\s+', ' ', it.get('req_detail', ''))[:240]}"
        )
    return "\n".join(lines)


def judge_project_requirements(
    conn: sqlite3.Connection,
    project_code: Optional[str] = None,
    save: bool = True,
    rules_dir: Optional[Path] = None,
    actor: str = "local_engine",
) -> Dict:
    proj = project_repo.get_project(conn, project_code)
    if proj is None:
        raise ValueError(f"활성 프로젝트가 없습니다: {project_code or ''}")
    pid = proj["id"]
    reqs = [
        dict(r) for r in conn.execute(
            "SELECT req_code, category, req_name, req_detail, compliance, note "
            "FROM requirement WHERE project_id = ? ORDER BY COALESCE(sort, 999999), id",
            (pid,),
        ).fetchall()
    ]
    if not reqs:
        return {
            "project_code": proj["code"],
            "summary": _summarize_results([]),
            "items": [],
            "rfi_tsv": "",
            "ai_followup_prompt": "현재 프로젝트에 등록된 RFP 요구사항이 없습니다.",
        }

    judged = judge_raw_items(conn, reqs, rules_dir=rules_dir)
    if save:
        now = coredb.now_iso()
        # 기존 실무자 확정 판정/메모 보존
        prev_map = {
            r["req_code"]: dict(r)
            for r in conn.execute(
                "SELECT req_code, final_decision, selected_feature_code, reviewer_note FROM rfp_judgment WHERE project_id = ?",
                (pid,),
            ).fetchall()
        }
        with coredb.transaction(conn):
            for it in judged["items"]:
                prev = prev_map.get(it["req_code"])
                final_dec = prev["final_decision"] if prev else None
                sel_feat = (prev["selected_feature_code"] if prev and prev["selected_feature_code"] else it["selected_feature_code"])
                note = prev["reviewer_note"] if prev else ""
                it["final_decision"] = final_dec
                it["selected_feature_code"] = sel_feat
                it["reviewer_note"] = note or ""

                conn.execute(
                    "INSERT INTO rfp_judgment ("
                    "project_id, req_code, local_decision, final_decision, confidence, top_score, "
                    "risk_level, risk_reasons_json, candidates_json, selected_feature_code, "
                    "compliance_refs_json, cert_refs_json, ref_evidence_json, needs_ai_review, "
                    "reviewer_note, judged_at, updated_at"
                    ") VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?) "
                    "ON CONFLICT(project_id, req_code) DO UPDATE SET "
                    "local_decision=excluded.local_decision, confidence=excluded.confidence, top_score=excluded.top_score, "
                    "risk_level=excluded.risk_level, risk_reasons_json=excluded.risk_reasons_json, "
                    "candidates_json=excluded.candidates_json, selected_feature_code=COALESCE(rfp_judgment.selected_feature_code, excluded.selected_feature_code), "
                    "compliance_refs_json=excluded.compliance_refs_json, cert_refs_json=excluded.cert_refs_json, "
                    "ref_evidence_json=excluded.ref_evidence_json, needs_ai_review=excluded.needs_ai_review, "
                    "judged_at=excluded.judged_at, updated_at=excluded.updated_at",
                    (
                        pid, it["req_code"], it["local_decision"], final_dec, it["confidence"], it["top_score"],
                        it["risk_level"], json.dumps(it["risk_reasons"], ensure_ascii=False),
                        json.dumps(it["candidates"], ensure_ascii=False), sel_feat,
                        json.dumps(it["compliance_refs"], ensure_ascii=False),
                        json.dumps(it["cert_refs"], ensure_ascii=False),
                        json.dumps(it["ref_evidence"], ensure_ascii=False) if it["ref_evidence"] else None,
                        int(it["needs_ai_review"]), note, now, now,
                    ),
                )
            repo.write_audit(
                conn, now, "rfp_judge", "rfp_judgment", "run",
                entity_code=proj["code"], reason=f"total={len(judged['items'])}, needs_ai={judged['summary']['needs_ai_review']}",
                actor=actor,
            )

    judged["project_code"] = proj["code"]
    judged["summary"] = _summarize_results(judged["items"])
    judged["rfi_tsv"] = export_judgment_as_rfi_tsv(judged["items"])
    return judged


def list_project_judgments(conn: sqlite3.Connection, project_code: Optional[str] = None) -> Dict:
    proj = project_repo.get_project(conn, project_code)
    if proj is None:
        raise ValueError(f"활성 프로젝트가 없습니다: {project_code or ''}")
    rows = conn.execute(
        "SELECT j.*, r.category, r.req_name, r.req_detail "
        "FROM rfp_judgment j LEFT JOIN requirement r ON r.project_id = j.project_id AND r.req_code = j.req_code "
        "WHERE j.project_id = ? ORDER BY COALESCE(r.sort, 999999), j.id",
        (proj["id"],),
    ).fetchall()
    items = []
    for r in rows:
        items.append({
            "req_code": r["req_code"],
            "category": r["category"] or "",
            "req_name": r["req_name"] or "",
            "req_detail": r["req_detail"] or "",
            "local_decision": r["local_decision"],
            "final_decision": r["final_decision"],
            "confidence": r["confidence"],
            "top_score": r["top_score"],
            "risk_level": r["risk_level"],
            "risk_reasons": json.loads(r["risk_reasons_json"] or "[]"),
            "candidates": json.loads(r["candidates_json"] or "[]"),
            "selected_feature_code": r["selected_feature_code"],
            "compliance_refs": json.loads(r["compliance_refs_json"] or "[]"),
            "cert_refs": json.loads(r["cert_refs_json"] or "[]"),
            "ref_evidence": json.loads(r["ref_evidence_json"]) if r["ref_evidence_json"] else None,
            "needs_ai_review": int(r["needs_ai_review"] or 0),
            "reviewer_note": r["reviewer_note"] or "",
            "judged_at": r["judged_at"],
        })
    return {
        "project_code": proj["code"],
        "summary": _summarize_results(items),
        "items": items,
        "rfi_tsv": export_judgment_as_rfi_tsv(items) if items else "",
        "ai_followup_prompt": build_ai_followup_prompt(items) if items else "",
    }


def update_judgment(
    conn: sqlite3.Connection,
    req_code: str,
    final_decision: Optional[str] = None,
    selected_feature_code: Optional[str] = None,
    reviewer_note: Optional[str] = None,
    project_code: Optional[str] = None,
    actor: str = "web",
) -> Dict:
    proj = project_repo.get_project(conn, project_code)
    if proj is None:
        raise ValueError("활성 프로젝트가 없습니다.")
    rc = (req_code or "").strip()
    row = conn.execute(
        "SELECT id FROM rfp_judgment WHERE project_id = ? AND req_code = ?", (proj["id"], rc)
    ).fetchone()
    if row is None:
        raise KeyError(f"판정 결과를 찾을 수 없습니다: {rc}")
    sel = (selected_feature_code or "").strip() or None
    if sel and not conn.execute("SELECT 1 FROM feature WHERE code = ?", (sel,)).fetchone():
        raise ValueError(f"존재하지 않는 기능 코드입니다: {sel}")
    now = coredb.now_iso()
    with coredb.transaction(conn):
        conn.execute(
            "UPDATE rfp_judgment SET final_decision = COALESCE(?, final_decision), "
            "selected_feature_code = ?, reviewer_note = COALESCE(?, reviewer_note), updated_at = ? WHERE id = ?",
            (final_decision, sel, reviewer_note, now, row["id"]),
        )
        repo.write_audit(
            conn, now, "web", "rfp_judgment", "confirm",
            entity_code=f"{proj['code']}:{rc}", new_value=f"{final_decision or ''}|{sel or ''}", actor=actor,
        )
    return {"status": "saved", "project_code": proj["code"], "req_code": rc}
