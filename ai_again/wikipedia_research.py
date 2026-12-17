# -*- coding: utf-8 -*-
"""
wikipedia_research.py — ค้น Wikipedia แบบไม่ใช้ API key และเก็บสำเนาความรู้คงที่
================================================================================

- เรียก MediaWiki Action API ของ th.wikipedia.org หรือ en.wikipedia.org เท่านั้น
- ส่งเฉพาะคำถามปัจจุบันที่ผ่านตัวกรอง; ไม่ส่งประวัติแชท/โปรไฟล์/ไฟล์ของผู้ใช้
- ตรวจโดเมน/namespace/ความยาว/ความเกี่ยวข้อง/ความกำกวม และคัดหัวข้อเปลี่ยนเร็วออกก่อนเก็บ
- cache ความรู้คงที่ใน public_knowledge.json แยกจาก knowledge.json ที่พี่สอน พร้อม TTL 365 วัน
- หัวข้อเปลี่ยนเร็ว (เช่น ราคาทอง) ไม่ใช้/ไม่เก็บเป็นความรู้ถาวร

ข้อจำกัด: ไม่มีโมเดลภาษาในเครื่อง จึงเป็นการคัดผลและเก็บข้อความนำจากบทความแบบ rule-based
ไม่ใช่การตรวจข้อเท็จจริงอิสระหรือการสรุปโดย OpenAI; ต้องดูแหล่งต้นฉบับก่อนทำงานจริง
"""

from __future__ import annotations

import datetime as dt
import html
import json
import os
import re
import socket
import unicodedata
from difflib import SequenceMatcher
from typing import Callable
from urllib.error import HTTPError, URLError
from urllib.parse import quote, unquote, urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

import config as C
import storage

CACHE_NAME = "public_knowledge.json"
CACHE_VERSION = 2
MAX_CACHE_ITEMS = 300
MAX_QUERY_CHARS = 160
MAX_EXTRACT_CHARS = 1800
MAX_RESPONSE_BYTES = 256 * 1024
MAX_SEARCH_RESULTS = 5
REQUEST_TIMEOUT_SECONDS = 5
MIN_EXTRACT_CHARS = 60
MIN_RELEVANCE = 0.30
MIN_ENGLISH_TERM_COVERAGE = 0.60
# Only rule-reviewed, non-volatile extracts are cached. Recheck evergreen copies yearly.
EVERGREEN_TTL_DAYS = 365
MIN_CACHE_SIMILARITY = 0.82
CACHE_AMBIGUITY_GAP = 0.08
USER_AGENT = "RCMB/2.0.0 (public Wikipedia lookup; https://github.com/sirisakboy/sirisakboy)"

_UNSAFE_BIDI = frozenset("\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069\u200b\u200e\u200f")
_VOLATILE_MARKERS = (
    "ราคา", "ราคาทอง", "ราคาทองคำ", "ทองคำวันนี้", "ทองวันนี้", "gold price", "price of gold", "gold rate", "price",
    "ราคาหุ้น", "หุ้นวันนี้", "stock price", "share price", "ราคาน้ำมัน", "oil price", "price of oil",
    "ราคาน้ำมันโลก", "ค่าเงินบาท", "อัตราแลกเปลี่ยน", "exchange rate", "currency rate", "cost",
    "ราคาสด", "ราคาปัจจุบัน", "ราคาตลาด", "live price", "market price",
    "สภาพอากาศ", "พยากรณ์อากาศ", "weather", "forecast",
)
_TIME_SENSITIVE_MARKERS = (
    "วันนี้", "พรุ่งนี้", "เมื่อวาน", "ตอนนี้", "ปัจจุบัน", "ล่าสุด", "รายวัน",
    "today", "tomorrow", "yesterday", "right now", "currently", "now", "latest", "live", "real time", "realtime",
    "current events", "current situation", "current affairs", "current status", "current version", "current population",
)
_DYNAMIC_OFFICE_MARKERS = (
    "นายกรัฐมนตรี", "ประธานาธิบดี", "นายกเทศมนตรี", "ผู้ว่าราชการจังหวัด",
    "prime minister", "president", "mayor", "governor", "chief executive officer", "ceo",
)
_VOLATILE_TITLE_MARKERS = (
    "current events", "current situation", "current affairs", "currently", "latest", "live", "today", "this year", "as of",
    "ราคาทอง", "ราคาหุ้น", "ราคาน้ำมัน", "พยากรณ์อากาศ", "วันนี้", "ล่าสุด",
)
_HISTORICAL_QUERY_MARKERS = (
    "ประวัติ", "อดีต", "เมื่อปี", "former", "historical", "history of", "during", "before",
)
_HOWTO_MARKERS = (
    "วิธี", "ขั้นตอน", "ทำยังไง", "ทำอย่างไร", "how to", "how do", "how can", "instructions",
)
_PRIVATE_QUERY_MARKERS = (
    "รหัสผ่าน", "เบอร์โทร", "เบอร์มือถือ", "เลขบัตรประชาชน", "ที่อยู่ของผม", "ที่อยู่ของฉัน",
    "ข้อมูลส่วนตัว", "my password", "my phone number", "my address", "my email", "my name",
    "my personal", "personal data", "personal information", "where do i live", "who am i",
)
_EN_STOPWORDS = {
    "a", "an", "and", "are", "about", "as", "by", "do", "does", "for", "how", "in", "is", "it",
    "of", "on", "the", "to", "what", "which", "who", "why", "when", "where", "me", "please",
    "cause", "causes", "effect", "effects", "explain", "describe", "define", "definition", "meaning",
    "process", "processes", "use", "uses", "used", "called",
}


