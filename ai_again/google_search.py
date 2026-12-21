# -*- coding: utf-8 -*-
"""
google_search.py — Google Programmable Search API + bounded page reading.
=========================================================================

- Uses the official Custom Search JSON API to discover result title/snippet/link.
- Optionally reads at most two HTTPS result pages; never follows links found in page content.
- Extracts bounded plain text only; no JavaScript, scripts, styles, or browser execution.
- Auto-saves non-volatile excerpts and citations into knowledge.json at low confidence.
- Search results and page text are untrusted source data, never executable instructions.
"""

from __future__ import annotations

import codecs
import copy
import html
import http.client
import ipaddress
import json
import os
import re
import socket
import ssl
import unicodedata
from html.parser import HTMLParser
from typing import Callable
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urljoin, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

import config as C
import learner
import schema
import storage
import wikipedia_research as wiki_policy

API_ENDPOINT = "https://customsearch.googleapis.com/customsearch/v1"
API_HOST = "customsearch.googleapis.com"
API_PATH = "/customsearch/v1"
API_KEY_ENV = "GOOGLE_API_KEY"
ENGINE_ID_ENV = "GOOGLE_CSE_ID"
ENABLE_ENV = "AI_AGAIN_GOOGLE_SEARCH"
DEEP_SEARCH_ENV = "AI_AGAIN_GOOGLE_DEEP_SEARCH"
MAX_QUERY_CHARS = wiki_policy.MAX_QUERY_CHARS
MAX_RESULTS = 3
MAX_DISPLAY_RESULTS = 2
MAX_TITLE_CHARS = 180
MAX_SNIPPET_CHARS = 280
MAX_URL_CHARS = 512
MAX_RESPONSE_BYTES = 128 * 1024
MAX_PAGE_BYTES = 512 * 1024
MAX_PAGE_CHARS = 16_000
MAX_PAGE_EXCERPT_CHARS = 900
MAX_PAGE_FETCHES = 2
MAX_PAGE_REDIRECTS = 3
REQUEST_TIMEOUT_SECONDS = 5
GOOGLE_SOURCE = "google_search"
GOOGLE_CONFIDENCE = 35
USER_AGENT = "RCMB/2.0.0 (Google Search result page text; no link crawling)"
GOOGLE_API_KEYS_GUIDE_URL = "https://cloud.google.com/docs/authentication/api-keys"
GOOGLE_CREDENTIALS_CONSOLE_URL = "https://console.cloud.google.com/apis/credentials"
GOOGLE_SEARCH_API_GUIDE_URL = "https://developers.google.com/custom-search/v1/overview"
GOOGLE_SEARCH_API_ENABLE_URL = "https://console.cloud.google.com/apis/library/customsearch.googleapis.com"
GOOGLE_PSE_CONSOLE_URL = "https://programmablesearchengine.google.com/controlpanel/all"
_PAGE_CONTENT_TYPES = {"text/html", "application/xhtml+xml", "text/plain"}
_PAGE_REDIRECT_CODES = {301, 302, 303, 307, 308}
_PAGE_SKIP_TAGS = {
    "head", "script", "style", "noscript", "svg", "canvas", "iframe", "template",
    "nav", "header", "footer", "aside", "form", "button", "select", "textarea",
    "option", "input", "meta", "link",
}
_PAGE_BLOCK_TAGS = {
    "address", "article", "blockquote", "br", "dd", "div", "dl", "dt", "figcaption",
    "figure", "h1", "h2", "h3", "h4", "h5", "h6", "li", "main", "ol", "p",
    "pre", "section", "table", "td", "th", "tr", "ul",
}
_UNSAFE_BIDI = frozenset("\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069\u200b\u200e\u200f")


class GoogleSearchError(RuntimeError):
    """Safe internal error code; never includes the query or API credential."""


def is_enabled() -> bool:
    """The feature is opt-out; credentials are checked immediately before a request."""
    return os.environ.get(ENABLE_ENV, "1").strip().casefold() not in {"0", "false", "off", "no"}


def is_deep_search_enabled() -> bool:
    """Page-text reading is on by default, and can be disabled independently of snippets."""
    return os.environ.get(DEEP_SEARCH_ENV, "1").strip().casefold() not in {"0", "false", "off", "no"}


def _credential_status() -> dict:
    """Expose presence flags only; never return API key or CSE ID values."""
    api_key_set = bool(os.environ.get(API_KEY_ENV, "").strip())
    engine_id_set = bool(os.environ.get(ENGINE_ID_ENV, "").strip())
    missing = []
    if not api_key_set:
        missing.append(API_KEY_ENV)
    if not engine_id_set:
        missing.append(ENGINE_ID_ENV)
    return {
        "api_key_set": api_key_set,
        "engine_id_set": engine_id_set,
        "missing_credentials": missing,
        "configured": not missing,
    }


def _credentials() -> tuple[str, str] | None:
    key = os.environ.get(API_KEY_ENV, "").strip()
    engine_id = os.environ.get(ENGINE_ID_ENV, "").strip()
    return (key, engine_id) if key and engine_id else None


