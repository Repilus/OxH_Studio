# -*- coding: utf-8 -*-
"""
core/services/mcp_service.py — 선택형 로컬 MCP 서버 설정 · 자가 점검 · 초안 검수함(Staging) 서비스 (Phase 2c)

설계 원칙:
- 2-루트 완전 독립: 기본 모드(chat_only)에서는 MCP 없이 100% 채팅창 복사/붙여넣기로 동작
- 유저 자가 세팅: 현재 PC의 Python 경로·mcp_server.py·워크스페이스 경로를 자동 반영한 설정 JSON 생성
- Staging 격리: MCP 쓰기 도구는 절대 마스터 DB에 직접 쓰지 않고 mcp_staging에만 적재, 실무자 승인 후 반영
"""
from __future__ import annotations

import datetime as _dt
import json
import os
import sqlite3
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

from core import db as coredb
from core.repositories import base as repo
from core.services import catalog_service, competitor_service
from workspace_resolver import get_code_dir, get_workspace_dir

VALID_MODES = ("chat_only", "local_mcp")
VALID_ENTITY_TYPES = ("competitor_point", "feature_draft")

MCP_TOOL_CATALOG: List[Dict[str, str]] = [
    {"name": "search_features", "access": "읽기 전용", "desc": "마스터 기능 DB에서 키워드·카테고리별 기능 조회"},
    {"name": "search_compliance", "access": "읽기 전용", "desc": "보안 컴플라이언스 조항 원문·출처 검색"},
    {"name": "search_references", "access": "읽기 전용", "desc": "사업 실적(Reference) 분야·고객사별 검색"},
    {"name": "get_asset_health", "access": "읽기 전용", "desc": "인증 만료·누락 이미지·경쟁사 노후 등 8대 자산 건강도 조회"},
    {"name": "judge_rfp_items", "access": "읽기/분석", "desc": "결정론적 RFP 1차 판단 + 4중 근거 + 독소조항 탐지"},
    {"name": "get_competitor_matrix", "access": "읽기/분석", "desc": "경쟁사 비교 매트릭스 및 현재 사업 추천 차별화 포인트 조회"},
    {"name": "stage_competitor_points", "access": "초안 격리", "desc": "추출된 경쟁사 비교 포인트를 초안 검수함(Staging)에 적재"},
    {"name": "stage_feature_draft", "access": "초안 격리", "desc": "신규 기능·축약본 수정안을 초안 검수함(Staging)에 적재"},
]


def get_mcp_mode(conn: sqlite3.Connection) -> str:
    mode = coredb.get_meta(conn, "mcp_mode") or "chat_only"
    return mode if mode in VALID_MODES else "chat_only"


def set_mcp_mode(conn: sqlite3.Connection, mode: str, actor: str = "web") -> Dict:
    clean = (mode or "").strip()
    if clean not in VALID_MODES:
        raise ValueError(f"허용되지 않는 연동 모드입니다: {clean} ({VALID_MODES})")
    now = coredb.now_iso()
    with coredb.transaction(conn):
        coredb.set_meta(conn, "mcp_mode", clean)
        repo.write_audit(conn, now, "web", "mcp_config", "set_mode", entity_code="mcp_mode", new_value=clean, actor=actor)
    return {"status": "saved", "mode": clean}


def get_mcp_config_payload(conn: sqlite3.Connection) -> Dict:
    code_dir = get_code_dir()
    workspace_dir = get_workspace_dir(code_dir)
    is_frozen = bool(getattr(sys, "frozen", False))
    server_script = code_dir / "mcp_server.py"
    python_exe = sys.executable

    mode = get_mcp_mode(conn)
    pending_count = int(
        conn.execute("SELECT COUNT(*) FROM mcp_staging WHERE status = 'pending'").fetchone()[0]
    )

    if is_frozen:
        cmd_args = ["--mcp"]
        server_exists = True
        server_display = f"{python_exe} --mcp"
        cli_command = f'"{python_exe}" --mcp'
    else:
        cmd_args = [str(server_script)]
        server_exists = server_script.is_file()
        server_display = str(server_script)
        cli_command = f'"{python_exe}" "{server_script}"'

    server_entry = {
        "command": python_exe,
        "args": cmd_args,
        "env": {
            "OXH_WORKSPACE_DIR": str(workspace_dir),
            "PYTHONIOENCODING": "utf-8",
        },
    }
    standard_json = json.dumps({"mcpServers": {"oxh-studio": server_entry}}, ensure_ascii=False, indent=2)

    return {
        "mode": mode,
        "server_exists": server_exists,
        "python_exe": python_exe,
        "server_script": server_display,
        "workspace_dir": str(workspace_dir),
        "pending_staging_count": pending_count,
        "tools": MCP_TOOL_CATALOG,
        "snippets": {
            "standard_json": standard_json,
            "cli_command": cli_command,
        },
    }


