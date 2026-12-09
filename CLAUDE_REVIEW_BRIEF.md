# Interactive Video Study Guide System — Claude 프로젝트 검수 의뢰서

> **작성 일자**: 2026-12-10  
> **문서 목적**: `Claude`(Claude Code 또는 Claude 웹)에게 본 프로젝트의 코드베이스, 아키텍처, 보안, LLM 파이프라인, 학습 UX 및 테스트 체계를 **객관적이고 중립적으로 검수**받기 위한 기준 문서입니다.  
> **기존 문서와의 관계**: 루트에 2026-10-11 작성된 1차 감사 프롬프트(`CLAUDE_PROJECT_AUDIT_PROMPT.md`)와 감사 보고서(`CLAUDE_AUDIT_REPORT.md`)가 존재합니다. 본 문서는 특정 결론을 미리 유도하지 않는 **중립적 검수 프레임워크**와 **최신 코드베이스 지도**를 제공하여, 신규 전수 검수 또는 1차 감사 결과의 교차 검증(Cross-Review)에 모두 활용할 수 있도록 구성되었습니다.

---

## 1. 검수 원칙 (Review Guidelines)

검수자는 다음 원칙을 준수하여 보고서를 작성해 주십시오.

1. **근거 기반 보고 (Evidence-Only)**: 모든 발견 사항에는 반드시 `파일경로:라인번호` 근거를 명시합니다. 직접 실행해 확인한 항목은 `[실측]`, 코드 정적 분석으로 확인한 항목은 `[정적확인]`, 접근 권한이나 런타임 환경 제약으로 확인하지 못한 항목(예: EC2 실서버 `.env`, 보안 그룹, 운영 DB 실데이터)은 `[확인불가]`로 구분합니다.
2. **중립적 판단**: 사전 결론("과잉 엔지니어링이다", "문제가 없다" 등)을 전제하지 않고, 실제 코드 동작과 현재 프로젝트 규모·목적에 비추어 장단점을 균형 있게 평가합니다.
3. **민감 정보 비노출**: `.env`, `aws/*.pem` 등에 포함된 API 키, DB 접속 비밀번호, JWT 시크릿, SSH 키 원문은 보고서에 절대 기재하지 않습니다(키 존재 여부나 설정 구조만 언급).
4. **실행 가능한 수정안**: 단순 비판에 그치지 않고, 각 이슈마다 심각도(`P0`~`P2`)와 구체적인 수정 방향(또는 코드 수준의 변경 지점)을 제시합니다.

---

## 2. 프로젝트 개요 및 기술 스택

### 2.1 서비스 개요
유튜브 영상, PDF, 웹 문서 등을 입력받아 챕터별 서술형 학습 가이드와 인터랙티브 학습 위젯(퀴즈, 파인만 기법, 논리 트레이서, 연상 기억, 절차, 토론 등)을 생성·제공하는 웹/모바일 AI 학습 지원 시스템입니다.

### 2.2 기술 스택 (코드베이스 확인 기준)
| 계층 | 구성 요소 | 비고 |
| :--- | :--- | :--- |
| **Frontend (Web)** | Next.js `16.2.10` (App Router), React `19.2.4`, TypeScript 5, Tailwind CSS v4, `@supabase/ssr`, `react-markdown`, `recharts`, `framer-motion` | Vercel 배포 설정, PWA 매니페스트 포함 |
| **Backend (API)** | FastAPI, SQLAlchemy, Pydantic Settings, Python 3.x | `backend/main.py` |
| **Async / Queue** | Celery + Redis (컨테이너 Redis / 로컬 Upstash Redis), 로컬 스레드 Dual Dispatch | `backend/celery_app.py`, `backend/routers/guide.py` |
| **Database** | PostgreSQL (Neon 클라우드) / SQLite | `backend/data/database.py`, `backend/data/models.py` |
| **AI / LLM** | Google GenAI (Gemini), OpenAI 호환 클라이언트 (OpenAI, Groq, OpenRouter, NVIDIA NIM, Cerebras 등), BYOK 지원 | `backend/services/llm/` |
| **Mobile (Android)** | Jetpack Compose 기반 WebView 래퍼 앱 (`android/`), GitHub Actions APK 빌드 | `.github/workflows/android-build.yml` |
| **Legacy** | Streamlit 기반 초기 버전 (`app.py`, `services/`) | 루트 디렉토리에 잔존 |
| **Infra** | `docker-compose.yml`, `Dockerfile.backend`, AWS EC2 배포 스크립트 (`scripts/`) | FastAPI + Celery + Redis 3컨테이너 구성 |

---

