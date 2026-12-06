-- OxH Studio schema v5 (Phase 2b)
-- 경쟁사 마스터 및 역량 축 기반 경량 비교 포인트 매트릭스

CREATE TABLE competitor (
  id            INTEGER PRIMARY KEY,
  code          TEXT NOT NULL UNIQUE,
  name          TEXT NOT NULL,
  product_name  TEXT DEFAULT '',
  segment       TEXT DEFAULT '',
  summary       TEXT DEFAULT '',
  status        TEXT NOT NULL DEFAULT 'active',
  updated_at    TEXT NOT NULL,
  updated_by    TEXT NOT NULL DEFAULT 'web'
);

CREATE TABLE competitor_point (
  id                    INTEGER PRIMARY KEY,
  competitor_id         INTEGER NOT NULL REFERENCES competitor(id) ON DELETE CASCADE,
  capability_axis       TEXT NOT NULL,
  topic                 TEXT NOT NULL,
  our_position          TEXT NOT NULL DEFAULT '',
  comp_position         TEXT NOT NULL DEFAULT '',
  advantage             TEXT NOT NULL DEFAULT '우위',
  diff_logic            TEXT NOT NULL DEFAULT '',
  counter_script        TEXT NOT NULL DEFAULT '',
  linked_feature_codes  TEXT DEFAULT '',
  verified_at           TEXT NOT NULL,
  source_type           TEXT NOT NULL,
  source_detail         TEXT DEFAULT '',
  confidence            TEXT NOT NULL DEFAULT '추정',
  status                TEXT NOT NULL DEFAULT 'active',
  updated_at            TEXT NOT NULL,
  updated_by            TEXT NOT NULL DEFAULT 'web'
);

CREATE INDEX ix_competitor_point_comp ON competitor_point(competitor_id);
CREATE INDEX ix_competitor_point_axis ON competitor_point(capability_axis);
