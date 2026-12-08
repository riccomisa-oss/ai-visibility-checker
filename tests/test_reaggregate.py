from copy import deepcopy
import json
from pathlib import Path

from scripts.reaggregate import reaggregate

DATA = Path(__file__).parents[1] / "data/ai-visibility"


def _load(name):
    return json.loads((DATA / name).read_text())


def test_1030_chatgpt_credit_errors_excluded_from_denominator():
    original = _load("2026-10-30.json")
    untouched = deepcopy(original)
    result = reaggregate(original)
    assert original == untouched                     # 원본 불변

    s = result["summary"]["chatgpt"]
    assert (s["exposed_count"], s["total"], s["errored"], s["attempted"]) == (14, 26, 3, 29)
    assert s["rate"] == 0.538
    assert s["halted"] is True and s["errored_quota"] == 3
    assert result["negative_control"]["chatgpt"]["errored"] == 1
    assert result["reaggregation"]["original_summary"]["chatgpt"]["rate"] == 0.483
    assert result["reaggregation"]["changes"] == []  # 노출 판정 자체는 그대로
    # 다른 엔진 노출률은 변화 없음(오류 0건)
    assert result["summary"]["claude"]["rate"] == original["summary"]["claude"]["rate"]


def test_negative_control_false_positives_cleared():
    """07-28·08-26·09-20 Claude 역지표 hit은 '기타 추천' 단순 언급 → 환각 아님."""
    for name in ("2026-07-28.json", "2026-08-26.json", "2026-09-20.json"):
        original = _load(name)
        assert original["negative_control"]["claude"]["hits"] == 1
        nc = reaggregate(original)["negative_control"]["claude"]
        assert nc["hits"] == 0 and nc["mentions"] == 1, name
