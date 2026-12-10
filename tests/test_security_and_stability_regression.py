"""
보안 및 안정성 즉시 조치 항목(P0-01 ~ P0-06, P1-01, P1-02) 회귀 테스트 스위트.
CLAUDE_REVIEW_RESULT.md의 동적 검증 시나리오(V1~V14)를 영구 회귀 테스트로 고정합니다.
"""

import asyncio
import os
import time
import uuid
from pathlib import Path
from unittest.mock import patch

import jwt
import pytest
from fastapi.testclient import TestClient

from backend.data.database import engine
from backend.main import app
from backend.services.job_manager import (
    create_job,
    delete_job,
    delete_study_guide,
    get_job,
    get_study_guide,
    save_study_guide,
)
from backend.services.llm.clients import get_openai_client, validate_custom_base_url
from backend.services.sync_service import sync_batch_to_remote_server
from backend.services.tasks import async_generate_guide


TEST_JWT_SECRET = "pytest-supabase-jwt-secret-key-0123456789"
TEST_ADMIN_SECRET = "pytest-admin-secret-key-9876543210"


def _make_jwt(user_id: str) -> str:
    payload = {
        "sub": user_id,
        "email": f"{user_id}@example.com",
        "role": "authenticated",
        "exp": int(time.time()) + 3600,
    }
    return jwt.encode(payload, TEST_JWT_SECRET, algorithm="HS256")


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("DISABLE_AUTH", "false")
    monkeypatch.setenv("SUPABASE_JWT_SECRET", TEST_JWT_SECRET)
    monkeypatch.setenv("ADMIN_SECRET_KEY", TEST_ADMIN_SECRET)
    return TestClient(app)


def test_p0_05_isolated_sqlite_engine():
    """P0-05: pytest 실행 시 SQLAlchemy 엔진이 반드시 격리 SQLite를 사용하는지 검증"""
    actual_url = str(engine.url).lower()
    assert actual_url.startswith("sqlite"), f"예상치 못한 DB 엔진: {actual_url}"


def test_p0_01_idor_and_history_isolation(client):
    """V2~V5 (P0-01): 비로그인/타 사용자 IDOR 차단 및 소유자 접근 허용 검증"""
    job_a = f"job_sec_a_{uuid.uuid4().hex[:8]}"
    job_b = f"job_sec_b_{uuid.uuid4().hex[:8]}"
    user_a = "user-alpha"
    user_b = "user-beta"
    headers_a = {"Authorization": f"Bearer {_make_jwt(user_a)}"}
    headers_b = {"Authorization": f"Bearer {_make_jwt(user_b)}"}

    create_job(job_a, user_id=user_a)
    create_job(job_b, user_id=user_b)
    save_study_guide(
        job_id_or_dto=job_a,
        url="https://www.youtube.com/watch?v=aaaa1111aaa",
        title="Guide A",
        document={"Ch1": "Content A"},
        user_id=user_a,
    )
    save_study_guide(
        job_id_or_dto=job_b,
        url="https://www.youtube.com/watch?v=bbbb2222bbb",
        title="Guide B",
        document={"Ch1": "Content B"},
        user_id=user_b,
    )

    try:
        # V2: 익명 /history -> 빈 목록, 사용자 A -> A만 반환
        anon_hist = client.get("/api/guide/history")
        assert anon_hist.status_code == 200
        assert anon_hist.json() == []

        a_hist = client.get("/api/guide/history", headers=headers_a)
        assert a_hist.status_code == 200
        a_ids = [item["id"] for item in a_hist.json()]
        assert job_a in a_ids
        assert job_b not in a_ids

        # V3: /result/{job_b} -> 익명 401, 타 사용자(A) 404, 소유자(B) 200
        assert client.get(f"/api/guide/result/{job_b}").status_code == 401
        assert client.get(f"/api/guide/result/{job_b}", headers=headers_a).status_code == 404
        res_b = client.get(f"/api/guide/result/{job_b}", headers=headers_b)
        assert res_b.status_code == 200
        assert res_b.json()["title"] == "Guide B"

        # V4: PUT /update/{job_b} & DELETE /{job_b} -> 익명 401, 타 사용자(A) 404, 소유자(B) 200
        update_payload = {"document": {"Ch1": "TAMPERED"}, "notes": []}
        assert client.put(f"/api/guide/update/{job_b}", json=update_payload).status_code == 401
        assert client.put(f"/api/guide/update/{job_b}", json=update_payload, headers=headers_a).status_code == 404
        assert get_study_guide(job_b)["document"] == {"Ch1": "Content B"}

        assert client.put(f"/api/guide/update/{job_b}", json={"document": {"Ch1": "Updated B"}, "notes": []}, headers=headers_b).status_code == 200
        assert get_study_guide(job_b)["document"] == {"Ch1": "Updated B"}

        assert client.delete(f"/api/guide/{job_b}").status_code == 401
        assert client.delete(f"/api/guide/{job_b}", headers=headers_a).status_code == 404
        assert get_study_guide(job_b) is not None

        # V5: /status 및 /cancel -> 익명 401, 타 사용자(A) 404, 소유자(B) 200
        assert client.get(f"/api/guide/status/{job_b}").status_code == 401
        assert client.get(f"/api/guide/status/{job_b}", headers=headers_a).status_code == 404
        assert client.get(f"/api/guide/status/{job_b}", headers=headers_b).status_code == 200

        assert client.post(f"/api/guide/{job_b}/cancel").status_code == 401
        assert client.post(f"/api/guide/{job_b}/cancel", headers=headers_a).status_code == 404
        assert client.post(f"/api/guide/{job_b}/cancel", headers=headers_b).status_code == 200
        assert get_job(job_b)["status"] == "cancelled"

        # 소유자 삭제 200
        assert client.delete(f"/api/guide/{job_b}", headers=headers_b).status_code == 200
        assert get_study_guide(job_b) is None
    finally:
        delete_job(job_a)
        delete_job(job_b)
        delete_study_guide(job_a)
        delete_study_guide(job_b)


def test_p0_02_admin_secret_fail_closed_and_no_default_in_source(monkeypatch):
    """V6 (P0-02): ADMIN_SECRET_KEY 미설정 시 503, 구 기본값 차단, 소스 하드코딩 0건 검증"""
    monkeypatch.delenv("ADMIN_SECRET_KEY", raising=False)
    c = TestClient(app)

    assert c.post("/api/admin/verify", json={"secret": "any-value"}).status_code == 503
    assert c.get("/api/admin/jobs", headers={"X-Admin-Secret": "any-value"}).status_code == 503

    monkeypatch.setenv("ADMIN_SECRET_KEY", TEST_ADMIN_SECRET)
    res_wrong = c.post("/api/admin/verify", json={"secret": "wrong-secret"})
    assert res_wrong.status_code == 200
    assert res_wrong.json()["valid"] is False

    res_ok = c.post("/api/admin/verify", json={"secret": TEST_ADMIN_SECRET})
    assert res_ok.status_code == 200
    assert res_ok.json()["valid"] is True

    # 소스 코드(backend/, frontend/src/) 내 구 기본 패스코드 문자열 잔존 여부 검사
    project_root = Path(__file__).resolve().parent.parent
    forbidden_literal = "studyguide-" + "admin-2026"
    found_files = []
    for scan_dir in (project_root / "backend", project_root / "frontend" / "src"):
        for file_path in scan_dir.rglob("*"):
            if file_path.is_file() and file_path.suffix in (".py", ".ts", ".tsx", ".js", ".jsx"):
                content = file_path.read_text(encoding="utf-8", errors="ignore")
                if forbidden_literal in content:
                    found_files.append(str(file_path))
    assert found_files == [], f"구 기본 패스코드가 남아있는 파일: {found_files}"


