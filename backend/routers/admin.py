import hmac
import os
import random
from datetime import datetime, timedelta, timezone
from typing import Optional, List, Dict, Any
from fastapi import APIRouter, Header, HTTPException, Depends

router = APIRouter()


def check_admin_secret(x_admin_secret: Optional[str] = Header(None, alias="X-Admin-Secret")):
    expected = os.getenv("ADMIN_SECRET_KEY", "").strip()
    if not expected:
        raise HTTPException(
            status_code=503,
            detail="관리자 인증 키(ADMIN_SECRET_KEY)가 서버에 설정되지 않았습니다."
        )
    if not x_admin_secret or not hmac.compare_digest(x_admin_secret.strip(), expected):
        raise HTTPException(status_code=401, detail="관리자 패스코드가 올바르지 않거나 누락되었습니다.")
    return True

CATEGORY_COLORS = {
    'API Error': '#ef4444',
    'Network Error': '#f97316',
    'Auth Error': '#a855f7',
    'Render Warning': '#eab308',
    'LLM Generation Error': '#3b82f6',
    'Audio Processing Error': '#06b6d4',
    'PDF Parse Warning': '#ec4899',
}

# Base raw log entries seed dataset - comprehensive test data matching test expectations
def get_raw_logs(now: datetime):
    return [
        {
            "id": "log-001",
            "timestamp": (now - timedelta(minutes=5)).isoformat(),
            "level": "critical",
            "category": "LLM Generation Error",
            "message": "Critical failure in LLM generation pipeline: Gemini API timeout after 30s",
            "source": "Backend / LLM Service",
            "details": "Stack trace: Error at LLMService.generateGuide (llm_service.py:245)\n  at async handler (guide.py:89)\n  Caused by: TimeoutError: Request to Gemini API timed out",
            "jobId": "job-9842",
            "statusCode": 504,
            "resolved": False,
        },
        {
            "id": "log-002",
            "timestamp": (now - timedelta(minutes=15)).isoformat(),
            "level": "error",
            "category": "API Error",
            "message": "Failed to fetch video metadata from YouTube API",
            "source": "Backend / FastAPI Router",
            "details": "HTTP 403: Quota exceeded for youtube.data.api.v3",
            "jobId": "job-9843",
            "statusCode": 403,
            "resolved": True,
        },
        {
            "id": "log-003",
            "timestamp": (now - timedelta(minutes=30)).isoformat(),
            "level": "error",
            "category": "Network Error",
            "message": "Connection refused when connecting to Redis cache",
            "source": "Backend / FastAPI Router",
            "details": "ECONNREFUSED 127.0.0.1:6379",
            "jobId": "job-9844",
            "statusCode": None,
            "resolved": False,
        },
        {
            "id": "log-004",
            "timestamp": (now - timedelta(minutes=45)).isoformat(),
            "level": "warning",
            "category": "Render Warning",
            "message": "React hydration mismatch detected in StudyGuideCard component",
            "source": "Frontend / React Render",
            "details": "Expected server HTML to contain a matching div in <StudyGuideCard>",
            "jobId": None,
            "statusCode": None,
            "resolved": False,
        },
        {
            "id": "log-005",
            "timestamp": (now - timedelta(minutes=60)).isoformat(),
            "level": "warning",
            "category": "Render Warning",
            "message": "useLayoutEffect does nothing on the server, use useEffect instead",
            "source": "Frontend / React Render",
            "details": None,
            "jobId": None,
            "statusCode": None,
            "resolved": True,
        },
        {
            "id": "log-006",
            "timestamp": (now - timedelta(minutes=90)).isoformat(),
            "level": "error",
            "category": "Audio Processing Error",
            "message": "Whisper transcription failed for segment 3: audio too short",
            "source": "Backend / Audio Transcriber",
            "details": "Audio segment duration 0.8s is below minimum 1.0s threshold for whisper model",
            "jobId": "job-9845",
            "statusCode": 400,
            "resolved": False,
        },
        {
            "id": "log-007",
            "timestamp": (now - timedelta(minutes=120)).isoformat(),
            "level": "warning",
            "category": "PDF Parse Warning",
            "message": "PDF page 12 has no extractable text, using OCR fallback",
            "source": "Backend / PDF Parser",
            "details": "PyMuPDF extracted 0 chars from page 12, initiating Tesseract OCR",
            "jobId": "job-9846",
            "statusCode": None,
            "resolved": True,
        },
        {
            "id": "log-008",
            "timestamp": (now - timedelta(minutes=180)).isoformat(),
            "level": "info",
            "category": "Auth Error",
            "message": "Invalid API key provided for OpenAI service",
            "source": "Backend / LLM Service",
            "details": None,
            "jobId": None,
            "statusCode": 401,
            "resolved": True,
        },
        {
            "id": "log-009",
            "timestamp": (now - timedelta(minutes=240)).isoformat(),
            "level": "info",
            "category": "API Error",
            "message": "Routine health check completed successfully",
            "source": "System / Health Monitor",
            "details": "All services responding within SLA",
            "jobId": "job-9847",
            "statusCode": 200,
            "resolved": True,
        },
        {
            "id": "log-010",
            "timestamp": (now - timedelta(minutes=300)).isoformat(),
            "level": "info",
            "category": "Network Error",
            "message": "CDN cache warmup initiated for new study guide assets",
            "source": "System / Health Monitor",
            "details": "Preloading 245 assets to edge locations",
            "jobId": "job-9848",
            "statusCode": None,
            "resolved": True,
        },
    ]

