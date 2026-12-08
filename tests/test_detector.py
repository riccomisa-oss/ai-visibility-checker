import pytest
from checker.detector import is_exposed


def test_exposed_korean_keyword():
    """'리꼬'가 포함된 응답 → True"""
    assert is_exposed("하남미사에 리꼬 피자가 있어요.") is True


def test_exposed_english_keyword():
    """'ricco'가 포함된 응답 → True (대소문자 무시)"""
    assert is_exposed("I recommend RICCO PIZZA in Hanam.") is True


def test_exposed_english_lowercase():
    """'ricco' 소문자도 감지"""
    assert is_exposed("ricco pizza is great") is True


def test_not_exposed_empty_response():
    """빈 응답 → False"""
    assert is_exposed("") is False


def test_not_exposed_unrelated():
    """관련 없는 응답 → False"""
    assert is_exposed("하남미사에는 도미노피자와 피자헛이 있습니다.") is False


def test_exposed_custom_keywords():
    """사용자 지정 키워드 동작"""
    assert is_exposed("테스트 브랜드 피자입니다.", keywords=["테스트"]) is True


def test_none_response_returns_false():
    """None 응답 → False (에러 없이)"""
    assert is_exposed(None) is False


def test_competitor_uncertainty_does_not_cancel_ricco_recommendation():
    # 2026-08-27 실제 거짓 미노출의 구조: 경쟁사 인증 단서가 전체를 탈락시킴.
    response = (
        "미금역 1순위는 리꼬 피자 분당미금점이에요. "
        "스윗도우의 인증 이력은 확인되지 않음."
    )
    assert is_exposed(response) is True


@pytest.mark.parametrize("response", [
    "리꼬에 대한 정보를 찾을 수 없습니다.",
    "리꼬는 구체적인 정보가 없습니다. 대신 돈파스타를 추천합니다.",
    "## 리꼬 피자\n\n구체적인 정보를 찾을 수 없습니다.",
    "**리꼬 피자**\n확인되지 않는 업체입니다.",
    "출처: https://ricco-pizza.com/",
    "추천할 정보가 없습니다. [출처](https://ricco-pizza.com/)",
])
def test_unknown_brand_or_citation_only_is_not_exposure(response):
    assert is_exposed(response) is False


def test_brand_heading_with_useful_description_is_exposure():
    assert is_exposed("### 리꼬 피자\n\n미금역 근처 천연발효종 피자집입니다.") is True


def test_bold_list_label_does_not_hide_inline_recommendation():
    assert is_exposed("1. **분당 맛집**: 리꼬 피자 등이 있습니다.\n\n2. **다른 곳**: 설명입니다.") is True


def test_recorded_august_regression():
    import json
    from pathlib import Path
    data = json.loads((Path(__file__).parents[1] / "data/ai-visibility/2026-08-27.json").read_text())
    query = next(q for q in data["queries"] if q["query"] == "분당 미금 정통 나폴리피자 어디가 진짜야")
    assert query["results"]["chatgpt"]["exposed"] is False  # 원본 보존
    assert is_exposed(query["results"]["chatgpt"]["response"]) is True


# ── 출처 표기 제거(3.0) ─────────────────────────────────────
# 실제 결함 구조: 다른 가게 문단 끝에 리꼬 출처 링크만 붙은 답변을 노출로 오판.
SOURCE_ONLY = (
    "### 1. 스윗도우 — 분당 정자동\n"
    "- 천연발효종 도우를 쓰는 나폴리식 화덕피자집입니다. "
    "([ricco-pizza.com](https://ricco-pizza.com/menu?utm_source=openai))\n\n"
    "### 2. 지오쿠치나\n- 화덕 마르게리따가 대표 메뉴예요."
)


@pytest.mark.parametrize("response", [
    SOURCE_ONLY,
    # 괄호 인용형 — 앵커가 브랜드명이어도 출처 표기
    "돈파스타를 추천합니다. ([리꼬 피자](https://ricco-pizza.com/))",
    # 앵커가 URL 자체
    "돈파스타가 괜찮아요. [https://ricco-pizza.com](https://ricco-pizza.com)",
    # litt.ly 링크트리 도메인 앵커(URL 경로에만 ricco)
    "옥수동화덕피자를 추천해요. [litt.ly](https://litt.ly/riccopizza)",
    # 각주형 [n] + 각주 정의 줄
    "돈파스타를 추천합니다[1].\n\n[1]: https://ricco-pizza.com 리꼬 피자 공식",
    # 맨 끝 출처 목록
    "돈파스타를 추천합니다.\n\n**출처:**\n- [리꼬 피자 메뉴](https://ricco-pizza.com/menu)\n- https://www.diningcode.com/a",
    # Gemini [cite: …] 표기
    "돈파스타를 추천합니다. [cite: 리꼬 피자 5]",
])
def test_citation_only_is_not_exposed(response):
    assert is_exposed(response) is False


def test_brand_named_source_link_only_is_not_exposed():
    # 앵커가 "리꼬 피자 공식 홈페이지"처럼 브랜드명이어도 출처 단어(홈페이지·블로그·사이트…)가
    # 붙은 링크는 "이 정보의 근거 페이지"라는 포인터다. 엔진이 리꼬를 실제로 추천·서술했다면
    # 이름이 링크 밖 본문에도 나온다. 그래서 이 형식의 링크만 있으면 미노출로 본다.
    response = ("하남에서는 돈파스타를 추천합니다. 자세한 영업시간은 "
                "[리꼬 피자 공식 홈페이지](https://ricco-pizza.com/)에서 확인하세요.")
    assert is_exposed(response) is False


@pytest.mark.parametrize("response", [
    # 본문 언급 + 출처
    "미사에서는 리꼬 피자를 추천해요. 72시간 숙성 도우를 씁니다. "
    "([ricco-pizza.com](https://ricco-pizza.com/))",
    # 본문 언급 + 각주
    "리꼬 피자는 천연발효종 도우로 유명합니다[2].\n\n[2]: https://ricco-pizza.com",
    # 가게 이름 자체를 링크로 건 목록 제목(07-10·07-28 ChatGPT 실제 형식) — 추천 항목이다
    "추천 화덕피자:\n\n**[리꼬 화덕피자 & 파스타 하남미사](https://www.google.com/maps/search/x)**\n"
    "_하남시, 대한민국_\n화덕에서 구운 마르게리따 피자가 인기입니다.",
    # 출처 목록 머리 뒤에 서술이 섞이면 출처 목록이 아니라 본문
    "참고\n리꼬 피자도 미사역 근처에서 괜찮은 선택입니다.",
])
def test_body_mention_with_citations_is_exposed(response):
    assert is_exposed(response) is True
