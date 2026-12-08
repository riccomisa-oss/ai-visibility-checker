from __future__ import annotations
import os
import anthropic

# 검색 결과 지역 편향을 한국(경기도)으로 고정한다. 미설정 시 러너 IP(GitHub Actions 미국
# 리전)를 따라 결과가 달라져 로컬 질의 측정이 왜곡된다. ChatGPT 어댑터와 같은 이유.
# 필드: anthropic.types.UserLocationParam (type=approximate, city, region, country, timezone)
# 2026-12-08: city=Hanam 제거 — 하남 고정이 분당 질의까지 하남 쪽으로 기울여서
# 두 매장 모두 포함하는 region(경기도)까지만 준다(질의별 위치는 미지원).
USER_LOCATION = {
    "type": "approximate",
    "country": "KR",
    "region": "Gyeonggi-do",
    "timezone": "Asia/Seoul",
}


def _parse(content) -> tuple[list[str], list[str], list[dict], list[dict], str | None, bool]:
    """응답 블록에서 (본문 조각, 전체 URL, 실제 인용, 검색 결과, 검색 오류코드)를 뽑는다.

    블록 구조(anthropic.types 확인):
      web_search_tool_result.content = list[WebSearchResultBlock{url,title,page_age}]
                                      | WebSearchToolResultError{error_code}
      text.citations = list[CitationsWebSearchResultLocation{url,title,cited_text}] 등
    cited     = 답변 본문이 실제 근거로 단 URL (중복 제거, 등장 순)
    retrieved = 검색이 가져온 URL 전체 + 그중 인용됐는지(cited: bool)
    citations = 예전 스키마 호환(검색 결과 + 인용 URL을 블록 순서대로) — 도메인 집계용
    """
    texts: list[str] = []
    citations: list[str] = []
    cited: list[dict] = []
    retrieved: list[dict] = []
    search_error: str | None = None
    searched = False
    cited_urls: set[str] = set()
    for block in content or []:
        btype = getattr(block, "type", None)
        if btype in ("server_tool_use", "web_search_tool_result"):
            searched = True
        if btype == "text":
            texts.append(getattr(block, "text", "") or "")
            for c in (getattr(block, "citations", None) or []):
                url = getattr(c, "url", None)
                if not isinstance(url, str) or not url:
                    continue  # 웹검색 외 인용(문서 위치 등)은 URL이 없다
                citations.append(url)
                if url not in cited_urls:
                    cited_urls.add(url)
                    cited.append({"url": url, "title": _str(getattr(c, "title", None))})
        elif btype == "web_search_tool_result":
            items = getattr(block, "content", None)
            if not isinstance(items, list):
                # WebSearchToolResultError — 검색 자체가 실패(max_uses_exceeded 등)
                search_error = _str(getattr(items, "error_code", None)) or "unknown"
                continue
            for item in items:
                url = getattr(item, "url", None)
                if not isinstance(url, str) or not url:
                    continue
                citations.append(url)
                retrieved.append({
                    "url": url,
                    "title": _str(getattr(item, "title", None)),
                    "page_age": _str(getattr(item, "page_age", None)),
                })
    seen: set[str] = set()
    unique_retrieved = []
    for r in retrieved:
        if r["url"] in seen:
            continue
        seen.add(r["url"])
        r["cited"] = r["url"] in cited_urls
        unique_retrieved.append(r)
    return texts, citations, cited, unique_retrieved, search_error, searched


def _str(v) -> str | None:
    return v if isinstance(v, str) else None


def query(prompt: str) -> dict:
    """Claude Haiku에 질문을 던져 응답과 인용 출처를 반환한다.

    Returns:
        {"status": "ok"|"skipped"|"error", "response": str|None,
         "citations": list[str], "cited": list[dict], "retrieved": list[dict],
         "searched": bool, "search_error"?: str, "error"?: str}
    """
    api_key = os.environ.get("ANTHROPIC_API_KEY")
    if not api_key:
        return {"status": "skipped", "response": None, "citations": []}

    try:
        client = anthropic.Anthropic(api_key=api_key)
        message = client.messages.create(
            model="claude-haiku-4-5-20251001",
            max_tokens=2048,
            messages=[{"role": "user", "content": prompt}],
            tools=[{
                "type": "web_search_20250305",
                "name": "web_search",
                "max_uses": 3,
                "user_location": USER_LOCATION,
            }],
        )
        texts, citations, cited, retrieved, search_error, searched = _parse(message.content)
        result = {
            "status": "ok",
            "response": "".join(texts),
            "citations": citations,
            "cited": cited,
            "retrieved": retrieved,
            "searched": searched,
        }
        if search_error:
            result["search_error"] = search_error
        return result
    except Exception as e:
        return {"status": "error", "response": None, "citations": [], "error": str(e)}