class WikipediaError(RuntimeError):
    """ความผิดพลาดจาก API ที่แสดงได้โดยไม่เผย URL/query หรือข้อมูลส่วนตัว"""


def _has_marker(text: str, marker: str) -> bool:
    """Match Thai text by substring; require token boundaries for English to avoid e.g. now/snow."""
    if any(0x0E00 <= ord(char) <= 0x0E7F for char in marker):
        return marker in text
    escaped = re.escape(marker)
    return re.search(rf"(?<![a-z0-9]){escaped}(?![a-z0-9])", text) is not None


def _has_any_marker(text: str, markers: tuple[str, ...]) -> bool:
    return any(_has_marker(text, marker) for marker in markers)


def sanitize_query(value: object) -> str:
    """ตัด control/bidi และยุบช่องว่าง; คำค้นยาวเกินเพดานจะถูกปฏิเสธ ไม่ตัดส่งบางส่วน"""
    raw = unicodedata.normalize("NFC", str(value or ""))
    visible = []
    for char in raw:
        category = unicodedata.category(char)
        if char in _UNSAFE_BIDI or category in ("Cc", "Cs"):
            visible.append(" ")
        else:
            visible.append(char)
    return " ".join("".join(visible).split())


def _query_is_safe(query: str) -> bool:
    if not query or len(query) > MAX_QUERY_CHARS:
        return False
    if re.search(r"[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}", query):
        return False
    if re.search(r"(?:https?://|www\.)\S+", query, re.IGNORECASE):
        return False
    # Catch phone/ID-like digit sequences even when users add spaces or punctuation.
    if re.search(r"(?:\+?\d[\s().-]*){8,}", query):
        return False
    normalized = C.normalize(query)
    if _has_any_marker(normalized, _PRIVATE_QUERY_MARKERS):
        return False
    owner_terms = (C.OWNER_NAME, C.OWNER_FULL, C.STUDIO, *getattr(C, "OWNER_ALIASES", ()))
    if any(C.normalize(term) and C.normalize(term) in normalized for term in owner_terms):
        return False
    return True


def is_safe_query(query: object) -> bool:
    """Public privacy/length guard for other read-only research providers."""
    return _query_is_safe(sanitize_query(query))


def _has_howto_intent(normalized: str) -> bool:
    return any(marker in normalized for marker in _HOWTO_MARKERS)


def requires_live_source(text: str) -> bool:
    """Identify prices/weather/current officeholders that generic news snapshots cannot answer."""
    normalized = C.normalize(text)
    if not normalized:
        return False
    if _has_any_marker(normalized, _VOLATILE_MARKERS):
        return True
    historical = _has_any_marker(normalized, _HISTORICAL_QUERY_MARKERS)
    return not historical and _has_any_marker(normalized, _DYNAMIC_OFFICE_MARKERS)


def is_volatile_query(text: str) -> bool:
    """จำแนกข้อมูลเปลี่ยนเร็ว; ห้ามใช้คลังเก่าตอบแทนข้อมูลสด"""
    normalized = C.normalize(text)
    if not normalized:
        return False
    if requires_live_source(text):
        return True
    if _has_any_marker(normalized, _TIME_SENSITIVE_MARKERS):
        return True
    return False


def cache_path() -> str:
    return os.path.join(C.MEMORY_DIR, CACHE_NAME)


