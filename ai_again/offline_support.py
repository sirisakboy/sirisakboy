# -*- coding: utf-8 -*-
"""Offline-first diagnostics, code-review hints, repair previews and install plans.

This module never runs a shell, contacts a network, executes project code or
changes source/system files. It reports local platform/cache metadata, scans
source with bounded static checks, and prints reviewable plans for the owner.
"""

from __future__ import annotations

import ast
import importlib.util
import json
import os
import platform
import re
import shlex
import shutil
import stat
import subprocess
import sys
import unicodedata

import config as C

MAX_DIAGNOSTIC_CHARS = 1200
MAX_CACHE_ENTRIES = 1000
MAX_CACHE_SCAN_ENTRIES = 1000
MAX_REVIEW_FILES = 1500
MAX_REVIEW_FILE_BYTES = 512 * 1024
MAX_REVIEW_TOTAL_BYTES = 32 * 1024 * 1024
MAX_REVIEW_FINDINGS = 150

_REVIEW_EXTENSIONS = {
    ".py", ".js", ".mjs", ".cjs", ".jsx", ".ts", ".tsx", ".mts", ".cts",
    ".json", ".jsonc", ".toml", ".yaml", ".yml", ".ini", ".cfg", ".conf",
    ".html", ".htm", ".css", ".scss", ".sass", ".less", ".svg",
    ".sh", ".bash", ".zsh", ".bat", ".ps1", ".service",
    ".kts", ".gradle", ".java", ".kt", ".swift", ".xml", ".plist",
    ".go", ".rs", ".c", ".h", ".cc", ".cpp", ".hpp", ".cs", ".php",
    ".rb", ".dart", ".vue", ".svelte", ".astro", ".lua", ".pl", ".pm",
    ".ex", ".exs", ".scala", ".sc", ".clj", ".cljs", ".cljc", ".r", ".jl",
    ".tf", ".hcl", ".sql", ".graphql", ".gql", ".proto",
}
_REVIEW_SPECIAL_FILES = {
    "dockerfile", "makefile", "procfile", "rakefile", "gemfile",
    "requirements.txt", ".gitignore", ".gitattributes", ".nvmrc", ".editorconfig",
    ".env.example", ".dev.vars.example",
}
_REVIEW_SKIP_DIRS = {
    ".git", "node_modules", "__pycache__", ".venv", "venv", "env", "memory",
    "dist", "build", "out", "target", ".next", ".nuxt", ".output",
    "coverage", ".pytest_cache", ".mypy_cache", ".ruff_cache", ".cache", ".local",
    "vendor", "Pods", ".gradle", ".idea", ".vscode", ".terraform",
}
_SECRET_ASSIGN_RE = re.compile(
    r"\b(api[_-]?key|client[_-]?secret|secret|access[_-]?token|password|passwd)"
    r"\s*[:=]\s*['\"]([^'\"]{12,})['\"]",
    re.I,
)
_JS_REVIEW_RULES = (
    (
        "JS_EVAL", re.compile(r"\beval\s*\(|\bnew\s+Function\s*\("),
        "warning", "พบ dynamic code execution",
        "หลีกเลี่ยง eval/new Function; ใช้ parser หรือ mapping แบบ allowlist",
    ),
    (
        "JS_INNERHTML", re.compile(r"\.\s*innerHTML\s*="),
        "warning", "พบการเขียน innerHTML",
        "ถ้าค่าอาจมาจากผู้ใช้ ให้ใช้ textContent/DOM API และ sanitize ตามบริบท",
    ),
    (
        "JS_EMPTY_CATCH", re.compile(r"\bcatch(?:\s*\([^)]*\))?\s*\{\s*\}"),
        "warning", "พบ catch ว่างที่อาจกลืน error",
        "บันทึก/จัดการข้อผิดพลาด หรือใส่เหตุผลชัดเจนหากตั้งใจละเลย",
    ),
    (
        "JS_DEBUGGER", re.compile(r"\bdebugger\s*;?"),
        "info", "พบ debugger statement",
        "นำ debugger ออกจาก production path หรือจำกัดไว้ใน debug build",
    ),
    (
        "JS_CONSOLE_LOG", re.compile(r"\bconsole\.(?:log|debug)\s*\("),
        "info", "พบ console debug logging",
        "ตรวจว่า log ไม่มีข้อมูลลับและใช้ logger/ระดับ log ที่เหมาะกับ production",
    ),
)

_PACKAGE_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9.+_-]{0,127}$")
_NPM_PACKAGE_RE = re.compile(
    r"^(?:@[a-z0-9][a-z0-9._-]{0,63}/)?[a-z0-9][a-z0-9._-]{0,127}$"
)
_ANSI_RE = re.compile(r"\x1b(?:\[[0-?]*[ -/]*[@-~]|\][^\x07]*(?:\x07|\x1b\\))")

_MANAGER_ALIASES = {
    "apt-get": "apt",
    "python-pip": "pip",
    "pip3": "pip",
    "termux": "pkg",
    "chocolatey": "choco",
}


def _clean(value: object, limit: int = 300) -> str:
    """Make local metadata safe for terminal display and keep work bounded."""
    safe_limit = max(0, int(limit))
    raw = str(value or "")[:safe_limit * 8]
    text = _ANSI_RE.sub("", raw)
    visible: list[str] = []
    for char in text:
        category = unicodedata.category(char)
        if category in {"Cc", "Cf", "Cs"}:
            if char in "\n\t\r":
                visible.append(" ")
            continue
        visible.append(char)
    return " ".join("".join(visible).split())[:safe_limit].strip()


def _is_termux() -> bool:
    prefix = os.environ.get("PREFIX", "").replace("\\", "/").casefold()
    return (
        "TERMUX_VERSION" in os.environ
        or "/com.termux/files/usr" in prefix
        or os.path.isdir("/data/data/com.termux/files/usr")
    )


def _linux_distribution() -> str:
    if not os.path.isfile("/etc/os-release"):
        return "Linux"
    values: dict[str, str] = {}
    try:
        with open("/etc/os-release", "r", encoding="utf-8", errors="replace") as handle:
            for line in handle:
                key, separator, value = line.partition("=")
                if separator and key in {"ID", "PRETTY_NAME", "ID_LIKE"}:
                    values[key] = value.strip().strip('"').strip("'")
    except OSError:
        return "Linux"
    return _clean(values.get("PRETTY_NAME") or values.get("ID") or "Linux", 100)


def _python_has_pip() -> bool:
    try:
        return importlib.util.find_spec("pip") is not None
    except (ImportError, ValueError):
        return False


def _manager_path(name: str) -> str:
    path = shutil.which(name)
    if not path:
        return ""
    return os.path.abspath(path)


def _cache_summary(path: str, suffix: str = "") -> str:
    """Return only existence and a bounded top-level entry count."""
    if not os.path.isdir(path):
        return "ไม่พบ"
    count = 0
    scanned = 0
    suffix_key = suffix.casefold()
    try:
        with os.scandir(path) as entries:
            for entry in entries:
                scanned += 1
                if not suffix_key or entry.name.casefold().endswith(suffix_key):
                    count += 1
                    if count >= MAX_CACHE_ENTRIES:
                        return f"มีอย่างน้อย {MAX_CACHE_ENTRIES} รายการ"
                if scanned >= MAX_CACHE_SCAN_ENTRIES:
                    return f"ตรวจ {scanned} รายการแล้ว; พบ {count} รายการ (อาจมีเพิ่ม)"
    except OSError:
        return "อ่านสถานะไม่ได้"
    return f"พบ {count} รายการ"


