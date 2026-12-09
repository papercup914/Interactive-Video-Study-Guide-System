import json
import os
import uuid
import traceback
from datetime import datetime, timezone
import time
import shutil

from fastapi import APIRouter, BackgroundTasks, HTTPException, File, Form, UploadFile, Depends, Request
from pydantic import BaseModel
from typing import Optional, List
import asyncio

from backend.auth import get_optional_user, get_current_user
from backend.services.job_manager import (
    create_job, update_job_status, finish_job, fail_job, get_job, cancel_job,
    save_study_guide, get_study_guide, get_all_study_guides, delete_study_guide,
    update_study_guide_notes, check_and_increment_quota, get_user_daily_usage
)
from backend.services.llm.clients import validate_custom_base_url
from backend.services.video import extract_video_id
from backend.config import settings

# Import Celery task and async pipeline runner
import threading
from backend.services.tasks import celery_generate_guide_task, async_generate_guide

def _run_guide_task_in_local_thread(job_id: str, request_data: dict, file_paths: list = None):
    """로컬 개발 환경 또는 Celery Worker 미가동 시 안전하게 백그라운드 데몬 스레드에서 가이드를 생성합니다."""
    try:
        print(f"[Local Guide Runner] Starting async_generate_guide for job {job_id}...")
        asyncio.run(async_generate_guide(job_id, request_data, file_paths))
        print(f"[Local Guide Runner] Finished async_generate_guide for job {job_id}.")
    except Exception as e:
        print(f"[Local Guide Runner Error] Job {job_id} failed in thread: {e}")
        traceback.print_exc()
        try:
            fail_job(job_id, f"로컬 워커 스레드 에러: {str(e)}")
        except Exception as inner_e:
            print(f"[Local Guide Runner Error] Failed to update job status: {inner_e}")

_CELERY_WORKER_CACHE = {"online": False, "checked_at": 0.0}
_CELERY_WORKER_CACHE_TTL_SEC = 10.0


def _probe_celery_worker_sync() -> bool:
    """Celery 워커 생존 여부를 확인합니다 (동기 함수, to_thread에서 호출)."""
    now = time.monotonic()
    if now - _CELERY_WORKER_CACHE["checked_at"] < _CELERY_WORKER_CACHE_TTL_SEC:
        return bool(_CELERY_WORKER_CACHE["online"])

    online = False
    try:
        from backend.celery_app import celery_app
        inspect_obj = celery_app.control.inspect(timeout=0.8)
        active_workers = inspect_obj.active() if inspect_obj else None
        online = bool(active_workers)
    except Exception:
        online = False

    _CELERY_WORKER_CACHE["online"] = online
    _CELERY_WORKER_CACHE["checked_at"] = now
    return online


async def dispatch_guide_job(job_id: str, request_data: dict, file_paths: list = None) -> str:
    """
    가이드 생성 작업을 Celery(온라인 시) 또는 로컬 데몬 스레드(오프라인/폴백 시)로 안전하게 디스패치합니다.
    P1-05: Celery inspect 네트워크 호출을 캐시 + to_thread로 비동기화하여 이벤트 루프 블로킹을 방지합니다.
    """
    use_celery = os.getenv("USE_CELERY", "true").lower() == "true"
    if use_celery:
        try:
            worker_online = await asyncio.to_thread(_probe_celery_worker_sync)
            if worker_online:
                await asyncio.to_thread(celery_generate_guide_task.delay, job_id, request_data, file_paths)
                print(f"[Dispatch] Job {job_id} queued to Celery worker.")
                return "celery"
        except Exception as celery_err:
            _CELERY_WORKER_CACHE["online"] = False
            _CELERY_WORKER_CACHE["checked_at"] = time.monotonic()
            print(f"[Dispatch] Celery dispatch failed ({celery_err}). Falling back to local thread.")

    worker_thread = threading.Thread(
        target=_run_guide_task_in_local_thread,
        args=(job_id, request_data, file_paths),
        daemon=True,
    )
    worker_thread.start()
    print(f"[Dispatch] Job {job_id} started in local background thread.")
    return "local_thread"


