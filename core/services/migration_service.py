# -*- coding: utf-8 -*-
"""
core/services/migration_service.py — 마스터 엑셀 → oxh.db 재구축 (Phase 1a)

- 재실행 가능: 매번 기존 DB를 99_구버전_백업에 백업한 뒤 새로 만듭니다.
- 1b 전환 후(meta.cutover_at 존재)에는 force 없이 재구축하지 않습니다.
- 원문은 그대로 보존하고, 매핑에 없는 열은 extra_json으로 보존합니다.
"""
from __future__ import annotations

import hashlib
import json
import re
import shutil
import tempfile
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Optional

import openpyxl

from core import db as coredb
from core import seeds
from core import sheet_map as sm
from core.repositories import base as repo
from core.services.excel_io import dumps, json_safe, read_data_rows, to_text

_SPLIT_IDS = re.compile(r"[,，、;；\r\n\t|]+")
_PAREN = re.compile(r"\s*[\(（][^\)）]*[\)）]")
IMAGE_TYPES = ("UI", "DIAG", "CERT")
IMAGE_EXTS = (".png", ".jpg", ".jpeg")


class MigrationBlocked(RuntimeError):
    pass


@dataclass
class MigrationReport:
    source_file: str = ""
    source_sha256: str = ""
    db_path: str = ""
    backup_path: Optional[str] = None
    project_code: str = ""
    counts: Dict[str, Dict[str, int]] = field(default_factory=dict)   # 시트 → {excel, db}
    type_conversions: List[str] = field(default_factory=list)
    code_trimmed: List[str] = field(default_factory=list)
    extra_columns: Dict[str, List[str]] = field(default_factory=dict)
    unresolved_ids: List[str] = field(default_factory=list)
    unmapped_products: Dict[str, int] = field(default_factory=dict)
    baseline: Dict[str, object] = field(default_factory=dict)

    def ok(self) -> bool:
        return all(v["excel"] == v["db"] for v in self.counts.values())

    def lines(self) -> List[str]:
        out = [
            "=" * 76,
            " [OxH Studio] 마스터 엑셀 → DB 이관 리포트 (Phase 1a)",
            "=" * 76,
            f" • 원본 엑셀 : {self.source_file}",
            f" • SHA256    : {self.source_sha256}",
            f" • 대상 DB   : {self.db_path}",
            f" • 기존 DB 백업 : {self.backup_path or '(없음 · 최초 생성)'}",
            f" • 등록 프로젝트 : {self.project_code}",
            "",
            "[1] 시트별 이관 건수 (엑셀 행 = DB 행 이어야 정상)",
        ]
        for sheet, c in self.counts.items():
            mark = "OK " if c["excel"] == c["db"] else "불일치"
            out.append(f"  - [{mark}] {sheet}: 엑셀 {c['excel']:,} → DB {c['db']:,}")
        out += ["", f"[2] 형 변환(숫자·날짜 → 텍스트) {len(self.type_conversions)}건"]
        out += [f"  - {x}" for x in self.type_conversions[:30]]
        out += ["", f"[3] 코드 앞뒤 공백 제거 {len(self.code_trimmed)}건"]
        out += [f"  - {x}" for x in self.code_trimmed[:30]]
        out += ["", "[4] 매핑 외 열(extra_json으로 보존)"]
        out += [f"  - {s}: {', '.join(cols)}" for s, cols in self.extra_columns.items() if cols] or ["  - 없음"]
        out += ["", f"[5] 스토리보드 매핑 중 DB에 없는 코드 {len(self.unresolved_ids)}건 (원문은 보존됨)"]
        out += [f"  - {x}" for x in self.unresolved_ids[:50]]
        out += ["", f"[6] 표준 제품 코드로 연결하지 못한 실적·기능 제품 표기 {sum(self.unmapped_products.values())}건"]
        out += [f"  - '{k}': {v}건" for k, v in sorted(self.unmapped_products.items(), key=lambda x: -x[1])]
        out += ["", "[7] 현재 데이터 상태 기준선 (이관 후 개선 추적용)"]
        out += [f"  - {k}: {v}" for k, v in self.baseline.items()]
        out += ["", f"[판정] {'정상 — 데이터 손실 없음' if self.ok() else '확인 필요 — 건수 불일치'}"]
        return out


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _remove_db_files(db_path: Path) -> None:
    for suffix in ("", "-wal", "-shm"):
        p = Path(str(db_path) + suffix)
        if p.exists():
            p.unlink()


