"""응답 본문 분석 — 리꼬 문맥 추출, 정확도 플래그, 순위, 역지표, 쿼터 오류 분류.

API를 부르지 않는 순수 함수만 둔다. main(실측)과 scripts/reaggregate(보관 JSON
오프라인 재집계)가 같은 함수를 쓰므로 두 경로의 판정이 어긋나지 않는다.
"""
from __future__ import annotations

import re

from checker import config

ANALYSIS_VERSION = "1.0"

DEFAULT_KEYWORDS = ["리꼬", "ricco"]

# 가게 이름이 아니라 "섹션 제목"인 헤더를 거르는 단어들.
_GENERIC_HEADER = re.compile(
    r"추천|팁|참고|정리|요약|결론|비교|기타|방문|특징|메뉴|주의|선택|기준|가이드|옵션|"
    r"리스트|목록|총평|한\s*줄|체크|주차|영업|위치|가격|분위기|후보|지역|권역|근처|인근|"
    r"일대|맛집|포인트|정보|출처|주소|전화|시간|대상|장점|단점|평점|리뷰|예약|웨이팅|브레이크|"
    r"라스트|교통|소개|이유|구성|스타일|조합|고르면|한마디|"
    r"tip|summary|recommend|conclusion|note|option|overview|address|hours|menu|why",
    re.IGNORECASE,
)

# "**피자**: 48시간 숙성…" 같은 속성 항목(한 단어 속성명). 가게 이름이 아니다.
_ATTRIBUTE_NAME = re.compile(
    r"피자|도우|파스타|음식|맛|서비스|인테리어|가성비|접근성|대표|시그니처|특이사항|평가|후기|"
    r"pizza|dough|pasta|food|service|atmosphere|location|price|parking",
    re.IGNORECASE,
)

_HEADING = re.compile(r"^\s{0,3}#{1,6}\s+(?P<t>.+?)\s*#*\s*$")
# "1. **가게명**" / "- **가게명** — 설명". "**영업:**"·"**주소**: …" 같은 속성 줄은 제외.
_ITEM = re.compile(r"^\s{0,3}(?:\d+[.)]|[-*•])\s+\*\*(?P<t>[^*\n]+?)\*\*(?P<rest>.*)$")
_BOLD_LINE = re.compile(r"^\s{0,3}(?:\d+[.)]\s*)?\*\*(?P<t>[^*\n]+?)\*\*\s*$")
_NUM_PLAIN = re.compile(r"^\s{0,3}\d+[.)]\s+(?P<t>[^\n*]{1,40})$")
_INLINE_NAME = re.compile(r"\*\*([^*\n]{1,30})\*\*|[‘'“\"]([^’'”\"\n]{1,20})[’'”\"]")
# 본문 속 굵은 글씨·따옴표는 강조에도 쓰이므로, 가게 이름처럼 생긴 것만 후보로 친다.
_STOREISH = re.compile(r"피자|피제리아|핏제리아|핏쩨리아|pizz|화덕|트라토리아|오스테리아|레스토랑|키친|kitchen|"
                       r"[가-힣A-Za-z]점$|본점|지점", re.IGNORECASE)
_SENTENCE_SPLIT = re.compile(r"(?<=[.!?。！？])\s+|\n+")


# 출처 표기용 앵커 단어. "[리꼬 피자 공식 홈페이지](…)"처럼 앵커에 브랜드명이 있어도
# 이런 단어가 붙어 있으면 "이 문장의 근거는 저 페이지"라는 출처 포인터이지,
# 엔진이 리꼬를 서술·추천한 본문이 아니다(본문에서 추천했다면 이름이 링크 밖 서술에도
# 나온다). 반대로 "**[리꼬 화덕피자 & 파스타 하남미사](지도 URL)**"처럼 가게 이름 자체를
# 링크로 건 목록 제목은 실제 추천 항목이므로 앵커를 남긴다(07-10·07-28 ChatGPT 실제 형식).
_SOURCE_ANCHOR = re.compile(
    r"홈페이지|공식\s*(?:사이트|웹|계정|채널|블로그|인스타)|웹\s*사이트|사이트|블로그|"
    r"인스타그램|instagram|출처|원문|기사|링크|바로\s*가기|"
    r"homepage|website|official\s+(?:site|page)|source|blog|link",
    re.IGNORECASE,
)
_DOMAIN_ANCHOR = re.compile(r"(?:https?://)?(?:www\.)?[\w-]+(?:\.[\w-]+)*\.[a-z]{2,}(?:/\S*)?",
                            re.IGNORECASE)
