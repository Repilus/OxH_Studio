# -*- coding: utf-8 -*-
"""
Phase 1a 테스트 — python -m unittest discover -s tests -v
실제 마스터 엑셀은 읽기 전용으로만 사용하며, DB·백업·출력은 모두 임시 폴더에 만듭니다.
"""
import os
import shutil
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

CODE_DIR = Path(__file__).resolve().parent.parent
if str(CODE_DIR) not in sys.path:
    sys.path.insert(0, str(CODE_DIR))

import openpyxl  # noqa: E402

from core import db as coredb  # noqa: E402
from core import sheet_map as sm  # noqa: E402
from core.services import migration_service as ms  # noqa: E402
from core.services.snapshot_service import build_snapshot  # noqa: E402
from core.services.triage_service import build_triage  # noqa: E402
import workspace_resolver as wr  # noqa: E402

DIRS = wr.get_target_dirs()
MASTER = DIRS["master_db"] / sm.MASTER_EXCEL_NAME
HAS_MASTER = MASTER.is_file()

CONTENT_TABLES = ("product", "taxonomy", "asset", "feature", "personnel", "personnel_private",
                  "reference_record", "project_config", "requirement", "storyboard_slide",
                  "storyboard_item", "legacy_sheet_row")
VOLATILE = {"created_at", "updated_at", "id"}


def table_content(conn, table):
    rows = conn.execute(f"SELECT * FROM {table}").fetchall()
    return sorted(tuple((k, r[k]) for k in r.keys() if k not in VOLATILE) for r in rows)


class SchemaTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.conn = coredb.connect(self.tmp / "t.db")

    def tearDown(self):
        self.conn.close()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_migration_version_and_tables(self):
        self.assertGreaterEqual(coredb.schema_version(self.conn), 1)
        names = {r[0] for r in self.conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        for t in CONTENT_TABLES + ("meta", "project", "audit_log"):
            self.assertIn(t, names)

    def test_migrate_is_idempotent(self):
        cur = coredb.schema_version(self.conn)
        self.assertEqual(coredb.migrate(self.conn), cur)

    def _slide(self):
        now = coredb.now_iso()
        pid = self.conn.execute("INSERT INTO project(code,name,created_at,updated_at) VALUES('PRJ-T-001','t',?,?)",
                                (now, now)).lastrowid
        return self.conn.execute("INSERT INTO storyboard_slide(project_id, slide_no) VALUES(?, 'P-001')", (pid,)).lastrowid

    def test_storyboard_item_rejects_unknown_feature(self):
        sid = self._slide()
        with self.assertRaises(sqlite3.IntegrityError):
            self.conn.execute("INSERT INTO storyboard_item(slide_id, seq, feature_code) VALUES(?, 1, 'NOPE-001')", (sid,))

    def test_storyboard_item_requires_exactly_one_target(self):
        sid = self._slide()
        with self.assertRaises(sqlite3.IntegrityError):
            self.conn.execute("INSERT INTO storyboard_item(slide_id, seq) VALUES(?, 1)", (sid,))
        with self.assertRaises(sqlite3.IntegrityError):
            self.conn.execute("INSERT INTO storyboard_item(slide_id, seq, req_code, feature_code) VALUES(?, 1, 'R', 'F')", (sid,))

    def test_status_check(self):
        now = coredb.now_iso()
        with self.assertRaises(sqlite3.IntegrityError):
            self.conn.execute("INSERT INTO asset(code, asset_type, status, created_at, updated_at) VALUES('A','UI','weird',?,?)",
                              (now, now))


@unittest.skipUnless(HAS_MASTER, "마스터 엑셀 없음")
class MigrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp())
        cls.db = cls.tmp / "oxh.db"
        cls.backup = cls.tmp / "backup"
        cls.rep1 = ms.run_migration(MASTER, cls.db, cls.backup, DIRS["auto_images"])

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def test_counts_match_excel(self):
        self.assertTrue(self.rep1.ok(), self.rep1.counts)
        self.assertRegex(self.rep1.project_code, r"^PRJ-\d{4}-\d{3}$")

    def test_sgnew_are_draft_with_origin(self):
        conn = coredb.connect(self.db)
        try:
            bad = conn.execute("SELECT COUNT(*) FROM feature WHERE code LIKE 'SG-NEW-%' "
                               "AND (status <> 'draft' OR origin_project_id IS NULL)").fetchone()[0]
            self.assertEqual(bad, 0)
            self.assertEqual(conn.execute("PRAGMA foreign_key_check").fetchall(), [])
        finally:
            conn.close()

    def test_rebuild_is_deterministic_and_backs_up(self):
        conn = coredb.connect(self.db)
        before = {t: table_content(conn, t) for t in CONTENT_TABLES}
        conn.close()
        rep2 = ms.run_migration(MASTER, self.db, self.backup, DIRS["auto_images"])
        self.assertIsNotNone(rep2.backup_path)
        self.assertTrue(Path(rep2.backup_path).is_file())
        conn = coredb.connect(self.db)
        try:
            for t in CONTENT_TABLES:
                self.assertEqual(before[t], table_content(conn, t), f"{t} 재구축 결과가 다릅니다")
        finally:
            conn.close()

    def test_cutover_blocks_rebuild(self):
        db2 = self.tmp / "cut.db"
        shutil.copy2(self.db, db2)
        conn = coredb.connect(db2)
        with coredb.transaction(conn):
            coredb.set_meta(conn, "cutover_at", "2026-12-31 00:00:00")
        conn.close()
        with self.assertRaises(ms.MigrationBlocked):
            ms.run_migration(MASTER, db2, self.backup, DIRS["auto_images"])
        ms.run_migration(MASTER, db2, self.backup, DIRS["auto_images"], force=True)

    def test_dry_run_does_not_touch_db(self):
        db3 = self.tmp / "none.db"
        ms.run_migration(MASTER, db3, self.backup, DIRS["auto_images"], dry_run=True)
        self.assertFalse(db3.exists())

    def test_snapshot_matches_source_storyboard(self):
        out = self.tmp / "snap.xlsx"
        conn = coredb.connect(self.db)
        try:
            build_snapshot(conn, MASTER, out)
        finally:
            conn.close()
        a = openpyxl.load_workbook(MASTER, data_only=False)[sm.STORYBOARD["sheet"]]
        b = openpyxl.load_workbook(out, data_only=False)[sm.STORYBOARD["sheet"]]
        for r in range(sm.DATA_START_ROW, a.max_row + 1):
            for c in range(1, a.max_column + 1):
                self.assertEqual(a.cell(r, c).value, b.cell(r, c).value, f"{r}행 {c}열")

    def test_triage_is_deterministic_and_assigns_pmo(self):
        conn = coredb.connect(self.db)
        try:
            o1, o2 = self.tmp / "t1.xlsx", self.tmp / "t2.xlsx"
            s1, s2 = build_triage(conn, o1), build_triage(conn, o2)
        finally:
            conn.close()
        self.assertEqual(s1, s2)
        w1, w2 = openpyxl.load_workbook(o1).active, openpyxl.load_workbook(o2).active
        self.assertEqual([[c.value for c in r] for r in w1.iter_rows()], [[c.value for c in r] for r in w2.iter_rows()])
        pmo = [w1.cell(r, 13).value for r in range(2, w1.max_row + 1) if w1.cell(r, 2).value == "09.사업관리/기술지원"]
        self.assertEqual(pmo, [f"SG-PMO-{i:03d}" for i in range(1, len(pmo) + 1)])
        self.assertTrue(all(w1.cell(r, 10).value in ("병합", "신규코드", None) for r in range(2, w1.max_row + 1)))


class ResolverOverrideTests(unittest.TestCase):
    def setUp(self):
        self._env = {k: os.environ.get(k) for k in ("OXH_MASTER_DB_FILE", "OXH_OUTPUT_DIR")}
        self.tmp = Path(tempfile.mkdtemp())

    def tearDown(self):
        for k, v in self._env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_master_file_override(self):
        f = self.tmp / "snap.xlsx"
        f.write_bytes(b"x")
        os.environ["OXH_MASTER_DB_FILE"] = str(f)
        self.assertEqual(wr.find_master_db_file(), f.resolve())

    def test_missing_override_falls_back(self):
        os.environ["OXH_MASTER_DB_FILE"] = str(self.tmp / "nope.xlsx")
        self.assertNotEqual(wr.find_master_db_file().name, "nope.xlsx")

    def test_output_override(self):
        os.environ["OXH_OUTPUT_DIR"] = str(self.tmp)
        self.assertEqual(wr.get_target_dirs()["output"], self.tmp.resolve())


if __name__ == "__main__":
    unittest.main()
