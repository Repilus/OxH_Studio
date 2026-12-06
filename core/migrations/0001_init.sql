-- OxH Studio schema v1 (Phase 1a)
-- 원칙: PPT에 찍히는 원문은 원문 그대로 보존, 표준화 값(제품 코드 등)은 별도 컬럼으로 연결
-- 주의: core/db.py가 세미콜론 기준으로 문장을 나누므로 문자열 안에 세미콜론과 대시 두 개를 쓰지 않습니다

CREATE TABLE meta (
  key   TEXT PRIMARY KEY,
  value TEXT
);

CREATE TABLE taxonomy (
  kind           TEXT NOT NULL,
  code           TEXT NOT NULL,
  label          TEXT NOT NULL,
  sort           INTEGER NOT NULL DEFAULT 0,
  match_keywords TEXT,
  extra_json     TEXT,
  PRIMARY KEY (kind, code)
);

CREATE TABLE product (
  code         TEXT PRIMARY KEY,
  name         TEXT NOT NULL UNIQUE,
  product_line TEXT,
  status       TEXT NOT NULL DEFAULT 'verified' CHECK (status IN ('draft','verified','deprecated')),
  created_at   TEXT NOT NULL,
  updated_at   TEXT NOT NULL
);

CREATE TABLE project (
  id          INTEGER PRIMARY KEY,
  code        TEXT NOT NULL UNIQUE,
  name        TEXT NOT NULL,
  client_name TEXT,
  status      TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active','submitted','archived')),
  created_at  TEXT NOT NULL,
  updated_at  TEXT NOT NULL
);

CREATE TABLE asset (
  code              TEXT PRIMARY KEY,
  asset_type        TEXT NOT NULL,
  valid_until       TEXT,
  used_by_raw       TEXT,
  source_location   TEXT,
  candidates        TEXT,
  selected_file     TEXT,
  review_status     TEXT,
  note              TEXT,
  sheet_row         INTEGER,
  status            TEXT NOT NULL DEFAULT 'verified' CHECK (status IN ('project_only','draft','verified','deprecated')),
  owner             TEXT,
  source_ref        TEXT,
  verified_at       TEXT,
  review_cycle_days INTEGER,
  revision          INTEGER NOT NULL DEFAULT 1,
  extra_json        TEXT,
  created_at        TEXT NOT NULL,
  updated_at        TEXT NOT NULL,
  updated_by        TEXT
);

CREATE TABLE feature (
  code              TEXT PRIMARY KEY,
  product_name      TEXT NOT NULL,
  product_code      TEXT REFERENCES product(code),
  category_l        TEXT,
  category_m        TEXT,
  rfp_keywords      TEXT,
  key_message       TEXT,
  detail_body       TEXT,
  asset_type        TEXT,
  asset_code        TEXT REFERENCES asset(code),
  diagram_guide     TEXT,
  cert_ref          TEXT,
  title_short       TEXT,
  body_short        TEXT,
  short_status      TEXT,
  reco_layouts      TEXT,
  origin_project_id INTEGER REFERENCES project(id),
  replaced_by       TEXT REFERENCES feature(code),
  sheet_row         INTEGER,
  status            TEXT NOT NULL DEFAULT 'verified' CHECK (status IN ('project_only','draft','verified','deprecated')),
  owner             TEXT,
  source_ref        TEXT,
  verified_at       TEXT,
  review_cycle_days INTEGER,
  revision          INTEGER NOT NULL DEFAULT 1,
  extra_json        TEXT,
  created_at        TEXT NOT NULL,
  updated_at        TEXT NOT NULL,
  updated_by        TEXT
);
CREATE INDEX ix_feature_category ON feature(category_l);
CREATE INDEX ix_feature_status ON feature(status);

CREATE TABLE personnel (
  code              TEXT PRIMARY KEY,
  role_type         TEXT,
  grade             TEXT,
  exp_years         TEXT,
  core_career       TEXT,
  cert_list         TEXT,
  assigned_task     TEXT,
  sheet_row         INTEGER,
  status            TEXT NOT NULL DEFAULT 'verified' CHECK (status IN ('project_only','draft','verified','deprecated')),
  owner             TEXT,
  source_ref        TEXT,
  verified_at       TEXT,
  review_cycle_days INTEGER,
  revision          INTEGER NOT NULL DEFAULT 1,
  extra_json        TEXT,
  created_at        TEXT NOT NULL,
  updated_at        TEXT NOT NULL,
  updated_by        TEXT
);

