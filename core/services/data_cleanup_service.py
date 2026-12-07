# -*- coding: utf-8 -*-
"""
core/services/data_cleanup_service.py — Phase 4 데이터 정합성 정리 및 운영 보조 서비스

기능:
1. 고아(미연결) 이미지 자동 분류(deprecated_ref / unreferenced_other) 및 백업 폴더 안전 격리 · 복구
2. 누락 이미지 P0(현재 사업 사용중) / P1(표준 마스터) / P2(사업 전용) 우선순위 분류 및 엑셀 제작요청표 추출
3. 디스크 실존 + 활성 기능 연결 확인된 미검수 자산 일괄 '확인완료(자동)' 처리
"""
from __future__ import annotations

import json
import shutil
import sqlite3
from datetime import datetime
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Set, Tuple

import openpyxl
from openpyxl.styles import Alignment, Font, PatternFill

from core import db as coredb
from core.repositories import base as repo
from core.repositories import project_repo

IMAGE_TYPES = ("DIAG", "UI", "CERT")
IMAGE_EXTS = (".png", ".jpg", ".jpeg", ".webp")


def _active_and_deprecated_image_refs(conn: sqlite3.Connection) -> Tuple[Set[Tuple[str, str]], Set[str]]:
    active_refs: Set[Tuple[str, str]] = set()
    deprecated_codes: Set[str] = set()

    for r in conn.execute("SELECT asset_type, asset_code, status FROM feature").fetchall():
        at = (r["asset_type"] or "").upper()
        ac = (r["asset_code"] or "").upper()
        if not ac:
            continue
        if r["status"] != "deprecated" and at in IMAGE_TYPES:
            active_refs.add((at, ac))
        elif r["status"] == "deprecated":
            deprecated_codes.add(ac)

    for r in conn.execute("SELECT code, status FROM asset").fetchall():
        if r["status"] == "deprecated" and r["code"]:
            deprecated_codes.add(r["code"].upper())

    return active_refs, deprecated_codes


def analyze_orphan_images(conn: sqlite3.Connection, auto_images_dir: Path) -> Dict:
    active_refs, deprecated_codes = _active_and_deprecated_image_refs(conn)
    items: List[Dict] = []
    counts = {"deprecated_ref": 0, "unreferenced_other": 0}

    if auto_images_dir and auto_images_dir.is_dir():
        for p in sorted(auto_images_dir.rglob("*")):
            if not (p.is_file() and p.suffix.lower() in IMAGE_EXTS):
                continue
            folder = p.parent.name.upper()
            stem = p.stem.upper()
            if (folder, stem) in active_refs:
                continue
            rel = p.relative_to(auto_images_dir).as_posix()
            if stem in deprecated_codes or "_SG_NEW_" in stem:
                cat = "deprecated_ref"
                reason = "폐기(deprecated) 기능 또는 과거 SG-NEW 잔여 이미지"
            else:
                cat = "unreferenced_other"
                reason = "활성 기능 DB에서 참조하지 않는 미연결 이미지"
            counts[cat] += 1
            items.append({
                "rel_path": rel,
                "folder": folder,
                "code_guess": stem,
                "category": cat,
                "reason": reason,
                "size_kb": round(p.stat().st_size / 1024.0, 1),
            })

    return {
        "total": len(items),
        "counts": counts,
        "items": items,
    }


