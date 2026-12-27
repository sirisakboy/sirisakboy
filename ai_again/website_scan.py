# -*- coding: utf-8 -*-
"""Narrow, opt-in diagnostics for explicitly allowlisted public websites.

This module is deliberately separate from Safe Shell: callers choose one
HTTPS hostname, never tool arguments. It runs only an Nmap TCP connect scan of
the 100 common ports, a pinned-IP HTTPS HEAD, and a pinned-IP Wget spider.
"""

from __future__ import annotations

import ipaddress
import os
import queue
import re
import select
import shutil
import signal
import socket
import socketserver
import subprocess
import tempfile
import threading
import time
import unicodedata
from typing import Callable
from urllib.parse import urlsplit

import commands

ENABLE_ENV = "AI_AGAIN_WEBSITE_SCAN"
ALLOWLIST_ENV = "AI_AGAIN_WEBSCAN_ALLOWLIST"
MAX_ALLOWLIST_HOSTS = 20
MAX_ALLOWLIST_CHARS = 2_000
MAX_TOOL_OUTPUT_BYTES = 8_000
MAX_OUTPUT_CHARS = 3_000
MAX_PROXY_HEADER_BYTES = 8_192
MAX_PROXY_TRANSFER_BYTES = 1_048_576
HTTP_TIMEOUT_SECONDS = 15
NMAP_TIMEOUT_SECONDS = 60
NMAP_TOP_PORTS = 100

_ANSI_RE = re.compile(r"\x1b(?:\[[0-?]*[ -/]*[@-~]|\][^\x07]*(?:\x07|\x1b\\))")
_HOST_LABEL_RE = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\Z")


class WebsiteScanError(RuntimeError):
    """Safe scanner error code; never includes a target URL or command output."""

    _CODES = {
        "invalid_target", "invalid_allowlist", "allowlist_required", "not_allowlisted",
        "dns_failed", "target_not_public", "tools_missing", "unavailable",
    }

    def __init__(self, code: str):
        self.code = code if code in self._CODES else "unavailable"
        super().__init__(self.code)


def is_enabled() -> bool:
    """Require a separate explicit opt-in; Safe Shell remains unchanged."""
    return os.environ.get(ENABLE_ENV, "").strip().casefold() in {"1", "true", "on", "yes"}


def _normalize_domain(value: object) -> str:
    if not isinstance(value, str):
        raise WebsiteScanError("invalid_target")
    raw = value.strip().casefold()
    if raw.endswith("."):
        raw = raw[:-1]
    if not raw or len(raw) > 253 or "*" in raw or any(char in raw for char in "/:@?#[]"):
        raise WebsiteScanError("invalid_target")
    try:
        ipaddress.ip_address(raw)
    except ValueError:
        pass
    else:
        # Require explicit DNS names so there is no accidental scan of an IP,
        # router, metadata endpoint, or unrelated internal address.
        raise WebsiteScanError("invalid_target")
    try:
        host = raw.encode("idna").decode("ascii").casefold()
    except (UnicodeError, ValueError):
        raise WebsiteScanError("invalid_target") from None
    labels = host.split(".")
    if len(host) > 253 or len(labels) < 2 or any(not _HOST_LABEL_RE.fullmatch(label) for label in labels):
        raise WebsiteScanError("invalid_target")
    return host


def parse_allowlist(value: object) -> list[str]:
    """Parse comma-separated exact DNS names; wildcards, paths and IPs fail closed."""
    if value is None:
        return []
    if not isinstance(value, str) or len(value) > MAX_ALLOWLIST_CHARS:
        raise WebsiteScanError("invalid_allowlist")
    raw = value.strip()
    if not raw:
        return []
    entries = [entry.strip() for entry in raw.split(",")]
    if len(entries) > MAX_ALLOWLIST_HOSTS or any(not entry for entry in entries):
        raise WebsiteScanError("invalid_allowlist")
    hosts: list[str] = []
    for entry in entries:
        try:
            hosts.append(_normalize_domain(entry))
        except WebsiteScanError:
            raise WebsiteScanError("invalid_allowlist") from None
    return sorted(set(hosts))