## 3. 코드베이스 지도 (핵심 검수 대상 파일)

### 3.1 백엔드 (`backend/`)
- **엔트리·설정·인증**
  - `backend/main.py`: FastAPI 앱 초기화, CORS, QA 헤더 미들웨어, `/health`, 시작 시 캐시 정리 태스크
  - `backend/config.py`: `AppSettings` 환경 변수 및 API 키 검증
  - `backend/auth.py`: Supabase JWT 인증 (`get_current_user`, `get_optional_user`, `is_auth_disabled`)
  - `backend/celery_app.py`: Celery 브로커/백엔드 및 SSL 설정
- **데이터 모델·작업 관리**
  - `backend/data/database.py`: SQLAlchemy 엔진/세션 구성
  - `backend/data/models.py`: `Job`, `JobCheckpoint`, `StudyGuide`, `UserUsage`, `BatchJob`, `BatchVideoItem`, `SystemConfig`
  - `backend/services/job_manager.py`: 스키마 초기화, Job/Guide CRUD, 일일 쿼터 관리, 관리자 조회/재시도/삭제, 배치 동기화
  - `backend/schemas/guide.py`, `backend/constants/presets.py`
- **API 라우터**
  - `backend/routers/guide.py`: 가이드 생성 시작(`/start`), 상태/결과 조회, 기존 가이드 확인(`/check`), 프리셋 조회(`/presets`), 히스토리(`/history`), 쿼터(`/quota`), 질의응답(`/ask`), 문서 업데이트/취소/삭제
  - `backend/routers/admin.py`: 패스코드 검증, 시스템 오버뷰, Job/쿼터/가이드 관리, 배치 사전 생성 및 원격 동기화, 헬스 대시보드, 생성 파이프라인 설정 제어(`/pipeline/*`)
  - `backend/routers/discussion.py`: 챕터/가이드 기반 AI 토론 채팅 API
- **LLM 및 생성 파이프라인**
  - `backend/services/tasks.py`: Celery 태스크 및 전체 생성 파이프라인 오케스트레이션
  - `backend/services/video.py`, `backend/services/source.py`, `backend/services/rag.py`: 영상/자막/웹/문서 수집 및 추출
  - `backend/services/llm/clients.py`: Gemini/OpenAI 호환 클라이언트 및 재시도/폴백 로직
  - `backend/services/llm/outline.py`: 공식 챕터/스크립트 기반 목차 생성 및 휴리스틱 목차
  - `backend/services/llm/chapter.py`: 챕터 본문 비동기 생성, 캐싱, 재시도, 폴백 템플릿
  - `backend/services/llm/validators.py`: 서술형 본문 검증(`validate_chapter_narrative`) 및 정제(`sanitize_chapter_narrative`)
  - `backend/services/llm/audio.py`, `backend/services/llm/cache.py`, `backend/services/llm/profiling.py`
  - `backend/prompts/chapter_guide.py`: 챕터 생성 시스템 프롬프트 빌더
  - `backend/services/pipeline_config.py`: DB 영속화 파이프라인 설정 및 프리셋 관리
  - `backend/services/batch_collector.py`, `backend/services/batch_generator.py`, `backend/services/sync_service.py`, `backend/services/evaluator.py`
  - `backend/services/llm.py` (패키지 `backend/services/llm/`와 이름 중복 여부 확인 대상)
  - `backend/app/llm/preset_prompts.py`, `backend/app/models/preset.py`, `backend/app/services/preset_detector.py`

### 3.2 프론트엔드 (`frontend/src/`)
- **라우트 및 레이아웃**
  - `frontend/src/middleware.ts`, `frontend/src/utils/supabase/middleware.ts`: 인증 리다이렉트 및 정적/관리자 경로 바이패스
  - `frontend/src/app/page.tsx`: 메인 랜딩 및 가이드 생성 입력 UI, 쿼터 배지
  - `frontend/src/app/login/page.tsx`, `frontend/src/app/auth/callback/route.ts`
  - `frontend/src/app/guide/[jobId]/page.tsx`: 학습 가이드 메인 뷰어 (및 하위 `components/` 9개 파일)
  - `frontend/src/app/contexts/TaskContext.tsx`, `frontend/src/components/TaskWidget.tsx`: 백그라운드 생성 폴링 및 플로팅 진행 위젯