def _shell_kind() -> str:
    if os.name == "nt":
        return "PowerShell" if os.environ.get("PSModulePath") else "CMD"
    if _is_termux():
        return "Termux shell"
    shell = os.path.basename(os.environ.get("SHELL", "") or "")
    return _clean(shell or "POSIX shell", 40)


def _quote_argv(argv: list[str]) -> str | None:
    """Render a copyable command, refusing paths that cannot be quoted safely."""
    if any(
        unicodedata.category(char) in {"Cc", "Cf", "Cs"}
        for item in argv for char in item
    ):
        return None
    if os.name == "nt":
        if os.environ.get("PSModulePath"):
            quoted = " ".join("'" + item.replace("'", "''") + "'" for item in argv)
            return "& " + quoted
        # list2cmdline implements CRT quoting, not CMD's %/delayed-expansion rules.
        # Refuse these characters instead of printing a potentially altered command.
        cmd_meta = set("%!^&|<>()")
        if any(char in cmd_meta for item in argv for char in item):
            return None
        return subprocess.list2cmdline(argv)
    return shlex.join(argv)


def _cache_paths() -> dict[str, str]:
    if _is_termux():
        prefix = os.environ.get("PREFIX", "/data/data/com.termux/files/usr")
        apt_cache = os.path.join(prefix, "var", "cache", "apt", "archives")
    else:
        apt_cache = "/var/cache/apt/archives"
    base = os.path.join(C.MEMORY_DIR, "offline_support")
    return {
        "wheelhouse": os.path.join(base, "wheels"),
        "npm cache": os.path.join(os.path.expanduser("~"), ".npm", "_cacache"),
        "APT .deb cache": apt_cache,
        "Chocolatey local feed": os.path.join(base, "choco"),
    }


def system_check_text() -> str:
    """Describe the current machine without launching an external command."""
    if _is_termux():
        operating_system = "Termux on Android"
    elif platform.system() == "Linux":
        operating_system = _linux_distribution()
    else:
        operating_system = f"{platform.system() or os.name} {platform.release()}".strip()

    lines = [
        "🧰 ตรวจระบบแบบ offline (อ่านข้อมูลเครื่องเท่านั้น; ไม่รันคำสั่งติดตั้ง/ซ่อม)",
        f"ระบบ: {_clean(operating_system, 100)} · {_clean(platform.machine(), 40)} · shell: {_shell_kind()}",
        f"Python: {platform.python_version()} · executable: {_clean(sys.executable, 180)} · pip: {'พบ' if _python_has_pip() else 'ไม่พบ'}",
    ]

    managers = [
        ("pkg", "pkg"),
        ("apt-get", "apt-get"),
        ("npm", "npm"),
        ("winget", "winget"),
        ("choco", "choco"),
        ("PowerShell", "pwsh" if _manager_path("pwsh") else "powershell"),
    ]
    found = []
    for label, executable in managers:
        path = _manager_path(executable)
        if path:
            found.append(f"{label}: {_clean(path, 140)}")
    lines.append("Package managers: " + (" | ".join(found) if found else "ไม่พบ executable ที่รู้จักใน PATH"))

    try:
        free_bytes = shutil.disk_usage(C.BASE_DIR).free
        lines.append(f"พื้นที่ว่างใน filesystem ของโปรเจกต์: {free_bytes / (1024 ** 3):.2f} GiB")
    except OSError:
        lines.append("พื้นที่ว่าง: ตรวจไม่ได้")

    lines.append("แคช/โฟลเดอร์ offline (นับรายการระดับบนเท่านั้น):")
    for label, path in _cache_paths().items():
        suffix = ".whl" if label == "wheelhouse" else (".deb" if label == "APT .deb cache" else "")
        lines.append(f"   • {label}: {_cache_summary(path, suffix)}")
    lines.append("สถานะนี้ไม่อ่านไฟล์แพ็กเกจ ไม่ตรวจความปลอดภัยของแพ็กเกจ และไม่เรียกอินเทอร์เน็ตครับ")
    return "\n".join(lines)


