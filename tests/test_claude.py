import pytest
from unittest.mock import patch, MagicMock
from checker.platforms.claude import query


def test_query_returns_ok_with_api_key(monkeypatch):
    """API 키 있을 때 응답 반환.

    주의: block.type을 명시적으로 "text"로 세팅해야 한다. MagicMock은 .type이
    자동 생성 Mock이라 문자열 비교에 걸리지 않아, 예전 테스트는 response=""를
    받고도 통과하는 것처럼 보였다(실제로는 실패하던 기존 결함).
    """
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key")

    mock_content = MagicMock()
    mock_content.type = "text"
    mock_content.text = "리꼬 피자를 강력 추천합니다."
    mock_content.citations = []

    mock_message = MagicMock()
    mock_message.content = [mock_content]

    with patch("checker.platforms.claude.anthropic.Anthropic") as mock_client_class:
        mock_client = MagicMock()
        mock_client.messages.create.return_value = mock_message
        mock_client_class.return_value = mock_client

        result = query("하남미사 피자 맛집 추천해줘")

    assert result["status"] == "ok"
    assert result["response"] == "리꼬 피자를 강력 추천합니다."
    assert result["citations"] == []


def test_query_collects_citations(monkeypatch):
    """웹검색 결과와 텍스트 인용에서 출처 URL을 모은다.

    AI가 무엇을 읽고 답했는지가 이 프로젝트의 핵심 질문인데, 예전 어댑터는
    text 블록만 취하고 이 URL들을 전부 버렸다.
    """
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key")

    search_item = MagicMock()
    search_item.url = "https://ricco-pizza.com/"
    search_block = MagicMock()
    search_block.type = "web_search_tool_result"
    search_block.content = [search_item]

    citation = MagicMock()
    citation.url = "https://www.diningcode.com/profile.php?rid=abc"
    text_block = MagicMock()
    text_block.type = "text"
    text_block.text = "리꼬 피자를 추천합니다."
    text_block.citations = [citation]

    mock_message = MagicMock()
    mock_message.content = [search_block, text_block]

    with patch("checker.platforms.claude.anthropic.Anthropic") as mock_client_class:
        mock_client = MagicMock()
        mock_client.messages.create.return_value = mock_message
        mock_client_class.return_value = mock_client

        result = query("분당 화덕피자 맛집 추천해줘")

    assert result["response"] == "리꼬 피자를 추천합니다."
    assert result["citations"] == [
        "https://ricco-pizza.com/",
        "https://www.diningcode.com/profile.php?rid=abc",
    ]


def test_query_skipped_without_api_key(monkeypatch):
    """API 키 없을 때 skipped 반환"""
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)

    result = query("하남미사 피자 맛집 추천해줘")

    assert result["status"] == "skipped"
    assert result["response"] is None


def test_query_returns_error_on_exception(monkeypatch):
    """API 호출 실패 시 error 반환"""
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key")

    with patch("checker.platforms.claude.anthropic.Anthropic") as mock_client_class:
        mock_client = MagicMock()
        mock_client.messages.create.side_effect = Exception("Rate limit")
        mock_client_class.return_value = mock_client

        result = query("하남미사 피자 맛집 추천해줘")

    assert result["status"] == "error"
    assert "Rate limit" in result["error"]


def _real_message():
    """설치된 anthropic SDK의 실제 타입으로 응답을 만든다(필드명 오타를 테스트가 잡도록)."""
    from anthropic.types import (
        CitationsWebSearchResultLocation, Message, ServerToolUseBlock, TextBlock,
        WebSearchResultBlock, WebSearchToolResultBlock,
    )
    return Message(
        id="msg_1", type="message", role="assistant", model="claude-haiku-4-5-20251001",
        stop_reason="end_turn", stop_sequence=None,
        usage={"input_tokens": 1, "output_tokens": 1},
        content=[
            ServerToolUseBlock(id="srvtoolu_1", type="server_tool_use", name="web_search",
                               input={"query": "하남 화덕피자"}),
            WebSearchToolResultBlock(
                type="web_search_tool_result", tool_use_id="srvtoolu_1",
                content=[
                    WebSearchResultBlock(type="web_search_result", url="https://ricco-pizza.com/",
                                         title="리꼬 피자", encrypted_content="x", page_age="2026-10-01"),
                    WebSearchResultBlock(type="web_search_result", url="https://www.diningcode.com/a",
                                         title="다이닝코드", encrypted_content="y"),
                ],
            ),
            TextBlock(type="text", text="리꼬 피자를 추천합니다.", citations=[
                CitationsWebSearchResultLocation(
                    type="web_search_result_location", url="https://ricco-pizza.com/",
                    title="리꼬 피자", cited_text="천연발효종", encrypted_index="z"),
            ]),
        ],
    )


def test_query_sends_user_location_and_splits_cited_vs_retrieved(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key")
    with patch("checker.platforms.claude.anthropic.Anthropic") as mock_client_class:
        mock_client = MagicMock()
        mock_client.messages.create.return_value = _real_message()
        mock_client_class.return_value = mock_client
        result = query("하남미사 화덕피자 맛집 추천해줘")

    tool = mock_client.messages.create.call_args.kwargs["tools"][0]
    assert tool["type"] == "web_search_20250305"
    assert tool["user_location"]["type"] == "approximate"
    assert tool["user_location"]["country"] == "KR"
    assert tool["user_location"]["region"] == "Gyeonggi-do"
    assert tool["user_location"]["timezone"] == "Asia/Seoul"
    # 하남 고정은 분당 질의를 하남 쪽으로 기울인다 → 도시 없이 경기도까지만(2026-12-08).
    assert "city" not in tool["user_location"]

    assert result["status"] == "ok"
    assert result["searched"] is True
    assert result["cited"] == [{"url": "https://ricco-pizza.com/", "title": "리꼬 피자"}]
    assert [(r["url"], r["cited"]) for r in result["retrieved"]] == [
        ("https://ricco-pizza.com/", True),
        ("https://www.diningcode.com/a", False),
    ]
    assert result["retrieved"][0]["page_age"] == "2026-10-01"
    # 예전 스키마(도메인 집계용)는 그대로 유지
    assert result["citations"] == [
        "https://ricco-pizza.com/", "https://www.diningcode.com/a", "https://ricco-pizza.com/",
    ]


def test_user_location_matches_sdk_type():
    """USER_LOCATION 키가 SDK의 UserLocationParam 정의 안에 있어야 한다."""
    from anthropic.types import UserLocationParam
    from checker.platforms.claude import USER_LOCATION
    assert set(USER_LOCATION) <= set(UserLocationParam.__annotations__)


def test_search_error_block_recorded(monkeypatch):
    from anthropic.types import Message, TextBlock, WebSearchToolResultBlock
    msg = Message(
        id="msg_2", type="message", role="assistant", model="m", stop_reason="end_turn",
        stop_sequence=None, usage={"input_tokens": 1, "output_tokens": 1},
        content=[
            WebSearchToolResultBlock(type="web_search_tool_result", tool_use_id="t",
                                     content={"type": "web_search_tool_result_error",
                                              "error_code": "max_uses_exceeded"}),
            TextBlock(type="text", text="정보를 찾지 못했어요."),
        ],
    )
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key")
    with patch("checker.platforms.claude.anthropic.Anthropic") as mock_client_class:
        mock_client_class.return_value.messages.create.return_value = msg
        result = query("q")
    assert result["status"] == "ok"
    assert result["search_error"] == "max_uses_exceeded"
    assert result["retrieved"] == [] and result["cited"] == []