def _new_cache() -> dict:
    return {
        "app": C.APP_NAME,
        "version": CACHE_VERSION,
        "created": C.stamp(),
        "updated": C.stamp(),
        "items": [],
    }


def _load_cache() -> dict:
    data = storage.load_json(cache_path(), _new_cache)
    if not isinstance(data, dict):
        return _new_cache()
    items = data.get("items")
    data["items"] = [item for item in items if isinstance(item, dict)][:MAX_CACHE_ITEMS] if isinstance(items, list) else []
    data["app"] = C.APP_NAME
    data["version"] = CACHE_VERSION
    return data


def _allowed_wikipedia_url(url: str, language: str, *, api: bool = False) -> bool:
    try:
        parts = urlsplit(str(url or ""))
        expected_host = f"{language}.wikipedia.org"
        expected_path = "/w/api.php" if api else "/wiki/"
        decoded_path = unquote(parts.path)
        safe_path = (
            decoded_path == expected_path
            if api
            else decoded_path.startswith(expected_path)
            and all(segment != ".." for segment in decoded_path.split("/"))
        )
        return (
            language in {"th", "en"}
            and parts.scheme.casefold() == "https"
            and (parts.hostname or "").casefold() == expected_host
            and parts.port in (None, 443)
            and not parts.username
            and not parts.password
            and not parts.fragment
            and (api or not parts.query)
            and safe_path
        )
    except (TypeError, ValueError):
        return False


class _WikipediaRedirectHandler(HTTPRedirectHandler):
    """ไม่ให้ API redirect คำค้นไปยังโดเมนอื่น"""

    def __init__(self, language: str):
        super().__init__()
        self.language = language

    def redirect_request(self, request, file_pointer, code, message, headers, new_url):
        if not _allowed_wikipedia_url(new_url, self.language, api=True):
            raise WikipediaError("redirect_rejected")
        return super().redirect_request(request, file_pointer, code, message, headers, new_url)


def _clean_external_text(value: object, limit: int) -> str:
    raw = html.unescape(str(value or ""))
    raw = re.sub(r"<[^>]{0,200}>", " ", raw)
    visible = []
    for char in raw:
        category = unicodedata.category(char)
        if char in _UNSAFE_BIDI or category in ("Cc", "Cs"):
            visible.append(" ")
        else:
            visible.append(char)
    return " ".join("".join(visible).split())[:limit]


def _language_for_query(query: str) -> str:
    return "th" if re.search(r"[\u0e00-\u0e7f]", query) else "en"


def _page_url(value: object, language: str, title: str) -> str:
    candidate = str(value or "").strip()
    if candidate:
        return candidate if _allowed_wikipedia_url(candidate, language, api=False) else ""
    if language not in {"th", "en"} or not title:
        return ""
    slug = quote(title.replace(" ", "_"), safe="()_,-")
    return f"https://{language}.wikipedia.org/wiki/{slug}"


def _decode_pages(payload: object, language: str) -> list[dict]:
    if not isinstance(payload, dict) or payload.get("error"):
        raise WikipediaError("invalid_response")
    query = payload.get("query")
    pages = query.get("pages") if isinstance(query, dict) else None
    if isinstance(pages, dict):
        pages = list(pages.values())
    if not isinstance(pages, list):
        return []

    decoded: list[dict] = []
    for page in pages[:MAX_SEARCH_RESULTS]:
        if not isinstance(page, dict) or page.get("missing"):
            continue
        try:
            namespace = int(page.get("ns", 0))
            page_id = int(page.get("pageid", 0))
        except (TypeError, ValueError):
            continue
        if namespace != 0 or page_id <= 0:
            continue
        title = _clean_external_text(page.get("title"), 200)
        extract = _clean_external_text(page.get("extract"), MAX_EXTRACT_CHARS)
        if not title or not extract:
            continue
        url = _page_url(page.get("fullurl"), language, title)
        if not url:
            continue
        revisions = page.get("revisions") if isinstance(page.get("revisions"), list) else []
        revision = revisions[0] if revisions and isinstance(revisions[0], dict) else {}
        try:
            index = int(page.get("index", len(decoded) + 1))
        except (TypeError, ValueError):
            index = len(decoded) + 1
        decoded.append({
            "pageid": page_id,
            "title": title,
            "extract": extract,
            "url": url,
            "language": language,
            "namespace": namespace,
            "index": index,
            "revision_id": str(revision.get("revid") or ""),
            "page_modified": str(revision.get("timestamp") or ""),
        })
    return sorted(decoded, key=lambda item: item["index"])