- **학습 상호작용 위젯**
  - `frontend/src/components/MDXFeynman.tsx` (파인만 기법)
  - `frontend/src/components/MDXDiscussion.tsx` (AI 토론)
  - `frontend/src/components/MDXQuiz.tsx` (퀴즈)
  - `frontend/src/components/MDXStepTracer.tsx` (논리 트레이서)
  - `frontend/src/components/MDXMnemonic.tsx` (연상 기억)
  - `frontend/src/components/MDXProcedure.tsx` (절차)
  - `frontend/src/components/LearnerProfileWidget.tsx`, `frontend/src/components/InteractiveWidgetBase.tsx`
- **관리자 포털 (`frontend/src/app/admin/`)**
  - `layout.tsx` (패스코드 가드), `page.tsx` (허브), `generation-config/page.tsx` (파이프라인 제어), `batch/page.tsx` (배치 생성), `health/page.tsx` (시스템 헬스)

### 3.3 모바일·인프라·테스트·문서
- **모바일/CI**: `android/`, `.github/workflows/android-build.yml`
- **인프라**: `docker-compose.yml`, `Dockerfile.backend`, `scripts/`
- **테스트**: `tests/` (`test_admin_c_plan.py`, `test_api_endpoints.py`, `test_batch_pregeneration.py`, `test_heuristic_and_narrative_style.py`, `test_narrative_structure.py`, `test_pipeline_config.py`, `test_track_a_neon_and_quota.py`), `backend/tests/test_preset_system.py`, `frontend/src/tests/`
- **기획·이력 문서**: `DESIGN.md`, `HANDOVER.md`, `handover_master/00_MASTER_INDEX.md`, `CLAUDE_AUDIT_REPORT.md`

---

## 4. 핵심 데이터 흐름 요약

1. **요청 진입**: 사용자가 웹(`page.tsx`)에서 YouTube URL 또는 파일/웹 문서를 제출하면 `POST /api/guide/start` 호출.
2. **인증 및 쿼터**: Supabase JWT(`get_optional_user`) 확인 → 환경(`APP_ENV`) 및 BYOK 입력 여부에 따라 일일 쿼터(`UserUsage`) 검사.
3. **작업 디스패치**: `guide.py`에서 활성 Celery 워커 유무를 확인한 뒤, 온라인이면 Celery 큐 발행, 오프라인/개발 환경이면 FastAPI 로컬 데몬 스레드로 실행(Dual Dispatch).
4. **AI 생성 파이프라인 (`tasks.py`)**:
   - 소스/자막/오디오 수집 (`video.py`, `source.py`, `audio.py`)
   - 영상 제목 번역 및 학습자 프로파일/목차 생성 (`outline.py`)
   - 챕터별 병렬 본문 생성 (`chapter.py`) → 검증/정제 (`validators.py`) → 실패 시 재시도 또는 휴리스틱 폴백
   - 완료 시 `StudyGuide` DB 저장 및 체크포인트 갱신 (`job_manager.py`)
5. **학습 소비**: 프론트엔드 `TaskContext` 폴링 → 완료 후 `/guide/[jobId]`에서 마크다운 본문, 타임스탬프 연동 YouTube 플레이어, 인터랙티브 위젯 렌더링.

---

## 5. 6대 중점 검수 영역 및 체크리스트

### 영역 1. 보안 및 접근 제어 (Security & Auth)
- [ ] 비로그인 또는 타 사용자 요청으로 전체/타인의 학습 가이드 조회·수정·취소·삭제가 가능한지 확인 (`guide.py`, `job_manager.py`)
- [ ] 관리자 API(`/api/admin/*`) 및 고비용 LLM 호출 API(`/api/admin/batch/*`, `/api/discussion/chat` 등)의 인증·인가 누락 및 레이트 리밋 부재 여부
- [ ] 하드코딩된 기본 패스코드/시크릿, 환경 변수 누락 시 취약한 기본값으로 폴백되는 경로 점검 (`admin.py`, `auth.py`, `config.py`)
- [ ] `docker-compose.yml` 포트 바인딩(예: Redis 6379), CORS 설정, BYOK 사용자 API 키가 브로커/로그/DB에 평문으로 남는지 여부
- [ ] 로컬 `.env`와 운영 DB/인프라 환경 분리 여부

### 영역 2. 런타임 안정성 및 동시성 (Stability & Concurrency)
- [ ] `async def` 엔드포인트 내부의 동기 블로킹 호출(DB 전체 스캔, 동기 LLM 호출 + `time.sleep`, Celery `inspect()` 등)로 인한 이벤트 루프 차단 위험
- [ ] 예외 처리 블록 내부의 2차 오류(미임포트 심볼, `None` 참조 등)로 `fail_job()`이 누락되어 Job이 무한 `pending`/`processing` 상태에 빠지는 경로
- [ ] 로컬 데몬 스레드 실행 중 서버 재시작 시 잔류 `processing` Job 정리(Reaper) 메커니즘 유무
- [ ] 파일 업로드, 외부 API 타임아웃, 네트워크 단절 시 예외 처리 및 리소스 정리 여부