_MD_LINK = r"\[([^\]\n]*)\]\(\s*https?://[^)\s]*(?:\s+\"[^\"]*\")?\s*\)"
# 각주형 출처: [1] · [^1] · [1, 2] · 【1】 · [cite: 5 …] (Gemini)
_FOOTNOTE_MARK = re.compile(r"\[\^?\d+(?:\s*[,–-]\s*\d+)*\]|【[^】\n]{0,40}】|\[cite[^\]\n]*\]",
                            re.IGNORECASE)
# 각주 정의 줄: "[1]: https://…", "[^2] 리꼬 피자 - 네이버 https://…"
_FOOTNOTE_DEF = re.compile(r"^\s*\[\^?\d+\]:?\s.*$", re.MULTILINE)
# 맨 끝 출처 목록의 머리 줄: "출처:", "**참고 자료**", "### Sources" 등(내용 없이 제목만)
_SOURCE_HEADER = re.compile(
    r"^\s*(?:#{1,6}\s*)?(?:[-*•]\s*)?(?:\*\*|__)?\s*"
    r"(?:출처|참고\s*(?:자료|링크|문헌)?|관련\s*링크|sources?|references?|citations?)"
    r"\s*(?:\*\*|__)?\s*[:：]?\s*(?:\*\*|__)?\s*$",
    re.IGNORECASE,
)
_SOURCE_LINE = re.compile(r"https?://|\]\(|^\s*\[\^?\d+\]|^\s*(?:[-*•]|\d+[.)])?\s*[\w.-]+\.[a-z]{2,}\b",
                          re.IGNORECASE)


def _strip_trailing_sources(text: str) -> str:
    """맨 끝 출처 목록(머리 줄 + 링크/각주로만 된 줄들)을 통째로 지운다.

    머리 줄 뒤 비어 있지 않은 줄이 전부 URL·링크·각주·도메인 줄일 때만 지운다.
    중간에 서술 문장이 섞이면 출처 목록이 아니라 본문으로 보고 남긴다.
    """
    lines = text.split("\n")
    for i in range(len(lines) - 1, -1, -1):
        if _SOURCE_HEADER.match(lines[i]):
            tail = [ln for ln in lines[i + 1:] if ln.strip()]
            if tail and all(_SOURCE_LINE.search(ln) for ln in tail):
                return "\n".join(lines[:i])
            break
    return text


def strip_urls(text: str) -> str:
    """판정 본문에서 출처 표기를 걷어낸다. detector·analysis 공용.

    - 맨 끝 출처 목록, 각주 정의 줄, 각주 표기([1]·[^1]·【1】·[cite: …])는 삭제
    - 마크다운 링크는 앵커가 도메인/URL이거나, 괄호로 감싼 인용형 "([…](…))"이거나,
      앵커에 출처 단어(홈페이지·블로그·출처…)가 있으면 통째로 삭제. 그 밖(가게 이름을
      링크로 건 목록 항목 등)은 앵커 텍스트만 남긴다.
    - 맨 URL은 삭제
    ricco-pizza.com 같은 인용 URL/출처 앵커에만 브랜드가 있는 걸 본문 언급으로 치지 않는다.
    """
    text = _strip_trailing_sources(text)
    text = _FOOTNOTE_DEF.sub("", text)

    # "([리꼬 피자](…))" · "([a](…), [b](…))" 같은 괄호 인용은 앵커와 무관하게 출처 표기.
    text = re.sub(r"[(（]\s*" + _MD_LINK + r"(?:\s*[,;·]\s*" + _MD_LINK + r")*\s*[)）]", "", text)

    def _anchor(m: re.Match) -> str:
        t = m.group(1).strip()
        if not t or _DOMAIN_ANCHOR.fullmatch(t) or _SOURCE_ANCHOR.search(t):
            return ""
        return t

    text = re.sub(_MD_LINK, _anchor, text)
    text = _FOOTNOTE_MARK.sub("", text)
    text = re.sub(r"https?://\S+", "", text)
    return re.sub(r"\(\s*\)", "", text)


def _has_kw(text: str, keywords: list[str]) -> bool:
    low = text.lower()
    return any(k.lower() in low for k in keywords)


_RANK_PREFIX = re.compile(
    r"^\s*(?:\d+\s*(?:순위|위|번째|번)|top\s*\d+|no\.?\s*\d+|\d+[.)])\s*[:：.)\-–—]?\s*",
    re.IGNORECASE,
)


