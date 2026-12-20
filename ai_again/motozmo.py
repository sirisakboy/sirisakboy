# -*- coding: utf-8 -*-
"""Opt-in, read-only Motozmo motorcycle-repair retrieval over local MCP stdio.

The npm server runs as a local child process. Its search is performed against
its in-memory copy of public Motozmo articles; the user's question is not sent
to the Motozmo website. Returned article text is untrusted, sanitized, kept
short, cited, and never promoted to owner-taught knowledge.
"""

from __future__ import annotations

import atexit
import html
import json
import os
import queue
import re
import shutil
import signal
import subprocess
import threading
import time
import unicodedata
from typing import Callable
from urllib.parse import urlsplit


PACKAGE_NAME = "motozmo-mcp"
PACKAGE_VERSION = "1.0.5"
MOTOZMO_HOSTS = {"motozmo.com", "www.motozmo.com"}
MOTOZMO_SOURCE = "Motozmo (motozmo.com)"
MCP_PROTOCOL_VERSION = "2025-03-26"
MCP_SUPPORTED_PROTOCOL_VERSIONS = {"2025-03-26", "2024-11-05", "2024-10-07"}
MCP_STARTUP_TIMEOUT_SECONDS = 18.0
MCP_TOOL_TIMEOUT_SECONDS = 10.0
MAX_MCP_LINE_BYTES = 256 * 1024
MAX_MCP_PENDING_MESSAGES = 32
MOTOZMO_NODE_HEAP_MB = 256
MAX_INPUT_CHARS = 500
MAX_SEARCH_QUERY_CHARS = 180
MAX_TITLE_CHARS = 220
MAX_EXCERPT_CHARS = 1200
MAX_URL_CHARS = 2048

MOTOZMO_SERVER_ENV = "AI_AGAIN_MOTOZMO_SERVER"
MOTOZMO_NODE_ENV = "AI_AGAIN_MOTOZMO_NODE"
MOTOZMO_ENABLED_ENV = "AI_AGAIN_MOTOZMO"
DEFAULT_SERVER_PATH = os.path.join(
    os.path.dirname(os.path.abspath(__file__)),
    "node_modules",
    PACKAGE_NAME,
    "server.js",
)

_ANSI_RE = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]")

# Keep matching narrow: this source is for repair/maintenance questions, not
# generic motorcycle discussion, news, current prices, or gear reviews.
_MOTORCYCLE_TERMS = (
    "motorcycle", "motor bike", "motorbike", "motor scooter", "scooter", "bike",
    "มอเตอร์ไซค์", "มอไซค์", "มอไซ", "รถจักรยานยนต์", "รถมอเตอร์ไซค์", "สกู๊ตเตอร์",
)
_REPAIR_INTENT_TERMS = (
    "repair", "fix", "troubleshoot", "diagnos", "mainten", "service", "replace",
    "change", "changing", "adjust", "inspect", "check", "clean", "bleed", "install",
    "how to", "how do i", "won't start", "wont start", "not starting", "hard to start",
    "stall", "overheat", "leak", "broken", "fault", "noise", "vibration", "symptom",
    "ซ่อม", "แก้", "ตรวจ", "เช็ก", "เช็ค", "บำรุง", "ดูแลรักษา", "เปลี่ยน", "ถ่าย",
    "ปรับ", "ตั้ง", "ล้าง", "เติม", "ไล่ลม", "สตาร์ท", "ติดยาก", "ไม่ติด", "ไม่ทำงาน",
    "เสีย", "พัง", "รั่ว", "เสียงดัง", "กระตุก", "สั่น", "ร้อน", "อาการ", "ปัญหา",
    "ฝืด", "หลวม", "แน่น", "วิธี", "ทำยังไง", "อย่างไร", "ยังไง",
)
_NON_REPAIR_QUERY_TERMS = (
    "price", "cost", "quote", "pricing", "ราคา", "ค่าใช้จ่าย", "เท่าไร", "เท่าไหร่",
)
_MOTORCYCLE_PART_TERMS = (
    "engine oil", "oil change", "spark plug", "carburetor", "carb", "chain", "sprocket",
    "clutch", "brake", "battery", "fuel injection", "injector", "valve clearance", "valve",
    "coolant", "tire", "tyre", "suspension", "starter", "ignition", "wiring", "fuse",
    "headlight", "gear shift", "motorcycle engine", "น้ำมันเครื่อง", "หัวเทียน", "คาร์บู",
    "โซ่สเตอร์", "โซ่", "สเตอร์", "คลัตช์", "ครัช", "เบรก", "แบตเตอรี่", "หัวฉีด",
    "ตั้งวาล์ว", "วาล์ว", "น้ำยาหล่อเย็น", "ระบายความร้อน", "ยาง", "โช้ค", "โช๊ค",
    "คันสตาร์ท", "มอเตอร์สตาร์ท", "ระบบไฟ", "สายไฟ", "ฟิวส์", "ไฟหน้า", "เกียร์",
    "เครื่องยนต์", "เครื่องไม่ติด", "ไดชาร์จ", "สายพาน", "ล้อ", "น้ำมันเบรก",
)