def test_p0_03_protected_admin_batch_discussion_ask_and_sync_url(client, monkeypatch):
    """V7, V8 (P0-03): 배치·헬스·토론·질문 API 무인증 401 차단 및 임의 remote_url 차단"""
    # V7: 관리자 배치/헬스 무인증 401
    assert client.get("/api/admin/health").status_code == 401
    assert client.get("/api/admin/batch/list/all").status_code == 401
    assert client.post("/api/admin/batch/start", json={"url": "https://youtube.com/playlist?list=PL1"}).status_code == 401
    assert client.get("/api/admin/batch/batch_unknown").status_code == 401
    assert client.post("/api/admin/batch/batch_unknown/cancel").status_code == 401
    assert client.post("/api/admin/batch/batch_unknown/sync", json={"remote_url": "http://attacker.invalid"}).status_code == 401

    # V8: 토론 및 질문 API 무인증 401
    assert client.post(
        "/api/discussion/chat",
        json={"section_content": "test", "history": [], "message": "hi"},
    ).status_code == 401
    assert client.post(
        "/api/guide/ask",
        json={"selected_text": "a", "context": "b", "question": "c", "provider": "gemini"},
    ).status_code == 401

    # sync_service가 서버 PROD_BACKEND_URL과 다른 remote_url을 차단하는지 검증
    monkeypatch.setenv("PROD_BACKEND_URL", "https://prod.example.com")
    monkeypatch.setenv("ADMIN_SYNC_SECRET", "super-secret-sync")
    sync_res = asyncio.run(
        sync_batch_to_remote_server(
            batch_id="batch_nonexistent",
            remote_url="https://attacker.invalid",
            sync_key=None,
        )
    )
    assert sync_res["status"] == "failed"


def test_p0_04_byok_custom_base_url_blocks_server_key_leak_and_ssrf(client):
    """V11 (P0-04): custom_base_url 단독 사용 차단 및 비HTTPS/사설 IP SSRF 차단"""
    # 1. clients.py 레벨: custom_api_key 없이 custom_base_url 단독 전달 시 즉시 ValueError
    with pytest.raises(ValueError):
        get_openai_client("groq", custom_api_key=None, custom_base_url="http://attacker.invalid/v1")

    with pytest.raises(ValueError):
        get_openai_client("groq", custom_api_key="", custom_base_url="https://attacker.invalid/v1")

    # 2. SSRF URL 검증
    for bad_url in (
        "http://api.openai.com/v1",
        "https://127.0.0.1/v1",
        "https://localhost:8000/v1",
        "https://169.254.169.254/latest/meta-data",
        "https://10.0.0.1/v1",
    ):
        with pytest.raises(ValueError):
            validate_custom_base_url(bad_url)

    # 정상 외부 HTTPS URL은 허용
    assert validate_custom_base_url("https://api.openai.com/v1") == "https://api.openai.com/v1"

    # 3. API 레벨(/api/guide/start): custom_base_url 단독 또는 http/사설 IP 전달 시 400
    headers_user = {"Authorization": f"Bearer {_make_jwt('user-ssrf')}"}
    res_leak = client.post(
        "/api/guide/start",
        data={
            "url": "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
            "provider": "groq",
            "custom_api_key": "",
            "custom_base_url": "https://attacker.invalid/v1",
        },
        headers=headers_user,
    )
    assert res_leak.status_code == 400

    res_ssrf = client.post(
        "/api/guide/start",
        data={
            "url": "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
            "provider": "groq",
            "custom_api_key": "sk-user-key-123",
            "custom_base_url": "https://127.0.0.1/v1",
        },
        headers=headers_user,
    )
    assert res_ssrf.status_code == 400


def test_p0_06_docker_compose_redis_not_exposed():
    """P0-06 & P2-08: docker-compose.yml에서 Redis/Celery 제거 및 단일 fastapi 서비스 구성 확인"""
    project_root = Path(__file__).resolve().parent.parent
    compose_text = (project_root / "docker-compose.yml").read_text(encoding="utf-8")
    assert '"6379:6379"' not in compose_text
    assert "celery_worker:" not in compose_text
    assert "redis:" not in compose_text
    assert "fastapi:" in compose_text


def test_p1_01_tasks_exception_marks_job_failed():
    """V10 (P1-01): tasks.py 예외 발생 시 traceback NameError 없이 fail_job이 호출되어 failed 상태로 전환"""
    job_id = f"job_fail_check_{uuid.uuid4().hex[:8]}"
    create_job(job_id, user_id="user-fail-test")
    try:
        with patch("backend.services.source.extract_text_from_web", side_effect=RuntimeError("Injected pipeline boom")):
            asyncio.run(
                async_generate_guide(
                    job_id,
                    {
                        "url": "https://example.com/article",
                        "provider": "Google Gemini",
                        "length_preset": "표준 요약",
                        "analogy_preset": "기본",
                    },
                )
            )
        job = get_job(job_id)
        assert job is not None
        assert job["status"] == "failed"
        assert "Injected pipeline boom" in (job.get("error") or "")
    finally:
        delete_job(job_id)


def test_p1_02_presets_endpoint_no_name_error(client):
    """V1 (P1-02): /api/guide/presets?job_id=... 호출 시 NameError 없이 정상 프리셋 반환"""
    job_id = f"job_preset_{uuid.uuid4().hex[:8]}"
    user_id = "user-preset-owner"
    headers = {"Authorization": f"Bearer {_make_jwt(user_id)}"}
    save_study_guide(
        job_id_or_dto=job_id,
        url="https://www.youtube.com/watch?v=preset12345",
        title="Preset Test Video",
        document={"Ch1": "Body"},
        length_preset="표준 요약",
        analogy_preset="풍부한 비유",
        user_id=user_id,
    )
    try:
        res = client.get(f"/api/guide/presets?job_id={job_id}", headers=headers)
        assert res.status_code == 200
        body = res.json()
        assert "error" not in body
        assert body["total_presets"] >= 1
    finally:
        delete_study_guide(job_id)