def run_mcp_self_test(db_path: Optional[Path] = None, timeout_sec: float = 6.0) -> Dict:
    """로컬 mcp_server.py를 실제 stdio 프로세스로 기동해 initialize + tools/list 핸드셰이크를 검증합니다."""
    code_dir = get_code_dir()
    is_frozen = bool(getattr(sys, "frozen", False))
    server_script = code_dir / "mcp_server.py"
    if not is_frozen and not server_script.is_file():
        return {"ok": False, "error": f"mcp_server.py 파일을 찾을 수 없습니다: {server_script}"}

    env = os.environ.copy()
    env["PYTHONIOENCODING"] = "utf-8"
    env["OXH_WORKSPACE_DIR"] = str(get_workspace_dir(code_dir))
    if db_path:
        env["OXH_DB_FILE"] = str(db_path)

    requests = [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2024-11-05", "capabilities": {}, "clientInfo": {"name": "oxh-self-test", "version": "1.0"}}},
        {"jsonrpc": "2.0", "method": "notifications/initialized", "params": {}},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
    ]
    stdin_payload = "\n".join(json.dumps(r, ensure_ascii=False) for r in requests) + "\n"

    popen_kwargs: Dict[str, Any] = {
        "cwd": str(code_dir),
        "stdin": subprocess.PIPE,
        "stdout": subprocess.PIPE,
        "stderr": subprocess.PIPE,
        "text": True,
        "encoding": "utf-8",
        "errors": "replace",
        "env": env,
    }
    if os.name == "nt":
        popen_kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW

    cmd = [sys.executable, "--mcp"] if is_frozen else [sys.executable, str(server_script)]
    proc = subprocess.Popen(cmd, **popen_kwargs)
    try:
        stdout, stderr = proc.communicate(input=stdin_payload, timeout=timeout_sec)
    except subprocess.TimeoutExpired:
        proc.kill()
        return {"ok": False, "error": "로컬 MCP 서버 응답 시간 초과"}

    responses: Dict[int, Dict] = {}
    for line in (stdout or "").splitlines():
        s = line.strip()
        if not s:
            continue
        try:
            msg = json.loads(s)
            if isinstance(msg, dict) and "id" in msg:
                responses[int(msg["id"])] = msg
        except Exception:
            continue

    init_res = responses.get(1, {}).get("result") or {}
    tools_res = responses.get(2, {}).get("result") or {}
    tools = tools_res.get("tools") or []
    if not init_res or not tools:
        return {
            "ok": False,
            "error": f"핸드셰이크 실패 (stderr: {(stderr or '').strip()[:300]})",
        }
    return {
        "ok": True,
        "server_info": init_res.get("serverInfo") or {},
        "protocol_version": init_res.get("protocolVersion") or "",
        "tool_count": len(tools),
        "tool_names": [t.get("name") for t in tools],
    }


def create_staging_item(
    conn: sqlite3.Connection,
    entity_type: str,
    title: str,
    payload: Dict[str, Any],
    source_client: str = "local-mcp",
) -> Dict:
    et = (entity_type or "").strip()
    if et not in VALID_ENTITY_TYPES:
        raise ValueError(f"허용되지 않는 초안 유형입니다: {et}")
    clean_title = (title or "").strip() or f"{et} 초안"
    now = coredb.now_iso()
    payload_str = json.dumps(payload or {}, ensure_ascii=False)
    with coredb.transaction(conn):
        cur = conn.execute(
            "INSERT INTO mcp_staging (entity_type, title, payload_json, source_client, status, created_at) "
            "VALUES (?, ?, ?, ?, 'pending', ?)",
            (et, clean_title, payload_str, (source_client or "local-mcp").strip(), now),
        )
        sid = int(cur.lastrowid)
        repo.write_audit(conn, now, "mcp", "mcp_staging", "create", entity_code=str(sid), new_value=clean_title, actor=source_client)
    return {"status": "staged", "id": sid, "entity_type": et, "title": clean_title}


