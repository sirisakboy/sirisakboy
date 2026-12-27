#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
main.py — จุดเริ่มต้นของ RCMB v2.0.0 (Entry + CLI + Command Router)
==================================================================
วิธีรันใน Termux:
    cd ~/sirisakboy/ai_again
    python main.py

โหมดใช้งานอื่น (มีประโยชน์ตอนเทส/ใช้จากสคริปต์):
    python main.py --once "วิธีเปลี่ยนน้ำมันเครื่อง"      ถามครั้งเดียวแล้วจบ
    python main.py --teach "หัวข้อ=คำตอบ"                สอนแล้วจบ
    python main.py --status                              ดูสถิติแล้วจบ
    python main.py --ai-tools models                    ดูรายชื่อ model จาก PublicAI
    python main.py --selftest                            ทดสอบตัวเองทั้งระบบ
    python main.py --memory ~/ai_data                    ใช้โฟลเดอร์ข้อมูลอื่น

หลักการของ CLI นี้:
- พิมพ์อะไรที่ไม่ขึ้นต้นด้วย / → เข้า "สมอง" (brain.think) คิด 4 ขั้นแล้วตอบ
- พิมพ์ /คำสั่ง → เข้า command router (commands ทั้งหมดอยู่ใน handle_command)
- ออกจากโปรแกรม → บันทึกทุกไฟล์อัตโนมัติ + ปลด lock
"""

from __future__ import annotations

import _thread
import argparse
import contextlib
import getpass
import json
import os
import shutil
import sys
import textwrap
import threading
import time
import unicodedata
import warnings

# ให้ import ได้ทั้งรันตรง ๆ (python main.py) และ import เป็นโมดูล
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import ai_tools_cli
import brain as brain_mod
import commands
import config as C
import finance_news
import gemini_t2t
import google_search
import ingester
import isan
import learner
import maintenance
import model_inventory
import motozmo
import offline_support
import osiris
import public_ai
import sequential_thinking
import storage
import t2t_workflow
import text_to_audio
import user_settings
import website_scan
import wikipedia_research
from tools import agent_translator, aws_translator, log_filter, session_startup, translation_db, translation_store

# Hard per-turn boundary: one user message and one displayed response.
MAX_TURN_CHARS = 1_100

# ---------------------------------------------------------------
# สีในเทอร์มินัล (ปิดอัตโนมัติถ้าเทอร์มินัลไม่รองรับ/Windows)
# ---------------------------------------------------------------
class Paint:
    enabled = sys.stdout.isatty() and os.environ.get("NO_COLOR") is None

    @classmethod
    def _wrap(cls, code: str, text: str) -> str:
        return f"\033[{code}m{text}\033[0m" if cls.enabled else text

    @classmethod
    def cyan(cls, t):  return cls._wrap("36", t)
    @classmethod
    def green(cls, t): return cls._wrap("32", t)
    @classmethod
    def yellow(cls, t): return cls._wrap("33;1", t)
    @classmethod
    def red(cls, t):   return cls._wrap("31;1", t)
    @classmethod
    def gray(cls, t):  return cls._wrap("90", t)
    @classmethod
    def bold(cls, t):  return cls._wrap("1", t)


def say(text: str = "") -> None:
    print(text)
    sys.stdout.flush()


_RESPONSE_RED_MARKERS = (
    "⚠", "🚫", "❌", "⛔", "error", "failed", "warning", "danger", "unsafe",
    "not found", "unavailable", "timeout", "invalid", "quota", "rate limit",
    "delete", "remove", "ล้มเหลว", "ไม่สำเร็จ", "ถูกบล็อก", "ปฏิเสธ", "อันตราย",
    "ระวัง", "คำเตือน", "ห้าม", "ลบ", "ล้าง", "ยกเลิก", "อาจผิดหรือล้าสมัย",
    "ยังไม่มี", "ยังไม่ได้", "ยังไม่ตั้ง", "ยังตั้งค่าไม่ครบ", "ขาด ", "ไม่พบ",
    "ใช้ไม่ได้", "ไม่ถูกต้อง", "ติดต่อไม่ได้", "อ่านไม่ได้", "ไม่สามารถ", "มีปัญหา",
    "หมดเวลารอ", "จำกัดคำขอ", "ยังไม่พร้อม", "ไม่ใช่การยืนยัน", "อาจไม่ครบ",
    "รีเฟรชไม่สำเร็จ", "หมดอายุแล้ว",
)
_RESPONSE_YELLOW_MARKERS = (
    "🧠", "🔎", "📡", "📈", "📊", "ขั้นตอน", "วิเคราะห์", "analysis", "ประมวลผล",
    "processing", "step", "กำลัง", "คำแนะนำ", "recommend", "สถานะ", "status",
    "หลักฐาน", "evidence", "แหล่งข้อมูล", "แหล่งอ้างอิง", "source", "อ่านหน้าเว็บ",
    "แผน read-only", "plan",
)


def _response_line_tone(line: str, fallback: str) -> str:
    lowered = str(line or "").casefold()
    if any(marker.casefold() in lowered for marker in _RESPONSE_RED_MARKERS):
        return "red"
    if fallback in {"red", "yellow"}:
        return fallback
    if any(marker.casefold() in lowered for marker in _RESPONSE_YELLOW_MARKERS):
        return "yellow"
    return "green"


_SOURCE_HEADING_PREFIXES = (
    "🔎 ผลค้น ",
    "🔎 Google Search —",
    "🔎 สรุปสั้นจาก Google Search",
    "🔎 พบข้อความนำจาก Wikipedia",
    "🔄 ตรวจใหม่และอัปเดตสำเนา offline จาก Wikipedia",
    "📚 ข้อความจากสำเนา Wikipedia",
    "📚 ปิดการค้นออนไลน์; ใช้สำเนา Wikipedia",
    "⚠️ รีเฟรชไม่สำเร็จ; ใช้สำเนาที่ยังไม่หมดอายุ",
    "📚 Motozmo (motozmo.com) —",
    "แหล่งที่มา:",
    "แหล่งอ้างอิง:",
    "อ่านต้นฉบับ:",
    "citation:",
    "source:",
)
_WARNING_PREFIXES = (
    "⚠", "🚫", "❌", "⛔", "warning", "error", "failed", "danger", "unsafe",
    "คำเตือน", "ล้มเหลว", "ไม่สำเร็จ", "ถูกบล็อก", "ปฏิเสธ", "อันตราย", "ระวัง",
    "ยังไม่มี", "ยังไม่ได้", "ยังไม่ตั้ง", "ยังตั้งค่าไม่ครบ", "ขาด ", "ไม่พบ",
    "ใช้ไม่ได้", "ไม่ถูกต้อง", "ติดต่อไม่ได้", "อ่านไม่ได้", "ไม่สามารถ",
    "คำตอบสร้างโดยโมเดลชุมชน", "คำค้นมีข้อมูลส่วนตัว", "ข้อมูลนี้เปลี่ยนเร็ว",
)
_WARNING_PHRASES = (
    "อาจไม่ครบ", "ไม่ใช่การยืนยัน", "ไม่ใช่ llm", "อาจผิดหรือล้าสมัย", "ควรตรวจต้นทาง",
    "google ปฏิเสธ", "supabase ปฏิเสธ", "ai horde ปฏิเสธ", "รีเฟรชไม่สำเร็จ",
    "ไม่สำเร็จ", "ไม่พบ", "ใช้ไม่ได้", "ไม่ถูกต้อง", "ติดต่อไม่ได้", "อ่านไม่ได้",
    "มีปัญหา", "หมดเวลารอ", "จำกัดคำขอ", "ยังไม่พร้อม", "ไม่มีโมเดลที่พร้อม",
    "ยังไม่ได้ตั้ง", "ยังตั้งค่าไม่ครบ", "ไม่ได้ในตอนนี้",
)


def _is_source_heading(line: str) -> bool:
    stripped = line.lstrip()
    lowered = stripped.casefold()
    if any(stripped.startswith(prefix) for prefix in _SOURCE_HEADING_PREFIXES):
        return True
    return stripped.startswith("(") and "จากความรู้ที่บันทึกไว้:" in lowered


def _is_warning_line(line: str) -> bool:
    lowered = line.lstrip().casefold()
    return (
        any(lowered.startswith(prefix.casefold()) for prefix in _WARNING_PREFIXES)
        or any(phrase.casefold() in lowered for phrase in _WARNING_PHRASES)
    )


def _content_sections(
    lines: list[str],
    *,
    normal_label: str,
    normal_tone: str,
) -> list[tuple[str, str, str]]:
    """Split contiguous warning paragraphs from answer or evidence content."""
    sections: list[tuple[str, str, str]] = []
    current_tone: str | None = None
    current_lines: list[str] = []

    def flush() -> None:
        nonlocal current_tone, current_lines
        body = "\n".join(current_lines).strip()
        if body and current_tone:
            if current_tone == "red":
                sections.append(("คำเตือน · ตรวจสอบก่อนใช้", body, "red"))
            else:
                sections.append((normal_label, body, normal_tone))
        current_tone = None
        current_lines = []

    for line in lines:
        if not line.strip():
            if current_lines and current_lines[-1] != "":
                current_lines.append("")
            continue
        warning = _is_warning_line(line)
        line_tone = "red" if warning else normal_tone
        if current_tone is not None and line_tone != current_tone:
            flush()
        current_tone = line_tone
        current_lines.append(line)
    flush()
    return sections


def _result_sections(lines: list[str]) -> list[tuple[str, str, str]]:
    """Separate the answer, warnings, and external source/evidence blocks."""
    source_index = next(
        (index for index, line in enumerate(lines) if _is_source_heading(line)),
        len(lines),
    )
    answer_lines = lines[:source_index]
    evidence_lines = lines[source_index:]
    sections = _content_sections(
        answer_lines,
        normal_label="คำตอบ",
        normal_tone="green",
    )
    sections.extend(_content_sections(
        evidence_lines,
        normal_label="แหล่งข้อมูลประกอบ · ไม่ใช่การยืนยันคำตอบ",
        normal_tone="yellow",
    ))
    if sections:
        return sections
    body = "\n".join(lines).strip()
    first_line = next((line for line in lines if line.strip()), "")
    is_alert = _response_line_tone(first_line, "green") == "red"
    return [("แจ้งเตือน" if is_alert else "คำตอบ / ผลลัพธ์", body, "red" if is_alert else "green")]


def response_sections(text: str) -> list[tuple[str, str, str]]:
    """Build compact, semantically separated terminal sections for a reply."""
    lines = str(text or "").splitlines()
    if not any(line.strip() for line in lines):
        return []

    traffic_light_tones = {"🟢": "green", "🟡": "yellow", "🔴": "red"}
    if any(line.lstrip().startswith(tuple(traffic_light_tones)) for line in lines):
        sections = []
        for line in lines:
            value = line.strip()
            if not value:
                continue
            marker = next((emoji for emoji in traffic_light_tones if value.startswith(emoji)), None)
            if marker:
                rest = value[len(marker):].strip()
                label, separator, body = rest.partition(":")
                if not separator:
                    label, separator, body = rest.partition("：")
                sections.append((label.strip() or "สถานะ", body.strip() if separator else rest, traffic_light_tones[marker]))
            elif _is_warning_line(value):
                sections.append(("คำเตือน · ตรวจสอบก่อนใช้", value, "red"))
            else:
                sections.append(("สถานะ OSIRIS", value, "yellow"))
        return sections

    thought_heading = next(
        (index for index, line in enumerate(lines) if "ULTRATHINK — บันทึกการคิด" in line),
        None,
    )
    answer_marker = next(
        (index for index, line in enumerate(lines) if line.strip().casefold() == "คำตอบ:"),
        None,
    )
    if thought_heading is not None and answer_marker is not None and answer_marker > thought_heading:
        sections: list[tuple[str, str, str]] = []
        work_lines = lines[:answer_marker]
        answer_lines = lines[answer_marker + 1:]
        if any(line.strip() for line in work_lines):
            sections.append(("ขั้นตอน / บันทึกการทำงาน · ยังไม่ใช่คำตอบ", "\n".join(work_lines).strip(), "yellow"))
        sections.extend(_result_sections(answer_lines))
        return sections
    return _result_sections(lines)


_UNSAFE_TERMINAL_FORMATTING = frozenset(
    "\u200b\u200e\u200f\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069"
)


def _safe_terminal_line(line: str) -> str:
    """Neutralize terminal control/bidi characters in stored or provider text."""
    safe: list[str] = []
    for char in str(line or ""):
        if char == "\t":
            safe.append("    ")
        elif unicodedata.category(char) in {"Cc", "Cs"} or char in _UNSAFE_TERMINAL_FORMATTING:
            safe.append(" ")
        else:
            safe.append(char)
    return "".join(safe)


def _input_limit_message() -> str:
    return f"ข้อความยาวเกิน {MAX_TURN_CHARS:,} ตัวอักษรต่อหนึ่งครั้งครับพี่ — กรุณาย่อแล้วส่งใหม่"


def _limit_response_chars(text: object, limit: int = MAX_TURN_CHARS) -> str:
    """Keep one user-facing response within its hard character budget."""
    value = str(text or "")
    limit = max(0, int(limit))
    if len(value) <= limit:
        return value
    marker = f"\n… คำตอบถูกตัดที่ {limit:,} ตัวอักษร"
    if limit <= len(marker):
        return value[:limit]
    return value[:limit - len(marker)].rstrip() + marker


def _paint_tone(text: str, tone: str) -> str:
    paint = {"red": Paint.red, "yellow": Paint.yellow, "green": Paint.green}.get(tone, Paint.green)
    return paint(text)


def _terminal_text_width() -> int:
    """Choose a conservative text width for mobile and desktop terminals."""
    try:
        columns = shutil.get_terminal_size(fallback=(80, 24)).columns
    except OSError:
        columns = 80
    return max(32, min(100, columns - 2))


def _wrap_terminal_line(line: str, width: int) -> list[str]:
    """Wrap prose to the terminal without splitting URLs or control sequences."""
    safe_line = _safe_terminal_line(line)
    if not safe_line.strip():
        return [""]
    return textwrap.wrap(
        safe_line,
        width=max(24, int(width)),
        subsequent_indent="  ",
        break_long_words=False,
        break_on_hyphens=False,
        replace_whitespace=True,
        drop_whitespace=True,
    ) or [safe_line]


def ai_say(text: str) -> None:
    """Render a compact chat-style reply with clear answer/evidence/warning labels."""
    sections = response_sections(_limit_response_chars(text))
    width = _terminal_text_width()
    for index, (label, body, section_tone) in enumerate(sections):
        badge = {"red": "⚠", "yellow": "ℹ", "green": "✓"}.get(section_tone, "✓")
        say(_paint_tone(f"{badge} {label}", section_tone))
        for line in body.splitlines():
            if not line.strip():
                say("")
                continue
            for wrapped_line in _wrap_terminal_line(line, width):
                # Color the heading, not every sentence. This keeps long replies
                # readable while preserving the warning/evidence distinction.
                say(wrapped_line)
        if index + 1 < len(sections):
            say("")


def _processing_hint(text: str) -> str | None:
    """Return a brief pre-result status for queries and commands that may take time."""
    value = str(text or "").strip()
    if not value:
        return None
    if not value.startswith("/"):
        if value.casefold() in {
            "help", "help all", "commands", "commands all", "ช่วยเหลือ", "คำสั่ง", "คำสั่งทั้งหมด", "?",
        }:
            return None
        return "กำลังคิดคำตอบและตรวจแหล่งที่เปิดไว้ถ้าจำเป็น — ข้อความนี้ยังไม่ใช่คำตอบ"

    command, _, argument = value[1:].partition(" ")
    command = command.casefold()
    argument = argument.strip()
    if command in {"คิด", "think", "why"} and argument:
        return "กำลังสรุปขั้นตอนก่อนคำตอบ"
    if command in {"osiris", "world", "สถานการณ์"} and argument.casefold() in {"", "refresh", "รีเฟรช", "full", "ครบชุด"}:
        return "กำลังรีเฟรช OSIRIS ทั้ง registry และคัดข้อมูลไทย/งานช่าง — raw จะเก็บในเครื่องเท่านั้น"
    if command in {"shell", "run", "รัน"} and argument.casefold().startswith("auto "):
        return "กำลังตรวจแผน read-only และข้อจำกัดความปลอดภัยก่อนเริ่มงาน"
    if command in {"วาดรูป", "draw"} and argument:
        return "กำลังตรวจ opt-in และความปลอดภัยก่อนส่งคำขอภาพ"
    if command in {"ข่าว", "news"} and argument:
        return "กำลังดึงข่าวจากแหล่ง RSS ที่ตั้งไว้"
    if command in {"วิกิ", "wiki"} and argument and argument.casefold() not in {"สถานะ", "status"}:
        return "กำลังค้นหรือเปิดสำเนา Wikipedia"
    if command in {"webscan", "website-scan", "scan-site"} and argument:
        return "กำลังตรวจ opt-in/allowlist แล้วสแกนขอบเขตเว็บไซต์แบบจำกัด"
    cloud_action = argument.casefold().split(maxsplit=1)[0] if argument else ""
    if command in {"คลาวด์", "cloud", "sync"} and cloud_action in {
        "ตรวจ", "test", "status", "ส่ง", "push", "sync", "รับ", "pull", "download", "รีไทร์", "retry",
    }:
        return "กำลังตรวจหรือซิงค์ข้อมูลกับ Supabase ตามคำสั่ง"
    if command in {"ai-tools", "aitools"} and argument.casefold() in {"", "models"}:
        return "กำลังดึงเฉพาะรายชื่อโมเดลจาก PublicAI"
    return None


def _processing_say(progress: str) -> None:
    """Render one unobtrusive status line before longer operations."""
    line = "⏳ " + _safe_terminal_line(progress)
    for wrapped_line in _wrap_terminal_line(line, _terminal_text_width()):
        say(Paint.gray(wrapped_line))


class _BusyTurnMonitor:
    """Lock terminal input during a turn, animate status, and reserve lowercase q to cancel."""

    _SPINNER_FRAMES = ("⠋", "⠙", "⠹", "⠸", "⠼", "⠴", "⠦", "⠧", "⠇", "⠏")
    _POLL_SECONDS = 0.08

    def __init__(self, progress: str | None, *, stdin=None, stdout=None):
        self._stdin = sys.stdin if stdin is None else stdin
        if stdout is None:
            default_stdout = sys.stdout
            self._stdout = (
                default_stdout
                if self._stream_is_tty(default_stdout) or not self._stream_is_tty(sys.stderr)
                else sys.stderr
            )
        else:
            self._stdout = stdout
        self._has_progress = bool(progress)
        self._status = _safe_terminal_line(progress or "กำลังประมวลผล")
        if len(self._status) > 48:
            self._status = self._status[:47].rstrip() + "…"

        self._stop = threading.Event()
        self._cancel_requested = threading.Event()
        self._rejected_send = threading.Event()
        self._output_lock = threading.Lock()
        self._thread: threading.Thread | None = None
        self._keyboard_mode: str | None = None
        self._keyboard_active = False
        self._rendered = False
        self._typed_characters = 0
        self._fd: int | None = None
        self._termios = None
        self._saved_termios = None
        self._windows_console = None

    @staticmethod
    def _stream_is_tty(stream) -> bool:
        try:
            return bool(stream.isatty())
        except (AttributeError, OSError, ValueError):
            return False

    @property
    def cancelled(self) -> bool:
        return self._cancel_requested.is_set()

    @property
    def rejected_send(self) -> bool:
        return self._rejected_send.is_set()

    def _enable_busy_input(self) -> bool:
        if not self._stream_is_tty(self._stdin):
            return False
        try:
            self._fd = self._stdin.fileno()
        except (AttributeError, OSError, ValueError):
            return False

        if os.name == "nt":
            try:
                import ctypes
                from ctypes import wintypes

                kernel32 = ctypes.windll.kernel32
                kernel32.GetStdHandle.argtypes = [wintypes.DWORD]
                kernel32.GetStdHandle.restype = wintypes.HANDLE
                kernel32.GetConsoleMode.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
                kernel32.GetConsoleMode.restype = wintypes.BOOL
                kernel32.SetConsoleMode.argtypes = [wintypes.HANDLE, wintypes.DWORD]
                kernel32.SetConsoleMode.restype = wintypes.BOOL
                handle = kernel32.GetStdHandle(wintypes.DWORD(-10).value)
                mode = wintypes.DWORD()
                if not handle or not kernel32.GetConsoleMode(handle, ctypes.byref(mode)):
                    return False
                self._windows_console = (kernel32, handle, mode.value)
                # Turn off line buffering, echo, and Ctrl+C signal handling while busy.
                if not kernel32.SetConsoleMode(handle, mode.value & ~0x0007):
                    self._windows_console = None
                    return False
                self._keyboard_mode = "windows"
                self._keyboard_active = True
                return True
            except (AttributeError, OSError, ImportError, TypeError, ValueError):
                return False

        try:
            import termios
            import tty

            saved = termios.tcgetattr(self._fd)
            termios.tcflush(self._fd, termios.TCIFLUSH)
            tty.setraw(self._fd, termios.TCSANOW)
            self._termios = termios
            self._saved_termios = saved
            self._keyboard_mode = "posix"
            self._keyboard_active = True
            return True
        except Exception:  # noqa: BLE001 — raw terminal input is an optional platform feature
            return False

    def __enter__(self):
        try:
            self._enable_busy_input()
        except Exception:  # noqa: BLE001 — terminal input support must not break the CLI
            self._keyboard_active = False
            self._keyboard_mode = None
        if not self._keyboard_active and self._has_progress and self._stream_is_tty(self._stdout):
            suffix = " · ส่งไม่ได้ · q หยุด" if self._keyboard_active else " · ส่งไม่ได้"
            line = "⏳ " + self._status + suffix
            self._stdout.write(Paint.gray(line) + "\n")
            self._stdout.flush()
        return self

    def start(self) -> None:
        """Start the non-blocking key watcher and spinner after entering the context."""
        if not self._keyboard_active or self._thread is not None:
            return
        if self._has_progress and self._stream_is_tty(self._stdout):
            self._render_status(0)
        self._thread = threading.Thread(target=self._watch_input, name="rcmb-busy-input", daemon=True)
        try:
            self._thread.start()
        except Exception:
            self._thread = None
            self._restore_busy_input()
            raise

    def __exit__(self, exc_type, exc, traceback) -> bool:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=1.0)
        self._restore_busy_input()
        if self._rendered:
            with self._output_lock:
                try:
                    self._stdout.write("\r\x1b[2K")
                    self._stdout.flush()
                except (OSError, ValueError):
                    pass
        return False

    def _restore_busy_input(self) -> None:
        if self._keyboard_mode == "posix" and self._fd is not None and self._termios is not None:
            try:
                self._termios.tcflush(self._fd, self._termios.TCIFLUSH)
            except (OSError, ValueError):
                pass
            try:
                self._termios.tcsetattr(self._fd, self._termios.TCSADRAIN, self._saved_termios)
            except (OSError, ValueError):
                pass
        elif self._keyboard_mode == "windows" and self._windows_console is not None:
            kernel32, handle, mode = self._windows_console
            try:
                kernel32.SetConsoleMode(handle, mode)
            except (OSError, ValueError):
                pass
        self._keyboard_mode = None
        self._keyboard_active = False

    def _read_key(self, timeout: float):
        if self._keyboard_mode == "windows":
            try:
                import msvcrt
            except ImportError:
                return None
            deadline = time.monotonic() + timeout
            while not self._stop.is_set():
                if msvcrt.kbhit():
                    key = msvcrt.getwch()
                    if key in ("\x00", "\xe0") and msvcrt.kbhit():
                        msvcrt.getwch()  # consume the second byte of an extended key
                        return None
                    return key
                remaining = deadline - time.monotonic()
                if remaining <= 0 or self._stop.wait(min(0.02, remaining)):
                    return None
            return None

        if self._keyboard_mode == "posix" and self._fd is not None:
            import select

            try:
                readable, _, _ = select.select([self._fd], [], [], timeout)
                return os.read(self._fd, 1) if readable else None
            except (OSError, ValueError):
                return None
        return None

    @staticmethod
    def _is_text_key(key) -> bool:
        if isinstance(key, bytes):
            return bool(key) and key[0] >= 0x20 and key[0] != 0x7F
        return isinstance(key, str) and len(key) == 1 and key.isprintable()

    def _handle_busy_key(self, key) -> None:
        if key in (b"q", "q"):
            self._cancel_requested.set()
            self._stop.set()
            _thread.interrupt_main()
            return
        if key in (b"\r", b"\n", "\r", "\n"):
            if self._typed_characters:
                self._rejected_send.set()
                self._typed_characters = 0
                self._render_status(0)
            return
        if key in (b"\x08", b"\x7f", "\x08", "\x7f"):
            self._typed_characters = max(0, self._typed_characters - 1)
            return
        if self._is_text_key(key):
            self._typed_characters += 1

    def _render_status(self, frame_index: int) -> None:
        if not self._stream_is_tty(self._stdout):
            return
        frame = self._SPINNER_FRAMES[frame_index % len(self._SPINNER_FRAMES)]
        if self.rejected_send:
            line = f"{frame} กำลังทำงาน · ข้อความไม่ได้ส่ง · q หยุด"
        else:
            line = f"{frame} {self._status} · ส่งไม่ได้ · q หยุด"
        width = _terminal_text_width()
        if len(line) > width:
            line = line[:max(1, width - 1)].rstrip() + "…"
        with self._output_lock:
            try:
                self._stdout.write("\r\x1b[2K" + Paint.gray(line))
                self._stdout.flush()
                self._rendered = True
            except (OSError, ValueError):
                pass

    def _watch_input(self) -> None:
        frame_index = 0
        started = time.monotonic()
        next_frame = started if self._has_progress else started + 0.16
        while not self._stop.is_set():
            key = self._read_key(self._POLL_SECONDS)
            if key is not None:
                self._handle_busy_key(key)
                if self._stop.is_set():
                    return
            now = time.monotonic()
            if now >= next_frame:
                self._render_status(frame_index)
                frame_index += 1
                next_frame = now + 0.12


def banner(db: dict) -> None:
    """Show a compact, mobile-friendly session summary and a clear first action."""
    stats = learner.stats(db)
    say("")
    say(Paint.bold("RCMB v2.0.0 · ULTRATHINK"))
    say(f"{stats['owner']} · {stats['studio']}")
    say(
        f"ความรู้ {Paint.green(str(stats['knowledge']))} · "
        f"สกิล {Paint.green(str(stats['skills']))} · "
        f"แชต {stats['memory']}/{C.MAX_CHAT_MEMORY}"
    )
    say(f"วันนี้ {C.thai_datetime(C.now())}")
    say(f"เรียนแล้ว {stats['learned_today']} · คำถามค้าง {stats['unknown_today']}")
    say(Paint.gray("พิมพ์คำถามได้เลย · help = เมนู · /help all = คำสั่งทั้งหมด"))
    say("")


# ===============================================================
# ตัวจัดการสถานะ (db + brain + session context จาก cache/live OSIRIS)
# ===============================================================
_LOAD_OSIRIS_CONTEXT = object()
_SETTINGS_TOGGLES = {
    "wiki": "AI_AGAIN_WIKIPEDIA",
    "wikipedia": "AI_AGAIN_WIKIPEDIA",
    "วิกิ": "AI_AGAIN_WIKIPEDIA",
    "google": "AI_AGAIN_GOOGLE_SEARCH",
    "google-search": "AI_AGAIN_GOOGLE_SEARCH",
    "deep-search": "AI_AGAIN_GOOGLE_DEEP_SEARCH",
    "google-deep-search": "AI_AGAIN_GOOGLE_DEEP_SEARCH",
    "หน้าเว็บ": "AI_AGAIN_GOOGLE_DEEP_SEARCH",
    "อ่านหน้าเว็บ": "AI_AGAIN_GOOGLE_DEEP_SEARCH",
    "motozmo": "AI_AGAIN_MOTOZMO",
    "public-ai": "AI_AGAIN_PUBLIC_AI",
    "ai": "AI_AGAIN_PUBLIC_AI",
    "image": "AI_AGAIN_PUBLIC_IMAGE",
    "public-image": "AI_AGAIN_PUBLIC_IMAGE",
    "ภาพ": "AI_AGAIN_PUBLIC_IMAGE",
    "วาดรูป": "AI_AGAIN_PUBLIC_IMAGE",
    "google-tts": "AI_AGAIN_GOOGLE_TTS",
    "tts": "AI_AGAIN_GOOGLE_TTS",
    "พูด": "AI_AGAIN_GOOGLE_TTS",
    "webscan": "AI_AGAIN_WEBSITE_SCAN",
    "website-scan": "AI_AGAIN_WEBSITE_SCAN",
    "scan-site": "AI_AGAIN_WEBSITE_SCAN",
}
_SETTINGS_TOGGLE_LABELS = {
    "AI_AGAIN_WIKIPEDIA": "ค้น Wikipedia",
    "AI_AGAIN_GOOGLE_SEARCH": "Google Search snippets",
    "AI_AGAIN_GOOGLE_DEEP_SEARCH": "อ่านข้อความหน้าเว็บผลค้น Google",
    "AI_AGAIN_MOTOZMO": "Motozmo motorcycle repair (opt-in)",
    "AI_AGAIN_PUBLIC_AI": "AI Horde public chat (opt-in)",
    "AI_AGAIN_PUBLIC_IMAGE": "AI Horde image generation (opt-in)",
    "AI_AGAIN_GOOGLE_TTS": "Google Cloud Text-to-Speech (opt-in)",
    "AI_AGAIN_WEBSITE_SCAN": "Allowlisted website scan (opt-in)",
}
_SETTINGS_VALUES = {
    "gemini-key": "GEMINI_API_KEY",
    "gemini-api-key": "GEMINI_API_KEY",
    "google-key": "GOOGLE_API_KEY",
    "google-api-key": "GOOGLE_API_KEY",
    "google-tts-key": "GOOGLE_TTS_API_KEY",
    "google-tts-api-key": "GOOGLE_TTS_API_KEY",
    "webscan-allowlist": "AI_AGAIN_WEBSCAN_ALLOWLIST",
    "website-scan-allowlist": "AI_AGAIN_WEBSCAN_ALLOWLIST",
    "google-translate-key": "GOOGLE_TRANSLATE_API_KEY",
    "google-translate-api-key": "GOOGLE_TRANSLATE_API_KEY",
    "libretranslate-url": "AI_AGAIN_LIBRETRANSLATE_URL",
    "libretranslate-key": "AI_AGAIN_LIBRETRANSLATE_API_KEY",
    "libretranslate-api-key": "AI_AGAIN_LIBRETRANSLATE_API_KEY",
    "google-cse": "GOOGLE_CSE_ID",
    "google-cse-id": "GOOGLE_CSE_ID",
    "supabase-url": "AI_AGAIN_SUPABASE_URL",
    "supabase-key": "AI_AGAIN_SUPABASE_KEY",
    "supabase-publishable-key": "AI_AGAIN_SUPABASE_KEY",
    "device-id": "AI_AGAIN_DEVICE_ID",
    "device-token": "AI_AGAIN_DEVICE_TOKEN",
    "whisper-bin": "AI_AGAIN_WHISPER_BIN",
    "whisper-model": "AI_AGAIN_WHISPER_MODEL",
    "motozmo-server": "AI_AGAIN_MOTOZMO_SERVER",
    "motozmo-node": "AI_AGAIN_MOTOZMO_NODE",
    "osiris-url": "AI_AGAIN_OSIRIS_URL",
}
_SETTINGS_VALUES.update(
    {
        key.casefold().replace("_", "-"): key
        for key in user_settings.ALLOWED_KEYS
        if key not in user_settings.TOGGLE_DEFAULTS
    }
)
_SETTINGS_LABELS = {
    "GEMINI_API_KEY": "Gemini API key",
    "GOOGLE_TTS_API_KEY": "Google Cloud Text-to-Speech API key",
    "AI_AGAIN_WEBSCAN_ALLOWLIST": "Exact website-scan allowlist",
    "GOOGLE_API_KEY": "Google API key",
    "GOOGLE_TRANSLATE_API_KEY": "Google Cloud Translation API key",
    "AI_AGAIN_LIBRETRANSLATE_API_KEY": "LibreTranslate API key (optional)",
    "AI_AGAIN_LIBRETRANSLATE_URL": "LibreTranslate HTTPS root URL",
    "AI_AGAIN_TRANSLATOR_PROVIDER": "Translation provider",
    "GOOGLE_CSE_ID": "Google CSE ID",
    "AI_AGAIN_SUPABASE_URL": "Supabase URL",
    "AI_AGAIN_SUPABASE_KEY": "Supabase publishable key",
    "AI_AGAIN_DEVICE_ID": "Supabase device ID",
    "AI_AGAIN_DEVICE_TOKEN": "Supabase device token",
    "AI_AGAIN_WHISPER_BIN": "whisper.cpp executable path",
    "AI_AGAIN_WHISPER_MODEL": "whisper.cpp model path",
    "AI_AGAIN_MOTOZMO_SERVER": "Motozmo MCP server.js path",
    "AI_AGAIN_MOTOZMO_NODE": "Node.js executable",
    "AI_AGAIN_OSIRIS_URL": "OSIRIS public map URL",
}


def _settings_token(value: str) -> str:
    """Normalize menu names without interpreting any supplied setting value."""
    return "-".join(str(value or "").strip().casefold().replace("_", "-").split())


def _google_setup_feedback(status: dict | None = None) -> str:
    """Explain Google Search readiness using presence flags only; never expose credentials."""
    status = status or google_search.config_status()
    commands = {
        google_search.API_KEY_ENV: "/ตั้งค่า ตั้ง google-key",
        google_search.ENGINE_ID_ENV: "/ตั้งค่า ตั้ง google-cse-id",
    }
    labels = {
        google_search.API_KEY_ENV: "Google API key",
        google_search.ENGINE_ID_ENV: "Google CSE ID",
    }
    missing = status.get("missing_credentials", [])
    if missing:
        missing_labels = [labels[key] for key in missing if key in labels]
        setup_commands = [commands[key] for key in missing if key in commands]
        details = f"Google Search ยังตั้งค่าไม่ครบ — ขาด {', '.join(missing_labels)}"
        if setup_commands:
            details += f"; ตั้งด้วย {' และ '.join(setup_commands)}"
        if google_search.API_KEY_ENV in missing:
            details += (
                "\nสร้าง/จำกัด Google Cloud API key: "
                f"{aws_translator.GOOGLE_API_KEYS_GUIDE_URL} — เปิด Custom Search JSON API: "
                f"{aws_translator.GOOGLE_SEARCH_API_ENABLE_URL}"
            )
        if google_search.ENGINE_ID_ENV in missing:
            details += (
                "\nสร้าง Search Engine ID ที่ Programmable Search Engine: "
                f"{aws_translator.GOOGLE_PSE_CONSOLE_URL}"
            )
        details += "\nGoogle API key ต้องเป็น key จาก Google Cloud ที่เปิด Custom Search JSON API; Gemini API key ใช้แทนไม่ได้ครับ"
        return details

    details = "Google Search มี API key และ CSE ID ตั้งค่าแล้ว (ตรวจเฉพาะว่ามีค่า; ยังไม่ได้ยืนยันว่า API ใช้งานได้)"
    if not status.get("enabled", True):
        details += "; ยังปิดอยู่ — เปิดด้วย /ตั้งค่า เปิด google"
    return details


_OFFLINE_BLOCKED_COMMANDS = {
    # Explicit routes that can contact a provider, run a network-capable shell
    # command, sync cloud data, or migrate/filter logs at startup.
    "news", "ข่าว", "ข่าวการเงิน",
    "wiki", "วิกิ", "wikipedia",
    "translate", "translate-filter", "session-start",
    "cloud", "คลาวด์", "sync",
    "ai-tools", "aitools",
    "draw", "วาดรูป",
    "music", "แต่งเพลง",
    "tts", "speak", "พูด", "text-to-audio",
    "webscan", "scan-site", "website-scan",
    "shell", "run", "รัน",
}


class App:
    def __init__(
        self,
        db: dict,
        osiris_context=_LOAD_OSIRIS_CONTEXT,
        online_research: bool | None = None,
        online_google_search: bool | None = None,
        online_public_ai: bool | None = None,
        online_motozmo: bool | None = None,
        offline_mode: bool = False,
        online_google_tts: bool | None = None,
        online_website_scan: bool | None = None,
    ):
        self.db = db
        self.settings_load_error = ""
        try:
            user_settings.load(C.MEMORY_DIR)
        except user_settings.SettingsError:
            self.settings_load_error = "อ่าน settings.local ไม่ได้หรือรูปแบบไม่ถูกต้อง"
        if online_research is None:
            online_research = os.environ.get("AI_AGAIN_WIKIPEDIA", "1").strip().casefold() not in {
                "0", "false", "off", "no",
            }
        if online_google_search is None:
            online_google_search = google_search.is_enabled()
        if online_public_ai is None:
            online_public_ai = public_ai.is_enabled()
        if online_motozmo is None:
            online_motozmo = motozmo.is_enabled()
        if online_google_tts is None:
            online_google_tts = text_to_audio.is_enabled()
        if online_website_scan is None:
            online_website_scan = website_scan.is_enabled()
        self.online_research = bool(online_research)
        self.online_google_search = bool(online_google_search)
        self.online_public_ai = bool(online_public_ai)
        self.online_motozmo = bool(online_motozmo)
        self.online_google_tts = bool(online_google_tts)
        self.online_website_scan = bool(online_website_scan)
        self.offline_mode = bool(offline_mode)
        if osiris_context is _LOAD_OSIRIS_CONTEXT:
            try:
                # Load cached/fresh briefs and the selected public map layers once at startup.
                osiris_context = osiris.fetch_session_snapshot()
            except Exception:  # noqa: BLE001 — optional live data must not prevent startup
                osiris_context = osiris.empty_session_context("unavailable")
        self.osiris_context = osiris_context
        # Sequential-thinking notes are kept only in this App process; they are
        # never copied into RCMB's persistent memory or sent to providers.
        self.sequential_thinking = sequential_thinking.SequentialThinkingSession()
        self.brain = brain_mod.Brain(
            db,
            session_context=osiris_context,
            online_research=self.online_research,
            online_google_search=self.online_google_search,
            online_public_ai=self.online_public_ai,
            online_motozmo=self.online_motozmo,
        )

    # ---------- บันทึก ----------
    def save_all(self) -> None:
        storage.save_all(self.db)

    # ---------- บันทึกบทสนทนาลงความจำ ----------
    def remember_turn(self, user_text: str, ai_text: str) -> None:
        learner.save_message(self.db, "owner", user_text)
        learner.save_message(self.db, "ai", ai_text)
        storage.save_memory(self.db["memory"])

    # ===========================================================
    # ตัว router หลัก: รับข้อความ 1 บรรทัด → คืนข้อความตอบ
    # ===========================================================
    def handle(self, raw: str) -> tuple[str, bool]:
        """
        คืน (ข้อความตอบ, ควรออกจากโปรแกรมไหม)
        """
        text = str(raw or "").strip()
        if len(text) > MAX_TURN_CHARS:
            return _input_limit_message(), False
        if not text:
            return "", False

        # Make the most common command discoverable without requiring a slash.
        plain_command = " ".join(text.casefold().split())
        if plain_command in {"help", "commands", "ช่วยเหลือ", "คำสั่ง", "?"}:
            return self.cmd_help()[0], False
        if plain_command in {"help all", "commands all", "คำสั่งทั้งหมด"}:
            return self.cmd_help("all")[0], False

        # ---------- 1) คำสั่งขึ้นต้นด้วย / ----------
        if text.startswith("/"):
            return self.handle_command(text)

        # ---------- 2) งานที่ค้างรอคำตอบ (ยืนยัน/แก้/สอน) ----------
        pending_reply = self._handle_pending_flow(text)
        if pending_reply is not None:
            return pending_reply, False

        # ---------- 3) เลือกตัวเลือกที่ AI ถามไว้ (1-3) ----------
        choice = brain_mod.parse_choice(text)
        if choice is not None:
            picked = self.brain.pick_choice(choice)
            if picked:
                reply = _limit_response_chars(picked["answer"] + (
                    f"\n\n   (จากที่พี่สอนผมเมื่อ {C.thai_date(picked.get('time'))} "
                    f"— {C.age_text(picked.get('time'))})"
                ))
                self.remember_turn(text, reply)
                return reply, False

        # ---------- 4) "จำไว้ว่า ..." แบบไม่ต้องมี / ----------
        chat_saved = self._maybe_learn_from_chat(text)
        if chat_saved is not None:
            self.remember_turn(text, chat_saved)
            return chat_saved, False

        # ---------- 5) เข้าสมอง (ULTRATHINK) ----------
        thought = self.brain.think(text)
        reply = _limit_response_chars(thought["reply"])

        # OSIRIS material is a temporary session context, never chat/learner memory.
        if thought.get("session_context"):
            return reply, False

        # No unknown question is turned into an automatic teaching task.
        # Explicit /สอน commands still use the manual pending flow below.
        self.remember_turn(text, reply)
        return reply, False

    # ===========================================================
    # คำสั่งทั้งหมด (/...)
    # ===========================================================
    def handle_command(self, text: str) -> tuple[str, bool]:
        body = text[1:].strip()
        if not body:
            return "พิมพ์ /help เพื่อดูคำสั่งทั้งหมดครับพี่", False

        # แยกชื่อคำสั่งกับ argument (รองรับทั้งไทย/อังกฤษ)
        name, _, arg = body.partition(" ")
        name = name.strip().lower()
        arg = arg.strip()

        # เผื่อพิมพ์ติดกัน เช่น /สอนวิธี... → ใช้ชื่อคำสั่งเต็มแทน
        if not arg and name not in COMMANDS:
            for candidate in sorted(COMMANDS, key=len, reverse=True):
                if name.startswith(candidate) and len(name) > len(candidate):
                    arg = body[len(candidate):].strip()
                    name = candidate
                    break

        if self.offline_mode and name in _OFFLINE_BLOCKED_COMMANDS:
            return (
                f"ปิด /{name} ในโหมด --offline เพื่อไม่เรียกบริการภายนอก/เครือข่ายครับ "
                "ใช้ /offline think หรือคำสั่ง local แทนได้",
                False,
            )

        handler = COMMANDS.get(name)
        if handler is None:
            guess = _closest_command(name)
            hint = f" หรือหมายถึง /{guess}?" if guess else ""
            return f"ไม่รู้จักคำสั่ง /{name} ครับพี่{hint} พิมพ์ /help ดูรายการทั้งหมดครับ", False
        return handler(self, arg)

    # ---------------- คำสั่ง: /help ----------------
    def cmd_help(self, arg: str = "") -> tuple[str, bool]:
        mode = " ".join(str(arg or "").casefold().split())
        if mode not in {"all", "full", "ทั้งหมด", "เต็ม", "commands"}:
            return (
                "RCMB · เริ่มต้นเร็ว\n"
                "ถาม        พิมพ์คำถามได้เลย · /ถาม [คำถาม]\n"
                "สอน        /สอน [หัวข้อ] = [ความรู้]\n"
                "แปล        /translate [ข้อความ]\n"
                "T2T        /t2t [คำสั่ง] · Gemini → AI Horde; /t2t simulate · replay\n"
                "ค้นหา      /wiki [question] · /news [query]\n"
                "สถานะ      /status · /ตั้งค่า\n"
                "เครื่องมือ  /offline · /shell · /พูด · /cleanup · /webscan [hostname]\n"
                "ขีดจำกัด    ข้อความ/คำตอบไม่เกิน 1,100 ตัวอักษรต่อครั้ง\n"
                "ระหว่างงาน  รับเฉพาะ q ตัวเล็กเพื่อหยุดฉุกเฉิน\n"
                "คำสั่งทั้งหมด: /help all (หรือพิมพ์ help all)",
                False,
            )

        # Full reference stays available on demand; keep the default view short.
        groups = [
            ("🧠 การเรียนรู้", [
                ("/สอน [หัวข้อ] = [ความรู้]", "สอนความรู้ใหม่ (หัวข้อซ้ำ = อัปเดตของเดิม)"),
                ("/สอน สกิล [ชื่อ] : [ขั้นตอน]", "สอนสกิลเป็นขั้น ๆ เช่น 1. 2. 3."),
                ("/จำไว้ว่า [ข้อความ]", "จำเร็ว ๆ (ถ้ามี = จะแยกหัวข้อ/คำตอบ)"),
                ("/อีสาน สอน [วลี] = [ความหมายไทย]", "เรียนจากคำที่เจ้าของยืนยัน; ไม่เดาคำแปล"),
                ("/อีสาน แปล [วลี]", "ค้นคำตรงตัวจาก memory/isan.json"),
                ("/อีสาน รายการ", "ดูคำที่สอนแล้ว"),
                ("/เรียนรู้จากไฟล์ [path]", "อ่าน .txt/.md แล้วเรียนรู้ทั้งไฟล์"),
                ("/เรียนรู้จากโฟลเดอร์ [path]", "อ่านทุกไฟล์ในโฟลเดอร์"),
                ("/วิกิ [คำถาม]", "ค้น Wikipedia โดยไม่ใช้ API key; ตรวจและเก็บสำเนาคงที่แยกจาก knowledge.json"),
                ("/วิกิ รีเฟรช [คำถาม]", "ค้นแหล่งออนไลน์ใหม่แทน/อัปเดตสำเนา offline"),
                ("/wiki [question]", "alias ภาษาอังกฤษสำหรับค้น Wikipedia"),
                ("/วิกิ สถานะ", "ดูจำนวนสำเนา offline ที่ใช้ได้/หมดอายุ"),
                ("/ตั้งค่า", "ดูสถานะ; เปิด/ปิดแหล่ง; ตั้ง/ล้าง keys ด้วย prompt ซ่อนการพิมพ์ เช่น /ตั้งค่า ตั้ง google-key"),
                ("Google Search", "อ่าน title/snippet และข้อความจากหน้า HTTPS ผลค้นไม่เกิน 2 หน้า พร้อม citations; บันทึกผล evergreen อัตโนมัติเมื่อเปิดใช้"),
                ("Motozmo (opt-in)", "ค้นคู่มือซ่อมมอเตอร์ไซค์ผ่าน local MCP เมื่อไม่พบความรู้เจ้าของ; อ้างลิงก์และไม่บันทึกเป็นคำสอน"),
                ("AI สาธารณะ (opt-in)", "ค้นด้วยข้อความรอบปัจจุบันเท่านั้น; ให้ AI Horde วิเคราะห์ snippets และ follow-up อาจส่งประวัติที่กรองแล้วสูงสุด 4 ข้อความให้ AI เท่านั้น"),
                ("/t2t [คำสั่ง]", "โหมดแยก: Gemini เตรียมพรอมต์และทบทวนผลก่อนหน้า; AI Horde ตอบผู้ใช้เท่านั้น"),
                ("/t2t simulate [คำสั่ง]", "ทดสอบการเตรียมพรอมต์ด้วย Gemini; ไม่เรียก Horde และไม่แสดงพรอมต์ภายใน"),
                ("/t2t feedback [ผลจริง]", "เก็บผลที่ผู้ใช้รายงานไว้ให้ Gemini ทบทวนในรอบ T2T ถัดไป"),
                ("/t2t replay", "ตรวจประวัติ/prompt ล่าสุดในเครื่อง; ไม่เรียกผู้ให้บริการและไม่แก้คำตอบเดิม"),
                ("/คลัง", "สร้างฐานข้อมูล: สำรวจ/อ่านทั้งโฟลเดอร์/ตรวจคุณภาพ"),
                ("/โค้ด [โฟลเดอร์]", "ดูภาพรวมโปรเจกต์เว็บ/แอพ (อ่านได้ทุกชนิดไฟล์)"),
                ("/โค้ด หา [คำ] ใน [โฟลเดอร์]", "ค้นในโค้ดว่าฟังก์ชันอยู่ไฟล์ไหน"),
                ("/โค้ด ตรวจ [โฟลเดอร์]", "หาปัญหาที่เจอบ่อย (TODO/คีย์หลุด/log ค้าง)"),
                ("/อีซียู [ไฟล์]", "ดูไฟล์ ECU: รุ่น/ECU-ID/ขนาด"),
                ("/อีซียู หา [ไฟล์]", "หาแผนที่น้ำมัน/ไฟจุด ใน firmware"),
                ("/อีซียู เทียบ [เก่า] [ใหม่]", "เปลี่ยนอะไรไปบ้าง ทีละไบต์"),
                ("/อีซียู ตรวจ [เดิม] [จูน]", "ตรวจก่อนแฟลช (กัน ECU ตาย)"),
                ("/อีซียู xdf [ไฟล์.xdf]", "อ่านตารางจาก .xdf — บอก offset/ขนาด/ตัวคูณจริง"),
                ("/อีซียู cpu [ไฟล์]", "ตรวจว่า firmware ใช้ CPU อะไร (34 ตระกูล)"),
                ("/จด [อาการ] -> [ที่แก้]", "จดเคสที่ซ่อมแล้ว 1 บรรทัด"),
                ("/จด เคย [คำ]", "ค้นเคสที่เคยซ่อม"),
            ]),
            ("📰 ข่าวเศรษฐกิจ/การเงิน", [
                ("/ข่าว [คำค้น]", "ดึงข่าว RSS ไทย + โลก; คัดคริปโตออก; กรองคำค้นในเครื่อง"),
                ("/news [คำค้น]", "คำสั่งภาษาอังกฤษแทน /ข่าว; ไม่บันทึกข่าวลงคลังความจำ"),
            ]),
            ("🌐 สถานการณ์โลก/ไทย (OSIRIS)", [
                ("/osiris", "รีเฟรช 39 layer keys, เก็บ raw ใน .cache แบบ local-only, คัดไทย/งานช่าง แล้ววิเคราะห์ 3 สีเมื่อเปิด public-ai"),
                ("/osiris [global|thailand|layers]", "ดู brief/session snapshot ที่โหลดไว้; brief cache แยกอายุไม่เกิน 48 ชม."),
                ("/osiris memory", "ดูบทวิเคราะห์ล่าสุดที่จำไว้ในเครื่อง (ไม่เกิน 24 ชม.; ไม่เข้า knowledge/chat)"),
                ("/world", "alias สำหรับรีเฟรช OSIRIS แบบครบชุดเหมือน /osiris"),
            ]),
            ("🔎 การค้นความจำ", [
                ("/ถาม [คำถาม]", "บังคับค้นคลังความรู้ (ไม่เดา)"),
                ("/จำอะไรได้บ้าง", "ดูรายการหัวข้อทั้งหมด"),
                ("/โปรไฟล์", "ดูสิ่งที่ผมจำเกี่ยวกับพี่บอย"),
                ("/รอสอน", "ดูคำถามที่ยังไม่มีคำตอบ (ไม่ใช่คำสั่งสอนอัตโนมัติ)"),
            ]),
            ("✏️ แก้ไข/ลบ", [
                ("/แก้ [หัวข้อ] = [คำตอบใหม่]", "ขอแก้ความรู้ (ต้องยืนยันก่อนทับ)"),
                ("/ลืม [หัวข้อ]", "ลบความรู้นั้นออกจากสมอง"),
                ("/ลืม อีสาน [รหัส/วลี]", "ลบคำจากคลังอีสานแบบตรงตัวเท่านั้น"),
                ("/ยืนยัน", "ยืนยันงานที่ค้าง (เช่น คำตอบที่เพิ่งสอน)"),
                ("/ยกเลิก", "ยกเลิกงานที่ค้าง ไม่บันทึกอะไร"),
            ]),
            ("📊 สรุป/สำรอง", [
                ("/สรุปวันนี้", "สรุปสิ่งที่เรียนรู้วันนี้ (หรือ /สรุปสิ่งที่เรียนรู้วันนี้)"),
                ("/status", "สถิติทั้งหมด + ที่อยู่ไฟล์ข้อมูล"),
                ("/export", "สำรองความรู้ออกเป็น knowledge_backup.txt"),
            ]),
            ("🛡️ อื่น ๆ", [
                ("/คิด [คำถาม]", "โชว์การคิด 4 ขั้น (ULTRATHINK) ก่อนตอบ"),
                ("/cleanup [ยืนยัน]", "ตรวจ/ลบเฉพาะไฟล์ชั่วคราวเก่าที่ RCMB สร้างเอง"),
                ("/offline [check|manual|diagnose|repair|install|review|think]", "ใช้เครื่องมือระบบแบบ offline หรือคิดเป็นลำดับในหน่วยความจำ process; ไม่รันคำสั่งหรือบันทึก thought ลงไฟล์"),
                ("/shell [คำสั่ง]", "รัน shell เดี่ยวใน whitelist; ภาษาคนจะเข้าแผนอัตโนมัติ read-only ที่รู้จัก"),
                ("/shell auto [งาน] หรือ /run [งาน]", "วางแผน/รันงานที่มั่นใจโดยไม่ถามซ้ำ; มีงบเวลาและรายงานผล/CPU/RAM"),
                ("/shell metrics", "ดูอัตราสำเร็จ เวลา CPU/RAM ของงานอัตโนมัติย้อนหลัง"),
                ("/นโยบาย", "ดูนโยบาย Safe Shell"),
                ("/ช่องทาง", "ดูสถานะจริง: opt-in ภายนอก, local whisper.cpp, เนื้อเพลง และ Facebook ที่ปิดไว้"),
                ("/translate [ข้อความ]", "แปลไทย-อังกฤษโดยใช้คำแปล JSONL ที่อนุมัติก่อน แล้วจึงเรียก provider ที่เลือก"),
                ("/translate-fix ไทย = English", "สอน/แก้คำแปลด้วยมือ; บันทึก source=manual, score=100, approved=1"),
                ("/translate-logs [--date YYYY-MM-DD]", "ดูผลล่าสุด หรือ LOG ดิบรายวันที่ระบุ"),
                ("/translate-filter [--date YYYY-MM-DD]", "คัดกรอง LOG รายวันลงไฟล์ JSONL ตามเรื่อง โดยคง LOG ดิบไว้"),
                ("/translate-stats", "ดูจำนวนแถวต่อไฟล์, ไฟล์ใกล้เต็ม และ AWS calls ที่ประหยัด"),
                ("/session-start", "สั่งตรวจ LOG เก่าด้วยมือ; เก็บ LOG วันเดิมไว้เสมอ"),
                ("/ai-tools models", "ดึงเฉพาะรายชื่อ model จาก PublicAI เมื่อเรียกคำสั่ง; ไม่ส่ง prompt/ความจำ"),
                ("/model-assets [scan <path>|findings]", "สแกน weights/ภาพในเครื่องแบบ read-only หรือดูบันทึกผลค้น MotorBoy; ไม่อัปโหลด/คัดลอกไฟล์"),
                ("/คลาวด์", "ซิงค์ความรู้ขึ้น Supabase (ส่ง/รับ/ตรวจ/คิว)"),
                ("/วาดรูป [คำอธิบาย]", "สร้างภาพ SFW จริงผ่าน AI Horde เมื่อ opt-in; ค่าเริ่มต้นปิด"),
                ("/แต่งเพลง [เรื่อง]", "สร้างเนื้อเพลงเต็มแบบ offline; ใช้ AI Horde เพิ่มได้เมื่อ opt-in (ไม่สร้างเสียงร้อง)"),
                ("/พูด [ข้อความ] หรือ /tts [ข้อความ]", "สร้างเสียงพูดเป็น MP3 ด้วย Google Cloud TTS; ต้อง opt-in และตั้ง key แยก"),
                ("/webscan [HTTPS hostname]", "สแกนเฉพาะเว็บที่เป็นเจ้าของ/ได้รับอนุญาตและอยู่ใน exact allowlist; nmap TCP connect top 100, curl HEAD, wget spider; ห้ามส่ง flags/คำสั่งอิสระ"),
                ("/เสียง <ไฟล์> หรือ /เสียง สอน <ไฟล์>", "ถอดเสียงในเครื่องด้วย whisper.cpp; ไฟล์บีบอัดต้องมี ffmpeg; สอนเข้าคลังเฉพาะเมื่อใช้ สอน"),

                ("/help หรือ /ช่วยเหลือ", "โชว์รายการนี้"),
                ("/ออก", "บันทึกแล้วออกจากโปรแกรม"),
            ]),
        ]
        lines = ["RCMB · คำสั่งทั้งหมด", "พิมพ์ help หรือ /help เพื่อกลับหน้าเริ่มต้น"]
        for title, rows in groups:
            lines.append("")
            lines.append(title)
            for command, desc in rows:
                lines.append(f"   {command}")
                lines.append(f"      → {desc}")
        lines.append("")
        lines.append("💡 ถ้าไม่พบในความจำ/แหล่งค้น ผมจะไม่เดา; พี่สอนได้เองด้วย /สอน")
        return "\n".join(lines), False

    # ---------------- คำสั่ง: /สอน ----------------
    def cmd_teach(self, arg: str) -> tuple[str, bool]:
        if not arg:
            return (
                "สอนผมแบบนี้ครับพี่:\n"
                "   /สอน วิธีเปลี่ยนน้ำมันเครื่อง = 1.ถ่ายน้ำมันเก่า 2.เปลี่ยนกรอง 3.เติมใหม่\n"
                "   /สอน สกิล ตั้งศูนย์ล้อ : 1.ยกขาตั้ง 2.วัดแนวล้อ 3.ปรับสกรู",
                False,
            )

        # --- สกิล: /สอน สกิล [ชื่อ] : [ขั้นตอน] ---
        if arg.lower().startswith("สกิล") or arg.lower().startswith("skill"):
            rest = arg.split(" ", 1)[1].strip() if " " in arg else ""
            name, steps = _split_skill(rest)
            if not name or not steps:
                return (
                    "รูปแบบสกิลต้องเป็น: /สอน สกิล [ชื่อสกิล] : [ขั้นตอน]\n"
                    "   ตัวอย่าง: /สอน สกิล เปลี่ยนยาง : 1.ยกขาตั้ง 2.ถอดล้อ 3.ใส่ยางใหม่",
                    False,
                )
            result = learner.teach_skill(self.db, name, steps)
            if not result["ok"]:
                return f"บันทึกสกิลไม่สำเร็จครับ: {result.get('error')}", False
            skill = result["item"]
            verb = "จำสกิลใหม่" if result["status"] == "created" else "อัปเดตสกิล"
            self._autosave_quiet()
            return (
                f"รับทราบครับพี่ จำแล้ว! {verb} “{skill['skill_name']}” "
                f"({len(skill['steps'])} ขั้นตอน) ผมจะใช้ตอบครั้งหน้าครับ\n"
                + "\n".join(f"   {i}. {s}" for i, s in enumerate(skill["steps"], 1)),
                False,
            )

        # --- ความรู้: /สอน [หัวข้อ] = [ความรู้] ---
        topic, answer = _split_teach(arg)
        if not topic:
            return (
                "ต้องมีหัวข้อครับพี่ ลองพิมพ์: /สอน [หัวข้อ] = [ความรู้]\n"
                "   ถ้าอยากให้ผมตอบคำถามที่ผมยังไม่รู้ ให้ใช้ /สอน ตามด้วยคำถามเดิมครับ",
                False,
            )
        if not answer:
            # ยังไม่มีคำตอบ → เก็บ pending ไว้รอคำตอบ
            self.db["memory"]["pending"] = {
                "kind": "teach",
                "topic": topic,
                "question": topic,
                "new_answer": "",
                "awaiting_answer": True,
                "source": "manual",
                "created": C.stamp(),
            }
            storage.save_memory(self.db["memory"])
            return (
                f"ได้ครับพี่ หัวข้อ “{topic}” ผมยังไม่มีคำตอบ\n"
                f"   พิมพ์ความรู้ต่อมาได้เลยครับ (หรือ /สอน {topic} = [คำตอบ])",
                False,
            )

        result = learner.teach(
            self.db, topic=topic, answer=answer, source="manual", confidence=100
        )
        if not result["ok"]:
            return f"บันทึกไม่สำเร็จครับ: {result.get('error')}", False

        learner.resolve_unknown(self.db, topic)
        item = result["item"]
        self._autosave_quiet()

        if result["status"] == "updated":
            return (
                f"รับทราบครับพี่ จำแล้ว! อัปเดตหัวข้อ “{item['topic']}” ให้ใหม่แล้ว "
                f"(ความมั่นใจ {item['confidence']}%) ผมจะใช้ตอบครั้งหน้าครับ",
                False,
            )
        stats = learner.stats(self.db)
        return (
            f"รับทราบครับพี่ จำแล้ว! หัวข้อ “{item['topic']}” "
            f"ผมจะใช้ตอบครั้งหน้าครับ 🧠\n"
            f"   (ความมั่นใจ {item['confidence']}% | ความรู้ทั้งหมด {stats['knowledge']} เรื่อง)",
            False,
        )

    # ---------------- คำสั่ง: /อีสาน ----------------
    def cmd_isan(self, arg: str = "") -> tuple[str, bool]:
        """สอน/ค้นคำอีสานจากข้อมูลเจ้าของเท่านั้น; ไม่แปลด้วยการเดาหรือคำใกล้เคียง"""
        sub, _, rest = arg.partition(" ")
        sub_key = sub.strip().casefold()
        rest = rest.strip()
        help_text = (
            "คลังภาษาอีสานเรียนจากคำที่พี่สอนเองเท่านั้นครับ — ยังไม่มีคำตั้งต้นและไม่เดา\n"
            "   /อีสาน สอน [คำ/วลี] = [ความหมายภาษาไทย]\n"
            "   /อีสาน สอน [คำ/วลี] = [ความหมาย] | พื้นที่=[ถิ่น] | บริบท=[บริบท]\n"
            "   /อีสาน แปล [คำ/วลี] [| พื้นที่=... | บริบท=...]\n"
            "   /อีสาน ค้น [คำหรือความหมาย]   |   /อีสาน รายการ\n"
            "   ลบเฉพาะเมื่อสั่ง: /ลืม อีสาน [รหัส/วลี]"
        )
        if sub_key in ("", "help", "ช่วยเหลือ", "วิธีใช้"):
            return help_text, False

        try:
            if sub_key in ("สอน", "teach", "learn"):
                phrase, separator, raw_fields = rest.partition("=")
                if not separator:
                    return help_text, False
                meaning, options, error = _split_isan_fields(raw_fields)
                if error or not phrase.strip() or not meaning:
                    return error or help_text, False
                result = isan.teach(
                    phrase,
                    meaning,
                    region=options.get("region", ""),
                    context=options.get("context", ""),
                    memory_dir=C.MEMORY_DIR,
                )
                if result["status"] == "created":
                    entry = result["entry"]
                    details = []
                    if entry.get("region"):
                        details.append(f"พื้นที่: {entry['region']}")
                    if entry.get("context"):
                        details.append(f"บริบท: {entry['context']}")
                    suffix = " | ".join(details)
                    return (
                        f"บันทึกตามที่พี่สอนแล้วครับ: {entry['phrase']} = {entry['meaning_th']}\n"
                        f"   รหัส {entry['id']} · เก็บใน memory/isan.json"
                        + (f" · {suffix}" if suffix else "")
                        + "\n   ใช้แปลแบบตรงตัว: /อีสาน แปล [คำ/วลี]",
                        False,
                    )
                if result["status"] == "unchanged":
                    entry = result["entry"]
                    return f"มีคู่นี้อยู่แล้วครับพี่ ไม่ได้เขียนทับ: {entry['phrase']} = {entry['meaning_th']}", False
                if result["status"] == "conflict":
                    entry = result["entry"]
                    return (
                        f"คำนี้มีความหมายเดิมอยู่แล้วครับ: {entry['phrase']} = {entry['meaning_th']}\n"
                        f"   ผมไม่ทับเงียบ ๆ; ถ้าจะเปลี่ยน ให้สั่ง /ลืม อีสาน {entry['id']} แล้วสอนใหม่",
                        False,
                    )
                if result["status"] == "needs_context":
                    return (
                        "มีคำสะกดเดียวกันหลายรายการ จึงยังไม่บันทึกครับ\n"
                        "   ระบุพื้นที่หรือบริบท เช่น `| พื้นที่=[ถิ่น]` หรือ `| บริบท=[ความหมายเฉพาะ]`",
                        False,
                    )
                return f"บันทึกไม่ได้ครับพี่: {result.get('error', 'ข้อมูลไม่ครบ')}", False

            if sub_key in ("แปล", "translate", "lookup"):
                phrase, options, error = _split_isan_fields(rest)
                if error:
                    return error, False
                if not phrase:
                    return "พิมพ์: /อีสาน แปล [คำ/วลี]", False
                result = isan.lookup(
                    phrase,
                    region=options.get("region", ""),
                    context=options.get("context", ""),
                    memory_dir=C.MEMORY_DIR,
                )
                if result["status"] == "found":
                    entry = result["entry"]
                    details = []
                    if entry.get("region"):
                        details.append(f"พื้นที่: {entry['region']}")
                    if entry.get("context"):
                        details.append(f"บริบท: {entry['context']}")
                    suffix = f" ({' | '.join(details)})" if details else ""
                    return f"จากคลังที่พี่สอน: {entry['phrase']} = {entry['meaning_th']}{suffix}", False
                if result["status"] == "ambiguous":
                    lines = ["คำนี้มีหลายรายการ ผมไม่เลือกความหมายเองครับ — ระบุพื้นที่/บริบทเพิ่ม:"]
                    for entry in result["matches"][:10]:
                        label = " | ".join(x for x in (entry.get("region"), entry.get("context")) if x)
                        lines.append(f"   • {entry['id']}: {entry['meaning_th']}" + (f" ({label})" if label else ""))
                    lines.append("   รูปแบบ: /อีสาน แปล [คำ] | พื้นที่=[ถิ่น] | บริบท=[บริบท]")
                    return "\n".join(lines), False
                return (
                    f"ยังไม่มีคำแปลตรงตัวของ “{phrase}” ในคลังครับ ผมจะไม่เดา\n"
                    f"   ถ้าพี่ทราบ สอนด้วย: /อีสาน สอน {phrase} = [ความหมายภาษาไทย]",
                    False,
                )

            if sub_key in ("ค้น", "search"):
                if not rest:
                    return "พิมพ์: /อีสาน ค้น [คำหรือความหมาย]", False
                entries = isan.search(rest, memory_dir=C.MEMORY_DIR)
                if not entries:
                    return "ไม่พบรายการที่ตรงกับข้อความค้นหาครับ (ยังไม่เดาคำใกล้เคียง)", False
                lines = [f"พบในคลังภาษาอีสาน {len(entries)} รายการ:"]
                for entry in entries[:15]:
                    label = " | ".join(x for x in (entry.get("region"), entry.get("context")) if x)
                    lines.append(
                        f"   • {entry['id']}: {entry['phrase']} = {entry['meaning_th']}"
                        + (f" ({label})" if label else "")
                    )
                return "\n".join(lines), False

            if sub_key in ("รายการ", "list"):
                entries = isan.load(C.MEMORY_DIR)["entries"]
                if not entries:
                    return "คลังภาษาอีสานยังว่างครับ — เริ่มสอนด้วย /อีสาน สอน [คำ/วลี] = [ความหมายภาษาไทย]", False
                lines = [f"คำ/วลีที่พี่สอนแล้ว {len(entries)} รายการ:"]
                for entry in entries[-20:]:
                    label = " | ".join(x for x in (entry.get("region"), entry.get("context")) if x)
                    lines.append(
                        f"   • {entry['id']}: {entry['phrase']} = {entry['meaning_th']}"
                        + (f" ({label})" if label else "")
                    )
                return "\n".join(lines), False

            return help_text, False
        except (isan.IsanDataError, storage.StorageError, OSError) as exc:
            return f"คลังภาษาอีสานอ่าน/บันทึกไม่ได้ครับ: {exc}", False

    # ---------------- คำสั่ง: /ถาม ----------------
    def cmd_ask(self, arg: str) -> tuple[str, bool]:
        if not arg:
            return "จะให้ผมค้นเรื่องอะไรครับพี่? พิมพ์: /ถาม [คำถาม]", False

        hits = learner.search_knowledge(self.db, arg, limit=3)
        skill_hits = learner.search_skills(self.db, arg, limit=3)

        if not hits and not skill_hits:
            learner.log_unknown(self.db, arg, channel="ask")
            self._autosave_quiet()
            return (
                f"ไม่พบ “{arg}” ในคลังความรู้ครับพี่ ผมจะไม่เดา\n"
                f"   หากต้องการบันทึกไว้เอง ใช้ /สอน {C.one_line(arg, 40)} = [คำตอบ]",
                False,
            )

        lines: list[str] = []
        if hits:
            top = hits[0]
            lines.append(f"เจอ {len(hits)} รายการครับพี่ — อันที่ตรงที่สุด:")
            lines.append("")
            lines.append(f"📌 {top['topic']}")
            lines.extend(f"   {line}" for line in top["answer"].split("\n"))
            source_label = C.SOURCE_LABEL_TH.get(top.get("source", ""), top.get("source", ""))
            lines.append(
                f"   ที่มา: {source_label} | เมื่อ {C.thai_datetime(top.get('time'))} "
                f"({C.age_text(top.get('time'))}) | ความมั่นใจ {top.get('confidence')}%"
            )
            if len(hits) > 1:
                lines.append("")
                lines.append("เรื่องอื่นที่ใกล้เคียง:")
                for item in hits[1:]:
                    lines.append(f"   • {item['topic']} (คะแนน {item['_score']})")
            # นับว่าใช้งาน
            top["hits"] = int(top.get("hits", 0)) + 1
            top["last_used"] = C.stamp()
            self.db["memory"]["last_answer_id"] = top["id"]
        if skill_hits:
            lines.append("")
            lines.append("สกิลที่เกี่ยวข้อง:")
            for skill in skill_hits:
                lines.append(f"   🔧 {skill['skill_name']} ({len(skill['steps'])} ขั้นตอน)")
        self._autosave_quiet()
        return "\n".join(lines), False

    # ---------------- คำสั่ง: /จำไว้ว่า ----------------
    def cmd_remember(self, arg: str) -> tuple[str, bool]:
        if not arg:
            return (
                "พิมพ์สิ่งที่ให้ผมจำต่อได้เลยครับ เช่น:\n"
                "   /จำไว้ว่า พี่บอยชอบตอบลูกค้าแบบกันเอง\n"
                "   /จำไว้ว่า ราคาเปลี่ยนน้ำมัน = 150 บาท",
                False,
            )
        reply = self._learn_quick_memory(arg)
        return reply, False

    def _learn_quick_memory(self, text: str) -> str:
        """จำเร็ว ๆ — ถ้ามี = แยกหัวข้อ/คำตอบ, ถ้าไม่มีเก็บเป็นโปรไฟล์+ความรู้"""
        if "=" in text:
            topic, _, answer = text.partition("=")
            result = learner.teach(
                self.db, topic=topic.strip(), answer=answer.strip(),
                source="chat", confidence=C.CONFIDENCE_BY_SOURCE["chat"],
            )
            if not result["ok"]:
                return f"จำไม่ได้ครับ: {result.get('error')}"
            self._autosave_quiet()
            return (
                f"รับทราบครับพี่ จำแล้ว! หัวข้อ “{result['item']['topic']}” "
                f"(ความมั่นใจ {result['item']['confidence']}%)"
            )

        # ไม่มี = → เก็บทั้งเป็นความรู้ (ใช้ข้อความเป็นหัวข้อ)
        result = ingester.learn_from_chat(
            self.db, question=text, answer=text, source="chat"
        )
        pref = learner.remember_preference(self.db, text)
        self._autosave_quiet()
        parts = [f"รับทราบครับพี่ จำแล้ว! “{C.one_line(text, 60)}”"]
        if pref.get("status") == "remembered":
            parts.append("   (เก็บไว้ในโปรไฟล์พี่บอยด้วยครับ)")
        if result.get("ok"):
            parts.append(f"   (บันทึกเป็นความรู้หัวข้อ “{result['item']['topic']}” แล้ว)")
        return "\n".join(parts)

    def _maybe_learn_from_chat(self, text: str) -> str | None:
        """ข้อความธรรมดาที่ขึ้นต้นด้วย 'จำไว้ว่า' หรือ 'อันนี้ถูก' → เรียนรู้ทันที"""
        low = text.lower()

        for trigger in C.REMEMBER_WORDS:
            if low.startswith(trigger):
                content = text[len(trigger):].strip(" :：-")
                if content:
                    return self._learn_quick_memory(content)

        # "อันนี้ถูก" / "ใช่เลย" เมื่อ AI เพิ่งตอบ → เพิ่มความมั่นใจ
        if any(word in low for word in C.CONFIRM_WORDS) and len(text) <= 40:
            boost = self.brain._boost_last_answer()
            if boost:
                return (
                    f"ขอบคุณครับพี่ ผมจำว่าอันนั้นถูกและอัปเดตความมั่นใจของ "
                    f"“{boost['topic']}” เป็น {boost['confidence']}% แล้ว"
                )
        return None

    # ---------------- คำสั่ง: /จำอะไรได้บ้าง ----------------
    def cmd_list(self, arg: str = "") -> tuple[str, bool]:
        items = learner.list_topics(self.db)
        skills = self.db["skills"].get("items", [])
        if not items and not skills:
            return (
                "ตอนนี้สมองผมยังว่างครับพี่ 🙏\n"
                "   สอนเรื่องแรกได้เลย: /สอน วิธีเปลี่ยนน้ำมันเครื่อง = 1.ถ่ายน้ำมันเก่า 2.เปลี่ยนกรอง",
                False,
            )
        lines = [f"🧠 ผมจำได้ {len(items)} เรื่อง และ {len(skills)} สกิลครับพี่", ""]
        for index, item in enumerate(items, 1):
            lines.append(f"{index:>3}. {C.one_line(item['topic'], 44)}  [{C.thai_date(item.get('time'))}]")
        if skills:
            lines.append("")
            lines.append("🛠️ สกิล:")
            for index, skill in enumerate(skills, 1):
                lines.append(f"{index:>3}. {C.one_line(skill['skill_name'], 42)} ({len(skill['steps'])} ขั้นตอน)")
        lines.append("")
        lines.append("ดูรายละเอียด: /ถาม [หัวข้อ] | ลบ: /ลืม [หัวข้อ]")
        return "\n".join(lines), False

    # ---------------- คำสั่ง: /เรียนรู้จากไฟล์ ----------------
    def cmd_learn_file(self, arg: str) -> tuple[str, bool]:
        if not arg:
            return (
                "บอกที่อยู่ไฟล์ด้วยครับพี่ เช่น:\n"
                "   /เรียนรู้จากไฟล์ ~/notes/งานซ่อม.txt\n"
                "   (รองรับ .txt .md ขนาดไม่เกิน 2 MB)",
                False,
            )
        result = ingester.learn_from_file(self.db, arg)
        if not result["ok"]:
            return f"อ่านไฟล์ไม่สำเร็จครับ: {result.get('error')}", False

        saved = result.get("saved", [])
        lines = [
            f"เรียนรู้จากไฟล์ “{result.get('file', arg)}” เรียบร้อยครับพี่ 📚",
            f"   ได้ความรู้ใหม่/อัปเดต {len(saved)} เรื่อง"
            + (f" (ข้าม {result['skipped']} ส่วนที่ว่าง)" if result.get("skipped") else ""),
        ]
        for item in saved[:8]:
            lines.append(f"   • {C.one_line(item['topic'], 50)}")
        if len(saved) > 8:
            lines.append(f"   … และอีก {len(saved) - 8} เรื่อง")
        self._autosave_quiet()
        return "\n".join(lines), False

    # ---------------- คำสั่ง: /เรียนรู้จากโฟลเดอร์ ----------------
    def cmd_learn_dir(self, arg: str) -> tuple[str, bool]:
        if not arg:
            return "บอกโฟลเดอร์ด้วยครับพี่ เช่น: /เรียนรู้จากโฟลเดอร์ ~/notes", False
        result = ingester.ingest_directory(self.db, arg)
        if not result["ok"]:
            if result.get("failures"):
                return "อ่านไม่ได้เลยครับ:\n   " + "\n   ".join(result["failures"]), False
            return f"อ่านโฟลเดอร์ไม่สำเร็จครับ: {result.get('error', 'ไม่ทราบสาเหตุ')}", False
        lines = [
            f"เรียนรู้จากโฟลเดอร์แล้วครับพี่ 📚 ได้ความรู้ {result['saved_count']} เรื่อง",
            f"   ไฟล์ที่อ่าน: {', '.join(result['files'][:6])}"
            + (" …" if len(result["files"]) > 6 else ""),
        ]
        if result.get("failures"):
            lines.append("   อ่านไม่ได้: " + "; ".join(result["failures"][:3]))
        self._autosave_quiet()
        return "\n".join(lines), False

    # ---------------- คำสั่ง: /สรุปวันนี้ ----------------
    def cmd_summary(self, arg: str = "") -> tuple[str, bool]:
        summary = learner.summary_today(self.db)
        if summary["total"] == 0 and not summary["unknown"]:
            return (
                f"วันนี้ ({C.thai_date(summary['day'])}) ยังไม่มีข้อมูลใหม่ครับพี่\n"
                "   พิมพ์ /help ดูคำสั่ง หรือใช้ /สอน เพื่อเพิ่มความรู้เองได้",
                False,
            )
        lines = [f"📅 สรุปสิ่งที่ผมเรียนรู้วันนี้ ({C.thai_date(summary['day'])})", ""]
        if summary["added"]:
            lines.append(f"✅ ความรู้ใหม่ {len(summary['added'])} เรื่อง:")
            for item in summary["added"]:
                lines.append(f"   • {C.one_line(item['topic'], 50)}")
        if summary["updated"]:
            lines.append(f"✏️ ความรู้ที่ถูกแก้/สอนซ้ำ {len(summary['updated'])} เรื่อง:")
            for item in summary["updated"]:
                lines.append(f"   • {C.one_line(item['topic'], 50)}")
        if summary["skills"]:
            lines.append(f"🛠️ สกิลใหม่ {len(summary['skills'])} อย่าง:")
            for skill in summary["skills"]:
                lines.append(f"   • {C.one_line(skill['skill_name'], 50)}")
        if summary["unknown"]:
            lines.append(f"❓ คำถามที่ผมยังตอบไม่ได้ {len(summary['unknown'])} ข้อ:")
            for entry in summary["unknown"][:5]:
                lines.append(f"   • {C.one_line(entry['question'], 46)} (ถูกถาม {entry.get('count', 1)} ครั้ง)")
            lines.append("   👉 สอนได้ด้วย: /สอน [คำถามนั้น] = [คำตอบ]")
        lines.append("")
        lines.append(f"รวมวันนี้ {summary['total']} รายการครับพี่ 💪")
        return "\n".join(lines), False

    # ---------------- คำสั่ง: /ข่าว ----------------
    def cmd_finance_news(self, arg: str = "") -> tuple[str, bool]:
        """ดึงข่าวเศรษฐกิจ/การเงินจาก RSS ที่กำหนดไว้และแสดงแหล่งอ้างอิง"""
        query = finance_news.sanitize_query(arg)
        try:
            result = finance_news.fetch_news(query)
        except Exception as exc:  # noqa: BLE001 — ข่าวภายนอกต้องไม่ทำให้ CLI ล่ม
            return (
                "⚠️ ดึงข่าวไม่สำเร็จครับ: " + C.one_line(f"{type(exc).__name__}: {exc}", 180)
                + "\n   ลองอีกครั้งภายหลังได้; คำค้นไม่ได้ถูกส่งไปกับ URL ครับ",
                False,
            )

        lines = [
            "📰 ข่าวเศรษฐกิจ/การเงินจาก RSS",
            "   ขอบเขต: ไทย + โลก | ไม่รวมข่าวคริปโต",
            "   พาดหัว/คำโปรยคงภาษาต้นทาง; การวิเคราะห์ด้านล่างเป็น keyword ไม่ใช่คำแปลอัตโนมัติ",
        ]
        if query:
            lines.append(f"   คำค้น: {C.one_line(query, 100)} (กรองในเครื่องเท่านั้น)")
        lines.append(
            f"   พบ {result.get('matched_count', len(result.get('articles', [])))} รายการ"
            + (f" จาก {result.get('fetched_count', 0)} ข่าวในฟีด" if result.get("fetched_count") else "")
        )
        if result.get("from_cache"):
            lines.append("   ใช้สำเนาชั่วคราวในหน่วยความจำ (อายุไม่เกิน 5 นาที)")
        lines.append("   เนื้อหาที่แหล่งข่าวรายงาน (RSS; ยังไม่ยืนยันอิสระ) แยกจากวิเคราะห์ที่จัดหมวดด้วย keyword เท่านั้น")

        if result.get("themes"):
            lines.append("\n🔎 ภาพรวมคำสำคัญในข่าวที่แสดง:")
            for theme in result["themes"][:5]:
                lines.append(f"   • {theme['label']}: {theme['count']} ข่าว")
                watch = str(theme.get("watch") or "").strip()
                if watch:
                    lines.append(f"      จุดติดตาม: {watch}")

        articles = result.get("articles", [])
        if not articles:
            lines.append("\n   ไม่พบข่าวที่ตรงกับคำค้นจาก RSS ที่ตั้งไว้ครับ")
        for index, item in enumerate(articles, 1):
            lines.append("")
            lines.append(f"{index}. {C.one_line(item.get('title', 'ไม่มีพาดหัว'), 180)}")
            source = C.one_line(item.get("source", "ไม่ทราบแหล่ง"), 80)
            published = C.one_line(item.get("published") or "ไม่ระบุวันที่ใน RSS", 80)
            lines.append(f"   แหล่งข่าว: {source} | วันที่: {published}")
            summary = C.one_line(item.get("summary") or "RSS ไม่มีคำโปรยเพิ่มเติม", 240)
            lines.append(f"   รายงานจาก RSS (ยังไม่ยืนยันอิสระ): {summary}")
            themes = item.get("themes", [])
            matched_themes = [theme for theme in themes if theme.get("evidence")]
            if matched_themes:
                for theme in matched_themes:
                    evidence = ", ".join(C.one_line(word, 40) for word in theme["evidence"][:3])
                    lines.append(f"   วิเคราะห์อัตโนมัติ: จัดเป็น «{theme['label']}» เพราะพบคำ: {evidence}")
            else:
                lines.append("   วิเคราะห์อัตโนมัติ: ยังไม่เข้า keyword ที่กำหนดไว้")
            url = str(item.get("url") or "")
            if url:
                lines.append(f"   อ่านต่อ: {url}")

        if result.get("matched_count", len(articles)) > len(articles):
            lines.append(f"\n   แสดง {len(articles)} ข่าวล่าสุดจาก {result['matched_count']} ข่าวที่ตรงคำค้น")
        if result.get("issues"):
            lines.append("\n⚠️ ฟีดบางแหล่งอ่านไม่ได้ในรอบนี้:")
            for issue in result["issues"][:5]:
                lines.append(f"   • {issue.get('source', 'แหล่งข่าว')}: {C.one_line(issue.get('error', 'ข้อผิดพลาด'), 100)}")
        lines.append("\n   ข่าวไม่ถูกบันทึกลงคลังความจำ; ตรวจเนื้อหาฉบับเต็มจากลิงก์ก่อนสรุปผลหรือใช้ตัดสินใจลงทุนครับ")
        return "\n".join(lines), False

    # ---------------- คำสั่ง: /วิกิ ----------------
    def cmd_wikipedia(self, arg: str = "") -> tuple[str, bool]:
        """ค้น Wikipedia แบบไม่ใช้ API key; เก็บเฉพาะข้อมูลคงที่ที่ผ่าน review แยกจาก knowledge.json"""
        raw = str(arg or "").strip()
        if not raw:
            return (
                "ใช้แบบนี้ครับพี่:\n"
                "   /วิกิ [คำถาม]          ค้น Wikipedia และเก็บเฉพาะสำเนาความรู้คงที่ที่ผ่านกฎ\n"
                "   /วิกิ รีเฟรช [คำถาม]   ตรวจแหล่งออนไลน์อีกครั้ง\n"
                "   /วิกิ สถานะ            ดูจำนวนสำเนา offline\n"
                "ข้อมูลเปลี่ยนเร็ว เช่น ราคาทอง จะไม่ถูกเก็บเป็นความรู้ถาวรครับ",
                False,
            )

        action, separator, rest = raw.partition(" ")
        action_key = action.casefold()
        if action_key in {"สถานะ", "status"}:
            status = wikipedia_research.cache_status()
            return (
                f"คลัง Wikipedia offline: {status['count']} รายการยังไม่หมดอายุ"
                f" · หมดอายุแล้ว {status['expired_count']} รายการ\n"
                f"อัปเดตคลังล่าสุด: {C.thai_datetime(status.get('last_updated'))}\n"
                f"ไฟล์: {status['path']}\n"
                "ราคาหรือข้อมูลเปลี่ยนเร็วไม่ถูกนับ/เก็บในคลังนี้ครับพี่",
                False,
            )

        force_refresh = action_key in {"รีเฟรช", "refresh"}
        query = rest.strip() if force_refresh and separator else raw
        if not query:
            return "ใส่คำถามหลัง /วิกิ รีเฟรช ด้วยครับพี่", False
        result = wikipedia_research.research(
            query,
            force_refresh=force_refresh,
            allow_network=self.online_research,
        )
        return wikipedia_research.format_result(result, query), False

    # ---------------- คำสั่ง: /osiris ----------------
    def cmd_osiris(self, arg: str = "") -> tuple[str, bool]:
        """Bare /osiris refreshes all registered feeds; scoped forms show the startup snapshot."""
        topic = arg.strip().casefold()
        if topic in {"memory", "remember", "จำ", "ล่าสุด"}:
            saved = osiris.load_osiris_analysis()
            if saved is None:
                return "🟡 ยังไม่มีบทวิเคราะห์ OSIRIS ที่บันทึกไว้และยังไม่หมดอายุ (24 ชม.) ครับ", False
            if saved.get("status") != "found" or not saved.get("answer"):
                return (
                    f"🟡 รอบล่าสุดยังไม่มีบทวิเคราะห์จาก AI ที่ใช้ได้ · สถานะ {saved.get('status', 'unknown')} "
                    f"· UTC {saved.get('fetched_at', 'ไม่ทราบ')} ครับ",
                    False,
                )
            return (
                f"🧠 OSIRIS memory · {saved.get('filtered_count', 0)} รายการ · UTC {saved.get('fetched_at', '')}\n"
                f"{saved['answer']}",
                False,
            )

        if topic in {"", "refresh", "รีเฟรช", "full", "ครบชุด"}:
            if self.offline_mode:
                return "🔴 ปิด /osiris refresh ในโหมด --offline เพื่อไม่เรียก OSIRIS หรือ AI ภายนอกครับ", False
            try:
                snapshot = osiris.fetch_all_public_layers()
            except Exception:  # noqa: BLE001 — optional OSIRIS refresh must not take down the CLI
                return "🔴 รีเฟรช OSIRIS ไม่สำเร็จครับ; ไม่มีข้อมูลดิบแสดงหรือส่งต่อ", False

            raw_saved = osiris.save_raw_snapshot(snapshot)
            if not raw_saved.get("ok"):
                error = raw_saved.get("error")
                message = {
                    "too_large": "snapshot เกินขนาดไฟล์ที่อนุญาต",
                    "invalid_snapshot": "snapshot ไม่สมบูรณ์",
                    "write_failed": "เขียนไฟล์ local ไม่สำเร็จ",
                }.get(error, "บันทึก snapshot local ไม่สำเร็จ")
                return f"🔴 {message}; จึงยังไม่ส่งข้อมูลให้ AI ครับ", False

            filtered = osiris.filter_thailand_technician_data(snapshot)
            if not isinstance(self.osiris_context, dict):
                self.osiris_context = osiris.empty_session_context("not_loaded")
            # Keep only the existing display summaries in session context; raw
            # payloads remain in the hidden local file and this short-lived stack.
            self.osiris_context["layers"] = {key: value for key, value in snapshot.items() if key != "raw_routes"}
            self.brain.session_context = self.osiris_context
            route_count = len(snapshot.get("raw_routes", {})) if isinstance(snapshot.get("raw_routes"), dict) else 0
            filtered_count = int(filtered.get("filtered_count", 0))
            selected_count = len(snapshot.get("selected", [])) if isinstance(snapshot.get("selected"), list) else 0
            incomplete = " · บาง feed โหลดไม่ครบ" if snapshot.get("status") == "partial" else ""
            status_line = (
                f"📡 OSIRIS · {selected_count} layer keys · {route_count} payloads · "
                f"ไทย/งานช่าง {filtered_count} รายการ · raw เก็บ local เท่านั้น{incomplete}"
            )
            fetched_at = snapshot.get("fetched_at") or osiris._utc_stamp()

            if route_count == 0:
                osiris.save_osiris_analysis({
                    "status": "no_data", "fetched_at": fetched_at,
                    "filtered_count": filtered_count, "route_count": route_count,
                })
                return f"{status_line}\n🔴 ไม่มี feed ตอบกลับใหม่ จึงไม่ส่งข้อมูลว่างให้ AI ครับ", False

            analysis = public_ai.analyze_osiris(filtered, allow_network=self.online_public_ai)
            analysis_status = str(analysis.get("status") or "unavailable")
            if analysis_status == "found":
                color_report = osiris.format_osiris_color_report(analysis.get("answer"))
                memory_saved = osiris.save_osiris_analysis({
                    "status": "found", "fetched_at": analysis.get("fetched_at") or fetched_at,
                    "filtered_count": filtered_count, "route_count": route_count,
                    "model": analysis.get("model", ""), "answer": color_report,
                })
                footer = "AI สาธารณะเป็นเพียงคำแนะนำ — ตรวจต้นทางก่อนลงมือ"
                if not memory_saved.get("ok"):
                    footer += " · บันทึก digest ในเครื่องไม่สำเร็จ"
                return f"{status_line}\n{color_report}\n⚠️ {footer}", False

            osiris.save_osiris_analysis({
                "status": analysis_status, "fetched_at": fetched_at,
                "filtered_count": filtered_count, "route_count": route_count,
            })
            messages = {
                "disabled": "ยังไม่ได้เปิด AI สาธารณะ จึงไม่ส่งข้อมูลที่กรองออกไปภายนอก (เปิด /ตั้งค่า เปิด public-ai หลังอ่าน privacy)",
                "dataset_too_large": "ข้อมูลที่กรองเกินเพดาน AI; เก็บ raw ไว้ในเครื่อง แต่ไม่ได้ส่งชุดข้อมูลให้ AI",
                "invalid_data": "ชุดข้อมูลที่กรองไม่ผ่านการตรวจ จึงไม่ได้ส่งให้ AI",
                "no_models": "AI ยังไม่มีโมเดลพร้อม; raw snapshot ยังอยู่ในเครื่อง",
                "rate_limited": "AI จำกัดคำขอชั่วคราว; raw snapshot ยังอยู่ในเครื่อง",
                "busy": "AI มีคิวสูง; raw snapshot ยังอยู่ในเครื่อง",
                "service_restricted": "AI ปฏิเสธคำขอ anonymous; raw snapshot ยังอยู่ในเครื่อง",
            }
            message = messages.get(analysis_status, "AI วิเคราะห์ไม่สำเร็จ; raw snapshot ยังอยู่ในเครื่องและไม่มี raw data แสดง")
            return f"{status_line}\n🟡 {message}", False

        if topic in ("all", "both", "ทั้งหมด"):
            scope = "both"
        elif topic in ("global", "world", "โลก", "ทั่วโลก"):
            scope = "global"
        elif topic in ("thailand", "ไทย", "ประเทศไทย", "th"):
            scope = "thailand"
        elif topic in ("layers", "layer", "ชั้นข้อมูล", "layers only"):
            scope = "layers"
        else:
            return "ใช้ /osiris เพื่อรีเฟรชทั้งหมด หรือ /osiris [global|thailand|layers|memory] ครับพี่", False
        return osiris.format_session_brief(self.osiris_context, scope=scope), False

    # ---------------- คำสั่ง: /status ----------------
    def cmd_status(self, arg: str = "") -> tuple[str, bool]:
        stats = learner.stats(self.db)
        pending = learner.pending_questions(self.db, limit=3)
        isan_path = os.path.join(C.MEMORY_DIR, "isan.json")
        try:
            isan_count = isan.count(C.MEMORY_DIR)
        except isan.IsanDataError:
            isan_count = "อ่านไม่ได้"
        lines = [
            "📊 สถานะ RCMB v2.0.0",
            f"   🧠 ความรู้        : {stats['knowledge']} เรื่อง (ความมั่นใจเฉลี่ย {stats['avg_confidence']}%)",
            f"   🛠️ สกิล           : {stats['skills']} อย่าง",
            f"   🗣️ คลังภาษาอีสาน : {isan_count} รายการ (แยกไฟล์; ไม่ซิงค์อัตโนมัติ)",
            f"   💬 ความจำแชท     : {stats['memory']}/{C.MAX_CHAT_MEMORY} ข้อความ (สะสม {stats['total_messages']} ข้อความ)",
            f"   🔁 จำนวน session : {stats['sessions']} ครั้ง (ครั้งนี้เป็นครั้งที่ {self.db['memory'].get('sessions', 0)})",
            f"   📅 เรียนรู้วันนี้   : {stats['learned_today']} รายการ",
            f"   ❓ ยังไม่พบคำตอบ  : {len(pending)} ข้อ",
        ]
        if stats["by_source"]:
            parts = [
                f"{C.SOURCE_LABEL_TH.get(k, k)} {v}"
                for k, v in sorted(stats["by_source"].items(), key=lambda kv: -kv[1])
            ]
            lines.append(f"   📚 ที่มา          : {', '.join(parts)}")
        lines.extend([
            "",
            "📁 ที่เก็บข้อมูล (JSON อ่านง่าย แบ็กอัปขึ้น GitHub ได้):",
            f"   {C.KNOWLEDGE_PATH}",
            f"   {C.SKILLS_PATH}",
            f"   {C.MEMORY_PATH}",
            f"   {C.USER_PATH}",
            f"   {isan_path}  (คลังภาษาอีสาน; local ไม่ซิงค์)",
        ])
        lines.append(f"   สถานะไฟล์: " + ", ".join(
            f"{os.path.basename(p)}{'✓' if os.path.exists(p) else '✗'}"
            for p in (C.KNOWLEDGE_PATH, C.SKILLS_PATH, C.MEMORY_PATH, C.USER_PATH, isan_path)
        ))
        return "\n".join(lines), False

    # ---------------- คำสั่ง: /export ----------------
    def cmd_export(self, arg: str = "") -> tuple[str, bool]:
        self.save_all()
        path = storage.write_export(self.db)
        size = os.path.getsize(path)
        return (
            "สำรองข้อมูลเรียบร้อยครับพี่ 💾\n"
            f"   ไฟล์: {path}\n"
            f"   ขนาด: {size} ไบต์ | ความรู้ {len(self.db['knowledge']['items'])} เรื่อง\n"
            "   เอาไฟล์นี้ push ขึ้น GitHub ได้เลยครับ (อ่านง่าย เป็นข้อความล้วน)",
            False,
        )

    # ---------------- คำสั่ง: /ลืม ----------------
    def cmd_forget(self, arg: str) -> tuple[str, bool]:
        if not arg:
            return "จะให้ลืมเรื่องอะไรครับพี่? พิมพ์: /ลืม [หัวข้อ]  (ดูหัวข้อได้ที่ /จำอะไรได้บ้าง)", False

        target_kind, _, target = arg.partition(" ")
        if target_kind.casefold() in ("อีสาน", "isan"):
            target = target.strip()
            if not target:
                return "พิมพ์: /ลืม อีสาน [รหัส IS-0001 หรือวลีที่ตรงตัว]", False
            try:
                result_isan = isan.forget(target, memory_dir=C.MEMORY_DIR)
            except (isan.IsanDataError, storage.StorageError, OSError) as exc:
                return f"คลังภาษาอีสานอ่าน/บันทึกไม่ได้ครับ: {exc}", False
            if result_isan["status"] == "ambiguous":
                ids = ", ".join(entry["id"] for entry in result_isan["entries"])
                return f"วลีนี้มีหลายรายการครับ; ไม่ได้ลบอะไร ใช้รหัสที่ต้องการ: /ลืม อีสาน [รหัส] ({ids})", False
            if not result_isan["ok"]:
                return "ไม่พบรหัสหรือวลีภาษาอีสานที่ตรงตัวครับ — ไม่ได้ลบอะไร", False
            entry = result_isan["entry"]
            return f"ลบรายการภาษาอีสานตามคำสั่ง /ลืม แล้วครับ: {entry['id']} · {entry['phrase']}", False

        result = learner.forget(self.db, arg)
        if not result["ok"]:
            return (
                f"ไม่เจอหัวข้อ “{arg}” ในสมองผมครับพี่ เลยไม่ได้ลบอะไร\n"
                "   ดูรายการทั้งหมด: /จำอะไรได้บ้าง",
                False,
            )
        removed = result["removed"]
        self._autosave_quiet()
        lines = [f"ลบแล้วครับพี่ 🗑️ (สั่งด้วย /ลืม เท่านั้น)"]
        for item in removed:
            lines.append(f"   • {item['topic']}")
        for skill in result.get("removed_skills", []):
            lines.append(f"   • สกิล: {skill['skill_name']}")
        lines.append(f"   เหลือความรู้ในสมอง {len(self.db['knowledge']['items'])} เรื่อง")
        return "\n".join(lines), False

    # ---------------- คำสั่ง: /แก้ ----------------
    def cmd_fix(self, arg: str) -> tuple[str, bool]:
        if "=" not in arg:
            return (
                "รูปแบบ: /แก้ [หัวข้อ] = [คำตอบใหม่]\n"
                "   ตัวอย่าง: /แก้ ราคาเปลี่ยนน้ำมัน = 180 บาท (รวมกรอง)",
                False,
            )
        topic, _, new_answer = arg.partition("=")
        result = learner.propose_update(self.db, topic.strip(), new_answer.strip(), source="manual")
        if not result["ok"]:
            return f"แก้ไม่ได้ครับ: {result.get('error')}", False

        existing = result.get("existing")
        lines = [f"จะแก้หัวข้อ “{learner.clean_topic(topic)}” ครับพี่ — ขอยืนยันก่อนบันทึก"]
        if existing:
            lines.append("   ของเดิม: " + C.one_line(existing["answer"], 80))
        else:
            lines.append("   (ยังไม่มีความรู้นี้ในสมอง — จะสร้างใหม่)")
        lines.append("   ของใหม่: " + C.one_line(new_answer, 80))
        lines.append("")
        lines.append("   พิมพ์ /ยืนยัน เพื่อบันทึก หรือ /ยกเลิก เพื่อไม่บันทึก")
        return "\n".join(lines), False

    # ---------------- คำสั่ง: /ยืนยัน, /ยกเลิก ----------------
    def cmd_confirm(self, arg: str = "") -> tuple[str, bool]:
        if not self.db["memory"].get("pending"):
            return "ตอนนี้ไม่มีอะไรค้างรอยืนยันครับพี่", False
        result = learner.confirm_pending(self.db)
        if not result["ok"]:
            return "ยืนยันไม่สำเร็จครับ ลองใหม่อีกครั้ง", False
        item = result.get("item") or {}
        self._autosave_quiet()
        return (
            f"บันทึกแล้วครับพี่ ✅ หัวข้อ “{item.get('topic', '')}” อัปเดตเรียบร้อย "
            f"(ความมั่นใจ {item.get('confidence', 0)}%)",
            False,
        )

    def cmd_cancel(self, arg: str = "") -> tuple[str, bool]:
        if learner.cancel_pending(self.db):
            return "ยกเลิกแล้วครับพี่ ไม่ได้บันทึกอะไรลงสมอง", False
        return "ไม่มีอะไรค้างอยู่ครับพี่", False

    # ---------------- คำสั่ง: /คิด ----------------
    def cmd_think(self, arg: str) -> tuple[str, bool]:
        if not arg:
            return "จะให้ผมคิดเรื่องอะไรครับพี่? พิมพ์: /คิด [คำถาม]", False
        return self.brain.explain(arg), False

    # ---------------- คำสั่ง: /รอสอน ----------------
    def cmd_pending_questions(self, arg: str = "") -> tuple[str, bool]:
        entries = learner.pending_questions(self.db, limit=20)
        if not entries:
            return "ยังไม่มีคำถามที่ค้างคำตอบครับพี่", False
        lines = [f"❓ คำถามที่ยังไม่มีคำตอบ ({len(entries)} ข้อ)", ""]
        for index, entry in enumerate(entries, 1):
            lines.append(
                f"{index:>2}. {C.one_line(entry['question'], 46)}"
                f"  (ถาม {entry.get('count', 1)} ครั้ง, {C.age_text(entry.get('time'))})"
            )
        lines.append("")
        lines.append("หากต้องการบันทึกความรู้เอง: /สอน [หัวข้อ] = [คำตอบ]")
        return "\n".join(lines), False

    # ---------------- คำสั่ง: /โปรไฟล์ ----------------
    def cmd_profile(self, arg: str = "") -> tuple[str, bool]:
        lines = ["👤 โปรไฟล์ที่ผมจำไว้ครับพี่", ""]
        lines.extend(learner.profile_lines(self.db))
        contact = self.db["user"].get("contact", {})
        if contact:
            lines.append("")
            lines.append("📫 ช่องทางติดต่อ:")
            for key, value in contact.items():
                lines.append(f"   • {key}: {value}")
        return "\n".join(lines), False

    # ---------------- คำสั่ง: /shell และ autonomous task runner ----------------
    def _format_shell_task_result(self, result: dict) -> str:
        status = result.get("status", "failed")
        if status == "needs_clarification":
            return (
                "ยังไม่เริ่มครับ — เป้าหมายยังไม่ตรงกับแผน read-only ที่มั่นใจพอ\n"
                "ใช้ได้เลย: /shell auto ตรวจสถานะ repo | /shell auto สำรวจโปรเจกต์ | "
                "/shell auto ทดสอบระบบ | /shell auto วัดทรัพยากร | /shell auto ทดสอบเสถียรภาพ\n"
                "งานที่ต้องแก้/ลบ/ติดตั้ง/ส่งข้อมูลจะไม่ถูกรันอัตโนมัติครับ"
            )
        if status == "blocked":
            reason = result.get("reason")
            if reason == "autonomous_mode_is_read_only":
                return "🚫 ยังไม่รันครับ — Auto Shell ทำได้เฉพาะงานตรวจสอบแบบ read-only; งานแก้ไข/ลบ/ติดตั้งต้องใช้คำสั่งเฉพาะที่มีการยืนยัน"
            if reason == "goal_too_long":
                return "🚫 เป้าหมายยาวเกินกำหนด; สรุปงานให้สั้นและชัดอีกครั้งครับ"
            return "🚫 แผนถูกบล็อกโดยขีดจำกัดความปลอดภัยครับ"

        state_label = {
            "completed": "✅ เสร็จ",
            "failed": "⚠️ หยุดเมื่อขั้นตอนล้มเหลว",
            "unstable": "🟡 คำสั่งสำเร็จแต่ผลซ้ำไม่คงที่",
            "budget_exceeded": "⏱️ หยุดเมื่อครบงบเวลา",
        }.get(status, status)
        lines = [
            f"🤖 Auto Shell: {result.get('label', 'งานตรวจสอบ')} — {state_label}",
            f"   แผนตรงกับเป้าหมาย {result.get('confidence', 0.0) * 100:.0f}% · "
            f"ทำสำเร็จ {result.get('successful_steps', 0)}/{result.get('planned_steps', 0)} ขั้น",
        ]
        for step in result.get("steps", []):
            marker = "✅" if step.get("ok") else ("🚫" if step.get("blocked") else "❌")
            lines.append(f"   {marker} {step.get('label', 'ขั้นตอน')} · {step.get('duration_seconds', 0):.3f}s")
            output = str(step.get("output") or "").strip()
            if output:
                lines.extend("      " + line for line in output[:1200].splitlines()[:12])
            if not step.get("ok") and step.get("reason"):
                lines.append(f"      เหตุผล: {C.one_line(step['reason'], 120)}")
        metrics = result.get("metrics") or {}
        lines.append("")
        lines.append(
            f"📈 เวลา {metrics.get('elapsed_seconds', 0):.3f}s · "
            f"CPU โดยประมาณ {metrics.get('cpu_core_percent', 0) or 0:.1f}% ของ 1 core · "
            f"output {metrics.get('output_bytes', 0)} bytes"
        )
        if metrics.get("process_peak_rss_mb") is not None:
            lines.append(f"   RAM process high-water {metrics['process_peak_rss_mb']:.1f} MiB (ค่าสะสม ไม่ใช่ delta ของงานนี้)")
        if metrics.get("child_peak_rss_mb") is not None:
            lines.append(f"   RAM child high-water {metrics['child_peak_rss_mb']:.1f} MiB")
        resource_values = []
        if metrics.get("memory_available_mb") is not None:
            resource_values.append(f"RAM เครื่องว่าง {metrics['memory_available_mb']:.0f} MiB")
        if metrics.get("load_1m") is not None:
            resource_values.append(f"load 1m {metrics['load_1m']:.2f}")
        if metrics.get("disk_free_mb") is not None:
            resource_values.append(f"disk ว่าง {metrics['disk_free_mb']:.0f} MiB")
        if resource_values:
            lines.append("   ภาพระบบหลังงาน: " + " · ".join(resource_values))
        if metrics.get("stability_score") is not None:
            lines.append(f"   ผลซ้ำคงที่ {metrics['stability_score']:.1f}%")
        lines.append("   สรุปสถิติย้อนหลัง: /shell metrics")
        return "\n".join(lines)

    def cmd_offline(self, arg: str = "") -> tuple[str, bool]:
        """Offline-only checks, manuals, repair/install previews and static code review."""
        text = str(arg or "").strip()
        if not text:
            return offline_support.offline_menu_text(), False
        action, separator, rest = text.partition(" ")
        action = action.casefold()
        rest = rest.strip() if separator else ""

        if action in {"think", "thinking", "sequential", "sequentialthinking"}:
            return self.cmd_offline_think(rest), False
        if action in {"check", "ตรวจ", "เช็ค", "สถานะ", "status"}:
            return offline_support.system_check_text(), False
        if action in {"manual", "คู่มือ", "help", "วิธีใช้"}:
            return offline_support.manual_text(rest), False
        if action in {"diagnose", "troubleshoot", "analyze", "วิเคราะห์", "แก้ปัญหา"}:
            return offline_support.diagnose_text(rest), False
        if action in {"repair", "fix", "ซ่อม", "ซ่อมแซม"}:
            return offline_support.repair_plan(rest), False
        if action in {"review", "code", "ตรวจโค้ด", "รีวิว"}:
            return offline_support.code_review_text(rest), False
        if action in {"install", "ติดตั้ง"}:
            fields = rest.split(None, 1)
            if len(fields) != 2:
                return (
                    "รูปแบบ: /offline install <apt|pkg|pip|npm|choco|winget> <package>\n"
                    "จะแสดงคำสั่ง offline ให้ตรวจและรันเองเท่านั้น; ไม่ติดตั้งให้อัตโนมัติครับ",
                    False,
                )
            return offline_support.package_install_plan(fields[0], fields[1]), False
        return (
            "ไม่รู้จักหัวข้อครับ ใช้ /offline check, /offline manual <ระบบ>, "
            "/offline diagnose <error>, /offline repair <error>, /offline install <manager> <package>, "
            "/offline review [โฟลเดอร์] หรือ /offline think",
            False,
        )

    def cmd_offline_think(self, arg: str = "") -> str:
        """Drive the local Sequential Thinking session without touching disk/network."""
        import shlex

        session = self.sequential_thinking
        raw = str(arg or "").strip()
        if not raw:
            return (
                "🧠 Sequential Thinking (เก็บใน process ปัจจุบันเท่านั้น)\n"
                "   /offline think start [จำนวนโดยประมาณ] [หัวข้อ] — เริ่ม/ล้างลำดับใหม่ (ค่าเริ่มต้น 4)\n"
                "   /offline think estimate <จำนวน> — ปรับจำนวน thought ที่คาดไว้\n"
                "   /offline think step <ข้อความ> — เพิ่ม thought ปกติ\n"
                "   /offline think hypothesis <ข้อความ> — ระบุสมมติฐาน\n"
                "   /offline think verify <ข้อความ> — ตรวจสมมติฐานล่าสุด\n"
                "   /offline think revise <หมายเลข> <ข้อความ> — แก้ thought เดิมโดยเก็บประวัติ revision\n"
                "   /offline think branch <จากหมายเลข> <branch-id> <ข้อความ> — แตก branch ที่มี ID\n"
                "   /offline think more <ข้อความ> / pause <ข้อความ> — ระบุว่าต้องคิดต่อหรือพัก\n"
                "   /offline think final <คำตอบ> — ส่ง final ได้ครั้งเดียว หลัง hypothesis + verification\n"
                "   /offline think status | reset — ดูสถานะ/เริ่มใหม่\n"
                "ไม่มีการเรียก AI, network หรือบันทึก thought ลงไฟล์ครับ"
            )

        action, _, rest = raw.partition(" ")
        action = action.casefold()
        rest = rest.strip()

        if action in {"help", "menu", "?"}:
            return self.cmd_offline_think("")
        if action in {"status", "ดู", "สถานะ"}:
            status = session.status(include_thoughts=True)
            lines = ["🧠 Sequential Thinking — สถานะในหน่วยความจำ"]
            if status.get("topic"):
                lines.append(f"หัวข้อ: {status['topic']}")
            lines.append(
                f"สถานะ {status['sessionStatus']} · thought {status['thoughtNumber']}/"
                f"{status['totalThoughts']} โดยประมาณ · nextThoughtNeeded="
                f"{str(status['nextThoughtNeeded']).lower()}"
            )
            if status.get("needsMoreThoughts") is not None:
                lines.append(f"needsMoreThoughts={str(status['needsMoreThoughts']).lower()}")
            for item in status.get("thoughts", [])[-30:]:
                labels = [item["thoughtType"], f"#{item['thoughtNumber']}"]
                if item.get("isRevision"):
                    labels.append(f"แก้ #{item['revisesThought']}")
                if item.get("branchId"):
                    labels.append(f"branch={item['branchId']}")
                if item.get("verifiesThought"):
                    labels.append(f"ตรวจ hypothesis #{item['verifiesThought']}")
                lines.append("\n[" + " · ".join(labels) + "]")
                lines.extend("   " + part for part in item["thought"].split("\n"))
                if item.get("supersededBy"):
                    lines.append(f"   (ถูกแทนที่โดย thought #{item['supersededBy']})")
            if not status.get("thoughts"):
                lines.append("ยังไม่มี thought ครับ")
            if status["sessionStatus"] == "complete":
                lines.extend(["", "Final answer:", str(status.get("finalAnswer") or "")])
            elif not status["readyToFinalize"]:
                if status.get("finalizationReason"):
                    lines.append("\nก่อน final: " + status["finalizationReason"])
            else:
                lines.append("\nพร้อมใช้ /offline think final <คำตอบ> ได้หนึ่งครั้ง")
            if len(status.get("thoughts", [])) > 30:
                lines.append("\nแสดง 30 thought ล่าสุด; ข้อมูลก่อนหน้ายังอยู่ใน session นี้")
            return "\n".join(lines)

        if action in {"start", "new", "reset", "เริ่ม", "เริ่มใหม่"}:
            try:
                tokens = shlex.split(rest)
            except ValueError as exc:
                return f"รูปแบบหัวข้อไม่ถูกต้องครับ: {exc}"
            total = sequential_thinking.DEFAULT_TOTAL_THOUGHTS
            if tokens and tokens[0].isdigit():
                try:
                    total = int(tokens.pop(0))
                except ValueError:
                    return "จำนวน thought ต้องเป็นเลข 1–1000 ครับ"
            topic = " ".join(tokens)
            try:
                session.reset(total_thoughts=total, topic=topic)
            except sequential_thinking.ThinkingInputError as exc:
                return f"เริ่มลำดับไม่ได้ครับ: {exc}"
            title = f" หัวข้อ: {topic}" if topic else ""
            return (
                f"เริ่มลำดับ Sequential Thinking ใหม่แล้วครับ{title}\n"
                f"จำนวน thought โดยประมาณ {session.total_thoughts} (ปรับได้ด้วย /offline think estimate <จำนวน>); "
                "เพิ่ม hypothesis และ verification ก่อนส่ง final answer หนึ่งครั้ง"
            )

        if action in {"estimate", "total", "ประมาณ", "จำนวน"}:
            try:
                tokens = shlex.split(rest)
                if len(tokens) != 1:
                    raise sequential_thinking.ThinkingInputError("รูปแบบ: /offline think estimate <จำนวน>")
                updated = session.set_estimate(tokens[0] if not tokens[0].isdigit() else int(tokens[0]))
            except (ValueError, sequential_thinking.ThinkingInputError) as exc:
                return f"ปรับจำนวนไม่ได้ครับ: {exc}"
            return f"ปรับจำนวนโดยประมาณเป็น {updated['totalThoughts']} thought แล้วครับ (ทำไป {updated['thoughtNumber']})"

        try:
            tokens = shlex.split(rest)
        except ValueError as exc:
            return f"อ่านข้อความไม่สำเร็จครับ: {exc}"
        if not tokens and action not in {"reset", "new"}:
            return "ต้องใส่ข้อความด้วยครับพี่ — ใช้ /offline think เพื่อดูรูปแบบ"

        next_number = session.thought_number + 1
        fields: dict[str, object] = {
            "thoughtNumber": next_number,
            "totalThoughts": session.total_thoughts,
            "nextThoughtNeeded": True,
        }
        content = ""
        if action in {"step", "thought", "คิด"}:
            content = rest
        elif action in {"hypothesis", "assumption", "สมมติฐาน"}:
            content = rest
            fields.update({"thoughtType": "hypothesis", "needsMoreThoughts": True})
        elif action in {"verify", "verification", "ตรวจสมมติฐาน"}:
            content = rest
            latest_hypothesis = session.status()["hypothesisNumber"]
            if latest_hypothesis is None:
                return "ยังไม่มี hypothesis ให้ตรวจครับ — เพิ่มด้วย /offline think hypothesis <ข้อความ> ก่อน"
            fields.update({
                "thoughtType": "verification",
                "verifiesThought": latest_hypothesis,
                "nextThoughtNeeded": False,
                "needsMoreThoughts": False,
            })
        elif action in {"revise", "revision", "แก้"}:
            if len(tokens) < 2 or not tokens[0].isdigit():
                return "รูปแบบ: /offline think revise <หมายเลข thought เดิม> <ข้อความใหม่>"
            fields.update({"isRevision": True, "revisesThought": int(tokens[0])})
            content = " ".join(tokens[1:])
        elif action in {"branch", "แตกแขนง"}:
            if len(tokens) < 3 or not tokens[0].isdigit():
                return "รูปแบบ: /offline think branch <จากหมายเลข> <branch-id> <ข้อความ>"
            fields.update({"branchFromThought": int(tokens[0]), "branchId": tokens[1]})
            content = " ".join(tokens[2:])
        elif action in {"more", "ต่อ", "คิดต่อ"}:
            content = rest
            fields["needsMoreThoughts"] = True
        elif action in {"pause", "พัก"}:
            content = rest
            fields.update({"nextThoughtNeeded": False, "needsMoreThoughts": False})
        elif action in {"final", "answer", "สรุป", "คำตอบ"}:
            content = rest
            fields.update({
                "thoughtType": "final",
                "nextThoughtNeeded": False,
                "needsMoreThoughts": False,
            })
        else:
            return (
                "ไม่รู้จักคำสั่งคิดครับ ใช้ /offline think start|estimate|step|hypothesis|verify|revise|branch|more|pause|final|status"
            )

        if not content.strip():
            return "ข้อความ thought ห้ามว่างครับพี่"
        fields["thought"] = content
        try:
            outcome = session.submit(fields)
        except sequential_thinking.ThinkingInputError as exc:
            return f"บันทึกไม่ได้ครับ: {exc}"
        if outcome["thoughtType"] == "final":
            return "✅ รับ final answer หนึ่งคำตอบแล้วครับ:\n" + str(outcome["finalAnswer"])
        flags = (
            f"nextThoughtNeeded={str(outcome['nextThoughtNeeded']).lower()}"
            + (
                f" · needsMoreThoughts={str(outcome['needsMoreThoughts']).lower()}"
                if outcome["needsMoreThoughts"] is not None else ""
            )
        )
        lines = [
            f"บันทึก {outcome['thoughtType']} thought #{outcome['thoughtNumber']}/"
            f"{outcome['totalThoughts']} โดยประมาณแล้วครับ ({flags})"
        ]
        if outcome.get("isRevision"):
            lines.append(f"   revision ของ thought #{outcome['revisesThought']}")
        if outcome.get("branchId"):
            lines.append(f"   branch: {outcome['branchId']}")
        if outcome["thoughtType"] == "hypothesis":
            lines.append("   ขั้นต่อไป: /offline think verify <วิธี/ผลตรวจ>")
        elif outcome["readyToFinalize"]:
            lines.append("   พร้อม final ได้ด้วย /offline think final <คำตอบ> (รับได้หนึ่งครั้ง)")
        return "\n".join(lines)

    def cmd_shell(self, arg: str) -> tuple[str, bool]:
        text = str(arg or "").strip()
        if not text:
            return (
                commands.policy_text()
                + "\n\nคำสั่งเดี่ยว: /shell ls -la"
                + "\nงานอัตโนมัติ: /shell auto [เป้าหมาย] เช่น ตรวจสถานะ repo, สำรวจโปรเจกต์, ทดสอบระบบ, วัดทรัพยากร"
                + "\nสถิติ: /shell metrics",
                False,
            )
        head, separator, rest = text.partition(" ")
        head_key = head.casefold()
        if head_key in {"metrics", "metric", "stats", "สถิติ", "วัดผล"}:
            return commands.task_metrics_text(), False
        if head_key in {"auto", "agent", "task", "งาน", "อัตโนมัติ"}:
            if not separator or not rest.strip():
                return "ระบุเป้าหมายครับ เช่น /shell auto ตรวจสถานะ repo หรือ /shell auto ทดสอบระบบ", False
            return self._format_shell_task_result(commands.run_task(rest.strip())), False

        allowed, _reason = commands.check_command(text)
        if allowed:
            result = commands.run(text)
            if result.get("blocked"):
                return f"🚫 บล็อกครับพี่: {result.get('reason', 'คำสั่งไม่ผ่านนโยบาย')}", False
            display_command = commands.clean_task_output(text, limit=500)
            output = commands.clean_task_output(
                result.get("output", ""), limit=commands.MAX_OUTPUT_BYTES,
            )
            lines = [f"$ {display_command}"]
            if output:
                lines.append(output)
            elif result.get("ok"):
                lines.append("(ไม่มีผลลัพธ์)")
            if not result.get("ok"):
                reason = commands.clean_task_output(
                    result.get("reason") or "รันคำสั่งไม่สำเร็จ", limit=512,
                )
                if reason == "ok" and result.get("returncode") not in (None, 0):
                    reason = f"จบด้วยรหัส {result['returncode']}"
                lines.append(f"⚠️ {C.one_line(reason, 160)}")
            return "\n".join(lines), False
        if commands.is_shell_command_attempt(text):
            result = commands.run(text)
            message = f"🚫 บล็อกครับพี่: {result['reason']}"
            if "rm -rf /" in result["reason"]:
                message += "\n   ถ้าต้องการล้าง temp ที่ RCMB สร้าง ใช้ /cleanup ดูรายการ แล้ว /cleanup ยืนยันครับ"
            return message, False
        return self._format_shell_task_result(commands.run_task(text)), False

    def cmd_policy(self, arg: str = "") -> tuple[str, bool]:
        return commands.policy_text(), False

    def cmd_cleanup(self, arg: str = "") -> tuple[str, bool]:
        """Preview or remove only old, allowlisted RCMB temporary artifacts."""
        mode = str(arg or "").strip().casefold()
        if not mode or mode in {"ดู", "preview", "dry-run", "dry run"}:
            return maintenance.preview_text(), False
        if mode in {"ยืนยัน", "confirm"}:
            result = maintenance.cleanup_stale_artifacts(
                min_age_seconds=maintenance.MANUAL_MIN_AGE_SECONDS,
            )
            if not result["removed_count"]:
                return (
                    "ไม่มีไฟล์ชั่วคราวเก่าที่เข้าเกณฑ์ให้ลบครับพี่ "
                    "(ต้องเป็นไฟล์ที่รู้จักและเก่ากว่า 1 ชั่วโมง)",
                    False,
                )
            return (
                f"🧹 ลบไฟล์ชั่วคราวของ RCMB แล้ว {result['removed_count']} ไฟล์ "
                f"({maintenance.format_size(result['removed_bytes'])}) ครับพี่\n"
                "   เก็บความรู้ ความจำแชท cache และไฟล์สำรองไว้ครบ",
                False,
            )
        return "ใช้ /cleanup เพื่อดูรายการ หรือ /cleanup ยืนยัน เพื่อลบเฉพาะไฟล์ที่ปลอดภัยครับพี่", False

    # ---------------- คำสั่ง: /วาดรูป ----------------
    def cmd_draw(self, arg: str) -> tuple[str, bool]:
        import future

        if not arg:
            return "บอกผมว่าจะวาดอะไรครับพี่ เช่น: /วาดรูป มอเตอร์ไซค์คลาสสิกข้างร้านซ่อม", False
        result = future.draw_image(arg)
        if result.get("status") != "done":
            message = future.public_image.format_result(result)
            if result.get("status") == "disabled":
                message += "\n   อ่านข้อควรทราบก่อน แล้วตั้ง AI_AGAIN_PUBLIC_IMAGE=1 เพื่อ opt-in ครับ"
            return message, False
        lines = [
            "🎨 สร้างภาพเสร็จแล้วครับ (ภาพจาก AI สาธารณะ; ตรวจเนื้อหาก่อนนำไปใช้)",
            f"   prompt: {result.get('prompt', arg)}",
            f"   สไตล์: {result.get('style', '-')}",
        ]
        if result.get("image_url"):
            lines.append(f"   เปิด/ดาวน์โหลดภาพ: {result['image_url']}")
        if result.get("image_path"):
            lines.append(f"   บันทึกภาพไว้ในเครื่อง: {result['image_path']}")
        if result.get("model"):
            lines.append(f"   โมเดล: {result['model']}")
        if result.get("seed"):
            lines.append(f"   seed: {result['seed']}")
        lines.append("   RCMB ไม่บันทึก prompt หรือภาพเข้าคลังความรู้")
        return "\n".join(lines), False

    # ---------------- คำสั่ง: /แต่งเพลง ----------------
    def cmd_music(self, arg: str) -> tuple[str, bool]:
        import future

        if not arg:
            return "บอกผมว่าจะแต่งเพลงเรื่องอะไรครับพี่ เช่น: /แต่งเพลง รักที่ร้านซ่อม", False
        result = future.make_music(arg)
        if not result.get("ok"):
            return f"ยังแต่งไม่ได้ครับ: {result.get('message')}", False
        lines = [
            "🎵 " + result["message"],
            f"   แนว: {result['genre']} | อารมณ์: {result['mood']}",
            "",
            "   ชื่อเพลงที่น่าลอง:",
        ]
        lines.extend(f"     • {title}" for title in result["title_ideas"])
        lines.extend(["", result.get("lyrics", "")])
        if result.get("model"):
            lines.append(f"\n   โมเดล: {result['model']} (แก้เนื้อก่อนเผยแพร่; ไม่บันทึกลงคลัง)")
        return "\n".join(lines), False

    # ---------------- คำสั่ง: /พูด (Text-to-Audio) ----------------
    def cmd_tts(self, arg: str = "") -> tuple[str, bool]:
        """Speak one explicit text request and save the result as a local MP3."""
        text = str(arg or "").strip()
        if not text:
            return (
                "ใช้ /พูด [ข้อความ] หรือ /tts [ข้อความ] เพื่อสร้างไฟล์เสียงพูด MP3 "
                "(ตรวจไทย/อังกฤษอัตโนมัติ). ต้อง opt-in Google TTS และตั้ง GOOGLE_TTS_API_KEY แยกก่อน",
                False,
            )
        result = text_to_audio.generate(
            text,
            allow_network=not self.offline_mode,
            enabled=self.online_google_tts,
        )
        status = str(result.get("status", "unavailable"))
        if status == "generated":
            path = aws_translator._safe_terminal_text(str(result.get("audio_path", "")))
            return (
                "🔊 สร้างเสียงพูด MP3 แล้วครับ "
                f"ภาษา {result.get('language_code', '-')}; "
                f"ขนาด {result.get('audio_bytes', 0):,} ไบต์\n"
                f"   บันทึกในเครื่อง: {path}\n"
                "   ส่งข้อความนี้ไป Google Cloud ตามที่ opt-in; RCMB ไม่บันทึกข้อความต้นฉบับแยก",
                False,
            )
        messages = {
            "offline": "โหมด --offline ปิดการเรียก Google Text-to-Speech; ไม่ได้ส่งข้อความออกไป",
            "disabled": "Google Text-to-Speech ยังปิดอยู่; ใช้ /ตั้งค่า เปิด google-tts หลังอ่าน privacy/cost notice ก่อน",
            "missing_key": "ยังไม่ได้ตั้ง GOOGLE_TTS_API_KEY; ใช้ /ตั้งค่า ตั้ง google-tts-key ใน terminal ที่ซ่อนการพิมพ์ได้",
            "invalid_credentials": "Google ปฏิเสธ TTS API key หรือยังไม่ได้เปิด API; ตรวจ key/API โดยไม่ส่ง key ในแชต",
            "rate_limited": "Google Text-to-Speech จำกัดคำขอชั่วคราว; ยังไม่ได้สร้างไฟล์เสียง",
            "busy": "Google Text-to-Speech ยังไม่พร้อม; ยังไม่ได้สร้างไฟล์เสียง",
            "text_too_large": "ข้อความยาวเกินขนาดที่ TTS รองรับ; ยังไม่ได้ส่งข้อความออกไป",
            "invalid_request": "ข้อความว่างหรือรูปแบบไม่รองรับ; ยังไม่ได้สร้างไฟล์เสียง",
            "audio_too_large": "ไฟล์เสียงที่ได้ใหญ่เกินขนาดที่กำหนด; ไม่ได้บันทึกไฟล์",
            "invalid_audio": "บริการไม่ส่ง MP3 ที่ตรวจรูปแบบได้; ไม่ได้บันทึกไฟล์",
            "storage_failed": "สร้างเสียงแล้วแต่บันทึก MP3 ในเครื่องไม่สำเร็จ; ตรวจพื้นที่และสิทธิ์เขียน",
            "service_restricted": "ปฏิเสธการเชื่อมต่อที่ไม่ใช่ Google Text-to-Speech endpoint ที่กำหนด",
            "unavailable": "Google Text-to-Speech ใช้งานไม่ได้ชั่วคราว; ยังไม่ได้สร้างไฟล์เสียง",
        }
        return messages.get(status, "สร้างเสียงไม่สำเร็จ; ข้อความต้นฉบับไม่ถูกแสดงและไม่มีไฟล์ใหม่ถูกส่งให้ผู้ใช้"), False

    # ---------------- คำสั่ง: /webscan (authorized website diagnostics) ----------------
    def _website_scan_config(self) -> tuple[str | None, dict]:
        """Resolve the effective local/environment allowlist without exposing it."""
        try:
            allowlist = user_settings.effective_non_secret_value(
                "AI_AGAIN_WEBSCAN_ALLOWLIST", C.MEMORY_DIR,
            )
        except user_settings.SettingsError:
            return None, {
                "enabled": bool(getattr(self, "online_website_scan", False)),
                "allowlist_configured": False,
                "allowlist_count": 0,
                "status": "invalid_settings",
                "ready": False,
            }
        status = website_scan.config_status(
            allowlist=allowlist,
            enabled=getattr(self, "online_website_scan", None),
        )
        return allowlist, status

    def cmd_website_scan(self, arg: str = "") -> tuple[str, bool]:
        """Run only the fixed, allowlisted website scan; never accept tool arguments."""
        target = str(arg or "").strip()
        allowlist, config_status = self._website_scan_config()
        if not target:
            lines = [
                "ใช้ /webscan <HTTPS hostname> ได้เฉพาะเว็บที่พี่เป็นเจ้าของหรือได้รับอนุญาต",
                "ต้องเปิด /ตั้งค่า เปิด webscan และตั้ง exact allowlist ด้วย /ตั้งค่า ตั้ง webscan-allowlist",
                "ขอบเขตคงที่: nmap TCP connect 100 common ports, curl HEAD และ wget spider; ไม่รับ flags/คำสั่งอิสระ",
            ]
            if config_status["status"] == "invalid_settings":
                lines.append("⚠️ allowlist/settings.local อ่านไม่ได้หรือรูปแบบไม่ถูกต้อง; ตรวจค่าในเครื่องก่อน")
            elif config_status["allowlist_count"]:
                lines.append(f"allowlist ตั้งแล้ว {config_status['allowlist_count']} exact host(s); ไม่แสดงรายชื่อในเมนู")
            else:
                lines.append("allowlist ยังไม่ได้ตั้ง")
            return "\n".join(lines), False

        if config_status["status"] == "invalid_settings":
            return "Website scan allowlist/settings.local อ่านไม่ได้หรือรูปแบบไม่ถูกต้อง; ยังไม่ได้เริ่มสแกน", False

        result = website_scan.scan(
            target,
            allow_network=not self.offline_mode,
            enabled=self.online_website_scan,
            allowlist=allowlist,
        )
        status = str(result.get("status", "unavailable"))
        messages = {
            "offline": "โหมด --offline ปิดการสแกนเว็บไซต์; ไม่มีการเรียกเครื่องมือหรือ network",
            "disabled": "Website scan ปิดอยู่; ใช้ /ตั้งค่า เปิด webscan หลังอ่านขอบเขตและ authorization notice",
            "allowlist_required": "ยังไม่ได้ตั้ง exact website allowlist; ใช้ /ตั้งค่า ตั้ง webscan-allowlist",
            "invalid_allowlist": "รูปแบบ website allowlist ไม่ถูกต้อง; ใช้ hostname แบบ exact match คั่นด้วย comma",
            "invalid_target": "เป้าหมายไม่ถูกต้อง; ใช้ HTTPS hostname/root URL เท่านั้น ไม่รับ path, query, port อื่น หรือ flags",
            "target_not_public": "DNS ของเป้าหมายมี IP ที่ไม่ใช่ public; ปฏิเสธการสแกน",
            "dns_failed": "ตรวจ DNS ไม่สำเร็จ; ยังไม่ได้เริ่มสแกน",
            "unavailable": "เครื่องมือสแกนหรือ local pinning proxy ใช้งานไม่ได้; ไม่มีการ fallback ไป Safe Shell",
        }
        if status in messages:
            return messages[status], False
        if status == "not_allowlisted":
            host = website_scan._safe_output(result.get("host", ""), 253)
            return f"ปฏิเสธ: {host or 'hostname'} ไม่ตรงกับ exact allowlist; ต้องได้รับอนุญาตและเพิ่ม host นี้ก่อน", False
        if status == "tools_missing":
            missing = [name for name in result.get("missing_tools", []) if name in {"nmap", "curl", "wget"}]
            return f"ยังสแกนไม่ได้; ไม่พบเครื่องมือใน trusted PATH: {', '.join(missing) or 'nmap/curl/wget'}", False
        if status not in {"scanned", "partial"}:
            return messages["unavailable"], False

        icon = "✅" if status == "scanned" else "🟡"
        host = website_scan._safe_output(result.get("host", ""), 253)
        address = website_scan._safe_output(result.get("ip", ""), 64)
        lines = [f"{icon} Website scan {status}: {host} ({address})"]
        lines.append("ขอบเขต: TCP connect top 100 แบบจำกัด; HTTPS HEAD/spider pin ไปยัง IP ที่ตรวจแล้ว")
        status_labels = {
            "completed": "เสร็จ",
            "timeout": "หมดเวลา",
            "output_limit": "หยุดเมื่อ output ถึงขีดจำกัด",
            "failed": "ทำงานไม่สำเร็จ",
        }
        for check in result.get("checks", []):
            tool = str(check.get("tool", "tool"))
            if tool not in {"nmap", "curl", "wget"}:
                continue
            check_status = str(check.get("status", "failed"))
            line = f"{tool}: {status_labels.get(check_status, 'สถานะไม่ทราบ')}"
            returncode = check.get("returncode")
            if returncode not in (None, 0):
                line += f" (exit {returncode})"
            output = website_scan._safe_output(check.get("output", ""), 240)
            output = " | ".join(output.splitlines()).strip()
            if output:
                line += f" — {output}"
            lines.append(line)
        return _limit_response_chars("\n".join(lines)), False

    # ---------------- คำสั่ง: /เสียง ----------------
    def cmd_voice(self, arg: str) -> tuple[str, bool]:
        import shlex
        import future

        try:
            parts = shlex.split(str(arg or ""))
        except ValueError:
            return "รูปแบบไฟล์ไม่ถูกครับพี่ — ใส่ path ที่มีช่องว่างไว้ในอัญประกาศ", False
        if not parts:
            return (
                "ใช้ /เสียง <path> เพื่อถอดเสียงในเครื่อง หรือ /เสียง สอน <path> เพื่อบันทึก transcript เป็นความรู้\n"
                "   ต้องติดตั้ง whisper.cpp + ตั้ง AI_AGAIN_WHISPER_MODEL; ไฟล์ที่ไม่ใช่ WAV ต้องมี ffmpeg",
                False,
            )
        teach_mode = parts[0].casefold() in {"สอน", "teach"}
        audio_parts = parts[1:] if teach_mode else parts
        if not audio_parts:
            return "ระบุ path ของไฟล์เสียงด้วยครับพี่", False
        audio_path = " ".join(audio_parts)
        result = future.transcribe_audio(audio_path)
        if not result.get("ok"):
            return f"ถอดเสียงไม่ได้ครับ: {result.get('message', result.get('status', 'error'))}", False
        transcript = result["transcript"]
        if teach_mode:
            taught = ingester.learn_from_voice(self.db, transcript)
            if not taught.get("ok"):
                return f"ถอดเสียงแล้วแต่บันทึกความรู้ไม่ได้ครับ: {taught.get('error', taught.get('status'))}\n{transcript}", False
            item = taught.get("item", {})
            return (
                f"ถอดเสียงในเครื่องและบันทึกตามคำสั่งแล้วครับพี่ — {item.get('id', '')} "
                f"(ความมั่นใจ {item.get('confidence', 60)}%; ตรวจคำถอดเสียงด้วย)\n{transcript}",
                False,
            )
        return f"ถอดเสียงในเครื่องสำเร็จ (ยังไม่บันทึกเข้าคลัง):\n{transcript}\n\nถ้าต้องการสอน ใช้ /เสียง สอน \"{audio_path}\"", False

    # ---------------- คำสั่ง: /คลาวด์ (ซิงค์ Supabase) ----------------
    def cmd_cloud(self, arg: str = "") -> tuple[str, bool]:
        """
        /คลาวด์              สถานะการตั้งค่า + คิวค้าง
        /คลาวด์ ตั้งค่า      วิธีตั้งค่าครั้งแรก
        /คลาวด์ ตรวจ         ทดสอบเชื่อมต่อ + ดูสถิติบนคลาวด์
        /คลาวด์ ส่ง           อัปความรู้ขึ้นคลาวด์
        /คลาวด์ รับ           ดึงความรู้จากคลาวด์ลงเครื่อง
        /คลาวด์ คิว           ดูรายการที่ยังซิงค์ไม่สำเร็จ
        /คลาวด์ รีไทร์        ลองซิงค์คิวที่ค้างอีกครั้ง
        """
        import supabase_sync

        sub = (arg or "").strip().lower()

        # --- ตั้งค่า ---
        if sub in ("ตั้งค่า", "setup", "config"):
            status = supabase_sync.config_status()
            lines = []
            if status["configured"]:
                lines.append("✅ ตั้งค่าครบแล้วครับพี่")
                lines.append(f"   URL: {status['url']}")
                lines.append(f"   อุปกรณ์: {status['device_id']} (token {status['token_hint']})")
                lines.append("")
            lines.append(supabase_sync.setup_instructions())
            return "\n".join(lines), False

        status = supabase_sync.config_status()

        # --- ยังไม่ตั้งค่า: บอกให้ตั้งก่อน (ไม่ error) ---
        if not status["configured"] and sub not in ("คิว", "queue"):
            pending = supabase_sync.pending_count()
            lines = [
                "☁️ ยังไม่ได้ตั้งค่าคลาวด์ครับพี่ — ไม่เป็นไร AI ยังทำงานในเครื่องได้เต็มที่",
                "   ที่ยังขาด: " + ", ".join(status["missing"]),
                "",
                "   ตั้งค่าครั้งแรก:  /คลาวด์ ตั้งค่า",
            ]
            if pending:
                lines.append(f"   (มี {pending} รายการรอซิงค์ เก็บไว้ปลอดภัยแล้วครับ)")
            return "\n".join(lines), False

        # --- คิว ---
        if sub in ("คิว", "queue"):
            queue = supabase_sync.load_queue()
            if not queue:
                return "✅ ไม่มีรายการค้างซิงค์ครับพี่ ทุกอย่างขึ้นคลาวด์หมดแล้ว", False
            lines = [f"📤 รายการรอซิงค์ {len(queue)} รายการ (เก็บไว้ในเครื่อง ปลอดภัยดี)"]
            for entry in queue[:15]:
                lines.append(f"   • {entry.get('item_id')}  (ค้างตั้งแต่ {C.age_text(entry.get('queued_at'))})")
            if len(queue) > 15:
                lines.append(f"   … และอีก {len(queue) - 15} รายการ")
            lines.append("")
            lines.append("   ลองซิงค์อีกครั้ง:  /คลาวด์ รีไทร์")
            return "\n".join(lines), False

        # --- ตรวจการเชื่อมต่อ ---
        if sub in ("ตรวจ", "test", "status"):
            try:
                info = supabase_sync.stats()
            except supabase_sync.SyncError as exc:
                return f"⚠️ เชื่อมต่อคลาวด์ไม่สำเร็จครับพี่: {exc}", False
            pending = supabase_sync.pending_count()
            lines = [
                "☁️ เชื่อมต่อคลาวด์ได้ปกติครับพี่",
                f"   อุปกรณ์: {info.get('device_label') or info.get('device_id')}",
                f"   ความรู้บนคลาวด์: {info.get('total', 0)} เรื่อง"
                f" (เปิดเผยได้ {info.get('public_count', 0)})",
                f"   รายการที่ลบไว้ (tombstone): {info.get('tombstones', 0)}",
                f"   อัปเดตล่าสุด: {C.thai_datetime(info.get('last_updated_at')) if info.get('last_updated_at') else '-'}",
                f"   ในเครื่อง: {len(self.db['knowledge']['items'])} เรื่อง",
            ]
            if pending:
                lines.append(f"   ⏳ รอซิงค์: {pending} รายการ (/คลาวด์ รีไทร์)")
            return "\n".join(lines), False

        # --- ส่งขึ้นคลาวด์ ---
        if sub in ("ส่ง", "push", "sync"):
            try:
                result = supabase_sync.push(self.db)
            except supabase_sync.SyncError as exc:
                # เน็ตหลุด → เก็บเข้าคิว ห้ามทิ้งความรู้
                ids = [i.get("id") for i in self.db["knowledge"]["items"] if i.get("id")]
                supabase_sync.enqueue(ids)
                return (
                    f"⚠️ ซิงค์ไม่สำเร็จครับพี่: {exc}\n"
                    f"   ผมเก็บ {len(ids)} รายการไว้ในคิวแล้ว — ข้อมูลในเครื่องยังครบ\n"
                    "   ลองใหม่ทีหลังด้วย /คลาวด์ รีไทร์",
                    False,
                )
            lines = [
                "☁️ ซิงค์ขึ้นคลาวด์เรียบร้อยครับพี่",
                f"   ส่งขึ้นใหม่/อัปเดต: {result['pushed']} เรื่อง",
                f"   ไม่เปลี่ยน: {result['skipped']} เรื่อง",
            ]
            if result["conflicts"]:
                lines.append("")
                lines.append(f"   ⚠️ พบ {result['conflicts']} เรื่องที่ถูกแก้ทั้งสองทาง — ผมไม่ทับให้")
                for conflict in result["conflict_details"][:3]:
                    lines.append(f"      • {conflict.get('item_id')}: {C.one_line(conflict.get('server_topic', ''), 40)}")
                    lines.append(f"        บนคลาวด์: {C.one_line(conflict.get('server_answer', ''), 60)}")
                    lines.append(f"        ในเครื่อง: {C.one_line(conflict.get('client_answer', ''), 60)}")
                lines.append("   👉 ตรวจแล้วแก้ในเครื่องให้ถูก แล้ว /คลาวด์ ส่ง อีกครั้ง")
            if result["queued_left"]:
                lines.append(f"   ⏳ ยังมีในคิวอีก {result['queued_left']} รายการ")
            return "\n".join(lines), False

        # --- ดึงลงเครื่อง ---
        if sub in ("รับ", "pull", "download"):
            try:
                result = supabase_sync.pull(self.db)
            except supabase_sync.SyncError as exc:
                return f"⚠️ ดึงข้อมูลไม่สำเร็จครับพี่: {exc}", False
            lines = [
                "☁️ ดึงจากคลาวด์เรียบร้อยครับพี่",
                f"   ใหม่: {result['added']} เรื่อง | อัปเดต: {result['updated']} เรื่อง",
                f"   ลบตามคลาวด์: {result['removed']} เรื่อง | ไม่เปลี่ยน: {result['skipped']} เรื่อง",
            ]
            if result["added"] or result["updated"] or result["removed"]:
                lines.append(f"   ตอนนี้ในเครื่องมี {len(self.db['knowledge']['items'])} เรื่อง")
            return "\n".join(lines), False

        # --- รีไทร์คิว ---
        if sub in ("รีไทร์", "retry", "ลองใหม่"):
            if not supabase_sync.pending_count():
                return "✅ ไม่มีอะไรค้างในคิวครับพี่", False
            try:
                result = supabase_sync.push(self.db, only_queued=True)
            except supabase_sync.SyncError as exc:
                return f"⚠️ ยังซิงค์ไม่ได้ครับพี่: {exc}\n   คิวยังอยู่ครบ ลองใหม่ทีหลังได้เลย", False
            return (
                "☁️ ซิงค์คิวที่ค้างเรียบร้อยครับพี่\n"
                f"   สำเร็จ: {result['pushed']} เรื่อง | เหลือในคิว: {result['queued_left']}",
                False,
            )

        return (
            "คำสั่งคลาวด์ที่ใช้ได้ครับพี่:\n"
            "   /คลาวด์ ตรวจ     — ทดสอบเชื่อมต่อ + ดูสถิติบนคลาวด์\n"
            "   /คลาวด์ ส่ง       — อัปความรู้ขึ้นคลาวด์\n"
            "   /คลาวด์ รับ       — ดึงความรู้จากคลาวด์ลงเครื่อง\n"
            "   /คลาวด์ คิว       — ดูรายการที่ยังซิงค์ไม่สำเร็จ\n"
            "   /คลาวด์ รีไทร์    — ลองซิงค์คิวที่ค้างอีกครั้ง\n"
            "   /คลาวด์ ตั้งค่า   — วิธีตั้งค่าครั้งแรก",
            False,
        )

    # ---------------- คำสั่ง: /คลัง (สร้างฐานข้อมูล) ----------------
    def cmd_vault(self, arg: str = "") -> tuple[str, bool]:
        """
        /คลัง                  สรุปว่าฐานข้อมูลโตแค่ไหน
        /คลัง สำรวจ [โฟลเดอร์]  ดูว่ามีไฟล์อะไร อะไรอ่านได้ (ยังไม่อ่าน)
        /คลัง อ่าน [โฟลเดอร์]    อ่านทั้งโฟลเดอร์เข้าเป็นความรู้
        /คลัง อ่าน [โฟลเดอร์] ทับ  อ่านซ้ำทั้งหมด (แม้ไฟล์ไม่เปลี่ยน)
        /คลัง ไฟล์              รายชื่อไฟล์ที่อ่านแล้ว
        /คลัง ตรวจ              รายการที่ควรตรวจ (ความมั่นใจต่ำ)
        """
        import corpus

        sub, _, rest = (arg or "").strip().partition(" ")
        sub = sub.strip().lower()
        rest = rest.strip()

        # --- สรุป ---
        if not sub or sub in ("สรุป", "status"):
            info = corpus.status(self.db)
            lines = [
                "🏛️ สถานะการสร้างฐานข้อมูล",
                "",
                f"   📚 ไฟล์ที่อ่านเข้าแล้ว : {info['files_ingested']} ไฟล์",
                f"   🧠 ความรู้ทั้งหมด      : {info['items']} เรื่อง",
                f"   🛠️ สกิล                : {info['skills']} อย่าง",
            ]
            if info["by_source"]:
                parts = [
                    f"{C.SOURCE_LABEL_TH.get(k, k)} {v}"
                    for k, v in sorted(info["by_source"].items(), key=lambda kv: -kv[1])
                ]
                lines.append(f"   📥 ที่มา               : {', '.join(parts)}")
            if info["low_confidence"]:
                lines.append(f"   ⚠️ ความมั่นใจต่ำกว่า 80% : {info['low_confidence']} เรื่อง (/คลัง ตรวจ)")
            if info["last_file_read"]:
                lines.append(f"   🕐 อ่านไฟล์ล่าสุด       : {C.thai_datetime(info['last_file_read'])}")
            lines.append("")
            lines.append("   เริ่มสะสมข้อมูล:  /คลัง สำรวจ [โฟลเดอร์]")
            return "\n".join(lines), False

        # --- สำรวจ ---
        if sub in ("สำรวจ", "scan", "ดู"):
            if not rest:
                return "บอกโฟลเดอร์ด้วยครับพี่ เช่น: /คลัง สำรวจ ~/notes", False
            scan = corpus.scan_directory(rest)
            if not scan.get("ok"):
                return f"สำรวจไม่ได้ครับ: {scan.get('error')}", False

            lines = [f"🔍 สำรวจโฟลเดอร์: {scan['directory']}", ""]
            lines.append(f"   ✅ อ่านได้ทันที : {len(scan['readable'])} ไฟล์"
                         f" ({scan['total_bytes'] // 1024} KB)")
            for entry in scan["readable"][:10]:
                lines.append(f"      • {C.one_line(entry['name'], 46)} ({entry['size'] // 1024} KB)")
            if len(scan["readable"]) > 10:
                lines.append(f"      … และอีก {len(scan['readable']) - 10} ไฟล์")

            if scan["needs_conversion"]:
                lines.append("")
                lines.append(f"   🔄 ต้องแปลงก่อน : {len(scan['needs_conversion'])} ไฟล์")
                seen_ext = set()
                for entry in scan["needs_conversion"]:
                    if entry["ext"] in seen_ext:
                        continue
                    seen_ext.add(entry["ext"])
                    lines.append(f"      • {entry['name']} → {entry['reason']}")

            if scan["skipped"]:
                lines.append("")
                lines.append(f"   ⏭️ ข้ามไว้ : {len(scan['skipped'])} ไฟล์")

            if scan["readable"]:
                lines.append("")
                lines.append(f"   อ่านทั้งหมด:  /คลัง อ่าน {rest}")
            return "\n".join(lines), False

        # --- อ่านทั้งโฟลเดอร์ ---
        if sub in ("อ่าน", "ingest", "โหลด"):
            force = "ทับ" in rest or "force" in rest.lower()
            directory = rest.replace("ทับ", "").replace("force", "").strip()
            if not directory:
                return "บอกโฟลเดอร์ด้วยครับพี่ เช่น: /คลัง อ่าน ~/notes", False

            result = corpus.ingest_batch(self.db, directory, force=force)
            if not result.get("ok"):
                return f"อ่านไม่สำเร็จครับ: {result.get('error')}", False

            lines = [f"📥 อ่านโฟลเดอร์แล้วครับพี่: {C.one_line(result['directory'], 50)}", ""]
            lines.append(f"   ไฟล์ที่อ่าน : {result['files_read']} ไฟล์")
            lines.append(f"   ความรู้ที่ได้: {result['items_learned']} เรื่อง")
            if result["unchanged"]:
                lines.append(f"   ข้าม (ไม่เปลี่ยน): {result['unchanged']} ไฟล์")
            for entry in result["learned"][:6]:
                lines.append(f"      • {C.one_line(entry['name'], 40)} → {entry['items']} เรื่อง")
            if len(result["learned"]) > 6:
                lines.append(f"      … และอีก {len(result['learned']) - 6} ไฟล์")

            if result["failed"]:
                lines.append("")
                lines.append(f"   ⚠️ อ่านไม่ได้ {len(result['failed'])} ไฟล์:")
                for entry in result["failed"][:3]:
                    lines.append(f"      • {entry['name']}: {entry['error']}")

            if result["needs_conversion"]:
                lines.append("")
                lines.append(f"   🔄 ยังต้องแปลงก่อน {len(result['needs_conversion'])} ไฟล์"
                             " (/คลัง สำรวจ เพื่อดูวิธีแปลง)")

            lines.append("")
            lines.append(f"   ไฟล์ในทะเบียนทั้งหมด: {result['manifest_count']} | "
                         f"ความรู้ในสมอง: {len(self.db['knowledge']['items'])} เรื่อง")
            self._autosave_quiet()
            return "\n".join(lines), False

        # --- รายชื่อไฟล์ที่อ่านแล้ว ---
        if sub in ("ไฟล์", "files", "ทะเบียน"):
            manifest = corpus.load_manifest()
            if not manifest["files"]:
                return "ยังไม่เคยอ่านไฟล์ไหนเลยครับพี่ — เริ่มที่ /คลัง สำรวจ [โฟลเดอร์]", False
            lines = [f"📄 ไฟล์ที่อ่านเข้าแล้ว {len(manifest['files'])} ไฟล์"]
            for entry in manifest["files"][-15:]:
                lines.append(
                    f"   • {C.one_line(entry.get('name', ''), 40)}"
                    f" — {entry.get('items', 0)} เรื่อง ({C.age_text(entry.get('read_at'))})"
                )
            if len(manifest["files"]) > 15:
                lines.append(f"   … และอีก {len(manifest['files']) - 15} ไฟล์")
            return "\n".join(lines), False

        # --- ตรวจคุณภาพ ---
        if sub in ("ตรวจ", "review", "คุณภาพ"):
            queue = corpus.review_queue(self.db)
            if not queue:
                return "✅ ไม่มีรายการที่น่ากังวลครับพี่ ความรู้ทุกเรื่องความมั่นใจ 80% ขึ้นไป", False
            lines = [f"🔎 รายการที่ควรตรวจ {len(queue)} เรื่อง", ""]
            for index, item in enumerate(queue, 1):
                lines.append(
                    f"{index:>2}. {C.one_line(item['topic'], 40)}"
                    f"  (มั่นใจ {item.get('confidence', 0)}%, {C.age_text(item.get('time'))})"
                )
                lines.append(f"     {C.one_line(item.get('answer', ''), 70)}")
            lines.append("")
            lines.append("   แก้ด้วย: /แก้ [หัวข้อ] = [คำตอบใหม่]  แล้ว /ยืนยัน")
            return "\n".join(lines), False

        return (
            "คำสั่งคลังข้อมูลครับพี่:\n"
            "   /คลัง                 — สรุปว่าฐานข้อมูลโตแค่ไหน\n"
            "   /คลัง สำรวจ [โฟลเดอร์] — ดูว่ามีไฟล์อะไร อะไรอ่านได้\n"
            "   /คลัง อ่าน [โฟลเดอร์]  — อ่านทั้งโฟลเดอร์เข้าเป็นความรู้\n"
            "   /คลัง ไฟล์            — รายชื่อไฟล์ที่อ่านแล้ว\n"
            "   /คลัง ตรวจ            — รายการที่ควรตรวจ (ความมั่นใจต่ำ)",
            False,
        )

    # ---------------- คำสั่ง: /โค้ด (แก้ปัญหาเว็บ/แอพ) ----------------
    def cmd_code(self, arg: str = "") -> tuple[str, bool]:
        """
        /โค้ด [โฟลเดอร์]              ดูภาพรวมโปรเจกต์
        /โค้ด หา [คำ] ใน [โฟลเดอร์]   ค้นในโค้ด (ฟังก์ชันนี้อยู่ไฟล์ไหน)
        /โค้ด ตรวจ [โฟลเดอร์]         หาปัญหาที่เจอบ่อย
        /โค้ด ไฟล์ [path]             อ่านไฟล์เดียว
        """
        import codescan

        sub, _, rest = (arg or "").strip().partition(" ")
        sub = sub.strip().lower()
        rest = rest.strip()

        # --- ค้นหาในโค้ด ---
        if sub in ("หา", "search", "grep", "ค้น"):
            keyword, _, directory = rest.partition(" ใน ")
            if not directory:
                keyword, _, directory = rest.partition(" in ")
            keyword = keyword.strip()
            directory = (directory or rest if not keyword else directory).strip()

            # ถ้าไม่ได้ระบุโฟลเดอร์ ให้ใช้โฟลเดอร์ปัจจุบัน
            if not directory or directory == keyword:
                directory = os.getcwd()
                keyword = rest.strip()
            if not keyword:
                return "พิมพ์: /โค้ด หา [คำ] ใน [โฟลเดอร์]", False

            result = codescan.search_code(directory, keyword)
            if not result.get("ok"):
                return f"ค้นไม่ได้ครับ: {result.get('error')}", False
            if not result["hits"]:
                return (
                    f"ไม่เจอคำ “{keyword}” ใน {result['files_searched']} ไฟล์ครับพี่\n"
                    "   ลองคำที่สั้นลง หรือเช็คว่าโฟลเดอร์ถูกไหม",
                    False,
                )
            lines = [f"🔍 เจอ “{keyword}” {len(result['hits'])} จุด"
                     f" (ค้น {result['files_searched']} ไฟล์)", ""]
            for hit in result["hits"][:20]:
                lines.append(f"   {hit['file']}:{hit['line']}")
                lines.append(f"      {C.one_line(hit['text'], 90)}")
            if len(result["hits"]) > 20:
                lines.append(f"   … และอีก {len(result['hits']) - 20} จุด")
            return "\n".join(lines), False

        # --- ตรวจปัญหาที่เจอบ่อย ---
        if sub in ("ตรวจ", "lint", "เช็ค"):
            directory = rest or os.getcwd()
            result = codescan.lint_project(directory)
            if not result.get("ok"):
                return f"ตรวจไม่ได้ครับ: {result.get('error')}", False

            lines = [f"🔎 ตรวจโปรเจกต์: {C.one_line(directory, 50)}", ""]
            if result["possible_secrets"]:
                lines.append(f"   🔴 อาจมีคีย์ฝังในโค้ด {len(result['possible_secrets'])} จุด (ควรดู!)")
                for item in result["possible_secrets"][:5]:
                    lines.append(f"      {item['file']}:{item['line']} — {item['text']}")
                lines.append("")
            if result["todos"]:
                lines.append(f"   📝 งานค้าง (TODO/FIXME) {len(result['todos'])} จุด")
                for item in result["todos"][:6]:
                    lines.append(f"      {item['file']}:{item['line']} — {C.one_line(item['text'], 60)}")
                lines.append("")
            if result["logs"]:
                lines.append(f"   🧹 log ที่อาจลืมลบ {len(result['logs'])} จุด")
                for item in result["logs"][:5]:
                    lines.append(f"      {item['file']}:{item['line']}")
                lines.append("")
            if result["big_files"]:
                lines.append("   📦 ไฟล์ใหญ่ผิดปกติ:")
                for item in result["big_files"][:5]:
                    lines.append(f"      {item['file']} ({item['kb']} KB)")
                lines.append("")

            if not any((result["possible_secrets"], result["todos"],
                        result["logs"], result["big_files"])):
                lines.append("   ✅ ไม่เจอปัญหาที่รู้จักครับ")
            return "\n".join(lines), False

        # --- อ่านไฟล์เดียว ---
        if sub in ("ไฟล์", "file", "เปิด"):
            if not rest:
                return "พิมพ์: /โค้ด ไฟล์ [path]", False
            path = os.path.expanduser(rest.strip("'\""))
            if not os.path.isfile(path):
                return f"ไม่พบไฟล์: {path}", False
            try:
                text = codescan.read_text(path, limit=200_000)
            except OSError as exc:
                return f"อ่านไม่ได้ครับ: {exc}", False
            head = text.split("\n")[:60]
            lines = [f"📄 {os.path.basename(path)} ({len(text.split(chr(10)))} บรรทัด)", ""]
            lines.extend(f"   {i:>4}  {C.one_line(line, 88)}" for i, line in enumerate(head, 1))
            if len(text.split("\n")) > 60:
                lines.append("   …")
            return "\n".join(lines), False

        # --- ภาพรวมโปรเจกต์ ---
        directory = rest or os.getcwd()
        info = codescan.scan_project(directory)
        if not info.get("ok"):
            return f"สำรวจไม่ได้ครับ: {info.get('error')}", False

        lines = [
            f"🗂️ โปรเจกต์: {C.one_line(info['directory'], 55)}",
            "",
            f"   ไฟล์ที่อ่านได้ : {info['readable_count']} ไฟล์"
            f" ({info['total_bytes'] // 1024} KB)",
            f"   ไฟล์ที่ข้าม     : {info['unreadable_count']} ไฟล์",
        ]
        if info["by_ext"]:
            top = ", ".join(f"{ext} {n}" for ext, n in list(info["by_ext"].items())[:6])
            lines.append(f"   ชนิดไฟล์       : {top}")
        if info["entries"]:
            lines.append("   จุดเริ่มทำงาน   : " + ", ".join(os.path.basename(e) for e in info["entries"][:4]))
        if info["configs"]:
            lines.append("   ไฟล์ตั้งค่า      : " + ", ".join(os.path.basename(c) for c in info["configs"][:6]))
        lines.append("")
        lines.append("   ค้นในโค้ด : /โค้ด หา [คำ] ใน " + C.one_line(directory, 30))
        lines.append("   หาปัญหา   : /โค้ด ตรวจ " + C.one_line(directory, 30))
        return "\n".join(lines), False

    # ---------------- คำสั่ง: /จด (บันทึกเคสที่ซ่อมแล้ว) ----------------
    def cmd_log(self, arg: str = "") -> tuple[str, bool]:
        """
        /จด [อาการ] -> [สาเหตุ/ที่แก้]
        /จด เคย [คำ]   ค้นเคสที่เคยซ่อม
        /จด ทั้งหมด     ดูเคสทั้งหมด
        """
        import codescan

        text = (arg or "").strip()
        if not text:
            return (
                "จดเคสที่ซ่อมแล้ว 1 บรรทัดครับพี่:\n"
                "   /จด เว็บร้าน กดบันทึกบิลแล้วค้าง -> localStorage เต็ม ล้างแล้วหาย\n"
                "   /จด shop build fail -> ลืม commit lock file\n"
                "\n"
                "ค้นที่เคยซ่อม: /จด เคย localStorage",
                False,
            )

        sub, _, rest = text.partition(" ")
        if sub.lower() in ("เคย", "search", "หา"):
            keyword = rest.strip()
            if not keyword:
                return "พิมพ์: /จด เคย [คำ]", False
            hits = codescan.search_cases(keyword)
            if not hits:
                return (
                    f"ยังไม่เคยจดเคสที่เกี่ยวกับ “{keyword}” ครับพี่\n"
                    f"   ถ้าเจอแล้วจดได้เลย: /จด ... -> ...",
                    False,
                )
            lines = [f"🔧 เคสที่เคยซ่อมใกล้เคียง “{keyword}” ({len(hits)} รายการ)", ""]
            for case in hits:
                label = f"[{case['project']}] " if case.get("project") else ""
                lines.append(f"   {label}{case['symptom']}")
                if case.get("fix"):
                    lines.append(f"      → {case['fix']}")
                lines.append(f"      ({C.age_text(case.get('time'))})")
                lines.append("")
            return "\n".join(lines), False

        if sub.lower() in ("ทั้งหมด", "all", "list"):
            data = codescan.load_cases()
            if not data["cases"]:
                return "ยังไม่มีเคสที่จดไว้ครับพี่ — เริ่มด้วย /จด [อาการ] -> [วิธีแก้]", False
            lines = [f"📓 เคสที่จดไว้ {len(data['cases'])} รายการ", ""]
            for case in data["cases"][-15:]:
                label = f"[{case['project']}] " if case.get("project") else ""
                lines.append(f"   • {label}{C.one_line(case['symptom'], 55)}")
            if len(data["cases"]) > 15:
                lines.append(f"   … และอีก {len(data['cases']) - 15} รายการ")
            return "\n".join(lines), False

        result = codescan.add_case(text)
        if not result.get("ok"):
            return f"จดไม่ได้ครับ: {result.get('error')}", False
        case = result["case"]
        lines = [f"📓 จดแล้วครับพี่ ({result['total']} เคส)"]
        if case["project"]:
            lines.append(f"   โปรเจกต์: {case['project']}")
        lines.append(f"   อาการ: {C.one_line(case['symptom'], 70)}")
        if case["fix"]:
            lines.append(f"   ที่แก้: {C.one_line(case['fix'], 70)}")
        return "\n".join(lines), False

    # ---------------- คำสั่ง: /ช่องทาง ----------------

    # ---------------- คำสั่ง: /อีซียู (จูน ECU) ----------------
    def cmd_ecu(self, arg: str = "") -> tuple[str, bool]:
        """
        /อีซียู                        วิธีใช้
        /อีซียู [ไฟล์]                 ดูว่า ECU อะไร + มีอะไรในไฟล์
        /อีซียู หา [ไฟล์]              หาแผนที่เชื้อเพลิง/ไฟจุด
        /อีซียู ตาราง [ไฟล์] 0x20000 16x16   อ่านตารางเป็นตัวเลข
        /อีซียู เทียบ [เก่า] [ใหม่]    เปลี่ยนอะไรไปบ้าง
        /อีซียู ตรวจ [เดิม] [จูน]      ตรวจก่อนแฟลช
        /อีซียู จด [ไฟล์เดิม] [ไฟล์จูน] บันทึกเฉพาะผลต่างทางเทคนิค
        /อีซียู ประวัติ                 ดูสรุปผลต่าง (ไม่เก็บ firmware/ECU ID/hash/path)
        """
        import ecutune

        text = (arg or "").strip()
        if not text:
            return (
                "ผู้ช่วยจูน ECU ครับพี่ — ทำงานกับไฟล์ .bin/.hex โดยตรง\n"
                "\n"
                "   /อีซียู [ไฟล์]                  ดูว่าเป็น ECU อะไร\n"
                "   /อีซียู หา [ไฟล์]               หาแผนที่น้ำมัน/ไฟจุด\n"
                "   /อีซียู ตาราง [ไฟล์] 0x20000 16x16   อ่านตาราง\n"
                "   /อีซียู เทียบ [เก่า] [ใหม่]     เปลี่ยนอะไรไปบ้าง\n"
                "   /อีซียู เทียบ [เก่า] [ใหม่] --xdf [ไฟล์.xdf]  บอกด้วยว่ากระทบตารางไหน\n"
                "   /อีซียู ตรวจ [เดิม] [จูน]       ตรวจก่อนแฟลช\n"
                "   /อีซียู จด [ไฟล์เดิม] [ไฟล์จูน]  บันทึกเฉพาะผลต่างทางเทคนิค\n"
                "   /อีซียู ประวัติ                  งานที่เคยทำ\n"
                "   /อีซียู xdf [ไฟล์.xdf]           อ่านคำจำกัดความตาราง (เลิกเดา!)\n"
                "   /อีซียู cpu [ไฟล์]              ไฟล์นี้ใช้ CPU อะไร (V850/M16C/H8...)\n"
                "\n"
                "อ่านอย่างเดียว — ไม่เขียนทับไฟล์ ECU ของพี่เด็ดขาด",
                False,
            )

        sub, _, rest = text.partition(" ")
        sub_l = sub.lower()

        # --- ประวัติงานจูน ---
        if sub_l in ("ประวัติ", "history", "log"):
            sessions = ecutune.load_sessions(C.MEMORY_DIR)
            if not sessions:
                return "ยังไม่มีประวัติเทคนิคครับพี่ — ใช้ /อีซียู จด [ไฟล์เดิม] [ไฟล์จูน]", False
            lines = [f"🔧 ประวัติผลต่างทางเทคนิค {len(sessions)} ครั้ง (ไม่เก็บ firmware/ECU ID/hash/ชื่อลูกค้า/path)", ""]
            for s_ in sessions[-10:]:
                sm = s_.get("summary", {})
                lines.append(f"   • ECU diff — {s_.get('when', '-')}")
                if sm.get("identical"):
                    lines.append("      (ไฟล์เหมือนเดิม ไม่ได้แก้อะไร)")
                else:
                    lines.append(
                        f"      แก้ {sm.get('diff_bytes', 0):,} ไบต์ / "
                        f"{sm.get('regions', 0)} ช่วง"
                        + (f" · ขึ้น {sm['up']}" if sm.get("up") else "")
                        + (f" · ลง {sm['down']}" if sm.get("down") else "")
                    )
            return "\n".join(lines), False

        # --- เทียบสองไฟล์ ---
        if sub_l in ("เทียบ", "diff", "compare"):
            parts = _split_paths(rest)
            if len(parts) < 2:
                return "พิมพ์: /อีซียู เทียบ [ไฟล์เดิม] [ไฟล์ใหม่]", False
            try:
                d = ecutune.diff_files(parts[0], parts[1])
            except ecutune.EcuFileError as exc:
                return f"อ่านไฟล์ไม่ได้ครับ: {exc}", False

            if d["identical"]:
                return "✅ สองไฟล์เหมือนกันทุกไบต์ — ไม่มีการแก้ไข", False

            lines = [
                f"🔍 ต่างกัน {d['diff_bytes']:,} ไบต์ / {len(d['regions'])} ช่วง",
                "",
            ]

            # ถ้ามี .xdf ให้บอกด้วยว่า diff ตกในตารางชื่ออะไร (สำคัญมาก)
            xdf_hint = ""
            if " --xdf " in " " + text:
                pass
            try:
                xdf_path = None
                if "--xdf" in text:
                    tail = text.split("--xdf", 1)[1].strip()
                    if tail:
                        xdf_path = tail
                if xdf_path and os.path.isfile(xdf_path):
                    import xdf as xdfmod

                    xd = xdfmod.load(xdf_path)
                    named = []
                    for g in d["regions"]:
                        pos = g["offset"]
                        end = pos + g["length"]
                        hits = [
                            t
                            for t in xd.tables
                            if t.address < end and t.address + t.size_bytes > pos
                        ]
                        # ตารางที่ทับกันได้หลายอัน (เช่น Ignition 1-6 กับ
                        # Ignition N อยู่ติดกัน) → บอกให้ครบ ไม่เลือกอันเดียว
                        for t in hits[:4]:
                            named.append((t.title, g, t))
                    if named:
                        lines.append("   กระทบตาราง:")
                        for title, g, t in named[:8]:
                            lines.append(
                                f"      {title}  @{hex(t.address)} "
                                f"{t.rows}×{t.cols} ({g['direction']})"
                            )
                        lines.append("")
            except Exception:
                pass  # xdf อ่านไม่ได้ก็ไม่ทำให้ diff พัง
            for g in d["regions"][:12]:
                lines.append(
                    f"   {g['offset_hex']:<10} {g['length']:>4} ไบต์  "
                    f"{g['old_hex'][:14]} → {g['new_hex'][:14]}  ({g['direction']})"
                )
            if len(d["regions"]) > 12:
                lines.append(f"   … และอีก {len(d['regions']) - 12} ช่วง")
            if not d["same_size"]:
                tail = d.get("tail", {})
                lines.append("")
                lines.append(
                    f"   ⚠️ ขนาดไม่เท่ากัน ({d['old_size']:,} vs {d['new_size']:,}) "
                    + ("— ส่วนเกินเป็น flash ว่าง" if tail.get("fill_only") else "— ตรวจให้ดี")
                )
            up = sum(1 for g in d["regions"] if g["direction"] == "ขึ้น")
            down = sum(1 for g in d["regions"] if g["direction"] == "ลง")
            if up or down:
                lines.append("")
                lines.append(
                    f"   ทิศทาง: ขึ้น {up} ช่วง · ลง {down} ช่วง"
                    " (ขึ้น = ค่าเพิ่ม/เติมน้ำมันมากขึ้น)"
                )
            return "\n".join(lines), False

        # --- ตรวจก่อนแฟลช ---
        if sub_l in ("ตรวจ", "check"):
            parts = _split_paths(rest)
            if len(parts) < 2:
                return "พิมพ์: /อีซียู ตรวจ [ไฟล์เดิม] [ไฟล์จูน]", False
            try:
                r = ecutune.pre_flash_check(parts[0], parts[1])
            except ecutune.EcuFileError as exc:
                return f"อ่านไฟล์ไม่ได้ครับ: {exc}", False

            lines = []
            if r["ok"]:
                lines.append("✅ ผ่านการตรวจเบื้องต้น — ยังต้องยืนยัน checksum ก่อนแฟลช")
            else:
                lines.append("🛑 ห้ามแฟลชตอนนี้ครับพี่:")
            for b in r["blockers"]:
                lines.append(f"   - {b}")
            if r["warnings"]:
                lines.append("")
                for w in r["warnings"]:
                    lines.append(f"   ⚠️ {w}")
            return "\n".join(lines), False

        # --- บันทึกงานจูน ---
        if sub_l in ("จด", "save", "record"):
            parts = _split_paths(rest)
            split_at = _find_path_pair(parts)
            if split_at != 0 or len(parts) != 2:
                return (
                    "พิมพ์: /อีซียู จด [ไฟล์เดิม] [ไฟล์จูน]\n"
                    "   บันทึกเฉพาะผลต่างทางเทคนิค — ไม่ใส่ชื่อลูกค้า ชื่องาน หรือหมายเหตุ",
                    False,
                )
            old_p, new_p = parts
            try:
                rec = ecutune.session_record(old_p, new_p)
            except ecutune.EcuFileError as exc:
                return f"อ่านไฟล์ไม่ได้ครับ: {exc}", False
            path = ecutune.save_session(rec, C.MEMORY_DIR)
            sm = rec["summary"]
            lines = ["💾 บันทึกสรุปทางเทคนิคแล้วครับพี่ (ไม่เก็บ firmware/ECU ID/hash/ชื่อลูกค้า/path)"]
            if sm["identical"]:
                lines.append("   (ไฟล์เหมือนเดิม — ไม่ได้แก้อะไร)")
            else:
                lines.append(
                    f"   แก้ {sm['diff_bytes']:,} ไบต์ / {sm['regions']} ช่วง"
                )
            lines.append(f"   เก็บที่: {os.path.basename(path)}")
            return "\n".join(lines), False

        # --- อ่านตาราง ---
        if sub_l in ("ตาราง", "table"):
            parts = rest.split()
            if len(parts) < 2:
                return "พิมพ์: /อีซียู ตาราง [ไฟล์] [offset] [ขนาด เช่น 16x16]", False
            path = parts[0]
            try:
                offset = int(parts[1], 0)
            except ValueError:
                return f"offset ไม่ถูกต้อง: {parts[1]} (ใส่แบบ 0x20000)", False
            rows, cols = 16, 16
            if len(parts) > 2 and "x" in parts[2].lower():
                try:
                    rows, cols = (int(x) for x in parts[2].lower().split("x", 1))
                except ValueError:
                    return f"ขนาดตารางไม่ถูกต้อง: {parts[2]} (ใส่แบบ 16x16)", False
            try:
                table = ecutune.read_table_from_file(path, offset, rows, cols)
            except ecutune.EcuFileError as exc:
                return f"อ่านตารางไม่ได้ครับ: {exc}", False

            st = ecutune.table_stats(table)
            lines = [
                f"📊 ตาราง {rows}×{cols} @ {hex(offset)}",
                f"   ต่ำสุด {st['min']:g} · สูงสุด {st['max']:g} · เฉลี่ย {st['avg']:g}",
                "",
            ]
            for row in table[:6]:
                lines.append("   " + " ".join(f"{v:6.1f}" for v in row[:10]))
            if rows > 6:
                lines.append(f"   … อีก {rows - 6} แถว")
            lines.append("")
            lines.append(f"   ส่งออก CSV: python3 ecutune.py table {path} --offset {hex(offset)} --csv fuel.csv")
            return "\n".join(lines), False

        # --- หา map ---
        if sub_l in ("หา", "maps", "map"):
            path = rest.strip()
            if not path:
                return "พิมพ์: /อีซียู หา [ไฟล์]", False
            try:
                r = ecutune.find_maps(path)
            except ecutune.EcuFileError as exc:
                return f"อ่านไฟล์ไม่ได้ครับ: {exc}", False

            if not r["maps"]:
                return (
                    f"⚠️ {r['note']}\n"
                    f"   ไฟล์: {os.path.basename(path)} ({r['size']:,} ไบต์)",
                    False,
                )

            lines = [f"🗺️ เจอ {len(r['maps'])} ตารางที่น่าจะเป็นแผนที่", ""]
            for m in r["maps"][:8]:
                lines.append(
                    f"   {m['offset_hex']:<10} {m['rows']}×{m['cols']:<3} "
                    f"คะแนน {m['score']:<6} ค่า {m['value_min']}-{m['value_max']}"
                )
            b = r["best"]
            lines.append("")
            lines.append(f"   ใกล้น่าดูสุด: {b['offset_hex']} ({b['rows']}×{b['cols']})")
            if r["note"]:
                lines.append(f"   ⚠️ {r['note']}")
            lines.append("")
            lines.append(f"   อ่านค่าจริง: /อีซียู ตาราง {path} {b['offset_hex']} {b['rows']}x{b['cols']}")
            return "\n".join(lines), False

        # --- ตรวจ CPU ของ firmware ---
        if sub_l in ("cpu", "ซีพียู", "โปรเซสเซอร์"):
            target = rest.strip()
            if not target:
                return "พิมพ์: /อีซียู cpu [ไฟล์ .bin/.hex]", False
            import cpuid as cpuidmod

            data = None
            if target.lower().endswith(".hex"):
                try:
                    data, _k = ecutune.read_firmware(target)
                except ecutune.EcuFileError as exc:
                    return f"อ่านไฟล์ไม่ได้ครับ: {exc}", False

            try:
                r = cpuidmod.detect(target, data)
            except Exception as exc:
                return f"ตรวจไม่สำเร็จครับ: {exc}", False

            lines = [f"🔎 {os.path.basename(target)}", ""]
            lines.extend("   " + x for x in cpuidmod.describe(r))

            if r.get("candidates"):
                lines.append("")
                lines.append("   ตัวเลือกอื่นที่ใกล้เคียง:")
                for c in r["candidates"][1:4]:
                    if c["score"] > 0:
                        lines.append(f"      {c['id']:<10} {c['score']:>6.1f}")

            top = r["candidates"][0] if r["candidates"] else None
            call_item = None
            if top:
                for it in top.get("details", []):
                    if it.get("role") == "call":
                        call_item = it
                        break
            if call_item:
                lines.append("")
                lines.append(
                    f"   หลักฐานสำคัญ: call ตกที่จุดเริ่มฟังก์ชัน "
                    f"{call_item['hits']} ครั้ง (ถ้าเป็น CPU อื่นคาดว่าแค่ "
                    f"{call_item['lambda']})"
                )
            return "\n".join(lines), False

        # --- อ่าน .xdf (คำจำกัดความตารางจาก TunerPro) ---
        if sub_l in ("xdf", "เอกซ์ดีเอฟ"):
            rest = rest.strip()
            if not rest:
                return (
                    "พิมพ์:\n"
                    "   /อีซียู xdf [ไฟล์.xdf]                 ดูว่ามีตารางอะไรบ้าง\n"
                    "   /อีซียู xdf [ไฟล์.xdf] หา fuel        ค้นตาราง\n"
                    "   /อีซียู xdf [ไฟล์.xdf] + [ไฟล์.bin]   อ่านค่าจริงออกมา",
                    False,
                )
            import xdf as xdfmod

            # แยก: xdf path [+ bin path]
            xpath, binpath = rest, ""
            if " + " in rest:
                xpath, binpath = (x.strip() for x in rest.split(" + ", 1))
            elif "+" in rest and ".bin" in rest:
                a, _, b = rest.partition("+")
                if ".xdf" in a.lower() or ".bin" in b.lower():
                    xpath, binpath = a.strip(), b.strip()

            # path ของพี่มีเว้นวรรค ("XDF อังกฤษ/...") → หาไฟล์จากท้ายประโยค
            # ไม่ใช่ตัด token แรก (บั๊กเดิม: "อังกฤษ/..." หายไป)
            find_kw = ""
            if " หา " in rest:
                xpath_part, find_kw = rest.rsplit(" หา ", 1)
                find_kw = find_kw.strip()
                if " + " in xpath_part:
                    xpath = xpath_part.split(" + ")[0].strip()
                else:
                    xpath = xpath_part.strip()
            elif " find " in rest:
                xpath_part, find_kw = rest.rsplit(" find ", 1)
                find_kw = find_kw.strip()
                xpath = xpath_part.split(" + ")[0].strip()

            try:
                d = xdfmod.load(xpath)
            except xdfmod.XdfError as exc:
                return f"อ่าน .xdf ไม่ได้ครับ: {exc}", False

            # --- มี .bin → อ่านค่าจริง ---
            if binpath:
                try:
                    fw, _kind = ecutune.read_firmware(binpath)
                except ecutune.EcuFileError as exc:
                    return f"อ่าน .bin ไม่ได้ครับ: {exc}", False

                targets = d.find(find_kw) if find_kw else d.tables
                if not targets:
                    return f"ไม่เจอตารางที่ชื่อมีคำว่า “{find_kw}” ในไฟล์นี้ครับ", False

                lines = [
                    f"📘 {os.path.basename(xpath)} + {os.path.basename(binpath)}",
                    f"   ({d.tables} ตาราง)"
                    if False
                    else f"   {len(targets)} ตาราง · ไฟล์ {len(fw):,} ไบต์",
                    "",
                ]
                shown = 0
                for t in targets[:10]:
                    try:
                        r = xdfmod.read_table_data(fw, t)
                    except xdfmod.XdfError as exc:
                        lines.append(f"   ❌ {t.title[:26]:<26} {str(exc)[:44]}")
                        continue
                    flat = [v for row in r["scaled"] for v in row]
                    unit = r["units"] or ""
                    lines.append(
                        f"   {t.title[:26]:<26} @{r['address_hex']:<8} "
                        f"{t.rows}×{t.cols:<3} {min(flat):>7.2f}..{max(flat):<8.2f} {unit}"
                    )
                    shown += 1
                    if not r["math_supported"]:
                        lines.append(f"      ⚠️ สมการ “{r['math']}” ซับซ้อน — แสดงค่าดิบ ไม่แปลง")
                if len(targets) > shown:
                    lines.append(f"   … อีก {len(targets) - shown} ตาราง")
                return "\n".join(lines), False

            # --- ไม่มี .bin → ดูโครงสร้าง + ค้น ---
            if find_kw:
                hits = d.find(find_kw)
                if not hits:
                    return f"ไม่เจอตารางที่ชื่อมีคำว่า “{find_kw}” ครับ", False
                lines = [f"🔍 เจอ {len(hits)} ตารางที่มีคำว่า “{find_kw}”", ""]
                for t in hits[:15]:
                    lines.append(
                        f"   {t.title[:30]:<30} @{hex(t.address):<9} "
                        f"{t.rows}×{t.cols} {t.units}"
                    )
                return "\n".join(lines), False

            sm = xdfmod.summarize(d)
            lines = [
                f"📘 {os.path.basename(xpath)}  (XDF v{sm['version']})",
                f"   {sm['tables']} ตาราง · {sm['constants']} ค่าคงที่",
            ]
            if sm["categories"]:
                lines.append(f"   หมวด: {', '.join(sm['categories'][:6])}")
            lines.append("")
            for t in d.tables[:14]:
                lines.append(
                    f"   {t.title[:28]:<28} @{hex(t.address):<9} {t.rows}×{t.cols} "
                    f"{t.units or ''}"
                )
            if len(d.tables) > 14:
                lines.append(f"   … อีก {len(d.tables) - 14} ตาราง")
            lines.append("")
            lines.append(
                f"   อ่านค่าจริง: /อีซียู xdf {xpath} + [ไฟล์.bin]"
            )
            return "\n".join(lines), False

        # --- ค่าเริ่มต้น: ดูข้อมูลไฟล์ ---
        path = text
        try:
            fp = ecutune.fingerprint(path)
        except ecutune.EcuFileError as exc:
            return f"อ่านไฟล์ไม่ได้ครับ: {exc}", False

        lines = [
            f"🔧 {fp['name']} ({fp['kind']})",
            f"   ขนาด: {fp['size']:,} ไบต์ — {fp['standard_class']}",
            f"   md5 : {fp['md5']}",
        ]
        ids = [i for i in fp["ecu_ids"] if i["confidence"] >= 75]
        if ids:
            lines.append("   ECU-ID:")
            for i in ids[:4]:
                lines.append(f"      {i['value']} @ {i['offset_hex']}")
            # ค้นในคลังความรู้
            for i in ids[:4]:
                known = ecutune.lookup_ecu(i["value"])
                if known:
                    lines.append(f"      → {known['model']} (รู้จักในคลัง)")
        elif fp["ecu_ids"]:
            lines.append("   ECU-ID ที่เดาได้ (ยังไม่ยืนยัน):")
            for i in fp["ecu_ids"][:3]:
                lines.append(f"      {i['value']} @ {i['offset_hex']} (เดา)")
        else:
            lines.append("   ⚠️ ไม่พบ ECU-ID — บอกไม่ได้ว่าเป็น ECU รุ่นไหน")

        lines.append("")
        lines.append(f"   หาแผนที่: /อีซียู หา {path}")
        return "\n".join(lines), False

    def _refresh_online_settings(self, changed_key: str) -> None:
        """Apply only the selected toggle so explicit App overrides remain intact."""
        attributes = {
            "AI_AGAIN_WIKIPEDIA": "online_research",
            "AI_AGAIN_GOOGLE_SEARCH": "online_google_search",
            "AI_AGAIN_PUBLIC_AI": "online_public_ai",
            "AI_AGAIN_MOTOZMO": "online_motozmo",
            "AI_AGAIN_GOOGLE_TTS": "online_google_tts",
            "AI_AGAIN_WEBSITE_SCAN": "online_website_scan",
        }
        attribute = attributes.get(changed_key)
        if attribute is None:
            return
        enabled = user_settings.effective_toggle(changed_key)
        setattr(self, attribute, enabled)
        if attribute not in {"online_google_tts", "online_website_scan"}:
            setattr(self.brain, attribute, enabled)

    def _settings_menu(self) -> tuple[str, bool]:
        lines = [
            "⚙️ ตั้งค่า RCMB (เก็บใน memory/settings.local ของเครื่องนี้)",
            "คีย์/โทเคนจะแสดงเพียงสถานะตั้งแล้ว/ยังไม่ตั้ง — ไม่แสดงค่าจริง",
            "ไฟล์ local ไม่ได้เข้ารหัส; จำกัด permission เท่าที่ระบบรองรับและปกป้องเครื่อง/backup ด้วยครับ",
        ]
        if self.settings_load_error:
            lines.append("⚠️ อ่าน settings.local เดิมไม่ได้หรือรูปแบบไม่ถูกต้อง; ตรวจไฟล์ในเครื่องก่อนแก้ค่า")

        lines.extend(["", "แหล่งข้อมูล:"])
        for key, label in _SETTINGS_TOGGLE_LABELS.items():
            state = "เปิด" if user_settings.effective_toggle(key) else "ปิด"
            if key == "AI_AGAIN_MOTOZMO":
                detail = " — ต้องเปิดเอง; ใช้ local MCP เฉพาะงานซ่อม/บำรุง"
            elif key == "AI_AGAIN_PUBLIC_AI":
                detail = " — search ส่งเฉพาะข้อความรอบปัจจุบัน; follow-up อาจส่งแชตที่กรองแล้วสูงสุด 4 ข้อความให้ AI Horde เท่านั้น; /osiris ส่งเฉพาะข้อมูลไทย/งานช่างที่กรองแล้ว ไม่ส่ง raw"
            elif key == "AI_AGAIN_PUBLIC_IMAGE":
                detail = " — prompt ภาพส่งไปบริการภายนอก"
            elif key == "AI_AGAIN_GOOGLE_TTS":
                detail = " — ส่งเฉพาะข้อความที่สั่ง /พูด ไป Google Cloud เพื่อสร้าง MP3; อาจมีค่าใช้จ่าย"
            elif key == "AI_AGAIN_WEBSITE_SCAN":
                detail = " — ใช้เฉพาะ exact-host allowlist; nmap ตรวจ TCP top 100 แบบ connect เท่านั้น"
            elif key == "AI_AGAIN_GOOGLE_DEEP_SEARCH":
                detail = " — แยกจากการค้น snippets"
            else:
                detail = ""
            lines.append(f"   • {label}: {state}{detail}")

        translation_status = aws_translator.config_status()
        provider_labels = {
            "aws": "AWS Translate",
            "google": "Google Cloud Translation API",
            "libretranslate": "LibreTranslate",
            "offline": "Offline / passthrough",
        }
        lines.extend([
            "",
            "ตัวแปลภาษา (เลือกใช้ทีละเจ้า):",
            f"   • ที่เลือก: {provider_labels[translation_status['provider']]}",
            "   • เลือกได้: aws | google | libretranslate | offline",
            "   • หากเจ้าที่เลือกใช้ไม่ได้ จะคืนข้อความเดิมแบบ offline; ไม่ส่งต่อไป provider อื่น",
            "   • AWS Translate: "
            + ("credentials ตั้งแล้ว" if translation_status["aws_credentials_configured"] else "ยังไม่ตั้ง credentials"),
            "   • Google Cloud Translation: "
            + ("API key ตั้งแล้ว (ซ่อนค่า)" if translation_status["google_credentials_configured"] else "ยังไม่ตั้ง API key"),
            "   • LibreTranslate: "
            + ("URL ตั้งแล้ว" if translation_status["libretranslate_url_configured"] else "ยังไม่ตั้ง HTTPS URL")
            + ("; API key ตั้งแล้ว (ซ่อนค่า)" if translation_status["libretranslate_api_key_configured"]
               else "; API key อาจจำเป็นตาม instance — ถ้าถูกขอให้ตั้ง libretranslate-key"),
        ])

        lines.extend([
            "",
            "ลิงก์สร้าง key / วิธีตั้งค่า (provider ภายนอกจะรับเฉพาะข้อความที่สั่งแปล):",
            "   • AWS Translate: " + aws_translator.PROVIDER_SETUP_HINTS["aws"],
            "   • Google Translate: " + aws_translator.PROVIDER_SETUP_HINTS["google"],
            "   • LibreTranslate: " + aws_translator.PROVIDER_SETUP_HINTS["libretranslate"],
            "   • Google Search: API key " + aws_translator.GOOGLE_API_KEYS_GUIDE_URL
            + "; เปิด Custom Search JSON API " + aws_translator.GOOGLE_SEARCH_API_ENABLE_URL,
            "     สร้าง CSE ID: " + aws_translator.GOOGLE_PSE_CONSOLE_URL,
            "   • Supabase: สร้าง project/key ที่ " + aws_translator.SUPABASE_PROJECTS_URL
            + " ; คู่มือ key " + aws_translator.SUPABASE_API_KEYS_GUIDE_URL
            + "; ใช้ publishable key ไม่ใช้ service_role; /คลาวด์ ตั้งค่า สร้าง device token ให้",
            "   • AI Horde public-ai ไม่ต้องสร้าง API key; ใช้ /ตั้งค่า เปิด public-ai หลังอ่าน privacy ใน README",
            "   • Gemini T2T ต้องมี GEMINI_API_KEY; ตั้งแบบซ่อนด้วย /ตั้งค่า ตั้ง gemini-key; ไม่ใช้ Google Search/Translate key แทน",
            "     Gemini รับคำสั่ง/context ที่คัดแล้วและประวัติ T2T รอบก่อน; Horde รับ prompt ที่เตรียมแล้วกับ context ปัจจุบันชุดเดียวกัน",
            "     /t2t เป็นคำสั่งแยก, /t2t feedback/replay ไม่เรียก Horde; สร้าง key: " + gemini_t2t.API_KEY_URL,
        ])

        lines.extend(["", "คีย์/ค่าการเชื่อมต่อ:"])
        value_order = (
            "GEMINI_API_KEY", "GOOGLE_TTS_API_KEY", "GOOGLE_API_KEY", "GOOGLE_CSE_ID", "GOOGLE_TRANSLATE_API_KEY",
            "AI_AGAIN_WEBSCAN_ALLOWLIST", "AI_AGAIN_LIBRETRANSLATE_URL", "AI_AGAIN_LIBRETRANSLATE_API_KEY",
            "AI_AGAIN_SUPABASE_URL", "AI_AGAIN_SUPABASE_KEY", "AI_AGAIN_DEVICE_ID",
            "AI_AGAIN_DEVICE_TOKEN", "AI_AGAIN_WHISPER_BIN", "AI_AGAIN_WHISPER_MODEL",
            "AI_AGAIN_MOTOZMO_SERVER", "AI_AGAIN_MOTOZMO_NODE", "AI_AGAIN_OSIRIS_URL",
        )
        for key in value_order:
            configured = user_settings.is_set(key)
            if user_settings.is_secret(key):
                state = "ตั้งแล้ว (ซ่อนค่า)" if configured else "ยังไม่ตั้ง"
            elif key == "AI_AGAIN_OSIRIS_URL" and not configured:
                state = "ไม่ได้ override (ใช้ค่าเริ่มต้น)"
            elif key == "AI_AGAIN_WEBSCAN_ALLOWLIST":
                _, scan_config = self._website_scan_config()
                if scan_config["status"] == "invalid_settings":
                    state = "allowlist/settings.local อ่านไม่ได้หรือรูปแบบไม่ถูกต้อง"
                elif scan_config["allowlist_count"]:
                    state = f"ตั้งแล้ว ({scan_config['allowlist_count']} exact hosts)"
                else:
                    state = "ยังไม่ตั้ง"
            else:
                state = "ตั้งแล้ว" if configured else "ยังไม่ตั้ง"
            lines.append(f"   • {_SETTINGS_LABELS[key]}: {state}")
        google_feedback = _google_setup_feedback().replace("\n", "\n      ")
        lines.append(f"   • Google Search: {google_feedback}")

        lines.extend([
            "",
            "คำสั่ง (เลือกชื่อเดียว; ไม่ต้องพิมพ์เครื่องหมาย < > หรือ |):",
            "   /ตั้งค่า เปิด <wiki|google|deep-search|motozmo|public-ai|image|google-tts|webscan>",
            "   /ตั้งค่า ปิด <ชื่อแหล่ง>",
            "   ตัวอย่าง: /ตั้งค่า เปิด google  หรือ  /ตั้งค่า เปิด public-ai",
            "   เปิดทีละแหล่ง; ไม่มีคำสั่งเปิดหมด เพื่อไม่เปิดบริการภายนอกโดยไม่ตั้งใจ",
            "   /ตั้งค่า แปล <aws|google|libretranslate|offline> — เลือก provider แปลภาษา; ใช้ตัวที่เลือกเท่านั้น",
            "   หาก provider ที่เลือกใช้ไม่ได้ จะคืนข้อความเดิมแบบ offline; ไม่มีการส่งต่อไปบริการอื่น",
            "   /ตั้งค่า ตั้ง <ชื่อค่า> (ค่าจะถูกถามแบบซ่อน; aliases ที่รองรับ):",
            "      gemini-key, google-tts-key, google-key, google-cse-id, google-translate-key, libretranslate-url, libretranslate-key",
            "      supabase-url, supabase-key, device-id, device-token, whisper-bin, whisper-model,",
            "      motozmo-server, motozmo-node, osiris-url, webscan-allowlist",
            "   webscan-allowlist รับ hostname แบบ exact match คั่นด้วย comma; ต้องเป็นเว็บที่พี่เป็นเจ้าของ/ได้รับอนุญาต",
            "   /ตั้งค่า ล้าง <ชื่อค่า>  — ลบเฉพาะค่าที่บันทึกในเครื่อง",
            "การตั้ง key ใช้ prompt ที่ซ่อนการพิมพ์; ห้ามใส่ค่าต่อท้ายคำสั่งหรือส่ง key ในแชต",
            "ค่าใน environment ของ shell มีสิทธิ์เหนือค่าที่บันทึกไว้เมื่อเริ่มโปรแกรมใหม่",
        ])
        return "\n".join(lines), False

    def _set_translation_provider(self, value: str) -> tuple[str, bool]:
        token = _settings_token(value)
        aliases = {
            "aws": "aws",
            "aws-translate": "aws",
            "google": "google",
            "google-cloud": "google",
            "google-translate": "google",
            "libre": "libretranslate",
            "libretranslate": "libretranslate",
            "public": "libretranslate",
            "สาธารณะ": "libretranslate",
            "offline": "offline",
            "ออฟไลน์": "offline",
        }
        provider = aliases.get(token)
        if provider is None:
            return "เลือกได้เฉพาะ aws, google, libretranslate หรือ offline ตามเมนู /ตั้งค่า ครับ", False
        try:
            user_settings.set_value(
                "AI_AGAIN_TRANSLATOR_PROVIDER",
                provider,
                C.MEMORY_DIR,
            )
        except user_settings.SettingsError as exc:
            return self._settings_error(exc), False
        self.settings_load_error = ""
        provider_labels = {
            "aws": "AWS Translate",
            "google": "Google Cloud Translation API",
            "libretranslate": "LibreTranslate",
            "offline": "Offline / passthrough",
        }
        message = f"บันทึกตัวแปลภาษาเป็น {provider_labels[provider]} แล้วครับ"
        if provider in {"aws", "google", "libretranslate"}:
            message += (
                "\nข้อความที่สั่งแปลจะถูกส่งไปยัง provider ที่เลือกเท่านั้น; "
                "ไม่มีการส่งต่อไปเจ้าอื่นเมื่อใช้ไม่ได้"
            )
        status = aws_translator.config_status()
        if provider == "aws" and not status["aws_credentials_configured"]:
            message += "\n" + aws_translator.PROVIDER_MISSING_WARNINGS["aws"]
        elif provider == "google" and not status["google_credentials_configured"]:
            message += "\n" + aws_translator.PROVIDER_MISSING_WARNINGS["google"]
        elif provider == "libretranslate" and not status["libretranslate_url_configured"]:
            message += "\n" + aws_translator.PROVIDER_MISSING_WARNINGS["libretranslate"]
        elif provider == "libretranslate" and not status["libretranslate_api_key_configured"]:
            message += (
                "\nAPI key ไม่จำเป็นทุก instance; หาก server ขอ key ให้ขอจาก operator "
                "แล้วตั้ง /ตั้งค่า ตั้ง libretranslate-key. คู่มือ: "
                f"{aws_translator.LIBRETRANSLATE_DOCS_URL}"
            )
        elif provider == "offline":
            message += "\nไม่มีข้อความส่งออกไปยังบริการแปลภาษา"
        return message, False

    def _settings_error(self, exc: user_settings.SettingsError) -> str:
        messages = {
            "invalid_value": "รูปแบบค่าไม่ถูกต้อง; ตรวจ URL/ความยาว แล้วลองใหม่ครับ (ค่าที่พิมพ์ไม่ถูกแสดง)",
            "invalid_settings": "ไฟล์ settings.local อ่านไม่ได้หรือมีรูปแบบไม่ถูกต้อง; ยังไม่ได้บันทึกค่า",
            "unknown_key": "ไม่รู้จักชื่อนี้ ดูรายการที่รองรับด้วย /ตั้งค่า ครับ",
            "settings_io": "บันทึก settings.local ไม่สำเร็จ; ตรวจสิทธิ์เขียนในโฟลเดอร์ memory",
        }
        return messages.get(exc.code, "จัดการการตั้งค่าไม่สำเร็จครับ")

    def _settings_toggle_key(self, value: str) -> str | None:
        token = _settings_token(value)
        aliases = {_settings_token(key): key for key in user_settings.TOGGLE_DEFAULTS}
        return _SETTINGS_TOGGLES.get(token) or aliases.get(token)

    def _settings_value_key(self, value: str) -> str | None:
        return _SETTINGS_VALUES.get(_settings_token(value))

    def _set_settings_toggle(self, key: str, enabled: bool) -> tuple[str, bool]:
        try:
            user_settings.set_value(key, "1" if enabled else "0", C.MEMORY_DIR)
        except user_settings.SettingsError as exc:
            return self._settings_error(exc), False
        self.settings_load_error = ""
        self._refresh_online_settings(key)
        if key == "AI_AGAIN_MOTOZMO" and not enabled:
            motozmo.close()
        state = "เปิด" if enabled else "ปิด"
        message = f"บันทึกแล้ว: {_SETTINGS_TOGGLE_LABELS[key]} {state} ครับ"
        if enabled and key == "AI_AGAIN_PUBLIC_AI":
            message += "\n⚠️ DuckDuckGo/Bing/Google/Wikipedia ได้รับเฉพาะข้อความที่พี่พิมพ์ในรอบนี้; RCMB ไม่เติมข้อความจากประวัติลงคำค้น. เฉพาะ AI Horde อาจได้รับ excerpts จากประวัติ follow-up ที่ผ่าน privacy filter สูงสุด 4 ข้อความ (ไม่ส่ง transcript เต็ม) และ title/snippets ที่จำกัดเพื่อวิเคราะห์"
            message += "\nคำสั่ง /osiris ส่งเฉพาะข้อมูลไทย/งานช่างที่กรองแล้ว; raw payload ไม่ส่ง. อย่าเปิดหากไม่ยอมรับ privacy ของ AI Horde"
            message += "\nAI Horde เป็นสวิตช์แยกจาก Google Search; Google ใช้เป็น fallback เมื่อ keyless search ไม่มีผลและเปิด Google ไว้; คำตอบยังต้องตรวจต้นทาง"
        elif enabled and key == "AI_AGAIN_GOOGLE_SEARCH":
            message += "\n" + _google_setup_feedback()
        elif enabled and key == "AI_AGAIN_PUBLIC_IMAGE":
            message += "\n⚠️ prompt ภาพถูกส่งไปบริการภาพภายนอก; อย่าใช้ prompt ที่มีข้อมูลลับ"
        elif enabled and key == "AI_AGAIN_GOOGLE_TTS":
            message += (
                "\n⚠️ คำสั่ง /พูด จะส่งเฉพาะข้อความนั้นไป Google Cloud Text-to-Speech; "
                "ตรวจ billing/quota ก่อนและอย่าส่งข้อมูลลับ. เปิด API: "
                f"{text_to_audio.API_ENABLE_URL}"
            )
            if not user_settings.is_set(text_to_audio.API_KEY_ENV):
                message += "\nยังไม่ได้ตั้ง API key แยก; ใช้ /ตั้งค่า ตั้ง google-tts-key ใน terminal ที่ซ่อนการพิมพ์ได้"
        elif enabled and key == "AI_AGAIN_WEBSITE_SCAN":
            message += (
                "\n⚠️ สแกนได้เฉพาะเว็บไซต์ที่พี่เป็นเจ้าของ/ได้รับอนุญาตและอยู่ใน exact allowlist. "
                "Nmap จำกัด TCP connect top 100; ไม่มี scripts/UDP/OS/vulnerability scan และไม่รับ flags อิสระ"
            )
            if not self._website_scan_config()[1]["allowlist_configured"]:
                message += "\nยังไม่ได้ตั้ง allowlist; ใช้ /ตั้งค่า ตั้ง webscan-allowlist ก่อนสแกน"
        elif enabled and key == "AI_AGAIN_MOTOZMO":
            message += "\nต้องติดตั้ง Node.js 20+/แพ็กเกจ MCP ในเครื่องก่อน; ระบบยังจำกัดไว้เฉพาะคำถามซ่อม/บำรุง"
        return message, False

    def _prompt_settings_value(self, key: str) -> tuple[str, bool]:
        if not getattr(sys.stdin, "isatty", lambda: False)():
            return (
                "รับค่าได้เฉพาะใน terminal แบบโต้ตอบ เพื่อซ่อนการพิมพ์ครับ; "
                "เปิด `python main.py` แล้วใช้ /ตั้งค่า ตั้ง "
                + _settings_token(key).replace("-", "_")
                + " (ห้ามใส่ key ใน command line)",
                False,
            )
        prompt = f"{_SETTINGS_LABELS[key]} (พิมพ์แบบซ่อน; Enter เพื่อยกเลิก): "
        try:
            with warnings.catch_warnings():
                # Treat getpass's echo-enabled fallback as a hard failure; never read a key visibly.
                warnings.simplefilter("error", getpass.GetPassWarning)
                value = getpass.getpass(prompt)
        except getpass.GetPassWarning:
            return "terminal นี้ซ่อนการพิมพ์ไม่ได้; ไม่ได้บันทึกค่า ลองใช้ terminal ปกติครับ", False
        except (EOFError, OSError, KeyboardInterrupt):
            return "ยกเลิกการตั้งค่าแล้วครับ; ไม่ได้บันทึกค่า", False
        if not value.strip():
            return "ยกเลิกการตั้งค่าแล้วครับ; ไม่ได้บันทึกค่า", False
        try:
            user_settings.set_value(key, value, C.MEMORY_DIR)
        except user_settings.SettingsError as exc:
            if key == "AI_AGAIN_WEBSCAN_ALLOWLIST" and exc.code == "invalid_value":
                return (
                    "allowlist ต้องเป็น DNS hostname แบบ exact 1–20 รายการคั่นด้วย comma; "
                    "ไม่รับ URL, path, IP หรือ wildcard และไม่ได้แสดงค่าที่ป้อนครับ",
                    False,
                )
            return self._settings_error(exc), False
        self.settings_load_error = ""
        if key in {"AI_AGAIN_MOTOZMO_SERVER", "AI_AGAIN_MOTOZMO_NODE"}:
            motozmo.close()
        message = f"บันทึก {_SETTINGS_LABELS[key]} แล้วครับ (จะไม่แสดงค่าจริง)"
        if key == "GEMINI_API_KEY":
            message += (
                "\nGemini T2T จะเรียกเมื่อใช้ /t2t เท่านั้น; อย่า commit key ลง Git. "
                f"สร้าง/จัดการ key ได้ที่ {gemini_t2t.API_KEY_URL}"
            )
        if key == text_to_audio.API_KEY_ENV:
            message += (
                "\nคีย์นี้ใช้เฉพาะ Google Cloud Text-to-Speech ไม่ใช่ Gemini/Search key; "
                f"เปิด API/จัดการ credentials ที่ {text_to_audio.API_ENABLE_URL} และ "
                f"{text_to_audio.API_KEY_URL}. ตรวจ billing และจำกัด key ให้ใช้ TTS API เท่านั้น"
            )
        if key in {google_search.API_KEY_ENV, google_search.ENGINE_ID_ENV}:
            message += "\n" + _google_setup_feedback()
        if key == "GOOGLE_TRANSLATE_API_KEY":
            message += (
                "\nเปิด API/สร้างหรือจำกัด key ได้ที่ "
                f"{aws_translator.GOOGLE_TRANSLATE_ENABLE_URL} และ "
                f"{aws_translator.GOOGLE_API_KEYS_GUIDE_URL}; "
                "ตรวจ billing แล้วเลือก /ตั้งค่า แปล google. ค่าจริงไม่ถูกแสดง"
            )
        elif key == "AI_AGAIN_LIBRETRANSLATE_URL":
            message += (
                "\nเลือก instance ที่เชื่อถือได้และดู API docs: "
                f"{aws_translator.LIBRETRANSLATE_DOCS_URL}; "
                "หากต้องใช้ API key ให้ขอจาก operator แล้วตั้ง /ตั้งค่า ตั้ง libretranslate-key"
            )
        elif key == "AI_AGAIN_LIBRETRANSLATE_API_KEY":
            message += (
                "\nใช้ key ของ LibreTranslate instance ที่ตั้ง URL ไว้เท่านั้น; "
                f"คู่มือ: {aws_translator.LIBRETRANSLATE_DOCS_URL}; ค่าจริงไม่ถูกแสดง"
            )
        if key in {"AI_AGAIN_SUPABASE_URL", "AI_AGAIN_SUPABASE_KEY"}:
            message += (
                "\nสร้าง project/ดู publishable key ที่ "
                f"{aws_translator.SUPABASE_PROJECTS_URL}; คู่มือ key: "
                f"{aws_translator.SUPABASE_API_KEYS_GUIDE_URL}; ใช้ publishable key ไม่ใช้ service_role"
            )
        elif key == "AI_AGAIN_DEVICE_TOKEN":
            message += "\nแนะนำให้ใช้ /คลาวด์ ตั้งค่า เพื่อสร้าง token ใหม่และ SQL hash ที่ตรงกัน"
        if key == "AI_AGAIN_OSIRIS_URL":
            message += "\nค่า URL จะมีผลกับ OSIRIS snapshot เมื่อเริ่ม session ใหม่ครับ"
        return message, False

    def _clear_settings_value(self, key: str) -> tuple[str, bool]:
        try:
            removed = user_settings.clear_value(key, C.MEMORY_DIR)
        except user_settings.SettingsError as exc:
            return self._settings_error(exc), False
        self.settings_load_error = ""
        if key in {"AI_AGAIN_MOTOZMO_SERVER", "AI_AGAIN_MOTOZMO_NODE"}:
            motozmo.close()
        if not removed:
            message = f"ไม่มีค่า local ของ {_SETTINGS_LABELS[key]} ให้ลบ; ค่า environment เดิมไม่ได้เปลี่ยนครับ"
        else:
            message = f"ลบค่า local ของ {_SETTINGS_LABELS[key]} แล้วครับ (ค่า environment ของ shell เดิมยังมีสิทธิ์เหนือกว่า)"
        if key in {google_search.API_KEY_ENV, google_search.ENGINE_ID_ENV}:
            message += "\n" + _google_setup_feedback()
        if key == "GOOGLE_TRANSLATE_API_KEY":
            message += (
                "\nหากยังต้องการใช้ Google Translate ให้เปิด API/สร้าง key ที่ "
                f"{aws_translator.GOOGLE_TRANSLATE_ENABLE_URL} และ "
                f"{aws_translator.GOOGLE_API_KEYS_GUIDE_URL}; "
                "ตั้งด้วย /ตั้งค่า ตั้ง google-translate-key"
            )
        elif key in {"AI_AGAIN_LIBRETRANSLATE_URL", "AI_AGAIN_LIBRETRANSLATE_API_KEY"}:
            message += (
                "\nตรวจคู่มือ instance ที่เชื่อถือได้: "
                f"{aws_translator.LIBRETRANSLATE_DOCS_URL}; "
                "หาก URL/key ไม่ครบ การแปลจะคืนข้อความเดิมแบบ offline"
            )
        if key in {"AI_AGAIN_SUPABASE_URL", "AI_AGAIN_SUPABASE_KEY"}:
            message += (
                "\nสร้าง project/ดู publishable key ที่ "
                f"{aws_translator.SUPABASE_PROJECTS_URL}; คู่มือ key: "
                f"{aws_translator.SUPABASE_API_KEYS_GUIDE_URL}; ใช้ publishable key ไม่ใช้ service_role"
            )
        elif key == "AI_AGAIN_DEVICE_TOKEN":
            message += "\nใช้ /คลาวด์ ตั้งค่า เพื่อสร้าง token ใหม่และ SQL hash ที่ตรงกัน"
        if key == "AI_AGAIN_OSIRIS_URL":
            message += "\nค่า URL จะมีผลกับ OSIRIS snapshot เมื่อเริ่ม session ใหม่ครับ"
        return message, False

    def cmd_settings(self, arg: str = "") -> tuple[str, bool]:
        """Show source settings or edit an allowlisted setting through a hidden prompt."""
        text = str(arg or "").strip()
        if not text:
            return self._settings_menu()
        action, separator, rest = text.partition(" ")
        action_key = _settings_token(action)
        rest = rest.strip() if separator else ""
        if action_key in {"status", "show", "list", "menu", "help", "สถานะ", "ดู", "รายการ", "ช่วยเหลือ"}:
            return self._settings_menu()
        if action_key in {"แปล", "translate", "translator", "provider", "ตัวแปล"}:
            if not rest:
                return self._settings_menu()
            return self._set_translation_provider(rest)

        if action_key in {"เปิด", "enable", "on", "เปิดใช้"}:
            key = self._settings_toggle_key(rest)
            if not key:
                return "เลือกชื่อแหล่งเดียว เช่น /ตั้งค่า เปิด google หรือ /ตั้งค่า เปิด public-ai ครับ (ไม่ต้องพิมพ์ < > หรือ | และไม่มีคำสั่งเปิดหมด)", False
            return self._set_settings_toggle(key, True)
        if action_key in {"ปิด", "disable", "off", "ปิดใช้"}:
            key = self._settings_toggle_key(rest)
            if not key:
                return "เลือกชื่อแหล่งเดียวที่จะปิด เช่น /ตั้งค่า ปิด google ครับ (ไม่ต้องพิมพ์ < > หรือ |)", False
            return self._set_settings_toggle(key, False)
        if action_key in {"ตั้ง", "set", "configure", "config"}:
            key = self._settings_value_key(rest)
            if not key:
                return "ระบุชื่อ setting เท่านั้น; ค่าจะถูกถามแบบซ่อน เช่น /ตั้งค่า ตั้ง google-key ครับ", False
            return self._prompt_settings_value(key)
        if action_key in {"ล้าง", "ลบ", "clear", "unset", "remove"}:
            key = self._settings_value_key(rest)
            if not key:
                return "ระบุชื่อค่า เช่น /ตั้งค่า ล้าง google-key ครับ", False
            return self._clear_settings_value(key)

        # Also accept `/ตั้งค่า motozmo เปิด` and the reverse `... ปิด` form.
        key = self._settings_toggle_key(action)
        state = _settings_token(rest)
        if key and state in {"เปิด", "on", "enable", "เปิดใช้", "ปิด", "off", "disable", "ปิดใช้"}:
            return self._set_settings_toggle(key, state in {"เปิด", "on", "enable", "เปิดใช้"})
        return "พิมพ์ /ตั้งค่า เพื่อดูเมนู หรือใช้ เปิด/ปิด/ตั้ง/ล้าง ตามตัวอย่างครับ", False

    def cmd_t2t(self, arg: str = "") -> tuple[str, bool]:
        """Explicit Gemini T2T route; AI Horde remains the only answer provider."""
        text = str(arg or "").strip()
        if not text:
            return (
                "ใช้ /t2t [คำสั่ง] เพื่อให้ Gemini จัดพรอมต์แล้วส่ง AI Horde ตอบ "
                "หรือ /t2t simulate [คำสั่ง] เพื่อทดสอบพรอมต์โดยยังไม่เรียก Horde\n"
                "รายงานผลรอบก่อนด้วย /t2t feedback [ผลที่เกิดขึ้นจริง]",
                False,
            )

        action, separator, rest = text.partition(" ")
        action_key = action.casefold().strip()
        if action_key in {"feedback", "outcome", "ผลลัพธ์", "feedback:"}:
            feedback = rest.strip() if separator else ""
            if not feedback:
                return "รูปแบบ: /t2t feedback [ผลที่เกิดขึ้นจริง] — บันทึกในเครื่องเพื่อให้ Gemini ทบทวนรอบถัดไป; ยังไม่เรียก Horde", False
            result = t2t_workflow.record_outcome_feedback(feedback)
            if result["status"] == "saved":
                return "บันทึกผลที่รายงานไว้ในเครื่องแล้วครับ; Gemini จะนำไปทบทวนกับคำสั่ง T2T รอบถัดไป (ยังไม่ได้เรียก AI Horde)", False
            if result["status"] == "no_previous_turn":
                return "ยังไม่มีรอบ T2T ก่อนหน้าให้ผูกผลลัพธ์ครับ; ยังไม่ได้บันทึกอะไร", False
            if result["status"] == "invalid_feedback":
                return "ข้อความผลลัพธ์ว่างหรือยาวเกินกำหนด; ยังไม่ได้บันทึกอะไร", False
            return "บันทึก feedback ในเครื่องไม่สำเร็จ; ยังไม่ได้เรียก AI Horde", False

        if action_key in {"replay", "ทวน", "ตรวจซ้ำ"}:
            if separator and rest.strip():
                return "รูปแบบ: /t2t replay — ตรวจประวัติ T2T ล่าสุดในเครื่องเท่านั้น; ไม่ส่งคำสั่งซ้ำไป Gemini หรือ AI Horde", False
            result = t2t_workflow.replay_latest()
            if result.get("status") == "replayed":
                return (
                    "🔁 ตรวจซ้ำประวัติ T2T ในเครื่องผ่าน — "
                    f"prompt version {result.get('prompt_version')}; "
                    f"prompt {result.get('prompt_chars', 0)} ตัวอักษร; "
                    f"คำตอบ Horde เดิม {result.get('answer_chars', 0)} ตัวอักษร; "
                    f"มี feedback: {'มี' if result.get('feedback_recorded') else 'ไม่มี'}. "
                    "ไม่ได้เรียก Gemini/AI Horde และไม่แก้คำตอบเดิม",
                    False,
                )
            if result.get("status") == "no_previous_turn":
                return "ยังไม่มีประวัติ T2T ในเครื่องให้ตรวจซ้ำครับ; ไม่ได้เรียกผู้ให้บริการ", False
            return "อ่าน/ตรวจประวัติ T2T ในเครื่องไม่สำเร็จ; ไม่ได้เรียกผู้ให้บริการ", False

        simulate_only = False
        if action_key in {"simulate", "จำลอง", "dry-run", "dryrun"}:
            text = rest.strip() if separator else ""
            simulate_only = True
            if not text:
                return (
                    "รูปแบบ: /t2t simulate [คำสั่ง] — online จะให้ Gemini เตรียม prompt แต่ไม่เรียก Horde; "
                    "--offline จะตรวจขนาด locally จากข้อความเดิมโดยไม่เรียก Gemini/Horde",
                    False,
                )
            if self.offline_mode:
                result = t2t_workflow.simulate_locally(text, self.db)
                if result.get("status") == "local_simulated":
                    return (
                        "🧪 Offline local preflight ผ่านจากข้อความเดิม — "
                        f"{result.get('prompt_chars', 0)} ตัวอักษร; "
                        f"บริบทที่ตรงคำสั่ง {result.get('context_records', 0)} รายการ. "
                        "ไม่เรียก Gemini/AI Horde และไม่สร้างคำตอบ",
                        False,
                    )
                return "Offline preflight ไม่ผ่านหรือรูปแบบคำสั่งไม่ถูกต้อง; ไม่มีผู้ให้บริการถูกเรียก", False

        result = t2t_workflow.run_t2t(
            text,
            self.db,
            allow_network=not self.offline_mode,
            allow_horde=self.online_public_ai,
            simulate_only=simulate_only,
        )
        status = str(result.get("status", "unavailable"))
        if status == "found":
            horde_result = {
                "status": "found",
                "answer": result.get("answer", ""),
                "model": result.get("horde_model", ""),
            }
            answer = public_ai.format_result(horde_result)
            if result.get("store_status") == "failed":
                answer += "\n\n⚠️ คำตอบ Horde นี้ส่งแล้ว แต่ประวัติ T2T ในเครื่องบันทึกไม่สำเร็จ; feedback/replay รอบนี้อาจใช้ไม่ได้"
            return answer, False
        if status == "simulated":
            model = result.get("gemini_model") or gemini_t2t.DEFAULT_MODEL
            return (
                "🧪 T2T preflight ผ่าน — พรอมต์ถูกเตรียมและตรวจขนาดแล้ว; "
                f"Gemini: {model}; พรอมต์ {result.get('prompt_chars', 0)} ตัวอักษร; "
                f"บริบทที่ตรงคำสั่ง {result.get('context_records', 0)} รายการ. "
                "ยังไม่เรียก AI Horde และไม่แสดงพรอมต์ภายใน",
                False,
            )
        messages = {
            "offline": "โหมด --offline ปิดการเรียก Gemini/AI Horde; ไม่ได้ส่งคำสั่งออกไป",
            "horde_disabled": "ยังไม่ได้เปิด AI Horde สำหรับโหมด T2T; ใช้ /ตั้งค่า เปิด public-ai หลังอ่าน privacy ก่อน",
            "missing_key": "ยังไม่ได้ตั้ง GEMINI_API_KEY; ใช้ /ตั้งค่า ตั้ง gemini-key ใน terminal ที่ซ่อนการพิมพ์ได้",
            "gemini_missing_key": "ยังไม่ได้ตั้ง GEMINI_API_KEY; ใช้ /ตั้งค่า ตั้ง gemini-key ใน terminal ที่ซ่อนการพิมพ์ได้",
            "gemini_invalid_credentials": "Gemini ปฏิเสธ API key; ตรวจ/เปลี่ยนคีย์ใน /ตั้งค่า โดยไม่ส่งคีย์ในแชต",
            "gemini_rate_limited": "Gemini จำกัดคำขอชั่วคราว; ยังไม่ได้ส่งงานไป AI Horde",
            "gemini_busy": "Gemini ยังไม่พร้อม; ยังไม่ได้ส่งงานไป AI Horde",
            "gemini_model_unavailable": "Gemini Flash-Lite model ที่ตั้งไว้ใช้ไม่ได้หรือไม่อยู่ในรายการที่คีย์นี้เข้าถึงได้",
            "gemini_input_too_large": "คำสั่ง/บริบท/ผลรอบก่อนยาวเกินกำหนดสำหรับการเตรียมพรอมต์; ยังไม่ได้เรียก AI Horde",
            "gemini_incomplete_response": "Gemini ส่ง interaction ที่ยังไม่สมบูรณ์; ยังไม่ได้ส่งงานไป AI Horde",
            "request_too_large": "คำสั่ง T2T ยาวเกินกำหนด; ยังไม่ได้เรียกผู้ให้บริการ",
            "gemini_prompt_too_large": "พรอมต์ที่ Gemini สร้างยาวเกินกำหนด; ยังไม่ได้เรียก AI Horde",
            "prompt_too_large": "พรอมต์ยาวเกินกำหนด; ยังไม่ได้เรียก AI Horde",
            "context_too_large": "บริบทที่คัดแล้วเกินขนาดที่กำหนด; ไม่ได้ส่งคำสั่งไป AI Horde",
            "invalid_request": "คำสั่ง T2T ว่างหรือรูปแบบไม่ถูกต้อง; ยังไม่ได้เรียกผู้ให้บริการ",
            "no_models": "AI Horde ไม่มี model ที่พร้อมใช้งานในครั้งนี้",
            "rate_limited": "AI Horde จำกัดคำขอชั่วคราว",
            "busy": "AI Horde มีคิวสูงในตอนนี้",
            "service_restricted": "AI Horde ปฏิเสธ anonymous request ในตอนนี้",
            "gemini_unavailable": "เรียก Gemini ไม่สำเร็จ; ยังไม่ได้ส่งคำสั่งไป AI Horde",
            "unavailable": "เรียกบริการออนไลน์ไม่สำเร็จ; ยังไม่ได้ส่งคำสั่งไป AI Horde",
            "store_failed": "AI Horde ตอบแล้ว แต่บันทึกประวัติ T2T ในเครื่องไม่สำเร็จ",
        }
        if status.startswith("store_"):
            return "Gemini เตรียมพรอมต์ไม่สำเร็จใน local history; ยังไม่ได้ส่งงานไป AI Horde", False
        return messages.get(status, "โหมด T2T ทำงานไม่สำเร็จ; ไม่มีคำตอบจาก Gemini ถูกส่งให้ผู้ใช้ และจะไม่ fallback ไปแชตปกติ"), False

    def cmd_ai_tools(self, arg: str = "") -> tuple[str, bool]:
        """Explicitly list PublicAI model IDs; sends no user prompt or RCMB memory."""
        action = str(arg or "models").strip().casefold()
        if action not in {"", "models", "model", "list", "รายการ", "โมเดล"}:
            return "รูปแบบ: /ai-tools models — ดึงรายชื่อ model จาก PublicAI เท่านั้นครับ", False
        result = ai_tools_cli.list_models()
        return ai_tools_cli.format_result(result), False

    def cmd_translate(self, arg: str = "") -> tuple[str, bool]:
        """Translate with topic-aware approved cache before the selected provider."""
        topic, text, parse_error = _extract_translation_topic(str(arg or ""), default=None)
        if parse_error:
            return "รูปแบบ: /translate [--topic หัวข้อ] ข้อความไทยหรืออังกฤษ ครับ", False
        if not text:
            return "รูปแบบ: /translate [--topic หัวข้อ] ข้อความไทยหรืออังกฤษ ครับ", False
        source = aws_translator.detect_language(text)
        if source not in {"th", "en"}:
            return "ตรวจภาษาไม่สำเร็จ — ระบุข้อความไทยหรืออังกฤษที่ต้องการแปลครับ", False
        result = (
            agent_translator.user_to_model_result(text, topic=topic)
            if source == "th"
            else agent_translator.model_to_user_result(text, topic=topic)
        )
        reply = f"คำแปล: {aws_translator._safe_terminal_text(result['text'])}"
        if result.get("pivot"):
            reply += (
                f"\n(topic={aws_translator._safe_terminal_text(str(result.get('topic', 'general')))}, "
                f"pivot={aws_translator._safe_terminal_text(str(result['pivot']))})"
            )
        if result.get("warning"):
            reply += f"\n{aws_translator._safe_terminal_text(result['warning'])}"
        return reply, False

    def cmd_translate_fix(self, arg: str = "") -> tuple[str, bool]:
        """Store a user's correction as an approved pair under the requested topic."""
        topic, pair_text, parse_error = _extract_translation_topic(str(arg or ""), default="general")
        if parse_error or topic is None:
            return "รูปแบบ: /translate-fix [--topic หัวข้อ] ข้อความไทย = English translation ครับ", False
        thai, separator, english = pair_text.partition("=")
        if not separator:
            return "รูปแบบ: /translate-fix [--topic หัวข้อ] ข้อความไทย = English translation ครับ", False
        try:
            saved = translation_store.save(thai, english, topic, "manual", 100)
        except translation_store.TranslationStoreError as exc:
            return f"บันทึกคำแปลไม่สำเร็จ ({exc}) ครับ", False
        return (
            "รับคำแปลที่พี่แก้แล้วครับ — "
            f"{aws_translator._safe_terminal_text(saved['th'])} = "
            f"{aws_translator._safe_terminal_text(saved['en'])} "
            f"(topic={aws_translator._safe_terminal_text(saved['topic'])}, "
            f"pivot={aws_translator._safe_terminal_text(saved['pivot'])}, "
            f"source=manual, score={saved['score']}, "
            f"approved={int(saved['score']) >= translation_store.PASS_SCORE})"
        ), False

    def cmd_translate_logs(self, arg: str = "") -> tuple[str, bool]:
        """Show the latest filter decisions or one date's raw daily LOG."""
        tokens = _split_paths(str(arg or "").strip()) if str(arg or "").strip() else []
        if tokens:
            if len(tokens) == 2 and tokens[0] == "--date":
                date = tokens[1]
            elif len(tokens) == 1 and tokens[0].startswith("--date="):
                date = tokens[0].split("=", 1)[1]
            else:
                return "รูปแบบ: /translate-logs [--date YYYY-MM-DD] ครับ", False
            try:
                raw = log_filter.read_daily_log(date)
            except log_filter.LogFilterError as exc:
                return f"อ่าน raw LOG ไม่สำเร็จ ({exc}) ครับ", False
            clock_context = aws_translator.format_log_clock_context(raw["date"])
            if raw["error"] == "log_missing":
                return f"{clock_context}\nไม่พบ raw LOG {raw['file']} ครับ", False
            lines = [
                clock_context,
                f"=== Raw LOG {raw['date']} UTC ({raw['total_lines']} แถว) ===",
            ]
            for line in raw["lines"]:
                safe_line = aws_translator._safe_terminal_text(line)
                if len(safe_line) > 4000:
                    safe_line = safe_line[:4000] + " … [ตัดทอนเพื่อแสดงผล]"
                lines.append(safe_line)
            if raw["truncated"]:
                lines.append(f"แสดง {len(raw['lines'])} จาก {raw['total_lines']} แถว")
            return "\n".join(lines), False
        try:
            rows = translation_db.get_recent_logs(20)
        except translation_db.TranslationDBError as exc:
            return f"อ่าน translation logs ไม่สำเร็จ ({exc}) ครับ", False
        clock_context = aws_translator.format_log_clock_context()
        if not rows:
            return f"{clock_context}\nยังไม่มี translation logs ครับ", False
        lines = [clock_context, "=== Translation logs ล่าสุด 20 รายการ ==="]
        for row in rows:
            lines.append(
                f"{aws_translator._safe_terminal_text(row['created_at'])} | "
                f"{aws_translator._safe_terminal_text(row['status'])} | "
                f"ไทย: {aws_translator._safe_terminal_text(row['th_text'])[:200]} | "
                f"AWS ดิบ: {aws_translator._safe_terminal_text(row['en_text_raw_from_aws'])[:200]} | "
                f"สุดท้าย: {aws_translator._safe_terminal_text(row['en_text_final'])[:200]}"
            )
        return "\n".join(lines), False

    def cmd_translate_filter(self, arg: str = "") -> tuple[str, bool]:
        """Filter a selected daily raw LOG into indexed topic shards."""
        tokens = _split_paths(str(arg or "").strip()) if str(arg or "").strip() else []
        date: str | None = None
        if tokens:
            if len(tokens) == 2 and tokens[0] == "--date":
                date = tokens[1]
            elif len(tokens) == 1 and tokens[0].startswith("--date="):
                date = tokens[0].split("=", 1)[1]
            else:
                return "รูปแบบ: /translate-filter [--date YYYY-MM-DD] ครับ", False
        try:
            result = log_filter.filter_daily_log(date, emit=False)
        except log_filter.LogFilterError as exc:
            return f"คัดกรอง raw LOG ไม่สำเร็จ ({exc}) ครับ", False
        return aws_translator.format_filter_summary(result), False

    def cmd_translate_stats(self, arg: str = "") -> tuple[str, bool]:
        """Show per-file capacity, cache hits, AWS savings and legacy archive stats."""
        if str(arg or "").strip():
            return "รูปแบบ: /translate-stats ครับ", False
        try:
            return aws_translator.format_translation_stats(), False
        except (translation_store.TranslationStoreError, log_filter.LogFilterError) as exc:
            return f"อ่านสถิติ translation cache/LOG ไม่สำเร็จ ({exc}) ครับ", False

    def cmd_session_start(self, arg: str = "") -> tuple[str, bool]:
        """Manually rescan old raw logs; keep any incomplete source file."""
        if str(arg or "").strip():
            return "รูปแบบ: /session-start ครับ", False
        result = session_startup.on_session_start(force=True, emit=False)
        message = result.get("message") or "ไม่มี LOG เก่าค้าง เริ่มงานได้เลย"
        return f"{aws_translator.format_log_clock_context()}\n{message}", False

    def cmd_model_assets(self, arg: str = "") -> tuple[str, bool]:
        """Inspect local model/image files or show the bundled MotorBoy search note."""
        text = str(arg or "").strip()
        if not text:
            return model_inventory.format_inventory(model_inventory.scan_model_assets()), False

        action, separator, rest = text.partition(" ")
        action = action.strip().casefold()
        rest = rest.strip() if separator else ""
        if action in {"scan", "สแกน", "ตรวจ"}:
            if not rest:
                return "รูปแบบ: /model-assets scan <path> — ตรวจไฟล์ในเครื่องเท่านั้นครับ", False
            path = rest
            if len(path) >= 2 and path[0] == path[-1] and path[0] in {"'", '"'}:
                path = path[1:-1]
            if not path.strip():
                return "ระบุ path ที่ต้องการสแกนให้ชัดเจนครับ", False
            result = model_inventory.scan_model_assets(path)
            return model_inventory.format_inventory(result), False

        if action in {"findings", "research", "ผลค้น", "บันทึก"} and not rest:
            note = model_inventory.load_research_notes()
            if note.get("status") != "ok":
                return "เปิดบันทึกผลค้น MotorBoy ที่รวมมากับโปรแกรมไม่ได้ครับ", False
            return (
                "📝 ผลค้น MotorBoy/RCMB (บันทึกแบบมีขอบเขต; ไม่ใช่การยืนยันว่าตรวจทุกแหล่ง)\n\n"
                + note["text"],
                False,
            )

        return (
            "รูปแบบ:\n"
            "   /model-assets                  สแกน path จาก AI_AGAIN_MODEL_ASSET_ROOT\n"
            "   /model-assets scan <path>      สแกนโฟลเดอร์ในเครื่องแบบ read-only\n"
            "   /model-assets findings         ดูผลค้น Drive/GitHub ที่บันทึกไว้\n"
            "ไม่ส่งไฟล์หรือคำถามไปบริการภายนอก และไม่บันทึกผลสแกนครับ",
            False,
        )

    def cmd_channels(self, arg: str = "") -> tuple[str, bool]:
        import future

        rows = future.channel_status()
        lines = ["📡 ช่องทางการเรียนรู้ของผมตอนนี้", ""]
        label = {
            "ready": "✅ พร้อม",
            "not_configured": "⏳ ยังไม่ได้ติดตั้ง/ตั้งค่า",
            "partial": "🟡 ต่อได้บางส่วน",
            "opt_in_required": "🔒 ปิดไว้ — ต้อง opt-in",
            "opted_in": "🟡 opt-in แล้ว; รอตรวจคิวตอนใช้งาน",
            "disabled_by_privacy_policy": "⛔ ปิดตามนโยบายข้อมูลลูกค้า",
        }
        for row in rows:
            detail = f" — {row['detail']}" if row.get("detail") else ""
            lines.append(f"   {label.get(row['status'], row['status'])}  —  {row['channel']}{detail}")
        google_status = google_search.config_status()
        if not google_status["enabled"]:
            lines.append("   ⏸️ ปิดอยู่ — Google Search (เปิดด้วย /ตั้งค่า เปิด google)")
        elif google_status["configured"] and google_status.get("deep_search_enabled", True):
            lines.append("   ✅ ตั้งค่าแล้ว — Google Search + อ่านข้อความหน้าเว็บผลค้นไม่เกิน 2 หน้า (ยังไม่ได้ทดสอบการเชื่อมต่อ API)")
        elif google_status["configured"]:
            lines.append("   ✅ ตั้งค่าแล้ว — Google Search snippets (ยังไม่ได้ทดสอบการเชื่อมต่อ API)")
        if not google_status["configured"]:
            feedback = _google_setup_feedback(google_status).replace("\n", "\n      ")
            lines.append(f"   ⏳ {feedback}")
        public_status = public_ai.config_status()
        if public_status["enabled"]:
            lines.append("   🟡 opt-in แล้ว — search engines ได้เฉพาะข้อความรอบนี้; AI Horde วิเคราะห์ snippets และ follow-up อาจได้ประวัติที่กรองแล้ว 4 ข้อความ")
        else:
            lines.append("   ⏸️ ปิดอยู่ — AI สาธารณะ (ค่าเริ่มต้น; ตั้ง AI_AGAIN_PUBLIC_AI=1 เพื่อ opt-in)")
        lines.append("   หมายเหตุ: public-ai คือ AI Horde ซึ่งแยกจาก Google Search และไม่ตั้ง Google API key/CSE ID")
        moto_status = motozmo.config_status()
        if moto_status["status"] == "ready":
            lines.append("   ✅ พร้อม — Motozmo motorcycle repair (local MCP; ใช้เฉพาะคำถามซ่อม/บำรุง)")
        elif moto_status["status"] == "opt_in_required":
            lines.append("   ⏸️ ปิดอยู่ — Motozmo motorcycle repair (ค่าเริ่มต้น; ตั้ง AI_AGAIN_MOTOZMO=1 หลังติดตั้ง)")
        else:
            lines.append(f"   ⏳ ยังไม่พร้อม — Motozmo motorcycle repair ({moto_status['detail']})")
        _, scan_config = self._website_scan_config()
        if not getattr(self, "online_website_scan", False):
            lines.append("   🔒 ปิดอยู่ — website scan (เปิดด้วย /ตั้งค่า เปิด webscan; ต้องสแกนเฉพาะเว็บที่ได้รับอนุญาต)")
        elif scan_config["status"] == "invalid_settings":
            lines.append("   ⚠️ website scan allowlist/settings.local อ่านไม่ได้หรือรูปแบบไม่ถูกต้อง; ตรวจ /ตั้งค่า")
        elif not scan_config["allowlist_configured"]:
            lines.append("   ⏳ ยังไม่ได้ตั้ง exact allowlist — /ตั้งค่า ตั้ง webscan-allowlist")
        else:
            lines.append(f"   🟡 website scan opt-in แล้ว; {scan_config['allowlist_count']} exact host(s); nmap/curl/wget ตรวจตอนเรียกใช้")
        lines.append("")
        lines.append("   ใช้ได้เลย: /สอน, /จำไว้ว่า, /เรียนรู้จากไฟล์, /แต่งเพลง (offline)")
        lines.append("   /เสียง ถอดไฟล์ในเครื่อง; /พูด สร้าง MP3 ผ่าน Google TTS ที่ต้อง opt-in แยก; /วาดรูป ต้อง opt-in แยก")
        lines.append("   /webscan <hostname> ใช้เฉพาะ exact allowlist ที่พี่มีสิทธิ์; TCP connect top 100 + HTTPS HEAD/spider, ไม่มี flags อิสระ")
        lines.append("   ตั้ง API keys/แหล่งข้อมูลได้ด้วย /ตั้งค่า; ค่าจริงจะไม่แสดงและห้ามส่ง key ในแชต")
        lines.append("   Motozmo ทำงานเป็น Node local MCP; คำค้นไม่ส่งไปเว็บ Motozmo และ excerpt จะไม่ถูกบันทึกเป็นคำสอน")
        lines.append("   Search engines ได้เฉพาะข้อความรอบปัจจุบัน — ไม่เติมประวัติลงคำค้น; follow-up history ส่งได้สูงสุด 4 ข้อความที่กรองแล้วให้ AI Horde เท่านั้น. /osiris ส่งเฉพาะข้อมูลไทย/งานช่างที่คัดแล้ว; อย่าส่งข้อมูลลับ")
        lines.append("   นโยบาย privacy ที่ตรวจพบยังไม่ระบุ retention ชัดเจนสำหรับ text/chat prompts; ดู README ก่อน opt-in")
        lines.append("   ภาพ anonymous อาจถูกแชร์เพื่อปรับปรุงชุดข้อมูลตาม API ของ Horde; อย่าส่ง prompt ลับ")
        return "\n".join(lines), False

    # ---------------- คำสั่ง: /ออก ----------------
    def cmd_exit(self, arg: str = "") -> tuple[str, bool]:
        self.save_all()
        return f"บันทึกทุกอย่างเรียบร้อยแล้วครับพี่ 🙏 แล้วเจอกันใหม่ครับ — {C.AI_NAME}", True

    # ===========================================================
    # งานที่ค้าง (pending): ยืนยัน/ตอบคำถามที่ AI ถามไว้
    # ===========================================================
    def _handle_pending_flow(self, text: str) -> str | None:
        """
        จัดการ "งานที่ค้าง" อย่างระวัง — ห้ามแย่งข้อความของพี่บอยไปผิดวัตถุประสงค์

        กติกา:
        - pending kind=update          → จบได้เมื่อพิมพ์คำยืนยัน/ยกเลิกเท่านั้น
        - pending kind=teach + awaiting_answer=True
              (พี่พิมพ์ "/สอน X =" แล้วยังไม่ใส่คำตอบ) → ข้อความถัดไปคือคำตอบ
        - pending kind=teach ที่ไม่ได้รอคำตอบ → ถ้าพี่เปลี่ยนเรื่อง ให้ทิ้ง pending
          แล้วให้สมองตอบตามปกติ (ไม่จับข้อความมาเป็นคำตอบมั่ว)
        คืน None ถ้าไม่เกี่ยวกับงานค้าง
        """
        pending = self.db["memory"].get("pending")
        if not pending:
            return None

        low = text.lower()
        is_confirm = any(word in low for word in C.CONFIRM_WORDS) and len(text) <= 30
        is_cancel = any(word in low for word in ("ยกเลิก", "ไม่ต้อง", "ช่างมัน", "ลบทิ้ง", "ไม่เอา"))

        if is_cancel:
            learner.cancel_pending(self.db)
            return "ยกเลิกแล้วครับพี่ ไม่ได้บันทึกอะไรเพิ่ม"

        # --- กำลังรอ "คำตอบ" ที่พี่พิมพ์ค้างไว้ (/สอน X =) ---
        if pending.get("kind") == "teach" and pending.get("awaiting_answer"):
            if is_confirm:
                result = learner.confirm_pending(self.db)
                item = result.get("item") or {}
                if result.get("ok"):
                    return f"จำแล้วครับพี่ 🧠 หัวข้อ “{item.get('topic', '')}”"
                return "ยังไม่มีคำตอบให้บันทึกครับพี่"
            if len(text) < 3:
                return None

            # ข้อความนี้คือคำตอบ → ขอยืนยันก่อนบันทึก
            pending["new_answer"] = text
            pending["awaiting_answer"] = False
            pending["confidence"] = 90
            self.db["memory"]["pending"] = pending
            storage.save_memory(self.db["memory"])
            return (
                "โอเคครับพี่ ผมจะจำว่า:\n"
                f"   หัวข้อ: {C.one_line(pending.get('topic') or pending.get('question', ''), 60)}\n"
                f"   คำตอบ: {C.one_line(text, 100)}\n"
                "   ยืนยันไหมครับ? พิมพ์ /ยืนยัน (หรือ /ยกเลิก)"
            )

        # --- เสนอแก้ไข (kind=update) ---
        if pending.get("kind") == "update":
            if is_confirm:
                result = learner.confirm_pending(self.db)
                item = result.get("item") or {}
                return f"บันทึกแล้วครับพี่ ✅ “{item.get('topic', '')}” อัปเดตเรียบร้อย"
            if pending.get("new_answer"):
                # ยังไม่ยืนยัน แต่พี่พิมพ์เรื่องอื่น → ปล่อยให้ตอบปกติ (เก็บ pending ไว้)
                return None
            learner.cancel_pending(self.db)
            return None

        # --- pending แบบอื่นที่ไม่ได้รอคำตอบ: ทิ้งไป ไม่แย่งข้อความ ---
        self.db["memory"]["pending"] = None
        storage.save_memory(self.db["memory"])
        return None

    # ---------------- ตัวช่วย ----------------
    def _autosave_quiet(self) -> None:
        """บันทึกข้อมูลหลังแก้ (กลืน error ไว้ ไม่ให้โปรแกรมค้าง)"""
        try:
            storage.save_knowledge(self.db["knowledge"])
            storage.save_skills(self.db["skills"])
            storage.save_user(self.db["user"])
        except storage.StorageError as exc:
            say(Paint.red(f"⚠️ บันทึกไม่สำเร็จ: {exc}"))