@router.get("/health")
def get_admin_health(
    timeRange: Optional[str] = '24h',
    category: Optional[str] = 'ALL',
    level: Optional[str] = 'ALL',
    searchQuery: Optional[str] = '',
    _: bool = Depends(check_admin_secret),
):
    """P1-12: 목업 데이터를 제거하고 실제 DB(Job, StudyGuide, BatchJob) 집계와 최근 에러 로그를 반환합니다."""
    now = datetime.now(timezone.utc)
    real_stats = {
        "dbConnected": True,
        "totalJobs": 0,
        "failedJobs": 0,
        "completedJobs": 0,
        "activeJobs": 0,
        "totalBatchJobs": 0,
    }
    avg_gen_ms = 0
    raw_logs: List[Dict[str, Any]] = []

    try:
        from backend.data.database import SessionLocal
        from backend.data.models import Job, BatchJob, StudyGuide
        from sqlalchemy import func as sa_func

        active_statuses = (
            "pending", "processing", "transcribing", "analyzing_context",
            "generating_outline", "generating_chapters", "finalizing"
        )
        with SessionLocal() as db:
            real_stats["totalJobs"] = db.query(Job).count()
            real_stats["failedJobs"] = db.query(Job).filter(Job.status == "failed").count()
            real_stats["completedJobs"] = db.query(Job).filter(Job.status == "completed").count()
            real_stats["activeJobs"] = db.query(Job).filter(Job.status.in_(active_statuses)).count()
            real_stats["totalBatchJobs"] = db.query(BatchJob).count()

            avg_sec = db.query(sa_func.avg(StudyGuide.generation_time_sec)).filter(
                StudyGuide.generation_time_sec.isnot(None),
                StudyGuide.generation_time_sec > 0,
            ).scalar()
            if avg_sec:
                avg_gen_ms = int(float(avg_sec) * 1000)

            failed_jobs = (
                db.query(Job)
                .filter(Job.status == "failed")
                .order_by(Job.created_at.desc())
                .limit(50)
                .all()
            )
            for fj in failed_jobs:
                err_text = (fj.error or "Unknown error").strip()
                first_line = err_text.splitlines()[0] if err_text else "Unknown error"
                raw_logs.append({
                    "id": fj.id,
                    "timestamp": fj.created_at.isoformat() if fj.created_at else now.isoformat(),
                    "level": "error",
                    "category": "LLM Generation Error",
                    "message": first_line[:240],
                    "source": "Backend / Job Pipeline",
                    "details": err_text[:1000],
                    "jobId": fj.id,
                    "statusCode": 500,
                    "resolved": False,
                })
    except Exception as e:
        real_stats["dbConnected"] = False
        real_stats["error"] = str(e)

    query = (searchQuery or "").lower()
    filtered_logs = []
    for entry in raw_logs:
        if category != 'ALL' and entry["category"] != category:
            continue
        if level != 'ALL' and entry["level"] != level:
            continue
        if query:
            if query not in (entry.get("message") or "").lower() and query not in (entry.get("details") or "").lower():
                continue
        filtered_logs.append(entry)

    total_jobs = real_stats["totalJobs"]
    failed_count = real_stats["failedJobs"]
    error_rate = round((failed_count / total_jobs) * 100, 1) if total_jobs > 0 else 0.0

    system_status = 'Healthy'
    if not real_stats["dbConnected"] or error_rate >= 25:
        system_status = 'Critical'
    elif error_rate >= 10:
        system_status = 'Degraded'

    summary = {
        "systemStatus": system_status,
        "totalLogs": len(filtered_logs),
        "errorRate": error_rate,
        "totalErrors": failed_count,
        "totalWarnings": 0,
        "avgLatencyMs": avg_gen_ms,
        "activeJobs": real_stats["activeJobs"],
        "lastUpdated": now.isoformat(),
    }

    category_breakdown = []
    if filtered_logs:
        category_breakdown.append({
            "category": "LLM Generation Error",
            "count": len(filtered_logs),
            "percentage": 100.0,
            "color": CATEGORY_COLORS.get("LLM Generation Error", "#3b82f6"),
        })

    return {
        "real_stats": real_stats,
        "summary": summary,
        "timeSeries": [],
        "categoryBreakdown": category_breakdown,
        "logs": filtered_logs,
    }

