import json
import os
import threading
from typing import Dict, Any, List, Optional, Union
from datetime import datetime, timedelta, timezone
from backend.data.database import SessionLocal, engine
from backend.data.models import Base, Job, JobCheckpoint, StudyGuide, BatchJob, BatchVideoItem, UserUsage, SystemConfig

from sqlalchemy import text, or_, inspect
from sqlalchemy.exc import IntegrityError

_QUOTA_LOCK = threading.Lock()

# Lazy / idempotent schema initialization flag
_schema_initialized = False

def init_db_schema() -> None:
    """DB 테이블 및 누락된 컬럼을 안전하게 검사하고 초기화합니다 (멱등성 보장)."""
    global _schema_initialized
    if _schema_initialized:
        return
    try:
        Base.metadata.create_all(bind=engine)
        inspector = inspect(engine)
        
        # 1. batch_jobs 테이블 검사
        batch_cols = {c["name"] for c in inspector.get_columns("batch_jobs")}
        allowed_batch_cols = {
            "logs": "TEXT DEFAULT '[]'",
            "remote_url": "TEXT",
            "sync_key": "TEXT"
        }
        with engine.begin() as conn:
            for col, col_type in allowed_batch_cols.items():
                if col not in batch_cols:
                    conn.execute(text(f"ALTER TABLE batch_jobs ADD COLUMN {col} {col_type}"))
                    
        # 2. study_guides 테이블의 video_id, user_id, chapter_metadata 컬럼 검사
        guide_cols = {c["name"] for c in inspector.get_columns("study_guides")}
        with engine.begin() as conn:
            if "video_id" not in guide_cols:
                conn.execute(text("ALTER TABLE study_guides ADD COLUMN video_id VARCHAR"))
            if "user_id" not in guide_cols:
                conn.execute(text("ALTER TABLE study_guides ADD COLUMN user_id VARCHAR"))
            if "chapter_metadata" not in guide_cols:
                conn.execute(text("ALTER TABLE study_guides ADD COLUMN chapter_metadata TEXT"))
                
        # 3. jobs 테이블의 user_id, request_payload, updated_at 컬럼 검사
        job_cols = {c["name"] for c in inspector.get_columns("jobs")}
        with engine.begin() as conn:
            if "user_id" not in job_cols:
                conn.execute(text("ALTER TABLE jobs ADD COLUMN user_id VARCHAR"))
            if "request_payload" not in job_cols:
                conn.execute(text("ALTER TABLE jobs ADD COLUMN request_payload TEXT"))
            if "updated_at" not in job_cols:
                conn.execute(text("ALTER TABLE jobs ADD COLUMN updated_at TIMESTAMP"))

        _schema_initialized = True
    except Exception as e:
        print(f"[DB Schema Init Notice] {e}")

# 안전한 최초 1회 초기화 (오류 발생 시 앱 중단 없이 로깅)
init_db_schema()


def _format_datetime(val) -> str:
    """datetime 객체 또는 ISO 문자열을 안전하게 ISO 포맷 문자열로 통일합니다."""
    if val is None:
        return ""
    if hasattr(val, "isoformat"):
        return val.isoformat()
    return str(val)

def _parse_datetime(val) -> datetime:
    """문자열 또는 None을 datetime 객체로 안전하게 변환합니다."""
    if val is None:
        return datetime.now(timezone.utc)
    if isinstance(val, datetime):
        return val
    try:
        return datetime.fromisoformat(str(val))
    except Exception:
        return datetime.now(timezone.utc)

def get_study_guide(job_id: str) -> dict:
    with SessionLocal() as db:
        guide = db.query(StudyGuide).filter(StudyGuide.id == job_id).first()
        if not guide:
            return None
            
        try:
            profile = json.loads(guide.learning_profile) if guide.learning_profile and guide.learning_profile.strip() else None
        except:
            profile = None
            
        try:
            document = json.loads(guide.document) if guide.document and guide.document.strip() else {}
        except:
            document = {}
            
        try:
            notes = json.loads(guide.notes) if guide.notes and guide.notes.strip() else []
        except:
            notes = []
            
        try:
            chapter_metadata = json.loads(guide.chapter_metadata) if getattr(guide, "chapter_metadata", None) and guide.chapter_metadata.strip() else {}
        except Exception:
            chapter_metadata = {}

        return {
            "id": guide.id,
            "user_id": guide.user_id,
            "url": guide.url,
            "title": guide.title,
            "image_url": guide.image_url,
            "date": _format_datetime(guide.created_at),
            "provider": guide.provider,
            "document": document,
            "notes": notes,
            "learning_profile": profile,
            "profile_message": guide.profile_message,
            "generation_time_sec": guide.generation_time_sec,
            "length_preset": guide.length_preset,
            "analogy_preset": guide.analogy_preset,
            "video_duration": guide.video_duration,
            "chapter_metadata": chapter_metadata,
        }