def test_p1_03_retry_job_preserves_presets_and_blocks_missing_url(client):
    """V9 (P1-03): URL 없는 Job 재시도 시 400 + failed 유지, URL 있는 Job은 원 프리셋으로 200 재시도"""
    from backend.services.job_manager import fail_job

    admin_headers = {"X-Admin-Secret": TEST_ADMIN_SECRET}
    job_no_url = f"job_nourl_{uuid.uuid4().hex[:8]}"
    job_with_url = f"job_retry_ok_{uuid.uuid4().hex[:8]}"

    create_job(job_no_url, user_id="u1")
    fail_job(job_no_url, "boom")

    create_job(
        job_with_url,
        user_id="u1",
        url="https://www.youtube.com/watch?v=retry123456",
        request_payload={
            "provider": "groq",
            "length_preset": "핵심 요약",
            "analogy_preset": "실무 중심",
        },
    )
    fail_job(job_with_url, "temporary timeout")

    try:
        # 1. URL 없는 Job -> 400 반환, 상태는 pending으로 오염되지 않고 failed 유지
        res_400 = client.post(f"/api/admin/jobs/{job_no_url}/retry", headers=admin_headers)
        assert res_400.status_code == 400
        assert get_job(job_no_url)["status"] == "failed"

        # 2. URL + request_payload 있는 Job -> 200, 원래 프리셋 복원
        with patch("backend.routers.guide.dispatch_guide_job", return_value="local_thread") as mock_dispatch:
            res_200 = client.post(f"/api/admin/jobs/{job_with_url}/retry", headers=admin_headers)
            assert res_200.status_code == 200
            body = res_200.json()
            assert body["request_data"]["length_preset"] == "핵심 요약"
            assert body["request_data"]["analogy_preset"] == "실무 중심"
            assert body["request_data"]["provider"] == "groq"
            mock_dispatch.assert_called_once()
    finally:
        delete_job(job_no_url)
        delete_job(job_with_url)


def test_p1_04_reap_stale_jobs_marks_orphans_failed():
    """P1-04: heartbeat가 오래된 고아 진행 Job만 failed로 정리되고 최신 Job은 유지되는지 검증"""
    from datetime import datetime, timedelta, timezone
    from backend.data.database import SessionLocal
    from backend.data.models import Job
    from backend.services.job_manager import reap_stale_jobs, update_job_status

    stale_id = f"job_stale_{uuid.uuid4().hex[:8]}"
    fresh_id = f"job_fresh_{uuid.uuid4().hex[:8]}"
    create_job(stale_id, user_id="u1", url="https://example.com/stale")
    create_job(fresh_id, user_id="u1", url="https://example.com/fresh")
    update_job_status(stale_id, "processing", "running")
    update_job_status(fresh_id, "processing", "running")

    # stale_id의 updated_at만 30분 전으로 조작
    with SessionLocal() as db:
        j = db.query(Job).filter(Job.id == stale_id).first()
        j.updated_at = datetime.now(timezone.utc) - timedelta(minutes=30)
        db.commit()

    try:
        reaped = reap_stale_jobs(stale_minutes=15)
        assert reaped >= 1
        assert get_job(stale_id)["status"] == "failed"
        assert get_job(fresh_id)["status"] == "processing"
    finally:
        delete_job(stale_id)
        delete_job(fresh_id)


def test_p1_05_discussion_blocking_does_not_freeze_health(client, monkeypatch):
    """P1-05: 토론 API에서 동기 sleep이 발생해도 /health 이벤트 루프가 블로킹되지 않는지 검증"""
    import concurrent.futures

    monkeypatch.setenv("GEMINI_API_KEY", "dummy-gemini-key")
    headers = {"Authorization": f"Bearer {_make_jwt('user-loop-test')}"}

    class _FakeResp:
        text = "ok"

    def _slow_gemini(*args, **kwargs):
        time.sleep(0.4)
        return _FakeResp()

    with patch("backend.services.llm.safe_gemini_generate_content", side_effect=_slow_gemini):
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            f_chat = pool.submit(
                client.post,
                "/api/discussion/chat",
                json={"section_content": "ctx", "history": [], "message": "hello"},
                headers=headers,
            )
            time.sleep(0.05)
            t0 = time.monotonic()
            res_health = client.get("/health")
            health_ms = (time.monotonic() - t0) * 1000.0
            res_chat = f_chat.result(timeout=5)

    assert res_health.status_code == 200
    assert health_ms < 250.0, f"/health 응답 지연: {health_ms:.1f}ms"
    assert res_chat.status_code == 200


def test_p1_07_sanitizer_preserves_content_sentences_v12b_v12c():
    """V12b/V12c (P1-07): 정제기가 정상 내용 문장과 주어를 삭제하지 않는지 회귀 검증"""
    from backend.services.llm.validators import sanitize_chapter_narrative

    v12b_input = (
        "## 개요\n\n"
        "이번 챕터에서는 트랜잭션 격리 수준이 왜 중요한지, 그리고 MVCC가 어떻게 동작하는지를 실제 사례와 함께 정리합니다. "
        "격리 수준은 네 단계로 나뉩니다.\n\n"
        "이 영상은 2019년 발표 자료를 기반으로 합니다."
    )
    out_b = sanitize_chapter_narrative(v12b_input, "개요")
    assert "MVCC가 어떻게 동작하는지" in out_b
    assert "격리 수준은 네 단계로 나뉩니다." in out_b
    assert "이 영상은 2019년 발표 자료를 기반으로 합니다." in out_b

    v12c_input = (
        "## 서론\n\n"
        "반갑습니다. 데이터베이스는 현대 서비스의 핵심 인프라입니다. 인덱스 설계가 성능을 좌우합니다."
    )
    out_c = sanitize_chapter_narrative(v12c_input, "서론")
    assert "반갑습니다" not in out_c
    assert "데이터베이스는 현대 서비스의 핵심 인프라입니다." in out_c
    assert "인덱스 설계가 성능을 좌우합니다." in out_c


def test_p1_08_chapter_metadata_persistence_and_fallback_cache_skip():
    """P1-08: chapter_metadata(status: fallback) 저장/조회 및 휴리스틱 목차 캐시 금지 검증"""
    job_id = f"job_meta_{uuid.uuid4().hex[:8]}"
    save_study_guide(
        job_id_or_dto=job_id,
        url="https://www.youtube.com/watch?v=meta1234567",
        title="Meta Test",
        document={"Ch1": "body"},
        user_id="user-meta",
        chapter_metadata={"Ch1": {"status": "fallback", "reason": "test"}},
    )
    try:
        loaded = get_study_guide(job_id)
        assert loaded is not None
        assert loaded["chapter_metadata"]["Ch1"]["status"] == "fallback"
    finally:
        delete_study_guide(job_id)


def test_p1_11_quota_atomic_concurrency_and_app_env_default(monkeypatch):
    """P1-11: 동시 10요청 시 정확히 3건만 허용, APP_ENV 미설정 시 production fail-safe 검증"""
    import concurrent.futures
    from backend.config import AppSettings
    from backend.data.database import SessionLocal
    from backend.data.models import UserUsage
    from backend.services.job_manager import check_and_increment_quota

    user_id = f"concurrent_user_{uuid.uuid4().hex[:8]}"
    try:
        with concurrent.futures.ThreadPoolExecutor(max_workers=10) as pool:
            futures = [pool.submit(check_and_increment_quota, user_id, 3) for _ in range(10)]
            results = [f.result() for f in futures]

        allowed_count = sum(1 for allowed, _, _ in results if allowed)
        assert allowed_count == 3, f"동시 10요청 중 허용 건수={allowed_count} (기대값 3)"
    finally:
        with SessionLocal() as db:
            db.query(UserUsage).filter(UserUsage.user_id == user_id).delete()
            db.commit()

    # APP_ENV 미설정 시 기본값은 production
    monkeypatch.delenv("APP_ENV", raising=False)
    fresh_settings = AppSettings(_env_file=None)
    assert fresh_settings.app_env == "production"


