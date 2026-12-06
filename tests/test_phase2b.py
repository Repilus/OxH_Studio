# -*- coding: utf-8 -*-
"""
tests/test_phase2b.py — Phase 2b 경쟁사 분석 및 차별화 비교 매트릭스 단위 테스트
"""
from __future__ import annotations

import datetime as _dt
import tempfile
import unittest
from pathlib import Path

from core import db as coredb
from core.services import competitor_service, health_service, project_service, rfp_judge_service


class TestPhase2bCompetitorMatrix(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmp.name) / "test_2b.db"
        self.conn = coredb.connect(self.db_path)
        self.addCleanup(self._cleanup_db)
        now = coredb.now_iso()
        created = project_service.create_project(
            self.conn, name="망연계 고도화 사업", client_name="테스트기관"
        )
        self.project_code = created["project_code"]
        with coredb.transaction(self.conn):
            pid = self.conn.execute("SELECT id FROM project WHERE code=?", (self.project_code,)).fetchone()["id"]
            self.conn.execute(
                "INSERT INTO feature (code, product_name, category_l, category_m, detail_body, rfp_keywords, status, created_at, updated_at) "
                "VALUES ('SG-FILE-001', 'SecureGate', '파일전송', '악성코드 무해화(CDR)', '자체 고속 CDR 스트리밍 엔진 지원', 'CDR,무해화,첨부파일', 'verified', ?, ?)",
                (now, now),
            )
            self.conn.execute(
                "INSERT INTO requirement (project_id, req_code, category, req_name, req_detail, sort) "
                "VALUES (?, 'REQ-001', '보안', '첨부파일 악성코드 무해화', '망연계 파일전송 시 대용량 첨부파일 CDR 무해화 지원', 1)",
                (pid,),
            )

    def _cleanup_db(self):
        try:
            self.conn.close()
        except Exception:
            pass
        try:
            self.tmp.cleanup()
        except Exception:
            pass

    def tearDown(self):
        pass

    def test_schema_v5_and_competitor_crud(self):
        self.assertEqual(coredb.schema_version(self.conn), 5)
        r1 = competitor_service.upsert_competitor(self.conn, name="A사", product_name="NetA v3", segment="망연계")
        self.assertEqual(r1["code"], "COMP-001")
        r2 = competitor_service.upsert_competitor(self.conn, name="B사", product_name="GateB")
        self.assertEqual(r2["code"], "COMP-002")

        comps = competitor_service.list_competitors(self.conn)
        self.assertEqual(len(comps), 2)

        competitor_service.delete_competitor(self.conn, "COMP-002")
        self.assertEqual(len(competitor_service.list_competitors(self.conn)), 1)

    def test_point_mandatory_meta_and_staleness_health(self):
        competitor_service.upsert_competitor(self.conn, name="A사", code="COMP-001")
        today = _dt.date.today()
        fresh_date = today.strftime("%Y-%m-%d")
        stale_date = (today - _dt.timedelta(days=200)).strftime("%Y-%m-%d")

        # 필수 확인일/출처 누락 거부
        with self.assertRaises(ValueError):
            competitor_service.upsert_point(
                self.conn, competitor_code="COMP-001", capability_axis="CDR·악성코드 무해화",
                topic="무해화 속도", verified_at="", source_type="공개규격서", confidence="확정",
            )
        with self.assertRaises(ValueError):
            competitor_service.upsert_point(
                self.conn, competitor_code="COMP-001", capability_axis="CDR·악성코드 무해화",
                topic="무해화 속도", verified_at=fresh_date, source_type="잘못된출처", confidence="확정",
            )

        # 정상 등록 + 없는 기능 ID 경고 확인
        res_fresh = competitor_service.upsert_point(
            self.conn,
            competitor_code="COMP-001",
            capability_axis="CDR·악성코드 무해화",
            topic="대용량 첨부파일 무해화",
            our_position="자체 고속 스트리밍 CDR",
            comp_position="외산 OEM 연동",
            advantage="우위",
            diff_logic="단일 벤더 기술지원 및 3배 고속 처리",
            counter_script="BMT 실측 기준 제시",
            linked_feature_codes="SG-FILE-001, SG-NO-EXIST",
            verified_at=fresh_date,
            source_type="BMT·POC",
            confidence="확정",
        )
        self.assertFalse(res_fresh["is_stale"])
        self.assertTrue(any("SG-NO-EXIST" in w for w in res_fresh["warnings"]))

        # 200일 경과(6개월 초과) 노후 포인트 등록 → health_service 자동 감지
        res_stale = competitor_service.upsert_point(
            self.conn,
            competitor_code="COMP-001",
            capability_axis="인증·컴플라이언스",
            topic="CC인증 EAL4",
            our_position="최신 버전 CC인증 보유",
            comp_position="구버전 인증",
            advantage="우위",
            verified_at=stale_date,
            source_type="조달청",
            confidence="추정",
        )
        self.assertTrue(res_stale["is_stale"])

        health = health_service.evaluate_asset_health(self.conn)
        self.assertEqual(health["summary"]["stale_competitor_points"], 1)
        self.assertEqual(len(health["details"]["stale_competitor_points"]), 1)

    def test_matrix_export_and_project_recommendation(self):
        today_str = _dt.date.today().strftime("%Y-%m-%d")
        competitor_service.upsert_competitor(self.conn, name="A사", code="COMP-001", product_name="NetA")
        competitor_service.upsert_competitor(self.conn, name="B사", code="COMP-002", product_name="GateB")

        competitor_service.upsert_point(
            self.conn, competitor_code="COMP-001", capability_axis="CDR·악성코드 무해화",
            topic="대용량 첨부파일 무해화", our_position="자체 고속 CDR", comp_position="외산 OEM",
            advantage="우위", diff_logic="단일 벤더 고속 처리", linked_feature_codes="SG-FILE-001",
            verified_at=today_str, source_type="공개규격서", confidence="확정",
        )
        competitor_service.upsert_point(
            self.conn, competitor_code="COMP-002", capability_axis="CDR·악성코드 무해화",
            topic="대용량 첨부파일 무해화", our_position="자체 고속 CDR", comp_position="기본 백신만 제공",
            advantage="우위", diff_logic="제로데이 문서 무해화 지원", linked_feature_codes="SG-FILE-001",
            verified_at=today_str, source_type="조달청", confidence="확정",
        )

        mat = competitor_service.build_comparison_matrix(self.conn, competitor_codes=["COMP-001", "COMP-002"])
        self.assertEqual(mat["summary"]["competitor_count"], 2)
        self.assertEqual(mat["summary"]["row_count"], 1)
        self.assertIn("NetA", mat["tsv"])
        self.assertIn("GateB", mat["tsv"])
        self.assertIn("| 역량 축 |", mat["markdown"])
        self.assertIn(self.project_code, mat["ai_prompt"])

        # RFP 1차 판단 실행 후 프로젝트 연계 추천 확인
        rfp_judge_service.judge_project_requirements(self.conn, save=True)
        rec = competitor_service.recommend_for_project(self.conn)
        self.assertEqual(rec["project_code"], self.project_code)
        self.assertEqual(rec["total_matched"], 2)
        self.assertIn("SG-FILE-001", rec["items"][0]["matched_feature_codes"])
        self.assertIn("REQ-001", rec["items"][0]["matched_req_codes"])

    def test_bulk_import_markdown_and_tsv_with_error_isolation(self):
        competitor_service.upsert_competitor(self.conn, name="G사", code="COMP-001", product_name="GateG")
        prompt = competitor_service.build_extract_prompt("G사", "GateG")
        self.assertIn("마크다운 표 또는 탭 구분 TSV", prompt)

        # 로컬 Gemma가 코드펜스 + 마크다운 표 + 오류 행(우열 값 이상)을 섞어 출력한 시나리오
        raw_md = """```markdown
| 역량축 | 비교항목 | 당사강점 | 경쟁사현황 | 우열 | 차별화논리 | 방어멘트 | 연결기능ID | 출처구분 | 확정여부 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| CDR·악성코드 무해화 | 대용량 무해화 | 자체 고속 CDR | 외산 OEM 연동 | 우위 | 단일 벤더 고속 지원 | BMT 실측 제시 | SG-FILE-001 | 공개규격서 | 확정 |
| 성능·안정성 | 이중화 전환 | 1초 이내 절체 | 5초 소요 | 압도적강점 | 무중단 운영 | 데모 시연 | - | 조달청 | 추정 |
| 운영·관리 편의성 | | 당사 강점 | 경쟁사 | 잘못된값 | 논리 | 멘트 | - | 기타 | 추정 |
```"""
        prev = competitor_service.bulk_import_points(
            self.conn, competitor_code="COMP-001", raw_text=raw_md, dry_run=True, verified_at="2026-12-06"
        )
        self.assertEqual(prev["total"], 3)
        self.assertEqual(prev["valid_count"], 2)  # '압도적강점'은 '우위'로 보정, 3번째 행은 비교항목 누락+우열오류로 차단
        self.assertEqual(prev["error_count"], 1)

        imp = competitor_service.bulk_import_points(
            self.conn, competitor_code="COMP-001", raw_text=raw_md, dry_run=False, verified_at="2026-12-06"
        )
        self.assertEqual(imp["saved_count"], 2)
        self.assertEqual(imp["skipped_error_count"], 1)
        self.assertEqual(len(competitor_service.list_points(self.conn, competitor_code="COMP-001")), 2)


if __name__ == "__main__":
    unittest.main()
