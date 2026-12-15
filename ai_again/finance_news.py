# -*- coding: utf-8 -*-
"""
finance_news.py — อ่านและจัดหมวดข่าวการเงินจาก RSS สาธารณะ
=========================================================

หลักความเป็นส่วนตัว:
- ไม่มีการเชื่อมต่อเครือข่ายตอน import/เปิดโปรแกรม; เรียก fetch_news() เท่านั้นจึงออกเน็ต
- ดึงเฉพาะ RSS URL ที่กำหนดไว้ในโค้ด ไม่รับ URL จากผู้ใช้
- คำค้นใช้กรองในเครื่อง ไม่ต่อท้าย URL และไม่ส่ง knowledge/profile ไปกับคำขอ
- ไม่บันทึกข่าวลง JSON หรือ knowledge.json โดยอัตโนมัติ

ข้อจำกัด:
- หัวข้อเป็นข้อมูลจากผู้เผยแพร่ RSS; เนื้อหาภายนอกถือเป็นข้อมูลที่ยังไม่ยืนยัน
- การจัดหมวดใช้ keyword ตรงตัว ไม่ใช่การพยากรณ์ราคาและไม่ใช่คำแนะนำลงทุน
"""

from __future__ import annotations

import email.utils
import html
import re
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from datetime import datetime, timezone
from html.parser import HTMLParser
from typing import Any, Callable


@dataclass(frozen=True)
class Feed:
    """แหล่ง RSS ที่ระบุไว้ตายตัวและอนุญาตให้ดึงได้"""

    key: str
    label: str
    url: str
    hosts: tuple[str, ...]


# ใช้ RSS สาธารณะจากแหล่งข่าว/หน่วยงานที่เลือกไว้ ไม่รับ URL จาก input
FEEDS: tuple[Feed, ...] = (
    Feed(
        key="bangkok_post_business",
        label="Bangkok Post · Business",
        url="https://www.bangkokpost.com/rss/data/business.xml",
        hosts=("www.bangkokpost.com", "bangkokpost.com"),
    ),
    Feed(
        key="bot_news",
        label="ธนาคารแห่งประเทศไทย · ข่าว",
        url="https://www.bot.or.th/App/RSSFeed/News.aspx?lang=th",
        hosts=("www.bot.or.th", "bot.or.th"),
    ),
    Feed(
        key="fed_monetary_policy",
        label="Federal Reserve · Monetary Policy",
        url="https://www.federalreserve.gov/feeds/press_monetary.xml",
        hosts=("www.federalreserve.gov", "federalreserve.gov"),
    ),
    Feed(
        key="ecb_news",
        label="European Central Bank · ข่าวและประกาศ",
        url="https://www.ecb.europa.eu/rss/pub.html",
        hosts=("www.ecb.europa.eu", "ecb.europa.eu"),
    ),
    Feed(
        key="boj_news",
        label="Bank of Japan · ข่าวและข้อมูลเศรษฐกิจ",
        url="https://www.boj.or.jp/en/rss/whatsnew.xml",
        hosts=("www.boj.or.jp", "boj.or.jp"),
    ),
)

FETCH_TIMEOUT_SECONDS = 6
MAX_FEED_BYTES = 512 * 1024
MAX_ITEMS_PER_FEED = 20
MAX_DISPLAY_ITEMS = 8
MAX_QUERY_CHARS = 120
MAX_LINK_CHARS = 2048
CACHE_TTL_SECONDS = 300
USER_AGENT = "AI-Again-Finance-RSS/1.0"