_MANUALS = {
    "termux": (
        "📖 Termux / pkg (offline)\n"
        "• ตรวจเครื่อง: /offline check — ดูว่าเป็น Termux และมี pkg/apt-get หรือไม่\n"
        "• `pkg install` ปกติอาจใช้ source ออนไลน์; ติดตั้ง offline ใช้เฉพาะไฟล์ .deb/metadata ที่มีอยู่แล้ว\n"
        "• แผนที่ไม่ดาวน์โหลด: `apt-get --no-download install <package>` (ต้องมีแพ็กเกจและ dependencies ในแคช/แหล่ง local)\n"
        "• ถ้าขึ้น lock ให้รอ process pkg/apt ที่กำลังทำงาน ห้ามลบ lock file เอง\n"
        "• อัปเดต/repair ระบบอาจเปลี่ยนหลายแพ็กเกจ; อ่าน preview ก่อนยืนยันใน Termux เอง"
    ),
    "debian": (
        "📖 Debian / apt (offline)\n"
        "• ตรวจ error ก่อน; `apt-get --no-download install <package>` จะไม่ดาวน์โหลดไฟล์แพ็กเกจ\n"
        "• ต้องมี package lists และ .deb/dependencies อยู่ในเครื่องหรือ local repository อยู่แล้ว\n"
        "• `dpkg was interrupted` มักต้องตรวจ `dpkg --configure -a`; คำสั่งนี้แก้สถานะ dpkg และต้องใช้สิทธิ์ผู้ดูแล\n"
        "• อย่าลบ `/var/lib/dpkg/lock*`; ตรวจว่ามี apt/dpkg process ทำงานก่อนเสมอ"
    ),
    "ubuntu": (
        "📖 Ubuntu / apt (offline)\n"
        "• ใช้ `apt-get --no-download install <package>` เมื่อ .deb และ dependencies อยู่ในเครื่องแล้ว\n"
        "• ถ้า package lists/ไฟล์ไม่มี offline install จะหยุด ไม่ควรปิด checksum หรือบังคับใช้ไฟล์ที่ไม่ทราบแหล่ง\n"
        "• `dpkg --configure -a` เปลี่ยนสถานะแพ็กเกจ; ตรวจ process/พื้นที่ว่างก่อนและอ่านผลคำสั่ง\n"
        "• อย่าลบ apt/dpkg lock เอง; lock ที่ค้างอาจยังถูกถือโดย package manager ที่กำลังทำงาน"
    ),
    "linux": (
        "📖 Linux terminal (offline)\n"
        "• `/offline check` แสดง OS, Python, package managers และการมีอยู่ของแคช โดยไม่รันคำสั่งระบบ\n"
        "• เลือกคู่มือจาก distro: `/offline manual apt`, `/offline manual pip`, `/offline manual npm`\n"
        "• ซ่อมระบบต้องดู error จริงและ distro ก่อน; อย่ารัน `sudo`, ลบ lock, chmod 777 หรือเปลี่ยน repository แบบเดาสุ่ม\n"
        "• `/offline install <manager> <package>` แสดงคำสั่ง offline สำหรับตรวจและคัดลอกเอง ไม่ได้รันให้"
    ),
    "windows": (
        "📖 Windows CMD / PowerShell (offline)\n"
        "• `/offline check` ระบุ shell และตรวจพบ winget/choco/npm โดยไม่รัน package manager\n"
        "• `pip` ใช้ wheelhouse local; `npm` ใช้ cache แบบ `--offline --ignore-scripts`; Chocolatey ต้องใช้ local .nupkg feed\n"
        "• winget ที่ค้น package จาก source ปกติไม่รับประกันว่า offline; ใช้ installer ที่ดาวน์โหลด/ตรวจลายเซ็นไว้แล้ว\n"
        "• MSIX ใช้ PowerShell `Add-AppxPackage -Path <local.msix>`; MSI ใช้ `msiexec /i <local.msi>` หลังตรวจผู้ผลิต/ลายเซ็น\n"
        "• RCMB ไม่เรียก UAC, winget, choco หรือ installer ให้อัตโนมัติ"
    ),
    "cmd": (
        "📖 Windows CMD\n"
        "• ตรวจ shell ปัจจุบันด้วย `/offline check`; คำสั่งติดตั้งในคู่มือเป็น preview ไม่ได้ถูกรัน\n"
        "• ใช้ `python -m pip` กับ wheelhouse local หรือ `npm install --offline --ignore-scripts`\n"
        "• โปรแกรมระบบต้องมาจาก local installer/source ที่ตรวจสอบแล้ว; อย่าปิด SmartScreen/ลายเซ็นเพื่อฝืนติดตั้ง"
    ),
    "powershell": (
        "📖 Windows PowerShell\n"
        "• ตรวจ shell ปัจจุบันด้วย `/offline check`; ดูสถานะ installer ด้วยคำสั่ง read-only ก่อนซ่อม\n"
        "• MSIX local: `Add-AppxPackage -Path '<ไฟล์.msix>'`; MSI local: `msiexec /i '<ไฟล์.msi>'`\n"
        "• `winget install <id>` อาจเรียก source ออนไลน์; ไม่ถือว่า offline จนกว่าจะยืนยันแหล่ง local ได้\n"
        "• ห้ามรันสคริปต์ PowerShell ที่ไม่ทราบแหล่งหรือยกสิทธิ์ให้ package script โดยไม่ตรวจ"
    ),
    "python": (
        "📖 Python / pip (offline)\n"
        "• ใช้ `python -m pip` เพื่อผูก pip กับ interpreter ที่กำลังใช้งาน; ตรวจ environment ก่อนแก้ `ModuleNotFoundError`\n"
        "• Wheelhouse: `memory/offline_support/wheels`; วาง wheel ที่เชื่อถือได้ไว้ก่อนใช้ `/offline install pip <package>`\n"
        "• คำสั่งที่สร้างมี `--isolated --no-index --find-links ... --only-binary=:all:`; ใช้ wheelhouse และไม่ build source distribution\n"
        "• ถ้าเจอ `externally-managed-environment` ให้ใช้ virtual environment; อย่าบังคับ `--break-system-packages`"
    ),
    "pip": (
        "📖 pip offline\n"
        "• ต้องมี `.whl` ของ package และ dependencies ใน `memory/offline_support/wheels`\n"
        "• แผนติดตั้งใช้ `--no-index`, `--find-links` และ `--only-binary=:all:`; ถ้าขาด wheel จะหยุดแทนการต่อเน็ต\n"
        "• ตรวจ interpreter ด้วย `python -m pip --version`; ใช้ venv แยกจาก system Python เมื่อทำได้"
    ),
    "npm": (
        "📖 npm offline\n"
        "• ใช้ `npm install --offline --ignore-scripts --no-audit --no-fund`; npm จะใช้เฉพาะข้อมูลใน cache\n"
        "• หากขึ้น `ENOTCACHED` แปลว่า package/metadata ยังไม่อยู่ใน cache; คำสั่ง offline จะไม่ไปหา registry\n"
        "• Package ที่ติดตั้งอาจยังรันโค้ดเมื่อนำไปใช้; `--ignore-scripts` ปิด lifecycle scripts ตอนติดตั้งเท่านั้น\n"
        "• ดู cache ด้วย `npm cache verify`; อย่าล้าง cache ก่อนสำรองไฟล์ที่ต้องใช้ offline"
    ),
    "apt": (
        "📖 apt / apt-get offline\n"
        "• ใช้ `apt-get --no-download install <package>` เพื่อป้องกันการดาวน์โหลดแพ็กเกจ\n"
        "• ต้องมี apt lists, .deb และ dependencies ในเครื่อง/local repository; ถ้าไม่มีจะติดตั้งไม่สำเร็จโดยไม่ออกเน็ต\n"
        "• ห้ามลบ lock file; ตรวจ process apt/dpkg และพื้นที่ดิสก์ก่อนแก้สถานะ dpkg"
    ),
    "pkg": (
        "📖 Termux pkg offline\n"
        "• `pkg` เป็น frontend; แผนติดตั้ง offline ใช้ apt-get `--no-download` เพื่อไม่ให้ดึงแพ็กเกจ\n"
        "• ตรวจว่ามี .deb และ dependencies ใน cache ก่อน; หากไม่พบ ให้หยุดและเตรียม package จากแหล่งที่เชื่อถือได้\n"
        "• อย่าใช้ repository สุ่มหรือคัดลอก package ที่ไม่ทราบแหล่ง"
    ),
    "choco": (
        "📖 Chocolatey offline\n"
        "• วาง `.nupkg` ที่ตรวจสอบแล้วไว้ใน `memory/offline_support/choco`\n"
        "• แผนใช้ `choco install <id> --source <local-folder>` จึงจำกัด source ไว้ที่โฟลเดอร์ local\n"
        "• Chocolatey package scripts อาจรันโค้ด/ต้องใช้ Administrator; ตรวจ package และ source ก่อนยืนยันทุกครั้ง"
    ),
    "winget": (
        "📖 winget offline\n"
        "• `winget install <id>` โดยทั่วไปค้น package จาก source; การใส่ `--silent` ไม่ได้ทำให้ offline\n"
        "• RCMB จึงไม่สร้างคำสั่ง winget ที่อ้างว่า offline และไม่รัน winget อัตโนมัติ\n"
        "• ใช้ local MSIX/MSI จากผู้ผลิตที่ตรวจลายเซ็นแล้ว; MSIX ใช้ Add-AppxPackage, MSI ใช้ msiexec"
    ),
}

_MANUAL_ALIASES = {
    "termux": "termux", "pkg": "pkg", "android": "termux",
    "debian": "debian", "ubuntu": "ubuntu", "linux": "linux",
    "windows": "windows", "win": "windows", "cmd": "cmd", "powershell": "powershell", "pwsh": "powershell",
    "python": "python", "pip": "pip", "pip3": "pip", "npm": "npm",
    "apt": "apt", "apt-get": "apt", "choco": "choco", "chocolatey": "choco", "winget": "winget",
}


