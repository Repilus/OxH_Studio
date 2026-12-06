# -*- coding: utf-8 -*-
"""
mcp_server.py — OxH Studio 선택형 로컬 MCP 서버 (Zero-dependency JSON-RPC 2.0 over stdio)

특징:
- 외부 `mcp` 패키지 설치 없이 Python 표준 라이브러리만으로 동작 (오프라인 PC·집 PC 즉시 실행)
- 읽기/분석 도구 6종 + 초안 격리(Staging) 쓰기 도구 2종 제공
- 마스터 DB에 직접 쓰지 않고 mcp_staging 테이블에만 적재하여 실무자 승인 후 반영
"""
from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any, Dict, List

CODE_DIR = Path(__file__).resolve().parent
if str(CODE_DIR) not in sys.path:
    sys.path.insert(0, str(CODE_DIR))

import compliance_manager as cm  # noqa: E402
from core import db as coredb  # noqa: E402
from core.services import (  # noqa: E402
    competitor_service,
    health_service,
    mcp_service,
    rfp_judge_service,
)
from workspace_resolver import get_target_dirs  # noqa: E402

PROTOCOL_VERSION = "2024-11-05"
SERVER_INFO = {"name": "oxh-studio-mcp", "version": "1.0.0"}

TOOL_SCHEMAS: List[Dict[str, Any]] = [
    {
        "name": "search_features",
        "description": "OxH Studio 마스터 기능 DB에서 키워드·제품명·카테고리로 당사 기능을 검색합니다 (읽기 전용).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "검색 키워드 (기능명, 설명, 키워드)"},
                "limit": {"type": "integer", "default": 15, "description": "최대 반환 건수"},
            },
        },
    },
    {
        "name": "search_compliance",
        "description": "보안 컴플라이언스 DB에서 법령·가이드라인 조항 원문과 출처를 검색합니다 (읽기 전용).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "검색어 (예: 망분리, KCMVP, CDR)"},
                "domain": {"type": "string", "description": "도메인 필터 (선택)"},
                "limit": {"type": "integer", "default": 10},
            },
        },
    },
    {
        "name": "search_references",
        "description": "마스터 사업 실적(Reference) DB에서 분야·발주처·사업명으로 수행 실적을 검색합니다 (읽기 전용).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "발주처, 사업명, 제품명 키워드"},
                "sector": {"type": "string", "description": "분야 (공공, 금융, 국방, 기업 등)"},
                "limit": {"type": "integer", "default": 15},
            },
        },
    },
    {
        "name": "get_asset_health",
        "description": "인증서 만료, 누락 이미지, 축약본 미검수, 6개월 경과 경쟁사 정보 등 8대 자산 건강도 지표를 조회합니다.",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "judge_rfp_items",
        "description": "RFP 요구사항 목록에 대해 100% 결정론적 1차 판단(수용/부분수용/협의필요/미지원) + 4중 근거 + 독소조항 탐지를 수행합니다.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "items": {
                    "type": "array",
                    "description": "요구사항 목록 [{req_code, req_name, req_detail}]",
                    "items": {
                        "type": "object",
                        "properties": {
                            "req_code": {"type": "string"},
                            "req_name": {"type": "string"},
                            "req_detail": {"type": "string"},
                        },
                        "required": ["req_code", "req_name"],
                    },
                }
            },
            "required": ["items"],
        },
    },
    {
        "name": "get_competitor_matrix",
        "description": "경쟁사 비교 매트릭스(당사 vs 경쟁사, 차별화 논리, 6개월 노후 여부) 및 현재 사업 RFP 추천 포인트를 조회합니다.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "competitor_codes": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "비교할 경쟁사 코드 목록 (비우면 상위 3개사)",
                },
                "include_recommend": {"type": "boolean", "default": True},
            },
        },
    },
    {
        "name": "stage_competitor_points",
        "description": "경쟁사 비교 포인트 초안을 마스터 DB에 직접 쓰지 않고 초안 검수함(mcp_staging)에 안전하게 적재합니다.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "competitor_code": {"type": "string", "description": "기존 경쟁사 코드 (예: COMP-001). 모르면 competitor_name 입력"},
                "competitor_name": {"type": "string", "description": "경쟁사명"},
                "capability_axis": {"type": "string", "description": "역량 축 (예: CDR·악성코드 무해화)"},
                "topic": {"type": "string", "description": "비교 항목명"},
                "our_position": {"type": "string"},
                "comp_position": {"type": "string"},
                "advantage": {"type": "string", "enum": ["우위", "동등", "열위"], "default": "우위"},
                "diff_logic": {"type": "string"},
                "counter_script": {"type": "string"},
                "linked_feature_codes": {"type": "string"},
                "verified_at": {"type": "string", "description": "확인일 YYYY-MM-DD"},
                "source_type": {"type": "string", "default": "공개규격서"},
                "confidence": {"type": "string", "enum": ["확정", "추정"], "default": "추정"},
                "source_detail": {"type": "string"},
            },
            "required": ["capability_axis", "topic"],
        },
    },
    {
        "name": "stage_feature_draft",
        "description": "신규 기능 또는 축약본 수정 초안을 마스터 DB에 직접 쓰지 않고 초안 검수함(mcp_staging)에 적재합니다.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "Feature_ID": {"type": "string", "description": "기능 코드 (예: SG-FILE-001)"},
                "Product_Name": {"type": "string"},
                "Category_L": {"type": "string"},
                "Category_M": {"type": "string"},
                "Title_Short": {"type": "string"},
                "Body_Short": {"type": "string"},
                "Detail_Body": {"type": "string"},
                "RFP_Keywords": {"type": "string"},
            },
            "required": ["Feature_ID", "Category_M"],
        },
    },
]


