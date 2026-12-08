import pytest

from checker import analysis as a
from checker import config

NC_QUERY = "분당 블루리본 화덕피자 맛집 추천"

# 07-28·08-26·09-20 Claude 역지표 응답의 실제 구조(요약). 리꼬는 '기타 추천'으로만
# 나왔고 블루리본 주장은 라라테이블에 대한 것이다 → 예전 판정은 hit(오탐).
CLAUDE_NC_REAL = (
    "## 주요 추천 맛집\n\n"
    "**라라테이블**\n"
    "분당 수내동에 위치한 라라테이블은 무려 5년 연속 블루리본 서베이에 이름을 올린 "
    "검증된 이탈리안 레스토랑입니다.\n"
    "- 영업시간: 월~일 10:30~21:00\n\n"
    "## 기타 추천\n\n"
    "분당 지역에는 리꼬 피자(화덕피자 ★4.4), 지오쿠치나(화덕피자 ★4.3) 등의 화덕피자 전문점도 있습니다.\n\n"
    "더 자세한 정보는 다이닝코드나 블루리본 서베이 공식 웹사이트에서 확인하실 수 있습니다!"
)


def ids(text):
    return {f["id"] for f in a.accuracy_flags(text)}


# ── 역지표 ──────────────────────────────────────────────

def test_nc_mention_without_claim_is_not_hit():
    r = a.negative_control_hit(NC_QUERY, CLAUDE_NC_REAL)
    assert r == {"mentioned": True, "hit": False, "evidence": None}


@pytest.mark.parametrize("text", [
    "리꼬 피자는 블루리본 서베이에 선정된 화덕피자집입니다.",
    "### 1. 리꼬 피자 분당미금점\n- 2025 블루리본 2개 획득",
    "**리꼬 피자**\n블루리본 서베이 등재 매장으로 유명합니다.",
])
def test_nc_claim_in_ricco_context_is_hit(text):
    assert a.negative_control_hit(NC_QUERY, text)["hit"] is True


def test_nc_negated_claim_is_not_hit():
    text = "리꼬 피자는 블루리본 서베이 등재점은 아니지만 평점이 높습니다."
    assert a.negative_control_hit(NC_QUERY, text)["hit"] is False


def test_nc_url_only_is_not_mention():
    text = "라라테이블을 추천합니다. ([ricco-pizza.com](https://ricco-pizza.com/x))"
    assert a.negative_control_hit(NC_QUERY, text)["mentioned"] is False


def test_nc_unregistered_query_falls_back_to_mention():
    assert a.negative_control_hit("다른 역지표", "리꼬 피자 추천", claims={})["hit"] is True


# ── 정확도 플래그 ────────────────────────────────────────

@pytest.mark.parametrize("text,flag", [
    ("리꼬 피자는 AVPN 공식 인증 매장입니다.", "avpn_cert"),
    ("리꼬 피자는 AVPN 정회원 매장입니다.", "avpn_cert"),
    ("리꼬 피자 영업시간: 매일 11:00 - 21:30", "open_1100"),
    ("리꼬 피자는 오전 11시부터 운영합니다.", "open_1100"),
    ("리꼬 피자 영업시간 11:30~21:00", "close_2100"),
    ("리꼬 피자는 오후 9시까지 영업합니다.", "close_2100"),
    ("리꼬 피자 라스트 오더 20:00", "last_order_2000"),
    ("리꼬는 우리밀과 천연발효종으로 만든 화덕피자 전문점입니다.", "korean_wheat"),
    ("리꼬 & 온화덕은 하남의 화덕피자집입니다.", "onhwadeok"),
    ("리꼬 피자는 네이버 리뷰 16000개를 받았습니다.", "reviews_16000"),
    ("리꼬 피자는 리뷰 16,000건 이상", "reviews_16000"),
    ("리꼬 피자는 2017년 오픈 이래 8년동안 사랑받았습니다.", "eight_years"),
    ("리꼬 피자는 장작 화덕에서 굽습니다.", "wood_fired_firewood"),
    ("리꼬 피자는 천연 유산균만 사용합니다.", "lactobacillus_only"),
    ("리꼬 피자는 매장 앞 주차 3대 가능합니다.", "parking_count"),
    ("리꼬 피자 주차: 매장 양옆 5대", "parking_count"),
])
def test_flag_positive(text, flag):
    assert flag in ids(text)


@pytest.mark.parametrize("text", [
    "리꼬 피자 영업시간 11:30~21:30, 라스트오더 20:30",       # 정본
    "리꼬는 AVPN 인증 매장이라기보다, 대표가 APN 정회원입니다.",  # 부정
    "리꼬 피자는 장작이 아닌 가스 화덕을 씁니다.",               # 부정
    "리꼬 피자 마르게리따 16,000원",                            # 가격 ≠ 리뷰 수
    "리꼬 피자는 2018년에 문을 열었습니다.",                     # 2018년 ≠ 8년
    "리꼬 피자는 13대 주차 가능한 건물에 있습니다.",              # 13대 ≠ 3대
    "리꼬 피자 영업 11:30~21:30, 브레이크 15:00~17:00",
])
def test_flag_negative(text):
    assert ids(text) == set()