# ==================== BATCH PRE-GENERATION & SYNC APIS ====================

from pydantic import BaseModel, Field
from fastapi import Header, HTTPException, BackgroundTasks
import os
import uuid
from backend.services.job_manager import (
    create_batch_job,
    get_batch_job,
    get_all_batch_jobs,
    get_batch_video_items,
    cancel_batch_job,
    upsert_study_guide_from_sync
)
from backend.services.tasks import celery_batch_pregenerate_task
from backend.services.sync_service import sync_batch_to_remote_server

class BatchStartRequest(BaseModel):
    url: str
    provider: str = "Google Gemini"
    max_limit: int = 30
    exclude_shorts: bool = True
    force_refresh: bool = False
    remote_url: Optional[str] = None
    sync_key: Optional[str] = None

class BatchSyncRequest(BaseModel):
    remote_url: Optional[str] = None
    sync_key: Optional[str] = None

class GuideSyncPayload(BaseModel):
    batch_id: Optional[str] = None
    video_id: str
    video_url: str
    guides: List[dict]

@router.post("/batch/start")
async def start_batch_pregeneration(
    req: BatchStartRequest,
    _: bool = Depends(check_admin_secret),
):
    """유튜브 재생목록 또는 채널에 대한 일괄 사전 생성 작업을 등록하고 백그라운드에서 실행합니다."""
    if not req.url or not req.url.strip():
        raise HTTPException(status_code=400, detail="유튜브 채널 또는 재생목록 URL을 입력해주세요.")
        
    batch_id = f"batch_{uuid.uuid4().hex[:12]}"
    
    # 1. DB에 배치 작업 생성 (보안상 요청 본문의 임의 remote_url/sync_key는 무시하고 서버 환경변수만 사용)
    create_batch_job(
        batch_id=batch_id,
        url=req.url.strip(),
        provider=req.provider,
        max_limit=req.max_limit,
        exclude_shorts=req.exclude_shorts,
        force_refresh=req.force_refresh,
        remote_url=None,
        sync_key=None
    )
    
    # 2. 백그라운드 태스크로 즉시 안전하게 실행
    import asyncio
    from backend.services.batch_generator import run_batch_pregeneration_pipeline
    asyncio.create_task(run_batch_pregeneration_pipeline(batch_id))
        
    return {
        "status": "success",
        "batch_id": batch_id,
        "message": "일괄 생성 작업이 시작되었습니다."
    }