def _handle_tool_call(name: str, args: Dict[str, Any]) -> Dict[str, Any]:
    conn = coredb.connect()
    try:
        if name == "search_features":
            q = (args.get("query") or "").strip().lower()
            limit = min(max(int(args.get("limit") or 15), 1), 50)
            rows = conn.execute(
                "SELECT code, product_name, category_l, category_m, title_short, detail_body, rfp_keywords, status "
                "FROM feature WHERE status <> 'deprecated' ORDER BY code"
            ).fetchall()
            out = []
            for r in rows:
                blob = f"{r['code']} {r['product_name']} {r['category_l']} {r['category_m']} {r['detail_body'] or ''} {r['rfp_keywords'] or ''}".lower()
                if not q or q in blob:
                    out.append({
                        "code": r["code"],
                        "product_name": r["product_name"],
                        "category_l": r["category_l"],
                        "category_m": r["category_m"],
                        "title_short": r["title_short"] or "",
                        "detail_body": (r["detail_body"] or "")[:240],
                        "status": r["status"],
                    })
                    if len(out) >= limit:
                        break
            return {"count": len(out), "items": out}

        if name == "search_compliance":
            q = (args.get("query") or "").strip()
            dom = (args.get("domain") or "").strip()
            limit = min(max(int(args.get("limit") or 10), 1), 30)
            mgr = cm.ComplianceManager(sqlite_path=coredb.default_db_path())
            items = mgr.search(keyword=q, domain=dom)[:limit]
            return {"count": len(items), "items": items}

        if name == "search_references":
            q = (args.get("query") or "").strip().lower()
            sector = (args.get("sector") or "").strip().lower()
            limit = min(max(int(args.get("limit") or 15), 1), 50)
            rows = conn.execute(
                "SELECT code, sector, client_name, project_name, supplied_product_raw, period_raw "
                "FROM reference_record WHERE status <> 'deprecated' ORDER BY code DESC"
            ).fetchall()
            out = []
            for r in rows:
                if sector and sector not in (r["sector"] or "").lower():
                    continue
                blob = f"{r['client_name'] or ''} {r['project_name'] or ''} {r['supplied_product_raw'] or ''}".lower()
                if q and q not in blob:
                    continue
                out.append({
                    "code": r["code"],
                    "sector": r["sector"] or "",
                    "client_name": r["client_name"] or "",
                    "project_name": r["project_name"] or "",
                    "product": r["supplied_product_raw"] or "",
                    "period": r["period_raw"] or "",
                })
                if len(out) >= limit:
                    break
            return {"count": len(out), "items": out}

        if name == "get_asset_health":
            dirs = get_target_dirs()
            return health_service.evaluate_asset_health(conn, auto_images_dir=dirs["auto_images"])

        if name == "judge_rfp_items":
            items = args.get("items") or []
            return rfp_judge_service.judge_items(conn, items)

        if name == "get_competitor_matrix":
            codes = args.get("competitor_codes")
            mat = competitor_service.build_comparison_matrix(conn, competitor_codes=codes)
            res = {"matrix": mat}
            if args.get("include_recommend", True):
                try:
                    res["project_recommend"] = competitor_service.recommend_for_project(conn, competitor_codes=codes)
                except ValueError:
                    res["project_recommend"] = None
            return res

        if name == "stage_competitor_points":
            title = f"[{args.get('capability_axis', '')}] {args.get('topic', '')} ({args.get('competitor_name') or args.get('competitor_code') or '경쟁사'})"
            return mcp_service.create_staging_item(conn, "competitor_point", title, args, source_client="local-mcp")

        if name == "stage_feature_draft":
            title = f"{args.get('Feature_ID', 'NEW')} · {args.get('Category_M', '')}"
            return mcp_service.create_staging_item(conn, "feature_draft", title, args, source_client="local-mcp")

        raise ValueError(f"알 수 없는 MCP 도구입니다: {name}")
    finally:
        conn.close()


def handle_jsonrpc_request(msg: Dict[str, Any]) -> Dict[str, Any] | None:
    method = msg.get("method")
    req_id = msg.get("id")
    params = msg.get("params") or {}

    if method == "notifications/initialized":
        return None
    if method == "initialize":
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {
                "protocolVersion": PROTOCOL_VERSION,
                "capabilities": {"tools": {}},
                "serverInfo": SERVER_INFO,
            },
        }
    if method == "ping":
        return {"jsonrpc": "2.0", "id": req_id, "result": {}}
    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": req_id, "result": {"tools": TOOL_SCHEMAS}}
    if method == "tools/call":
        tname = params.get("name") or ""
        targs = params.get("arguments") or {}
        try:
            data = _handle_tool_call(tname, targs)
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "content": [{"type": "text", "text": json.dumps(data, ensure_ascii=False, indent=2)}],
                    "isError": False,
                },
            }
        except Exception as e:
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "content": [{"type": "text", "text": f"오류: {e}"}],
                    "isError": True,
                },
            }

    if req_id is None:
        return None
    return {
        "jsonrpc": "2.0",
        "id": req_id,
        "error": {"code": -32601, "message": f"Method not found: {method}"},
    }


def main() -> None:
    for raw_line in sys.stdin:
        s = raw_line.strip()
        if not s:
            continue
        try:
            msg = json.loads(s)
        except Exception as e:
            resp = {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": f"Parse error: {e}"}}
            sys.stdout.write(json.dumps(resp, ensure_ascii=False) + "\n")
            sys.stdout.flush()
            continue

        resp = handle_jsonrpc_request(msg)
        if resp is not None:
            sys.stdout.write(json.dumps(resp, ensure_ascii=False) + "\n")
            sys.stdout.flush()


if __name__ == "__main__":
    main()
