# -*- coding: utf-8 -*-
"""
core/validators/save_validator.py — Gate 1 저장 시점 검증기
- 차단 오류(ValidationError): DB 무결성·빌드 치명 오류는 저장 차단 (HTTP 400)
- 경고(warnings 리스트): 저장은 허용하되 실무자에게 즉시 안내
"""
from __future__ import annotations

import datetime as _dt
import re
from pathlib import Path
from typing import Dict, List, Optional, Tuple

ASSET_TYPES = ("DIAG", "UI", "CERT", "MANUAL", "NONE")
IMAGE_TYPES = ("DIAG", "UI", "CERT")
IMAGE_EXTS = (".png", ".jpg", ".jpeg")
VALID_LAYOUTS = {
    "BENTO-1-ARCH",
    "BENTO-1-DETAIL",
    "BENTO-2-SPLIT",
    "BENTO-3-SPLIT",
    "BENTO-6-GRID",
    "TABLE-COMPLIANCE",
    "TABLE-HR",
    "TABLE-REF",
}
BENTO_EXPECTED = {
    "BENTO-1-ARCH": 1,
    "BENTO-1-DETAIL": 1,
    "BENTO-2-SPLIT": 2,
    "BENTO-3-SPLIT": 3,
    "BENTO-6-GRID": 6,
}
_ASSET_CODE_RE = re.compile(r"^[A-Z0-9_]+$")


class ValidationError(ValueError):
    """저장 차단 수준의 검증 오류."""


def parse_date_strict(raw: Optional[str]) -> Tuple[Optional[_dt.date], bool]:
    s = (str(raw) if raw is not None else "").strip()
    if not s:
        return None, True
    m = re.match(r"^(\d{4})\s*[-./년]\s*(\d{1,2})\s*[-./월]\s*(\d{1,2})\s*일?$", s)
    if not m:
        m = re.match(r"^(\d{4})(\d{2})(\d{2})$", s)
    if not m:
        return None, False
    try:
        return _dt.date(int(m.group(1)), int(m.group(2)), int(m.group(3))), True
    except ValueError:
        return None, False


def _image_exists(auto_images_dir: Optional[Path], asset_type: str, asset_code: str) -> bool:
    if not auto_images_dir or not asset_code or asset_type not in IMAGE_TYPES:
        return True
    return any((auto_images_dir / asset_type / f"{asset_code}{ext}").is_file() for ext in IMAGE_EXTS)