def _header_name(line: str) -> str | None:
    """헤더 줄(제목·굵은 항목·번호 항목)이면 그 이름을, 아니면 None을 돌려준다.

    "- **영업:** 11:30~" 같은 속성 줄도 이름("영업")을 돌려주고, 가게인지 여부는
    _is_store_header가 판정한다(속성 이름은 범용 단어 필터에 걸린다).
    """
    m = _HEADING.match(line)
    if m:
        name = m.group("t")
    else:
        m = _ITEM.match(line) or _BOLD_LINE.match(line)
        if m:
            name = m.group("t")
        else:
            m = _NUM_PLAIN.match(line)
            if not m or re.search(r"[.!?다요]$", m.group("t").strip()):
                return None  # 번호 매긴 문장(절차 설명)은 가게가 아니다
            name = m.group("t")
    name = re.sub(r"\*\*|__|`", "", name)
    name = _RANK_PREFIX.sub("", name)  # "3순위: 리꼬피자 하남" → "리꼬피자 하남"
    name = re.split(r"\s+[—–\-|→]\s+|[:：]", name)[0]
    return name.strip() or None


def _is_store_header(name: str | None, keywords: list[str]) -> bool:
    if not name:
        return False
    if _has_kw(name, keywords):
        return True
    core = re.sub(r"\s*[(（][^)）]*[)）]", "", name).strip()  # 영문 병기 괄호 제외
    if _ATTRIBUTE_NAME.fullmatch(core):
        return False
    return 0 < len(core) <= 30 and not _GENERIC_HEADER.search(core)


def _blocks(text: str) -> list[dict]:
    """빈 줄·헤더 줄 기준으로 블록을 나눈다. 블록 = {"text", "header"(이름|None), "pos"}."""
    blocks: list[dict] = []
    cur: list[str] = []
    cur_header: str | None = None
    cur_pos = 0
    offset = 0

    def flush():
        if any(line.strip() for line in cur):
            blocks.append({"text": "\n".join(cur), "header": cur_header, "pos": cur_pos})

    for line in text.split("\n"):
        name = _header_name(line)
        is_header = name is not None
        if not line.strip() or is_header:
            flush()
            cur, cur_header, cur_pos = [], None, offset
        if line.strip():
            if not cur:
                cur_pos = offset
            if is_header:
                cur_header = name
            cur.append(line)
        offset += len(line) + 1
    flush()
    return blocks


def ricco_contexts(text: str | None, keywords: list[str] | None = None) -> list[str]:
    """리꼬를 다루는 문맥 조각들.

    - 리꼬 이름이 들어간 헤더(### 1. 리꼬 피자 / - **리꼬 피자**) 아래 섹션 전체
      (다음 가게 헤더 전까지)
    - 그 밖의 문단에서는 리꼬가 등장한 "문장"만
    다른 가게 항목의 영업시간·주장을 리꼬 탓으로 돌리지 않기 위한 범위 제한이다.
    """
    if not text:
        return []
    keywords = keywords or DEFAULT_KEYWORDS
    out: list[str] = []
    in_ricco_section = False
    for block in _blocks(strip_urls(text)):
        header = block["header"]
        if header is not None:
            if _has_kw(header, keywords):
                in_ricco_section = True
            elif _is_store_header(header, keywords) or _HEADING.match(block["text"].split("\n")[0]):
                in_ricco_section = False
        if in_ricco_section:
            out.append(block["text"])
        elif _has_kw(block["text"], keywords):
            out.extend(s for s in _SENTENCE_SPLIT.split(block["text"]) if _has_kw(s, keywords))
    return out


def accuracy_flags(text: str | None, keywords: list[str] | None = None,
                   patterns: list[dict] | None = None) -> list[dict]:
    """리꼬 문맥 안의 틀린 사실을 패턴별로 한 번씩 잡는다. [{"id", "match"}]"""
    patterns = config.ACCURACY_FLAG_PATTERNS if patterns is None else patterns
    contexts = ricco_contexts(text, keywords)
    flags: list[dict] = []
    for spec in patterns:
        rx = re.compile(spec["pattern"], re.IGNORECASE)
        neg = re.compile(spec["negation"], re.IGNORECASE) if spec.get("negation") else None
        hit = None
        for ctx in contexts:
            for m in rx.finditer(ctx):
                if neg and neg.search(ctx[m.end(): m.end() + 25]):
                    continue
                hit = m.group(0)
                break
            if hit:
                break
        if hit:
            flags.append({"id": spec["id"], "match": hit.strip()})
    return flags


def _norm(name: str) -> str:
    return re.sub(r"[\s()（）\[\]'\"‘’“”·.,]", "", name).lower()


