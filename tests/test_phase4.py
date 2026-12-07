# -*- coding: utf-8 -*-
"""
tests/test_phase4.py — Phase 4 데이터 정리(고아 이미지 격리·복구, 누락 P0/P1/P2 엑셀, 실존 자산 일괄 검수) 테스트
"""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from core import db as coredb
from core.services import data_cleanup_service, project_service


class TestPhase4DataCleanup(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.db_path = self.root / "test_p4.db"
        self.img_dir = self.root / "imgs"
        self.bk_dir = self.root / "bk"
        (self.img_dir / "UI").mkdir(parents=True)
        (self.img_dir / "DIAG").mkdir(parents=True)
        self.bk_dir.mkdir(parents=True)

        # 실존 파일 2개 (1개 활성, 1개 deprecated 고아)
        (self.img_dir / "UI" / "UI_ACTIVE.png").write_bytes(b"PNG")
        (self.img_dir / "DIAG" / "DIAG_SG_NEW_999.png").write_bytes(b"PNG")
        (self.img_dir / "DIAG" / "DIAG_RANDOM.png").write_bytes(b"PNG")

        self.conn = coredb.connect(self.db_path)
        self.addCleanup(self._cleanup)
        now = coredb.now_iso()
        created = project_service.create_project(self.conn, name="Phase4 사업", client_name="테스트")
        self.project_code = created["project_code"]
        pid = self.conn.execute("SELECT id FROM project WHERE code = ?", (self.project_code,)).fetchone()["id"]
        with coredb.transaction(self.conn):
            self.conn.execute(
                "INSERT INTO asset (code, asset_type, status, review_status, created_at, updated_at) "
                "VALUES ('UI_ACTIVE', 'UI', 'verified', '', ?, ?)",
                (now, now),
            )
            self.conn.execute(
                "INSERT INTO asset (code, asset_type, status, review_status, created_at, updated_at) "
                "VALUES ('UI_MISSING_P0', 'UI', 'verified', '', ?, ?)",
                (now, now),
            )
            self.conn.execute(
                "INSERT INTO feature (code, product_name, category_l, category_m, asset_type, asset_code, status, created_at, updated_at) "
                "VALUES ('SG-1', 'SG', 'L', '활성기능', 'UI', 'UI_ACTIVE', 'verified', ?, ?)",
                (now, now),
            )
            self.conn.execute(
                "INSERT INTO feature (code, product_name, category_l, category_m, asset_type, asset_code, status, created_at, updated_at) "
                "VALUES ('SG-2', 'SG', 'L', '누락P0기능', 'UI', 'UI_MISSING_P0', 'verified', ?, ?)",
                (now, now),
            )
            cur = self.conn.execute(
                "INSERT INTO storyboard_slide (project_id, slide_no, slide_title, layout_code, sort) "
                "VALUES (?, 'P-001', '테스트', 'BENTO-1-DETAIL', 1)",
                (pid,),
            )
            self.conn.execute(
                "INSERT INTO storyboard_item (slide_id, seq, feature_code) VALUES (?, 1, 'SG-2')",
                (cur.lastrowid,),
            )

    def _cleanup(self):
        try:
            self.conn.close()
        except Exception:
            pass
        try:
            self.tmp.cleanup()
        except Exception:
            pass

    def test_orphan_archive_and_restore(self):
        an = data_cleanup_service.analyze_orphan_images(self.conn, self.img_dir)
        self.assertEqual(an["total"], 2)
        self.assertEqual(an["counts"]["deprecated_ref"], 1)
        self.assertEqual(an["counts"]["unreferenced_other"], 1)

        res = data_cleanup_service.archive_orphan_images(
            self.conn, self.img_dir, self.bk_dir, categories=("deprecated_ref",), dry_run=False
        )
        self.assertEqual(res["moved_count"], 1)
        self.assertFalse((self.img_dir / "DIAG" / "DIAG_SG_NEW_999.png").exists())

        # 원복 확인
        rest = data_cleanup_service.restore_orphan_archive(Path(res["archive_dir"]), self.img_dir)
        self.assertEqual(rest["restored_count"], 1)
        self.assertTrue((self.img_dir / "DIAG" / "DIAG_SG_NEW_999.png").exists())

    def test_missing_priority_excel_and_auto_confirm_assets(self):
        xlsx = self.root / "missing.xlsx"
        exp = data_cleanup_service.export_missing_images_excel(self.conn, self.img_dir, xlsx, project_code=self.project_code)
        self.assertEqual(exp["total"], 1)
        self.assertEqual(exp["counts"]["P0"], 1)
        self.assertTrue(xlsx.is_file())

        prev = data_cleanup_service.auto_confirm_existing_assets(self.conn, self.img_dir, dry_run=True)
        self.assertEqual(prev["confirmable_count"], 1)
        self.assertEqual(prev["remaining_count"], 1)

        done = data_cleanup_service.auto_confirm_existing_assets(self.conn, self.img_dir, dry_run=False)
        self.assertEqual(done["confirmed_count"], 1)
        row = self.conn.execute("SELECT review_status FROM asset WHERE code = 'UI_ACTIVE'").fetchone()
        self.assertEqual(row["review_status"], "확인완료(자동)")


if __name__ == "__main__":
    unittest.main()
