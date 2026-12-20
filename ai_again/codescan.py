# -*- coding: utf-8 -*-
"""
codescan.py — อ่านโปรเจกต์เว็บ/แอพ เพื่อใช้แก้ปัญหา
==================================================
ทำไมต้องมี: ตอนทดสอบกับโปรเจกต์จริงของพี่บอย (motorboy-shop 374 ไฟล์)
RCMB อ่านได้แค่ 22 ไฟล์ — ที่เหลือ 292 ไฟล์ "อ่านไม่ได้"
รวมถึง server.ts (146 KB) และ shopDictionary.ts ที่สำคัญที่สุด

โมดูลนี้แก้ตรงนั้น:
1. อ่านไฟล์โค้ดได้ทุกชนิดที่ใช้จริง (.ts .tsx .js .py .json .toml .sh .html .css ...)
2. ค้นหาในโค้ดด้วยคำ (grep) — "ฟังก์ชันนี้อยู่ไฟล์ไหน"
3. หา error ที่พบบ่อยเองได้ (ไม่ต้องรอถาม)
4. สรุปโครงสร้างโปรเจกต์ให้เห็นภาพรวม

หลักการ: **อ่านอย่างเดียว ไม่แตะไฟล์ของพี่เลย** (ห้ามแก้โค้ดเองโดยไม่สั่ง)
"""

from __future__ import annotations

import json
import os
import re

import config as C
import storage

# ---------------------------------------------------------------
# 1) ชนิดไฟล์ที่อ่านได้ (ครอบคลุมงานเว็บ/แอพจริง)
# ---------------------------------------------------------------
CODE_EXT = (
    # JavaScript / TypeScript (เว็บ + Cloudflare + React)
    ".js", ".mjs", ".cjs", ".jsx", ".ts", ".tsx", ".mts", ".cts",
    # Python
    ".py",
    # ข้อมูล/ตั้งค่า
    ".json", ".jsonc", ".toml", ".yaml", ".yml", ".ini", ".cfg", ".conf",
    ".env.example", ".dev.vars.example",
    # เว็บ
    ".html", ".htm", ".css", ".scss", ".sass", ".less", ".svg",
    # เอกสาร/โน้ต
    ".md", ".markdown", ".txt", ".text", ".log", ".rst",
    # ข้อมูลตาราง
    ".csv", ".tsv",
    # เชลล์ / ระบบ
    ".sh", ".bash", ".zsh", ".bat", ".ps1", ".service",
    # มือถือ / เนทีฟ
    ".kts", ".gradle", ".java", ".kt", ".swift", ".xml", ".plist",
    # Common native/server and framework source
    ".go", ".rs", ".c", ".h", ".cc", ".cpp", ".hpp", ".cs", ".php",
    ".rb", ".dart", ".vue", ".svelte", ".astro", ".lua", ".pl", ".pm",
    ".ex", ".exs", ".scala", ".sc", ".clj", ".cljs", ".cljc", ".r", ".jl",
    # Infrastructure and schemas
    ".tf", ".hcl", ".sql", ".graphql", ".gql", ".proto",
    # อื่น ๆ ที่เป็นข้อความ
    ".gitignore", ".gitattributes", ".nvmrc", ".editorconfig",
)

# โฟลเดอร์ที่ไม่ควรอ่าน (ขยะ/ใหญ่เกินประโยชน์)
SKIP_DIRS = {
    ".git", "node_modules", "__pycache__", ".venv", "venv", "env",
    "dist", "build", "out", "target", ".next", ".nuxt", ".output",
    "coverage", ".pytest_cache", ".mypy_cache", ".ruff_cache",
    ".cache", ".local", "vendor", "Pods", ".gradle", ".idea", ".vscode",
    "android/app/build", ".terraform",
}

# ไฟล์ที่ใหญ่เกินจะอ่าน (lockfile มักใหญ่และไม่มีประโยชน์)
SKIP_FILES = {"package-lock.json", "bun.lock", "yarn.lock", "pnpm-lock.yaml", "poetry.lock"}
MAX_READ_BYTES = 2 * 1024 * 1024
MAX_INDEX_FILES = 5000

