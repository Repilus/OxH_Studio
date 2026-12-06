# -*- coding: utf-8 -*-
"""
OxH Studio (Engineered by odt.)
Module: compliance_manager.py (Phase 1d — SQLite SSoT 통합 버전)
Description: 보안 컴플라이언스 마스터 DB 매니저
             - 저장소: oxh.db (compliance_clause 테이블, Phase 1d 통합)
             - 최초 1회 자동 이관: compliance_clause가 비어 있고 기존 compliance_master_v0.1.json이 있으면 자동 이관
             - 기존 app.py / scripts/build_compliance_index.py 메서드 시그니처 100% 호환
Version: v0.5
"""

import json
import os
import re
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Optional

from core import db as coredb

MODULE_VERSION = "v0.5 (SQLite)"

COMPLIANCE_DOMAINS = [
    "① 공공 망분리·N2SF",
    "② 보안적합성·KCMVP·암호",
    "③ 금융권 망분리·전자금융",
    "④ 클라우드·제로트러스트·공급망",
    "⑤ 개인정보·ISMS-P·패스워드",
    "⑥ 국방·공공사업 참고",
]

PRODUCT_TAGS = [
    "망간자료전송",
    "CDS",
    "일방향(OW)",
    "패스워드관리",
    "시스템접근제어",
    "DB접근제어",
    "SSL 가시화",
    "SSL VPN",
    "공통·인증·제도",
]

LEGACY_TAG_MAP = {
    "망연계(SecureGate)": "망간자료전송",
    "망연계(양방향·스트리밍)": "망간자료전송",
    "CDS(교차도메인)": "CDS",
    "일방향전송(OW·DataDiode)": "일방향(OW)",
    "패스워드(PassGuard)": "패스워드관리",
    "계정·패스워드·인증(PassGuard·IAM)": "패스워드관리",
    "SSL가시화(BlueKeen VA)": "SSL 가시화",
    "VPN·구간암호화": "SSL VPN",
    "공통·인프라": "공통·인증·제도",
    "관리·정책·사업제도": "공통·인증·제도",
    "암호·KCMVP·PQC": "공통·인증·제도",
    "감사로그·취약점·자체보호": "공통·인증·제도",
    "클라우드·AI·공급망(CSAP·SBOM)": "공통·인증·제도",
    "네트워크·접근통제(방화벽·NAC·ZTNA)": "공통·인증·제도",
    "엔드포인트·콘텐츠보안(백신·DLP·CDR)": "공통·인증·제도",
}

FILE_EXT_PATTERN = re.compile(r"\.(pdf|hwp|hwpx|docx|doc|xlsx|pptx)$", re.IGNORECASE)


def strip_doc_extension(doc_name: str) -> str:
    cleaned = (doc_name or "").strip()
    return FILE_EXT_PATTERN.sub("", cleaned).strip()


def normalize_product_tags(tags: Optional[List[str]]) -> List[str]:
    if not tags:
        return ["공통·인증·제도"]
    normalized: List[str] = []
    for t in tags:
        clean_t = str(t or "").strip()
        if not clean_t:
            continue
        mapped = LEGACY_TAG_MAP.get(clean_t, clean_t)
        if mapped not in normalized:
            normalized.append(mapped)
    return normalized or ["공통·인증·제도"]


def build_source_line(
    location: str,
    doc_name: str,
    pub_ym: str,
    page: str,
    section: str = "",
) -> str:
    loc = (location or "보안 컴플라이언스 정리").replace("\n", " ").strip()
    doc = strip_doc_extension(doc_name).replace("\n", " ")
    ym = (pub_ym or "초판기준").replace("\n", " ").strip()
    pg = str(page or "").replace("p.", "").replace("P.", "").replace("\n", " ").strip()
    sec = (section or "").replace("\n", " ").strip()

    page_part = f"p.{pg}" if pg else "본문참조"
    if sec:
        return f"출처: {loc} / {doc} ({ym}) / {page_part} ({sec})"
    return f"출처: {loc} / {doc} ({ym}) / {page_part}"


def _build_search_blob(it: Dict) -> str:
    return " ".join([
        str(it.get("comp_id", "")),
        str(it.get("control_code", "")),
        str(it.get("title", "")),
        str(it.get("verbatim_text", "")),
        str(it.get("analysis_point", "")),
        str(it.get("source_line", "")),
        " ".join(it.get("product_tags") or []),
    ]).lower()


