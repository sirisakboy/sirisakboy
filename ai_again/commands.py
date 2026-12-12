# -*- coding: utf-8 -*-
"""
commands.py — Safe Shell (รันคำสั่ง shell แบบปลอดภัย)
=====================================================
หลักการ: "อนุญาตเฉพาะที่รู้จัก" (whitelist) ไม่ใช่ "แบนสิ่งที่รู้ว่า bad"
เพราะการแบน blacklist เอาชนะได้ง่าย (เช่น r''m, $(rm), ../)

ด่านป้องกัน 7 ชั้น:
1) Whitelist คำสั่ง: ls, pwd, whoami, date, cat, echo, head, tail, wc,
   ping, curl, uname, df, free, ps, git, gh
2) ห้ามอักขระที่ใช้เชื่อม/ซ่อนคำสั่ง: ; | & ` $ ( ) { } < > * ? [ ] ! ~ \n
3) แบนรูปแบบอันตรายตรง ๆ: rm -rf /, chmod 777, > /dev/sda, fork bomb :(){ :|:& };:
4) วิเคราะห์ทุก "ท่อนคำสั่ง" (แยกด้วย ; && ||) ไม่ใช่แค่ท่อนแรก
5) ตรวจ argument ของ git/gh/curl/cat/echo ด้วย (เช่น git push --force, rm ใน git)
6) ถ้าเครื่องมี resource module (Linux) → จำกัด CPU, ไฟล์ที่เขียนได้, ห้าม fork bomb
7) Timeout 10 วินาที + จำกัดขนาด output

ทุกการเรียกจะถูกบันทึกใน memory/shell_history.json (ตรวจย้อนหลังได้)
"""

from __future__ import annotations

import json
import os
import re
import shlex
import subprocess

import config as C

# ---------------------------------------------------------------
# 1) นโยบาย
# ---------------------------------------------------------------
ALLOWED_COMMANDS = {
    "ls", "pwd", "whoami", "date", "cat", "echo", "head", "tail", "wc",
    "ping", "curl", "uname", "df", "free", "ps", "git", "gh",
}

TIMEOUT_SECONDS = 10
MAX_OUTPUT_BYTES = 20000
HISTORY_LIMIT = 50

# อักขระที่ใช้ "ต่อคำสั่ง" หรือ "แทนคำสั่ง" — ห้ามทั้งหมด
FORBIDDEN_CHARS = set(";|&`$(){}<>*?[]!~\n\r")

# คำที่ห้ามโผล่ที่ไหนเลยในคำสั่ง (แม้จะอยู่ใน argument)
FORBIDDEN_TOKENS = {
    "rm", "sudo", "su", "mkfs", "dd", "shutdown", "reboot", "halt", "poweroff",
    "init", "chmod", "chown", "kill", "killall", "pkill", "mv", "cp", "truncate",
    "shred", "wipefs", "fdisk", "parted", "mount", "umount", "systemctl", "service",
    "nc", "ncat", "netcat", "telnet", "ssh", "scp", "socat", "eval", "exec",
    "source", ".", "bash", "sh", "zsh", "python", "python3", "perl", "ruby",
    "node", "php", "vim", "vi", "nano", "crontab", "at", "nohup", "env",
}

# รูปแบบอันตราย (regex) — ตรวจกับคำสั่งทั้งเส้น
FORBIDDEN_PATTERNS = (
    (re.compile(r":\s*\(\s*\)\s*\{.*\};?\s*:", re.S), "fork bomb"),
    (re.compile(r">\s*/dev/(sd|hd|nvme|mmcblk|disk)", re.I), "เขียนทับดิสก์"),
    (re.compile(r"\bchmod\s+777\b", re.I), "chmod 777"),
    (re.compile(r"--force\b", re.I), "git/gh --force"),
    (re.compile(r"--hard\b", re.I), "git reset --hard"),
    (re.compile(r"-rf\s+/(\s|$)", re.I), "rm -rf /"),
    (re.compile(r"/etc/(passwd|shadow|sudoers|hosts)", re.I), "ไฟล์ระบบสำคัญ"),
    (re.compile(r"(^|\s)\.\.(/|$)", re.I), "path ย้อนขึ้น (../)"),
    # ไฟล์ที่มีรหัสผ่าน/คีย์ — ห้ามเปิดอ่านผ่าน AI
    (re.compile(
        r"(\.ssh|\.netrc|\.git-credentials|\.aws|\.env|\.npmrc|\.pgpass|"
        r"id_rsa|id_ed25519|credentials?|secrets?|tokens?|\.pem|\.key)(?![a-z])",
        re.I), "ไฟล์ที่มีรหัสผ่าน/คีย์"),
    # โฟลเดอร์ระบบที่อยู่นอกขอบเขตงาน
    (re.compile(r"(^|\s)/(root|etc|sys|proc|boot)(\s|/|$)", re.I),
     "โฟลเดอร์ระบบ (root/etc/sys/proc/boot)"),
)