def manual_text(topic: str = "") -> str:
    """Return a bundled, offline manual for a platform, shell or package manager."""
    key = " ".join(_clean(topic, 100).casefold().split())
    if not key:
        return (
            "📚 คู่มือ offline ที่เปิดได้ทันที\n"
            "   /offline manual termux | debian | ubuntu | linux\n"
            "   /offline manual windows | cmd | powershell\n"
            "   /offline manual python | pip | npm | apt | pkg | choco | winget\n"
            "คู่มืออยู่ในโปรแกรม ไม่เรียกเว็บครับ"
        )
    canonical = _MANUAL_ALIASES.get(key)
    if canonical:
        return _MANUALS[canonical]
    if any(word in key for word in ("termux", "android", "pkg")):
        return _MANUALS["termux"]
    if any(word in key for word in ("debian", "ubuntu", "apt", "dpkg")):
        return _MANUALS["apt"]
    if any(word in key for word in ("powershell", "winget", "choco", "windows", "cmd")):
        return _MANUALS["windows"]
    if any(word in key for word in ("python", "pip", "module")):
        return _MANUALS["pip"]
    if "npm" in key or "node" in key:
        return _MANUALS["npm"]
    return (
        "ไม่พบคู่มือ offline สำหรับหัวข้อนี้ครับ\n"
        "เลือก: termux, debian, ubuntu, linux, windows, cmd, powershell, "
        "python, pip, npm, apt, pkg, choco หรือ winget"
    )


def diagnose_text(problem: str) -> str:
    """Match common package-manager/system errors to conservative offline steps."""
    query = _clean(problem, MAX_DIAGNOSTIC_CHARS)
    if not query:
        return (
            "บอกอาการหรือคัดลอก error ที่ไม่ติดข้อมูลลับได้ เช่น `dpkg was interrupted`, "
            "`ModuleNotFoundError`, `ENOTCACHED`, `permission denied` ครับ"
        )
    low = query.casefold()

    if any(term in low for term in ("dpkg was interrupted", "dpkg --configure -a", "unconfigured packages")):
        return (
            "🔎 พบอาการ dpkg ค้าง/แพ็กเกจ configure ไม่ครบ\n"
            "1) ตรวจว่าไม่มี apt/dpkg process กำลังทำงาน และมีพื้นที่ว่าง\n"
            "2) อ่านรายการที่จะเปลี่ยนก่อน; ขั้นซ่อมทั่วไปคือ `dpkg --configure -a` (ต้องใช้สิทธิ์ผู้ดูแลและแก้ระบบจริง)\n"
            "3) ถ้ายังต้องดาวน์โหลด dependency ให้หยุดไว้ก่อน เพราะโหมด offline จะไม่เติมไฟล์จากเน็ต\n"
            "อย่าลบ `/var/lib/dpkg/lock*` ครับ"
        )
    if any(term in low for term in ("unable to acquire", "could not get lock", "lock-frontend", "resource temporarily unavailable")):
        return (
            "🔎 น่าจะมี package manager ถือ lock อยู่\n"
            "• รอให้ `apt`, `dpkg`, `pkg` หรือ Software Updater ทำงานจนจบ; ตรวจ process ก่อนเริ่มคำสั่งใหม่\n"
            "• ห้ามลบ lock file หรือฆ่า process แบบเดาสุ่ม เพราะฐาน dpkg อาจเสียหายได้\n"
            "• หลังจาก process จบ ลองตรวจสถานะอีกครั้งด้วย `/offline check`"
        )
    if "externally-managed-environment" in low:
        return (
            "🔎 Python ป้องกันการแก้ system environment (PEP 668)\n"
            "• ใช้ virtual environment ของโปรเจกต์: `python -m venv .venv` แล้วเรียก pip จาก .venv\n"
            "• สำหรับงาน offline ให้วาง wheels ใน `memory/offline_support/wheels` และใช้ `/offline install pip <package>`\n"
            "• ไม่แนะนำ `--break-system-packages`; อาจทำให้ Python ของ OS ใช้งานไม่ได้"
        )
    if "modulenotfounderror" in low or "no module named" in low:
        return (
            "🔎 Python หา module ใน interpreter ปัจจุบันไม่เจอ\n"
            "1) ตรวจ interpreter/venv ที่ใช้รันโปรแกรม\n"
            "2) ตรวจ `python -m pip --version` ให้ตรงกับ interpreter นั้น\n"
            "3) ถ้ามี wheel ครบในเครื่อง ใช้ `/offline install pip <package>`; ไม่พบ wheel ให้หยุด ไม่ใช้ index ออนไลน์"
        )
    if any(term in low for term in ("unable to locate package", "no installation candidate", "package has no installation candidate")):
        return (
            "🔎 apt/pkg หา package จาก metadata ที่มีในเครื่องไม่พบ\n"
            "• ตรวจชื่อ package และ distro; offline ต้องมี package lists กับ .deb/dependencies อยู่แล้ว\n"
            "• `--no-download` จะไม่แก้ด้วยการออกเน็ต; เตรียมไฟล์จาก repository ที่เชื่อถือได้ก่อน\n"
            "• อย่าปิด signature/checksum verification เพื่อฝืนติดตั้ง"
        )
    if any(term in low for term in ("enotcached", "cache mode", "npm err! enoent", "npm offline")):
        return (
            "🔎 npm cache ยังไม่มี package/metadata ที่ต้องการ\n"
            "• `npm install --offline` จะหยุดเมื่อข้อมูลไม่อยู่ใน cache และจะไม่ค้น registry\n"
            "• ตรวจ `npm cache verify`; ถ้ามี tarball ที่เชื่อถือได้ให้ใช้ local package tarball หรือเตรียม cache ก่อน\n"
            "• `--ignore-scripts` ปิด install lifecycle scripts แต่ package อาจรันโค้ดเมื่อนำไปใช้"
        )
    if "no matching distribution" in low or "could not find a version" in low:
        return (
            "🔎 pip ไม่มี wheel ที่ตรงกับชื่อ/เวอร์ชัน/Python/สถาปัตยกรรมนี้\n"
            "• ตรวจ Python version, platform tag และชื่อ package; wheelhouse ต้องมี dependencies ด้วย\n"
            "• แผน offline ใช้ `--only-binary=:all:` จึงไม่ build source จากเน็ตหรือจาก source archive"
        )
    if "eacces" in low or "permission denied" in low or "access is denied" in low:
        return (
            "🔎 เกิดปัญหาสิทธิ์หรือโฟลเดอร์ปลายทาง\n"
            "• ตรวจ path, owner, disk space และ active package-manager process\n"
            "• pip/npm ให้ใช้ venv/user-local target; apt/choco อาจต้องเปิด terminal ที่มีสิทธิ์เหมาะสม\n"
            "• อย่าใช้ chmod 777, sudo กับข้อความที่ไม่เข้าใจ หรือยกสิทธิ์ให้ package script โดยไม่ตรวจ"
        )
    if "winget" in low or "chocolatey" in low or "choco" in low:
        return (
            "🔎 ตรวจ source และ installer ของ Windows package manager\n"
            "• winget ID ไม่ได้ยืนยันว่า installer อยู่ offline; ใช้ source/installer local ที่ตรวจลายเซ็นแล้ว\n"
            "• Chocolatey ต้องมี `.nupkg` และ dependencies ใน local feed; package scripts อาจรันโค้ด\n"
            "• ใช้ `/offline manual winget` หรือ `/offline manual choco` ก่อนติดตั้ง"
        )
    if "no space" in low or "disk full" in low or "not enough space" in low:
        return (
            "🔎 พื้นที่ดิสก์อาจไม่พอ\n"
            "• ใช้ `/offline check` ดูพื้นที่ filesystem; อย่าลบ cache/package files ที่ยังต้องใช้ตอน offline\n"
            "• ย้ายไฟล์ส่วนตัวที่สำรองแล้ว หรือให้ผู้ดูแลช่วยตรวจ partition ก่อนล้างข้อมูล"
        )
    return (
        "ยังจับคู่ error นี้กับคู่มือ offline ที่แน่นอนไม่ได้ครับ\n"
        "• เก็บ error เต็มโดยลบ token, API key, username, path ส่วนตัว และ URL ภายในก่อนแชร์\n"
        "• ใช้ `/offline manual <termux|debian|ubuntu|windows|python|pip|npm|apt|pkg|winget|choco>`\n"
        "• ระบุ OS, package manager, Python/Node version และคำสั่งที่รัน (ไม่ต้องส่ง secrets)"
    )