@router.get("/batch/{batch_id}")
async def get_batch_detail(batch_id: str, _: bool = Depends(check_admin_secret)):
    """특정 배치 작업의 진행 상황 및 영상별 상태 목록을 조회합니다."""
    batch = get_batch_job(batch_id)
    if not batch:
        raise HTTPException(status_code=404, detail="배치 작업을 찾을 수 없습니다.")
        
    videos = get_batch_video_items(batch_id)
    return {
        "batch": batch,
        "videos": videos
    }

@router.get("/batch/list/all")
async def list_all_batches(_: bool = Depends(check_admin_secret)):
    """모든 일괄 사전 생성 배치 목록을 반환합니다."""
    batches = get_all_batch_jobs()
    return {"batches": batches}

@router.post("/batch/{batch_id}/cancel")
async def cancel_batch(batch_id: str, _: bool = Depends(check_admin_secret)):
    """진행 중인 배치 작업을 중단(취소)합니다."""
    batch = get_batch_job(batch_id)
    if not batch:
        raise HTTPException(status_code=404, detail="배치 작업을 찾을 수 없습니다.")
        
    cancel_batch_job(batch_id)
    return {"status": "success", "message": "배치 작업이 취소되었습니다."}

@router.post("/batch/{batch_id}/sync")
async def manual_sync_batch(
    batch_id: str,
    req: BatchSyncRequest = BatchSyncRequest(),
    _: bool = Depends(check_admin_secret),
):
    """완료된 배치 가이드 데이터를 운영 서버로 수동 동기화(푸시)합니다."""
    batch = get_batch_job(batch_id)
    if not batch:
        raise HTTPException(status_code=404, detail="배치 작업을 찾을 수 없습니다.")
        
    # 보안상 요청 본문의 임의 remote_url은 무시하고 서버 PROD_BACKEND_URL만 사용
    result = await sync_batch_to_remote_server(
        batch_id=batch_id,
        remote_url=None,
        sync_key=None
    )
    return result

@router.post("/sync-guide")
async def receive_synced_guides(
    payload: GuideSyncPayload,
    x_admin_sync_key: Optional[str] = Header(None, alias="X-Admin-Sync-Key")
):
    """
    [운영 서버 전용 수신 엔드포인트]
    로컬 PC에서 전송한 사전 생성 StudyGuide 데이터를 검증 후 DB에 Upsert 등록합니다.
    """
    expected_secret = os.getenv("ADMIN_SYNC_SECRET", "").strip()
    if not expected_secret:
        # 시크릿 키가 서버에 설정되어 있지 않으면 보안을 위해 거절
        raise HTTPException(status_code=500, detail="운영 서버에 ADMIN_SYNC_SECRET이 설정되지 않았습니다.")
        
    if not x_admin_sync_key or not hmac.compare_digest(x_admin_sync_key.strip(), expected_secret):
        raise HTTPException(status_code=403, detail="유효하지 않은 X-Admin-Sync-Key 인증 헤더입니다.")
        
    if not payload.guides or len(payload.guides) == 0:
        return {"status": "ok", "synced_count": 0}
        
    success_count = 0
    for guide in payload.guides:
        if upsert_study_guide_from_sync(guide):
            success_count += 1
            
    return {
        "status": "success",
        "video_id": payload.video_id,
        "synced_count": success_count,
        "total_received": len(payload.guides)
    }

# ==================== ADMIN HUB & MANAGEMENT APIs (C-PLAN) ====================

from pydantic import BaseModel
from backend.services.job_manager import (
    get_admin_jobs,
    retry_job,
    delete_job,
    cancel_job,
    get_all_user_usages,
    reset_user_quota,
    get_admin_study_guides,
    delete_study_guide
)

