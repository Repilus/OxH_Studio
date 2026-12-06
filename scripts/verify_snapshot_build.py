# -*- coding: utf-8 -*-
"""
PPT 빌드 동등성 검증 (Phase 1a 통과 기준 · 1b/1c 회귀 검증 재사용)
  python scripts/verify_snapshot_build.py --snapshot <스냅샷.xlsx> --work <작업폴더>
1) build_proposal.py를 ① 원본 엑셀 ② 스냅샷(OXH_MASTER_DB_FILE)으로 각각 실행 (결과물은 OXH_OUTPUT_DIR)
2) 두 PPTX를 슬라이드·도형 단위로 비교: 이름·종류·위치·크기·텍스트·이미지 해시
3) 두 검증보고서의 오류/경고/안내 항목 비교 (생성 시각·파일 서명 등 생성 기록 제외)
종료 코드 0 = 동일
"""
import argparse
import hashlib
import os
import subprocess
import sys
from pathlib import Path

CODE_DIR = Path(os.path.abspath(__file__)).parent.parent
if str(CODE_DIR) not in sys.path:
    sys.path.insert(0, str(CODE_DIR))

from pptx import Presentation  # noqa: E402

from core import sheet_map as sm  # noqa: E402
from workspace_resolver import find_master_db_file, get_target_dirs  # noqa: E402


def run_build(out_dir: Path, master_file: Path = None) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    for f in out_dir.glob("*"):
        if f.is_file():
            f.unlink()
    env = os.environ.copy()
    env.update(PYTHONIOENCODING="utf-8", PYTHONUTF8="1", OXH_OUTPUT_DIR=str(out_dir))
    env.pop("OXH_MASTER_DB_FILE", None)
    if master_file:
        env["OXH_MASTER_DB_FILE"] = str(master_file)
    r = subprocess.run([sys.executable, str(CODE_DIR / "scripts" / "build_proposal.py")],
                       env=env, capture_output=True, text=True, encoding="utf-8", errors="replace")
    pptx = [p for p in out_dir.glob("*.pptx") if not p.name.startswith("~$")]
    if r.returncode != 0 or not pptx:
        print(r.stdout[-3000:], r.stderr[-2000:])
        raise RuntimeError(f"빌드 실패 (code {r.returncode}) : {out_dir}")
    return pptx[0]


def walk(shapes):
    for s in shapes:
        yield s
        if s.shape_type == 6:
            yield from walk(s.shapes)


def signature(pptx_path: Path):
    prs = Presentation(str(pptx_path))
    slides = []
    for slide in prs.slides:
        items = []
        for s in walk(slide.shapes):
            img = None
            if s.shape_type == 13:
                img = hashlib.sha1(s.image.blob).hexdigest()
            text = s.text_frame.text if s.has_text_frame else None
            if getattr(s, "has_table", False) and s.has_table:
                text = "\n".join("|".join(c.text for c in row.cells) for row in s.table.rows)
            items.append((s.name, int(s.shape_type or 0), s.left, s.top, s.width, s.height, text, img))
        slides.append(items)
    return (prs.slide_width, prs.slide_height), slides


def report_items(out_dir: Path):
    rpt = [p for p in out_dir.glob("*_검증보고서*.txt")]
    if not rpt:
        return []
    lines = rpt[0].read_text(encoding="utf-8-sig").splitlines()
    out, keep = [], False
    for ln in lines:
        if ln.startswith("[오류]") or ln.startswith("[경고]") or ln.startswith("[안내]"):
            keep = True
        if ln.startswith("[생성 기록]"):
            keep = False
        if keep:
            out.append(ln)
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--snapshot", required=True)
    ap.add_argument("--work", required=True, help="빌드 결과를 저장할 작업 폴더")
    ap.add_argument("--excel")
    args = ap.parse_args()

    dirs = get_target_dirs()
    excel = Path(args.excel) if args.excel else find_master_db_file(dirs["master_db"], sm.MASTER_EXCEL_NAME)
    work = Path(args.work)
    a_dir, b_dir = work / "A_원본엑셀", work / "B_스냅샷"
    print("[1/3] 원본 엑셀로 빌드 ...")
    a = run_build(a_dir)
    print("[2/3] 스냅샷으로 빌드 ...")
    b = run_build(b_dir, Path(args.snapshot))

    print("[3/3] 비교 ...")
    (sa, slides_a), (sb, slides_b) = signature(a), signature(b)
    problems = []
    if sa != sb:
        problems.append(f"슬라이드 크기 다름: {sa} vs {sb}")
    if len(slides_a) != len(slides_b):
        problems.append(f"슬라이드 수 다름: {len(slides_a)} vs {len(slides_b)}")
    shapes = 0
    for i, (x, y) in enumerate(zip(slides_a, slides_b), start=1):
        shapes += len(x)
        if x != y:
            for j, (p, q) in enumerate(zip(x, y)):
                if p != q:
                    problems.append(f"슬라이드 {i} 도형 {j + 1}: {p[:2]} {str(p[6])[:40]!r} ≠ {q[:2]} {str(q[6])[:40]!r}")
                    break
            if len(x) != len(y):
                problems.append(f"슬라이드 {i} 도형 수 다름: {len(x)} vs {len(y)}")
    ra, rb = report_items(a_dir), report_items(b_dir)
    if ra != rb:
        problems.append(f"검증보고서 항목 다름 (원본 {len(ra)}줄 vs 스냅샷 {len(rb)}줄)")
        for p, q in zip(ra, rb):
            if p != q:
                problems.append(f"  첫 차이: {p[:90]!r} ≠ {q[:90]!r}")
                break

    print(f"  - 원본 빌드  : {a.name} ({len(slides_a)}장)")
    print(f"  - 스냅샷 빌드: {b.name} ({len(slides_b)}장)")
    print(f"  - 비교 도형 수: {shapes:,}개 / 검증보고서 항목 {len(ra)}줄")
    if problems:
        print(f"\n[동등성 검증] 실패 — 차이 {len(problems)}건")
        for p in problems[:30]:
            print("   ", p)
        return 1
    print("\n[동등성 검증] 통과 — 슬라이드·도형·텍스트·이미지·검증보고서 항목 모두 동일")
    return 0


if __name__ == "__main__":
    sys.exit(main())