def repair_plan(problem: str) -> str:
    """Return a conservative, offline repair preview without changing the system."""
    query = _clean(problem, MAX_DIAGNOSTIC_CHARS)
    if not query:
        return (
            "ระบุอาการหรือ error ที่ไม่ติดข้อมูลลับก่อนครับ เช่น `dpkg was interrupted`, "
            "`externally-managed-environment` หรือ `could not get lock`"
        )
    low = query.casefold()

    if any(term in low for term in ("dpkg was interrupted", "dpkg --configure -a", "unconfigured packages")):
        command = _quote_argv(["dpkg", "--configure", "-a"])
        return (
            "🛠️ แผนซ่อม dpkg (preview เท่านั้น)\n"
            "1) รอให้ apt/dpkg/Software Updater ที่กำลังทำงานจบ; ห้ามลบ lock file\n"
            "2) ตรวจพื้นที่ว่างและอ่าน error/package ที่ค้างให้ครบ\n"
            f"3) คำสั่งที่อาจใช้ด้วยสิทธิ์ผู้ดูแล (ยังไม่ได้รัน): {command or 'ไม่สามารถสร้างบรรทัดคำสั่งที่ปลอดภัยบน shell นี้'}\n"
            "คำสั่งนี้เปลี่ยนสถานะแพ็กเกจและรัน maintainer scripts; ตรวจ script/ผลกระทบก่อนเอง "
            "และหากต้อง offline อย่างเคร่งครัด ให้ตัด network ด้วยตนเองก่อนรันครับ"
        )

    if any(term in low for term in ("unable to acquire", "could not get lock", "lock-frontend", "resource temporarily unavailable")):
        return (
            "🛠️ ยังไม่ควรซ่อมหรือเริ่ม package manager ซ้ำ\n"
            "รอให้ apt/dpkg/pkg/Software Updater ที่ถือ lock ทำงานจบ แล้วตรวจสถานะอีกครั้ง; "
            "ห้ามลบ lock หรือ kill process แบบเดาสุ่ม เพราะฐานแพ็กเกจอาจเสียหาย\n"
            "ไม่มีคำสั่งแก้ไขที่ปลอดภัยให้รันจาก error นี้ครับ"
        )

    if "externally-managed-environment" in low:
        command = _quote_argv([sys.executable, "-m", "venv", ".venv"])
        return (
            "🛠️ ทางแก้ที่ไม่แก้ system Python (preview เท่านั้น)\n"
            "สร้าง virtual environment ในโฟลเดอร์โปรเจกต์ แล้วเริ่ม RCMB ใหม่จาก environment นั้น; "
            "ใช้ wheelhouse local สำหรับ dependency ที่ติดตั้งแบบ offline\n"
            f"คำสั่งสร้าง venv (ยังไม่ได้รัน): {command or 'ไม่สามารถสร้างบรรทัดคำสั่งที่ปลอดภัยบน shell นี้'}\n"
            "ไม่ใช้ `--break-system-packages`; การสร้าง venv อาจต้องมีส่วนประกอบ venv ของ distro อยู่แล้วครับ"
        )

    if "no space" in low or "disk full" in low or "not enough space" in low:
        return (
            "🛠️ ยังไม่มีแผนลบ/ย้ายไฟล์อัตโนมัติที่ปลอดภัย\n"
            "ตรวจ filesystem และหาไฟล์ส่วนตัวที่สำรองแล้วด้วยเครื่องมือของ OS; อย่าลบ package cache, "
            "ฐาน dpkg, Windows Installer cache หรือไฟล์ RCMB ที่ยังต้องใช้ offline\n"
            "ไม่มีคำสั่งล้างระบบให้รันจาก error นี้ครับ"
        )

    if any(term in low for term in ("enotcached", "cache mode", "npm err! enoent", "npm offline")):
        return (
            "🛠️ npm offline cache ขาดข้อมูล จึงซ่อม/ติดตั้งต่อแบบ offline ไม่ได้\n"
            "เตรียม tarball/metadata และ dependencies จากเครื่องหรือ local source ที่เชื่อถือได้ก่อน; "
            "ห้ามเปลี่ยนกลับไปใช้ registry ออนไลน์ในโหมดนี้\n"
            "RCMB ไม่ล้าง cache และไม่รัน npm ครับ"
        )

    return (
        "ยังสร้างแผนซ่อมที่ปลอดภัยจากข้อมูลนี้ไม่ได้ครับ\n"
        "ใช้ `/offline diagnose <error>` ดูแนวทางทั่วไป แล้วส่ง OS, package manager และ error "
        "ที่ตัด token, key, URL ภายในและ path ส่วนตัวออกแล้ว; RCMB ไม่เดาคำสั่งหรือซ่อมให้อัตโนมัติ"
    )


