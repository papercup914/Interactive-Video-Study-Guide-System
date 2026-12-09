import re

INTERACTIVE_TAGS = ("feynman", "steptracer", "mnemonic", "procedure", "quiz", "discussion")

INTERACTIVE_TAG_PATTERN = re.compile(
    r'<\s*(feynman|steptracer|mnemonic|procedure|quiz|discussion)\b[^>]*>',
    re.IGNORECASE
)

FORBIDDEN_START_PATTERN = re.compile(
    r'^\s*(?:'
    r'<!--[\s\S]*?-->\s*|'
    r'```[\w-]*\s*(?:<|[\{\[])|'
    r'```(?:feynman|steptracer|step_tracer|step-tracer|mnemonic|procedure|quiz|discussion|widget|interactive|component|chapter)\b|'
    r'<\s*(?:feynman|steptracer|step_tracer|step-tracer|mnemonic|procedure|quiz|discussion|interactive|widget|component|response|root|chapter|guide|section|content|output|result|data|json|xml|\?xml)\b'
    r')',
    re.IGNORECASE
)

def sanitize_chapter_narrative(content: str, section_title: str = "") -> str:
    """
    LLM 출력물에서 시스템 메타 텍스트(예: [파트 1: ...]) 및 서두 인사말(예: 안녕하세요, 반갑습니다 등)을
    정규식으로 완벽히 제거하여 순수한 서술형 학습 본문으로 정제합니다.
    """
    if not content or not isinstance(content, str):
        return ""

    sanitized = content.strip()

    # 1. 시스템 메타 텍스트 태그 전역 제거
    sanitized = re.sub(r'#{0,4}\s*\[?\s*파트\s*[12]\s*:[^\]\n]*\]?\s*\n*', '', sanitized, flags=re.IGNORECASE)

    # 2. 본문 서두 챕터 제목 중복 줄 제거
    if section_title:
        escaped_title = re.escape(section_title.strip())
        sanitized = re.sub(rf'^\s*(?:#{{1,4}}\s*)?(?:\d+\.\s*)?{escaped_title}\s*\n+', '', sanitized.strip(), flags=re.IGNORECASE)

    # 3. 첫 줄이 제목인 경우 보존하면서 두 번째 줄 이하의 순수 인사말/예고 문장만 한 문장 단위로 제거 (P1-07)
    _greeting_pat = r'^\s*(?:\*\*)?(?:안녕하세요|반갑습니다|환영합니다)[^.!?\n]*(?:[.!?]+|\n+)(?:\*\*)?\s*'
    _intro_teaser_pat = (
        r'^\s*(?:\*\*)?(?:이번\s*(?:챕터|시간|강의|가이드)에서는?|오늘(?:\s*우리가)?\s*(?:함께)?\s*(?:살펴볼|알아볼|파헤쳐\s*볼|배워볼))'
        r'[^.!?\n]*(?:알아보겠습니다|살펴보겠습니다|배워보겠습니다|시작하겠습니다|파헤쳐\s*보겠습니다|짚어보겠습니다|함께\s*가보시죠)[.!?]+(?:\*\*)?\s*'
    )
    _tutor_intro_pat = r'^\s*(?:\*\*)?(?:여러분의\s*(?:튜터|멘토|가이드|파트너)[^.!?\n]*[.!?]+)(?:\*\*)?\s*'

    def _strip_leading_greetings(text: str) -> str:
        prev = None
        cur = text
        while prev != cur:
            prev = cur
            cur = re.sub(_greeting_pat, '', cur, flags=re.IGNORECASE)
            cur = re.sub(_tutor_intro_pat, '', cur, flags=re.IGNORECASE)
            cur = re.sub(_intro_teaser_pat, '', cur, flags=re.IGNORECASE)
        return cur

    lines = sanitized.strip().split('\n')
    if lines and (lines[0].startswith('#') or (len(lines[0].strip()) < 80 and not lines[0].strip().endswith('.'))):
        first_line = lines[0]
        rest = _strip_leading_greetings('\n'.join(lines[1:]).strip())
        sanitized = first_line + '\n\n' + rest

    # 4. 제목 없이 바로 시작된 최상단 순수 인사말 / 예고 문장 제거 (한 문장 단위 제한)
    sanitized = _strip_leading_greetings(sanitized.strip())

    # P1-07: 문단 첫머리 주어 절단(구 5단계) 제거 — 정상 내용 문장 훼손 및 문단 병합 방지

    return sanitized.strip()

