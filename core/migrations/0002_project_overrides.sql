-- OxH Studio schema v2 (Phase 1c)
-- 사업별 마스터 기능 문구 덮어쓰기(feature_override) 테이블 신설

CREATE TABLE feature_override (
  project_id    INTEGER NOT NULL REFERENCES project(id) ON DELETE CASCADE,
  feature_code  TEXT NOT NULL REFERENCES feature(code) ON DELETE CASCADE,
  category_m    TEXT,
  key_message   TEXT,
  detail_body   TEXT,
  title_short   TEXT,
  body_short    TEXT,
  diagram_guide TEXT,
  updated_at    TEXT NOT NULL,
  updated_by    TEXT,
  PRIMARY KEY (project_id, feature_code)
);
CREATE INDEX ix_feature_override_project ON feature_override(project_id);