def _next_project_code(year: int, existing: List[str]) -> str:
    prefix = f"PRJ-{year}-"
    nums = [int(c[len(prefix):]) for c in existing if c.startswith(prefix) and c[len(prefix):].isdigit()]
    return f"{prefix}{(max(nums) + 1) if nums else 1:03d}"


def _product_lookup() -> Dict[str, str]:
    return {name: code for code, name, _ in seeds.PRODUCTS}


def _match_product(raw: Optional[str], lookup: Dict[str, str]) -> Optional[str]:
    if not raw:
        return None
    s = raw.strip()
    if s in lookup:
        return lookup[s]
    base = _PAREN.sub("", s).strip()
    return lookup.get(base)


def _convert_row(sheet: str, excel_row: int, values: Dict[str, object], cols: Dict[str, str],
                 report: MigrationReport) -> Dict[str, Optional[str]]:
    out: Dict[str, Optional[str]] = {}
    for key, col in cols.items():
        if key not in values:
            continue
        txt, converted = to_text(values[key])
        if converted:
            report.type_conversions.append(f"{sheet} {excel_row}행 {key}: {values[key]!r} → '{txt}'")
        out[col] = txt
    return out


def _extra(values: Dict[str, object], known: set, f_cols: set) -> Optional[str]:
    extra = {k: json_safe(v) for k, v in values.items() if k not in known and k not in f_cols and v is not None}
    return dumps(extra)


def _clean_code(sheet: str, excel_row: int, raw, report: MigrationReport) -> str:
    txt, _ = to_text(raw)
    code = (txt or "").strip()
    if txt != code:
        report.code_trimmed.append(f"{sheet} {excel_row}행: '{txt}' → '{code}'")
    return code