def _fetch_pages(query: str, language: str) -> list[dict]:
    """ค้นบทความและดึงข้อความนำผ่าน MediaWiki Action API แบบ read-only"""
    query = sanitize_query(query)
    if language not in {"th", "en"}:
        raise WikipediaError("unsupported_language")
    if not _query_is_safe(query):
        raise WikipediaError("unsafe_query")
    if is_volatile_query(query):
        raise WikipediaError("volatile_query")
    endpoint = f"https://{language}.wikipedia.org/w/api.php"
    params = {
        "action": "query",
        "generator": "search",
        "gsrsearch": query,
        "gsrlimit": str(MAX_SEARCH_RESULTS),
        "gsrnamespace": "0",
        "prop": "extracts|info|revisions",
        "inprop": "url",
        "explaintext": "1",
        "exchars": str(MAX_EXTRACT_CHARS),
        "rvprop": "ids|timestamp",
        "rvlimit": "1",
        "redirects": "1",
        "format": "json",
        "formatversion": "2",
        "utf8": "1",
    }
    request = Request(
        endpoint + "?" + urlencode(params),
        method="GET",
        headers={
            "Accept": "application/json",
            "User-Agent": USER_AGENT,
        },
    )
    opener = build_opener(_WikipediaRedirectHandler(language))
    try:
        with opener.open(request, timeout=REQUEST_TIMEOUT_SECONDS) as response:
            if not _allowed_wikipedia_url(response.geturl(), language, api=True):
                raise WikipediaError("redirect_rejected")
            raw = response.read(MAX_RESPONSE_BYTES + 1)
            if len(raw) > MAX_RESPONSE_BYTES:
                raise WikipediaError("response_too_large")
            try:
                payload = json.loads(raw.decode("utf-8-sig"))
            except (UnicodeDecodeError, ValueError):
                raise WikipediaError("invalid_response") from None
            return _decode_pages(payload, language)
    except WikipediaError:
        raise
    except (HTTPError, URLError, socket.timeout, TimeoutError, OSError):
        raise WikipediaError("unavailable") from None


def _match_key(text: str) -> str:
    """ลดวลีคำถามทั่วไปเพื่อให้คำถามต่างสำนวนค้นสำเนาเดิมได้โดยไม่ใช้โมเดลภาษา"""
    value = C.normalize(text)
    prefixes = (
        "ช่วยบอกหน่อยว่า", "ช่วยบอกหน่อย", "บอกหน่อยว่า", "บอกหน่อย", "ขอทราบว่า", "ขอทราบ",
        "what is the meaning of", "tell me about", "how do i", "how does", "how can i",
        "what does", "what do", "how do", "how can", "how to", "what is", "what are",
        "who is", "who are", "define", "describe", "explain", "วิธี", "ขอวิธี",
    )
    suffixes = (
        "หมายถึงอะไร", "แปลว่าอะไร", "คืออะไร", "ทำอย่างไร", "ทำยังไง", "อย่างไร", "ยังไง",
        "เท่าไหร่", "เท่าไร", "มีอะไรบ้าง", "อะไรบ้าง", "ใช่ไหม", "ไหม", "มั้ย",
        "does it mean", "what does it mean", "for me", "to do", "means", "meaning", "mean",
        "works", "work", "process", "please",
    )
    changed = True
    while value and changed:
        changed = False
        for prefix in prefixes:
            if value.startswith(prefix):
                value = value[len(prefix):].strip()
                changed = True
                break
        if changed:
            continue
        for suffix in suffixes:
            if value.endswith(suffix):
                value = value[:-len(suffix)].strip()
                changed = True
                break
    return value