router = APIRouter()

class GuideRequest(BaseModel):
    url: str
    provider: str
    length_preset: str = "아주 상세하게"
    analogy_preset: str = "풍부한 비유"
    learner_profile: str = ""
    pdf_parsing_method: str = "basic"
    force_refresh: bool = False

def _is_quota_bypassed() -> bool:
    """APP_ENV가 명시적으로 development이거나 DISABLE_QUOTA=true일 때만 쿼터를 면제합니다 (P1-11 fail-safe)."""
    env_val = os.getenv("APP_ENV")
    effective_env = (env_val if env_val is not None else settings.app_env).strip().lower()
    return effective_env == "development" or os.getenv("DISABLE_QUOTA", "false").lower() == "true"


def _resolve_quota_bucket(request: Request, user_id: Optional[str]) -> str:
    """로그인 사용자는 user_id, 비로그인 사용자는 클라이언트 IP 단위로 쿼터 버킷을 분리합니다 (P1-11)."""
    if user_id:
        return user_id
    forwarded = (request.headers.get("x-forwarded-for") or "").split(",")[0].strip()
    client_ip = forwarded or (request.client.host if request.client else "unknown")
    return f"anon:{client_ip}"


@router.post("/start")
async def start_guide_generation(
    request: Request,
    url: str = Form(""),
    files: List[UploadFile] = File(None),
    provider: str = Form(""),
    length_preset: str = Form("아주 상세하게"),
    analogy_preset: str = Form("풍부한 비유"),
    learner_profile: str = Form(""),
    pdf_parsing_method: str = Form("basic"),
    force_refresh: str = Form("false"),
    custom_api_key: str = Form(""),
    custom_base_url: str = Form(""),
    current_user: Optional[dict] = Depends(get_optional_user)
):
    user_id = current_user.get("id") if current_user else None

    # P0-04: custom_base_url 단독 사용 및 SSRF 사전 차단
    cleaned_custom_key = custom_api_key.strip() if custom_api_key else ""
    cleaned_custom_url = custom_base_url.strip() if custom_base_url else ""
    if cleaned_custom_url and not cleaned_custom_key:
        raise HTTPException(
            status_code=400,
            detail="custom_base_url은 개인 API 키(custom_api_key)와 함께 제공되어야 합니다."
        )
    if cleaned_custom_url:
        try:
            cleaned_custom_url = validate_custom_base_url(cleaned_custom_url)
        except ValueError as ve:
            raise HTTPException(status_code=400, detail=str(ve))
    
    # [일일 쿼터 제한]
    # 1. 사용자가 직접 API 키(BYOK)를 입력한 경우
    # 2. 명시적 로컬 개발 환경(APP_ENV=development 또는 DISABLE_QUOTA=true)인 경우에만 면제
    is_local_dev = _is_quota_bypassed()
    has_byok = bool(cleaned_custom_key)
    if not has_byok and not is_local_dev:
        quota_target = _resolve_quota_bucket(request, user_id)
        allowed, used_count, max_limit = await asyncio.to_thread(check_and_increment_quota, quota_target, 3)
        if not allowed:
            raise HTTPException(
                status_code=429,
                detail=f"오늘 무료 생성 한도({max_limit}회)를 모두 소진하셨습니다. 내일 다시 시도하시거나 커스텀 API 키를 입력해 주세요."
            )

    job_id = f"job_{uuid.uuid4().hex}"
    is_force = force_refresh.lower() == "true"

    request_data = {
        "url": url,
        "provider": provider,
        "length_preset": length_preset,
        "analogy_preset": analogy_preset,
        "learner_profile": learner_profile,
        "pdf_parsing_method": pdf_parsing_method,
        "force_refresh": is_force,
        "custom_api_key": cleaned_custom_key or None,
        "custom_base_url": cleaned_custom_url or None,
        "user_id": user_id
    }

    # P1-03: 생성 시점에 url과 요청 파라미터(BYOK 키 제외)를 Job에 영속화
    await asyncio.to_thread(create_job, job_id, user_id, url, request_data)
    
    file_paths = []
    allowed_exts = {".pdf", ".txt", ".md"}
    max_file_bytes = 20 * 1024 * 1024  # 20MB
    if files:
        os.makedirs("backend/tmp", exist_ok=True)
        for f in files:
            if f and f.filename:
                ext = os.path.splitext(os.path.basename(f.filename))[1].lower()
                if ext not in allowed_exts:
                    raise HTTPException(
                        status_code=400,
                        detail=f"지원하지 않는 파일 형식입니다({ext}). PDF, TXT, MD 파일만 업로드할 수 있습니다.",
                    )
                safe_name = f"{job_id}_{uuid.uuid4().hex[:8]}{ext}"
                path = os.path.join("backend", "tmp", safe_name)
                written = 0
                with open(path, "wb") as buffer:
                    while True:
                        chunk = f.file.read(1024 * 1024)
                        if not chunk:
                            break
                        written += len(chunk)
                        if written > max_file_bytes:
                            buffer.close()
                            try:
                                os.remove(path)
                            except Exception:
                                pass
                            raise HTTPException(status_code=413, detail="업로드 파일은 최대 20MB까지 허용됩니다.")
                        buffer.write(chunk)
                file_paths.append(path)
            
    await dispatch_guide_job(job_id, request_data, file_paths)

    return {"job_id": job_id, "status": "processing"}

