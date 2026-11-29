# -*- coding: utf-8 -*-
"""
제출 전 최종검사 (v4 - Web UI & 최신 파일 자동 탐색 호환)
사람이 편집을 마친 최종 PPTX에 미완성 표시가 남아 있는지 검사합니다.
사용: python scripts/check_final.py "최종본.pptx" (미지정 시 Output_생성결과물 최신 PPTX 자동 검사)
"""
import os
import sys
import datetime
from pathlib import Path
from pptx import Presentation
from pptx.util import Emu

MARKERS = ("[이미지 준비중", "[수동 작도 영역", "[미등록 코드", "[BOX_DIAG_")
BLOCK_NAMES = ("PH_MISSING", "PH_ERROR")
MANUAL_NAMES = ("PH_MANUAL",)
GUIDE_NAMES = ("GUIDE_BINDING", "TXT_BINDING")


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


def main():
    path = resolve_target_pptx()
    if not path:
        print("[안내] 'Output_생성결과물' 폴더에 검사할 PPTX 파일이 없습니다.")
        print("       먼저 [8. 제안서 자동 생성] 탭에서 제안서 PPTX를 생성해 주십시오.")
        return 0

    prs = Presentation(path)
    sw, sh = prs.slide_width, prs.slide_height
    block, warn = [], []

    for n, slide in enumerate(prs.slides, start=1):
        label = f"슬라이드 {n}"
        for s in walk(slide.shapes):
            if s.name == "TXT_SECTION_PATH" and s.has_text_frame:
                label = f"슬라이드 {n} ({s.text_frame.text.strip()[-9:]})"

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

            if (
                s.has_text_frame
                and s.name.startswith("TXT_")
                and not text.strip()
                and s.name not in ("TXT_PAGE_NUM",)
            ):
                warn.append(f"{label}: 빈 텍스트 상자 — {s.name}")

    header_lines = [
        "=" * 72,
        " [OxH Studio · Engineered by odt.] 제출 전 최종검사 결과",
        "=" * 72,
        f" • 대상 파일 : {os.path.basename(path)}",
        f" • 슬라이드  : {len(prs.slides)}장",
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
            "※ 이 검사는 도형 이름과 안내 문구만 확인합니다. 글자 넘침·오탈자·내용 정확성은 PowerPoint 화면과 인쇄 미리 보기로 직접 확인하십시오.",
        ]
    )

    out = os.path.splitext(path)[0] + "_최종검사.txt"
    try:
        with open(out, "w", encoding="utf-8-sig") as f:
            f.write("\n".join(full_lines) + "\n")
        save_msg = f"결과 리포트 저장: {out}"
    except PermissionError:
        save_msg = f"[주의] 리포트 파일이 열려 있어 덮어쓰지 못했습니다: {out}"

    # 웹 UI 라이브 로그용 요약 출력 (제출 불가 + 확인 권장 모두 표시)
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