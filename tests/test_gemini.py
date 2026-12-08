import pytest
from unittest.mock import patch, MagicMock
from checker.platforms.gemini import query


def test_query_returns_ok_with_api_key(monkeypatch):
    """API 키 있을 때 응답 반환"""
    monkeypatch.setenv("GOOGLE_API_KEY", "test-key")

    mock_response = MagicMock()
    mock_response.text = "분당 리꼬 피자가 맛있어요."

    with patch("checker.platforms.gemini.genai.Client") as mock_client_class:
        mock_client = MagicMock()
        mock_client.models.generate_content.return_value = mock_response
        mock_client_class.return_value = mock_client

        result = query("분당 미금역 근처 화덕피자 어디가 좋아?")

    assert result["status"] == "ok"
    assert result["response"] == "분당 리꼬 피자가 맛있어요."


def test_query_skipped_without_api_key(monkeypatch):
    """API 키 없을 때 skipped 반환"""
    monkeypatch.delenv("GOOGLE_API_KEY", raising=False)

    result = query("분당 미금역 근처 화덕피자 어디가 좋아?")

    assert result["status"] == "skipped"
    assert result["response"] is None


def test_query_returns_error_on_exception(monkeypatch):
    """API 호출 실패 시 error 반환 (백오프 sleep은 목킹해 즉시 종료)"""
    monkeypatch.setenv("GOOGLE_API_KEY", "test-key")

    with patch("checker.platforms.gemini.genai.Client") as mock_client_class, \
         patch("checker.platforms.gemini.time.sleep") as mock_sleep:
        mock_client = MagicMock()
        mock_client.models.generate_content.side_effect = Exception("Quota exceeded")
        mock_client_class.return_value = mock_client

        result = query("분당 미금역 근처 화덕피자 어디가 좋아?")

    assert result["status"] == "error"
    assert "Quota exceeded" in result["error"]
    # 4회 시도 → 3회 백오프, 지수 간격(10·20·40초)
    assert mock_sleep.call_count == 3
    assert [c.args[0] for c in mock_sleep.call_args_list] == [10, 20, 40]


def _grounded_response():
    from google.genai import types as t
    return t.GenerateContentResponse(candidates=[t.Candidate(
        content=t.Content(role="model", parts=[t.Part(text="리꼬 피자를 추천합니다.")]),
        grounding_metadata=t.GroundingMetadata(
            web_search_queries=["하남 화덕피자"],
            grounding_chunks=[
                t.GroundingChunk(web=t.GroundingChunkWeb(
                    uri="https://vertexaisearch.cloud.google.com/grounding-api-redirect/AUZIYQ" + "x" * 300,
                    title="ricco-pizza.com")),
                t.GroundingChunk(web=t.GroundingChunkWeb(
                    uri="https://vertexaisearch.cloud.google.com/grounding-api-redirect/BBB",
                    title="리꼬 피자 블로그", domain="blog.naver.com")),
            ],
            grounding_supports=[t.GroundingSupport(grounding_chunk_indices=[0])],
        ),
    )])


def test_query_saves_full_source_urls(monkeypatch):
    """리다이렉트 URL 원문을 자르지 않고 저장하고, 도메인·인용 여부를 함께 남긴다."""
    monkeypatch.setenv("GOOGLE_API_KEY", "test-key")
    with patch("checker.platforms.gemini.genai.Client") as mock_client_class:
        mock_client_class.return_value.models.generate_content.return_value = _grounded_response()
        result = query("하남미사 화덕피자")

    c = result["citations"]
    assert len(c) == 2
    assert c[0]["url"].endswith("x" * 300)          # 잘림 없음
    assert c[0]["domain"] == "ricco-pizza.com"      # 도메인형 title → domain
    assert c[0]["cited"] is True
    assert c[1]["domain"] == "blog.naver.com"       # web.domain 우선
    assert c[1]["title"] == "리꼬 피자 블로그"
    assert c[1]["cited"] is False
    assert result["cited"] == [c[0]]
    assert result["searched"] is True


def test_quota_error_stops_retrying(monkeypatch):
    """일일 쿼터 소진은 백오프로 안 풀린다 → 재시도 없이 즉시 error."""
    monkeypatch.setenv("GOOGLE_API_KEY", "test-key")
    with patch("checker.platforms.gemini.genai.Client") as mock_client_class, \
         patch("checker.platforms.gemini.time.sleep") as mock_sleep:
        mock_client_class.return_value.models.generate_content.side_effect = Exception(
            "429 RESOURCE_EXHAUSTED quotaId: GenerateRequestsPerDayPerProjectPerModel-FreeTier")
        result = query("q")
    assert result["status"] == "error"
    assert mock_sleep.call_count == 0