# ตัดเรื่องคริปโตออกตามขอบเขตที่ผู้ใช้ระบุ; ตรวจเฉพาะชื่อ/คำในพาดหัวและสรุป
_CRYPTO_EXCLUSION_TERMS = (
    "cryptocurrency", "cryptocurrencies", "crypto", "bitcoin", "btc", "ethereum",
    "altcoin", "altcoins", "non-fungible token", "nft", "stablecoin", "stablecoins",
    "blockchain", "decentralized finance", "decentralised finance", "dogecoin", "solana",
    "cardano", "ripple", "coinbase", "binance", "tether", "memecoin", "meme coin",
    "litecoin", "polkadot", "chainlink", "shiba inu", "คริปโต", "คริปโท", "บิตคอยน์",
    "บิทคอยน์", "อีเธอเรียม",
    "บล็อกเชน", "เหรียญคริปโต", "เหรียญดิจิทัล", "สินทรัพย์ดิจิทัล", "digital asset",
    "digital assets",
)

# จับเฉพาะหัวข้อข่าวเพื่อให้คนอ่านต่อ ไม่ใช้แทนการวิเคราะห์ความเสี่ยง
_THEME_RULES: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("ดอกเบี้ย/ธนาคารกลาง", (
        "ดอกเบี้ย", "อัตราดอกเบี้ย", "กนง", "monetary policy", "policy rate",
        "interest rate", "rate cut", "rate hike", "federal reserve", "central bank",
    )),
    ("เงินเฟ้อ/ราคา", (
        "เงินเฟ้อ", "ดัชนีราคาผู้บริโภค", "cpi", "inflation", "consumer prices",
        "ค่าครองชีพ", "ราคาสินค้า",
    )),
    ("เงินบาท/อัตราแลกเปลี่ยน", (
        "เงินบาท", "ค่าเงินบาท", "อัตราแลกเปลี่ยน", "ค่าเงิน", "baht", "fx rate",
        "exchange rate", "currency",
    )),
    ("พลังงาน/น้ำมัน", (
        "น้ำมัน", "น้ำมันดิบ", "พลังงาน", "ราคาน้ำมัน", "oil price", "crude oil",
        "energy prices", "natural gas",
    )),
    ("ธนาคาร/สินเชื่อ", (
        "ธนาคารพาณิชย์", "สินเชื่อ", "หนี้ครัวเรือน", "เงินฝาก", "bank lending",
        "credit", "banking sector", "non-performing loan",
    )),
    ("ตลาดทุน/ผลประกอบการ", (
        "ตลาดหุ้น", "ตลาดหลักทรัพย์", "ตลาดทุน", "ผลประกอบการ", "กำไรสุทธิ",
        "set index", "stock market", "earnings", "quarterly results",
    )),
    ("เศรษฐกิจ/การค้า", (
        "เศรษฐกิจ", "จีดีพี", "การส่งออก", "นำเข้า", "การค้า", "เศรษฐกิจโลก",
        "economic growth", "gdp", "exports", "trade",
    )),
)

_THEME_WATCH: dict[str, str] = {
    "ดอกเบี้ย/ธนาคารกลาง": "ติดตามถ้อยแถลงและตัวเลขประกอบ ข่าวชิ้นเดียวไม่พอใช้สรุปทิศทางราคา",
    "เงินเฟ้อ/ราคา": "ติดตามชุดข้อมูลราคา ค่าจ้าง และการตอบสนองด้านนโยบายจากแหล่งต้นฉบับ",
    "เงินบาท/อัตราแลกเปลี่ยน": "ติดตามค่าเงินและผลต่อผู้นำเข้า/ผู้ส่งออก โดยไม่อนุมานทิศทางจากพาดหัวอย่างเดียว",
    "พลังงาน/น้ำมัน": "ติดตามราคาพลังงานและต้นทุนขนส่ง/การผลิตที่เกี่ยวข้อง",
    "ธนาคาร/สินเชื่อ": "ตรวจรายละเอียดสินเชื่อ เงินฝาก และคุณภาพสินทรัพย์ในประกาศฉบับเต็ม",
    "ตลาดทุน/ผลประกอบการ": "ตรวจงบหรือประกาศบริษัทฉบับเต็มก่อนสรุปผลต่อหลักทรัพย์",
    "เศรษฐกิจ/การค้า": "ติดตามตัวเลขเศรษฐกิจและการค้าที่เผยแพร่ตามมาเพื่อยืนยันภาพรวม",
}