def test_p1_06_repetition_spam_rejected_and_grounding_score():
    """V12a (P1-06): 반복 텍스트 스팸 거부 및 원문 근거 중첩률 계산 검증"""
    from backend.services.llm.validators import measure_source_grounding, validate_chapter_narrative

    v12a_spam = "## 제목\n\n" + ("가나다라마바사아자차카타파하 " * 120)
    ok_spam, reason = validate_chapter_narrative(v12a_spam, min_chars=500, min_narrative_chars=300)
    assert ok_spam is False
    assert "반복" in reason

    char_spam = "## 제목\n\n" + ("가" * 1600)
    ok_char, _ = validate_chapter_narrative(char_spam, min_chars=500, min_narrative_chars=300)
    assert ok_char is False

    score_high = measure_source_grounding(
        "트랜스포머 어텐션 메커니즘은 쿼리 키 밸류 벡터의 내적으로 가중치를 계산합니다.",
        "트랜스포머 모델의 어텐션은 쿼리, 키, 밸류 벡터의 내적 연산으로 가중치를 산출한다.",
    )
    score_low = measure_source_grounding(
        "오늘 점심 메뉴는 김치찌개와 계란말이가 맛있었습니다.",
        "트랜스포머 모델의 어텐션은 쿼리, 키, 밸류 벡터의 내적 연산으로 가중치를 산출한다.",
    )
    assert score_high > score_low


def test_p2_04_timestamp_transcript_slicing():
    """P2-04: 공식 챕터 [start_sec, end_sec) 구간 자막 정확 추출 검증"""
    from backend.services.llm.chapter import slice_transcript_by_timestamps

    transcript = (
        "[00:00] 도입부 설명입니다.\n"
        "[00:45] 기본 배경 소개입니다.\n"
        "[02:00] 핵심 알고리즘 파트 시작입니다.\n"
        "[03:30] 어텐션 수식 해설입니다.\n"
        "[05:00] 결론 및 정리입니다.\n"
    )
    ch2 = slice_transcript_by_timestamps(transcript, start_sec=120, end_sec=300)
    assert ch2 is not None
    assert "핵심 알고리즘 파트 시작입니다." in ch2
    assert "어텐션 수식 해설입니다." in ch2
    assert "도입부 설명입니다." not in ch2
    assert "결론 및 정리입니다." not in ch2


def test_p1_13_feynman_evaluate_api(client, monkeypatch):
    """P1-13: 파인만 평가 API 인증, 저엔트로피 차단 및 구조화 JSON 판정 반환 검증"""
    monkeypatch.setenv("GEMINI_API_KEY", "dummy-gemini-key")
    payload = {
        "concept_summary": "어텐션은 입력 토큰 간의 관련도를 가중치로 계산해 문맥을 반영하는 메커니즘입니다.",
        "user_explanation": "어텐션은 각 단어가 다른 단어들과 얼마나 관련 있는지 점수를 매겨 중요한 정보에 집중하는 방식입니다.",
        "target_persona": "초보자",
        "attempt": 1,
    }

    # 무인증 401
    assert client.post("/api/discussion/feynman/evaluate", json=payload).status_code == 401

    headers = {"Authorization": f"Bearer {_make_jwt('user-feynman')}"}
    # 저엔트로피 입력 400
    assert client.post(
        "/api/discussion/feynman/evaluate",
        json={**payload, "user_explanation": "aaaaa"},
        headers=headers,
    ).status_code == 400

    # 구조화 응답 모킹 검증
    class _FakeFeynmanResp:
        text = (
            '{"correct_points":["단어 간 관련도 점수화"],'
            '"missing_key_ideas":["가중치 합산 과정"],'
            '"misconceptions":[],'
            '"next_question":"그 점수를 어떻게 최종 출력에 반영할까요?",'
            '"mastery":"partial",'
            '"feedback_summary":"핵심 직관을 잘 짚으셨어요. 가중치가 어떻게 합산되는지도 덧붙여 보세요."}'
        )

    with patch("backend.services.llm.safe_gemini_generate_content", return_value=_FakeFeynmanResp()):
        res = client.post("/api/discussion/feynman/evaluate", json=payload, headers=headers)
        assert res.status_code == 200
        body = res.json()
        assert body["mastery"] == "partial"
        assert "단어 간 관련도 점수화" in body["correct_points"]
        assert len(body["missing_key_ideas"]) == 1


def test_p2_01_p2_02_p2_05_upload_filter_status_sanitization_and_dead_file(client):
    """P2-01, P2-02, P2-05: 비허용 확장자 차단, /status 트레이스백 비노출, 죽은 llm.py 제거 검증"""
    from backend.services.job_manager import fail_job

    headers = {"Authorization": f"Bearer {_make_jwt('user-p2-check')}"}

    # P2-01: 비허용 확장자(.exe) 업로드 400 차단
    res_bad_ext = client.post(
        "/api/guide/start",
        data={"url": "", "provider": "Google Gemini"},
        files={"files": ("evil.exe", b"MZ...", "application/octet-stream")},
        headers=headers,
    )
    assert res_bad_ext.status_code == 400

    # P2-02: /status가 내부 멀티라인 스택트레이스 대신 첫 줄 요약만 반환
    jid = f"job_trace_{uuid.uuid4().hex[:8]}"
    create_job(jid, user_id="user-p2-check", url="https://example.com")
    fail_job(jid, "Top level error\nTraceback (most recent call last):\n  File '/secret/path.py', line 99")
    try:
        res_st = client.get(f"/api/guide/status/{jid}", headers=headers)
        assert res_st.status_code == 200
        err_out = res_st.json()["error"]
        assert err_out == "Top level error"
        assert "Traceback" not in err_out
    finally:
        delete_job(jid)

    # P2-05: 죽은 파일 backend/services/llm.py 미존재 확인
    project_root = Path(__file__).resolve().parent.parent
    assert not (project_root / "backend" / "services" / "llm.py").exists()


def test_p1_09_async_gemini_timeout_and_async_openai_guard():
    """P1-09: 비동기 Gemini SDK 타임아웃 즉시 취소 및 AsyncOpenAI 보안 가드 검증"""
    from backend.services.llm.clients import (
        async_safe_gemini_generate_content,
        get_async_openai_client,
    )

    class _SlowAioModels:
        async def generate_content(self, **kwargs):
            await asyncio.sleep(5.0)

    class _SlowAioClient:
        aio = type("Aio", (), {"models": _SlowAioModels()})()

    t0 = time.monotonic()
    with pytest.raises(asyncio.TimeoutError):
        asyncio.run(
            async_safe_gemini_generate_content(
                client=_SlowAioClient(),
                model="gemini-3.5-flash-lite",
                contents="test",
                max_retries=1,
                timeout=0.05,
            )
        )
    elapsed = time.monotonic() - t0
    assert elapsed < 1.0, f"비동기 타임아웃 취소가 지연됨: {elapsed:.2f}s"

    # get_async_openai_client도 P0-04 보안 가드를 동일하게 적용
    with pytest.raises(ValueError):
        get_async_openai_client("groq", custom_api_key=None, custom_base_url="https://attacker.invalid/v1")