def update_study_guide_notes(
    job_id: str,
    document: dict,
    notes: list,
    owner_user_id: Optional[str] = None,
) -> bool:
    with SessionLocal() as db:
        query = db.query(StudyGuide).filter(StudyGuide.id == job_id)
        if owner_user_id is not None:
            query = query.filter(StudyGuide.user_id == owner_user_id)
        guide = query.first()
        if not guide:
            return False
            
        guide.document = json.dumps(document, ensure_ascii=False)
        guide.notes = json.dumps(notes, ensure_ascii=False)
        db.commit()
        return True

def create_job(
    job_id: str,
    user_id: Optional[str] = None,
    url: Optional[str] = None,
    request_payload: Optional[Dict[str, Any]] = None,
) -> None:
    safe_payload_json = None
    if isinstance(request_payload, dict):
        # 보안: BYOK 키 등 민감 필드는 DB에 저장하지 않음 (재시작 시 판별용 불리언 플래그만 기록)
        sanitized = {
            k: v for k, v in request_payload.items()
            if k not in ("custom_api_key", "custom_base_url")
        }
        if request_payload.get("custom_api_key"):
            sanitized["has_byok"] = True
        safe_payload_json = json.dumps(sanitized, ensure_ascii=False)
    now = datetime.now(timezone.utc)
    with SessionLocal() as db:
        new_job = Job(
            id=job_id,
            user_id=user_id,
            url=(url.strip() if isinstance(url, str) and url.strip() else None),
            request_payload=safe_payload_json,
            status="pending",
            progress="",
            created_at=now,
            updated_at=now,
        )
        db.add(new_job)
        db.commit()

def update_job_status(job_id: str, status: str, progress: Union[str, dict] = "") -> None:
    with SessionLocal() as db:
        job = db.query(Job).filter(Job.id == job_id).first()
        if job:
            job.status = status
            if progress:
                if isinstance(progress, dict):
                    job.progress = json.dumps(progress, ensure_ascii=False)
                else:
                    job.progress = str(progress)
            job.updated_at = datetime.now(timezone.utc)
            db.commit()


def list_pending_jobs(limit: int = 20) -> List[Dict[str, Any]]:
    """N3: 기동 시 자동 재인입할 pending 상태의 Job 목록을 오래된 순으로 조회합니다."""
    with SessionLocal() as db:
        rows = (
            db.query(Job)
            .filter(Job.status == "pending")
            .order_by(Job.created_at.asc())
            .limit(max(1, int(limit)))
            .all()
        )
        result = []
        for job in rows:
            parsed_payload = None
            raw_payload = getattr(job, "request_payload", None)
            if raw_payload and isinstance(raw_payload, str) and raw_payload.strip():
                try:
                    parsed_payload = json.loads(raw_payload)
                except Exception:
                    parsed_payload = None
            result.append({
                "id": job.id,
                "user_id": job.user_id,
                "url": job.url,
                "request_payload": parsed_payload,
            })
        return result

def finish_job(job_id: str, document: Dict[str, str], url: str = None, title: str = None) -> None:
    with SessionLocal() as db:
        job = db.query(Job).filter(Job.id == job_id).first()
        if job:
            job.status = "completed"
            job.progress = json.dumps({
                "step_index": 4,
                "total_steps": 4,
                "step_title": "가이드 완성",
                "percent": 100,
                "text": "가이드 생성 완료!",
                "chapters_completed": len(document) if document else 0,
                "total_chapters": len(document) if document else 0
            }, ensure_ascii=False)
            job.document = json.dumps(document, ensure_ascii=False)
            job.url = url
            job.title = title
            db.commit()

def fail_job(job_id: str, error_message: str) -> None:
    with SessionLocal() as db:
        job = db.query(Job).filter(Job.id == job_id).first()
        if job:
            job.status = "failed"
            job.error = error_message
            job.updated_at = datetime.now(timezone.utc)
            db.commit()