CREATE TABLE personnel_private (
  code              TEXT PRIMARY KEY REFERENCES personnel(code) ON DELETE CASCADE,
  person_name       TEXT,
  affiliation       TEXT,
  department        TEXT,
  position          TEXT,
  age               TEXT,
  education         TEXT,
  mission           TEXT,
  part_period       TEXT,
  part_rate         TEXT,
  input_mm          TEXT,
  career_table_rows TEXT
);

CREATE TABLE reference_record (
  code                 TEXT PRIMARY KEY,
  sector               TEXT,
  client_name          TEXT,
  project_name         TEXT,
  period               TEXT,
  supplied_product_raw TEXT,
  product_code         TEXT REFERENCES product(code),
  key_message          TEXT,
  scope_detail         TEXT,
  cert_status          TEXT,
  sheet_row            INTEGER,
  status               TEXT NOT NULL DEFAULT 'verified' CHECK (status IN ('project_only','draft','verified','deprecated')),
  owner                TEXT,
  source_ref           TEXT,
  verified_at          TEXT,
  review_cycle_days    INTEGER,
  revision             INTEGER NOT NULL DEFAULT 1,
  extra_json           TEXT,
  created_at           TEXT NOT NULL,
  updated_at           TEXT NOT NULL,
  updated_by           TEXT
);
CREATE INDEX ix_reference_product ON reference_record(product_code);

CREATE TABLE project_config (
  project_id INTEGER NOT NULL REFERENCES project(id) ON DELETE CASCADE,
  key        TEXT NOT NULL,
  value      TEXT,
  PRIMARY KEY (project_id, key)
);

CREATE TABLE requirement (
  id         INTEGER PRIMARY KEY,
  project_id INTEGER NOT NULL REFERENCES project(id) ON DELETE CASCADE,
  req_code   TEXT NOT NULL,
  category   TEXT,
  req_name   TEXT,
  req_detail TEXT,
  compliance TEXT,
  note       TEXT,
  sort       INTEGER,
  extra_json TEXT,
  UNIQUE (project_id, req_code)
);

CREATE TABLE storyboard_slide (
  id                   INTEGER PRIMARY KEY,
  project_id           INTEGER NOT NULL REFERENCES project(id) ON DELETE CASCADE,
  slide_no             TEXT NOT NULL,
  section_path         TEXT,
  rfp_req_ref          TEXT,
  rfp_req_summary      TEXT,
  slide_title          TEXT,
  layout_code          TEXT,
  customized_content   TEXT,
  designer_layout_spec TEXT,
  gov_override         TEXT,
  unresolved_json      TEXT,
  sort                 INTEGER,
  extra_json           TEXT,
  UNIQUE (project_id, slide_no)
);

CREATE TABLE storyboard_item (
  slide_id       INTEGER NOT NULL REFERENCES storyboard_slide(id) ON DELETE CASCADE,
  seq            INTEGER NOT NULL,
  feature_code   TEXT REFERENCES feature(code),
  personnel_code TEXT REFERENCES personnel(code),
  reference_code TEXT REFERENCES reference_record(code),
  req_code       TEXT,
  PRIMARY KEY (slide_id, seq),
  CHECK ((feature_code IS NOT NULL) + (personnel_code IS NOT NULL) + (reference_code IS NOT NULL) + (req_code IS NOT NULL) = 1)
);
CREATE INDEX ix_sbitem_feature ON storyboard_item(feature_code);

CREATE TABLE legacy_sheet_row (
  sheet_name TEXT NOT NULL,
  row_no     INTEGER NOT NULL,
  cells_json TEXT NOT NULL,
  PRIMARY KEY (sheet_name, row_no)
);

CREATE TABLE audit_log (
  id          INTEGER PRIMARY KEY,
  at          TEXT NOT NULL,
  actor       TEXT,
  channel     TEXT NOT NULL,
  entity      TEXT NOT NULL,
  entity_code TEXT,
  action      TEXT NOT NULL,
  field       TEXT,
  old_value   TEXT,
  new_value   TEXT,
  reason      TEXT
);
CREATE INDEX ix_audit_entity ON audit_log(entity, entity_code);