def _migrate_into(conn, wb, report: MigrationReport, auto_images: Path) -> None:
    now = coredb.now_iso()

    # 0) 분류체계·제품 시드
    tax = []
    for i, (code, label, kw) in enumerate(seeds.SECTORS):
        tax.append({"kind": "sector", "code": code, "label": label, "sort": i, "match_keywords": kw, "extra_json": None})
    for i, (code, label) in enumerate(seeds.ASSET_TYPES):
        tax.append({"kind": "asset_type", "code": code, "label": label, "sort": i, "match_keywords": None, "extra_json": None})
    for i, (code, label, extra) in enumerate(seeds.LAYOUTS):
        tax.append({"kind": "layout", "code": code, "label": label, "sort": i, "match_keywords": None, "extra_json": extra})
    for i, tag in enumerate(seeds.PRODUCT_TAGS):
        tax.append({"kind": "product_tag", "code": tag, "label": tag, "sort": i, "match_keywords": None, "extra_json": None})
    repo.insert_rows(conn, "product", [
        {"code": c, "name": n, "product_line": line, "status": "verified", "created_at": now, "updated_at": now}
        for c, n, line in seeds.PRODUCTS
    ])
    plookup = _product_lookup()

    # 1) 프로젝트 (현재 엑셀의 사업 = 첫 프로젝트)
    cfg_ws = wb[sm.CONFIG_SHEET]
    cfg_vals = {}
    for key, row in sm.CONFIG_CELLS:
        txt, converted = to_text(cfg_ws.cell(row, sm.CONFIG_VALUE_COL).value)
        if converted:
            report.type_conversions.append(f"{sm.CONFIG_SHEET} C{row} {key} → '{txt}'")
        cfg_vals[key] = txt
    proj_code = _next_project_code(datetime.now().year, [])
    proj_id = repo.insert_row(conn, "project", {
        "code": proj_code, "name": cfg_vals.get("Project_Name") or "이관 프로젝트",
        "client_name": cfg_vals.get("Client_Name"), "status": "active", "created_at": now, "updated_at": now,
    })
    report.project_code = proj_code
    repo.insert_rows(conn, "project_config", [{"project_id": proj_id, "key": k, "value": v} for k, v in cfg_vals.items()])

    meta_common = {"created_at": now, "updated_at": now, "updated_by": "migration", "revision": 1}

    # 2) 자산
    headers, f_cols, rows = read_data_rows(wb[sm.ASSET["sheet"]])
    known = set(sm.ASSET["cols"])
    report.extra_columns[sm.ASSET["sheet"]] = sorted(set(headers) - known - f_cols)
    asset_rows = []
    for r, vals in rows:
        rec = _convert_row(sm.ASSET["sheet"], r, vals, sm.ASSET["cols"], report)
        rec["code"] = _clean_code(sm.ASSET["sheet"], r, vals.get("Asset_Code"), report)
        rec.update(sheet_row=r, status="verified", extra_json=_extra(vals, known, f_cols), **meta_common)
        asset_rows.append(rec)
    repo.insert_rows(conn, "asset", asset_rows)
    asset_valid = {a["code"]: a.get("valid_until") for a in asset_rows}
    report.counts[sm.ASSET["sheet"]] = {"excel": len(rows), "db": repo.count(conn, "asset")}

    # 3) 기능
    headers, f_cols, rows = read_data_rows(wb[sm.FEATURE["sheet"]])
    known = set(sm.FEATURE["cols"]) | sm.FEATURE["derived"]
    report.extra_columns[sm.FEATURE["sheet"]] = sorted(set(headers) - known - f_cols)
    feat_rows = []
    for r, vals in rows:
        rec = _convert_row(sm.FEATURE["sheet"], r, vals, sm.FEATURE["cols"], report)
        rec["code"] = _clean_code(sm.FEATURE["sheet"], r, vals.get("Func_ID"), report)
        rec["product_name"] = rec.get("product_name") or ""
        pcode = _match_product(rec["product_name"], plookup)
        if not pcode and rec["product_name"]:
            report.unmapped_products[rec["product_name"]] = report.unmapped_products.get(rec["product_name"], 0) + 1
        rec["product_code"] = pcode
        a_code = (rec.get("asset_code") or "").strip() or None
        rec["asset_code"] = a_code if a_code in asset_valid else None
        if a_code and a_code not in asset_valid:
            # 자산_대장에 없는 코드는 원문 보존 후 리포트 (현재 데이터 0건)
            ex = json.loads(_extra(vals, known, f_cols) or "{}")
            ex["Asset_Code"] = a_code
            rec["_extra_override"] = dumps(ex)
            report.unresolved_ids.append(f"기능_DB {r}행 {rec['code']}: 자산_대장에 없는 Asset_Code '{a_code}'")
        # Valid_Until(J열)은 자산_대장과 다를 때만 extra로 보존 (현재 불일치 0건)
        fv, _ = to_text(vals.get("Valid_Until"))
        extra = rec.pop("_extra_override", None) or _extra(vals, known, f_cols)
        if fv != (asset_valid.get(rec["asset_code"]) if rec["asset_code"] else None):
            ex = json.loads(extra or "{}")
            ex["Valid_Until"] = fv
            extra = dumps(ex)
        is_new = rec["code"].upper().startswith(sm.SG_NEW_PREFIX)
        rec.update(
            sheet_row=r, status="draft" if is_new else "verified",
            origin_project_id=proj_id if is_new else None,
            extra_json=extra, **meta_common,
        )
        feat_rows.append(rec)
    repo.insert_rows(conn, "feature", feat_rows)
    report.counts[sm.FEATURE["sheet"]] = {"excel": len(rows), "db": repo.count(conn, "feature")}

    # 4) 인력 (+ 개인정보 분리)
    headers, f_cols, rows = read_data_rows(wb[sm.PERSONNEL["sheet"]])
    known = set(sm.PERSONNEL["cols"]) | set(sm.PERSONNEL["private_cols"])
    report.extra_columns[sm.PERSONNEL["sheet"]] = sorted(set(headers) - known - f_cols)
    pub, priv = [], []
    for r, vals in rows:
        rec = _convert_row(sm.PERSONNEL["sheet"], r, vals, sm.PERSONNEL["cols"], report)
        rec["code"] = _clean_code(sm.PERSONNEL["sheet"], r, vals.get("HR_ID"), report)
        rec.update(sheet_row=r, status="verified", extra_json=_extra(vals, known, f_cols), **meta_common)
        pub.append(rec)
        p = _convert_row(sm.PERSONNEL["sheet"], r, vals, sm.PERSONNEL["private_cols"], report)
        p["code"] = rec["code"]
        priv.append(p)
    repo.insert_rows(conn, "personnel", pub)
    repo.insert_rows(conn, "personnel_private", priv)
    report.counts[sm.PERSONNEL["sheet"]] = {"excel": len(rows), "db": repo.count(conn, "personnel")}

    # 5) 실적
    headers, f_cols, rows = read_data_rows(wb[sm.REFERENCE["sheet"]])
    known = set(sm.REFERENCE["cols"])
    report.extra_columns[sm.REFERENCE["sheet"]] = sorted(set(headers) - known - f_cols)
    ref_rows = []
    for r, vals in rows:
        rec = _convert_row(sm.REFERENCE["sheet"], r, vals, sm.REFERENCE["cols"], report)
        rec["code"] = _clean_code(sm.REFERENCE["sheet"], r, vals.get("Ref_ID"), report)
        raw_p = rec.get("supplied_product_raw")
        pcode = _match_product(raw_p, plookup)
        if not pcode and raw_p:
            report.unmapped_products[raw_p] = report.unmapped_products.get(raw_p, 0) + 1
        rec["product_code"] = pcode
        rec.update(sheet_row=r, status="verified", extra_json=_extra(vals, known, f_cols), **meta_common)
        ref_rows.append(rec)
    repo.insert_rows(conn, "reference_record", ref_rows)
    report.counts[sm.REFERENCE["sheet"]] = {"excel": len(rows), "db": repo.count(conn, "reference_record")}

    # 6) RFP 요구사항
    headers, f_cols, rows = read_data_rows(wb[sm.REQUIREMENT["sheet"]])
    known = set(sm.REQUIREMENT["cols"])
    report.extra_columns[sm.REQUIREMENT["sheet"]] = sorted(set(headers) - known - f_cols)
    req_rows = []
    for r, vals in rows:
        rec = _convert_row(sm.REQUIREMENT["sheet"], r, vals, sm.REQUIREMENT["cols"], report)
        rec["req_code"] = _clean_code(sm.REQUIREMENT["sheet"], r, vals.get("Req_ID"), report)
        rec.update(project_id=proj_id, sort=r, extra_json=_extra(vals, known, f_cols))
        req_rows.append(rec)
    repo.insert_rows(conn, "requirement", req_rows)
    report.counts[sm.REQUIREMENT["sheet"]] = {"excel": len(rows), "db": repo.count(conn, "requirement", {"project_id": proj_id})}

    # 7) 스토리보드 (+ 매핑 정규화)
    feat_codes = {f["code"].upper(): f["code"] for f in feat_rows}
    hr_codes = {p["code"].upper(): p["code"] for p in pub}
    ref_codes = {x["code"].upper(): x["code"] for x in ref_rows}
    headers, f_cols, rows = read_data_rows(wb[sm.STORYBOARD["sheet"]])
    known = set(sm.STORYBOARD["cols"]) | sm.STORYBOARD["derived"]
    report.extra_columns[sm.STORYBOARD["sheet"]] = sorted(set(headers) - known - f_cols)
    item_total = 0
    for r, vals in rows:
        rec = _convert_row(sm.STORYBOARD["sheet"], r, vals, sm.STORYBOARD["cols"], report)
        rec["slide_no"] = _clean_code(sm.STORYBOARD["sheet"], r, vals.get("Slide_No"), report)
        layout = (rec.get("layout_code") or "").strip().upper()
        raw_ids, _ = to_text(vals.get("Mapped_IDs"))
        tokens = [t.strip() for t in _SPLIT_IDS.split(raw_ids or "") if t.strip()]
        items, unresolved = [], []
        for seq, tok in enumerate(tokens, start=1):
            up = tok.upper()
            item = {"seq": seq, "feature_code": None, "personnel_code": None, "reference_code": None, "req_code": None}
            if layout == sm.TABLE_COMPLIANCE:
                item["req_code"] = up
            elif up.startswith(sm.PERSONNEL_PREFIX) and up in hr_codes:
                item["personnel_code"] = hr_codes[up]
            elif up.startswith(sm.REFERENCE_PREFIX) and up in ref_codes:
                item["reference_code"] = ref_codes[up]
            elif up in feat_codes:
                item["feature_code"] = feat_codes[up]
            else:
                unresolved.append({"seq": seq, "code": tok})
                report.unresolved_ids.append(f"스토리보드 {r}행 {rec['slide_no']}: '{tok}'")
                continue
            items.append(item)
        rec.update(project_id=proj_id, sort=r, unresolved_json=dumps(unresolved),
                   extra_json=_extra(vals, known, f_cols))
        slide_id = repo.insert_row(conn, "storyboard_slide", rec)
        for it in items:
            it["slide_id"] = slide_id
        item_total += repo.insert_rows(conn, "storyboard_item", items)
    report.counts[sm.STORYBOARD["sheet"]] = {
        "excel": len(rows), "db": repo.count(conn, "storyboard_slide", {"project_id": proj_id})}
    report.baseline["스토리보드 매핑 코드 수"] = item_total

    # 8) 보조 시트 원형 보관
    for sname in sm.LEGACY_SHEETS:
        if sname not in wb.sheetnames:
            continue
        ws = wb[sname]
        legacy = []
        for r in range(1, ws.max_row + 1):
            cells = [json_safe(ws.cell(r, c).value) for c in range(1, ws.max_column + 1)]
            while cells and cells[-1] is None:
                cells.pop()
            if cells:
                legacy.append({"sheet_name": sname, "row_no": r, "cells_json": json.dumps(cells, ensure_ascii=False)})
        repo.insert_rows(conn, "legacy_sheet_row", legacy)
        report.counts[f"{sname} (원형 보관)"] = {"excel": len(legacy), "db": repo.count(conn, "legacy_sheet_row", {"sheet_name": sname})}

    repo.insert_rows(conn, "taxonomy", tax + [
        {"kind": "category_l", "code": c, "label": c, "sort": i, "match_keywords": None, "extra_json": None}
        for i, c in enumerate(sorted({f.get("category_l") for f in feat_rows if f.get("category_l")}))
    ])

    # 9) 기준선 지표
    missing_img, cert_no_expiry = 0, 0
    referenced = set()
    for f in feat_rows:
        at = (f.get("asset_type") or "").upper()
        code = f.get("asset_code")
        if at in IMAGE_TYPES and code:
            referenced.add((at, code.upper()))
            if not any((auto_images / at / f"{code}{ext}").exists() for ext in IMAGE_EXTS):
                missing_img += 1
            if at == "CERT" and not asset_valid.get(code):
                cert_no_expiry += 1
    on_disk = {(p.parent.name.upper(), p.stem.upper()) for p in auto_images.rglob("*")
               if p.is_file() and p.suffix.lower() in IMAGE_EXTS} if auto_images.exists() else set()
    report.baseline.update({
        "SG-NEW 임시 코드(draft)": sum(1 for f in feat_rows if f["status"] == "draft"),
        "이미지 파일 누락(기능 참조 기준)": missing_img,
        "미연결 이미지 파일(디스크에만 존재)": len(on_disk - referenced),
        "인증서 만료일 공란": cert_no_expiry,
        "자산 검수 상태 공란": sum(1 for a in asset_rows if not (a.get("review_status") or "").strip()),
        "Title_Short 공란": sum(1 for f in feat_rows if not (f.get("title_short") or "").strip()),
        "Body_Short 자동초안(검수 필요)": sum(1 for f in feat_rows if "자동초안" in (f.get("short_status") or "")),
        "제품 표기 분포(실적)": dict(Counter(x.get("product_code") or "(미연결)" for x in ref_rows)),
    })