def get_job(job_id: str) -> Dict[str, Any]:
    with SessionLocal() as db:
        job = db.query(Job).filter(Job.id == job_id).first()
        if not job:
            return None
            
        raw_progress = job.progress or ""
        progress_detail = None
        progress_text = raw_progress

        if raw_progress.startswith("{") and raw_progress.endswith("}"):
            try:
                progress_detail = json.loads(raw_progress)
                if isinstance(progress_detail, dict):
                    progress_text = progress_detail.get("text", raw_progress)
                else:
                    progress_detail = None
            except Exception:
                progress_detail = None

        parsed_payload = None
        if getattr(job, "request_payload", None):
            try:
                parsed_payload = json.loads(job.request_payload)
            except Exception:
                parsed_payload = None

        job_dict = {
            "id": job.id,
            "user_id": job.user_id,
            "status": job.status,
            "progress": progress_text,
            "progress_detail": progress_detail,
            "document": json.loads(job.document) if job.document else {},
            "url": job.url,
            "title": job.title,
            "request_payload": parsed_payload,
            "error": job.error,
            "created_at": _format_datetime(job.created_at),
            "updated_at": _format_datetime(getattr(job, "updated_at", None) or job.created_at),
        }
        return job_dict

def cancel_job(job_id: str) -> None:
    with SessionLocal() as db:
        job = db.query(Job).filter(Job.id == job_id).first()
        if job:
            job.status = "cancelled"
            job.progress = "작업이 중단되었습니다."
            db.commit()

def save_chapter_checkpoint(job_id: str, section_title: str, content: str) -> None:
    with SessionLocal() as db:
        checkpoint = db.query(JobCheckpoint).filter(JobCheckpoint.job_id == job_id, JobCheckpoint.section_title == section_title).first()
        if checkpoint:
            checkpoint.content = content
        else:
            checkpoint = JobCheckpoint(job_id=job_id, section_title=section_title, content=content)
            db.add(checkpoint)
        db.commit()

def get_completed_chapters(job_id: str) -> Dict[str, str]:
    with SessionLocal() as db:
        checkpoints = db.query(JobCheckpoint).filter(JobCheckpoint.job_id == job_id).all()
        return {cp.section_title: cp.content for cp in checkpoints}

def save_study_guide(
    job_id_or_dto: Any = None, 
    url: str = "", 
    title: str = "", 
    image_url: str = "", 
    provider: str = "", 
    document: dict = None, 
    learning_profile: str = "", 
    profile_message: str = "", 
    generation_time_sec: int = 0, 
    length_preset: str = None, 
    analogy_preset: str = None, 
    video_duration: str = None,
    user_id: str = None,
    chapter_metadata: Optional[dict] = None,
    **kwargs
) -> None:
    """
    학습 가이드를 DB에 저장하거나 갱신합니다.
    StudyGuideCreateDTO 객체 또는 개별 위치 인자를 모두 유연하게 수용합니다.
    """
    from backend.schemas.guide import StudyGuideCreateDTO
    if isinstance(job_id_or_dto, StudyGuideCreateDTO):
        job_id = job_id_or_dto.job_id
        url = job_id_or_dto.url
        title = job_id_or_dto.title
        image_url = job_id_or_dto.image_url
        provider = job_id_or_dto.provider
        document = job_id_or_dto.document
        learning_profile = job_id_or_dto.learning_profile
        profile_message = job_id_or_dto.profile_message
        generation_time_sec = job_id_or_dto.generation_time_sec
        length_preset = job_id_or_dto.length_preset
        analogy_preset = job_id_or_dto.analogy_preset
        video_duration = job_id_or_dto.video_duration
        user_id = getattr(job_id_or_dto, "user_id", None) or user_id
    else:
        job_id = str(job_id_or_dto or kwargs.get("job_id", ""))
        user_id = user_id or kwargs.get("user_id")

    with SessionLocal() as db:
        from backend.services.video import extract_video_id
        vid = extract_video_id(url) if url else None
        
        doc_json = json.dumps(document or {}, ensure_ascii=False)
        notes_json = json.dumps([], ensure_ascii=False)
        meta_json = json.dumps(chapter_metadata, ensure_ascii=False) if isinstance(chapter_metadata, dict) else None
        
        guide = db.query(StudyGuide).filter(StudyGuide.id == job_id).first()
        if guide:
            guide.video_id = vid
            guide.url = url or ""
            guide.title = title or ""
            guide.image_url = image_url or ""
            guide.provider = provider or "youtube"
            guide.document = doc_json
            guide.learning_profile = learning_profile or ""
            guide.profile_message = profile_message or ""
            guide.generation_time_sec = generation_time_sec or 0
            guide.length_preset = length_preset
            guide.analogy_preset = analogy_preset
            guide.video_duration = video_duration
            if meta_json is not None:
                guide.chapter_metadata = meta_json
            if user_id:
                guide.user_id = user_id
            if not guide.notes:
                guide.notes = notes_json
        else:
            guide = StudyGuide(
                id=job_id, user_id=user_id, video_id=vid, url=url or "", title=title or "", image_url=image_url or "", provider=provider or "youtube",
                document=doc_json, learning_profile=learning_profile or "", profile_message=profile_message or "",
                generation_time_sec=generation_time_sec or 0, length_preset=length_preset,
                analogy_preset=analogy_preset, video_duration=video_duration, notes=notes_json,
                chapter_metadata=meta_json,
            )
            db.add(guide)
        db.commit()

