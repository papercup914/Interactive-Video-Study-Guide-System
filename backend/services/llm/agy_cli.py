"""
로컬 개발/테스트 전용 Antigravity CLI (`agy -p`) LLM 어댑터.

보안 원칙:
- APP_ENV가 development / dev / local인 경우에만 허용됩니다.
- 운영 환경(production)에서는 LOCAL_USE_AGY_CLI=true 또는 provider='agy-cli'여도
  서브프로세스를 절대 실행하지 않고 차단합니다.
"""

import asyncio
import os
import shutil
import subprocess
from typing import Optional


_DEV_ENVS = {"development", "dev", "local"}
# Windows CreateProcess 명령줄 최대 길이(32,767자)를 안전하게 회피하기 위한 상한
_MAX_CLI_PROMPT_CHARS = 16000


def is_local_dev_env() -> bool:
    app_env = os.getenv("APP_ENV", "").strip().lower()
    return app_env in _DEV_ENVS


def is_agy_cli_provider(provider: Optional[str]) -> bool:
    if not provider:
        return False
    p = str(provider).strip().lower()
    return p in ("agy-cli", "agy", "agy cli", "antigravity-cli") or p.startswith("agy-cli/")


def should_use_agy_cli(provider: Optional[str] = None) -> bool:
    """
    현재 요청에서 로컬 agy CLI를 사용할지 판별합니다.
    - 운영 환경(APP_ENV != development/dev/local)에서는 무조건 False.
    - 로컬 개발 환경에서 LOCAL_USE_AGY_CLI=true 이거나 provider가 'agy-cli'일 때 True.
    """
    if not is_local_dev_env():
        return False
    if is_agy_cli_provider(provider):
        return True
    flag = os.getenv("LOCAL_USE_AGY_CLI", "").strip().lower()
    return flag in ("true", "1", "yes")


def _resolve_agy_binary() -> str:
    custom_bin = os.getenv("AGY_CLI_PATH", "").strip()
    if custom_bin and os.path.isfile(custom_bin):
        return custom_bin
    found = shutil.which("agy") or shutil.which("agy.exe")
    if found:
        return found
    raise FileNotFoundError(
        "agy CLI 실행 파일을 찾을 수 없습니다. PATH에 agy가 등록되어 있는지 또는 AGY_CLI_PATH를 확인해 주세요."
    )


def _compose_prompt(prompt: str, system_prompt: Optional[str] = None) -> str:
    combined = f"{system_prompt.strip()}\n\n{prompt.strip()}" if system_prompt else (prompt or "").strip()
    if len(combined) <= _MAX_CLI_PROMPT_CHARS:
        return combined
    # 긴 원문 스크립트는 Windows 명령줄 제한을 넘지 않도록 앞/중간/뒤 핵심 구간을 보존
    head_len = 7000
    mid_len = 2500
    tail_len = 5500
    mid_start = max(head_len, (len(combined) // 2) - (mid_len // 2))
    return (
        combined[:head_len]
        + "\n\n[... 중간 내용 생략 (CLI 길이 제한 최적화) ...]\n\n"
        + combined[mid_start:mid_start + mid_len]
        + "\n\n[... 후반부 내용 계속 ...]\n\n"
        + combined[-tail_len:]
    )


def _build_agy_command(
    full_prompt: str,
    model: Optional[str] = None,
    timeout_sec: int = 120,
    json_schema: Optional[str] = None,
) -> list[str]:
    binary = _resolve_agy_binary()
    selected_model = (model or os.getenv("AGY_CLI_MODEL", "")).strip()
    cmd = [
        binary,
        "--output-format",
        "text",
        "--disable-slash-commands",
        "--print-timeout",
        f"{max(10, int(timeout_sec))}s",
    ]
    if selected_model:
        cmd.extend(["--model", selected_model])
    if json_schema:
        cmd.extend(["--json-schema", json_schema])
    # agy CLI는 -p=<prompt> 형태를 요구함
    cmd.append(f"-p={full_prompt}")
    return cmd


def call_agy_cli(
    prompt: str,
    system_prompt: Optional[str] = None,
    model: Optional[str] = None,
    timeout_sec: int = 120,
    json_schema: Optional[str] = None,
) -> str:
    """동기 함수에서 로컬 개발 전용 agy CLI를 호출합니다."""
    if not is_local_dev_env():
        raise RuntimeError("agy CLI 어댑터는 로컬 개발 환경(APP_ENV=development)에서만 사용할 수 있습니다.")

    full_prompt = _compose_prompt(prompt, system_prompt)
    cmd = _build_agy_command(full_prompt, model=model, timeout_sec=timeout_sec, json_schema=json_schema)

    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=max(15, int(timeout_sec) + 15),
            stdin=subprocess.DEVNULL,
        )
    except subprocess.TimeoutExpired as exc:
        raise TimeoutError(f"agy CLI 응답 시간이 초과되었습니다 ({timeout_sec}s).") from exc
    if proc.returncode != 0:
        err_preview = (proc.stderr or proc.stdout or "").strip()[:300]
        raise RuntimeError(f"agy CLI 실행 실패 (exit={proc.returncode}): {err_preview}")

    output = (proc.stdout or "").strip()
    if not output:
        raise RuntimeError("agy CLI가 빈 응답을 반환했습니다.")
    return output


async def async_call_agy_cli(
    prompt: str,
    system_prompt: Optional[str] = None,
    model: Optional[str] = None,
    timeout_sec: int = 120,
    json_schema: Optional[str] = None,
) -> str:
    """비동기 코루틴에서 이벤트 루프를 블로킹하지 않고 로컬 개발 전용 agy CLI를 호출합니다."""
    if not is_local_dev_env():
        raise RuntimeError("agy CLI 어댑터는 로컬 개발 환경(APP_ENV=development)에서만 사용할 수 있습니다.")

    full_prompt = _compose_prompt(prompt, system_prompt)
    cmd = _build_agy_command(full_prompt, model=model, timeout_sec=timeout_sec, json_schema=json_schema)

    try:
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
    except NotImplementedError:
        # Windows uvicorn --reload 등 SelectorEventLoop 환경에서는 create_subprocess_exec가
        # NotImplementedError를 발생시키므로 스레드 풀로 안전하게 오프로드합니다.
        return await asyncio.to_thread(
            call_agy_cli,
            prompt,
            system_prompt,
            model,
            timeout_sec,
            json_schema,
        )
    try:
        stdout_bytes, stderr_bytes = await asyncio.wait_for(
            proc.communicate(),
            timeout=max(15, int(timeout_sec) + 15),
        )
    except asyncio.TimeoutError:
        try:
            proc.kill()
            await proc.wait()
        except Exception:
            pass
        raise asyncio.TimeoutError(f"agy CLI 응답 시간이 초과되었습니다 ({timeout_sec}s).")

    stdout_text = (stdout_bytes or b"").decode("utf-8", errors="replace").strip()
    stderr_text = (stderr_bytes or b"").decode("utf-8", errors="replace").strip()

    if proc.returncode != 0:
        err_preview = (stderr_text or stdout_text)[:300]
        raise RuntimeError(f"agy CLI 실행 실패 (exit={proc.returncode}): {err_preview}")
    if not stdout_text:
        raise RuntimeError("agy CLI가 빈 응답을 반환했습니다.")
    return stdout_text
