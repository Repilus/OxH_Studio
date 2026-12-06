# -*- coding: utf-8 -*-
"""
core/services/health_service.py — 인증 엔티티 관리 및 7대 자산 건강도 진단 (Phase 1d)
"""
from __future__ import annotations

import datetime as _dt
import sqlite3
from pathlib import Path
from typing import Dict, List, Optional

from core import db as coredb
from core.repositories import base as repo
from core.validators.save_validator import IMAGE_EXTS, IMAGE_TYPES, parse_date_strict

CERT_WARN_DAYS = 30


def seed_certifications_from_assets(conn: sqlite3.Connection) -> int:
    """asset(asset_type='CERT') 및 연결된 feature에서 certification 테이블을 멱등 시드합니다."""
    rows = conn.execute(
        "SELECT a.code AS asset_code, a.valid_until, a.note, "
        "f.code AS feature_code, f.category_m, f.product_code, f.cert_ref "
        "FROM asset a "
        "LEFT JOIN feature f ON f.asset_code = a.code AND f.status <> 'deprecated' "
        "WHERE a.asset_type = 'CERT' AND a.status <> 'deprecated' "
        "ORDER BY a.code"
    ).fetchall()

    now = coredb.now_iso()
    inserted = 0
    with coredb.transaction(conn):
        for r in rows:
            code = r["asset_code"]
            if conn.execute("SELECT 1 FROM certification WHERE code = ?", (code,)).fetchone():
                continue
            name = (r["category_m"] or r["cert_ref"] or code).strip()
            conn.execute(
                "INSERT INTO certification (code, name, issuer, cert_number, issued_at, valid_until, "
                "asset_code, product_code, status, note, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'verified', ?, ?, ?)",
                (code, name, None, r["cert_ref"], None, r["valid_until"], code, r["product_code"], r["note"], now, now),
            )
            inserted += 1
    return inserted


def list_certifications(conn: sqlite3.Connection) -> List[Dict]:
    seed_certifications_from_assets(conn)
    rows = conn.execute("SELECT * FROM certification WHERE status <> 'deprecated' ORDER BY code").fetchall()
    today = _dt.date.today()
    out = []
    for r in rows:
        d = dict(r)
        dt_val, ok = parse_date_strict(d.get("valid_until"))
        if not d.get("valid_until"):
            d["expiry_status"] = "missing"
            d["days_left"] = None
        elif not ok or dt_val is None:
            d["expiry_status"] = "invalid"
            d["days_left"] = None
        else:
            left = (dt_val - today).days
            d["days_left"] = left
            d["expiry_status"] = "expired" if left < 0 else ("expiring" if left <= CERT_WARN_DAYS else "ok")
        out.append(d)
    return out


def upsert_certification(conn: sqlite3.Connection, rec: Dict, actor: str = "web") -> Dict:
    code = str(rec.get("code") or "").strip().upper()
    if not code:
        raise ValueError("인증 코드(code)는 필수입니다.")
    name = str(rec.get("name") or code).strip()
    valid_until = (str(rec.get("valid_until") or "").strip()) or None
    if valid_until:
        _, ok = parse_date_strict(valid_until)
        if not ok:
            raise ValueError(f"만료일 형식이 올바르지 않습니다(YYYY-MM-DD): {valid_until}")

    asset_code = (str(rec.get("asset_code") or "").strip().upper()) or None
    if asset_code and not conn.execute("SELECT 1 FROM asset WHERE code = ?", (asset_code,)).fetchone():
        asset_code = None

    now = coredb.now_iso()
    with coredb.transaction(conn):
        conn.execute(
            "INSERT INTO certification (code, name, issuer, cert_number, issued_at, valid_until, "
            "asset_code, product_code, status, note, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) "
            "ON CONFLICT(code) DO UPDATE SET name=excluded.name, issuer=excluded.issuer, "
            "cert_number=excluded.cert_number, issued_at=excluded.issued_at, valid_until=excluded.valid_until, "
            "asset_code=excluded.asset_code, product_code=excluded.product_code, status=excluded.status, "
            "note=excluded.note, updated_at=excluded.updated_at",
            (
                code, name, rec.get("issuer"), rec.get("cert_number"), rec.get("issued_at"), valid_until,
                asset_code, rec.get("product_code"), rec.get("status") or "verified", rec.get("note"), now, now,
            ),
        )
        # 연결된 asset.valid_until도 단일 원천으로 동기화
        if asset_code:
            conn.execute(
                "UPDATE asset SET valid_until = ?, revision = revision + 1, updated_at = ?, updated_by = ? WHERE code = ?",
                (valid_until, now, actor, asset_code),
            )
        repo.write_audit(conn, now, "web", "certification", "upsert", entity_code=code, new_value=valid_until, actor=actor)
    return {"status": "saved", "code": code}


