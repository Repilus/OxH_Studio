# OxH Studio (OH-Studio) 운영 가이드 (v0.2)

> **Engineered by odt.** | 제안·사전규격 인텔리전스 및 보안 컴플라이언스 파이프라인

---

## 1. 전체 워크플로우 한눈에 보기 (0 ~ 10번 탭)

OxH Studio는 **0~9번 제안서·사전규격 자동화 워크플로우**와 **10번 보안 컴플라이언스 DB**로 구성됩니다.

* **0. 제안 스튜디오 홈:** 초기 세팅 체크리스트, 레이아웃 8종 안내, 운영가이드 보기, 작업 폴더 바로가기
* **1. 기능 ID DB 관리:** 마스터 `[기능_DB]` 등록·수정·삭제 및 자동 채번·축약 본문 생성
* **2. UI 이미지 자산 편입:** 기능 ID별 미리보기 확인 및 `UI` / `CERT` / `DIAG` 이미지 편입
* **3. 표준 도식 변환:** `.pptx` 원본 업로드 및 도식 PNG 추출·단건 확인
* **4. 투입 인력:** 마스터 `[인력_DB]` 프로필 및 수행경력 표 편집
* **5. 사업 실적:** 마스터 `[실적_DB]` 조건별 필터링, 상단 강조 핀 고정 및 엑셀(`.xlsx`) 추출
* **6. RFI · 사전규격 3단계 검토:** 검토 조건 체크 및 프롬프트 복사 → AI 결과 붙여넣기·후보 선택·리스크 확인 → 회신용 엑셀(`.xlsx`) 출력
* **7. RFP 3단계 분석 & 반영:** 1·2·3단계 프롬프트 복사 및 AI 결과(`신규기능_등록`, `RFP_요구사항`, `스토리보드_생성`) 마스터 DB 반영
* **8. 제안서 자동 생성:** `[사업_기본설정]` 저장 및 `[스토리보드_생성]` 기반 제안서(`.pptx`) 빌드
* **9. 제출 전 최종 무결성 검사:** 생성·수정된 `.pptx` 파일의 누락·오류 점검
* **10. 보안 컴플라이언스 DB:** 6대 도메인 및 8대 제품군(`망간자료전송`, `CDS`, `일방향(OW)`, `패스워드관리`, `시스템접근제어`, `DB접근제어`, `SSL 가시화`, `SSL VPN`) + `공통·인증·제도` 필터 검색, 원문·출처 복사, 노션용 `.md` 내보내기, 로컬 PDF 색인 실행

---

## 2. SW 코드 / 데이터 워크스페이스 2단 분리 구조

코드 저장소와 대용량 업무·컴플라이언스 데이터를 분리하여 Git 관리 부담을 줄이고 환경 이관을 쉽게 합니다.

### [A] SW 엔진 폴더 (`OxH_Studio`) — Git 관리 대상
* 핵심 실행 파일: `app.py`, `Launcher.py`, `workspace_resolver.py`, `compliance_manager.py`
* 도메인 서비스 계층 (`core/`): SQLite 연결·마이그레이션(`core/db.py`, `core/migrations/`), CRUD·동기화·다중 프로젝트·건강도·내보내기(`core/services/`), 저장 시점 검증기(`core/validators/`)
* 경로 설정 파일: `workspace_config.json` (Git 관리 · 기본 `../OxH_Studio_Data`를 코드 폴더 기준으로 자동 연결). PC별로 다른 드라이브/경로를 쓰려면 같은 형식의 `workspace_config.local.json`을 만들면 우선 적용됩니다(Git 제외). 우선순위: 환경변수 `OXH_WORKSPACE_DIR` → `workspace_config.local.json` → `workspace_config.json` → 형제 폴더 `OxH_Studio_Data`
* `scripts/`: 제안서 빌드·검증 스크립트, `build_compliance_index.py`, `export_ref_excel.py`, `apply_sgnew_triage.py` 등 실행 스크립트
* `web_ui/`: 대시보드 화면 (`index.html`, `style.css`, `app.js`, `sync_project_ui.js`, `inline_ui_*.js`, `vendor/xlsx.full.min.js` 로컬 번들 — 인터넷 연결 없이 동작)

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

---

## 4. 배포 및 빌드 참고 (`PyInstaller` / GitHub Releases)

* `Launcher.py`를 기준으로 폴더형(`--onedir`) 패키지로 빌드한 뒤, 생성된 실행 폴더 안에 `web_ui/`(vendor 포함), `scripts/`, `prompts/`, `compliance_manager.py`, `workspace_config.json`을 함께 포함해 `.zip`으로 압축하면 다른 PC에서도 파이썬 설치 없이 실행할 수 있습니다.
* 빌드 시 아이콘을 적용하려면 `oxh_pp_icon_v0.2.ico` 파일을 루트에 두고 `--icon="oxh_pp_icon_v0.2.ico"` 옵션을 지정합니다.
* 배포 버전은 GitHub 저장소의 **Releases** 기능을 통해 `.zip` 파일 형태로 관리합니다.
