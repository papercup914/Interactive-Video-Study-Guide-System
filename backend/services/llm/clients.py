import asyncio
import inspect
import ipaddress
import os
import socket
import time
import re
from concurrent.futures import ThreadPoolExecutor
from typing import Optional, Any
from urllib.parse import urlparse
from google import genai
from backend.config import settings

# LLM 비동기 작업을 위한 전용 Bounded ThreadPool (무제한 스레드 생성 DoS 방지)
_MAX_LLM_WORKERS = max(4, int(os.getenv("CHAPTER_GENERATION_CONCURRENCY", str(settings.chapter_generation_concurrency))) * 2)
_llm_executor = ThreadPoolExecutor(max_workers=_MAX_LLM_WORKERS, thread_name_prefix="llm_bounded_worker")

def _should_retry_error(exception: BaseException) -> bool:
    """인증 오류, 결제/크레딧 부족(402), 404(모델 없음), 설정 누락, 타임아웃은 재시도하지 않고 즉시 Fallback으로 넘깁니다."""
    err_str = str(exception).lower()
    non_retry_keywords = (
        "authentication", "401", "api_key", "invalid_api_key", "incorrect api key",
        "404", "not_found", "model not found", "unsupported",
        "402", "payment_required", "insufficient_quota", "credit_balance_exhausted", "billing",
        "readtimeout", "connecttimeout", "timed out", "timeout"
    )
    if any(k in err_str for k in non_retry_keywords):
        return False
    if isinstance(exception, (ValueError, ImportError, TypeError)):
        return False
    return True

FALLBACK_GEMINI_MODELS = [
    "gemini-3.5-flash-lite",
    "gemini-3.6-flash",
    "gemini-flash-lite-latest",
    "gemini-flash-latest"
]

def safe_gemini_generate_content(client, model: str, contents: Any, config: Any = None, max_retries: int = 3):
    """
    Google Gemini API 호출 시:
    1) 일일 무료 할당량(RequestsPerDay)이 소진되면 다음 가용 모델(3.5-flash-lite, 3.6-flash 등)로 즉시 자동 스위칭합니다.
    2) 분당 한도(RPM) 초과 시 서버가 요구한 대기 시간 동안 대기 후 자동 재시도합니다.
    3) 타임아웃 발생 시 현재 모델에서 무한 대기하지 않고 다음 가용 모델로 즉시 전환합니다.
    """
    target_model = model or settings.selected_gemini_version or "gemini-3.5-flash-lite"
    candidate_models = [target_model] + [m for m in FALLBACK_GEMINI_MODELS if m != target_model]
    
    last_err = None
    for current_model in candidate_models:
        for attempt in range(1, max_retries + 1):
            try:
                if config is not None:
                    return client.models.generate_content(model=current_model, contents=contents, config=config)
                else:
                    return client.models.generate_content(model=current_model, contents=contents)
            except Exception as e:
                err_str = str(e)
                err_str_lower = err_str.lower()
                last_err = e
                is_quota = "429" in err_str or "RESOURCE_EXHAUSTED" in err_str or "quota" in err_str_lower
                is_unavailable = "503" in err_str or "404" in err_str or "not_found" in err_str_lower or "unavailable" in err_str_lower or "no longer available" in err_str_lower
                is_timeout = "timeout" in err_str_lower or "timed out" in err_str_lower or "readtimeout" in err_str_lower
                
                if is_timeout:
                    print(f"[Gemini Timeout Fallback] Model '{current_model}' timed out -> Switching immediately to next candidate model...")
                    break
                
                if is_quota or is_unavailable:
                    is_daily_quota = (
                        "generaterequestsperday" in err_str_lower or 
                        "free_tier_requests" in err_str_lower or 
                        "limit: 20" in err_str_lower or
                        "limit: 15" in err_str_lower or
                        is_unavailable
                    )
                    if is_daily_quota:
                        print(f"[Gemini Quota Switch] Model '{current_model}' Daily Quota Exhausted or Unavailable -> Switching to next candidate model...")
                        break
                    
                    if attempt < max_retries:
                        delay_match = re.search(r'retry in (\d+(?:\.\d+)?)s', err_str, re.IGNORECASE)
                        delay = max(5, int(float(delay_match.group(1))) + 2) if delay_match else min(30, 10 * attempt)
                        print(f"[Gemini Rate Limit] Model '{current_model}' RPM limit reached. Waiting {delay}s before retry ({attempt}/{max_retries})...")
                        time.sleep(delay)
                    else:
                        print(f"[Gemini Model Fallback] Model '{current_model}' max retries reached -> Switching to next model.")
                        break
                else:
                    raise e
                    
    if last_err:
        raise last_err