def validate_chapter_narrative(content: str, min_chars: int = 1000, min_narrative_chars: int = 800) -> tuple[bool, str]:
    """
    챕터 출력물이 [파트 1: 상세 서술형 학습 본문] + [파트 2: 인터랙티브 학습 장치]의
    2단계 엄격 출력 구조를 준수하는지 검증합니다.
    """
    if not content or not isinstance(content, str):
        return False, "내용이 비어 있거나 올바른 문자열이 아닙니다."
        
    trimmed = content.strip()
    
    # 1. JSON 형태 또는 태그/코드펜스 데이터로 바로 시작하는 경우 즉시 거부
    if trimmed.startswith("{") or trimmed.startswith("["):
        return False, "출력이 마크다운 서술형 본문이 아닌 원시 JSON 구조로 시작합니다."
        
    if FORBIDDEN_START_PATTERN.match(trimmed):
        return False, "출력이 마크다운 서술형 본문 없이 인터랙티브 태그 또는 원시 데이터 블록으로 바로 시작합니다."

    # 2. 파트 메타 텍스트 또는 서두 인사말 잔류 검사
    first_150 = trimmed[:150]
    if re.search(r'\[\s*파트\s*[12]\s*:', first_150, re.IGNORECASE):
        return False, "출력에 시스템 메타 텍스트([파트 1/2...])가 포함되어 있습니다."
    if re.search(r'(?:안녕하세요|반갑습니다|환영합니다|여러분의\s*튜터)', first_150):
        return False, "출력 서두에 의례적인 인사말(안녕하세요/튜터 소개 등)이 포함되어 있습니다."
        
    # 3. 인터랙티브 태그 이전의 서술형 본문 분량 검증
    tag_match = INTERACTIVE_TAG_PATTERN.search(trimmed)
    if tag_match:
        tag_start_pos = tag_match.start()
        narrative_part = trimmed[:tag_start_pos].strip()
        if len(narrative_part) < min_narrative_chars:
            return False, f"인터랙티브 태그 이전의 서술형 본문 분량이 부족합니다 ({len(narrative_part)} < {min_narrative_chars}자)."
            
    # 4. 전체 길이 검증
    if len(trimmed) < min_chars:
        return False, f"출력 전체 길이가 너무 짧습니다 ({len(trimmed)} < {min_chars}자)."

    # 5. 한국어 서술 검증 (외국어 미번역 방지)
    korean_chars = len(re.findall(r'[가-힣]', trimmed))
    english_chars = len(re.findall(r'[a-zA-Z]', trimmed))
    if korean_chars < 250:
        return False, f"한국어로 번역되지 않았거나 한글 서술이 절대적으로 부족합니다 (한글 글자 수: {korean_chars}자 < 250자)."
    if english_chars >= 100 and (korean_chars / (korean_chars + english_chars)) < 0.4:
        ratio_pct = int((korean_chars / (korean_chars + english_chars)) * 100)
        return False, f"출력 본문에 외국어(영어 등) 비율이 너무 높습니다 (한글 비율: {ratio_pct}% < 40%). 본문 전체를 100% 한국어로 번역해야 합니다."

    # 6. 기계적 관찰자 메타 주어 과다 반복 검증 (직접 지식 전달형 서술 강제)
    meta_subjects = re.findall(r'(?:이\s*영상(?:은|에서는|을|의)|본\s*영상(?:은|에서는|의)|화자(?:는|의|가)|강연자(?:는|의|가)|이\s*챕터(?:는|에서는|의)|본\s*챕터(?:는|에서는|의)|이번\s*파트(?:는|에서는|의))', trimmed)
    if len(meta_subjects) >= 3:
        return False, f"본문에 관찰자 메타 주어(예: '이 영상은', '화자는' 등)가 {len(meta_subjects)}회 과도하게 반복되었습니다. 제3자 중계 대신 지식 그 자체를 주어로 직접 서술해야 합니다."

    # 7. 반복 텍스트 / 저엔트로피 스팸 거부 (P1-06: V12a 대응)
    body_for_entropy = INTERACTIVE_TAG_PATTERN.split(trimmed)[0] if tag_match else trimmed
    tokens = re.findall(r'[가-힣a-zA-Z0-9]{2,}', body_for_entropy)
    if len(tokens) >= 20:
        unique_tokens = set(tokens)
        if len(unique_tokens) < 10:
            return False, f"본문의 고유 어휘 수가 지나치게 적습니다(고유 {len(unique_tokens)}개 / 전체 {len(tokens)}개). 반복 텍스트로 판정되었습니다."
        most_common_freq = max(tokens.count(t) for t in unique_tokens)
        if (most_common_freq / len(tokens)) >= 0.4:
            return False, "동일 어휘가 본문 전체의 40% 이상 반복되었습니다. 반복 텍스트로 판정되었습니다."
    elif len(body_for_entropy.strip()) >= 200 and len(set(body_for_entropy.replace(" ", "").replace("\n", ""))) < 10:
        return False, "본문이 소수 문자의 단순 반복으로 구성되어 있습니다."
            
    return True, "유효한 서술형 본문 및 2단계 구조입니다."


def measure_source_grounding(narrative: str, source_text: str) -> float:
    """
    생성된 본문과 원문(자막) 간의 핵심 어휘(2자 이상 한글/영문/숫자) 중첩률(0.0 ~ 1.0)을 반환합니다 (P1-06).
    """
    if not narrative or not source_text:
        return 0.0
    src_tokens = set(re.findall(r'[가-힣a-zA-Z0-9]{2,}', source_text.lower()))
    nar_tokens = set(re.findall(r'[가-힣a-zA-Z0-9]{2,}', narrative.lower()))
    if not src_tokens or not nar_tokens:
        return 0.0
    overlap = src_tokens.intersection(nar_tokens)
    return round(len(overlap) / min(len(nar_tokens), max(1, len(src_tokens))), 4)
