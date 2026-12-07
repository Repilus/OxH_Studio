# -*- coding: utf-8 -*-
"""
제출 전 최종검사 (v4.5 / Phase 3c — Gate 4 시각 품질 검증 포함)
사람이 편집을 마친 최종 PPTX에 미완성 표시·도형 이탈·도형 겹침·텍스트 넘침·쪽 번호 중복·비표준 글꼴이 있는지 검사합니다.
사용: python scripts/check_final.py "최종본.pptx" (미지정 시 Output_생성결과물 최신 PPTX 자동 검사)
"""
from __future__ import annotations

import datetime
import math
import os
import re
import sys
from pathlib import Path
from typing import Dict, List, Set, Tuple

from pptx import Presentation
from pptx.oxml.ns import qn
from pptx.util import Emu

MARKERS = ("[이미지 준비중", "[수동 작도 영역", "[미등록 코드", "[BOX_DIAG_")
BLOCK_NAMES = ("PH_MISSING", "PH_ERROR")
MANUAL_NAMES = ("PH_MANUAL",)
GUIDE_NAMES = ("GUIDE_BINDING", "TXT_BINDING")

# 겹침 검사에서 제외하는 배경·장식·프레임 도형 접두사
BG_PREFIXES = ("CARD_BG", "BOX_GOV_BG", "BOX_SUB_BG", "BOX_DIAG", "BAR_", "LINE_", "GUIDE_", "BG_", "RECT_")
ALLOWED_FONTS = {
    "pretendard", "pretendard regular", "pretendard medium", "pretendard semibold", "pretendard bold",
    "jost", "맑은 고딕", "malgun gothic", "noto sans kr", "arial", "calibri",
}


def walk(shapes):
    for s in shapes:
        yield s
        if s.shape_type == 6:  # 그룹 도형 내부 재귀 탐색
            yield from walk(s.shapes)


def resolve_target_pptx() -> str | None:
    if len(sys.argv) >= 2 and os.path.exists(sys.argv[1]):
        return sys.argv[1]

    code_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    if code_dir not in sys.path:
        sys.path.insert(0, code_dir)
    from workspace_resolver import get_target_dirs
    output_dir = get_target_dirs()["output"]
    if not output_dir.exists():
        return None

    pptx_files = sorted(
        [
            f for f in output_dir.glob("*.pptx")
            if f.is_file() and not f.name.startswith("~$")
        ],
        key=lambda f: f.stat().st_mtime,
        reverse=True,
    )
    if not pptx_files:
        return None

    latest = pptx_files[0]
    print(f"[자동 선택] 지정된 파일이 없어 최신 생성본을 검사합니다: {latest.name}\n")
    return str(latest)


def _overlap_ratio(a: Tuple[int, int, int, int], b: Tuple[int, int, int, int]) -> float:
    l1, t1, r1, b1 = a
    l2, t2, r2, b2 = b
    ix = max(0, min(r1, r2) - max(l1, l2))
    iy = max(0, min(b1, b2) - max(t1, t2))
    if ix <= 0 or iy <= 0:
        return 0.0
    inter = ix * iy
    area_min = min(max(1, (r1 - l1) * (b1 - t1)), max(1, (r2 - l2) * (b2 - t2)))
    return inter / float(area_min)


def _estimate_text_overflow(shape) -> Tuple[bool, int, int]:
    """텍스트 상자 높이와 글꼴 크기·글자 수 기반 넘침 위험을 보수적으로 추정합니다."""
    if not shape.has_text_frame or shape.width is None or shape.height is None:
        return False, 0, 0
    txt = shape.text_frame.text.strip()
    if len(txt) < 25:
        return False, 0, 0
    w_pt = max(Emu(shape.width).pt - 8.0, 20.0)
    h_pt = max(Emu(shape.height).pt - 4.0, 10.0)

    total_h = 0.0
    for p in shape.text_frame.paragraphs:
        ptxt = p.text or ""
        if not ptxt.strip():
            continue
        fsize = 9.0
        for run in p.runs:
            if run.font.size is not None:
                fsize = run.font.size.pt
                break
        # 한글 기준 평균 폭 ≈ fsize * 0.92, 영문/공백 ≈ 0.55
        char_w = sum(fsize * (0.92 if ord(ch) > 127 else 0.55) for ch in ptxt)
        lines = max(1, math.ceil(char_w / w_pt))
        total_h += lines * (fsize * 1.25)

    return (total_h > h_pt * 1.35), int(round(total_h)), int(round(h_pt))


