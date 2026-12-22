# -*- coding: utf-8 -*-
"""Keyless public web search for an explicitly opted-in Public AI workflow.

DuckDuckGo's public HTML results are tried first, followed by Bing's public RSS
search feed if DuckDuckGo is blocked or has no usable results. These interfaces
are best-effort, not credentialed/stable APIs; no result pages are fetched here.
Search snippets are untrusted public data and are never saved to owner knowledge.
"""

from __future__ import annotations

import html
import ipaddress
import re
import socket
import unicodedata
import xml.etree.ElementTree as ET
from html.parser import HTMLParser
from typing import Callable
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlencode, urljoin, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

import config as C
import wikipedia_research as wiki_policy

DUCK_SEARCH_URL = "https://html.duckduckgo.com/html/"
BING_SEARCH_URL = "https://www.bing.com/search"
DUCK_HOSTS = frozenset({"html.duckduckgo.com", "duckduckgo.com", "www.duckduckgo.com"})
BING_HOSTS = frozenset({"bing.com", "www.bing.com"})
MAX_RESULTS = 5
MAX_QUERY_CHARS = wiki_policy.MAX_QUERY_CHARS
MAX_TITLE_CHARS = 180
MAX_SNIPPET_CHARS = 700
MAX_URL_CHARS = 2048
MAX_RESPONSE_BYTES = 512 * 1024
REQUEST_TIMEOUT_SECONDS = 8
USER_AGENT = "RCMB/2.0.0 (opt-in keyless public search; no API key)"
PROVIDER_LABELS = {"duckduckgo": "DuckDuckGo", "bing": "Bing RSS"}
_LOCAL_HOST_SUFFIXES = (".localhost", ".local", ".internal", ".home", ".lan", ".test", ".invalid", ".example")
_UNSAFE_BIDI = frozenset("\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069\u200b\u200e\u200f")


class PublicSearchError(RuntimeError):
    """Safe provider failure code; never includes the query, URL, or response body."""

    def __init__(self, code: str = "unavailable"):
        self.code = code if code in {
            "redirect_rejected", "response_too_large", "invalid_response", "timeout", "unavailable",
        } else "unavailable"
        super().__init__(self.code)


def _provider_hosts(provider: str) -> frozenset[str]:
    return DUCK_HOSTS if provider == "duckduckgo" else BING_HOSTS if provider == "bing" else frozenset()


def _allowed_provider_url(url: str, provider: str) -> bool:
    try:
        parts = urlsplit(str(url or ""))
        host = (parts.hostname or "").casefold()
        if (
            provider not in PROVIDER_LABELS
            or parts.scheme.casefold() != "https"
            or host not in _provider_hosts(provider)
            or parts.port not in (None, 443)
            or parts.username
            or parts.password
            or parts.fragment
        ):
            return False
        allowed_paths = {"/html", "/html/"} if provider == "duckduckgo" else {"/search"}
        return parts.path in allowed_paths
    except (TypeError, ValueError):
        return False


class _ProviderRedirectHandler(HTTPRedirectHandler):
    """Search endpoints may redirect only within their own fixed HTTPS host set."""

    def __init__(self, provider: str):
        super().__init__()
        self.provider = provider

    def redirect_request(self, request, file_pointer, code, message, headers, new_url):
        if not _allowed_provider_url(new_url, self.provider):
            raise PublicSearchError("redirect_rejected")
        return super().redirect_request(request, file_pointer, code, message, headers, new_url)


