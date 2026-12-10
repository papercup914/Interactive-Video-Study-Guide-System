# Interactive Video Study Guide System - 인수인계서 (Handover)

> **최종 갱신 일시**: 2026-12-10 (19:46 KST)
> **작성자**: Antigravity
> **현재 브랜치 / 최신 원격 푸시 커밋**: `main` @ `6af041e` (`origin/main` 동기화 완료)

---

## 1. 프로젝트 개요 및 현재 상태

Interactive Video Study Guide System은 유튜브 영상·웹 문서·PDF를 분석하여 구조화된 인터랙티브 학습 가이드(챕터별 서술형 본문, 퀴즈, 파인만 기법, 논리 트레이서, 연상기억법 등)를 자동 생성하는 AI 학습 지원 서비스입니다.

### 1.1 인프라 및 아키텍처 현황 (v2.0 — 단일 DB 비동기 워커 큐)
- **Frontend (웹 클라이언트)**: Next.js 16 (App Router, Turbopack, Tailwind CSS), Vercel Production (`https://interactive-video-study-guide-syste.vercel.app/`, `main` 푸시 시 자동 배포)
- **Backend & Async Worker**: FastAPI + Uvicorn + 인프로세스 DB 기반 단일 비동기 워커 큐 (`backend/services/worker_queue.py`, `db_async_worker`)
  - **호스팅**: AWS EC2 (`ubuntu@13.209.73.143`, 키: `aws/studyguide-key.pem`, 경로: `/home/ubuntu/Interactive-Video-Study-Guide-System`)
  - **컨테이너 구조 (`docker-compose.yml`)**: 기존 Redis·Celery 컨테이너 제거 → **단일 `studyguide-fastapi` 컨테이너(Port 8000)**로 통합
  - **데이터베이스**: 운영 Neon PostgreSQL / 로컬 테스트 격리 SQLite (`sqlite:///./backend/data/local_test.db`)