@router.get("/check")
async def check_existing_guide(url: str):
    vid = extract_video_id(url)
    if not vid:
        return {"exists": False}
        
    guides = await asyncio.to_thread(get_all_study_guides)
    for row in guides:
        row_vid = extract_video_id(row.get("url", ""))
        if row_vid == vid:
            return {"exists": True, "job_id": row["id"]}
            
    return {"exists": False}

from backend.constants.presets import (
    normalize_length_preset,
    normalize_analogy_preset,
    extract_video_key
)

def extract_key_for_group(url: Optional[str], title: Optional[str]) -> str:
    """하위 호환용 래퍼 함수"""
    return extract_video_key(url, title)

def build_presets_map(sibling_guides: list, target_title: str) -> dict:
    """형제 가이드 목록을 받아 프리셋 매트릭스 맵(key: length__analogy)을 구성합니다."""
    presets_map = {}
    for g in sibling_guides:
        raw_length = g.get("length_preset")
        raw_analogy = g.get("analogy_preset")
        length = normalize_length_preset(raw_length)
        analogy = normalize_analogy_preset(raw_analogy)
        key = f"{length}__{analogy}"
        
        doc = g.get("document", {})
        chapter_count = len(doc) if isinstance(doc, dict) else 0
        
        g_title = g.get("title", "")
        if not g_title or g_title.strip() == "- YouTube":
            g_title = target_title if target_title and target_title.strip() != "- YouTube" else "YouTube 학습 가이드"
            
        presets_map[key] = {
            "id": g.get("id"),
            "title": g_title,
            "url": g.get("url", ""),
            "date": g.get("date", ""),
            "length_preset": length,
            "analogy_preset": analogy,
            "chapter_count": chapter_count,
            "provider": g.get("provider", ""),
            "image_url": g.get("image_url", ""),
            "video_duration": g.get("video_duration", "")
        }
    return presets_map

