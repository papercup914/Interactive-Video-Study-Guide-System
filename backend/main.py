from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from backend.config import settings

app = FastAPI(
    title="Interactive Video Study Guide API",
    description="Backend API for generating study guides from videos",
    version="1.0.0"
)

from fastapi.responses import JSONResponse

# Configure dynamic CORS for frontend access (Vercel & localhost)
raw_cors = (settings.cors_origins or "*").strip()
if raw_cors == "*" or not raw_cors:
    allow_origins = ["*"]
else:
    allow_origins = [origin.strip() for origin in raw_cors.split(",") if origin.strip()]

app.add_middleware(
    CORSMiddleware,
    allow_origins=allow_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

@app.middleware("http")
async def block_qa_header_in_prod(request: Request, call_next):
    env = (settings.app_env or "").lower()
    is_dev = env in ("development", "dev", "local")
    if not is_dev and request.headers.get("x-qa-test-mode"):
        return JSONResponse(
            status_code=403, 
            content={"detail": "QA test mode is not allowed in production environment."}
        )
    return await call_next(request)

@app.get("/health")
async def health_check():
    """Basic health check endpoint"""
    return {"status": "ok", "message": "API is running"}

from backend.auth import get_current_user
from fastapi import Depends

@app.get("/api/auth/me")
async def get_my_profile(current_user: dict = Depends(get_current_user)):
    """Protected endpoint to verify user authentication token."""
    return {"status": "ok", "user": current_user}

import asyncio

_startup_tasks = set()

@app.on_event("startup")
async def startup_event():
    from backend.config import settings
    for warn in settings.validate_keys_on_startup():
        print(warn)

    async def _bg_cache_cleanup():
        try:
            from backend.services.llm import clean_invalid_cached_chapters, clean_invalid_cached_outlines
            cleaned_ch = await asyncio.to_thread(clean_invalid_cached_chapters)
            cleaned_out = await asyncio.to_thread(clean_invalid_cached_outlines)
            if cleaned_ch > 0 or cleaned_out > 0:
                print(f"[Startup Background] Purged {cleaned_ch} invalid chapters and {cleaned_out} corrupted outline caches.")
        except Exception as e:
            print(f"[Startup Warning] Failed background cache integrity check: {e}")

    async def _bg_stale_job_reaper():
        from backend.services.job_manager import reap_stale_jobs
        while True:
            try:
                reaped = await asyncio.to_thread(reap_stale_jobs, 15)
                if reaped > 0:
                    print(f"[Job Reaper] Marked {reaped} stale orphan job(s) as failed.")
            except Exception as e:
                print(f"[Job Reaper Warning] {e}")
            await asyncio.sleep(300)

    async def _bg_recover_pending_jobs():
        try:
            from backend.services.worker_queue import guide_worker_queue
            recovered = await guide_worker_queue.recover_pending_jobs()
            if recovered > 0:
                print(f"[Startup Recovery] Re-enqueued {recovered} pending job(s) from database.")
        except Exception as e:
            print(f"[Startup Recovery Warning] {e}")

    for coro in (_bg_cache_cleanup(), _bg_recover_pending_jobs(), _bg_stale_job_reaper()):
        task = asyncio.create_task(coro)
        _startup_tasks.add(task)
        task.add_done_callback(_startup_tasks.discard)


@app.on_event("shutdown")
async def shutdown_event():
    from backend.services.worker_queue import guide_worker_queue
    await guide_worker_queue.shutdown()

from backend.routers import guide, discussion, admin

app.include_router(guide.router, prefix="/api/guide", tags=["guide"])
app.include_router(discussion.router, prefix="/api/discussion", tags=["discussion"])
app.include_router(admin.router, prefix="/api/admin", tags=["admin"])
