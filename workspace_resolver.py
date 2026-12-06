# -*- coding: utf-8 -*-
"""
workspace_resolver.py (v0.5)
OxH Studio — 코드(SW) / 데이터(Workspace) 분리 경로 해석 및 하드코딩 진단 모듈
Engineered by odt.
"""

import argparse
import ast
import json
import os
import re
import sys
from pathlib import Path
from typing import Dict, List, Optional, Tuple, Union

MODULE_VERSION = "v0.5"

# 하드코딩 잔존 여부 스캔용 패턴
LEGACY_PATH_PATTERNS = [
    r"00_마스터DB_및_템플릿",
    r"01_디자인원본_보관소",
    r"02_자동삽입용_이미지",
    r"99_구버전_백업",
    r"Output_생성결과물",
    r"HANSSAK_Bento_Proposal_Pipeline",
    r"[CH]:\\97\.Proposal",
]


def get_code_dir() -> Path:
    """
    1순위: 환경변수 OXH_CODE_DIR
    2순위: 실행파일(.exe) 또는 현재 workspace_resolver.py 위치 기준 코드 루트 반환
    """
    env_code = os.environ.get("OXH_CODE_DIR", "").strip()
    if env_code:
        p = Path(env_code).expanduser().resolve()
        if p.exists():
            return p

    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent

    here = Path(__file__).resolve().parent
    if here.name in {"core", "utils", "scripts", "03_자동화_스크립트"}:
        return here.parent
    return here


CONFIG_FILENAMES = ("workspace_config.local.json", "workspace_config.json")

# 마지막 설정 로드 상태 (진단 리포트용)
_LAST_CONFIG_STATUS: Dict[str, str] = {"source": "", "message": ""}


def _warn(msg: str) -> None:
    try:
        print(f"[workspace_resolver] 경고: {msg}", file=sys.stderr, flush=True)
    except Exception:
        pass


def _resolve_against(base_dir: Path, raw: str) -> Path:
    """상대경로는 CWD가 아니라 코드 폴더(base_dir) 기준으로 해석합니다."""
    candidate = Path(raw).expanduser()
    if not candidate.is_absolute():
        candidate = base_dir / candidate
    return candidate.resolve()


def _load_config_workspace(c_dir: Path) -> Optional[Path]:
    """workspace_config.local.json → workspace_config.json 순으로 읽어 워크스페이스 경로를 반환합니다."""
    for name in CONFIG_FILENAMES:
        cfg_file = c_dir / name
        if not cfg_file.is_file():
            continue
        try:
            data = json.loads(cfg_file.read_text(encoding="utf-8-sig"))
        except Exception as e:
            _LAST_CONFIG_STATUS.update(source=name, message=f"JSON 파싱 실패: {e}")
            _warn(f"{name} 파일을 읽을 수 없습니다({e}). 다음 설정/기본 경로로 넘어갑니다.")
            continue

        raw_ws = str(data.get("workspace_dir") or "").strip()
        if raw_ws:
            primary = _resolve_against(c_dir, raw_ws)
            if primary.exists():
                _LAST_CONFIG_STATUS.update(source=name, message="정상")
                return primary
            for fb in data.get("fallback_paths") or []:
                fb_str = str(fb or "").strip()
                if fb_str:
                    fb_path = _resolve_against(c_dir, fb_str)
                    if fb_path.exists():
                        _LAST_CONFIG_STATUS.update(source=name, message=f"fallback 사용: {fb_path}")
                        return fb_path
            # 경로가 아직 없더라도 명시 설정은 존중 (최초 실행 시 폴더 자동 생성)
            _LAST_CONFIG_STATUS.update(source=name, message="지정 경로 미존재(자동 생성 대상)")
            return primary
        _LAST_CONFIG_STATUS.update(source=name, message="workspace_dir 미지정")
    return None


def get_workspace_dir(code_dir: Optional[Path] = None) -> Path:
    """
    1순위: 환경변수 OXH_WORKSPACE_DIR
    2순위: 코드 폴더 내 workspace_config.local.json (PC별 설정, Git 제외)
    3순위: 코드 폴더 내 workspace_config.json (기본 설정, Git 관리)
    4순위: 코드 폴더와 같은 부모 아래 형제 폴더 'OxH_Studio_Data'
    ※ 설정의 상대경로는 코드 폴더 기준으로 해석합니다.
    """
    c_dir = code_dir or get_code_dir()

    env_ws = os.environ.get("OXH_WORKSPACE_DIR", "").strip()
    if env_ws:
        _LAST_CONFIG_STATUS.update(source="환경변수 OXH_WORKSPACE_DIR", message="정상")
        return Path(env_ws).expanduser().resolve()

    cfg_ws = _load_config_workspace(c_dir)
    if cfg_ws is not None:
        return cfg_ws

    if not _LAST_CONFIG_STATUS.get("source"):
        _LAST_CONFIG_STATUS.update(source="기본값(형제 폴더)", message="설정 파일 없음")
    return (c_dir.parent / "OxH_Studio_Data").resolve()