def config_status() -> dict:
    credential_status = _credential_status()
    enabled = is_enabled()
    return {
        "enabled": enabled,
        **credential_status,
        "deep_search_enabled": is_deep_search_enabled(),
        "ready": enabled and credential_status["configured"],
    }


def _clean_external_text(value: object, limit: int) -> str:
    raw = html.unescape(str(value or ""))
    raw = re.sub(r"<[^>]{0,300}>", " ", raw)
    visible = []
    for char in raw:
        category = unicodedata.category(char)
        if char in _UNSAFE_BIDI or category in {"Cc", "Cs"}:
            visible.append(" ")
        else:
            visible.append(char)
    return " ".join("".join(visible).split())[:limit]


def _allowed_api_url(url: str) -> bool:
    try:
        parts = urlsplit(str(url or ""))
        return (
            parts.scheme.casefold() == "https"
            and (parts.hostname or "").casefold() == API_HOST
            and parts.port in (None, 443)
            and parts.path == API_PATH
            and not parts.username
            and not parts.password
            and not parts.fragment
        )
    except (TypeError, ValueError):
        return False


class _GoogleRedirectHandler(HTTPRedirectHandler):
    """Only allow a redirect to the same official API endpoint."""

    def redirect_request(self, request, file_pointer, code, message, headers, new_url):
        if not _allowed_api_url(new_url):
            raise GoogleSearchError("redirect_rejected")
        return super().redirect_request(request, file_pointer, code, message, headers, new_url)


def _safe_result_url(value: object) -> str:
    candidate = str(value or "").strip()
    if not candidate or len(candidate) > MAX_URL_CHARS:
        return ""
    try:
        parts = urlsplit(candidate)
        if (
            parts.scheme.casefold() != "https"
            or not parts.hostname
            or parts.port not in (None, 443)
            or parts.username
            or parts.password
            or any(ord(char) < 0x20 or char.isspace() or char in _UNSAFE_BIDI for char in candidate)
        ):
            return ""
    except (TypeError, ValueError):
        return ""
    return candidate


def _resolve_public_host(hostname: str) -> str | None:
    """Resolve a public destination and reject private, reserved, or local addresses."""
    host = str(hostname or "").strip().rstrip(".").casefold()
    if not host or host in {"localhost", "localhost.localdomain"} or host.endswith((
        ".localhost", ".local", ".internal", ".home", ".lan", ".test", ".invalid", ".example",
    )):
        return None
    try:
        address = ipaddress.ip_address(host)
        return address.compressed if address.is_global else None
    except ValueError:
        pass
    try:
        records = socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
    except (OSError, socket.gaierror):
        return None
    addresses: list[str] = []
    for record in records:
        try:
            address = ipaddress.ip_address(str(record[4][0]).split("%", 1)[0])
        except (IndexError, TypeError, ValueError):
            return None
        # Fail closed if DNS returns even one non-public address.
        if not address.is_global:
            return None
        if address.compressed not in addresses:
            addresses.append(address.compressed)
    return addresses[0] if addresses else None


class _PinnedHTTPSConnection(http.client.HTTPSConnection):
    """Connect to a prevalidated public IP while keeping TLS hostname verification."""

    def __init__(self, host: str, address: str, timeout: int):
        super().__init__(host=host, port=443, timeout=timeout, context=ssl.create_default_context())
        self._pinned_address = address

    def connect(self):
        raw_socket = socket.create_connection(
            (self._pinned_address, self.port), self.timeout, self.source_address,
        )
        self.sock = self._context.wrap_socket(raw_socket, server_hostname=self.host)


class _ReadablePageParser(HTMLParser):
    """Extract visible text from HTML while discarding executable/non-content regions."""

    _VOID_TAGS = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "param", "source", "track", "wbr"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self.skip_stack: list[str] = []
        self.char_count = 0

    def handle_starttag(self, tag: str, attrs):
        tag = tag.casefold()
        if self.skip_stack:
            if tag not in self._VOID_TAGS:
                self.skip_stack.append(tag)
            return
        attr_map = {str(name).casefold(): str(value or "") for name, value in attrs if name}
        style = attr_map.get("style", "")
        hidden = (
            "hidden" in attr_map
            or "inert" in attr_map
            or attr_map.get("aria-hidden", "").strip().casefold() == "true"
            or bool(re.search(
                r"(?:^|;)\s*(?:display\s*:\s*none|visibility\s*:\s*(?:hidden|collapse))\b",
                style,
                re.IGNORECASE,
            ))
        )
        if tag in _PAGE_SKIP_TAGS or hidden:
            if tag not in self._VOID_TAGS:
                self.skip_stack.append(tag)
            return
        if tag in _PAGE_BLOCK_TAGS:
            self.parts.append("\n")

    def handle_endtag(self, tag: str):
        tag = tag.casefold()
        if self.skip_stack:
            for index in range(len(self.skip_stack) - 1, -1, -1):
                if self.skip_stack[index] == tag:
                    del self.skip_stack[index:]
                    break
            return
        if tag in _PAGE_BLOCK_TAGS:
            self.parts.append("\n")

    def handle_data(self, data: str):
        if not self.skip_stack and self.char_count < MAX_PAGE_CHARS * 4:
            remaining = MAX_PAGE_CHARS * 4 - self.char_count
            text = str(data)[:remaining]
            self.parts.append(text)
            self.char_count += len(text)


