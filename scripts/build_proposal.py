# -*- coding: utf-8 -*-
"""
HANSSAK Bento Grid Proposal Automation Pipeline (v4)

v3 대비 변경 요약
  - 검증을 이 스크립트 한 곳으로 통일하고, 결과를 '검증보고서.txt'로 항상 저장
  - 엑셀 열을 위치가 아닌 3행의 영문 키(Func_ID 등)로 읽음 → 열 추가·이동에 안전
  - 템플릿 문단 서식(글꼴 latin/ea, 색, 줄 간격)을 그대로 복제하여 3단계 텍스트 위계 유지
  - 슬라이드 배경·그림 관계까지 복제, 세로 판형은 실제 쪽 번호로 홀짝 여백 판정
  - 글자 수가 아닌 상자 크기 기준 글꼴 맞춤, 넘치면 Body_Short 사용 후 보고서에 기록
  - TABLE-COMPLIANCE / TABLE-HR / TABLE-REF 표 레이아웃, RFP 요구사항 누락 검증
  - 자산 대장 기준 만료일 판정(제출일 기준), 이미지 실제 형식·해상도 점검
"""
import os
import re
import sys
import copy
import hashlib
import json
import datetime
import traceback

import openpyxl
from lxml import etree
from pptx import Presentation
from pptx.util import Mm, Pt, Emu
from pptx.dml.color import RGBColor
from pptx.enum.text import PP_ALIGN, MSO_ANCHOR, MSO_AUTO_SIZE
from pptx.enum.dml import MSO_LINE_DASH_STYLE
from pptx.oxml.ns import qn

VERSION = "v4.0"
CODE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if CODE_DIR not in sys.path:
    sys.path.insert(0, CODE_DIR)
from workspace_resolver import get_target_dirs, find_master_db_file
DIRS = get_target_dirs()
WORKSPACE_DIR = str(DIRS["workspace_root"])
BASE_DIR = WORKSPACE_DIR
DB_DIR = str(DIRS["master_db"])
DB_PATH = str(find_master_db_file(DIRS["master_db"], "제안서_자동화_마스터_DB_v4.xlsx"))
DB_NAME = os.path.basename(DB_PATH)
TPL_LANDSCAPE = str(DIRS["master_db"] / "Template_가로A4_Landscape.pptx")
TPL_PORTRAIT = str(DIRS["master_db"] / "Template_세로A4_Portrait.pptx")
ASSET_ROOT = str(DIRS["auto_images"])
OUTPUT_DIR = str(DIRS["output"])

BENTO_COUNTS = {"BENTO-1-ARCH": 1, "BENTO-1-DETAIL": 1, "BENTO-2-SPLIT": 2, "BENTO-3-SPLIT": 3, "BENTO-6-GRID": 6}
TABLE_LAYOUTS = ("TABLE-COMPLIANCE", "TABLE-HR", "TABLE-REF", "TABLE-COMPETITOR")
TABLE_BASE_LAYOUT = "BENTO-1-DETAIL"          # 표 장표의 머리글·바닥글을 빌려 오는 템플릿
FALLBACK_INDEX = {"BENTO-1-ARCH": 1, "BENTO-1-DETAIL": 2, "BENTO-2-SPLIT": 3, "BENTO-3-SPLIT": 4, "BENTO-6-GRID": 5}
HEADER_SHAPES = ("TXT_SECTION_PATH", "TXT_PAGE_TAG", "TXT_SLIDE_TITLE", "BOX_GOV_BG", "BAR_GOV_ACCENT",
                 "TXT_GOV_MSG", "TXT_FOOTER_BRAND", "TXT_PAGE_NUM")
ASSET_TYPES = ("DIAG", "UI", "CERT", "MANUAL", "NONE")
IMAGE_TYPES = ("DIAG", "UI", "CERT")
IMAGE_EXTS = (".png", ".jpg", ".jpeg")
SHORT_FIRST_LAYOUTS = ("BENTO-3-SPLIT", "BENTO-6-GRID")
MIRROR_SHIFT_MM = 7.0
CERT_WARN_DAYS = 30
MIN_DPI = 110

ERR, WARN, INFO = "오류", "경고", "안내"


# =============================================================================
# 검증 결과 수집
# =============================================================================
class Report:
    def __init__(self):
        self.items = []
        self.manifest = []

    def add(self, level, where, msg):
        self.items.append((level, where, msg))

    def count(self, level):
        return sum(1 for i in self.items if i[0] == level)

    def lines(self):
        out = []
        for level in (ERR, WARN, INFO):
            sel = [i for i in self.items if i[0] == level]
            out.append(f"[{level}] {len(sel)}건")
            for _, where, msg in sel:
                out.append(f"  - ({where}) {msg}")
            out.append("")
        return out


# =============================================================================
# 엑셀 로드 (3행의 영문 키 기준)
# =============================================================================
def cell_text(v):
    if v is None:
        return ""
    if isinstance(v, float) and v.is_integer():
        v = int(v)
    return str(v).strip()


class Sheet:
    """3행 = 영문 키, 4행 = 한글 라벨, 5행부터 데이터"""

    def __init__(self, ws, name):
        self.ws, self.name = ws, name
        self.cols = {}
        for c in range(1, ws.max_column + 1):
            key = cell_text(ws.cell(3, c).value)
            if key and key not in self.cols:
                self.cols[key] = c

    def require(self, keys, rep):
        missing = [k for k in keys if k not in self.cols]
        if missing:
            rep.add(ERR, self.name, f"필수 열이 없습니다(3행 영문 키): {', '.join(missing)}")
        return not missing

    def raw(self, r, key):
        c = self.cols.get(key)
        return self.ws.cell(r, c).value if c else None

    def get(self, r, key):
        return cell_text(self.raw(r, key))

    def rows(self):
        return range(5, self.ws.max_row + 1)


def parse_date(v):
    """날짜 해석. 반환: (date 또는 None, 해석 성공 여부)"""
    if v is None or cell_text(v) == "":
        return None, True
    if isinstance(v, datetime.datetime):
        return v.date(), True
    if isinstance(v, datetime.date):
        return v, True
    s = cell_text(v)
    m = re.match(r"^(\d{4})\s*[-./년]\s*(\d{1,2})\s*[-./월]\s*(\d{1,2})\s*일?$", s)
    if not m:
        m2 = re.match(r"^(\d{4})(\d{2})(\d{2})$", s)
        if not m2:
            return None, False
        m = m2
    try:
        return datetime.date(int(m.group(1)), int(m.group(2)), int(m.group(3))), True
    except ValueError:
        return None, False


def normalize_ids(raw):
    """전각 쉼표·세미콜론·줄바꿈을 쉼표로 통일하고 대문자로 변환"""
    s = cell_text(raw)
    canon = re.sub(r"[，、;；\r\n\t|]+", ",", s)
    ids = [x.strip().upper() for x in canon.split(",") if x.strip()]
    changed = [x.strip() for x in s.split(",") if x.strip()] != ids
    return ids, changed


def load_ppt_theme(preset_name: str):
    """Phase 3b: rules/ppt_themes.json에서 선택된 컬러 테마 팔레트를 로드합니다."""
    default_pal = {
        "table_head_bg": "3F3F3F", "table_head_fg": "FFFFFF", "table_alt_bg": "F7F8FA",
        "win_bg": "EBFBEE", "win_fg": "2B8A3E", "warn_bg": "FFF9DB", "warn_fg": "D9480F",
        "lose_bg": "FFF5F5", "lose_fg": "C92A2A",
    }
    p = os.path.join(CODE_DIR, "rules", "ppt_themes.json")
    if not os.path.isfile(p):
        return default_pal
    try:
        with open(p, "r", encoding="utf-8") as f:
            data = json.load(f)
        themes = data.get("themes") or {}
        key = (preset_name or "").strip() or data.get("default") or "oxh_blue"
        return {**default_pal, **(themes.get(key) or themes.get("oxh_blue") or {})}
    except Exception:
        return default_pal


def _rgb(hex_str: str) -> RGBColor:
    h = (hex_str or "3F3F3F").lstrip("#").strip()
    return RGBColor(int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16))


def load_config(wb, rep):
    ws = wb["사업_기본설정"]
    kv = {}
    for r in range(1, ws.max_row + 1):
        k = cell_text(ws.cell(r, 2).value)
        m = re.match(r"^([A-Za-z_]+)\s*\(", k)
        if m:
            kv[m.group(1)] = ws.cell(r, 3).value
    theme_preset = cell_text(kv.get("Theme_Preset")) or "oxh_blue"
    cfg = {
        "project_name": cell_text(kv.get("Project_Name")),
        "client_name": cell_text(kv.get("Client_Name")),
        "page_format": cell_text(kv.get("Page_Format")) or "가로 A4",
        "target_product": cell_text(kv.get("Target_Product")),
        "strict": (cell_text(kv.get("Strict_Precheck")) or "ON").upper() != "OFF",
        "binding_guide": cell_text(kv.get("Binding_Guide")).upper() == "ON",
        "font_check": (cell_text(kv.get("Font_Check")) or "ON").upper() != "OFF",
        "theme_preset": theme_preset,
        "theme": load_ppt_theme(theme_preset),
        "total_pages": None,
        "build_only": normalize_ids(kv.get("Build_Only"))[0],
    }
    if not cfg["project_name"]:
        rep.add(ERR, "사업_기본설정", "Project_Name(사업명)이 비어 있습니다.")
        cfg["project_name"] = "제안서"
    if not cfg["target_product"]:
        rep.add(WARN, "사업_기본설정", "Target_Product(주력 제품)가 비어 있어 제품 정합성 검사를 건너뜁니다.")
    if cfg["page_format"] not in ("가로 A4", "세로 A4"):
        rep.add(ERR, "사업_기본설정", f"Page_Format은 '가로 A4' 또는 '세로 A4'여야 합니다: '{cfg['page_format']}'")
    d, ok = parse_date(kv.get("Submission_Date"))
    if not ok:
        rep.add(ERR, "사업_기본설정", f"Submission_Date(제출일)를 날짜로 해석할 수 없습니다: '{cell_text(kv.get('Submission_Date'))}'")
    cfg["basis_date"] = d or datetime.date.today()
    cfg["basis_label"] = "제출일" if d else "생성일(제출일 미입력)"
    tp = cell_text(kv.get("Total_Pages"))
    if tp:
        if tp.isdigit():
            cfg["total_pages"] = int(tp)
        else:
            rep.add(WARN, "사업_기본설정", f"Total_Pages는 숫자여야 합니다: '{tp}' (쪽 번호만 표시합니다)")
    return cfg


