-- OxH Studio schema v6 (Phase 2c)
-- 로컬 MCP / AI 쓰기 도구의 초안 격리 검수함(Staging) 테이블

CREATE TABLE mcp_staging (
  id             INTEGER PRIMARY KEY,
  entity_type    TEXT NOT NULL CHECK (entity_type IN ('competitor_point', 'feature_draft')),
  title          TEXT NOT NULL,
  payload_json   TEXT NOT NULL,
  source_client  TEXT NOT NULL DEFAULT 'local-mcp',
  status         TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'approved', 'rejected')),
  reviewer_note  TEXT DEFAULT '',
  created_at     TEXT NOT NULL,
  reviewed_at    TEXT
);

CREATE INDEX ix_mcp_staging_status ON mcp_staging(status, id);