# The package's search splits on spaces and does not transliterate Thai. Build
# a small English keyword query from recognized repair terms instead of passing
# the user's full sentence (which might contain names or other private details).
_SEARCH_EXPANSIONS = (
    ("สตาร์ทไม่ติด", "starting won't start battery ignition spark plug"),
    ("ไม่ติด", "starting troubleshooting battery ignition"),
    ("ติดยาก", "hard starting battery spark plug fuel"),
    ("น้ำมันเครื่อง", "engine oil oil change"),
    ("oil change", "engine oil oil change"),
    ("engine oil", "engine oil oil change"),
    ("โซ่สเตอร์", "chain sprocket slack adjustment"),
    ("โซ่", "chain tension sprocket"),
    ("chain", "chain tension sprocket"),
    ("หัวเทียน", "spark plug ignition"),
    ("spark plug", "spark plug ignition"),
    ("คาร์บู", "carburetor fuel mixture"),
    ("carburetor", "carburetor fuel mixture"),
    ("เบรก", "brake inspection pads bleeding"),
    ("brake", "brake inspection pads bleeding"),
    ("คลัตช์", "clutch adjustment"),
    ("ครัช", "clutch adjustment"),
    ("clutch", "clutch adjustment"),
    ("แบตเตอรี่", "battery charging electrical"),
    ("battery", "battery charging electrical"),
    ("หัวฉีด", "fuel injection injector"),
    ("fuel injection", "fuel injection injector"),
    ("ตั้งวาล์ว", "valve clearance adjustment"),
    ("valve", "valve clearance adjustment"),
    ("น้ำยาหล่อเย็น", "coolant overheating cooling system"),
    ("ร้อน", "overheating cooling system coolant"),
    ("coolant", "coolant overheating cooling system"),
    ("ยาง", "tire pressure inspection"),
    ("tire", "tire pressure inspection"),
    ("tyre", "tire pressure inspection"),
    ("โช้ค", "suspension shock absorber"),
    ("โช๊ค", "suspension shock absorber"),
    ("suspension", "suspension shock absorber"),
    ("ระบบไฟ", "electrical wiring fuse"),
    ("สายไฟ", "electrical wiring fuse"),
    ("wiring", "electrical wiring fuse"),
    ("fuse", "electrical wiring fuse"),
    ("ไฟหน้า", "headlight electrical wiring"),
    ("headlight", "headlight electrical wiring"),
    ("เกียร์", "gear shifting transmission"),
    ("gear", "gear shifting transmission"),
    ("น้ำมันเบรก", "brake fluid bleeding"),
    ("ถ่าย", "oil change maintenance"),
    ("ซ่อม", "repair troubleshooting"),
    ("repair", "repair troubleshooting"),
    ("แก้", "repair troubleshooting"),
    ("troubleshoot", "repair troubleshooting"),
    ("บำรุง", "maintenance service"),
    ("mainten", "maintenance service"),
    ("ปรับ", "adjustment inspection"),
    ("adjust", "adjustment inspection"),
    ("เปลี่ยน", "replacement maintenance"),
    ("replace", "replacement maintenance"),
    ("วิธี", "repair maintenance how to"),
    ("how to", "repair maintenance how to"),
    ("สตาร์ท", "starting starter ignition"),
    ("starter", "starting starter ignition"),
    ("engine", "engine troubleshooting maintenance"),
)


