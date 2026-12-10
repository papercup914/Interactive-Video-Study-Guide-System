# Interactive Video Study Guide System - 인수인계서 (Handover)

> **최종 갱신 일시**: 2026-12-10 (22:31 KST)
> **작성자**: Antigravity
> **현재 브랜치 / 최신 원격 푸시 커밋**: `main` @ `4614354` (`origin/main` 동기화 완료, 본 문서 커밋 예정)

---

## 1. 프로젝트 개요 및 현재 상태

Interactive Video Study Guide System은 유튜브 영상·웹 문서·PDF를 분석하여 구조화된 인터랙티브 학습 가이드(챕터별 서술형 본문, 퀴즈, 파인만 기법, 논리 트레이서, 연상기억법 등)를 자동 생성하는 AI 학습 지원 서비스입니다.

### 1.1 인프라 및 운영 배포 현황 (v2.0 — 단일 DB 비동기 워커 큐)
- **Frontend (웹 클라이언트)**: Next.js 16 (App Router, Turbopack, Tailwind CSS), Vercel Production (`https://interactive-video-study-guide-syste.vercel.app/`, `main` 푸시 시 자동 배포, `7d11dea` 반영 완료)
- **Backend & Async Worker**: FastAPI + Uvicorn + 인프로세스 DB 기반 단일 비동기 워커 큐 (`backend/services/worker_queue.py`, `db_async_worker`)
  - **호스팅**: AWS EC2 (`ubuntu@13.209.73.143`, 키: `aws/studyguide-key.pem`, 경로: `/home/ubuntu/Interactive-Video-Study-Guide-System`)
  - **EC2 배포 상태 (`[확인함]`)**: `2b3456d` 기준 배포 완료. 구 `studyguide-redis`(6379 노출) 및 `studyguide-celery` 컨테이너 제거 완료, **단일 `studyguide-fastapi` 컨테이너(Port 8000)** 실행 중.
  - **운영 인증·보안 검증 (`[확인함]`)**: EC2 `backend/.env`에 `SUPABASE_JWT_SECRET`, `ADMIN_SECRET_KEY`, `CORS_ORIGINS=https://interactive-video-study-guide-syste.vercel.app` 반영 완료. `/health` `200 OK`, 무인증 `/api/auth/me` `401`, 무인증 `/api/admin/overview` `401` 확인.
  - **데이터베이스**: 운영 Neon PostgreSQL / 로컬 테스트 격리 SQLite (`sqlite:///./backend/data/local_test.db`)