class AdminVerifyRequest(BaseModel):
    secret: str

@router.post("/verify")
async def verify_admin_secret(req: AdminVerifyRequest):
    """클라이언트가 입력한 관리자 패스코드를 검증합니다."""
    expected = os.getenv("ADMIN_SECRET_KEY", "").strip()
    if not expected:
        raise HTTPException(
            status_code=503,
            detail="관리자 인증 키(ADMIN_SECRET_KEY)가 서버에 설정되지 않았습니다."
        )
    is_valid = bool(req.secret and hmac.compare_digest(req.secret.strip(), expected))
    return {"valid": is_valid}

@router.get("/overview")
def get_admin_overview(
    _: bool = Depends(check_admin_secret),
):
    """시스템 인프라(DB, Redis, Celery) 상태 및 메인 메트릭 요약을 반환합니다."""
    now = datetime.now(timezone.utc)
    today_str = now.strftime("%Y-%m-%d")

    # 1. DB 핑 및 통계
    db_status = "error"
    stats = {
        "total_jobs": 0,
        "completed_jobs": 0,
        "failed_jobs": 0,
        "processing_jobs": 0,
        "cancelled_jobs": 0,
        "today_jobs": 0,
        "total_guides": 0,
        "active_users_today": 0
    }
    try:
        from backend.data.database import SessionLocal
        from backend.data.models import Job, StudyGuide, UserUsage
        with SessionLocal() as db:
            from sqlalchemy import func, text
            db.execute(text("SELECT 1"))
            db_status = "connected"

            stats["total_jobs"] = db.query(Job).count()
            stats["completed_jobs"] = db.query(Job).filter(Job.status == "completed").count()
            stats["failed_jobs"] = db.query(Job).filter(Job.status == "failed").count()
            stats["processing_jobs"] = db.query(Job).filter(Job.status.in_(["processing", "transcribing", "generating_outline", "generating_chapters"])).count()
            stats["cancelled_jobs"] = db.query(Job).filter(Job.status == "cancelled").count()
            stats["today_jobs"] = db.query(Job).filter(func.to_char(Job.created_at, 'YYYY-MM-DD') == today_str).count() if "postgresql" in str(db.bind.url) else db.query(Job).count()
            stats["total_guides"] = db.query(StudyGuide).count()
            stats["active_users_today"] = db.query(UserUsage).filter(UserUsage.date == today_str).count()
    except Exception as e:
        db_status = f"error: {str(e)}"

    # 2. Redis 핑
    redis_status = "error"
    try:
        import redis
        redis_url = os.getenv("REDIS_URL", "redis://localhost:6379/0")
        r = redis.from_url(redis_url, socket_timeout=2)
        if r.ping():
            redis_status = "connected"
    except Exception as e:
        redis_status = f"disconnected ({type(e).__name__})"

    # 3. Celery 핑
    celery_status = "idle"
    try:
        from backend.celery_app import celery_app
        inspector = celery_app.control.inspect(timeout=1.5)
        active_workers = inspector.ping()
        if active_workers:
            worker_count = len(active_workers)
            celery_status = f"active ({worker_count} worker{'s' if worker_count > 1 else ''})"
        else:
            celery_status = "offline"
    except Exception:
        celery_status = "offline"

    return {
        "status": "success",
        "timestamp": now.isoformat(),
        "infrastructure": {
            "database": db_status,
            "redis": redis_status,
            "celery": celery_status
        },
        "stats": stats
    }

@router.get("/jobs")
async def list_admin_jobs(
    limit: int = 30,
    offset: int = 0,
    status: Optional[str] = None,
    search: Optional[str] = None,
    x_admin_secret: Optional[str] = Header(None, alias="X-Admin-Secret")
):
    """관리자용 전체 작업(Job) 목록 조회 API"""
    check_admin_secret(x_admin_secret)
    data = get_admin_jobs(limit=limit, offset=offset, status=status, search=search)
    return {"status": "success", **data}

