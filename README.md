# OxH Studio (OH-Studio) 운영 가이드 (v0.2)

> **Engineered by odt.** | 제안·사전규격 인텔리전스 및 보안 컴플라이언스 파이프라인

## 🚀 일반 사용자 빠른 시작 (무설치 포터블 버전 · Python 설치 불필요)

개발 환경이나 Python을 따로 설치할 필요 없이 **Windows에서 바로 실행**할 수 있습니다.

1. 이 저장소 우측의 **[Releases]** 메뉴에서 최신 `OxH_Studio_Portable_*.zip` 파일을 다운로드합니다.
2. 원하는 폴더에 압축을 푼 뒤, 폴더 안의 **`OxH_Studio.exe`**를 더블클릭합니다.
3. 잠시 후 웹 브라우저(`http://127.0.0.1:8000`)가 자동으로 열립니다. 종료할 때는 함께 열린 상태 창을 닫아 주세요.
4. 데이터 폴더(`OxH_Studio_Data`)는 `OxH_Studio` 폴더 옆(같은 상위 폴더)에 두면 자동 연결되며, 없으면 최초 실행 시 빈 데이터 폴더가 자동 생성됩니다.

*(소스코드를 직접 내려받아 개발 모드로 실행할 경우 아래 3번 절차를 참고하세요.)*

---

## 1. 전체 워크플로우 한눈에 보기 (0 ~ 10번 탭)

OxH Studio는 **0~9번 제안서·사전규격 자동화 워크플로우**와 **10번 보안 컴플라이언스 DB**로 구성됩니다.

* **0. 제안 스튜디오 홈:** 초기 세팅 체크리스트, 레이아웃 8종 안내, 운영가이드 보기, 작업 폴더 바로가기
* **1. 기능 ID DB 관리:** 마스터 `[기능_DB]` 등록·수정·삭제 및 자동 채번·축약 본문 생성
* **2. UI 이미지 자산 편입:** 기능 ID별 미리보기 확인 및 `UI` / `CERT` / `DIAG` 이미지 편입
* **3. 표준 도식 변환:** `.pptx` 원본 업로드 및 도식 PNG 추출·단건 확인
* **4. 투입 인력:** 마스터 `[인력_DB]` 프로필 및 수행경력 표 편집
* **5. 사업 실적:** 마스터 `[실적_DB]` 조건별 필터링, 상단 강조 핀 고정 및 엑셀(`.xlsx`) 추출
* **6. RFI · 사전규격 3단계 검토:** `[⚡ 로컬 1차 판단 실행 (AI 없이)]`으로 4중 근거(기능·컴플라이언스·인증만료·실적) 자동 매칭 및 독소조항 탐지 → 모호·위험 건만 AI 보완 복사 → 회신용 엑셀(`.xlsx`) 출력
* **상단바 핵심 도구 (슬림화 구성):** `작업 사업` 전환 / `+ 새 사업` · **`[🛠️ 도구 ▾]`** 통합 드롭다운(`엑셀 일괄편집` · `경쟁사 비교` · `자산 건강도` · `AI·MCP 설정`) · `[📦 결과물]` · `[💡 가이드]`
* **7. RFP 3단계 분석 & 반영:** 1·2·3단계 프롬프트 복사 및 AI 결과(`신규기능_등록`, `RFP_요구사항`, `스토리보드_생성`) 마스터 DB 반영
* **8. 제안서 자동 생성:** `[사업_기본설정]` 저장 및 `[스토리보드_생성]` 기반 제안서(`.pptx`) 빌드
* **9. 제출 전 최종 무결성 검사:** 생성·수정된 `.pptx` 파일의 누락·오류 점검
* **10. 보안 컴플라이언스 DB:** 6대 도메인 및 8대 제품군(`망간자료전송`, `CDS`, `일방향(OW)`, `패스워드관리`, `시스템접근제어`, `DB접근제어`, `SSL 가시화`, `SSL VPN`) + `공통·인증·제도` 필터 검색, 원문·출처 복사, 노션용 `.md` 내보내기, 로컬 PDF 색인 실행

---

## 2. SW 코드 / 데이터 워크스페이스 2단 분리 구조