def archive_orphan_images(
    conn: sqlite3.Connection,
    auto_images_dir: Path,
    backup_dir: Path,
    categories: Iterable[str] = ("deprecated_ref",),
    dry_run: bool = True,
    actor: str = "web",
) -> Dict:
    cat_set = {c.strip() for c in categories if str(c).strip()}
    analysis = analyze_orphan_images(conn, auto_images_dir)
    targets = [it for it in analysis["items"] if it["category"] in cat_set]

    if dry_run:
        return {
            "status": "preview",
            "categories": sorted(cat_set),
            "target_count": len(targets),
            "total_orphans": analysis["total"],
            "counts": analysis["counts"],
            "sample": targets[:30],
        }

    if not targets:
        return {"status": "noop", "moved_count": 0, "archive_dir": None}

    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    archive_dir = Path(backup_dir) / f"orphan_archive_{ts}"
    archive_dir.mkdir(parents=True, exist_ok=True)

    moved: List[Dict] = []
    for it in targets:
        src = Path(auto_images_dir) / it["rel_path"]
        dst = archive_dir / it["rel_path"]
        if not src.is_file():
            continue
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(src), str(dst))
        moved.append({"rel_path": it["rel_path"], "category": it["category"]})

    manifest_path = archive_dir / "manifest.json"
    manifest_path.write_text(
        json.dumps({"archived_at": coredb.now_iso(), "moved_count": len(moved), "files": moved}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    now = coredb.now_iso()
    with coredb.transaction(conn):
        repo.write_audit(
            conn, now, "cleanup", "orphan_images", "archive",
            entity_code=archive_dir.name, new_value=f"{len(moved)}건 격리 ({','.join(sorted(cat_set))})", actor=actor,
        )

    return {
        "status": "archived",
        "moved_count": len(moved),
        "archive_dir": str(archive_dir),
        "archive_name": archive_dir.name,
    }


def restore_orphan_archive(archive_dir: Path, auto_images_dir: Path) -> Dict:
    manifest_path = Path(archive_dir) / "manifest.json"
    if not manifest_path.is_file():
        raise FileNotFoundError(f"복구 매니페스트를 찾을 수 없습니다: {manifest_path}")
    data = json.loads(manifest_path.read_text(encoding="utf-8"))
    restored = 0
    for f in data.get("files") or []:
        rel = f["rel_path"]
        src = Path(archive_dir) / rel
        dst = Path(auto_images_dir) / rel
        if src.is_file():
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(src), str(dst))
            restored += 1
    return {"status": "restored", "restored_count": restored, "from": str(archive_dir)}


def analyze_missing_images_priority(
    conn: sqlite3.Connection,
    auto_images_dir: Path,
    project_code: Optional[str] = None,
) -> Dict:
    proj = project_repo.get_project(conn, project_code)
    used_in_slides: Dict[str, List[str]] = {}
    if proj is not None:
        rows = conn.execute(
            "SELECT i.feature_code, s.slide_no FROM storyboard_item i "
            "JOIN storyboard_slide s ON s.id = i.slide_id "
            "WHERE s.project_id = ? AND i.feature_code IS NOT NULL ORDER BY s.sort",
            (proj["id"],),
        ).fetchall()
        for r in rows:
            used_in_slides.setdefault(r["feature_code"].upper(), []).append(r["slide_no"])

    feats = conn.execute(
        "SELECT code, product_name, category_l, category_m, asset_type, asset_code, diagram_guide, status "
        "FROM feature WHERE status <> 'deprecated' ORDER BY code"
    ).fetchall()

    items: List[Dict] = []
    counts = {"P0": 0, "P1": 0, "P2": 0}
    for f in feats:
        at = (f["asset_type"] or "").upper()
        ac = (f["asset_code"] or "").upper()
        if at not in IMAGE_TYPES or not ac:
            continue
        if auto_images_dir and any((auto_images_dir / at / f"{ac}{ext}").is_file() for ext in IMAGE_EXTS):
            continue
        slides = used_in_slides.get(f["code"].upper(), [])
        if slides:
            prio, plabel = "P0", "P0 (현재 사업 사용중)"
        elif f["status"] == "verified":
            prio, plabel = "P1", "P1 (표준 마스터 핵심)"
        else:
            prio, plabel = "P2", "P2 (사업 전용/후순위)"
        counts[prio] += 1
        items.append({
            "priority": prio,
            "priority_label": plabel,
            "code": f["code"],
            "product_name": f["product_name"] or "",
            "category_l": f["category_l"] or "",
            "title": f["category_m"] or "",
            "asset_type": at,
            "asset_code": ac,
            "expected_path": f"{at}/{ac}.png",
            "slides": slides,
            "diagram_guide": f["diagram_guide"] or "",
            "status": f["status"],
        })

    prio_rank = {"P0": 0, "P1": 1, "P2": 2}
    items.sort(key=lambda x: (prio_rank[x["priority"]], x["code"]))
    return {
        "project_code": proj["code"] if proj else "",
        "total": len(items),
        "counts": counts,
        "items": items,
    }


def export_missing_images_excel(
    conn: sqlite3.Connection,
    auto_images_dir: Path,
    out_path: Path,
    project_code: Optional[str] = None,
) -> Dict:
    data = analyze_missing_images_priority(conn, auto_images_dir, project_code=project_code)
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "누락이미지_제작요청표"

    headers = ["우선순위", "기능 코드", "제품", "대분류", "기능명", "자산유형", "필요 파일 경로", "사용 장표", "작도/캡처 가이드"]
    ws.append(headers)
    head_fill = PatternFill("solid", fgColor="1E293B")
    head_font = Font(bold=True, color="FFFFFF")
    for ci in range(1, len(headers) + 1):
        cell = ws.cell(1, ci)
        cell.fill = head_fill
        cell.font = head_font
        cell.alignment = Alignment(horizontal="center", vertical="center")

    prio_fills = {
        "P0": PatternFill("solid", fgColor="FFE3E3"),
        "P1": PatternFill("solid", fgColor="FFF4E6"),
        "P2": PatternFill("solid", fgColor="F1F3F5"),
    }
    for it in data["items"]:
        ws.append([
            it["priority_label"], it["code"], it["product_name"], it["category_l"],
            it["title"], it["asset_type"], it["expected_path"],
            ", ".join(it["slides"]), it["diagram_guide"],
        ])
        r = ws.max_row
        ws.cell(r, 1).fill = prio_fills.get(it["priority"], prio_fills["P2"])
        ws.cell(r, 1).font = Font(bold=(it["priority"] == "P0"))

    widths = [22, 15, 14, 14, 38, 10, 28, 16, 40]
    for ci, w in enumerate(widths, 1):
        ws.column_dimensions[openpyxl.utils.get_column_letter(ci)].width = w

    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    wb.save(out_path)
    return {
        "status": "exported",
        "file_path": str(out_path),
        "file_name": out_path.name,
        "total": data["total"],
        "counts": data["counts"],
    }


def auto_confirm_existing_assets(
    conn: sqlite3.Connection,
    auto_images_dir: Path,
    dry_run: bool = True,
    actor: str = "web",
) -> Dict:
    """디스크에 실제 이미지 파일이 존재하고 활성 기능에 연결된 미검수 자산을 일괄 '확인완료(자동)' 처리합니다."""
    active_refs, _ = _active_and_deprecated_image_refs(conn)
    active_codes = {ac for _, ac in active_refs}
    rows = conn.execute(
        "SELECT code, asset_type FROM asset "
        "WHERE status <> 'deprecated' AND COALESCE(TRIM(review_status), '') = '' ORDER BY code"
    ).fetchall()

    confirmable: List[str] = []
    remaining: List[str] = []
    for r in rows:
        code = (r["code"] or "").upper()
        at = (r["asset_type"] or "").upper()
        exists = bool(auto_images_dir and at in IMAGE_TYPES and any((auto_images_dir / at / f"{code}{ext}").is_file() for ext in IMAGE_EXTS))
        if exists and (code in active_codes or at == "CERT"):
            confirmable.append(code)
        else:
            remaining.append(code)

    if dry_run:
        return {
            "status": "preview",
            "total_unreviewed": len(rows),
            "confirmable_count": len(confirmable),
            "remaining_count": len(remaining),
            "sample_confirmable": confirmable[:20],
        }

    now = coredb.now_iso()
    with coredb.transaction(conn):
        for code in confirmable:
            conn.execute(
                "UPDATE asset SET review_status = '확인완료(자동)', revision = revision + 1, updated_at = ?, updated_by = ? WHERE code = ?",
                (now, actor, code),
            )
        if confirmable:
            repo.write_audit(
                conn, now, "cleanup", "asset", "auto_confirm",
                entity_code="BATCH", new_value=f"{len(confirmable)}건 확인완료(자동)", actor=actor,
            )
    return {
        "status": "confirmed",
        "confirmed_count": len(confirmable),
        "remaining_count": len(remaining),
    }