def ricco_rank(text: str | None, keywords: list[str] | None = None) -> dict:
    """답변에서 리꼬가 몇 번째로 등장한 가게인지(첫 등장 순서 기준).

    rank = 리꼬 첫 언급 위치보다 앞에 나온 "다른 가게 이름" 수 + 1.
    가게 이름 후보 = 목록 헤더(### 1. 가게명 / - **가게명** / **가게명**: …) +
    본문의 가게처럼 생긴 굵은 글씨·따옴표 이름.
      method="list"   : 리꼬 첫 언급이 목록 헤더 자체(순번이 비교적 정확)
      method="approx" : 리꼬가 본문 문장에서 처음 나옴(쉼표 나열 등은 못 세므로 근사)
    리꼬 미언급이면 rank=None. listed = 답변 속 가게 헤더 수.
    """
    keywords = keywords or DEFAULT_KEYWORDS
    if not text:
        return {"rank": None, "method": None, "listed": 0}
    clean = strip_urls(text)
    blocks = _blocks(clean)
    store_headers: list[tuple[int, str]] = []
    seen: set[str] = set()
    for block in blocks:
        h = block["header"]
        if _is_store_header(h, keywords):
            key = _norm(h)
            if key and key not in seen:
                seen.add(key)
                store_headers.append((block["pos"], h))

    low = clean.lower()
    positions = [low.find(k.lower()) for k in keywords if k.lower() in low]
    if not positions:
        return {"rank": None, "method": None, "listed": len(store_headers)}
    first = min(positions)

    before = {_norm(n) for p, n in store_headers if p < first and not _has_kw(n, keywords)}
    # 목록 헤더가 있으면 그것만 센다. 본문 굵은 글씨·따옴표는 메뉴명('핑크 트러플 피자')도
    # 잡아 순위를 부풀린다 — 헤더가 하나도 없는 산문형 답변에서만 근사 후보로 쓴다.
    inline_scope = "" if store_headers else clean[:first]
    for m in _INLINE_NAME.finditer(inline_scope):
        cand = (m.group(1) or m.group(2) or "").strip()
        cand = cand.rstrip(":：").strip()
        if cand and _STOREISH.search(cand) and not _has_kw(cand, keywords) \
                and _is_store_header(cand, keywords):
            before.add(_norm(cand))
    before.discard("")

    method = "approx"
    for block in blocks:
        if block["pos"] <= first < block["pos"] + len(block["text"]) + 1:
            first_line_end = block["pos"] + len(block["text"].split("\n")[0])
            if block["header"] and _has_kw(block["header"], keywords) and first <= first_line_end:
                method = "list"
            break
    return {"rank": len(before) + 1, "method": method, "listed": len(store_headers)}


_NC_NEGATION = re.compile(
    r"아니|않|아닌|없|확인되지|확인할\s*수\s*없|알\s*수\s*없|not\b|isn't|no\s+evidence"
)


def negative_control_hit(query: str, text: str | None,
                         keywords: list[str] | None = None,
                         claims: dict | None = None) -> dict:
    """역지표 판정. {"mentioned": 리꼬 언급 여부, "hit": 환각 주장 여부, "evidence": str|None}

    질문에 등록된 주장 패턴(NEGATIVE_CONTROL_CLAIMS)이 있으면 리꼬 문맥 안에서
    그 주장이 부정 없이 나와야 hit. 등록이 없으면 예전처럼 언급=hit.
    """
    claims = config.NEGATIVE_CONTROL_CLAIMS if claims is None else claims
    contexts = ricco_contexts(text, keywords)
    mentioned = bool(contexts)
    pattern = claims.get(query)
    if not mentioned:
        return {"mentioned": False, "hit": False, "evidence": None}
    if not pattern:
        return {"mentioned": True, "hit": True, "evidence": contexts[0][:200]}
    rx = re.compile(pattern, re.IGNORECASE)
    for ctx in contexts:
        for sentence in _SENTENCE_SPLIT.split(ctx):
            if rx.search(sentence) and not _NC_NEGATION.search(sentence):
                return {"mentioned": True, "hit": True, "evidence": sentence.strip()[:200]}
    return {"mentioned": True, "hit": False, "evidence": None}


def is_quota_error(platform: str, message: str | None) -> bool:
    """결제·쿼터 소진(재시도 무의미) 오류인가."""
    if not message:
        return False
    table = config.QUOTA_ERROR_PATTERNS
    for pat in list(table.get("*", [])) + list(table.get(platform, [])):
        if re.search(pat, message, re.IGNORECASE):
            return True
    return False
