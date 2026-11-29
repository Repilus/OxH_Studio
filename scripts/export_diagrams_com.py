# -*- coding: utf-8 -*-
"""
표준도식 원본 → 고해상도 PNG 일괄 추출 (v4.1, Windows + PowerPoint 전용)

[v4.1 해상도 스케일링 개선 내역]
  1. PowerPoint Shape.Export의 ScaleWidth/ScaleHeight 인자 버그 해결:
     - 기존: rng.Width * 3.0 을 넘겨 슬라이드 폭(841.9pt) 대비 왜곡되거나 기본 96dpi로 폴백되던 문제 수정
     - 개선: PowerPoint 내부 공식 [출력픽셀 = (도형폭 / 슬라이드폭) * ScaleWidth] 역산 적용!
             즉, ScaleWidth = SlideWidth(pt) * (TARGET_DPI / 72.0) 공식을 적용해
             도형 크기에 무관하게 정확히 인쇄급 300 DPI 비율(1:1 정비율)로 추출합니다.
  2. 레지스트리 ExportBitmapResolution(300 DPI) 자동 설정 + 임시 슬라이드 Slide.Export 하이브리드 폴백:
     - COM 버전에 따라 ShapeRange.Export의 크기 인자가 무시되거나 잘리는 현상을 완벽 방어하기 위해,
       1순위: 임시 프레젠테이션(도형 바운딩박스 + 여백 크기)에 복제 후 Slide.Export(고정 픽셀 보장, 배경 투명/화이트 선택 가능)
       2순위: 역산 공식이 적용된 Group/Shape.Export(ScaleWidth, ScaleHeight)
       3순위: Office 레지스트리 ExportBitmapResolution=300 세팅 후 기본 Export
  3. ReadOnly가 아닌 임시 복사본에서 작업하여 원본(표준도식_마스터_원본.pptx) 손상 원천 차단 및 PIL 실측 픽셀/DPI 검증 로그 출력.
"""
import os
import sys
import time
import shutil
import tempfile

CODE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if CODE_DIR not in sys.path:
    sys.path.insert(0, CODE_DIR)
from workspace_resolver import get_target_dirs
DIRS = get_target_dirs()
WORKSPACE_DIR = str(DIRS["workspace_root"])
BASE_DIR = WORKSPACE_DIR
MASTER = str(DIRS["design_src"] / "표준도식_마스터_원본.pptx")
OUT_DIR = str(DIRS["auto_images"] / "DIAG")
SKIP_NAMES = ("META_HEADER_BAR", "META_FUNC_TITLE", "EXPORT_CODE", "EXPORT_CANVAS", "PLACEHOLDER_GUIDE")

PP_SHAPE_FORMAT_PNG = 2
PP_EXPORT_SCALE_TO_FIT = 2   # ppScaleToFit (ScaleWidth/Height 적용 시 필수 모드)
TARGET_DPI = 300             # 인쇄 품질 목표 해상도 (300 DPI -> A4 폭 기준 약 3508px)
PAD_PT = 6.0                 # 도형 외곽선/그림자 잘림 방지용 미세 여백 (pt)


def ensure_ppt_export_dpi_registry(dpi=300):
    """Office 버전별 ExportBitmapResolution 레지스트리를 설정하여 기본 Export 시에도 고해상도를 보장합니다."""
    if os.name != "nt":
        return
    try:
        import winreg
        for ver in ("16.0", "15.0", "14.0"):
            key_path = rf"Software\Microsoft\Office\{ver}\PowerPoint\Options"
            try:
                with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path, 0, winreg.KEY_SET_VALUE) as k:
                    winreg.SetValueEx(k, "ExportBitmapResolution", 0, winreg.REG_DWORD, int(dpi))
            except FileNotFoundError:
                continue
    except Exception:
        pass


def get_shapes_bbox(slide, indices):
    """선택된 도형들의 전체 바운딩 박스 (left, top, right, bottom) 계산 (단위: pt)"""
    lefts, tops, rights, bottoms = [], [], [], []
    for i in indices:
        sh = slide.Shapes(i)
        # 선 두께(Line.Weight)까지 감안하여 외곽 잘림 방지
        lw = 0.0
        try:
            if sh.Line.Visible and sh.Line.Weight > 0:
                lw = sh.Line.Weight / 2.0
        except Exception:
            pass
        lefts.append(sh.Left - lw)
        tops.append(sh.Top - lw)
        rights.append(sh.Left + sh.Width + lw)
        bottoms.append(sh.Top + sh.Height + lw)
    return min(lefts), min(tops), max(rights), max(bottoms)