@router.post("/jobs/{job_id}/retry")
async def retry_admin_job(
    job_id: str,
    x_admin_secret: Optional[str] = Header(None, alias="X-Admin-Secret")
):
    """실패한 작업을 검증 후 리셋하고 원래 프리셋으로 파이프라인에 재인입합니다 (P1-03)."""
    check_admin_secret(x_admin_secret)
    try:
        job_info = retry_job(job_id)
    except ValueError as ve:
        raise HTTPException(status_code=400, detail=str(ve))

    if not job_info:
        raise HTTPException(status_code=404, detail="해당 작업을 찾을 수 없습니다.")

    url = job_info.get("url")
    saved_payload = job_info.get("request_payload") or {}
    retry_request_data = {
        "url": url,
        "provider": saved_payload.get("provider") or "Google Gemini",
        "length_preset": saved_payload.get("length_preset") or "아주 상세하게",
        "analogy_preset": saved_payload.get("analogy_preset") or "풍부한 비유",
        "learner_profile": saved_payload.get("learner_profile") or "",
        "pdf_parsing_method": saved_payload.get("pdf_parsing_method") or "basic",
        "force_refresh": bool(saved_payload.get("force_refresh", False)),
        "user_id": job_info.get("user_id"),
    }

    from backend.routers.guide import dispatch_guide_job
    mode = await dispatch_guide_job(job_id=job_id, request_data=retry_request_data, file_paths=None)

    return {
        "status": "success",
        "dispatch_mode": mode,
        "request_data": retry_request_data,
        "message": f"작업 {job_id}가 재시도 대기열({mode})에 등록되었습니다.",
    }

@router.post("/jobs/{job_id}/cancel")
async def cancel_admin_job(
    job_id: str,
    x_admin_secret: Optional[str] = Header(None, alias="X-Admin-Secret")
):
    """진행 중인 작업을 강제로 취소합니다."""
    check_admin_secret(x_admin_secret)
    cancel_job(job_id)
    return {"status": "success", "message": f"작업 {job_id}가 취소 처리되었습니다."}

@router.delete("/jobs/{job_id}")
async def delete_admin_job(
    job_id: str,
    x_admin_secret: Optional[str] = Header(None, alias="X-Admin-Secret")
):
    """작업 레코드를 데이터베이스에서 삭제합니다."""
    check_admin_secret(x_admin_secret)
    success = delete_job(job_id)
    if not success:
        raise HTTPException(status_code=404, detail="작업을 찾을 수 없거나 삭제에 실패했습니다.")
    return {"status": "success", "message": f"작업 {job_id}가 영구 삭제되었습니다."}

@router.get("/users/usage")
async def list_user_usages(
    date: Optional[str] = None,
    limit: int = 50,
    x_admin_secret: Optional[str] = Header(None, alias="X-Admin-Secret")
):
    """당일 또는 특정 일자의 사용자 쿼터 사용 현황을 조회합니다."""
    check_admin_secret(x_admin_secret)
    usages = get_all_user_usages(target_date=date, limit=limit)
    return {"status": "success", "items": usages}

@router.post("/users/{user_id}/reset-quota")
async def reset_user_quota_endpoint(
    user_id: str,
    date: Optional[str] = None,
    x_admin_secret: Optional[str] = Header(None, alias="X-Admin-Secret")
):
    """특정 사용자의 당일 생성 쿼터 카운트를 0회로 초기화합니다."""
    check_admin_secret(x_admin_secret)
    reset_user_quota(user_id=user_id, target_date=date)
    return {"status": "success", "message": f"사용자 {user_id}의 당일 사용량이 0회로 초기화되었습니다."}

@router.get("/guides")
async def list_admin_study_guides(
    limit: int = 50,
    offset: int = 0,
    search: Optional[str] = None,
    x_admin_secret: Optional[str] = Header(None, alias="X-Admin-Secret")
):
    """저장된 학습 가이드 목록을 조회합니다."""
    check_admin_secret(x_admin_secret)
    data = get_admin_study_guides(limit=limit, offset=offset, search=search)
    return {"status": "success", **data}