# ===============================================================
# ตัวช่วยแยกข้อความคำสั่ง
# ===============================================================
def _split_teach(arg: str) -> tuple[str, str]:
    """
    แยก '/สอน [หัวข้อ] = [ความรู้]'
    รองรับ: = , => , : (เฉพาะเมื่อ : อยู่ต้นบรรทัดแรก), ขึ้นบรรทัดใหม่
    ถ้าไม่มีตัวคั่นเลย → หัวข้อ = ทั้งข้อความ, คำตอบ = ว่าง (ไปขอคำตอบต่อ)
    """
    text = str(arg or "").strip()
    if not text:
        return "", ""

    # ใช้ตัวคั่นตัวแรกที่เจอ (= ก่อน, แล้วค่อย : )
    for separator in ("=", "＝", "=>"):
        if separator in text:
            topic, _, answer = text.partition(separator)
            return learner.clean_topic(topic), learner.clean_teach_text(answer)

    # "หัวข้อ : คำตอบ" — ใช้เฉพาะเมื่อมี : ในบรรทัดแรก
    first_line, _, rest = text.partition("\n")
    if ":" in first_line or "：" in first_line:
        topic, _, answer_start = first_line.replace("：", ":").partition(":")
        answer = (answer_start + ("\n" + rest if rest else "")).strip()
        return learner.clean_topic(topic), learner.clean_teach_text(answer)

    # ไม่มีตัวคั่น → ถือว่าทั้งก้อนเป็นหัวข้อ
    return learner.clean_topic(text), ""