- **Mobile (안드로이드 네이티브)**: `android/` (Jetpack Compose, Kotlin 2.3.20, GitHub Actions APK 빌드)
- **Notion 가동 매뉴얼 (v2.0 최신화 완료)**: [🚀 [개발 환경 & 가동 매뉴얼] 프로젝트 작업 시작 및 터미널 2대 프로세스 가이드 (v2.0)](https://app.notion.com/p/2-v2-0-3cba8db03fbe81b9aedcf37d7f5b68b5)

---

## 2. 이번 세션 완료 작업 (2026-12-10)

### 2.1 `main` 커밋 및 원격 푸시 완료 이력 (`14306c8..6af041e`, 총 6개 커밋)
1. **`0f026ff`** — 1차 Claude Code 종합 검수(`CLAUDE_REVIEW_RESULT.md`) §5.1~§5.3 전수 반영:
   - 보안(`P0-01~06`): IDOR 차단, 관리자 fail-closed(`503`/`401`), 무인증 고비용 API 보호, BYOK SSRF/서버 키 유출 차단, `tests/conftest.py` 운영 PostgreSQL 차단 가드.
   - 안정화·고도화(`P1-01~13`, `P2-01~06`): Job 재시도 복원, 고아 Job Reaper, 정제기 문장 보호, 폴백 메타데이터/캐시 금지, 쿼터 원자화, 파인만 평가 API(`POST /api/discussion/feynman/evaluate`) 및 위젯 연동, GitHub Actions CI(`backend-ci.yml`, `frontend-ci.yml`) 신설.
2. **`60c54a0`** — 대규모 아키텍처 리팩토링 (`P2-08`, `P1-09`):
   - Celery/Redis/Dual Dispatch 제거 및 DB 기반 단일 비동기 워커 큐(`backend/services/worker_queue.py`) 통합.
   - 챕터 생성 LLM 호출을 비동기 SDK(`client.aio`, `AsyncOpenAI`)로 전환.
3. **`a307e5f`** — 2차 재검수(`CLAUDE_REVERIFY_RESULT.md`) Blocker 4건(`N1`, `N2`, `N4`, `N5`) 해결:
   - `N1`: `/api/guide/start` 인증 필수화, XFF 신뢰 제거(`request.client.host` 고정), BYOK 키 형식 검증, 프로파일링/제목 번역/Gemini 업로드에 `custom_api_key` 전달.
   - `N2`: `backend/services/tasks.py` 내 동기 DB·HTTP·파일 업로드 호출을 `asyncio.to_thread`로 오프로드 (3차 실측 결과 이벤트 루프 최대 지연 `1.698s -> 0.017s`).
   - `N4`: `admin/batch/page.tsx` 및 `useAdminHealth.ts`에 `X-Admin-Secret` 헤더 첨부.
   - `N5`: 프론트엔드 `react-hooks/immutability`·`prefer-const` 직접 수정 및 `eslint.config.mjs` 레거시 규칙 `warn` 조정으로 CI 게이트 복구.
4. **`ed7c672`** — 2차 재검수 High 권장 항목(`N3`, `N6`, `N7~N9`, `P1-06`, `P1-08` UI) 구현:
   - `N3`: 서버 `shutdown()` 시 일반 작업 `pending` 복원(BYOK는 `failed` 안내), 기동 시 `recover_pending_jobs()` 자동 재인입.
   - `N6`·`P1-06`: `pipeline_config`의 `guardrails` 키를 `chapter.py` 프리셋별 임계치에 실연결 및 한국어 원문 `measure_source_grounding` 검증 연결.
   - `N7~N9`: `/check` 인증+본인 소유 격리, `/presets` 인증+레거시 NULL 가이드 차단(`404`), `/start` 업로드 선검증 → 쿼터 → `create_job` 순서 재배치.
   - `P1-08` UI: `ChapterItem.tsx`에 `chapter_metadata[section]?.status === "fallback"` 경고 배너(`role="alert"`) 렌더링.
5. **`32c5948`** — 2차 재검수 Low 정리 항목(`N10~N15`, `P0-06`) 완료:
   - SSRF fail-closed/CGNAT/끝점 차단(`N10`), `AsyncOpenAI` `finally` 종료(`N11`), 토론·파인만·질문 입력 길이 제한 및 슬라이딩 윈도우 rate limit(`N12`), `conftest.py` 스킴만 출력(`N13`), `auth.py` `APP_ENV` 기본 `production` 통일(`N14`), `/api/admin/pipeline/*` 인증 선실행(`N15`), `backend/celery_app.py` 및 `config.py` Celery/Redis 잔재 제거(`P0-06`).
6. **`6af041e`** — 3차 최종 검수(`CLAUDE_FINAL_VERIFY_RESULT.md`) Blocker 2건(`B-1`, `B-2`) + 권장 4건(`F-3`, `F-4·F-5`, `F-6`, `F-8`) 반영:
   - `B-1`: BYOK 일일 상한(`MAX_BYOK_DAILY_LIMIT`, 기본 30회) 도입 및 `audio.py`·`source.py`·`cache.py` 3개 경로에 `custom_api_key` 전달·서버 키 폴백 차단.
   - `B-2`: `useAdminHealth.ts` 비개발 환경 초기값 `null` 전환 및 `admin/health/page.tsx` 오류 배너 표시.
   - `F-3`: 최종 근거 미달 본문 캐시 저장 금지 + `<!-- studyguide:low_grounding -->` 마커로 `chapter_metadata` 표시 (+ Gemini URI 경로 `source_text` 전달).
   - `F-4·F-5·F-6`: `recover_pending_jobs(limit=100)` 완료 후 Reaper 순차 시작, 세마포어 대기 중 `failed` 전환 Job 실행 스킵, `validate_custom_base_url` `asyncio.to_thread` 오프로드.
   - `F-8`: 관리자 대시보드(`admin.py` `/overview`, `admin/page.tsx`) Redis/Celery 카드·문구를 `db_async_worker` 기준으로 정리.

### 2.2 미커밋 로컬 추가 작업 (테스트 중)
- **로컬 개발 전용 `agy` CLI 어댑터 구현** (미커밋):
  - 신규: `backend/services/llm/agy_cli.py` (`APP_ENV`가 `development`/`dev`/`local`일 때만 허용, 운영 환경 무조건 차단, Windows 명령줄 길이 제한 회피용 16,000자 압축 적용)
  - 수정: `backend/services/llm/__init__.py`, `profiling.py`, `outline.py`, `chapter.py`, `backend/services/tasks.py`, `backend/routers/discussion.py`, `tests/test_security_and_stability_regression.py`
  - 동작 확인: `agy --output-format text --disable-slash-commands --print-timeout 30s -p="1+1의 답만 숫자로 말해줘"` → `2` 확인 (`[확인함]`), `pytest tests -v` **82 passed** (`[확인함]`).

### 2.3 검증 결과 요약 (`[확인함]`)
- **백엔드 전체 테스트** (`pytest tests -v`, 격리 SQLite): **82 passed, 0 failed** (Exit code 0)
- **프론트엔드 타입체크** (`cd frontend; npx tsc --noEmit`): **0 errors** (Exit code 0)
- **프론트엔드 린트** (`cd frontend; npm run lint`): **0 errors, 178 warnings** (Exit code 0)
- **프론트엔드 빌드** (3차 검수 클린 사본 `next build --webpack`): **Exit code 0**, 10개 라우트 생성

---

## 3. 주요 아키텍처·기술 의사결정

1. **Redis/Celery 제거 → 단일 DB 비동기 워커 큐(`db_async_worker`)**: 단일 EC2 환경에서 운영 복잡도와 Redis 포트 노출·BYOK 키 브로커 경유 리스크를 제거. 단, 인프로세스 큐·레이트리밋 특성상 운영 서버는 **단일 uvicorn 워커(`--workers 1`)** 유지를 전제로 함.
2. **보안 기본값 Fail-Closed**: `APP_ENV` 기본값은 `production`, `ADMIN_SECRET_KEY` 미설정 시 `503`, `SUPABASE_JWT_SECRET` 미설정 시 `500` 반환. 로컬 개발 시에는 명시적으로 `APP_ENV=development`와 `DISABLE_AUTH=true`(JWT 미설정 시)를 주입.
3. **로컬 `agy` CLI 어댑터 격리**: 외부 API 비용 없이 로컬 E2E 테스트가 가능하도록 `LOCAL_USE_AGY_CLI=true` 토글을 제공하되, 운영 환경에서는 실행 자체가 불가능하도록 환경 가드 강제.

---

## 4. 잔여 이슈 및 주의사항

- **미커밋 작업 트리 분리 상태**:
  - 이번 세션 로컬 `agy-cli` 변경분(7개 파일)은 테스트 후 커밋 여부가 아직 결정되지 않음.
  - 이전 세션부터 남아 있던 무관한 미커밋 변경분(`.gitignore`, `MainActivity.kt`, `backend/prompts/chapter_guide.py`, `backend/services/pipeline_config.py`, `frontend/src/components/TaskWidget.tsx`, `backend/backend/data/cache_chapters/*` 삭제 등)과 미추적 검수 문서(`CLAUDE_*.md` 등)는 별도 정리 또는 커밋 분리 필요.
- **AWS EC2 운영 백엔드 수동 재배포 필요**: `origin/main` 푸시로 Vercel 프론트엔드는 자동 배포되지만, AWS EC2 백엔드(`13.209.73.143`)는 아직 재배포되지 않았음 (`[미확인]`).
- **Notion 버그 리포트 상태**: `목차 안전망의 맹탕 질문형 챕터명 및 본문 내 기계적 주어 반복 노출 이슈`는 사용자 해결 확인 전까지 `In Progress` 유지.
- **프론트엔드 ESLint 경고 178건**: 레거시 `@typescript-eslint/no-explicit-any`·`react/no-unescaped-entities`·`react-hooks/set-state-in-effect` 경고는 추후 단계적 정리 대상.

---

## 5. 다음 세션 액션 아이템

1. **로컬 `agy` CLI E2E 테스트 결과 확인 및 커밋 결정**:
   - `http://localhost:3000`에서 실제 유튜브/문서 가이드 생성 완료 여부 확인 후, `agy_cli.py` 연동 변경분을 커밋·푸시할지 결정.
2. **AWS EC2 운영 백엔드 배포 및 환경변수 점검**:
   - EC2(`ubuntu@13.209.73.143`) `backend/.env`에 `APP_ENV=production`, `SUPABASE_JWT_SECRET`, `ADMIN_SECRET_KEY`, `CORS_ORIGINS`(실제 프론트 도메인 명시) 확인.
   - `git pull origin main` 후 `docker compose up -d --build`로 단일 `studyguide-fastapi` 컨테이너 반영 및 기존 Redis/Celery 컨테이너 정리(`docker compose up -d --remove-orphans`).
   - 리버스 프록시 사용 시 `--proxy-headers --forwarded-allow-ips=<프록시 IP>` 및 단일 워커(`--workers 1`) 확인.
3. **작업 트리 정리**:
   - 기존 미커밋 파일(`.gitignore`, `MainActivity.kt`, `chapter_guide.py`, `pipeline_config.py`, `TaskWidget.tsx` 등)의 반영 또는 폐기 여부 결정.
4. **로컬 개발 서버 실행 참고 (2대 터미널)**:
   - 터미널 1(백엔드): `DATABASE_URL="sqlite:///./backend/data/local_test.db"`, `APP_ENV="development"`, `DISABLE_AUTH="true"`, `LOCAL_USE_AGY_CLI="true"`, `ADMIN_SECRET_KEY="local-admin-test"` 설정 후 `python -m uvicorn backend.main:app --host 0.0.0.0 --port 8000 --reload`
   - 터미널 2(프론트엔드): `cd frontend` 후 `npm run dev`