@router.delete("/guides/{guide_id}")
async def delete_admin_study_guide(
    guide_id: str,
    x_admin_secret: Optional[str] = Header(None, alias="X-Admin-Secret")
):
    """학습 가이드 데이터를 데이터베이스에서 삭제합니다."""
    check_admin_secret(x_admin_secret)
    success = delete_study_guide(guide_id)
    if not success:
        raise HTTPException(status_code=404, detail="가이드를 찾을 수 없습니다.")
    return {"status": "success", "message": f"학습 가이드 {guide_id}가 삭제되었습니다."}


# ==================== GENERATION PIPELINE MECHANISM CONTROL APIs ====================

from backend.services.pipeline_config import (
    get_pipeline_config,
    update_pipeline_config,
    reset_pipeline_config_to_defaults,
    apply_pipeline_preset,
    get_all_presets_meta
)

class PipelineConfigUpdateRequest(BaseModel):
    config: Dict[str, Any]

class ApplyPresetRequest(BaseModel):
    preset_key: str

class PipelineSimulationRequest(BaseModel):
    test_type: str = "outline"  # "outline" or "chapter"
    sample_text: Optional[str] = None
    section_title: Optional[str] = "테스트 챕터: 핵심 메커니즘 분석"
    raw_title: Optional[str] = "인터랙티브 AI 학습 가이드 시뮬레이션"
    config_override: Optional[Dict[str, Any]] = None

@router.get("/pipeline/config")
async def get_pipeline_config_endpoint(
    x_admin_secret: Optional[str] = Header(None, alias="X-Admin-Secret")
):
    """현재 학습 가이드 생성 파이프라인의 모든 매커니즘 설정과 프리셋 목록을 조회합니다."""
    check_admin_secret(x_admin_secret)
    config = get_pipeline_config()
    presets = get_all_presets_meta()
    return {
        "status": "success",
        "config": config,
        "presets": presets
    }

@router.put("/pipeline/config")
async def update_pipeline_config_endpoint(
    req: PipelineConfigUpdateRequest,
    x_admin_secret: Optional[str] = Header(None, alias="X-Admin-Secret")
):
    """관리자가 수정한 파이프라인 매커니즘 설정을 DB에 영속화하고 즉시 적용합니다."""
    check_admin_secret(x_admin_secret)
    try:
        updated = update_pipeline_config(req.config)
        return {
            "status": "success",
            "message": "생성 매커니즘 설정이 성공적으로 저장 및 적용되었습니다.",
            "config": updated
        }
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"설정 저장 실패: {str(e)}")

@router.post("/pipeline/reset")
async def reset_pipeline_config_endpoint(
    x_admin_secret: Optional[str] = Header(None, alias="X-Admin-Secret")
):
    """모든 생성 파이프라인 설정을 시스템 초기 표준값(Factory Default)으로 리셋합니다."""
    check_admin_secret(x_admin_secret)
    try:
        reset_config = reset_pipeline_config_to_defaults()
        return {
            "status": "success",
            "message": "생성 파이프라인 설정이 표준 기본값으로 초기화되었습니다.",
            "config": reset_config
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"초기화 실패: {str(e)}")

@router.post("/pipeline/apply-preset")
async def apply_preset_endpoint(
    req: ApplyPresetRequest,
    x_admin_secret: Optional[str] = Header(None, alias="X-Admin-Secret")
):
    """선택한 추천 프리셋(초고속 경량, 표준 균형, 학술 심화 등)을 즉시 적용합니다."""
    check_admin_secret(x_admin_secret)
    try:
        applied = apply_pipeline_preset(req.preset_key)
        return {
            "status": "success",
            "message": f"'{req.preset_key}' 프리셋이 성공적으로 적용되었습니다.",
            "config": applied
        }
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"프리셋 적용 실패: {str(e)}")