- **인증 (Supabase)**: 프로젝트 `npktklmwbnnaaroyxuvu` (일시중지 상태에서 `Restore project`로 `Healthy` 복구 완료 + `.github/workflows/supabase-keep-alive.yml` 3일 주기 Keep-Alive 적용 및 실행 검증 완료)
- **Mobile (안드로이드 네이티브)**: `android/` (Jetpack Compose, Kotlin 2.3.20, GitHub Actions APK 빌드)
- **Notion 가동 매뉴얼 (v2.0)**: [🚀 [개발 환경 & 가동 매뉴얼] 프로젝트 작업 시작 및 터미널 2대 프로세스 가이드 (v2.0)](https://app.notion.com/p/2-v2-0-3cba8db03fbe81b9aedcf37d7f5b68b5)

---

## 2. 이번 세션 완료 작업 (2026-12-10)

### 2.1 `main` 커밋 및 원격 푸시 완료 이력 (`6af041e..4614354`)
1. **`e75bfea`** — 작업 트리 정리 및 미커밋 개선분 반영:
   - `.gitignore`에 `.compass/` 및 로컬 임시/검수 산출물(`.archive/`, `handover_master/`, `CLAUDE_*.md`, `NOTION_FINAL_STATUS.txt`, 사업계획서·UI 콘셉트 파일, 미사용 프로토타입 `backend/app/`, `backend/tests/`) 등록.
   - `MainActivity.kt`(`MIXED_CONTENT_COMPATIBILITY_MODE` 및 네트워크/HTTP 오류 토스트), `backend/prompts/chapter_guide.py`(기계적 3인칭 메타 주어 금지 정책), `backend/services/pipeline_config.py`(`localization` 설정), `frontend/src/components/TaskWidget.tsx`(4단계 진행률·챕터 표시·실패 원인 UI), 레거시 추적 캐시 5개 삭제 반영.
2. **`2b3456d`** — 로컬 개발 전용 `agy` CLI 어댑터 결함 수정 및 커밋:
   - Windows `uvicorn --reload`(`SelectorEventLoop`)에서 `asyncio.create_subprocess_exec`가 `NotImplementedError`를 발생시켜 챕터 9/9가 전부 폴백되던 결함 발견 및 재현.
   - `backend/services/llm/agy_cli.py`: `NotImplementedError` 발생 시 `asyncio.to_thread(call_agy_cli, ...)` 자동 폴백 및 `subprocess.TimeoutExpired` 예외 처리 추가.
   - `tests/test_security_and_stability_regression.py`: `NotImplementedError` 폴백 회귀 테스트 추가.
   - **브라우저 자동화 E2E 검증 (`[확인함]`)**: `http://localhost:3000`에서 `https://fastapi.tiangolo.com/` 가이드 생성 완료(`job_34d20dc5c67d40299a03ce0202fa22f7`, 소요 561초, **19/19 챕터**, 총 171,181자, **폴백 0건**, **근거 미달 0건**, **메타 주어 0건**).
3. **`7d11dea`** — Vercel Edge Middleware `504 MIDDLEWARE_INVOCATION_TIMEOUT` 수정:
   - `frontend/src/utils/supabase/middleware.ts`: `/api/*`, `/admin/*`, 정적 리소스를 Supabase 조회 전 조기 반환(early return)으로 이동하고, `supabase.auth.getUser()` 및 내부 `fetch`에 4초 타임아웃 가드 추가.
4. **`4614354`** — Supabase 무료 플랜 자동 일시중지 방지용 Keep-Alive GitHub Actions 워크플로우 추가 (`[확인함]`):
   - `.github/workflows/supabase-keep-alive.yml` 생성: 3일마다 `03:17 UTC`(`12:17 KST`) 자동 실행 + `workflow_dispatch` 수동 실행, `permissions: {}`, 시크릿 누락·`https://` 스킴 사전 검증, `curl --retry 2` 적용.
   - GitHub Repository Secrets(`SUPABASE_URL`, `SUPABASE_ANON_KEY`) 등록(`gh secret set --body`).
   - **GitHub Actions 수동 실행 검증 (`[확인함]`)**: `https://github.com/papercup914/Interactive-Video-Study-Guide-System/actions/runs/48555882376` (`keep-alive` 3초 소요, Exit code 0, `Auth health HTTP status: 200`, `PostgREST probe HTTP status: 404` / `PGRST205`).

### 2.2 AWS EC2 운영 배포 및 Supabase 복구 (`[확인함]`)
- EC2 `backend/.env`에 누락되어 있던 `SUPABASE_JWT_SECRET`, `ADMIN_SECRET_KEY` 추가 및 `CORS_ORIGINS`를 Vercel 프로덕션 도메인으로 제한.
- EC2에서 `git pull origin main`(`2b3456d`) 후 `docker compose up -d --build --remove-orphans` 실행 → 구 `studyguide-redis`, `studyguide-celery` 제거 및 단일 `studyguide-fastapi` 컨테이너 정상 기동.
- 일시중지(Paused)되어 `ERR_NAME_NOT_RESOLVED`를 유발하던 Supabase 무료 플랜 프로젝트(`npktklmwbnnaaroyxuvu`)를 `Restore project`로 복구 완료.

### 2.3 검증 결과 요약 (`[확인함]`)
- **백엔드 전체 테스트** (`pytest tests -q`, 격리 SQLite): **82 passed, 0 failed** (Exit code 0)
- **프론트엔드 타입체크** (`cd frontend; npx tsc --noEmit`): **0 errors** (Exit code 0)
- **미들웨어 린트** (`cd frontend; npx eslint src/utils/supabase/middleware.ts`): **0 errors, 0 warnings** (Exit code 0)
- **운영 EC2 검증**: `/health` `200 OK`, `/api/auth/me`(무인증) `401`, `/api/admin/overview`(무인증) `401`
- **Supabase Keep-Alive 워크플로우**: `yaml.safe_load` 통과 + GitHub Actions `workflow_dispatch` Run `48555882376` 성공 (`Auth=200`, `PostgREST=404`, Exit code 0)

---

## 3. 주요 아키텍처·기술 의사결정

1. **Windows `SelectorEventLoop` 호환 비동기 `agy` CLI 폴백**: `async_call_agy_cli`가 `create_subprocess_exec` 미지원 루프에서 `NotImplementedError`를 만나면 `asyncio.to_thread(call_agy_cli, ...)`로 자동 전환하여 Linux/macOS 비동기 취소와 Windows `--reload` 개발 환경을 모두 지원.
2. **Vercel Edge Middleware 타임아웃 방어**: 외부 인증 서버(Supabase) 지연이나 무료 플랜 일시중지 시에도 Edge Middleware가 504로 중단되지 않도록 4초 하드 타임아웃 및 `/api/*`·`/admin/*` 조기 통과 적용.
3. **운영 Fail-Closed 배포 원칙**: EC2 배포 전 `backend/.env` 필수 시크릿(`SUPABASE_JWT_SECRET`, `ADMIN_SECRET_KEY`) 누락을 사전 차단 후 배포하여 무중단·정상 인증 전환 완료.
4. **Supabase `sb_publishable_` 키 기반 Keep-Alive 이중 프로브**: `sb_publishable_...` 키로 `/rest/v1/` 루트 OpenAPI 스키마 조회 시 `HTTP 401`이 반환되는 특성을 로컬 실측으로 확인하여, `/auth/v1/health`(`200`) + `/rest/v1/_keepalive_probe?select=1`(`200` 또는 인증 통과 후 스키마 캐시 조회 응답인 `404`/`PGRST205` 허용) 이중 프로브 방식 채택.

---

## 4. 잔여 이슈 및 주의사항

- **가이드 뷰어 UI 경미한 이슈 2건 (`[확인함]`, E2E 스크린샷에서 관찰)**:
  1. 본문 리스트 항목 내 인라인 코드(`` `async`/`await` ``, `` `422 Unprocessable Entity` `` 등)가 코드 스팬으로 렌더링되지 않고 백틱 문자가 그대로 노출되는 경우 존재.
  2. 좁은 뷰포트(약 `705×956px`)에서 가상 스크롤러(`[data-testid="virtuoso-scroller"]`) 영역이 접혀 본문이 비어 보이는 레이아웃 이슈 (데스크톱 `1280×900`에서는 정상 표시).
- **Supabase 무료 플랜 Keep-Alive 장기 운영 주의**: 3일 주기 Keep-Alive 워크플로우를 적용했으나, GitHub Actions 정책상 레포지토리에 60일간 커밋이 없으면 스케줄 워크플로우가 자동 비활성화되므로 장기 미개발 시 Actions 탭에서 재활성화 필요.
- **프론트엔드 레거시 경고**: Next.js 16 `middleware` → `proxy` 파일 컨벤션 deprecation 경고 및 레거시 ESLint 경고 178건은 추후 단계적 정리 대상.
- **Notion 버그 리포트 상태**: `목차 안전망의 맹탕 질문형 챕터명 및 본문 내 기계적 주어 반복 노출 이슈`는 운영 실사용 확인 후 `Resolved` 전환 여부 결정.

---

## 5. 다음 세션 액션 아이템

1. **가이드 뷰어 UI 2건 개선**:
   - 본문 리스트 항목 내 인라인 백틱 코드 스팬 렌더링 점검/수정.
   - 좁은 뷰포트(`705×956px` 등 태블릿/모바일 폭)에서 `virtuoso-scroller` 높이/레이아웃 접힘 수정.
2. **실운영 사이트 최종 사용성 확인**:
   - `https://interactive-video-study-guide-syste.vercel.app/`에서 Google 로그인 후 실제 유튜브/문서 가이드 생성 및 히스토리·파인만 평가 동작 확인.
3. **선택 운영 편의화**:
   - EC2 백엔드도 최신 커밋과 맞추고 싶을 경우(현재 백엔드 코드는 `2b3456d`와 동일) 추후 백엔드 수정 시 함께 배포.
4. **로컬 개발 서버 실행 참고 (2대 터미널)**:
   - 터미널 1(백엔드): `DATABASE_URL="sqlite:///./backend/data/local_test.db"`, `APP_ENV="development"`, `DISABLE_AUTH="true"`, `LOCAL_USE_AGY_CLI="true"`, `ADMIN_SECRET_KEY="local-admin-test"` 설정 후 `python -m uvicorn backend.main:app --host 0.0.0.0 --port 8000 --reload`
   - 터미널 2(프론트엔드): `cd frontend` 후 `npm run dev`