# คำสั่ง git ที่ยังไม่อนุญาตในโหมดปลอดภัยนี้
GIT_BLOCKED_SUBCOMMANDS = {
    "clean", "reset", "checkout", "restore", "rebase", "filter-branch", "gc",
    "prune", "config", "remote", "submodule", "daemon",
}

# curl: จำกัดเฉพาะ GET/HEAD ไม่ส่งข้อมูลออก (POST/upload/ดาวน์โหลดไฟล์)
CURL_BLOCKED_FLAGS = ("-d", "--data", "-F", "--form", "-T", "--upload-file", "-o", "--output", "-O", "-X", "--request")


class ShellBlocked(PermissionError):
    """คำสั่งถูกบล็อกโดยนโยบายความปลอดภัย"""


# ---------------------------------------------------------------
# 2) ตรวจสอบคำสั่ง
# ---------------------------------------------------------------
def check_command(command: str) -> tuple[bool, str]:
    """
    ตรวจคำสั่งก่อนรัน คืน (ผ่าน?, เหตุผล)
    ใช้แยกจาก run() เพื่อให้เทสได้ง่ายและให้ AI อธิบายได้ว่าทำไมบล็อก
    """
    raw = str(command or "")
    if not raw.strip():
        return False, "คำสั่งว่างเปล่า"

    # ด่าน 2: อักขระเชื่อมคำสั่ง
    for char in FORBIDDEN_CHARS:
        if char in raw:
            shown = {"\n": "\\n", "\r": "\\r"}.get(char, char)
            return False, f"ห้ามใช้อักขระ '{shown}' (ใช้ต่อคำสั่ง/ซ่อนคำสั่งไม่ได้ครับ)"

    # ด่าน 3: รูปแบบอันตราย
    for pattern, reason in FORBIDDEN_PATTERNS:
        if pattern.search(raw):
            return False, f"ตรวจพบรูปแบบอันตราย: {reason}"

    # ด่าน 1 + 4: ตรวจทุกท่อนคำสั่ง
    try:
        parts = shlex.split(raw, posix=True)
    except ValueError as exc:
        return False, f"คำสั่งมีเครื่องหมายคำพูดไม่ครบ: {exc}"

    if not parts:
        return False, "คำสั่งว่างเปล่า"

    program = os.path.basename(parts[0]).lower()
    if program not in ALLOWED_COMMANDS:
        allowed = ", ".join(sorted(ALLOWED_COMMANDS))
        return False, f"'{parts[0]}' ไม่อยู่ในรายการที่อนุญาต\n   อนุญาตเฉพาะ: {allowed}"

    # ด่าน 5: คำห้ามใน argument
    for token in parts[1:]:
        low = token.lower().lstrip("-")
        if low in FORBIDDEN_TOKENS:
            return False, f"พบคำที่ไม่อนุญาตในคำสั่ง: {token}"
        if token.startswith("/dev/") and token not in ("/dev/null",):
            return False, f"ห้ามเข้าถึงอุปกรณ์ระบบ: {token}"

    # ตรวจเฉพาะคำสั่ง
    if program == "git":
        if len(parts) < 2:
            return False, "git ต้องมีคำสั่งย่อย เช่น git status"
        sub = parts[1].lower()
        if sub in GIT_BLOCKED_SUBCOMMANDS:
            return False, f"git {sub} ยังไม่อนุญาตในโหมดปลอดภัยครับ"
    if program == "gh":
        if len(parts) < 2:
            return False, "gh ต้องมีคำสั่งย่อย เช่น gh repo list"
        if any(p in ("--force", "-f") for p in parts[2:]):
            return False, "gh --force ไม่อนุญาตครับ"
    if program == "curl":
        for flag in CURL_BLOCKED_FLAGS:
            if flag in parts[1:]:
                return False, f"curl {flag} ไม่อนุญาต (อนุญาตแค่อ่านข้อมูลด้วย GET/HEAD)"
    if program == "ping" and any(p in ("-f", "-c 100000") for p in parts[1:]):
        return False, "ping โหมดถล่ม (-f) ไม่อนุญาต"

    return True, "ok"


# ---------------------------------------------------------------
# 3) รันคำสั่ง
# ---------------------------------------------------------------
def _sandbox_preexec():
    """
    จำกัดสิทธิ์ของโปรเซสลูก (Linux/Termux เท่านั้น)
    - CPU 10 วินาที
    - เขียนไฟล์ได้ไม่เกิน 5 MB
    - ห้ามสร้างโปรเซสใหม่เกิน 20 ตัว (กัน fork bomb)
    ถ้าเครื่องไม่รองรับ (เช่น Windows) จะข้ามไปเงียบ ๆ
    """
    try:
        import resource  # มีเฉพาะ Unix

        resource.setrlimit(resource.RLIMIT_CPU, (TIMEOUT_SECONDS, TIMEOUT_SECONDS + 1))
        resource.setrlimit(resource.RLIMIT_FSIZE, (5 * 1024 * 1024, 5 * 1024 * 1024))
        try:
            resource.setrlimit(resource.RLIMIT_NPROC, (20, 20))
        except (ValueError, OSError):
            pass
    except Exception:  # noqa: BLE001 — sandbox เป็นของแถม ไม่ใช่เงื่อนไขรัน
        pass