async def async_safe_gemini_generate_content(
    client,
    model: str,
    contents: Any,
    config: Any = None,
    max_retries: int = 2,
    timeout: float = 45.0,
):
    """
    P1-09: Google GenAI 비동기 SDK(client.aio) 기반 호출 래퍼.
    - time.sleep 대신 asyncio.sleep을 사용하고, 각 호출에 asyncio.wait_for 타임아웃을 걸어
      취소/타임아웃 시 스레드 풀을 점유하는 좀비 스레드가 발생하지 않습니다.
    """
    target_model = model or settings.selected_gemini_version or "gemini-3.5-flash-lite"
    candidate_models = [target_model] + [m for m in FALLBACK_GEMINI_MODELS if m != target_model]

    last_err = None
    for current_model in candidate_models:
        for attempt in range(1, max_retries + 1):
            try:
                aio_models = getattr(getattr(client, "aio", None), "models", None)
                aio_fn = getattr(aio_models, "generate_content", None)
                if inspect.iscoroutinefunction(aio_fn):
                    call = (
                        aio_fn(model=current_model, contents=contents, config=config)
                        if config is not None
                        else aio_fn(model=current_model, contents=contents)
                    )
                    return await asyncio.wait_for(call, timeout=timeout)
                # 테스트용 동기 Mock client 폴백
                return await asyncio.wait_for(
                    asyncio.to_thread(
                        client.models.generate_content,
                        model=current_model,
                        contents=contents,
                        **({"config": config} if config is not None else {}),
                    ),
                    timeout=timeout,
                )
            except asyncio.TimeoutError as te:
                last_err = te
                print(f"[Async Gemini Timeout] Model '{current_model}' timed out after {timeout}s -> Switching to next model.")
                break
            except Exception as e:
                err_str = str(e)
                err_str_lower = err_str.lower()
                last_err = e
                is_quota = "429" in err_str or "RESOURCE_EXHAUSTED" in err_str or "quota" in err_str_lower
                is_unavailable = "503" in err_str or "404" in err_str or "not_found" in err_str_lower or "unavailable" in err_str_lower
                is_timeout = "timeout" in err_str_lower or "timed out" in err_str_lower

                if is_timeout:
                    break

                if is_quota or is_unavailable:
                    is_daily_quota = (
                        "generaterequestsperday" in err_str_lower
                        or "free_tier_requests" in err_str_lower
                        or is_unavailable
                    )
                    if is_daily_quota:
                        break
                    if attempt < max_retries:
                        delay = min(10.0, 2.0 * attempt)
                        await asyncio.sleep(delay)
                    else:
                        break
                else:
                    raise e

    if last_err:
        raise last_err

def get_gemini_client(custom_api_key: Optional[str] = None):
    api_key = custom_api_key or settings.gemini_api_key or os.getenv("GEMINI_API_KEY")
    if not api_key or api_key == "여기에_GEMINI_API_키를_입력하세요":
        raise ValueError("GEMINI_API_KEY 환경 변수가 설정되지 않았습니다.")
    return genai.Client(api_key=api_key, http_options={"timeout": 60000})

def is_gemini_provider(provider: str = None) -> bool:
    """주어진 provider 문자열이 Gemini 계열인지 확인합니다."""
    p = str(provider).lower().strip() if provider else ""
    if any(k in p for k in ("groq", "openrouter", "openai", "cerebras", "glm", "nvidia", "byok", "gpt", ":free")):
        return False
    if not provider:
        gemini_key = settings.gemini_api_key or os.getenv("GEMINI_API_KEY")
        alt_key = settings.groq_api_key or settings.openrouter_api_key or os.getenv("GROQ_API_KEY") or os.getenv("OPENROUTER_API_KEY")
        if not gemini_key and alt_key:
            return False
        return True
    return "gemini" in p or "google" in p or p == "default"

