# -*- coding: utf-8 -*-
"""
OxH Studio (Engineered by odt.)
Module: compliance_manager_v0.1.py
Description: 무(無)API 초고속 보안 컴플라이언스 마스터 DB 입출력·다중 필터·노션 마크다운 변환 모듈
Version: v0.1
"""

import json
import os
import re
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Optional

# 6대 표준 도메인 분류
COMPLIANCE_DOMAINS = [
    "① 공공 망분리·N2SF",
    "② 보안적합성·KCMVP·암호",
    "③ 금융권 망분리·전자금융",
    "④ 클라우드·제로트러스트·공급망",
    "⑤ 개인정보·ISMS-P·패스워드",
    "⑥ 국방·공공사업 참고",
]

# 한싹 주력 제품군 태그
PRODUCT_TAGS = [
    "망연계(SecureGate)",
    "CDS",
    "패스워드(PassGuard)",
    "공통·인프라",
]

FILE_EXT_PATTERN = re.compile(r"\.(pdf|hwp|hwpx|docx|doc|xlsx|pptx)$", re.IGNORECASE)


def strip_doc_extension(doc_name: str) -> str:
    """문서명 끝에 붙은 파일 확장자(.pdf, .hwp 등)를 강제 제거합니다."""
    cleaned = (doc_name or "").strip()
    return FILE_EXT_PATTERN.sub("", cleaned).strip()


def build_source_line(
    location: str,
    doc_name: str,
    pub_ym: str,
    page: str,
    section: str = "",
) -> str:
    """
    단일 행 출처 규격 생성기:
    출처: [위치] / [확장자 없는 문서명] ([발행 년월]) / p.[페이지] ([장·절 또는 항목])
    """
    loc = (location or "보안 컴플라이언스 정리").replace("\n", " ").strip()
    doc = strip_doc_extension(doc_name).replace("\n", " ")
    ym = (pub_ym or "발행연월 확인필요").replace("\n", " ").strip()
    pg = str(page or "").replace("p.", "").replace("P.", "").replace("\n", " ").strip()
    sec = (section or "").replace("\n", " ").strip()

    page_part = f"p.{pg}" if pg else "조항 직접참조"
    if sec:
        return f"출처: {loc} / {doc} ({ym}) / {page_part} ({sec})"
    return f"출처: {loc} / {doc} ({ym}) / {page_part}"