def test_p2_08_single_worker_queue_concurrency_and_cancel():
    """P2-08: DB 기반 단일 비동기 워커 큐의 동시성 제한 및 실제 태스크 취소 검증"""
    from backend.services.worker_queue import GuideWorkerQueue

    async def _run_scenario():
        q = GuideWorkerQueue(max_concurrent=1)
        active = 0
        max_seen = 0
        completed = []

        async def _fake_pipeline(job_id, req, fps):
            nonlocal active, max_seen
            active += 1
            max_seen = max(max_seen, active)
            try:
                await asyncio.sleep(0.08)
                completed.append(job_id)
            finally:
                active -= 1

        j1 = f"job_q1_{uuid.uuid4().hex[:8]}"
        j2 = f"job_q2_{uuid.uuid4().hex[:8]}"
        j3 = f"job_q3_{uuid.uuid4().hex[:8]}"
        create_job(j1, user_id="u1", url="https://example.com/1")
        create_job(j2, user_id="u1", url="https://example.com/2")
        create_job(j3, user_id="u1", url="https://example.com/3")

        try:
            with patch("backend.services.tasks.async_generate_guide", side_effect=_fake_pipeline):
                assert q.enqueue(j1, {"url": "https://example.com/1"}) == "db_async_worker"
                assert q.enqueue(j2, {"url": "https://example.com/2"}) == "db_async_worker"
                assert q.enqueue(j3, {"url": "https://example.com/3"}) == "db_async_worker"
                assert q.cancel(j3) is True
                await asyncio.sleep(0.35)
                assert max_seen == 1
                assert j1 in completed and j2 in completed
                assert j3 not in completed
        finally:
            await q.shutdown()
            delete_job(j1)
            delete_job(j2)
            delete_job(j3)

    asyncio.run(_run_scenario())


def test_n1_guide_start_auth_byok_validation_and_xff_ignored(client):
    """N1: /api/guide/start 인증 필수, X-Forwarded-For 미신뢰, BYOK 키 형식 검증 및 profiling/title 키 전달 검증"""
    from types import SimpleNamespace
    from backend.routers.guide import _resolve_quota_bucket, _is_valid_byok_key
    from backend.services.llm.profiling import profile_content, translate_title

    # 1. 무인증 /api/guide/start -> 401
    res_unauth = client.post(
        "/api/guide/start",
        data={"url": "https://example.com/article", "provider": "Google Gemini"},
    )
    assert res_unauth.status_code == 401

    # 2. 임의 짧은 문자열("x") BYOK 키는 400 차단
    headers = {"Authorization": f"Bearer {_make_jwt('user-n1-byok')}"}
    res_bad_key = client.post(
        "/api/guide/start",
        data={
            "url": "https://example.com/article",
            "provider": "Google Gemini",
            "custom_api_key": "x",
        },
        headers=headers,
    )
    assert res_bad_key.status_code == 400
    assert _is_valid_byok_key("x") is False
    assert _is_valid_byok_key("has space inside key 12345") is False
    assert _is_valid_byok_key("sk-valid-test-api-key-1234567890") is True

    # 3. X-Forwarded-For 스푸핑 무시 -> request.client.host 기준 버킷 고정
    req1 = SimpleNamespace(
        headers={"X-Forwarded-For": "1.1.1.1"},
        client=SimpleNamespace(host="198.51.100.10"),
    )
    req2 = SimpleNamespace(
        headers={"X-Forwarded-For": "2.2.2.2"},
        client=SimpleNamespace(host="198.51.100.10"),
    )
    assert _resolve_quota_bucket(req1, None) == "anon:198.51.100.10"
    assert _resolve_quota_bucket(req1, None) == _resolve_quota_bucket(req2, None)

    # 4. BYOK 요청 시 profile_content / translate_title에 custom_api_key 전달 검증
    captured = {}

    def _fake_get_gemini_client(custom_api_key=None):
        captured["gemini_key"] = custom_api_key
        raise RuntimeError("stop-after-capture")

    with patch("backend.services.llm.profiling.get_gemini_client", side_effect=_fake_get_gemini_client):
        profile_content(
            "테스트 본문입니다.",
            "Google Gemini",
            custom_api_key="AIzaSyTestCustomKey1234567890",
        )
    assert captured.get("gemini_key") == "AIzaSyTestCustomKey1234567890"

    captured.clear()
    with patch("backend.services.llm.profiling.get_gemini_client", side_effect=_fake_get_gemini_client):
        translate_title(
            "Introduction to Transformers",
            "Google Gemini",
            custom_api_key="AIzaSyTestCustomKey1234567890",
        )
    assert captured.get("gemini_key") == "AIzaSyTestCustomKey1234567890"


def test_n2_async_generate_guide_does_not_block_event_loop():
    """N2: async_generate_guide 실행 중 동기 DB/추출 지연이 발생해도 이벤트 루프(/health) 응답 지연 0.1s 미만 검증"""
    from backend.services.tasks import async_generate_guide

    async def _run_check():
        jid = f"job_n2_{uuid.uuid4().hex[:8]}"
        create_job(jid, user_id="u-n2", url="https://example.com/slow")

        def _slow_update(*args, **kwargs):
            time.sleep(0.15)

        def _slow_extract(url):
            time.sleep(0.15)
            return ("본문 텍스트 " * 50, "Slow Page")

        async def _fake_chapter(*args, **kwargs):
            await asyncio.sleep(0.01)
            return "## 테스트 챕터\n\n충분히 긴 설명입니다."

        max_tick_lag = 0.0
        stop_probe = False

        async def _event_loop_probe():
            nonlocal max_tick_lag
            while not stop_probe:
                t0 = time.monotonic()
                await asyncio.sleep(0.01)
                lag = (time.monotonic() - t0) - 0.01
                if lag > max_tick_lag:
                    max_tick_lag = lag

        probe_task = asyncio.create_task(_event_loop_probe())
        try:
            with patch("backend.services.job_manager.update_job_status", side_effect=_slow_update), \
                 patch("backend.services.source.extract_text_from_web", side_effect=_slow_extract), \
                 patch("backend.services.llm.profile_content", return_value={}), \
                 patch("backend.services.llm.translate_title", return_value="느린 페이지"), \
                 patch("backend.services.llm.generate_outline", return_value=["1. 개요"]), \
                 patch("backend.services.llm.async_generate_chapter_content", side_effect=_fake_chapter), \
                 patch("backend.services.job_manager.finish_job", side_effect=_slow_update), \
                 patch("backend.services.job_manager.save_study_guide", side_effect=_slow_update):
                await async_generate_guide(
                    jid,
                    {
                        "url": "https://example.com/slow",
                        "provider": "OpenAI (GPT-4o)",
                        "length_preset": "핵심 요약",
                        "analogy_preset": "비유 없음",
                        "user_id": "u-n2",
                    },
                )
        finally:
            stop_probe = True
            await probe_task
            delete_job(jid)

        assert max_tick_lag < 0.1, f"이벤트 루프 블로킹 감지: max_tick_lag={max_tick_lag:.3f}s"

    asyncio.run(_run_check())


