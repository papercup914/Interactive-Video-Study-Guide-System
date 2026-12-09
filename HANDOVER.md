# Interactive Video Study Guide System - 인수인계서 (Handover)

> **최종 갱신 일시**: 2026-12-10 (05:22 KST)  
> **작성자**: Antigravity (AI Pair Programming Assistant)  
> **문서 목적**: 다음 세션 작업자 및 사용자를 위한 프로젝트 현황, 아키텍처, 최근 해결된 버그 히스토리 및 운영 배포 인수인계

---

## 1. 프로젝트 개요 및 배포 아키텍처

Interactive Video Study Guide System은 유튜브 영상 또는 웹 문서를 분석하여, 구조화된 인터랙티브 학습 가이드(챕터별 서술형 본문, 퀴즈, 파인만 기법, 논리 트레이서, 연상기억법 등)를 자동 생성하는 AI 학습 지원 서비스입니다.

### 1.1 인프라 및 클라이언트 구성
* **Frontend (웹 클라이언트)**:
  * **호스팅**: Vercel Production
  * **프레임워크**: Next.js 16 (App Router, Turbopack, Tailwind CSS)
  * **도메인**: `https://interactive-video-study-guide-syste.vercel.app/`
  * **저장소 브랜치**: `main` (푸시 시 Vercel 자동 빌드 및 배포)
* **Mobile (안드로이드 네이티브 클라이언트)**:
  * **프로젝트 위치**: `android/`
  * **프레임워크**: Jetpack Compose, Kotlin 2.3.20, Android SDK 36 (`minSdk 24`)
  * **CI/CD 파이프라인**: GitHub Actions (`.github/workflows/android-build.yml`)
  * **생성 아티팩트**: `app-debug.apk` (약 11.9 MB)
  * **로컬 보관 위치**: `apk_output/studyguide-debug-apk/app-debug.apk`
* **Backend & Worker (AI 파이프라인)**:
  * **호스팅**: AWS EC2 (`ubuntu@13.209.73.143`)
  * **접속 키**: 프로젝트 루트 `aws/studyguide-key.pem`
  * **작업 디렉토리**: `/home/ubuntu/Interactive-Video-Study-Guide-System`
  * **컨테이너 아키텍처 (Docker Compose)**:
    * `studyguide-fastapi`: REST API 서버 (Port 8000)
    * `studyguide-celery`: 비동기 AI 파이프라인 워커 (Celery worker, 영상 다운로드/전사/목차/챕터 생성)
    * `studyguide-redis`: 메시지 브로커 및 캐시 (Port 6379)
  * **데이터베이스**: Neon Tech 클라우드 PostgreSQL (`ep-divine-frost-axkzt83r...aws.neon.tech/neondb`)

---

## 2. 최근 주요 작업 및 버그 픽스 히스토리

### 2.11 [종합 보안·안정화·고도화] Claude 검수 보고서(`CLAUDE_REVIEW_RESULT.md`) §5.1 ~ §5.3 전수 반영 (2026-12-10)
* **배경**: 중립적 검수 의뢰서(`CLAUDE_REVIEW_BRIEF.md`)를 기반으로 Claude Code 종합 검수(`CLAUDE_REVIEW_RESULT.md`, P0 6건 / P1 13건 / P2 8건, 동적 검증 V1~V14)를 수행하고, 도출된 로드맵(§5.1 즉시 조치, §5.2 단기 안정화, §5.3 중기 고도화)을 순차 반영.
* **§5.1 즉시 조치 (보안·데이터 무결성·장애 해소)**:
  1. **테스트 DB 격리 가드 (`P0-05`)**: `tests/conftest.py` 신설. `pytest` 수집 전 임시 SQLite로 `DATABASE_URL`을 선점하고, 외부 `postgres://`·`postgresql://` 감지 시 즉시 `pytest.exit` 차단 확인 (Exit code 4).
  2. **관리자 인증 fail-closed (`P0-02`)**: `backend/routers/admin.py`, `frontend/src/app/admin/layout.tsx`, `frontend/src/utils/supabase/middleware.ts`에서 하드코딩 기본 패스코드 및 프론트 로컬 폴백 비교 제거. `ADMIN_SECRET_KEY` 미설정 시 `503` 반환, `hmac.compare_digest` 적용.
  3. **무인증 고비용 API 및 시크릿 유출 차단 (`P0-03`)**: `/api/admin/health`, `/api/admin/batch/*`에 `Depends(check_admin_secret)` 적용. 요청 본문의 임의 `remote_url`/`sync_key` 무시(`sync_service.py`에서 서버 `PROD_BACKEND_URL`만 허용). `/api/discussion/chat`, `/api/guide/ask`에 `Depends(get_current_user)` 적용.
  4. **BYOK 서버 키 유출 및 SSRF 차단 (`P0-04`)**: `backend/services/llm/clients.py`에 `validate_custom_base_url()` 신설 및 `guide.py` `/start` 사전 검증 적용. `custom_api_key` 없는 `custom_base_url` 단독 입력 차단(`400`), `https` 강제 및 `localhost`·사설/루프백/링크로컬 IP 대역 차단.
  5. **가이드·Job IDOR 차단 (`P0-01`)**: `guide.py`(`/status`, `/result`, `PUT /update`, `DELETE`, `POST /cancel`)에 `Depends(get_current_user)` 및 소유자 검증(불일치 시 `404`) 적용. 익명 `/history` 빈 배열 반환, 로그인 시 본인 소유만 조회.
  6. **Redis 외부 포트 비공개 및 문구 정정 (`P0-06`)**: `docker-compose.yml`에서 Redis `6379:6379` 포트 바인딩 제거 및 `--requirepass` 적용. `frontend/src/app/page.tsx` BYOK 보안 안내 문구 사실에 맞게 수정.
  7. **누락 임포트 및 예외 처리 (`P1-01`, `P1-02`)**: `backend/services/tasks.py`에 `import traceback` 추가 및 `fail_job` 이중 보호. `backend/routers/guide.py`에 `get_study_guide` 상단 임포트 추가 및 `/presets` 오류 시 `500` 반환.
