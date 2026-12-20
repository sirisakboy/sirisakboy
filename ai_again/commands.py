# -*- coding: utf-8 -*-
"""
commands.py — Safe Shell (รันคำสั่ง shell แบบปลอดภัย)
=====================================================
หลักการ: "อนุญาตเฉพาะที่รู้จัก" (whitelist) ไม่ใช่ "แบนสิ่งที่รู้ว่า bad"
เพราะการแบน blacklist เอาชนะได้ง่าย (เช่น r''m, $(rm), ../)

ด่านป้องกัน:
1) Whitelist คำสั่งอ่าน/สถานะที่กำหนดไว้ — ไม่มี curl เพื่อกันการส่ง/เขียนข้อมูลออก
2) ห้ามอักขระที่ใช้เชื่อม/ซ่อนคำสั่ง: ; | & ` $ ( ) { } < > * ? [ ] ! ~ \n
3) แบนรูปแบบอันตรายตรง ๆ: rm -rf /, chmod 777, > /dev/sda, fork bomb :(){ :|:& };:
4) รัน subprocess โดยไม่เปิด shell จึงไม่มีการต่อคำสั่ง
5) ตรวจ argument ของ git/gh/cat/echo ด้วย (เช่น git push --force, rm ใน git)
6) ถ้าเครื่องมี resource module (Linux) → จำกัด CPU, ขนาดไฟล์ และจำนวนโปรเซส
7) จำกัดเวลาและเก็บ output แบบ stream ไม่สะสมทั้งหมดใน RAM

ทุกการเรียกจะถูกบันทึกใน memory/shell_history.json (ตรวจย้อนหลังได้)
"""

from __future__ import annotations

import json
import os
import queue
import re
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
import unicodedata
from functools import partial

import config as C

# ---------------------------------------------------------------
# 1) นโยบาย
# ---------------------------------------------------------------
ALLOWED_COMMANDS = {
    "ls", "pwd", "whoami", "date", "cat", "echo", "head", "tail", "wc",
    "ping", "uname", "df", "free", "ps", "git", "gh",
}

TIMEOUT_SECONDS = 10
MAX_OUTPUT_BYTES = 20000
HISTORY_LIMIT = 50

