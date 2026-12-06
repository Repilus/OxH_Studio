# -*- coding: utf-8 -*-
"""
core/db.py — SQLite 연결 · 마이그레이션 · 백업
- 기본 DB 위치: OxH_Studio_Data/00_마스터DB_및_템플릿/oxh.db
- 스키마 버전: PRAGMA user_version  ↔  core/migrations/NNNN_*.sql
"""
from __future__ import annotations

import os
import re
import sqlite3
import sys
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Optional, Union

CODE_DIR = Path(__file__).resolve().parent.parent
if str(CODE_DIR) not in sys.path:
    sys.path.insert(0, str(CODE_DIR))

from workspace_resolver import get_target_dirs  # noqa: E402

DB_FILENAME = "oxh.db"
MIGRATIONS_DIR = Path(__file__).resolve().parent / "migrations"
_MIGRATION_RE = re.compile(r"^(\d{4})_.+\.sql$")


def default_db_path() -> Path:
    env = os.environ.get("OXH_DB_FILE", "").strip()
    if env:
        return Path(env).expanduser().resolve()
    return get_target_dirs()["master_db"] / DB_FILENAME


def now_iso() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def connect(path: Optional[Union[str, Path]] = None, apply_migrations: bool = True) -> sqlite3.Connection:
    db_path = Path(path) if path else default_db_path()
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path), timeout=10, isolation_level=None)  # 트랜잭션은 transaction()으로 명시 관리
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL")
    conn.execute("PRAGMA busy_timeout = 5000")
    if apply_migrations:
        migrate(conn)
    return conn


@contextmanager
def transaction(conn: sqlite3.Connection):
    """BEGIN IMMEDIATE ~ COMMIT / 예외 시 ROLLBACK."""
    conn.execute("BEGIN IMMEDIATE")
    try:
        yield conn
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    else:
        conn.execute("COMMIT")


def schema_version(conn: sqlite3.Connection) -> int:
    return int(conn.execute("PRAGMA user_version").fetchone()[0])


def _migration_files():
    items = []
    for p in sorted(MIGRATIONS_DIR.glob("*.sql")):
        m = _MIGRATION_RE.match(p.name)
        if m:
            items.append((int(m.group(1)), p))
    return items


def migrate(conn: sqlite3.Connection) -> int:
    """미적용 마이그레이션을 번호 순서대로 적용하고 최종 버전을 반환합니다."""
    current = schema_version(conn)
    for ver, path in _migration_files():
        if ver <= current:
            continue
        sql = path.read_text(encoding="utf-8")
        with transaction(conn):
            for stmt in _split_sql(sql):
                conn.execute(stmt)
            conn.execute(f"PRAGMA user_version = {ver}")
        current = ver
    return current


def _split_sql(sql: str):
    """주석 제거 후 세미콜론 기준 분리 (트리거·문자열 내 세미콜론은 사용하지 않는 전제)."""
    lines = []
    for line in sql.splitlines():
        stripped = line.split("--", 1)[0]
        lines.append(stripped)
    for stmt in "\n".join(lines).split(";"):
        if stmt.strip():
            yield stmt.strip()


def backup(conn_or_path: Union[sqlite3.Connection, str, Path], dest_dir: Optional[Path] = None, tag: str = "") -> Path:
    """SQLite 온라인 백업 API로 99_구버전_백업/oxh_YYYYMMDD_HHMMSS[_tag].db 생성."""
    dest_dir = dest_dir or get_target_dirs()["backup"]
    dest_dir.mkdir(parents=True, exist_ok=True)
    suffix = f"_{tag}" if tag else ""
    dest = dest_dir / f"oxh_{datetime.now():%Y%m%d_%H%M%S}{suffix}.db"
    own = not isinstance(conn_or_path, sqlite3.Connection)
    src = sqlite3.connect(str(conn_or_path)) if own else conn_or_path
    try:
        dst = sqlite3.connect(str(dest))
        try:
            src.backup(dst)
        finally:
            dst.close()
    finally:
        if own:
            src.close()
    return dest


def get_meta(conn: sqlite3.Connection, key: str) -> Optional[str]:
    row = conn.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
    return row[0] if row else None


def set_meta(conn: sqlite3.Connection, key: str, value: Optional[str]) -> None:
    conn.execute(
        "INSERT INTO meta(key, value) VALUES(?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        (key, value),
    )