# ---------------------------------------------------------------
# 2) ตรวจชนิดไฟล์
# ---------------------------------------------------------------
def is_readable(name: str) -> bool:
    """ไฟล์นี้เป็นข้อความที่อ่านได้ไหม"""
    lower = name.lower()
    if lower in SKIP_FILES:
        return False
    if lower.endswith(CODE_EXT):
        return True
    # ไฟล์ไม่มีนามสกุลที่รู้จัก แต่เป็นไฟล์ตั้งค่า
    if os.path.splitext(lower)[1] == "" and lower in (
        "makefile", "dockerfile", "procfile", "rakefile", "gemfile",
    ):
        return True
    return False


def read_text(path: str, limit: int = MAX_READ_BYTES) -> str:
    """
    อ่านไฟล์ข้อความ รองรับ encoding หลายแบบ
    ถ้าใหญ่เกิน limit จะอ่านแค่ต้นไฟล์ (บอกผู้ใช้ว่าตัดมา)
    """
    try:
        size = os.path.getsize(path)
    except OSError as exc:
        raise OSError(f"อ่านขนาดไฟล์ไม่ได้: {exc}") from exc

    with open(path, "rb") as fh:
        raw = fh.read(min(size, limit))

    for encoding in ("utf-8-sig", "utf-8", "tis-620", "cp874", "latin-1"):
        try:
            text = raw.decode(encoding)
            break
        except (UnicodeDecodeError, UnicodeError):
            continue
    else:
        text = raw.decode("utf-8", "replace")

    if size > limit:
        text += f"\n…(ไฟล์ใหญ่ {size // 1024} KB — อ่านมาแค่ต้นไฟล์ {limit // 1024} KB)"
    return text


# ---------------------------------------------------------------
# 3) สำรวจโปรเจกต์ (โครงสร้าง)
# ---------------------------------------------------------------
def scan_project(directory: str) -> dict:
    """
    สำรวจโปรเจกต์: นับไฟล์ตามชนิด, หาไฟล์ตั้งค่า, หา entry point
    คืนข้อมูลพอให้เห็นภาพรวมโดยไม่ต้องเปิดทุกไฟล์
    """
    directory = os.path.expanduser(str(directory or "").strip().strip("'\""))
    if not directory or not os.path.isdir(directory):
        return {"ok": False, "error": f"ไม่พบโฟลเดอร์: {directory}"}

    by_ext: dict[str, int] = {}
    readable: list[str] = []
    unreadable = 0
    total_bytes = 0
    configs: list[str] = []
    entries: list[str] = []

    for root, dirs, files in os.walk(directory):
        dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS and not d.startswith("."))
        for name in sorted(files):
            path = os.path.join(root, name)
            if not os.path.isfile(path):
                continue
            ext = os.path.splitext(name)[1].lower() or "(ไม่มีนามสกุล)"
            by_ext[ext] = by_ext.get(ext, 0) + 1
            if is_readable(name):
                readable.append(path)
                try:
                    total_bytes += os.path.getsize(path)
                except OSError:
                    pass
                if name in ("package.json", "wrangler.toml", "tsconfig.json",
                            "vite.config.ts", "requirements.txt", "pyproject.toml",
                            "capacitor.config.ts", "build.gradle.kts", "server.ts"):
                    configs.append(path)
                if name in ("main.py", "server.ts", "server.js", "app.py", "index.js"):
                    entries.append(path)
            else:
                unreadable += 1
            if len(readable) >= MAX_INDEX_FILES:
                break

    return {
        "ok": True,
        "directory": directory,
        "readable_count": len(readable),
        "unreadable_count": unreadable,
        "total_bytes": total_bytes,
        "by_ext": dict(sorted(by_ext.items(), key=lambda kv: -kv[1])[:12]),
        "configs": configs,
        "entries": entries,
        "readable_files": readable,
    }