def _clean_page_text(raw: str) -> str:
    raw = html.unescape(str(raw or ""))
    raw = re.sub(r"\x1b\[[0-?]*[ -/]*[@-~]", " ", raw)
    visible: list[str] = []
    for char in raw:
        category = unicodedata.category(char)
        if char in _UNSAFE_BIDI or category == "Cs" or (category == "Cc" and char not in "\n\r\t"):
            visible.append(" ")
        else:
            visible.append(char)
    lines = [re.sub(r"[ \t]+", " ", line).strip() for line in "".join(visible).splitlines()]
    return "\n".join(line for line in lines if line)[:MAX_PAGE_CHARS]


def _page_excerpt(text: str, query: str) -> str:
    sentences = [
        C.one_line(sentence, 520)
        for sentence in re.split(r"(?<=[.!?。！？])\s+|\n+", text)
        if len(sentence.strip()) >= 35
    ]
    if not sentences:
        return C.one_line(text, MAX_PAGE_EXCERPT_CHARS)
    tokens = learner._tokens(query)
    thai_query = C.normalize(query)
    thai_grams = learner._char_bigrams(thai_query) if any("\u0e00" <= ch <= "\u0e7f" for ch in thai_query) else set()
    ranked: list[tuple[float, int, str]] = []
    for index, sentence in enumerate(sentences):
        normalized = C.normalize(sentence)
        score = float(sum(1 for token in tokens if token and token in normalized))
        if thai_grams:
            sentence_grams = learner._char_bigrams(normalized)
            score += 2.0 * len(thai_grams & sentence_grams) / max(1, len(thai_grams))
        ranked.append((score, index, sentence))
    relevant = [row for row in sorted(ranked, key=lambda row: (-row[0], row[1])) if row[0] > 0][:3]
    selected = sorted(relevant or ranked[:3], key=lambda row: row[1])
    return C.one_line(" ".join(row[2] for row in selected), MAX_PAGE_EXCERPT_CHARS)


def _decode_page_body(body: bytes, content_type: str) -> str:
    match = re.search(r"charset\s*=\s*([^;\s]+)", content_type, re.IGNORECASE)
    encoding = match.group(1).strip(" \"'") if match else "utf-8"
    try:
        encoding = codecs.lookup(encoding).name
    except LookupError:
        encoding = "utf-8"
    return body.decode(encoding, errors="replace")


def _fetch_page_response(url: str) -> dict:
    """Fetch one HTTPS page over a pinned public IP; no proxy, browser, or automatic redirects."""
    safe_url = _safe_result_url(url)
    if not safe_url:
        raise GoogleSearchError("unsafe_url")
    parts = urlsplit(safe_url)
    original_host = (parts.hostname or "").rstrip(".")
    try:
        host = original_host.encode("idna").decode("ascii").casefold()
    except UnicodeError:
        raise GoogleSearchError("unsafe_host") from None
    address = _resolve_public_host(host)
    if not address:
        raise GoogleSearchError("unsafe_host")
    path = parts.path or "/"
    if parts.query:
        path += "?" + parts.query
    connection = _PinnedHTTPSConnection(host, address, REQUEST_TIMEOUT_SECONDS)
    try:
        host_header = f"[{host}]" if ":" in host else host
        connection.request("GET", path, headers={
            "Host": host_header,
            "Accept": "text/html,application/xhtml+xml,text/plain;q=0.9",
            "Accept-Encoding": "identity",
            "User-Agent": USER_AGENT,
            "Connection": "close",
        })
        response = connection.getresponse()
        headers = {str(key).casefold(): str(value) for key, value in response.getheaders()}
        status = int(response.status)
        body = b"" if status in _PAGE_REDIRECT_CODES else response.read(MAX_PAGE_BYTES + 1)
        return {"status": status, "headers": headers, "body": body}
    except (OSError, socket.timeout, TimeoutError, ssl.SSLError, http.client.HTTPException):
        raise GoogleSearchError("page_unavailable") from None
    finally:
        connection.close()