def _collect_fonts(shape) -> Set[str]:
    fonts: Set[str] = set()
    if not shape.has_text_frame:
        return fonts
    for el in shape.text_frame._txBody.iter():
        if el.tag in (qn("a:latin"), qn("a:ea")):
            tf = (el.get("typeface") or "").strip()
            if tf and not tf.startswith("+"):
                fonts.add(tf)
    return fonts


def inspect_pptx(path: str) -> Dict:
    """PPTX 파일을 정밀 점검하여 제출 불가(block)·확인 권장(warn)·요약 지표를 반환합니다."""
    prs = Presentation(path)
    sw, sh = prs.slide_width, prs.slide_height
    block: List[str] = []
    warn: List[str] = []
    seen_pages: Dict[int, List[int]] = {}
    nonstandard_fonts: Set[str] = set()

    for n, slide in enumerate(prs.slides, start=1):
        label = f"슬라이드 {n}"
        for s in walk(slide.shapes):
            if s.name == "TXT_SECTION_PATH" and s.has_text_frame:
                label = f"슬라이드 {n} ({s.text_frame.text.strip()[-9:]})"

        fg_boxes: List[Tuple[str, Tuple[int, int, int, int]]] = []

        for s in walk(slide.shapes):
            text = s.text_frame.text if s.has_text_frame else ""
            if s.name.startswith(BLOCK_NAMES) or any(m in text for m in MARKERS[:1] + MARKERS[2:]):
                block.append(f"{label}: 미완성 영역이 남아 있습니다 — {s.name} / '{text.strip()[:40]}'")
            elif s.name.startswith(MANUAL_NAMES) or MARKERS[1] in text:
                block.append(f"{label}: 수동 작도 안내 상자가 남아 있습니다 — {s.name} (작도 후 상자를 삭제하십시오)")

            if s.name.startswith(GUIDE_NAMES):
                block.append(f"{label}: 제본 여백 안내 도형이 남아 있습니다 — {s.name} (인쇄 전 삭제)")

            if s.left is not None and s.width is not None:
                if (
                    s.left < -Emu(36000)
                    or s.top < -Emu(36000)
                    or s.left + s.width > sw + Emu(36000)
                    or s.top + s.height > sh + Emu(36000)
                ):
                    warn.append(f"{label}: 도형이 슬라이드 밖으로 나갑니다 — {s.name}")

                # 전경 도형 수집 (배경/장식/그룹 제외)
                if s.shape_type != 6 and not s.name.upper().startswith(BG_PREFIXES):
                    if s.has_text_frame and not text.strip():
                        pass
                    else:
                        fg_boxes.append((s.name, (s.left, s.top, s.left + s.width, s.top + s.height)))

            if (
                s.has_text_frame
                and s.name.startswith("TXT_")
                and not text.strip()
                and s.name not in ("TXT_PAGE_NUM",)
            ):
                warn.append(f"{label}: 빈 텍스트 상자 — {s.name}")

            # 1) 쪽 번호 수집 (연속성·중복 검사)
            if s.name == "TXT_PAGE_NUM" and s.has_text_frame:
                m = re.search(r"(\d+)", text)
                if m:
                    seen_pages.setdefault(int(m.group(1)), []).append(n)

            # 2) 텍스트 넘침 추정
            if s.name.startswith("TXT_") and s.name not in ("TXT_PAGE_NUM", "TXT_FOOTER_BRAND"):
                ov, est_h, box_h = _estimate_text_overflow(s)
                if ov:
                    warn.append(f"{label}: 텍스트 넘침 위험 — {s.name} (추정 높이 {est_h}pt > 상자 {box_h}pt)")

            # 3) 글꼴 통일성 수집
            for f in _collect_fonts(s):
                if f.lower() not in ALLOWED_FONTS:
                    nonstandard_fonts.add(f)

        # 4) 전경 도형 간 겹침 탐지 (25% 이상 겹침)
        for i in range(len(fg_boxes)):
            n1, b1 = fg_boxes[i]
            for j in range(i + 1, len(fg_boxes)):
                n2, b2 = fg_boxes[j]
                ratio = _overlap_ratio(b1, b2)
                if ratio >= 0.25:
                    warn.append(f"{label}: 도형 겹침 의심 ({int(ratio * 100)}%) — {n1} ↔ {n2}")

    # 쪽 번호 중복 검사
    for pno, snums in sorted(seen_pages.items()):
        if len(snums) > 1:
            warn.append(f"쪽 번호 중복: p.{pno}가 슬라이드 {', '.join(map(str, snums))}에 중복 표기되었습니다.")

    if nonstandard_fonts:
        warn.append(f"표준 외 글꼴 혼입 감지: {', '.join(sorted(nonstandard_fonts))} (권장: Pretendard / Jost)")

    return {
        "file": os.path.basename(path),
        "slide_count": len(prs.slides),
        "block": block,
        "warn": warn,
        "nonstandard_fonts": sorted(nonstandard_fonts),
    }


