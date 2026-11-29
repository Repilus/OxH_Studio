# -*- coding: utf-8 -*-
"""
자산 편입 (v4 · OxH Studio / Engineered by odt.)
[자산_대장]에서 Review='승인'이고 Selected_File이 적힌 행만 골라,
'01_디자인원본_보관소/추출후보_검수대기' 안의 파일을 PNG로 변환하여
'02_자동삽입용_이미지/{유형}/{Asset_Code}.png'로 넣습니다. 기존 파일은 99_구버전_백업으로 옮깁니다.
"""
import os
import sys
import shutil
import datetime
import openpyxl
from PIL import Image

CODE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if CODE_DIR not in sys.path:
    sys.path.insert(0, CODE_DIR)
from workspace_resolver import get_target_dirs, find_master_db_file
DIRS = get_target_dirs()
WORKSPACE_DIR = str(DIRS["workspace_root"])
BASE_DIR = WORKSPACE_DIR
DB_PATH = str(find_master_db_file(DIRS["master_db"], "제안서_자동화_마스터_DB_v4.xlsx"))
STAGING = str(DIRS["design_src"] / "추출후보_검수대기")
ASSET_ROOT = str(DIRS["auto_images"])
BACKUP = str(DIRS["backup"])
MIN_W, MIN_H = 600, 300


def find_file(name):
    for root, _, files in os.walk(STAGING):
        for f in files:
            if f.lower() == name.lower():
                return os.path.join(root, f)
    return None


def main():
    if not os.path.isdir(STAGING):
        os.makedirs(STAGING)
        print(f"[안내] 폴더를 만들었습니다. 추출한 이미지를 이 폴더에 넣은 뒤 다시 실행하십시오:\n  {STAGING}")
        return 1
    wb = openpyxl.load_workbook(DB_PATH, data_only=True)
    ws = wb["자산_대장"]
    h = {str(ws.cell(3, c).value).strip(): c for c in range(1, ws.max_column + 1) if ws.cell(3, c).value}
    done, fail, skipped = [], [], 0
    stamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    for r in range(5, ws.max_row + 1):
        code = str(ws.cell(r, h["Asset_Code"]).value or "").strip().upper()
        if not code:
            continue
        review = str(ws.cell(r, h["Review"]).value or "").strip()
        sel = str(ws.cell(r, h["Selected_File"]).value or "").strip()
        a_type = str(ws.cell(r, h["Asset_Type"]).value or "").strip().upper()
        if review != "승인" or not sel:
            skipped += 1
            continue
        if a_type not in ("DIAG", "UI", "CERT"):
            fail.append(f"{code}: Asset_Type '{a_type}'은(는) 이미지 유형이 아닙니다.")
            continue
        src = find_file(sel)
        if not src:
            fail.append(f"{code}: '{sel}' 파일을 추출후보_검수대기 폴더에서 찾지 못했습니다.")
            continue
        try:
            with Image.open(src) as im:
                fmt = im.format
                im.load()
                img = im.convert("RGBA") if im.mode in ("P", "LA", "RGBA") else im.convert("RGB")
        except Exception as e:
            fail.append(f"{code}: '{sel}'을(를) 열 수 없습니다({e.__class__.__name__}). 실제 형식이 WMF/EMF인 경우 PowerPoint에서 '그림으로 저장(PNG)'으로 다시 내보내십시오.")
            continue
        note = []
        if fmt not in ("PNG", "JPEG"):
            note.append(f"원본 형식 {fmt} → PNG 변환")
        if img.size[0] < MIN_W or img.size[1] < MIN_H:
            note.append(f"저해상도 {img.size[0]}x{img.size[1]} — 인쇄 시 흐릴 수 있음")
        dst_dir = os.path.join(ASSET_ROOT, a_type)
        os.makedirs(dst_dir, exist_ok=True)
        dst = os.path.join(dst_dir, code + ".png")
        if os.path.exists(dst):
            os.makedirs(BACKUP, exist_ok=True)
            shutil.move(dst, os.path.join(BACKUP, f"{code}_교체전_{stamp}.png"))
            note.append("기존 파일은 99_구버전_백업으로 이동")
        img.save(dst, "PNG")
        done.append(f"{code} ← {sel}" + (f"  ({' / '.join(note)})" if note else ""))
    print("=" * 72)
    print(f" 자산 편입 결과: 편입 {len(done)}건 / 실패 {len(fail)}건 / 미승인·미선택 {skipped}건")
    print("=" * 72)
    for d in done:
        print("  [편입] " + d)
    for f in fail:
        print("  [실패] " + f)
    if not done and not fail:
        print("  편입할 행이 없습니다. [자산_대장]의 Selected_File과 Review('승인')를 입력한 뒤 저장하고 다시 실행하십시오.")
    return 1 if fail else 0


if __name__ == "__main__":
    sys.exit(main())