_CACHE_AT = 0.0
_CACHE_ARTICLES: list[dict[str, Any]] = []
_CACHE_ISSUES: list[dict[str, str]] = []


class NewsFetchError(RuntimeError):
    """ข้อผิดพลาดเครือข่าย/ฟีดที่แสดงให้ผู้ใช้ได้โดยไม่เผยข้อมูลส่วนตัว"""


class _TextOnly(HTMLParser):
    """ตัด markup จาก description โดยไม่โหลดเนื้อหาเพิ่มเติม"""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self._skip_depth = 0

    def handle_starttag(self, tag: str, attrs) -> None:
        if tag.lower() in ("script", "style"):
            self._skip_depth += 1
        elif tag.lower() in ("p", "br", "div", "li") and self._skip_depth == 0:
            self.parts.append(" ")

    def handle_endtag(self, tag: str) -> None:
        if tag.lower() in ("script", "style") and self._skip_depth:
            self._skip_depth -= 1
        elif tag.lower() in ("p", "br", "div", "li") and self._skip_depth == 0:
            self.parts.append(" ")

    def handle_data(self, data: str) -> None:
        if self._skip_depth == 0:
            self.parts.append(data)


def _clean_text(value: Any, limit: int = 600) -> str:
    """แปลง HTML เป็นข้อความและจำกัดความยาวจาก RSS ภายนอก"""
    parser = _TextOnly()
    try:
        parser.feed(str(value or ""))
        raw = " ".join(parser.parts)
    except (ValueError, AssertionError):
        raw = str(value or "")
    unescaped = html.unescape(raw)
    unsafe_bidi = {"\u202a", "\u202b", "\u202c", "\u202d", "\u202e", "\u2066", "\u2067", "\u2068", "\u2069", "\u200b"}
    visible = "".join(
        " " if unicodedata.category(char) in ("Cc", "Cs") else char
        for char in unescaped
        if char not in unsafe_bidi
    )
    clean = " ".join(visible.split())
    return clean[:limit]


def normalize_text(value: Any) -> str:
    """ปรับข้อความสำหรับกรอง/จัดหมวดในเครื่องเท่านั้น"""
    return " ".join(unicodedata.normalize("NFC", str(value or "")).casefold().split())


def sanitize_query(value: Any) -> str:
    """ยุบช่องว่างและตัด control/bidi ก่อนแสดงหรือกรองคำค้นในเครื่อง"""
    unsafe_bidi = {"\u202a", "\u202b", "\u202c", "\u202d", "\u202e", "\u2066", "\u2067", "\u2068", "\u2069", "\u200b"}
    visible = "".join(
        " " if unicodedata.category(char) in ("Cc", "Cs") else char
        for char in str(value or "")
        if char not in unsafe_bidi
    )
    return " ".join(visible.split())[:MAX_QUERY_CHARS]


def _contains_crypto(value: str) -> bool:
    """ตรวจคำเกี่ยวกับคริปโตในหัวข้อ/สรุป โดยไม่จับตัวย่อเป็นส่วนหนึ่งของคำอื่น"""
    text = normalize_text(value)
    boundary_terms = ("btc", "nft", "nfts", "defi", "web3", "xrp", "usdt", "usdc")
    if re.search(r"(?<![a-z0-9])(?:btc|nft|nfts|defi|web3|xrp|usdt|usdc)(?![a-z0-9])", text):
        return True
    return any(term not in boundary_terms and term in text for term in _CRYPTO_EXCLUSION_TERMS)


def _local_name(tag: str) -> str:
    return tag.rsplit("}", 1)[-1].split(":")[-1].casefold()


def _find_text(node: ET.Element, names: tuple[str, ...], limit: int = 600) -> str:
    for child in node.iter():
        if _local_name(child.tag) in names:
            text = "".join(child.itertext())
            if text.strip():
                return _clean_text(text, limit)
    return ""