def split_body(text):
    lines = [ln.strip() for ln in str(text or "").splitlines() if ln.strip()]
    main = [ln for ln in lines if not ln.startswith("- ")]
    sub = [ln for ln in lines if ln.startswith("- ")]
    return main, sub


def load_db(wb, rep):
    records = {}

    def register(rec, sheet, row):
        rid = rec["id"]
        if rid in records:
            prev = records[rid]
            rep.add(ERR, f"{sheet} {row}행", f"코드 '{rid}'가 중복 등록되어 있습니다(먼저 등록: {prev['sheet']} {prev['row']}행). 한쪽을 삭제하거나 코드를 바꿔 주십시오.")
            return
        rec["sheet"], rec["row"] = sheet, row
        records[rid] = rec

    # ---- 자산 대장 (있으면 만료일의 기준)
    registry = {}
    if "자산_대장" in wb.sheetnames:
        sh = Sheet(wb["자산_대장"], "자산_대장")
        if sh.require(["Asset_Code"], rep):
            for r in sh.rows():
                code = sh.get(r, "Asset_Code").upper()
                if not code:
                    continue
                if code in registry:
                    rep.add(ERR, f"자산_대장 {r}행", f"Asset_Code '{code}'가 중복되어 있습니다.")
                    continue
                registry[code] = {"type": sh.get(r, "Asset_Type").upper(), "valid_raw": sh.raw(r, "Valid_Until"), "row": r}
    else:
        rep.add(INFO, "자산_대장", "자산_대장 시트가 없어 기능_DB의 Valid_Until을 사용합니다.")

    # ---- 기능_DB
    sh = Sheet(wb["기능_DB"], "기능_DB")
    if sh.require(["Func_ID", "Product", "Category_L", "Category_M", "Key_Message", "Detail_Body", "Asset_Type", "Asset_Code"], rep):
        for r in sh.rows():
            fid = sh.get(r, "Func_ID").upper()
            if not fid:
                continue
            a_type = (sh.get(r, "Asset_Type") or "NONE").upper()
            a_code = sh.get(r, "Asset_Code").upper()
            where = f"기능_DB {r}행"
            if a_type not in ASSET_TYPES:
                rep.add(ERR, where, f"{fid}: Asset_Type '{a_type}'은(는) 허용 값({', '.join(ASSET_TYPES)})이 아닙니다.")
                a_type = "NONE"
            if a_type in IMAGE_TYPES and not a_code:
                rep.add(ERR, where, f"{fid}: Asset_Type이 {a_type}인데 Asset_Code가 비어 있습니다.")
            if a_code and not re.match(r"^[A-Z0-9_]+$", a_code):
                rep.add(ERR, where, f"{fid}: Asset_Code는 영문 대문자·숫자·밑줄만 사용합니다: '{a_code}'")
            valid_raw = sh.raw(r, "Valid_Until")
            if a_code in registry:
                reg = registry[a_code]
                d1, _ = parse_date(valid_raw)
                d2, _ = parse_date(reg["valid_raw"])
                if d1 and d2 and d1 != d2:
                    rep.add(WARN, where, f"{fid}: 만료일이 기능_DB({d1})와 자산_대장({d2})에서 다릅니다. 자산_대장 값을 사용합니다.")
                if cell_text(reg["valid_raw"]):
                    valid_raw = reg["valid_raw"]
                if reg["type"] and reg["type"] != a_type:
                    rep.add(WARN, where, f"{fid}: Asset_Type이 기능_DB({a_type})와 자산_대장({reg['type']})에서 다릅니다.")
            elif registry and a_code and a_type in IMAGE_TYPES:
                rep.add(WARN, where, f"{fid}: Asset_Code '{a_code}'가 자산_대장에 없습니다.")
            main, sub = split_body(sh.get(r, "Detail_Body"))
            s_main, s_sub = split_body(sh.get(r, "Body_Short"))
            cat = sh.get(r, "Category_L")
            register({
                "kind": "FUNC", "id": fid, "product": sh.get(r, "Product"),
                "tag": cat.split(".")[-1] if cat else "FUNC",
                "title": sh.get(r, "Category_M"), "title_short": sh.get(r, "Title_Short"),
                "gov_msg": sh.get(r, "Key_Message"),
                "body": main, "sub": sub, "body_short": s_main, "sub_short": s_sub,
                "short_status": sh.get(r, "Short_Status"),
                "asset_type": a_type, "asset_code": a_code, "valid_raw": valid_raw,
                "guide": sh.get(r, "Diagram_Guide"),
                "reco": [x for x in normalize_ids(sh.get(r, "Reco_Layouts"))[0]],
            }, "기능_DB", r)

    # ---- 인력_DB
    sh = Sheet(wb["인력_DB"], "인력_DB")
    if sh.require(["HR_ID", "Role_Type", "Grade", "Exp_Years", "Core_Career", "Cert_List", "Assigned_Task"], rep):
        for r in sh.rows():
            hid = sh.get(r, "HR_ID").upper()
            if not hid:
                continue
            role, grade, exp = sh.get(r, "Role_Type"), sh.get(r, "Grade"), sh.get(r, "Exp_Years")
            career = [ln.strip() for ln in sh.get(r, "Core_Career").splitlines() if ln.strip()]
            tasks = [ln.strip() for ln in sh.get(r, "Assigned_Task").splitlines() if ln.strip()]
            certs = sh.get(r, "Cert_List")
            first_task = tasks[0].lstrip("• ").strip() if tasks else ""
            register({
                "kind": "HR", "id": hid, "product": "", "tag": "HR",
                "title": role, "title_short": "", "gov_msg": f"{role} ({grade} / 경력 {exp}) 전담 투입",
                "body": [f"[핵심정의] {grade} ({exp}) | 보유자격: {certs}"] + career,
                "sub": [f"- 담당업무: {first_task}"] if first_task else [],
                "body_short": [], "sub_short": [], "short_status": "",
                "asset_type": "MANUAL", "asset_code": "", "valid_raw": None,
                "guide": "수행조직도 및 역할별 담당업무(R&R) 배치", "reco": [],
                "table": [role, grade, exp, certs, "\n".join(career), "\n".join(tasks)],
            }, "인력_DB", r)

    # ---- 실적_DB
    sh = Sheet(wb["실적_DB"], "실적_DB")
    if sh.require(["Ref_ID", "Sector", "Client_Name", "Project_Name", "Period", "Supplied_Product", "Key_Message", "Scope_Detail", "Cert_Status"], rep):
        for r in sh.rows():
            rid = sh.get(r, "Ref_ID").upper()
            if not rid:
                continue
            client, pname, period = sh.get(r, "Client_Name"), sh.get(r, "Project_Name"), sh.get(r, "Period")
            prod, sector, cstat = sh.get(r, "Supplied_Product"), sh.get(r, "Sector"), sh.get(r, "Cert_Status")
            scope = [ln.strip() for ln in sh.get(r, "Scope_Detail").splitlines() if ln.strip()]
            register({
                "kind": "REF", "id": rid, "product": "", "tag": "REF",
                "title": f"{client} ({period})", "title_short": "", "gov_msg": sh.get(r, "Key_Message"),
                "body": [f"[핵심정의] {pname} ({prod})"] + scope,
                "sub": [f"- 분야/증빙: {sector} | {cstat}"],
                "body_short": [], "sub_short": [], "short_status": "",
                "asset_type": "MANUAL", "asset_code": "", "valid_raw": None,
                "guide": "유사 사업 레퍼런스 요약 카드 및 실적 집계표 배치", "reco": [],
                "table": [client, pname, period, prod, sh.get(r, "Key_Message"), cstat],
            }, "실적_DB", r)

    # ---- 경쟁사_비교 (Phase 3b: TABLE-COMPETITOR용 동적 시트)
    if "경쟁사_비교" in wb.sheetnames:
        csh = Sheet(wb["경쟁사_비교"], "경쟁사_비교")
        comp_groups = {}
        for r in csh.rows():
            cc = csh.get(r, "Comp_Code").upper()
            if not cc:
                continue
            cname = csh.get(r, "Comp_Name") or cc
            stale_tag = " [재확인필요]" if csh.get(r, "Is_Stale").upper() == "Y" else ""
            comp_groups.setdefault(cc, {"name": cname, "rows": []})["rows"].append([
                csh.get(r, "Axis"),
                csh.get(r, "Topic"),
                csh.get(r, "Our_Pos"),
                f"{cname}: {csh.get(r, 'Comp_Pos')}{stale_tag}",
                csh.get(r, "Advantage") or "우위",
                csh.get(r, "Diff_Logic"),
            ])
        for cc, info in comp_groups.items():
            records[cc] = {
                "kind": "COMP", "id": cc, "product": "", "tag": "COMP",
                "title": f"{info['name']} 비교", "title_short": "", "gov_msg": f"{info['name']} 대비 당사 핵심 차별화 전략",
                "body": [], "sub": [], "body_short": [], "sub_short": [], "short_status": "",
                "asset_type": "NONE", "asset_code": "", "valid_raw": None, "guide": "", "reco": [],
                "comp_rows": info["rows"],
            }
    return records, registry


