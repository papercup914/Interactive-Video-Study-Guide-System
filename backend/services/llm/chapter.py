import os
import re
import json
import asyncio
import hashlib
from typing import Optional
from tenacity import retry, stop_after_attempt, wait_exponential, retry_if_exception

from backend.prompts.chapter_guide import build_chapter_system_prompt
from backend.services.llm.clients import (
    get_gemini_client,
    get_openai_client,
    get_async_openai_client,
    is_gemini_provider,
    safe_gemini_generate_content,
    async_safe_gemini_generate_content,
    _should_retry_error,
    _llm_executor
)
from backend.services.llm.cache import (
    _get_cache_dir,
    get_or_create_document_cache
)
from backend.services.llm.validators import (
    sanitize_chapter_narrative,
    validate_chapter_narrative,
    measure_source_grounding,
    FORBIDDEN_START_PATTERN,
    INTERACTIVE_TAG_PATTERN
)
from backend.config import settings

PROMPT_VERSION = "v2.1"

_TS_LINE_RE = re.compile(r'\[?(\d{1,2}):(\d{2})(?::(\d{2}))?\]?')


def _parse_ts_seconds(line: str) -> Optional[int]:
    m = _TS_LINE_RE.search(line)
    if not m:
        return None
    if m.group(3) is not None:
        return int(m.group(1)) * 3600 + int(m.group(2)) * 60 + int(m.group(3))
    return int(m.group(1)) * 60 + int(m.group(2))


def slice_transcript_by_timestamps(
    transcript: str,
    start_sec: float,
    end_sec: Optional[float] = None,
) -> Optional[str]:
    """
    타임스탬프([mm:ss] 또는 [hh:mm:ss])가 포함된 자막에서 [start_sec, end_sec) 구간만 정확히 추출합니다 (P2-04).
    타임스탬프가 없는 일반 텍스트이거나 추출 결과가 비어 있으면 None을 반환합니다.
    """
    if not transcript or not isinstance(transcript, str):
        return None

    selected = []
    saw_timestamp = False
    current_sec: Optional[int] = None

    for line in transcript.splitlines():
        ts = _parse_ts_seconds(line)
        if ts is not None:
            saw_timestamp = True
            current_sec = ts
        if current_sec is not None:
            in_lower = current_sec >= start_sec
            in_upper = True if end_sec is None else (current_sec < end_sec)
            if in_lower and in_upper:
                selected.append(line)

    if not saw_timestamp or not selected:
        return None
    return "\n".join(selected).strip()