def list_staging_items(conn: sqlite3.Connection, status: Optional[str] = "pending") -> List[Dict]:
    sql = "SELECT * FROM mcp_staging"
    params: List[Any] = []
    if status and status != "all":
        sql += " WHERE status = ?"
        params.append(status)
    sql += " ORDER BY id DESC LIMIT 100"
    rows = conn.execute(sql, params).fetchall()
    out: List[Dict] = []
    for r in rows:
        try:
            payload = json.loads(r["payload_json"] or "{}")
        except Exception:
            payload = {}
        out.append({
            "id": r["id"],
            "entity_type": r["entity_type"],
            "title": r["title"],
            "payload": payload,
            "source_client": r["source_client"],
            "status": r["status"],
            "reviewer_note": r["reviewer_note"] or "",
            "created_at": r["created_at"],
            "reviewed_at": r["reviewed_at"],
        })
    return out


def approve_staging_item(conn: sqlite3.Connection, staging_id: int, reviewer_note: str = "", actor: str = "web") -> Dict:
    row = conn.execute("SELECT * FROM mcp_staging WHERE id = ?", (int(staging_id),)).fetchone()
    if row is None:
        raise KeyError(f"초안 항목을 찾을 수 없습니다: {staging_id}")
    if row["status"] != "pending":
        raise ValueError(f"이미 처리된 초안입니다({row['status']}).")

    payload = json.loads(row["payload_json"] or "{}")
    et = row["entity_type"]

    if et == "competitor_point":
        comp_code = (payload.get("competitor_code") or "").strip().upper()
        comp_name = (payload.get("competitor_name") or "").strip()
        if not comp_code and comp_name:
            # 이름으로 기존 경쟁사 찾거나 신규 생성
            found = conn.execute(
                "SELECT code FROM competitor WHERE name = ? AND status <> 'deprecated'", (comp_name,)
            ).fetchone()
            if found:
                comp_code = found["code"]
            else:
                created = competitor_service.upsert_competitor(
                    conn, name=comp_name, product_name=payload.get("competitor_product") or "", actor=actor
                )
                comp_code = created["code"]
        applied = competitor_service.upsert_point(
            conn,
            competitor_code=comp_code,
            capability_axis=payload.get("capability_axis") or "",
            topic=payload.get("topic") or "",
            our_position=payload.get("our_position") or "",
            comp_position=payload.get("comp_position") or "",
            advantage=payload.get("advantage") or "우위",
            diff_logic=payload.get("diff_logic") or "",
            counter_script=payload.get("counter_script") or "",
            verified_at=payload.get("verified_at") or _dt.date.today().strftime("%Y-%m-%d"),
            source_type=payload.get("source_type") or "기타",
            confidence=payload.get("confidence") or "추정",
            source_detail=payload.get("source_detail") or "MCP 초안 승인",
            linked_feature_codes=payload.get("linked_feature_codes") or "",
            actor=actor,
        )
    elif et == "feature_draft":
        rec = dict(payload)
        if not rec.get("Status"):
            rec["Status"] = "draft"
        applied = catalog_service.upsert_catalog_record(conn, "func", rec, sync_asset=False, actor=actor)
    else:
        raise ValueError(f"지원하지 않는 초안 유형입니다: {et}")

    now = coredb.now_iso()
    with coredb.transaction(conn):
        conn.execute(
            "UPDATE mcp_staging SET status = 'approved', reviewer_note = ?, reviewed_at = ? WHERE id = ?",
            ((reviewer_note or "").strip(), now, int(staging_id)),
        )
        repo.write_audit(conn, now, "web", "mcp_staging", "approve", entity_code=str(staging_id), new_value=et, actor=actor)
    return {"status": "approved", "id": int(staging_id), "entity_type": et, "applied": applied}


def reject_staging_item(conn: sqlite3.Connection, staging_id: int, reviewer_note: str = "", actor: str = "web") -> Dict:
    row = conn.execute("SELECT id, status FROM mcp_staging WHERE id = ?", (int(staging_id),)).fetchone()
    if row is None:
        raise KeyError(f"초안 항목을 찾을 수 없습니다: {staging_id}")
    if row["status"] != "pending":
        raise ValueError(f"이미 처리된 초안입니다({row['status']}).")
    now = coredb.now_iso()
    with coredb.transaction(conn):
        conn.execute(
            "UPDATE mcp_staging SET status = 'rejected', reviewer_note = ?, reviewed_at = ? WHERE id = ?",
            ((reviewer_note or "").strip(), now, int(staging_id)),
        )
        repo.write_audit(conn, now, "web", "mcp_staging", "reject", entity_code=str(staging_id), new_value=reviewer_note, actor=actor)
    return {"status": "rejected", "id": int(staging_id)}
