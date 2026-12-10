"""
DB 기반 단일 인프로세스 비동기 워커 큐 (P2-08).

- Celery + Redis 브로커 및 Dual Dispatch를 제거하고 단일 실행 경로로 통합합니다.
- BYOK API 키가 외부 브로커(Redis)를 경유하지 않고 프로세스 메모리 내에서만 일시 사용됩니다.
- asyncio.Semaphore로 동시 실행 작업 수를 제어하며, 작업 취소 시 실행 중인 태스크를 실제로 cancel()합니다.
"""

import asyncio
import os
import traceback
from typing import Any, Dict, List, Optional


class GuideWorkerQueue:
    def __init__(self, max_concurrent: Optional[int] = None):
        env_limit = int(os.getenv("MAX_CONCURRENT_GUIDE_JOBS", "2"))
        self.max_concurrent = max(1, max_concurrent or env_limit)
        self._tasks: Dict[str, asyncio.Task] = {}
        self._semaphore: Optional[asyncio.Semaphore] = None
        self._semaphore_loop: Optional[asyncio.AbstractEventLoop] = None
        self._shutting_down: bool = False

    def _get_semaphore(self) -> asyncio.Semaphore:
        loop = asyncio.get_running_loop()
        if self._semaphore is None or self._semaphore_loop is not loop:
            self._semaphore = asyncio.Semaphore(self.max_concurrent)
            self._semaphore_loop = loop
        return self._semaphore

    async def _run_job(
        self,
        job_id: str,
        request_data: Dict[str, Any],
        file_paths: Optional[List[str]] = None,
    ) -> None:
        from backend.services.job_manager import cancel_job, fail_job, get_job, update_job_status
        from backend.services.tasks import async_generate_guide

        sem = self._get_semaphore()
        try:
            async with sem:
                current = await asyncio.to_thread(get_job, job_id)
                # F-4: 대기 중 취소/실패/완료된 작업은 세마포어 획득 후 실행하지 않고 즉시 건너뜀
                if current and current.get("status") in ("cancelled", "failed", "completed"):
                    return
                await async_generate_guide(job_id, request_data, file_paths)
        except asyncio.CancelledError:
            try:
                if self._shutting_down:
                    # N3: 서버 배포/재시작 시 사용자 취소(cancelled) 대신 pending으로 복원하여 기동 후 재인입
                    if request_data.get("custom_api_key") or request_data.get("has_byok"):
                        await asyncio.to_thread(
                            fail_job,
                            job_id,
                            "서버 재시작으로 작업이 중단되었습니다. 개인 API 키(BYOK) 작업은 보안상 자동 재개되지 않으므로 다시 요청해 주세요.",
                        )
                    else:
                        await asyncio.to_thread(
                            update_job_status,
                            job_id,
                            "pending",
                            "서버 재시작으로 대기 상태로 복원됨 (재기동 후 자동 재개)",
                        )
                else:
                    await asyncio.to_thread(cancel_job, job_id)
            except Exception as cancel_err:
                print(f"[WorkerQueue] Failed to update interrupted/cancelled job {job_id}: {cancel_err}")
            raise
        except Exception as exc:
            err_msg = f"워커 큐 실행 오류: {str(exc)}\n{traceback.format_exc()}"
            print(f"[WorkerQueue Error] Job {job_id} failed: {exc}")
            try:
                await asyncio.to_thread(fail_job, job_id, err_msg)
            except Exception as fail_err:
                print(f"[WorkerQueue Critical] Failed to update job {job_id} status: {fail_err}")
        finally:
            self._tasks.pop(job_id, None)

    def enqueue(
        self,
        job_id: str,
        request_data: Dict[str, Any],
        file_paths: Optional[List[str]] = None,
    ) -> str:
        """단일 비동기 워커 큐에 작업을 등록합니다."""
        loop = asyncio.get_running_loop()
        existing = self._tasks.get(job_id)
        if existing and not existing.done():
            existing.cancel()

        task = loop.create_task(
            self._run_job(job_id, request_data, file_paths),
            name=f"guide-job-{job_id}",
        )
        self._tasks[job_id] = task
        return "db_async_worker"

    def cancel(self, job_id: str) -> bool:
        """실행 중이거나 대기 중인 비동기 태스크를 실제로 취소합니다."""
        task = self._tasks.get(job_id)
        if task and not task.done():
            task.cancel()
            return True
        return False

    async def recover_pending_jobs(self, limit: int = 100) -> int:
        """N3 / F-4·F-5: 서버 기동 시 DB에 남아 있는 pending Job을 워커 큐로 자동 재인입합니다."""
        from backend.services.job_manager import fail_job, list_pending_jobs, update_job_status

        pending_jobs = await asyncio.to_thread(list_pending_jobs, limit)
        recovered = 0
        for job in pending_jobs:
            job_id = job.get("id")
            if not job_id:
                continue
            existing = self._tasks.get(job_id)
            if existing and not existing.done():
                continue

            payload = job.get("request_payload")
            if not isinstance(payload, dict):
                payload = {}

            if payload.get("has_byok"):
                await asyncio.to_thread(
                    fail_job,
                    job_id,
                    "서버 재시작으로 작업이 중단되었습니다. 개인 API 키(BYOK) 작업은 보안상 자동 재개되지 않으므로 다시 요청해 주세요.",
                )
                continue

            target_url = (payload.get("url") or job.get("url") or "").strip()
            if not target_url:
                await asyncio.to_thread(
                    fail_job,
                    job_id,
                    "서버 재시작으로 파일 업로드 작업이 중단되었습니다. 파일을 다시 업로드해 주세요.",
                )
                continue

            payload.setdefault("url", target_url)
            if job.get("user_id") and not payload.get("user_id"):
                payload["user_id"] = job.get("user_id")

            # F-4: 다운타임이 길었던 pending 작업도 재인입 시 updated_at 하트비트를 갱신해 Reaper 오탐 방지
            await asyncio.to_thread(
                update_job_status,
                job_id,
                "pending",
                "서버 재기동 후 대기열로 자동 재인입됨",
            )
            self.enqueue(job_id, payload, None)
            recovered += 1
        return recovered

    async def shutdown(self) -> None:
        """서버 종료 시 실행 중인 태스크를 안전하게 중단하고 pending 상태로 복원합니다."""
        self._shutting_down = True
        try:
            active = [t for t in self._tasks.values() if not t.done()]
            for task in active:
                task.cancel()
            if active:
                await asyncio.gather(*active, return_exceptions=True)
            self._tasks.clear()
        finally:
            self._shutting_down = False

    def get_status(self) -> Dict[str, Any]:
        running_ids = [jid for jid, t in self._tasks.items() if not t.done()]
        return {
            "mode": "db_async_worker",
            "max_concurrent": self.max_concurrent,
            "running_count": len(running_ids),
            "running_job_ids": running_ids,
        }


guide_worker_queue = GuideWorkerQueue()