def get_all_study_guides(user_id: Optional[str] = None, include_legacy: bool = False) -> list:
    with SessionLocal() as db:
        query = db.query(StudyGuide)
        if user_id:
            if include_legacy:
                query = query.filter(or_(StudyGuide.user_id == user_id, StudyGuide.user_id == None))
            else:
                query = query.filter(StudyGuide.user_id == user_id)
        guides = query.order_by(StudyGuide.created_at.desc()).all()
        
        result = []
        for guide in guides:
            try:
                profile = json.loads(guide.learning_profile) if guide.learning_profile and guide.learning_profile.strip() else None
            except:
                profile = None
                
            try:
                document = json.loads(guide.document) if guide.document and guide.document.strip() else {}
            except:
                document = {}
                
            guide_dict = {
                "id": guide.id,
                "user_id": guide.user_id,
                "url": guide.url,
                "title": guide.title,
                "image_url": guide.image_url,
                "date": _format_datetime(guide.created_at),
                "provider": guide.provider,
                "document": document,
                "learning_profile": profile,
                "length_preset": guide.length_preset,
                "analogy_preset": guide.analogy_preset,
                "generation_time_sec": guide.generation_time_sec,
                "video_duration": guide.video_duration
            }
            result.append(guide_dict)
        return result

def check_and_increment_quota(user_id: str, max_daily: int = 3) -> tuple[bool, int, int]:
    """
    유저의 일일 가이드 생성 쿼터를 확인하고 원자적으로 1 증가시킵니다 (P1-11).
    - INSERT 충돌(IntegrityError) 방어 + 조건부 UPDATE(WHERE generation_count < max_daily)로
      동시 다중 요청에서도 정확히 max_daily 건만 허용합니다.
    반환값: (is_allowed, current_count, max_limit)
    """
    if not user_id:
        user_id = "anonymous"

    date_str = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    usage_id = f"{user_id}:{date_str}"
    now = datetime.now(timezone.utc)

    with _QUOTA_LOCK:
        with SessionLocal() as db:
            # 1. 레코드가 없으면 안전하게 초기 행 삽입 (경합 시 IntegrityError 무시)
            exists = db.query(UserUsage.id).filter(UserUsage.id == usage_id).first()
            if not exists:
                try:
                    db.add(UserUsage(id=usage_id, user_id=user_id, date=date_str, generation_count=0, updated_at=now))
                    db.commit()
                except IntegrityError:
                    db.rollback()

            # 2. 조건부 원자적 UPDATE (generation_count < max_daily)
            updated_rows = (
                db.query(UserUsage)
                .filter(UserUsage.id == usage_id, UserUsage.generation_count < max_daily)
                .update(
                    {
                        UserUsage.generation_count: UserUsage.generation_count + 1,
                        UserUsage.updated_at: now,
                    },
                    synchronize_session=False,
                )
            )
            db.commit()

            usage = db.query(UserUsage).filter(UserUsage.id == usage_id).first()
            current_count = usage.generation_count if usage else 0
            return (updated_rows == 1), current_count, max_daily

def get_user_daily_usage(user_id: str, max_daily: int = 3) -> dict:
    """유저의 오늘 사용량과 남은 횟수를 반환합니다."""
    if not user_id:
        user_id = "anonymous"
        
    date_str = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    usage_id = f"{user_id}:{date_str}"
    
    with SessionLocal() as db:
        usage = db.query(UserUsage).filter(UserUsage.id == usage_id).first()
        current_count = usage.generation_count if usage else 0
        remaining = max(0, max_daily - current_count)
        return {
            "date": date_str,
            "used": current_count,
            "max": max_daily,
            "remaining": remaining
        }

def delete_study_guide(job_id: str, owner_user_id: Optional[str] = None) -> bool:
    with SessionLocal() as db:
        query = db.query(StudyGuide).filter(StudyGuide.id == job_id)
        if owner_user_id is not None:
            query = query.filter(StudyGuide.user_id == owner_user_id)
        guide = query.first()
        if guide:
            db.delete(guide)
            db.commit()
            return True
        return False

# ==================== ADMIN DASHBOARD MANAGEMENT ====================