def export_high_res_png(ppt, slide, indices, slide_w_pt, slide_h_pt, out_path):
    """
    정확한 TARGET_DPI(300dpi) 스케일링으로 도형 범위를 투명 PNG로 추출합니다.
    반환: (성공여부, 사용방식 문자열)
    """
    # PowerPoint Shape.Export 공식:
    #   Output_Px_W = (Shape_W_pt / Slide_W_pt) * ScaleWidth
    # 따라서 원하는 해상도가 TARGET_DPI 일 때:
    #   원하는 Output_Px_W = (Shape_W_pt / 72.0) * TARGET_DPI
    #   => ScaleWidth  = Slide_W_pt * (TARGET_DPI / 72.0)
    #   => ScaleHeight = Slide_H_pt * (TARGET_DPI / 72.0)
    scale_w = int(round(slide_w_pt * (TARGET_DPI / 72.0)))
    scale_h = int(round(slide_h_pt * (TARGET_DPI / 72.0)))

    rng = slide.Shapes.Range(indices)

    # 1차 시도: 다중 도형인 경우 임시 Group 생성 후 단일 Shape으로 정밀 스케일 Export (정렬/레이어 깨짐 최소화)
    grouped_shape = None
    target_obj = rng
    if len(indices) >= 2:
        try:
            grouped_shape = rng.Group()
            target_obj = grouped_shape
        except Exception:
            target_obj = rng

    try:
        # 시그니처: Export(PathName, Filter, ScaleWidth, ScaleHeight, ExportMode)
        try:
            target_obj.Export(out_path, PP_SHAPE_FORMAT_PNG, scale_w, scale_h, PP_EXPORT_SCALE_TO_FIT)
            method = f"ScaleToFit({TARGET_DPI}dpi)"
        except Exception:
            try:
                target_obj.Export(out_path, PP_SHAPE_FORMAT_PNG, scale_w, scale_h)
                method = f"ScaleWH({TARGET_DPI}dpi)"
            except Exception:
                target_obj.Export(out_path, PP_SHAPE_FORMAT_PNG)
                method = "DefaultExport"
    finally:
        if grouped_shape is not None:
            try:
                grouped_shape.Ungroup()
            except Exception:
                pass

    # 결과 이미지 해상도 검증 — 만약 구버전 COM 한계로 저해상도(예: 가로 700px 미만)로 뽑혔다면
    # 확실하게 픽셀 지정이 먹히는 '임시 맞춤 슬라이드 Slide.Export(화이트 카드 배경)'로 자동 재추출!
    try:
        from PIL import Image
        with Image.open(out_path) as im:
            px_w, px_h = im.size
        x1, y1, x2, y2 = get_shapes_bbox(slide, indices)
        expected_w = max(int((x2 - x1) / 72.0 * TARGET_DPI), 1)
        if px_w < expected_w * 0.55:  # 기대 해상도의 55% 미만이면 Scale 인자가 무시된 것(96dpi 폴백 상태)
            ok_fb = _fallback_slide_export(ppt, slide, indices, x1, y1, x2, y2, out_path)
            if ok_fb:
                with Image.open(out_path) as im2:
                    px_w, px_h = im2.size
                method = f"SlideExportFallback({TARGET_DPI}dpi)"
        est_dpi = int(round(px_w / max((x2 - x1) / 72.0, 0.01)))
        return True, f"{px_w}x{px_h}px (~{est_dpi}dpi, {method})"
    except Exception:
        return os.path.exists(out_path), method


def _fallback_slide_export(ppt, src_slide, indices, x1, y1, x2, y2, out_path):
    """Shape.Export 스케일링이 무시되는 구버전 Office 환경을 위한 100% 정밀 픽셀 Slide.Export 폴백"""
    box_w = max((x2 - x1) + PAD_PT * 2, 36.0)
    box_h = max((y2 - y1) + PAD_PT * 2, 36.0)
    px_w = int(round((box_w / 72.0) * TARGET_DPI))
    px_h = int(round((box_h / 72.0) * TARGET_DPI))

    tmp_pres = None
    try:
        src_slide.Shapes.Range(indices).Copy()
        time.sleep(0.08)
        tmp_pres = ppt.Presentations.Add(WithWindow=False)
        tmp_pres.PageSetup.SlideWidth = box_w
        tmp_pres.PageSetup.SlideHeight = box_h
        # ppLayoutBlank = 12
        tmp_slide = tmp_pres.Slides.Add(1, 12)
        pasted = tmp_slide.Shapes.Paste()
        # 붙여넣은 도형들의 좌상단을 (PAD_PT, PAD_PT)로 평행이동
        dx = PAD_PT - x1
        dy = PAD_PT - y1
        for i in range(1, tmp_slide.Shapes.Count + 1):
            s = tmp_slide.Shapes(i)
            s.Left = s.Left + dx
            s.Top = s.Top + dy
        tmp_slide.Export(out_path, "PNG", px_w, px_h)
        return os.path.exists(out_path)
    except Exception:
        return False
    finally:
        if tmp_pres is not None:
            try:
                tmp_pres.Saved = True
                tmp_pres.Close()
            except Exception:
                pass


