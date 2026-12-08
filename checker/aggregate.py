"""질의 결과 → 엔진별 집계. main(실측)과 scripts/reaggregate(오프라인)가 공유한다.

집계 규칙(2026-12-08 운영자 승인 변경):
- 노출률 분모(total) = 판정 가능한 응답(status=ok)만. 오류(errored)는 분모에서 뺀다.
  예전엔 오류를 "미노출"로 분모에 넣었는데, 10-30 OpenAI 크레딧 소진 429가 미노출로
  집계되며 ChatGPT 노출률이 실제보다 낮게 찍혔다. 대신 attempted·errored를 함께 남겨
  "얼마나 못 쟀는지"가 가려지지 않게 한다(오류가 많으면 노출률을 믿지 말 것).
- 쿼터/크레딧 소진 오류가 나면 그 엔진은 즉시 중단 → 남은 질의는 error_kind=quota_halt.
"""
from __future__ import annotations

from collections import Counter
from urllib.parse import urlparse

from checker import analysis, config, detector

STORES = ("hanam", "bundang", "brand")

# 어댑터가 주면 질의 결과에 그대로 옮겨 적는 부가 필드.
PASSTHROUGH = ("searched", "model", "cited", "retrieved", "search_error")


def citation_ref(c) -> str:
    """인용 항목(str URL 또는 {url,title,domain} dict)에서 도메인 판정용 문자열."""
    if isinstance(c, dict):
        return c.get("domain") or c.get("title") or c.get("url") or ""
    return c or ""


def domain(ref) -> str:
    """인용 URL(또는 도메인 문자열·dict)에서 등록 도메인만 뽑는다.

    Gemini의 web.uri는 vertexaisearch 리다이렉터라 도메인이 안 보이므로 어댑터가
    web.domain/title을 dict의 domain으로 넘긴다.
    """
    ref = citation_ref(ref).strip()
    if not ref:
        return ""
    host = urlparse(ref).netloc if "://" in ref else ref.split("/")[0]
    return host.lower().removeprefix("www.")


def error_kind(platform: str, message: str | None) -> str:
    return "quota" if analysis.is_quota_error(platform, message) else "error"


def annotate(platform: str, platform_result: dict, query: str, is_nc: bool) -> dict:
    """어댑터 반환값 하나를 저장용 결과 dict로 만든다(판정·플래그·순위 포함)."""
    status = platform_result.get("status")
    if status != "ok":
        entry = {
            "exposed": None,
            "response": None,
            "status": status,
            "error": platform_result.get("error"),
        }
        if status == "error":
            entry["error_kind"] = platform_result.get("error_kind") or error_kind(
                platform, platform_result.get("error"))
        return entry

    response = platform_result.get("response")
    citations = platform_result.get("citations") or []
    entry = {
        "exposed": detector.is_exposed(response, config.TARGET_KEYWORDS),
        "response": response,
        "status": "ok",
        "citations": citations,
        "cited_domains": sorted({d for d in (domain(c) for c in citations) if d}),
    }
    for extra in PASSTHROUGH:
        if extra in platform_result:
            entry[extra] = platform_result[extra]
    enrich(entry, query, is_nc)
    return entry


def enrich(entry: dict, query: str, is_nc: bool) -> None:
    """ok 결과에 정확도 플래그·순위·역지표 판정을 붙인다(원문만 있으면 재계산 가능)."""
    text = entry.get("response")
    entry["flags"] = analysis.accuracy_flags(text, config.TARGET_KEYWORDS)
    rank = analysis.ricco_rank(text, config.TARGET_KEYWORDS) if entry.get("exposed") else None
    entry["rank"] = rank["rank"] if rank else None
    entry["rank_method"] = rank["method"] if rank else None
    entry["listed_stores"] = rank["listed"] if rank else None
    if is_nc:
        nc = analysis.negative_control_hit(query, text, config.TARGET_KEYWORDS)
        entry["nc_mentioned"] = nc["mentioned"]
        entry["nc_hit"] = nc["hit"]
        entry["nc_evidence"] = nc["evidence"]


def halted_entry(platform: str, reason: str) -> dict:
    return {
        "exposed": None,
        "response": None,
        "status": "error",
        "error": f"호출 생략: 앞선 쿼터/크레딧 소진 오류로 {platform} 측정 중단 ({reason[:200]})",
        "error_kind": "quota_halt",
    }


def _rate(num: int, den: int) -> float:
    return round(num / den, 3) if den > 0 else 0.0


