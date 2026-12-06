# -*- coding: utf-8 -*-
"""core/repositories/project_repo.py — 프로젝트 범위 조회"""
from __future__ import annotations

import sqlite3
from typing import Dict, List, Optional


def get_project(conn: sqlite3.Connection, code: Optional[str] = None) -> Optional[sqlite3.Row]:
    if code:
        return conn.execute("SELECT * FROM project WHERE code = ?", (code,)).fetchone()
    # meta.active_project_code가 설정되어 있으면 해당 프로젝트 우선 반환
    meta_row = conn.execute("SELECT value FROM meta WHERE key = 'active_project_code'").fetchone()
    if meta_row and meta_row[0]:
        found = conn.execute("SELECT * FROM project WHERE code = ?", (meta_row[0],)).fetchone()
        if found:
            return found
    return conn.execute(
        "SELECT * FROM project WHERE status = 'active' ORDER BY id LIMIT 1"
    ).fetchone()


def list_projects(conn: sqlite3.Connection, include_archived: bool = False) -> List[sqlite3.Row]:
    where = "" if include_archived else "WHERE p.status <> 'archived'"
    return conn.execute(
        f"SELECT p.*, "
        f"(SELECT COUNT(*) FROM requirement r WHERE r.project_id = p.id) AS req_count, "
        f"(SELECT COUNT(*) FROM storyboard_slide s WHERE s.project_id = p.id) AS slide_count, "
        f"(SELECT COUNT(*) FROM feature_override o WHERE o.project_id = p.id) AS override_count "
        f"FROM project p {where} ORDER BY p.id DESC"
    ).fetchall()


def list_overrides(conn: sqlite3.Connection, project_id: int) -> List[sqlite3.Row]:
    return conn.execute(
        "SELECT * FROM feature_override WHERE project_id = ? ORDER BY feature_code",
        (project_id,),
    ).fetchall()


def get_config(conn: sqlite3.Connection, project_id: int) -> Dict[str, Optional[str]]:
    rows = conn.execute("SELECT key, value FROM project_config WHERE project_id = ?", (project_id,)).fetchall()
    return {r["key"]: r["value"] for r in rows}


def storyboard_items(conn: sqlite3.Connection, project_id: int) -> Dict[int, List[sqlite3.Row]]:
    rows = conn.execute(
        "SELECT i.* FROM storyboard_item i JOIN storyboard_slide s ON s.id = i.slide_id "
        "WHERE s.project_id = ? ORDER BY i.slide_id, i.seq",
        (project_id,),
    ).fetchall()
    out: Dict[int, List[sqlite3.Row]] = {}
    for r in rows:
        out.setdefault(r["slide_id"], []).append(r)
    return out


def feature_usage(conn: sqlite3.Connection) -> Dict[str, List[str]]:
    """기능 코드 → 사용 장표 목록 ('PRJ-2026-001:P-005' 형식)"""
    rows = conn.execute(
        "SELECT i.feature_code, p.code AS project_code, s.slide_no FROM storyboard_item i "
        "JOIN storyboard_slide s ON s.id = i.slide_id JOIN project p ON p.id = s.project_id "
        "WHERE i.feature_code IS NOT NULL ORDER BY p.code, s.sort"
    ).fetchall()
    out: Dict[str, List[str]] = {}
    for r in rows:
        out.setdefault(r["feature_code"], []).append(f"{r['project_code']}:{r['slide_no']}")
    return out