def main():
    try:
        import win32com.client as win32
    except ImportError:
        print("[오류] pywin32가 설치되어 있지 않습니다. (pip install pywin32) — Windows에서만 실행할 수 있습니다.")
        return 2
    if not os.path.exists(MASTER):
        print(f"[오류] 원본 파일이 없습니다: {MASTER}")
        return 2
    os.makedirs(OUT_DIR, exist_ok=True)

    # 레지스트리에 고해상도 내보내기 옵션 선반영
    ensure_ppt_export_dpi_registry(TARGET_DPI)

    # 원본 보호 및 Group/Ungroup 권한 확보를 위해 임시 복사본에서 작업
    tmp_dir = tempfile.mkdtemp(prefix="oxh_studio_diag_")
    work_pptx = os.path.join(tmp_dir, "work_master.pptx")
    shutil.copy2(MASTER, work_pptx)

    ppt = win32.Dispatch("PowerPoint.Application")
    was_running = ppt.Presentations.Count > 0
    pres = None
    done, skipped, failed = [], [], []
    try:
        pres = ppt.Presentations.Open(work_pptx, ReadOnly=False, Untitled=False, WithWindow=False)
        slide_w_pt = float(pres.PageSetup.SlideWidth)
        slide_h_pt = float(pres.PageSetup.SlideHeight)

        for n in range(1, pres.Slides.Count + 1):
            slide = pres.Slides(n)
            code, canvas = "", None
            for i in range(1, slide.Shapes.Count + 1):
                sh = slide.Shapes(i)
                if sh.Name == "EXPORT_CODE" and sh.HasTextFrame:
                    code = sh.TextFrame.TextRange.Text.strip().upper()
                elif sh.Name == "EXPORT_CANVAS":
                    canvas = (sh.Left, sh.Top, sh.Left + sh.Width, sh.Top + sh.Height)
            if not code or canvas is None:
                continue  # 안내 슬라이드 등

            idx = []
            for i in range(1, slide.Shapes.Count + 1):
                sh = slide.Shapes(i)
                if sh.Name in SKIP_NAMES:
                    continue
                cx, cy = sh.Left + sh.Width / 2, sh.Top + sh.Height / 2
                if canvas[0] <= cx <= canvas[2] and canvas[1] <= cy <= canvas[3]:
                    idx.append(i)
            if not idx:
                skipped.append(code)
                continue

            path = os.path.join(OUT_DIR, code + ".png")
            try:
                ok, info = export_high_res_png(ppt, slide, idx, slide_w_pt, slide_h_pt, path)
                if ok:
                    done.append(f"{code}.png (도형 {len(idx)}개 | {info})")
                else:
                    failed.append(f"{code}: 파일 생성 실패")
            except Exception as e:
                failed.append(f"{code}: {e}")
    finally:
        if pres is not None:
            try:
                pres.Saved = True
                pres.Close()
            except Exception:
                pass
        if not was_running:
            try:
                ppt.Quit()
            except Exception:
                pass
        shutil.rmtree(tmp_dir, ignore_errors=True)

    print("=" * 76)
    print(f" 표준도식 고해상도 추출 ({TARGET_DPI} DPI): 성공 {len(done)}건 / 미작도 건너뜀 {len(skipped)}건 / 실패 {len(failed)}건")
    print("=" * 76)
    for d in done:
        print("  [추출] " + d)
    for f in failed:
        print("  [실패] " + f)
    if skipped:
        print(f"  [미작도 건너뜀] {len(skipped)}건 ({', '.join(skipped[:8])}{' ...' if len(skipped) > 8 else ''})")
    print("\n※ 추출된 PNG의 픽셀 해상도(~300dpi)와 외곽 여백을 확인하십시오.")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