class MotozmoError(RuntimeError):
    """Safe internal error code; raw MCP/tool output is never surfaced."""

    def __init__(self, code: str):
        self.code = code if code in {
            "not_configured", "startup_failed", "timeout", "process_exited",
            "invalid_response", "response_too_large", "rpc_error", "tool_error",
        } else "unavailable"
        super().__init__(self.code)


def _env_enabled() -> bool:
    """Opt-in fails closed: only an explicit affirmative value enables the source."""
    value = os.environ.get(MOTOZMO_ENABLED_ENV)
    return bool(value and value.strip().casefold() in {"1", "true", "on", "yes"})


def is_enabled() -> bool:
    """Return whether the owner explicitly opted in to local Motozmo retrieval."""
    return _env_enabled()


def _clean_text(value: object, limit: int, *, multiline: bool = False) -> str:
    if not isinstance(value, str):
        return ""
    text = html.unescape(_ANSI_RE.sub("", value))
    cleaned: list[str] = []
    for char in text:
        if char == "\n" and multiline:
            cleaned.append("\n")
        elif char in "\r\t":
            cleaned.append(" ")
        elif unicodedata.category(char).startswith("C"):
            # Drop ANSI leftovers, bidi controls, zero-width formatting, and
            # other control/private/unassigned code points before display.
            continue
        else:
            cleaned.append(char)
    text = "".join(cleaned)
    if multiline:
        lines = [" ".join(line.split()) for line in text.split("\n")]
        compact: list[str] = []
        for line in lines:
            if line:
                compact.append(line)
            elif compact and compact[-1] != "":
                compact.append("")
        text = "\n".join(compact).strip()
    else:
        text = " ".join(text.split())
    return text[:limit].strip()


def _clean_source_text(value: object, limit: int, *, multiline: bool = False) -> str:
    if not isinstance(value, str):
        return ""
    text = html.unescape(value)
    text = re.sub(r"<script\b[^>]*>[\s\S]*?</script\s*>", " ", text, flags=re.IGNORECASE)
    text = re.sub(r"<style\b[^>]*>[\s\S]*?</style\s*>", " ", text, flags=re.IGNORECASE)
    text = re.sub(r"<[^>]{0,500}>", " ", text)
    return _clean_text(text, limit, multiline=multiline)


def _valid_package_server(path: str) -> bool:
    if not path or not os.path.isfile(path):
        return False
    manifest_path = os.path.join(os.path.dirname(path), "package.json")
    try:
        with open(manifest_path, "r", encoding="utf-8") as handle:
            manifest = json.load(handle)
    except (OSError, json.JSONDecodeError, UnicodeDecodeError):
        return False
    return (
        isinstance(manifest, dict)
        and manifest.get("name") == PACKAGE_NAME
        and manifest.get("version") == PACKAGE_VERSION
    )


def _configured_server_path() -> str:
    path = os.environ.get(MOTOZMO_SERVER_ENV, "").strip() or DEFAULT_SERVER_PATH
    return os.path.abspath(os.path.expanduser(path))


def _configured_node_path() -> str:
    command = os.environ.get(MOTOZMO_NODE_ENV, "node").strip() or "node"
    resolved = shutil.which(command)
    if resolved:
        return os.path.abspath(resolved)
    if os.path.isabs(command) and os.path.isfile(command) and os.access(command, os.X_OK):
        return os.path.abspath(command)
    return ""


def config_status() -> dict:
    """Return safe readiness metadata without starting Node or making requests."""
    enabled = is_enabled()
    server_path = _configured_server_path()
    node_path = _configured_node_path()
    server_ok = _valid_package_server(server_path)
    ready = bool(enabled and server_ok and node_path)
    if not enabled:
        status = "opt_in_required"
        detail = "ปิดโดยค่าเริ่มต้น — ตั้ง AI_AGAIN_MOTOZMO=1 หลังติดตั้งและตรวจสอบแพ็กเกจ"
    elif not node_path:
        status = "not_configured"
        detail = "ไม่พบ Node.js; ต้องใช้ Node.js 20 ขึ้นไป"
    elif not server_ok:
        status = "not_configured"
        detail = "ยังไม่พบ motozmo-mcp@1.0.5 — ติดตั้งด้วย npm ci --ignore-scripts"
    else:
        status = "ready"
        detail = "พร้อมค้นคู่มือซ่อมมอเตอร์ไซค์ผ่าน local MCP (อ่านอย่างเดียว)"
    return {
        "enabled": enabled,
        "installed": bool(server_ok),
        "node_available": bool(node_path),
        "ready": ready,
        "status": status,
        "detail": detail,
    }