def load_requirements(wb, rep):
    reqs = []
    if "RFP_요구사항" not in wb.sheetnames:
        rep.add(INFO, "RFP_요구사항", "RFP_요구사항 시트가 없어 요구사항 누락 검증을 건너뜁니다.")
        return reqs
    sh = Sheet(wb["RFP_요구사항"], "RFP_요구사항")
    if not sh.require(["Req_ID"], rep):
        return reqs
    seen = set()
    for r in sh.rows():
        rid = sh.get(r, "Req_ID").upper()
        if not rid:
            continue
        if rid in seen:
            rep.add(ERR, f"RFP_요구사항 {r}행", f"Req_ID '{rid}'가 중복되어 있습니다.")
            continue
        seen.add(rid)
        reqs.append({"id": rid, "category": sh.get(r, "Category"), "name": sh.get(r, "Req_Name"),
                     "detail": sh.get(r, "Req_Detail"), "compliance": sh.get(r, "Compliance"), "row": r})
    return reqs


def req_tokens(raw):
    """스토리보드 RFP_Req_ID 칸에서 요구번호 추출: 'SFR-002 (보안기능), SIR-001' → ['SFR-002','SIR-001']"""
    out = []
    for part in re.split(r"[,，;；\n]+", cell_text(raw)):
        m = re.match(r"^\s*([^\s(（]+)", part)
        if m:
            out.append(m.group(1).upper())
    return out


def load_storyboard(wb, rep):
    sh = Sheet(wb["스토리보드_생성"], "스토리보드_생성")
    rows = []
    if not sh.require(["Slide_No", "Section_Path", "Slide_Title", "Layout_Code", "Mapped_IDs"], rep):
        return rows
    for r in sh.rows():
        s_no, layout, raw_ids = sh.get(r, "Slide_No"), sh.get(r, "Layout_Code").upper(), sh.get(r, "Mapped_IDs")
        if not s_no and not layout and not raw_ids:
            continue
        ids, changed = normalize_ids(raw_ids)
        if changed:
            rep.add(INFO, f"스토리보드 {r}행 | {s_no}", f"Mapped_IDs의 구분자·대소문자를 자동 정리했습니다: '{raw_ids}' → '{', '.join(ids)}'")
        m = re.search(r"(\d+)", s_no)
        rows.append({
            "row": r, "slide_no": s_no, "page_no": int(m.group(1)) if m else None,
            "section_path": sh.get(r, "Section_Path"), "req_raw": sh.get(r, "RFP_Req_ID"),
            "req_ids": req_tokens(sh.get(r, "RFP_Req_ID")),
            "title": sh.get(r, "Slide_Title"), "layout": layout, "ids": ids,
            "gov_override": sh.get(r, "Gov_Override"), "layout_spec": sh.get(r, "Designer_Layout_Spec"),
            "where": f"스토리보드 {r}행 | {s_no or '번호 없음'}", "skip": False,
        })
    return rows


# =============================================================================
# 사전검증
# =============================================================================
def validate(cfg, records, registry, reqs, storyboard, rep, is_portrait):
    if not storyboard:
        rep.add(ERR, "스토리보드_생성", "생성할 장표가 없습니다.")
    seen_pages, seen_nos = {}, {}
    used_ids, no_gov = [], []
    for sb in storyboard:
        w, layout, ids = sb["where"], sb["layout"], sb["ids"]
        if not sb["slide_no"]:
            rep.add(ERR, w, "Slide_No(장표 번호)가 비어 있습니다.")
        elif sb["slide_no"] in seen_nos:
            rep.add(ERR, w, f"Slide_No '{sb['slide_no']}'가 {seen_nos[sb['slide_no']]}행과 중복됩니다.")
        else:
            seen_nos[sb["slide_no"]] = sb["row"]
        if sb["page_no"] is None:
            rep.add(ERR if is_portrait else WARN, w, "Slide_No에 숫자가 없어 실제 쪽 번호를 알 수 없습니다(예: P-015)."
                    + (" 세로 판형은 홀짝 여백 판정에 쪽 번호가 필요합니다." if is_portrait else ""))
        elif sb["page_no"] in seen_pages:
            rep.add(WARN, w, f"쪽 번호 {sb['page_no']}이(가) {seen_pages[sb['page_no']]}행과 겹칩니다.")
        else:
            seen_pages[sb["page_no"]] = sb["row"]
        if not sb["title"]:
            rep.add(WARN, w, "Slide_Title(슬라이드 제목)이 비어 있습니다.")

        if layout in BENTO_COUNTS:
            need = BENTO_COUNTS[layout]
            if len(ids) != need:
                rep.add(ERR, w, f"'{layout}'은(는) 코드 {need}개가 필요한데 {len(ids)}개가 입력되었습니다: {', '.join(ids) or '(없음)'}")
            if len(ids) > 1 and not sb["gov_override"]:
                no_gov.append(sb["slide_no"])
        elif layout == "TABLE-COMPLIANCE":
            if not reqs:
                rep.add(ERR, w, "TABLE-COMPLIANCE는 RFP_요구사항 시트에 요구사항이 1건 이상 있어야 합니다.")
            known = {q["id"] for q in reqs}
            for i in ids:
                if i not in known:
                    rep.add(ERR, w, f"조견표에 지정한 요구번호 '{i}'가 RFP_요구사항 시트에 없습니다.")
            if not sb["gov_override"]:
                rep.add(WARN, w, "표 장표는 Gov_Override가 비어 있으면 거버닝 메시지 없이 생성됩니다.")
        elif layout in ("TABLE-HR", "TABLE-REF", "TABLE-COMPETITOR"):
            if not ids:
                rep.add(ERR, w, f"'{layout}'은(는) 코드가 1개 이상 필요합니다.")
            if not sb["gov_override"]:
                rep.add(WARN, w, "표 장표는 Gov_Override가 비어 있으면 거버닝 메시지 없이 생성됩니다.")
        else:
            rep.add(ERR, w, f"지원하지 않거나 비어 있는 Layout_Code입니다: '{layout}'")
            sb["skip"] = True
            continue

        if layout != "TABLE-COMPLIANCE":
            want = {"TABLE-HR": "HR", "TABLE-REF": "REF", "TABLE-COMPETITOR": "COMP"}.get(layout)
            for i in ids:
                rec = records.get(i)
                if rec is None:
                    rep.add(ERR, w, f"마스터 DB(기능/인력/실적)에 없는 코드입니다: '{i}'")
                    continue
                used_ids.append((sb, rec))
                if want and rec["kind"] != want:
                    rep.add(ERR, w, f"'{layout}'에는 {want} 코드만 넣을 수 있습니다: '{i}'")
                if rec["kind"] == "FUNC":
                    if cfg["target_product"] and rec["product"] and rec["product"] != cfg["target_product"]:
                        rep.add(WARN, w, f"{i}의 제품({rec['product']})이 주력 제품({cfg['target_product']})과 다릅니다.")
                    if rec["reco"] and layout in BENTO_COUNTS and layout not in rec["reco"]:
                        rep.add(INFO, w, f"{i}의 권장 레이아웃({', '.join(rec['reco'])})에 '{layout}'이(가) 없습니다. 도식 비율이 맞지 않을 수 있습니다.")

    if no_gov:
        rep.add(WARN, "스토리보드_생성", f"Gov_Override가 비어 있는 다분할 장표 {len(no_gov)}장은 1번 카드의 핵심 메시지를 거버닝으로 사용합니다. "
                                    f"장표 전체를 대표하는 문구인지 확인하십시오: {', '.join(no_gov)}")

    # ---- 인증서 유효기간 (제출일 기준)
    done = set()
    for sb, rec in used_ids:
        if rec["asset_type"] != "CERT" or rec["id"] in done:
            continue
        done.add(rec["id"])
        w = f"{rec['sheet']} {rec['row']}행 | {rec['id']} / {rec['asset_code']}"
        d, ok = parse_date(rec["valid_raw"])
        pages = ", ".join(s["slide_no"] for s, r2 in used_ids if r2 is rec)
        if not ok:
            rep.add(ERR, w, f"만료일을 날짜로 해석할 수 없습니다: '{cell_text(rec['valid_raw'])}' (YYYY-MM-DD로 입력, 사용 장표: {pages})")
        elif d is None:
            rep.add(WARN, w, f"인증서 만료일이 비어 있어 유효기간을 확인하지 못했습니다(사용 장표: {pages}).")
        else:
            left = (d - cfg["basis_date"]).days
            if left < 0:
                rep.add(ERR, w, f"{cfg['basis_label']} {cfg['basis_date']} 기준 만료된 인증서입니다: 만료일 {d} ({-left}일 경과, 사용 장표: {pages})")
            elif left <= CERT_WARN_DAYS:
                rep.add(WARN, w, f"{cfg['basis_label']} {cfg['basis_date']} 기준 만료가 임박했습니다: 만료일 {d} ({left}일 남음, 사용 장표: {pages})")

    # ---- RFP 요구사항 누락 검증
    if reqs:
        mapped = {}
        for sb in storyboard:
            for t in sb["req_ids"]:
                mapped.setdefault(t, []).append(sb)
        missing = [q for q in reqs if q["id"] not in mapped]
        for q in missing:
            rep.add(WARN, f"RFP_요구사항 {q['row']}행", f"요구사항 '{q['id']}' ({q['name'] or q['detail'][:30]})이(가) 어느 장표에도 매핑되지 않았습니다.")
        known = {q["id"] for q in reqs}
        for sb in storyboard:
            if sb["layout"] in TABLE_LAYOUTS:
                continue
            unknown = [t for t in sb["req_ids"] if t not in known]
            if unknown or not sb["req_ids"]:
                rep.add(INFO, sb["where"], f"RFP_Req_ID '{sb['req_raw']}'에 RFP_요구사항 시트의 번호가 없습니다(조견표의 참조 쪽에 반영되지 않음).")
        rep.add(INFO, "RFP_요구사항", f"요구사항 {len(reqs)}건 중 {len(reqs) - len(missing)}건 매핑, {len(missing)}건 미매핑")
        for q in reqs:
            if not q["compliance"]:
                rep.add(WARN, f"RFP_요구사항 {q['row']}행", f"'{q['id']}'의 수용 여부(Compliance)가 비어 있습니다.")