@router.get("/presets")
async def get_video_presets(
    job_id: Optional[str] = None,
    url: Optional[str] = None,
    current_user: Optional[dict] = Depends(get_optional_user),
):
    """
    특정 가이드(job_id) 또는 영상 URL에 해당하는 모든 형제 프리셋(9종) 목록을 반환합니다.
    """
    try:
        target_title = ""
        target_url = url or ""
        user_id = current_user.get("id") if current_user else None

        current_guide = None
        if job_id:
            current_guide = get_study_guide(job_id)
            if current_guide:
                # 소유자가 지정된 타인의 가이드인 경우 조회 차단
                guide_owner = current_guide.get("user_id")
                if guide_owner and guide_owner != user_id:
                    raise HTTPException(status_code=404, detail="Guide not found")
                target_url = current_guide.get("url") or target_url
                target_title = current_guide.get("title") or ""

        all_guides = get_all_study_guides(user_id=user_id, include_legacy=False) if user_id else []
        if current_guide and not any(g.get("id") == current_guide.get("id") for g in all_guides):
            all_guides.append(current_guide)
                
        target_key = extract_video_key(target_url, target_title)
        
        sibling_guides = []
        for g in all_guides:
            if not g:
                continue
            g_url = g.get("url", "")
            g_title = g.get("title", "")
            g_key = extract_video_key(g_url, g_title)
            
            if target_key == g_key:
                sibling_guides.append(g)
            elif target_url and g_url and target_url.strip().lower() == g_url.strip().lower():
                sibling_guides.append(g)
            elif target_title and g_title and target_title.strip() == g_title.strip():
                sibling_guides.append(g)
                
        presets_map = build_presets_map(sibling_guides, target_title)
        
        final_title = target_title or (current_guide.get("title") if current_guide else "")
        if not final_title or final_title.strip() == "- YouTube":
            final_title = "YouTube 학습 가이드"
            
        return {
            "url": target_url,
            "title": final_title,
            "current_job_id": job_id,
            "total_presets": len(presets_map),
            "presets": presets_map
        }
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"프리셋 조회 중 오류가 발생했습니다: {str(e)}")

@router.get("/status/{job_id}")
async def check_job_status(job_id: str, current_user: dict = Depends(get_current_user)):
    job = get_job(job_id)
    if not job or job.get("user_id") != current_user.get("id"):
        raise HTTPException(status_code=404, detail="Job not found")
    
    gen_time_sec = None
    if job.get("status") == "completed":
        try:
            guide = get_study_guide(job_id)
            if guide and isinstance(guide, dict) and guide.get("user_id") == current_user.get("id"):
                gen_time_sec = guide.get("generation_time_sec")
        except Exception as e:
            print(f"[check_job_status] Failed to fetch generation_time_sec for {job_id}: {e}")
            
    raw_err = (job.get("error") or "").strip()
    safe_error_summary = raw_err.splitlines()[0][:240] if raw_err else ""

    return {
        "job_id": job_id,
        "status": job["status"],
        "progress": job["progress"],
        "progress_detail": job.get("progress_detail"),
        "generation_time_sec": gen_time_sec,
        "error": safe_error_summary
    }

@router.get("/result/{job_id}")
async def get_job_result(job_id: str, current_user: dict = Depends(get_current_user)):
    owner_id = current_user.get("id")
    guide = get_study_guide(job_id)
    if guide:
        if guide.get("user_id") != owner_id:
            raise HTTPException(status_code=404, detail="Job not found")
        # Ensure job_id is returned for backwards compatibility
        guide["job_id"] = guide["id"]
        return guide
        
    # If not in history, check active jobs
    job = get_job(job_id)
    if not job or job.get("user_id") != owner_id:
        raise HTTPException(status_code=404, detail="Job not found")
        
    if job["status"] != "completed":
        raise HTTPException(status_code=400, detail="Job is not completed yet")
    return {
        "job_id": job_id,
        "document": job.get("document", {}),
        "notes": job.get("notes", []),
        "title": job.get("title", "AI 맞춤형 학습 가이드"),
        "image_url": job.get("image_url", "https://images.unsplash.com/photo-1517842645767-c639042777db?q=80&w=800&auto=format&fit=crop"),
        "url": job.get("url", ""),
        "profile_message": job.get("profile_message", "")
    }

