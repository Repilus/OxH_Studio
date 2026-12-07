# -*- coding: utf-8 -*-
"""
tests/test_phase3.py — Phase 3 (3a Gate 3 설계·레이아웃 추천 · 3b TABLE-COMPETITOR/테마 · 3c Gate 4 시각 검증) 테스트
"""
from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from pptx import Presentation
from pptx.util import Inches, Pt

from core import db as coredb
from core.services import (
    competitor_service,
    project_service,
    snapshot_service,
    storyboard_design_service,
)
from scripts import check_final
from workspace_resolver import find_master_db_file, get_code_dir, get_target_dirs


class TestPhase3PptDesign(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmp.name) / "test_p3.db"
        self.conn = coredb.connect(self.db_path)
        self.addCleanup(self._cleanup_db)
        now = coredb.now_iso()
        created = project_service.create_project(self.conn, name="Phase3 테스트 사업", client_name="테스트발주처")
        self.project_code = created["project_code"]
        pid = self.conn.execute("SELECT id FROM project WHERE code = ?", (self.project_code,)).fetchone()["id"]
        with coredb.transaction(self.conn):
            self.conn.execute(
                "INSERT INTO feature (code, product_name, category_l, category_m, detail_body, title_short, body_short, asset_type, asset_code, status, created_at, updated_at) "
                "VALUES ('SG-F1', 'SecureGate', '파일', '기능1', '상세1', '기능1', '축약1', 'NONE', NULL, 'verified', ?, ?)",
                (now, now),
            )
            self.conn.execute(
                "INSERT INTO feature (code, product_name, category_l, category_m, detail_body, title_short, body_short, asset_type, asset_code, status, created_at, updated_at) "
                "VALUES ('SG-F2', 'SecureGate', '파일', '기능2', '상세2', '기능2', '축약2', 'NONE', NULL, 'verified', ?, ?)",
                (now, now),
            )
            self.conn.execute(
                "INSERT INTO requirement (project_id, req_code, category, req_name, req_detail, sort) "
                "VALUES (?, 'REQ-01', '기능', '요구1', '설명1', 1)",
                (pid,),
            )
            self.conn.execute(
                "INSERT INTO requirement (project_id, req_code, category, req_name, req_detail, sort) "
                "VALUES (?, 'REQ-02', '기능', '요구2', '설명2', 2)",
                (pid,),
            )
            # 슬라이드 1: 2개 기능 매핑했는데 BENTO-3-SPLIT으로 잘못 지정된 사례
            cur = self.conn.execute(
                "INSERT INTO storyboard_slide (project_id, slide_no, section_path, rfp_req_ref, slide_title, layout_code, sort) "
                "VALUES (?, 'P-001', '1. 개요', 'REQ-01', '기능 비교', 'BENTO-3-SPLIT', 1)",
                (pid,),
            )
            sid = cur.lastrowid
            self.conn.execute("INSERT INTO storyboard_item (slide_id, seq, feature_code) VALUES (?, 1, 'SG-F1')", (sid,))
            self.conn.execute("INSERT INTO storyboard_item (slide_id, seq, feature_code) VALUES (?, 2, 'SG-F2')", (sid,))

    def _cleanup_db(self):
        try:
            self.conn.close()
        except Exception:
            pass
        try:
            self.tmp.cleanup()
        except Exception:
            pass

    def test_phase3a_design_check_and_apply_layout(self):
        res = storyboard_design_service.check_storyboard_design(self.conn, project_code=self.project_code)
        self.assertEqual(res["summary"]["total_slides"], 1)
        self.assertEqual(res["summary"]["error_slides"], 1)
        self.assertEqual(res["summary"]["coverage_pct"], 50.0)
        self.assertEqual(len(res["unmapped_requirements"]), 1)

        sl = res["slides"][0]
        self.assertEqual(sl["recommended_layout"], "BENTO-2-SPLIT")
        self.assertTrue(sl["needs_layout_change"])

        # 추천 레이아웃 적용 후 재점검 → 오류 0건
        storyboard_design_service.apply_recommended_layout(self.conn, "P-001", "BENTO-2-SPLIT", project_code=self.project_code)
        res2 = storyboard_design_service.check_storyboard_design(self.conn, project_code=self.project_code)
        self.assertEqual(res2["summary"]["error_slides"], 0)
        self.assertEqual(res2["slides"][0]["layout_code"], "BENTO-2-SPLIT")

    def test_phase3b_competitor_table_snapshot_and_build(self):
        dirs = get_target_dirs()
        tpl = find_master_db_file(dirs["master_db"])
        if not tpl.is_file() or not (dirs["master_db"] / "Template_가로A4_Landscape.pptx").is_file():
            self.skipTest("마스터 템플릿 파일 없음")

        competitor_service.upsert_competitor(self.conn, name="경쟁사A", code="COMP-001", product_name="CompA")
        competitor_service.upsert_point(
            self.conn, competitor_code="COMP-001", capability_axis="CDR·악성코드 무해화",
            topic="대용량 무해화", our_position="자체 고속 CDR", comp_position="외산 OEM",
            advantage="우위", diff_logic="단일 벤더 고속 지원",
            verified_at="2026-12-06", source_type="공개규격서", confidence="확정",
        )
        # 슬라이드 1 수정 + 경쟁사 비교표 슬라이드 2 추가
        storyboard_design_service.apply_recommended_layout(self.conn, "P-001", "BENTO-2-SPLIT", project_code=self.project_code)
        pid = self.conn.execute("SELECT id FROM project WHERE code = ?", (self.project_code,)).fetchone()["id"]
        with coredb.transaction(self.conn):
            self.conn.execute(
                "INSERT INTO storyboard_slide (project_id, slide_no, section_path, rfp_req_ref, slide_title, layout_code, unresolved_json, sort) "
                "VALUES (?, 'P-002', '2. 차별화', 'REQ-02', '경쟁사 대비 차별화 비교', 'TABLE-COMPETITOR', ?, 2)",
                (pid, '[{"seq": 1, "code": "COMP-001"}]'),
            )
            self.conn.execute(
                "INSERT OR REPLACE INTO project_config (project_id, key, value) VALUES (?, 'Theme_Preset', 'public_navy')",
                (pid,),
            )
            self.conn.execute(
                "INSERT OR REPLACE INTO project_config (project_id, key, value) VALUES (?, 'Strict_Precheck', 'OFF')",
                (pid,),
            )

        snap_xlsx = Path(self.tmp.name) / "snap_p3.xlsx"
        out_dir = Path(self.tmp.name) / "out"
        out_dir.mkdir(exist_ok=True)
        stats = snapshot_service.build_snapshot(self.conn, tpl, snap_xlsx, project_code=self.project_code)
        self.assertEqual(stats.get("competitor_points"), 1)

        env = os.environ.copy()
        env["OXH_MASTER_DB_FILE"] = str(snap_xlsx)
        env["OXH_OUTPUT_DIR"] = str(out_dir)
        env["PYTHONIOENCODING"] = "utf-8"
        proc = subprocess.run(
            [sys.executable, str(get_code_dir() / "scripts" / "build_proposal.py")],
            cwd=str(get_code_dir()),
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=30,
        )
        self.assertEqual(proc.returncode, 0, proc.stdout + "\n" + proc.stderr)
        built = list(out_dir.glob("*.pptx"))
        self.assertEqual(len(built), 1)

        prs = Presentation(str(built[0]))
        self.assertEqual(len(prs.slides), 2)
        # 2번째 슬라이드에 경쟁사 비교표(TBL_AUTO)가 생성되었는지 확인
        tbl_shapes = [s for s in prs.slides[1].shapes if s.name == "TBL_AUTO"]
        self.assertEqual(len(tbl_shapes), 1)
        self.assertEqual(tbl_shapes[0].table.cell(1, 4).text.strip(), "우위")

    def test_phase3c_gate4_visual_checks(self):
        prs = Presentation()
        blank = prs.slide_layouts[6]
        s1 = prs.slides.add_slide(blank)
        s2 = prs.slides.add_slide(blank)

        # 겹치는 전경 도형 2개 + 비표준 글꼴 + 쪽번호 중복
        b1 = s1.shapes.add_textbox(Inches(1), Inches(1), Inches(3), Inches(1))
        b1.name = "TXT_CARD_TITLE_01"
        p1 = b1.text_frame.paragraphs[0]
        r1 = p1.add_run()
        r1.text = "테스트 제목 1"
        r1.font.name = "Comic Sans MS"
        r1.font.size = Pt(14)

        b2 = s1.shapes.add_textbox(Inches(1.2), Inches(1.1), Inches(3), Inches(1))
        b2.name = "TXT_CARD_BODY_01"
        b2.text_frame.text = "겹치는 본문"

        pg1 = s1.shapes.add_textbox(Inches(8), Inches(6), Inches(1), Inches(0.4))
        pg1.name = "TXT_PAGE_NUM"
        pg1.text_frame.text = "5"

        pg2 = s2.shapes.add_textbox(Inches(8), Inches(6), Inches(1), Inches(0.4))
        pg2.name = "TXT_PAGE_NUM"
        pg2.text_frame.text = "5"

        test_pptx = Path(self.tmp.name) / "gate4_test.pptx"
        prs.save(str(test_pptx))

        res = check_final.inspect_pptx(str(test_pptx))
        joined = "\n".join(res["warn"])
        self.assertIn("도형 겹침 의심", joined)
        self.assertIn("쪽 번호 중복", joined)
        self.assertIn("Comic Sans MS", joined)


if __name__ == "__main__":
    unittest.main()