def _split_skill(rest: str) -> tuple[str, str]:
    """แยก 'ชื่อสกิล : ขั้นตอน' (ขั้นตอนอาจอยู่บรรทัดถัดไป)"""
    text = str(rest or "").strip()
    for separator in (":", "：", "=", "=>"):
        if separator in text:
            name, _, steps = text.partition(separator)
            return learner.clean_topic(name), steps.strip()
    first_line, _, rest_lines = text.partition("\n")
    return learner.clean_topic(first_line), rest_lines.strip()


def _split_isan_fields(raw: str) -> tuple[str, dict[str, str], str]:
    """แยกค่าหลักกับ metadata ที่เจ้าของระบุ เช่น พื้นที่/บริบท"""
    parts = str(raw or "").split("|")
    value = parts[0].strip()
    options: dict[str, str] = {}
    region_keys = {"พื้นที่", "จังหวัด", "ถิ่น", "region"}
    context_keys = {"บริบท", "context"}
    for part in parts[1:]:
        key, separator, item = part.partition("=")
        if not separator or not key.strip() or not item.strip():
            return value, {}, "รูปแบบตัวเลือกไม่ถูกต้อง ใช้ `| พื้นที่=...` หรือ `| บริบท=...` ครับ"
        normalized_key = key.strip().casefold()
        if normalized_key in region_keys:
            field = "region"
        elif normalized_key in context_keys:
            field = "context"
        else:
            return value, {}, f"ไม่รู้จักตัวเลือก `{key.strip()}` — ใช้เฉพาะ พื้นที่ หรือ บริบท ครับ"
        normalized_value = " ".join(item.split())
        if field in options and options[field].casefold() != normalized_value.casefold():
            return value, {}, f"ระบุ {key.strip()} ซ้ำกันคนละค่า — ยังไม่ได้บันทึกครับ"
        options[field] = normalized_value
    return value, options, ""