def validate_custom_base_url(url: str) -> str:
    """
    BYOK 사용자 지정 base_url의 보안 유효성을 검증합니다 (P0-04 SSRF 방지).
    - https 스킴만 허용
    - localhost, 내부 도메인 및 사설/루프백/링크로컬 IP 대역 차단
    """
    if not isinstance(url, str) or not url.strip():
        raise ValueError("유효하지 않은 custom_base_url입니다.")

    cleaned = url.strip()
    parsed = urlparse(cleaned)
    if parsed.scheme.lower() != "https":
        raise ValueError("custom_base_url은 https:// 스킴만 허용됩니다.")

    hostname = (parsed.hostname or "").strip().lower().rstrip(".")
    if not hostname:
        raise ValueError("custom_base_url에 유효한 호스트명이 필요합니다.")

    blocked_hosts = {"localhost", "127.0.0.1", "0.0.0.0", "::1", "metadata.google.internal"}
    if hostname in blocked_hosts or hostname.endswith((".local", ".internal", ".localhost")):
        raise ValueError(f"허용되지 않은 내부 호스트입니다: {hostname}")

    cgnat_net = ipaddress.ip_network("100.64.0.0/10")

    def _is_forbidden_ip(ip_str: str) -> bool:
        try:
            ip_obj = ipaddress.ip_address(ip_str)
            if isinstance(ip_obj, ipaddress.IPv4Address) and ip_obj in cgnat_net:
                return True
            return (
                not ip_obj.is_global
                or ip_obj.is_private
                or ip_obj.is_loopback
                or ip_obj.is_link_local
                or ip_obj.is_multicast
                or ip_obj.is_reserved
                or ip_obj.is_unspecified
            )
        except ValueError:
            return True

    # IP 리터럴 직접 검사
    try:
        ipaddress.ip_address(hostname)
        if _is_forbidden_ip(hostname):
            raise ValueError(f"사설/루프백/예약 IP 대역은 허용되지 않습니다: {hostname}")
        return cleaned
    except ValueError as e:
        if "허용되지 않습니다" in str(e):
            raise

    # N10: 도메인 DNS 해석 실패 시 fail-closed 거부 및 모든 해석 IP가 글로벌 공인 IP인지 검증
    try:
        infos = socket.getaddrinfo(hostname, None)
        if not infos:
            raise ValueError(f"호스트명의 IP 주소를 확인할 수 없습니다: {hostname}")
        for info in infos:
            addr = info[4][0]
            if _is_forbidden_ip(addr):
                raise ValueError(f"내부 네트워크 IP로 해석되는 호스트는 허용되지 않습니다: {hostname}")
    except socket.gaierror:
        raise ValueError(f"호스트명을 DNS로 확인할 수 없습니다: {hostname}")

    return cleaned