async def async_generate_chapter_content(
    section_title: str,
    context_data: str,
    provider: str,
    chunk_index: int,
    total_chunks: int,
    length_preset: str = "아주 상세하게",
    analogy_preset: str = "풍부한 비유",
    learner_profile: str = "",
    url_hash: str = "",
    tutor_persona: dict = None,
    force_refresh: bool = False,
    custom_api_key: Optional[str] = None,
    custom_base_url: Optional[str] = None,
    raw_title: Optional[str] = "",
    chapter_start_sec: Optional[float] = None,
    chapter_end_sec: Optional[float] = None,
    source_text: Optional[str] = None,
) -> str:
    """
    전체 스크립트를 LLM에 전달하여 챕터 내용에 해당하는 부분을 스스로 찾아서 작성하도록 합니다. (정확도 우선)
    [파트 1: 상세 서술형 학습 본문] + [파트 2: 인터랙티브 학습 장치]의 2단계 엄격 출력 구조를 강제합니다.
    """
    # P2-03: 캐시 키에 PROMPT_VERSION, 모델, 원제, 튜터 페르소나를 포함하여 프롬프트 변경 시 자동 무효화
    persona_role = tutor_persona.get("role", "") if isinstance(tutor_persona, dict) else ""
    active_model = settings.selected_gemini_version if is_gemini_provider(provider) else str(provider or "")
    cache_key_raw = (
        f"{PROMPT_VERSION}_{url_hash}_{section_title}_{provider}_{active_model}_"
        f"{length_preset}_{analogy_preset}_{learner_profile}_{raw_title or ''}_{persona_role}"
    )
    cache_hash = hashlib.md5(cache_key_raw.encode('utf-8')).hexdigest()
    cache_dir = _get_cache_dir()
    cache_file = os.path.join(cache_dir, f"{cache_hash}.txt")

    # N6 / P1-12: pipeline_config의 guardrails 키를 프리셋별로 정합 연결
    is_summary_preset = (length_preset == "핵심 요약")
    default_min_chars = 1000 if is_summary_preset else 1500
    default_narrative_min = 800 if is_summary_preset else 1200
    target_min_chars = default_min_chars
    target_narrative_min = default_narrative_min
    min_grounding_score = 0.03
    try:
        from backend.services.pipeline_config import get_pipeline_config
        pcfg = get_pipeline_config()
        if isinstance(pcfg, dict):
            guard_cfg = pcfg.get("guardrails", {})
            val_cfg = pcfg.get("validation", {})
            if isinstance(guard_cfg, dict):
                total_key = "min_total_chars_summary" if is_summary_preset else "min_total_chars_detailed"
                narr_key = "min_narrative_chars_summary" if is_summary_preset else "min_narrative_chars_detailed"
                if isinstance(guard_cfg.get(total_key), int) and guard_cfg[total_key] >= 300:
                    target_min_chars = guard_cfg[total_key]
                if isinstance(guard_cfg.get(narr_key), int) and guard_cfg[narr_key] >= 200:
                    target_narrative_min = guard_cfg[narr_key]
                raw_grounding = guard_cfg.get("min_source_grounding_score")
                if isinstance(raw_grounding, (int, float)) and 0.0 <= float(raw_grounding) <= 1.0:
                    min_grounding_score = float(raw_grounding)
            # 하위 호환: validation 키가 별도 주입된 경우 보조 반영
            if isinstance(val_cfg, dict):
                if isinstance(val_cfg.get("min_chars"), int) and val_cfg["min_chars"] >= 300:
                    target_min_chars = val_cfg["min_chars"]
                if isinstance(val_cfg.get("min_narrative_chars"), int) and val_cfg["min_narrative_chars"] >= 200:
                    target_narrative_min = val_cfg["min_narrative_chars"]
    except Exception:
        pass

    if not force_refresh and os.path.exists(cache_file):
        try:
            with open(cache_file, "r", encoding="utf-8") as f:
                cached_content = f.read().strip()

            if length_preset == "문서 원본 번역":
                if len(cached_content) >= 50:
                    return cached_content
            else:
                sanitized_cache = sanitize_chapter_narrative(cached_content, section_title)
                is_valid, reason = validate_chapter_narrative(
                    sanitized_cache,
                    min_chars=target_min_chars,
                    min_narrative_chars=target_narrative_min
                )
                if is_valid:
                    return sanitized_cache
                else:
                    print(f"[Cache Invalidation] Auto-invalidating cached chapter '{section_title}': {reason}")
                    try:
                        os.remove(cache_file)
                    except Exception as del_err:
                        print(f"[Cache Invalidation Error] Could not delete {cache_file}: {del_err}")
        except Exception as e:
            print(f"[Cache Read Warning] Failed reading cache file {cache_file}: {e}")

    chunked_context = context_data
    # P2-04: 공식 챕터 타임스탬프가 제공된 경우 [start_sec, end_sec) 구간 자막을 최우선 추출
    ts_sliced = None
    if (
        chapter_start_sec is not None
        and isinstance(context_data, str)
        and not context_data.startswith("GEMINI_FILE_URI::")
    ):
        ts_sliced = slice_transcript_by_timestamps(context_data, chapter_start_sec, chapter_end_sec)
        if ts_sliced:
            chunked_context = ts_sliced
            print(f"[Timestamp Slicing] Chapter '{section_title}' [{chapter_start_sec}s ~ {chapter_end_sec}s]: extracted {len(chunked_context)} chars")

    # 타임스탬프 구간 추출이 불가한 12,000자 초과 대용량 스크립트는 비율 기반 스마트 슬라이싱 폴백
    if not ts_sliced and isinstance(context_data, str) and not context_data.startswith("GEMINI_FILE_URI::") and len(context_data) > 12000:
        total_len = len(context_data)
        safe_total = max(1, total_chunks)
        center_ratio = (chunk_index + 0.5) / safe_total
        center_idx = int(total_len * center_ratio)
        half_window = 4500  # 앞뒤 4,500자 (총 9,000자 윈도우)
        start_idx = max(0, center_idx - half_window)
        end_idx = min(total_len, center_idx + half_window)
        prefix = "...[앞부분 내용 생략]...\n" if start_idx > 0 else ""
        suffix = "\n...[뒷부분 내용 생략]..." if end_idx < total_len else ""
        chunked_context = f"{prefix}{context_data[start_idx:end_idx]}{suffix}"
        print(f"[Smart Slicing] Chapter '{section_title}' ({chunk_index+1}/{safe_total}): extracted {len(chunked_context)} chars (from {start_idx} to {end_idx})")

    if length_preset == "문서 원본 번역":
        system_prompt = f"""
        당신은 전문 번역가입니다.
        제공된 원본 문서(마크다운 형태)에서 챕터 제목 '{section_title}' 부분에 해당하는 내용(하위 섹션 포함)을 추출한 뒤,
        그 내용을 완벽하게 한국어로 1:1 번역하여 출력하세요.

        [매우 중요]
        - 문서에 포함된 표(Table) 형태나 마크다운 이미지 태그(예: `![caption](url)`)는 절대 수정하거나 삭제하지 말고 제자리에 그대로 유지하십시오.
        - 내용을 임의로 요약하거나 가르치는 듯한 말투를 쓰지 마십시오. 오직 원문을 한국어로 직역(Professional Translation)만 하십시오.
        - 만약 '{section_title}'이 "전체 문서"라면 제공된 원본 전체를 처음부터 끝까지 빠짐없이 번역하십시오.
        """
        user_instruction = f"원본 문서 내용:\n\n{chunked_context}\n\n위 내용 중 '{section_title}' 부분을 완벽한 한국어로 번역하십시오."
    else:
        if length_preset == "핵심 요약":
            length_instruction = "핵심 개념과 메커니즘을 명확하고 친절하게 설명하여 최소 1,000자 이상의 알찬 서술형 본문으로 구성하십시오."
        elif length_preset == "적당한 설명":
            length_instruction = "핵심 내용과 원리, 구체적 예시를 충실히 담아 최소 1,500자 이상의 친절하고 상세한 서술형 본문으로 작성하십시오."
        else:
            length_instruction = "절대 내용을 축약하지 말고, 초보자도 완전히 이해할 수 있도록 원리, 배경, 비유, 세부 메커니즘을 최소 2,000자 이상으로 매우 상세하고 깊이 있게 풀어서 작성하십시오."

        if analogy_preset == "비유 없이 담백하게":
            analogy_instruction = "비유를 배제하고 전문 용어를 살려 담백하고 객관적으로 설명하십시오."
        elif analogy_preset == "적절한 비유 추가":
            analogy_instruction = "이해하기 어려운 개념이 나올 때마다 직관적인 비유를 추가하십시오."
        else:
            analogy_instruction = "어려운 기술 용어나 복잡한 개념이 등장할 때마다 일상적인 비유(요리, 식당, 교통 등)를 적극적으로 활용하여 설명하십시오."

        tutor_directive = ""
        if tutor_persona:
            tutor_role = tutor_persona.get("role", "전문 튜터")
            tutor_tone = tutor_persona.get("tone", "친절하고 명확하게")
            tutor_focus = tutor_persona.get("focus_areas", "핵심 내용 설명")

            tutor_directive = f"""
            [AI 튜터 페르소나 (강제 적용)]
            역할(Role): {tutor_role}
            어조(Tone): {tutor_tone}
            집중 영역(Focus Areas): {tutor_focus}

            지시사항: 당신은 위 역할을 수행하는 전문가입니다. 본문 전체의 문체와 내용 전개를 이 '어조'와 '집중 영역'에 완벽히 맞추십시오.
            단, 어떤 페르소나이든 **인사말(예: 안녕하세요, 반갑습니다, 제 이름은~)은 절대 엄격히 금지**됩니다. 본론으로 바로 들어가십시오.
            """
        else:
            tutor_directive = "당신은 영상 내용을 기반으로 학습 가이드를 작성하는 튜터입니다. 단, 인사말은 절대 하지 마십시오."

        system_prompt = build_chapter_system_prompt(
            section_title=section_title,
            tutor_directive=tutor_directive,
            learner_profile=learner_profile,
            analogy_instruction=analogy_instruction,
            length_instruction=length_instruction,
            raw_title=raw_title or ""
        )

        user_instruction = (
            f"[🚨 최우선 필수 지침: 100% 자연스러운 한국어로 번역 및 해설 서술 (Strict Korean Policy)]\n"
            f"원본 영상 스크립트가 영어, 일본어 등 외국어이더라도, 출력되는 모든 마크다운 서술형 본문과 인터랙티브 태그 내용은 100% 자연스럽고 유창한 한국어로 번역 및 풀어서 작성하십시오. 필수 기술 용어(Docker, API, PromptQL 등)를 제외하고 영문 문장을 출력하면 시스템 검증에서 즉시 탈락(Reject)됩니다.\n\n"
            f"다음은 분석할 원본 영상 전체 스크립트입니다:\n\n{chunked_context}\n\n"
            f"=======================================================\n"
            f"[작성 지시: 챕터 '{section_title}']\n"
            f"위 스크립트를 분석하여 '{section_title}'에 대한 마크다운 서술형 학습 본문을 100% 자연스러운 한국어로 먼저 풍부하게 작성({target_min_chars}자 이상)하고, 맨 마지막에 인터랙티브 학습 장치 태그 1개를 부착하세요.\n"
            f"- [100% 한국어 서술]: 본문의 모든 설명, 비유, 인사이트, 팁은 100% 자연스러운 한국어로 번역 및 작성하십시오.\n"
            f"- [도입부 인삿말/자기소개 완전 금지]: '안녕하세요', '여러분의 튜터입니다' 등 의례적인 인사말/자기소개를 절대 쓰지 말고, 챕터의 핵심 질문(Why/What) 또는 흥미로운 실무 배경 한 줄로 곧바로 시작하십시오.\n"
            f"- [메타 텍스트 금지]: '[파트 1...]', '[파트 2...]' 같은 안내용 텍스트를 절대 출력하지 마십시오.\n"
            f"- 절대로 XML 태그나 JSON으로 바로 시작하지 마십시오. 반드시 마크다운 대제목(## {section_title})과 핵심 문제 제기 본문부터 시작하십시오!"
        )

    base_system_prompt = system_prompt
    base_user_instruction = user_instruction
    current_system_prompt = base_system_prompt
    current_user_instruction = base_user_instruction

    async def _call_gemini_async():
        client = get_gemini_client(custom_api_key=custom_api_key)
        model_id = settings.selected_gemini_version or "gemini-3.5-flash-lite"
        if chunked_context.startswith("GEMINI_FILE_URI::"):
            file_name = chunked_context.split("::")[1]
            try:
                cache_name = await asyncio.to_thread(
                    get_or_create_document_cache,
                    file_name,
                    model_id,
                    custom_api_key=custom_api_key,
                )
                from google.genai import types
                response = await async_safe_gemini_generate_content(
                    client=client,
                    model=model_id,
                    contents=[f"{current_system_prompt}\n\n{current_user_instruction}"],
                    config=types.GenerateContentConfig(cached_content=cache_name),
                    max_retries=2,
                    timeout=45.0,
                )
                return response.text
            except Exception as cache_e:
                print(f"[Gemini Cache] Failed to use explicit cache: {cache_e}. Falling back to normal upload.")
                try:
                    uploaded_file = await asyncio.to_thread(client.files.get, name=file_name)
                except Exception as file_get_err:
                    print(f"[Gemini Cache] 원격 파일({file_name}) 재조회 실패: {file_get_err}")
                    raise RuntimeError(f"Gemini 원격 파일({file_name})이 만료되었거나 삭제되었습니다. 문서를 다시 업로드해주세요.")
                contents_payload = [uploaded_file, f"{current_system_prompt}\n\n{current_user_instruction}"]
                response = await async_safe_gemini_generate_content(
                    client=client,
                    model=model_id,
                    contents=contents_payload,
                    max_retries=2,
                    timeout=45.0,
                )
                return response.text
        else:
            contents_payload = [chunked_context, f"{current_system_prompt}\n\n{current_user_instruction}"]
            response = await async_safe_gemini_generate_content(
                client=client,
                model=model_id,
                contents=contents_payload,
                max_retries=2,
                timeout=45.0,
            )
            return response.text

    async def _call_openai_async(target_provider="OpenAI (GPT-4o)"):
        target_model = target_provider or "OpenAI (GPT-4o)"
        p_lower = str(target_provider).lower()
        if "groq" in p_lower:
            target_model = "llama-3.3-70b-versatile"
        elif "openrouter" in p_lower or ":free" in p_lower:
            target_model = target_provider.replace("openrouter/", "") if "/" in target_provider else target_provider
            if target_model in ("openrouter", "openrouter/free", "meta-llama/llama-3.3-70b-instruct:free"):
                target_model = "nvidia/nemotron-3.5-lightning:free"
        elif target_provider == "OpenAI (GPT-4o)":
            target_model = "gpt-4o"
        elif target_provider == "cerebras/gpt-oss-120b":
            target_model = "gpt-oss-120b"
        elif "nemotron" in p_lower or "nvidia" in p_lower:
            target_model = "nvidia/nemotron-3.5-lightning:free"

        candidate_models = [target_model]
        for fallback_m in (
            "google/gemma-4-26b-a4b-it:free",
            "nvidia/nemotron-3.5-lightning:free",
        ):
            if fallback_m not in candidate_models:
                candidate_models.append(fallback_m)

        last_error = None
        for cur_model in candidate_models:
            clean_m = cur_model.replace("openrouter/", "") if "/" in cur_model and cur_model.startswith("openrouter/") else cur_model
            # N11: 호출마다 생성되는 AsyncOpenAI 클라이언트를 finally에서 반드시 close()하여 소켓/커넥션 누수 방지
            if ":free" in cur_model or "openrouter" in cur_model:
                cur_client = get_async_openai_client("openrouter", custom_api_key=custom_api_key, custom_base_url=None, timeout=35.0)
            else:
                cur_client = get_async_openai_client(target_provider, custom_api_key=custom_api_key, custom_base_url=custom_base_url, timeout=30.0)

            try:
                response = await asyncio.wait_for(
                    cur_client.chat.completions.create(
                        model=clean_m,
                        messages=[
                            {"role": "system", "content": current_system_prompt},
                            {"role": "user", "content": current_user_instruction},
                        ],
                    ),
                    timeout=40.0,
                )
                if response and response.choices and len(response.choices) > 0:
                    text_out = response.choices[0].message.content or ""
                    if text_out.strip():
                        return text_out
                print(f"[Warning] Chapter generation failed on {clean_m}: Empty completion response.")
            except Exception as e:
                last_error = e
                print(f"[Warning] Chapter generation failed on {clean_m}: {e}. Trying fallback model if available...")
                continue
            finally:
                close_fn = getattr(cur_client, "close", None)
                if callable(close_fn):
                    try:
                        maybe_coro = close_fn()
                        if asyncio.iscoroutine(maybe_coro):
                            await maybe_coro
                    except Exception:
                        pass
        if last_error:
            raise last_error
        raise RuntimeError(f"All candidate models failed for {target_provider}.")

    used_heuristic = False

    def _build_heuristic_chapter():
        nonlocal used_heuristic
        used_heuristic = True
        print(f"[Heuristic Chapter Fallback] Generating robust heuristic narrative for '{section_title}'...")
        snippet = chunked_context if isinstance(chunked_context, str) and not chunked_context.startswith("GEMINI_FILE_URI::") else ""

        # 웹페이지 스크랩 찌꺼기, 유튜브 UI 및 메타데이터 잡음 필터링 패턴
        junk_patterns = [
            r"%[0-9a-fA-F]{2}",  # URL encoding artifacts (%2C, %2F 등)
            r"https?://", r"www\.", r"\.com", r"\.org", r"redirect\?", r"watch\?v=",
            r"\bviews\b", r"\bago\b", r"조회수", r"구독", r"좋아요", r"\bSubscribe\b",
            r"\bUnmute\b", r"\bplayback\b", r"Follow along", r"\btranscript\b", r"\bNaN\b",
            r"\bChapters\b", r"Skip navigation", r"Search with your voice", r"Sign in",
            r"Copy link", r"Tap to unmute", r"Image \d+", r"!\[Image", r"### \[",
            r"^\d{1,2}:\d{2}", r"\b\d{1,2}:\d{2}\b", r"^\s*-\s*$",
            r"error occurred", r"sharing information", r"protect our community",
            r"Please try again", r"This helps protect", r"\.{3,}more\b", r"\bmore\s*$",
            r"Visiting Partner", r"sits down with", r"at the original", r"office in Mountain View"
        ]
        junk_regex = re.compile("|".join(junk_patterns), re.IGNORECASE)

        clean_sentences = []
        for line in snippet.split("\n"):
            line_str = line.strip()
            if len(line_str) < 25 or len(line_str) > 350:
                continue
            if line_str.startswith(("#", "[", "http", "www", "!", "%", "@", "-", "*")):
                continue
            if junk_regex.search(line_str):
                continue
            # 단어 수가 4개 이상인 온전한 문장 채택
            words = line_str.split()
            if len(words) < 4:
                continue
            clean_sentences.append(line_str)

        clean_title = re.sub(r'\(.*?\)', '', section_title).strip() or section_title
        clean_title = re.sub(r'^[0-9]+[\.\s\-]+', '', clean_title).strip() or clean_title

        # 가드레일: 한국어 문장만 채택하여 영문 에러 메시지나 날것의 영어 원문이 노출되는 것을 완벽 방지
        korean_sentences = [
            s for s in clean_sentences
            if len(re.findall(r'[가-힣]', s)) >= 10
        ]

        if korean_sentences and len(korean_sentences) >= 2:
            extracted_body = "\n\n".join(korean_sentences[:6])
        else:
            extracted_body = (
                f"이 주제의 본질을 명확히 이해하기 위해서는 핵심 원리와 실제 적용 사례를 입체적으로 살펴보아야 합니다.\n\n"
                f"첫째, 주요 문제의식과 핵심 가설을 구체적으로 점검하고, 왜 이 관점이 중요한지 맥락을 짚어봅니다. "
                f"이를 통해 표면적인 현상 너머에 자리 잡은 근본적인 원인을 조망할 수 있습니다.\n\n"
                f"둘째, 현실에서 마주하는 다양한 변수와 도전 과제를 선제적으로 고려하여, 보다 유연하고 실질적인 해결 방안을 모색합니다."
            )

        # 불필요한 접두어(도입:, 실전 적용: 등) 및 끝자리 물음표 정제
        topic_phrase = re.sub(r'^(?:도입|개요|실전\s*(?:적용|제언)|핵심\s*(?:요약|정리|분석)|최종\s*점검|안정성\s*확보|종합\s*고찰)\s*[:：\-]\s*', '', clean_title).strip()
        topic_phrase = re.sub(r'[?\.]$', '', topic_phrase).strip() or clean_title

        return (
            f"## {section_title}\n\n"
            f"**{topic_phrase}**에 관한 핵심 맥락과 실천적 통찰을 체계적으로 살펴봅니다.\n\n"
            f"### 1. 핵심 배경 및 주요 논점\n"
            f"이번 논의의 출발점은 이 주제가 제기하는 본질적인 가치와 현실적인 시사점을 명확히 짚어보는 데 있습니다. "
            f"단순한 지식의 나열을 넘어, 왜 이 논의가 중요한지 그 배경과 핵심 질문을 명확히 정립하는 것이 올바른 학습의 첫걸음입니다. "
            f"기본 전제부터 심화 시사점까지 단계별로 점검함으로써, 전체 맥락 속에서 핵심 요점을 흔들림 없이 파악할 수 있습니다.\n\n"
            f"### 2. 세부 내용 및 상세 해설\n"
            f"{extracted_body}\n\n"
            f"각 논점과 실천 방안은 유기적으로 맞물려 있으며, 실무나 일상에서 실질적인 판단을 내릴 때 유용한 나침반 역할을 합니다. "
            f"복잡한 상황에서도 본질에 집중하고 올바른 결정을 내릴 수 있도록 돕는 구체적인 원칙과 통찰을 제공합니다.\n\n"
            f"### 3. 핵심 인사이트 및 시사점\n"
            f"이 내용을 실제 상황에 효과적으로 적용하기 위해 기억해야 할 핵심 원칙은 다음과 같습니다:\n"
            f"1. **본질에 집중하기**: 겉으로 드러나는 복잡한 조건에 휘둘리지 않고 문제의 핵심을 관통하는 본질적인 가치에 집중합니다.\n"
            f"2. **단계적 실행과 피드백**: 한 번에 완벽을 추구하기보다 빠른 실행과 기민한 피드백을 통해 방향을 지속적으로 보정합니다.\n"
            f"3. **장기적 관점 견지**: 단기적인 이익이나 장애물에 일희일비하지 않고 장기적인 비전과 지속 가능성을 지향합니다.\n\n"
            f"> **💡 핵심 인사이트**\n"
            f"> {topic_phrase}에 담긴 핵심 가치는 원리와 현실 맥락의 유기적 결합에 있습니다. "
            f"> 원리를 깊이 이해하고 자신의 상황에 맞게 유연하게 적용할 때 가장 강력한 변화와 성과를 이끌어낼 수 있습니다.\n\n"
            f"### 4. 실무 활용 팁 & 점검 포인트\n"
            f"- 현재 마주한 상황에서 가장 시급하게 해결해야 할 핵심 과제가 무엇인지 명확히 정의하십시오.\n"
            f"- 원칙을 기계적으로 적용하기보다 현장의 맥락과 실제 조건에 맞추어 유연하게 응용하십시오.\n"
            f"- 지속적인 점검과 회고를 통해 배운 내용을 자신의 경험으로 내재화하십시오.\n\n"
            f"<quiz>\n"
            f'{{"question": "본 챕터에서 다룬 핵심 원칙 중 가장 우선적으로 견지해야 할 사항은 무엇인가요?", '
            f'"options": ["상황의 본질을 명확히 정의하고 단계적으로 검증하기", "원인 분석 없이 단기 결과에만 집중하기", "주변 피드백을 무시하고 기존 방식만 고수하기", "모든 계획을 확정하기 전까지 실행을 무한정 미루기"], '
            f'"answer": 0, "explanation": "핵심적인 문제의식을 바탕으로 단계적인 실행과 피드백을 통해 완성해 나가는 것이 가장 중요합니다."}}\n'
            f"</quiz>"
        )

    async def _call_api_async():
        from backend.services.llm.agy_cli import should_use_agy_cli, async_call_agy_cli
        if should_use_agy_cli(provider) and not custom_api_key:
            return await async_call_agy_cli(
                current_user_instruction,
                system_prompt=current_system_prompt,
                timeout_sec=110,
            )

        if is_gemini_provider(provider):
            try:
                return await _call_gemini_async()
            except Exception as e:
                print(f"[Harness Fallback] Gemini failed: {e}. Switching to Fallback model (OpenAI).")
                try:
                    return await _call_openai_async(provider or "OpenAI (GPT-4o)")
                except Exception as e2:
                    print(f"[Harness Error] Both Gemini and OpenAI chapter generation failed: {e2}. Triggering Heuristic Fallback.")
                    return _build_heuristic_chapter()
        else:
            try:
                return await _call_openai_async(provider)
            except Exception as e:
                print(f"[Harness Fallback] OpenAI failed: {e}. Switching to Fallback model (Gemini).")
                try:
                    return await _call_gemini_async()
                except Exception as e2:
                    print(f"[Harness Error] Both OpenAI and Gemini chapter generation failed: {e2}. Triggering Heuristic Fallback.")
                    return _build_heuristic_chapter()

    from backend.services.llm.agy_cli import should_use_agy_cli
    call_timeout = 125.0 if (should_use_agy_cli(provider) and not custom_api_key) else 55.0
    try:
        # P1-09: 완전 비동기 코루틴 실행 (타임아웃 시 스레드 풀 점유 없이 실제 취소)
        result = await asyncio.wait_for(_call_api_async(), timeout=call_timeout)
    except Exception as wait_err:
        print(f"[LLM Wait Exception/Timeout] Chapter '{section_title}' timed out or failed ({wait_err}). Generating robust heuristic chapter...")
        result = _build_heuristic_chapter()

    result = sanitize_chapter_narrative(result, section_title)

    # P1-09: 단일 검증 재시도 루프 (최대 2회)
    max_validation_attempts = 2
    for attempt in range(max_validation_attempts):
        if used_heuristic:
            break
        if not result:
            result = ""

        if length_preset == "문서 원본 번역":
            if len(result.strip()) >= 50:
                break
        else:
            is_valid, reason = validate_chapter_narrative(
                result,
                min_chars=target_min_chars,
                min_narrative_chars=target_narrative_min
            )
            # P1-06 / F-3: Gemini URI 경로에서도 별도 전달된 source_text를 포함해 한국어 원문 근거 검증 수행
            grounding_source = (
                source_text
                if isinstance(source_text, str) and source_text.strip()
                else (
                    context_data
                    if isinstance(context_data, str) and not context_data.startswith("GEMINI_FILE_URI::")
                    else ""
                )
            )
            if (
                is_valid
                and min_grounding_score > 0
                and grounding_source
                and len(re.findall(r'[가-힣]', grounding_source)) >= 100
            ):
                grounding_score = measure_source_grounding(result, grounding_source)
                if grounding_score < min_grounding_score:
                    is_valid = False
                    reason = (
                        f"원문 근거 중첩률 미달 ({grounding_score:.3f} < {min_grounding_score:.3f}): "
                        f"원문 핵심 개념과 용어를 충분히 반영해 다시 작성하십시오."
                    )
            if is_valid:
                break

            print(f"[Narrative Validation Warning] Chapter '{section_title}' failed validation (attempt {attempt+1}/{max_validation_attempts}): {reason}. Retrying with reinforced narrative directive...")

            korean_extra = ""
            if "한국어" in reason:
                korean_extra = (
                    "🚨 [경고: 외국어 미번역 감지!] 이전 출력이 한국어가 아닌 외국어(영어 등)로 작성되었습니다.\n"
                    "지금 즉시 본문의 모든 설명과 문장을 100% 유창하고 자연스러운 한국어로 번역 및 해설하여 작성하십시오!\n"
                    "고유 기술 명칭(예: Docker, API, PromptQL 등) 외에 영문 문장이 단 하나라도 포함되어서는 안 됩니다!\n"
                )

            escalation = (
                f"\n\n[🚨 치명적 오류 수정 지시: 지침 위반 ({reason})]\n"
                f"{korean_extra}"
                f"이전 출력에서 서술형 학습 본문이 누락되거나 분량이 부족했거나, 인사말/메타텍스트가 포함되었거나, 한국어로 번역되지 않았습니다.\n"
                f"절대로 인사말(안녕하세요, 반갑습니다, 여러분의 튜터입니다 등)이나 메타 태그([파트 1...])를 출력하지 마십시오!\n"
                f"반드시 마크다운 대제목(## {section_title})으로 시작하여, 최소 {target_min_chars}자 이상의 깊이 있는 100% 한국어 서술형 본문(도입 훅, 상세 원리 및 비유, 핵심 인사이트 박스, 실무 팁)을 먼저 완벽히 작성한 뒤, 맨 마지막에만 1개의 인터랙티브 태그를 부착하십시오!\n"
                f"절대로 XML 태그로 바로 시작하거나 본문 없이 태그만 출력하지 마십시오!\n"
            )
            current_system_prompt = escalation + base_system_prompt
            current_user_instruction = escalation + base_user_instruction
            try:
                raw_retry = await asyncio.wait_for(_call_api_async(), timeout=60.0)
                result = sanitize_chapter_narrative(raw_retry, section_title)
            except Exception as retry_err:
                print(f"[Narrative Retry Error] Retry attempt {attempt+1} failed: {retry_err}")

    used_synthetic_fallback = False
    # Fallback 합성 가드레일: 재시도 후에도 태그로 시작하거나 순수 데이터 블록이거나 한국어 번역이 누락된 경우 서술형 본문 구조 강제 보정
    if length_preset != "문서 원본 번역":
        trimmed_res = result.strip() if result else ""
        korean_chars_final = len(re.findall(r'[가-힣]', trimmed_res))
        is_non_korean = korean_chars_final < 150
        if FORBIDDEN_START_PATTERN.match(trimmed_res) or trimmed_res.startswith(("{", "[")) or is_non_korean:
            used_synthetic_fallback = True
            tag_match = INTERACTIVE_TAG_PATTERN.search(trimmed_res)
            tag_block = ""
            if tag_match:
                tag_name = tag_match.group(1).lower()
                end_tag = f"</{tag_name}>"
                end_pos = trimmed_res.find(end_tag)
                if end_pos != -1:
                    tag_block = trimmed_res[tag_match.start():end_pos + len(end_tag)].strip()
                else:
                    tag_block = trimmed_res[tag_match.start():].strip()
                    if not tag_block.endswith(end_tag):
                        tag_block += f"\n{end_tag}"
            elif trimmed_res.startswith(("{", "[")):
                tag_block = f"<feynman>\n{trimmed_res}\n</feynman>"
            elif not is_non_korean:
                tag_block = trimmed_res
            else:
                tag_block = ""

            clean_t = re.sub(r'\(.*?\)', '', section_title).strip() or section_title
            clean_t = re.sub(r'^[0-9]+[\.\s\-]+', '', clean_t).strip() or clean_t
            # 불필요한 접두어(도입:, 실전 적용: 등) 및 끝자리 물음표 정제
            topic_phrase = re.sub(r'^(?:도입|개요|실전\s*(?:적용|제언)|핵심\s*(?:요약|정리|분석)|최종\s*점검|안정성\s*확보|종합\s*고찰)\s*[:：\-]\s*', '', clean_t).strip()
            topic_phrase = re.sub(r'[?\.]$', '', topic_phrase).strip() or clean_t

            result = (
                f"## {section_title}\n\n"
                f"**{topic_phrase}**에 관한 핵심 개념과 주요 맥락을 체계적으로 짚어보겠습니다.\n\n"
                f"### 1. 도입 및 핵심 배경\n"
                f"본 파트에서 다루는 내용은 전체 주제의 맥락과 기본 원리를 체계적으로 이해하는 데 있어 중요한 비중을 차지합니다. "
                f"기초 개념을 충실히 다지고 단계별 흐름을 입체적으로 파악함으로써 전체적인 이해도와 실무 적용력을 크게 높일 수 있습니다.\n\n"
                f"### 2. 세부 내용 및 직관적 해설\n"
                f"이 주제의 본질을 정확히 파악하기 위해서는 다양한 실제 사례와 구체적인 적용 맥락을 함께 살펴보는 것이 효과적입니다. "
                f"각 핵심 요소가 유기적으로 상호작용하는 원리를 이해하면, 복잡한 상황에서도 본질에 집중하는 올바른 해결 방식을 찾아낼 수 있습니다.\n\n"
                f"> **💡 핵심 인사이트**\n"
                f"> {topic_phrase}에 담긴 핵심 가치는 원리와 현실 맥락의 유기적 결합에 있습니다. 개별 세부 사항에 매몰되기보다 전체적인 시스템 흐름과 목적 지향적 관점에서 파악하는 통찰이 필수적입니다.\n\n"
                f"### 3. 실무 활용 팁 & 주의사항\n"
                f"- 현장에 적용하기 전에 기본 전제 조건과 핵심 요구사항을 사전에 면밀히 검토하십시오.\n"
                f"- 학습한 원칙을 기계적으로 적용하기보다 실제 상황과 주변 환경에 맞추어 유연하고 주도적으로 응용하십시오.\n\n"
                f"{tag_block}"
            )

    result = sanitize_chapter_narrative(result, section_title)
    is_fallback_output = bool(used_heuristic or used_synthetic_fallback)

    # P1-08: 휴리스틱/합성 폴백 결과는 디스크 캐시에 절대 저장하지 않음
    if is_fallback_output:
        print(f"[Cache Skip] Fallback chapter '{section_title}' will not be cached.")
        return f"<!-- studyguide:fallback -->\n{result}"

    if length_preset == "문서 원본 번역":
        if result and len(result.strip()) >= 50:
            with open(cache_file, "w", encoding="utf-8") as f:
                f.write(result)
    else:
        is_valid, reason = validate_chapter_narrative(
            result,
            min_chars=target_min_chars,
            min_narrative_chars=target_narrative_min
        )
        # F-3: 최종 캐시 저장 직전에도 원문 근거 중첩률 재확인 — 미달 시 캐시 저장 금지 및 경고 마커 부착
        final_grounding_source = (
            source_text
            if isinstance(source_text, str) and source_text.strip()
            else (
                context_data
                if isinstance(context_data, str) and not context_data.startswith("GEMINI_FILE_URI::")
                else ""
            )
        )
        low_grounding = False
        if (
            is_valid
            and min_grounding_score > 0
            and final_grounding_source
            and len(re.findall(r'[가-힣]', final_grounding_source)) >= 100
        ):
            final_g_score = measure_source_grounding(result, final_grounding_source)
            if final_g_score < min_grounding_score:
                low_grounding = True
                is_valid = False
                reason = f"원문 근거 중첩률 최종 미달 ({final_g_score:.3f} < {min_grounding_score:.3f})"

        if is_valid:
            try:
                with open(cache_file, "w", encoding="utf-8") as f:
                    f.write(result)
            except Exception as w_err:
                print(f"[Cache Write Error] Failed to write cache {cache_file}: {w_err}")
        else:
            print(f"[Cache Reject] Chapter '{section_title}' output not cached: {reason}")
            if low_grounding:
                return f"<!-- studyguide:low_grounding -->\n{result}"

    return result