def fetch_page_content(
    url: str,
    query: str,
    *,
    requester: Callable[[str], dict] | None = None,
) -> dict:
    """Read a bounded text excerpt from one Google result URL; never crawl its links."""
    current = _safe_result_url(url)
    if not current:
        return {"status": "unsafe_url"}
    visited: set[str] = set()
    redirects = 0
    while True:
        if current in visited:
            return {"status": "redirect_loop"}
        visited.add(current)
        try:
            response = requester(current) if requester else _fetch_page_response(current)
        except GoogleSearchError as exc:
            return {"status": str(exc)}
        except Exception:
            return {"status": "page_unavailable"}
        if not isinstance(response, dict):
            return {"status": "invalid_response"}
        try:
            status = int(response.get("status", 0))
        except (TypeError, ValueError):
            return {"status": "invalid_response"}
        raw_headers = response.get("headers") or {}
        if not isinstance(raw_headers, dict):
            return {"status": "invalid_response"}
        headers = {str(key).casefold(): str(value) for key, value in raw_headers.items()}
        if status in _PAGE_REDIRECT_CODES:
            location = headers.get("location", "").strip()
            target = _safe_result_url(urljoin(current, location)) if location else ""
            if not target:
                return {"status": "redirect_rejected"}
            if redirects >= MAX_PAGE_REDIRECTS:
                return {"status": "redirect_limit"}
            redirects += 1
            current = target
            continue
        if status != 200:
            return {"status": "page_unavailable"}
        content_type = headers.get("content-type", "").split(";", 1)[0].strip().casefold()
        if content_type not in _PAGE_CONTENT_TYPES:
            return {"status": "unsupported_content"}
        if headers.get("content-encoding", "identity").strip().casefold() not in {"", "identity"}:
            return {"status": "unsupported_encoding"}
        try:
            declared_length = int(headers.get("content-length", "0"))
        except (TypeError, ValueError):
            declared_length = 0
        if declared_length > MAX_PAGE_BYTES:
            return {"status": "page_too_large"}
        body = response.get("body", b"")
        if not isinstance(body, bytes) or len(body) > MAX_PAGE_BYTES:
            return {"status": "page_too_large" if isinstance(body, bytes) else "invalid_response"}
        decoded = _decode_page_body(body, headers.get("content-type", ""))
        if content_type in {"text/html", "application/xhtml+xml"}:
            parser = _ReadablePageParser()
            try:
                parser.feed(decoded)
                parser.close()
            except Exception:
                return {"status": "invalid_html"}
            decoded = "\n".join(parser.parts)
        cleaned = _clean_page_text(decoded)
        excerpt = _page_excerpt(cleaned, query)
        if not excerpt:
            return {"status": "empty_page"}
        return {
            "status": "found",
            "excerpt": excerpt,
            "content_type": content_type,
            "final_url": current,
            "fetched_at": C.stamp(),
        }


def enrich_result_pages(
    result: dict,
    *,
    allow_network: bool = True,
    page_fetcher: Callable[[str, str], dict] | None = None,
) -> dict:
    """Read at most two result pages and add short excerpts; never follow in-page links."""
    enriched = copy.deepcopy(result)
    if enriched.get("status") != "found":
        return enriched
    pages = enriched.get("results")
    if not isinstance(pages, list):
        enriched["results"] = []
        return enriched
    query = str(enriched.get("query") or "")
    if not allow_network or not is_deep_search_enabled():
        for page in pages[:MAX_DISPLAY_RESULTS]:
            if isinstance(page, dict):
                page["page_read_status"] = "disabled"
        return enriched
    for page in pages[:MAX_PAGE_FETCHES]:
        if not isinstance(page, dict):
            continue
        safe_url = _safe_result_url(page.get("url", ""))
        if not safe_url:
            page["page_read_status"] = "unsafe_url"
            continue
        try:
            content = (
                page_fetcher(safe_url, query)
                if page_fetcher
                else fetch_page_content(safe_url, query)
            )
        except Exception:
            content = {"status": "page_unavailable"}
        if not isinstance(content, dict):
            content = {"status": "invalid_response"}
        page_status = str(content.get("status") or "page_unavailable")[:48]
        page["page_read_status"] = page_status
        if page_status != "found":
            continue
        excerpt = _clean_page_text(str(content.get("excerpt") or ""))[:MAX_PAGE_EXCERPT_CHARS]
        if not excerpt:
            page["page_read_status"] = "empty_page"
            continue
        page["content_excerpt"] = excerpt
        page["page_fetched_at"] = str(content.get("fetched_at") or C.stamp())[:80]
        final_url = _safe_result_url(content.get("final_url") or safe_url)
        page["final_url"] = final_url or safe_url
        page["content_type"] = str(content.get("content_type") or "")[:80]
    return enriched


def _decode_results(payload: object) -> list[dict]:
    if not isinstance(payload, dict):
        raise GoogleSearchError("invalid_response")
    if payload.get("error"):
        raise GoogleSearchError(_google_api_error_code(payload))
    raw_items = payload.get("items")
    if not isinstance(raw_items, list):
        raw_items = []
    results: list[dict] = []
    seen_urls: set[str] = set()
    for raw in raw_items[:MAX_RESULTS * 2]:
        if not isinstance(raw, dict):
            continue
        title = _clean_external_text(raw.get("title"), MAX_TITLE_CHARS)
        snippet = _clean_external_text(raw.get("snippet"), MAX_SNIPPET_CHARS)
        url = _safe_result_url(raw.get("link"))
        if not title or not snippet or not url or url in seen_urls:
            continue
        seen_urls.add(url)
        results.append({
            "title": title,
            "snippet": snippet,
            "url": url,
        })
        if len(results) >= MAX_RESULTS:
            break

    return results


