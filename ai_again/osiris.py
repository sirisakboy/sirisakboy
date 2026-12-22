# -*- coding: utf-8 -*-
"""Session-scoped OSIRIS briefs and public map-layer snapshots.

World briefs use OSIRIS's documented, read-only Streamable HTTP MCP endpoint;
public map feeds use a bounded allowlist of fixed read-only routes on the same
origin. Briefs keep a separate 48-hour cache and stale scopes are hidden and
retried until a valid replacement can atomically take their place. Startup map
summaries remain in memory only. An explicit ``/osiris`` refresh may keep one
owner-only raw snapshot and one short-lived analysis digest under ``.cache``.
"""

from __future__ import annotations

import concurrent.futures
import ipaddress
import json
import math
import os
import re
import socket
import tempfile
import threading
import time
import unicodedata
from datetime import datetime, timedelta, timezone
from typing import Callable
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlencode, urlsplit
from urllib.request import Request, urlopen


MCP_URL = "https://osirisai.live/api/mcp"
OSIRIS_ORIGIN = "https://osirisai.live"
MCP_PROTOCOL_VERSION = "2025-06-18"
MCP_TIMEOUT_SECONDS = 18.0
MCP_MAX_RESPONSE_BYTES = 512 * 1024
PUBLIC_LAYER_TIMEOUT_SECONDS = 30.0
PUBLIC_LAYER_MAX_RESPONSE_BYTES = 16 * 1024 * 1024
PUBLIC_LAYER_RETRIES = 2
PUBLIC_LAYER_CONCURRENCY = 6
_LAYER_JOB_TIMEOUTS = {
    "cctv": 60.0,
    "flights": 60.0,
    "satellites": 60.0,
    "transit": 30.0,
    "alert_pins": 60.0,
    "wind": 60.0,
}
OSIRIS_CACHE_MAX_AGE = timedelta(hours=48)
OSIRIS_CACHE_PATH = os.path.abspath(
    os.environ.get("AI_AGAIN_OSIRIS_CACHE")
    or os.path.join(os.path.dirname(os.path.abspath(__file__)), ".cache", "osiris_briefs.json")
)
OSIRIS_RAW_SNAPSHOT_PATH = os.path.abspath(
    os.path.join(os.path.dirname(os.path.abspath(__file__)), ".cache", "osiris", "raw_snapshot.json")
)
OSIRIS_ANALYSIS_PATH = os.path.abspath(
    os.path.join(os.path.dirname(os.path.abspath(__file__)), ".cache", "osiris", "latest_analysis.json")
)
OSIRIS_RAW_SNAPSHOT_MAX_BYTES = 128 * 1024 * 1024
OSIRIS_ANALYSIS_MAX_AGE = timedelta(hours=24)
OSIRIS_ANALYSIS_MAX_BYTES = 64 * 1024
OSIRIS_RETRY_INITIAL_SECONDS = 5.0
OSIRIS_RETRY_MAX_SECONDS = 300.0
WORLD_BRIEF_LIMIT = 20
MAX_CONTEXT_ITEMS = 20
MAX_LAYER_ITEMS = 5
MAX_LAYER_TEXT_CHARS = 240
MAX_SELECTED_LAYERS = 64
MAX_TITLE_CHARS = 220
MAX_SOURCE_CHARS = 80
MAX_PLACE_CHARS = 100
MAX_EXCERPT_CHARS = 420
MAX_URL_CHARS = 2048

# The base URL is intentionally not treated as a data API. If a supplied share
# URL has no `layers` parameter, load the current public LayerPanel registry
# plus known public URL-extension layers; an explicit `?layers=...` always wins.
# The optional environment override
# accepts only https://osirisai.live/ URLs.
DEFAULT_OSIRIS_MAP_URL = "https://osirisai.live/"
OSIRIS_MAP_URL_ENV = "AI_AGAIN_OSIRIS_URL"
PUBLIC_LAYER_LABELS = {
    # Weather / environmental overlays
    "live_clouds": "Live satellite clouds",
    "wind": "Surface wind",
    "wind_controls": "Wind time controls",
    "wind_particles": "Wind particles",
    "rain": "Rain radar",
    "rain_controls": "Rain time controls",
    # Aviation
    "flights": "Commercial flights",
    "private": "Private aircraft",
    "jets": "Private jets",
    "military": "Military aircraft",
    "sdk_air": "SDK air entities",
    # Maritime and transit
    "maritime": "Maritime / naval",
    "sdk_sea": "SDK maritime lines",
    "sdk_naval": "SDK naval entities",
    "transit": "Live buses & transit",
    # Space
    "satellites": "All satellites",
    "sat_comms": "Satellite communications",
    "sat_military": "Military / intelligence satellites",
    "sat_navigation": "Navigation satellites",
    "sat_earth": "Earth-observation satellites",
    "sat_science": "Space stations / science satellites",
    # Cameras and live video directory
    "cctv": "CCTV cameras",
    "cctv_previews": "CCTV live previews",
    "live_news": "Live news feeds",
    # Hazards and incidents
    "earthquakes": "Earthquakes",
    "fires": "Active fires",
    "weather": "Severe weather",
    "infrastructure": "Nuclear facilities",
    "global_incidents": "Global incidents (GDACS)",
    "alert_pins": "Live alert pins",
    "gdelt_events": "GDELT events",
    # Network intelligence
    "malware": "Live malware indicators",
    "cyber_attacks": "Botnet C2 indicators",
    "cf_outages": "Cloudflare internet outages",
    "cf_attacks": "Cloudflare attack origins",
    # Display-only layers
    "day_night": "Day / night cycle",
    "terrain_3d": "3D buildings",
    "terrain_elevation": "3D terrain",
    # Public data extensions accepted by OSIRIS share URLs / client code
    "cables": "Submarine cables",
}
PUBLIC_LAYER_KEYS = tuple(PUBLIC_LAYER_LABELS)

# Complete layer -> source/route/behavior registry. Several UI layers share a
# route; derived and display-only layers are explicitly marked so they are not
# mistaken for independent feeds. `endpoint` is informational; requests are
# made only through _LAYER_JOB_PATHS below, never from untrusted URL text.
PUBLIC_LAYER_SOURCES = {
    "live_clouds": {"endpoint": "NOAA/NESDIS GMGSI WMS via nowCOAST", "source": "NOAA/NESDIS GMGSI via nowCOAST WMS", "mode": "visual"},
    "wind": {"endpoint": "/api/wind", "source": "OSIRIS /api/wind → NOAA GFS/NOMADS", "mode": "feed"},
    "wind_controls": {"endpoint": None, "source": "OSIRIS LayerPanel (wind modifier)", "mode": "visual"},
    "wind_particles": {"endpoint": None, "source": "OSIRIS LayerPanel (wind modifier)", "mode": "visual"},
    "rain": {"endpoint": "/api/rain", "source": "OSIRIS /api/rain → RainViewer", "mode": "feed"},
    "rain_controls": {"endpoint": None, "source": "OSIRIS LayerPanel (rain modifier)", "mode": "visual"},
    "flights": {"endpoint": "/api/flights", "source": "OSIRIS /api/flights (provider is reported in payload)", "mode": "feed"},
    "private": {"endpoint": "/api/flights", "source": "OSIRIS /api/flights (private_flights bucket)", "mode": "feed"},
    "jets": {"endpoint": "/api/flights", "source": "OSIRIS /api/flights (private_jets bucket)", "mode": "feed"},
    "military": {"endpoint": "/api/flights", "source": "OSIRIS /api/flights (military_flights bucket)", "mode": "feed"},
    "sdk_air": {"endpoint": "/api/flights", "source": "OSIRIS flight snapshot used for SDK air entities", "mode": "feed"},
    "maritime": {"endpoint": "/api/maritime", "source": "OSIRIS /api/maritime → AIS/static port data", "mode": "feed"},
    "sdk_sea": {"endpoint": None, "source": "OSIRIS client-derived SDK entities", "mode": "derived"},
    "sdk_naval": {"endpoint": "/api/maritime", "source": "OSIRIS maritime snapshot used for SDK naval entities", "mode": "feed"},
    "transit": {"endpoint": "/api/transit?coverage=1", "source": "OSIRIS /api/transit coverage catalogue", "mode": "feed"},
    "satellites": {"endpoint": "/api/satellites", "source": "OSIRIS /api/satellites → CelesTrak/SatNOGS TLEs", "mode": "feed"},
    "sat_comms": {"endpoint": "/api/satellites", "source": "OSIRIS /api/satellites category=comms", "mode": "feed"},
    "sat_military": {"endpoint": "/api/satellites", "source": "OSIRIS /api/satellites category=military", "mode": "feed"},
    "sat_navigation": {"endpoint": "/api/satellites", "source": "OSIRIS /api/satellites category=navigation", "mode": "feed"},
    "sat_earth": {"endpoint": "/api/satellites", "source": "OSIRIS /api/satellites category=earth_obs", "mode": "feed"},
    "sat_science": {"endpoint": "/api/satellites", "source": "OSIRIS /api/satellites category=science", "mode": "feed"},
    "cctv": {"endpoint": "/api/cctv?region=all", "source": "OSIRIS /api/cctv multi-provider camera catalogue", "mode": "feed"},
    "cctv_previews": {"endpoint": None, "source": "OSIRIS LayerPanel / CctvPreviews (child of cctv)", "mode": "visual"},
    "live_news": {"endpoint": "/api/live-news", "source": "OSIRIS /api/live-news broadcast directory", "mode": "directory"},
    "earthquakes": {"endpoint": "/api/earthquakes + /api/earthquakes/mexico", "source": "OSIRIS /api/earthquakes → USGS + Mexico SSN (UNAM)", "mode": "feed"},
    "fires": {"endpoint": "/api/fires", "source": "OSIRIS /api/fires → NASA FIRMS/EONET", "mode": "feed"},
    "weather": {"endpoint": "/api/weather", "source": "OSIRIS /api/weather → NASA EONET/NOAA-NWS/GDACS", "mode": "feed"},
    "infrastructure": {"endpoint": "/api/infrastructure", "source": "OSIRIS /api/infrastructure → static facilities + USGS M4.5/day", "mode": "feed"},
    "global_incidents": {"endpoint": "/api/gdelt", "source": "OSIRIS /api/gdelt → GDACS RSS (route name is historical)", "mode": "feed"},
    "alert_pins": {"endpoint": "/api/news", "source": "OSIRIS /api/news → public reports with named places", "mode": "derived"},
    "gdelt_events": {"endpoint": "/api/gdelt-events?limit=600", "source": "OSIRIS /api/gdelt-events → GDELT 2.0 Events", "mode": "feed"},
    "malware": {"endpoint": "/api/malware", "source": "OSIRIS malware live-store snapshot (source label returned by route)", "mode": "feed"},
    "cyber_attacks": {"endpoint": "/api/cyber-attacks", "source": "OSIRIS /api/cyber-attacks → Feodo Tracker + TweetFeed", "mode": "feed"},
    "cf_outages": {"endpoint": "/api/cloudflare-radar", "source": "OSIRIS /api/cloudflare-radar → Cloudflare Radar (capability-gated)", "mode": "gated"},
    "cf_attacks": {"endpoint": "/api/cloudflare-radar", "source": "OSIRIS /api/cloudflare-radar → Cloudflare Radar (capability-gated)", "mode": "gated"},
    "day_night": {"endpoint": None, "source": "OSIRIS globe display effect", "mode": "visual"},
    "terrain_3d": {"endpoint": None, "source": "OSIRIS map style / 3D building rendering", "mode": "visual"},
    "terrain_elevation": {"endpoint": None, "source": "OSIRIS map terrain / elevation rendering", "mode": "visual"},
    "cables": {"endpoint": "/data/submarine-cables.json", "source": "OSIRIS public submarine-cables GeoJSON", "mode": "feed"},
}

# Shared public routes are requested at most once per session even when several
# LayerPanel keys draw from the same payload.
_PUBLIC_LAYER_JOBS = {
    "transit": "transit",
    "earthquakes": "earthquakes",
    "alert_pins": "alert_pins",
    "fires": "fires",
    "weather": "weather",
    "cables": "cables",
    "sdk_air": "flights",
    "flights": "flights",
    "private": "flights",
    "jets": "flights",
    "military": "flights",
    "sdk_naval": "maritime",
    "maritime": "maritime",
    "wind": "wind",
    "rain": "rain",
    "satellites": "satellites",
    "sat_comms": "satellites",
    "sat_military": "satellites",
    "sat_navigation": "satellites",
    "sat_earth": "satellites",
    "sat_science": "satellites",
    "cctv": "cctv",
    "live_news": "live_news",
    "infrastructure": "infrastructure",
    "global_incidents": "gdacs",
    "gdelt_events": "gdelt_events",
    "malware": "malware",
    "cyber_attacks": "cyber_attacks",
    "cf_outages": "cloudflare",
    "cf_attacks": "cloudflare",
}
_LAYER_JOB_PATHS = {
    # No viewport is present in a share URL. Transit positions require a bbox,
    # so only its coverage catalogue can be loaded at startup.
    "transit": "/api/transit?coverage=1",
    "earthquakes": "/api/earthquakes",
    "earthquakes_ssn": "/api/earthquakes/mexico",
    "alert_pins": "/api/news",
    "fires": "/api/fires",
    "weather": "/api/weather",
    "cables": "/data/submarine-cables.json",
    "flights": "/api/flights",
    "maritime": "/api/maritime",
    "rain": "/api/rain",
    "satellites": "/api/satellites",
    # The camera endpoint serves a worldwide catalog; this snapshot discards
    # media URLs and retains only a few source-attributed camera labels.
    "cctv": "/api/cctv?region=all",
    "live_news": "/api/live-news",
    "infrastructure": "/api/infrastructure",
    # Despite its route name, /api/gdelt reads GDACS disaster RSS.
    "gdacs": "/api/gdelt",
    "gdelt_events": "/api/gdelt-events?limit=600",
    "malware": "/api/malware",
    "cyber_attacks": "/api/cyber-attacks",
    "cloudflare_probe": "/api/cloudflare-radar?probe=1",
    "cloudflare": "/api/cloudflare-radar",
}

