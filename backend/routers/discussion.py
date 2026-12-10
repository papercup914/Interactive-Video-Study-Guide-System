import asyncio
import json
import os
import time
from collections import defaultdict, deque
from fastapi import APIRouter, HTTPException, Request, Depends
from pydantic import BaseModel, Field
from typing import List, Dict, Any, Literal
from google import genai
from google.genai import types as genai_types
from backend.auth import get_current_user

router = APIRouter()

# N12: 사용자별 슬라이딩 윈도우 Rate Limiter (분당 20회 기본)
_RATE_BUCKETS: Dict[str, deque] = defaultdict(deque)


def _enforce_rate_limit(bucket_key: str, max_calls: int = 20, window_sec: int = 60) -> None:
    now = time.monotonic()
    q = _RATE_BUCKETS[bucket_key]
    while q and (now - q[0]) > window_sec:
        q.popleft()
    if len(q) >= max_calls:
        raise HTTPException(
            status_code=429,
            detail=f"요청이 너무 많습니다. {window_sec}초에 최대 {max_calls}회까지 허용됩니다.",
        )
    q.append(now)


class ChatMessage(BaseModel):
    role: str = Field(..., max_length=32)
    content: str = Field(..., max_length=4000)

class DiscussionRequest(BaseModel):
    section_content: str = Field(..., max_length=20000)
    history: List[ChatMessage] = Field(default_factory=list, max_length=30)
    message: str = Field(..., max_length=4000)

@router.post("/chat")
async def chat(
    request: DiscussionRequest,
    req: Request,
    current_user: Dict[str, Any] = Depends(get_current_user),
):
    _enforce_rate_limit(f"discussion_chat:{current_user.get('id', 'anon')}", max_calls=20, window_sec=60)
    try:
        qa_test_mode = req.headers.get("x-qa-test-mode", "false").lower() == "true"
        correlation_id = req.headers.get("x-correlation-id", "unknown")

        if qa_test_mode:
            print(f"[QA TEST MODE] DB Save bypassed. Correlation-ID: {correlation_id}")

        from backend.services.llm.agy_cli import should_use_agy_cli, async_call_agy_cli
        use_agy_cli = should_use_agy_cli()

        api_key = os.getenv("GEMINI_API_KEY")
        if not use_agy_cli and (not api_key or api_key == "여기에_GEMINI_API_키를_입력하세요"):
            raise HTTPException(status_code=500, detail="GEMINI_API_KEY is not configured.")

        system_instruction = f"""당신은 학습자의 깊은 이해를 돕기 위해 소크라테스식 문답법을 사용하는 친절한 튜터입니다.
아래 제공된 [학습 내용 원문]을 바탕으로 학생과 토론하세요.
답변은 친절하고 격려하는 어조를 유지하며, 정답을 바로 알려주기보다는 힌트를 주어 학생이 스스로 생각할 수 있도록 유도하세요.
본문 내용과 무관한 외부 지식보다는 본문을 기반으로 설명하세요.

[학습 내용 원문]
{request.section_content}"""

        prompt = system_instruction + "\n\n[대화 기록]\n"

        for msg in request.history:
            role_name = "학생" if msg.role == "user" else "튜터"
            prompt += f"{role_name}: {msg.content}\n"

        prompt += f"\n학생: {request.message}\n튜터:"

        if use_agy_cli:
            reply_text = await async_call_agy_cli(prompt, timeout_sec=90)
            return {"reply": reply_text.strip()}

        client = genai.Client(api_key=api_key)
        from backend.services.llm import safe_gemini_generate_content
        # P1-05: 동기 Gemini SDK 및 429 재시도 sleep이 FastAPI 이벤트 루프를 막지 않도록 스레드풀 실행
        response = await asyncio.to_thread(
            safe_gemini_generate_content,
            client=client,
            model=os.getenv("SELECTED_GEMINI_VERSION", "gemini-3.6-flash"),
            contents=prompt,
        )

        try:
            reply_text = response.text.strip()
        except ValueError:
            reply_text = "응답이 유해성 필터 등에 의해 차단되었습니다."

        return {"reply": reply_text}
    except Exception as e:
        print("Error in discussion chat:", e)
        raise HTTPException(status_code=500, detail=str(e))


class FeynmanEvaluateRequest(BaseModel):
    concept_summary: str = Field(..., max_length=12000)
    user_explanation: str = Field(..., max_length=8000)
    target_persona: str = Field("", max_length=200)
    scenario: str = Field("", max_length=500)
    attempt: int = Field(1, ge=1, le=20)