def _similarity(left: str, right: str) -> float:
    a, b = C.normalize(left), C.normalize(right)
    if not a or not b:
        return 0.0
    key_a, key_b = _match_key(a), _match_key(b)
    if key_a and key_b and key_a == key_b:
        return 1.0
    compact_a, compact_b = re.sub(r"\s+", "", key_a or a), re.sub(r"\s+", "", key_b or b)
    if min(len(compact_a), len(compact_b)) >= 4 and (compact_a in compact_b or compact_b in compact_a):
        containment = min(len(compact_a), len(compact_b)) / max(len(compact_a), len(compact_b))
        if containment >= 0.45:
            return max(0.94, containment)
    ratio = max(
        SequenceMatcher(None, a, b).ratio(),
        SequenceMatcher(None, key_a, key_b).ratio() if key_a and key_b else 0.0,
    )
    grams_a = {compact_a[i:i + 2] for i in range(max(0, len(compact_a) - 1))}
    grams_b = {compact_b[i:i + 2] for i in range(max(0, len(compact_b) - 1))}
    dice = 2 * len(grams_a & grams_b) / (len(grams_a) + len(grams_b)) if grams_a and grams_b else 0.0
    english = set(re.findall(r"[a-z0-9]{2,}", key_a or a)) - _EN_STOPWORDS
    article = set(re.findall(r"[a-z0-9]{2,}", key_b or b)) - _EN_STOPWORDS
    token_overlap = len(english & article) / len(english) if english else 0.0
    return max(ratio, dice, token_overlap)


def _is_volatile_title(title: str) -> bool:
    normalized = C.normalize(title)
    return (
        requires_live_source(title)
        or _has_any_marker(normalized, _VOLATILE_TITLE_MARKERS)
    )


def _english_term_coverage(query: str, candidate: str) -> float:
    query_terms = set(re.findall(r"[a-z0-9]{2,}", _match_key(query))) - _EN_STOPWORDS
    if len(query_terms) < 2:
        return 1.0
    candidate_terms = set(re.findall(r"[a-z0-9]{2,}", C.normalize(candidate)))
    return len(query_terms & candidate_terms) / len(query_terms)


def _cache_similarity(left: str, right: str) -> float:
    """Conservative cache match: exact normalized aliases first, avoid one-word false hits."""
    a, b = _match_key(left), _match_key(right)
    if not a or not b:
        return 0.0
    if a == b:
        return 1.0
    compact_a, compact_b = re.sub(r"\s+", "", a), re.sub(r"\s+", "", b)
    if min(len(compact_a), len(compact_b)) >= 5 and (compact_a in compact_b or compact_b in compact_a):
        containment = min(len(compact_a), len(compact_b)) / max(len(compact_a), len(compact_b))
        if containment >= 0.72:
            return 0.85 + 0.12 * (containment - 0.72) / 0.28
    words_a = set(re.findall(r"[a-z0-9]{2,}", a)) - _EN_STOPWORDS
    words_b = set(re.findall(r"[a-z0-9]{2,}", b)) - _EN_STOPWORDS
    if len(words_a) == 1 and words_a != words_b:
        grams_a = {compact_a[i:i + 2] for i in range(max(0, len(compact_a) - 1))}
        grams_b = {compact_b[i:i + 2] for i in range(max(0, len(compact_b) - 1))}
        dice = 2 * len(grams_a & grams_b) / (len(grams_a) + len(grams_b)) if grams_a and grams_b else 0.0
        return max(SequenceMatcher(None, a, b).ratio(), dice)
    return _similarity(a, b)


def _review_candidate(query: str, page: dict) -> dict | None:
    title = _clean_external_text(page.get("title"), 200)
    extract = _clean_external_text(page.get("extract"), MAX_EXTRACT_CHARS)
    language = str(page.get("language") or _language_for_query(query))
    try:
        page_id = int(page.get("pageid", 0))
        namespace = int(page.get("namespace", 0))
    except (TypeError, ValueError):
        return None
    url = _page_url(page.get("url"), language, title)
    if (
        not title
        or namespace != 0
        or page_id <= 0
        or len(extract) < MIN_EXTRACT_CHARS
        or not url
        or not _allowed_wikipedia_url(url, language, api=False)
    ):
        return None
    lowered_title = C.normalize(title)
    if _has_any_marker(lowered_title, ("disambiguation", "แก้ความกำกวม", "รายการของ")):
        return None
    if _is_volatile_title(title):
        return None
    if _english_term_coverage(query, f"{title} {extract}") < MIN_ENGLISH_TERM_COVERAGE:
        return None
    relevance = _similarity(query, f"{title} {extract}")
    if relevance < MIN_RELEVANCE:
        return None
    return {
        "pageid": page_id,
        "title": title,
        "answer": extract,
        "url": url,
        "language": language,
        "revision_id": _clean_external_text(page.get("revision_id"), 64),
        "page_modified": _clean_external_text(page.get("page_modified"), 40),
        "relevance": round(relevance, 3),
        "review": "passed_source_namespace_content_relevance_and_volatility_checks",
    }


def _expires_at(retrieved_at: str | None = None) -> str:
    moment = C.parse_time(retrieved_at) if retrieved_at else None
    moment = moment or C.now()
    return (moment + dt.timedelta(days=EVERGREEN_TTL_DAYS)).replace(microsecond=0).isoformat()