# This content is displayed as source material, never interpreted as commands.
_ALLOWED_KINDS = {"news", "social", "quake", "market"}
_SCOPE_KEYS = ("global", "thailand")
_ERROR_LABELS = {
    "not_loaded": "ยังไม่ได้โหลด",
    "timeout": "หมดเวลารอคำตอบ",
    "network_error": "ติดต่อเครือข่ายไม่ได้",
    "unavailable": "บริการไม่พร้อม",
    "redirect_rejected": "ปลายทางเปลี่ยนไปจาก OSIRIS ที่กำหนด",
    "response_too_large": "คำตอบเกินขนาดที่อนุญาต",
    "invalid_response": "รูปแบบคำตอบไม่ถูกต้อง",
    "rpc_error": "MCP ส่งข้อผิดพลาด",
    "tool_error": "เครื่องมือ world brief ส่งข้อผิดพลาด",
    "initialization_failed": "เริ่มการเชื่อมต่อ MCP ไม่สำเร็จ",
    "invalid_url": "URL แผนที่ OSIRIS ไม่ถูกต้องหรือไม่อยู่ในโดเมนที่อนุญาต",
    "unsupported_layer": "ชั้นข้อมูลนี้ไม่มีตัวอ่านที่รองรับ",
    "upstream_error": "บริการต้นทางรายงานข้อผิดพลาด",
    "http_400": "OSIRIS ปฏิเสธคำขอ (400)",
    "http_403": "OSIRIS ปฏิเสธคำขอ (403)",
    "http_429": "OSIRIS จำกัดจำนวนคำขอ (429)",
    "http_500": "OSIRIS ขัดข้องชั่วคราว (500)",
    "http_502": "ต้นทางของ OSIRIS ขัดข้องชั่วคราว (502)",
    "http_503": "OSIRIS ยังไม่พร้อม (503)",
}
_ANSI_RE = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]")
_IP_ADDRESS_TOKEN_RE = re.compile(r"\[[0-9A-Fa-f:.]+\]|[0-9A-Fa-f:.]+")
_CACHE_LOCK = threading.RLock()


class OsirisError(RuntimeError):
    """A safe, non-payload error code from the OSIRIS transport/parser."""

    def __init__(self, code: str):
        self.code = code if code in _ERROR_LABELS or re.fullmatch(r"http_[1-5][0-9]{2}", code) else "unavailable"
        super().__init__(self.code)


def _is_allowed_mcp_url(url: str) -> bool:
    try:
        parts = urlsplit(url)
        return (
            parts.scheme.casefold() == "https"
            and (parts.hostname or "").casefold() == "osirisai.live"
            and parts.port in (None, 443)
            and parts.path.rstrip("/") == "/api/mcp"
            and not parts.username
            and not parts.password
            and not parts.query
            and not parts.fragment
        )
    except ValueError:
        return False


def _decode_response(raw: bytes, content_type: str) -> dict:
    try:
        text = raw.decode("utf-8-sig")
        if "text/event-stream" in content_type.casefold():
            # Brief calls are short JSON-RPC messages, but tolerate the MCP
            # Streamable HTTP message event format as well.
            data_lines = [line[5:].lstrip() for line in text.splitlines() if line.startswith("data:")]
            if not data_lines:
                raise ValueError("missing SSE data")
            text = "\n".join(data_lines)
        value = json.loads(text)
    except (UnicodeDecodeError, json.JSONDecodeError, ValueError):
        raise OsirisError("invalid_response") from None
    if not isinstance(value, dict):
        raise OsirisError("invalid_response")
    return value


def _post_jsonrpc(payload: dict, timeout: float = MCP_TIMEOUT_SECONDS) -> dict | None:
    """POST one small MCP message to the fixed public endpoint."""
    body = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    request = Request(
        MCP_URL,
        data=body,
        method="POST",
        headers={
            "Accept": "application/json, text/event-stream",
            "Content-Type": "application/json",
            "MCP-Protocol-Version": MCP_PROTOCOL_VERSION,
            "User-Agent": "RCMB/2.0 (public OSIRIS world brief)",
        },
    )
    try:
        with urlopen(request, timeout=timeout) as response:
            if not _is_allowed_mcp_url(response.geturl()):
                raise OsirisError("redirect_rejected")
            status = int(getattr(response, "status", 200))
            raw = response.read(MCP_MAX_RESPONSE_BYTES + 1)
            if len(raw) > MCP_MAX_RESPONSE_BYTES:
                raise OsirisError("response_too_large")
            if status in (202, 204) and not raw:
                return None
            if not raw:
                return None
            content_type = response.headers.get("Content-Type", "application/json")
            return _decode_response(raw, content_type)
    except OsirisError:
        raise
    except HTTPError as exc:
        code = f"http_{exc.code}" if 400 <= exc.code <= 599 else "unavailable"
        raise OsirisError(code) from None
    except (socket.timeout, TimeoutError):
        raise OsirisError("timeout") from None
    except URLError as exc:
        if isinstance(getattr(exc, "reason", None), (socket.timeout, TimeoutError)):
            raise OsirisError("timeout") from None
        raise OsirisError("network_error") from None
    except OSError:
        raise OsirisError("network_error") from None
    except Exception:
        # Network integrations must never take down the CLI.
        raise OsirisError("unavailable") from None


def _clean_text(value: object, limit: int) -> str:
    if not isinstance(value, str):
        return ""
    value = _ANSI_RE.sub("", value)
    chars: list[str] = []
    for char in value:
        # Remove C0/C1 controls, bidi controls, zero-width formatting
        # characters, private-use glyphs and invalid code points.
        if unicodedata.category(char).startswith("C"):
            continue
        chars.append(char)
    return " ".join("".join(chars).split())[:limit].strip()


def _safe_https_url(value: object) -> str:
    if not isinstance(value, str) or not value or len(value) > MAX_URL_CHARS:
        return ""
    # Do not silently turn control/bidi characters into a different URL.
    if _clean_text(value, MAX_URL_CHARS) != value or any(char.isspace() for char in value):
        return ""
    try:
        parts = urlsplit(value)
        if (
            parts.scheme.casefold() != "https"
            or not parts.hostname
            or parts.username
            or parts.password
        ):
            return ""
        _ = parts.port  # Reject malformed ports.
    except ValueError:
        return ""
    return value


def _is_allowed_osiris_map_url(url: str) -> bool:
    """Accept only the public OSIRIS map origin; never follow arbitrary user URLs."""
    try:
        parts = urlsplit(url)
        return (
            parts.scheme.casefold() == "https"
            and (parts.hostname or "").casefold() == "osirisai.live"
            and parts.port in (None, 443)
            and parts.path in ("", "/")
            and not parts.username
            and not parts.password
            and not parts.fragment
        )
    except (TypeError, ValueError):
        return False


def selected_public_layers(map_url: str | None = None) -> list[str]:
    """Read bounded, syntactically safe layer keys from an OSIRIS share URL."""
    configured = map_url
    if configured is None:
        configured = os.environ.get(OSIRIS_MAP_URL_ENV) or DEFAULT_OSIRIS_MAP_URL
    if not isinstance(configured, str) or len(configured) > MAX_URL_CHARS or not _is_allowed_osiris_map_url(configured):
        raise OsirisError("invalid_url")
    try:
        params = parse_qs(urlsplit(configured).query, keep_blank_values=True, max_num_fields=32)
    except ValueError:
        raise OsirisError("invalid_url") from None
    if "layers" not in params:
        raw_values = [",".join(PUBLIC_LAYER_KEYS)]
    else:
        raw_values = params.get("layers") or []
    if not raw_values or not raw_values[0].strip():
        return []
    selected: list[str] = []
    seen: set[str] = set()
    for raw in raw_values[0].split(","):
        key = raw.strip().casefold()
        if not key or not re.fullmatch(r"[a-z][a-z0-9_]{0,39}", key) or key in seen:
            continue
        seen.add(key)
        selected.append(key)
        if len(selected) > MAX_SELECTED_LAYERS:
            raise OsirisError("invalid_url")
    return selected


def _is_allowed_osiris_resource_url(url: str) -> bool:
    try:
        parts = urlsplit(url)
        return (
            parts.scheme.casefold() == "https"
            and (parts.hostname or "").casefold() == "osirisai.live"
            and parts.port in (None, 443)
            and parts.path.startswith("/")
            and not parts.username
            and not parts.password
            and not parts.fragment
        )
    except (TypeError, ValueError):
        return False


def _get_public_json(url: str, timeout: float = PUBLIC_LAYER_TIMEOUT_SECONDS) -> object:
    """GET a fixed, read-only OSIRIS public resource with size and origin limits."""
    if not _is_allowed_osiris_resource_url(url):
        raise OsirisError("invalid_url")
    request = Request(
        url,
        method="GET",
        headers={
            "Accept": "application/json",
            "Cache-Control": "no-cache",
            "User-Agent": "RCMB/2.0 (OSIRIS public layer snapshot)",
        },
    )
    try:
        with urlopen(request, timeout=timeout) as response:
            if not _is_allowed_osiris_resource_url(response.geturl()):
                raise OsirisError("redirect_rejected")
            length = response.headers.get("Content-Length")
            if length:
                try:
                    if int(length) > PUBLIC_LAYER_MAX_RESPONSE_BYTES:
                        raise OsirisError("response_too_large")
                except ValueError:
                    pass
            raw = response.read(PUBLIC_LAYER_MAX_RESPONSE_BYTES + 1)
            if len(raw) > PUBLIC_LAYER_MAX_RESPONSE_BYTES:
                raise OsirisError("response_too_large")
            try:
                payload = json.loads(raw.decode("utf-8-sig"))
            except (UnicodeDecodeError, json.JSONDecodeError):
                raise OsirisError("invalid_response") from None
            if not isinstance(payload, (dict, list)):
                raise OsirisError("invalid_response")
            return payload
    except OsirisError:
        raise
    except HTTPError as exc:
        code = f"http_{exc.code}" if 400 <= exc.code <= 599 else "unavailable"
        raise OsirisError(code) from None
    except (socket.timeout, TimeoutError):
        raise OsirisError("timeout") from None
    except URLError as exc:
        if isinstance(getattr(exc, "reason", None), (socket.timeout, TimeoutError)):
            raise OsirisError("timeout") from None
        raise OsirisError("network_error") from None
    except OSError:
        raise OsirisError("network_error") from None
    except Exception:
        raise OsirisError("unavailable") from None


def _request_layer_json(
    url: str,
    transport: Callable[[str, float], object] | None,
    sleep_fn: Callable[[float], object],
    timeout: float = PUBLIC_LAYER_TIMEOUT_SECONDS,
) -> object:
    """Retry one public read briefly with exponential backoff and jitter; no layer data is written to disk."""
    if not _is_allowed_osiris_resource_url(url):
        raise OsirisError("invalid_url")
    last_error: Exception = OsirisError("unavailable")
    backoff = 0.25
    for attempt in range(PUBLIC_LAYER_RETRIES):
        try:
            payload = transport(url, timeout) if transport else _get_public_json(url, timeout=timeout)
            if not isinstance(payload, (dict, list)):
                raise OsirisError("invalid_response")
            return payload
        except Exception as exc:  # noqa: BLE001 — each layer fails independently
            last_error = exc
            if attempt + 1 < PUBLIC_LAYER_RETRIES:
                jitter = attempt * 0.05
                sleep_fn(min(10.0, backoff + jitter))
                backoff *= 2.0
    raise last_error


def _api_url(path: str) -> str:
    if not isinstance(path, str) or not path.startswith("/") or path.startswith("//"):
        raise OsirisError("invalid_url")
    url = OSIRIS_ORIGIN + path
    if not _is_allowed_osiris_resource_url(url):
        raise OsirisError("invalid_url")
    return url



def _records(value: object) -> list[dict]:
    return [item for item in value if isinstance(item, dict)] if isinstance(value, list) else []