def validate_record(
    table_key: str,
    record: Dict,
    auto_images_dir: Optional[Path] = None,
    known_codes: Optional[set] = None,
) -> List[str]:
    """저장 전 검증. 차단 오류 시 ValidationError 발생, 경고 문자열 목록 반환."""
    warnings: List[str] = []

    if table_key == "func":
        fid = str(record.get("Func_ID") or "").strip()
        if not fid:
            raise ValidationError("필수 고유코드(Func_ID) 값이 비어 있습니다.")
        a_type = (str(record.get("Asset_Type") or "NONE").strip() or "NONE").upper()
        a_code = str(record.get("Asset_Code") or "").strip().upper()
        if a_type not in ASSET_TYPES:
            raise ValidationError(f"Asset_Type '{a_type}'은(는) 허용 값({', '.join(ASSET_TYPES)})이 아닙니다.")
        if a_type in IMAGE_TYPES and not a_code:
            warnings.append(f"{fid}: Asset_Type이 {a_type}인데 Asset_Code가 비어 있습니다.")
        if a_code and not _ASSET_CODE_RE.match(a_code):
            raise ValidationError(f"Asset_Code는 영문 대문자·숫자·밑줄만 허용합니다: '{a_code}'")
        d, ok = parse_date_strict(record.get("Valid_Until"))
        if not ok:
            raise ValidationError(f"Valid_Until 날짜 형식을 해석할 수 없습니다(YYYY-MM-DD): '{record.get('Valid_Until')}'")
        if a_type == "CERT":
            if d is None:
                warnings.append(f"{fid}: 인증서(CERT) 만료일(Valid_Until)이 비어 있습니다.")
            elif (d - _dt.date.today()).days < 0:
                warnings.append(f"{fid}: 인증서 만료일({d})이 이미 지났습니다.")
            elif (d - _dt.date.today()).days <= 30:
                warnings.append(f"{fid}: 인증서 만료일({d})이 30일 이내입니다.")
        if a_type in IMAGE_TYPES and a_code and not _image_exists(auto_images_dir, a_type, a_code):
            warnings.append(f"{fid}: 이미지 파일이 없습니다 (02_자동삽입용_이미지/{a_type}/{a_code}.png).")
        if not str(record.get("Title_Short") or "").strip() and len(str(record.get("Category_M") or "")) > 24:
            warnings.append(f"{fid}: 기능명이 길어 3·6분할에서 줄바꿈될 수 있습니다(Title_Short 입력 권장).")

    elif table_key == "asset":
        code = str(record.get("Asset_Code") or "").strip().upper()
        if not code:
            raise ValidationError("필수 고유코드(Asset_Code) 값이 비어 있습니다.")
        if not _ASSET_CODE_RE.match(code):
            raise ValidationError(f"Asset_Code는 영문 대문자·숫자·밑줄만 허용합니다: '{code}'")
        a_type = (str(record.get("Asset_Type") or "UI").strip() or "UI").upper()
        if a_type not in ASSET_TYPES:
            raise ValidationError(f"Asset_Type '{a_type}'은(는) 허용 값이 아닙니다.")
        d, ok = parse_date_strict(record.get("Valid_Until"))
        if not ok:
            raise ValidationError(f"Valid_Until 날짜 형식을 해석할 수 없습니다(YYYY-MM-DD): '{record.get('Valid_Until')}'")
        if a_type == "CERT" and d is None:
            warnings.append(f"{code}: 인증서(CERT) 만료일이 비어 있습니다.")

    elif table_key == "hr":
        if not str(record.get("HR_ID") or "").strip():
            raise ValidationError("필수 고유코드(HR_ID) 값이 비어 있습니다.")

    elif table_key == "ref":
        if not str(record.get("Ref_ID") or "").strip():
            raise ValidationError("필수 고유코드(Ref_ID) 값이 비어 있습니다.")

    elif table_key == "rfp":
        if not str(record.get("Req_ID") or "").strip():
            raise ValidationError("필수 고유코드(Req_ID) 값이 비어 있습니다.")

    elif table_key == "storyboard":
        s_no = str(record.get("Slide_No") or "").strip()
        if not s_no:
            raise ValidationError("필수 고유코드(Slide_No) 값이 비어 있습니다.")
        layout = str(record.get("Layout_Code") or "").strip().upper()
        if layout and layout not in VALID_LAYOUTS:
            raise ValidationError(f"지원하지 않는 Layout_Code입니다: '{layout}'")
        mapped_raw = str(record.get("Mapped_IDs") or "").strip()
        ids = [x.strip().upper() for x in re.split(r"[,，、;；\r\n\t|]+", mapped_raw) if x.strip()]
        if layout in BENTO_EXPECTED and len(ids) != BENTO_EXPECTED[layout]:
            warnings.append(f"{s_no}: '{layout}'은(는) 코드 {BENTO_EXPECTED[layout]}개가 필요하지만 {len(ids)}개가 입력되었습니다.")
        if known_codes is not None and layout != "TABLE-COMPLIANCE":
            unknown = [x for x in ids if x not in known_codes]
            if unknown:
                warnings.append(f"{s_no}: DB에 미등록된 코드가 포함되어 있습니다: {', '.join(unknown)}")
    else:
        raise ValidationError(f"지원하지 않는 테이블 키입니다: {table_key}")

    return warnings