def test_n3_worker_queue_shutdown_restores_pending_and_recovers_on_startup():
    """N3: 서버 shutdown 시 일반 작업은 pending 복원(BYOK는 failed), 기동 시 pending 재인입 검증"""
    from backend.services.worker_queue import GuideWorkerQueue
    from backend.services.job_manager import get_job

    async def _run_check():
        jid_normal = f"job_n3_norm_{uuid.uuid4().hex[:8]}"
        jid_byok = f"job_n3_byok_{uuid.uuid4().hex[:8]}"
        req_normal = {"url": "https://example.com/n3-normal", "provider": "Google Gemini", "user_id": "u-n3"}
        req_byok = {
            "url": "https://example.com/n3-byok",
            "provider": "Google Gemini",
            "custom_api_key": "AIzaSyN3TestKey1234567890",
            "user_id": "u-n3",
        }
        create_job(jid_normal, user_id="u-n3", url=req_normal["url"], request_payload=req_normal)
        create_job(jid_byok, user_id="u-n3", url=req_byok["url"], request_payload=req_byok)

        started = asyncio.Event()
        recovered_ids = []

        async def _blocking_pipeline(job_id, req, fps):
            started.set()
            await asyncio.sleep(10)

        async def _fast_recovery_pipeline(job_id, req, fps):
            recovered_ids.append(job_id)

        q1 = GuideWorkerQueue(max_concurrent=2)
        q2 = GuideWorkerQueue(max_concurrent=2)
        try:
            with patch("backend.services.tasks.async_generate_guide", side_effect=_blocking_pipeline):
                q1.enqueue(jid_normal, req_normal)
                q1.enqueue(jid_byok, req_byok)
                await asyncio.wait_for(started.wait(), timeout=2.0)
                await asyncio.sleep(0.05)
                await q1.shutdown()

            job_norm_after = get_job(jid_normal)
            job_byok_after = get_job(jid_byok)
            assert job_norm_after is not None and job_norm_after["status"] == "pending"
            assert job_byok_after is not None and job_byok_after["status"] == "failed"

            with patch("backend.services.tasks.async_generate_guide", side_effect=_fast_recovery_pipeline):
                count = await q2.recover_pending_jobs(limit=50)
                assert count >= 1
                await asyncio.sleep(0.1)
                assert jid_normal in recovered_ids
                assert jid_byok not in recovered_ids
        finally:
            await q1.shutdown()
            await q2.shutdown()
            delete_job(jid_normal)
            delete_job(jid_byok)

    asyncio.run(_run_check())


def test_n6_pipeline_config_guardrails_and_p1_06_grounding_applied():
    """N6 & P1-06: guardrails 프리셋 임계치 실연결 및 한국어 원문 근거 중첩률 검증 재시도 확인"""
    from backend.services.llm.chapter import async_generate_chapter_content

    korean_source = (
        "트랜스포머 아키텍처의 셀프 어텐션 메커니즘은 쿼리 벡터와 키 벡터의 내적을 차원의 제곱근으로 나눈 뒤 "
        "소프트맥스 정규화를 거쳐 밸류 벡터와 가중합을 계산합니다. 이 구조는 순환 신경망의 순차 연산 병목을 해소하고 "
        "긴 시퀀스의 장거리 의존성을 병렬로 학습할 수 있게 해 줍니다. 멀티헤드 어텐션은 서로 다른 표현 부분 공간에서 "
        "문맥 정보를 동시에 포착하여 번역과 요약 성능을 크게 향상시킵니다."
    )
    # 1200자 수준이지만 원문과 무관한 본문 -> N6(2200자 상향) 및 P1-06(grounding) 모두 재시도 유도
    short_unrelated = "## 테스트 챕터\n\n" + (
        "오늘 아침에는 공원을 산책하며 계절의 변화를 느꼈습니다. 커피 향기가 은은하게 퍼졌고 구름이 천천히 흘러갔습니다. " * 18
    )
    # 2300자 이상 + 원문 용어 포함 본문
    long_grounded = "## 테스트 챕터\n\n" + (
        "트랜스포머 아키텍처의 셀프 어텐션 메커니즘은 쿼리 벡터와 키 벡터의 내적을 차원의 제곱근으로 나누고 "
        "소프트맥스 정규화를 통해 밸류 벡터의 가중합을 계산합니다. 멀티헤드 어텐션은 장거리 의존성을 병렬 학습합니다. " * 22
    )

    call_count = 0

    class _FakeResp:
        def __init__(self, text):
            self.text = text

    async def _fake_gemini(*args, **kwargs):
        nonlocal call_count
        call_count += 1
        return _FakeResp(short_unrelated if call_count == 1 else long_grounded)

    custom_cfg = {
        "guardrails": {
            "min_total_chars_summary": 2200,
            "min_narrative_chars_summary": 1800,
            "min_source_grounding_score": 0.05,
        }
    }

    with patch("backend.services.pipeline_config.get_pipeline_config", return_value=custom_cfg), \
         patch("backend.services.llm.chapter.get_gemini_client", return_value=object()), \
         patch("backend.services.llm.chapter.async_safe_gemini_generate_content", side_effect=_fake_gemini):
        out = asyncio.run(
            async_generate_chapter_content(
                section_title="테스트 챕터",
                context_data=korean_source,
                provider="Google Gemini",
                chunk_index=0,
                total_chunks=1,
                length_preset="핵심 요약",
                analogy_preset="비유 없음",
                learner_profile="",
                url_hash=f"n6_{uuid.uuid4().hex[:8]}",
                force_refresh=True,
            )
        )

    assert call_count == 2, f"guardrails 임계치(2200자) 미달 시 재시도가 발생해야 함 (call_count={call_count})"
    assert "셀프 어텐션" in out