@router.delete("/{job_id}")
async def delete_guide_item(job_id: str, current_user: dict = Depends(get_current_user)):
    deleted = delete_study_guide(job_id, owner_user_id=current_user.get("id"))
    if not deleted:
        raise HTTPException(status_code=404, detail="Job not found")
    return {"status": "success", "message": "Guide deleted successfully"}

@router.post("/{job_id}/cancel")
async def cancel_guide_job(job_id: str, current_user: dict = Depends(get_current_user)):
    job = get_job(job_id)
    if not job or job.get("user_id") != current_user.get("id"):
        raise HTTPException(status_code=404, detail="Job not found")
    cancel_job(job_id)
    return {"status": "success", "message": "Job cancelled successfully"}

@router.get("/quota")
def get_quota_status(request: Request, current_user: Optional[dict] = Depends(get_optional_user)):
    """현재 사용자의 오늘 생성 횟수 및 잔여 쿼터를 반환합니다."""
    if _is_quota_bypassed():
        return {
            "date": datetime.now(timezone.utc).strftime("%Y-%m-%d"),
            "used": 0,
            "max": 9999,
            "remaining": 9999,
            "is_unlimited": True
        }
    quota_target = _resolve_quota_bucket(request, current_user.get("id") if current_user else None)
    return get_user_daily_usage(quota_target, max_daily=3)

@router.get("/history")
def get_history(current_user: Optional[dict] = Depends(get_optional_user)):
    """Returns history items owned by the authenticated user. Anonymous requests receive an empty list."""
    if not current_user or not current_user.get("id"):
        return []
    user_id = current_user.get("id")
    history = get_all_study_guides(user_id=user_id, include_legacy=False)
    # Strip document content for the list view
    summary_history = []
    for item in history:
        summary_item = {
            "id": item["id"],
            "user_id": item.get("user_id"),
            "url": item.get("url", ""),
            "title": item.get("title", "Unknown Title"),
            "image_url": item.get("image_url", "https://images.unsplash.com/photo-1517842645767-c639042777db?q=80&w=800&auto=format&fit=crop"),
            "date": item.get("date", ""),
            "provider": item.get("provider", ""),
            "learning_profile": item.get("learning_profile"),
            "chapter_count": len(item.get("document", {})),
            "length_preset": item.get("length_preset"),
            "analogy_preset": item.get("analogy_preset"),
            "generation_time_sec": item.get("generation_time_sec"),
            "video_duration": item.get("video_duration")
        }
        summary_history.append(summary_item)
    return summary_history

class AskRequest(BaseModel):
    selected_text: str
    context: str
    question: str
    provider: str
    learner_profile: str = ""

@router.post("/ask")
async def ask_question(request: AskRequest, current_user: dict = Depends(get_current_user)):
    from backend.services.llm import generate_answer
    try:
        loop = asyncio.get_event_loop()
        answer = await loop.run_in_executor(None, generate_answer, request.selected_text, request.context, request.question, request.provider, request.learner_profile)
        return {"answer": answer}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

class UpdateDocumentRequest(BaseModel):
    document: dict
    notes: list = []

def process_latest_note_evaluation(job_id: str, latest_note: dict):
    # Evaluation feature disabled (Option B Rollback)
    pass

@router.put("/update/{job_id}")
async def update_document(
    job_id: str,
    request: UpdateDocumentRequest,
    background_tasks: BackgroundTasks,
    current_user: dict = Depends(get_current_user),
):
    owner_id = current_user.get("id")
    updated = update_study_guide_notes(job_id, request.document, request.notes, owner_user_id=owner_id)
            
    if not updated:
        job = get_job(job_id)
        if job and job.get("user_id") == owner_id and job["status"] == "completed":
            # For in-memory jobs not yet persisted, we can't easily update via DB
            pass
        else:
            raise HTTPException(status_code=404, detail="Job history not found")
        
    if request.notes:
        background_tasks.add_task(process_latest_note_evaluation, job_id, request.notes[-1])
        
    return {"status": "success"}