def get_admin_jobs(limit: int = 50, offset: int = 0, status: Optional[str] = None, search: Optional[str] = None) -> dict:
    """관리자용 전체 Job 목록을 페이징, 상태 필터링, 검색어로 조회합니다."""
    with SessionLocal() as db:
        query = db.query(Job)
        if status and status.lower() != "all":
            query = query.filter(Job.status == status.lower())
        if search and search.strip():
            s = f"%{search.strip()}%"
            query = query.filter(or_(Job.id.ilike(s), Job.title.ilike(s), Job.url.ilike(s), Job.user_id.ilike(s)))
            
        total_count = query.count()
        jobs = query.order_by(Job.created_at.desc()).offset(offset).limit(limit).all()
        
        result_items = []
        for j in jobs:
            result_items.append({
                "id": j.id,
                "user_id": j.user_id,
                "status": j.status or "unknown",
                "progress": j.progress or "",
                "url": j.url or "",
                "title": j.title or "제목 없음",
                "error": j.error,
                "created_at": _format_datetime(j.created_at)
            })
            
        return {
            "total": total_count,
            "items": result_items,
            "limit": limit,
            "offset": offset
        }

def retry_job(job_id: str) -> Optional[dict]:
    """
    실패하거나 중단된 Job을 검증 후 pending으로 리셋합니다 (P1-03).
    - URL이 없으면 상태를 변경하지 않고 ValueError를 발생시켜 pending 방치를 방지합니다.
    """
    with SessionLocal() as db:
        job = db.query(Job).filter(Job.id == job_id).first()
        if not job:
            return None

        parsed_payload = {}
        if getattr(job, "request_payload", None):
            try:
                parsed_payload = json.loads(job.request_payload) or {}
            except Exception:
                parsed_payload = {}

        effective_url = (job.url or parsed_payload.get("url") or "").strip()
        if not effective_url:
            raise ValueError("작업에 등록된 URL 정보가 없어 재시도할 수 없습니다.")

        job.url = effective_url
        job.status = "pending"
        job.progress = "작업 재시도 대기 중..."
        job.error = None
        job.updated_at = datetime.now(timezone.utc)
        db.commit()
        return {
            "id": job.id,
            "url": job.url,
            "user_id": job.user_id,
            "status": job.status,
            "request_payload": parsed_payload,
        }


def reap_stale_jobs(stale_minutes: int = 15) -> int:
    """
    heartbeat(updated_at)가 stale_minutes 이상 갱신되지 않은 진행 중(고아) Job을 failed로 정리합니다 (P1-04).
    """
    active_statuses = (
        "pending",
        "processing",
        "transcribing",
        "analyzing_context",
        "generating_outline",
        "generating_chapters",
        "finalizing",
    )
    now = datetime.now(timezone.utc)
    cutoff = now - timedelta(minutes=max(0, stale_minutes))
    reaped = 0

    with SessionLocal() as db:
        candidates = db.query(Job).filter(Job.status.in_(active_statuses)).all()
        for job in candidates:
            last_beat = getattr(job, "updated_at", None) or job.created_at
            if last_beat is None:
                is_stale = True
            else:
                if last_beat.tzinfo is None:
                    last_beat = last_beat.replace(tzinfo=timezone.utc)
                is_stale = last_beat <= cutoff
            if is_stale:
                job.status = "failed"
                job.error = "서버 재시작 또는 작업 응답 시간 초과로 자동 중단되었습니다."
                job.updated_at = now
                reaped += 1
        if reaped > 0:
            db.commit()
    return reaped

def delete_job(job_id: str) -> bool:
    """Job 및 연관된 Checkpoint 레코드를 삭제합니다."""
    with SessionLocal() as db:
        job = db.query(Job).filter(Job.id == job_id).first()
        if not job:
            return False
        # 체크포인트 삭제
        db.query(JobCheckpoint).filter(JobCheckpoint.job_id == job_id).delete()
        db.delete(job)
        db.commit()
        return True

def get_all_user_usages(target_date: Optional[str] = None, limit: int = 50) -> List[dict]:
    """모든 사용자의 쿼터 사용 현황을 조회합니다."""
    if not target_date:
        target_date = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    with SessionLocal() as db:
        usages = db.query(UserUsage).filter(UserUsage.date == target_date).order_by(UserUsage.generation_count.desc()).limit(limit).all()
        result = []
        for u in usages:
            result.append({
                "id": u.id,
                "user_id": u.user_id,
                "date": u.date,
                "generation_count": u.generation_count,
                "updated_at": _format_datetime(u.updated_at)
            })
        return result

def reset_user_quota(user_id: str, target_date: Optional[str] = None) -> bool:
    """특정 사용자의 당일 생성 카운트를 0으로 초기화합니다."""
    if not target_date:
        target_date = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    usage_id = f"{user_id}:{target_date}"
    with SessionLocal() as db:
        usage = db.query(UserUsage).filter(UserUsage.id == usage_id).first()
        if usage:
            usage.generation_count = 0
            usage.updated_at = datetime.now(timezone.utc)
            db.commit()
            return True
        else:
            # 아직 레코드가 없다면 0 카운트 레코드 생성
            usage = UserUsage(id=usage_id, user_id=user_id, date=target_date, generation_count=0)
            db.add(usage)
            db.commit()
            return True