# =============================================================================
# 글자 폭 추정 (Pretendard 실측 평균값, em 단위) 및 글꼴 크기 맞춤
# =============================================================================
LINE_H = 1.193          # Pretendard 기본 줄 높이 (em)
SAFETY = 1.04           # 추정 오차 여유


def char_em(ch, bold):
    o = ord(ch)
    if ch == " ":
        return 0.24
    if 0xAC00 <= o <= 0xD7A3 or 0x1100 <= o <= 0x11FF or 0x3130 <= o <= 0x318F:
        return 0.864
    if 0x2E80 <= o <= 0x9FFF or 0xFF00 <= o <= 0xFFEF or 0x2460 <= o <= 0x24FF or 0x2160 <= o <= 0x217F:
        return 1.0
    if "A" <= ch <= "Z":
        return 0.672 if bold else 0.641
    if "a" <= ch <= "z":
        return 0.540 if bold else 0.506
    if "0" <= ch <= "9":
        return 0.617 if bold else 0.584
    if ch in ".,:;!|/()[]-·'`":
        return 0.332 if bold else 0.298
    if ch in "%&@#+=~><→↔≤≥×":
        return 0.78
    return 0.5


def text_em(s, bold):
    return sum(char_em(c, bold) for c in s)


def count_lines(text, width_pt, size_pt, bold):
    """낱말 단위 줄바꿈 기준(보수적)으로 줄 수 추정"""
    limit = width_pt / (size_pt * SAFETY)
    lines, cur = 1, 0.0
    for word in text.split(" "):
        w = text_em(word, bold)
        sp = 0.24 if cur > 0 else 0.0
        if cur + sp + w <= limit:
            cur += sp + w
            continue
        if w <= limit:
            lines += 1
            cur = w
            continue
        for ch in word:                      # 한 줄보다 긴 낱말은 글자 단위로 끊음
            cw = char_em(ch, bold)
            if cur + cw > limit:
                lines += 1
                cur = 0.0
            cur += cw
    return lines


class Proto:
    """템플릿 문단 1개의 서식 원형"""

    def __init__(self, p_el):
        self.el = p_el
        r = p_el.find(qn("a:r"))
        rpr = r.find(qn("a:rPr")) if r is not None else p_el.find(qn("a:endParaRPr"))
        self.size = int(rpr.get("sz")) / 100.0 if rpr is not None and rpr.get("sz") else 10.0
        self.bold = rpr is not None and rpr.get("b") == "1"
        ppr = p_el.find(qn("a:pPr"))
        self.ln_pct, self.aft_pt, self.bef_pt = 1.0, 0.0, 0.0
        if ppr is not None:
            n = ppr.find(qn("a:lnSpc") + "/" + qn("a:spcPct"))
            if n is not None:
                self.ln_pct = int(n.get("val")) / 100000.0
            n = ppr.find(qn("a:spcAft") + "/" + qn("a:spcPts"))
            if n is not None:
                self.aft_pt = int(n.get("val")) / 100.0
            n = ppr.find(qn("a:spcBef") + "/" + qn("a:spcPts"))
            if n is not None:
                self.bef_pt = int(n.get("val")) / 100.0


def get_protos(shape):
    return [Proto(copy.deepcopy(p)) for p in shape.text_frame._txBody.findall(qn("a:p"))]


def insets_pt(shape):
    bp = shape.text_frame._txBody.find(qn("a:bodyPr"))

    def g(name, default):
        v = bp.get(name) if bp is not None else None
        return (int(v) if v is not None else default) / 12700.0

    return g("lIns", 91440), g("tIns", 45720), g("rIns", 91440), g("bIns", 45720)


def measure(lines, protos, pick, width_pt, delta):
    total = 0.0
    for i, line in enumerate(lines):
        p = protos[min(pick(i, line), len(protos) - 1)]
        size = max(p.size - delta, 5.0)
        n = count_lines(line, width_pt, size, p.bold)
        total += n * size * LINE_H * p.ln_pct + p.aft_pt + p.bef_pt
    return total


def fit_delta(lines, protos, pick, width_pt, height_pt, max_delta, step=0.25):
    """상자 높이에 들어가는 최소 축소량 반환. (delta, 들어감 여부)"""
    d = 0.0
    while d <= max_delta + 1e-9:
        if measure(lines, protos, pick, width_pt, d) <= height_pt:
            return d, True
        d += step
    return max_delta, False


def write_lines(shape, lines, protos, pick, delta=0.0, fixed=True):
    """템플릿 문단을 복제해 텍스트만 교체 (글꼴 latin/ea·색·굵기·줄 간격 보존)"""
    tx = shape.text_frame._txBody
    for p in tx.findall(qn("a:p")):
        tx.remove(p)
    for i, line in enumerate(lines or [""]):
        proto = protos[min(pick(i, line), len(protos) - 1)]
        p = copy.deepcopy(proto.el)
        runs = p.findall(qn("a:r"))
        for child in list(p):
            if child.tag in (qn("a:br"), qn("a:fld")) or (child.tag == qn("a:r") and runs and child is not runs[0]):
                p.remove(child)
        if runs:
            r = runs[0]
        else:
            r = etree.Element(qn("a:r"))
            end = p.find(qn("a:endParaRPr"))
            if end is not None:
                rpr = copy.deepcopy(end)
                rpr.tag = qn("a:rPr")
                r.append(rpr)
                end.addprevious(r)
            else:
                p.append(r)
        t = r.find(qn("a:t"))
        if t is None:
            t = etree.SubElement(r, qn("a:t"))
        t.text = line
        if delta:
            rpr = r.find(qn("a:rPr"))
            if rpr is None:
                rpr = etree.Element(qn("a:rPr"))
                r.insert(0, rpr)
            rpr.set("sz", str(int(round(max(proto.size - delta, 5.0) * 100))))
        tx.append(p)
    if fixed:
        bp = tx.find(qn("a:bodyPr"))
        if bp is not None:
            for tag in ("a:spAutoFit", "a:normAutofit", "a:noAutofit"):
                n = bp.find(qn(tag))
                if n is not None:
                    bp.remove(n)


def zero_v_insets(shape):
    bp = shape.text_frame._txBody.find(qn("a:bodyPr"))
    if bp is not None:
        bp.set("tIns", "0")
        bp.set("bIns", "0")


FIRST = lambda i, line: 0
LEAD_THEN_BULLET = lambda i, line: 0 if line.startswith("[핵심정의]") else 1


def fit_single_line(shape, text, rep, where, label, min_size, allow_lines=1, zone_h_pt=None, pad_pt=0.0):
    """제목·거버닝·뱃지처럼 한두 줄짜리 상자: 폭에 맞춰 글꼴 축소"""
    protos = get_protos(shape)
    if not protos:
        return
    l, t, r, b = insets_pt(shape)
    wrap_none = shape.text_frame._txBody.find(qn("a:bodyPr")).get("wrap") == "none"
    width = Emu(shape.width).pt - l - r - pad_pt
    base = protos[0].size
    d = 0.0
    fitted = False
    while base - d >= min_size - 1e-9:
        n = count_lines(text, width, base - d, protos[0].bold) if not wrap_none else (
            1 if text_em(text, protos[0].bold) * (base - d) * SAFETY <= width else 2)
        if n <= allow_lines and (zone_h_pt is None or n * (base - d) * LINE_H * protos[0].ln_pct <= zone_h_pt):
            fitted = True
            break
        d += 0.25
    if not fitted:
        d = base - min_size
        rep.add(WARN, where, f"{label}이(가) 최소 글꼴({min_size}pt)에서도 상자를 넘습니다({len(text)}자): '{text[:28]}…' — 문구를 줄여 주십시오.")
    write_lines(shape, [text], protos, FIRST, delta=d, fixed=not wrap_none)