### 영역 3. LLM 파이프라인 및 콘텐츠 품질 (LLM Pipeline & Quality)
- [ ] 현재 검증기(`validators.py`)가 형식(글자 수/비율/접두어) 외에 내용적 사실성·원문 근거(Grounding)를 검증하는지, 정제 로직이 정상 문장을 훼손하지 않는지 점검
- [ ] 생성 실패 시 휴리스틱 챕터/목차/합성 가드레일이 정상 결과물처럼 사용자에게 노출되는지 여부
- [ ] 공식 챕터 타임스탬프와 실제 자막 슬라이싱 방식의 일치 여부
- [ ] 재시도 루프(모델 폴백 × tenacity × 검증 재시도)와 `asyncio.wait_for` 타임아웃 간의 상호작용(스레드 풀 고갈 위험)
- [ ] 캐시 키 구성(프롬프트 버전, 모델, 프리셋 등 포함 여부) 및 오염 방지
- [ ] PDF·웹 문서 입력 시 의도대로 스터디 가이드가 생성되는지(단순 번역으로 전환되는지 등) 확인

### 영역 4. 핵심 학습 기능 실효성 및 프론트엔드 UX (Core Learning Value & UX)
- [ ] 핵심 학습 위젯(`MDXFeynman.tsx`, `MDXDiscussion.tsx`, `MDXQuiz.tsx`, `MDXStepTracer.tsx`, `MDXMnemonic.tsx`, `MDXProcedure.tsx`)이 실제 백엔드/LLM과 정상 연동되어 있는지, 아니면 정적/하드코딩 응답인지 확인
- [ ] 가이드 뷰어(`guide/[jobId]/page.tsx`)의 프리셋 매트릭스 호출 및 에러 폴백 동작 점검
- [ ] React/TypeScript 타입 안전성, 에러 바운더리, 상태 동기화(`TaskContext.tsx`) 결함 여부

### 영역 5. 아키텍처 적정성 및 유지보수성 (Architecture & Maintainability)
- [ ] 현재 서비스 규모 및 개발 단계 대비 인프라(EC2, Docker Compose, Celery, Redis, Neon PG, Vercel, Android)의 복잡도 및 운영 부담 평가
- [ ] UI/API는 존재하나 실제 파이프라인과 연결되지 않았거나 목업 데이터를 반환하는 기능(`pipeline_config.py`, `/admin/health` 등) 식별
- [ ] 죽은 코드(`backend/services/llm.py` 등), 미사용 모듈(`backend/app/*` 등), 루트 디렉토리의 일회성 스크립트/임시 파일 정리 필요성

### 영역 6. 테스트 및 CI/CD 신뢰성 (Testing & CI/CD)
- [ ] `tests/` 내 테스트가 로컬 격리 DB가 아닌 운영 DB에 직접 쓰기를 수행하는지 확인
- [ ] 핵심 경로(인증, 쿼터, 파이프라인 실패 처리, 프론트엔드 빌드/타입체크)에 대한 자동화 테스트 및 CI 파이프라인 커버리지 점검

---

## 6. 기존 1차 감사(`CLAUDE_AUDIT_REPORT.md`) 주요 쟁점 교차 검증 목록

2026-10-11 1차 감사에서 아래 항목들이 주요 문제로 제기되었습니다. 현재 워킹 트리 기준으로 **실제 재현 여부, 수정 여부, 심각도 및 수정 우선순위의 타당성**을 교차 검증해 주십시오.