def _closest_command(name: str) -> str | None:
    """เดาคำสั่งที่ใกล้เคียง (พิมพ์ผิด)"""
    from difflib import SequenceMatcher

    best: tuple[float, str] | None = None
    for candidate in COMMANDS:
        ratio = SequenceMatcher(None, name, candidate).ratio()
        if ratio >= 0.7 and (best is None or ratio > best[0]):
            best = (ratio, candidate)
    return best[1] if best else None


# ===============================================================
# ตารางคำสั่ง (ทุกคำสั่งลงทะเบียนที่นี่)
# ===============================================================
COMMANDS = {
    # หลัก
    "help": App.cmd_help,
    "ช่วยเหลือ": App.cmd_help,
    "commands": App.cmd_help,
    # การเรียนรู้
    "สอน": App.cmd_teach,
    "teach": App.cmd_teach,
    "learn": App.cmd_teach,
    "อีสาน": App.cmd_isan,
    "isan": App.cmd_isan,
    "จำไว้ว่า": App.cmd_remember,
    "จำไว้": App.cmd_remember,
    "remember": App.cmd_remember,
    "เรียนรู้จากไฟล์": App.cmd_learn_file,
    "เรียนรู้จากโฟลเดอร์": App.cmd_learn_dir,
    "ingest": App.cmd_learn_file,
    "วิกิ": App.cmd_wikipedia,
    "wiki": App.cmd_wikipedia,
    "wikipedia": App.cmd_wikipedia,
    "ตั้งค่า": App.cmd_settings,
    "settings": App.cmd_settings,
    "config": App.cmd_settings,
    # ค้นความจำ
    "ถาม": App.cmd_ask,
    "ask": App.cmd_ask,
    "จำอะไรได้บ้าง": App.cmd_list,
    "list": App.cmd_list,
    "หัวข้อ": App.cmd_list,
    "โปรไฟล์": App.cmd_profile,
    "profile": App.cmd_profile,
    "รอสอน": App.cmd_pending_questions,
    "ยังไม่รู้": App.cmd_pending_questions,
    "unknown": App.cmd_pending_questions,
    # แก้ไข
    "แก้": App.cmd_fix,
    "fix": App.cmd_fix,
    "ลืม": App.cmd_forget,
    "forget": App.cmd_forget,
    "ยืนยัน": App.cmd_confirm,
    "confirm": App.cmd_confirm,
    "ยกเลิก": App.cmd_cancel,
    "cancel": App.cmd_cancel,
    # สรุป/สำรอง
    "สรุปวันนี้": App.cmd_summary,
    "สรุปสิ่งที่เรียนรู้วันนี้": App.cmd_summary,
    "สรุป": App.cmd_summary,
    "summary": App.cmd_summary,
    "ข่าว": App.cmd_finance_news,
    "ข่าวการเงิน": App.cmd_finance_news,
    "news": App.cmd_finance_news,
    "osiris": App.cmd_osiris,
    "world": App.cmd_osiris,
    "สถานการณ์": App.cmd_osiris,
    "status": App.cmd_status,
    "สถานะ": App.cmd_status,
    "export": App.cmd_export,
    "สำรอง": App.cmd_export,
    # อื่น ๆ
    "คิด": App.cmd_think,
    "think": App.cmd_think,
    "cleanup": App.cmd_cleanup,
    "ล้างชั่วคราว": App.cmd_cleanup,
    "offline": App.cmd_offline,
    "support": App.cmd_offline,
    "system": App.cmd_offline,
    "ระบบ": App.cmd_offline,
    "shell": App.cmd_shell,
    "run": App.cmd_shell,
    "รัน": App.cmd_shell,
    "นโยบาย": App.cmd_policy,
    "policy": App.cmd_policy,
    # สื่อ/เสียง: image/TTS opt-in, lyrics offline/public, voice transcription local-only
    "วาดรูป": App.cmd_draw,
    "draw": App.cmd_draw,
    "แต่งเพลง": App.cmd_music,
    "music": App.cmd_music,
    "เสียง": App.cmd_voice,
    "voice": App.cmd_voice,
    "พูด": App.cmd_tts,
    "tts": App.cmd_tts,
    "speak": App.cmd_tts,
    "text-to-audio": App.cmd_tts,
    "webscan": App.cmd_website_scan,
    "website-scan": App.cmd_website_scan,
    "scan-site": App.cmd_website_scan,
    "ai-tools": App.cmd_ai_tools,
    "aitools": App.cmd_ai_tools,
    "t2t": App.cmd_t2t,
    "translate": App.cmd_translate,
    "translate-fix": App.cmd_translate_fix,
    "translate-logs": App.cmd_translate_logs,
    "translate-filter": App.cmd_translate_filter,
    "translate-stats": App.cmd_translate_stats,
    "session-start": App.cmd_session_start,
    "model-assets": App.cmd_model_assets,
    "modelassets": App.cmd_model_assets,
    "ช่องทาง": App.cmd_channels,
    "channels": App.cmd_channels,
    # คลาวด์
    "คลาวด์": App.cmd_cloud,
    "cloud": App.cmd_cloud,
    "sync": App.cmd_cloud,
    # คลังข้อมูล (ช่วงสร้างฐานข้อมูล)
    "คลัง": App.cmd_vault,
    "vault": App.cmd_vault,
    "corpus": App.cmd_vault,
    # แก้ปัญหาเว็บ/แอพ
    "โค้ด": App.cmd_code,
    "code": App.cmd_code,
    "จด": App.cmd_log,
    "log": App.cmd_log,
    "เคส": App.cmd_log,
    # จูน ECU
    "อีซียู": App.cmd_ecu,
    "ecu": App.cmd_ecu,
    "ออก": App.cmd_exit,
    "exit": App.cmd_exit,
    "quit": App.cmd_exit,
}