def _entry_link(node: ET.Element, feed: Feed) -> str:
    raw_link = ""
    for child in node.iter():
        if _local_name(child.tag) != "link":
            continue
        rel = str(child.attrib.get("rel") or "alternate").casefold()
        if rel not in ("alternate", "" ):
            continue
        raw_link = str(child.attrib.get("href") or "".join(child.itertext()) or "").strip()
        if raw_link:
            break
    # RSS item อาจใช้ guid เป็นลิงก์ถ้าไม่ได้แยก <link> มาให้
    if not raw_link:
        for child in node.iter():
            if _local_name(child.tag) != "guid":
                continue
            is_permalink = next(
                (value for key, value in child.attrib.items() if _local_name(key) == "ispermalink"),
                "true",
            )
            if str(is_permalink).casefold() != "false":
                raw_link = "".join(child.itertext()).strip()
                if raw_link:
                    break
    if not raw_link or len(raw_link) > MAX_LINK_CHARS:
        return ""
    absolute = urllib.parse.urljoin(feed.url, raw_link)
    try:
        parsed = urllib.parse.urlsplit(absolute)
        host = (parsed.hostname or "").casefold().rstrip(".")
        # บางหน่วยงาน (เช่น BOJ) ยังระบุลิงก์บทความเป็น HTTP ใน RSS;
        # อัปเกรดเป็น HTTPS เฉพาะโดเมนต้นทางที่อยู่ใน allowlist เท่านั้น.
        if parsed.scheme.casefold() == "http" and host in {value.casefold() for value in feed.hosts} and parsed.port in (None, 80):
            absolute = urllib.parse.urlunsplit(("https", host, parsed.path, parsed.query, parsed.fragment))
    except ValueError:
        return ""
    if len(absolute) > MAX_LINK_CHARS or not _is_allowed_https_url(absolute, feed.hosts):
        return ""
    return absolute


def _is_allowed_https_url(url: str, hosts: tuple[str, ...]) -> bool:
    try:
        parsed = urllib.parse.urlsplit(url)
        host = (parsed.hostname or "").casefold().rstrip(".")
        return (
            parsed.scheme.casefold() == "https"
            and host in {value.casefold() for value in hosts}
            and parsed.username is None
            and parsed.password is None
            and parsed.port in (None, 443)
        )
    except ValueError:
        return False


class _SafeRedirectHandler(urllib.request.HTTPRedirectHandler):
    """RSS request redirects must remain HTTPS and on the source's host allowlist."""

    def __init__(self, hosts: tuple[str, ...]) -> None:
        super().__init__()
        self.hosts = hosts

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not _is_allowed_https_url(newurl, self.hosts):
            raise NewsFetchError("RSS เปลี่ยนเส้นทางออกนอกโดเมนที่อนุญาต")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _fetch_feed(feed: Feed) -> bytes:
    """ดึง RSS ผ่าน HTTPS จากโดเมนที่กำหนดไว้เท่านั้น"""
    if not _is_allowed_https_url(feed.url, feed.hosts):
        raise NewsFetchError("URL ฟีดไม่อยู่ในรายการที่อนุญาต")
    request = urllib.request.Request(
        feed.url,
        headers={
            "User-Agent": USER_AGENT,
            "Accept": "application/rss+xml, application/atom+xml, application/xml, text/xml;q=0.9",
        },
        method="GET",
    )
    opener = urllib.request.build_opener(_SafeRedirectHandler(feed.hosts))
    try:
        with opener.open(request, timeout=FETCH_TIMEOUT_SECONDS) as response:
            final_url = response.geturl()
            if not _is_allowed_https_url(final_url, feed.hosts):
                raise NewsFetchError("ปลายทาง RSS ไม่อยู่ในรายการที่อนุญาต")
            length = response.headers.get("Content-Length")
            if length:
                try:
                    if int(length) > MAX_FEED_BYTES:
                        raise NewsFetchError("RSS ใหญ่เกินขนาดที่กำหนด")
                except ValueError:
                    pass
            data = response.read(MAX_FEED_BYTES + 1)
    except NewsFetchError:
        raise
    except (OSError, urllib.error.URLError, TimeoutError) as exc:
        raise NewsFetchError(type(exc).__name__) from exc
    if len(data) > MAX_FEED_BYTES:
        raise NewsFetchError("RSS ใหญ่เกินขนาดที่กำหนด")
    return data