def config_status(*, allowlist: object = None, enabled: bool | None = None) -> dict:
    """Expose readiness and allowlist count, never the host list.

    Callers with a settings store should pass its effective value explicitly;
    omitted ``allowlist`` keeps the environment-only API for standalone use.
    """
    if enabled is None:
        enabled = is_enabled()
    source_allowlist = os.environ.get(ALLOWLIST_ENV, "") if allowlist is None else allowlist
    try:
        hosts = parse_allowlist(source_allowlist)
        invalid = False
    except WebsiteScanError:
        hosts = []
        invalid = True
    if invalid:
        status = "invalid_settings"
    elif not enabled:
        status = "opt_in_required"
    elif not hosts:
        status = "not_configured"
    else:
        status = "ready"
    return {
        "enabled": enabled,
        "allowlist_configured": bool(hosts) and not invalid,
        "allowlist_count": len(hosts),
        "status": status,
        "ready": status == "ready",
    }


def _parse_target(value: object) -> tuple[str, str]:
    if not isinstance(value, str):
        raise WebsiteScanError("invalid_target")
    text = value.strip()
    if not text or any(unicodedata.category(char) in {"Cc", "Cs"} for char in text):
        raise WebsiteScanError("invalid_target")
    candidate = text if "://" in text else f"https://{text}"
    try:
        parts = urlsplit(candidate)
        port = parts.port
    except ValueError:
        raise WebsiteScanError("invalid_target") from None
    if (
        parts.scheme.casefold() != "https"
        or not parts.hostname
        or "@" in parts.netloc
        or port not in (None, 443)
        or parts.path not in {"", "/"}
        or parts.query
        or parts.fragment
        or "?" in text
        or "#" in text
        or parts.netloc.endswith(":")
    ):
        raise WebsiteScanError("invalid_target")
    host = _normalize_domain(parts.hostname)
    return host, f"https://{host}/"


def _resolve_addresses(host: str) -> list[str]:
    try:
        records = socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
    except (OSError, socket.gaierror):
        raise WebsiteScanError("dns_failed") from None
    addresses: set[str] = set()
    for record in records:
        try:
            address = ipaddress.ip_address(str(record[4][0]).split("%", 1)[0])
        except (ValueError, IndexError, TypeError):
            raise WebsiteScanError("dns_failed") from None
        if not address.is_global:
            raise WebsiteScanError("target_not_public")
        addresses.add(str(address))
        if len(addresses) > 16:
            raise WebsiteScanError("target_not_public")
    if not addresses:
        raise WebsiteScanError("dns_failed")
    return sorted(addresses, key=lambda value: (ipaddress.ip_address(value).version != 4, value))


def _resolve_tool(name: str) -> str:
    if name not in {"nmap", "curl", "wget"}:
        return ""
    resolved = shutil.which(name, path=commands.SAFE_EXECUTABLE_PATH)
    if not resolved or not os.path.isfile(resolved) or not os.access(resolved, os.X_OK):
        return ""
    return os.path.abspath(resolved)


def _safe_output(value: object, limit: int = MAX_OUTPUT_CHARS) -> str:
    if isinstance(value, bytes):
        text = value.decode("utf-8", "replace")
    else:
        text = str(value or "")
    text = _ANSI_RE.sub("", text)
    visible: list[str] = []
    for char in text:
        category = unicodedata.category(char)
        if category in {"Cc", "Cs"} and char not in {"\n", "\t"}:
            continue
        if category == "Cf" and char not in {"\u200c", "\u200d"}:
            continue
        visible.append(char)
    return "".join(visible).strip()[:limit]