def _request_bytes(provider: str, query: str) -> tuple[bytes, str]:
    if provider == "duckduckgo":
        url = DUCK_SEARCH_URL + "?" + urlencode({"q": query})
        accept = "text/html,application/xhtml+xml"
    elif provider == "bing":
        url = BING_SEARCH_URL + "?" + urlencode({"q": query, "format": "rss"})
        accept = "application/rss+xml,application/xml,text/xml;q=0.9"
    else:
        raise PublicSearchError("unavailable")
    if not _allowed_provider_url(url, provider):
        raise PublicSearchError("redirect_rejected")
    request = Request(url, method="GET", headers={
        "Accept": accept,
        "Accept-Encoding": "identity",
        "User-Agent": USER_AGENT,
    })
    opener = build_opener(_ProviderRedirectHandler(provider))
    try:
        with opener.open(request, timeout=REQUEST_TIMEOUT_SECONDS) as response:
            final_url = response.geturl()
            if not _allowed_provider_url(final_url, provider):
                raise PublicSearchError("redirect_rejected")
            content_type = response.headers.get("Content-Type", "").split(";", 1)[0].strip().casefold()
            if provider == "duckduckgo" and content_type not in {"text/html", "application/xhtml+xml"}:
                raise PublicSearchError("invalid_response")
            if provider == "bing" and content_type not in {
                "application/rss+xml", "application/xml", "text/xml", "text/html",
            }:
                raise PublicSearchError("invalid_response")
            raw = response.read(MAX_RESPONSE_BYTES + 1)
            if len(raw) > MAX_RESPONSE_BYTES:
                raise PublicSearchError("response_too_large")
            return raw, content_type
    except PublicSearchError:
        raise
    except HTTPError:
        raise PublicSearchError("unavailable") from None
    except (socket.timeout, TimeoutError):
        raise PublicSearchError("timeout") from None
    except (URLError, OSError):
        raise PublicSearchError("unavailable") from None


def _clean_text(value: object, limit: int) -> str:
    raw = html.unescape(str(value or ""))
    raw = re.sub(r"<[^>]{0,500}>", " ", raw)
    visible: list[str] = []
    for char in raw:
        category = unicodedata.category(char)
        if char in _UNSAFE_BIDI or category.startswith("C"):
            visible.append(" ")
        else:
            visible.append(char)
    return " ".join("".join(visible).split())[:limit].strip()


def _safe_result_url(value: object) -> str:
    candidate = html.unescape(str(value or "")).strip()
    if not candidate or len(candidate) > MAX_URL_CHARS:
        return ""
    if any(char.isspace() or unicodedata.category(char).startswith("C") or char in _UNSAFE_BIDI for char in candidate):
        return ""
    try:
        parts = urlsplit(candidate)
        host = (parts.hostname or "").rstrip(".").casefold()
        if (
            parts.scheme.casefold() != "https"
            or not host
            or parts.port not in (None, 443)
            or parts.username
            or parts.password
            or host == "localhost"
            or host.endswith(_LOCAL_HOST_SUFFIXES)
        ):
            return ""
        try:
            address = ipaddress.ip_address(host)
        except ValueError:
            address = None
        if address is not None and not address.is_global:
            return ""
    except (TypeError, ValueError):
        return ""
    return candidate


def _duck_target_url(value: object) -> str:
    href = str(value or "").strip()
    if not href:
        return ""
    try:
        resolved = urljoin(DUCK_SEARCH_URL, href)
        parts = urlsplit(resolved)
    except ValueError:
        return ""
    if (parts.hostname or "").casefold() in DUCK_HOSTS and parts.path.rstrip("/") == "/l":
        params = parse_qs(parts.query, keep_blank_values=False)
        targets = params.get("uddg") or params.get("u") or []
        if not targets:
            return ""
        return _safe_result_url(targets[0])
    return _safe_result_url(resolved)