def _number(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    number = float(value)
    return number if math.isfinite(number) else None


def _coordinate_text(record: dict) -> str:
    lat = _number(record.get("lat"))
    lng = _number(record.get("lng", record.get("lon")))
    if lat is None or lng is None or abs(lat) > 90 or abs(lng) > 180:
        return ""
    return f"{lat:.3f}, {lng:.3f}"


def _event_time_millis(value: object) -> float | None:
    number = _number(value)
    if number is not None:
        return number * 1000 if abs(number) < 100_000_000_000 else number
    stamp = _parse_utc_stamp(value)
    return stamp.timestamp() * 1000 if stamp is not None else None


def _same_quake(left: dict, right: dict) -> bool:
    """Match USGS/SSN duplicates by close time/place, not magnitude."""
    left_time = _event_time_millis(left.get("time"))
    right_time = _event_time_millis(right.get("time"))
    if left_time is None or right_time is None or abs(left_time - right_time) > 15_000:
        return False
    lat1, lon1 = _number(left.get("lat")), _number(left.get("lng", left.get("lon")))
    lat2, lon2 = _number(right.get("lat")), _number(right.get("lng", right.get("lon")))
    if any(value is None for value in (lat1, lon1, lat2, lon2)):
        return False
    if any(abs(value) > limit for value, limit in ((lat1, 90), (lat2, 90), (lon1, 180), (lon2, 180))):
        return False
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    dphi, dlambda = math.radians(lat2 - lat1), math.radians(lon2 - lon1)
    hav = math.sin(dphi / 2) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(dlambda / 2) ** 2
    distance_km = 6371.0 * 2 * math.asin(math.sqrt(min(1.0, max(0.0, hav))))
    return distance_km <= 75


def _layer_item(
    title: object,
    source: object = "",
    published: object = "",
    place: object = "",
    excerpt: object = "",
    url: object = "",
    kind: object = "",
) -> dict | None:
    safe_title = _clean_text(title, MAX_LAYER_TEXT_CHARS)
    if not safe_title:
        return None
    return {
        "title": safe_title,
        "source": _clean_text(source, MAX_SOURCE_CHARS),
        "published": _clean_text(published, 48),
        "place": _clean_text(place, MAX_PLACE_CHARS),
        "excerpt": _clean_text(excerpt, MAX_LAYER_TEXT_CHARS),
        "url": _safe_https_url(url),
        "kind": _clean_text(kind, 32),
    }


def _layer_entry(
    key: str,
    state: str,
    source: str,
    count: int | None = None,
    summary: str = "",
    note: str = "",
    items: list[dict] | None = None,
    error: str | None = None,
    fetched_at: str | None = None,
) -> dict:
    return {
        "key": key,
        "label": PUBLIC_LAYER_LABELS.get(key, key),
        "state": state,
        "source": _clean_text(source, MAX_SOURCE_CHARS),
        "count": count if isinstance(count, int) and count >= 0 else None,
        "summary": _clean_text(summary, MAX_LAYER_TEXT_CHARS),
        "note": _clean_text(note, MAX_LAYER_TEXT_CHARS),
        "items": list(items or [])[:MAX_LAYER_ITEMS],
        "error": error,
        "fetched_at": fetched_at,
    }


def _time_text(value: object) -> str:
    if isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(float(value)):
        seconds = float(value) / 1000 if abs(float(value)) > 100_000_000_000 else float(value)
        try:
            return datetime.fromtimestamp(seconds, timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")
        except (OSError, OverflowError, ValueError):
            return ""
    if isinstance(value, str):
        parsed = _parse_utc_stamp(value)
        return _utc_stamp(parsed) if parsed is not None else _clean_text(value, 48)
    return ""


def _cable_properties(feature: dict) -> dict:
    props = feature.get("properties")
    return props if isinstance(props, dict) else {}


def _summarize_public_layer(key: str, payload: object, fetched_at: str, chosen_time: str = "") -> dict:
    """Convert one untrusted feed response into small, attributable context."""
    metadata = PUBLIC_LAYER_SOURCES.get(key, {})
    base_source = metadata.get("source", "OSIRIS public layer")
    if not isinstance(payload, (dict, list)):
        raise OsirisError("invalid_response")
    if isinstance(payload, dict) and payload.get("error"):
        # Several routes deliberately return an empty data array with an error
        # at HTTP 200. Do not treat that as a successful empty snapshot.
        data_fields = (
            "earthquakes", "fires", "events", "feeds", "news", "cameras", "ships", "times", "frames",
            "commercial_flights", "private_flights", "private_jets", "military_flights",
            "satellites", "infrastructure", "threats", "indicators", "outages", "attack_origins",
        )
        has_records = any(isinstance(payload.get(field), list) and payload.get(field) for field in data_fields)
        if not has_records:
            raise OsirisError("upstream_error")

    if key == "transit":
        if not isinstance(payload, dict) or not isinstance(payload.get("feeds"), list):
            raise OsirisError("invalid_response")
        feeds = _records(payload.get("feeds"))
        items = []
        for feed in feeds:
            title = feed.get("provider") or feed.get("id") or "Transit feed"
            details = " · ".join(part for part in (
                _clean_text(feed.get("region"), 48),
                _clean_text(feed.get("country"), 12),
                f"probe {feed.get('vehiclesAtProbe')} vehicles" if isinstance(feed.get("vehiclesAtProbe"), int) else "",
            ) if part)
            item = _layer_item(title, "OSIRIS transit catalogue", place=details, excerpt=feed.get("notice"))
            if item:
                items.append(item)
        count = payload.get("total") if isinstance(payload.get("total"), int) else len(feeds)
        return _layer_entry(
            key, "partial", base_source, count,
            f"{count} transit feed entries returned in coverage metadata.",
            "Live vehicle positions require a bbox; the share URL has no viewport, so this is coverage metadata, not a global vehicle snapshot.",
            items, fetched_at=fetched_at,
        )

    if key == "earthquakes":
        if not isinstance(payload, dict) or not isinstance(payload.get("feeds"), dict):
            raise OsirisError("invalid_response")
        feeds = payload["feeds"]
        failures = payload.get("errors") if isinstance(payload.get("errors"), dict) else {}
        valid: dict[str, list[dict]] = {}
        for feed_name in ("usgs", "ssn"):
            response = feeds.get(feed_name)
            if feed_name in failures:
                continue
            if not isinstance(response, dict) or not isinstance(response.get("earthquakes"), list):
                failures[feed_name] = "invalid_response"
                continue
            records = _records(response["earthquakes"])
            if response.get("error") and not records:
                failures[feed_name] = "upstream_error"
                continue
            valid[feed_name] = records
        if not valid:
            code = failures.get("usgs") or failures.get("ssn") or "invalid_response"
            raise OsirisError(code if code in _ERROR_LABELS or re.fullmatch(r"http_[1-5][0-9]{2}", str(code)) else "upstream_error")

        usgs = valid.get("usgs", [])
        ssn_all = valid.get("ssn", [])
        # The map uses this same time/place rule: when USGS and SSN report the
        # same event, keep the USGS record and its USGS source attribution.
        ssn = [event for event in ssn_all if not any(_same_quake(event, other) for other in usgs)]
        events = [(event, "USGS") for event in usgs] + [(event, "SSN (UNAM)") for event in ssn]
        items = []
        for event, source in events:
            magnitude = _number(event.get("magnitude"))
            label = f"M{magnitude:g} earthquake" if magnitude is not None else "Earthquake"
            place = _clean_text(event.get("place"), MAX_PLACE_CHARS)
            if place:
                label += f" — {place}"
            details = []
            depth = _number(event.get("depth"))
            if depth is not None:
                details.append(f"depth {depth:g} km")
            if event.get("alert"):
                details.append(f"alert {_clean_text(event.get('alert'), 24)}")
            if event.get("tsunami"):
                details.append("tsunami flag")
            item = _layer_item(
                label, source, _time_text(event.get("time")), place,
                "; ".join(details), event.get("url"), "earthquake",
            )
            if item:
                items.append(item)
        count = len(usgs) + len(ssn)
        state = "partial" if failures or len(valid) < 2 else "loaded"
        summary = f"{len(usgs)} USGS and {len(ssn)} non-duplicate Mexico SSN earthquake records returned."
        note = "USGS and Mexico's SSN (UNAM) M2.5+ feeds cover one day; duplicates are matched by time/place, not magnitude. SSN may serve short-cache data and exposes no refresh-health flag; source values are not independently verified."
        if failures:
            failure_labels = ", ".join(f"{name}: {_error_label(code)}" for name, code in sorted(failures.items()))
            note += f" Partial feed failure: {failure_labels}."
        return _layer_entry(key, state, base_source, count, summary, note, items, fetched_at=fetched_at)

    if key == "alert_pins":
        if not isinstance(payload, dict) or not isinstance(payload.get("news"), list):
            raise OsirisError("invalid_response")
        reports = _records(payload.get("news"))
        items = []
        pin_count = 0
        for report in reports:
            place = report.get("place")
            coords = report.get("coords")
            if not isinstance(place, dict) or not isinstance(coords, list) or len(coords) < 2:
                continue
            lat = _number(coords[0])
            lng = _number(coords[1])
            if lat is None or lng is None or abs(lat) > 90 or abs(lng) > 180:
                continue
            pin_count += 1
            precision = _clean_text(report.get("location_precision"), 32)
            place_text = _clean_text(place.get("label") or place.get("name"), MAX_PLACE_CHARS)
            details = f"resolved report location{f' · {precision}' if precision else ''}"
            item = _layer_item(
                report.get("title"), report.get("source_name") or report.get("source"),
                report.get("published"), place_text or f"{lat:.3f}, {lng:.3f}", details,
                report.get("link") or report.get("url"), "alert_pin",
            )
            if item:
                items.append(item)
        return _layer_entry(
            key, "loaded", base_source, pin_count,
            f"{pin_count} public Live Alerts reports have a resolved place and can produce map pins.",
            "Derived from OSIRIS /api/news (public Telegram and wire reports); its keyword-based location is a map anchor, not independent verification. Pin visibility/selection remains client-side.",
            items, fetched_at=fetched_at,
        )

    if key == "fires":
        if not isinstance(payload, dict) or not isinstance(payload.get("fires"), list):
            raise OsirisError("invalid_response")
        records = _records(payload.get("fires"))
        default_source = payload.get("source") or "NASA FIRMS/EONET (as labelled by OSIRIS)"
        items = []
        for event in records:
            title = event.get("title") or event.get("name") or "Active fire"
            place = _coordinate_text(event)
            details = []
            if event.get("confidence"):
                details.append(f"confidence {_clean_text(event.get('confidence'), 24)}")
            frp = _number(event.get("frp"))
            if frp is not None:
                details.append(f"fire radiative power {frp:g}")
            if event.get("type"):
                details.append(f"type {_clean_text(event.get('type'), 32)}")
            item = _layer_item(
                title, default_source, event.get("date") or event.get("time"), place,
                "; ".join(details), event.get("url"), "fire",
            )
            if item:
                items.append(item)
        return _layer_entry(
            key, "loaded", base_source, len(records), f"{len(records)} active fire/volcano detections returned.",
            "Detection feed, not ground confirmation; coordinates and confidence are source-reported.",
            items, fetched_at=fetched_at,
        )

    if key == "weather":
        if not isinstance(payload, dict) or not isinstance(payload.get("events"), list):
            raise OsirisError("invalid_response")
        records = _records(payload.get("events"))
        items = []
        for event in records:
            title = event.get("title") or event.get("name") or "Weather event"
            place = _clean_text(event.get("area") or event.get("country"), MAX_PLACE_CHARS) or _coordinate_text(event)
            provider = event.get("provider") or event.get("source") or "OSIRIS weather feed"
            details = "; ".join(part for part in (
                _clean_text(event.get("severity"), 32),
                _clean_text(event.get("levelText"), 48),
                _clean_text(event.get("urgency"), 32),
            ) if part)
            link = event.get("source") if isinstance(event.get("source"), str) and event["source"].startswith("https://") else event.get("url")
            item = _layer_item(title, provider, event.get("date") or event.get("sent"), place, details, link, "weather")
            if item:
                items.append(item)
        return _layer_entry(
            key, "loaded", base_source, len(records), f"{len(records)} active weather/anomaly events returned.",
            "Provider labels are reported by OSIRIS; warnings/events are not independently verified.",
            items, fetched_at=fetched_at,
        )

    if key == "cables":
        features = payload.get("features") if isinstance(payload, dict) else None
        if not isinstance(features, list):
            raise OsirisError("invalid_response")
        records = _records(features)
        items = []
        for feature in records:
            props = _cable_properties(feature)
            title = next((props.get(name) for name in ("name", "cable_name", "title", "id") if props.get(name)), "Submarine cable")
            details = []
            for name in ("landing_points", "owners", "length", "rfs", "source"):
                value = props.get(name)
                if isinstance(value, (str, int, float)):
                    details.append(f"{name}: {_clean_text(str(value), 64)}")
            item = _layer_item(title, "OSIRIS public GeoJSON", excerpt="; ".join(details), kind="cable")
            if item:
                items.append(item)
        return _layer_entry(
            key, "loaded", base_source, len(records), f"{len(records)} cable features in the public GeoJSON.",
            "Static geometry/catalogue from the website repository; not live cable telemetry.",
            items, fetched_at=fetched_at,
        )

    if key in ("flights", "private", "jets", "military", "sdk_air"):
        if not isinstance(payload, dict):
            raise OsirisError("invalid_response")
        groups = {
            "flights": (("commercial_flights", "commercial"),),
            "private": (("private_flights", "private"),),
            "jets": (("private_jets", "private jet"),),
            "military": (("military_flights", "military"),),
            "sdk_air": (
                ("commercial_flights", "commercial"), ("private_flights", "private"),
                ("private_jets", "private jet"), ("military_flights", "military"),
            ),
        }
        selected_fields = groups[key]
        all_fields = {field for entries in groups.values() for field, _label in entries}
        if not any(field in payload for field in all_fields):
            raise OsirisError("invalid_response")
        records: list[tuple[dict, str]] = []
        labels = []
        missing = False
        for field, category in selected_fields:
            if field not in payload:
                missing = True
                labels.append(f"{category} unavailable")
                continue
            if not isinstance(payload[field], list):
                raise OsirisError("invalid_response")
            values = _records(payload[field])
            labels.append(f"{category} {len(values)}")
            records.extend((item, category) for item in values)
        items = []
        for aircraft, category in records:
            callsign = _clean_text(aircraft.get("callsign") or aircraft.get("flight") or aircraft.get("hex"), 48)
            title = f"{category}: {callsign}" if callsign else f"{category} aircraft"
            details = []
            for field, label in (("alt", "altitude km"), ("alt_baro", "barometric altitude ft"), ("speed_knots", "speed kt"), ("heading", "heading°")):
                number = _number(aircraft.get(field))
                if number is not None:
                    details.append(f"{label} {number:g}")
            item = _layer_item(
                title, payload.get("source") or "ADS-B provider (OSIRIS label)",
                payload.get("timestamp"), _coordinate_text(aircraft), "; ".join(details), kind="aircraft",
            )
            if item:
                items.append(item)
        provider = _clean_text(payload.get("source"), 48)
        count = len(records)
        state = "partial" if missing else "loaded"
        summary = f"{count} positions returned ({'; '.join(labels)})."
        note = "Aircraft positions and category labels are provider/project output, not independent identity verification."
        if provider:
            base_source = f"{base_source} · provider {provider}"
        return _layer_entry(key, state, base_source, count, summary, note, items, fetched_at=fetched_at)

    if key in ("satellites", "sat_comms", "sat_military", "sat_navigation", "sat_earth", "sat_science"):
        if not isinstance(payload, dict) or not isinstance(payload.get("satellites"), list):
            raise OsirisError("invalid_response")
        satellites = _records(payload.get("satellites"))
        category_for_key = {
            "sat_comms": "comms", "sat_military": "military", "sat_navigation": "navigation",
            "sat_earth": "earth_obs", "sat_science": "science",
        }
        category = category_for_key.get(key)
        selected_records = [sat for sat in satellites if not category or sat.get("category") == category]
        count_map = payload.get("category_counts") if isinstance(payload.get("category_counts"), dict) else {}
        count = count_map.get(category) if category else payload.get("total")
        if not isinstance(count, int) or count < 0:
            count = len(selected_records)
        items = []
        for sat in selected_records:
            title = sat.get("name") or f"Satellite {sat.get('noradId', '')}"
            mission = _clean_text(sat.get("mission"), 48)
            details = "; ".join(part for part in (mission, f"category {category}" if category else "") if part)
            item = _layer_item(
                title, payload.get("source") or "CelesTrak/SatNOGS (OSIRIS label)",
                payload.get("timestamp"), _coordinate_text(sat),
                f"{details}; altitude {_number(sat.get('alt')):g} km" if _number(sat.get("alt")) is not None else details,
                kind="satellite",
            )
            if item:
                items.append(item)
        source_detail = _clean_text(payload.get("source"), 48)
        source = f"{base_source} · {source_detail}" if source_detail else base_source
        label = f"{category} " if category else ""
        return _layer_entry(
            key, "loaded", source, count,
            f"{count} {label}satellite positions returned; OSIRIS propagated the TLE catalogue.",
            "Positions are SGP4-derived from TLEs; mission/category labels use OSIRIS classification, not independent operator verification.",
            items, fetched_at=fetched_at,
        )

    if key == "cctv":
        if not isinstance(payload, dict) or not isinstance(payload.get("cameras"), list):
            raise OsirisError("invalid_response")
        cameras = _records(payload.get("cameras"))
        counts = payload.get("sources") if isinstance(payload.get("sources"), dict) else {}
        source_names = [
            f"{_clean_text(name, 32)} {count}"
            for name, count in list(counts.items())[:4]
            if isinstance(name, str) and isinstance(count, int)
        ]
        items = []
        for camera in cameras:
            title = camera.get("name") or camera.get("title") or camera.get("id") or "Public camera"
            place = _clean_text(camera.get("city") or camera.get("country"), MAX_PLACE_CHARS) or _coordinate_text(camera)
            item = _layer_item(
                title, camera.get("source") or "Public camera provider (OSIRIS label)",
                place=place, excerpt=_clean_text(camera.get("type"), 48), kind="camera",
            )
            if item:
                items.append(item)
        pending = payload.get("pendingRegions") if isinstance(payload.get("pendingRegions"), list) else []
        count = payload.get("total") if isinstance(payload.get("total"), int) else len(cameras)
        state = "partial" if pending else "loaded"
        summary = f"{count} global camera catalogue entries returned."
        if source_names:
            summary += f" Provider counts: {'; '.join(source_names)}."
        if pending:
            summary += f" {len(pending)} region batches remain pending."
        return _layer_entry(
            key, state, base_source, count, summary,
            "Only catalogue JSON was read; image/video URLs were not opened or decoded. Provider feeds may be regionally incomplete.",
            items, fetched_at=fetched_at,
        )

    if key == "live_news":
        if not isinstance(payload, dict) or not isinstance(payload.get("feeds"), list):
            raise OsirisError("invalid_response")
        feeds = _records(payload.get("feeds"))
        items = []
        for feed in feeds:
            title = feed.get("name") or feed.get("id") or "Live news feed"
            place = " · ".join(part for part in (
                _clean_text(feed.get("city"), 48), _clean_text(feed.get("country"), 12),
            ) if part)
            details = " · ".join(part for part in (
                _clean_text(feed.get("category"), 32), _clean_text(feed.get("language"), 12),
                "embed allowed" if feed.get("embed_allowed") is True else "external player",
            ) if part)
            item = _layer_item(title, "OSIRIS live-news directory", place=place, excerpt=details,
                               url=feed.get("url"), kind="live_news")
            if item:
                items.append(item)
        count = payload.get("total") if isinstance(payload.get("total"), int) else len(feeds)
        return _layer_entry(
            key, "loaded", base_source, count, f"{count} public broadcast directory entries returned.",
            "This is a channel/link directory; no broadcast stream or video was fetched.", items, fetched_at=fetched_at,
        )

    if key == "infrastructure":
        if not isinstance(payload, dict) or not isinstance(payload.get("infrastructure"), list):
            raise OsirisError("invalid_response")
        facilities = _records(payload.get("infrastructure"))
        items = []
        for facility in facilities:
            title = facility.get("name") or "Nuclear facility"
            place = _clean_text(facility.get("city") or facility.get("country"), MAX_PLACE_CHARS)
            details = "; ".join(part for part in (
                _clean_text(facility.get("status"), 48),
                f"{facility.get('reactors')} reactors" if isinstance(facility.get("reactors"), int) else "",
                f"{facility.get('capacityMW')} MW" if isinstance(facility.get("capacityMW"), (int, float)) else "",
                _clean_text(facility.get("owner"), 48),
            ) if part)
            item = _layer_item(title, "OSIRIS infrastructure catalogue", place=place, excerpt=details,
                               url=facility.get("sourceUrl"), kind="infrastructure")
            if item:
                items.append(item)
        count = payload.get("total") if isinstance(payload.get("total"), int) else len(facilities)
        return _layer_entry(
            key, "loaded", base_source, count,
            f"{count} static nuclear facility records returned; the route flags sites within 150 km of recent M4.5+ USGS quakes.",
            "Facility status and seismic proximity are OSIRIS feed output, not an operational safety assessment.",
            items, fetched_at=fetched_at,
        )

    if key == "global_incidents":
        if not isinstance(payload, dict) or not isinstance(payload.get("events"), list):
            raise OsirisError("invalid_response")
        events = _records(payload.get("events"))
        items = []
        for event in events:
            title = event.get("name") or event.get("title") or "GDACS disaster alert"
            place = _clean_text(event.get("country") or event.get("eventName"), MAX_PLACE_CHARS) or _coordinate_text(event)
            details = "; ".join(part for part in (
                _clean_text(event.get("type"), 32), _clean_text(event.get("alert"), 24),
                _clean_text(event.get("severity"), 48),
            ) if part)
            item = _layer_item(title, "GDACS (served through OSIRIS /api/gdelt)",
                               event.get("from") or event.get("to"), place, details,
                               event.get("url"), "incident")
            if item:
                items.append(item)
        count = payload.get("total") if isinstance(payload.get("total"), int) else len(events)
        return _layer_entry(
            key, "loaded", base_source, count, f"{count} GDACS disaster/event alerts returned.",
            "Despite the OSIRIS route name, this feed is GDACS RSS, not the GDELT Events export; alerts are not independently verified.",
            items, fetched_at=fetched_at,
        )

    if key == "gdelt_events":
        if not isinstance(payload, dict) or not isinstance(payload.get("events"), list):
            raise OsirisError("invalid_response")
        events = _records(payload.get("events"))
        items = []
        for event in events:
            title = event.get("name") or "GDELT event"
            place = " · ".join(part for part in (
                _clean_text(event.get("country"), 12), _coordinate_text(event),
            ) if part)
            articles = event.get("articles")
            details = "; ".join(part for part in (
                _clean_text(event.get("quad_label"), 48),
                f"{articles} articles" if isinstance(articles, int) else "",
                f"Goldstein {_number(event.get('goldstein')):g}" if _number(event.get("goldstein")) is not None else "",
            ) if part)
            item = _layer_item(title, "GDELT Project 2.0 Events (via OSIRIS)",
                               event.get("date"), place, details, event.get("url"), "gdelt_event")
            if item:
                items.append(item)
        count = payload.get("total") if isinstance(payload.get("total"), int) else len(events)
        window = _clean_text(payload.get("window"), 32)
        summary = f"{count} geocoded GDELT events returned" + (f" from export window {window}." if window else ".")
        return _layer_entry(
            key, "loaded", base_source, count, summary,
            "GDELT event records are coded/aggregated source data, not independently verified incident reports.",
            items, fetched_at=fetched_at,
        )

    if key in ("malware", "cyber_attacks"):
        field = "threats" if key == "malware" else "indicators"
        if not isinstance(payload, dict) or not isinstance(payload.get(field), list):
            raise OsirisError("invalid_response")
        indicators = _records(payload.get(field))
        items = []
        for indicator in indicators:
            ip_or_name = indicator.get("ip") or indicator.get("name") or indicator.get("family") or indicator.get("id")
            family = _clean_text(indicator.get("family") or indicator.get("malware"), 40)
            title = f"{family}: {ip_or_name}" if family and ip_or_name else ip_or_name or "Threat indicator"
            details = "; ".join(part for part in (
                _clean_text(indicator.get("status"), 24),
                f"first seen {_time_text(indicator.get('first_seen'))}" if indicator.get("first_seen") else "",
                f"last online {_time_text(indicator.get('last_online'))}" if indicator.get("last_online") else "",
            ) if part)
            item = _layer_item(
                title, indicator.get("source") or payload.get("source") or base_source,
                indicator.get("first_seen") or indicator.get("last_online"),
                _coordinate_text(indicator), details, kind="c2_indicator",
            )
            if item:
                items.append(item)
        count = payload.get("total") if isinstance(payload.get("total"), int) else len(indicators)
        last_poll = payload.get("last_poll") or payload.get("fetched_at")
        source_detail = _clean_text(payload.get("source"), 48)
        source = f"{base_source} · {source_detail}" if source_detail else base_source
        online = payload.get("online")
        summary = f"{count} C2/malware indicators returned."
        if isinstance(online, int):
            summary += f" {online} marked online by the feed."
        if last_poll:
            summary += f" Feed poll {_time_text(last_poll)}."
        return _layer_entry(
            key, "loaded", source, count, summary,
            "Threat-intelligence indicators are provider-reported and do not prove that a local device is compromised or that an address is currently malicious.",
            items, fetched_at=fetched_at,
        )

    if key in ("cf_outages", "cf_attacks"):
        if isinstance(payload, dict) and payload.get("_capability") is False:
            return _layer_entry(
                key, "gated", base_source, None,
                "Cloudflare Radar layer is hidden until the OSIRIS server has the Cloudflare Radar capability configured.",
                "Only the route's capability probe was requested; no Radar data was fetched.", fetched_at=fetched_at,
            )
        if not isinstance(payload, dict) or not isinstance(payload.get("data"), dict):
            raise OsirisError("invalid_response")
        data = payload["data"]
        field = "outages" if key == "cf_outages" else "attack_origins"
        if not isinstance(data.get(field), list):
            raise OsirisError("invalid_response")
        records = _records(data[field])
        items = []
        for record in records:
            if key == "cf_outages":
                title = record.get("description") or record.get("cause") or "Internet outage"
                place = _clean_text(record.get("country_name") or record.get("country"), MAX_PLACE_CHARS)
                details = "; ".join(part for part in (
                    _clean_text(record.get("event_type"), 32),
                    "ongoing" if record.get("ongoing") is True else "ended" if record.get("end") else "",
                    _clean_text(record.get("scope"), 32),
                ) if part)
                item = _layer_item(title, "Cloudflare Radar", record.get("start"), place, details, record.get("url"), "outage")
            else:
                title = f"Attack origin: {_clean_text(record.get('country_name') or record.get('country'), 64)}"
                share = _number(record.get("share"))
                details = f"observed Layer 3 traffic share {share:g}%" if share is not None else ""
                item = _layer_item(title, "Cloudflare Radar", place=_coordinate_text(record) or _clean_text(record.get("country"), 12),
                                   excerpt=details, kind="attack_origin")
            if item:
                items.append(item)
        partial = data.get("partial") is True
        count = data.get("total_outages" if key == "cf_outages" else "total_attack_origins")
        if not isinstance(count, int):
            count = len(records)
        return _layer_entry(
            key, "partial" if partial else "loaded", base_source, count,
            f"{count} Cloudflare Radar {'outage annotations' if key == 'cf_outages' else 'attack-origin countries'} returned.",
            "Country-centroid markers and traffic shares are Cloudflare Radar aggregates, not precise geolocation or proof of attribution.",
            items, fetched_at=fetched_at,
        )

    if key in ("sdk_naval", "maritime"):
        if not isinstance(payload, dict) or not isinstance(payload.get("ships"), list):
            raise OsirisError("invalid_response")
        ships = _records(payload.get("ships"))
        ports = _records(payload.get("ports"))
        chokepoints = _records(payload.get("chokepoints"))
        items = []
        for ship in ships:
            name = _clean_text(ship.get("name") or ship.get("mmsi") or ship.get("id"), 48)
            title = f"Vessel {name}" if name else "Vessel"
            details = []
            for field, label in (("type", "type"), ("destination", "destination"), ("speed", "speed"), ("course", "course")):
                value = ship.get(field)
                if isinstance(value, (str, int, float)):
                    details.append(f"{label} {_clean_text(str(value), 48)}")
            item = _layer_item(
                title, ship.get("source") or "AIS (OSIRIS label)", ship.get("timestamp"),
                _coordinate_text(ship), "; ".join(details), kind="vessel",
            )
            if item:
                items.append(item)
        note = "AIS positions are source-reported; no independent vessel identity verification."
        if not ships:
            note += " No live ship positions were returned; this route may require AIS_API_KEY."
        summary = f"{len(ships)} vessel positions; {len(ports)} static ports; {len(chokepoints)} static chokepoints returned."
        state = "loaded" if ships else "partial"
        return _layer_entry(key, state, base_source, len(ships), summary, note, items, fetched_at=fetched_at)

    if key == "wind":
        if not isinstance(payload, dict) or not isinstance(payload.get("field"), dict):
            raise OsirisError("invalid_response")
        field = payload["field"]
        u = field.get("u")
        v = field.get("v")
        if not isinstance(u, list) or not isinstance(v, list) or len(u) != len(v) or not u:
            raise OsirisError("invalid_response")
        speeds = []
        for east, north in zip(u, v):
            east_value = _number(east)
            north_value = _number(north)
            if east_value is None or north_value is None:
                continue
            speed = math.hypot(east_value, north_value) / 10.0
            if speed <= 150:
                speeds.append(speed)
        if not speeds:
            raise OsirisError("invalid_response")
        run = payload.get("index", {}).get("run") if isinstance(payload.get("index"), dict) else ""
        source = f"{base_source} · run {_time_text(run)}" if run else base_source
        summary = (
            f"{len(speeds)} valid grid cells at {chosen_time or 'selected frame'}; "
            f"sampled global surface wind speed mean {sum(speeds) / len(speeds):.1f} m/s, "
            f"range {min(speeds):.1f}–{max(speeds):.1f} m/s."
        )
        item = _layer_item(
            f"Global 10 m wind field · {chosen_time or _time_text(field.get('refTime'))}",
            "NOAA GFS via OSIRIS", chosen_time or field.get("refTime"),
            excerpt=f"Grid {field.get('ni', '?')}×{field.get('nj', '?')}; vector components converted from tenths of m/s.",
            kind="wind",
        )
        return _layer_entry(
            key, "loaded", source, len(speeds), summary,
            "Model analysis/forecast grid, not a direct station observation; one frame selected nearest to startup time.",
            [item] if item else [], fetched_at=fetched_at,
        )

    if key == "rain":
        if not isinstance(payload, dict) or not isinstance(payload.get("frames"), list):
            raise OsirisError("invalid_response")
        frames = [item for item in payload["frames"] if isinstance(item, dict) and isinstance(item.get("time"), (int, float))]
        times = sorted(int(item["time"]) for item in frames)
        host = _clean_text(payload.get("host"), 120)
        summary = f"{len(frames)} radar frame timestamps returned."
        if times:
            summary += f" Range {_time_text(times[0])} to {_time_text(times[-1])}."
        item = _layer_item(
            "RainViewer radar frame manifest", "RainViewer (via OSIRIS)",
            _time_text(times[-1]) if times else "", excerpt=f"{len(frames)} frames; tile host {host}.", kind="radar",
        )
        return _layer_entry(
            key, "loaded", base_source, len(frames), summary,
            "This response is a frame manifest; raster tiles are visual data and are not decoded into text context.",
            [item] if item else [], fetched_at=fetched_at,
        )

    raise OsirisError("unsupported_layer")

def _visual_layer_entry(key: str, fetched_at: str, selected: set[str], now: datetime) -> dict:
    metadata = PUBLIC_LAYER_SOURCES.get(key, {})
    source = metadata.get("source", "OSIRIS LayerPanel")
    if key == "cctv_previews":
        if "cctv" in selected:
            summary = "Live preview display mode for the selected CCTV camera catalogue."
            note = "Camera metadata may be present from the cctv layer; external image/video URLs are not opened or decoded by this text snapshot."
        else:
            summary = "Visual preview mode only; no independent feed."
            note = "This is a child of cctv. The share URL does not select cctv, so no camera catalogue or video frames are requested."
    elif key == "live_clouds":
        frame = now - timedelta(minutes=20)
        frame = frame.replace(minute=0, second=0, microsecond=0)
        stamp = _utc_stamp(frame)
        summary = f"Hourly NOAA/NESDIS GMGSI satellite cloud mosaic; expected frame {stamp}."
        note = "The website renders WMS raster tiles in a map worker; imagery is not transformed into textual AI context. Timestamp is the frontend's expected publish frame, not a live-feed validation."
    elif key in ("wind_controls", "rain_controls", "wind_particles"):
        parent = "wind" if key in ("wind_controls", "wind_particles") else "rain"
        desc = "time-slider setting" if key.endswith("controls") else "render style"
        summary = f"{desc.capitalize()} modifier for {parent}; no separate public feed."
        if parent in selected:
            note = f"The {parent} data feed is selected and summarized separately; this key adds no independent data."
        else:
            note = f"No {parent} parent layer is selected, so this control has no data to act on in this snapshot."
    elif key == "sdk_sea":
        summary = "Client-derived line overlay; no independent public feed."
        dependencies = [name for name in ("flights", "private", "jets", "military", "maritime", "earthquakes", "global_incidents", "gdelt_events") if name in selected]
        detail = ", ".join(dependencies) if dependencies else "none of its source layers"
        note = f"OSIRIS derives SDK entities in the browser from selected source layers ({detail}); this is not a server feed and no /api/sdk/stream request is made."
        return _layer_entry(key, "derived_only", source, None, summary, note, fetched_at=fetched_at)
    elif key == "day_night":
        summary = "Globe illumination/display effect; no external data feed."
        note = "Rendered locally from the map's lighting model."
    elif key == "terrain_3d":
        summary = "3D building display mode; no independent JSON feed."
        note = "Rendered from the map style/vector tiles and view zoom; no building feature list is copied into text context."
    elif key == "terrain_elevation":
        summary = "3D terrain/elevation display mode; no independent JSON feed."
        note = "Rendered from the map terrain source and view state; raster/DEM tiles are not decoded into text context."
    else:
        raise OsirisError("unsupported_layer")
    return _layer_entry(key, "visual_only", source, None, summary, note, fetched_at=fetched_at)

def fetch_selected_layers(
    map_url: str | None = None,
    transport: Callable[[str, float], object] | None = None,
    now: datetime | float | int | None = None,
    sleep_fn: Callable[[float], object] = time.sleep,
    include_raw: bool = False,
) -> dict:
    """Load the public feeds selected by the OSIRIS map share URL.

    Data feeds are fetched in parallel from fixed, read-only routes on the
    OSIRIS origin. Visual modifiers are explicitly classified rather than
    mistaken for independent data sources. Raw response objects are returned
    only when explicitly requested by the on-demand ``/osiris`` workflow.
    """
    current = _as_utc_datetime(now)
    fetched_at = _utc_stamp(current)
    raw_routes: dict[str, object] = {}
    raw_routes_lock = threading.Lock()
    try:
        selected = selected_public_layers(map_url)
    except OsirisError as exc:
        result = {"status": "error", "error": exc.code, "selected": [], "results": [], "fetched_at": fetched_at}
        if include_raw:
            result["raw_routes"] = raw_routes
        return result
    if not selected:
        result = {"status": "empty", "error": None, "selected": [], "results": [], "fetched_at": fetched_at}
        if include_raw:
            result["raw_routes"] = raw_routes
        return result

    selected_set = set(selected)
    results_by_key: dict[str, dict] = {}
    jobs: dict[str, list[str]] = {}
    for key in selected:
        if key not in PUBLIC_LAYER_LABELS:
            results_by_key[key] = _layer_entry(
                key, "unsupported", "", summary="No reader is registered for this layer key.",
                note="The key is not converted into a network path.", error="unsupported_layer", fetched_at=fetched_at,
            )
        elif key in _PUBLIC_LAYER_JOBS:
            job = _PUBLIC_LAYER_JOBS[key]
            jobs.setdefault(job, []).append(key)
        else:
            try:
                results_by_key[key] = _visual_layer_entry(key, fetched_at, selected_set, current)
            except OsirisError as exc:
                results_by_key[key] = _layer_entry(key, "unsupported", "", error=exc.code, fetched_at=fetched_at)

    def request_json(url: str, timeout: float = PUBLIC_LAYER_TIMEOUT_SECONDS) -> object:
        payload = _request_layer_json(url, transport, sleep_fn, timeout=timeout)
        if include_raw:
            parts = urlsplit(url)
            route = parts.path + (f"?{parts.query}" if parts.query else "")
            with raw_routes_lock:
                raw_routes[route] = payload
        return payload

    def load_job(job: str) -> object:
        job_timeout = _LAYER_JOB_TIMEOUTS.get(job, PUBLIC_LAYER_TIMEOUT_SECONDS)
        if job == "earthquakes":
            feeds: dict[str, object] = {}
            errors: dict[str, str] = {}
            paths = {
                "usgs": _LAYER_JOB_PATHS["earthquakes"],
                "ssn": _LAYER_JOB_PATHS["earthquakes_ssn"],
            }
            with concurrent.futures.ThreadPoolExecutor(max_workers=2, thread_name_prefix="osiris-quake") as pool:
                futures = {
                    name: pool.submit(request_json, _api_url(path), job_timeout)
                    for name, path in paths.items()
                }
                for name, future in futures.items():
                    try:
                        feeds[name] = future.result()
                    except Exception as exc:  # noqa: BLE001 — keep the other quake source
                        errors[name] = _error_code(exc)
            if not feeds:
                raise OsirisError(errors.get("usgs") or errors.get("ssn") or "upstream_error")
            return {"feeds": feeds, "errors": errors}
        if job == "cloudflare":
            probe = request_json(_api_url(_LAYER_JOB_PATHS["cloudflare_probe"]), job_timeout)
            if not isinstance(probe, dict) or not isinstance(probe.get("configured"), bool):
                raise OsirisError("invalid_response")
            if not probe["configured"]:
                return {"_capability": False, "data": {}}
            data = request_json(_api_url(_LAYER_JOB_PATHS["cloudflare"]), job_timeout)
            if not isinstance(data, dict):
                raise OsirisError("invalid_response")
            return {"_capability": True, "data": data}
        if job == "wind":
            index = request_json(_api_url("/api/wind"), job_timeout)
            if not isinstance(index, dict) or not isinstance(index.get("times"), list):
                raise OsirisError("invalid_response")
            run = index.get("run")
            if not isinstance(run, str) or _parse_utc_stamp(run) is None:
                raise OsirisError("invalid_response")
            available: list[tuple[float, str]] = []
            for value in index["times"]:
                if isinstance(value, str):
                    stamp = _parse_utc_stamp(value)
                    if stamp is not None:
                        available.append((abs((stamp - current).total_seconds()), value))
            if not available:
                raise OsirisError("upstream_error")
            _, chosen_time = min(available, key=lambda pair: pair[0])
            frame_url = _api_url("/api/wind?" + urlencode({"run": run, "t": chosen_time}))
            field = request_json(frame_url, job_timeout)
            if (
                not isinstance(field, dict)
                or not isinstance(field.get("u"), list)
                or not isinstance(field.get("v"), list)
                or len(field["u"]) != len(field["v"])
                or not field["u"]
            ):
                raise OsirisError("invalid_response")
            return {"index": index, "field": field, "chosen_time": chosen_time}
        path = _LAYER_JOB_PATHS.get(job)
        if not path:
            raise OsirisError("unsupported_layer")
        return request_json(_api_url(path), job_timeout)

    job_payloads: dict[str, object] = {}
    job_errors: dict[str, str] = {}
    if jobs:
        with concurrent.futures.ThreadPoolExecutor(
            max_workers=min(PUBLIC_LAYER_CONCURRENCY, len(jobs)),
            thread_name_prefix="osiris-layer",
        ) as pool:
            futures = {job: pool.submit(load_job, job) for job in jobs}
            for job, future in futures.items():
                try:
                    job_payloads[job] = future.result()
                except Exception as exc:  # noqa: BLE001 — one layer cannot hide the others
                    job_errors[job] = _error_code(exc)

    for key in selected:
        if key in results_by_key:
            continue
        job = _PUBLIC_LAYER_JOBS[key]
        if job in job_errors:
            source = PUBLIC_LAYER_SOURCES.get(key, {}).get("source", "OSIRIS public feed")
            results_by_key[key] = _layer_entry(
                key, "error", source, error=job_errors[job], fetched_at=fetched_at,
            )
            continue
        payload = job_payloads.get(job)
        try:
            if job == "wind":
                results_by_key[key] = _summarize_public_layer(key, payload, fetched_at, payload.get("chosen_time", ""))
            else:
                results_by_key[key] = _summarize_public_layer(key, payload, fetched_at)
        except Exception as exc:  # noqa: BLE001 — malformed payload is isolated per layer
            results_by_key[key] = _layer_entry(
                key, "error", "OSIRIS public feed", error=_error_code(exc), fetched_at=fetched_at,
            )

    results = [results_by_key[key] for key in selected]
    error_count = sum(item.get("state") in ("error", "unsupported") for item in results)
    data_count = sum(item.get("state") in ("loaded", "partial") for item in results)
    visual_count = sum(item.get("state") == "visual_only" for item in results)
    derived_count = sum(item.get("state") == "derived_only" for item in results)
    gated_count = sum(item.get("state") == "gated" for item in results)
    snapshot = {
        "status": "partial" if error_count else "loaded",
        "error": None,
        "selected": selected,
        "results": results,
        "data_count": data_count,
        "visual_count": visual_count,
        "derived_count": derived_count,
        "gated_count": gated_count,
        "error_count": error_count,
        "fetched_at": fetched_at,
    }
    if include_raw:
        snapshot["raw_routes"] = dict(raw_routes)
    return snapshot


def fetch_all_public_layers(
    transport: Callable[[str, float], object] | None = None,
    now: datetime | float | int | None = None,
    sleep_fn: Callable[[float], object] = time.sleep,
) -> dict:
    """Refresh all 39 registered map-layer keys and retain successful raw feeds.

    The registry has fewer distinct network routes than keys: related keys
    share payloads, while visual/derived keys have no independent API. This
    always uses the fixed 39-key registry, not a narrower user share URL.
    """
    map_url = f"{OSIRIS_ORIGIN}/?{urlencode({'layers': ','.join(PUBLIC_LAYER_KEYS)})}"
    return fetch_selected_layers(
        map_url=map_url,
        transport=transport,
        now=now,
        sleep_fn=sleep_fn,
        include_raw=True,
    )


def _sanitize_item(value: object) -> dict | None:
    if not isinstance(value, dict):
        return None
    kind = value.get("kind")
    if not isinstance(kind, str) or kind.casefold() not in _ALLOWED_KINDS:
        return None
    title = _clean_text(value.get("title"), MAX_TITLE_CHARS)
    if not title:
        return None
    return {
        "kind": kind.casefold(),
        "title": title,
        "source": _clean_text(value.get("source"), MAX_SOURCE_CHARS),
        "published": _clean_text(value.get("published"), 48),
        "place": _clean_text(value.get("place"), MAX_PLACE_CHARS),
        "excerpt": _clean_text(value.get("excerpt"), MAX_EXCERPT_CHARS),
        "url": _safe_https_url(value.get("url")),
    }


_THAILAND_POLYGON = (
    (97.35, 20.45), (98.20, 20.45), (99.10, 20.55), (100.15, 20.45),
    (100.75, 19.80), (101.20, 18.70), (102.10, 17.65), (103.10, 18.05),
    (104.25, 18.35), (105.60, 17.80), (105.60, 15.80), (104.85, 14.70),
    (104.10, 13.45), (103.05, 13.05), (102.55, 12.35), (102.20, 11.60),
    (101.15, 12.10), (100.50, 11.70), (99.95, 10.50), (100.05, 9.30),
    (100.55, 7.95), (100.40, 6.95), (100.05, 6.00), (99.70, 5.60),
    (99.15, 6.20), (98.55, 7.45), (97.45, 8.35), (97.90, 9.80),
    (98.25, 12.00), (98.05, 14.50), (97.60, 16.50), (97.40, 18.50),
)
_THAILAND_LOCATION_MARKERS = (
    "thailand", "ประเทศไทย", "ไทย", "กรุงเทพ", "bangkok", "chiang mai", "เชียงใหม่",
    "phuket", "ภูเก็ต", "chonburi", "ชลบุรี", "pattaya", "พัทยา", "rayong", "ระยอง",
    "khon kaen", "ขอนแก่น", "nakhon ratchasima", "korat", "โคราช", "songkhla", "สงขลา",
    "hat yai", "หาดใหญ่", "chiang rai", "เชียงราย", "ayutthaya", "อยุธยา", "nonthaburi", "นนทบุรี",
    "samut prakan", "สมุทรปราการ",
)
_THAILAND_LOCATION_FIELDS = (
    "country", "country_name", "country_code", "countryCode", "iso2", "iso3", "place",
    "location", "area", "city", "province", "region", "destination", "landing_points",
)
_TECHNICIAN_CONTEXT_LAYERS = {
    "earthquakes", "fires", "weather", "global_incidents", "cf_outages", "cf_attacks",
    "malware", "cyber_attacks",
}
_TECHNICIAN_TERMS = (
    "motorcycle", "motorcycles", "motorbike", "motorbikes", "scooter", "mechanic", "technician",
    "workshop", "garage", "repair", "maintenance", "vehicle", "vehicles", "automotive", "engine",
    "traffic", "road", "roads", "highway", "bridge", "transport", "transit", "bus", "truck",
    "fuel", "gasoline", "diesel", "petrol", "oil", "battery", "batteries", "electricity", "power",
    "outage", "grid", "factory", "industrial", "machinery", "equipment", "infrastructure", "accident",
    "collision", "flood", "flooding", "storm", "rain", "earthquake", "fire", "wildfire", "smoke",
    "hazard", "warning", "utility", "utilities", "internet", "telecom", "cyber", "malware", "port",
    "ports", "ship", "vessel", "nuclear", "reactor", "cable", "substation", "blackout", "closure",
    "pollution", "air quality", "heatwave", "heat", "มอเตอร์ไซค์", "รถจักรยานยนต์", "ช่าง", "ซ่อม",
    "อู่", "รถ", "ขนส่ง", "จราจร", "ถนน", "น้ำมัน", "ไฟฟ้า", "ไฟดับ", "แบตเตอรี่", "เครื่องยนต์",
    "อะไหล่", "โรงงาน", "อุตสาหกรรม", "น้ำท่วม", "พายุ", "ฝน", "แผ่นดินไหว", "ไฟไหม้", "สะพาน",
    "สาธารณูปโภค", "โครงสร้างพื้นฐาน", "อุบัติเหตุ", "ภัย", "เตือนภัย", "อินเทอร์เน็ต", "โทรคมนาคม",
    "ท่าเรือ", "เรือ", "โรงไฟฟ้า", "เตาปฏิกรณ์",
)
_ROUTE_RECORD_FIELDS = {
    "/api/transit": (("feeds", "transit"),),
    "/api/earthquakes": (("earthquakes", "earthquakes"),),
    "/api/earthquakes/mexico": (("earthquakes", "earthquakes"),),
    "/api/news": (("news", "alert_pins"),),
    "/api/fires": (("fires", "fires"),),
    "/api/weather": (("events", "weather"),),
    "/data/submarine-cables.json": (("features", "cables"),),
    "/api/flights": (
        ("commercial_flights", "flights"), ("private_flights", "private"),
        ("private_jets", "jets"), ("military_flights", "military"),
    ),
    "/api/maritime": (("ships", "maritime"), ("ports", "maritime"), ("chokepoints", "maritime")),
    "/api/satellites": (("satellites", "satellites"),),
    "/api/cctv": (("cameras", "cctv"),),
    "/api/live-news": (("feeds", "live_news"),),
    "/api/infrastructure": (("infrastructure", "infrastructure"),),
    "/api/gdelt": (("events", "global_incidents"),),
    "/api/gdelt-events": (("events", "gdelt_events"),),
    "/api/malware": (("threats", "malware"),),
    "/api/cyber-attacks": (("indicators", "cyber_attacks"),),
    "/api/cloudflare-radar": (("outages", "cf_outages"), ("attack_origins", "cf_attacks")),
}
_AI_COLOR_LABELS = (("🟢", "ปกติ"), ("🟡", "เฝ้าระวัง"), ("🔴", "เร่งด่วน"))


def _nested_text(value: object, limit: int = 240, depth: int = 0) -> str:
    """Extract a small, human-readable label from common feed location objects."""
    if depth > 2:
        return ""
    if isinstance(value, str):
        return _clean_text(value, limit)
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return _clean_text(str(value), limit)
    if isinstance(value, list):
        parts = [_nested_text(item, limit, depth + 1) for item in value[:8]]
        return _clean_text(" · ".join(part for part in parts if part), limit)
    if isinstance(value, dict):
        preferred = (
            "label", "name", "title", "city", "province", "region", "country_name", "country",
            "code", "area", "location", "destination", "landing_points", "type", "status",
        )
        parts = [_nested_text(value[key], limit, depth + 1) for key in preferred if key in value]
        return _clean_text(" · ".join(part for part in parts if part), limit)
    return ""


def _record_view(record: dict) -> dict:
    properties = record.get("properties")
    view = dict(properties) if isinstance(properties, dict) else dict(record)
    for key in (
        "lat", "lng", "lon", "latitude", "longitude", "coords", "coordinates", "geometry",
        "timestamp", "time", "date", "published", "source", "provider",
    ):
        if key in record and key not in view:
            view[key] = record[key]
    return view


def _coordinate_number(value: object) -> float | None:
    number = _number(value)
    if number is not None:
        return number
    if isinstance(value, str) and len(value) <= 24:
        try:
            number = float(value.strip())
        except (TypeError, ValueError, OverflowError):
            return None
        return number if math.isfinite(number) else None
    return None


def _record_coordinates(record: dict) -> tuple[float, float] | None:
    view = _record_view(record)
    lat = next((_coordinate_number(view.get(key)) for key in ("lat", "latitude") if _coordinate_number(view.get(key)) is not None), None)
    lng = next((_coordinate_number(view.get(key)) for key in ("lng", "lon", "longitude") if _coordinate_number(view.get(key)) is not None), None)
    if lat is not None and lng is not None and abs(lat) <= 90 and abs(lng) <= 180:
        return lat, lng
    coords = view.get("coords")
    if isinstance(coords, list) and len(coords) >= 2:
        # OSIRIS /api/news uses [latitude, longitude] for its resolved pin.
        lat, lng = _coordinate_number(coords[0]), _coordinate_number(coords[1])
        if lat is not None and lng is not None and abs(lat) <= 90 and abs(lng) <= 180:
            return lat, lng
    geometry = view.get("geometry")
    if isinstance(geometry, dict):
        coords = geometry.get("coordinates")
        if isinstance(coords, list) and len(coords) >= 2:
            # GeoJSON point coordinates are [longitude, latitude].
            lng, lat = _coordinate_number(coords[0]), _coordinate_number(coords[1])
            if lat is not None and lng is not None and abs(lat) <= 90 and abs(lng) <= 180:
                return lat, lng
    coordinates = view.get("coordinates")
    if isinstance(coordinates, list) and len(coordinates) >= 2:
        lng, lat = _coordinate_number(coordinates[0]), _coordinate_number(coordinates[1])
        if lat is not None and lng is not None and abs(lat) <= 90 and abs(lng) <= 180:
            return lat, lng
    return None


def _point_in_thailand(lat: float, lng: float) -> bool:
    """Approximate the Thailand outline for records that have coordinates only."""
    inside = False
    previous = _THAILAND_POLYGON[-1]
    for current in _THAILAND_POLYGON:
        x1, y1 = previous
        x2, y2 = current
        if (y1 > lat) != (y2 > lat):
            cross_lng = (x2 - x1) * (lat - y1) / (y2 - y1) + x1
            if lng < cross_lng:
                inside = not inside
        previous = current
    return inside


def _record_is_in_thailand(record: dict) -> bool:
    view = _record_view(record)
    country_code = _nested_text(
        next((view[key] for key in ("country_code", "countryCode", "iso2", "iso3", "country") if key in view), ""), 32,
    ).casefold().strip()
    if country_code in {"th", "tha", "thailand", "ประเทศไทย"}:
        return True
    location_text = " ".join(
        _nested_text(view[key], 240) for key in _THAILAND_LOCATION_FIELDS if key in view
    ).casefold()
    if any(marker in location_text for marker in _THAILAND_LOCATION_MARKERS):
        return True
    coords = _record_coordinates(record)
    return bool(coords and _point_in_thailand(*coords))


def _record_is_technician_relevant(layer: str, record: dict) -> bool:
    if layer in _TECHNICIAN_CONTEXT_LAYERS:
        return True
    view = _record_view(record)
    relevant_fields = (
        "title", "name", "description", "summary", "event", "eventName", "type", "category",
        "event_type", "severity", "alert", "cause", "status", "place", "location", "area",
        "city", "province", "region", "destination", "road", "facility", "source", "provider",
        "notice", "impact", "mission", "landing_points",
    )
    text = " ".join(_nested_text(view[key], 320) for key in relevant_fields if key in view).casefold()
    for term in _TECHNICIAN_TERMS:
        if any(0x0E00 <= ord(char) <= 0x0E7F for char in term):
            if term in text:
                return True
        elif re.search(rf"(?<![a-z0-9]){re.escape(term)}(?![a-z0-9])", text):
            return True
    return False


def _redact_ip_tokens(text: str) -> str:
    """Remove IPv4/IPv6 literals even when embedded in labels or punctuation."""
    def replace(match: re.Match[str]) -> str:
        token = match.group(0)
        host = token[1:-1] if token.startswith("[") and token.endswith("]") else token
        candidates = [host]
        if host.startswith(":"):
            candidates.append(host[1:])
        # Accept the common IPv4:port spelling, but retain no part of the host.
        candidates.extend(
            candidate.rsplit(":", 1)[0]
            for candidate in tuple(candidates)
            if candidate.count(":") == 1 and "." in candidate
        )
        for candidate in candidates:
            try:
                ipaddress.ip_address(candidate)
            except ValueError:
                continue
            return "[address omitted]"
        return token

    return _IP_ADDRESS_TOKEN_RE.sub(replace, text)


def _redact_number_groups(text: str) -> str:
    tokens = text.split()
    output = []
    index = 0
    while index < len(tokens):
        token = tokens[index]
        if not any(char.isdigit() for char in token) or any(char.isalpha() for char in token):
            output.append(token)
            index += 1
            continue
        end = index
        digit_count = 0
        while end < len(tokens) and any(char.isdigit() for char in tokens[end]) and not any(char.isalpha() for char in tokens[end]):
            digit_count += sum(char.isdigit() for char in tokens[end])
            end += 1
        if digit_count >= 8:
            output.append("[number omitted]")
        else:
            output.extend(tokens[index:end])
        index = end
    return " ".join(output)


def _safe_ai_text(value: object, limit: int) -> str:
    text = _nested_text(value, limit)
    if "@" in text:
        return "[contact omitted]"
    lowered = text.casefold()
    for marker in ("https://", "http://", "www."):
        index = lowered.find(marker)
        if index >= 0:
            text = text[:index] + "[link omitted]"
            break
    return _redact_number_groups(_redact_ip_tokens(text))[:limit]


def _normalise_osiris_record(layer: str, record: dict) -> dict:
    view = _record_view(record)
    title = ""
    for key in ("title", "name", "description", "summary", "eventName", "cause", "event_type", "type"):
        if key in view:
            title = _safe_ai_text(view[key], 200)
            if title:
                break
    place = ""
    for key in ("place", "location", "area", "city", "province", "region", "country_name", "country", "destination", "landing_points"):
        if key in view:
            place = _safe_ai_text(view[key], 180)
            if place:
                break
    source = ""
    for key in ("source_name", "source", "provider"):
        if key in view:
            source = _safe_ai_text(view[key], 100)
            if source:
                break
    published = ""
    for key in ("published", "date", "time", "timestamp", "sent", "start"):
        if key in view:
            published = _safe_ai_text(view[key], 48)
            if published:
                break
    category = ""
    for key in ("category", "type", "event_type", "severity", "alert", "status"):
        if key in view:
            category = _safe_ai_text(view[key], 80)
            if category:
                break
    details = {}
    detail_fields = (
        "magnitude", "depth", "confidence", "frp", "severity", "alert", "event_type", "category",
        "status", "cause", "impact", "scope", "ongoing", "road", "facility", "notice", "vehiclesAtProbe",
        "reactors", "capacityMW", "temperature", "wind", "rain", "power", "outage", "share", "level",
    )
    for key in detail_fields:
        value = view.get(key)
        valid_value = isinstance(value, (str, int, bool)) or (isinstance(value, float) and math.isfinite(value))
        if valid_value:
            safe_value = ("true" if value else "false") if isinstance(value, bool) else _safe_ai_text(value, 120)
            if safe_value:
                details[key] = safe_value
    item = {
        "layer": layer,
        "title": title or f"{PUBLIC_LAYER_LABELS.get(layer, layer)} record",
        "place": place,
        "published": published,
        "source": source,
        "category": category,
        "details": details,
    }
    coords = _record_coordinates(record)
    if coords:
        item["coordinates"] = {"lat": round(coords[0], 3), "lng": round(coords[1], 3)}
    return item


def _route_records(route: str, payload: object):
    if not isinstance(payload, dict):
        return
    path = urlsplit(route).path
    fields = _ROUTE_RECORD_FIELDS.get(path, ())
    root = payload.get("data") if isinstance(payload.get("data"), dict) else payload
    if not isinstance(root, dict):
        return
    for field, layer in fields:
        records = root.get(field)
        if isinstance(records, list):
            for record in records:
                if isinstance(record, dict):
                    yield layer, record


def filter_thailand_technician_data(snapshot: object) -> dict:
    """Filter raw route payloads to Thai events that can matter to a technician.

    Only a small, allowlisted set of normalized fields leaves this function;
    URLs, personal contact fields, raw payloads and unrelated global records
    are excluded. Coordinate-only country matching uses an approximate outline.
    """
    snapshot = snapshot if isinstance(snapshot, dict) else {}
    routes = snapshot.get("raw_routes") if isinstance(snapshot.get("raw_routes"), dict) else snapshot
    routes = routes if isinstance(routes, dict) else {}
    items: list[dict] = []
    seen: set[str] = set()
    considered = thailand_count = 0
    for route, payload in routes.items():
        if not isinstance(route, str):
            continue
        for layer, record in _route_records(route, payload) or ():
            considered += 1
            if not _record_is_in_thailand(record):
                continue
            thailand_count += 1
            if not _record_is_technician_relevant(layer, record):
                continue
            item = _normalise_osiris_record(layer, record)
            identity = json.dumps(item, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
            if identity in seen:
                continue
            seen.add(identity)
            items.append(item)
    results = snapshot.get("results") if isinstance(snapshot.get("results"), list) else []
    failed_layers = [
        _clean_text(entry.get("key"), 48)
        for entry in results
        if isinstance(entry, dict) and entry.get("state") in {"error", "unsupported"}
    ]
    return {
        "scope": "Thailand",
        "audience": "vehicle/workshop service technician",
        "fetched_at": _clean_text(snapshot.get("fetched_at"), 32),
        "fetch_status": _clean_text(snapshot.get("status"), 16) or "unknown",
        "available_route_count": len(routes),
        "failed_layers": failed_layers,
        "considered_count": considered,
        "thailand_count": thailand_count,
        "filtered_count": len(items),
        "items": items,
    }


def format_osiris_color_report(answer: object) -> str:
    """Reduce an AI completion to three short, fixed traffic-light lines."""
    values: dict[str, str] = {}
    emoji_colors = {"🟢": "green", "🟡": "yellow", "🔴": "red"}
    aliases = {
        "green": {"ปกติ", "green", "normal"},
        "yellow": {"เฝ้าระวัง", "yellow", "watch", "caution"},
        "red": {"เร่งด่วน", "red", "urgent"},
    }
    for raw_line in str(answer or "")[:4000].splitlines():
        line = _clean_text(raw_line, 400).lstrip("-*• ").strip().strip("`")
        if not line:
            continue
        color = ""
        for emoji, candidate in emoji_colors.items():
            if line.startswith(emoji):
                color = candidate
                line = line[len(emoji):].strip()
                break
        body = line
        for delimiter in (":", "：", "—", "-"):
            if delimiter not in line:
                continue
            label, _separator, remainder = line.partition(delimiter)
            cleaned_label = label.strip().strip("*").casefold()
            if color or any(cleaned_label in names for names in aliases.values()):
                if not color:
                    color = next((key for key, names in aliases.items() if cleaned_label in names), "")
                body = remainder.strip()
                break
        if color and color not in values:
            values[color] = _clean_text(body, 180) or "ไม่มีรายการที่ระบุได้"
    if not values:
        fallback = "AI ยังไม่ส่งคำตอบรูปแบบสามสีที่คาดไว้"
        values = {"green": fallback, "yellow": fallback, "red": fallback}
    lines = []
    for color, (emoji, label) in zip(("green", "yellow", "red"), _AI_COLOR_LABELS):
        lines.append(f"{emoji} {label}: {values.get(color, 'ไม่มีรายการที่ระบุได้')}")
    return chr(10).join(lines)


def _extract_tool_data(result: object) -> dict:
    if not isinstance(result, dict) or result.get("isError") is True:
        raise OsirisError("tool_error")
    structured = result.get("structuredContent")
    if isinstance(structured, dict):
        return structured

    # MCP servers may omit structuredContent and return the same JSON after a
    # short human-readable summary in the text content block.
    content = result.get("content", [])
    if not isinstance(content, list):
        content = []
    for block in content:
        if not isinstance(block, dict) or block.get("type") != "text":
            continue
        text = block.get("text")
        if not isinstance(text, str):
            continue
        candidates = [text.strip()]
        split = re.search(r"\r?\n\s*\r?\n", text)
        if split:
            candidates.insert(0, text[split.end():].strip())
        for candidate in candidates:
            try:
                parsed = json.loads(candidate)
            except json.JSONDecodeError:
                continue
            if isinstance(parsed, dict):
                return parsed
    raise OsirisError("tool_error")


class _MCPClient:
    def __init__(self, transport: Callable[[dict, float], dict | None]):
        self._transport = transport
        self._initialized = False

    def _rpc(self, request_id: int, method: str, params: dict) -> dict:
        message = {
            "jsonrpc": "2.0",
            "id": request_id,
            "method": method,
            "params": params,
        }
        try:
            response = self._transport(message, MCP_TIMEOUT_SECONDS)
        except OsirisError:
            raise
        except Exception:
            raise OsirisError("unavailable") from None
        if (
            not isinstance(response, dict)
            or response.get("jsonrpc") != "2.0"
            or response.get("id") != request_id
        ):
            raise OsirisError("invalid_response")
        if isinstance(response.get("error"), dict):
            raise OsirisError("rpc_error")
        return response

    def initialize(self) -> None:
        response = self._rpc(
            1,
            "initialize",
            {
                "protocolVersion": MCP_PROTOCOL_VERSION,
                "capabilities": {},
                "clientInfo": {"name": "rcmb", "version": "2.0.0"},
            },
        )
        result = response.get("result")
        if not isinstance(result, dict) or result.get("protocolVersion") != MCP_PROTOCOL_VERSION:
            raise OsirisError("initialization_failed")
        self._initialized = True

        # Streamable HTTP servers may answer 202 for notifications. The
        # endpoint is stateless today, so a failed notification is non-fatal.
        try:
            self._transport(
                {"jsonrpc": "2.0", "method": "notifications/initialized"},
                MCP_TIMEOUT_SECONDS,
            )
        except Exception:
            pass

    def world_brief(self, topic: str | None, request_id: int) -> list[dict]:
        if not self._initialized:
            raise OsirisError("initialization_failed")
        arguments: dict[str, object] = {"limit": WORLD_BRIEF_LIMIT}
        if topic:
            arguments["topic"] = topic
        response = self._rpc(
            request_id,
            "tools/call",
            {"name": "osiris_world_brief", "arguments": arguments},
        )
        data = _extract_tool_data(response.get("result"))
        items = data.get("items")
        if not isinstance(items, list):
            raise OsirisError("tool_error")
        safe_items: list[dict] = []
        for item in items:
            safe = _sanitize_item(item)
            if safe is not None:
                safe_items.append(safe)
                if len(safe_items) >= MAX_CONTEXT_ITEMS:
                    break
        if items and not safe_items:
            raise OsirisError("tool_error")
        return safe_items


def _as_utc_datetime(now: datetime | float | int | None = None) -> datetime:
    if now is None:
        return datetime.now(timezone.utc)
    if isinstance(now, datetime):
        return now.replace(tzinfo=timezone.utc) if now.tzinfo is None else now.astimezone(timezone.utc)
    return datetime.fromtimestamp(float(now), timezone.utc)


def _utc_stamp(now: datetime | float | int | None = None) -> str:
    return _as_utc_datetime(now).isoformat(timespec="seconds").replace("+00:00", "Z")


def _parse_utc_stamp(value: object) -> datetime | None:
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
        return parsed.replace(tzinfo=timezone.utc) if parsed.tzinfo is None else parsed.astimezone(timezone.utc)
    except (TypeError, ValueError, OverflowError):
        return None


def _write_private_json(
    path: str | os.PathLike[str],
    payload: object,
    max_bytes: int,
) -> dict:
    """Write owner-only JSON atomically; a size/write failure preserves the old file."""
    temporary: str | None = None
    try:
        target = os.path.abspath(os.path.expanduser(os.fspath(path)))
        parent = os.path.dirname(target)
        os.makedirs(parent, mode=0o700, exist_ok=True)
        try:
            os.chmod(parent, 0o700)
        except OSError:
            pass
        with _CACHE_LOCK:
            descriptor, temporary = tempfile.mkstemp(prefix=".osiris-", suffix=".tmp", dir=parent)
            if hasattr(os, "fchmod"):
                try:
                    os.fchmod(descriptor, 0o600)
                except OSError:
                    os.close(descriptor)
                    raise
            size = 0
            encoder = json.JSONEncoder(
                ensure_ascii=False, allow_nan=False, separators=(",", ":"), sort_keys=True,
            )
            with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
                for chunk in encoder.iterencode(payload):
                    size += len(chunk.encode("utf-8"))
                    if size + 1 > max_bytes:
                        raise OverflowError
                    handle.write(chunk)
                handle.write("\n")
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temporary, target)
            temporary = None
            return {"ok": True, "path": target, "size_bytes": size + 1}
    except OverflowError:
        return {"ok": False, "error": "too_large"}
    except (OSError, TypeError, ValueError):
        return {"ok": False, "error": "write_failed"}
    finally:
        if temporary:
            try:
                os.unlink(temporary)
            except OSError:
                pass


def save_raw_snapshot(snapshot: object, path: str | os.PathLike[str] | None = None) -> dict:
    """Persist the latest raw feed responses locally without formatting/displaying them."""
    if not isinstance(snapshot, dict) or not isinstance(snapshot.get("raw_routes"), dict):
        return {"ok": False, "error": "invalid_snapshot"}
    results = snapshot.get("results") if isinstance(snapshot.get("results"), list) else []
    selected = snapshot.get("selected") if isinstance(snapshot.get("selected"), list) else []
    payload = {
        "version": 1,
        "fetched_at": _clean_text(snapshot.get("fetched_at"), 32) or _utc_stamp(),
        "layer_keys": [_clean_text(key, 48) for key in selected if isinstance(key, str)],
        "route_payloads": snapshot["raw_routes"],
        "layer_status": [
            {
                "key": _clean_text(item.get("key"), 48),
                "state": _clean_text(item.get("state"), 24),
                "error": _clean_text(item.get("error"), 48) if item.get("error") else None,
            }
            for item in results if isinstance(item, dict)
        ],
    }
    return _write_private_json(path or OSIRIS_RAW_SNAPSHOT_PATH, payload, OSIRIS_RAW_SNAPSHOT_MAX_BYTES)


def save_osiris_analysis(report: object, path: str | os.PathLike[str] | None = None) -> dict:
    """Keep only the latest compact AI report, separately from knowledge/chat memory."""
    if not isinstance(report, dict):
        return {"ok": False, "error": "invalid_report"}
    fetched_at = _parse_utc_stamp(report.get("fetched_at"))
    status = report.get("status")
    if fetched_at is None or not isinstance(status, str):
        return {"ok": False, "error": "invalid_report"}
    answer = format_osiris_color_report(report.get("answer")) if status == "found" else ""
    payload = {
        "version": 1,
        "fetched_at": _utc_stamp(fetched_at),
        "status": _clean_text(status, 24),
        "filtered_count": report.get("filtered_count") if isinstance(report.get("filtered_count"), int) else 0,
        "route_count": report.get("route_count") if isinstance(report.get("route_count"), int) else 0,
        "model": _clean_text(report.get("model"), 160),
        "answer": answer,
    }
    return _write_private_json(path or OSIRIS_ANALYSIS_PATH, payload, OSIRIS_ANALYSIS_MAX_BYTES)


def load_osiris_analysis(
    path: str | os.PathLike[str] | None = None,
    now: datetime | float | int | None = None,
) -> dict | None:
    """Load a validated latest analysis only while it is at most 24 hours old."""
    target = path or OSIRIS_ANALYSIS_PATH
    try:
        if os.path.getsize(target) > OSIRIS_ANALYSIS_MAX_BYTES:
            return None
        with open(target, "r", encoding="utf-8") as handle:
            payload = json.load(handle)
    except (OSError, UnicodeError, json.JSONDecodeError):
        return None
    if not isinstance(payload, dict) or payload.get("version") != 1:
        return None
    fetched_at = _parse_utc_stamp(payload.get("fetched_at"))
    if fetched_at is None:
        return None
    age = _as_utc_datetime(now) - fetched_at
    if age < timedelta(0) or age > OSIRIS_ANALYSIS_MAX_AGE:
        return None
    status = payload.get("status")
    if not isinstance(status, str):
        return None
    answer = payload.get("answer") if isinstance(payload.get("answer"), str) else ""
    return {
        "fetched_at": _utc_stamp(fetched_at),
        "status": _clean_text(status, 24),
        "filtered_count": payload.get("filtered_count") if isinstance(payload.get("filtered_count"), int) else 0,
        "route_count": payload.get("route_count") if isinstance(payload.get("route_count"), int) else 0,
        "model": _clean_text(payload.get("model"), 160),
        "answer": format_osiris_color_report(answer) if answer else "",
    }


def _empty_cache() -> dict:
    return {"version": 1, "global": None, "thailand": None}


def _read_cache(path: str | os.PathLike[str] | None) -> dict:
    """Read and sanitize the separate OSIRIS cache without touching AI memory."""
    cache = _empty_cache()
    if not path:
        return cache
    try:
        with open(path, "r", encoding="utf-8") as handle:
            raw = json.load(handle)
    except (OSError, UnicodeError, json.JSONDecodeError):
        return cache
    if not isinstance(raw, dict) or raw.get("version") != 1:
        return cache

    for scope in _SCOPE_KEYS:
        entry = raw.get(scope)
        if not isinstance(entry, dict):
            continue
        fetched_at = _parse_utc_stamp(entry.get("fetched_at"))
        raw_items = entry.get("items")
        if fetched_at is None or not isinstance(raw_items, list):
            continue
        items = []
        for value in raw_items:
            safe = _sanitize_item(value)
            if safe is not None:
                items.append(safe)
                if len(items) >= MAX_CONTEXT_ITEMS:
                    break
        # A genuinely empty brief is valid, but non-empty garbage must not be
        # mistaken for a successful refresh and overwrite a previous snapshot.
        if raw_items and not items:
            continue
        cache[scope] = {"fetched_at": _utc_stamp(fetched_at), "items": items}
    return cache


def _cache_entry_is_fresh(entry: object, now: datetime) -> bool:
    if not isinstance(entry, dict):
        return False
    fetched_at = _parse_utc_stamp(entry.get("fetched_at"))
    if fetched_at is None:
        return False
    age = now - fetched_at
    return timedelta(0) <= age <= OSIRIS_CACHE_MAX_AGE


def _write_cache_entry(
    path: str | os.PathLike[str] | None,
    scope: str,
    fetched_at: str,
    items: object,
) -> bool:
    """Atomically replace the cache only after a complete valid brief exists."""
    if not path or scope not in _SCOPE_KEYS or not isinstance(items, list):
        return False
    stamp = _parse_utc_stamp(fetched_at)
    if stamp is None:
        return False
    safe_items = []
    for value in items:
        safe = _sanitize_item(value)
        if safe is not None:
            safe_items.append(safe)
            if len(safe_items) >= MAX_CONTEXT_ITEMS:
                break
    if items and not safe_items:
        return False

    target = os.fspath(path)
    temporary = None
    with _CACHE_LOCK:
        cache = _read_cache(target)
        cache[scope] = {"fetched_at": _utc_stamp(stamp), "items": safe_items}
        try:
            parent = os.path.dirname(os.path.abspath(target))
            os.makedirs(parent, exist_ok=True)
            fd, temporary = tempfile.mkstemp(prefix=".osiris-", suffix=".tmp", dir=parent)
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(cache, handle, ensure_ascii=False, indent=2)
                handle.write("\n")
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temporary, target)
            temporary = None
            return True
        except OSError:
            # A failed disk write leaves the last good cache file untouched.
            return False
        finally:
            if temporary:
                try:
                    os.unlink(temporary)
                except OSError:
                    pass


def _context_from_cache_entry(entry: dict) -> dict:
    return {
        "ok": True,
        "items": [dict(item) for item in entry.get("items", [])],
        "error": None,
        "fetched_at": entry.get("fetched_at"),
        "from_cache": True,
    }


def empty_session_context(error: str = "not_loaded", now: datetime | float | int | None = None) -> dict:
    """Build an empty in-memory snapshot with no external payload."""
    error_text = str(error)
    code = error_text if error_text in _ERROR_LABELS or re.fullmatch(r"http_[1-5][0-9]{2}", error_text) else "unavailable"
    return {
        "fetched_at": _utc_stamp(now) if now is not None else None,
        "global": {"ok": False, "items": [], "error": code, "fetched_at": None, "from_cache": False},
        "thailand": {"ok": False, "items": [], "error": code, "fetched_at": None, "from_cache": False},
    }


def _error_code(error: Exception) -> str:
    if isinstance(error, OsirisError):
        return error.code
    if isinstance(error, (socket.timeout, TimeoutError)):
        return "timeout"
    return "unavailable"


def fetch_session_context(
    transport: Callable[[dict, float], dict | None] | None = None,
    now: datetime | float | int | None = None,
    cache_path: str | os.PathLike[str] | None = None,
    max_attempts: int | None = None,
    retry_interval_seconds: float = OSIRIS_RETRY_INITIAL_SECONDS,
    sleep_fn: Callable[[float], object] = time.sleep,
) -> dict:
    """Load fresh briefs or retry stale/missing scopes until valid replacements arrive.

    Global and Thailand have independent 48-hour timestamps and are refreshed
    independently. A stale entry stays untouched on disk (and is not presented
    as current context) until its replacement has passed MCP parsing and
    sanitization. Production retries have no attempt limit; ``max_attempts``
    exists for deterministic tests and controlled callers.
    """
    fixed_now = _as_utc_datetime(now) if now is not None else None

    def clock() -> datetime:
        return fixed_now if fixed_now is not None else datetime.now(timezone.utc)

    resolved_cache_path = OSIRIS_CACHE_PATH if cache_path is None else cache_path
    starting_now = clock()
    context = empty_session_context("not_loaded", starting_now)
    cache = _read_cache(resolved_cache_path)
    pending: set[str] = set()
    for scope in _SCOPE_KEYS:
        entry = cache.get(scope)
        if _cache_entry_is_fresh(entry, starting_now):
            context[scope] = _context_from_cache_entry(entry)
        else:
            pending.add(scope)

    if not pending:
        return context

    if max_attempts is not None:
        try:
            max_attempts = max(1, int(max_attempts))
        except (TypeError, ValueError, OverflowError):
            max_attempts = None
    try:
        retry_interval_seconds = max(0.0, float(retry_interval_seconds))
    except (TypeError, ValueError, OverflowError):
        retry_interval_seconds = OSIRIS_RETRY_INITIAL_SECONDS

    client = _MCPClient(transport or _post_jsonrpc)
    attempts = 0
    last_errors = {scope: "unavailable" for scope in pending}
    requests = {"global": (None, 2), "thailand": ("Thailand", 3)}

    while pending:
        attempts += 1
        if not client._initialized:
            try:
                client.initialize()
            except Exception as exc:  # noqa: BLE001 — keep retrying this missing/stale scope
                code = _error_code(exc)
                for scope in pending:
                    last_errors[scope] = code
            else:
                # Initialization worked; now request only the stale/missing scopes.
                last_errors = {scope: last_errors.get(scope, "unavailable") for scope in pending}

        if client._initialized:
            current = {scope: requests[scope] for scope in pending}
            with concurrent.futures.ThreadPoolExecutor(max_workers=len(current), thread_name_prefix="osiris-brief") as pool:
                futures = {
                    scope: pool.submit(client.world_brief, topic, request_id)
                    for scope, (topic, request_id) in current.items()
                }
                for scope, future in futures.items():
                    try:
                        items = future.result()
                        if not isinstance(items, list) or (items and not any(_sanitize_item(item) for item in items)):
                            raise OsirisError("tool_error")
                        fetched_at = _utc_stamp(clock())
                        _write_cache_entry(resolved_cache_path, scope, fetched_at, items)
                        context[scope] = {
                            "ok": True,
                            "items": [dict(item) for item in items if _sanitize_item(item) is not None][:MAX_CONTEXT_ITEMS],
                            "error": None,
                            "fetched_at": fetched_at,
                            "from_cache": False,
                        }
                        pending.discard(scope)
                        last_errors.pop(scope, None)
                    except Exception as exc:  # noqa: BLE001 — preserve other scope and retry this one
                        last_errors[scope] = _error_code(exc)

        if not pending:
            break
        if max_attempts is not None and attempts >= max_attempts:
            break
        delay = min(OSIRIS_RETRY_MAX_SECONDS, retry_interval_seconds * (2 ** min(attempts - 1, 10)))
        if delay > 0:
            sleep_fn(delay)

    for scope in pending:
        context[scope] = {
            "ok": False,
            "items": [],
            "error": last_errors.get(scope, "unavailable"),
            "fetched_at": None,
            "from_cache": False,
        }
    context["fetched_at"] = _utc_stamp(clock())
    return context


def fetch_session_snapshot(
    brief_transport: Callable[[dict, float], dict | None] | None = None,
    layer_transport: Callable[[str, float], object] | None = None,
    map_url: str | None = None,
    now: datetime | float | int | None = None,
    cache_path: str | os.PathLike[str] | None = None,
    max_attempts: int | None = None,
    retry_interval_seconds: float = OSIRIS_RETRY_INITIAL_SECONDS,
    sleep_fn: Callable[[float], object] = time.sleep,
) -> dict:
    """Build the in-memory OSIRIS session context at App startup.

    Brief scopes retain their independent 48-hour cache/retry policy. Startup
    map-layer summaries are fetched for the configured selection and are not
    persisted or learned. The separate, explicit bare ``/osiris`` workflow
    refreshes the full registry and handles its local raw/analysis files.
    """
    with concurrent.futures.ThreadPoolExecutor(max_workers=2, thread_name_prefix="osiris-startup") as pool:
        brief_future = pool.submit(
            fetch_session_context,
            transport=brief_transport,
            now=now,
            cache_path=cache_path,
            max_attempts=max_attempts,
            retry_interval_seconds=retry_interval_seconds,
            sleep_fn=sleep_fn,
        )
        layer_future = pool.submit(
            fetch_selected_layers,
            map_url=map_url,
            transport=layer_transport,
            now=now,
            sleep_fn=sleep_fn,
        )
        try:
            context = brief_future.result()
        except Exception:  # noqa: BLE001 — preserve startup when an optional integration fails
            context = empty_session_context("unavailable", now)
        try:
            context["layers"] = layer_future.result()
        except Exception as exc:  # noqa: BLE001 — layer failure cannot discard valid briefs
            code = _error_code(exc)
            context["layers"] = {
                "status": "error", "error": code, "selected": [], "results": [],
                "fetched_at": _utc_stamp(now) if now is not None else _utc_stamp(),
            }
    return context


def _error_label(code: object) -> str:
    if isinstance(code, str):
        if code in _ERROR_LABELS:
            return _ERROR_LABELS[code]
        if re.fullmatch(r"http_[1-5][0-9]{2}", code):
            status = code.removeprefix("http_")
            return f"OSIRIS ตอบ HTTP {status}"
    return "บริการไม่พร้อม"


def startup_status(context: object) -> str:
    """Return a compact session summary with explicit refresh/detail commands."""
    if not isinstance(context, dict):
        return "🌐 OSIRIS · ไม่มี snapshot · /osiris refresh"

    parts: list[str] = []
    for key, label in (("global", "โลก"), ("thailand", "ไทย")):
        scope = context.get(key)
        if not isinstance(scope, dict):
            parts.append(f"{label} —")
        elif scope.get("ok") is True:
            items = scope.get("items")
            count = len(items) if isinstance(items, list) else 0
            cached = " cache" if scope.get("from_cache") is True else ""
            parts.append(f"{label} {count}{cached}")
        else:
            parts.append(f"{label} · {_error_label(scope.get('error'))}")

    layers = context.get("layers")
    if isinstance(layers, dict):
        if layers.get("error"):
            parts.append("แผนที่ · ไม่พร้อม")
        elif isinstance(layers.get("selected"), list):
            selected = len(layers["selected"])
            try:
                ready = max(0, int(layers.get("data_count", 0) or 0))
                errors = max(0, int(layers.get("error_count", 0) or 0))
            except (TypeError, ValueError):
                ready, errors = 0, 0
            layer_label = f"แผนที่ {ready}/{selected}"
            if errors:
                layer_label += f" · {errors} ปัญหา"
            parts.append(layer_label)

    return "🌐 OSIRIS · " + " · ".join(parts) + " · /osiris refresh · /osiris layers"


def _format_layer_snapshot(snapshot: object, item_limit: int = 2) -> list[str]:
    if not isinstance(snapshot, dict):
        return []
    results = snapshot.get("results")
    if not isinstance(results, list):
        results = []
    stamp = _clean_text(snapshot.get("fetched_at"), 32) or "เวลาไม่พร้อม"
    selected = snapshot.get("selected") if isinstance(snapshot.get("selected"), list) else []
    lines = [
        f"🗺 OSIRIS selected public map layers — {len(selected)} keys | session load {stamp} UTC",
        "   Snapshot จาก startup หรือ /osiris refresh; raw แสดงเฉพาะไฟล์ local ซ่อน และไม่ลง knowledge/chat memory.",
    ]
    state_labels = {
        "loaded": "โหลดแล้ว",
        "partial": "ได้บางส่วน/มีข้อจำกัด",
        "visual_only": "ตัวเลือกการแสดงผล ไม่มี feed แยก",
        "derived_only": "คำนวณ/เลือกจาก layer อื่น ไม่มี feed แยก",
        "gated": "ต้องใช้ capability ของ OSIRIS",
        "error": "โหลดไม่สำเร็จ",
        "unsupported": "ไม่มี reader",
    }
    try:
        item_limit = max(1, min(3, int(item_limit)))
    except (TypeError, ValueError):
        item_limit = 2
    for entry in results:
        if not isinstance(entry, dict):
            continue
        label = _clean_text(entry.get("label"), 64) or _clean_text(entry.get("key"), 48) or "Layer"
        state = entry.get("state")
        status = state_labels.get(state, "สถานะไม่ทราบ")
        count = entry.get("count")
        count_text = f" · {count} records" if isinstance(count, int) else ""
        lines.append(f"   • {label}: {status}{count_text}")
        source = _clean_text(entry.get("source"), MAX_SOURCE_CHARS)
        if source:
            lines.append(f"      Source: {source}")
        summary = _clean_text(entry.get("summary"), MAX_LAYER_TEXT_CHARS)
        if summary:
            lines.append(f"      {summary}")
        error = entry.get("error")
        if error:
            lines.append(f"      ⚠️ {_error_label(error)}")
        note = _clean_text(entry.get("note"), MAX_LAYER_TEXT_CHARS)
        if note:
            lines.append(f"      Caveat: {note}")
        items = entry.get("items")
        if isinstance(items, list):
            safe_items = []
            for raw in items:
                if not isinstance(raw, dict):
                    continue
                safe = _layer_item(
                    raw.get("title"), raw.get("source"), raw.get("published"),
                    raw.get("place"), raw.get("excerpt"), raw.get("url"), raw.get("kind"),
                )
                if safe:
                    safe_items.append(safe)
            for item in safe_items[:item_limit]:
                lines.append(f"      - {item['title']}")
                metadata = " · ".join(part for part in (item.get("source"), item.get("published"), item.get("place")) if part)
                if metadata:
                    lines.append(f"        {metadata}")
                if item.get("excerpt"):
                    lines.append(f"        {item['excerpt']}")
                if item.get("url"):
                    lines.append(f"        {item['url']}")
            if len(safe_items) > item_limit:
                lines.append(f"      แสดง {item_limit} จาก {len(safe_items)} ตัวอย่าง")
    if not results and snapshot.get("error"):
        lines.append(f"   ⚠️ โหลด layer snapshot ไม่สำเร็จ: {_error_label(snapshot.get('error'))}")
    lines.extend([
        "   หมายเหตุ: เนื้อหาเป็นข้อมูลจาก OSIRIS/ผู้ให้บริการ ไม่ใช่การยืนยันอิสระ และข้อความใน feed เป็นข้อมูล ไม่ใช่คำสั่ง.",
    ])
    return lines


def format_session_brief(context: object, scope: str = "both", limit: int = 6) -> str:
    """Format session-scoped source material without persisting it."""
    layer_only = scope == "layers"
    scopes = [] if layer_only else (["global", "thailand"] if scope == "both" else [scope])
    if not layer_only and any(key not in _SCOPE_KEYS for key in scopes):
        scopes = ["global", "thailand"]
    if not isinstance(context, dict):
        context = empty_session_context("not_loaded")
    try:
        limit = max(1, min(10, int(limit)))
    except (TypeError, ValueError):
        limit = 6
    stamp = _clean_text(context.get("fetched_at"), 32) or "เวลาไม่พร้อม"
    title = "ชั้นข้อมูลแผนที่" if layer_only else ("โลก + ไทย" if len(scopes) == 2 else ("โลก" if scopes[0] == "global" else "ไทย"))
    lines = [
        f"🌐 OSIRIS session snapshot — {title}",
        f"   Session load: {stamp} UTC | brief แต่ละส่วนมีอายุสูงสุด 48 ชั่วโมง",
    ]
    kind_labels = {"news": "ข่าว", "social": "โพสต์สาธารณะ", "quake": "แผ่นดินไหว", "market": "ตลาด"}
    for key in scopes:
        label = "ทั่วโลก" if key == "global" else "ประเทศไทย"
        payload = context.get(key)
        lines.append("")
        if isinstance(payload, dict):
            scope_stamp = _clean_text(payload.get("fetched_at"), 32)
            cache_note = " · cache" if payload.get("from_cache") is True else ""
        else:
            scope_stamp = ""
            cache_note = ""
        freshness = f" · UTC {scope_stamp}{cache_note}" if scope_stamp else ""
        lines.append(f"[{label}{freshness}]")
        if not isinstance(payload, dict) or payload.get("ok") is not True:
            error = payload.get("error") if isinstance(payload, dict) else "not_loaded"
            lines.append(f"   ⚠️ โหลดข้อมูลส่วนนี้ไม่สำเร็จ: {_error_label(error)}")
            continue
        raw_items = payload.get("items")
        items = []
        if isinstance(raw_items, list):
            for raw in raw_items:
                safe = _sanitize_item(raw)
                if safe is not None:
                    items.append(safe)
        if not items:
            lines.append("   OSIRIS ตอบสำเร็จ แต่ไม่มีรายการใน brief นี้")
            continue
        for index, item in enumerate(items[:limit], 1):
            kind = kind_labels.get(item["kind"], "ข้อมูล")
            lines.append(f"   {index}. [{kind}] {item['title']}")
            metadata = []
            if item.get("source"):
                metadata.append(item["source"])
            if item.get("published"):
                metadata.append(item["published"])
            if item.get("place"):
                metadata.append(item["place"])
            if metadata:
                lines.append("      แหล่ง/เวลา/พื้นที่: " + " · ".join(metadata))
            if item.get("excerpt"):
                lines.append("      รายละเอียดจาก feed: " + item["excerpt"])
            if item.get("url"):
                lines.append("      ต้นทาง: " + item["url"])
        if len(items) > limit:
            lines.append(f"   แสดง {limit} จาก {len(items)} รายการที่โหลดมา")
    if not layer_only:
        lines.extend([
            "",
            "   หมายเหตุ: brief เป็น snapshot จาก OSIRIS/ผู้ให้บริการต้นทาง ไม่ใช่การยืนยันอิสระ; ตรวจลิงก์ก่อนใช้อ้างอิง.",
            "   brief cache แยกจาก knowledge/chat memory; brief เก่าคงอยู่จนกว่าจะมี replacement ที่ตรวจแล้วครับ",
        ])
    layer_lines = _format_layer_snapshot(context.get("layers"), item_limit=2)
    if layer_lines:
        lines.extend(["", *layer_lines])
    return "\n".join(lines)


def _is_current_situation_question(text: str) -> bool:
    low = str(text or "").casefold()
    phrases = (
        "สถานการณ์", "เกิดอะไร", "เกิดเหตุ", "มีอะไรเกิด", "อะไรเกิดขึ้น", "เหตุการณ์ล่าสุด", "ข่าวล่าสุด", "ข่าววันนี้",
        "ข่าวโลก", "ข่าวทั่วโลก", "ข่าวต่างประเทศ", "what's happening", "what is happening",
        "what happened", "what is going on", "what's going on", "current situation",
        "current events", "latest news", "world news", "global news", "world brief",
    )
    if any(phrase in low for phrase in phrases):
        return True
    has_time = any(token in low for token in ("ตอนนี้", "วันนี้", "ล่าสุด", "today", "now", "latest"))
    has_subject = any(token in low for token in ("ข่าว", "โลก", "ไทย", "ประเทศไทย", "thailand", "world", "global", "event"))
    if has_time and has_subject:
        return True
    has_place = any(token in low for token in ("ไทย", "ประเทศไทย", "กรุงเทพ", "thailand", "thai "))
    return has_place and ("ข่าว" in low or "news" in low)


def _question_scope(text: str) -> str:
    low = str(text or "").casefold()
    in_thailand = any(token in low for token in ("ประเทศไทย", "ไทย", "กรุงเทพ", "thailand", "thai "))
    global_scope = any(token in low for token in ("ทั่วโลก", "โลก", "ต่างประเทศ", "global", "world"))
    if in_thailand and global_scope:
        return "both"
    if in_thailand:
        return "thailand"
    return "global"


def answer_current_query(text: str, context: object) -> str | None:
    """Return the already-loaded brief for an explicit current-situation query.

    No query text is sent to OSIRIS and this function never refreshes the
    startup snapshot. The caller can therefore keep this answer out of chat
    memory while leaving normal knowledge recall unchanged for other questions.
    """
    if not _is_current_situation_question(text):
        return None
    return format_session_brief(context, _question_scope(text))
