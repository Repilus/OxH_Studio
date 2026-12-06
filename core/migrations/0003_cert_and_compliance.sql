-- OxH Studio schema v3 (Phase 1d)
-- 인증 독립 엔티티(certification) + 보안 컴플라이언스(compliance_clause) + 기능-컴플라이언스 연결(feature_compliance)

CREATE TABLE certification (
  code          TEXT PRIMARY KEY,
  name          TEXT NOT NULL,
  issuer        TEXT,
  cert_number   TEXT,
  issued_at     TEXT,
  valid_until   TEXT,
  asset_code    TEXT REFERENCES asset(code),
  product_code  TEXT REFERENCES product(code),
  status        TEXT NOT NULL DEFAULT 'verified' CHECK (status IN ('draft','verified','deprecated')),
  note          TEXT,
  created_at    TEXT NOT NULL,
  updated_at    TEXT NOT NULL
);

CREATE TABLE compliance_clause (
  comp_id           TEXT PRIMARY KEY,
  control_code      TEXT NOT NULL,
  title             TEXT NOT NULL,
  domain            TEXT NOT NULL,
  product_tags_json TEXT NOT NULL,
  match_type        TEXT NOT NULL DEFAULT '직접근거',
  verbatim_text     TEXT NOT NULL,
  analysis_point    TEXT,
  location          TEXT,
  doc_name          TEXT,
  pub_ym            TEXT,
  page              TEXT,
  section           TEXT,
  source_line       TEXT,
  search_blob       TEXT NOT NULL,
  created_at        TEXT NOT NULL,
  updated_at        TEXT NOT NULL
);
CREATE INDEX ix_comp_domain ON compliance_clause(domain);
CREATE INDEX ix_comp_match ON compliance_clause(match_type);

CREATE TABLE feature_compliance (
  feature_code TEXT NOT NULL REFERENCES feature(code) ON DELETE CASCADE,
  comp_id      TEXT NOT NULL REFERENCES compliance_clause(comp_id) ON DELETE CASCADE,
  note         TEXT,
  created_at   TEXT NOT NULL,
  PRIMARY KEY (feature_code, comp_id)
);
