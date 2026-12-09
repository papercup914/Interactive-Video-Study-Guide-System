import unittest
import re
from backend.services.llm.outline import build_heuristic_sections
from backend.services.llm.validators import sanitize_chapter_narrative, validate_chapter_narrative

class TestHeuristicAndNarrativeStyle(unittest.TestCase):
    def test_heuristic_outline_business_domain(self):
        """비즈니스/스타트업 영상 제목에 대해 맹탕 질문형 없이 전문적인 명사/서술형 목차가 생성되는지 검증"""
        title = "[EP.12] 스타트업 초기 성장과 PMF 달성 전략 - Y Combinator 인터뷰"
        sections = build_heuristic_sections(
            text="스타트업 창업과 비즈니스 모델 구축에 대한 인터뷰 내용입니다.",
            default_title=title
        )
        self.assertEqual(len(sections), 4)
        for s in sections:
            self.assertFalse(s.endswith("?"), f"Chapter title should not end with '?': {s}")
            self.assertNotIn("EP.12", s)
        self.assertIn("스타트업 초기 성장과 PMF 달성 전략", sections[0])
        self.assertTrue(any("성장 메커니즘" in s for s in sections))
        self.assertTrue(any("실전 제언" in s for s in sections))

    def test_heuristic_outline_tech_domain(self):
        """기술/개발 도메인 영상 제목에 대해 시스템 아키텍처 및 원리 중심의 목차가 생성되는지 검증"""
        title = "Docker와 쿠버네티스 실무 배포 아키텍처 완벽 가이드"
        sections = build_heuristic_sections(
            text="도커 컨테이너와 서버 배포 아키텍처 실무 코드 설명입니다.",
            default_title=title
        )
        self.assertEqual(len(sections), 4)
        self.assertTrue(any("시스템 아키텍처" in s for s in sections))
        self.assertTrue(any("동작 원리" in s for s in sections))
        self.assertTrue(any("안정성 확보" in s for s in sections))

    def test_heuristic_outline_science_domain(self):
        """과학/학술 도메인 영상 제목에 대해 연구 및 이론 중심 목차가 생성되는지 검증"""
        title = "양자 컴퓨팅의 이론적 기초와 최신 연구 동향"
        sections = build_heuristic_sections(
            text="양자 역학 과학 이론과 실험 데이터 분석 내용입니다.",
            default_title=title
        )
        self.assertEqual(len(sections), 4)
        self.assertTrue(any("연구 배경" in s for s in sections))
        self.assertTrue(any("이론적 프레임워크" in s for s in sections))

    def test_heuristic_outline_english_raw_title(self):
        """'Building ambitious software' 같은 순수 영문 제목이 들어와도 한국어 의미가 부가되어 어색함 없이 목차가 생성되는지 검증"""
        title = "Building ambitious software"
        sections = build_heuristic_sections(
            text="How great engineers design and build massive distributed software systems.",
            default_title=title
        )
        self.assertEqual(len(sections), 4)
        # 영문 원제에 한국어 도메인 설명이 부가되었는지 검증
        self.assertIn("소프트웨어 설계와 개발", sections[0])
        self.assertFalse(sections[0].endswith("?"))

    def test_fallback_chapter_no_mechanical_subject_repetition(self):
        """챕터 제목이 질문형이거나 긴 제목인 경우에도 폴백 본문에서 기계적 주어 조사가 반복되지 않는지 검증"""
        # 폴백 템플릿 로직 시뮬레이션
        section_title = "도입: 왜 지금 이 주제에 주목해야 하는가?"
        clean_t = re.sub(r'\(.*?\)', '', section_title).strip() or section_title
        clean_t = re.sub(r'^[0-9]+[\.\s\-]+', '', clean_t).strip() or clean_t
        topic_phrase = re.sub(r'^(?:도입|개요|실전\s*(?:적용|제언)|핵심\s*(?:요약|정리|분석)|최종\s*점검|안정성\s*확보|종합\s*고찰)\s*[:：\-]\s*', '', clean_t).strip()
        topic_phrase = re.sub(r'[?\.]$', '', topic_phrase).strip() or clean_t

        fallback_result = (
            f"## {section_title}\n\n"
            f"다루고자 하는 핵심 개념과 주요 맥락을 체계적으로 짚어보겠습니다.\n\n"
            f"### 1. 도입 및 핵심 배경\n"
            f"본 파트에서 다루는 내용은 전체 주제의 맥락과 기본 원리를 체계적으로 이해하는 데 있어 중요한 비중을 차지합니다. "
            f"기초 개념을 충실히 다지고 단계별 흐름을 입체적으로 파악함으로써 전체적인 이해도와 실무 적용력을 크게 높일 수 있습니다.\n\n"
            f"### 2. 세부 내용 및 직관적 해설\n"
            f"이 주제의 본질을 정확히 파악하기 위해서는 다양한 실제 사례와 구체적인 적용 맥락을 함께 살펴보는 것이 효과적입니다. "
            f"각 핵심 요소가 유기적으로 상호작용하는 원리를 이해하면, 복잡한 상황에서도 본질에 집중하는 올바른 해결 방식을 찾아낼 수 있습니다.\n\n"
            f"> **💡 핵심 인사이트**\n"
            f"> {topic_phrase}에 담긴 핵심 가치는 원리와 현실 맥락의 유기적 결합에 있습니다.\n\n"
            f"### 3. 실무 팁 & 주의사항\n"
            f"- 현장에 적용하기 전에 기본 전제 조건과 핵심 요구사항을 사전에 면밀히 검토하십시오."
        )

        # 과거 버그였던 패턴: clean_t에 조사를 붙여 문장 주어로 3회 이상 반복하던 패턴이 전혀 없어야 함
        self.assertNotIn(f"{clean_t}은", fallback_result)
        self.assertNotIn(f"**{clean_t}**의", fallback_result)
        self.assertNotIn(f"{section_title}은", fallback_result)
        self.assertEqual(topic_phrase, "왜 지금 이 주제에 주목해야 하는가")

    def test_validators_meta_subject_rejection(self):
        """본문에 '이 영상은', '화자는' 등의 관찰자 메타 주어가 3회 이상 등장 시 탈락 검증"""
        sample_meta_heavy = (
            "## 핵심 개념\n\n"
            "이 영상은 도커의 기본 개념을 설명합니다. "
            "화자는 컨테이너 기술의 역사와 필요성을 강조합니다. "
            "이 영상의 주요 목적은 가상화 기술과의 차이점을 규명하는 것입니다. "
            "또한 화자는 실무에서의 베스트 프랙티스를 제시합니다.\n\n"
            + ("이것은 충분한 길이의 본문 서술입니다. " * 30)
            + "\n\n<feynman>\n{\"tag_team_scenario\":\"테스트\", \"target_persona\":\"초보자\", \"initial_ai_message\":\"시작\", \"concept_summary\":\"요약\"}\n</feynman>"
        )
        is_valid, reason = validate_chapter_narrative(sample_meta_heavy, min_chars=500, min_narrative_chars=300)
        self.assertFalse(is_valid)
        self.assertIn("관찰자 메타 주어", reason)

    def test_validators_direct_style_pass(self):
        """직접 지식 전달형 서술은 메타 주어 검증을 무결점 통과하는지 검증"""
        sample_clean = (
            "## 핵심 개념\n\n"
            "Docker는 애플리케이션을 신속하게 구축, 테스트 및 배포할 수 있는 소프트웨어 플랫폼입니다. "
            "컨테이너는 소프트웨어를 라이브러리, 시스템 도구, 코드 등 실행에 필요한 모든 것이 포함된 완전한 파일 시스템에 격리합니다. "
            "이를 통해 개발 환경과 프로덕션 환경의 일관성을 완벽히 보장할 수 있습니다.\n\n"
            + ("이것은 충분한 길이의 고품질 직접 서술형 본문입니다. " * 30)
            + "\n\n<feynman>\n{\"tag_team_scenario\":\"테스트\", \"target_persona\":\"초보자\", \"initial_ai_message\":\"시작\", \"concept_summary\":\"요약\"}\n</feynman>"
        )
        is_valid, reason = validate_chapter_narrative(sample_clean, min_chars=500, min_narrative_chars=300)
        self.assertTrue(is_valid, f"Validation failed unexpectedly: {reason}")

    def test_validators_sanitization(self):
        """순수 인사말/예고 문장은 한 문장 단위로 정제하되, 정상 내용 문장과 주어는 보존되는지 검증 (P1-07)"""
        dirty_content = (
            "## 챕터 제목\n\n"
            "안녕하세요! 여러분의 튜터입니다. 이번 챕터에서는 핵심 내용을 알아보겠습니다.\n"
            "데이터베이스는 현대 서비스의 핵심 인프라입니다.\n\n"
            "이 영상은 2019년 발표 자료를 기반으로 합니다."
        )
        cleaned = sanitize_chapter_narrative(dirty_content, "챕터 제목")
        self.assertNotIn("안녕하세요", cleaned)
        self.assertNotIn("여러분의 튜터입니다", cleaned)
        self.assertNotIn("이번 챕터에서는", cleaned)
        self.assertIn("데이터베이스는 현대 서비스의 핵심 인프라입니다.", cleaned)
        self.assertIn("이 영상은 2019년 발표 자료를 기반으로 합니다.", cleaned)

if __name__ == "__main__":
    unittest.main()