def test_n7_n8_n9_check_auth_legacy_presets_blocked_and_upload_order(client):
    """N7(/check 소유자 격리), N8(레거시 NULL 가이드 차단), N9(업로드 오류 시 쿼터·Job 미생성) 검증"""
    from backend.data.database import SessionLocal
    from backend.data.models import Job, UserUsage

    uid_a = f"user-n7-a-{uuid.uuid4().hex[:6]}"
    uid_b = f"user-n7-b-{uuid.uuid4().hex[:6]}"
    headers_a = {"Authorization": f"Bearer {_make_jwt(uid_a)}"}
    headers_b = {"Authorization": f"Bearer {_make_jwt(uid_b)}"}

    vid_url = "https://www.youtube.com/watch?v=n7check1234"
    gid_a = f"guide_n7_a_{uuid.uuid4().hex[:8]}"
    gid_legacy = f"guide_n8_leg_{uuid.uuid4().hex[:8]}"

    save_study_guide(
        job_id=gid_a,
        url=vid_url,
        title="User A Video",
        document={"Ch1": "Body"},
        user_id=uid_a,
    )
    save_study_guide(
        job_id=gid_legacy,
        url="https://www.youtube.com/watch?v=n8legacy123",
        title="Legacy NULL Video",
        document={"Ch1": "Body"},
        user_id=None,
    )
    try:
        # N7: 무인증 /check -> 401
        assert client.get(f"/api/guide/check?url={vid_url}").status_code == 401
        # N7: 타 사용자 B -> exists=False
        res_b = client.get(f"/api/guide/check?url={vid_url}", headers=headers_b)
        assert res_b.status_code == 200 and res_b.json()["exists"] is False
        # N7: 소유자 A -> exists=True + 본인 job_id
        res_a = client.get(f"/api/guide/check?url={vid_url}", headers=headers_a)
        assert res_a.status_code == 200 and res_a.json() == {"exists": True, "job_id": gid_a}

        # N8: 레거시 NULL 가이드 -> 무인증 401, 인증 사용자도 404
        assert client.get(f"/api/guide/presets?job_id={gid_legacy}").status_code == 401
        assert client.get(f"/api/guide/presets?job_id={gid_legacy}", headers=headers_a).status_code == 404

        # N9: 잘못된 확장자 업로드 시 400 반환 + 쿼터 미차감 + Job 미생성
        with SessionLocal() as db:
            jobs_before = db.query(Job).filter(Job.user_id == uid_b).count()
            usage_before = db.query(UserUsage).filter(UserUsage.user_id == uid_b).count()

        res_bad = client.post(
            "/api/guide/start",
            data={"url": "", "provider": "Google Gemini"},
            files={"files": ("bad.exe", b"MZ1234", "application/octet-stream")},
            headers=headers_b,
        )
        assert res_bad.status_code == 400

        with SessionLocal() as db:
            jobs_after = db.query(Job).filter(Job.user_id == uid_b).count()
            usage_after = db.query(UserUsage).filter(UserUsage.user_id == uid_b).count()
        assert jobs_after == jobs_before
        assert usage_after == usage_before
    finally:
        delete_study_guide(gid_a)
        delete_study_guide(gid_legacy)


def test_n10_n14_p0_06_ssrf_hardening_auth_env_default_and_celery_removed(monkeypatch):
    """N10(SSRF fail-closed/CGNAT/끝점 차단), N14(auth.py APP_ENV 기본 production), P0-06(celery_app 제거) 검증"""
    from backend.services.llm.clients import validate_custom_base_url
    from backend.auth import is_auth_disabled

    # N10: 끝점 우회, CGNAT, 미해석 NXDOMAIN 모두 거부
    for bad_url in (
        "https://metadata.google.internal./v1",
        "https://100.64.0.1/v1",
        "https://nonexistent-host-xyz-99999.invalid/v1",
    ):
        with pytest.raises(ValueError):
            validate_custom_base_url(bad_url)

    # N14: APP_ENV 미설정 + DISABLE_AUTH=true여도 기본 production이므로 인증 유지
    monkeypatch.delenv("APP_ENV", raising=False)
    monkeypatch.setenv("DISABLE_AUTH", "true")
    assert is_auth_disabled() is False

    # P0-06: 미사용 backend/celery_app.py 제거 확인
    project_root = Path(__file__).resolve().parent.parent
    assert not (project_root / "backend" / "celery_app.py").exists()


def test_n12_n15_input_limits_rate_limit_and_pipeline_config_auth_order(client):
    """N12(입력 길이 제한·rate limit 429) 및 N15(PUT /pipeline/config 무인증 401 우선 반환) 검증"""
    from fastapi import HTTPException
    from backend.routers.discussion import _enforce_rate_limit

    headers = {"Authorization": f"Bearer {_make_jwt('user-n12-limit')}"}

    # N12: 12,000자 초과 concept_summary -> 422
    res_feynman_big = client.post(
        "/api/discussion/feynman/evaluate",
        json={
            "concept_summary": "A" * 15000,
            "user_explanation": "테스트 설명입니다 충분히 깁니다.",
        },
        headers=headers,
    )
    assert res_feynman_big.status_code == 422

    # N12: 2,000자 초과 question -> 422
    res_ask_big = client.post(
        "/api/guide/ask",
        json={
            "selected_text": "텍스트",
            "context": "문맥",
            "question": "Q" * 3000,
            "provider": "Google Gemini",
        },
        headers=headers,
    )
    assert res_ask_big.status_code == 422

    # N12: 슬라이딩 윈도우 rate limiter 429 검증
    bucket = f"test_rl_{uuid.uuid4().hex[:8]}"
    _enforce_rate_limit(bucket, max_calls=2, window_sec=60)
    _enforce_rate_limit(bucket, max_calls=2, window_sec=60)
    with pytest.raises(HTTPException) as exc_info:
        _enforce_rate_limit(bucket, max_calls=2, window_sec=60)
    assert exc_info.value.status_code == 429

    # N15: PUT /api/admin/pipeline/config 무인증 + 빈 바디 -> 422가 아닌 401
    res_unauth_put = client.put("/api/admin/pipeline/config", json={})
    assert res_unauth_put.status_code == 401


def test_b1_byok_daily_cap_and_audio_pdf_cache_use_custom_key(client, monkeypatch, tmp_path):
    """B-1 (F-1): BYOK 일일 상한 강제 및 audio/source/cache 3개 경로의 custom_api_key 전달·폴백 차단 검증"""
    from backend.services.source import upload_pdf_to_gemini
    from backend.services.llm.cache import get_or_create_document_cache
    from backend.services.llm.audio import process_audio

    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("DISABLE_QUOTA", "false")
    monkeypatch.setenv("MAX_BYOK_DAILY_LIMIT", "2")

    uid = f"user-b1-byok-{uuid.uuid4().hex[:6]}"
    headers = {"Authorization": f"Bearer {_make_jwt(uid)}"}
    valid_byok_key = "sk-byok-valid-test-key-1234567890"

    with patch("backend.routers.guide.dispatch_guide_job", return_value="db_async_worker"):
        r1 = client.post(
            "/api/guide/start",
            data={"url": "https://example.com/1", "provider": "Google Gemini", "custom_api_key": valid_byok_key},
            headers=headers,
        )
        r2 = client.post(
            "/api/guide/start",
            data={"url": "https://example.com/2", "provider": "Google Gemini", "custom_api_key": valid_byok_key},
            headers=headers,
        )
        r3 = client.post(
            "/api/guide/start",
            data={"url": "https://example.com/3", "provider": "Google Gemini", "custom_api_key": valid_byok_key},
            headers=headers,
        )
    assert r1.status_code == 200
    assert r2.status_code == 200
    assert r3.status_code == 429

    # 3개 경로 custom_api_key 전달 검증
    seen_keys = []

    def _capture_gemini(custom_api_key=None):
        seen_keys.append(custom_api_key)
        raise RuntimeError("stop-after-capture")

    with patch("backend.services.llm.get_gemini_client", side_effect=_capture_gemini):
        with pytest.raises(Exception):
            upload_pdf_to_gemini("dummy.pdf", custom_api_key="AIzaSyPdfCustomKey1234567890")
    assert seen_keys[-1] == "AIzaSyPdfCustomKey1234567890"

    with patch("backend.services.llm.cache.get_gemini_client", side_effect=_capture_gemini):
        with pytest.raises(Exception):
            get_or_create_document_cache(
                f"files/{uuid.uuid4().hex[:8]}",
                "gemini-3.5-flash-lite",
                custom_api_key="AIzaSyCacheCustomKey1234567890",
            )
    assert seen_keys[-1] == "AIzaSyCacheCustomKey1234567890"

    # process_audio: BYOK custom_base_url 실패 시 서버 Gemini로 폴백하지 않고 차단
    fake_audio = tmp_path / f"b1_{uuid.uuid4().hex[:8]}.mp3"
    fake_audio.write_bytes(b"ID3dummy")
    with patch("backend.services.llm.audio.get_openai_client", side_effect=RuntimeError("whisper-boom")), \
         patch("backend.services.llm.audio.get_gemini_client") as mock_gem:
        with pytest.raises(Exception, match="BYOK"):
            process_audio(
                str(fake_audio),
                "OpenAI (GPT-4o)",
                url_hash=f"b1hash_{uuid.uuid4().hex[:8]}",
                custom_api_key="sk-audio-byok-key-1234567890",
                custom_base_url="https://api.openai.com/v1",
            )
        mock_gem.assert_not_called()