def get_admin_study_guides(limit: int = 50, offset: int = 0, search: Optional[str] = None) -> dict:
    """관리자용 StudyGuide 목록을 페이징 및 검색하여 반환합니다."""
    with SessionLocal() as db:
        query = db.query(StudyGuide)
        if search and search.strip():
            s = f"%{search.strip()}%"
            query = query.filter(or_(StudyGuide.id.ilike(s), StudyGuide.title.ilike(s), StudyGuide.url.ilike(s), StudyGuide.user_id.ilike(s)))
        total_count = query.count()
        guides = query.order_by(StudyGuide.created_at.desc()).offset(offset).limit(limit).all()
        items = []
        for g in guides:
            items.append({
                "id": g.id,
                "user_id": g.user_id,
                "video_id": g.video_id,
                "url": g.url,
                "title": g.title or "제목 없음",
                "image_url": g.image_url,
                "provider": g.provider,
                "generation_time_sec": g.generation_time_sec,
                "created_at": _format_datetime(g.created_at)
            })
        return {
            "total": total_count,
            "items": items,
            "limit": limit,
            "offset": offset
        }

# ==================== BATCH JOB MANAGEMENT ====================

def create_batch_job(
    batch_id: str,
    url: str,
    title: str = "",
    provider: str = "Google Gemini",
    max_limit: int = 30,
    exclude_shorts: bool = True,
    force_refresh: bool = False,
    remote_url: str = None,
    sync_key: str = None
) -> dict:
    with SessionLocal() as db:
        now_dt = datetime.now(timezone.utc)
        initial_log = json.dumps([
            {"timestamp": now_dt.isoformat(), "message": "배치 작업이 생성되었습니다. 수집을 준비합니다.", "level": "info"}
        ], ensure_ascii=False)
        
        existing = db.query(BatchJob).filter(BatchJob.id == batch_id).first()
        if existing:
            existing.url = url or ""
            existing.title = title or existing.title
            existing.provider = provider or "Google Gemini"
            existing.max_limit = max_limit or 30
            existing.exclude_shorts = 1 if exclude_shorts else 0
            existing.force_refresh = 1 if force_refresh else 0
            existing.remote_url = remote_url or existing.remote_url
            existing.sync_key = sync_key or existing.sync_key
            existing.status = "pending"
            existing.logs = initial_log
            existing.updated_at = now_dt
        else:
            job = BatchJob(
                id=batch_id,
                url=url or "",
                title=title or "유튜브 일괄 생성 작업",
                total_videos=0,
                completed_videos=0,
                failed_videos=0,
                skipped_videos=0,
                status="pending",
                sync_status="idle",
                sync_error=None,
                provider=provider or "Google Gemini",
                force_refresh=1 if force_refresh else 0,
                exclude_shorts=1 if exclude_shorts else 0,
                max_limit=max_limit or 30,
                remote_url=remote_url,
                sync_key=sync_key,
                logs=initial_log,
                created_at=now_dt,
                updated_at=now_dt
            )
            db.add(job)
        db.commit()
        return get_batch_job(batch_id)


def append_batch_log(batch_id: str, message: str, level: str = "info") -> None:
    """배치 작업에 실시간 로그 항목을 추가합니다 (동시성/예외 방어)."""
    if not batch_id:
        return
    try:
        with SessionLocal() as db:
            job = db.query(BatchJob).filter(BatchJob.id == batch_id).first()
            if not job:
                return
            now_str = datetime.now().isoformat()
            log_list = []
            if job.logs:
                try:
                    loaded = json.loads(job.logs)
                    if isinstance(loaded, list):
                        log_list = loaded
                except Exception:
                    log_list = []
                
            log_list.append({
                "timestamp": now_str,
                "message": str(message or ""),
                "level": level or "info"
            })
            # 최대 최근 300개 로그 유지
            if len(log_list) > 300:
                log_list = log_list[-300:]
                
            job.logs = json.dumps(log_list, ensure_ascii=False)
            job.updated_at = datetime.now(timezone.utc)
            db.commit()
    except Exception as e:
        print(f"[Batch Log Warning] Failed to append log for batch {batch_id}: {e}")

def update_batch_job_status(batch_id: str, status: str = None, total: int = None, completed: int = None, failed: int = None, skipped: int = None, error: str = None, title: str = None) -> None:
    with SessionLocal() as db:
        job = db.query(BatchJob).filter(BatchJob.id == batch_id).first()
        if not job:
            return
        if status is not None:
            job.status = status
        if total is not None:
            job.total_videos = total
        if completed is not None:
            job.completed_videos = completed
        if failed is not None:
            job.failed_videos = failed
        if skipped is not None:
            job.skipped_videos = skipped
        if error is not None:
            job.error = error
        if title is not None:
            job.title = title
        job.updated_at = datetime.now(timezone.utc)
        db.commit()

