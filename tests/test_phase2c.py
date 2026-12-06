# -*- coding: utf-8 -*-
"""
tests/test_phase2c.py — Phase 2c 선택형 로컬 MCP 서버 · 2-루트 설정 · Staging 격리 검증
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from core import db as coredb
from core.services import competitor_service, mcp_service, project_service
from workspace_resolver import get_code_dir


class TestPhase2cLocalMcp(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmp.name) / "test_2c.db"
        self.conn = coredb.connect(self.db_path)
        self.addCleanup(self._cleanup_db)
        now = coredb.now_iso()
        project_service.create_project(self.conn, name="MCP 검증 사업", client_name="테스트처")
        with coredb.transaction(self.conn):
            self.conn.execute(
                "INSERT INTO feature (code, product_name, category_l, category_m, detail_body, rfp_keywords, status, created_at, updated_at) "
                "VALUES ('SG-FILE-001', 'SecureGate', '파일전송', '악성코드 무해화(CDR)', '고속 CDR 무해화 지원', 'CDR,무해화', 'verified', ?, ?)",
                (now, now),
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

    def test_schema_v6_and_2route_mode_config(self):
        self.assertEqual(coredb.schema_version(self.conn), 6)
        cfg = mcp_service.get_mcp_config_payload(self.conn)
        self.assertEqual(cfg["mode"], "chat_only")
        self.assertTrue(cfg["server_exists"])
        self.assertIn("oxh-studio", cfg["snippets"]["standard_json"])
        self.assertEqual(len(cfg["tools"]), 8)

        mcp_service.set_mcp_mode(self.conn, "local_mcp")
        self.assertEqual(mcp_service.get_mcp_mode(self.conn), "local_mcp")
        mcp_service.set_mcp_mode(self.conn, "chat_only")
        self.assertEqual(mcp_service.get_mcp_mode(self.conn), "chat_only")

    def test_mcp_self_test_and_stdio_tools_with_staging_isolation(self):
        # 1) self-test 핸드셰이크 확인
        st = mcp_service.run_mcp_self_test(db_path=self.db_path)
        self.assertTrue(st["ok"], st)
        self.assertEqual(st["tool_count"], 8)

        # 2) 실제 stdio 프로세스로 읽기 도구 + Staging 쓰기 도구 호출
        server_script = get_code_dir() / "mcp_server.py"
        env = os.environ.copy()
        env["OXH_DB_FILE"] = str(self.db_path)
        env["PYTHONIOENCODING"] = "utf-8"

        reqs = [
            {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2024-11-05"}},
            {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "search_features", "arguments": {"query": "CDR"}}},
            {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {
                "name": "stage_competitor_points",
                "arguments": {
                    "competitor_name": "M사",
                    "competitor_product": "MGate",
                    "capability_axis": "CDR·악성코드 무해화",
                    "topic": "첨부파일 무해화 속도",
                    "our_position": "자체 고속 CDR",
                    "comp_position": "외산 연동",
                    "advantage": "우위",
                    "diff_logic": "단일 벤더 고속 지원",
                    "linked_feature_codes": "SG-FILE-001",
                    "verified_at": "2026-12-06",
                    "source_type": "공개규격서",
                    "confidence": "확정",
                },
            }},
        ]
        stdin_str = "\n".join(json.dumps(r, ensure_ascii=False) for r in reqs) + "\n"
        proc = subprocess.Popen(
            [sys.executable, str(server_script)],
            cwd=str(get_code_dir()),
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            env=env,
        )
        stdout, stderr = proc.communicate(input=stdin_str, timeout=8)
        msgs = {json.loads(line)["id"]: json.loads(line) for line in stdout.splitlines() if line.strip()}

        # search_features 결과 확인
        feat_data = json.loads(msgs[2]["result"]["content"][0]["text"])
        self.assertEqual(feat_data["count"], 1)
        self.assertEqual(feat_data["items"][0]["code"], "SG-FILE-001")

        # stage_competitor_points 결과 확인: 마스터 competitor_point는 아직 0건, mcp_staging에 1건 격리!
        stage_data = json.loads(msgs[3]["result"]["content"][0]["text"])
        self.assertEqual(stage_data["status"], "staged")
        self.assertEqual(len(competitor_service.list_points(self.conn)), 0)
        pending = mcp_service.list_staging_items(self.conn, status="pending")
        self.assertEqual(len(pending), 1)

        # 실무자 승인 후 비로소 마스터 DB에 반영
        app_res = mcp_service.approve_staging_item(self.conn, pending[0]["id"])
        self.assertEqual(app_res["status"], "approved")
        self.assertEqual(len(competitor_service.list_points(self.conn)), 1)
        self.assertEqual(len(mcp_service.list_staging_items(self.conn, status="pending")), 0)

    def test_staging_reject(self):
        st = mcp_service.create_staging_item(self.conn, "feature_draft", "테스트 초안", {"Feature_ID": "SG-TMP-001"})
        rej = mcp_service.reject_staging_item(self.conn, st["id"], reviewer_note="불필요")
        self.assertEqual(rej["status"], "rejected")
        self.assertEqual(len(mcp_service.list_staging_items(self.conn, status="pending")), 0)


if __name__ == "__main__":
    unittest.main()
