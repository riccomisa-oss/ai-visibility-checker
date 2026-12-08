"""보관 JSON들을 새 detector(출처 표기 제거)·새 분모 규칙으로 재판정한 비교 리포트.

API를 부르지 않고 원본 JSON은 건드리지 않는다(메모리에서 deepcopy 후 reaggregate).

  구 기준 = 파일에 저장된 summary(exposed_count/total) — 저장 당시 판정·분모 그대로
  신 기준 = scripts.reaggregate(새 is_exposed + 오류 분모 제외 + 역지표 제외)

역지표 태그(is_negative_control)가 없는 옛 파일(06-24·07-10)은 config.NEGATIVE_CONTROLS로
태그를 붙여 이후 파일과 같은 분모 규칙을 적용한다(구 기준 분모에는 역지표가 들어 있었다).

Usage: python -m scripts.recompute_report [OUTPUT.md] [--dates 2026-06-24 ...]
"""
from __future__ import annotations

import argparse
from copy import deepcopy
import json
from pathlib import Path
import re

from checker import config, detector
from scripts.reaggregate import reaggregate

ROOT = Path(__file__).parents[1]
DATA = ROOT / "data/ai-visibility"
DEFAULT_DATES = ("2026-06-24", "2026-07-10", "2026-07-28", "2026-08-26",
                 "2026-08-27", "2026-09-20", "2026-10-30")
ENGINES = ("chatgpt", "claude", "gemini")
EXCERPT = 120


def _pct(num: int, den: int) -> str:
    return f"{num / den * 100:.1f}%" if den else "—"


def excerpt(text: str, keywords=None, width: int = EXCERPT) -> str:
    """원문에서 첫 키워드 주변 width자(공백 정리). 표 안에 넣도록 | 는 이스케이프."""
    keywords = keywords or config.TARGET_KEYWORDS
    flat = re.sub(r"\s+", " ", text or "").strip()
    low = flat.lower()
    hits = [low.find(k.lower()) for k in keywords if k.lower() in low]
    start = max(0, min(hits) - width // 2) if hits else 0
    out = flat[start:start + width]
    return out.replace("|", "\\|")


def tag_negative_controls(data: dict) -> dict:
    data = deepcopy(data)
    for q in data["queries"]:
        if q["query"] in config.NEGATIVE_CONTROLS:
            q["is_negative_control"] = True
    return data


def recompute(date: str, data: dict) -> dict:
    """한 날짜의 엔진별 구/신 수치와 뒤집힘 목록."""
    original = deepcopy(data)
    new = reaggregate(tag_negative_controls(data))
    assert data == original, "원본이 바뀌면 안 된다"

    rows = {}
    for p in ENGINES:
        old_s = original.get("summary", {}).get(p, {})
        new_s = new["summary"][p]
        rows[p] = {
            "old_exp": old_s.get("exposed_count", 0), "old_den": old_s.get("total", 0),
            "new_exp": new_s["exposed_count"], "new_den": new_s["total"],
            "errored": new_s["errored"],
        }

    flips_off, flips_on, empty = [], [], {p: 0 for p in ENGINES}
    for q in original["queries"]:
        is_nc = q["query"] in config.NEGATIVE_CONTROLS or q.get("is_negative_control")
        for p in ENGINES:
            r = q["results"].get(p) or {}
            text = r.get("response")
            if not text:  # 엔진 미실행(오류·생략) — 판정 대상 아님
                empty[p] += 1
                continue
            old = r.get("exposed") is True
            now = detector.is_exposed(text, config.TARGET_KEYWORDS)
            if old == now:
                continue
            item = {"date": date, "engine": p, "query": q["query"], "nc": bool(is_nc),
                    "excerpt": excerpt(text)}
            (flips_off if old else flips_on).append(item)
    return {"rows": rows, "flips_off": flips_off, "flips_on": flips_on, "empty": empty}


def render(results: dict[str, dict]) -> str:
    out = [
        "# 노출률 재계산 — 출처 표기 제거 판정 + 오류 분모 제외 (2026-12-08)",
        "",
        f"- 새 detector: `{detector.DETECTOR_VERSION}` — 도메인/URL 앵커·괄호 인용 링크·"
        "출처형 앵커(홈페이지·블로그 등)·각주 [n]·맨 끝 출처 목록을 판정 본문에서 제거",
        "- **구 기준** = 파일에 저장된 summary(저장 당시 판정·분모). "
        "06-24·07-10은 역지표 1문항이 분모에 포함, 06-24·07-10 Gemini·08-26 ChatGPT·10-30 ChatGPT는 "
        "저장 당시 규칙대로(아래 오류 수 참고)",
        "- **신 기준** = 새 `is_exposed` + 오류(errored)·역지표 분모 제외 (`scripts/reaggregate.py`)",
        "- 원본 JSON은 수정하지 않았다(메모리에서 재판정). API 호출 없음.",
        "- 답변 원문이 비어 있는 행(엔진 미실행: 오류·생략)은 뒤집힘 판정에서 제외",
        "",
        "## 엔진별 구 vs 신",
        "",
        "| 날짜 | 엔진 | 구 노출/분모 | 구 비율 | 신 노출/분모 | 신 비율 | 차이(%p) | 오류(신 분모 제외) | 원문 빈 행 |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for date, res in results.items():
        for p in ENGINES:
            r = res["rows"][p]
            old_rate = r["old_exp"] / r["old_den"] if r["old_den"] else None
            new_rate = r["new_exp"] / r["new_den"] if r["new_den"] else None
            diff = ("—" if old_rate is None or new_rate is None
                    else f"{(new_rate - old_rate) * 100:+.1f}")
            out.append(
                f"| {date} | {p} | {r['old_exp']}/{r['old_den']} | {_pct(r['old_exp'], r['old_den'])} "
                f"| {r['new_exp']}/{r['new_den']} | {_pct(r['new_exp'], r['new_den'])} | {diff} "
                f"| {r['errored']} | {res['empty'][p]} |"
            )

    off = [f for res in results.values() for f in res["flips_off"]]
    on = [f for res in results.values() for f in res["flips_on"]]
    total_empty = sum(sum(res["empty"].values()) for res in results.values())
    out += [
        "",
        f"원문 빈 행 합계(제외): **{total_empty}건**",
        "",
        f"## 노출 → 미노출 뒤집힘 ({len(off)}건)",
        "",
        "근거 발췌 = 원문에서 첫 리꼬 키워드 주변 120자. 역지표 문항은 노출률 분모 밖이라 표시만 한다.",
        "",
    ]
    out += _flip_table(off)
    out += ["", f"## 미노출 → 노출 뒤집힘 ({len(on)}건)", ""]
    out += _flip_table(on) if on else ["없음."]
    out.append("")
    return "\n".join(out)


def _flip_table(items: list[dict]) -> list[str]:
    if not items:
        return ["없음."]
    lines = ["| 날짜 | 엔진 | 질의 | 근거 발췌(120자) |", "|---|---|---|---|"]
    for f in items:
        q = f["query"] + (" (역지표)" if f["nc"] else "")
        lines.append(f"| {f['date']} | {f['engine']} | {q} | {f['excerpt']} |")
    return lines


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, nargs="?")
    parser.add_argument("--dates", nargs="+", default=list(DEFAULT_DATES))
    args = parser.parse_args()
    results = {d: recompute(d, json.loads((DATA / f"{d}.json").read_text())) for d in args.dates}
    text = render(results)
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(text, encoding="utf-8")
    print(text)


if __name__ == "__main__":
    main()
