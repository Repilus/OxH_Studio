# OxH Studio — 다중 PC 연속 작업 핸드오프 (HANDOFF)

> **최종 업데이트**: 2026-12-06 16:00 (KST)  
> **브랜치**: `main` (로컬 커밋 완료 — GitHub Desktop에서 Push 후 집 PC에서 Pull)  
> **현재 DB 스키마 버전**: `oxh.db` v6 (`0006_mcp_staging.sql`)

---

## 1. 지금까지 완료된 단계 (Git 커밋 기준)

| 단계 | 커밋 | 핵심 완료 내용 |
| :--- | :--- | :--- |
| **Phase 0** | `af1deec` | 경로 설정 안정화(`workspace_config.json`), SheetJS 로컬 번들, 모듈명 고정, AI 추출기 단일화 |
| **Phase 1a–1b** | `a657769` | `oxh.db`(SQLite SSoT) 구축, 웹 UI DB 전환, 자동 스냅샷 PPT 빌드, SG-NEW 74건 판정표 반영 |
| **Phase 1c** | `d4251b4` | `[📊 엑셀 일괄편집]` 왕복 동기화(즉시 반영 + 위험 6종 격리 + 1클릭 되돌리기), 다중 사업 전환·Override·승격 |
| **Phase 1d** | `5c9e6b5` | 인증·컴플라이언스 SQLite 통합, 자산 건강도 진단, 순수 `openpyxl` 실적 추출(`pandas` 제거), `db_manager.py` 은퇴 |
| **Phase 2a** | `0df1e1d` | 결정론적 RFP 1차 판단 및 4중 근거 연결 엔진(`rfp_judge_service.py`), 외부 동의어/독소조항 룰북(`rules/`), 6번 탭 통합 |
| **Phase 2b** | `b0eedc0` | 역량 축 기반 경쟁사 비교 매트릭스(`competitor_service.py`), 6개월 노후화 경고, **로컬 AI(Gemma 등) 호환 규격서 추출 프롬프트 + TSV/마크다운 표 일괄 붙여넣기** |
| **Phase 2c** | `0829df5` | 무의존성 로컬 MCP 서버(`mcp_server.py`, 도구 8종), 2-루트 자가 설정 UI 및 `mcp_staging` 초안 검수함, **상단바 슬림화(`🛠️ 도구 ▾` 통합 드롭다운)** |

---

## 2. 반드시 유지해야 할 프로젝트 원칙 & 제약

- **한국어 규칙**: 모든 설명·문서·UI 안내 문구는 비개발자 실무자가 바로 이해할 수 있는 쉬운 한국어로 작성.
- **2-루트 완전 독립성**: MCP가 없는 환경에서는 기본 **루트 1(채팅창 복사/붙여넣기)**로 100% 동작, 로컬 MCP는 선택형 **루트 2**.
- **데이터 정합성 보호**: MCP 쓰기 도구는 `mcp_staging` 테이블에만 적재 후 실무자 승인 시 반영. `제안서_자동화_마스터_DB_v4.xlsx`는 스냅샷/일괄편집 서식 템플릿이므로 삭제 금지.
- **UI 원칙**: 새 사이드바 탭을 늘리지 않고 기존 탭 또는 상단바 `🛠️ 도구 ▾` 드롭다운 모달로 통합.
- **Git 정책**: 에이전트는 로컬 커밋까지만 수행하며, 원격 Push는 사용자가 GitHub Desktop으로 직접 진행.

---

## 3. 집 PC에서 바로 이어서 할 작업 (Next Steps)

1. **환경 동기화 확인**:
   - GitHub Desktop에서 `OxH_Studio` Pull (`main` 최신 커밋 반영).
   - `OxH_Studio` 옆에 `OxH_Studio_Data`가 있다면 별도 설정 없이 바로 연결됨(경로가 다르면 `workspace_config.local.json`으로 지정).
   - 서버 실행: `python app.py` (또는 `Launcher.py`) → 브라우저 `http://127.0.0.1:8000` 접속.
2. **집 로컬 Gemma 실전 테스트 (추천 1순위)**:
   - 상단바 `[🛠️ 도구 ▾]` → `[⚔️ 경쟁사 비교]` → `[② 경쟁사 · 비교항목 관리]`에서 경쟁사 1곳 등록 후, **`[📋 규격서 추출 프롬프트 복사]`** → 집 로컬 Gemma에 경쟁사 규격서/메모 붙여넣기 → 결과 표를 **`[🔍 미리보기 검증]` → `[✅ 일괄 저장]`** 테스트.
   - (선택) LM Studio 등 MCP 지원 클라이언트에 `[🛠️ 도구 ▾]` → `[🔌 AI · MCP 설정]`의 JSON을 붙여넣어 `[🩺 로컬 MCP 자가 점검]` 및 `stage_competitor_points` → `[② AI 초안 검수함]` 승인 흐름 테스트.
3. **우리 DB 정합성 정비 (추천 2순위)**:
   - `[🛠️ 도구 ▾]` → `[🩺 자산 건강도]`에서 현재 남아 있는 정비 항목 정리:
     - 인증서 만료일 미입력 3건 (`CERT_CC_EAL4` 등)
     - 제품 미연결 실적 4건
     - 축약본 미검수 106건 (`[📊 엑셀 일괄편집]`으로 내려받아 일괄 정비 가능)
4. **다음 개발 단계 (Phase 3 — 준비되면 착수)**:
   - **PPT 디자인 및 시각적 고도화** (레이아웃 추천, 컴포넌트 개선, 시각 검증 등) — 시작 전 계획서부터 협의.

---

## 4. 빠른 상태 확인 명령어 (PowerShell)

```powershell
# 전체 단위 테스트 실행
Set-Location C:\Dev\OxH_Studio; python -m unittest discover -s tests -v

# 로컬 MCP 서버 자가 점검
python -c "import sys; sys.path.insert(0, r'C:\Dev\OxH_Studio'); from core.services import mcp_service; print(mcp_service.run_mcp_self_test())"
```