def _minimal_environment(home: str, *, proxy_url: str | None = None) -> dict[str, str]:
    """Drop API credentials and user tool configuration; allow only a local pinning proxy."""
    env = {
        "PATH": commands.SAFE_EXECUTABLE_PATH,
        "HOME": home,
        "TMPDIR": home,
        "TEMP": home,
        "TMP": home,
        "LANG": "C",
        "LC_ALL": "C",
        "WGETRC": os.devnull,
        "NO_PROXY": "*",
        "no_proxy": "*",
    }
    if proxy_url:
        env.update({
            "http_proxy": proxy_url,
            "https_proxy": proxy_url,
            "HTTP_PROXY": proxy_url,
            "HTTPS_PROXY": proxy_url,
            "NO_PROXY": "",
            "no_proxy": "",
        })
    return env


def _read_process_output(stream, chunks: queue.Queue) -> None:
    """Drain the child pipe in bounded chunks; the consumer keeps only a fixed prefix."""
    try:
        while True:
            chunk = stream.read(4096)
            if not chunk:
                break
            chunks.put(chunk)
    except (OSError, ValueError):
        pass
    finally:
        try:
            chunks.put(None, timeout=0.5)
        except queue.Full:
            pass


def _stop_tool_process(process) -> None:
    """Stop the scanner process (and its process group on POSIX)."""
    try:
        if os.name == "posix":
            os.killpg(process.pid, signal.SIGKILL)
        elif process.poll() is None:
            process.kill()
    except (AttributeError, OSError):
        try:
            if process.poll() is None:
                process.kill()
        except (AttributeError, OSError):
            pass


def _run_tool(
    name: str,
    executable: str,
    arguments: list[str],
    *,
    timeout: int,
    process_factory: Callable[..., object],
    env: dict[str, str],
    cwd: str,
) -> dict:
    """Run one fixed-argv tool with a bounded reader, wall-clock limit and safe output."""
    process = None
    reader = None
    chunks: queue.Queue = queue.Queue(maxsize=4)
    output = bytearray()
    timed_out = False
    over_limit = False
    returncode: int | None = None
    deadline = time.monotonic() + max(0.1, float(timeout))
    cleanup_deadline: float | None = None
    try:
        kwargs = {
            "stdin": subprocess.DEVNULL,
            "stdout": subprocess.PIPE,
            "stderr": subprocess.STDOUT,
            "shell": False,
            "cwd": cwd,
            "env": env,
            "bufsize": 0,
        }
        if os.name == "posix":
            kwargs["start_new_session"] = True
        process = process_factory([executable, *arguments], **kwargs)
        if getattr(process, "stdout", None) is None:
            return {"tool": name, "status": "failed", "returncode": None, "output": "tool output unavailable"}
        reader = threading.Thread(
            target=_read_process_output,
            args=(process.stdout, chunks),
            name=f"webscan-{name}-output",
            daemon=True,
        )
        reader.start()

        while True:
            now = time.monotonic()
            remaining = deadline - now
            if remaining <= 0 and not timed_out and not over_limit:
                timed_out = True
                cleanup_deadline = now + 1.0
                _stop_tool_process(process)
            if cleanup_deadline is not None and now >= cleanup_deadline:
                break
            wait_for_chunk = min(0.1, max(0.01, remaining)) if cleanup_deadline is None else 0.05
            try:
                chunk = chunks.get(timeout=wait_for_chunk)
            except queue.Empty:
                if process.poll() is not None and not reader.is_alive():
                    break
                continue
            if chunk is None:
                break
            if timed_out or over_limit:
                continue
            available = MAX_TOOL_OUTPUT_BYTES - len(output)
            if len(chunk) > available:
                output.extend(chunk[:available])
                over_limit = True
                cleanup_deadline = time.monotonic() + 1.0
                _stop_tool_process(process)
            else:
                output.extend(chunk)

        if timed_out or over_limit:
            _stop_tool_process(process)
        try:
            remaining = max(0.1, deadline - time.monotonic())
            returncode = int(process.wait(timeout=remaining))
        except subprocess.TimeoutExpired:
            timed_out = True
            _stop_tool_process(process)
            try:
                returncode = int(process.wait(timeout=1.0))
            except (subprocess.TimeoutExpired, TypeError, ValueError, OSError):
                returncode = None
        except (TypeError, ValueError, OSError, subprocess.SubprocessError):
            returncode = None

        raw_output = bytes(output)
        visible = _safe_output(raw_output, MAX_OUTPUT_CHARS + 1)
        display_clipped = len(visible) > MAX_OUTPUT_CHARS
        clipped = over_limit or display_clipped
        if clipped:
            suffix = "\n…(output clipped)"
            visible = _safe_output(visible, max(1, MAX_OUTPUT_CHARS - len(suffix))) + suffix
        elif timed_out and not visible:
            visible = "time limit reached"
        return {
            "tool": name,
            "status": "timeout" if timed_out else "output_limit" if over_limit else "completed",
            "returncode": None if timed_out else returncode,
            "output": visible or "(no output)",
        }
    except (OSError, subprocess.SubprocessError, TypeError, ValueError):
        return {"tool": name, "status": "failed", "returncode": None, "output": "tool execution failed"}
    except Exception:
        return {"tool": name, "status": "failed", "returncode": None, "output": "tool execution failed"}
    finally:
        if process is not None:
            try:
                if process.poll() is None:
                    _stop_tool_process(process)
            except Exception:
                pass
            try:
                process.wait(timeout=1.0)
            except Exception:
                pass
            stream = getattr(process, "stdout", None)
            if stream is not None:
                try:
                    stream.close()
                except (OSError, ValueError):
                    pass
        if reader is not None and reader is not threading.current_thread():
            reader.join(timeout=0.2)