def _parse_date(raw: str) -> tuple[str, float]:
    text = str(raw or "").strip()
    if not text:
        return "", 0.0
    parsed: datetime | None = None
    try:
        parsed = email.utils.parsedate_to_datetime(text)
    except (TypeError, ValueError, OverflowError):
        pass
    if parsed is None:
        try:
            parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
        except (TypeError, ValueError, OverflowError):
            return text[:80], 0.0
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    parsed = parsed.astimezone(timezone.utc)
    return parsed.strftime("%Y-%m-%d %H:%M UTC"), parsed.timestamp()


def parse_feed(data: bytes, feed: Feed) -> list[dict[str, Any]]:
    """อ่าน RSS/Atom ด้วย XML parser ใน standard library"""
    if len(data) > MAX_FEED_BYTES:
        raise NewsFetchError("RSS ใหญ่เกินขนาดที่กำหนด")
    # ฟีดเป็น input ภายนอก; ไม่อนุญาต DTD/entity declaration ที่ไม่จำเป็นต่อ RSS
    # ลบ NUL ในสำเนาตรวจเพื่อจับ declaration ที่ถูกเข้ารหัส UTF-16/32 ด้วย
    declaration_probe = data.replace(b"\x00", b"")
    if re.search(rb"<!\s*(?:DOCTYPE|ENTITY)\b", declaration_probe, flags=re.IGNORECASE):
        raise NewsFetchError("RSS/XML มี DTD หรือ entity ที่ไม่อนุญาต")
    try:
        root = ET.fromstring(data)
    except ET.ParseError as exc:
        raise NewsFetchError("รูปแบบ RSS/XML ไม่ถูกต้อง") from exc

    nodes = [node for node in root.iter() if _local_name(node.tag) in ("item", "entry")]
    articles: list[dict[str, Any]] = []
    seen: set[str] = set()
    for node in nodes:
        title = _find_text(node, ("title",), 240)
        if not title:
            continue
        link = _entry_link(node, feed)
        if not link:
            continue
        published_raw = _find_text(node, ("pubdate", "published", "updated", "date"), 100)
        published, timestamp = _parse_date(published_raw)
        summary = _find_text(node, ("description", "summary", "encoded", "content"), 700)
        categories = []
        for child in node.iter():
            if _local_name(child.tag) == "category":
                value = _clean_text(child.attrib.get("term") or "".join(child.itertext()), 100)
                if value and value not in categories:
                    categories.append(value)
        if _contains_crypto(" ".join((title, summary, " ".join(categories), link))):
            continue
        identity = link
        if identity in seen:
            continue
        seen.add(identity)
        articles.append({
            "source": feed.label,
            "feed_id": feed.key,
            "title": title,
            "summary": summary,
            "published": published or published_raw[:80],
            "timestamp": timestamp,
            "url": link,
            "categories": categories[:8],
        })
        if len(articles) >= MAX_ITEMS_PER_FEED:
            break
    return articles


def _theme_matches(article: dict[str, Any]) -> list[dict[str, Any]]:
    haystack = normalize_text(" ".join((article.get("title", ""), article.get("summary", ""))))
    matches: list[dict[str, Any]] = []
    for label, keywords in _THEME_RULES:
        found = [word for word in keywords if normalize_text(word) in haystack]
        if found:
            matches.append({"label": label, "evidence": found[:4]})
    return matches