def _resolve_scripts_dir(code_dir: Path) -> Path:
    """기존 코드 저장소 내 스크립트 폴더명('scripts' 또는 '03_자동화_스크립트') 자동 호환"""
    for candidate_name in ("scripts", "03_자동화_스크립트"):
        cand = code_dir / candidate_name
        if cand.is_dir():
            return cand
    return code_dir / "scripts"


def get_target_dirs(
    code_dir: Optional[Path] = None,
    workspace_dir: Optional[Path] = None,
    ensure_exists: bool = False,
) -> Dict[str, Path]:
    """
    코드(SW) 및 데이터(Workspace) 내 핵심 하위 폴더 경로 사전 반환.
    - 기존 6개 핵심 키(master_db, design_src, auto_images, backup, output, scripts) 완벽 호환
    - 2단계(prompts) 및 4단계(compliance_src) 확장 키 선반영
    """
    c_dir = code_dir or get_code_dir()
    w_dir = workspace_dir or get_workspace_dir(c_dir)

    targets: Dict[str, Path] = {
        # 코드 저장소(OxH_Studio) 소속
        "code_root": c_dir,
        "scripts": _resolve_scripts_dir(c_dir),
        "prompts": c_dir / "prompts",  # 2단계: 긴 문자열(.md/.txt) 분리 보관용

        # 데이터 워크스페이스(OxH_Studio_Data) 소속
        "workspace_root": w_dir,
        "master_db": w_dir / "00_마스터DB_및_템플릿",
        "design_src": w_dir / "01_디자인원본_보관소",
        "auto_images": w_dir / "02_자동삽입용_이미지",
        "compliance_src": w_dir / "04_컴플라이언스_원본",  # 4단계: 보안 컴플라이언스 문서용
        "backup": w_dir / "99_구버전_백업",
        "output": w_dir / "Output_생성결과물",
    }

    # 결과물 폴더 일시 지정 (스냅샷 빌드 검증·프로젝트별 결과물 폴더용). 미지정 시 기존과 동일.
    env_out = os.environ.get("OXH_OUTPUT_DIR", "").strip()
    if env_out:
        targets["output"] = Path(env_out).expanduser().resolve()

    if ensure_exists:
        for key, path_obj in targets.items():
            if key not in {"code_root", "scripts"}:
                path_obj.mkdir(parents=True, exist_ok=True)
        (targets["design_src"] / "UI_원본_및_마스킹작업본").mkdir(parents=True, exist_ok=True)
        (targets["design_src"] / "CERT_원본스캔_PDF").mkdir(parents=True, exist_ok=True)
        (targets["design_src"] / "규격서_원본투입함").mkdir(parents=True, exist_ok=True)
        (targets["design_src"] / "추출후보_검수대기").mkdir(parents=True, exist_ok=True)
        for sub in ("DIAG", "UI", "CERT"):
            (targets["auto_images"] / sub).mkdir(parents=True, exist_ok=True)

    return targets


def ensure_workspace_subdirs(workspace_dir: Optional[Union[str, Path]] = None) -> Path:
    """
    app.py 호환용 헬퍼:
    데이터 워크스페이스(OxH_Studio_Data) 내 필수 하위 폴더들을 자동 생성하고 Path를 반환합니다.
    """
    w_dir = Path(workspace_dir).expanduser().resolve() if workspace_dir else get_workspace_dir()
    get_target_dirs(workspace_dir=w_dir, ensure_exists=True)
    return w_dir


def is_subpath(child_path: Union[str, Path], parent_path: Union[str, Path]) -> bool:
    """
    app.py 파일 다운로드/실행 보안 검증용 헬퍼:
    child_path가 parent_path 내부 하위 경로인지 안전하게 판별합니다.
    """
    try:
        c = Path(child_path).resolve()
        p = Path(parent_path).resolve()
        c.relative_to(p)
        return True
    except Exception:
        return False


def find_master_db_file(
    master_dir: Optional[Union[str, Path]] = None,
    preferred_name: str = "제안서_자동화_마스터_DB_v4.xlsx",
) -> Path:
    """
    기존 스크립트 호환용 헬퍼:
    00_마스터DB_및_템플릿 폴더에서 지정된 마스터 DB 엑셀을 찾고,
    파일명이 버전업되었을 경우 '*마스터_DB*.xlsx' 중 최신 수정본을 자동 반환합니다.
    ※ 환경변수 OXH_MASTER_DB_FILE이 실제 파일을 가리키면 그 파일을 최우선 반환합니다
      (DB에서 생성한 빌드용 스냅샷 엑셀을 build_proposal.py 무수정으로 읽히기 위한 장치).
    """
    env_file = os.environ.get("OXH_MASTER_DB_FILE", "").strip()
    if env_file and Path(env_file).expanduser().is_file():
        return Path(env_file).expanduser().resolve()

    m_dir = Path(master_dir) if master_dir else get_target_dirs()["master_db"]
    exact = m_dir / preferred_name
    if exact.is_file():
        return exact

    if m_dir.is_dir():
        candidates = sorted(
            [
                f for f in m_dir.glob("*.xlsx")
                if not f.name.startswith("~$") and ("마스터_DB" in f.name or "Master_DB" in f.name)
            ],
            key=lambda f: f.stat().st_mtime,
            reverse=True,
        )
        if candidates:
            return candidates[0]

        any_xlsx = sorted(
            [f for f in m_dir.glob("*.xlsx") if not f.name.startswith("~$")],
            key=lambda f: f.stat().st_mtime,
            reverse=True,
        )
        if any_xlsx:
            return any_xlsx[0]

    return exact