def update_batch_job_sync(batch_id: str, sync_status: str, sync_error: str = None) -> None:
    with SessionLocal() as db:
        job = db.query(BatchJob).filter(BatchJob.id == batch_id).first()
        if not job:
            return
        job.sync_status = sync_status
        job.sync_error = sync_error
        job.updated_at = datetime.now(timezone.utc)
        db.commit()

def get_batch_job(batch_id: str) -> Optional[dict]:
    with SessionLocal() as db:
        job = db.query(BatchJob).filter(BatchJob.id == batch_id).first()
        if not job:
            return None
            
        try:
            log_list = json.loads(job.logs) if job.logs else []
        except:
            log_list = []
            
        return {
            "id": job.id,
            "url": job.url,
            "title": job.title,
            "total_videos": job.total_videos or 0,
            "completed_videos": job.completed_videos or 0,
            "failed_videos": job.failed_videos or 0,
            "skipped_videos": job.skipped_videos or 0,
            "status": job.status or "pending",
            "sync_status": job.sync_status or "idle",
            "sync_error": job.sync_error,
            "provider": job.provider,
            "force_refresh": bool(job.force_refresh),
            "exclude_shorts": bool(job.exclude_shorts),
            "max_limit": job.max_limit or 30,
            "remote_url": job.remote_url,
            "sync_key": job.sync_key,
            "error": job.error,
            "logs": log_list,
            "created_at": _format_datetime(job.created_at),
            "updated_at": _format_datetime(job.updated_at)
        }

def get_all_batch_jobs() -> List[dict]:

    with SessionLocal() as db:
        jobs = db.query(BatchJob).order_by(BatchJob.created_at.desc()).all()
        result = []
        for job in jobs:
            result.append({
                "id": job.id,
                "url": job.url,
                "title": job.title,
                "total_videos": job.total_videos or 0,
                "completed_videos": job.completed_videos or 0,
                "failed_videos": job.failed_videos or 0,
                "skipped_videos": job.skipped_videos or 0,
                "status": job.status or "pending",
                "sync_status": job.sync_status or "idle",
                "sync_error": job.sync_error,
                "provider": job.provider,
                "force_refresh": bool(job.force_refresh),
                "exclude_shorts": bool(job.exclude_shorts),
                "max_limit": job.max_limit or 30,
                "remote_url": job.remote_url,
                "sync_key": job.sync_key,
                "error": job.error,
                "created_at": _format_datetime(job.created_at),
                "updated_at": _format_datetime(job.updated_at)
            })
        return result

def cancel_batch_job(batch_id: str) -> None:
    with SessionLocal() as db:
        job = db.query(BatchJob).filter(BatchJob.id == batch_id).first()
        if job:
            job.status = "cancelled"
            job.updated_at = datetime.now(timezone.utc)
            db.commit()

def create_batch_video_items(batch_id: str, videos: List[dict]) -> List[dict]:
    with SessionLocal() as db:
        now_dt = datetime.now(timezone.utc)
        items = []
        for v in videos:
            vid = v.get("id") or v.get("video_id") or ""
            item_id = f"{batch_id}_{vid}"
            # Check existing item
            existing = db.query(BatchVideoItem).filter(BatchVideoItem.id == item_id).first()
            if not existing:
                item = BatchVideoItem(
                    id=item_id,
                    batch_job_id=batch_id,
                    video_id=vid,
                    url=v.get("url") or f"https://www.youtube.com/watch?v={vid}",
                    title=v.get("title") or "",
                    duration=str(v.get("duration") or ""),
                    status="pending",
                    error=None,
                    sync_status="pending",
                    presets_generated=0,
                    created_at=now_dt,
                    updated_at=now_dt
                )
                db.add(item)
        db.commit()
    return get_batch_video_items(batch_id)

def update_batch_video_item(item_id: str, status: str = None, error: str = None, presets_generated: int = None, sync_status: str = None) -> None:
    with SessionLocal() as db:
        item = db.query(BatchVideoItem).filter(BatchVideoItem.id == item_id).first()
        if not item:
            return
        if status is not None:
            item.status = status
        if error is not None:
            item.error = error
        if presets_generated is not None:
            item.presets_generated = presets_generated
        if sync_status is not None:
            item.sync_status = sync_status
        item.updated_at = datetime.now(timezone.utc)
        db.commit()