def _find_path_pair(tokens: list[str]) -> int | None:
    """
    หาตำแหน่งที่ไฟล์สองไฟล์ติดกันใน tokens

    หาไฟล์สอง path ที่ติดกัน เพื่อยืนยันคำสั่งบันทึกผลต่างทางเทคนิค

    ตัวอย่าง:
        ["old.bin", "tuned.bin"] → 0

    ถ้าไม่มีไฟล์ที่มีจริง ให้ถอยไปใช้สองตัวสุดท้าย
    """
    if len(tokens) < 2:
        return None
    for i in range(len(tokens) - 1):
        if os.path.isfile(tokens[i]) and os.path.isfile(tokens[i + 1]):
            return i
    if len(tokens) >= 2:
        return len(tokens) - 2
    return None


def _split_paths(text: str) -> list[str]:
    """
    แยก argument ที่เป็น path ออกจากกัน

    `/อีซียู เทียบ a.bin b.bin`        → ["a.bin", "b.bin"]
    `/อีซียู เทียบ "my file.bin" b.bin` → ["my file.bin", "b.bin"]
    """
    import shlex

    try:
        return shlex.split(text)
    except ValueError:
        return text.split()


def _extract_translation_topic(
    text: str,
    *,
    default: str | None,
) -> tuple[str | None, str, bool]:
    """Remove one ``--topic`` option while preserving the remaining phrase."""
    tokens = _split_paths(text)
    topic = default
    retained: list[str] = []
    found_topic = False
    index = 0
    while index < len(tokens):
        token = tokens[index]
        if token == "--topic":
            if found_topic or index + 1 >= len(tokens) or tokens[index + 1].startswith("--"):
                return topic, "", True
            topic = tokens[index + 1]
            found_topic = True
            index += 2
            continue
        if token.startswith("--topic="):
            if found_topic or not token.partition("=")[2]:
                return topic, "", True
            topic = token.partition("=")[2]
            found_topic = True
            index += 1
            continue
        retained.append(token)
        index += 1
    return topic, " ".join(retained).strip(), False


