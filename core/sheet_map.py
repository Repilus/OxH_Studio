# -*- coding: utf-8 -*-
"""
core/sheet_map.py — 마스터 엑셀 시트 ↔ DB 테이블 매핑 (이관·스냅샷 공용 단일 정의)

엑셀 규약: 3행 = 영문 키, 4행 = 한글 라벨, 5행부터 데이터
- 매핑에 없는 열(실무자가 추가한 열)은 extra_json으로 보존 → 스냅샷에서 같은 열에 복원
- 5행에 수식이 있는 열은 '수식 열'로 보고 DB에 저장하지 않음 → 스냅샷에서 행 번호만 바꿔 복원
"""
from __future__ import annotations

HEADER_ROW = 3
LABEL_ROW = 4
DATA_START_ROW = 5

MASTER_EXCEL_NAME = "제안서_자동화_마스터_DB_v4.xlsx"

# 공용(마스터) 시트
ASSET = {
    "sheet": "자산_대장",
    "table": "asset",
    "cols": {
        "Asset_Code": "code",
        "Asset_Type": "asset_type",
        "Valid_Until": "valid_until",
        "Used_By": "used_by_raw",
        "Source_Location": "source_location",
        "Candidates": "candidates",
        "Selected_File": "selected_file",
        "Review": "review_status",
        "Note": "note",
    },
}

FEATURE = {
    "sheet": "기능_DB",
    "table": "feature",
    "cols": {
        "Func_ID": "code",
        "Product": "product_name",
        "Category_L": "category_l",
        "Category_M": "category_m",
        "RFP_Keywords": "rfp_keywords",
        "Key_Message": "key_message",
        "Detail_Body": "detail_body",
        "Asset_Type": "asset_type",
        "Asset_Code": "asset_code",
        # Valid_Until(J열)은 자산_대장 값이 기준 → DB에는 asset.valid_until만 저장, 스냅샷에서 복원
        "Diagram_Guide": "diagram_guide",
        "Cert_Ref": "cert_ref",
        "Title_Short": "title_short",
        "Body_Short": "body_short",
        "Short_Status": "short_status",
        "Reco_Layouts": "reco_layouts",
    },
    "derived": {"Valid_Until"},
}

PERSONNEL = {
    "sheet": "인력_DB",
    "table": "personnel",
    "cols": {
        "HR_ID": "code",
        "Role_Type": "role_type",
        "Grade": "grade",
        "Exp_Years": "exp_years",
        "Core_Career": "core_career",
        "Cert_List": "cert_list",
        "Assigned_Task": "assigned_task",
    },
    "private_table": "personnel_private",
    "private_cols": {
        "Person_Name": "person_name",
        "Affiliation": "affiliation",
        "Department": "department",
        "Position": "position",
        "Age": "age",
        "Education": "education",
        "Mission": "mission",
        "Part_Period": "part_period",
        "Part_Rate": "part_rate",
        "Input_MM": "input_mm",
        "Career_Table_Rows": "career_table_rows",
    },
}

REFERENCE = {
    "sheet": "실적_DB",
    "table": "reference_record",
    "cols": {
        "Ref_ID": "code",
        "Sector": "sector",
        "Client_Name": "client_name",
        "Project_Name": "project_name",
        "Period": "period",
        "Supplied_Product": "supplied_product_raw",
        "Key_Message": "key_message",
        "Scope_Detail": "scope_detail",
        "Cert_Status": "cert_status",
    },
}

MASTER_ENTITIES = (ASSET, FEATURE, PERSONNEL, REFERENCE)

# 프로젝트 범위 시트
REQUIREMENT = {
    "sheet": "RFP_요구사항",
    "table": "requirement",
    "cols": {
        "Req_ID": "req_code",
        "Category": "category",
        "Req_Name": "req_name",
        "Req_Detail": "req_detail",
        "Compliance": "compliance",
        "Note": "note",
    },
}

STORYBOARD = {
    "sheet": "스토리보드_생성",
    "table": "storyboard_slide",
    "cols": {
        "Slide_No": "slide_no",
        "Section_Path": "section_path",
        "RFP_Req_ID": "rfp_req_ref",
        "RFP_Req_Summary": "rfp_req_summary",
        "Slide_Title": "slide_title",
        "Layout_Code": "layout_code",
        "Customized_Content": "customized_content",
        "Designer_Layout_Spec": "designer_layout_spec",
        "Gov_Override": "gov_override",
    },
    "derived": {"Mapped_IDs"},  # storyboard_item으로 정규화
}

PROJECT_ENTITIES = (REQUIREMENT, STORYBOARD)

# 사업_기본설정: (키, 엑셀 행) — 값은 C열
CONFIG_SHEET = "사업_기본설정"
CONFIG_VALUE_COL = 3
CONFIG_CELLS = [
    ("Project_Name", 5),
    ("Client_Name", 6),
    ("Page_Format", 7),
    ("Target_Product", 8),
    ("Strict_Precheck", 9),
    ("Submission_Date", 10),
    ("Total_Pages", 11),
    ("Binding_Guide", 12),
    ("Build_Only", 13),
    ("Font_Check", 14),
    ("Theme_Preset", 15),
]

# 읽는 코드는 없지만 손실 없이 보관하는 보조 시트
LEGACY_SHEETS = ("표준도식_목록", "자산_추출_목록", "자산_후보_점검")

# 매핑 코드 분류
PERSONNEL_PREFIX = "HR-"
REFERENCE_PREFIX = "REF-"
TABLE_COMPLIANCE = "TABLE-COMPLIANCE"
MAPPED_ID_JOINER = ","  # 원본 엑셀 표기('A,B')와 동일

SG_NEW_PREFIX = "SG-NEW-"