def analyze_articles(articles: list[dict[str, Any]]) -> dict[str, Any]:
    """สรุปหมวดจาก keyword พร้อมหลักฐานที่พบ; ไม่ทำนายราคา/ให้คำแนะนำลงทุน"""
    counts: dict[str, int] = {}
    analyzed: list[dict[str, Any]] = []
    for raw in articles:
        item = dict(raw)
        themes = _theme_matches(item)
        item["themes"] = themes
        if not themes:
            item["themes"] = [{"label": "ยังไม่จัดหมวด", "evidence": []}]
        for theme in themes:
            counts[theme["label"]] = counts.get(theme["label"], 0) + 1
        analyzed.append(item)
    theme_summary = [
        {"label": label, "count": count, "watch": _THEME_WATCH.get(label, "ตรวจแหล่งต้นฉบับก่อนสรุป")}
        for label, count in sorted(counts.items(), key=lambda pair: (-pair[1], pair[0]))
    ]
    return {"articles": analyzed, "themes": theme_summary}


def _filter_query(articles: list[dict[str, Any]], query: str) -> list[dict[str, Any]]:
    """กรองในเครื่องเท่านั้น ไม่ใส่ query ลงใน URL หรือ HTTP header"""
    clean = sanitize_query(query)
    if not clean:
        return list(articles)
    tokens = [normalize_text(token) for token in clean.split() if token]
    selected = []
    for item in articles:
        haystack = normalize_text(" ".join((item.get("title", ""), item.get("summary", ""), " ".join(item.get("categories", [])))))
        if all(token in haystack for token in tokens):
            selected.append(item)
    return selected


def fetch_news(
    query: str = "",
    *,
    fetcher: Callable[[Feed], bytes] | None = None,
    force_refresh: bool = False,
    now: float | None = None,
) -> dict[str, Any]:
    """ดึงฟีดเมื่อถูกเรียกอย่างชัดเจน แล้วกรองคำค้นในเครื่อง"""
    global _CACHE_AT, _CACHE_ARTICLES, _CACHE_ISSUES
    current = time.monotonic() if now is None else float(now)
    from_network = fetcher is not None or force_refresh or not _CACHE_AT or current - _CACHE_AT >= CACHE_TTL_SECONDS

    if from_network:
        collected: list[dict[str, Any]] = []
        issues: list[dict[str, str]] = []
        get_bytes = fetcher or _fetch_feed
        for feed in FEEDS:
            try:
                collected.extend(parse_feed(get_bytes(feed), feed))
            except Exception as exc:  # ฟีดภายนอกอาจผิดรูปแบบหรือเน็ตล่ม
                issues.append({"source": feed.label, "error": str(exc)[:120] or type(exc).__name__})
        collected.sort(key=lambda item: float(item.get("timestamp") or 0.0), reverse=True)
        if fetcher is None:
            _CACHE_AT = current
            _CACHE_ARTICLES = collected
            _CACHE_ISSUES = issues
        raw_articles = collected
        raw_issues = issues
    else:
        raw_articles = list(_CACHE_ARTICLES)
        raw_issues = list(_CACHE_ISSUES)

    filtered = _filter_query(raw_articles, query)
    analyzed = analyze_articles(filtered[:MAX_DISPLAY_ITEMS])
    return {
        "ok": bool(raw_articles) or not raw_issues,
        "query": sanitize_query(query),
        "from_cache": not from_network,
        "fetched_count": len(raw_articles),
        "matched_count": len(filtered),
        "shown_count": len(analyzed["articles"]),
        "articles": analyzed["articles"],
        "themes": analyzed["themes"],
        "issues": raw_issues,
        "feeds": [feed.label for feed in FEEDS],
    }


def clear_cache() -> None:
    """ล้าง cache ในหน่วยความจำสำหรับการทดสอบ/รีเฟรช"""
    global _CACHE_AT, _CACHE_ARTICLES, _CACHE_ISSUES
    _CACHE_AT = 0.0
    _CACHE_ARTICLES = []
    _CACHE_ISSUES = []