코드 저장소와 대용량 업무·컴플라이언스 데이터를 분리하여 Git 관리 부담을 줄이고 환경 이관을 쉽게 합니다.

### [A] SW 엔진 폴더 (`OxH_Studio`) — Git 관리 대상
* 핵심 실행 파일: `app.py`, `mcp_server.py`(선택형 로컬 MCP 서버 · 외부 패키지 무의존), `Launcher.py`, `workspace_resolver.py`, `compliance_manager.py`
* 도메인 서비스 계층 (`core/`): SQLite 연결·마이그레이션(`core/db.py`, `core/migrations/`), CRUD·동기화·다중 프로젝트·건강도·내보내기(`core/services/`), 저장 시점 검증기(`core/validators/`)
* 경로 설정 파일: `workspace_config.json` (Git 관리 · 기본 `../OxH_Studio_Data`를 코드 폴더 기준으로 자동 연결). PC별로 다른 드라이브/경로를 쓰려면 같은 형식의 `workspace_config.local.json`을 만들면 우선 적용됩니다(Git 제외). 우선순위: 환경변수 `OXH_WORKSPACE_DIR` → `workspace_config.local.json` → `workspace_config.json` → 형제 폴더 `OxH_Studio_Data`
* `scripts/`: 제안서 빌드·검증 스크립트, `build_compliance_index.py`, `export_ref_excel.py`, `apply_sgnew_triage.py` 등 실행 스크립트
* `web_ui/`: 대시보드 화면 (`index.html`, `style.css`, `app.js`, `sync_project_ui.js`, `rfp_judge_ui.js`, `competitor_ui.js`, `mcp_ui.js`, `inline_ui_*.js`, `vendor/xlsx.full.min.js` 로컬 번들 — 인터넷 연결 없이 동작)
* `rules/`: 코드 수정 없이 실무자가 직접 편집 가능한 RFP 동의어 사전(`rfp_synonyms.json`) 및 독소조항 룰북(`rfp_risk_rules.json`)

### [B] 데이터 워크스페이스 (`OxH_Studio_Data`) — Git 제외 · 로컬 보관
* `00_마스터DB_및_템플릿`: **`oxh.db` (SQLite 단일 진실 원천 — 공용 자산·프로젝트·인증·컴플라이언스 통합)**, 읽기 전용 마스터 엑셀 보관본, 가로·세로 A4 템플릿
* `projects/`: 입찰 사업별 원본·편집용 엑셀·결과물 보관 폴더 (`{PRJ-YYYY-NNN}_{사업명}/`)
* `01_디자인원본_보관소`: 표준 도식 원본(`.pptx`), UI 원본, 추출후보 검수대기 폴더
* `02_자동삽입용_이미지`: `DIAG` / `UI` / `CERT` 하위 `{Asset_Code}.png` 자산
* `04_컴플라이언스_원본`: 컴플라이언스 원본 PDF 및 `compliance_master_v0.1.json` DB 저장소
* `99_구버전_백업`: 교체 이미지 및 마스터 DB 백업본
* `Output_생성결과물`: 생성된 제안서(`.pptx`), AI 추출본(`.xlsx`), 검증보고서(`.txt`) 등 결과물

---

## 3. 최초 1회 환경 세팅 및 운영 원칙