def get_batch_video_items(batch_id: str) -> List[dict]:
    with SessionLocal() as db:
        items = db.query(BatchVideoItem).filter(BatchVideoItem.batch_job_id == batch_id).order_by(BatchVideoItem.created_at.asc(), BatchVideoItem.id.asc()).all()
        result = []

        for item in items:
            result.append({
                "id": item.id,
                "batch_job_id": item.batch_job_id,
                "video_id": item.video_id,
                "url": item.url,
                "title": item.title or "",
                "duration": item.duration or "",
                "status": item.status or "pending",
                "error": item.error,
                "sync_status": item.sync_status or "pending",
                "presets_generated": item.presets_generated or 0,
                "created_at": _format_datetime(item.created_at),
                "updated_at": _format_datetime(item.updated_at)
            })
        return result

def get_all_presets_for_video(video_url: str) -> List[dict]:
    """해당 비디오 URL에 대해 생성되어 저장된 모든 프리셋 가이드 목록을 반환합니다."""
    if not video_url:
        return []
        
    with SessionLocal() as db:
        from backend.services.video import extract_video_id
        target_vid = extract_video_id(video_url) if video_url else ""
        
        # DB 레벨 필터링: video_id 인덱스 컬럼 또는 완전 일치 url을 사용하여 와일드카드 주입 및 풀스캔 방지
        if target_vid:
            guides = db.query(StudyGuide).filter(
                or_(StudyGuide.video_id == target_vid, StudyGuide.url == video_url)
            ).all()
        else:
            guides = db.query(StudyGuide).filter(StudyGuide.url == video_url).all()
            
        matched = []
        for g in guides:
            g_vid = extract_video_id(g.url or "")
            if (target_vid and g_vid == target_vid) or (g.url == video_url):
                try:
                    doc = json.loads(g.document) if g.document else {}
                except:
                    doc = {}
                matched.append({
                    "id": g.id,
                    "url": g.url,
                    "title": g.title,
                    "image_url": g.image_url,
                    "provider": g.provider,
                    "document": doc,
                    "learning_profile": g.learning_profile,
                    "profile_message": g.profile_message,
                    "generation_time_sec": g.generation_time_sec,
                    "length_preset": g.length_preset,
                    "analogy_preset": g.analogy_preset,
                    "video_duration": g.video_duration,
                    "notes": g.notes,
                    "created_at": _format_datetime(g.created_at)
                })
        return matched

def upsert_study_guide_from_sync(guide_data: dict) -> bool:
    """운영 서버에서 동기화 요청을 받아 StudyGuide를 생성 또는 갱신(Upsert)합니다."""
    if not guide_data or not isinstance(guide_data, dict):
        return False
    
    guide_id = guide_data.get("id")
    if not guide_id:
        return False
        
    with SessionLocal() as db:
        doc = guide_data.get("document", {})
        doc_json = json.dumps(doc, ensure_ascii=False) if isinstance(doc, (dict, list)) else str(doc)
        
        notes = guide_data.get("notes", "[]")
        notes_json = json.dumps(notes, ensure_ascii=False) if isinstance(notes, list) else str(notes)
        
        profile = guide_data.get("learning_profile")
        profile_str = json.dumps(profile, ensure_ascii=False) if isinstance(profile, (dict, list)) else (str(profile) if profile else None)

        existing = db.query(StudyGuide).filter(StudyGuide.id == guide_id).first()
        if existing:
            existing.url = guide_data.get("url") or existing.url
            existing.title = guide_data.get("title") or existing.title
            existing.image_url = guide_data.get("image_url") or existing.image_url
            existing.provider = guide_data.get("provider") or existing.provider
            existing.document = doc_json
            existing.learning_profile = profile_str
            existing.profile_message = guide_data.get("profile_message")
            existing.generation_time_sec = guide_data.get("generation_time_sec")
            existing.length_preset = guide_data.get("length_preset")
            existing.analogy_preset = guide_data.get("analogy_preset")
            existing.video_duration = guide_data.get("video_duration")
            existing.notes = notes_json
        else:
            new_guide = StudyGuide(
                id=guide_id,
                url=guide_data.get("url") or "",
                title=guide_data.get("title") or "",
                image_url=guide_data.get("image_url") or "",
                provider=guide_data.get("provider") or "",
                document=doc_json,
                learning_profile=profile_str,
                profile_message=guide_data.get("profile_message"),
                generation_time_sec=guide_data.get("generation_time_sec"),
                length_preset=guide_data.get("length_preset"),
                analogy_preset=guide_data.get("analogy_preset"),
                video_duration=guide_data.get("video_duration"),
                notes=notes_json,
                created_at=_parse_datetime(guide_data.get("created_at"))
            )
            db.add(new_guide)
        db.commit()
        return True