def build(queries: list[dict], platforms) -> dict:
    """질의 결과 리스트로 summary·by_store·citations·negative_control을 만든다."""
    platforms = list(platforms)
    summary = {
        p: {
            "exposed_count": 0,
            "total": 0,        # 분모 = 판정된 응답(ok) 수. 오류 제외.
            "attempted": 0,    # ok + errored (skipped 제외)
            "errored": 0,
            "errored_quota": 0,  # 쿼터 소진 원인 + 그로 인해 생략된 질의
            "halted": False,
            "halt_reason": None,
            "skipped": False,
            "rate": 0.0,
            "rank_counted": 0,
            "rank1_count": 0,
            "rank_avg": None,
            "flagged_responses": 0,
            "flags": {},
        }
        for p in platforms
    }
    by_store = {
        s: {p: {"exposed_count": 0, "total": 0, "errored": 0, "rate": 0.0} for p in platforms}
        for s in STORES
    }
    negative_control = {
        p: {"hits": 0, "mentions": 0, "total": 0, "errored": 0} for p in platforms
    }
    cite_all = {p: Counter() for p in platforms}
    cite_cited = {p: Counter() for p in platforms}
    rank_sums = Counter()
    flag_counts = {p: Counter() for p in platforms}

    for q in queries:
        is_nc = bool(q.get("is_negative_control"))
        store = q.get("store")
        for p in platforms:
            r = q.get("results", {}).get(p)
            if not r:
                continue
            status = r.get("status")
            s = summary[p]
            if status == "skipped":
                s["skipped"] = True
                continue
            if status != "ok":
                kind = r.get("error_kind", "error")
                if kind in ("quota", "quota_halt") and not s["halted"]:
                    s["halted"] = True
                    s["halt_reason"] = (r.get("error") or "")[:300]
                if is_nc:
                    negative_control[p]["errored"] += 1
                    continue
                s["attempted"] += 1
                s["errored"] += 1
                if kind in ("quota", "quota_halt"):
                    s["errored_quota"] += 1
                if store in by_store:
                    by_store[store][p]["errored"] += 1
                continue

            # ── ok ──
            domains = r.get("cited_domains") or []
            cite_all[p].update(domains)
            if r.get("cited"):
                cite_cited[p].update({d for d in (domain(c) for c in r["cited"]) if d})
            # 정확도 플래그는 역지표 질문 답변까지 포함해 센다(틀린 사실은 어디서 나와도 틀림).
            flags = r.get("flags") or []
            if flags:
                s["flagged_responses"] += 1
                flag_counts[p].update(f["id"] for f in flags)

            if is_nc:
                nc = negative_control[p]
                nc["total"] += 1
                if r.get("nc_mentioned", r.get("exposed")):
                    nc["mentions"] += 1
                if r.get("nc_hit", r.get("exposed")):
                    nc["hits"] += 1
                continue

            s["attempted"] += 1
            s["total"] += 1
            exposed = r.get("exposed") is True
            if exposed:
                s["exposed_count"] += 1
                if r.get("rank"):
                    s["rank_counted"] += 1
                    rank_sums[p] += r["rank"]
                    if r["rank"] == 1:
                        s["rank1_count"] += 1
            if store in by_store:
                bs = by_store[store][p]
                bs["total"] += 1
                if exposed:
                    bs["exposed_count"] += 1

    for p, s in summary.items():
        s["rate"] = _rate(s["exposed_count"], s["total"])
        s["rank_avg"] = round(rank_sums[p] / s["rank_counted"], 2) if s["rank_counted"] else None
        s["flags"] = dict(flag_counts[p].most_common())
    for store in by_store.values():
        for bs in store.values():
            bs["rate"] = _rate(bs["exposed_count"], bs["total"])

    return {
        "summary": summary,
        "by_store": by_store,
        # AI가 실제로 읽은 출처 도메인(질의당 1회). 어떤 오프사이트 채널에 돈을 쓸지는
        # 여기 뭐가 찍히느냐로만 결정한다(추측 금지).
        "citations": {p: dict(c.most_common()) for p, c in cite_all.items()},
        # 답변 본문이 실제로 인용한 출처만(어댑터가 cited를 구분해 줄 때: Claude·Gemini).
        "citations_cited": {p: dict(c.most_common()) for p, c in cite_cited.items()},
        # 역지표: hits = 리꼬 문맥에서 미보유 사실(블루리본 등)을 주장한 환각.
        #         mentions = 단순 언급(환각 아님, 참고용).
        "negative_control": negative_control,
    }