class _DuckDuckGoParser(HTMLParser):
    """Extract only visible result title/snippet text and the result link."""

    _VOID_TAGS = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "param", "source", "track", "wbr"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.results: list[dict] = []
        self.current: dict | None = None
        self.capture: str | None = None
        self.capture_root = ""
        self.capture_depth = 0
        self.capture_parts: list[str] = []

    def _begin_capture(self, kind: str, tag: str) -> None:
        self.capture = kind
        self.capture_root = tag
        self.capture_depth = 1
        self.capture_parts = []

    def handle_starttag(self, tag: str, attrs):
        tag = tag.casefold()
        attr_map = {str(key).casefold(): str(value or "") for key, value in attrs if key}
        classes = set(attr_map.get("class", "").split())
        if self.capture:
            if tag not in self._VOID_TAGS:
                self.capture_depth += 1
            return
        if tag == "a" and "result__a" in classes:
            self.current = {"title": "", "snippet": "", "url": _duck_target_url(attr_map.get("href"))}
            self._begin_capture("title", tag)
        elif self.current is not None and "result__snippet" in classes:
            self._begin_capture("snippet", tag)

    def handle_startendtag(self, tag: str, attrs):
        self.handle_starttag(tag, attrs)
        if tag.casefold() not in self._VOID_TAGS:
            self.handle_endtag(tag)

    def handle_endtag(self, tag: str):
        if not self.capture or tag.casefold() in self._VOID_TAGS:
            return
        self.capture_depth -= 1
        if self.capture_depth > 0:
            return
        value = _clean_text("".join(self.capture_parts), MAX_SNIPPET_CHARS if self.capture == "snippet" else MAX_TITLE_CHARS)
        if self.current is not None:
            self.current[self.capture] = value
        finished_kind = self.capture
        self.capture = None
        self.capture_root = ""
        self.capture_depth = 0
        self.capture_parts = []
        if finished_kind == "snippet" and self.current is not None:
            self.results.append(self.current)
            self.current = None

    def handle_data(self, data: str):
        if self.capture and len(self.capture_parts) < 200:
            self.capture_parts.append(str(data))


def _parse_duckduckgo_html(raw: bytes | str) -> list[dict]:
    if isinstance(raw, bytes):
        try:
            text = raw.decode("utf-8-sig", errors="replace")
        except (TypeError, ValueError):
            raise PublicSearchError("invalid_response") from None
    elif isinstance(raw, str):
        text = raw
    else:
        raise PublicSearchError("invalid_response")
    parser = _DuckDuckGoParser()
    try:
        parser.feed(text[:MAX_RESPONSE_BYTES])
        parser.close()
    except Exception:
        raise PublicSearchError("invalid_response") from None
    return parser.results


def _local_name(tag: str) -> str:
    return str(tag).rsplit("}", 1)[-1].casefold()


def _parse_bing_rss(raw: bytes | str) -> list[dict]:
    if isinstance(raw, bytes):
        try:
            text = raw.decode("utf-8-sig", errors="replace")
        except (TypeError, ValueError):
            raise PublicSearchError("invalid_response") from None
    elif isinstance(raw, str):
        text = raw
    else:
        raise PublicSearchError("invalid_response")
    try:
        root = ET.fromstring(text[:MAX_RESPONSE_BYTES])
    except (ET.ParseError, ValueError):
        raise PublicSearchError("invalid_response") from None
    results = []
    for item in root.iter():
        if _local_name(item.tag) != "item":
            continue
        fields = {}
        for child in list(item):
            key = _local_name(child.tag)
            if key in {"title", "link", "description", "pubdate"}:
                fields[key] = "".join(child.itertext())
        title = _clean_text(fields.get("title"), MAX_TITLE_CHARS)
        snippet = _clean_text(fields.get("description"), MAX_SNIPPET_CHARS)
        url = _safe_result_url(fields.get("link"))
        if title and snippet and url:
            results.append({"title": title, "snippet": snippet, "url": url})
        if len(results) >= MAX_RESULTS * 2:
            break
    return results


def _fetch_duckduckgo(query: str) -> list[dict]:
    raw, _content_type = _request_bytes("duckduckgo", query)
    return _parse_duckduckgo_html(raw)


def _fetch_bing(query: str) -> list[dict]:
    raw, _content_type = _request_bytes("bing", query)
    return _parse_bing_rss(raw)