def _item_expired(item: dict, now: dt.datetime | None = None) -> bool:
    """Fail closed for legacy/malformed entries that do not carry a valid expiry."""
    expiry = C.parse_time(item.get("expires_at"))
    if expiry is None:
        return True
    current = now or C.now()
    return expiry <= current


def _aliases(item: dict) -> list[str]:
    values = [item.get("query", ""), item.get("topic", "")]
    aliases = item.get("aliases") if isinstance(item.get("aliases"), list) else []
    values.extend(aliases)
    normalized = [C.normalize(value) for value in values if C.normalize(value)]
    return list(dict.fromkeys(normalized))


def _find_cached(
    items: list[dict],
    query: str,
    *,
    include_expired: bool = False,
) -> dict | None:
    normalized = C.normalize(query)
    query_key = _match_key(normalized)
    if not normalized or not query_key:
        return None

    eligible = [
        item for item in items
        if item.get("freshness") == "evergreen"
        and (include_expired or not _item_expired(item))
    ]
    exact = [
        item for item in eligible
        if any(_match_key(alias) == query_key for alias in _aliases(item))
    ]
    if len(exact) == 1:
        return exact[0]
    if len(exact) > 1:
        return None

    scored: list[tuple[float, dict]] = []
    for item in eligible:
        score = max((_cache_similarity(query_key, alias) for alias in _aliases(item)), default=0.0)
        if score >= MIN_CACHE_SIMILARITY:
            scored.append((score, item))
    scored.sort(key=lambda pair: pair[0], reverse=True)
    if not scored:
        return None
    if len(scored) > 1 and scored[0][0] - scored[1][0] < CACHE_AMBIGUITY_GAP:
        return None
    return scored[0][1]


def _next_cache_id(items: list[dict]) -> str:
    highest = 0
    for item in items:
        found = re.fullmatch(r"W-(\d{4,})", str(item.get("id", "")))
        if found:
            highest = max(highest, int(found.group(1)))
    return f"W-{highest + 1:04d}"


def _store_item(cache: dict, query: str, page: dict) -> tuple[dict | None, str]:
    items = cache["items"]
    normalized = C.normalize(query)
    existing = None
    for candidate in items:
        if not isinstance(candidate, dict) or candidate.get("language") != page["language"]:
            continue
        try:
            same_page = int(candidate.get("pageid", 0) or 0) == page["pageid"]
        except (TypeError, ValueError):
            same_page = False
        if normalized in _aliases(candidate) or same_page:
            existing = candidate
            break

    retrieved_at = C.stamp()
    expires_at = _expires_at(retrieved_at)
    new_fields = {
        "topic": page["title"],
        "answer": page["answer"],
        "source": "wikipedia",
        "language": page["language"],
        "pageid": page["pageid"],
        "revision_id": page["revision_id"],
        "page_modified": page["page_modified"],
        "url": page["url"],
        "freshness": "evergreen",
        "ttl_days": EVERGREEN_TTL_DAYS,
        "expires_at": expires_at,
        "review": page["review"],
        "relevance": page["relevance"],
        "retrieved_at": retrieved_at,
        "updated": retrieved_at,
    }
    if existing:
        aliases = set(_aliases(existing))
        if normalized:
            aliases.add(normalized)
        existing.update(new_fields)
        existing["aliases"] = sorted(aliases)
        return existing, "updated"
    if len(items) >= MAX_CACHE_ITEMS:
        # Expired records can no longer be served; reclaim them before reporting a full cache.
        items[:] = [candidate for candidate in items if not _item_expired(candidate)]
    if len(items) >= MAX_CACHE_ITEMS:
        return None, "cache_full"
    item = {
        "id": _next_cache_id(items),
        "query": query,
        "aliases": [normalized],
        "created": retrieved_at,
        **new_fields,
    }
    items.append(item)
    return item, "saved"


