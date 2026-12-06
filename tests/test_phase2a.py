# -*- coding: utf-8 -*-
"""
Phase 2a 단위 테스트 — 스키마 v4 · 결정론적 RFP 1차 판단 · 4중 근거 · 독소조항 탐지 · TSV/프롬프트 출력
"""
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

CODE_DIR = Path(__file__).resolve().parent.parent
if str(CODE_DIR) not in sys.path:
    sys.path.insert(0, str(CODE_DIR))

import compliance_manager as cm  # noqa: E402
from core import db as coredb  # noqa: E402
from core import sheet_map as sm  # noqa: E402
from core.services import migration_service, rfp_judge_service  # noqa: E402
import workspace_resolver as wr  # noqa: E402

DIRS = wr.get_target_dirs()
MASTER = DIRS["master_db"] / sm.MASTER_EXCEL_NAME
HAS_MASTER = MASTER.is_file()


@unittest.skipUnless(HAS_MASTER, "마스터 엑셀 없음")
class Phase2aJudgeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.base_tmp = Path(tempfile.mkdtemp(prefix="oxh_2a_base_"))
        cls.seed_db = cls.base_tmp / "seed.db"
        migration_service.run_migration(MASTER, cls.seed_db, cls.base_tmp / "bk", DIRS["auto_images"])
        # 컴플라이언스 JSON 자동 이관
        cm.ComplianceManager(data_root=str(DIRS["workspace_root"]), sqlite_path=cls.seed_db)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.base_tmp, ignore_errors=True)

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="oxh_2a_"))
        self.db_path = self.tmp / "oxh.db"
        shutil.copy2(self.seed_db, self.db_path)
        self.conn = coredb.connect(self.db_path)

    def tearDown(self):
        self.conn.close()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_migration_v4_rfp_judgment_table(self):
        self.assertGreaterEqual(coredb.schema_version(self.conn), 4)
        names = {r[0] for r in self.conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        self.assertIn("rfp_judgment", names)

    def test_project_judgment_is_deterministic_and_links_4way_evidence(self):
        r1 = rfp_judge_service.judge_project_requirements(self.conn, save=True)
        r2 = rfp_judge_service.judge_project_requirements(self.conn, save=False)
        self.assertEqual(r1["summary"], r2["summary"])
        self.assertEqual(r1["rfi_tsv"], r2["rfi_tsv"])
        self.assertEqual(r1["summary"]["total"], 29)

        by_code = {it["req_code"]: it for it in r1["items"]}
        # REQ-SEC-001: CC인증·보안기능확인서·KCMVP → 인증 근거 연결
        sec1 = by_code["REQ-SEC-001"]
        self.assertGreater(len(sec1["cert_refs"]), 0)
        # REQ-COMP-002: 최근 3년 금융권 실적 → 실적 근거 연결
        comp2 = by_code["REQ-COMP-002"]
        self.assertIsNotNone(comp2["ref_evidence"])
        self.assertIn("FIN", comp2["ref_evidence"]["sectors"])
        self.assertGreater(comp2["ref_evidence"]["matched_count"], 0)
        # REQ-S2S-001: S2S 기능 매칭
        s2s1 = by_code["REQ-S2S-001"]
        self.assertTrue(any(c["code"].startswith("SG-S2S-") for c in s2s1["candidates"]))

        # TSV는 헤더 + 29행, 각 10열
        tsv_lines = r1["rfi_tsv"].splitlines()
        self.assertEqual(len(tsv_lines), 30)
        self.assertEqual(len(tsv_lines[0].split("\t")), 10)

        # 저장된 판정 조회 & 실무자 확정 저장
        listed = rfp_judge_service.list_project_judgments(self.conn)
        self.assertEqual(listed["summary"]["total"], 29)
        top_feat = s2s1["candidates"][0]["code"]
        rfp_judge_service.update_judgment(
            self.conn, "REQ-S2S-001", final_decision="수용", selected_feature_code=top_feat, reviewer_note="검토 완료"
        )
        listed2 = rfp_judge_service.list_project_judgments(self.conn)
        updated = next(x for x in listed2["items"] if x["req_code"] == "REQ-S2S-001")
        self.assertEqual(updated["final_decision"], "수용")
        self.assertEqual(updated["reviewer_note"], "검토 완료")

    def test_toxic_risk_rules_detection(self):
        out = rfp_judge_service.judge_raw_items(self.conn, [
            {
                "Req_ID": "TOX-001",
                "Category": "계약조건",
                "Req_Name": "무상 커스터마이징 및 24시간 상주",
                "Req_Detail": "모든 추가 요구사항은 무상 커스터마이징으로 처리하며, 지체상금 및 24시간 상주 인력을 배치해야 한다.",
            },
            {
                "Req_ID": "TOX-002",
                "Category": "기술",
                "Req_Name": "단종 OS 지원",
                "Req_Detail": "Windows 7 및 IE11 환경에서 정상 동작해야 한다.",
            },
        ])
        for it in out["items"]:
            self.assertEqual(it["risk_level"], "위험")
            self.assertEqual(it["local_decision"], "협의필요")
            self.assertEqual(it["needs_ai_review"], 1)
            self.assertGreater(len(it["risk_reasons"]), 0)
        self.assertIn("TOX-001", out["ai_followup_prompt"])


if __name__ == "__main__":
    unittest.main()