# Autonomous task runner: fixed, read-only plans only; no user text is turned into argv.
TASK_MIN_CONFIDENCE = 0.85
TASK_BUDGET_SECONDS = 45.0
TASK_STEP_TIMEOUT_SECONDS = 8.0
TASK_MAX_STEPS = 8
TASK_STEP_OUTPUT_BYTES = 4000
TASK_TOTAL_OUTPUT_BYTES = 12000
TASK_HISTORY_LIMIT = 30
TASK_HISTORY_FILENAME = "shell_task_history.json"
TASK_HISTORY_VIEW_LIMIT = 20
GIT_FILTER_QUERY_TIMEOUT_SECONDS = 1.0
GIT_FILTER_CONFIG_MAX_BYTES = 64 * 1024
TASK_UNSAFE_WORDS = (
    "delete", "remove", "write", "edit", "editing", "modify", "create", "update",
    "change", "fix", "repair", "patch", "implement", "save", "generate", "replace",
    "copy", "move", "rename", "install", "deploy", "push", "commit", "upload", "send",
    "format", "wipe", "reset", "shutdown", "reboot", "kill", "chmod", "chown", "rm",
    "sudo", "curl", "dd", "ลบ", "เขียน", "แก้", "สร้าง", "ปรับ", "เปลี่ยน", "บันทึก",
    "แทนที่", "คัดลอก", "ย้าย", "เพิ่ม", "อัปเดต", "ติดตั้ง", "ล้าง", "ถอน", "อัปโหลด",
    "ส่งออก", "ปิดเครื่อง", "รีเซ็ต",
)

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
    (re.compile(r"\.git[\\/](?:config|credentials)(?:[\\/]|$|\s)", re.I),
     "ไฟล์ตั้งค่า Git ที่อาจมีข้อมูลรับรอง"),
    (re.compile(
        r"(\.ssh|\.netrc|\.git-credentials|\.gitconfig|\.aws|\.env|\.npmrc|\.pgpass|"
        r"\.config[\\/](?:gh|rclone)|\.docker[\\/]config\.json|\.kube[\\/]config|"
        r"\.pypirc|\.bash_history|\.zsh_history|\.bashrc|\.zshrc|\.profile|\.bash_profile|\.zprofile|"
        r"id_rsa|id_ed25519|credentials?|secrets?|tokens?|settings\.local|\.pem|\.key)(?![a-z])",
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
# `git`/`gh` are powerful CLIs, so allow only read-only subcommands instead of
# trying to enumerate every mutating command to block.
GIT_READ_ONLY_SUBCOMMANDS = {
    "status", "diff", "log", "show", "rev-parse", "describe", "ls-files",
    "ls-tree", "cat-file", "grep", "blame", "shortlog", "rev-list",
    "merge-base", "name-rev", "count-objects", "check-ignore", "check-attr",
    "version", "--version", "--help",
}
GH_READ_ONLY_SUBCOMMANDS = {
    "auth": {"status"},
    "repo": {"list", "view"},
    "pr": {"list", "view", "status", "checks", "diff"},
    "issue": {"list", "view", "status"},
    "release": {"list", "view"},
    "run": {"list", "view"},
    "workflow": {"list", "view"},
}
PS_SAFE_ARGUMENTS = {
    ("-eo", "pid,comm"),
}

# Do not resolve a whitelisted name from the caller's PATH: an attacker-controlled
# directory earlier in PATH could replace `git`, `ls`, or another approved tool.
if os.name == "nt":
    _windows_root = os.environ.get("SystemRoot", r"C:\Windows")
    SAFE_EXECUTABLE_PATH = os.pathsep.join((
        os.path.join(_windows_root, "System32"),
        _windows_root,
    ))
else:
    SAFE_EXECUTABLE_PATH = os.pathsep.join((
        "/usr/local/sbin", "/usr/local/bin", "/usr/sbin", "/usr/bin", "/sbin", "/bin",
        "/opt/homebrew/bin", "/data/data/com.termux/files/usr/bin", "/system/bin", "/system/xbin",
    ))

class ShellBlocked(PermissionError):
    """คำสั่งถูกบล็อกโดยนโยบายความปลอดภัย"""


# ---------------------------------------------------------------
# 2) ตรวจสอบคำสั่ง
# ---------------------------------------------------------------
def _sensitive_path_reason(path: str, cwd: str | None = None) -> str | None:
    """Check the resolved target too, so a harmless-looking symlink cannot expose a secret."""
    try:
        expanded = os.path.expanduser(path)
        if cwd and not os.path.isabs(expanded):
            expanded = os.path.join(cwd, expanded)
        target = os.path.normcase(os.path.realpath(expanded)).replace(os.sep, "/")
    except (OSError, ValueError):
        return "path อ่านไม่ได้อย่างปลอดภัย"
    for pattern, reason in FORBIDDEN_PATTERNS:
        if pattern.search(target):
            return reason
    if target.startswith("/dev/") and target != "/dev/null":
        return "อุปกรณ์ระบบ"
    return None


def check_command(command: str, cwd: str | None = None) -> tuple[bool, str]:
    """
    ตรวจคำสั่งก่อนรัน คืน (ผ่าน?, เหตุผล)
    ใช้แยกจาก run() เพื่อให้เทสได้ง่ายและให้ AI อธิบายได้ว่าทำไมบล็อก
    """
    raw = str(command or "")
    if not raw.strip():
        return False, "คำสั่งว่างเปล่า"
    if any(unicodedata.category(char) in {"Cc", "Cs"} for char in raw):
        return False, "ห้ามใช้อักขระควบคุมในคำสั่ง"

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

    program_arg = parts[0]
    program = program_arg.lower()
    # รับเฉพาะชื่อ executable ที่กำหนดไว้ ไม่ยอมรับ ./ls หรือ /tmp/ls
    # ซึ่งอาจเป็นโปรแกรมอื่นที่ตั้งชื่อเลียนแบบคำสั่งใน whitelist
    if os.path.basename(program_arg) != program_arg or program_arg != program:
        return False, "ต้องใช้ชื่อคำสั่งใน whitelist โดยไม่ระบุ path"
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

    # Reading commands must not expose local credentials, including through symlinks.
    if program in {"cat", "head", "tail", "wc"}:
        for token in parts[1:]:
            if token == "-" or token.startswith("-"):
                continue
            sensitive_reason = _sensitive_path_reason(token, cwd=cwd)
            if sensitive_reason:
                return False, f"ห้ามอ่านไฟล์/ปลายทางที่อาจมีข้อมูลลับ: {sensitive_reason}"

    # GNU `date -f/--file` includes invalid input lines in its diagnostics.
    # Check the path behind those options as carefully as cat/head/tail.
    if program == "date":
        date_args = parts[1:]
        for index, token in enumerate(date_args):
            path_argument = None
            if token in {"-f", "--file"} and index + 1 < len(date_args):
                path_argument = date_args[index + 1]
            elif token.casefold().startswith("--file="):
                path_argument = token.split("=", 1)[1]
            elif token.startswith("-f") and len(token) > 2:
                path_argument = token[2:].lstrip("=")
            if path_argument and path_argument != "-":
                sensitive_reason = _sensitive_path_reason(path_argument, cwd=cwd)
                if sensitive_reason:
                    return False, f"ห้ามอ่านไฟล์/ปลายทางที่อาจมีข้อมูลลับ: {sensitive_reason}"

    if program == "wc" and any(
        token.casefold() == "--files0-from" or token.casefold().startswith("--files0-from=")
        for token in parts[1:]
    ):
        return False, "wc --files0-from can read indirect paths and is not allowed in Safe Shell"

    # Commands that enumerate processes can expose this app's environment with `ps e`.
    if program == "ps":
        ps_arguments = tuple(token.casefold() for token in parts[1:])
        if ps_arguments not in PS_SAFE_ARGUMENTS:
            return False, "อนุญาตเฉพาะรูปแบบ ps แบบ read-only ที่ไม่แสดง environment"

    # ตรวจเฉพาะคำสั่ง — ใช้ allowlist ย่อยเพื่อกัน git push/commit และ gh mutations.
    if program == "git":
        if len(parts) < 2:
            return False, "git ต้องมีคำสั่งย่อย เช่น git status"
        sub = parts[1].lower()
        if sub in GIT_BLOCKED_SUBCOMMANDS:
            return False, f"git {sub} ยังไม่อนุญาตในโหมดปลอดภัยครับ"
        if sub not in GIT_READ_ONLY_SUBCOMMANDS:
            return False, f"git {sub} ไม่อยู่ในรายการย่อยแบบ read-only"
        if sub == "--help" or any(token.casefold() in {"--help", "-h"} for token in parts[2:]):
            return False, "git help may launch a configured man viewer and is not allowed in Safe Shell"
        if sub in {"--version", "version"} and len(parts) > 2:
            return False, "git version does not accept additional arguments in Safe Shell"
        if sub in {"log", "show", "shortlog", "rev-list"}:
            for token in parts[2:]:
                option = token.casefold()
                # Signature pretty-placeholders (%G?, %GS, %GK, %GF, %GP, %GT)
                # can execute a repository-configured GPG verifier. Do not let
                # callers select arbitrary built-in or named pretty formats.
                if option.startswith(("--for", "--pre")):
                    return False, "git signature/pretty-format options are not allowed in Safe Shell"
        if sub == "blame" and any(token.casefold().startswith("--con") for token in parts[2:]):
            return False, "git blame --contents can read arbitrary local files and is not allowed in Safe Shell"
        if sub == "grep" and any(
            token.casefold() in {"-f", "--file"}
            or token.casefold().startswith("--fil")
            or (token.startswith("-f") and len(token) > 2)
            for token in parts[2:]
        ):
            return False, "git grep pattern files can read arbitrary local files and are not allowed in Safe Shell"
        if sub in {"diff", "log", "show", "grep", "blame", "cat-file"}:
            for token in parts[2:]:
                option = token.split("=", 1)[0].lower()
                if (
                    option in {
                        "--output", "-o", "--ext-diff", "--textconv", "--open-files-in-pager",
                        "--show-signature",
                    }
                    or (token.startswith("-o") and not token.startswith("--"))
                ):
                    return False, "git output/external command options are not allowed in Safe Shell"
                if sub in {"diff", "grep"} and option == "--no-index":
                    return False, "git --no-index can read arbitrary paths and is not allowed in Safe Shell"
                if sub == "cat-file" and option in {"--filters", "--textconv"}:
                    return False, "git cat-file conversion filters are not allowed in Safe Shell"
    if program == "gh":
        if len(parts) == 2 and parts[1].casefold() in {"--version", "version", "--help", "help"}:
            return True, "ok"
        if len(parts) < 3:
            return False, "gh ต้องมีคำสั่งย่อยแบบอ่านอย่างเดียว เช่น gh pr list"
        group, sub = parts[1].casefold(), parts[2].casefold()
        if sub not in GH_READ_ONLY_SUBCOMMANDS.get(group, set()):
            return False, f"gh {group} {sub} ไม่อยู่ในรายการย่อยแบบ read-only"
        if any(token.casefold() in {"-w", "--web", "--log"} for token in parts[3:]):
            return False, "gh browser/log actions are not allowed in Safe Shell"
    if program == "ping":
        ping_args = parts[1:]
        for index, token in enumerate(ping_args):
            if token.casefold() in {"-p", "--pattern"} or token.casefold().startswith("--pattern=") or (
                token.startswith("-p") and not token.startswith("--")
            ):
                return False, "ping payload pattern is not allowed in Safe Shell"
            if token.casefold() in {"--flood", "--flood=1"} or (
                token.startswith("-") and not token.startswith("--") and "f" in token[1:]
            ):
                return False, "ping โหมดถล่ม (-f) ไม่อนุญาต"
            count_value = None
            if token.casefold() in {"-c", "--count"} and index + 1 < len(ping_args):
                count_value = ping_args[index + 1]
            elif re.fullmatch(r"-c\d+", token, re.I):
                count_value = token[2:]
            elif token.casefold().startswith("--count="):
                count_value = token.split("=", 1)[1]
            if count_value is not None and count_value.isdigit() and int(count_value) > 100:
                return False, "ping จำกัดไม่เกิน 100 packet ต่อคำสั่ง"

    return True, "ok"


# ---------------------------------------------------------------
# 3) รันคำสั่ง
# ---------------------------------------------------------------
def _sandbox_preexec(
    cpu_seconds: int = TIMEOUT_SECONDS,
    file_size_bytes: int = 5 * 1024 * 1024,
):
    """
    จำกัดสิทธิ์ของโปรเซสลูก (Linux/Termux เท่านั้น)
    - CPU จำกัดตามระยะเวลาที่ผู้เรียกกำหนด
    - ขนาดไฟล์จำกัดตามชนิดงาน (shell ปกติ 5 MB)
    - ห้ามสร้างโปรเซสใหม่เกิน 20 ตัว (กัน fork bomb)
    ถ้าเครื่องไม่รองรับ (เช่น Windows) จะข้ามไปเงียบ ๆ
    """
    try:
        import resource  # มีเฉพาะ Unix

        cpu_limit = max(1, int(cpu_seconds))
        resource.setrlimit(resource.RLIMIT_CPU, (cpu_limit, cpu_limit + 1))
        file_limit = max(1024 * 1024, int(file_size_bytes))
        resource.setrlimit(resource.RLIMIT_FSIZE, (file_limit, file_limit))
        try:
            resource.setrlimit(resource.RLIMIT_NPROC, (20, 20))
        except (ValueError, OSError):
            pass
    except Exception:  # noqa: BLE001 — sandbox เป็นของแถม ไม่ใช่เงื่อนไขรัน
        pass


def _read_pipe(stream, chunks: queue.Queue) -> None:
    """อ่าน stdout ทีละชิ้นโดยมี queue จำกัดขนาด เพื่อคุม RAM"""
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


def _stop_process(proc: subprocess.Popen) -> None:
    """หยุดโปรเซสและลูก ๆ ของมัน (Safe Shell ใช้กลุ่มโปรเซสแยกบน POSIX)"""
    try:
        if os.name == "posix":
            # หยุดทั้งกลุ่ม แม้โปรเซสหลักออกไปแล้วแต่ลูกยังเปิด pipe ค้าง
            os.killpg(proc.pid, signal.SIGKILL)
        elif proc.poll() is None:
            proc.kill()
    except ProcessLookupError:
        if proc.poll() is None:
            try:
                proc.kill()
            except OSError:
                pass
    except OSError:
        if proc.poll() is None:
            try:
                proc.kill()
            except OSError:
                pass


def _safe_command_environment() -> dict[str, str]:
    """Keep the caller's locale but never resolve helper programs through its PATH."""
    env = os.environ.copy()
    env["PATH"] = SAFE_EXECUTABLE_PATH
    env["PAGER"] = "cat"
    env["GH_PAGER"] = "cat"
    env["GH_PROMPT_DISABLED"] = "1"
    env.pop("BROWSER", None)
    return env


def _resolve_executable(program: str) -> str | None:
    """Resolve an approved executable only from fixed system/package locations."""
    if program not in ALLOWED_COMMANDS:
        return None
    resolved = shutil.which(program, path=SAFE_EXECUTABLE_PATH)
    if not resolved or not os.path.isfile(resolved) or not os.access(resolved, os.X_OK):
        return None
    return os.path.abspath(resolved)


def _safe_git_environment() -> dict[str, str]:
    """Remove caller-controlled Git overrides and disable common side effects for Git and gh."""
    env = _safe_command_environment()
    for name in tuple(env):
        if name.upper().startswith("GIT_"):
            env.pop(name, None)
    env.update({
        "GIT_OPTIONAL_LOCKS": "0",
        "GIT_TERMINAL_PROMPT": "0",
        "GIT_PAGER": "cat",
        "GIT_CONFIG_COUNT": "5",
        "GIT_CONFIG_KEY_0": "core.fsmonitor",
        "GIT_CONFIG_VALUE_0": "false",
        "GIT_CONFIG_KEY_1": "core.pager",
        "GIT_CONFIG_VALUE_1": "cat",
        "GIT_CONFIG_KEY_2": "interactive.diffFilter",
        "GIT_CONFIG_VALUE_2": "",
        "GIT_CONFIG_KEY_3": "log.showSignature",
        "GIT_CONFIG_VALUE_3": "false",
        # A repo can configure `format.pretty` with signature placeholders that
        # make an ordinary `git log` execute the configured GPG verifier.
        "GIT_CONFIG_KEY_4": "format.pretty",
        "GIT_CONFIG_VALUE_4": "medium",
    })
    return env


def _git_filter_override_args(
    cwd: str | None = None,
    timeout: float = GIT_FILTER_QUERY_TIMEOUT_SECONDS,
) -> tuple[list[str] | None, str | None]:
    """Find configured Git filter drivers and neutralize their external commands.

    `git status` and `git diff` can invoke repository-configured clean/process
    filters while reading a worktree. Query key names only (never values), with
    bounded time/output, then override each discovered driver on the command line.
    Fail closed if the config cannot be inspected safely.
    """
    executable = _resolve_executable("git")
    if not executable:
        return None, "git_filter_config_unavailable"
    try:
        timeout_seconds = min(
            GIT_FILTER_QUERY_TIMEOUT_SECONDS,
            max(0.05, float(timeout)),
        )
    except (TypeError, ValueError):
        timeout_seconds = GIT_FILTER_QUERY_TIMEOUT_SECONDS

    kwargs = {
        "stdin": subprocess.DEVNULL,
        "stdout": subprocess.PIPE,
        "stderr": subprocess.DEVNULL,
        "cwd": cwd or None,
        "bufsize": 0,
        "shell": False,
        "executable": executable,
        "env": _safe_git_environment(),
    }
    if os.name == "posix":
        kwargs["preexec_fn"] = partial(
            _sandbox_preexec,
            cpu_seconds=max(1, int(timeout_seconds) + 1),
            file_size_bytes=1024 * 1024,
        )
        kwargs["start_new_session"] = True

    proc = None
    reader = None
    output = bytearray()
    failure = None
    try:
        proc = subprocess.Popen(
            [executable, "config", "--null", "--name-only", "--get-regexp", r"^filter\."],
            **kwargs,
        )
        chunks: queue.Queue = queue.Queue(maxsize=4)
        reader = threading.Thread(target=_read_pipe, args=(proc.stdout, chunks), daemon=True)
        reader.start()
        deadline = time.monotonic() + timeout_seconds
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0 and failure is None:
                failure = "git_filter_config_timeout"
                _stop_process(proc)
            try:
                chunk = chunks.get(timeout=0.1 if failure else min(0.1, max(0.01, remaining)))
            except queue.Empty:
                if proc.poll() is not None and not reader.is_alive():
                    break
                continue
            if chunk is None:
                break
            if failure:
                continue
            if len(output) + len(chunk) > GIT_FILTER_CONFIG_MAX_BYTES:
                failure = "git_filter_config_too_large"
                _stop_process(proc)
                continue
            output.extend(chunk)

        if proc.poll() is None:
            _stop_process(proc)
        try:
            returncode = proc.wait(timeout=1.0)
        except subprocess.TimeoutExpired:
            _stop_process(proc)
            returncode = proc.wait(timeout=1.0)
        if failure:
            return None, failure
        if returncode not in {0, 1} or (returncode == 1 and output):
            return None, "git_filter_config_query_failed"

        try:
            names = [name.decode("utf-8") for name in bytes(output).split(b"\0") if name]
        except UnicodeDecodeError:
            return None, "git_filter_config_key_invalid"

        drivers: set[str] = set()
        filter_fields = {"clean", "smudge", "process", "required"}
        for name in names:
            section, separator, field = name.rpartition(".")
            if not separator or field.casefold() not in filter_fields:
                continue
            if not section.casefold().startswith("filter."):
                return None, "git_filter_config_key_invalid"
            driver = section[len("filter."):]
            if not driver or len(driver) > 100 or not re.fullmatch(r"[A-Za-z0-9_.-]+", driver):
                return None, "git_filter_config_key_unsupported"
            drivers.add(driver)

        arguments = []
        for driver in sorted(drivers, key=str.casefold):
            for field, value in (("clean", ""), ("smudge", ""), ("process", ""), ("required", "false")):
                arguments.extend(("-c", f"filter.{driver}.{field}={value}"))
        return arguments, None
    except (OSError, ValueError, subprocess.SubprocessError):
        return None, "git_filter_config_query_failed"
    finally:
        if proc is not None and proc.poll() is None:
            _stop_process(proc)
            try:
                proc.wait(timeout=1.0)
            except (subprocess.TimeoutExpired, OSError):
                pass
        if proc is not None and proc.stdout is not None:
            try:
                proc.stdout.close()
            except (OSError, ValueError):
                pass
        if reader is not None and reader is not threading.current_thread():
            reader.join(timeout=0.2)


def run(command: str, cwd: str | None = None, timeout: int = TIMEOUT_SECONDS) -> dict:
    """
    รันคำสั่งที่ผ่านการตรวจแล้ว โดยจำกัดเวลาและ RAM ของ output ระหว่างอ่าน
    คืน {"ok", "blocked", "output", "returncode", "reason"}
    ไม่ throw exception ออกไป — ให้ผู้เรียกจัดการข้อความได้ง่าย
    """
    allowed, reason = check_command(command, cwd=cwd)
    if not allowed:
        _log_history(command, blocked=True, reason=reason)
        return {"ok": False, "blocked": True, "output": "", "output_bytes": 0, "returncode": None, "reason": reason}

    try:
        parts = shlex.split(command, posix=True)
    except ValueError as exc:
        return {"ok": False, "blocked": True, "output": "", "output_bytes": 0, "returncode": None, "reason": str(exc)}

    try:
        timeout_seconds = min(TIMEOUT_SECONDS, max(0.1, float(timeout)))
    except (TypeError, ValueError):
        timeout_seconds = float(TIMEOUT_SECONDS)
    deadline = time.monotonic() + timeout_seconds

    executable = _resolve_executable(parts[0])
    if not executable:
        reason = f"ไม่พบคำสั่ง '{parts[0]}' ใน trusted system PATH"
        _log_history(command, blocked=False, reason=reason)
        return {
            "ok": False, "blocked": False, "output": "", "returncode": None,
            "reason": reason, "output_bytes": 0,
        }

    git_subcommand = parts[1].casefold() if parts[0] == "git" and len(parts) > 1 else ""
    git_filter_args = []
    if git_subcommand in {"status", "diff"}:
        remaining = deadline - time.monotonic()
        filter_args, filter_error = _git_filter_override_args(cwd, timeout=remaining)
        if filter_error:
            reason = "Git filter configuration could not be neutralized safely; command was not run"
            _log_history(command, blocked=True, reason=reason)
            return {
                "ok": False, "blocked": True, "output": "", "output_bytes": 0,
                "returncode": None, "reason": reason,
            }
        git_filter_args = filter_args or []
        parts = [parts[0], *git_filter_args, *parts[1:]]

    if git_subcommand in {"diff", "log", "show"}:
        subcommand_index = 1 + len(git_filter_args)
        parts[subcommand_index + 1:subcommand_index + 1] = ["--no-ext-diff", "--no-textconv"]
    if time.monotonic() >= deadline:
        reason = f"timeout {timeout_seconds:g}s"
        _log_history(command, blocked=False, reason=reason)
        return {
            "ok": False, "blocked": False, "output": "", "output_bytes": 0,
            "returncode": None, "reason": reason,
        }

    kwargs = {
        "stdout": subprocess.PIPE,
        "stderr": subprocess.STDOUT,
        "stdin": subprocess.DEVNULL,
        "cwd": cwd or None,
        "bufsize": 0,
        "shell": False,
        "executable": executable,
        "env": _safe_git_environment() if parts[0] in {"git", "gh"} else _safe_command_environment(),
    }
    if os.name == "posix":
        kwargs["preexec_fn"] = _sandbox_preexec
        kwargs["start_new_session"] = True

    proc = None
    reader = None
    output = bytearray()
    captured_output_bytes = 0
    timed_out = False
    over_limit = False
    try:
        proc = subprocess.Popen(parts, **kwargs)
        chunks: queue.Queue = queue.Queue(maxsize=4)
        reader = threading.Thread(target=_read_pipe, args=(proc.stdout, chunks), daemon=True)
        reader.start()
        cleanup_deadline = None

        while True:
            now = time.monotonic()
            remaining = deadline - now
            if cleanup_deadline and now >= cleanup_deadline:
                break
            if remaining <= 0 and not timed_out and not over_limit:
                timed_out = True
                cleanup_deadline = now + 2.0
                _stop_process(proc)

            try:
                chunk = chunks.get(timeout=min(0.1, max(0.01, remaining)))
            except queue.Empty:
                if cleanup_deadline and time.monotonic() >= cleanup_deadline:
                    break
                if proc.poll() is not None and not reader.is_alive():
                    break
                continue

            if chunk is None:
                break
            captured_output_bytes += len(chunk)
            if over_limit or timed_out:
                continue  # ทิ้งส่วนที่เหลือหลังหยุดโปรเซส ไม่สะสมใน RAM

            available = MAX_OUTPUT_BYTES - len(output)
            if len(chunk) > available:
                output.extend(chunk[:available])
                over_limit = True
                cleanup_deadline = time.monotonic() + 2.0
                _stop_process(proc)
            else:
                output.extend(chunk)

        if timed_out or over_limit:
            _stop_process(proc)
        try:
            returncode = proc.wait(timeout=1.0)
        except subprocess.TimeoutExpired:
            _stop_process(proc)
            returncode = proc.wait(timeout=1.0)
        if proc.stdout:
            proc.stdout.close()
        if reader:
            reader.join(timeout=0.2)

        text = bytes(output).decode("utf-8", "replace")
        if over_limit:
            text += chr(10) + f"…(หยุดคำสั่งเมื่อ output เกิน {MAX_OUTPUT_BYTES} ไบต์)"
            reason = "output_limit"
        elif timed_out:
            text += chr(10) + f"…(หยุดคำสั่งเมื่อครบ {timeout_seconds:g} วินาที)"
            reason = f"timeout {timeout_seconds:g}s"
        else:
            reason = "ok" if returncode == 0 else f"exit {returncode}"

        _log_history(command, blocked=False, reason=reason, returncode=returncode)
        return {
            "ok": returncode == 0 and not over_limit and not timed_out,
            "blocked": False,
            "output": text.rstrip(),
            "output_bytes": captured_output_bytes,
            "returncode": returncode,
            "reason": reason,
        }
    except FileNotFoundError:
        return {
            "ok": False,
            "blocked": False,
            "output": "",
            "returncode": None,
            "reason": f"ไม่พบคำสั่ง '{parts[0]}' ใน trusted system PATH",
            "output_bytes": captured_output_bytes,
        }
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        if proc is not None:
            _stop_process(proc)
            try:
                proc.wait(timeout=1.0)
            except (subprocess.TimeoutExpired, OSError):
                pass
        return {
            "ok": False,
            "blocked": False,
            "output": bytes(output).decode("utf-8", "replace"),
            "output_bytes": captured_output_bytes,
            "returncode": None,
            "reason": str(exc),
        }


# ---------------------------------------------------------------
# 4) ประวัติการรัน (ตรวจย้อนหลังได้)
# ---------------------------------------------------------------
def _history_path() -> str:
    return os.path.join(C.MEMORY_DIR, "shell_history.json")


def _history_label(command: str) -> str:
    """บันทึกชื่อคำสั่ง แต่ไม่เก็บ argument ที่อาจมีข้อมูลส่วนตัวหรือ URL"""
    try:
        parts = shlex.split(str(command or ""), posix=True)
    except ValueError:
        parts = []
    if not parts:
        return "[invalid command]"
    name = os.path.basename(parts[0])
    return name if len(parts) == 1 else f"{name} [arguments redacted]"


_HISTORY_LOCK = threading.RLock()


def _log_history(command: str, blocked: bool, reason: str, returncode=None) -> None:
    """Atomically store only the executable label, never command arguments."""
    try:
        C.ensure_memory_dir()
        path = _history_path()
        with _HISTORY_LOCK:
            history_items = []
            try:
                with open(path, "r", encoding="utf-8") as handle:
                    loaded = json.load(handle)
                if isinstance(loaded, list):
                    history_items = [item for item in loaded if isinstance(item, dict)]
            except (OSError, UnicodeDecodeError, json.JSONDecodeError):
                pass
            history_items.append({
                "time": C.stamp(),
                "command": _history_label(command),
                "blocked": blocked,
                "reason": reason,
                "returncode": returncode,
            })
            history_items = history_items[-HISTORY_LIMIT:]
            fd, temporary = tempfile.mkstemp(
                prefix=".shell-history-", suffix=".json.tmp", dir=os.path.dirname(path),
            )
            try:
                try:
                    os.fchmod(fd, 0o600)
                except (AttributeError, OSError):
                    pass
                with os.fdopen(fd, "w", encoding="utf-8") as handle:
                    json.dump(history_items, handle, ensure_ascii=False, indent=2)
                    handle.write("\n")
                    handle.flush()
                    os.fsync(handle.fileno())
                os.replace(temporary, path)
                try:
                    os.chmod(path, 0o600)
                except OSError:
                    pass
            except Exception:
                try:
                    os.close(fd)
                except OSError:
                    pass
                try:
                    os.remove(temporary)
                except OSError:
                    pass
                raise
    except (OSError, TypeError, ValueError):
        pass


def history(limit: int = 10) -> list[dict]:
    """Read recent command metadata, with a bounded caller-controlled result size."""
    try:
        count = max(0, min(int(limit), HISTORY_LIMIT))
    except (TypeError, ValueError):
        count = 10
    if not count:
        return []
    path = _history_path()
    try:
        with open(path, "r", encoding="utf-8") as handle:
            data = json.load(handle)
        return [item for item in data if isinstance(item, dict)][-count:] if isinstance(data, list) else []
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return []


def policy_text() -> str:
    """อธิบายนโยบายให้ผู้ใช้เห็น (ใช้ใน /help หรือ /shell)"""
    allowed = ", ".join(sorted(ALLOWED_COMMANDS))
    return (
        "🛡️ นโยบาย Safe Shell ของผม\n"
        f"   ✅ อนุญาต: {allowed}\n"
        "   ❌ บล็อก: curl, rm, sudo, su, mkfs, dd, shutdown, reboot, chmod 777,\n"
        "      การเขียนทับ /dev/…, fork bomb, คำสั่งต่อด้วย ; | &&, Git/GitHub ที่เขียนหรือแก้ไข,\n"
        "      การอ่าน settings.local/ไฟล์คีย์ และ ps ที่แสดง environment\n"
        f"   ⏱️ จำกัดเวลา: {TIMEOUT_SECONDS} วินาที และ output: {MAX_OUTPUT_BYTES} ไบต์\n"
        "   🧪 ใช้ resource limit ของระบบช่วยกำกับ (Linux/Termux)\n"
        "   🤖 งานอัตโนมัติรับเฉพาะแผน read-only ที่รู้จัก; ไม่ประกอบ shell command จากข้อความผู้ใช้\n"
        "   📊 วัดเวลา/CPU/RAM ที่ระบบรายงานและอัตราสำเร็จ; เก็บเฉพาะสรุป ไม่เก็บคำสั่ง/เป้าหมาย\n"
        "   🧹 ล้างไฟล์ temp ของ RCMB ใช้ /cleanup (ดูรายการก่อนยืนยัน) — ไม่เปิด rm ทั่วไป\n"
        "   📝 ประวัติ shell เก็บชื่อคำสั่ง แต่ไม่เก็บ arguments/URL"
    )


# ===============================================================
# Autonomous, bounded task runner
# ===============================================================
def is_shell_command_attempt(text: str) -> bool:
    """Distinguish a direct shell attempt from a natural-language task request."""
    raw = str(text or "")
    if any(char in raw for char in ";|&`$(){}<>\n\r"):
        return True
    try:
        parts = shlex.split(raw, posix=True)
    except ValueError:
        return True
    if not parts:
        return False
    first = parts[0].casefold()
    return (
        first in ALLOWED_COMMANDS
        or first in FORBIDDEN_TOKENS
        or "/" in first
        or "\\" in first
        or raw.count('"') % 2 == 1
        or raw.count("'") % 2 == 1
    )


def _has_task_term(text: str, term: str) -> bool:
    term = term.casefold()
    if term.isascii():
        return re.search(r"(?<![a-z0-9_])" + re.escape(term) + r"(?![a-z0-9_])", text) is not None
    return term in text


def _has_any_task_term(text: str, terms: tuple[str, ...]) -> bool:
    return any(_has_task_term(text, term) for term in terms)


def _task_step(kind: str, label: str, command: str = "", stability_key: str = "") -> dict:
    step = {"kind": kind, "label": label}
    if command:
        step["command"] = command
    if stability_key:
        step["stability_key"] = stability_key
    return step


def _task_plan(task: str, label: str, confidence: float, steps: list[dict]) -> dict:
    return {
        "status": "planned",
        "task": task,
        "label": label,
        "confidence": confidence,
        "steps": [dict(step) for step in steps],
    }


def plan_task(goal: str) -> dict:
    """Map a small, explicit vocabulary of requests to fixed read-only plans.

    No user text is interpolated into a command, path, environment variable or URL.
    Unknown goals do not run anything; risky/write goals are refused without prompting.
    """
    raw = str(goal or "").strip()
    if not raw:
        return {"status": "needs_clarification", "confidence": 0.0, "reason": "empty_goal"}
    if len(raw) > 300:
        return {"status": "blocked", "confidence": 0.0, "reason": "goal_too_long"}
    text = " ".join(raw.casefold().split())

    english_risk = tuple(word for word in TASK_UNSAFE_WORDS if word.isascii())
    thai_risk = tuple(word for word in TASK_UNSAFE_WORDS if not word.isascii())
    if _has_any_task_term(text, english_risk) or any(term in text for term in thai_risk):
        return {
            "status": "blocked",
            "confidence": 1.0,
            "reason": "autonomous_mode_is_read_only",
        }

    wants_resources = _has_any_task_term(text, (
        "resource", "resources", "resource usage", "cpu", "ram", "memory usage", "ทรัพยากร", "วัดเครื่อง",
    ))
    wants_stability = _has_any_task_term(text, (
        "stability", "stable", "repeatability", "benchmark shell", "เสถียร", "ทดสอบซ้ำ",
    ))
    wants_selftest = _has_any_task_term(text, (
        "selftest", "self test", "run tests", "run test", "test suite", "ทดสอบระบบ", "รันทดสอบ", "ตรวจระบบ",
    ))
    wants_overview = _has_any_task_term(text, (
        "project overview", "overview project", "inspect project", "inspect repo", "inspect repository",
        "analyze repo", "analyse repo", "project audit", "repo overview", "check repository",
        "ตรวจโปรเจกต์", "ตรวจ repository", "วิเคราะห์โปรเจกต์", "สรุปโปรเจกต์", "ภาพรวมโปรเจกต์",
        "ดูภาพรวม repo", "สำรวจโปรเจกต์", "สำรวจ repo",
    ))
    wants_status = _has_any_task_term(text, (
        "status", "git status", "repository state", "repo status", "project status", "สถานะ", "ดูสถานะ",
    ))

    if wants_resources and wants_stability:
        return _task_plan("health_benchmark", "วัดเสถียรภาพและทรัพยากร shell", 0.97, [
            _task_step("resource_snapshot", "เก็บทรัพยากรก่อนทดสอบ"),
            _task_step("shell", "ตำแหน่งทำงาน รอบ 1", "pwd", "pwd"),
            _task_step("shell", "Git version รอบ 1", "git --version", "git"),
            _task_step("shell", "ตำแหน่งทำงาน รอบ 2", "pwd", "pwd"),
            _task_step("shell", "Git version รอบ 2", "git --version", "git"),
            _task_step("shell", "ตำแหน่งทำงาน รอบ 3", "pwd", "pwd"),
            _task_step("shell", "Git version รอบ 3", "git --version", "git"),
        ])
    if wants_stability:
        return _task_plan("stability_benchmark", "ทดสอบความเสถียรของคำสั่ง shell", 0.96, [
            _task_step("shell", "ตำแหน่งทำงาน รอบ 1", "pwd", "pwd"),
            _task_step("shell", "Git version รอบ 1", "git --version", "git"),
            _task_step("shell", "ตำแหน่งทำงาน รอบ 2", "pwd", "pwd"),
            _task_step("shell", "Git version รอบ 2", "git --version", "git"),
            _task_step("shell", "ตำแหน่งทำงาน รอบ 3", "pwd", "pwd"),
            _task_step("shell", "Git version รอบ 3", "git --version", "git"),
        ])
    if wants_selftest:
        return _task_plan("selftest", "รัน self-test ของ AI Again", 0.99, [
            _task_step("selftest", "ชุดทดสอบทั้งหมด (แยก process)"),
        ])
    if wants_resources:
        return _task_plan("resource_snapshot", "วัดทรัพยากรเครื่องและ process", 0.96, [
            _task_step("resource_snapshot", "เก็บภาพทรัพยากรระบบ"),
        ])
    if wants_overview:
        return _task_plan("project_overview", "สำรวจภาพรวม repository แบบ read-only", 0.96, [
            _task_step("shell", "ตำแหน่งทำงาน", "pwd"),
            _task_step("shell", "ไฟล์ระดับบน", "ls -la"),
            _task_step("shell", "สถานะ Git", "git status --short"),
            _task_step("shell", "สรุปความต่าง", "git diff --stat"),
            _task_step("shell", "commit ล่าสุด", "git log -1 --oneline"),
        ])
    if wants_status:
        return _task_plan("repository_status", "ตรวจสถานะ repository แบบ read-only", 0.98, [
            _task_step("shell", "สถานะ Git", "git status --short"),
            _task_step("shell", "สรุปความต่าง", "git diff --stat"),
        ])
    return {
        "status": "needs_clarification",
        "confidence": 0.0,
        "reason": "unsupported_goal",
    }


def _usage_rss_mb(usage) -> float | None:
    if usage is None:
        return None
    try:
        value = float(usage.ru_maxrss)
        scale = 1024 * 1024 if sys.platform == "darwin" else 1024
        return round(value / scale, 2) if value > 0 else None
    except (AttributeError, TypeError, ValueError):
        return None


def _resource_snapshot(cwd: str | None = None) -> dict:
    """Best-effort local resource snapshot; unavailable metrics remain None."""
    snapshot = {
        "process_cpu_seconds": round(time.process_time(), 4),
        "child_cpu_seconds": None,
        "process_rss_mb": None,
        "process_peak_rss_mb": None,
        "child_peak_rss_mb": None,
        "load_1m": None,
        "memory_available_mb": None,
        "disk_free_mb": None,
    }
    try:
        with open("/proc/self/status", "r", encoding="ascii", errors="ignore") as handle:
            for line in handle:
                if line.startswith("VmRSS:"):
                    snapshot["process_rss_mb"] = round(int(line.split()[1]) / 1024, 2)
                    break
    except (OSError, ValueError, IndexError):
        pass
    try:
        with open("/proc/meminfo", "r", encoding="ascii", errors="ignore") as handle:
            for line in handle:
                if line.startswith("MemAvailable:"):
                    snapshot["memory_available_mb"] = round(int(line.split()[1]) / 1024, 2)
                    break
    except (OSError, ValueError, IndexError):
        pass
    try:
        snapshot["load_1m"] = round(float(os.getloadavg()[0]), 2)
    except (AttributeError, OSError):
        pass
    try:
        snapshot["disk_free_mb"] = round(shutil.disk_usage(cwd or C.BASE_DIR).free / (1024 * 1024), 2)
    except OSError:
        pass
    try:
        import resource

        own = resource.getrusage(resource.RUSAGE_SELF)
        children = resource.getrusage(resource.RUSAGE_CHILDREN)
        snapshot["process_peak_rss_mb"] = _usage_rss_mb(own)
        snapshot["child_peak_rss_mb"] = _usage_rss_mb(children)
        snapshot["child_cpu_seconds"] = round(float(children.ru_utime + children.ru_stime), 4)
    except (ImportError, AttributeError, OSError, ValueError):
        pass
    return snapshot


def _delta(after: float | None, before: float | None) -> float | None:
    if after is None or before is None:
        return None
    return round(max(0.0, float(after) - float(before)), 4)


_TASK_ANSI_RE = re.compile(r"\x1b(?:\[[0-?]*[ -/]*[@-~]|\][^\x07]*(?:\x07|\x1b\\))")
_TASK_BIDI = frozenset("\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069\u200e\u200f\u200b")


def clean_task_output(value: object, limit: int = TASK_STEP_OUTPUT_BYTES) -> str:
    """Strip terminal controls and bidi overrides from external command output."""
    text = _TASK_ANSI_RE.sub("", str(value or ""))
    visible = []
    for char in text:
        if char in _TASK_BIDI or unicodedata.category(char) in {"Cc", "Cs"}:
            if char in "\n\t\r":
                visible.append("\n" if char in "\r\n" else " ")
            continue
        visible.append(char)
    cleaned = "".join(visible).strip()
    if len(cleaned.encode("utf-8", "replace")) > limit:
        encoded = cleaned.encode("utf-8", "replace")[:max(0, limit - 24)]
        cleaned = encoded.decode("utf-8", "ignore").rstrip() + "\n…(ตัด output)"
    return cleaned


def _resource_line(snapshot: dict) -> str:
    fields = []
    if snapshot.get("process_rss_mb") is not None:
        fields.append(f"RAM process {snapshot['process_rss_mb']:.1f} MiB")
    if snapshot.get("memory_available_mb") is not None:
        fields.append(f"RAM ว่างทั้งเครื่อง {snapshot['memory_available_mb']:.0f} MiB")
    if snapshot.get("load_1m") is not None:
        fields.append(f"load 1m {snapshot['load_1m']:.2f}")
    if snapshot.get("disk_free_mb") is not None:
        fields.append(f"disk ว่าง {snapshot['disk_free_mb']:.0f} MiB")
    return " · ".join(fields) or "ระบบนี้เปิดเผย resource metrics ได้จำกัด"


def _run_selftest_step(timeout_seconds: float) -> dict:
    """Run only the project's fixed self-test entry point, isolated from the live process."""
    root = os.path.realpath(C.BASE_DIR)
    script = os.path.realpath(os.path.join(root, "main.py"))
    try:
        if os.path.commonpath((root, script)) != root or not os.path.isfile(script):
            return {"ok": False, "blocked": False, "reason": "selftest_entry_not_found", "output": "", "returncode": None, "output_bytes": 0}
    except ValueError:
        return {"ok": False, "blocked": False, "reason": "selftest_entry_not_found", "output": "", "returncode": None, "output_bytes": 0}

    timeout_seconds = min(TASK_BUDGET_SECONDS, max(0.1, float(timeout_seconds)))
    proc = None
    timed_out = False
    try:
        with tempfile.TemporaryFile(mode="w+b") as output_file:
            kwargs = {
                "stdin": subprocess.DEVNULL,
                "stdout": output_file,
                "stderr": subprocess.STDOUT,
                "cwd": root,
                "bufsize": 0,
                "shell": False,
            }
            if os.name == "posix":
                kwargs["preexec_fn"] = partial(
                    _sandbox_preexec,
                    cpu_seconds=max(1, int(timeout_seconds)),
                    file_size_bytes=100 * 1024 * 1024,
                )
                kwargs["start_new_session"] = True
            proc = subprocess.Popen([sys.executable, script, "--selftest"], **kwargs)
            try:
                returncode = proc.wait(timeout=timeout_seconds)
            except subprocess.TimeoutExpired:
                timed_out = True
                _stop_process(proc)
                try:
                    returncode = proc.wait(timeout=2.0)
                except subprocess.TimeoutExpired:
                    returncode = proc.poll()
            output_file.flush()
            output_file.seek(0, os.SEEK_END)
            output_bytes = output_file.tell()
            output_file.seek(max(0, output_bytes - TASK_STEP_OUTPUT_BYTES))
            captured = output_file.read(TASK_STEP_OUTPUT_BYTES).decode("utf-8", "replace")
            reason = f"timeout {timeout_seconds:g}s" if timed_out else ("ok" if returncode == 0 else f"exit {returncode}")
            return {
                "ok": returncode == 0 and not timed_out,
                "blocked": False,
                "output": clean_task_output(captured),
                "returncode": returncode,
                "reason": reason,
                "output_bytes": output_bytes,
            }
    except (OSError, subprocess.SubprocessError) as exc:
        if proc is not None:
            _stop_process(proc)
            try:
                proc.wait(timeout=1.0)
            except (subprocess.TimeoutExpired, OSError):
                pass
        return {
            "ok": False,
            "blocked": False,
            "output": "",
            "returncode": None,
            "reason": f"selftest_runner_{type(exc).__name__}",
            "output_bytes": 0,
        }


def _task_history_path() -> str:
    return os.path.join(C.MEMORY_DIR, TASK_HISTORY_FILENAME)


def _read_task_history() -> list[dict]:
    try:
        with open(_task_history_path(), "r", encoding="utf-8") as handle:
            payload = json.load(handle)
        return [item for item in payload if isinstance(item, dict)][-TASK_HISTORY_LIMIT:] if isinstance(payload, list) else []
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return []


_TASK_HISTORY_LOCK = threading.RLock()


def _record_task_history(result: dict) -> None:
    """Persist metrics only; never store the natural-language goal or command output."""
    metrics = result.get("metrics") or {}
    entry = {
        "time": C.stamp(),
        "task": result.get("task", "unknown"),
        "status": result.get("status", "failed"),
        "confidence": result.get("confidence", 0.0),
        "planned_steps": result.get("planned_steps", 0),
        "executed_steps": result.get("executed_steps", 0),
        "successful_steps": result.get("successful_steps", 0),
        "elapsed_seconds": metrics.get("elapsed_seconds"),
        "cpu_core_percent": metrics.get("cpu_core_percent"),
        "process_cpu_seconds": metrics.get("process_cpu_seconds"),
        "child_cpu_seconds": metrics.get("child_cpu_seconds"),
        "process_peak_rss_mb": metrics.get("process_peak_rss_mb"),
        "child_peak_rss_mb": metrics.get("child_peak_rss_mb"),
        "output_bytes": metrics.get("output_bytes", 0),
        "stability_consistent": metrics.get("stability_consistent"),
    }
    try:
        C.ensure_memory_dir()
        path = _task_history_path()
        with _TASK_HISTORY_LOCK:
            history_items = _read_task_history()
            history_items.append(entry)
            history_items = history_items[-TASK_HISTORY_LIMIT:]
            directory = os.path.dirname(path)
            fd, temporary = tempfile.mkstemp(prefix=".shell-task-", suffix=".json.tmp", dir=directory)
            try:
                try:
                    os.fchmod(fd, 0o600)
                except (AttributeError, OSError):
                    pass
                with os.fdopen(fd, "w", encoding="utf-8") as handle:
                    json.dump(history_items, handle, ensure_ascii=False, indent=2)
                    handle.write("\n")
                    handle.flush()
                    os.fsync(handle.fileno())
                os.replace(temporary, path)
                try:
                    os.chmod(path, 0o600)
                except OSError:
                    pass
            except Exception:
                try:
                    os.close(fd)
                except OSError:
                    pass
                try:
                    os.remove(temporary)
                except OSError:
                    pass
                raise
    except (OSError, TypeError, ValueError):
        pass


def task_history(limit: int = 10) -> list[dict]:
    """Return recent redacted autonomous task metrics."""
    try:
        limit = max(0, min(int(limit), TASK_HISTORY_LIMIT))
    except (TypeError, ValueError):
        limit = 10
    return _read_task_history()[-limit:] if limit else []


def task_metrics_summary(limit: int = TASK_HISTORY_VIEW_LIMIT) -> dict:
    entries = task_history(limit)
    if not entries:
        return {"count": 0, "successes": 0, "success_rate": None, "avg_elapsed_seconds": None}
    successes = sum(1 for item in entries if item.get("status") == "completed")
    elapsed = [float(item["elapsed_seconds"]) for item in entries if isinstance(item.get("elapsed_seconds"), (int, float))]
    cpu = [float(item["cpu_core_percent"]) for item in entries if isinstance(item.get("cpu_core_percent"), (int, float))]
    process_peak = [float(item["process_peak_rss_mb"]) for item in entries if isinstance(item.get("process_peak_rss_mb"), (int, float))]
    child_peak = [float(item["child_peak_rss_mb"]) for item in entries if isinstance(item.get("child_peak_rss_mb"), (int, float))]
    return {
        "count": len(entries),
        "successes": successes,
        "success_rate": round(successes * 100 / len(entries), 1),
        "avg_elapsed_seconds": round(sum(elapsed) / len(elapsed), 3) if elapsed else None,
        "avg_cpu_core_percent": round(sum(cpu) / len(cpu), 1) if cpu else None,
        "process_peak_rss_mb": max(process_peak) if process_peak else None,
        "child_peak_rss_mb": max(child_peak) if child_peak else None,
        "last_status": entries[-1].get("status"),
    }


def task_metrics_text() -> str:
    summary = task_metrics_summary()
    if not summary["count"]:
        return (
            "ยังไม่มีประวัติงานอัตโนมัติครับ\n"
            "ลอง /shell auto ตรวจสถานะ repo หรือ /shell auto ทดสอบระบบ; สรุปไม่เก็บข้อความคำสั่ง"
        )
    lines = [f"📊 สถิติ Auto Shell ล่าสุด {summary['count']} งาน (ไม่เก็บเป้าหมาย/arguments)"]
    lines.append(f"   สำเร็จ {summary['successes']}/{summary['count']} ({summary['success_rate']:.1f}%) · ล่าสุด {summary['last_status']}")
    if summary.get("avg_elapsed_seconds") is not None:
        lines.append(f"   เวลาเฉลี่ย: {summary['avg_elapsed_seconds']:.3f} วินาที")
    if summary.get("avg_cpu_core_percent") is not None:
        lines.append(f"   CPU เฉลี่ยโดยประมาณ: {summary['avg_cpu_core_percent']:.1f}% ของ 1 core")
    if summary.get("process_peak_rss_mb") is not None:
        lines.append(f"   RAM process high-water: {summary['process_peak_rss_mb']:.1f} MiB")
    if summary.get("child_peak_rss_mb") is not None:
        lines.append(f"   RAM child high-water: {summary['child_peak_rss_mb']:.1f} MiB")
    lines.append("   หมายเหตุ: CPU/RAM เป็นค่าที่ระบบเปิดเผย; RSS เป็น high-water mark ไม่ใช่ RAM เพิ่มเฉพาะงานนี้")
    return "\n".join(lines)


def run_task(goal: str) -> dict:
    """Plan and run a recognized, read-only task to completion within strict budgets."""
    plan = plan_task(goal)
    if plan.get("status") != "planned":
        return plan
    if float(plan.get("confidence", 0.0)) < TASK_MIN_CONFIDENCE:
        return {"status": "needs_clarification", "confidence": plan.get("confidence", 0.0), "reason": "confidence_below_threshold"}
    steps = plan.get("steps", [])
    if len(steps) > TASK_MAX_STEPS:
        return {"status": "blocked", "confidence": plan["confidence"], "reason": "plan_step_limit"}

    cwd = os.path.realpath(C.BASE_DIR)
    before = _resource_snapshot(cwd)
    started = time.monotonic()
    step_results = []
    output_bytes = 0
    retained_output_bytes = 0
    successful_steps = 0
    status = "completed"
    stability_groups: dict[str, list[str]] = {}

    for step in steps:
        elapsed = time.monotonic() - started
        remaining = TASK_BUDGET_SECONDS - elapsed
        if remaining <= 0:
            status = "budget_exceeded"
            break
        step_started = time.monotonic()
        if step["kind"] == "shell":
            result = run(
                step["command"],
                cwd=cwd,
                timeout=min(TIMEOUT_SECONDS, TASK_STEP_TIMEOUT_SECONDS, remaining),
            )
        elif step["kind"] == "selftest":
            result = _run_selftest_step(min(TASK_BUDGET_SECONDS, remaining))
        elif step["kind"] == "resource_snapshot":
            resource_output = _resource_line(_resource_snapshot(cwd))
            result = {
                "ok": True,
                "blocked": False,
                "returncode": 0,
                "reason": "sampled",
                "output": resource_output,
                "output_bytes": len(resource_output.encode("utf-8", "replace")),
            }
        else:
            result = {"ok": False, "blocked": True, "returncode": None, "reason": "unknown_task_step", "output": "", "output_bytes": 0}

        duration = round(time.monotonic() - step_started, 3)
        raw_output = str(result.get("output") or "")
        measured_output_bytes = int(result.get("output_bytes", len(raw_output.encode("utf-8", "replace"))))
        output_bytes += max(0, measured_output_bytes)
        remaining_output = max(0, TASK_TOTAL_OUTPUT_BYTES - retained_output_bytes)
        display_output = clean_task_output(raw_output, min(TASK_STEP_OUTPUT_BYTES, remaining_output)) if remaining_output else ""
        retained_output_bytes += len(display_output.encode("utf-8", "replace"))
        step_result = {
            "label": step["label"],
            "kind": step["kind"],
            "ok": bool(result.get("ok")),
            "blocked": bool(result.get("blocked")),
            "returncode": result.get("returncode"),
            "reason": clean_task_output(result.get("reason") or "", limit=256),
            "duration_seconds": duration,
            "output_bytes": max(0, measured_output_bytes),
            "output": display_output,
        }
        if step.get("stability_key"):
            step_result["stability_key"] = step["stability_key"]
            stability_groups.setdefault(step["stability_key"], []).append(display_output)
        step_results.append(step_result)
        if result.get("ok"):
            successful_steps += 1
        else:
            status = "blocked" if result.get("blocked") else "failed"
            break

    elapsed = round(time.monotonic() - started, 3)
    after = _resource_snapshot(cwd)
    process_cpu = _delta(after.get("process_cpu_seconds"), before.get("process_cpu_seconds"))
    child_cpu = _delta(after.get("child_cpu_seconds"), before.get("child_cpu_seconds"))
    cpu_total = (process_cpu or 0.0) + (child_cpu or 0.0)
    output_consistent = None
    stability_score = None
    if plan["task"] in {"stability_benchmark", "health_benchmark"}:
        comparisons = [len(set(outputs)) == 1 for outputs in stability_groups.values() if outputs]
        output_consistent = bool(comparisons) and all(comparisons)
        stability_score = round(sum(comparisons) * 100 / len(comparisons), 1) if comparisons else 0.0
        if status == "completed" and not output_consistent:
            status = "unstable"

    if len(step_results) < len(steps) and status == "completed":
        status = "budget_exceeded"
    metrics = {
        "elapsed_seconds": elapsed,
        "process_cpu_seconds": process_cpu,
        "child_cpu_seconds": child_cpu,
        "cpu_core_percent": round(cpu_total * 100 / elapsed, 1) if elapsed > 0 else None,
        "process_rss_before_mb": before.get("process_rss_mb"),
        "process_rss_after_mb": after.get("process_rss_mb"),
        "process_peak_rss_mb": after.get("process_peak_rss_mb"),
        "child_peak_rss_mb": after.get("child_peak_rss_mb"),
        "load_1m": after.get("load_1m"),
        "memory_available_mb": after.get("memory_available_mb"),
        "disk_free_mb": after.get("disk_free_mb"),
        "output_bytes": output_bytes,
        "stability_consistent": output_consistent,
        "stability_score": stability_score,
        "resource_scope_note": "RSS is OS high-water mark; available-memory/load/disk are system snapshots, not task deltas.",
    }
    result = {
        "status": status,
        "task": plan["task"],
        "label": plan["label"],
        "confidence": plan["confidence"],
        "planned_steps": len(steps),
        "executed_steps": len(step_results),
        "successful_steps": successful_steps,
        "steps": step_results,
        "metrics": metrics,
    }
    _record_task_history(result)
    return result