def run_migration(excel_path: Path, db_path: Path, backup_dir: Path, auto_images: Path,
                  dry_run: bool = False, force: bool = False) -> MigrationReport:
    excel_path = Path(excel_path)
    db_path = Path(db_path)
    report = MigrationReport(source_file=str(excel_path), source_sha256=_sha256(excel_path), db_path=str(db_path))

    # 전환 후 재구축 차단
    if db_path.exists() and not dry_run:
        conn = coredb.connect(db_path)
        try:
            cut = coredb.get_meta(conn, "cutover_at")
        finally:
            conn.close()
        if cut and not force:
            raise MigrationBlocked(f"이미 DB 전환({cut})이 끝났습니다. 엑셀 재구축은 --force로만 가능합니다.")

    work_dir = Path(tempfile.mkdtemp(prefix="oxh_migrate_"))
    work_db = work_dir / "oxh_build.db"
    wb = openpyxl.load_workbook(excel_path, data_only=False)
    try:
        conn = coredb.connect(work_db)
        try:
            with coredb.transaction(conn):
                _migrate_into(conn, wb, report, auto_images)
                coredb.set_meta(conn, "schema_version", str(coredb.schema_version(conn)))
                coredb.set_meta(conn, "source_file", excel_path.name)
                coredb.set_meta(conn, "source_sha256", report.source_sha256)
                coredb.set_meta(conn, "migrated_at", coredb.now_iso())
                coredb.set_meta(conn, "template_file", excel_path.name)
                repo.write_audit(conn, coredb.now_iso(), "migrate", "database", "rebuild",
                                 reason=f"{excel_path.name} sha256={report.source_sha256[:16]}", actor="migration")
            conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            fk_errors = conn.execute("PRAGMA foreign_key_check").fetchall()
            if fk_errors:
                raise RuntimeError(f"외래키 위반 {len(fk_errors)}건: {[tuple(x) for x in fk_errors[:5]]}")
        finally:
            conn.close()

        if not dry_run:
            if db_path.exists():
                report.backup_path = str(coredb.backup(db_path, backup_dir, tag="pre_rebuild"))
                _remove_db_files(db_path)
            db_path.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(work_db, db_path)
    finally:
        wb.close()
        shutil.rmtree(work_dir, ignore_errors=True)
    return report