def run(command: str, cwd: str | None = None, timeout: int = TIMEOUT_SECONDS) -> dict:
    """
    รันคำสั่งที่ผ่านการตรวจแล้ว
    คืน {"ok", "blocked", "output", "returncode", "reason"}
    ไม่ throw exception ออกไป — ให้ผู้เรียกจัดการข้อความได้ง่าย
    """
    allowed, reason = check_command(command)
    if not allowed:
        _log_history(command, blocked=True, reason=reason)
        return {"ok": False, "blocked": True, "output": "", "returncode": None, "reason": reason}

    try:
        parts = shlex.split(command, posix=True)
    except ValueError as exc:
        return {"ok": False, "blocked": True, "output": "", "returncode": None, "reason": str(exc)}

    kwargs = {
        "stdout": subprocess.PIPE,
        "stderr": subprocess.STDOUT,
        "stdin": subprocess.DEVNULL,
        "text": True,
        "encoding": "utf-8",
        "errors": "replace",
        "timeout": timeout,
        "cwd": cwd or None,
    }
    if os.name == "posix":
        kwargs["preexec_fn"] = _sandbox_preexec

    try:
        completed = subprocess.run(parts, **kwargs)
        output = (completed.stdout or "")
        if len(output.encode("utf-8", "ignore")) > MAX_OUTPUT_BYTES:
            output = output[:MAX_OUTPUT_BYTES] + "\n…(ตัดผลลัพธ์ที่ยาวเกินไป)"
        _log_history(command, blocked=False, reason="ok", returncode=completed.returncode)
        return {
            "ok": completed.returncode == 0,
            "blocked": False,
            "output": output.rstrip(),
            "returncode": completed.returncode,
            "reason": "ok",
        }
    except subprocess.TimeoutExpired:
        _log_history(command, blocked=False, reason=f"timeout {timeout}s")
        return {
            "ok": False,
            "blocked": False,
            "output": "",
            "returncode": None,
            "reason": f"คำสั่งใช้เวลานานเกิน {timeout} วินาที เลยหยุดให้ครับ",
        }
    except FileNotFoundError:
        return {
            "ok": False,
            "blocked": False,
            "output": "",
            "returncode": None,
            "reason": f"ไม่พบคำสั่ง '{parts[0]}' ในเครื่องนี้",
        }
    except OSError as exc:
        return {"ok": False, "blocked": False, "output": "", "returncode": None, "reason": str(exc)}


# ---------------------------------------------------------------
# 4) ประวัติการรัน (ตรวจย้อนหลังได้)
# ---------------------------------------------------------------
def _history_path() -> str:
    return os.path.join(C.MEMORY_DIR, "shell_history.json")


def _log_history(command: str, blocked: bool, reason: str, returncode=None) -> None:
    """บันทึกคำสั่งที่ถูกเรียก (เก็บ 50 รายการล่าสุด)"""
    try:
        C.ensure_memory_dir()
        path = _history_path()
        history = []
        if os.path.exists(path):
            try:
                with open(path, "r", encoding="utf-8") as fh:
                    loaded = json.load(fh)
                if isinstance(loaded, list):
                    history = loaded
            except (json.JSONDecodeError, OSError):
                history = []
        history.append(
            {
                "time": C.stamp(),
                "command": command,
                "blocked": blocked,
                "reason": reason,
                "returncode": returncode,
            }
        )
        history = history[-HISTORY_LIMIT:]
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(history, fh, ensure_ascii=False, indent=2)
        os.replace(tmp, path)
    except OSError:
        pass


def history(limit: int = 10) -> list[dict]:
    """อ่านประวัติคำสั่งล่าสุด"""
    path = _history_path()
    try:
        with open(path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        return data[-limit:] if isinstance(data, list) else []
    except (OSError, json.JSONDecodeError):
        return []


def policy_text() -> str:
    """อธิบายนโยบายให้ผู้ใช้เห็น (ใช้ใน /help หรือ /shell)"""
    allowed = ", ".join(sorted(ALLOWED_COMMANDS))
    return (
        "🛡️ นโยบาย Safe Shell ของผม\n"
        f"   ✅ อนุญาต: {allowed}\n"
        "   ❌ บล็อก: rm, sudo, su, mkfs, dd, shutdown, reboot, chmod 777,\n"
        "      การเขียนทับ /dev/…, fork bomb, คำสั่งต่อกันด้วย ; | && , git --force\n"
        f"   ⏱️ จำกัดเวลา: {TIMEOUT_SECONDS} วินาที/คำสั่ง\n"
        "   🧪 ใช้ resource limit ของระบบช่วยกำกับ (Linux/Termux)\n"
        "   📝 ทุกคำสั่งถูกบันทึกไว้ตรวจย้อนหลัง"
    )