class _PinnedProxyServer(socketserver.ThreadingMixIn, socketserver.TCPServer):
    allow_reuse_address = False
    daemon_threads = True
    block_on_close = False

    def handle_error(self, request, client_address) -> None:
        # Proxy failures are already represented by the bounded wget result;
        # never emit a traceback or untrusted request bytes to the terminal.
        return None


def _pinned_proxy_handler(target_host: str, target_ip: str):
    """Build a CONNECT-only proxy whose sole upstream destination is a pinned IP."""

    class Handler(socketserver.BaseRequestHandler):
        def _reject(self, status: bytes) -> None:
            try:
                self.request.sendall(
                    b"HTTP/1.1 " + status + b"\r\nContent-Length: 0\r\nConnection: close\r\n\r\n"
                )
            except OSError:
                pass

        def _relay(self, upstream, initial: bytes = b"") -> None:
            client = self.request
            if initial:
                upstream.sendall(initial)
            client.settimeout(1.0)
            upstream.settimeout(1.0)
            deadline = time.monotonic() + HTTP_TIMEOUT_SECONDS + 2
            transferred = 0
            while time.monotonic() < deadline:
                remaining = deadline - time.monotonic()
                try:
                    readable, _, _ = select.select(
                        [client, upstream], [], [], min(0.5, max(0.0, remaining)),
                    )
                except (OSError, ValueError):
                    return
                if not readable:
                    continue
                for source in readable:
                    try:
                        data = source.recv(16_384)
                    except (OSError, TimeoutError):
                        return
                    if not data:
                        return
                    transferred += len(data)
                    if transferred > MAX_PROXY_TRANSFER_BYTES:
                        return
                    destination = upstream if source is client else client
                    try:
                        destination.sendall(data)
                    except (OSError, TimeoutError):
                        return

        def handle(self) -> None:
            client = self.request
            client.settimeout(3.0)
            request = bytearray()
            marker = b"\r\n\r\n"
            try:
                while marker not in request and len(request) <= MAX_PROXY_HEADER_BYTES:
                    chunk = client.recv(min(4096, MAX_PROXY_HEADER_BYTES + 1 - len(request)))
                    if not chunk:
                        return
                    request.extend(chunk)
            except (OSError, TimeoutError):
                return
            if marker not in request or len(request) > MAX_PROXY_HEADER_BYTES:
                self._reject(b"431 Request Header Fields Too Large")
                return
            header, initial = bytes(request).split(marker, 1)
            try:
                lines = header.decode("ascii").split("\r\n")
                fields = lines[0].split()
            except (UnicodeDecodeError, IndexError):
                self._reject(b"400 Bad Request")
                return
            authority = f"{target_host}:443"
            valid = (
                len(fields) == 3
                and fields[0].upper() == "CONNECT"
                and fields[1].casefold() == authority.casefold()
                and fields[2] in {"HTTP/1.0", "HTTP/1.1"}
            )
            for line in lines[1:]:
                if not line:
                    continue
                name, separator, value = line.partition(":")
                if not separator:
                    valid = False
                    break
                normalized_name = name.strip().casefold()
                normalized_value = value.strip()
                if normalized_name == "host" and normalized_value.casefold() not in {
                    authority.casefold(), target_host.casefold(),
                }:
                    valid = False
                    break
                if normalized_name == "transfer-encoding" or (
                    normalized_name == "content-length" and normalized_value not in {"", "0"}
                ):
                    valid = False
                    break
                if normalized_name == "proxy-authorization":
                    valid = False
                    break
            if not valid:
                self._reject(b"403 Forbidden")
                return

            upstream = None
            try:
                # The upstream socket uses the numeric address selected and checked
                # before this proxy starts; no second DNS lookup can rebind the target.
                upstream = socket.create_connection((target_ip, 443), timeout=5.0)
                client.sendall(b"HTTP/1.1 200 Connection established\r\n\r\n")
                self._relay(upstream, initial)
            except (OSError, TimeoutError):
                self._reject(b"502 Bad Gateway")
            finally:
                if upstream is not None:
                    try:
                        upstream.close()
                    except OSError:
                        pass

    return Handler


