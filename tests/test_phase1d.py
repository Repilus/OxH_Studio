# -*- coding: utf-8 -*-
"""
Phase 1d 단위 테스트 — 스키마 v3 · 컴플라이언스 SQLite 통합 · 인증/자산 건강도 · 순수 openpyxl 실적 추출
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

import compliance_manager as cm  # noqa: E402
from core import db as coredb  # noqa: E402
from core import sheet_map as sm  # noqa: E402
from core.services import (  # noqa: E402
    health_service,
    migration_service,
    reference_service,
)
import workspace_resolver as wr  # noqa: E402

DIRS = wr.get_target_dirs()
MASTER = DIRS["master_db"] / sm.MASTER_EXCEL_NAME
HAS_MASTER = MASTER.is_file()


@unittest.skipUnless(HAS_MASTER, "마스터 엑셀 없음")
class Phase1dTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.base_tmp = Path(tempfile.mkdtemp(prefix="oxh_1d_base_"))
        cls.seed_db = cls.base_tmp / "seed.db"
        migration_service.run_migration(MASTER, cls.seed_db, cls.base_tmp / "bk", DIRS["auto_images"])

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.base_tmp, ignore_errors=True)

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="oxh_1d_"))
        self.db_path = self.tmp / "oxh.db"
        shutil.copy2(self.seed_db, self.db_path)
        self.conn = coredb.connect(self.db_path)

    def tearDown(self):
        self.conn.close()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_migration_v3_tables(self):
        self.assertGreaterEqual(coredb.schema_version(self.conn), 3)
        names = {r[0] for r in self.conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        for t in ("certification", "compliance_clause", "feature_compliance"):
            self.assertIn(t, names)

    def test_compliance_sqlite_bootstrap_and_crud(self):
        mgr = cm.ComplianceManager(data_root=str(DIRS["workspace_root"]), sqlite_path=self.db_path)
        stats = mgr.get_stats()
        self.assertGreaterEqual(stats["total_count"], 20)

        paged = mgr.search_items_paged(keyword="망", limit=5)
        self.assertLessEqual(paged["count"], 5)

        saved = mgr.upsert_item({
            "comp_id": "TEST-COMP-001",
            "control_code": "T-01",
            "title": "테스트 조항",
            "domain": cm.COMPLIANCE_DOMAINS[0],
            "product_tags": ["망간자료전송"],
            "verbatim_text": "테스트 원문입니다.",
        })
        self.assertEqual(saved["comp_id"], "TEST-COMP-001")
        self.assertIsNotNone(mgr.get_item_by_id("TEST-COMP-001"))
        md = mgr.export_notion_markdown([saved])
        self.assertIn("테스트 조항", md)
        self.assertTrue(mgr.delete_item("TEST-COMP-001"))
        self.assertIsNone(mgr.get_item_by_id("TEST-COMP-001"))

    def test_cert_seed_and_health_dashboard(self):
        seeded = health_service.seed_certifications_from_assets(self.conn)
        self.assertGreater(seeded, 0)
        certs = health_service.list_certifications(self.conn)
        self.assertEqual(len(certs), seeded)

        # 인증 만료일 수정 시 연결된 asset.valid_until 동기화
        c0 = certs[0]
        health_service.upsert_certification(self.conn, {
            "code": c0["code"], "name": c0["name"], "asset_code": c0["asset_code"], "valid_until": "2029-12-31",
        })
        av = self.conn.execute("SELECT valid_until FROM asset WHERE code=?", (c0["asset_code"],)).fetchone()[0]
        self.assertEqual(av, "2029-12-31")

        health = health_service.evaluate_asset_health(self.conn, auto_images_dir=DIRS["auto_images"])
        for k in ("cert_issues", "missing_images", "orphan_images", "unreviewed_assets", "short_text_gaps", "unmapped_ref_products", "stale_reviews"):
            self.assertIn(k, health["summary"])
            self.assertIn(k, health["details"])

    def test_reference_export_without_pandas(self):
        out = self.tmp / "ref_pub.xlsx"
        cnt = reference_service.query_and_export_references(
            self.conn, out, sectors=["PUB"], recent_years=3, scale_mode="amount"
        )
        self.assertGreater(cnt, 0)
        self.assertTrue(out.is_file())
        wb = openpyxl.load_workbook(out, data_only=True)
        ws = wb["레퍼런스_추출결과"]
        self.assertEqual(ws.cell(2, 6).value, "계약규모 (원)")
        self.assertEqual(ws.max_row, cnt + 2)
        wb.close()


if __name__ == "__main__":
    unittest.main()