# ---------------------------------------------------------------
# 4) ค้นหาในโค้ด (grep) — หัวใจของการแก้บั๊ก
# ---------------------------------------------------------------
def search_code(directory: str, keyword: str, limit: int = 40) -> dict:
    """
    ค้นคำในไฟล์โค้ดทั้งหมด คืนบรรทัดที่เจอพร้อมเลขบรรทัด
    ใช้ตอบคำถามแบบ "ฟังก์ชันนี้อยู่ไฟล์ไหน" ได้ทันที
    """
    keyword = str(keyword or "").strip()
    if not keyword:
        return {"ok": False, "error": "ยังไม่ได้บอกคำที่จะค้น"}
    if len(keyword) > 120:
        return {"ok": False, "error": "คำค้นยาวเกินไป"}

    directory = os.path.expanduser(str(directory or "").strip().strip("'\""))
    if not os.path.isdir(directory):
        return {"ok": False, "error": f"ไม่พบโฟลเดอร์: {directory}"}

    pattern = re.compile(re.escape(keyword), re.IGNORECASE)
    hits: list[dict] = []
    files_searched = 0

    for root, dirs, files in os.walk(directory):
        dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS and not d.startswith("."))
        for name in sorted(files):
            if not is_readable(name):
                continue
            path = os.path.join(root, name)
            try:
                text = read_text(path, limit=512 * 1024)
            except OSError:
                continue
            files_searched += 1
            for line_no, line in enumerate(text.split("\n"), 1):
                if pattern.search(line):
                    hits.append({
                        "file": os.path.relpath(path, directory),
                        "line": line_no,
                        "text": line.strip()[:200],
                    })
                    if len(hits) >= limit:
                        return {
                            "ok": True,
                            "keyword": keyword,
                            "hits": hits,
                            "files_searched": files_searched,
                            "truncated": True,
                        }

    return {
        "ok": True,
        "keyword": keyword,
        "hits": hits,
        "files_searched": files_searched,
        "truncated": False,
    }


# ---------------------------------------------------------------
# 4ข) แตกไฟล์โค้ดเป็น "ส่วนที่ค้นได้" (ไม่ใช่ทีละบรรทัด)
# ---------------------------------------------------------------
# โครงสร้างที่รู้จัก (ภาษาไทยอ่านง่าย + pattern ที่ grep ได้)
CODE_STRUCTURES = (
    ("ฟังก์ชัน", re.compile(r"^\s*(?:export\s+)?(?:async\s+)?(?:function|def)\s+([A-Za-z_$][\w$]*)")),
    ("คลาส", re.compile(r"^\s*(?:export\s+)?(?:abstract\s+)?class\s+([A-Za-z_$][\w$]*)")),
    ("ส่วนประกอบ", re.compile(r"^\s*(?:export\s+)?(?:const|let)\s+([A-Z][\w$]*)\s*[=:]")),
    ("ค่าคงที่", re.compile(r"^\s*(?:export\s+)?(?:const|let|var)\s+([A-Za-z_$][\w$]*)\s*=")),
    ("เส้นทาง API", re.compile(r"""["'`](/api/[^"'`\s]{2,80})["'`]""")),
    ("ชนิดข้อมูล", re.compile(r"^\s*(?:export\s+)?(?:interface|type)\s+([A-Za-z_$][\w$]*)")),
)

MAX_CODE_CHUNKS = 40          # ต่อไฟล์ (กันคลังบวม)
MAX_BODY_CHARS = 1200         # ต่อส่วน


def split_code(text: str, filename: str = "") -> list[dict]:
    """
    แตกไฟล์โค้ดตามโครงสร้าง (ฟังก์ชัน/คลาส/export/API) แทนการแตกทีละบรรทัด
    คืน [{"topic": "...", "answer": "..."}]

    ทำไมไม่แตกทีละบรรทัด: ไฟล์ aiService.ts (36 KB) แตกได้ 401 ชิ้น
    ซึ่งทำให้คลังเต็มไปด้วย import ที่ไม่มีประโยชน์
    """
    lines = str(text or "").split("\n")
    if not lines:
        return []

    # 1) เก็บ import/export หลักไว้เป็นบริบทเดียว
    imports = [ln.strip() for ln in lines if ln.strip().startswith("import ")][:15]

    # 2) หาโครงสร้างหลัก
    sections: list[dict] = []
    current: dict | None = None
    header_seen: list[str] = []

    for line in lines:
        stripped = line.strip()
        if not stripped:
            continue

        # คอมเมนต์หัวไฟล์/หัวส่วน (ภาษาไทยมักมี)
        if stripped.startswith(("//", "/*", "*", "#")) and len(stripped) > 12:
            if not header_seen or len(header_seen) < 3:
                header_seen.append(stripped.strip("/*# ").strip())

        matched = None
        for label, pattern in CODE_STRUCTURES:
            found = pattern.search(line)
            if found:
                matched = (label, found.group(1))
                break

        if matched:
            label, name = matched
            if current:
                sections.append(current)
            current = {
                "name": name,
                "label": label,
                "line": len(sections) + 1,
                "body": [stripped],
            }
            if len(sections) >= MAX_CODE_CHUNKS:
                break
        elif current:
            if len(current["body"]) < 40:
                current["body"].append(stripped)

    if current:
        sections.append(current)

    chunks: list[dict] = []
    seen: dict[str, int] = {}

    for section in sections[:MAX_CODE_CHUNKS]:
        body = "\n".join(section["body"])[:MAX_BODY_CHARS]
        name = section["name"]

        # มีชื่อซ้ำในไฟล์เดียว (เช่น `stats` หลายที่) → เติมเลขกำกับ
        seen[name] = seen.get(name, 0) + 1
        if seen[name] > 1:
            name = f"{name} #{seen[name]}"

        # หัวข้อสั้น อ่านง่าย ไม่ยัดคอมเมนต์ยาว ๆ เข้าไป
        topic = f"{section['label']} {name} — {filename or 'โค้ด'}"
        chunks.append({"topic": topic[:120], "answer": body})

    # 3) ถ้าไม่เจอโครงสร้างเลย → เก็บเป็นภาพรวมไฟล์ (ไม่ใช่ทีละบรรทัด)
    if not chunks:
        head = "\n".join(ln for ln in lines[:40] if ln.strip())[:MAX_BODY_CHARS]
        if head:
            summary = " ".join(imports[:3]) if imports else "ไม่พบฟังก์ชัน/คลาส"
            chunks.append({
                "topic": f"ไฟล์ {filename or 'โค้ด'}"[:200],
                "answer": f"{summary}\n\n{head}",
            })
    return chunks


