-- OxH Studio schema v4 (Phase 2a)
-- 프로젝트별 RFP 1차 판단 및 4중 근거(기능·컴플라이언스·인증·실적) 저장 테이블

CREATE TABLE rfp_judgment (
  id                    INTEGER PRIMARY KEY,
  project_id            INTEGER NOT NULL REFERENCES project(id) ON DELETE CASCADE,
  req_code              TEXT NOT NULL,
  local_decision        TEXT NOT NULL,
  final_decision        TEXT,
  confidence            TEXT NOT NULL,
  top_score             REAL NOT NULL DEFAULT 0.0,
  risk_level            TEXT NOT NULL DEFAULT '안전',
  risk_reasons_json     TEXT,
  candidates_json       TEXT,
  selected_feature_code TEXT REFERENCES feature(code),
  compliance_refs_json  TEXT,
  cert_refs_json        TEXT,
  ref_evidence_json     TEXT,
  needs_ai_review       INTEGER NOT NULL DEFAULT 0,
  reviewer_note         TEXT,
  judged_at             TEXT NOT NULL,
  updated_at            TEXT NOT NULL,
  UNIQUE (project_id, req_code)
);
CREATE INDEX ix_rfp_judgment_project ON rfp_judgment(project_id);