1. **필수 패키지 및 글꼴 설치:** 최초 설치 배치 파일(`00_최초설치.bat`) 또는 `pip install -r requirements.txt`로 필수 패키지를 설치하고, `Pretendard`, `Jost` 글꼴을 준비합니다. 규격서 `.docx`/`.pdf` 표 추출, 고속 PDF 색인(`pymupdf`), 레거시 실적 추출 CLI(`pandas`)가 필요하면 `pip install -r requirements-optional.txt`를 추가로 실행합니다.
2. **로컬 DB 기반 운영 및 엑셀 일괄편집:** 모든 데이터는 `00_마스터DB_및_템플릿/oxh.db`(SQLite)에 저장되므로 엑셀 파일 잠금 오류 없이 바로 저장·빌드할 수 있습니다. 수십 건 이상을 엑셀에서 한 번에 고치거나 공유용 파일이 필요할 때만 상단바 `[📊 엑셀 일괄편집]`을 사용합니다.
3. **입찰 사업 분리 (`+ 새 사업`):** 새 입찰 건이 들어오면 상단바 `[+ 새 사업]`으로 사업 코드를 생성해 작업합니다. 기존 사업의 RFP·스토리보드는 그대로 보관되며 회사 공용 자산(기능·인력·실적)은 공유됩니다.
4. **폴더 나란히 배치:** 다른 PC로 옮기더라도 `OxH_Studio` 폴더 옆에 `OxH_Studio_Data` 폴더가 나란히 있으면 별도 경로 수정 없이 바로 연결됩니다.
5. **10번 컴플라이언스 DB 활용:** `04_컴플라이언스_원본` 폴더에 원본 PDF를 두고 10번 탭에서 `[⚡ 로컬 PDF 전수 색인 ▶]`을 실행하면 조항 원문과 한 줄 출처가 색인되며, 검색·복사 및 노션용 `.md` 내보내기를 사용할 수 있습니다.
6. **로컬 AI(Gemma 등)를 활용한 경쟁사 DB 일괄 투입:** 상단바 `[🛠️ 도구 ▾]` → `[⚔️ 경쟁사 비교]` → `[② 경쟁사 · 비교항목 관리]`에서 경쟁사를 등록한 뒤, `📥 AI·엑셀 일괄 붙여넣기` 패널의 `[📋 규격서 추출 프롬프트 복사]`를 눌러 로컬 Gemma(또는 사용 중인 AI)에 경쟁사 규격서·BMT 메모를 붙여넣어 표를 생성합니다. 결과를 붙여넣고 `[🔍 미리보기 검증]` → `[✅ 검증 통과 건 일괄 저장]`을 누르면 마크다운 표(`|...|`)·TSV 모두 자동 인식되며, 오류 행은 걸러내고 정상 행만 안전하게 저장됩니다.
7. **2-루트 AI·로컬 MCP 연동 (선택 사항):** MCP가 없는 환경에서는 기본 **루트 1(채팅창 복사/붙여넣기)**로 모든 기능을 그대로 사용합니다. 추후 집 PC나 사내 PC에서 LM Studio(로컬 Gemma)·Claude Desktop·Cursor·Antigravity 등에 직접 연결하고 싶을 때만 상단바 `[🛠️ 도구 ▾]` → `[🔌 AI · MCP 설정]`에서 `[🩺 로컬 MCP 자가 점검]` 후 자동 생성된 JSON 설정을 복사해 연결하세요. MCP 쓰기 도구는 마스터 DB에 직접 쓰지 않고 `[② AI 초안 검수함]`에 격리되어 실무자 승인 후 반영됩니다.

---

## 4. 무설치 포터블 배포 및 빌드 (`PyInstaller` / GitHub Releases)

* **원클릭 로컬 빌드:** `Setup/01. 포터블_EXE_빌드.bat`을 더블클릭하거나 PowerShell에서 `.\Setup\build_portable.ps1 -Version "v0.4"`를 실행하면 `dist/OxH_Studio/` 실행 폴더와 배포용 `dist/OxH_Studio_Portable_*.zip` 파일이 자동 생성됩니다.
* **자동 포함 항목:** `Setup/OxH_Studio.spec` 및 빌드 스크립트가 `OxH_Studio.exe`, `core/migrations/`, `web_ui/`(vendor 포함), `scripts/`, `rules/`, `prompts/`, `mcp_server.py`, `workspace_config.json`, `README.md`, `_사용방법_먼저읽어주세요.txt`를 일괄 패키징합니다.
* **아이콘 적용:** 루트(또는 `Setup/`)에 `oxh_pp_icon_v0.2.ico` 파일을 두면 빌드 시 자동으로 아이콘이 적용됩니다.
* **GitHub Releases 자동 배포:** `.github/workflows/release-portable.yml`이 포함되어 있어 `v0.4.0` 같은 버전 태그를 푸시(또는 Actions 탭에서 수동 실행)하면 Windows 환경에서 포터블 `.zip`이 자동 빌드되어 Releases에 업로드됩니다.