class ComplianceManager:
    """OxH Studio [10. 보안 컴플라이언스 DB] 전용 데이터 매니저 (v0.1)"""

    def __init__(self, data_root: Optional[str] = None, db_filename: str = "compliance_master_v0.1.json"):
        self.data_dir = self._resolve_compliance_dir(data_root)
        self.db_path = self.data_dir / db_filename
        self._ensure_storage()

    @staticmethod
    def _resolve_compliance_dir(data_root: Optional[str] = None) -> Path:
        """하드코딩 경로 없이 환경변수 또는 상위 OxH_Studio_Data 폴더를 자동 탐색합니다."""
        if data_root:
            base = Path(data_root)
        elif os.environ.get("OXH_DATA_DIR"):
            base = Path(os.environ["OXH_DATA_DIR"])
        else:
            # 현재 파일 위치 기준으로 형제 폴더 OxH_Studio_Data 탐색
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
                    "schema_version": "v0.1",
                    "system": "OxH Studio (Engineered by odt.)",
                    "updated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                    "total_count": 0,
                },
                "items": [],
            }
            self._write_json(initial_payload)

    def _read_json(self) -> Dict:
        if not self.db_path.exists():
            self._ensure_storage()
        with open(self.db_path, "r", encoding="utf-8") as f:
            return json.load(f)

    def _write_json(self, payload: Dict) -> None:
        payload.setdefault("meta", {})
        payload["meta"]["updated_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        payload["meta"]["total_count"] = len(payload.get("items", []))
        with open(self.db_path, "w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False, indent=2)

    def load_items(self) -> List[Dict]:
        return self._read_json().get("items", [])

    def upsert_item(self, item: Dict) -> Dict:
        """단건 추가 또는 수정 (comp_id 기준 중복 방지 및 한 줄 출처 정규화)"""
        payload = self._read_json()
        items = payload.get("items", [])

        comp_id = (item.get("comp_id") or "").strip()
        if not comp_id:
            comp_id = f"COMP-{len(items) + 1:04d}"
            item["comp_id"] = comp_id

        # match_type 정규화: 직접근거 vs (유사)
        match_type = (item.get("match_type") or "직접근거").strip()
        item["match_type"] = "(유사)" if "유사" in match_type else "직접근거"

        # source_line 단일 행 정리 및 확장자 오염 제거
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

        updated = False
        for idx, existing in enumerate(items):
            if existing.get("comp_id") == comp_id:
                items[idx] = {**existing, **item}
                updated = True
                break

        if not updated:
            items.append(item)

        payload["items"] = items
        self._write_json(payload)
        return item

    def bulk_upsert(self, new_items: List[Dict]) -> int:
        """다건 시드 데이터 병합 (comp_id 기준 업데이트/신규 추가)"""
        for item in new_items:
            self.upsert_item(item)
        return len(self.load_items())

    def delete_item(self, comp_id: str) -> bool:
        payload = self._read_json()
        before = len(payload.get("items", []))
        payload["items"] = [x for x in payload.get("items", []) if x.get("comp_id") != comp_id]
        after = len(payload["items"])
        if after < before:
            self._write_json(payload)
            return True
        return False

    def search_items(
        self,
        keyword: str = "",
        domains: Optional[List[str]] = None,
        products: Optional[List[str]] = None,
        include_similar: bool = True,
    ) -> List[Dict]:
        """무(無)API 초고속 다중 조건 검색"""
        items = self.load_items()
        kw = (keyword or "").strip().lower()

        results = []
        for item in items:
            if not include_similar and item.get("match_type") == "(유사)":
                continue

            if domains and item.get("domain") not in domains:
                continue

            if products:
                item_tags = item.get("product_tags") or []
                if not any(p in item_tags for p in products):
                    continue

            if kw:
                haystack = " ".join([
                    str(item.get("comp_id", "")),
                    str(item.get("control_code", "")),
                    str(item.get("title", "")),
                    str(item.get("verbatim_text", "")),
                    str(item.get("analysis_point", "")),
                    str(item.get("source_line", "")),
                ]).lower()
                if kw not in haystack:
                    continue

            results.append(item)
        return results

    @staticmethod
    def format_clipboard_text(item: Dict, include_analysis: bool = False) -> str:
        """제안서·대외 안내용 [원문 + 한 줄 출처] 원클릭 복사 포맷"""
        prefix = "(유사) " if item.get("match_type") == "(유사)" else ""
        code = item.get("control_code", "").strip()
        title = item.get("title", "").strip()
        header = f"[{prefix}{code}] {title}".strip()

        lines = [
            header,
            item.get("verbatim_text", "").strip(),
        ]
        if include_analysis and item.get("analysis_point"):
            lines.append(f"- 실무 해석: {item['analysis_point'].strip()}")
        lines.append(item.get("source_line", "").strip())
        return "\n".join(lines)

    @staticmethod
    def export_notion_markdown(
        items: List[Dict],
        doc_title: str = "보안 컴플라이언스 근거 정리",
        version: str = "v0.1",
    ) -> str:
        """선택·필터링된 항목을 노션(Notion) 임포트 최적화 마크다운(.md)으로 변환"""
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
            "| 구분 | 도메인 | 조항/통제 코드 | 항목명 | 관련 제품군 |",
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

            # 원문 보존 (요약·변형 금지)
            md_lines.append("**[조항 원문]**")
            verbatim = (it.get("verbatim_text") or "").strip()
            for v_line in verbatim.splitlines():
                md_lines.append(f"> {v_line}" if v_line.strip() else ">")
            md_lines.append("")

            # 실무 분석 의견 콜아웃 강조
            if it.get("analysis_point"):
                md_lines.append(f"> 💡 **실무 분석 및 대외 안내 포인트:** {it['analysis_point'].strip()}")
                md_lines.append("")

            # 단일 행 출처 표기
            md_lines.append(f"- {it.get('source_line', '').strip()}")
            md_lines.append("")
            md_lines.append("---")
            md_lines.append("")

        return "\n".join(md_lines)