class ComplianceManager:
    """OxH Studio [10. 보안 컴플라이언스 DB] SQLite SSoT 매니저 (v0.5)"""

    def __init__(
        self,
        data_root: Optional[str] = None,
        db_filename: str = "compliance_master_v0.1.json",
        sqlite_path: Optional[Path] = None,
    ):
        self.data_dir = self._resolve_compliance_dir(data_root)
        self.legacy_json_path = self.data_dir / db_filename
        self.sqlite_path = Path(sqlite_path) if sqlite_path else coredb.default_db_path()
        self.db_path = self.sqlite_path  # 메타 API 호환
        self._data_root = data_root
        self._bootstrap_from_legacy_json()

    @staticmethod
    def _resolve_compliance_dir(data_root: Optional[str] = None) -> Path:
        if data_root:
            base = Path(data_root)
        elif os.environ.get("OXH_DATA_DIR"):
            base = Path(os.environ["OXH_DATA_DIR"])
        elif os.environ.get("OXH_WORKSPACE_DIR"):
            base = Path(os.environ["OXH_WORKSPACE_DIR"])
        else:
            here = Path(__file__).resolve().parent
            candidate_parent = here.parent if here.name == "scripts" else here
            sibling_data = candidate_parent.parent / "OxH_Studio_Data"
            base = sibling_data if sibling_data.exists() else (candidate_parent / "OxH_Studio_Data")
        return base / "04_컴플라이언스_원본"

    def _connect(self):
        return coredb.connect(self.sqlite_path)

    def _invalidate_cache(self) -> None:
        pass  # SQLite 직접 조회이므로 별도 캐시 무효화 불필요 (app.py 호환 유지)

    def _bootstrap_from_legacy_json(self) -> None:
        """compliance_clause가 비어 있고 기존 JSON 파일이 있으면 최초 1회 자동 이관."""
        self.data_dir.mkdir(parents=True, exist_ok=True)
        conn = self._connect()
        try:
            cnt = conn.execute("SELECT COUNT(*) FROM compliance_clause").fetchone()[0]
            if cnt == 0 and self.legacy_json_path.is_file():
                try:
                    payload = json.loads(self.legacy_json_path.read_text(encoding="utf-8"))
                    items = payload.get("items") or []
                    if items:
                        self._bulk_upsert_in_conn(conn, items, replace_auto=False)
                except Exception:
                    pass
        finally:
            conn.close()

    @staticmethod
    def _row_to_item(r) -> Dict:
        try:
            tags = json.loads(r["product_tags_json"] or "[]")
        except Exception:
            tags = ["공통·인증·제도"]
        return {
            "comp_id": r["comp_id"],
            "control_code": r["control_code"],
            "title": r["title"],
            "domain": r["domain"],
            "product_tags": normalize_product_tags(tags),
            "match_type": r["match_type"],
            "verbatim_text": r["verbatim_text"],
            "analysis_point": r["analysis_point"] or "",
            "location": r["location"] or "보안 컴플라이언스 정리",
            "doc_name": r["doc_name"] or "",
            "pub_ym": r["pub_ym"] or "",
            "page": r["page"] or "",
            "section": r["section"] or "",
            "source_line": r["source_line"] or "",
        }

    @staticmethod
    def _to_light_item(it: Dict) -> Dict:
        return {
            "comp_id": it.get("comp_id", ""),
            "control_code": it.get("control_code", ""),
            "title": it.get("title", ""),
            "domain": it.get("domain", ""),
            "product_tags": it.get("product_tags", []),
            "match_type": it.get("match_type", "직접근거"),
            "source_line": it.get("source_line", ""),
            "has_analysis": bool((it.get("analysis_point") or "").strip()),
        }

    def get_stats(self) -> Dict[str, int]:
        conn = self._connect()
        try:
            total = conn.execute("SELECT COUNT(*) FROM compliance_clause").fetchone()[0]
            similar = conn.execute("SELECT COUNT(*) FROM compliance_clause WHERE match_type = '(유사)'").fetchone()[0]
            return {"total_count": total, "direct_count": total - similar, "similar_count": similar}
        finally:
            conn.close()

    def load_items(self) -> List[Dict]:
        conn = self._connect()
        try:
            rows = conn.execute("SELECT * FROM compliance_clause ORDER BY comp_id").fetchall()
            return [self._row_to_item(r) for r in rows]
        finally:
            conn.close()

    def get_item_by_id(self, comp_id: str) -> Optional[Dict]:
        conn = self._connect()
        try:
            row = conn.execute("SELECT * FROM compliance_clause WHERE comp_id = ?", (comp_id,)).fetchone()
            return self._row_to_item(row) if row else None
        finally:
            conn.close()

    def _query_filtered(
        self,
        keyword: str = "",
        domains: Optional[List[str]] = None,
        products: Optional[List[str]] = None,
        include_similar: bool = True,
    ) -> List[Dict]:
        clauses = []
        params: list = []
        if not include_similar:
            clauses.append("match_type <> '(유사)'")
        if domains:
            placeholders = ",".join("?" for _ in domains)
            clauses.append(f"domain IN ({placeholders})")
            params.extend(domains)
        kw_tokens = [t for t in (keyword or "").strip().lower().split() if t]
        for tok in kw_tokens:
            clauses.append("search_blob LIKE ?")
            params.append(f"%{tok}%")

        where_sql = (" WHERE " + " AND ".join(clauses)) if clauses else ""
        conn = self._connect()
        try:
            rows = conn.execute(f"SELECT * FROM compliance_clause{where_sql} ORDER BY comp_id", params).fetchall()
        finally:
            conn.close()

        items = [self._row_to_item(r) for r in rows]
        if products:
            prod_set = set(products)
            items = [it for it in items if any(p in prod_set for p in it["product_tags"])]
        return items

    def search_items(
        self,
        keyword: str = "",
        domains: Optional[List[str]] = None,
        products: Optional[List[str]] = None,
        include_similar: bool = True,
    ) -> List[Dict]:
        return self._query_filtered(keyword, domains, products, include_similar)

    def search_items_paged(
        self,
        keyword: str = "",
        domains: Optional[List[str]] = None,
        products: Optional[List[str]] = None,
        include_similar: bool = True,
        offset: int = 0,
        limit: int = 100,
        light: bool = True,
    ) -> Dict:
        matched = self._query_filtered(keyword, domains, products, include_similar)
        total_matched = len(matched)
        safe_offset = max(0, offset)
        safe_limit = max(1, min(limit, 500))
        sliced = matched[safe_offset : safe_offset + safe_limit]
        page_items = [self._to_light_item(it) for it in sliced] if light else sliced
        return {
            "total_matched": total_matched,
            "offset": safe_offset,
            "limit": safe_limit,
            "count": len(page_items),
            "items": page_items,
        }

    def _prepare_item(self, item: Dict, fallback_seq: int) -> Dict:
        comp_id = (item.get("comp_id") or "").strip()
        if not comp_id:
            comp_id = f"COMP-{fallback_seq:05d}"
        item["comp_id"] = comp_id

        match_type = (item.get("match_type") or "직접근거").strip()
        item["match_type"] = "(유사)" if "유사" in match_type else "직접근거"
        item["product_tags"] = normalize_product_tags(item.get("product_tags"))

        if item.get("source_line"):
            one_line = " ".join(str(item["source_line"]).splitlines()).strip()
            one_line = re.sub(r"\.(pdf|hwp|hwpx|docx)\s*\(", " (", one_line, flags=re.IGNORECASE)
            item["source_line"] = one_line
        else:
            item["source_line"] = build_source_line(
                location=item.get("location", "보안 컴플라이언스 정리"),
                doc_name=item.get("doc_name", ""),
                pub_ym=item.get("pub_ym", ""),
                page=item.get("page", ""),
                section=item.get("section", ""),
            )
        return item

    def _upsert_one_in_conn(self, conn, prepared: Dict, now: str) -> None:
        blob = _build_search_blob(prepared)
        tags_json = json.dumps(prepared["product_tags"], ensure_ascii=False)
        conn.execute(
            "INSERT INTO compliance_clause ("
            "comp_id, control_code, title, domain, product_tags_json, match_type, verbatim_text, "
            "analysis_point, location, doc_name, pub_ym, page, section, source_line, search_blob, created_at, updated_at"
            ") VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?) "
            "ON CONFLICT(comp_id) DO UPDATE SET "
            "control_code=excluded.control_code, title=excluded.title, domain=excluded.domain, "
            "product_tags_json=excluded.product_tags_json, match_type=excluded.match_type, "
            "verbatim_text=excluded.verbatim_text, analysis_point=excluded.analysis_point, "
            "location=excluded.location, doc_name=excluded.doc_name, pub_ym=excluded.pub_ym, "
            "page=excluded.page, section=excluded.section, source_line=excluded.source_line, "
            "search_blob=excluded.search_blob, updated_at=excluded.updated_at",
            (
                prepared["comp_id"],
                str(prepared.get("control_code") or ""),
                str(prepared.get("title") or ""),
                str(prepared.get("domain") or COMPLIANCE_DOMAINS[0]),
                tags_json,
                prepared["match_type"],
                str(prepared.get("verbatim_text") or ""),
                str(prepared.get("analysis_point") or ""),
                str(prepared.get("location") or "보안 컴플라이언스 정리"),
                str(prepared.get("doc_name") or ""),
                str(prepared.get("pub_ym") or ""),
                str(prepared.get("page") or ""),
                str(prepared.get("section") or ""),
                str(prepared.get("source_line") or ""),
                blob,
                now,
                now,
            ),
        )

    def upsert_item(self, item: Dict) -> Dict:
        conn = self._connect()
        try:
            cnt = conn.execute("SELECT COUNT(*) FROM compliance_clause").fetchone()[0]
            prepared = self._prepare_item(dict(item), cnt + 1)
            now = coredb.now_iso()
            with coredb.transaction(conn):
                self._upsert_one_in_conn(conn, prepared, now)
            return prepared
        finally:
            conn.close()

    def _bulk_upsert_in_conn(self, conn, new_items: List[Dict], replace_auto: bool = False) -> int:
        saved_notes = {
            r[0]: r[1]
            for r in conn.execute("SELECT comp_id, analysis_point FROM compliance_clause WHERE analysis_point <> ''").fetchall()
        }
        now = coredb.now_iso()
        with coredb.transaction(conn):
            if replace_auto:
                conn.execute("DELETE FROM compliance_clause WHERE comp_id LIKE 'AUTO-%'")
            seq = conn.execute("SELECT COUNT(*) FROM compliance_clause").fetchone()[0] + 1
            for raw in new_items:
                prepared = self._prepare_item(dict(raw), seq)
                cid = prepared["comp_id"]
                if not prepared.get("analysis_point") and cid in saved_notes:
                    prepared["analysis_point"] = saved_notes[cid]
                self._upsert_one_in_conn(conn, prepared, now)
                seq += 1
        return conn.execute("SELECT COUNT(*) FROM compliance_clause").fetchone()[0]

    def bulk_upsert(self, new_items: List[Dict], replace_auto: bool = False) -> int:
        conn = self._connect()
        try:
            return self._bulk_upsert_in_conn(conn, new_items, replace_auto=replace_auto)
        finally:
            conn.close()

    def delete_item(self, comp_id: str) -> bool:
        conn = self._connect()
        try:
            with coredb.transaction(conn):
                cur = conn.execute("DELETE FROM compliance_clause WHERE comp_id = ?", (comp_id,))
            return cur.rowcount > 0
        finally:
            conn.close()

    @staticmethod
    def format_clipboard_text(item: Dict, include_analysis: bool = False) -> str:
        prefix = "(유사) " if item.get("match_type") == "(유사)" else ""
        code = item.get("control_code", "").strip()
        title = item.get("title", "").strip()
        header = f"[{prefix}{code}] {title}".strip()

        lines = [header, item.get("verbatim_text", "").strip()]
        if include_analysis and item.get("analysis_point"):
            lines.append(f"- 실무 해석: {item['analysis_point'].strip()}")
        lines.append(item.get("source_line", "").strip())
        return "\n".join(lines)

    @staticmethod
    def export_notion_markdown(
        items: List[Dict],
        doc_title: str = "보안 컴플라이언스 근거 정리",
        version: str = "v0.5",
    ) -> str:
        now_str = datetime.now().strftime("%Y-%m-%d")
        md_lines = [
            f"# {doc_title} ({version})",
            "",
            f"> 생성일: `{now_str}` | 시스템: `OxH Studio (Engineered by odt.)` | 수록 건수: **{len(items)}건**",
            "",
            "---",
            "",
            "## 1. 요약 일람표",
            "",
            "| 구분 | 도메인 | 조항/통제 코드 | 항목명 | 적용 제품군 |",
            "| :--- | :--- | :--- | :--- | :--- |",
        ]

        for it in items:
            m_type = "`(유사)`" if it.get("match_type") == "(유사)" else "**직접근거**"
            dom = it.get("domain", "-")
            code = it.get("control_code", "-")
            title = it.get("title", "-")
            prods = ", ".join(it.get("product_tags", [])) or "-"
            md_lines.append(f"| {m_type} | {dom} | `{code}` | {title} | {prods} |")

        md_lines.extend(["", "---", "", "## 2. 조항별 원문 및 실무 분석 상세", ""])

        for idx, it in enumerate(items, start=1):
            sim_prefix = "(유사) " if it.get("match_type") == "(유사)" else ""
            code = it.get("control_code", "")
            title = it.get("title", "")
            md_lines.append(f"### {idx}. {sim_prefix}[{code}] {title}")
            md_lines.append("")
            md_lines.append(f"- **분류 도메인:** {it.get('domain', '-')}")
            md_lines.append(f"- **적용 제품군:** {', '.join(it.get('product_tags', [])) or '-'}")
            md_lines.append("")
            md_lines.append("**[조항 원문]**")
            verbatim = (it.get("verbatim_text") or "").strip()
            for v_line in verbatim.splitlines():
                md_lines.append(f"> {v_line}" if v_line.strip() else ">")
            md_lines.append("")
            if it.get("analysis_point"):
                md_lines.append(f"> 💡 **실무 분석 및 대외 안내 포인트:** {it['analysis_point'].strip()}")
                md_lines.append("")
            md_lines.append(f"- {it.get('source_line', '').strip()}")
            md_lines.append("")
            md_lines.append("---")
            md_lines.append("")

        return "\n".join(md_lines)