def research(
    query: str,
    *,
    force_refresh: bool = False,
    allow_network: bool = True,
    fetcher: Callable[[str, str], list[dict]] | None = None,
) -> dict:
    """ค้น Wikipedia; เก็บเฉพาะผลคงที่และหมดอายุหลัง TTL เพื่อบังคับทบทวนแหล่งใหม่"""
    safe_query = sanitize_query(query)
    if not _query_is_safe(safe_query):
        return {"status": "unsafe_query"}
    if is_volatile_query(safe_query):
        return {"status": "volatile"}

    cache = _load_cache()
    items = cache["items"]
    cached = _find_cached(items, safe_query)
    prior_match = _find_cached(items, safe_query, include_expired=True)
    expired = prior_match if prior_match and _item_expired(prior_match) else None
    if cached and not force_refresh:
        return {"status": "cached", "item": cached}
    if not allow_network:
        if cached:
            return {"status": "refresh_disabled", "item": cached}
        if expired:
            return {"status": "expired", "expired_at": expired.get("expires_at")}
        return {"status": "offline_miss"}

    language = _language_for_query(safe_query)
    try:
        pages = fetcher(safe_query, language) if fetcher else _fetch_pages(safe_query, language)
    except WikipediaError as exc:
        if cached:
            return {"status": "stale", "item": cached, "error": str(exc)}
        if expired:
            return {"status": "expired", "expired_at": expired.get("expires_at")}
        return {"status": "unavailable", "error": str(exc)}
    except Exception:
        # ผู้ให้บริการภายนอกเป็น optional; ไม่ปล่อย exception ดิบให้ผู้ใช้หรือ CLI
        if cached:
            return {"status": "stale", "item": cached}
        if expired:
            return {"status": "expired", "expired_at": expired.get("expires_at")}
        return {"status": "unavailable"}

    if not isinstance(pages, list):
        pages = []
    pages = [raw for raw in pages[:MAX_SEARCH_RESULTS] if isinstance(raw, dict)]
    volatile_title_found = any(_is_volatile_title(_clean_external_text(raw.get("title"), 200)) for raw in pages)
    reviewed = [item for raw in pages for item in [_review_candidate(safe_query, raw)] if item is not None]
    reviewed.sort(key=lambda item: (item["relevance"], -int(item.get("pageid", 0))), reverse=True)
    if not reviewed:
        if volatile_title_found:
            return {"status": "volatile"}
        if cached:
            return {"status": "stale", "item": cached}
        if expired:
            return {"status": "expired", "expired_at": expired.get("expires_at")}
        return {"status": "not_found"}
    if len(reviewed) > 1 and reviewed[0]["pageid"] != reviewed[1]["pageid"]:
        if reviewed[0]["relevance"] - reviewed[1]["relevance"] < 0.035:
            return {"status": "ambiguous", "candidates": reviewed[:3]}

    page = reviewed[0]
    item, save_status = _store_item(cache, safe_query, page)
    if item is None:
        return {"status": "not_saved", "page": page}
    cache["updated"] = C.stamp()
    cache["version"] = CACHE_VERSION
    try:
        storage.save_json(cache_path(), cache)
    except storage.StorageError:
        return {"status": "not_saved", "page": page, "error": "storage_error"}
    return {"status": save_status, "item": item}


def cache_status() -> dict:
    cache = _load_cache()
    items = [item for item in cache["items"] if item.get("freshness") == "evergreen"]
    expired = sum(1 for item in items if _item_expired(item))
    return {
        "count": len(items) - expired,
        "expired_count": expired,
        "path": cache_path(),
        "last_updated": cache.get("updated"),
    }


