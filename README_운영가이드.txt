================================================================================
 [OxH Studio / OH-Studio] 제안·사전규격 인텔리전스 파이프라인 — 운영 가이드 (v0.1)
 Engineered by odt.
================================================================================

0. 최초 1회 환경 확인
  • 필수 설치 : '00_최초설치.bat' 실행 (또는 가상환경 패키지 설치)
  • 필수 글꼴 : Pretendard, Jost 글꼴을 PC에 설치해야 인쇄·화면 줄바꿈이 템플릿과 일치합니다.

1. SW 코드 / 데이터 워크스페이스 2단 분리 구조
  [A] SW 엔진 폴더 (Git 관리 대상) — 예: G:\내 드라이브\97.Proposal\OxH_Studio\
    • app.py / Launcher.py / db_manager.py / workspace_resolver.py
    • workspace_config.json : 데이터 폴더 경로 설정 (기본 ../OxH_Studio_Data 자동 연결)
    • scripts/              : 파이프라인 실행 스크립트 7종
    • web_ui/               : 대시보드 UI (0~9번 워크플로우)

  [B] 데이터 워크스페이스 (Git 제외 · 로컬/드라이브 보관) — 예: G:\내 드라이브\97.Proposal\OxH_Studio_Data\
    • 00_마스터DB_및_템플릿 : 제안서_자동화_마스터_DB_v4.xlsx, 가로/세로 A4 템플릿
    • 01_디자인원본_보관소   : 표준도식_마스터_원본.pptx, UI 원본, 추출후보_검수대기/
    • 02_자동삽입용_이미지   : DIAG / UI / CERT 하위 {Asset_Code}.png
    • 99_구버전_백업        : 교체 이미지 및 마스터 DB 자동 백업
    • Output_생성결과물      : 생성된 제안서(.pptx), AI 추출본(.xlsx), 검증보고서(.txt)

2. 운영 원칙
  • 다른 PC로 옮기더라도 OxH_Studio 옆에 OxH_Studio_Data가 나란히 있으면 설정 수정 없이 즉시 연결됩니다.
  • 데이터 폴더만 다른 드라이브에 둘 경우 workspace_config.local.json을 만들어 경로를 지정할 수 있습니다.