| 번호 | 1차 감사 제기 항목 | 확인 대상 파일 |
| :---: | :--- | :--- |
| 1 | `MDXFeynman.tsx`가 AI 호출 없이 하드코딩 문구만 반환 | `frontend/src/components/MDXFeynman.tsx` |
| 2 | `tasks.py`에 `import traceback` 누락으로 예외 시 `fail_job()` 미호출(무한 pending) | `backend/services/tasks.py` |
| 3 | `guide.py`에 `get_study_guide` 미임포트로 `/presets` 호출 시 NameError | `backend/routers/guide.py` |
| 4 | 비로그인 `/history` 전 사용자 노출, 무인증 `DELETE`/`cancel`/`update`, 무인증 `/admin/batch/start`·`/discussion/chat` | `backend/routers/guide.py`, `backend/routers/admin.py`, `backend/routers/discussion.py` |
| 5 | `pipeline_config` 설정이 실제 생성 파이프라인에서 미참조, `/admin/health`가 목업 데이터 반환 | `backend/services/pipeline_config.py`, `backend/routers/admin.py`, `backend/services/tasks.py` |
| 6 | `docker-compose.yml` Redis 6379 포트 무인증 노출, 관리자 패스코드 기본값 하드코딩 | `docker-compose.yml`, `backend/routers/admin.py` |
| 7 | `validators.py`가 반복 문자열을 통과시키고, 정제기가 정상 문장 주어를 절단 | `backend/services/llm/validators.py` |
| 8 | PDF/웹 문서 입력이 스터디 가이드 대신 단순 번역 모드로 강제 전환 | `backend/services/tasks.py` |
| 9 | 로컬 `.env` 및 테스트가 운영 Neon DB를 직접 참조 | `.env`, `tests/test_track_a_neon_and_quota.py` |
| 10 | 루트 디렉토리 일회성 스크립트/임시 파일 다수 잔존 및 죽은 파일(`backend/services/llm.py`) | 프로젝트 루트, `backend/services/llm.py` |

---

## 7. 검수 결과 보고서 작성 양식

검수 완료 후 아래 구조로 마크다운 보고서를 작성해 주십시오.

```markdown
# 프로젝트 종합 검수 보고서

## 1. 검수 범위 및 제약 사항
- 직접 확인한 파일 목록 / 실행한 테스트 및 명령어
- 접근 불가 또는 런타임 미확인으로 보류한 항목 (`[확인불가]`)

## 2. Executive Summary (종합 진단)
- 6대 영역별 상태 요약표 (양호 / 주의 / 위험 + P0/P1/P2 건수)
- 현재 프로젝트의 강점(유지할 자산)과 핵심 리스크 3가지

## 3. 심각도별 발견 사항 (Findings)
### 3.1 P0 (즉시 수정 필수: 보안·데이터 유실·서비스 장애)
- **[P0-01] 이슈 제목**
  - **근거**: `파일경로:라인` (`[실측]` 또는 `[정적확인]`)
  - **현상 및 원인**:
  - **영향**:
  - **권장 수정안**:

### 3.2 P1 (단기 개선: 기능 결함·품질 저하·동시성)
### 3.3 P2 (중기 개선: 구조 단순화·유지보수성·테스트/CI)

## 4. 1차 감사(`CLAUDE_AUDIT_REPORT.md`) 교차 검증 결과
- 항목 1~10별 현재 상태 (재현됨 / 수정됨 / 부분 일치 / 이견 있음) 및 근거

## 5. 실행 우선순위 로드맵
- 즉시 조치 (1~3일) / 단기 안정화 (1~2주) / 중기 고도화 (3~4주)
- 각 단계별 객관적 완료 기준(Verification Criteria)
```

---

## 8. Claude 실행용 프롬프트 (복사·붙여넣기용)

### 8.1 Claude Code (로컬 저장소 접근 가능 환경)
```text
프로젝트 루트의 `CLAUDE_REVIEW_BRIEF.md`를 읽고, 문서에 정의된 원칙(§1), 검수 대상 파일(§3), 6대 체크리스트(§5), 교차 검증 목록(§6)에 따라 현재 코드베이스를 객관적으로 전수 검수해 줘.
추측이나 과장 없이 반드시 실제 파일의 `파일:라인` 근거를 첨부하고, 가능하면 단위 테스트나 핵심 함수 동작도 안전하게(운영 DB에 쓰지 않도록 주의) 확인해 줘.
최종 결과는 `CLAUDE_REVIEW_BRIEF.md` §7 양식에 맞춰 `CLAUDE_REVIEW_RESULT.md`로 저장해 줘.
```

### 8.2 Claude 웹 / 채팅 (파일 업로드 환경)
- 본 문서(`CLAUDE_REVIEW_BRIEF.md`)와 함께 아래 핵심 파일들을 첨부한 뒤 위 프롬프트를 전달하면 코드 접근 없이도 1차 정적 검수를 받을 수 있습니다.
  - 백엔드 핵심: `backend/main.py`, `backend/auth.py`, `backend/routers/guide.py`, `backend/routers/admin.py`, `backend/routers/discussion.py`, `backend/services/tasks.py`, `backend/services/job_manager.py`, `backend/services/llm/chapter.py`, `backend/services/llm/validators.py`, `docker-compose.yml`
  - 프론트엔드 핵심: `frontend/src/app/guide/[jobId]/page.tsx`, `frontend/src/components/MDXFeynman.tsx`, `frontend/src/app/admin/generation-config/page.tsx`
