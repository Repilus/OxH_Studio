# -*- coding: utf-8 -*-
"""
OxH Studio (Engineered by odt.)
Module: compliance_manager.py (파일명 고정 · 버전은 MODULE_VERSION 및 Git 이력으로 관리)
Description: 대용량(1만~5만 건+) 초고속 보안 컴플라이언스 마스터 DB 매니저
             - [성능 핵심 1] 파일 mtime 감지 기반 인메모리(RAM) 캐싱: 매 검색마다 수십 MB JSON 디스크 파싱 제거
             - [성능 핵심 2] 사전 정규화 검색 인덱스(_search_blob) & O(1) 단건 조회 맵(_id_map) 내장
             - [성능 핵심 3] 목록용 경량 응답(원문 제외) + 서버 페이징(offset/limit) 지원으로 브라우저 렌더링 부하 99% 절감
Version: v0.4
"""

import json
import os
import re
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Optional, Tuple

MODULE_VERSION = "v0.4"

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


class ComplianceManager:
    """OxH Studio [10. 보안 컴플라이언스 DB] 대용량 인메모리 캐시 매니저 (v0.4)"""

    def __init__(self, data_root: Optional[str] = None, db_filename: str = "compliance_master_v0.1.json"):
        self.data_dir = self._resolve_compliance_dir(data_root)
        self.db_path = self.data_dir / db_filename
        self._cached_mtime_ns: int = -1
        self._cached_items: List[Dict] = []
        self._id_map: Dict[str, Dict] = {}
        self._search_blobs: List[str] = []
        self._direct_count: int = 0
        self._similar_count: int = 0
        self._ensure_storage()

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

    def _ensure_storage(self) -> None:
        self.data_dir.mkdir(parents=True, exist_ok=True)
        if not self.db_path.exists():
            initial_payload = {
                "meta": {
                    "schema_version": "v0.4",
                    "system": "OxH Studio (Engineered by odt.)",
                    "updated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                    "total_count": 0,
                },
                "items": [],
            }
            self._write_json(initial_payload)

    def _invalidate_cache(self) -> None:
        self._cached_mtime_ns = -1

    def _refresh_cache_if_needed(self) -> None:
        """디스크 파일의 수정 시각(mtime_ns)이 바뀐 경우에만 1회 파싱하여 RAM 인덱스를 갱신합니다."""
        if not self.db_path.exists():
            self._ensure_storage()
        stat = self.db_path.stat()
        if stat.st_mtime_ns == self._cached_mtime_ns:
            return

        with open(self.db_path, "r", encoding="utf-8") as f:
            payload = json.load(f)

        raw_items = payload.get("items", [])
        items: List[Dict] = []
        id_map: Dict[str, Dict] = {}
        blobs: List[str] = []
        direct_cnt = 0

        for it in raw_items:
            it["product_tags"] = normalize_product_tags(it.get("product_tags"))
            if it.get("match_type") != "(유사)":
                direct_cnt += 1
            cid = str(it.get("comp_id", ""))
            items.append(it)
            if cid:
                id_map[cid] = it
            blobs.append(
                " ".join([
                    cid,
                    str(it.get("control_code", "")),
                    str(it.get("title", "")),
                    str(it.get("verbatim_text", "")),
                    str(it.get("analysis_point", "")),
                    str(it.get("source_line", "")),
                    " ".join(it["product_tags"]),
                ]).lower()
            )

        self._cached_items = items
        self._id_map = id_map
        self._search_blobs = blobs
        self._direct_count = direct_cnt
        self._similar_count = len(items) - direct_cnt
        self._cached_mtime_ns = stat.st_mtime_ns

    def _read_json(self) -> Dict:
        if not self.db_path.exists():
            self._ensure_storage()
        with open(self.db_path, "r", encoding="utf-8") as f:
            return json.load(f)

    def _write_json(self, payload: Dict) -> None:
        payload.setdefault("meta", {})
        payload["meta"]["schema_version"] = "v0.4"
        payload["meta"]["updated_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        payload["meta"]["total_count"] = len(payload.get("items", []))
        with open(self.db_path, "w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False, indent=2)
        self._invalidate_cache()

    def get_stats(self) -> Dict[str, int]:
        self._refresh_cache_if_needed()
        return {
            "total_count": len(self._cached_items),
            "direct_count": self._direct_count,
            "similar_count": self._similar_count,
        }

    def load_items(self) -> List[Dict]:
        self._refresh_cache_if_needed()
        return self._cached_items

    def get_item_by_id(self, comp_id: str) -> Optional[Dict]:
        """O(1) 해시맵 단건 조회 (상세 뷰어 클릭 시 1ms 미만 응답)"""
        self._refresh_cache_if_needed()
        return self._id_map.get(comp_id)

    @staticmethod
    def _to_light_item(it: Dict) -> Dict:
        """좌측 테이블 렌더링에 필요한 가벼운 메타데이터만 추출 (대용량 원문 제외)"""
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

    def _filter_indices(
        self,
        keyword: str = "",
        domains: Optional[List[str]] = None,
        products: Optional[List[str]] = None,
        include_similar: bool = True,
    ) -> List[int]:
        self._refresh_cache_if_needed()
        kw_tokens = [t for t in (keyword or "").strip().lower().split() if t]
        dom_set = set(domains) if domains else None
        prod_set = set(products) if products else None

        matched_indices: List[int] = []
        items = self._cached_items
        blobs = self._search_blobs

        for idx, item in enumerate(items):
            if not include_similar and item.get("match_type") == "(유사)":
                continue
            if dom_set and item.get("domain") not in dom_set:
                continue
            if prod_set:
                item_tags = item.get("product_tags") or []
                if not any(p in prod_set for p in item_tags):
                    continue
            if kw_tokens:
                blob = blobs[idx]
                if not all(tok in blob for tok in kw_tokens):
                    continue
            matched_indices.append(idx)

        return matched_indices

    def search_items(
        self,
        keyword: str = "",
        domains: Optional[List[str]] = None,
        products: Optional[List[str]] = None,
        include_similar: bool = True,
    ) -> List[Dict]:
        """전체 필드 반환 (노션 .md 전체 내보내기 등 호환용)"""
        indices = self._filter_indices(keyword, domains, products, include_similar)
        return [self._cached_items[i] for i in indices]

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
        """웹 UI 전용 초고속 페이징 + 경량 프로젝션 검색"""
        indices = self._filter_indices(keyword, domains, products, include_similar)
        total_matched = len(indices)
        safe_offset = max(0, offset)
        safe_limit = max(1, min(limit, 500))
        sliced_indices = indices[safe_offset : safe_offset + safe_limit]

        if light:
            page_items = [self._to_light_item(self._cached_items[i]) for i in sliced_indices]
        else:
            page_items = [self._cached_items[i] for i in sliced_indices]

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

        if "source_line" in item and item["source_line"]:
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

    def upsert_item(self, item: Dict) -> Dict:
        payload = self._read_json()
        items = payload.get("items", [])
        prepared = self._prepare_item(dict(item), len(items) + 1)
        cid = prepared["comp_id"]

        updated = False
        for idx, existing in enumerate(items):
            if existing.get("comp_id") == cid:
                items[idx] = {**existing, **prepared}
                updated = True
                break
        if not updated:
            items.append(prepared)

        payload["items"] = items
        self._write_json(payload)
        return prepared

    def bulk_upsert(self, new_items: List[Dict], replace_auto: bool = False) -> int:
        payload = self._read_json()
        raw_existing = payload.get("items", [])

        saved_notes: Dict[str, str] = {
            str(x.get("comp_id")): x.get("analysis_point", "")
            for x in raw_existing
            if x.get("comp_id") and x.get("analysis_point")
        }

        if replace_auto:
            existing_items = [
                self._prepare_item(dict(x), i + 1)
                for i, x in enumerate(raw_existing)
                if not str(x.get("comp_id", "")).startswith("AUTO-")
            ]
        else:
            existing_items = [self._prepare_item(dict(x), i + 1) for i, x in enumerate(raw_existing)]

        index_map: Dict[str, int] = {
            str(x.get("comp_id")): i for i, x in enumerate(existing_items) if x.get("comp_id")
        }

        seq = len(existing_items) + 1
        for raw in new_items:
            prepared = self._prepare_item(dict(raw), seq)
            cid = prepared["comp_id"]
            if not prepared.get("analysis_point") and cid in saved_notes:
                prepared["analysis_point"] = saved_notes[cid]

            if cid in index_map:
                pos = index_map[cid]
                existing_items[pos] = {**existing_items[pos], **prepared}
            else:
                index_map[cid] = len(existing_items)
                existing_items.append(prepared)
                seq += 1

        payload["items"] = existing_items
        self._write_json(payload)
        return len(existing_items)

    def delete_item(self, comp_id: str) -> bool:
        payload = self._read_json()
        before = len(payload.get("items", []))
        payload["items"] = [x for x in payload.get("items", []) if x.get("comp_id") != comp_id]
        if len(payload["items"]) < before:
            self._write_json(payload)
            return True
        return False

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
        version: str = "v0.4",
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