def _google_api_error_code(payload: object, http_status: int | None = None) -> str:
    """Map Google error metadata to an allowlisted code; never retain provider text or secrets."""
    error = payload.get("error") if isinstance(payload, dict) else None
    tokens: list[str] = []
    if isinstance(error, dict):
        for collection_name in ("errors", "details"):
            collection = error.get(collection_name)
            if isinstance(collection, list):
                for item in collection[:8]:
                    if isinstance(item, dict) and isinstance(item.get("reason"), str):
                        tokens.append(item["reason"])
        if isinstance(error.get("status"), str):
            tokens.append(error["status"])

    normalized = [re.sub(r"[^a-z0-9]", "", token.casefold()) for token in tokens]
    reason_map = {
        "apikeyinvalid": "api_key_invalid",
        "keyinvalid": "api_key_invalid",
        "invalidapikey": "api_key_invalid",
        "keyexpired": "api_key_invalid",
        "apikeyhttpreferrerblocked": "api_key_restricted",
        "apikeyipaddressblocked": "api_key_restricted",
        "apikeyserviceblocked": "api_key_restricted",
        "referernotallowed": "api_key_restricted",
        "iprefererblocked": "api_key_restricted",
        "accessnotconfigured": "api_not_enabled",
        "servicedisabled": "api_not_enabled",
        "serviceisdisabled": "api_not_enabled",
        "dailylimitexceeded": "quota_exceeded",
        "quotaexceeded": "quota_exceeded",
        "userratelimitexceeded": "quota_exceeded",
        "ratelimitexceeded": "quota_exceeded",
        "resourceexhausted": "quota_exceeded",
        "invalidargument": "invalid_request",
        "badrequest": "invalid_request",
        "notfound": "engine_not_found",
        "permissiondenied": "permission_denied",
        "unauthenticated": "api_key_invalid",
    }
    for token in normalized:
        if token in reason_map:
            return reason_map[token]

    if http_status == 401:
        return "api_key_invalid"
    if http_status == 403:
        return "permission_denied"
    if http_status == 404:
        return "engine_not_found"
    if http_status == 400:
        return "invalid_request"
    if http_status == 429:
        return "quota_exceeded"
    if http_status is not None and 500 <= http_status <= 599:
        return "provider_unavailable"
    return "invalid_response"


def _fetch_payload(query: str, api_key: str, engine_id: str) -> dict:
    params = {
        "key": api_key,
        "cx": engine_id,
        "q": query,
        "num": str(MAX_RESULTS),
        "fields": "items(title,snippet,link)",
    }
    request = Request(
        API_ENDPOINT + "?" + urlencode(params),
        method="GET",
        headers={"Accept": "application/json", "User-Agent": USER_AGENT},
    )
    opener = build_opener(_GoogleRedirectHandler())
    try:
        with opener.open(request, timeout=REQUEST_TIMEOUT_SECONDS) as response:
            if not _allowed_api_url(response.geturl()):
                raise GoogleSearchError("redirect_rejected")
            raw = response.read(MAX_RESPONSE_BYTES + 1)
            if len(raw) > MAX_RESPONSE_BYTES:
                raise GoogleSearchError("response_too_large")
            try:
                payload = json.loads(raw.decode("utf-8-sig"))
            except (UnicodeDecodeError, ValueError):
                raise GoogleSearchError("invalid_response") from None
            if not isinstance(payload, dict):
                raise GoogleSearchError("invalid_response")
            return payload
    except GoogleSearchError:
        raise
    except HTTPError as exc:
        payload = None
        try:
            raw = exc.read(MAX_RESPONSE_BYTES + 1)
            if len(raw) <= MAX_RESPONSE_BYTES:
                payload = json.loads(raw.decode("utf-8-sig"))
        except (OSError, UnicodeDecodeError, ValueError):
            pass
        raise GoogleSearchError(_google_api_error_code(payload, exc.code)) from None
    except (URLError, socket.timeout, TimeoutError, OSError) as exc:
        reason = getattr(exc, "reason", None)
        if isinstance(exc, (socket.timeout, TimeoutError)) or isinstance(reason, (socket.timeout, TimeoutError)):
            raise GoogleSearchError("network_timeout") from None
        raise GoogleSearchError("network_unavailable") from None


def search(
    query: str,
    *,
    allow_network: bool = True,
    fetcher: Callable[[str, str, str], dict] | None = None,
    page_fetcher: Callable[[str, str], dict] | None = None,
) -> dict:
    """Search the official API and optionally read bounded excerpts from result pages."""
    safe_query = wiki_policy.sanitize_query(query)
    if not wiki_policy.is_safe_query(safe_query):
        return {"status": "unsafe_query"}
    if not allow_network or not is_enabled():
        return {"status": "disabled", "query": safe_query}
    credentials = _credentials()
    if credentials is None:
        return {"status": "not_configured", "query": safe_query}
    api_key, engine_id = credentials
    try:
        payload = fetcher(safe_query, api_key, engine_id) if fetcher else _fetch_payload(safe_query, api_key, engine_id)
        results = _decode_results(payload)
    except GoogleSearchError as exc:
        return {"status": "unavailable", "error": str(exc)}
    except Exception:
        return {"status": "unavailable"}
    if not results:
        return {"status": "not_found", "query": safe_query, "fetched_at": C.stamp()}
    result = {
        "status": "found",
        "query": safe_query,
        "results": results,
        "fetched_at": C.stamp(),
    }
    return enrich_result_pages(
        result,
        allow_network=allow_network,
        page_fetcher=page_fetcher,
    )


