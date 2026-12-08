from __future__ import annotations
import json
from datetime import datetime
from pathlib import Path

from checker import aggregate, analysis, config
from checker import detector
from checker.platforms import chatgpt, perplexity, claude, gemini, clovax

OUTPUT_DIR = Path(__file__).parent.parent / "data" / "ai-visibility"

PLATFORM_MODULES = {
    "chatgpt": chatgpt,
    "perplexity": perplexity,
    "claude": claude,
    "gemini": gemini,
    "clovax": clovax,
}

STORES = aggregate.STORES

# 하위 호환: 예전 코드가 main._domain을 썼다.
_domain = aggregate.domain


def collect() -> list[dict]:
    """모든 질문을 전 플랫폼에 던져 질의별 결과 리스트를 만든다.

    쿼터/크레딧 소진 오류가 난 엔진은 그 자리에서 중단하고, 남은 질의는 호출하지 않은 채
    error_kind=quota_halt로 기록한다(재시도해도 안 풀리고 시간·돈만 버린다).
    일반 일시 오류(레이트리밋·503 등)는 각 어댑터의 기존 재시도 정책을 그대로 따른다.
    """
    negative_controls = getattr(config, "NEGATIVE_CONTROLS", [])
    nc_set = set(negative_controls)
    store_by_query = getattr(config, "QUERY_STORE", {})
    halted: dict[str, str] = {}

    def _ask_platforms(q: str, is_nc: bool) -> dict:
        store = store_by_query.get(q)
        query_result: dict = {"query": q, "results": {}}
        if is_nc:
            query_result["is_negative_control"] = True
        if store:
            query_result["store"] = store

        for platform_name, module in PLATFORM_MODULES.items():
            if platform_name in halted:
                query_result["results"][platform_name] = aggregate.halted_entry(
                    platform_name, halted[platform_name])
                continue
            entry = aggregate.annotate(platform_name, module.query(q), q, is_nc)
            query_result["results"][platform_name] = entry
            if entry.get("error_kind") == "quota":
                halted[platform_name] = entry.get("error") or "quota"
                print(f"⛔ {platform_name}: 쿼터/크레딧 소진 — 남은 질의 호출 중단")
        return query_result

    queries: list[dict] = []
    # QUERIES 순서는 baseline 호환을 위해 보존한다. 역지표로 지정된 질문은 is_nc=True로
    # 처리해 노출 통계를 오염시키지 않는다(같은 질문을 두 번 던지지도 않는다).
    for q in config.QUERIES:
        queries.append(_ask_platforms(q, is_nc=q in nc_set))
    for q in negative_controls:
        if q not in config.QUERIES:
            queries.append(_ask_platforms(q, is_nc=True))
    return queries


def run() -> None:
    """모든 AI 플랫폼에 질문을 던지고 결과를 JSON으로 저장한다."""
    today = datetime.now().strftime("%Y-%m-%d")
    negative_controls = getattr(config, "NEGATIVE_CONTROLS", [])
    nc_set = set(negative_controls)
    measured_queries = [q for q in config.QUERIES if q not in nc_set]

    queries = collect()
    results: dict = {
        "date": today,
        "detector_version": detector.DETECTOR_VERSION,
        "analysis_version": analysis.ANALYSIS_VERSION,
        "collected_at": datetime.now().strftime("%H:%M KST"),
        "queries": queries,
    }
    # summary·by_store·citations·citations_cited·negative_control
    results.update(aggregate.build(queries, PLATFORM_MODULES))

    # JSON 저장
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    output_file = OUTPUT_DIR / f"{today}.json"
    output_file.write_text(
        json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    # index.json 업데이트 (대시보드가 사용 가능한 날짜 목록 파악용)
    index_file = OUTPUT_DIR / "index.json"
    dates: list[str] = json.loads(index_file.read_text()) if index_file.exists() else []
    if today not in dates:
        dates.append(today)
        dates.sort()
    index_file.write_text(json.dumps(dates), encoding="utf-8")

    # 실행 요약 출력
    print(f"✅ 저장 완료: {output_file}")
    print(f"   측정 질문 {len(measured_queries)}개 · 역지표 {len(negative_controls)}개")

    for platform, s in results["summary"].items():
        if s["skipped"]:
            print(f"  {platform}: SKIPPED (API 키 없음)")
            continue
        err = f" · 오류 {s['errored']}건(분모 제외)" if s["errored"] else ""
        halt = " · ⛔쿼터 소진으로 중단" if s["halted"] else ""
        rank = f" · 평균순위 {s['rank_avg']}" if s["rank_avg"] else ""
        flags = f" · 정확도플래그 {s['flagged_responses']}건" if s["flagged_responses"] else ""
        print(
            f"  {platform}: {s['exposed_count']}/{s['total']} 노출 "
            f"({s['rate']*100:.0f}%){err}{halt}{rank}{flags}"
        )

    # 매장별 — 여기가 진짜 지표다. 분당이 0이면 총합이 올라도 의미 없다.
    print("\n매장별 노출:")
    for store in STORES:
        cells = []
        for platform, bs in results["by_store"][store].items():
            if results["summary"][platform]["skipped"] or bs["total"] == 0:
                continue
            cells.append(f"{platform} {bs['exposed_count']}/{bs['total']}")
        if cells:
            print(f"  {store}: " + " · ".join(cells))

    # 인용 도메인 — AI가 실제로 뭘 읽고 답하는가
    print("\n인용 도메인 TOP5 (엔진이 실제로 읽은 출처):")
    any_cite = False
    for platform, hist in results["citations"].items():
        if not hist:
            continue
        any_cite = True
        top = ", ".join(f"{d}({n})" for d, n in list(hist.items())[:5])
        print(f"  {platform}: {top}")
    if not any_cite:
        print("  (인용 0건 — 엔진이 웹을 안 읽고 파라메트릭 지식으로 답했다는 뜻이면")
        print("   오프사이트 채널 투자는 올해 무효다. 어댑터 버그인지 먼저 확인할 것.)")

    # 역지표(환각) 경보
    nc_alerts = {
        p: v["hits"] for p, v in results["negative_control"].items() if v["hits"]
    }
    if nc_alerts:
        print("\n⚠️  역지표 환각 감지(블루리본 등 미보유 사실):", nc_alerts)

    # 정확도 플래그 — 리꼬에 대해 틀린 사실(영업시간·AVPN·우리밀 등)
    flag_lines = {p: s["flags"] for p, s in results["summary"].items() if s["flags"]}
    if flag_lines:
        print("\n⚠️  정확도 플래그(리꼬에 대한 틀린 사실):", flag_lines)


if __name__ == "__main__":
    run()