def main():
    path = resolve_target_pptx()
    if not path:
        print("[안내] 'Output_생성결과물' 폴더에 검사할 PPTX 파일이 없습니다.")
        print("       먼저 [8. 제안서 자동 생성] 탭에서 제안서 PPTX를 생성해 주십시오.")
        return 0

    res = inspect_pptx(path)
    block, warn = res["block"], res["warn"]

    header_lines = [
        "=" * 72,
        " [OxH Studio · Engineered by odt.] 제출 전 최종검사 결과 (Gate 4)",
        "=" * 72,
        f" • 대상 파일 : {res['file']}",
        f" • 슬라이드  : {res['slide_count']}장",
        f" • 검사 시각 : {datetime.datetime.now():%Y-%m-%d %H:%M:%S}",
        "",
    ]

    full_lines = (
        header_lines
        + [f"[제출 불가 항목] {len(block)}건"]
        + [f"  - {b}" for b in block]
        + ["", f"[확인 권장 항목] {len(warn)}건"]
        + [f"  - {w}" for w in warn]
        + [
            "",
            "※ 본 검사는 미완성 마커·도형 이탈·도형 겹침·텍스트 넘침 추정·쪽 번호 중복·비표준 글꼴을 자동 점검합니다.",
            "   최종 오탈자 및 시각 완성도는 PowerPoint 인쇄 미리 보기로 최종 확인하십시오.",
        ]
    )

    out = os.path.splitext(path)[0] + "_최종검사.txt"
    try:
        with open(out, "w", encoding="utf-8-sig") as f:
            f.write("\n".join(full_lines) + "\n")
        save_msg = f"결과 리포트 저장: {out}"
    except PermissionError:
        save_msg = f"[주의] 리포트 파일이 열려 있어 덮어쓰지 못했습니다: {out}"

    print("\n".join(header_lines))
    print(f"[제출 불가 항목] {len(block)}건")
    for b in block[:15]:
        print(f"  - {b}")
    if len(block) > 15:
        print(f"  ... 외 {len(block) - 15}건 (상세 내역은 txt 리포트 참조)")

    print(f"\n[확인 권장 항목] {len(warn)}건")
    for w in warn[:15]:
        print(f"  - {w}")
    if len(warn) > 15:
        print(f"  ... 외 {len(warn) - 15}건 (상세 내역은 txt 리포트 참조)")

    print(f"\n{save_msg}")
    if block:
        print(f"\n[판정] 주의: 제출 불가 항목이 {len(block)}건 남아 있습니다. 슬라이드 보완 후 제출하십시오.")
    else:
        print("\n[판정] 통과: 미완성 표시는 발견되지 않았습니다.")

    return 0


if __name__ == "__main__":
    sys.exit(main())