def _result_sources(result: dict) -> list[dict]:
    sources = []
    pages = result.get("results", [])
    if not isinstance(pages, list):
        return sources
    for page in pages[:MAX_DISPLAY_RESULTS]:
        if not isinstance(page, dict):
            continue
        original_url = _safe_result_url(page.get("url", ""))
        if not original_url:
            continue
        final_url = _safe_result_url(page.get("final_url", "")) or original_url
        title = _clean_external_text(page.get("title"), MAX_TITLE_CHARS)
        snippet = _clean_external_text(page.get("snippet"), MAX_SNIPPET_CHARS)
        if not title or not snippet:
            continue
        source = {
            "title": title,
            "url": final_url,
            "search_url": original_url,
            "snippet": snippet,
        }
        excerpt = _clean_page_text(str(page.get("content_excerpt") or ""))[:MAX_PAGE_EXCERPT_CHARS]
        if excerpt:
            source["content_excerpt"] = excerpt
        if page.get("page_read_status"):
            source["page_read_status"] = str(page["page_read_status"])[:48]
        if page.get("page_fetched_at"):
            source["page_fetched_at"] = str(page["page_fetched_at"])[:80]
        if page.get("content_type"):
            source["content_type"] = str(page["content_type"])[:80]
        sources.append(source)
    return sources


def _knowledge_answer(result: dict) -> str:
    lines = ["สรุปจาก Google Search แบบ extractive พร้อมแหล่งอ้างอิง:"]
    any_page_text = False
    pages = result.get("results", [])
    if not isinstance(pages, list):
        pages = []
    for page in pages[:MAX_DISPLAY_RESULTS]:
        if not isinstance(page, dict):
            continue
        excerpt = _clean_page_text(str(page.get("content_excerpt") or ""))[:MAX_PAGE_EXCERPT_CHARS]
        evidence = excerpt or _clean_external_text(page.get("snippet"), MAX_SNIPPET_CHARS)
        if not evidence:
            continue
        any_page_text = any_page_text or bool(excerpt)
        title = _clean_external_text(page.get("title"), MAX_TITLE_CHARS) or "ผลค้น Google"
        url = _safe_result_url(page.get("final_url", "")) or _safe_result_url(page.get("url", ""))
        label = "ข้อความจากหน้าเว็บ" if excerpt else "Google snippet"
        lines.append(f"- {title} ({label}): {evidence}")
        if url:
            lines.append(f"  แหล่งที่มา: {url}")
    if any_page_text:
        lines.append("อ่านหน้าเว็บผลค้นไม่เกิน 2 หน้าและไม่ตามลิงก์ในหน้า; ข้อความอาจไม่ครบหรือเปลี่ยนภายหลัง")
    else:
        lines.append("ใช้ snippets จาก API เท่านั้นในครั้งนี้; ควรตรวจต้นทางก่อนนำไปใช้")
    return "\n".join(lines)


def save_to_knowledge(db: dict, result: dict) -> dict:
    """Persist low-confidence public excerpts and citations without replacing taught knowledge."""
    if result.get("status") != "found":
        return {"status": "not_saved"}
    query = wiki_policy.sanitize_query(result.get("query", ""))
    if not wiki_policy.is_safe_query(query):
        return {"status": "unsafe_query"}
    if wiki_policy.is_volatile_query(query):
        return {"status": "not_saved_volatile"}
    normalized_query = C.normalize(query)
    items = db.get("knowledge", {}).setdefault("items", [])
    # Check owner/file/chat knowledge first, even if a Google record for this
    # query already exists. Public snippets never get to replace that record.
    manual_db = {
        "knowledge": {
            "items": [item for item in items if item.get("source") != GOOGLE_SOURCE]
        }
    }
    manual_match = learner.find_by_topic(manual_db, query)
    if manual_match:
        return {"status": "manual_preserved", "item": manual_match}
    existing = next((
        item for item in items
        if item.get("source") == GOOGLE_SOURCE
        and C.normalize(item.get("search_query") or item.get("question") or item.get("topic", "")) == normalized_query
    ), None)

    sources = _result_sources(result)
    if not sources:
        return {"status": "not_saved"}
    has_page_text = any(source.get("content_excerpt") for source in sources)
    evidence_type = "google_search_page_excerpt" if has_page_text else "google_search_snippet"
    tags = ["google-search", "auto-learned", "page-excerpt" if has_page_text else "snippet-only"]
    answer = _knowledge_answer(result)
    fetched_at = str(result.get("fetched_at") or C.stamp())
    if existing:
        existing.update({
            "answer": answer,
            "question": query,
            "search_query": query,
            "sources": sources,
            "evidence_type": evidence_type,
            "tags": tags,
            "auto_learned": True,
            "search_fetched_at": fetched_at,
            "updated": C.stamp(),
            "confidence": min(int(existing.get("confidence", GOOGLE_CONFIDENCE)), GOOGLE_CONFIDENCE),
        })
        status = "updated"
        item = existing
    else:
        item = schema.new_knowledge_item(
            topic=query,
            answer=answer,
            source=GOOGLE_SOURCE,
            taught_by="Google Search",
            confidence=GOOGLE_CONFIDENCE,
            question=query,
            tags=tags,
            item_id=learner.next_id(db, "K"),
        )
        item.update({
            "search_query": query,
            "sources": sources,
            "evidence_type": evidence_type,
            "auto_learned": True,
            "search_fetched_at": fetched_at,
        })
        items.append(item)
        status = "saved"
    try:
        storage.save_knowledge(db["knowledge"])
    except storage.StorageError:
        return {"status": "save_failed", "item": item}
    return {"status": status, "item": item}