def evaluate_asset_health(conn: sqlite3.Connection, auto_images_dir: Optional[Path] = None) -> Dict:
    """7대 자산 건강도 지표와 항목별 상세 목록을 계산합니다."""
    seed_certifications_from_assets(conn)
    today = _dt.date.today()

    # 1) 인증서 만료 / 임박 / 공란
    certs = list_certifications(conn)
    cert_issues = [
        {"code": c["code"], "name": c["name"], "valid_until": c["valid_until"] or "(미입력)", "status": c["expiry_status"], "days_left": c["days_left"]}
        for c in certs if c["expiry_status"] != "ok"
    ]

    # 2) 기능 참조 이미지 누락 & 3) 디스크 고아 이미지
    feats = conn.execute(
        "SELECT code, category_m, asset_type, asset_code, title_short, short_status, status, verified_at, review_cycle_days "
        "FROM feature WHERE status <> 'deprecated' ORDER BY code"
    ).fetchall()
    referenced_imgs = set()
    missing_images = []
    short_text_gaps = []
    stale_reviews = []

    for f in feats:
        at = (f["asset_type"] or "").upper()
        ac = (f["asset_code"] or "").upper()
        if at in IMAGE_TYPES and ac:
            referenced_imgs.add((at, ac))
            if auto_images_dir and not any((auto_images_dir / at / f"{ac}{ext}").is_file() for ext in IMAGE_EXTS):
                missing_images.append({"code": f["code"], "title": f["category_m"], "expected": f"{at}/{ac}.png"})
        no_ts = not (f["title_short"] or "").strip()
        auto_bs = "자동초안" in (f["short_status"] or "")
        if no_ts or auto_bs:
            short_text_gaps.append({
                "code": f["code"],
                "title": f["category_m"],
                "missing_title_short": no_ts,
                "unreviewed_body_short": auto_bs,
            })
        if f["verified_at"] and f["review_cycle_days"]:
            vdt, ok = parse_date_strict(f["verified_at"])
            if ok and vdt and (today - vdt).days > int(f["review_cycle_days"]):
                stale_reviews.append({
                    "entity": "feature", "code": f["code"], "title": f["category_m"],
                    "verified_at": f["verified_at"], "days_overdue": (today - vdt).days - int(f["review_cycle_days"]),
                })

    orphan_images = []
    if auto_images_dir and auto_images_dir.is_dir():
        for p in sorted(auto_images_dir.rglob("*")):
            if p.is_file() and p.suffix.lower() in IMAGE_EXTS:
                key = (p.parent.name.upper(), p.stem.upper())
                if key not in referenced_imgs:
                    orphan_images.append({"rel_path": p.relative_to(auto_images_dir).as_posix(), "code_guess": key[1]})

    # 4) 미검수 자산
    unreviewed_assets = [
        {"code": r["code"], "asset_type": r["asset_type"], "used_by": r["used_by_raw"] or ""}
        for r in conn.execute(
            "SELECT code, asset_type, used_by_raw FROM asset WHERE status <> 'deprecated' AND COALESCE(TRIM(review_status), '') = '' ORDER BY code"
        ).fetchall()
    ]

    # 6) 제품 코드 미연결 실적
    unmapped_ref_products = [
        {"code": r["code"], "client": r["client_name"], "raw_product": r["supplied_product_raw"] or ""}
        for r in conn.execute(
            "SELECT code, client_name, supplied_product_raw FROM reference_record WHERE status <> 'deprecated' AND product_code IS NULL ORDER BY code"
        ).fetchall()
    ]

    # 8) 경쟁사 비교 포인트 6개월(180일) 경과 재확인 필요 (Phase 2b)
    stale_competitor_points = []
    comp_total = 0
    comp_pt_total = 0
    has_comp_table = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='competitor_point'"
    ).fetchone()
    if has_comp_table:
        comp_total = conn.execute("SELECT COUNT(*) FROM competitor WHERE status <> 'deprecated'").fetchone()[0]
        crows = conn.execute(
            "SELECT p.id, c.code AS comp_code, c.name AS comp_name, p.capability_axis, p.topic, p.verified_at "
            "FROM competitor_point p JOIN competitor c ON c.id = p.competitor_id "
            "WHERE p.status <> 'deprecated' AND c.status <> 'deprecated' ORDER BY p.verified_at, p.id"
        ).fetchall()
        comp_pt_total = len(crows)
        for cr in crows:
            vdt, ok = parse_date_strict(cr["verified_at"] or "")
            days = (today - vdt).days if (ok and vdt) else None
            if days is None or days > 180:
                stale_competitor_points.append({
                    "id": cr["id"],
                    "competitor_code": cr["comp_code"],
                    "competitor_name": cr["comp_name"],
                    "capability_axis": cr["capability_axis"],
                    "topic": cr["topic"],
                    "verified_at": cr["verified_at"] or "(미입력)",
                    "days_since_verified": days,
                })

    # 전체 요약 카운트
    comp_cnt = conn.execute("SELECT COUNT(*) FROM compliance_clause").fetchone()[0]
    summary = {
        "cert_issues": len(cert_issues),
        "missing_images": len(missing_images),
        "orphan_images": len(orphan_images),
        "unreviewed_assets": len(unreviewed_assets),
        "short_text_gaps": len(short_text_gaps),
        "unmapped_ref_products": len(unmapped_ref_products),
        "stale_reviews": len(stale_reviews),
        "stale_competitor_points": len(stale_competitor_points),
        "total_attention": (
            len(cert_issues) + len(missing_images) + len(unmapped_ref_products)
            + len(stale_reviews) + len(stale_competitor_points)
        ),
        "totals": {
            "features_active": len(feats),
            "certifications": len(certs),
            "compliance_clauses": comp_cnt,
            "competitors": comp_total,
            "competitor_points": comp_pt_total,
        },
    }

    return {
        "summary": summary,
        "details": {
            "cert_issues": cert_issues,
            "missing_images": missing_images[:100],
            "orphan_images": orphan_images[:100],
            "unreviewed_assets": unreviewed_assets[:100],
            "short_text_gaps": short_text_gaps[:100],
            "unmapped_ref_products": unmapped_ref_products,
            "stale_reviews": stale_reviews,
            "stale_competitor_points": stale_competitor_points[:100],
        },
    }