* **§5.2 단기 안정화 (동시성·품질·프론트 연동·CI)**:
  1. **Job 재시도 정상화 (`P1-03`)**: `Job.request_payload`(BYOK 키 제외) 및 생성 시점 `url` 영속화. `retry_job()`에서 URL 검증을 상태 변경보다 선행(`ValueError` → `400`, `failed` 유지), 원 프리셋 복원 및 공용 `dispatch_guide_job()` 사용.
  2. **고아 Job Reaper 및 폴링 상한 (`P1-04`)**: `Job.updated_at` heartbeat 갱신 및 `main.py` 백그라운드 `reap_stale_jobs(15)` 주기 실행. `TaskContext.tsx`에 최대 15분 / 연속 오류 15회 폴링 상한 추가.
  3. **이벤트 루프 블로킹 해소 (`P1-05`)**: `discussion.py` 동기 Gemini 호출 `asyncio.to_thread` 전환, Celery 워커 생존 상태 10초 TTL 캐시, `/check` DB 조회 비동기화, `/admin/overview` `def` 전환.
  4. **정제기 문장 보호 (`P1-07`)**: `validators.py` `sanitize_chapter_narrative()`의 인사말·예고 문장 정제를 한 문장 단위(`[^.!?\n]*`)로 제한하고 문단 첫머리 주어 절단(구 5단계) 제거.
  5. **폴백 메타데이터 및 캐시 금지 (`P1-08`)**: 휴리스틱/합성 폴백 챕터 및 휴리스틱 목차의 디스크 캐시 저장 금지. `StudyGuide.chapter_metadata`에 챕터별 `status: "ok" | "fallback"` 저장.
  6. **쿼터 원자화 및 fail-safe (`P1-11`)**: `check_and_increment_quota`를 조건부 `UPDATE(count < max)` + 스레드 락으로 원자화(동시 10요청 시 3건만 허용), 익명 버킷 IP 단위 분리(`anon:<ip>`), `AppSettings.app_env` 기본값 `"production"` 적용.
  7. **프론트 공통 `apiFetch()` (`P1-13`)**: `frontend/src/lib/apiClient.ts` 신설로 모든 `/api/guide/*`·`/api/discussion/*` 호출에 Supabase Bearer 토큰 일괄 첨부, `MDXDiscussion.tsx` 상대 경로 `/api/discussion/chat` 전환.
  8. **GitHub Actions CI 추가 (`P2-06`)**: `.github/workflows/backend-ci.yml`(`pytest tests`) 및 `.github/workflows/frontend-ci.yml`(`tsc --noEmit`, `eslint`, `next build`) 신설.
* **§5.3 중기 고도화 (평가·근거·정리)**:
  1. **반복률 검사 및 근거 중첩률 (`P1-06`)**: `validators.py`에 저엔트로피·반복 텍스트 거부 로직 및 `measure_source_grounding()` 추가.
  2. **공식 챕터 타임스탬프 슬라이싱 (`P2-04`)**: `chapter.py`에 `slice_transcript_by_timestamps()` 신설, `tasks.py`에서 `[start_time, next_start_time)` 구간 전달.
  3. **캐시 키 버전화 (`P2-03`)**: 챕터/목차 캐시 키에 `PROMPT_VERSION("v2.1")`, 활성 모델, `raw_title`, 페르소나 반영.
  4. **문서 입력 모드 명세 확정 (`P1-10`)**: `tasks.py`에서 PDF/웹 문서 입력 시 `"문서 원본 번역"` 강제 전환 제거(명시 선택 시에만 번역 모드).
  5. **설정 실연결 및 헬스 실집계 (`P1-12`)**: `pipeline_config`의 `min_chars`·`min_narrative_chars`를 챕터 검증에 연결, `/api/admin/health`에서 `is_mock` 및 목업 수치 제거 후 실제 DB 집계·최근 실패 로그 반환으로 전환.
  6. **파인만 평가 API 및 위젯 연동 (`P1-13`)**: `POST /api/discussion/feynman/evaluate` 신설(Gemini JSON 스키마 `FeynmanVerdict`) 및 `MDXFeynman.tsx` 실제 API 연동·구조화 피드백 렌더링.
  7. **업로드 보안·에러 정제·죽은 코드 정리 (`P2-01`, `P2-02`, `P2-05`)**: 업로드 허용 확장자(`.pdf`, `.txt`, `.md`)·20MB 상한·UUID 파일명 및 `tasks.py` `finally` 임시 파일 삭제, `/status` 에러 첫 줄 요약만 반환, `last_error.txt` 제거, JWT 오류 상세 비노출, 죽은 파일 `backend/services/llm.py` 삭제, 루트 임시 파일 38개 `.archive/cleanup_20261210/` 이동, `.pyc` 8개 Git 추적 해제.