# =============================================================================
# 슬라이드 복제
# =============================================================================
def _copy_rels(el, src_part, dst_part):
    for node in el.iter():
        for attr in (qn("r:embed"), qn("r:link"), qn("r:id"), qn("r:pict")):
            rid = node.get(attr)
            if rid and rid in src_part.rels:
                rel = src_part.rels[rid]
                if rel.is_external:
                    node.set(attr, dst_part.relate_to(rel.target_ref, rel.reltype, is_external=True))
                else:
                    node.set(attr, dst_part.relate_to(rel.target_part, rel.reltype))


def duplicate_slide(prs, src):
    dst = prs.slides.add_slide(src.slide_layout)
    for shp in list(dst.shapes):
        shp._element.getparent().remove(shp._element)
    src_bg = src._element.cSld.find(qn("p:bg"))
    if src_bg is not None:                                  # 배경 복제
        old = dst._element.cSld.find(qn("p:bg"))
        if old is not None:
            dst._element.cSld.remove(old)
        bg = copy.deepcopy(src_bg)
        dst._element.cSld.insert(0, bg)
        _copy_rels(bg, src.part, dst.part)
    for shp in src.shapes:                                   # 도형 복제 + 그림 관계 복제
        el = copy.deepcopy(shp._element)
        dst.shapes._spTree.append(el)
        _copy_rels(el, src.part, dst.part)
    return dst


def remove_shape(shape):
    shape._element.getparent().remove(shape._element)


def find_templates(prs, rep, tpl_name):
    found = {}
    for idx, s in enumerate(prs.slides):
        for shp in s.shapes:
            if shp.name == "TXT_SECTION_PATH" and shp.has_text_frame:
                m = re.search(r"\[(BENTO-[0-9A-Z-]+)\]", shp.text_frame.text)
                if m and m.group(1) in BENTO_COUNTS and m.group(1) not in found:
                    found[m.group(1)] = s
    for code, idx in FALLBACK_INDEX.items():
        if code not in found and idx < len(prs.slides):
            found[code] = prs.slides[idx]
            rep.add(WARN, tpl_name, f"'{code}' 표식([{code}])을 찾지 못해 {idx + 1}번째 슬라이드를 사용합니다. 템플릿 슬라이드 순서를 확인하십시오.")
    for code, need in BENTO_COUNTS.items():
        if code not in found:
            rep.add(ERR, tpl_name, f"템플릿에서 '{code}' 레이아웃 슬라이드를 찾을 수 없습니다.")
            continue
        names = {shp.name for shp in found[code].shapes}
        req = ["TXT_SLIDE_TITLE", "TXT_GOV_MSG"] + [f"TXT_CARD_TITLE_{i:02d}" for i in range(1, need + 1)] \
            + [f"TXT_CARD_BODY_{i:02d}" for i in range(1, need + 1)]
        miss = [n for n in req if n not in names]
        if miss:
            rep.add(ERR, tpl_name, f"'{code}' 슬라이드에 필수 도형 이름이 없습니다(선택 창에서 이름 확인): {', '.join(miss)}")
    return found


# =============================================================================
# 세로 판형: 실제 쪽 번호 기준 홀짝 대칭 여백
# =============================================================================
def apply_portrait(slide, page_no, show_guide, slide_w):
    guides = [s for s in slide.shapes if s.name.startswith(("GUIDE_BINDING", "TXT_BINDING"))]
    zone = next((s for s in guides if s.name.startswith("GUIDE_BINDING")), None)
    if zone is not None and page_no is not None:
        tpl_is_odd = (zone.left + zone.width / 2) < slide_w / 2      # 제본 여백이 왼쪽이면 홀수형
        target_is_odd = page_no % 2 == 1
        if tpl_is_odd != target_is_odd:
            dx = Mm(MIRROR_SHIFT_MM) if target_is_odd else Mm(-MIRROR_SHIFT_MM)
            content = [s for s in slide.shapes if s not in guides]
            for s in content:
                s.left = s.left + dx
            for s in guides:
                s.left = slide_w - s.left - s.width
            body = [s for s in content if s.name not in ("TXT_PAGE_NUM", "TXT_FOOTER_BRAND")]
            if body:
                band_l = min(s.left for s in body)
                band_r = max(s.left + s.width for s in body)
                for s in content:                            # 바닥글은 바깥쪽 여백 기준으로 좌우 반전
                    if s.name in ("TXT_PAGE_NUM", "TXT_FOOTER_BRAND"):
                        s.left = band_l + band_r - (s.left + s.width)
                        for p in s.text_frame.paragraphs:
                            if p.alignment == PP_ALIGN.LEFT:
                                p.alignment = PP_ALIGN.RIGHT
                            elif p.alignment == PP_ALIGN.RIGHT:
                                p.alignment = PP_ALIGN.LEFT
    if not show_guide:
        for s in guides:
            remove_shape(s)


# =============================================================================
# 시각 자산
# =============================================================================
def resolve_asset(a_type, a_code):
    if a_type not in IMAGE_TYPES or not a_code:
        return None
    for ext in IMAGE_EXTS:
        p = os.path.join(ASSET_ROOT, a_type, a_code + ext)
        if os.path.exists(p):
            return p
    return None


def style_placeholder(box, kind, idx):
    box.fill.solid()
    box.fill.fore_color.rgb = RGBColor(0xF8, 0xFA, 0xFC)
    box.line.color.rgb = RGBColor(0x94, 0xA3, 0xB8)
    box.line.width = Pt(1.0)
    box.line.dash_style = MSO_LINE_DASH_STYLE.DASH
    box.name = f"PH_{kind}_{idx:02d}"          # 제출 전 최종검사가 이 이름으로 미완성 영역을 찾음


def inject_visual(slide, box, rec, idx, rep, where, used_assets):
    a_type, a_code = rec["asset_type"], rec["asset_code"]
    protos = get_protos(box)
    if a_type == "NONE":
        remove_shape(box)
        return
    if a_type == "MANUAL":
        style_placeholder(box, "MANUAL", idx)
        write_lines(box, ["[수동 작도 영역 (MANUAL)]", rec.get("guide", "")], protos, FIRST, fixed=False)
        return
    path = resolve_asset(a_type, a_code)
    problem = None
    if path is None:
        problem = f"이미지 파일이 없습니다: 02_자동삽입용_이미지/{a_type}/{a_code}.png"
    else:
        try:
            from PIL import Image
            with Image.open(path) as im:
                fmt, (iw, ih) = im.format, im.size
            if fmt not in ("PNG", "JPEG"):
                problem = f"이미지의 실제 형식이 {fmt}입니다(PNG 또는 JPEG만 삽입 가능): {os.path.basename(path)}"
        except Exception as e:                                   # 손상 파일 등
            problem = f"이미지를 열 수 없습니다: {os.path.basename(path)} ({e.__class__.__name__})"
    if problem:
        used_assets.setdefault("__missing__", {}).setdefault((a_type, a_code, problem), []).append(where.split(" | ")[1])
        style_placeholder(box, "MISSING", idx)
        write_lines(box, [f"[이미지 준비중 : {a_code}]", f"경로: 02_자동삽입용_이미지/{a_type}/{a_code}.png", rec.get("guide", "")],
                    protos, FIRST, fixed=False)
        return
    pad = Mm(2.0)
    avail_w, avail_h = max(box.width - pad * 2, Mm(10)), max(box.height - pad * 2, Mm(10))
    scale = min(avail_w / iw, avail_h / ih)
    fw, fh = int(iw * scale), int(ih * scale)
    dpi = iw / (fw / 914400.0)
    if dpi < MIN_DPI:
        rep.add(WARN, where, f"{rec['id']}: {a_code} 해상도가 낮습니다(인쇄 기준 약 {dpi:.0f}dpi, 권장 {MIN_DPI}dpi 이상). 원본을 더 크게 추출하십시오.")
    cover = (fw * fh) / float(avail_w * avail_h)
    if cover < 0.45:
        rep.add(WARN, where, f"{rec['id']}: {a_code}의 가로세로 비율({iw / ih:.2f}:1)이 삽입 상자({box.width / box.height:.2f}:1)와 맞지 않아 "
                             f"상자의 {cover * 100:.0f}%만 사용합니다. 다른 레이아웃 또는 비율에 맞는 이미지를 권장합니다.")
    write_lines(box, [""], protos, FIRST, fixed=False)
    box.fill.solid()
    box.fill.fore_color.rgb = RGBColor(0xFF, 0xFF, 0xFF)
    box.line.color.rgb = RGBColor(0xE2, 0xE8, 0xF0)
    box.line.width = Pt(0.75)
    pic = slide.shapes.add_picture(path, int(box.left + (box.width - fw) / 2), int(box.top + (box.height - fh) / 2), width=fw, height=fh)
    pic.name = f"IMG_{a_code}"
    if a_type == "CERT":
        pic.line.color.rgb = RGBColor(0xCB, 0xD5, 0xE1)
        pic.line.width = Pt(1.0)
    used_assets[path] = None


# =============================================================================
# 카드 주입
# =============================================================================
def card_shapes(shapes_by_name, idx):
    sfx = f"_{idx:02d}"
    names = ("CARD_BG", "BADGE_REQ", "TAG_CLUSTER", "TXT_CARD_TITLE", "LINE_DIV", "TXT_CARD_BODY",
             "BOX_DIAG", "BOX_SUB_BG", "TXT_CARD_SUB")
    return {n: shapes_by_name[n + sfx] for n in names if n + sfx in shapes_by_name}