def safe_rel_display(target_path: Union[str, Path], base_dir: Optional[Union[str, Path]] = None) -> str:
    """콘솔/UI 안내용 상대경로 문자열 안전 반환"""
    tp = Path(target_path)
    bd = Path(base_dir) if base_dir else get_workspace_dir()
    try:
        return tp.resolve().relative_to(bd.resolve()).as_posix()
    except Exception:
        try:
            return tp.relative_to(bd).as_posix()
        except Exception:
            return str(tp)


def _docstring_line_set(source: str) -> set:
    """모듈/함수/클래스 독스트링 줄 번호 집합 반환 (스캔 노이즈 제외용)"""
    doc_lines = set()
    try:
        tree = ast.parse(source)
        for node in ast.walk(tree):
            if isinstance(node, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                if node.body and isinstance(node.body[0], ast.Expr):
                    val = node.body[0].value
                    if isinstance(val, ast.Constant) and isinstance(val.value, str):
                        for ln in range(node.body[0].lineno, getattr(node.body[0], "end_lineno", node.body[0].lineno) + 1):
                            doc_lines.add(ln)
    except Exception:
        pass
    return doc_lines


def scan_hardcoded_paths(code_dir: Optional[Path] = None, include_messages: bool = False) -> List[Tuple[Path, int, str]]:
    """
    코드 저장소 내 모든 .py 파일을 검사해 아직 workspace_resolver(get_target_dirs)로 치환되지 않은
    레거시 하드코딩 경로 코드라인을 반환합니다.
    (기본값: 독스트링 및 단순 사용자 안내용 print/raise 메시지는 제외)
    """
    c_dir = code_dir or get_code_dir()
    self_path = Path(__file__).resolve()
    combined_regex = re.compile("|".join(LEGACY_PATH_PATTERNS), re.IGNORECASE)
    msg_only_prefixes = ("print(", "raise ", "problem =", "note.append(", "write_lines(")
    findings: List[Tuple[Path, int, str]] = []

    for py_file in sorted(c_dir.rglob("*.py")):
        if py_file.resolve() == self_path:
            continue
        if any(part.startswith(".") or part in {"venv", ".venv", "__pycache__", "build", "dist"} for part in py_file.parts):
            continue
        try:
            src_text = py_file.read_text(encoding="utf-8", errors="replace")
            lines = src_text.splitlines()
        except Exception:
            continue

        doc_lines = set() if include_messages else _docstring_line_set(src_text)

        for lineno, line in enumerate(lines, start=1):
            if lineno in doc_lines:
                continue
            stripped = line.strip()
            if stripped.startswith("#"):
                continue
            if not include_messages and stripped.startswith(msg_only_prefixes):
                continue
            if combined_regex.search(line):
                findings.append((py_file.relative_to(c_dir), lineno, stripped))

    return findings


def print_diagnostics(init_folders: bool = False, run_scan: bool = True) -> None:
    dirs = get_target_dirs(ensure_exists=init_folders)
    print("=" * 68)
    print(f" OxH Studio Workspace Resolver ({MODULE_VERSION}) — 경로 진단 리포트")
    print("=" * 68)
    print(f" [CONFIG]  source          : {_LAST_CONFIG_STATUS.get('source') or '-'}")
    print(f" [CONFIG]  status          : {_LAST_CONFIG_STATUS.get('message') or '-'}")
    print("-" * 68)
    for key, p in dirs.items():
        status = "[OK]     " if p.exists() else "[MISSING]"
        print(f" {status} {key:<15} : {p}")

    if run_scan:
        print("-" * 68)
        hits = scan_hardcoded_paths(dirs["code_root"])
        if not hits:
            print(" [CLEAN] 코드 내 레거시 하드코딩 경로가 발견되지 않았습니다.")
        else:
            print(f" [CHECK] 하드코딩 의심 경로 총 {len(hits)}곳 발견 (치환 대상):")
            for rel_path, lineno, code_line in hits:
                print(f"   - {rel_path}:{lineno}  ->  {code_line[:90]}")
    print("=" * 68)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="OxH Studio 경로 해석 진단 도구")
    parser.add_argument("--init", action="store_true", help="누락된 데이터/프롬프트 폴더 구조를 자동 생성합니다.")
    parser.add_argument("--no-scan", action="store_true", help="하드코딩 경로 스캔을 생략합니다.")
    args = parser.parse_args()
    print_diagnostics(init_folders=args.init, run_scan=not args.no_scan)