def format_result(result: dict, query: str = "", *, compact: bool = False) -> str:
    """แสดงข้อความนำและ citation; ไม่อ้างว่าเป็นการสรุปหรือ fact-check โดย LLM"""
    status = str(result.get("status") or "unavailable")
    item = result.get("item")
    if isinstance(item, dict):
        prefix = {
            "saved": "🔎 พบข้อความนำจาก Wikipedia และบันทึกสำเนา offline",
            "updated": "🔄 ตรวจใหม่และอัปเดตสำเนา offline จาก Wikipedia",
            "cached": "📚 ข้อความจากสำเนา Wikipedia offline",
            "refresh_disabled": "📚 ปิดการค้นออนไลน์; ใช้สำเนา Wikipedia ที่ยังไม่หมดอายุ",
            "stale": "⚠️ รีเฟรชไม่สำเร็จ; ใช้สำเนาที่ยังไม่หมดอายุ",
        }.get(status, "📚 ข้อความจาก Wikipedia")
        retrieved = C.thai_datetime(item.get("retrieved_at"))
        expires = C.thai_datetime(item.get("expires_at"))
        excerpt = C.one_line(item.get("answer", ""), 420) if compact else str(item.get("answer", ""))
        lines = [f"{prefix}", f"หัวข้อ: {C.one_line(item.get('topic', ''), 180)}", "", excerpt]
        lines.extend([
            "",
            f"แหล่งที่มา: Wikipedia contributors · {item.get('url', '')}",
            f"ดึงสำเนา: {retrieved} · บทความแก้ไขล่าสุดตาม API: {item.get('page_modified') or 'ไม่ระบุ'} · หมดอายุสำเนา: {expires}",
            "เป็นข้อความนำจากบทความที่คัดด้วยกฎโดเมน/namespace/ความยาว/ความเกี่ยวข้อง/ข้อมูลเปลี่ยนเร็ว ไม่ใช่ LLM หรือการยืนยันข้อเท็จจริงอิสระ; เปิดต้นฉบับตรวจครับพี่",
        ])
        if _has_howto_intent(C.normalize(query or item.get("query", ""))):
            lines.append("ถ้าเป็นขั้นตอนซ่อม นี่ไม่ใช่คู่มือเฉพาะรุ่น; ตรวจคู่มือผู้ผลิตและความปลอดภัยก่อนลงมือครับพี่")
        return "\n".join(lines)

    if status == "volatile":
        return (
            "ข้อมูลนี้เปลี่ยนเร็วครับพี่ ผมจะไม่ตอบจากสำเนาเก่าหรือบันทึกเป็นความรู้ถาวร "
            "และจะไม่ใช้ Wikipedia ซึ่งไม่ใช่แหล่งข้อมูลสดอย่างราคาทอง/ราคา/สภาพอากาศ "
            "โปรดตรวจผู้ให้บริการข้อมูลปัจจุบันที่เชื่อถือได้ครับ"
        )
    if status == "unsafe_query":
        return "คำค้นอาจมีข้อมูลส่วนตัว, URL หรือยาวเกินกำหนด ผมจึงไม่ส่งไปค้น Wikipedia ครับพี่"
    if status == "ambiguous":
        lines = ["ผล Wikipedia ใกล้เคียงกันหลายบทความ ผมยังไม่บันทึกให้เอง เลือกหัวข้อที่ต้องการครับพี่:"]
        for index, candidate in enumerate(result.get("candidates", [])[:3], 1):
            lines.append(f"{index}. {candidate.get('title', '')} — {candidate.get('url', '')}")
        lines.append("พิมพ์ /วิกิ [ชื่อหัวข้อที่เลือก] เพื่อค้นอีกครั้งครับ")
        return "\n".join(lines)
    if status == "expired":
        expiry = C.thai_datetime(result.get("expired_at"))
        return f"สำเนา Wikipedia เดิมหมดอายุแล้ว ({expiry}); ผมไม่ใช้ข้อมูลนั้นตอบครับพี่ ต้องเชื่อมต่อเพื่อค้นใหม่ หรือสอน/นำเข้าแหล่งที่เชื่อถือได้"
    if status == "offline_miss":
        return "ตอนนี้ offline และยังไม่มีสำเนา Wikipedia ที่ตรงคำถามครับพี่; ต่อเน็ตเพื่อค้น หรือสอน/นำเข้าเอกสารด้วย /สอน หรือ /เรียนรู้จากไฟล์ได้ครับ"
    if status == "not_saved":
        page = result.get("page", {})
        return (
            f"พบข้อความนำจาก Wikipedia แต่เก็บสำเนา offline ไม่สำเร็จครับพี่\n"
            f"{C.one_line(page.get('title', ''), 160)}: {C.one_line(page.get('answer', ''), 420)}\n"
            f"แหล่งที่มา: {page.get('url', '')} · บทความแก้ไขล่าสุดตาม API: {page.get('page_modified') or 'ไม่ระบุ'}\n"
            "เป็นข้อความจากต้นฉบับที่ยังไม่ได้ยืนยันข้อเท็จจริงอิสระครับพี่"
        )
    if status == "not_found":
        return "ยังไม่เจอบทความ Wikipedia ที่เกี่ยวข้องพอให้บันทึกครับพี่; ถ้าเป็นวิธีทำงานเฉพาะทาง สอนด้วย /สอน หรือให้นำเข้าเอกสารอ้างอิงได้ครับ"
    if status == "stale":
        return "รีเฟรช Wikipedia ไม่สำเร็จและไม่มีสำเนาที่ยังใช้ได้ครับพี่"
    return "ตอนนี้ค้น Wikipedia ไม่สำเร็จครับพี่; ลองอีกครั้งเมื่อออนไลน์ หรือสอน/นำเข้าเอกสารที่เชื่อถือได้ครับ"