def inject_card(slide, cs, rec, idx, layout, sb, rep, used_assets):
    where = f"{sb['where']} | 카드 {idx} {rec['id']}"
    if "BADGE_REQ" in cs:
        fit_single_line(cs["BADGE_REQ"], rec["id"], rep, where, "코드 뱃지", 5.5, pad_pt=3.0)
    if "TAG_CLUSTER" in cs:
        fit_single_line(cs["TAG_CLUSTER"], rec["tag"], rep, where, "분류 태그", 6.0, pad_pt=4.0)

    # ---- 제목: 한 줄 우선, 안 되면 뱃지~본문 사이 영역 안에서 두 줄
    if "TXT_CARD_TITLE" in cs:
        tshape = cs["TXT_CARD_TITLE"]
        title = rec["title"]
        protos = get_protos(tshape)
        l, t, r, b = insets_pt(tshape)
        width = Emu(tshape.width).pt - l - r
        base, bold = protos[0].size, protos[0].bold
        floor = max(base - 2.5, 8.0)

        def lines_at(txt, size):
            return count_lines(txt, width, size, bold)

        chosen, d = title, None
        for cand in ([title] + ([rec["title_short"]] if rec.get("title_short") else [])):
            x = 0.0
            while base - x >= floor - 1e-9:
                if lines_at(cand, base - x) == 1:
                    chosen, d = cand, x
                    break
                x += 0.25
            if d is not None:
                break
        if d is None:                                            # 두 줄 허용
            limit_bottom = min([cs[n].top for n in ("LINE_DIV", "TXT_CARD_BODY") if n in cs] or [tshape.top + tshape.height])
            zone_top = cs["BADGE_REQ"].top - Mm(1.0) if "BADGE_REQ" in cs else tshape.top
            if "CARD_BG" in cs:
                zone_top = cs["CARD_BG"].top + Mm(1.0)
            zone_h = Emu(limit_bottom - Mm(0.6) - zone_top).pt
            zero_v_insets(tshape)
            chosen = rec.get("title_short") or title
            floor = 7.0
            x = 0.0
            while base - x >= floor - 1e-9:
                n = lines_at(chosen, base - x)
                if n <= 2 and n * (base - x) * LINE_H * protos[0].ln_pct <= zone_h:
                    d = x
                    break
                x += 0.25
            if d is None:
                d = base - floor
                rep.add(WARN, where, f"카드 제목이 두 줄로도 들어가지 않습니다({len(chosen)}자): '{chosen[:26]}…' — 기능_DB의 Title_Short에 축약 제목을 입력하십시오.")
            else:
                rep.add(INFO, where, f"카드 제목을 두 줄로 배치했습니다({len(chosen)}자). Title_Short를 입력하면 한 줄로 정리됩니다.")
            tshape.top = zone_top
            tshape.height = limit_bottom - Mm(0.6) - zone_top
            tshape.text_frame.vertical_anchor = MSO_ANCHOR.MIDDLE
        write_lines(tshape, [chosen], protos, FIRST, delta=d)

    # ---- 본문: 상자 높이에 맞춰 글꼴 축소 → 넘치면 Body_Short
    body, sub = rec["body"], rec["sub"]
    if "TXT_CARD_BODY" in cs:
        bshape = cs["TXT_CARD_BODY"]
        protos = get_protos(bshape)
        l, t, r, b = insets_pt(bshape)
        width, height = Emu(bshape.width).pt - l - r, Emu(bshape.height).pt - t - b
        floor_delta = max(min(p.size for p in protos) - 7.5, 0.0)
        d, ok = fit_delta(body, protos, LEAD_THEN_BULLET, width, height, min(1.0, floor_delta))
        if not ok and rec["body_short"]:
            d2, ok2 = fit_delta(rec["body_short"], protos, LEAD_THEN_BULLET, width, height, floor_delta)
            body, sub, d, ok = rec["body_short"], (rec["sub_short"] or sub), d2, ok2
            lvl = INFO if rec["short_status"] == "검수완료" else WARN
            rep.add(lvl, where, "본문이 상자를 넘어 Body_Short(축약 본문)를 사용했습니다."
                    + ("" if lvl == INFO else " 축약 본문이 '자동초안' 상태이므로 검수하십시오."))
        elif not ok:
            d, ok = fit_delta(body, protos, LEAD_THEN_BULLET, width, height, floor_delta)
        if not ok:
            rep.add(WARN, where, f"본문이 최소 글꼴(7.5pt)에서도 상자를 넘습니다({sum(len(x) for x in body)}자). 본문을 줄이거나 분할 수가 적은 레이아웃을 쓰십시오.")
        write_lines(bshape, body, protos, LEAD_THEN_BULLET, delta=d)

    # ---- 하단 속성 바: 내용이 없으면 문구를 지어내지 않고 도형 자체를 제거
    if "TXT_CARD_SUB" in cs:
        sshape = cs["TXT_CARD_SUB"]
        if sub:
            protos = get_protos(sshape)
            if "BOX_SUB_BG" in cs:                               # 배경 바 높이 전체를 사용
                sshape.top = cs["BOX_SUB_BG"].top + Mm(0.4)
                sshape.height = cs["BOX_SUB_BG"].height - Mm(0.8)
                sshape.text_frame.vertical_anchor = MSO_ANCHOR.MIDDLE
            zero_v_insets(sshape)
            l, t, r, b = insets_pt(sshape)
            width, height = Emu(sshape.width).pt - l - r, Emu(sshape.height).pt
            d, ok = fit_delta(sub, protos, FIRST, width, height, max(protos[0].size - 6.5, 0.0))
            if not ok:
                rep.add(WARN, where, "하단 속성 줄이 상자를 넘습니다. '- '로 시작하는 줄을 줄여 주십시오.")
            write_lines(sshape, sub, protos, FIRST, delta=d)
        else:
            remove_shape(sshape)
            if "BOX_SUB_BG" in cs:
                remove_shape(cs["BOX_SUB_BG"])

    if "BOX_DIAG" in cs:
        if layout == "BENTO-1-ARCH":
            arch = dict(rec)
            arch["asset_type"] = "MANUAL"
            arch["guide"] = sb["layout_spec"] or rec.get("guide", "")
            inject_visual(slide, cs["BOX_DIAG"], arch, idx, rep, where, used_assets)
        else:
            inject_visual(slide, cs["BOX_DIAG"], rec, idx, rep, where, used_assets)


def inject_error_card(cs, code, idx):
    for key in ("BADGE_REQ", "TAG_CLUSTER", "TXT_CARD_SUB", "BOX_SUB_BG"):
        if key in cs:
            remove_shape(cs[key])
    if "TXT_CARD_TITLE" in cs:
        write_lines(cs["TXT_CARD_TITLE"], [f"[미등록 코드] {code}"], get_protos(cs["TXT_CARD_TITLE"]), FIRST)
    if "TXT_CARD_BODY" in cs:
        write_lines(cs["TXT_CARD_BODY"], ["마스터 DB에 없는 코드입니다. 스토리보드의 Mapped_IDs를 확인하십시오."],
                    get_protos(cs["TXT_CARD_BODY"]), lambda i, l: 1)
    if "BOX_DIAG" in cs:
        style_placeholder(cs["BOX_DIAG"], "ERROR", idx)
        write_lines(cs["BOX_DIAG"], [f"[미등록 코드 : {code}]"], get_protos(cs["BOX_DIAG"]), FIRST, fixed=False)


# =============================================================================
# 머리글·바닥글
# =============================================================================
def page_label(page_no, cfg):
    if page_no is None:
        return ""
    if cfg["total_pages"]:
        return f"{page_no:02d} / {cfg['total_pages']:02d}"
    return f"{page_no:02d}"


def inject_header(shapes, sb, cfg, gov_text, page_no, rep, title_suffix=""):
    w = sb["where"]
    if "TXT_SECTION_PATH" in shapes:
        txt = f"{sb['section_path']}  [{sb['slide_no']}]" if sb["slide_no"] else sb["section_path"]
        fit_single_line(shapes["TXT_SECTION_PATH"], txt, rep, w, "목차 경로", 7.0)
    if "TXT_PAGE_TAG" in shapes:
        fit_single_line(shapes["TXT_PAGE_TAG"], f"sg. {cfg['target_product']}".strip(), rep, w, "쪽 태그", 6.5)
    if "TXT_SLIDE_TITLE" in shapes:
        fit_single_line(shapes["TXT_SLIDE_TITLE"], sb["title"] + title_suffix, rep, w, "슬라이드 제목", 12.0)
    if "TXT_GOV_MSG" in shapes:
        if gov_text:
            fit_single_line(shapes["TXT_GOV_MSG"], gov_text, rep, w, "거버닝 메시지", 8.5)
        else:
            for n in ("TXT_GOV_MSG", "BOX_GOV_BG", "BAR_GOV_ACCENT"):
                if n in shapes:
                    remove_shape(shapes[n])
    if "TXT_PAGE_NUM" in shapes:
        fit_single_line(shapes["TXT_PAGE_NUM"], page_label(page_no, cfg), rep, w, "쪽 번호", 7.0)
    if "TXT_FOOTER_BRAND" in shapes:
        parts = ["HANSSAK CO., LTD.", cfg["target_product"], cfg["client_name"]]
        fit_single_line(shapes["TXT_FOOTER_BRAND"], "  |  ".join(p for p in parts if p), rep, w, "바닥글", 6.5)