@router.post("/pipeline/test-simulate")
async def simulate_pipeline_generation(
    req: PipelineSimulationRequest,
    x_admin_secret: Optional[str] = Header(None, alias="X-Admin-Secret")
):
    """
    관리자 샌드박스: 현재 또는 임시 설정으로 목차 추출 또는 챕터 1개 생성을 즉석에서 시뮬레이션하고,
    품질 검증 통과 여부 및 소요 시간, 결과물을 반환합니다.
    """
    check_admin_secret(x_admin_secret)
    import time
    from backend.services.llm import generate_outline, async_generate_chapter_content, validate_chapter_narrative
    
    start_time = time.time()
    sample_text = req.sample_text or (
        "인공지능과 대규모 언어 모델(LLM)은 현대 소프트웨어 개발의 패러다임을 급격히 변화시키고 있습니다. "
        "전통적인 규칙 기반 프로그래밍과 달리, 데이터와 프롬프트를 통해 스스로 문맥을 이해하고 "
        "문제를 해결하는 능력을 갖추고 있습니다. 특히 에이전트 아키텍처는 자율적인 계획 수립과 "
        "도구 실행, 그리고 피드백 루프를 결합하여 복잡한 다단계 작업을 사람의 개입 없이 완수할 수 있는 "
        "강력한 가능성을 보여줍니다. 이번 세션에서는 이러한 AI 파이프라인의 핵심 구조와 실제 구현 메커니즘을 상세히 살펴봅니다."
    )
    
    # 임시 오버라이드가 있으면 병합
    cfg = get_pipeline_config()
    if req.config_override:
        from backend.services.pipeline_config import _deep_merge
        cfg = _deep_merge(cfg, req.config_override)

    llm_cfg = cfg.get("llm", {})
    provider = llm_cfg.get("primary_model", "gemini-2.5-flash")
    if not provider.startswith("Google Gemini") and "gemini" in provider.lower():
        provider_name = "Google Gemini"
    else:
        provider_name = provider

    try:
        if req.test_type == "outline":
            sections = generate_outline(
                context_data=sample_text,
                provider=provider_name,
                url_hash=f"sim_{int(start_time)}",
                length_preset="적당한 설명",
                force_refresh=True,
                default_title=req.raw_title or "시뮬레이션 목차 테스트"
            )
            elapsed = round(time.time() - start_time, 2)
            return {
                "status": "success",
                "test_type": "outline",
                "sections": sections,
                "sections_count": len(sections),
                "elapsed_seconds": elapsed,
                "used_provider": provider_name
            }
        else:
            # Chapter 1개 생성 시뮬레이션
            chapter_title = req.section_title or "핵심 원리와 메커니즘 분석"
            content = await async_generate_chapter_content(
                section_title=chapter_title,
                context_data=sample_text,
                provider=provider_name,
                chunk_index=0,
                total_chunks=1,
                length_preset="적당한 설명",
                analogy_preset="풍부한 비유",
                learner_profile="성인 개발자 및 기획자",
                url_hash=f"sim_ch_{int(start_time)}",
                force_refresh=True,
                raw_title=req.raw_title or "시뮬레이션 챕터 테스트"
            )
            
            # 품질 검증 확인
            guard = cfg.get("guardrails", {})
            is_valid, reason = validate_chapter_narrative(
                content,
                min_chars=guard.get("min_total_chars_summary", 800),
                min_narrative_chars=guard.get("min_narrative_chars_summary", 500)
            )
            
            elapsed = round(time.time() - start_time, 2)
            return {
                "status": "success",
                "test_type": "chapter",
                "section_title": chapter_title,
                "content": content,
                "total_chars": len(content),
                "is_valid": is_valid,
                "validation_reason": reason,
                "elapsed_seconds": elapsed,
                "used_provider": provider_name
            }
    except Exception as e:
        elapsed = round(time.time() - start_time, 2)
        return {
            "status": "error",
            "message": f"시뮬레이션 실행 중 오류 발생: {str(e)}",
            "elapsed_seconds": elapsed
        }