def is_motorcycle_repair_query(query: str) -> bool:
    """Only route repair/maintenance questions likely to match Motozmo."""
    if not isinstance(query, str) or not query.strip():
        return False
    low = query.casefold()
    if any(term in low for term in _NON_REPAIR_QUERY_TERMS):
        return False
    has_repair_intent = any(term in low for term in _REPAIR_INTENT_TERMS)
    if not has_repair_intent:
        return False
    has_motorcycle_context = any(term in low for term in _MOTORCYCLE_TERMS)
    has_motorcycle_part = any(term in low for term in _MOTORCYCLE_PART_TERMS)
    return has_motorcycle_context or has_motorcycle_part


def build_search_query(query: str) -> str:
    """Build a short, non-identifying English keyword query for the local MCP."""
    raw = _clean_text(query, MAX_INPUT_CHARS)
    low = raw.casefold()
    words: list[str] = ["motorcycle"]
    for trigger, expansion in _SEARCH_EXPANSIONS:
        if trigger in low:
            words.extend(re.findall(r"[a-z0-9]+", expansion.casefold()))
    words.extend(("repair", "maintenance"))
    unique: list[str] = []
    seen: set[str] = set()
    for word in words:
        if word and word not in seen:
            seen.add(word)
            unique.append(word)
    return " ".join(unique)[:MAX_SEARCH_QUERY_CHARS]


def _safe_article_url(value: object) -> str:
    if not isinstance(value, str) or not value or len(value) > MAX_URL_CHARS:
        return ""
    if _clean_text(value, MAX_URL_CHARS) != value or any(char.isspace() for char in value):
        return ""
    try:
        parts = urlsplit(value)
        if (
            parts.scheme.casefold() != "https"
            or (parts.hostname or "").casefold() not in MOTOZMO_HOSTS
            or parts.port not in (None, 443)
            or parts.username
            or parts.password
            or parts.query
            or parts.fragment
            or not parts.path.startswith("/")
        ):
            return ""
    except ValueError:
        return ""
    return value


def _safe_subprocess_environment() -> dict[str, str]:
    """Do not inherit API keys, cloud credentials, or arbitrary app settings."""
    allowed = (
        "PATH", "SYSTEMROOT", "WINDIR", "TEMP", "TMP", "TMPDIR", "LANG", "LC_ALL", "TZ",
    )
    env = {key: os.environ[key] for key in allowed if key in os.environ}
    env["NODE_ENV"] = "production"
    return env


class _ReaderFailure(Exception):
    pass