class FeynmanVerdict(BaseModel):
    correct_points: List[str]
    missing_key_ideas: List[str]
    misconceptions: List[str]
    next_question: str
    mastery: Literal["needs_work", "partial", "solid"]
    feedback_summary: str


@router.post("/feynman/evaluate", response_model=FeynmanVerdict)
async def evaluate_feynman_explanation(
    request: FeynmanEvaluateRequest,
    current_user: Dict[str, Any] = Depends(get_current_user),
):
    """
    P1-13: 학습자의 파인만 설명을 기준 개념 요약(concept_summary)과 대조하여
    구조화된 JSON 판정(맞은 부분, 빠진 핵심, 오개념, 다음 질문, 숙련도)을 반환합니다.
    """
    _enforce_rate_limit(f"feynman_eval:{current_user.get('id', 'anon')}", max_calls=20, window_sec=60)
    explanation = (request.user_explanation or "").strip()
    if len(explanation) < 5 or len(set(explanation.replace(" ", ""))) < 3:
        raise HTTPException(
            status_code=400,
            detail="조금 더 구체적인 설명을 입력해 주세요.",
        )

    from backend.services.llm.agy_cli import should_use_agy_cli, async_call_agy_cli
    use_agy_cli = should_use_agy_cli()

    api_key = os.getenv("GEMINI_API_KEY")
    if not use_agy_cli and (not api_key or api_key == "여기에_GEMINI_API_키를_입력하세요"):
        raise HTTPException(status_code=500, detail="GEMINI_API_KEY is not configured.")

    prompt = f"""당신은 파인만 기법 기반 학습 코치입니다.
학습자가 아래 [기준 핵심 개념]을 자신의 언어로 설명한 내용을 객관적이고 따뜻하게("Yes, And" 톤) 평가하세요.

[대상 청중]: {request.target_persona or "초보자"}
[시나리오]: {request.scenario or "핵심 개념을 쉽게 설명하기"}
[시도 회차]: {request.attempt}회차
[기준 핵심 개념]:
{request.concept_summary}

[학습자의 설명]:
{explanation}

[평가 규칙]
1. correct_points: 학습자가 기준 개념과 부합하게 잘 설명한 구체적 포인트(없으면 빈 배열).
2. missing_key_ideas: 기준 핵심 개념 대비 빠진 핵심 아이디어 1~3개.
3. misconceptions: 기준 개념과 모순되거나 부정확한 진술(없으면 빈 배열).
4. next_question: 빠진 핵심을 스스로 떠올리게 유도하는 다음 질문 1개.
5. mastery:
   - "solid": 핵심 원리를 정확히 짚고 오개념이 없음
   - "partial": 일부 맞으나 핵심 요소가 빠졌거나 보완 필요
   - "needs_work": 개념과 무관하거나 오개념이 큼
6. feedback_summary: 학습자에게 직접 건네는 한국어 2~3문장 코칭 피드백.
"""

    try:
        if use_agy_cli:
            agy_prompt = (
                f"{prompt}\n\n"
                "반드시 다른 설명이나 코드펜스 없이 아래 키를 가진 JSON 객체만 출력하세요:\n"
                '{"correct_points": [], "missing_key_ideas": [], "misconceptions": [], '
                '"next_question": "", "mastery": "needs_work|partial|solid", "feedback_summary": ""}'
            )
            raw_text = (await async_call_agy_cli(agy_prompt, timeout_sec=90)).strip()
            if raw_text.startswith("```json"):
                raw_text = raw_text[7:]
            if raw_text.startswith("```"):
                raw_text = raw_text[3:]
            if raw_text.endswith("```"):
                raw_text = raw_text[:-3]
            parsed = json.loads(raw_text.strip())
            return FeynmanVerdict(**parsed)

        client = genai.Client(api_key=api_key)
        from backend.services.llm import safe_gemini_generate_content

        config = genai_types.GenerateContentConfig(
            response_mime_type="application/json",
            response_schema=FeynmanVerdict,
            temperature=0.3,
        )
        response = await asyncio.to_thread(
            safe_gemini_generate_content,
            client=client,
            model=os.getenv("SELECTED_GEMINI_VERSION", "gemini-3.5-flash-lite"),
            contents=prompt,
            config=config,
        )
        raw_text = (response.text or "").strip()
        parsed = json.loads(raw_text)
        return FeynmanVerdict(**parsed)
    except HTTPException:
        raise
    except Exception as e:
        print("Error in feynman evaluation:", e)
        raise HTTPException(status_code=500, detail=f"파인만 평가 처리 중 오류가 발생했습니다: {str(e)}")