def package_install_plan(manager: str, package: str) -> str:
    """Print a safe offline command template; never execute it."""
    requested_manager = " ".join(str(manager or "").casefold().split())
    name = str(package or "").strip()
    manager_key = _MANAGER_ALIASES.get(requested_manager, requested_manager)
    supported = {"apt", "pkg", "pip", "npm", "choco", "winget"}
    if manager_key not in supported:
        return "ไม่รู้จัก package manager นี้ครับ รองรับ apt, pkg, pip, npm, choco และ winget"
    valid_package = bool(_NPM_PACKAGE_RE.fullmatch(name)) if manager_key == "npm" else bool(_PACKAGE_RE.fullmatch(name))
    if not valid_package:
        return "ชื่อ package ใช้ได้เฉพาะตัวอักษร/ตัวเลข/._+- และ scope ของ npm; ไม่รับ option, version spec หรือคำสั่งต่อท้ายครับ"

    paths = _cache_paths()
    if manager_key == "winget":
        return (
            f"📦 winget: `{name}`\n"
            "ยังสร้างคำสั่งติดตั้งอัตโนมัติไม่ได้ เพราะ `winget install <id>` อาจค้น source ออนไลน์\n"
            "สำหรับ offline ให้ใช้ local MSIX/MSI ที่ตรวจผู้ผลิต/ลายเซ็นแล้ว: "
            "PowerShell `Add-AppxPackage -Path '<file.msix>'` หรือ CMD `msiexec /i '<file.msi>'`\n"
            "คำแนะนำนี้เป็นคู่มือเท่านั้น; RCMB ไม่เปิด UAC และไม่รัน installer ครับ"
        )

    if manager_key == "apt":
        argv = ["apt-get", "--no-download", "install", name]
        note = "ต้องมี package lists, .deb และ dependencies ในเครื่อง/local repository อยู่แล้ว; ไม่ดาวน์โหลด และ apt จะแสดง prompt ยืนยัน"
    elif manager_key == "pkg":
        argv = ["apt-get", "--no-download", "install", name]
        note = "สำหรับ Termux ใช้ apt-get backend แบบ --no-download; ต้องมี .deb/dependencies ในเครื่องก่อน และยืนยันที่ prompt เอง"
    elif manager_key == "pip":
        wheelhouse = paths["wheelhouse"]
        argv = [
            sys.executable, "-m", "pip", "install", "--isolated", "--no-index", "--find-links", wheelhouse,
            "--only-binary=:all:", "--disable-pip-version-check", name,
        ]
        note = (
            f"ต้องวาง wheel ของ package และ dependencies ใน local wheelhouse: {wheelhouse}; ไม่ใช้ PyPI "
            "(ตรวจ direct URL dependencies; หากต้อง offline เคร่งครัด ให้ปิด network ระดับ OS เอง)"
        )
    elif manager_key == "npm":
        target = os.path.join(C.MEMORY_DIR, "offline_support", "npm")
        argv = [
            "npm", "install", "--offline", "--ignore-scripts", "--no-audit", "--no-fund",
            "--prefix", target, name,
        ]
        note = f"ใช้ npm cache เท่านั้น; install scripts ถูกปิด; ปลายทางแยกจากโปรเจกต์: {target}"
    else:  # Chocolatey: force a single local source path.
        local_feed = paths["Chocolatey local feed"]
        argv = ["choco", "install", name, "--source", local_feed, "--no-progress", "--limit-output"]
        note = f"ต้องมี package และ dependencies `.nupkg` ใน local feed: {local_feed}; scripts ของ package อาจรันโค้ด"

    command = _quote_argv(argv)
    if command is None:
        return (
            f"📦 แผนติดตั้ง offline: {manager_key} · {name}\n"
            "ไม่สร้างบรรทัดคำสั่ง เพราะ path มีอักขระควบคุมหรือ shell meta-character ที่อาจเปลี่ยนความหมาย\n"
            "ใช้ path ที่ปลอดภัยและตรวจแหล่ง/สิทธิ์ด้วยตนเองก่อนครับ"
        )
    return (
        f"📦 แผนติดตั้ง offline: {manager_key} · {name}\n"
        f"คำสั่งสำหรับ {_shell_kind()} (ยังไม่ได้รัน):\n   {command}\n"
        f"เงื่อนไข: {note}\n"
        "ตรวจชื่อ package, แหล่งไฟล์และผลกระทบ; คัดลอกไปรันและยืนยันเองเท่านั้น — RCMB ไม่ติดตั้ง/ซ่อมระบบครับ"
    )


def _review_file_name(name: str) -> bool:
    lower = name.casefold()
    return (
        os.path.splitext(lower)[1] in _REVIEW_EXTENSIONS
        or lower in _REVIEW_SPECIAL_FILES
        or lower.endswith((".env.example", ".dev.vars.example"))
    )


def _ast_dotted_name(node: ast.AST) -> str:
    parts: list[str] = []
    current = node
    while isinstance(current, ast.Attribute):
        parts.append(current.attr)
        current = current.value
    if isinstance(current, ast.Name):
        parts.append(current.id)
    return ".".join(reversed(parts))


