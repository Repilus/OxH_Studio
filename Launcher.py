import os
import sys
import runpy
import socket
import threading
import webbrowser
import time
import multiprocessing
from pathlib import Path

# PyInstaller 패키징 시 외부 scripts/ 전용 라이브러리가 누락되지 않도록 참조 유지
if os.environ.get("_PYI_BUNDLE_DEPS") == "1":
    import openpyxl
    import pptx
    import PIL
    from PIL import Image
    import lxml
    from lxml import etree
    import win32com.client
    import pythoncom
    import pywintypes
    import zipfile
    import csv
    import pypdf
    import compliance_manager
    import mcp_server
    from core.services import migration_service, triage_service


def _run_external_script(script_path_str: str, script_args: list[str]) -> int:
    if sys.stdout is not None and hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace", line_buffering=True)
    if sys.stderr is not None and hasattr(sys.stderr, "reconfigure"):
        sys.stderr.reconfigure(encoding="utf-8", errors="replace", line_buffering=True)

    script_path = Path(os.path.abspath(script_path_str))
    if not script_path.exists():
        print(f"[ERROR] 스크립트 파일을 찾을 수 없습니다: {script_path}", flush=True)
        return 1

    base_dir = (
        Path(os.path.abspath(sys.executable)).parent
        if getattr(sys, "frozen", False)
        else Path(os.path.abspath(__file__)).parent
    )
    for p in (str(base_dir), str(script_path.parent)):
        if p not in sys.path:
            sys.path.insert(0, p)

    sys.argv = [str(script_path)] + script_args
    try:
        runpy.run_path(str(script_path), run_name="__main__")
        return 0
    except SystemExit as e:
        if e.code is None:
            return 0
        return e.code if isinstance(e.code, int) else 1
    except Exception:
        import traceback
        traceback.print_exc()
        return 1


def is_port_in_use(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        return s.connect_ex(("127.0.0.1", port)) == 0


if __name__ == "__main__":
    multiprocessing.freeze_support()

    # 로컬 MCP 서버(stdio) 대리 실행 모드 (배너 출력 없이 즉시 JSON-RPC 루프 진입)
    if len(sys.argv) >= 2 and sys.argv[1] == "--mcp":
        if sys.stdin is not None and hasattr(sys.stdin, "reconfigure"):
            sys.stdin.reconfigure(encoding="utf-8", errors="replace")
        if sys.stdout is not None and hasattr(sys.stdout, "reconfigure"):
            sys.stdout.reconfigure(encoding="utf-8", errors="replace", line_buffering=True)
        if sys.stderr is not None and hasattr(sys.stderr, "reconfigure"):
            sys.stderr.reconfigure(encoding="utf-8", errors="replace", line_buffering=True)
        import mcp_server
        mcp_server.main()
        sys.exit(0)

    # 웹 UI에서 호출한 외부 추출기 스크립트 대리 실행 모드
    if len(sys.argv) >= 3 and sys.argv[1] == "--run-script":
        exit_code = _run_external_script(sys.argv[2], sys.argv[3:])
        sys.exit(exit_code)

    import uvicorn
    from app import app

    from workspace_resolver import get_code_dir, get_workspace_dir
    _c_dir = get_code_dir()
    _w_dir = get_workspace_dir(_c_dir)
    PORT = int(os.environ.get("OXH_PORT", "8000") or "8000")
    URL = f"http://127.0.0.1:{PORT}"
    print("=" * 70, flush=True)
    print("  OxH Studio (OH-Studio)  |  Engineered by odt.  [분리구조 v0.4]", flush=True)
    print(f"  • SW 코드 경로        : {_c_dir}", flush=True)
    print(f"  • 데이터 워크스페이스 : {_w_dir}", flush=True)
    print(f"  • 웹 주소             : {URL}", flush=True)
    print("  • 종료 방법           : 이 창을 닫으면 OxH Studio 서버가 종료됩니다.", flush=True)
    print("=" * 70, flush=True)

    # 이미 실행 중이면 중복 서버 구동 없이 브라우저 탭만 오픈
    if is_port_in_use(PORT):
        if os.environ.get("OXH_NO_BROWSER") != "1":
            webbrowser.open(URL)
        sys.exit(0)

    def open_browser():
        time.sleep(1.0)
        webbrowser.open(URL)

    if os.environ.get("OXH_NO_BROWSER") != "1":
        threading.Thread(target=open_browser, daemon=True).start()

    # --noconsole 환경에서 stdout이 None일 때 발생하는 uvicorn 로거 충돌 방지
    uvicorn.run(app, host="127.0.0.1", port=PORT, log_config=None)