# =============================================================================
# 표 레이아웃
# =============================================================================
TABLE_SPECS = {
    "TABLE-COMPLIANCE": (["요구번호", "구분 / 명칭", "요구 내용", "수용 여부", "제안서 쪽"], [0.11, 0.17, 0.46, 0.11, 0.15]),
    "TABLE-HR": (["역할", "등급", "경력", "보유 자격", "핵심 경력", "담당 업무"], [0.15, 0.08, 0.09, 0.13, 0.29, 0.26]),
    "TABLE-REF": (["고객사", "사업명", "수행 기간", "적용 솔루션", "핵심 성과", "증빙"], [0.16, 0.23, 0.11, 0.14, 0.24, 0.12]),
    "TABLE-COMPETITOR": (["역량 축", "비교 항목", "당사 강점", "경쟁사 현황", "우열", "차별화 논리"], [0.13, 0.15, 0.22, 0.22, 0.08, 0.20]),
}
NO_STYLE_GRID = "{5940675A-B579-460E-94D1-54222C63F5DA}"
T_FONT_PT, T_HEAD_PT, T_PAD_PT = 8.0, 8.5, 3.0


def table_rows(sb, records, reqs, storyboard):
    layout = sb["layout"]
    if layout == "TABLE-COMPLIANCE":
        pages = {}
        for other in storyboard:
            if other["layout"] in TABLE_LAYOUTS:
                continue
            for t in other["req_ids"]:
                if other["page_no"] is not None:
                    pages.setdefault(t, []).append(other["page_no"])
        sel = [q for q in reqs if not sb["ids"] or q["id"] in sb["ids"]]
        return [[q["id"], " / ".join(x for x in (q["category"], q["name"]) if x), q["detail"], q["compliance"],
                 ", ".join(f"p.{n}" for n in sorted(set(pages.get(q["id"], []))))] for q in sel]
    if layout == "TABLE-COMPETITOR":
        out = []
        target_ids = sb["ids"] or [k for k, v in records.items() if v.get("kind") == "COMP"]
        for i in target_ids:
            if i in records and "comp_rows" in records[i]:
                out.extend(records[i]["comp_rows"])
        return out
    return [records[i]["table"] for i in sb["ids"] if i in records and "table" in records[i]]


def set_cell(cell, text, font_name, size, bold, rgb, fill_rgb, align=PP_ALIGN.LEFT):
    tf = cell.text_frame
    tf.word_wrap = True
    lines = str(text or "").split("\n")
    for i, line in enumerate(lines):
        p = tf.paragraphs[0] if i == 0 else tf.add_paragraph()
        p.alignment = align
        run = p.add_run()
        run.text = line
        run.font.size = Pt(size)
        run.font.bold = bold
        run.font.color.rgb = rgb
        run.font.name = font_name
        rpr = run._r.get_or_add_rPr()
        ea = rpr.find(qn("a:ea"))
        if ea is None:
            ea = etree.Element(qn("a:ea"))
            latin = rpr.find(qn("a:latin"))
            (latin.addnext(ea) if latin is not None else rpr.append(ea))
        ea.set("typeface", font_name)
    tcpr = cell._tc.get_or_add_tcPr()                       # 얇은 회색 테두리 (채우기보다 먼저 넣어야 순서가 맞음)
    for tag in ("a:lnL", "a:lnR", "a:lnT", "a:lnB"):
        old = tcpr.find(qn(tag))
        if old is not None:
            tcpr.remove(old)
        ln = etree.SubElement(tcpr, qn(tag), w="6350", cap="flat", cmpd="sng", algn="ctr")
        sf = etree.SubElement(ln, qn("a:solidFill"))
        etree.SubElement(sf, qn("a:srgbClr"), val="CBD5E1")
        etree.SubElement(ln, qn("a:prstDash"), val="solid")
    cell.fill.solid()
    cell.fill.fore_color.rgb = fill_rgb
    cell.vertical_anchor = MSO_ANCHOR.MIDDLE
    cell.margin_left = cell.margin_right = Pt(T_PAD_PT + 1)
    cell.margin_top = cell.margin_bottom = Pt(T_PAD_PT)


def build_table_slides(prs, base_tpl, sb, cfg, records, reqs, storyboard, rep, is_portrait, slide_w):
    headers, ratios = TABLE_SPECS[sb["layout"]]
    rows = table_rows(sb, records, reqs, storyboard)
    if not rows:
        rep.add(WARN, sb["where"], "표에 넣을 행이 없습니다.")
    # 글꼴 이름과 본문 영역은 템플릿에서 가져옴
    font_name = "Pretendard"
    for shp in base_tpl.shapes:
        if shp.name == "TXT_CARD_BODY_01":
            r = shp.text_frame._txBody.find(".//" + qn("a:latin"))
            if r is not None and r.get("typeface"):
                font_name = r.get("typeface")
    cards = [s for s in base_tpl.shapes if s.name.startswith("CARD_BG")]
    region_l = min(s.left for s in cards)
    region_t = min(s.top for s in cards)
    region_w = max(s.left + s.width for s in cards) - region_l
    region_h = max(s.top + s.height for s in cards) - region_t
    col_w = [int(region_w * x) for x in ratios]
    col_w[-1] = region_w - sum(col_w[:-1])

    def row_height(cells, size, bold):
        n = 1
        for txt, w in zip(cells, col_w):
            width = Emu(w).pt - 2 * (T_PAD_PT + 1)
            n = max(n, sum(count_lines(ln, width, size, bold) for ln in str(txt or "").split("\n")))
        return n * size * LINE_H * 1.05 + 2 * T_PAD_PT + 2

    head_h = row_height(headers, T_HEAD_PT, True)
    limit = Emu(region_h).pt
    pages, cur, acc = [], [], head_h
    for cells in rows:
        h = row_height(cells, T_FONT_PT, False)
        if cur and acc + h > limit:
            pages.append(cur)
            cur, acc = [], head_h
        cur.append((cells, h))
        acc += h
    pages.append(cur)
    if len(pages) > 1:
        rep.add(WARN, sb["where"], f"표가 한 장에 들어가지 않아 {len(pages)}장으로 나눴습니다. 뒤 장의 쪽 번호가 다른 장표와 겹치지 않는지 확인하십시오.")

    made = 0
    for k, chunk in enumerate(pages):
        slide = duplicate_slide(prs, base_tpl)
        page_no = sb["page_no"] + k if sb["page_no"] is not None else None
        if is_portrait:
            apply_portrait(slide, page_no, cfg["binding_guide"], slide_w)
        keep = set(HEADER_SHAPES)
        card_now = [s for s in slide.shapes if s.name.startswith("CARD_BG")]
        left_now = min(s.left for s in card_now) if card_now else region_l
        for shp in list(slide.shapes):
            if shp.name not in keep and not shp.name.startswith(("GUIDE_BINDING", "TXT_BINDING")):
                remove_shape(shp)
        shapes = {s.name: s for s in slide.shapes}
        inject_header(shapes, sb, cfg, sb["gov_override"], page_no, rep, title_suffix=" (계속)" if k else "")
        total_h = int(Pt(head_h + sum(h for _, h in chunk)))
        gf = slide.shapes.add_table(len(chunk) + 1, len(headers), left_now, region_t, region_w, total_h)
        gf.name = "TBL_AUTO"
        tbl = gf.table
        style = gf._element.graphic.graphicData.tbl.tblPr.find(qn("a:tableStyleId"))
        if style is not None:
            style.text = NO_STYLE_GRID
        for ci, w in enumerate(col_w):
            tbl.columns[ci].width = w
        theme = cfg.get("theme") or load_ppt_theme("")
        head_bg, head_fg = _rgb(theme["table_head_bg"]), _rgb(theme["table_head_fg"])
        alt_bg = _rgb(theme["table_alt_bg"])
        tbl.rows[0].height = int(Pt(head_h))
        for ci, h in enumerate(headers):
            set_cell(tbl.cell(0, ci), h, font_name, T_HEAD_PT, True, head_fg, head_bg, PP_ALIGN.CENTER)
        for ri, (cells, h) in enumerate(chunk, start=1):
            tbl.rows[ri].height = int(Pt(h))
            base_fill = RGBColor(0xFF, 0xFF, 0xFF) if ri % 2 else alt_bg
            for ci, txt in enumerate(cells):
                center = (sb["layout"] == "TABLE-COMPLIANCE" and ci in (0, 3, 4)) or (sb["layout"] == "TABLE-COMPETITOR" and ci == 4)
                fg, fill, is_bold = RGBColor(0x3F, 0x3F, 0x3F), base_fill, (ci == 0)
                t_clean = str(txt or "").strip()
                if (sb["layout"] == "TABLE-COMPETITOR" and ci == 4) or (sb["layout"] == "TABLE-COMPLIANCE" and ci == 3):
                    if t_clean in ("우위", "수용", "완전수용"):
                        fg, fill, is_bold = _rgb(theme["win_fg"]), _rgb(theme["win_bg"]), True
                    elif t_clean in ("부분수용", "협의필요"):
                        fg, fill, is_bold = _rgb(theme["warn_fg"]), _rgb(theme["warn_bg"]), True
                    elif t_clean in ("열위", "미지원"):
                        fg, fill, is_bold = _rgb(theme["lose_fg"]), _rgb(theme["lose_bg"]), True
                set_cell(tbl.cell(ri, ci), txt, font_name, T_FONT_PT, is_bold, fg, fill,
                         PP_ALIGN.CENTER if center else PP_ALIGN.LEFT)
        made += 1
    return made