# ===============================================================
# ลูปหลัก
# ===============================================================
def _make_app(db: dict, *, offline_mode: bool = False) -> App:
    """Create an App with external integrations explicitly disabled when offline."""
    if not offline_mode:
        return App(db)
    return App(
        db,
        osiris_context=osiris.empty_session_context("offline_mode"),
        online_research=False,
        online_google_search=False,
        online_public_ai=False,
        online_motozmo=False,
        offline_mode=True,
        online_google_tts=False,
        online_website_scan=False,
    )


def run_cli(db: dict, *, offline_mode: bool = False) -> int:
    banner(db)
    if offline_mode:
        say(Paint.gray("Offline mode · ปิดแหล่งข้อมูลภายนอกและข้าม startup sync"))
    else:
        say(Paint.gray("⏳ กำลังเตรียมข้อมูล session…"))
    app = _make_app(db, offline_mode=offline_mode)
    if not offline_mode:
        say(Paint.gray("  " + osiris.startup_status(app.osiris_context)))
    say("")

    try:
        while True:
            try:
                line = input(Paint.green("พี่บอย ▸ "))
            except EOFError:
                say("")
                app.cmd_exit()
                say(Paint.gray("(จบการทำงาน — บันทึกข้อมูลแล้วครับ)"))
                return 0
            except KeyboardInterrupt:
                say("")
                ai_say("ปิดโปรแกรมด้วย Ctrl+C ครับ — ผมบันทึกข้อมูลให้แล้ว")
                app.cmd_exit()
                return 0

            line = line.strip()
            if not line:
                continue

            if len(line) > MAX_TURN_CHARS:
                ai_say(_input_limit_message())
                say("")
                continue

            progress = _processing_hint(line)
            monitor = _BusyTurnMonitor(progress)
            try:
                with monitor:
                    monitor.start()
                    reply, should_exit = app.handle(line)
            except KeyboardInterrupt:
                if not monitor.cancelled:
                    raise
                try:
                    motozmo.close()
                except Exception:  # noqa: BLE001 — cancellation should always restore the prompt
                    pass
                try:
                    app.save_all()
                except Exception as exc:  # noqa: BLE001 — keep the prompt available after cancellation
                    ai_say(f"⏹ หยุดงานตาม q แล้ว แต่บันทึกไม่สำเร็จ ({type(exc).__name__})")
                else:
                    ai_say("⏹ หยุดงานตาม q แล้วครับ — งานที่กำลังทำถูกยกเลิก; ส่งคำถามใหม่ได้")
                say("")
                continue
            except Exception as exc:  # noqa: BLE001 — CLI ต้องไม่ตายทั้ง session
                reply, should_exit = (
                    f"⚠️ ผมเจอข้อผิดพลาดครับพี่: {type(exc).__name__}: {exc}\n"
                    "   ข้อมูลเดิมยังอยู่ครบ ลองพิมพ์คำสั่งอีกครั้งได้เลย",
                    False,
                )
                if os.environ.get("AI_AGAIN_DEBUG"):
                    import traceback

                    traceback.print_exc()

            if reply:
                ai_say(reply)
            if should_exit:
                return 0
            say("")
    finally:
        try:
            app.save_all()
        finally:
            motozmo.close()