* **검증 결과 (`[확인함]`)**:
  * 백엔드 전체 테스트 (`pytest tests -v`, 격리 SQLite): **69 passed, 0 failed** (Exit code 0, 신규 [test_security_and_stability_regression.py](file:///i:/Interactive%20Video%20Study%20Guide%20System/tests/test_security_and_stability_regression.py) 18건 포함).
  * PostgreSQL 차단 가드 (`DATABASE_URL="postgresql://..." pytest tests -q`): 즉시 차단 종료 확인 (Exit code 4).
  * 프론트엔드 타입 검사 (`cd frontend && npx tsc --noEmit`): **에러 0건** (Exit code 0).

### 2.9 [개선] 가이드 생성 플로팅 위젯 내 완료 소요 시간 표시 기능 추가
* **배경 및 요구사항**: 사용자가 가이드 생성이 완료된 후 최종적으로 얼마의 시간이 소요되었는지 직관적으로 인지할 수 있도록 위젯 개선.
* **구현 내용**:
  1. **백엔드 (`backend/routers/guide.py`)**:
     - `GET /api/guide/status/{job_id}` 호출 시 작업이 완료(`completed`)된 경우 DB의 실제 생성 시간(`generation_time_sec`)을 함께 반환하도록 보강.
  2. **프론트엔드 Context (`TaskContext.tsx`)**:
     - `generationTimeSec` 상태를 신설하여 폴링 완료 시 서버 실측치 또는 클라이언트 경과 시간(`elapsedSeconds`)을 유지하도록 확장.
  3. **플로팅 위젯 UI (`TaskWidget.tsx`)**:
     - **한국어 시간 변환기 (`formatDurationKorean`)** 신설 (예: `1분 35초`, `48초`).
     - **헤더 배지**: 완료 시 에메랄드 뱃지로 `[Clock] 1분 35초 소요` 표시.
     - **접힌 서브텍스트**: `총 1분 35초 소요 · 학습 가이드 완성` 표시.
     - **펼친 뷰 (Expanded)**: 상단에 `학습 가이드 생성 완료 (총 1분 35초 소요)` 축하 요약 카드 렌더링 및 4단계 스텝 목록 우측에 완료 시간 표시.
  4. **검증**: `npm run build` 프로덕션 빌드 100% 무결점 통과 완료.

### 2.8 [P0 버그 픽스] 로컬 환경 무료 쿼터 3회 차단(429) 및 백엔드 미반영 해결
* **문제**: 로컬 테스트 환경(`localhost:3000`)에서 가이드 생성 시 `"⚠️ 생성 한도 초과: 오늘 무료 생성 한도(3회)를 모두 소진하셨습니다"` 알림창이 발생하며 생성이 차단됨.
* **원인**:
  1. 백엔드 프로세스가 5시간 전(17:51)에 구버전으로 시작된 상태에서 메모리에 상주(`PID 25792 / 17516`), `--reload` 미적용으로 인해 신규 로컬 쿼터 무제한 해제 로직(`backend/routers/guide.py`)이 로드되지 않았음.
  2. 구버전 백엔드가 `/api/guide/quota` 및 `/api/guide/start` 호출 시 Neon PostgreSQL의 일일 사용량(3회)을 그대로 검사하여 `HTTP 429` 반환.
* **해결**:
  1. 구버전 백엔드 프로세스 완전 종료 후 `python -m uvicorn backend.main:app --host 0.0.0.0 --port 8000 --reload`로 백엔드 최신 리로드 기동.
  2. 로컬 개발 환경(`APP_ENV=development`)에서 `/api/guide/quota` 조회 시 `{ used: 0, max: 9999, remaining: 9999, is_unlimited: true }` 반환 및 `/api/guide/start` 요청 시 쿼터 차단 없이 무제한 즉시 생성 확인.
  3. 실시간 4단계 프로그레스 체크리스트 및 챕터별 세부 진행률(`progress_detail`)이 정상 파이프라인으로 전송되는 것 최종 검증.

### 2.5 [P0 버그 픽스] 로컬 환경 Celery 워커 미구동 시 가이드 생성 무한 정체(`pending`) 해결 (자동 감지 Dual Dispatch)
* **문제**: 로컬 테스트 환경에서 개발자가 FastAPI 백엔드(`uvicorn`)만 실행하고 Celery Worker를 실행하지 않은 경우, `start_guide_generation`이 작업을 무조건 `celery_generate_guide_task.delay()`로만 발행하여 큐(Upstash Redis)에만 쌓이고 소비자가 없어 수 시간 동안 `pending`("진행 중..") 상태로 멈추는 치명적 이슈 발생.
* **해결**:
  1. `backend/routers/guide.py`: 활성 Celery Worker 존재 여부를 0.8초 타임아웃으로 빠른 핑/인스펙트 수행.
  2. Celery Worker가 온라인이면 기존대로 Celery 분산 처리.
  3. Worker가 오프라인이거나, 로컬 개발 환경(`APP_ENV=development`), 또는 Redis 연결 실패 시 **자동으로 `_run_guide_task_in_local_thread` (FastAPI 백그라운드 데몬 스레드)로 Fallback 실행**하도록 Dual Dispatch 아키텍처 구축.
  4. 개발자가 로컬에서 Celery Worker나 Redis를 띄우지 않고 `uvicorn` 단독 실행만으로도 즉시 1~2분 만에 가이드 생성이 완벽히 완료되도록 조치.
  5. 정체되었던 과거 Hung 잡(`job_a9d8c9331cfd4e8ca6e05090fd1bee99`) 정리 및 Notion 버그 리포트 등록 완료.

### 2.1 [공식 문서화] 유튜브 영상 기반 AI 학습 가이드 생성 파이프라인 & 프롬프트 총괄 명세서
* **내용**: 원활한 유지보수 및 확장을 위해, 원본 유튜브 영상을 학습 가이드로 생성하는 100% 모든 메커니즘, 관련된 17개 코드 파일 위치 및 역할, 모든 프롬프트 원문 전문, 5단계 자막 수집 및 장애 대응 안전망을 집대성하여 Notion 공식 문서로 발행.
* **Notion 페이지**: [시스템 아키텍처 명세서 바로가기](https://app.notion.com/p/AI-3daa8db03fbe81be8ac8e186fb21c874)

### 2.2 [P0 버그 픽스] Fallback 합성 가드레일 내 IT 편향 용어 완전 제거
* **문제**: LLM이 서술형 본문 없이 XML 태그나 원시 JSON으로 바로 시작했을 때 작동하는 보정 가드레일(`chapter.py:463-477`)에 `"시스템과 알고리즘"`, `"전체 아키텍처 관점"`, `"성능 최적화와 예외 처리 패턴"` 등 IT 편향 하드코딩 용어가 잔류하여, 인문/철학/비즈니스 영상 요약 시 문맥이 왜곡될 위험이 있었음.
* **해결**: `chapter.py` 내의 Fallback 템플릿을 모든 도메인에 부합하는 보편적 지적 탐구 서술문(`"본질과 맥락의 유기적 결합"`, `"현장의 실제 맥락과 조건에 유연하게 응용"`)으로 전면 개편.

### 2.3 [P0 고도화] 목차 및 챕터 생성 시 영상 원제(`raw_title` / `default_title`) 컨텍스트 주입
* **문제**:
  1. 공식 챕터 각색 및 스크립트 목차 생성 시 영상의 원본 제목이 프롬프트에 주입되지 않아, 공식 챕터명이 `Intro`, `Part 1` 등 추상적일 때 맥락을 살리지 못할 위험이 있었음.
  2. 챕터 본문 비동기 생성(`chapter.py`) 시에도 원본 영상 제목이 전달되지 않아 개별 챕터가 전체 대주제 맥락을 놓칠 수 있었음.
* **해결**:
  1. `outline.py:104-137`: 공식 챕터 각색 프롬프트 및 스크립트 기반 목차 생성 프롬프트에 `[영상 원본 제목/주제]: "{default_title}"` 컨텍스트를 명시적 주입.
  2. `tasks.py` ➡️ `chapter.py` ➡️ `backend/prompts/chapter_guide.py`: `raw_title` 매개변수를 신설하여 시스템 프롬프트 상단에 `[영상 전체 주제/제목]: "{raw_title}"`을 주입함으로써 모든 챕터가 영상의 대주제와 일관성을 유지하도록 개선.

### 2.4 [P1 품질 강화] 한국어 서술 검증 기준(`validate_chapter_narrative`) 대폭 강화
* **문제**: 기존 한글 150자 미만 검사 기준이 너무 관대하여, 본문의 대부분이 영문으로 작성되고 끝에 인사이트 박스 몇 줄만 한글인 경우에도 합격 처리될 위험이 존재.
* **해결**:
  1. 한글 최소 절대 글자 수를 150자 ➡️ **250자 미만 시 즉시 탈락**으로 상향.
  2. **한글/영문 알파벳 비율 검증 신설**: 본문에 영문 알파벳이 100자 이상 포함된 경우, **한글 비율이 40% 미만이면 즉시 탈락** 처리하고 100% 한국어 번역 에스컬레이션 재시도를 트리거하도록 강화 (`validators.py`).

### 2.5 비판적 코드 리뷰 검토 및 오판 규명 (Fact-Check)
* **캐시 정화 백그라운드 태스크 (`_bg_cache_cleanup`) 미구현 주장 해명**:
  * 리뷰어가 `main.py`를 확인하지 못해 미구현으로 추정하였으나, 실제 `main.py:54-70`의 `@app.on_event("startup")` 내에서 `clean_invalid_cached_chapters`와 `clean_invalid_cached_outlines`가 비동기 백그라운드 태스크로 완벽히 작동 중임을 확인.
* **에스컬레이션 프롬프트 3배 누적 팽창 주장 해명**:
  * 원본 불변 객체인 `base_system_prompt`에 당회차 `escalation`만 결합하므로 재시도가 발생해도 프롬프트가 3배로 불어나지 않음을 규명.

### 2.6 [P0 운영 배포] 관리자 대시보드(/admin) 활성화 및 EC2 백엔드 실시간 동기화
* **문제 증상**:
  1. 관리자 통합 대시보드(`https://interactive-video-study-guide-syste.vercel.app/admin`) 접속 시 404 발생.
  2. UI 진입 후 콘솔에서 `/api/admin/overview`, `/api/admin/jobs`, `/api/admin/guides` 404 에러 발생 및 PWA `manifest.json` 파싱 실패(Line 1 Syntax error) 발생.
* **원인 규명**:
  1. `frontend/src/app/admin/page.tsx` 및 `layout.tsx`가 로컬에만 존재하고 Untracked 상태여서 Vercel 배포 누락.
  2. EC2 인스턴스(`13.209.73.143`)에서 신규 추가된 `backend/routers/admin.py` 코드가 미반영되어 Docker 컨테이너가 이전 이미지로 기동 중이었음.
  3. `backend/routers/admin.py` 상단에 `Header`, `HTTPException`, `Depends`, `timezone`, `os` import 누락으로 인한 런타임 NameError.
  4. Supabase 미들웨어에서 `/manifest.json`이 미인증 사용자로 간주되어 `/login`으로 307 리다이렉트되어 HTML이 JSON 매니페스트로 전달됨.
* **해결 조치**:
  1. Git 추적 추가 및 커밋(`f62eb46`, `125f0c2`, `1f2b307`)을 통해 Vercel 및 EC2에 최신 코드 반영.
  2. EC2 SSH 원격 접속 후 `git pull origin main` 및 `./scripts/deploy_backend.sh` 실행하여 `studyguide-backend:latest` 재빌드 및 컨테이너 재가동 완료.
  3. `frontend/src/utils/supabase/middleware.ts`에 `manifest.json`, `favicon.ico`, `/icons/` 정적 자산 및 `/admin` 바이패스 추가.
  4. 실측 검증: `/api/admin/overview` 호출 시 Neon PostgreSQL(`connected`), Redis(`connected`), Celery(`active 1 worker`), Job 총 105건 데이터 정상 반환 확인.

### 2.7 [Track A 완수] Neon PostgreSQL 전환, 쿼터 배지, YouTube 싱크, 내보내기, PWA, 운영 배포 (전체 5단계 완수)
* **배경 및 목적**:
  * 기존 SQLite 단일 파일(`jobs.db`)의 동시성 락 충돌과 미인증/무제한 생성으로 인한 서버 API 키 비용 폭사 위험을 영구 차단하고, 스토어 규격(Store-Ready)과 학습자 생산성(내보내기/싱크)을 완비하기 위함.
* **작업 내용**:
  1. **Neon PostgreSQL 클라우드 DB 전환**: `docker-compose.yml`에서 SQLite 강제 설정을 제거하고 `.env`의 **Neon PostgreSQL**(`postgresql://neondb_owner:...`)을 최우선 적용.
  2. **`user_id` 모델링 및 마이그레이션**: `Job`, `StudyGuide`에 `user_id` 추가, DB 기동 시 자동 스키마 마이그레이션 적용.
  3. **일일 3회 쿼터 시스템 (`UserUsage`)**: 1인당 1일 3회 제한 (`check_and_increment_quota`), 4회차 시 `HTTP 429` 차단, BYOK 입력 시 무제한 허용.
  4. **프론트엔드 잔여 쿼터 배지 & Auth 연동**: 메인 화면 Hero 섹션에 `"오늘 무료 생성 한도: 2/3회 남음"` 배지 렌더링, `fetch("/api/guide/start")`에 Supabase JWT 토큰 연동.
  5. **상단 YouTube Player 타임스탬프 싱크 (`seekToTime`)**: HTML5 postMessage 프로토콜로 외부 라이브러리 없이 가이드 내 타임스탬프(`[02:15]`) 클릭 시 영상 해당 위치로 즉시 점프 및 재생. 구글 플레이 스토어 ToS 규정 완벽 준수.
  6. **지식 내보내기 (Export)**: 가이드 뷰어 상단에 **[MD 다운로드]** 및 **[Notion 복사]** 버튼 추가 (클릭 시 마크다운 파일 다운로드 또는 노션 최적화 클립보드 복사).
  7. **모바일 PWA 패키징**: `manifest.json`, 512x512 벡터 앱 아이콘(`icons/icon.svg`), `layout.tsx` 메타 태그 완비 (스마트폰 홈 화면 추가 시 네이티브 앱처럼 실행).
  8. **AWS EC2 운영 서버 배포 완료**: Git 푸시 ➔ EC2 원격 동기화 ➔ Docker Compose 컨테이너 리빌드 완료 (`FastAPI 200 OK`, `Celery Ready`).

### 2.7 [안드로이드 네이티브 앱] Jetpack Compose WebView 래퍼 & GitHub Actions APK 빌드 파이프라인 구축
* **배경**: 스마트폰 기기에서 웹 브라우저 주소창 없이 네이티브 앱 환경으로 학습하고, 하드웨어 뒤로가기 제어 및 마크다운 파일 다운로드를 지원하기 위함.
* **구현 내용**:
  1. **네이티브 안드로이드 프로젝트 신설 (`android/`)**:
     * Jetpack Compose + 최신 Android SDK 36 (`minSdk 24`, `namespace: com.example.studyguide`).
     * `MainActivity.kt`: 프로덕션급 WebView 래퍼 구현 (하드웨어 뒤로가기 `BackHandler`, 상단 로딩 프로그레스바 `LinearProgressIndicator`, 쿠키 및 로컬스토리지 완벽 유지).
     * **안드로이드 시스템 다운로드 매니저(`DownloadManager`) 연동**: 가이드 뷰어의 [MD 다운로드] 버튼 클릭 시 모바일 기기 내부 `Download/` 폴더에 즉시 파일 저장.
     * **네트워크 권한**: `AndroidManifest.xml`에 `INTERNET`, `ACCESS_NETWORK_STATE` 선언.
  2. **GitHub Actions 클라우드 APK 빌드 자동화 (`.github/workflows/android-build.yml`)**:
     * 코드 푸시 시 `ubuntu-latest`, Temurin JDK 17, `setup-android` 환경에서 `./gradlew assembleDebug` 자동 실행.
     * 빌드 성공 시 `studyguide-debug-apk` 아티팩트(`app-debug.apk`) 자동 생성 및 즉시 다운로드 제공.
  3. **컴파일 에러 해결 및 빌드 완수**:
     * `CookieManager.setAcceptThirdPartyCookies` 매개변수 불일치 오류 픽스 (`b8df306`).
     * GitHub Actions 클라우드 빌드 성공 (Build #34767765608).
     * 로컬 테스트용 APK 파일 수령 완료: `apk_output/studyguide-debug-apk/app-debug.apk` (약 11.9 MB).
     * `.gitignore`에 APK 및 빌드 캐시 디렉토리 등록 (`684aa31`).

### 2.8 [개발자용 관리 페이지 C안] 통합 관리자 대시보드 허브(`/admin`) 구축 및 패스코드(A안) 보안 가드 완비
* **배경**:
  * 기존 `/admin/batch`(일괄 생성)와 `/admin/health`(로그 모니터링)로 분산되어 있던 관리 도구를 일원화하고, 비인가자의 DB 임의 조작 방지를 위한 보안 인증 및 실시간 Celery/쿼터 제어 포털 구축.
* **구현 내용**:
  1. **A안 패스코드(Secret Key) 인증 가드 (`/admin/layout.tsx`)**:
     * 비인가 접근 차단 모달, 로컬스토리지 보관 및 모든 API 헤더(`X-Admin-Secret`) 자동 주입.
     * 상단 네비게이션에 [대시보드 허브], [일괄 생성], [시스템 헬스], [잠금/로그아웃] 일관 적용.
  2. **메인 관리자 대시보드 허브 (`/admin/page.tsx`)**:
     * **인프라 헬스 실시간 Ping**: Neon PostgreSQL, Redis, Celery Worker 상태 감지.
     * **핵심 지표 요약**: 총 가이드 수, 오늘 생성 요청 수, 실시간 대기 작업, 실패율.
     * **작업 & 큐 탭 (`jobs`)**: 실시간 Job 목록, 상태별 필터링, 실패 작업 [1-Click 재시도], 진행 중 작업 [강제 취소], [삭제], 에러 스택 트레이스 모달.
     * **사용자 쿼터 탭 (`quota`)**: 당일 사용자별 사용량(`UserUsage`) 실시간 조회 및 [⚡ 0회로 초기화(Reset)] 지원.
     * **학습 가이드 DB 탭 (`guides`)**: 저장된 가이드 검색, [뷰어로 열기], [삭제].
  3. **백엔드 관리자 API 신설 (`routers/admin.py`, `job_manager.py`)**:
     * `verify`, `overview`, `jobs(list/retry/cancel/delete)`, `users/usage`, `reset-quota`, `guides(list/delete)` 완비.
* **검증 결과**:
  * 백엔드 단위 테스트 `tests/test_admin_c_plan.py` (3개 테스트 전체 통과, Exit code 0).
  * 프론트엔드 Next.js 프로덕션 빌드 (`npm run build`) 무결점 성공 (Exit code 0).

### 2.9 [관리자 포털] 학습 가이드 생성 매커니즘 제어 포털(/admin/generation-config) 구축 완비
* **배경 및 목적**:
  * 기존에는 AI 모델, 목차 생성 알고리즘, 서술형 본문 지침, 4대 위젯, 한글 검증 임계치 등의 파라미터가 소스 코드에 고정되어 있어, 수정 시마다 재배포가 필요했던 한계를 영구 해결하고, 관리자가 웹 UI에서 모든 매커니즘을 실시간 제어할 수 있도록 구축.
* **구현 내용**:
  1. **Neon PostgreSQL DB 영속화 (`models.py`, `pipeline_config.py`)**:
     * `SystemConfig` 모델 신설 및 자동 테이블 마이그레이션 (`_ensure_table`).
     * AI 모델(Gemini/GPT/Groq), 목차 규칙, 본문 서술 지침, 4대 위젯, 품질 검증 가드레일, 자막 수집 파이프라인의 통합 스키마 관리.
     * 3대 추천 프리셋 시스템 (🎯 표준 균형 모드, ⚡ 초고속 경량 모드, 🔬 학술/심화 연구 모드).
     * 인메모리 캐시(TTL 30초) + DB Fallback 안전망으로 무중단 서비스 보장.
  2. **관리자 REST API 신설 (`backend/routers/admin.py`)**:
     * `GET /api/admin/pipeline/config`: 설정 및 프리셋 조회
     * `PUT /api/admin/pipeline/config`: 실시간 설정 저장 및 DB 반영
     * `POST /api/admin/pipeline/reset`: 표준 기본값으로 1-Click 리셋
     * `POST /api/admin/pipeline/apply-preset`: 추천 프리셋 즉시 적용
     * `POST /api/admin/pipeline/test-simulate`: 관리자용 실시간 샌드박스 시뮬레이터 API
  3. **프론트엔드 전용 제어 센터 (`/admin/generation-config/page.tsx`)**:
     * 상단 헤더 네비게이션에 [생성 매커니즘 제어] 탭 연동 (`layout.tsx`).
     * 관리자 대시보드 허브에 퀵 배너 연동 (`admin/page.tsx`).
     * 6대 탭 인터페이스:
       * 🤖 **AI 모델 & 엔진**: Primary LLM, Concurrency(1~8), Temperature, Max Tokens, Timeout, Retries
       * 📑 **목차 설계 규칙**: 공식 챕터 파싱 토글, 각색 스타일(호기심/인사이트/직역), 시간 순서 엄격 강제, 스마트 슬라이싱 윈도우
       * ✍️ **본문 서술 & 프롬프트**: 제로-인사말 강제 토글, 100% 한국어 서술 토글, 금지어 에디터, 튜터 페르소나
       * 🧩 **인터랙티브 위젯**: 4대 위젯(파인만, 논리트레이서, 연상기억, 절차) 스위치, 부착 방식(AI 자동 1개 / 전체 / 끔)
       * 🛡️ **품질 검증 가드레일**: 최소 글자 수, 한글/영문 비율 임계치, 에스컬레이션 재시도 토글 및 프롬프트 편집기
       * 🧪 **실시간 테스트 랩 (Playground)**: 목차 추출 및 단일 챕터 생성을 즉석 테스트하고 소요 시간 및 가드레일 통과 여부 확인
* **검증 결과**:
  * 백엔드 단위 테스트 `tests/test_pipeline_config.py` (6개 테스트 100% 통과, Exit code 0).
  * 기존 관리자 테스트 `tests/test_admin_c_plan.py` 회귀 테스트 통과 (Exit code 0).
  * Next.js 프로덕션 빌드 (`npm run build`) 무결점 성공 (Exit code 0).

### 2.10 [Phase 1 완수] 목차 비상 안전망 도메인 서술식 개편 및 기계적 주어 반복 완전 해소
* **배경 및 목적**:
  * AI 목차 추출 실패 시 호출되는 비상 안전망(`outline.py`)이 `"도입: 왜 지금 이 주제에 주목해야 하는가?"`처럼 구체적 대상 없는 맹탕 질문형 챕터명을 생성하고, 챕터 본문 및 비상 Fallback 템플릿(`chapter.py`)에서 챕터 제목을 그대로 주어에 대입(`{clean_t}의...`, `{clean_t}은...`)하여 부자연스러운 문장이 반복 양산되던 문제 해결.
* **구현 내용**:
  1. **시스템 프롬프트 가드레일 추가 (`backend/prompts/chapter_guide.py`)**:
     * `[🚨 초강력 절대 준수 4: 기계적 3인칭 주어 및 관찰자 메타 발화 완전 영구 금지]` 신설 ("이 영상은", "화자는", "강연자는", "본 챕터에서는" 등 관찰자 시점 메타 발화 원천 금지, 교과서/전문서적 스타일의 직접 지식 전달형 서술 강제).
  2. **도메인 맞춤형 서술식 목차 안전망 (`backend/services/llm/outline.py`)**:
     * 모듈 레벨 함수 `build_heuristic_sections` 구축. 영상 원제에서 무의미한 에피소드 표기(`[EP.12]`, 채널명 등) 정제 후 핵심 명사구(`clean_topic`) 추출.
     * 5대 도메인(비즈니스/스타트업, IT/기술/AI, 과학/학술, 인문/철학/사회, 일반 교양/라이프)별 완결형 명사/서술형 4단계 목차 자동 생성 (물음표 맹탕 질문형 완전 제거).
  3. **챕터 비상 폴백 템플릿 전면 리팩토링 (`backend/services/llm/chapter.py`)**:
     * `_build_heuristic_chapter` 및 본문 Fallback 합성 가드레일에서 기계적 주어 치환 폐기. 접두어/물음표를 정제한 `topic_phrase`를 서두에 단 1회 자연스럽게 배치하고 각 단락은 유려한 완성형 설명문으로 재편.
     * `### 3. 실무 활용 팁 & 주의사항`, `### 4. 실무 활용 팁 & 점검 포인트` 표준 헤더 준수.
  4. **사후 검증 필터 및 정제 (`backend/services/llm/validators.py`)**:
     * `sanitize_chapter_narrative`: 문단 첫머리 잔류 메타 주어 정제.
     * `validate_chapter_narrative`: 관찰자 메타 발화 3회 이상 출현 시 즉시 탈락(Reject) 및 재시도 에스컬레이션 트리거.
* **검증 결과**:
  * 신규 단위 테스트 `tests/test_heuristic_and_narrative_style.py` (7개 테스트 100% 통과, Exit code 0).
  * 서술형 구조 전체 테스트 `tests/test_narrative_structure.py` (23개 테스트 100% 통과, Exit code 0).
  * 회귀 테스트 `tests/test_pipeline_config.py`, `tests/test_admin_c_plan.py`, `tests/test_track_a_neon_and_quota.py` 전체 무결점 통과 (총 44개 테스트 100% Pass).

---

## 3. Notion 버그 리포트 관리 현황

규칙(`notion_bug_reporting.md`)에 따라 모든 버그 리포트는 Notion에 공식 기록되어 관리됩니다.

| 리포트 제목 | 상태 | Notion ID / 링크 |
| :--- | :--- | :--- |
| 디스크 목차 캐시 오염 및 디폴트 타이틀로 인한 구버전 문장/할루시네이션 이슈 | **`Resolved`** ✅ | `3d7a8db0-3fbe-810b-8e5b-db770963eadb` |
| 챕터 헤더 중복 렌더링 및 비상 안전망 휴리스틱 IT 편향 문구 노출 이슈 | **`Resolved`** ✅ | `3d7a8db0-3fbe-81a9-968d-eb120af2bc3a` |
| 유튜브 웹 스크랩 UI 잡음 및 영문 에러 메시지 본문 노출 이슈 | **`Resolved`** ✅ | `3d8a8db0-3fbe-8171-8f36-da44fd79e135` |
| 목차 안전망의 맹탕 질문형 챕터명 및 본문 내 기계적 주어 반복 노출 이슈 | **`In Progress`** 🔄 | [Notion 페이지 바로가기](https://app.notion.com/p/Bug-Report-In-Progress-3d8a8db03fbe819f905cc0db1a3fee43) |

> **주의**: 노션 버그 리포트 규칙상 사용자가 명시적으로 "해결 확인/해결 완료"라고 피드백하기 전까지는 절대로 상태를 `Resolved`로 변경하지 않고 `In Progress`를 유지해야 합니다.

---

## 4. 운영 환경 배포 및 명령어 가이드

### 4.1 로컬 및 운영 검증 완료 상태
* **백엔드 전체 테스트 (2026-12-10, 격리 SQLite)**: `pytest tests -v` **69 passed, 0 failed** (Exit code 0)
* **PostgreSQL 테스트 차단 가드 검증**: `DATABASE_URL="postgresql://..." pytest tests -q` 즉시 중단 확인 (Exit code 4)
* **프론트엔드 TypeScript 검사 (2026-12-10)**: `cd frontend && npx tsc --noEmit` 에러 0건 (Exit code 0)
* **프론트엔드 프로덕션 빌드 (`next build`)**: 이번 세션에서는 `tsc --noEmit`만 실행 (`next build` 및 `eslint` 미실행 — `[미확인]`)
* **안드로이드 클라우드 APK 빌드**: GitHub Actions Build #34767765608 성공 (`app-debug.apk`, 11.9MB)
* **운영 서버(AWS EC2 / Vercel) 동기화**: 2026-12-10 수정분은 로컬 워킹 트리에만 반영된 상태이며, Git 커밋·푸시 및 EC2 재배포 전 (`[미확인]`)

### 4.2 Git 배포 내역
* **최신 커밋**: `ef96e9b` (`revert: rollback audio/mp3 file upload and meeting minutes pipeline completely`)
* **관리자 및 생성 매커니즘 제어 포털 커밋**:
  * `8abd3b7`: `feat(admin): add generation pipeline mechanism control portal (/admin/generation-config)`
  * `1f2b307`: `fix(admin): add missing imports in admin router`
  * `125f0c2`: `fix(middleware): bypass manifest.json and static metadata to prevent PWA syntax error`
  * `f62eb46`: `fix(admin): track admin layout and main dashboard page on vercel`
  * `7f43d07`: `fix(vercel): remove cleanUrls from vercel.json to resolve /admin 404 routing conflict`
  * `5865331`: `fix(auth): allow /admin routes to bypass Supabase consumer login in middleware`
* **안드로이드 관련 커밋**:
  * `9f3575c`: `docs(handover): update handover document with Android client and APK CI pipeline`
  * `684aa31`: `chore: update .gitignore for apk_output and android build cache`
  * `b8df306`: `fix(android): resolve CookieManager webView parameter mismatch`
  * `c879637`: `feat(android): add native Android WebView wrapper and APK build workflow`
* **인프라 고도화 커밋**: `8273188` (`feat(track-a): complete store-ready infrastructure with Neon DB, quota badge, YouTube sync, Markdown export and PWA`)


---

## 5. 다음 세션 인수인계 지침

1. **새 세션 시작 시**:
   * 본 `HANDOVER.md`를 최우선으로 검토하고 이전 작업 맥락(2026-12-10 Claude 검수 기반 §5.1~§5.3 반영 및 69개 테스트 통과)과 현재 상태를 사용자에게 브리핑한 후 작업을 개시할 것.
2. **운영/로컬 환경 수동 조치 체크 (배포 전 필수)**:
   * 로컬 `.env`의 `DATABASE_URL`을 개발용 SQLite(또는 Neon 브랜치 DB)로 분리하고, 기존 운영 Neon 비밀번호 및 `ADMIN_SECRET_KEY` 교체를 권장.
   * AWS EC2 `backend/.env`에 `ADMIN_SECRET_KEY`, `REDIS_PASSWORD`, `SUPABASE_JWT_SECRET` 설정 확인 및 보안 그룹 6379 인바운드 차단 확인.
   * 로컬 워킹 트리 변경사항 커밋 전 `cd frontend && npm run build` 및 `npm run lint` 실행 권장.
3. **선택적 후속 과제 (별도 의사결정 필요)**:
   * **`P1-09`**: LLM 재시도 계층 단일화 및 비동기 SDK(`client.aio`, `AsyncOpenAI`) 전환.
   * **`P2-08`**: 실행 경로 단일화 (Celery 일원화 vs DB 기반 단일 워커 큐).
   * **Notion 버그 리포트 상태 전환**: 사용자가 명시적으로 해결 확인 피드백을 전달한 건에 한해 `Resolved`로 전환.
4. **코드 수정 시 필수 원칙 준수**:
   * 한국어 응답 원칙 준수.
   * 모든 수정 후 TypeScript / Python 에러 체크 필수.
   * 널/예외 처리 강화 (네트워크 단절, 외부 API 에러, 모델 파싱 실패 시 서비스 다운 방지).