# -*- coding: utf-8 -*-
"""공통 일괄 쓰기·읽기 헬퍼 (테이블·컬럼 이름은 코드 상수에서만 전달받음)."""
from __future__ import annotations

import re
import sqlite3
from typing import Dict, Iterable, List, Optional, Sequence

_IDENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def _ident(name: str) -> str:
    if not _IDENT.match(name):
        raise ValueError(f"허용되지 않는 식별자: {name!r}")
    return name


def insert_rows(conn: sqlite3.Connection, table: str, rows: Sequence[Dict]) -> int:
    if not rows:
        return 0
    cols = list(rows[0].keys())
    sql = (
        f"INSERT INTO {_ident(table)} ({', '.join(_ident(c) for c in cols)}) "
        f"VALUES ({', '.join('?' for _ in cols)})"
    )
    conn.executemany(sql, [tuple(r.get(c) for c in cols) for r in rows])
    return len(rows)


def insert_row(conn: sqlite3.Connection, table: str, row: Dict) -> int:
    cols = list(row.keys())
    cur = conn.execute(
        f"INSERT INTO {_ident(table)} ({', '.join(_ident(c) for c in cols)}) VALUES ({', '.join('?' for _ in cols)})",
        tuple(row[c] for c in cols),
    )
    return cur.lastrowid


def fetch_all(
    conn: sqlite3.Connection,
    table: str,
    where: Optional[Dict] = None,
    order_by: Iterable[str] = (),
) -> List[sqlite3.Row]:
    sql = f"SELECT * FROM {_ident(table)}"
    params: list = []
    if where:
        sql += " WHERE " + " AND ".join(f"{_ident(k)} = ?" for k in where)
        params = list(where.values())
    order = [o for o in order_by]
    if order:
        parts = []
        for o in order:
            col, _, direction = o.partition(" ")
            direction = direction.strip().upper()
            parts.append(_ident(col) + (f" {direction}" if direction in ("ASC", "DESC") else ""))
        sql += " ORDER BY " + ", ".join(parts)
    return conn.execute(sql, params).fetchall()


def count(conn: sqlite3.Connection, table: str, where: Optional[Dict] = None) -> int:
    sql = f"SELECT COUNT(*) FROM {_ident(table)}"
    params: list = []
    if where:
        sql += " WHERE " + " AND ".join(f"{_ident(k)} = ?" for k in where)
        params = list(where.values())
    return int(conn.execute(sql, params).fetchone()[0])


def write_audit(conn: sqlite3.Connection, at: str, channel: str, entity: str, action: str,
                entity_code: Optional[str] = None, field: Optional[str] = None,
                old_value: Optional[str] = None, new_value: Optional[str] = None,
                reason: Optional[str] = None, actor: Optional[str] = None) -> None:
    conn.execute(
        "INSERT INTO audit_log (at, actor, channel, entity, entity_code, action, field, old_value, new_value, reason) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (at, actor, channel, entity, entity_code, action, field, old_value, new_value, reason),
    )