def _write_jsonl_frame(frame: dict) -> None:
    """Write one machine-readable response frame for the npm terminal client."""
    sys.stdout.write(json.dumps(frame, ensure_ascii=False, separators=(",", ":")) + "\n")
    sys.stdout.flush()


def run_stdio_jsonl(db: dict, *, offline_mode: bool = False) -> int:
    """Serve one RCMB session over a small JSONL protocol for the npm UI."""
    app: App | None = None
    try:
        # Keep protocol stdout clean even if startup integrations emit status text.
        with contextlib.redirect_stdout(sys.stderr):
            app = _make_app(db, offline_mode=offline_mode)
        _write_jsonl_frame({"type": "ready", "max_chars": MAX_TURN_CHARS})

        for raw_line in sys.stdin:
            try:
                request = json.loads(raw_line)
            except (json.JSONDecodeError, TypeError):
                _write_jsonl_frame({"type": "error", "id": None, "message": "Invalid JSON request"})
                continue
            if not isinstance(request, dict):
                _write_jsonl_frame({"type": "error", "id": None, "message": "Request must be an object"})
                continue

            request_id = request.get("id")
            if isinstance(request_id, bool) or not isinstance(request_id, (int, str)):
                request_id = None
            request_type = request.get("type")

            if request_type == "shutdown":
                try:
                    with contextlib.redirect_stdout(sys.stderr):
                        reply, _ = app.cmd_exit()
                except Exception as exc:  # noqa: BLE001 — report a safe shutdown failure, then exit
                    reply = f"หยุด session แล้ว แต่บันทึกไม่สำเร็จ ({type(exc).__name__})"
                _write_jsonl_frame({
                    "type": "response",
                    "id": request_id,
                    "text": _limit_response_chars(reply),
                    "should_exit": True,
                })
                break

            if request_type != "request":
                _write_jsonl_frame({"type": "error", "id": request_id, "message": "Unknown request type"})
                continue
            text = request.get("text")
            if not isinstance(text, str):
                _write_jsonl_frame({"type": "error", "id": request_id, "message": "Text must be a string"})
                continue
            if len(text.strip()) > MAX_TURN_CHARS:
                _write_jsonl_frame({
                    "type": "response",
                    "id": request_id,
                    "text": _input_limit_message(),
                    "should_exit": False,
                })
                continue

            try:
                _write_jsonl_frame({"type": "busy", "id": request_id})
                with contextlib.redirect_stdout(sys.stderr):
                    reply, should_exit = app.handle(text)
            except KeyboardInterrupt:
                save_error = ""
                try:
                    with contextlib.redirect_stdout(sys.stderr):
                        app.save_all()
                except Exception as exc:  # noqa: BLE001 — keep the JSON session alive after q
                    save_error = type(exc).__name__
                finally:
                    try:
                        motozmo.close()
                    except Exception:  # noqa: BLE001 — cancellation must not wedge the UI
                        pass
                _write_jsonl_frame({
                    "type": "cancelled",
                    "id": request_id,
                    "save_error": save_error,
                })
                continue
            except Exception as exc:  # noqa: BLE001 — keep one failed turn inside its response frame
                reply, should_exit = (
                    f"⚠️ ผมเจอข้อผิดพลาดครับพี่: {type(exc).__name__}: {exc}",
                    False,
                )

            _write_jsonl_frame({
                "type": "response",
                "id": request_id,
                "text": _limit_response_chars(reply),
                "should_exit": bool(should_exit),
            })
            if should_exit:
                break
        return 0
    finally:
        if app is not None:
            try:
                with contextlib.redirect_stdout(sys.stderr):
                    app.save_all()
            finally:
                motozmo.close()


