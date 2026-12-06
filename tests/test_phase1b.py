# -*- coding: utf-8 -*-
"""
Phase 1b 단위 테스트 — python -m unittest discover -s tests -v
실제 DB·엑셀은 읽기 전용(또는 임시 복사본)으로만 사용합니다.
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
    export_service,
    migration_service,
    project_service,
    snapshot_service,
    taxonomy_service,
    triage_service,
)
from core.validators.save_validator import ValidationError, validate_record  # noqa: E402
import workspace_resolver as wr  # noqa: E402

DIRS = wr.get_target_dirs()
MASTER = DIRS["master_db"] / sm.MASTER_EXCEL_NAME
TRIAGE = DIRS["output"] / "SG-NEW_병합판정_20261206.xlsx"
HAS_MASTER = MASTER.is_file()


@unittest.skipUnless(HAS_MASTER, "마스터 엑셀 없음")
class Phase1bServiceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.base_tmp = Path(tempfile.mkdtemp(prefix="oxh_1b_base_"))
        cls.seed_db = cls.base_tmp / "seed.db"
        migration_service.run_migration(MASTER, cls.seed_db, cls.base_tmp / "bk", DIRS["auto_images"])

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.base_tmp, ignore_errors=True)

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="oxh_1b_"))
        self.db_path = self.tmp / "oxh.db"
        shutil.copy2(self.seed_db, self.db_path)
        self.conn = coredb.connect(self.db_path)

    def tearDown(self):
        self.conn.close()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_validator_blocks_bad_asset_code_and_date(self):
        with self.assertRaises(ValidationError):
            validate_record("func", {"Func_ID": "SG-TEST-001", "Asset_Type": "UI", "Asset_Code": "bad-code!"})
        with self.assertRaises(ValidationError):
            validate_record("func", {"Func_ID": "SG-TEST-001", "Asset_Type": "CERT", "Asset_Code": "CERT_X", "Valid_Until": "not-a-date"})
        warns = validate_record("func", {"Func_ID": "SG-TEST-001", "Asset_Type": "CERT", "Asset_Code": "CERT_X"})
        self.assertTrue(any("만료일" in w for w in warns))

    def test_catalog_crud_revision_audit_and_soft_delete(self):
        res = catalog_service.upsert_catalog_record(
            self.conn,
            "func",
            {
                "Func_ID": "SG-TEST-999",
                "Product": "SecureGate V4.0",
                "Category_L": "07.운영/관리/감사",
                "Category_M": "테스트 기능",
                "Key_Message": "핵심 메시지",
                "Detail_Body": "[핵심정의] 테스트",
                "Asset_Type": "UI",
                "Asset_Code": "UI_SG_TEST_999",
            },
            sync_asset=True,
        )
        self.assertEqual(res["mode"], "inserted")
        # sync_asset로 asset도 자동 생성됨
        a = self.conn.execute("SELECT code FROM asset WHERE code='UI_SG_TEST_999'").fetchone()
        self.assertIsNotNone(a)

        # 수정 시 revision 증가 + audit_log 기록
        res2 = catalog_service.upsert_catalog_record(
            self.conn,
            "func",
            {
                "Func_ID": "SG-TEST-999",
                "Product": "SecureGate V4.0",
                "Category_L": "07.운영/관리/감사",
                "Category_M": "테스트 기능 수정",
                "Key_Message": "핵심 메시지 수정",
                "Detail_Body": "[핵심정의] 테스트",
                "Asset_Type": "UI",
                "Asset_Code": "UI_SG_TEST_999",
            },
        )
        self.assertEqual(res2["mode"], "updated")
        rev = self.conn.execute("SELECT revision FROM feature WHERE code='SG-TEST-999'").fetchone()[0]
        self.assertEqual(rev, 2)
        logs = catalog_service.list_audit_log(self.conn, entity="feature", limit=10)
        self.assertTrue(any(l["entity_code"] == "SG-TEST-999" and l["field"] == "category_m" for l in logs))

        # 미참조 삭제 → hard delete
        del_res = catalog_service.delete_catalog_record(self.conn, "func", "SG-TEST-999")
        self.assertEqual(del_res["mode"], "delete")
        # 스토리보드 참조 중인 기능 삭제 → soft delete (deprecated)
        ref_code = self.conn.execute("SELECT feature_code FROM storyboard_item WHERE feature_code IS NOT NULL LIMIT 1").fetchone()[0]
        del_ref = catalog_service.delete_catalog_record(self.conn, "func", ref_code)
        self.assertEqual(del_ref["mode"], "deprecate")
        st = self.conn.execute("SELECT status FROM feature WHERE code=?", (ref_code,)).fetchone()[0]
        self.assertEqual(st, "deprecated")

    def test_taxonomy_next_id(self):
        self.assertRegex(taxonomy_service.suggest_next_id(self.conn, "func", "07.운영/관리/감사"), r"^SG-ADM-\d{3}$")
        self.assertRegex(taxonomy_service.suggest_next_id(self.conn, "hr", "PM"), r"^HR-PM-\d{3}$")
        self.assertRegex(taxonomy_service.suggest_next_id(self.conn, "ref", "공공"), r"^REF-PUB-\d{3}$")

    def test_project_config_rfp_storyboard_and_bulk_tsv(self):
        cfg = project_service.read_project_config(self.conn)
        self.assertIn("Project_Name", cfg["config"])
        project_service.save_project_config(self.conn, {"Client_Name": "테스트발주처"})
        self.assertEqual(project_service.read_project_config(self.conn)["config"]["Client_Name"], "테스트발주처")

        tsv = "Req_ID\tCategory\tReq_Name\tReq_Detail\tCompliance\tNote\nTEST-001\t기능\t테스트요건\t상세내용\t수용\t비고"
        r = project_service.bulk_upsert_tsv(self.conn, "rfp", tsv, replace_all=False)
        self.assertEqual(r["count"], 1)
        tbl = project_service.read_project_table(self.conn, "rfp")
        self.assertTrue(any(row["Req_ID"] == "TEST-001" for row in tbl["rows"]))

        # 미등록 코드가 있는 스토리보드 저장 → find_unregistered_storyboard_ids 검출
        project_service.upsert_project_record(self.conn, "storyboard", {
            "Slide_No": "P-999",
            "Section_Path": "테스트",
            "Slide_Title": "미등록 테스트",
            "Layout_Code": "BENTO-1-DETAIL",
            "Mapped_IDs": "SG-UNREG-999",
        })
        missing = project_service.find_unregistered_storyboard_ids(self.conn)
        self.assertTrue(any(m["Func_ID"] == "SG-UNREG-999" for m in missing))

    def test_export_service_ai_and_hr_pptx(self):
        xlsx, stats = export_service.generate_ai_request_excel(self.conn, self.tmp)
        self.assertTrue(xlsx.is_file())
        self.assertEqual(stats["func"], 183)
        self.assertEqual(stats["hr"], 12)
        self.assertEqual(stats["ref_raw"], 1338)
        self.assertLess(stats["ref"], 100)

        hr_id = self.conn.execute("SELECT code FROM personnel LIMIT 1").fetchone()[0]
        pptx = export_service.generate_hr_profile_pptx(self.conn, self.tmp, [hr_id])
        self.assertTrue(pptx.is_file())

    def _make_clean_triage_copy(self) -> Path:
        clean_xlsx = self.tmp / "clean_triage.xlsx"
        wb = openpyxl.load_workbook(TRIAGE)
        ws = wb["SG-NEW_병합판정"]
        # SG-NEW-026의 중복 신규코드 오타(SG-ADM-016)를 SG-ADM-015로 보정한 임시본 생성
        for r in range(2, ws.max_row + 1):
            if ws.cell(r, 1).value == "SG-NEW-026" and ws.cell(r, 13).value == "SG-ADM-016":
                ws.cell(r, 13).value = "SG-ADM-015"
        wb.save(clean_xlsx)
        wb.close()
        return clean_xlsx

    @unittest.skipUnless(TRIAGE.is_file(), "판정표 엑셀 없음")
    def test_apply_triage_dry_run_and_apply_and_idempotency(self):
        clean_triage = self._make_clean_triage_copy()
        dry = triage_service.apply_triage(self.conn, clean_triage, dry_run=True)
        self.assertEqual(dry["merged"], 46)
        self.assertEqual(dry["promoted"], 17)
        self.assertEqual(dry["project_only"], 11)
        # dry-run은 DB 미변경
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM feature WHERE status='deprecated'").fetchone()[0], 0)

        # 실제 반영
        res = triage_service.apply_triage(self.conn, clean_triage, backup_dir=self.tmp / "bk", dry_run=False)
        self.assertTrue(Path(res["backup_path"]).is_file())
        self.assertEqual(self.conn.execute("PRAGMA foreign_key_check").fetchall(), [])
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM feature WHERE status='deprecated'").fetchone()[0], 63)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM feature WHERE status='project_only'").fetchone()[0], 11)
        # 신규 코드 17건 생성 확인 (SG-PMO-001~007, SG-FILE-026 등)
        self.assertEqual(res["new_code_map"].get("SG-NEW-058"), "SG-FILE-026")
        self.assertEqual(res["new_code_map"].get("SG-NEW-007"), "SG-PMO-001")
        # 재실행 시 멱등성 (이미 deprecated된 행 건너뜀, project_only 11건만 유지)
        res2 = triage_service.apply_triage(self.conn, clean_triage, dry_run=True)
        self.assertEqual(res2["merged"], 0)
        self.assertEqual(res2["promoted"], 0)

        # 반영 후 스냅샷 생성 정상 동작
        snap = self.tmp / "post_triage_snap.xlsx"
        st = snapshot_service.build_snapshot(self.conn, MASTER, snap)
        self.assertEqual(st["feature"], 183 - 46)  # 183 - 63(deprecated) + 17(promoted) = 137

    @unittest.skipUnless(TRIAGE.is_file(), "판정표 엑셀 없음")
    def test_apply_triage_blocks_duplicate_slide_cards(self):
        # 고의로 SG-NEW-004를 SG-APPR-002로 병합시켜 P-023 중복 유도 → 차단되어야 함
        bad_xlsx = self._make_clean_triage_copy()
        wb = openpyxl.load_workbook(bad_xlsx)
        ws = wb["SG-NEW_병합판정"]
        for r in range(2, ws.max_row + 1):
            if ws.cell(r, 1).value == "SG-NEW-004":
                ws.cell(r, 10).value = "병합"
                ws.cell(r, 11).value = "SG-APPR-002"
        wb.save(bad_xlsx)
        wb.close()
        with self.assertRaises(triage_service.TriageValidationError) as ctx:
            triage_service.apply_triage(self.conn, bad_xlsx, dry_run=False)
        self.assertIn("P-023", str(ctx.exception))


if __name__ == "__main__":
    unittest.main()