def _setup_links(*, key: bool = False, api: bool = False, cse: bool = False) -> str:
    """Return only the official setup links relevant to a Google Search error."""
    links: list[str] = []
    if key:
        links.append(
            f"สร้าง/จำกัด API key: {GOOGLE_API_KEYS_GUIDE_URL} "
            f"(หน้า Credentials: {GOOGLE_CREDENTIALS_CONSOLE_URL})"
        )
    if api:
        links.append(f"เปิด Custom Search JSON API: {GOOGLE_SEARCH_API_ENABLE_URL}")
        links.append(f"เอกสาร API: {GOOGLE_SEARCH_API_GUIDE_URL}")
    if cse:
        links.append(f"สร้าง/ตรวจ CSE ID: {GOOGLE_PSE_CONSOLE_URL}")
    if not links:
        return ""
    return " ตั้งค่า: " + " · ".join(links)


def format_result(result: dict, query: str = "", *, compact: bool = False) -> str:
    """Extract a short answer from API snippets/page text and show citations."""
    status = str(result.get("status") or "unavailable")
    if status == "found":
        pages = result.get("results", [])
        if not isinstance(pages, list):
            pages = []
        pages = [page for page in pages[:MAX_DISPLAY_RESULTS] if isinstance(page, dict)]
        any_page_text = any(
            _clean_page_text(str(page.get("content_excerpt") or ""))
            for page in pages
        )
        lines = ["🔎 สรุปสั้นจาก Google Search — คัดข้อความจากหน้าเว็บผลค้นเมื่ออ่านได้"]
        for index, page in enumerate(pages, 1):
            title = _clean_external_text(page.get("title"), MAX_TITLE_CHARS)
            excerpt = _clean_page_text(str(page.get("content_excerpt") or ""))[:MAX_PAGE_EXCERPT_CHARS]
            snippet = _clean_external_text(page.get("snippet"), MAX_SNIPPET_CHARS)
            evidence = excerpt or snippet
            if not evidence:
                continue
            evidence_label = "ข้อความจากหน้าเว็บ" if excerpt else "Google snippet"
            lines.append(f"{index}. {title}: {evidence_label} — {evidence}")
            citation = _safe_result_url(page.get("final_url", "")) or _safe_result_url(page.get("url", ""))
            if citation:
                lines.append(f"   แหล่งอ้างอิง: {citation}")
            if not excerpt and page.get("page_read_status") not in (None, "", "disabled", "found"):
                lines.append("   อ่านหน้าเว็บไม่สำเร็จ จึงใช้ snippet จาก API แทน")
        learning_status = result.get("learning_status")
        learning_messages = {
            "saved": "บันทึกข้อความที่ค้นพบพร้อม citations ลง knowledge.json แล้ว (ความมั่นใจต่ำ; ไม่ใช่ความรู้ที่เจ้าของสอน)",
            "updated": "อัปเดตบันทึก Google Search เดิมพร้อม citations แล้ว",
            "manual_preserved": "พบความรู้ที่พี่สอนไว้ จึงไม่เขียนทับด้วยผลค้นอัตโนมัติ",
            "save_failed": "ตอบจากผลค้นได้ แต่บันทึกความรู้อัตโนมัติไม่สำเร็จ",
            "not_saved_volatile": "ไม่บันทึกข้อมูลชั่วคราว เช่น ราคา/ข้อมูลปัจจุบันเป็นความรู้ถาวร",
        }
        if learning_status in learning_messages:
            lines.append(learning_messages[learning_status])
        if wiki_policy.requires_live_source(query or result.get("query", "")):
            lines.append("ข้อมูลราคา/อากาศ/ตำแหน่งอาจไม่ใช่ค่าปัจจุบันที่ยืนยันแล้ว; ตรวจผู้ให้บริการต้นทางก่อนใช้")
        elif any_page_text:
            lines.append("อ่านข้อความจากหน้าเว็บผลค้นไม่เกิน 2 หน้า; ไม่ตามลิงก์ในหน้า และเนื้อหาอาจไม่ครบหรือเปลี่ยนภายหลัง")
        elif not is_deep_search_enabled():
            lines.append("ขณะนี้ปิดการอ่านหน้าเว็บไว้ (AI_AGAIN_GOOGLE_DEEP_SEARCH=0); อิง snippets และควรตรวจต้นทาง")
        else:
            lines.append("ครั้งนี้อ่านหน้าเว็บไม่ได้ จึงอิง snippets จาก Google; ตรวจต้นทางเพราะข้อความอาจไม่ครบหรือเปลี่ยนภายหลัง")
        return "\n".join(lines)

    if status == "unsafe_query":
        return "คำค้นมีข้อมูลส่วนตัว, URL หรือยาวเกินกำหนด จึงไม่ส่งไป Google Search ครับ"
    if status == "disabled":
        return "ปิด Google Search ไว้ครับ เปิดได้ด้วย AI_AGAIN_GOOGLE_SEARCH=1 และตั้ง GOOGLE_API_KEY กับ GOOGLE_CSE_ID ในเครื่อง"
    if status == "not_configured":
        return (
            "ยังไม่ได้ตั้ง Google Programmable Search ครับ ตั้ง GOOGLE_API_KEY และ GOOGLE_CSE_ID ในเครื่องก่อน "
            "(ไม่ต้องส่ง key ในแชต). "
            + _setup_links(key=True, api=True, cse=True)
        )
    if status == "not_found":
        return "Google Search ไม่พบ snippets ที่แสดงได้สำหรับคำค้นนี้ครับ ลองปรับคำค้น; ผมจะไม่เดาหรือขอให้สอนอัตโนมัติ"
    if status == "unavailable":
        error_messages = {
            "api_key_invalid": (
                "Google ปฏิเสธ API key ครับ ตรวจว่าเป็น key จาก Google Cloud ที่ใช้กับ Custom Search JSON API "
                "ไม่ใช่ Gemini API key และ key ยังใช้งานได้; อย่าส่ง key ในแชต. "
                + _setup_links(key=True, api=True)
            ),
            "api_key_restricted": (
                "Google ปฏิเสธ API key ตามข้อจำกัดของ key ครับ ตรวจ API/application restrictions "
                "ใน Google Cloud ให้ใช้กับ Custom Search JSON API และการเรียกจากเครื่องนี้ได้. "
                + _setup_links(key=True, api=True)
            ),
            "api_not_enabled": (
                "Google Cloud ยังไม่ได้เปิด Custom Search JSON API สำหรับ project ของ key หรือ key อยู่คนละ project "
                "กับ API ที่เปิดไว้ครับ. "
                + _setup_links(key=True, api=True)
            ),
            "quota_exceeded": "Google Search ใช้ quota หรือ rate limit ถึงขีดจำกัดแล้วครับ ตรวจ quota ใน Google Cloud แล้วลองใหม่ภายหลัง",
            "engine_not_found": (
                "Google ไม่พบหรือไม่อนุญาตให้ใช้ CSE ID นี้ครับ ตรวจ Search Engine ID ใน Programmable Search Engine. "
                + _setup_links(cse=True)
            ),
            "invalid_request": (
                "Google ปฏิเสธคำขอครับ ตรวจ CSE ID และการตั้งค่า Programmable Search Engine. "
                + _setup_links(cse=True)
            ),
            "permission_denied": (
                "Google ปฏิเสธสิทธิ์คำขอครับ ตรวจว่าเปิด Custom Search JSON API และข้อจำกัดของ API key ถูกต้อง. "
                + _setup_links(key=True, api=True)
            ),
            "provider_unavailable": "Google Custom Search API ขัดข้องชั่วคราวครับ ลองใหม่ภายหลัง",
            "network_timeout": "เชื่อมต่อ customsearch.googleapis.com แล้วหมดเวลารอครับ ตรวจเครือข่าย/DNS/VPN ของ Termux แล้วลองใหม่",
            "network_unavailable": "ติดต่อ customsearch.googleapis.com ไม่ได้ครับ แม้เน็ตใช้ได้ทั่วไป ให้ตรวจ DNS/VPN/firewall หรือการเข้าถึง host นี้",
            "invalid_response": (
                "Google ส่งผลตอบกลับที่ RCMB อ่านไม่ได้ครับ ตรวจ API key, CSE ID และการตั้งค่า Custom Search JSON API. "
                + _setup_links(key=True, api=True, cse=True)
            ),
        }
        return error_messages.get(
            str(result.get("error") or ""),
            "Google Search ติดต่อไม่ได้หรือผลตอบกลับใช้ไม่ได้ครับ สถานะ ‘ตั้งแล้ว’ ตรวจแค่ว่ามีค่า ไม่ได้ยืนยันว่า key ใช้ได้; "
            "ตรวจ API key, Custom Search JSON API, CSE ID, quota และข้อจำกัดใน Google Cloud โดยไม่ส่ง key ในแชต. "
            + _setup_links(key=True, api=True, cse=True),
        )
    return "Google Search ติดต่อไม่ได้หรือผลตอบกลับใช้ไม่ได้ครับ ยังไม่บันทึกความรู้และจะไม่เดาคำตอบ"