# ===============================================================
# โหมดไม่โต้ตอบ (ใช้เทส/สคริปต์)
# ===============================================================
def run_once(db: dict, text: str, *, offline_mode: bool = False) -> int:
    if len(str(text or "").strip()) > MAX_TURN_CHARS:
        ai_say(_input_limit_message())
        return 2
    app = _make_app(db, offline_mode=offline_mode)
    try:
        reply, _ = app.handle(text)
        ai_say(reply)
        app.save_all()
        return 0
    finally:
        motozmo.close()


def run_selftest(db: dict) -> int:
    """ทดสอบตัวเองทั้งระบบ โดยไม่แตะข้อมูลจริง (ใช้ db ชั่วคราว)"""
    import selftest

    return selftest.run()


def main(argv: list[str] | None = None) -> int:
    arguments = list(sys.argv[1:] if argv is None else argv)
    if arguments and arguments[0] == "session-start":
        result = session_startup.on_session_start(force=True, emit=False)
        print(aws_translator.format_log_clock_context())
        print(result.get("message") or "ไม่มี LOG เก่าค้าง เริ่มงานได้เลย")
        return 0
    if arguments and arguments[0] in {
        "translate", "translate-fix", "translate-logs", "translate-filter", "translate-stats",
    }:
        session_startup.on_session_start()
        return agent_translator.main(arguments)

    parser = argparse.ArgumentParser(
        description="RCMB v2.0.0 — Self-Learning AI สำหรับ Motorboy Studio",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="ตัวอย่าง:\n  python main.py\n  python main.py --offline\n  python main.py --once \"วิธีเปลี่ยนน้ำมันเครื่อง\"\n"
               "  python main.py --teach \"ราคาเปลี่ยนน้ำมัน=150 บาท\"\n"
               "  python main.py --ai-tools models\n"
               "  python main.py translate \"สวัสดีครับ\"\n"
               "  python main.py translate-fix \"สวัสดีครับ\" \"Hello\"\n"
               "  python main.py translate-logs --date 2026-12-21\n"
               "  python main.py translate-filter --date 2026-12-21\n"
               "  python main.py translate-stats\n"
               "  python main.py session-start",
    )
    parser.add_argument("--once", metavar="คำถาม", help="ถามครั้งเดียวแล้วจบ")
    parser.add_argument("--teach", metavar="หัวข้อ=คำตอบ", help="สอนความรู้แล้วจบ")
    parser.add_argument("--status", action="store_true", help="แสดงสถิติแล้วจบ")
    parser.add_argument(
        "--ai-tools", nargs="?", const="models", choices=("models",),
        help="เรียก PublicAI เพื่อดูรายชื่อ models (ส่งเฉพาะ GET; ไม่ส่ง prompt/ความจำ)",
    )
    parser.add_argument("--export", action="store_true", help="สำรองข้อมูลแล้วจบ")
    parser.add_argument("--selftest", action="store_true", help="ทดสอบตัวเองทั้งระบบ")
    parser.add_argument("--stdio-jsonl", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument(
        "--offline", action="store_true",
        help="ปิด OSIRIS/web/public providers และข้าม startup sync/filter; ใช้คำสั่ง local อย่าง /offline think",
    )
    parser.add_argument("--memory", metavar="โฟลเดอร์", help="ใช้โฟลเดอร์ข้อมูลอื่น")
    args = parser.parse_args(argv)

    once_text = str(args.once or "").strip()
    teach_text = ("/สอน " + str(args.teach or "")).strip() if args.teach else ""
    if len(once_text) > MAX_TURN_CHARS or len(teach_text) > MAX_TURN_CHARS:
        ai_say(_input_limit_message())
        return 2

    # AI Tools is a separate, explicit catalog-only request. Keep it outside the
    # normal RCMB startup path so it neither reads nor writes local memory/state.
    if args.ai_tools is not None:
        if args.offline:
            print("โหมด --offline ปิด AI Tools ที่ต้องเรียก catalog ภายนอกครับ", file=sys.stderr)
            return 2
        result = ai_tools_cli.list_models()
        print(ai_tools_cli.format_result(result))
        return 0 if result.get("status") == "ok" else 1

    # Offline runs and the self-test must not migrate/filter local logs or run
    # the optional Dropbox snapshot sync performed by the normal startup hook.
    if not args.offline and not args.selftest:
        session_startup.on_session_start(emit=not args.stdio_jsonl)

    # ย้ายโฟลเดอร์ข้อมูลถ้าผู้ใช้ระบุ
    if args.memory:
        C.MEMORY_DIR = os.path.abspath(os.path.expanduser(args.memory))
        C.MEMORY_PATH = os.path.join(C.MEMORY_DIR, "memory.json")
        C.KNOWLEDGE_PATH = os.path.join(C.MEMORY_DIR, "knowledge.json")
        C.SKILLS_PATH = os.path.join(C.MEMORY_DIR, "skills.json")
        C.USER_PATH = os.path.join(C.MEMORY_DIR, "user.json")
        C.BACKUP_PATH = os.path.join(C.MEMORY_DIR, "knowledge_backup.txt")
        C.ensure_memory_dir()

    if args.selftest:
        return run_selftest(None)

    # จอง lock ก่อนโหลดข้อมูลและก่อนทุกโหมดที่อาจเขียนไฟล์
    if not storage.acquire_lock():
        print("⚠️ RCMB เปิดอยู่หรือมี lock ค้าง — ไม่เขียนทับข้อมูลครับ", file=sys.stderr)
        return 2

    db = None
    try:
        db = storage.load_all()
        try:
            cleanup_report = maintenance.cleanup_stale_artifacts(
                min_age_seconds=maintenance.STARTUP_MIN_AGE_SECONDS,
            )
            if cleanup_report["removed_count"]:
                cleanup_message = (
                    f"🧹 ล้างไฟล์ชั่วคราวเก่าของ RCMB "
                    f"{cleanup_report['removed_count']} ไฟล์ "
                    f"({maintenance.format_size(cleanup_report['removed_bytes'])})"
                )
                print(cleanup_message, file=sys.stderr if args.stdio_jsonl else sys.stdout)
        except Exception:  # noqa: BLE001 — cleanup is maintenance, not a startup dependency
            pass
        db["memory"]["sessions"] = int(db["memory"].get("sessions", 0)) + 1

        if args.stdio_jsonl:
            return run_stdio_jsonl(db, offline_mode=args.offline)
        if args.once:
            return run_once(db, args.once, offline_mode=args.offline)
        if args.teach:
            return run_once(db, "/สอน " + args.teach, offline_mode=args.offline)
        if args.status:
            app = App(db, osiris_context=None)
            ai_say(app.cmd_status()[0])
            app.save_all()
            return 0
        if args.export:
            app = App(db, osiris_context=None)
            ai_say(app.cmd_export()[0])
            app.save_all()
            return 0
        return run_cli(db, offline_mode=args.offline)
    except KeyboardInterrupt:
        if not args.stdio_jsonl:
            say("")
            say(Paint.gray("ปิดโปรแกรมครับ — บันทึกข้อมูลแล้ว"))
        if db is not None:
            storage.save_all(db)
        return 0
    finally:
        storage.release_lock()


if __name__ == "__main__":
    sys.exit(main())
