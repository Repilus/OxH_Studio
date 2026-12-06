# -*- coding: utf-8 -*-
"""
Phase 1c 단위 테스트 — 엑셀 왕복 동기화 · 위험 변경 격리 · 되돌리기 · 다중 프로젝트 · Override · 승격
"""
import shutil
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
from core.services import (  # noqa: E402
    catalog_service,
    migration_service,
    project_service,
    snapshot_service,
    sync_service,
)
import workspace_resolver as wr  # noqa: E402

DIRS = wr.get_target_dirs()
MASTER = DIRS["master_db"] / sm.MASTER_EXCEL_NAME
HAS_MASTER = MASTER.is_file()


@unittest.skipUnless(HAS_MASTER, "마스터 엑셀 없음")
class Phase1cTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.base_tmp = Path(tempfile.mkdtemp(prefix="oxh_1c_base_"))
        cls.seed_db = cls.base_tmp / "seed.db"
        migration_service.run_migration(MASTER, cls.seed_db, cls.base_tmp / "bk", DIRS["auto_images"])

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.base_tmp, ignore_errors=True)

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="oxh_1c_"))
        self.db_path = self.tmp / "oxh.db"
        self.bk_dir = self.tmp / "backup"
        shutil.copy2(self.seed_db, self.db_path)
        self.conn = coredb.connect(self.db_path)

    def tearDown(self):
        self.conn.close()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_migration_v2_feature_override_table(self):
        self.assertGreaterEqual(coredb.schema_version(self.conn), 2)
        names = {r[0] for r in self.conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        self.assertIn("feature_override", names)

    def test_sync_safe_roundtrip_and_rollback(self):
        out = self.tmp / "edit_master.xlsx"
        info = sync_service.export_for_edit(self.conn, MASTER, out, scope="master")
        self.assertIn("기능_DB", info["sheets"])

        wb = openpyxl.load_workbook(out)
        self.assertIn("_meta", wb.sheetnames)
        ws = wb["기능_DB"]
        # 5행 Title_Short 안전 수정
        hdr = {ws.cell(3, c).value: c for c in range(1, ws.max_column + 1) if ws.cell(3, c).value}
        target_fid = ws.cell(5, hdr["Func_ID"]).value
        old_ts = ws.cell(5, hdr["Title_Short"]).value
        ws.cell(5, hdr["Title_Short"]).value = "축약제목_동기화테스트"
        wb.save(out)
        wb.close()

        res = sync_service.import_from_excel(self.conn, out.read_bytes(), self.bk_dir, DIRS["auto_images"])
        self.assertEqual(res["applied"]["updated"], 1)
        self.assertEqual(len(res["pending_risks"]), 0)
        self.assertIsNotNone(res["backup_file"])
        cur_ts = self.conn.execute("SELECT title_short FROM feature WHERE code=?", (target_fid,)).fetchone()[0]
        self.assertEqual(cur_ts, "축약제목_동기화테스트")

        # 되돌리기 검증
        self.conn.close()
        rb = sync_service.rollback_sync(self.db_path, self.bk_dir, res["backup_file"])
        self.assertEqual(rb["status"], "rolled_back")
        self.conn = coredb.connect(self.db_path)
        restored_ts = self.conn.execute("SELECT title_short FROM feature WHERE code=?", (target_fid,)).fetchone()[0]
        self.assertEqual(restored_ts, old_ts)

    def test_sync_detects_risks_and_applies_selected(self):
        out = self.tmp / "risk_master.xlsx"
        sync_service.export_for_edit(self.conn, MASTER, out, scope="master")

        wb = openpyxl.load_workbook(out)
        ws = wb["기능_DB"]
        hdr = {ws.cell(3, c).value: c for c in range(1, ws.max_column + 1) if ws.cell(3, c).value}
        fid_row5 = ws.cell(5, hdr["Func_ID"]).value
        fid_row6 = ws.cell(6, hdr["Func_ID"]).value
        fid_row7 = ws.cell(7, hdr["Func_ID"]).value

        # 1) 필수값 공백화 (row5 Key_Message 삭제)
        ws.cell(5, hdr["Key_Message"]).value = ""
        # 2) revision 충돌 유도: row6을 엑셀에서 고치고 DB에서도 먼저 수정
        ws.cell(6, hdr["Title_Short"]).value = "엑셀쪽수정"
        # 3) 행 삭제 (row7 제거)
        ws.delete_rows(7, 1)
        wb.save(out)
        wb.close()

        # DB 쪽에서 row6 revision 증가
        self.conn.execute("UPDATE feature SET revision = revision + 1 WHERE code = ?", (fid_row6,))

        res = sync_service.import_from_excel(self.conn, out.read_bytes(), self.bk_dir, DIRS["auto_images"])
        risk_types = {r["type"] for item in res["pending_risks"] for r in item["reasons"]}
        self.assertIn("required_cleared", risk_types)
        self.assertIn("revision_conflict", risk_types)
        self.assertIn("missing_row", risk_types)

        # missing_row 항목만 선택 반영
        missing_items = [x for x in res["pending_risks"] if x["pk"] == fid_row7]
        self.assertEqual(len(missing_items), 1)
        app_res = sync_service.apply_selected_risks(self.conn, missing_items, self.bk_dir, DIRS["auto_images"])
        self.assertEqual(app_res["applied_count"], 1)

    def test_multi_project_isolation_override_and_promote(self):
        p1_list = project_service.list_projects(self.conn)
        p1_code = p1_list["active_project_code"]

        # 새 프로젝트 생성 → 자동 활성화 + 폴더 생성
        created = project_service.create_project(
            self.conn, name="신규 테스트 사업", client_name="테스트공사", workspace_root=self.tmp
        )
        p2_code = created["project_code"]
        self.assertNotEqual(p1_code, p2_code)
        self.assertTrue((Path(created["project_dir"]) / "90_결과물").is_dir())
        self.assertEqual(project_service.read_project_table(self.conn, "storyboard")["count"], 0)

        # 사업별 Override 설정 → 스냅샷에만 반영되고 마스터 feature는 불변
        target_code = self.conn.execute("SELECT code FROM feature WHERE status='verified' LIMIT 1").fetchone()[0]
        orig_msg = self.conn.execute("SELECT key_message FROM feature WHERE code=?", (target_code,)).fetchone()[0]
        project_service.upsert_feature_override(self.conn, target_code, {"Key_Message": "테스트공사 맞춤형 거버닝"})

        snap = self.tmp / "p2_snap.xlsx"
        snapshot_service.build_snapshot(self.conn, MASTER, snap, project_code=p2_code)
        wb = openpyxl.load_workbook(snap, data_only=True)
        ws = wb["기능_DB"]
        hdr = {ws.cell(3, c).value: c for c in range(1, ws.max_column + 1) if ws.cell(3, c).value}
        snap_msg = next(
            ws.cell(r, hdr["Key_Message"]).value
            for r in range(5, ws.max_row + 1) if ws.cell(r, hdr["Func_ID"]).value == target_code
        )
        wb.close()
        self.assertEqual(snap_msg, "테스트공사 맞춤형 거버닝")
        self.assertEqual(self.conn.execute("SELECT key_message FROM feature WHERE code=?", (target_code,)).fetchone()[0], orig_msg)

        # 원래 프로젝트로 전환 시 기존 장표 32장 유지
        project_service.switch_active_project(self.conn, p1_code)
        self.assertEqual(project_service.read_project_table(self.conn, "storyboard")["count"], 32)

        # project_only 승격 테스트
        sg_new = self.conn.execute("SELECT code FROM feature WHERE code LIKE 'SG-NEW-%' LIMIT 1").fetchone()[0]
        self.conn.execute("UPDATE feature SET status='project_only' WHERE code=?", (sg_new,))
        pr = project_service.promote_feature(self.conn, sg_new)
        self.assertEqual(pr["status"], "promoted")
        self.assertNotEqual(pr["new_code"], sg_new)
        self.assertEqual(self.conn.execute("PRAGMA foreign_key_check").fetchall(), [])


if __name__ == "__main__":
    unittest.main()