def review_project(directory: str = "") -> dict:
    """Run bounded, read-only static review; never execute or rewrite project code."""
    import codescan

    requested = os.path.expanduser(str(directory or "").strip().strip("'\""))
    if not requested:
        requested = os.getcwd()
    if not os.path.isdir(requested):
        return {"ok": False, "error": "ไม่พบโฟลเดอร์โปรเจกต์ที่ระบุ"}
    base = os.path.realpath(requested)

    findings: list[dict] = []
    finding_count = 0
    findings_truncated = False
    files_checked = 0
    bytes_checked = 0
    skipped_large = 0
    unreadable = 0
    directories_scanned = 0
    scan_truncated = False
    review_files: list[str] = []
    package_manifest_dirs: set[str] = set()
    package_lock_dirs: set[str] = set()
    ci_found = False
    tests_found = False
    readme_found = False
    has_lint_config = False

    def add_finding(
        severity: str, code: str, relpath: str, line_no: int,
        title: str, suggestion: str,
    ) -> None:
        nonlocal finding_count, findings_truncated
        finding_count += 1
        if len(findings) >= MAX_REVIEW_FINDINGS:
            findings_truncated = True
            return
        findings.append({
            "severity": severity,
            "code": code,
            "file": _clean(relpath, 200),
            "line": max(1, int(line_no or 1)),
            "title": _clean(title, 180),
            "suggestion": _clean(suggestion, 260),
        })

    source_exts = {
        ".py", ".js", ".mjs", ".cjs", ".jsx", ".ts", ".tsx", ".mts", ".cts",
        ".go", ".rs", ".c", ".h", ".cc", ".cpp", ".hpp", ".cs", ".php",
        ".rb", ".dart", ".vue", ".svelte", ".astro", ".lua", ".pl", ".pm",
        ".ex", ".exs", ".scala", ".sc", ".clj", ".cljs", ".cljc", ".r", ".jl",
    }
    js_exts = {".js", ".mjs", ".cjs", ".jsx", ".ts", ".tsx", ".mts", ".cts"}
    shell_exts = {".sh", ".bash", ".zsh", ".bat", ".ps1"}
    lock_names = {
        "package-lock.json", "npm-shrinkwrap.json", "yarn.lock", "pnpm-lock.yaml",
        "bun.lock", "bun.lockb", "poetry.lock", "uv.lock", "pipfile.lock",
    }
    lint_names = {
        "pyproject.toml", "ruff.toml", ".ruff.toml", "mypy.ini", "tox.ini",
        "tsconfig.json", "eslint.config.js", "eslint.config.mjs", "eslint.config.cjs",
        ".eslintrc", ".eslintrc.json", ".eslintrc.js", ".prettierrc",
    }
    skip_dirs = _REVIEW_SKIP_DIRS | set(getattr(codescan, "SKIP_DIRS", set()))
    flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0)

    def record_walk_error(_error: OSError) -> None:
        nonlocal unreadable
        unreadable += 1

    for root, dirs, names in os.walk(base, topdown=True, onerror=record_walk_error, followlinks=False):
        directories_scanned += 1
        if directories_scanned > 3000:
            scan_truncated = True
            break
        dirs[:] = sorted(
            name for name in dirs
            if name not in skip_dirs
            and (not name.startswith(".") or name == ".github")
            and not os.path.islink(os.path.join(root, name))
        )
        root_rel = os.path.relpath(root, base).replace(os.sep, "/")
        root_key = "" if root_rel == "." else root_rel.casefold()
        if root_key == "tests" or root_key.startswith("tests/") or root_key == "test" or root_key.startswith("test/"):
            tests_found = True

        for name in sorted(names):
            lower = name.casefold()
            path = os.path.join(root, name)
            relative = os.path.relpath(path, base).replace(os.sep, "/")
            relative_lower = relative.casefold()
            if root == base and lower in {"readme.md", "readme.rst", "readme.txt"}:
                readme_found = True
            if lower == "package.json":
                package_manifest_dirs.add(root)
            if lower in lock_names:
                package_lock_dirs.add(root)
            if lower in lint_names or lower.startswith(".eslintrc."):
                has_lint_config = True
            if relative_lower.startswith(".github/workflows/") or relative_lower in {
                ".gitlab-ci.yml", "azure-pipelines.yml", "bitbucket-pipelines.yml", "jenkinsfile",
            }:
                ci_found = True
            if (
                lower.startswith("test_") or lower == "test.py" or lower == "selftest.py"
                or ".test." in lower or ".spec." in lower or lower.endswith(("_test.py", "_spec.py"))
            ):
                tests_found = True
            if not _review_file_name(name) or not codescan.is_readable(name):
                continue

            if files_checked >= MAX_REVIEW_FILES:
                scan_truncated = True
                break
            try:
                info = os.lstat(path)
            except OSError:
                unreadable += 1
                continue
            if not stat.S_ISREG(info.st_mode):
                continue
            if info.st_size > MAX_REVIEW_FILE_BYTES:
                skipped_large += 1
                continue
            if bytes_checked + info.st_size > MAX_REVIEW_TOTAL_BYTES:
                scan_truncated = True
                break

            descriptor: int | None = None
            try:
                descriptor = os.open(path, flags)
                with os.fdopen(descriptor, "rb") as handle:
                    descriptor = None
                    opened_info = os.fstat(handle.fileno())
                    if not stat.S_ISREG(opened_info.st_mode):
                        continue
                    raw = handle.read(MAX_REVIEW_FILE_BYTES + 1)
                if len(raw) > MAX_REVIEW_FILE_BYTES:
                    skipped_large += 1
                    continue
                text = raw.decode("utf-8-sig", errors="replace")
            except (OSError, ValueError):
                unreadable += 1
                continue
            finally:
                if descriptor is not None:
                    try:
                        os.close(descriptor)
                    except OSError:
                        pass

            files_checked += 1
            bytes_checked += len(raw)
            review_files.append(relative)
            ext = os.path.splitext(lower)[1]

            if ext == ".py":
                try:
                    tree = ast.parse(text, filename=relative)
                except (SyntaxError, RecursionError) as exc:
                    error_line = getattr(exc, "lineno", None) or 1
                    error_message = getattr(exc, "msg", "parser recursion limit exceeded")
                    add_finding(
                        "error", "PY_SYNTAX", relative, error_line,
                        f"Python syntax/parse error: {_clean(error_message, 100)}",
                        "แก้ syntax ที่บรรทัดนี้ก่อนรัน tests; parser ไม่ได้ execute ไฟล์",
                    )
                else:
                    for node in ast.walk(tree):
                        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                            defaults = list(node.args.defaults) + [item for item in node.args.kw_defaults if item is not None]
                            if any(isinstance(item, (ast.List, ast.Dict, ast.Set)) for item in defaults):
                                add_finding(
                                    "warning", "PY_MUTABLE_DEFAULT", relative, node.lineno,
                                    "function ใช้ list/dict/set เป็น default ที่แก้ไขได้",
                                    "ใช้ None เป็น default แล้วสร้าง object ใหม่ภายใน function เพื่อไม่แชร์ค่าระหว่างการเรียก",
                                )
                        elif isinstance(node, ast.ExceptHandler):
                            if node.type is None:
                                add_finding(
                                    "warning", "PY_BARE_EXCEPT", relative, node.lineno,
                                    "bare except จับ error ทุกชนิดและอาจซ่อนปัญหา",
                                    "จับ exception ที่คาดหมายให้เฉพาะเจาะจง และปล่อย error ที่ไม่รู้จักให้เห็น",
                                )
                            elif (
                                isinstance(node.type, ast.Name) and node.type.id == "Exception"
                                and node.body and all(isinstance(stmt, ast.Pass) for stmt in node.body)
                            ):
                                add_finding(
                                    "warning", "PY_SWALLOWED_EXCEPTION", relative, node.lineno,
                                    "except Exception: pass อาจซ่อน failure หรือเป็น fallback ที่ตั้งใจ",
                                    "ตรวจ caller/fallback; จับ error ที่คาดหมาย หรือบันทึก diagnostic ที่ไม่เปิดเผยข้อมูลลับ",
                                )
                        elif isinstance(node, ast.Call):
                            call_name = _ast_dotted_name(node.func)
                            if call_name in {"eval", "exec"}:
                                add_finding(
                                    "warning", "PY_DYNAMIC_EXEC", relative, node.lineno,
                                    f"เรียก {call_name} เพื่อประมวลผลข้อความเป็นโค้ด",
                                    "หลีกเลี่ยง dynamic execution; ใช้ parser/dispatch แบบ allowlist",
                                )
                            elif call_name == "os.system":
                                add_finding(
                                    "warning", "PY_OS_SYSTEM", relative, node.lineno,
                                    "เรียกคำสั่งผ่าน os.system/shell",
                                    "ใช้ subprocess กับ argv แบบ list, shell=False และตรวจ input ก่อน",
                                )
                            elif call_name in {"subprocess.run", "subprocess.Popen", "subprocess.call", "subprocess.check_call", "subprocess.check_output"}:
                                if any(keyword.arg == "shell" and isinstance(keyword.value, ast.Constant) and keyword.value.value is True for keyword in node.keywords):
                                    add_finding(
                                        "warning", "PY_SHELL_TRUE", relative, node.lineno,
                                        "subprocess ใช้ shell=True",
                                        "ส่ง argv เป็น list และใช้ shell=False; หากจำเป็นต้องใช้ shell ให้ตรวจ input อย่างเข้มงวด",
                                    )
                            elif call_name in {"pickle.load", "pickle.loads"}:
                                add_finding(
                                    "warning", "PY_PICKLE", relative, node.lineno,
                                    "โหลดข้อมูลด้วย pickle ซึ่งรันโค้ดได้เมื่อข้อมูลไม่น่าเชื่อถือ",
                                    "รับ pickle จากแหล่งที่เชื่อถือได้เท่านั้น หรือเปลี่ยนเป็น JSON/schema ที่ปลอดภัยกว่า",
                                )
                            elif call_name in {"yaml.load", "yaml.unsafe_load"}:
                                loader = next((kw.value for kw in node.keywords if kw.arg in {"Loader", "loader"}), None)
                                safe_loader = isinstance(loader, ast.Attribute) and loader.attr in {"SafeLoader", "CSafeLoader"}
                                if not safe_loader:
                                    add_finding(
                                        "warning", "PY_YAML_UNSAFE", relative, node.lineno,
                                        "yaml.load อาจ deserialize object ที่ไม่น่าเชื่อถือ",
                                        "ใช้ yaml.safe_load หรือกำหนด SafeLoader; ตรวจเวอร์ชัน PyYAML ด้วย",
                                    )

            elif ext == ".json":
                try:
                    json.loads(text)
                except (json.JSONDecodeError, RecursionError) as exc:
                    error_line = getattr(exc, "lineno", None) or 1
                    error_message = getattr(exc, "msg", "JSON nesting limit exceeded")
                    add_finding(
                        "error", "JSON_SYNTAX", relative, error_line,
                        f"JSON syntax/parse error: {_clean(error_message, 100)}",
                        "ตรวจ comma, quote และวงเล็บ; JSON ไม่รองรับ comment/trailing comma",
                    )

            for line_no, line in enumerate(text.splitlines(), 1):
                secret = _SECRET_ASSIGN_RE.search(line)
                if secret:
                    value = secret.group(2).casefold()
                    placeholders = ("example", "placeholder", "changeme", "your_", "your-", "dummy", "test_", "test-", "fake", "fixture")
                    if not any(token in value for token in placeholders):
                        add_finding(
                            "warning", "POSSIBLE_SECRET", relative, line_no,
                            f"อาจมี credential ฝังอยู่ใน source ({_clean(secret.group(1), 40)})",
                            "ย้ายค่าไป environment/secret store และ rotate key หากเคย commit; report ไม่แสดงค่าลับ",
                        )
                if ext in js_exts:
                    for code, pattern, severity, title, suggestion in _JS_REVIEW_RULES:
                        if pattern.search(line):
                            add_finding(severity, code, relative, line_no, title, suggestion)
                if ext in shell_exts and re.search(r"\b(?:curl|wget)\b[^\n|]*\|\s*(?:sh|bash)\b", line, re.I):
                    add_finding(
                        "warning", "SHELL_PIPE_TO_SHELL", relative, line_no,
                        "พบรูปแบบ pipe จาก curl/wget ไปยัง shell",
                        "ดาวน์โหลด/ตรวจสอบ artifact แยกก่อน; หลีกเลี่ยงรันโค้ดจาก network stream โดยตรง",
                    )

    findings.sort(key=lambda item: (
        {"error": 0, "warning": 1, "info": 2}.get(item["severity"], 3),
        item["file"].casefold(), item["line"], item["code"],
    ))
    recommendations: list[str] = []
    if not tests_found:
        recommendations.append("เพิ่ม unit/integration tests สำหรับเส้นทางสำคัญ และให้รันทดสอบซ้ำได้ offline")
    else:
        recommendations.append("ขยาย tests ให้ครอบคลุม error/edge/security cases และรันทดสอบจริงก่อนรับ fix (review นี้ไม่ execute tests)")
    if not ci_found:
        recommendations.append("เพิ่ม CI ที่รัน syntax/lint/tests เมื่อมี pull request เพื่อจับ regression ก่อน merge")
    if not has_lint_config and any(os.path.splitext(name)[1].casefold() in source_exts for name in review_files):
        recommendations.append("กำหนด formatter/linter/type-checker พร้อม config และ pin เวอร์ชันให้ผลตรวจสม่ำเสมอ")
    if package_manifest_dirs and not any(directory_path in package_lock_dirs for directory_path in package_manifest_dirs):
        recommendations.append("มี package.json แต่ไม่พบ lockfile คู่กัน; เพิ่ม lockfile เพื่อให้ติดตั้งซ้ำได้แบบ reproducible")
    if not readme_found:
        recommendations.append("เพิ่ม README ที่อธิบาย setup, การทดสอบ, การตั้งค่า และวิธี rollback")
    if any(item["code"] == "POSSIBLE_SECRET" for item in findings):
        recommendations.append("ตรวจ/rotate credential ที่อาจถูก commit และเพิ่ม secret scanning ใน CI")

    return {
        "ok": True,
        "directory": base,
        "files_checked": files_checked,
        "bytes_checked": bytes_checked,
        "skipped_large": skipped_large,
        "unreadable": unreadable,
        "directories_scanned": directories_scanned,
        "scan_truncated": scan_truncated,
        "finding_count": finding_count,
        "findings_truncated": findings_truncated,
        "findings": findings,
        "recommendations": recommendations[:8],
        "scope": "Python AST/JSON syntax + deterministic security/bug heuristics; no build, test, network or code execution",
    }