class MotozmoMCPClient:
    """Small synchronous MCP stdio client for the package's documented tools."""

    def __init__(
        self,
        *,
        server_path: str | None = None,
        node_path: str | None = None,
        popen_factory: Callable | None = None,
        startup_timeout: float = MCP_STARTUP_TIMEOUT_SECONDS,
        tool_timeout: float = MCP_TOOL_TIMEOUT_SECONDS,
    ):
        self.server_path = os.path.abspath(os.path.expanduser(server_path or _configured_server_path()))
        self.node_path = node_path or _configured_node_path()
        self._popen_factory = popen_factory or subprocess.Popen
        self.startup_timeout = startup_timeout
        self.tool_timeout = tool_timeout
        self._process = None
        self._reader_thread: threading.Thread | None = None
        self._reader_stop: threading.Event | None = None
        self._messages: queue.Queue = queue.Queue(maxsize=MAX_MCP_PENDING_MESSAGES)
        self._lock = threading.RLock()
        self._request_id = 0
        self._initialized = False

    def _resolve_paths(self) -> tuple[str, str]:
        server_path = os.path.abspath(os.path.expanduser(self.server_path))
        node_path = self.node_path or _configured_node_path()
        if not _valid_package_server(server_path) or not node_path:
            raise MotozmoError("not_configured")
        return node_path, server_path

    @staticmethod
    def _queue_reader_item(messages: queue.Queue, stop_event: threading.Event, item: object) -> bool:
        """Backpressure the protocol reader instead of buffering unlimited child output."""
        while not stop_event.is_set():
            try:
                messages.put(item, timeout=0.1)
                return True
            except queue.Full:
                continue
        return False

    @staticmethod
    def _read_stdout(stream, messages: queue.Queue, stop_event: threading.Event) -> None:
        try:
            while not stop_event.is_set():
                line = stream.readline(MAX_MCP_LINE_BYTES + 1)
                if not line:
                    MotozmoMCPClient._queue_reader_item(messages, stop_event, None)
                    return
                if len(line) > MAX_MCP_LINE_BYTES:
                    MotozmoMCPClient._queue_reader_item(
                        messages, stop_event, _ReaderFailure("response_too_large"),
                    )
                    return
                if not MotozmoMCPClient._queue_reader_item(messages, stop_event, line):
                    return
        except Exception:
            MotozmoMCPClient._queue_reader_item(
                messages, stop_event, _ReaderFailure("process_exited"),
            )

    def _start_locked(self) -> None:
        if self._process is not None and self._process.poll() is None and self._initialized:
            return
        self._stop_locked()
        node_path, server_path = self._resolve_paths()
        messages: queue.Queue = queue.Queue(maxsize=MAX_MCP_PENDING_MESSAGES)
        stop_event = threading.Event()
        kwargs = {
            "stdin": subprocess.PIPE,
            "stdout": subprocess.PIPE,
            "stderr": subprocess.DEVNULL,
            "cwd": os.path.dirname(server_path),
            "env": _safe_subprocess_environment(),
            "shell": False,
            "close_fds": True,
        }
        if os.name == "posix":
            kwargs["start_new_session"] = True
        try:
            process = self._popen_factory(
                [node_path, f"--max-old-space-size={MOTOZMO_NODE_HEAP_MB}", server_path],
                **kwargs,
            )
        except (OSError, subprocess.SubprocessError):
            raise MotozmoError("startup_failed") from None
        self._process = process
        self._messages = messages
        self._reader_stop = stop_event
        self._initialized = False
        self._reader_thread = threading.Thread(
            target=self._read_stdout,
            args=(process.stdout, messages, stop_event),
            name="motozmo-mcp-reader",
            daemon=True,
        )
        self._reader_thread.start()
        try:
            response = self._request_locked(
                "initialize",
                {
                    "protocolVersion": MCP_PROTOCOL_VERSION,
                    "capabilities": {},
                    "clientInfo": {"name": "ai-again", "version": "2.0.0"},
                },
                timeout=self.startup_timeout,
            )
            protocol_version = response.get("protocolVersion")
            if protocol_version not in MCP_SUPPORTED_PROTOCOL_VERSIONS:
                raise MotozmoError("invalid_response")
            self._send_locked({"jsonrpc": "2.0", "method": "notifications/initialized"})
            self._initialized = True
        except MotozmoError:
            self._stop_locked()
            raise

    def _send_locked(self, message: dict) -> None:
        process = self._process
        if process is None or process.stdin is None:
            raise MotozmoError("process_exited")
        try:
            data = (json.dumps(message, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8")
            process.stdin.write(data)
            process.stdin.flush()
        except (BrokenPipeError, OSError, ValueError):
            raise MotozmoError("process_exited") from None

    def _read_response_locked(self, request_id: int, timeout: float) -> dict:
        deadline = time.monotonic() + max(0.01, timeout)
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise MotozmoError("timeout")
            try:
                line = self._messages.get(timeout=remaining)
            except queue.Empty:
                raise MotozmoError("timeout") from None
            if line is None:
                raise MotozmoError("process_exited")
            if isinstance(line, _ReaderFailure):
                raise MotozmoError(str(line))
            if not isinstance(line, bytes) or len(line) > MAX_MCP_LINE_BYTES:
                raise MotozmoError("response_too_large")
            try:
                message = json.loads(line.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError):
                raise MotozmoError("invalid_response") from None
            if not isinstance(message, dict):
                raise MotozmoError("invalid_response")
            if message.get("id") != request_id:
                # Ignore protocol notifications or unrelated request replies.
                continue
            if message.get("jsonrpc") != "2.0":
                raise MotozmoError("invalid_response")
            if "error" in message:
                raise MotozmoError("rpc_error")
            result = message.get("result")
            if not isinstance(result, dict):
                raise MotozmoError("invalid_response")
            return result

    def _request_locked(self, method: str, params: dict, *, timeout: float) -> dict:
        self._request_id += 1
        request_id = self._request_id
        self._send_locked({
            "jsonrpc": "2.0",
            "id": request_id,
            "method": method,
            "params": params,
        })
        return self._read_response_locked(request_id, timeout)

    def call_tool(self, name: str, arguments: dict) -> dict:
        if name not in {"search_guides", "get_guide"}:
            raise MotozmoError("tool_error")
        with self._lock:
            try:
                self._start_locked()
                result = self._request_locked(
                    "tools/call",
                    {"name": name, "arguments": arguments},
                    timeout=self.tool_timeout,
                )
                if result.get("isError") is True:
                    raise MotozmoError("tool_error")
                return result
            except MotozmoError:
                self._stop_locked()
                raise

    def _stop_locked(self) -> None:
        process = self._process
        reader = self._reader_thread
        stop_event = self._reader_stop
        self._process = None
        self._reader_thread = None
        self._reader_stop = None
        self._initialized = False
        if stop_event is not None:
            stop_event.set()
        if process is None:
            return

        def send_signal(sig: int, *, hard: bool = False) -> None:
            pid = getattr(process, "pid", None)
            if os.name == "posix" and isinstance(pid, int) and pid > 0:
                try:
                    os.killpg(pid, sig)
                    return
                except ProcessLookupError:
                    try:
                        if process.poll() is None:
                            process.kill() if hard else process.terminate()
                    except (OSError, AttributeError):
                        pass
                    return
                except OSError:
                    pass
            try:
                process.kill() if hard else process.terminate()
            except (OSError, AttributeError):
                pass

        try:
            if process.stdin is not None:
                process.stdin.close()
        except (OSError, ValueError):
            pass
        try:
            process.wait(timeout=0.5)
        except subprocess.TimeoutExpired:
            send_signal(signal.SIGTERM)
            try:
                process.wait(timeout=0.5)
            except subprocess.TimeoutExpired:
                send_signal(getattr(signal, "SIGKILL", signal.SIGTERM), hard=True)
                try:
                    process.wait(timeout=0.5)
                except (OSError, subprocess.TimeoutExpired, AttributeError):
                    pass
        except (OSError, AttributeError):
            pass
        if os.name == "posix" and isinstance(getattr(process, "pid", None), int):
            # The parent may exit cleanly while a child keeps the session alive.
            send_signal(getattr(signal, "SIGKILL", signal.SIGTERM), hard=True)
        for stream in (getattr(process, "stdout", None), getattr(process, "stderr", None)):
            if stream is not None:
                try:
                    stream.close()
                except (OSError, ValueError):
                    pass
        if reader is not None and reader is not threading.current_thread():
            reader.join(timeout=0.2)

    def close(self) -> None:
        with self._lock:
            self._stop_locked()


_DEFAULT_CLIENT: MotozmoMCPClient | None = None
_DEFAULT_CLIENT_LOCK = threading.RLock()


def _get_default_client() -> MotozmoMCPClient:
    global _DEFAULT_CLIENT
    with _DEFAULT_CLIENT_LOCK:
        if _DEFAULT_CLIENT is None:
            _DEFAULT_CLIENT = MotozmoMCPClient()
        return _DEFAULT_CLIENT


def close() -> None:
    """Close the lazily started local MCP child process, if one exists."""
    global _DEFAULT_CLIENT
    with _DEFAULT_CLIENT_LOCK:
        client = _DEFAULT_CLIENT
        _DEFAULT_CLIENT = None
    if client is not None:
        client.close()


def _tool_text(result: object) -> str:
    if not isinstance(result, dict):
        return ""
    content = result.get("content")
    if not isinstance(content, list):
        return ""
    parts: list[str] = []
    for item in content:
        if isinstance(item, dict) and item.get("type") == "text" and isinstance(item.get("text"), str):
            parts.append(item["text"])
    return "\n".join(parts)


def _search_candidates(result: dict) -> list[dict]:
    text = _tool_text(result)
    try:
        payload = json.loads(text)
    except (json.JSONDecodeError, TypeError):
        return []
    if not isinstance(payload, list):
        return []
    candidates: list[dict] = []
    for item in payload[:20]:
        if not isinstance(item, dict):
            continue
        url = _safe_article_url(item.get("url"))
        title = _clean_source_text(item.get("title"), MAX_TITLE_CHARS)
        excerpt = _clean_source_text(item.get("excerpt"), MAX_EXCERPT_CHARS)
        date = _clean_text(item.get("date"), 32)
        if url and title and (excerpt or date):
            candidates.append({"title": title, "url": url, "date": date, "excerpt": excerpt})
    return candidates


def _guide_body(result: dict) -> str:
    text = _clean_source_text(_tool_text(result), 12000, multiline=True)
    if not text:
        return ""
    lines = text.splitlines()
    if lines and lines[0].lstrip().startswith("# "):
        lines = lines[1:]
        if lines and lines[0].startswith("https://"):
            lines = lines[1:]
        while lines and not lines[0].strip():
            lines = lines[1:]
    body = _clean_source_text("\n".join(lines).strip(), 12000, multiline=True)
    if body.casefold().startswith("guide not found"):
        return ""
    return body[:MAX_EXCERPT_CHARS].strip()


def research(query: str, *, allow_network: bool = False, client: MotozmoMCPClient | None = None) -> dict:
    """Search one external Motozmo guide; never save results as learned knowledge."""
    if not allow_network:
        return {"status": "disabled"}
    if not is_motorcycle_repair_query(query):
        return {"status": "not_applicable"}
    search_query = build_search_query(query)
    if not search_query:
        return {"status": "not_found"}
    active_client = client or _get_default_client()
    try:
        search_result = active_client.call_tool(
            "search_guides",
            {"query": search_query, "limit": 5},
        )
    except MotozmoError:
        return {"status": "unavailable"}
    candidates = _search_candidates(search_result)
    if not candidates:
        return {"status": "not_found"}

    # The server ranks candidates. Fetch only the best safe Motozmo article;
    # all other results remain links in the source site rather than copied text.
    candidate = candidates[0]
    guide_text = ""
    try:
        guide_result = active_client.call_tool(
            "get_guide",
            {"slug_or_url": candidate["url"]},
        )
        guide_text = _guide_body(guide_result)
    except MotozmoError:
        # Keep the provider's short search excerpt if the detail tool fails.
        guide_text = ""
    excerpt = guide_text or candidate["excerpt"][:MAX_EXCERPT_CHARS]
    if not excerpt:
        return {"status": "not_found"}
    return {
        "status": "found",
        "title": candidate["title"],
        "url": candidate["url"],
        "date": candidate["date"],
        "excerpt": excerpt,
        "detail_status": "guide" if guide_text else "search_excerpt",
        "result_count": len(candidates),
        "source": MOTOZMO_SOURCE,
        "evidence_type": "external_article_excerpt",
    }


def format_result(result: dict) -> str:
    """Present a short, explicitly attributed extract, not an owner-taught answer."""
    if not isinstance(result, dict) or result.get("status") != "found":
        return "ยังค้นคู่มือ Motozmo ที่ใช้ได้ไม่พบครับพี่"
    title = _clean_source_text(result.get("title"), MAX_TITLE_CHARS) or "คู่มือซ่อมมอเตอร์ไซค์"
    url = _safe_article_url(result.get("url"))
    excerpt = _clean_source_text(result.get("excerpt"), MAX_EXCERPT_CHARS, multiline=True)
    date = _clean_text(result.get("date"), 32)
    if not url or not excerpt:
        return "ผลจาก Motozmo ไม่ผ่านการตรวจแหล่งอ้างอิง จึงยังนำมาใช้ไม่ได้ครับพี่"
    lines = [
        f"📚 {MOTOZMO_SOURCE} — แหล่งข้อมูลภายนอก ไม่ใช่คำสอนจากพี่บอย",
        f"หัวข้อ: {title}",
    ]
    if date:
        lines.append(f"วันที่บทความ: {date}")
    lines.extend([
        "ตัดตอนจากบทความต้นฉบับ:",
        excerpt,
        f"อ่านต้นฉบับ: {url}",
        "⚠️ ใช้เป็นข้อมูลเบื้องต้นเท่านั้น ตรวจคู่มือผู้ผลิตให้ตรงรุ่น/ปี/ตลาดก่อนซ่อม; งานเบรก เชื้อเพลิง ระบบไฟ หรือจุดเสี่ยงให้ช่างที่มีคุณสมบัติตรวจ",
    ])
    return "\n".join(lines)


atexit.register(close)