class _PinnedHttpsProxy:
    """Temporary loopback HTTP CONNECT proxy for Wget, pinned to one checked IP."""

    def __init__(self, host: str, address: str):
        self.host = host
        self.address = address
        self.server = None
        self.thread = None

    def __enter__(self) -> str:
        try:
            self.server = _PinnedProxyServer(
                ("127.0.0.1", 0), _pinned_proxy_handler(self.host, self.address),
            )
            port = self.server.server_address[1]
            self.thread = threading.Thread(
                target=self.server.serve_forever,
                kwargs={"poll_interval": 0.1},
                name="webscan-pinned-proxy",
                daemon=True,
            )
            self.thread.start()
        except Exception:
            if self.server is not None:
                try:
                    self.server.server_close()
                except OSError:
                    pass
                self.server = None
            raise WebsiteScanError("unavailable") from None
        return f"http://127.0.0.1:{port}"

    def __exit__(self, exc_type, exc, traceback) -> bool:
        if self.server is not None:
            try:
                self.server.shutdown()
            except OSError:
                pass
            self.server.server_close()
        if self.thread is not None:
            self.thread.join(timeout=1.0)
        return False


def scan(
    target: object,
    *,
    allow_network: bool = True,
    enabled: bool | None = None,
    allowlist: object = None,
    resolver: Callable[[str], list[str]] | None = None,
    tool_resolver: Callable[[str], str] | None = None,
    process_factory: Callable[..., object] | None = None,
) -> dict:
    """Run one bounded scan against one exact allowlisted HTTPS hostname."""
    if not allow_network:
        return {"status": "offline"}
    if enabled is None:
        enabled = is_enabled()
    if not enabled:
        return {"status": "disabled"}
    source_allowlist = os.environ.get(ALLOWLIST_ENV, "") if allowlist is None else allowlist
    try:
        hosts = parse_allowlist(source_allowlist)
        host, url = _parse_target(target)
    except WebsiteScanError as exc:
        return {"status": exc.code}
    if not hosts:
        return {"status": "allowlist_required"}
    if host not in hosts:
        return {"status": "not_allowlisted", "host": host}

    resolve = resolver or _resolve_addresses
    try:
        addresses = resolve(host)
    except WebsiteScanError as exc:
        return {"status": exc.code, "host": host}
    except Exception:
        return {"status": "dns_failed", "host": host}
    if not isinstance(addresses, list) or not addresses:
        return {"status": "dns_failed", "host": host}
    normalized_addresses: set[str] = set()
    try:
        for value in addresses:
            address = ipaddress.ip_address(str(value).split("%", 1)[0])
            if not address.is_global:
                return {"status": "target_not_public", "host": host}
            normalized_addresses.add(str(address))
    except (ValueError, TypeError):
        return {"status": "dns_failed", "host": host}
    if not normalized_addresses or len(normalized_addresses) > 16:
        return {"status": "target_not_public" if normalized_addresses else "dns_failed", "host": host}
    ip_address = sorted(
        normalized_addresses,
        key=lambda value: (ipaddress.ip_address(value).version != 4, value),
    )[0]

    lookup = tool_resolver or _resolve_tool
    tools: dict[str, str] = {}
    try:
        for name in ("nmap", "curl", "wget"):
            tools[name] = str(lookup(name) or "")
    except Exception:
        return {"status": "unavailable", "host": host}
    missing = [name for name, path in tools.items() if not path]
    if missing:
        return {"status": "tools_missing", "host": host, "missing_tools": missing}

    if ":" in ip_address:
        resolve_arg = f"{host}:443:[{ip_address}]"
    else:
        resolve_arg = f"{host}:443:{ip_address}"
    nmap_arguments = [
        "-n", "-Pn", "-sT", "-T2", "--max-rate", "25", "--top-ports", str(NMAP_TOP_PORTS),
        "--max-retries", "1", "--host-timeout", "45s", "-oN", "-", ip_address,
    ]
    curl_arguments = [
        "--disable", "--noproxy", "*", "--silent", "--show-error", "--head",
        "--connect-timeout", "5", "--max-time", str(HTTP_TIMEOUT_SECONDS),
        "--max-redirs", "0", "--proto", "=https", "--resolve", resolve_arg,
        "--output", os.devnull, "--write-out",
        "HTTP %{http_code} | remote=%{remote_ip} | time=%{time_total}s\\n", url,
    ]
    wget_arguments = [
        "--spider", "--server-response", "--timeout", str(HTTP_TIMEOUT_SECONDS),
        "--tries", "1", "--max-redirect", "0", "--no-cookies", "--no-netrc",
        "--no-verbose", "--execute=check_certificate=on", "--execute=use_proxy=on", url,
    ]
    factory = process_factory or subprocess.Popen
    checks: list[dict] = []
    try:
        with tempfile.TemporaryDirectory(prefix="rcmb_webscan_") as workdir:
            env = _minimal_environment(workdir)
            checks.append(_run_tool(
                "nmap", tools["nmap"], nmap_arguments,
                timeout=NMAP_TIMEOUT_SECONDS, process_factory=factory, env=env, cwd=workdir,
            ))
            checks.append(_run_tool(
                "curl", tools["curl"], curl_arguments,
                timeout=HTTP_TIMEOUT_SECONDS + 2, process_factory=factory, env=env, cwd=workdir,
            ))
            try:
                with _PinnedHttpsProxy(host, ip_address) as proxy_url:
                    wget_env = _minimal_environment(workdir, proxy_url=proxy_url)
                    checks.append(_run_tool(
                        "wget", tools["wget"], wget_arguments,
                        timeout=HTTP_TIMEOUT_SECONDS + 2, process_factory=factory,
                        env=wget_env, cwd=workdir,
                    ))
            except (WebsiteScanError, OSError):
                checks.append({
                    "tool": "wget", "status": "failed", "returncode": None,
                    "output": "pinned HTTPS proxy unavailable",
                })
    except OSError:
        return {"status": "unavailable", "host": host}
    status = "partial" if any(check["status"] != "completed" for check in checks) else "scanned"
    return {
        "status": status,
        "host": host,
        "ip": ip_address,
        "checks": checks,
        "scan_scope": (
            f"one public IP; TCP connect top {NMAP_TOP_PORTS} at limited rate; "
            "HTTPS HEAD/spider pinned to that IP"
        ),
    }