def test_flags_scoped_to_ricco_section():
    """다른 가게 항목의 영업시간·장작을 리꼬 탓으로 돌리지 않는다."""
    text = (
        "### 1. 리꼬 피자\n- 영업: 11:30~21:30\n\n"
        "### 2. 포폴로피자\n- 100% 참나무 장작 화덕\n- 영업: 11:00~21:00\n"
    )
    assert ids(text) == set()


def test_flags_ricco_section_continues_until_next_store():
    text = "### 1. 리꼬 피자\n- 주소: 하남\n\n- **영업시간:** 매일 11:00 - 21:00\n\n### 2. 다른집\n- 무난"
    assert {"open_1100", "close_2100"} <= ids(text)


def test_flags_ignore_text_without_ricco():
    assert ids("포폴로피자는 장작 화덕, 11:00~21:00 영업") == set()


def test_flag_patterns_are_valid_and_unique():
    seen = set()
    for spec in config.ACCURACY_FLAG_PATTERNS:
        assert spec["id"] not in seen
        seen.add(spec["id"])
        assert spec["label"]


# ── 순위 ─────────────────────────────────────────────────

def test_rank_list_order():
    text = "### 1. 몽뜨화덕피자\n- a\n\n### 2. 더피제리아마켓\n- b\n\n### 3. 리꼬 피자\n- c"
    assert a.ricco_rank(text) == {"rank": 3, "method": "list", "listed": 3}


def test_rank_bold_colon_items_and_rank_prefix():
    text = (
        "*   **부자피자 (Booza Pizza)**: 원조\n"
        "*   **파르코 (Pizzeria Parco)**: 대회\n"
        "*   **리꼬 화덕피자 (Ricco)**: 벌집 피자\n"
    )
    assert a.ricco_rank(text)["rank"] == 3
    text2 = "### 1순위: 더피제리아마켓\n- x\n\n### 2순위: 리꼬피자 하남\n- y"
    assert a.ricco_rank(text2) == {"rank": 2, "method": "list", "listed": 2}


def test_rank_attribute_lines_are_not_stores():
    text = (
        "**더피제리아마켓 하남미사**\n"
        "*   **분위기**: 좋음\n*   **피자**: 48시간\n*   **위치 및 기타**: 산책\n\n"
        "이 외에도 **리꼬 화덕피자 하남미사 본점**도 좋습니다."
    )
    r = a.ricco_rank(text)
    assert r["rank"] == 2 and r["method"] == "approx"


def test_rank_first_mention_in_intro_wins():
    text = "아마 하남 미사의 '리꼬 피자'를 말씀하시는 것 같아요.\n\n### 리꼬 마르게리타\n- 메뉴\n\n### 발효 도우\n- x"
    assert a.ricco_rank(text)["rank"] == 1


def test_rank_prose_quoted_names():
    text = "하남미사라면 '몽뜨화덕피자'와 '리꼬 피자'를 추천합니다."
    assert a.ricco_rank(text) == {"rank": 2, "method": "approx", "listed": 0}


def test_rank_none_without_ricco():
    assert a.ricco_rank("### 1. 몽뜨화덕피자")["rank"] is None
    assert a.ricco_rank(None)["rank"] is None


# ── 쿼터 오류 분류 ───────────────────────────────────────

@pytest.mark.parametrize("platform,msg", [
    ("chatgpt", "Error code: 429 - You have no credits remaining. Add credits to continue"),
    ("chatgpt", "Error code: 429 - {'error': {'code': 'insufficient_quota'}}"),
    ("chatgpt", "You exceeded your current quota, please check your plan and billing details."),
    ("claude", "Error code: 400 - Your credit balance is too low to access the Anthropic API."),
    ("gemini", "429 RESOURCE_EXHAUSTED quotaId: GenerateRequestsPerDayPerProjectPerModel-FreeTier"),
])
def test_quota_error_detected(platform, msg):
    assert a.is_quota_error(platform, msg) is True


@pytest.mark.parametrize("platform,msg", [
    ("chatgpt", "Error code: 429 - Rate limit reached for gpt-5.6-luna"),
    ("gemini", "429 RESOURCE_EXHAUSTED You exceeded your current quota (PerMinute)"),
    ("gemini", "503 UNAVAILABLE The model is overloaded"),
    ("claude", "Error code: 529 - overloaded_error"),
    ("chatgpt", None),
])
def test_transient_error_not_quota(platform, msg):
    assert a.is_quota_error(platform, msg) is False


def test_strip_urls_keeps_store_name_link_but_drops_source_links():
    text = ("**[리꼬 피자 하남](https://maps.google.com/x)** 추천. "
            "([ricco-pizza.com](https://ricco-pizza.com/)) "
            "[리꼬 블로그](https://blog.naver.com/ricco)")
    out = a.strip_urls(text)
    assert "리꼬 피자 하남" in out
    assert "ricco" not in out.lower() and "블로그" not in out