# =============================================================================
# 환경 점검
# =============================================================================
def check_fonts(rep):
    if os.name != "nt":
        rep.add(INFO, "글꼴 점검", "Windows가 아니어서 글꼴 설치 여부를 확인하지 않았습니다.")
        return
    dirs = [os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts"),
            os.path.join(os.environ.get("LOCALAPPDATA", ""), "Microsoft", "Windows", "Fonts")]
    names = []
    for d in dirs:
        if os.path.isdir(d):
            names += [n.lower() for n in os.listdir(d)]
    for font in ("pretendard", "jost"):
        if not any(font in n for n in names):
            rep.add(WARN, "글꼴 점검", f"이 PC에 '{font.capitalize()}' 글꼴이 설치되어 있지 않습니다. PowerPoint에서 다른 글꼴로 대체되어 줄바꿈이 달라질 수 있습니다.")


def file_sig(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    mt = datetime.datetime.fromtimestamp(os.path.getmtime(path)).strftime("%Y-%m-%d %H:%M:%S")
    return f"{os.path.basename(path)} | 수정 {mt} | SHA256 {h.hexdigest()[:12]}"


def sanitize(name):
    return re.sub(r'[\\/:*?"<>|]+', "_", name).strip() or "제안서"


def write_report(path, cfg, rep, summary):
    lines = ["=" * 78, f" [OxH Studio · Engineered by odt.] 벤토 그리드 제안서 자동화 파이프라인 {VERSION} — 검증보고서", "=" * 78]
    lines += summary + [""]
    lines += rep.lines()
    lines += ["[생성 기록]"] + [f"  - {m}" for m in rep.manifest]
    with open(path, "w", encoding="utf-8-sig") as f:
        f.write("\n".join(lines) + "\n")


# =============================================================================
# 메인
# =============================================================================
def main():
    rep = Report()
    ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    os.makedirs(OUTPUT_DIR, exist_ok=True)
    print("=" * 72)
    print(f" [OxH Studio · Engineered by odt.] 벤토 그리드 제안서 자동화 파이프라인 {VERSION}")
    print("=" * 72)
    if not os.path.exists(DB_PATH):
        print(f"[오류] 마스터 DB 파일을 찾을 수 없습니다: {DB_PATH}")
        return 1
    if os.path.exists(os.path.join(DB_DIR, "~$" + DB_NAME)):
        rep.add(WARN, "마스터 DB", "엑셀에서 마스터 DB가 열려 있습니다. 저장하지 않은 변경은 반영되지 않습니다.")

    wb = openpyxl.load_workbook(DB_PATH, data_only=True)
    for name in ("사업_기본설정", "기능_DB", "인력_DB", "실적_DB", "스토리보드_생성"):
        if name not in wb.sheetnames:
            print(f"[오류] 마스터 DB에 '{name}' 시트가 없습니다.")
            return 1
    cfg = load_config(wb, rep)
    records, registry = load_db(wb, rep)
    reqs = load_requirements(wb, rep)
    storyboard = load_storyboard(wb, rep)
    is_portrait = "세로" in cfg["page_format"]

    partial = bool(cfg["build_only"])
    if partial:
        all_nos = {s["slide_no"].upper() for s in storyboard}
        for want in cfg["build_only"]:
            if want not in all_nos:
                rep.add(ERR, "사업_기본설정", f"Build_Only에 지정한 장표 '{want}'가 스토리보드에 없습니다.")
    full_storyboard = storyboard
    validate(cfg, records, registry, reqs, storyboard, rep, is_portrait)
    if cfg["font_check"]:
        check_fonts(rep)

    tpl_path = TPL_PORTRAIT if is_portrait else TPL_LANDSCAPE
    prs, templates = None, {}
    if not os.path.exists(tpl_path):
        rep.add(ERR, "템플릿", f"템플릿 파일을 찾을 수 없습니다: {tpl_path}")
    else:
        prs = Presentation(tpl_path)
        templates = find_templates(prs, rep, os.path.basename(tpl_path))

    fmt_tag = "세로A4" if is_portrait else "가로A4"
    base = f"{sanitize(cfg['project_name'])}_{fmt_tag}_v{ts}" + ("_부분" if partial else "")
    summary = [f" • 사업명    : {cfg['project_name']}", f" • 발주처명  : {cfg['client_name']}",
               f" • 출력 판형 : {cfg['page_format']}", f" • 대상 장표 : 총 {len(storyboard)}장"
               + (f" (Build_Only: {', '.join(cfg['build_only'])})" if partial else ""),
               f" • 엄격 검증 : {'ON' if cfg['strict'] else 'OFF'}",
               f" • 인증서 기준일 : {cfg['basis_date']} ({cfg['basis_label']})"]
    for s in summary:
        print(s)
    print("-" * 72)
    rep.manifest.append("마스터 DB: " + file_sig(DB_PATH))
    if os.path.exists(tpl_path):
        rep.manifest.append("템플릿: " + file_sig(tpl_path))

    n_err = rep.count(ERR)
    blocked = prs is None or any(code not in templates for code in BENTO_COUNTS)
    if (n_err and cfg["strict"]) or blocked:
        rpt = os.path.join(OUTPUT_DIR, base + "_검증보고서_중단.txt")
        write_report(rpt, cfg, rep, summary + ["", " ※ 오류가 있어 PPTX를 생성하지 않았습니다."])
        print(f"\n[사전검증 실패] 오류 {n_err}건 — PPTX를 생성하지 않았습니다.\n")
        for lvl, where, msg in rep.items:
            if lvl == ERR:
                print(f"  - ({where}) {msg}")
        print(f"\n※ 전체 내용: {rpt}")
        return 1

    # ---------------------------------------------------------------- 생성
    slide_w = prs.slide_width
    orig_count = len(prs.slides)
    used_assets = {}
    made = 0
    targets = [s for s in storyboard if not partial or s["slide_no"].upper() in cfg["build_only"]]
    for sb in targets:
        if sb["skip"]:
            continue
        layout = sb["layout"]
        if layout in TABLE_LAYOUTS:
            made += build_table_slides(prs, templates[TABLE_BASE_LAYOUT], sb, cfg, records, reqs, full_storyboard, rep, is_portrait, slide_w)
            continue
        slide = duplicate_slide(prs, templates[layout])
        if is_portrait:
            apply_portrait(slide, sb["page_no"], cfg["binding_guide"], slide_w)
        shapes = {s.name: s for s in slide.shapes}
        need = BENTO_COUNTS[layout]
        ids = sb["ids"][:need]
        first = records.get(ids[0]) if ids else None
        gov = sb["gov_override"] or (first["gov_msg"] if first else "")
        inject_header(shapes, sb, cfg, gov, sb["page_no"], rep)
        for idx in range(1, need + 1):
            cs = card_shapes(shapes, idx)
            if idx > len(ids):                                   # 코드 부족(검증 OFF): 예시 문구가 남지 않도록 카드 제거
                for s in cs.values():
                    remove_shape(s)
                continue
            rec = records.get(ids[idx - 1])
            if rec is None:
                inject_error_card(cs, ids[idx - 1], idx)
            else:
                inject_card(slide, cs, rec, idx, layout, sb, rep, used_assets)
        made += 1

    sld_ids = prs.slides._sldIdLst                              # 템플릿 원본 슬라이드 제거
    for _ in range(orig_count):
        rid = sld_ids[0].rId
        prs.part.drop_rel(rid)
        del sld_ids[0]

    out_path = os.path.join(OUTPUT_DIR, base + ".pptx")
    prs.save(out_path)
    missing = used_assets.pop("__missing__", {})
    for (a_type, a_code, problem), pages in missing.items():
        rep.add(WARN, f"자산 {a_type}/{a_code}", f"{problem} → '[이미지 준비중]' 상자로 대체 (사용 장표: {', '.join(dict.fromkeys(pages))})")
    for p in used_assets:
        rep.manifest.append("삽입 자산: " + file_sig(p))
    rep.manifest.append(f"결과물: {os.path.basename(out_path)} ({made}장)")
    rpt = os.path.join(OUTPUT_DIR, base + "_검증보고서.txt")
    write_report(rpt, cfg, rep, summary + [f" • 생성 결과 : {made}장"])

    print(f"[생성 완료] {made}장\n  -> {out_path}")
    print(f"[검증 결과] 오류 {rep.count(ERR)}건 / 경고 {rep.count(WARN)}건 / 안내 {rep.count(INFO)}건\n  -> {rpt}")
    shown = [i for i in rep.items if i[0] == ERR] + [i for i in rep.items if i[0] == WARN]
    for lvl, where, msg in shown[:12]:
        print(f"  [{lvl}] ({where}) {msg}")
    if len(shown) > 12:
        print(f"  ... 외 {len(shown) - 12}건은 검증보고서에서 확인하십시오.")
    print("=" * 72)
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except SystemExit:
        raise
    except Exception:
        print("\n[예기치 못한 오류] 아래 내용을 관리자에게 전달해 주십시오.\n")
        traceback.print_exc()
        sys.exit(2)