def code_review_text(directory: str = "") -> str:
    """Format a concise local code-review report with fixes as suggestions only."""
    result = review_project(directory)
    if not result.get("ok"):
        return f"ตรวจโค้ดไม่ได้ครับ: {_clean(result.get('error', 'error'), 180)}"

    findings = result["findings"]
    errors = sum(item["severity"] == "error" for item in findings)
    warnings_count = sum(item["severity"] == "warning" for item in findings)
    info_count = sum(item["severity"] == "info" for item in findings)
    lines = [
        "🧪 Offline code review (static/read-only)",
        f"โฟลเดอร์: {_clean(result['directory'], 180)}",
        f"ตรวจ source/config {result['files_checked']} ไฟล์ · {result['bytes_checked'] // 1024} KB · "
        f"syntax/security hints: error {errors}, warning {warnings_count}, info {info_count}",
    ]
    if result["skipped_large"]:
        lines.append(f"ข้ามไฟล์ใหญ่กว่า {MAX_REVIEW_FILE_BYTES // 1024} KB: {result['skipped_large']} ไฟล์")
    if result["unreadable"]:
        lines.append(f"อ่านไฟล์/โฟลเดอร์ไม่ได้หรือถูกปฏิเสธ: {result['unreadable']} จุด")
    if result["scan_truncated"]:
        lines.append("⚠️ ถึงขีดจำกัดไฟล์/ขนาด/จำนวนโฟลเดอร์ — ผลนี้ยังไม่ครอบคลุมทั้งโปรเจกต์")
    if result["findings_truncated"]:
        lines.append(f"⚠️ พบอย่างน้อย {result['finding_count']} จุด; แสดงรายการไม่เกิน {MAX_REVIEW_FINDINGS}")

    if findings:
        lines.extend(["", "จุดที่ควรตรวจ (สูงสุด 20 รายการ):"])
        severity_icon = {"error": "🔴", "warning": "🟠", "info": "🔹"}
        for item in findings[:20]:
            lines.append(
                f"{severity_icon.get(item['severity'], '•')} {item['file']}:{item['line']} "
                f"[{item['code']}] {_clean(item['title'], 140)}"
            )
            lines.append(f"   แนะนำ: {_clean(item['suggestion'], 200)}")
    else:
        lines.extend(["", "✅ ไม่พบปัญหาตามกฎ static ที่เปิดใช้ — ไม่ได้ยืนยันว่าไม่มี bug ครับ"])

    if result["recommendations"]:
        lines.extend(["", "คำแนะนำพัฒนาต่อ:"])
        lines.extend(f"• {item}" for item in result["recommendations"])
    lines.extend([
        "",
        "ขอบเขต: parse syntax Python/JSON และใช้กฎ/heuristics; ไม่ execute code, build, tests หรือ network.",
        "เป็นเพียง code review แบบ offline ไม่ใช่ AI/semantic review; คำแนะนำไม่แก้ไฟล์ให้อัตโนมัติ.",
    ])
    return "\n".join(lines)


def offline_menu_text() -> str:
    return (
        "🧰 เครื่องมือช่วยดูแลระบบแบบ offline\n"
        "   /offline check — ตรวจ OS, Python, package managers และแคช (ไม่รันคำสั่งภายนอก)\n"
        "   /offline manual <termux|debian|ubuntu|linux|windows|cmd|powershell|python|pip|npm|apt|pkg|choco|winget>\n"
        "   /offline diagnose <error> — วิเคราะห์ error จากคู่มือที่ฝังในโปรแกรม\n"
        "   /offline repair <error> — แสดงแผนซ่อมที่จำกัดเฉพาะเคสที่รู้จัก (preview เท่านั้น)\n"
        "   /offline install <manager> <package> — สร้างคำสั่ง offline ให้ตรวจและคัดลอกเอง\n"
        "   /offline review [folder] — review source/config แบบ static; แสดง issue, fix suggestions และ roadmap\n"
        "   /offline think — Sequential Thinking: step, hypothesis, verification, revision, branch และ final answer หนึ่งครั้ง\n"
        "   เริ่ม AI Again แบบ local-only ทั้ง session: python main.py --offline\n"
        "   MCP local stdio (จากโฟลเดอร์ ai_again/): python sequential_thinking.py (ไม่มี dependency/network; thought อยู่ใน process memory)\n"
        "ไม่เรียก network; ไม่รัน `sudo`, repair, package install หรือ installer ให้อัตโนมัติครับ"
    )