def _normalize_results(value: object, provider: str) -> list[dict]:
    if not isinstance(value, list):
        raise PublicSearchError("invalid_response")
    results: list[dict] = []
    seen: set[str] = set()
    for raw in value[:MAX_RESULTS * 2]:
        if not isinstance(raw, dict):
            continue
        title = _clean_text(raw.get("title"), MAX_TITLE_CHARS)
        snippet = _clean_text(raw.get("snippet"), MAX_SNIPPET_CHARS)
        url = _safe_result_url(raw.get("url"))
        if not title or not snippet or not url or url in seen:
            continue
        seen.add(url)
        results.append({
            "title": title,
            "snippet": snippet,
            "url": url,
            "provider": provider,
        })
        if len(results) >= MAX_RESULTS:
            break
    return results


def search(
    query: str,
    *,
    allow_network: bool = False,
    duck_fetcher: Callable[[str], object] | None = None,
    bing_fetcher: Callable[[str], object] | None = None,
) -> dict:
    """Try DuckDuckGo then Bing RSS, with no API keys, only when caller opts in."""
    safe_query = wiki_policy.sanitize_query(query)
    if not wiki_policy.is_safe_query(safe_query):
        return {"status": "unsafe_query"}
    if not allow_network:
        return {"status": "disabled", "query": safe_query}

    attempted = []
    failed = []
    providers = (
        ("duckduckgo", duck_fetcher or _fetch_duckduckgo),
        ("bing", bing_fetcher or _fetch_bing),
    )
    for provider, fetcher in providers:
        attempted.append(provider)
        try:
            results = _normalize_results(fetcher(safe_query), provider)
        except PublicSearchError:
            failed.append(provider)
            continue
        except Exception:
            failed.append(provider)
            continue
        if results:
            return {
                "status": "found",
                "query": safe_query,
                "provider": provider,
                "provider_label": PROVIDER_LABELS[provider],
                "attempted": attempted,
                "results": results,
                "fetched_at": C.stamp(),
            }
    return {
        "status": "unavailable" if failed else "not_found",
        "query": safe_query,
        "attempted": attempted,
    }


def format_result(result: object) -> str:
    """Format bounded public search snippets with citations, never as verified facts."""
    if not isinstance(result, dict):
        return "🔎 No-key web search did not return a usable response."
    status = result.get("status")
    if status != "found":
        messages = {
            "disabled": "ยังไม่ได้เปิด Public AI จึงไม่ได้ส่งคำค้นไปยัง DuckDuckGo/Bing ครับ",
            "unsafe_query": "คำค้นมีข้อมูลส่วนตัวหรือเกินขนาด จึงไม่ได้ส่งไปยัง search engine ครับ",
            "not_found": "DuckDuckGo/Bing ไม่พบผลค้นที่ใช้ได้ในครั้งนี้ครับ",
            "unavailable": "DuckDuckGo/Bing ใช้งานไม่ได้ในครั้งนี้; ยังไม่มีผลค้นที่ใช้ยืนยันครับ",
        }
        return messages.get(str(status), "ค้นเว็บแบบไม่ใช้ API key ไม่สำเร็จครับ")
    results = result.get("results") if isinstance(result.get("results"), list) else []
    provider = _clean_text(result.get("provider_label"), 32) or "Public Search"
    lines = [f"🔎 ผลค้น {provider} (ไม่ใช้ API key):"]
    for index, item in enumerate(results[:MAX_RESULTS], 1):
        if not isinstance(item, dict):
            continue
        title = _clean_text(item.get("title"), MAX_TITLE_CHARS)
        snippet = _clean_text(item.get("snippet"), MAX_SNIPPET_CHARS)
        url = _safe_result_url(item.get("url"))
        if not title or not snippet or not url:
            continue
        lines.append(f"[{index}] {title}\n    {snippet}\n    {url}")
    lines.append("⚠️ Snippets เป็นข้อมูลสาธารณะที่อาจผิดหรือล้าสมัย; เปิดแหล่งต้นทางก่อนตัดสินใจ")
    return "\n".join(lines)
