"""보관 JSON을 API 호출 없이 새 집계 규칙으로 재집계한다. 원본은 건드리지 않는다.

적용되는 새 규칙(checker.aggregate / checker.analysis):
  - 오류(errored)는 노출률 분모에서 제외, 쿼터 소진 오류는 error_kind=quota로 분류
  - 정확도 플래그(flags)·순위(rank)·역지표 주장 기반 판정(nc_hit) 재계산
  - exposed는 현재 detector로 재판정(바뀐 건 changes에 기록)
보관 원문에 없는 정보(Claude cited/retrieved 분리, Gemini 원본 URL)는 복원할 수 없다.

Usage: python -m scripts.reaggregate SOURCE [OUTPUT]
  OUTPUT 생략 시 파일을 쓰지 않고 요약만 출력한다.
"""
from __future__ import annotations

import argparse
from copy import deepcopy
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path

from checker import aggregate, analysis, config, detector

PLATFORMS = ("chatgpt", "perplexity", "claude", "gemini", "clovax")


def reaggregate(data: dict) -> dict:
    result = deepcopy(data)
    changes = []
    platforms = [p for p in PLATFORMS if p in data.get("summary", {})] or list(PLATFORMS)
    for q in result["queries"]:
        is_nc = bool(q.get("is_negative_control"))
        for platform, r in q["results"].items():
            status = r.get("status")
            if status == "error":
                r["error_kind"] = aggregate.error_kind(platform, r.get("error"))
                continue
            if status != "ok":
                continue
            old = r.get("exposed")
            new = detector.is_exposed(r.get("response"), config.TARGET_KEYWORDS)
            r["exposed"] = new
            if old != new:
                changes.append({"query": q["query"], "platform": platform,
                                "before": old, "after": new})
            aggregate.enrich(r, q["query"], is_nc)
    result.update(aggregate.build(result["queries"], platforms))
    result["detector_version"] = detector.DETECTOR_VERSION
    result["analysis_version"] = analysis.ANALYSIS_VERSION
    result["reaggregation"] = {
        "changes": changes,
        "original_summary": data.get("summary"),
        "original_negative_control": data.get("negative_control"),
    }
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("output", type=Path, nargs="?")
    args = parser.parse_args()
    raw = args.source.read_bytes()
    result = reaggregate(json.loads(raw))
    if args.output:
        if args.source.resolve() == args.output.resolve():
            parser.error("원본 파일을 덮어쓸 수 없습니다.")
        result["reaggregation"].update({
            "source": args.source.name,
            "source_sha256": hashlib.sha256(raw).hexdigest(),
            "aggregated_at": datetime.now(timezone.utc).isoformat(),
        })
        args.output.parent.mkdir(parents=True, exist_ok=True)
        with args.output.open("x", encoding="utf-8") as fh:
            json.dump(result, fh, ensure_ascii=False, indent=2)
            fh.write("\n")
    print(json.dumps({
        "summary": result["summary"],
        "negative_control": result["negative_control"],
        "changes": result["reaggregation"]["changes"],
    }, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