# ---------------------------------------------------------------
# 5) หาปัญหาที่เจอบ่อยเอง (ไม่ต้องรอถาม)
# ---------------------------------------------------------------
def lint_project(directory: str) -> dict:
    """
    ตรวจปัญหาที่เจอบ่อยในงานเว็บ/แอพ แบบไม่ต้องติดตั้งอะไร
    - TODO / FIXME ที่ค้างอยู่
    - console.log / print ที่ลืมลบ
    - URL/คีย์ที่อาจหลุด (pattern ชื่อ secret)
    - ไฟล์ที่ใหญ่ผิดปกติ
    หมายเหตุ: เป็น "ตัวชี้จุด" ไม่ใช่ตัวตัดสิน — ให้คนดูของจริง
    """
    directory = os.path.expanduser(str(directory or "").strip())
    if not os.path.isdir(directory):
        return {"ok": False, "error": f"ไม่พบโฟลเดอร์: {directory}"}

    todos: list[dict] = []
    logs: list[dict] = []
    secrets: list[dict] = []
    big_files: list[dict] = []

    # ต้องเป็นคอมเมนต์จริง ไม่ใช่ placeholder ใน input/JSX
    # (เคยหลอกตา: placeholder="xxx: -xxxx" ในฟอร์ม ถูกนับเป็นงานค้าง 4 จุด)
    todo_re = re.compile(
        r"(?://|/\*|^\s*\*|#)\s*(TODO|FIXME|HACK|XXX)\b[:\s]*(.{0,80})", re.I | re.M
    )
    log_re = re.compile(r"\b(console\.log|debugger|print\()")
    secret_re = re.compile(
        r"(api[_-]?key|secret|token|password|passwd)\s*[:=]\s*['\"][^'\"]{12,}['\"]", re.I
    )

    for root, dirs, files in os.walk(directory):
        dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS and not d.startswith("."))
        for name in sorted(files):
            if not is_readable(name):
                continue
            path = os.path.join(root, name)
            rel = os.path.relpath(path, directory)
            try:
                size = os.path.getsize(path)
            except OSError:
                continue
            if size > 500 * 1024:
                big_files.append({"file": rel, "kb": size // 1024})

            try:
                text = read_text(path, limit=512 * 1024)
            except OSError:
                continue

            for line_no, line in enumerate(text.split("\n"), 1):
                stripped = line.strip()
                if len(stripped) > 400:
                    continue
                match = todo_re.search(line)
                if match:
                    todos.append({"file": rel, "line": line_no,
                                  "text": f"{match.group(1)}: {match.group(2).strip()}"[:160]})
                if log_re.search(line) and not rel.endswith((".md", ".txt")):
                    # console.log ในไฟล์เทสต์/สคริปต์ ไม่ใช่ปัญหา
                    if "test" not in rel.lower() and "script" not in rel.lower():
                        logs.append({"file": rel, "line": line_no, "text": stripped[:120]})
                secret_match = secret_re.search(line)
                if secret_match and "example" not in rel.lower() and "test" not in rel.lower():
                    secrets.append({"file": rel, "line": line_no,
                                    "text": f"อาจมีคีย์ฝังในโค้ด ({secret_match.group(1)})"})

    return {
        "ok": True,
        "todos": todos[:50],
        "logs": logs[:50],
        "possible_secrets": secrets[:20],
        "big_files": sorted(big_files, key=lambda f: -f["kb"])[:15],
    }


# ---------------------------------------------------------------
# 6) บันทึกเคสที่ซ่อมแล้ว (สิ่งที่ทำให้ไม่ต้องนึกย้อนหลัง)
# ---------------------------------------------------------------
CASES_NAME = "fix_cases.json"


def _cases_path() -> str:
    return os.path.join(C.MEMORY_DIR, CASES_NAME)


def load_cases() -> dict:
    try:
        with open(_cases_path(), "r", encoding="utf-8") as fh:
            data = json.load(fh)
        if isinstance(data, dict) and isinstance(data.get("cases"), list):
            return data
    except (OSError, ValueError):
        pass
    return {"version": 1, "created": C.stamp(), "cases": []}


def save_cases(data: dict) -> None:
    data["updated"] = C.stamp()
    storage.save_json(_cases_path(), data)


def parse_case(text: str) -> dict:
    """
    แตกข้อความ 1 บรรทัดเป็นเคส
    รูปแบบ:  [โปรเจกต์] อาการ -> สาเหตุ/สิ่งที่ทำ
    รูปแบบที่รับได้:
        "เว็บร้าน กดบันทึกบิลแล้วค้าง -> localStorage เต็ม ล้างแล้วหาย"
        "shop: build fail -> ลืม commit lock file"
        "api พัง"                        (ไม่มี -> ก็ได้ แค่บันทึกอาการ)
    """
    raw = str(text or "").strip()
    project = ""
    body = raw

    # [โปรเจกต์] นำหน้า
    project_match = re.match(r"^\[([^\]]{1,40})\]\s*(.+)$", raw)
    if project_match:
        project = project_match.group(1).strip()
        body = project_match.group(2).strip()
    else:
        # "project: อาการ" (เฉพาะเมื่อหน้า : สั้น ๆ)
        head, sep, rest = raw.partition(":")
        if sep and 2 <= len(head.strip()) <= 30 and " " not in head.strip()[:20]:
            project = head.strip()
            body = rest.strip()

    symptom, sep2, fix = body.partition("->")
    if not sep2:
        symptom, sep2, fix = body.partition("→")

    return {
        "project": project,
        "symptom": symptom.strip(),
        "fix": fix.strip(),
        "raw": raw,
    }


def add_case(text: str) -> dict:
    """บันทึกเคสใหม่"""
    parsed = parse_case(text)
    if not parsed["symptom"]:
        return {"ok": False, "error": "ต้องมีอาการอย่างน้อยครับ"}

    data = load_cases()
    entry = {
        "id": f"C-{len(data['cases']) + 1:04d}",
        "project": parsed["project"],
        "symptom": parsed["symptom"],
        "fix": parsed["fix"],
        "time": C.stamp(),
    }
    data["cases"].append(entry)
    save_cases(data)
    return {"ok": True, "case": entry, "total": len(data["cases"])}


def search_cases(keyword: str, limit: int = 10) -> list[dict]:
    """ค้นเคสที่เคยซ่อม (ใช้ตัววัดความคล้ายภาษาไทยของ learner)"""
    import learner

    keyword = str(keyword or "").strip()
    if not keyword:
        return []
    scored = []
    for case in load_cases()["cases"]:
        blob = f"{case.get('project', '')} {case.get('symptom', '')} {case.get('fix', '')}"
        score = learner.text_similarity(keyword, blob)
        # คำตรงแบบง่ายช่วยเสริม
        if C.normalize(keyword) and C.normalize(keyword) in C.normalize(blob):
            score += 0.5
        if score >= 0.30:
            scored.append((score, case))
    scored.sort(key=lambda pair: pair[0], reverse=True)
    return [dict(case, _score=round(score, 2)) for score, case in scored[:limit]]