def get_openai_client(
    provider: str = None, 
    custom_api_key: Optional[str] = None, 
    custom_base_url: Optional[str] = None,
    timeout: float = 60.0
):
    """OpenAI 호환 API 클라이언트(Groq, OpenRouter, NVIDIA NIM, Cerebras, OpenAI, BYOK)를 생성합니다."""
    cleaned_custom_key = custom_api_key.strip() if isinstance(custom_api_key, str) and custom_api_key.strip() else None
    cleaned_custom_url = custom_base_url.strip() if isinstance(custom_base_url, str) and custom_base_url.strip() else None

    # P0-04: custom_base_url 단독 입력으로 서버 API 키가 임의 URL로 유출되는 경로 원천 차단
    if cleaned_custom_url and not cleaned_custom_key:
        raise ValueError("custom_base_url은 개인 API 키(custom_api_key)와 함께 제공되어야 합니다.")

    if cleaned_custom_url:
        cleaned_custom_url = validate_custom_base_url(cleaned_custom_url)

    api_key = cleaned_custom_key
    target_base_url = cleaned_custom_url
    p_lower = str(provider).lower() if provider else ""
    
    if not api_key:
        # 서버 키 사용 경로: 반드시 서버가 지정한 공식 엔드포인트만 사용 (target_base_url은 None 상태 보장)
        if "groq" in p_lower:
            api_key = settings.groq_api_key or os.getenv("GROQ_API_KEY")
            target_base_url = "https://api.groq.com/openai/v1"
        elif "openrouter" in p_lower or ":free" in p_lower:
            api_key = settings.openrouter_api_key or os.getenv("OPENROUTER_API_KEY")
            target_base_url = "https://openrouter.ai/api/v1"
        elif provider == "cerebras/gpt-oss-120b":
            api_key = settings.cerebras_api_key or os.getenv("CEREBRAS_API_KEY")
            target_base_url = "https://api.cerebras.ai/v1"
        elif provider == "glm-5.2":
            api_key = settings.glm_api_key or os.getenv("GLM_API_KEY")
        elif "nemotron" in p_lower or "nvidia" in p_lower:
            api_key = settings.nemotron_3_ultra_api_key or settings.glm_api_key or os.getenv("NEMOTRON_3_ULTRA_API_KEY") or os.getenv("GLM_API_KEY")
            target_base_url = "https://integrate.api.nvidia.com/v1"
        elif (settings.openai_api_key or os.getenv("OPENAI_API_KEY")) and (settings.openai_api_key or os.getenv("OPENAI_API_KEY")) != "여기에_OPENAI_API_키를_입력하세요":
            api_key = settings.openai_api_key or os.getenv("OPENAI_API_KEY")
        else:
            if settings.openrouter_api_key or os.getenv("OPENROUTER_API_KEY"):
                api_key = settings.openrouter_api_key or os.getenv("OPENROUTER_API_KEY")
                target_base_url = "https://openrouter.ai/api/v1"
            elif settings.groq_api_key or os.getenv("GROQ_API_KEY"):
                api_key = settings.groq_api_key or os.getenv("GROQ_API_KEY")
                target_base_url = "https://api.groq.com/openai/v1"
            elif settings.nemotron_3_ultra_api_key or os.getenv("NEMOTRON_3_ULTRA_API_KEY"):
                api_key = settings.nemotron_3_ultra_api_key or os.getenv("NEMOTRON_3_ULTRA_API_KEY")
                target_base_url = "https://integrate.api.nvidia.com/v1"
            
    if not api_key:
        raise ValueError(f"{provider if provider else 'AI'} 모델을 위한 API 키가 설정되지 않았습니다. 개인 API Key를 입력하거나 .env 설정을 확인해주세요.")
    
    # 키 접두사 기반 자동 엔드포인트 판별
    if not cleaned_custom_url:
        if api_key.startswith("sk-or-"):
            target_base_url = "https://openrouter.ai/api/v1"
        elif api_key.startswith("gsk_"):
            target_base_url = "https://api.groq.com/openai/v1"
        elif api_key.startswith("nvapi-"):
            target_base_url = "https://integrate.api.nvidia.com/v1"
        elif not target_base_url:
            target_base_url = settings.openai_base_url or os.getenv("OPENAI_BASE_URL")

    # OpenRouter 전용 엄격 격리: 키가 sk-or-로 시작하거나 openrouter/free 계열이면 타 엔드포인트(NVIDIA 등) 오염 방지
    if (api_key and api_key.startswith("sk-or-")) or ("openrouter" in p_lower) or (":free" in p_lower):
        if not target_base_url or "openrouter.ai" not in target_base_url:
            target_base_url = "https://openrouter.ai/api/v1"

    base_url = target_base_url
        
    try:
        import openai
        return openai.Client(api_key=api_key, base_url=base_url, timeout=timeout)
    except ImportError:
        raise ImportError("openai 패키지가 설치되지 않았습니다. pip install openai 를 실행하세요.")


def get_async_openai_client(
    provider: str = None,
    custom_api_key: Optional[str] = None,
    custom_base_url: Optional[str] = None,
    timeout: float = 45.0,
):
    """P1-09: 비동기 OpenAI 호환 클라이언트(AsyncOpenAI)를 생성합니다 (P0-04 보안 검증 동일 적용)."""
    sync_client = get_openai_client(
        provider=provider,
        custom_api_key=custom_api_key,
        custom_base_url=custom_base_url,
        timeout=timeout,
    )
    import openai
    return openai.AsyncOpenAI(
        api_key=sync_client.api_key,
        base_url=str(sync_client.base_url),
        timeout=timeout,
    )
