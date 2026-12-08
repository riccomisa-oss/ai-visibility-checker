from __future__ import annotations
import os
import re
import time
from urllib.parse import urlparse
import google.genai as genai
from google.genai import types

from checker.analysis import is_quota_error


_DOMAIN_LIKE = re.compile(r"^[\w-]+(\.[\w-]+)+$")


def _grounding_sources(response) -> list[dict]:
    """Gemini 그라운딩 청크를 출처 목록으로 만든다(URL을 자르지 않고 그대로).

    [{"url": web.uri 원문(vertexaisearch 리다이렉트 URL이면 그대로),
      "title": web.title, "domain": 실제 출처 도메인, "cited": 본문 근거로 쓰였나}]

    web.uri는 vertexaisearch.cloud.google.com 리다이렉터라 실제 도메인이 URL에 안
    드러난다. 도메인은 web.domain(신규 필드) → 도메인처럼 생긴 web.title → uri 호스트
    순으로 정한다. cited는 grounding_supports[].grounding_chunk_indices 기준이다.
    """
    sources: list[dict] = []
    for cand in (getattr(response, "candidates", None) or []):
        gm = getattr(cand, "grounding_metadata", None)
        supported: set[int] = set()
        for sup in (getattr(gm, "grounding_supports", None) or []):
            for idx in (getattr(sup, "grounding_chunk_indices", None) or []):
                if isinstance(idx, int):
                    supported.add(idx)
        for i, chunk in enumerate(getattr(gm, "grounding_chunks", None) or []):
            web = getattr(chunk, "web", None)
            if not web:
                continue
            uri = _str(getattr(web, "uri", None))
            title = _str(getattr(web, "title", None))
            domain = _str(getattr(web, "domain", None))
            if not domain and title and _DOMAIN_LIKE.match(title.strip()):
                domain = title.strip()
            if not domain and uri and "vertexaisearch" not in uri:
                domain = urlparse(uri).netloc or None
            if not (uri or title or domain):
                continue
            sources.append({
                "url": uri,
                "title": title,
                "domain": (domain or title or "").lower().removeprefix("www.") or None,
                "cited": i in supported,
            })
    return sources


def _ran_search(response) -> bool:
    """web_search_queries가 있으면 검색은 했다(청크 0건이어도)."""
    for cand in (getattr(response, "candidates", None) or []):
        gm = getattr(cand, "grounding_metadata", None)
        queries = getattr(gm, "web_search_queries", None)
        if isinstance(queries, list) and queries:
            return True
    return False


def _str(v) -> str | None:
    return v if isinstance(v, str) and v else None


def query(prompt: str) -> dict:
    """Google Gemini 2.5 Flash(구글 검색 그라운딩)에 질문을 던져 응답을 반환한다.
    rate limit·503 대비 최대 4회 시도, 지수 백오프(10→20→40초).

    Returns:
        {"status": "ok"|"skipped"|"error", "response": str|None,
         "citations": list[dict], "cited": list[dict], "searched": bool, "error"?: str}
    """
    api_key = os.environ.get("GOOGLE_API_KEY")
    if not api_key:
        return {"status": "skipped", "response": None, "citations": []}

    client = genai.Client(api_key=api_key)
    last_err = None
    max_attempts = 4
    for attempt in range(max_attempts):
        try:
            response = client.models.generate_content(
                model="gemini-2.5-flash",
                contents=prompt,
                config=types.GenerateContentConfig(
                    tools=[types.Tool(google_search=types.GoogleSearch())],
                ),
            )
            sources = _grounding_sources(response)
            return {
                "status": "ok",
                "response": response.text,
                "citations": sources,
                "cited": [s for s in sources if s["cited"]],
                "searched": bool(sources) or _ran_search(response),
            }
        except Exception as e:
            last_err = str(e)
            if is_quota_error("gemini", last_err):
                break  # 일일 쿼터·결제 문제는 백오프로 안 풀린다 — 즉시 포기
            if attempt < max_attempts - 1:
                # 429(rate limit)·503(overloaded) 회피: 10, 20, 40초 지수 백오프
                time.sleep(10 * (2 ** attempt))
    return {"status": "error", "response": None, "citations": [], "error": last_err}