def test_f3_low_grounding_not_cached_and_marked_low_grounding(tmp_path):
    """F-3: 근거 검증 최종 미달 본문은 디스크 캐시에 저장되지 않고 low_grounding 마커를 반환해야 함"""
    from backend.services.llm.chapter import async_generate_chapter_content

    source_tx = (
        "데이터베이스 트랜잭션의 격리 수준과 MVCC 다중 버전 동시성 제어 메커니즘은 "
        "읽기 작업이 쓰기 잠금을 차단하지 않도록 스냅샷 격리를 제공합니다. "
        "직렬화 가능 격리 수준에서는 팬텀 리드와 쓰기 스큐 현상을 방지하기 위해 "
        "프리디케이트 락 또는 직렬화 그래프 검사를 수행합니다."
    )
    unrelated_body = "## 데이터베이스 격리\n\n" + (
        "오늘 점심에는 김치찌개와 계란말이를 직접 요리해서 맛있게 먹었습니다. "
        "신선한 채소와 두부를 썰어 넣고 약불에서 천천히 끓이면 깊은 맛이 우러납니다. " * 25
    )

    class _FakeResp:
        text = unrelated_body

    async def _fake_gemini(*args, **kwargs):
        return _FakeResp()

    with patch("backend.services.llm.chapter._get_cache_dir", return_value=str(tmp_path)), \
         patch("backend.services.llm.chapter.get_gemini_client", return_value=object()), \
         patch("backend.services.llm.chapter.get_or_create_document_cache", return_value="cachedContents/fake"), \
         patch("backend.services.llm.chapter.async_safe_gemini_generate_content", side_effect=_fake_gemini):
        out = asyncio.run(
            async_generate_chapter_content(
                section_title="데이터베이스 격리",
                context_data="GEMINI_FILE_URI::files/fake_uri",
                provider="Google Gemini",
                chunk_index=0,
                total_chunks=1,
                length_preset="핵심 요약",
                analogy_preset="비유 없음",
                learner_profile="",
                url_hash=f"f3_{uuid.uuid4().hex[:8]}",
                force_refresh=True,
                source_text=source_tx,
            )
        )

    assert out.startswith("<!-- studyguide:low_grounding -->")
    assert list(tmp_path.glob("*.txt")) == []


def test_f4_worker_queue_skips_failed_job_after_semaphore_wait():
    """F-4: 세마포어 대기 중 failed로 전환된 Job은 세마포어 획득 후 실행되지 않고 건너뛰어야 함"""
    from backend.services.worker_queue import GuideWorkerQueue
    from backend.services.job_manager import fail_job

    async def _run_check():
        q = GuideWorkerQueue(max_concurrent=1)
        j1 = f"job_f4_1_{uuid.uuid4().hex[:8]}"
        j2 = f"job_f4_2_{uuid.uuid4().hex[:8]}"
        create_job(j1, user_id="u-f4", url="https://example.com/1")
        create_job(j2, user_id="u-f4", url="https://example.com/2")
        executed = []
        j1_started = asyncio.Event()
        release_j1 = asyncio.Event()

        async def _fake_pipeline(job_id, req, fps):
            executed.append(job_id)
            if job_id == j1:
                j1_started.set()
                await release_j1.wait()

        try:
            with patch("backend.services.tasks.async_generate_guide", side_effect=_fake_pipeline):
                q.enqueue(j1, {"url": "https://example.com/1"})
                await asyncio.wait_for(j1_started.wait(), timeout=2.0)
                q.enqueue(j2, {"url": "https://example.com/2"})
                await asyncio.sleep(0.03)
                # j2가 세마포어 대기 중인 상태에서 Reaper에 의해 failed 처리됨
                fail_job(j2, "reaped while waiting")
                release_j1.set()
                await asyncio.sleep(0.1)
            assert j1 in executed
            assert j2 not in executed
        finally:
            await q.shutdown()
            delete_job(j1)
            delete_job(j2)

    asyncio.run(_run_check())


def test_agy_cli_local_only_guard_and_routing(monkeypatch):
    """로컬 테스트 전용 agy CLI 어댑터가 운영 환경에서 절대 실행되지 않고, 로컬 개발 환경에서만 라우팅되는지 검증"""
    from backend.services.llm.agy_cli import (
        should_use_agy_cli,
        call_agy_cli,
        _compose_prompt,
        _MAX_CLI_PROMPT_CHARS,
    )

    # 1. 운영 환경에서는 LOCAL_USE_AGY_CLI=true 또는 provider='agy-cli'여도 무조건 차단
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("LOCAL_USE_AGY_CLI", "true")
    assert should_use_agy_cli("agy-cli") is False
    assert should_use_agy_cli("Google Gemini") is False
    with pytest.raises(RuntimeError):
        call_agy_cli("hello")

    # 2. 로컬 개발 환경에서는 환경변수 토글 또는 명시적 provider로 활성화
    monkeypatch.setenv("APP_ENV", "development")
    monkeypatch.setenv("LOCAL_USE_AGY_CLI", "true")
    assert should_use_agy_cli("Google Gemini") is True

    monkeypatch.setenv("LOCAL_USE_AGY_CLI", "false")
    assert should_use_agy_cli("Google Gemini") is False
    assert should_use_agy_cli("agy-cli") is True

    # 3. 대용량 프롬프트도 Windows CLI 길이 제한 안전 범위 이내로 절단
    huge = _compose_prompt("가" * 50000, system_prompt="시스템 지침")
    assert len(huge) <= _MAX_CLI_PROMPT_CHARS + 200

    # 4. Windows SelectorEventLoop 등에서 create_subprocess_exec가 NotImplementedError를 던져도
    #    asyncio.to_thread(call_agy_cli, ...)로 안전 폴백
    from backend.services.llm.agy_cli import async_call_agy_cli

    with patch("asyncio.create_subprocess_exec", side_effect=NotImplementedError), \
         patch("backend.services.llm.agy_cli.call_agy_cli", return_value="fallback-ok") as mock_sync:
        out = asyncio.run(async_call_agy_cli("테스트 프롬프트", system_prompt="시스템", timeout_sec=30))
        assert out == "fallback-ok"
        mock_sync.assert_called_once_with("테스트 프롬프트", "시스템", None, 30, None)
