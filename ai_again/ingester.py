# -*- coding: utf-8 -*-
"""
ingester.py — ช่องทางเรียนรู้หลายทาง (Multi-channel Learning)
=============================================================
ทุกช่องทางสุดท้ายจะไหลเข้าคลังความรู้เดียวกัน (knowledge.json)
พร้อมกำกับ source / time / confidence ทุกครั้ง

ช่องทางที่ใช้ได้แล้ววันนี้:
- learn_from_text(text, source)      ข้อความยาว ๆ → แตกเป็นหลายความรู้
- learn_from_file(filepath)           อ่าน .txt / .md → แตกเป็นหลายความรู้
- learn_from_chat(question, answer)   เรียนรู้จากบทสนทนา (จำไว้ว่า / อันนี้ถูก)

ช่องทางที่เตรียมไว้ (อนาคต — ต่อ LINE/เพจ/เสียง):
- learn_from_facebook(message)
- learn_from_voice(transcript)
- learn_from_lines(...)  ใช้ร่วมกันทั้งหมด

รูปแบบการแตกความรู้ในไฟล์:
1) หัวข้อขึ้นต้นด้วย # หรือ ## (Markdown)
2) คำถาม-คำตอบ  "ถาม: ..." / "ตอบ: ..." หรือ "Q:" / "A:"
3) บรรทัด "หัวข้อ = คำอธิบาย"
4) ย่อหน้าที่ยาวพอ (มีหัวข้อเป็นประโยคแรก)
ไฟล์ที่ไม่มีโครงเลย → เก็บทั้งไฟล์เป็น 1 ความรู้ (ไม่ทำข้อมูลหาย)
"""

from __future__ import annotations

import os
import re

import config as C
import learner
import storage

# เอกสาร + ตาราง
DOC_EXTENSIONS = (".txt", ".md", ".markdown", ".text", ".log", ".csv", ".tsv")


def supported_extensions() -> tuple[str, ...]:
    """
    ชนิดไฟล์ที่อ่านได้ = เอกสาร + โค้ดทุกชนิด
    (นำเข้า codescan แบบ lazy เพื่อไม่ให้เกิด import วนกัน)
    """
    try:
        import codescan

        return DOC_EXTENSIONS + codescan.CODE_EXT
    except Exception:  # noqa: BLE001 — ถ้านำเข้าไม่ได้ อย่างน้อยเอกสารต้องอ่านได้
        return DOC_EXTENSIONS


# คงชื่อเดิมไว้ให้โค้ดเก่าเรียกได้
SUPPORTED_EXTENSIONS = DOC_EXTENSIONS
MAX_FILE_BYTES = 2 * 1024 * 1024  # 2 MB พอสำหรับโน้ตในมือถือ


# ==============================================================
# 1) เรียนรู้จากข้อความ
# ==============================================================
def learn_from_text(
    db: dict,
    text: str,
    source: str = "file",
    topic: str = "",
    confidence: int | None = None,
    autosave: bool = True,
) -> dict:
    """
    เรียนรู้จากข้อความ
    - ถ้าระบุ topic → เก็บเป็นความรู้เดียว
    - ถ้าไม่ระบุ → ใช้ split_text() แตกเป็นหลายความรู้
    """
    text = str(text or "").strip()
    if not text:
        return {"ok": False, "status": "empty", "saved": [], "skipped": 0}

    confidence = confidence if confidence is not None else C.CONFIDENCE_BY_SOURCE.get(source, 70)

    if topic:
        result = learner.teach(
            db,
            topic=topic,
            answer=text,
            source=source,
            confidence=confidence,
            autosave=autosave,
        )
        return {
            "ok": result.get("ok", False),
            "status": result.get("status", ""),
            "saved": [result.get("item")] if result.get("item") else [],
            "skipped": 0,
            "chunks": 1,
        }

    chunks = split_text(text)
    saved = []
    skipped = 0
    for chunk in chunks:
        result = learner.teach(
            db,
            topic=chunk["topic"],
            answer=chunk["answer"],
            source=source,
            confidence=confidence,
            autosave=False,
        )
        if result.get("ok"):
            saved.append(result["item"])
        else:
            skipped += 1

    if autosave and saved:
        import storage

        storage.save_knowledge(db["knowledge"])
    return {
        "ok": bool(saved),
        "status": "learned",
        "saved": saved,
        "skipped": skipped,
        "chunks": len(chunks),
    }


def learn_from_file(db: dict, filepath: str, source: str = "file", autosave: bool = True) -> dict:
    """
    อ่านไฟล์ .txt / .md แล้วเรียนรู้ทั้งไฟล์
    ปลอดภัย:
    - จำกัดชนิดไฟล์ (ไม่เปิด binary/รูปภาพ)
    - จำกัดขนาด 2 MB
    - ลองอ่าน UTF-8 ก่อน ไม่ได้ค่อย fallback เป็น TIS-620 (ไฟล์เก่าไทย)
    """
    path = os.path.expanduser(str(filepath or "").strip().strip("'\""))
    if not path:
        return {"ok": False, "status": "no_path", "error": "ยังไม่ได้บอกที่อยู่ไฟล์ครับ"}
    if not os.path.exists(path):
        return {"ok": False, "status": "not_found", "error": f"ไม่พบไฟล์: {path}"}
    if not os.path.isfile(path):
        return {"ok": False, "status": "not_file", "error": "ที่อยู่นี้ไม่ใช่ไฟล์ครับ"}
    allowed_ext = supported_extensions()
    if not path.lower().endswith(allowed_ext):
        allowed = ", ".join(allowed_ext[:12])
        return {"ok": False, "status": "bad_type", "error": f"อ่านได้เฉพาะไฟล์ข้อความ/โค้ด เช่น {allowed} …"}

    try:
        size = os.path.getsize(path)
        if size > MAX_FILE_BYTES:
            return {
                "ok": False,
                "status": "too_big",
                "error": f"ไฟล์ใหญ่เกินไป ({size // 1024} KB) จำกัดที่ {MAX_FILE_BYTES // 1024} KB ครับ",
            }
        text = _read_text(path)
    except OSError as exc:
        return {"ok": False, "status": "read_error", "error": f"อ่านไฟล์ไม่สำเร็จ: {exc}"}

    chunks = _chunks_for_file(text, os.path.basename(path))
    saved = []
    for chunk in chunks:
        outcome = learner.teach(
            db,
            topic=chunk["topic"],
            answer=chunk["answer"],
            source=source,
            confidence=C.CONFIDENCE_BY_SOURCE.get(source, 70),
            autosave=False,
        )
        if outcome.get("ok"):
            saved.append(outcome["item"])
    if autosave and saved:
        storage.save_knowledge(db["knowledge"])

    return {
        "ok": bool(saved),
        "status": "learned",
        "saved": saved,
        "skipped": 0,
        "chunks": len(chunks),
        "file": os.path.basename(path),
        "bytes": size,
    }


def _chunks_for_file(text: str, filename: str) -> list[dict]:
    """
    ไฟล์โค้ด (.ts/.py/.js/...) → แตกตามฟังก์ชัน/คลาส (ไม่ใช่ทีละบรรทัด)
    ไฟล์เอกสาร (.md/.txt/.csv/...) → ใช้ split_text ตามปกติ
    """
    import os as _os

    ext = _os.path.splitext(filename)[1].lower()
    try:
        import codescan

        if ext in codescan.CODE_EXT and ext not in (".md", ".markdown", ".txt", ".text",
                                                    ".log", ".csv", ".tsv", ".rst"):
            code_chunks = codescan.split_code(text, filename)
            if code_chunks:
                return code_chunks
    except Exception:  # noqa: BLE001 — ถ้าตัวแยกโค้ดพัง ให้ fallback เอกสาร
        pass
    return split_text(text)


def _read_text(path: str) -> str:
    """อ่านไฟล์ข้อความ รองรับ UTF-8 / UTF-8 BOM / TIS-620"""
    for encoding in ("utf-8-sig", "utf-8", "tis-620", "cp874", "latin-1"):
        try:
            with open(path, "r", encoding=encoding) as fh:
                return fh.read()
        except (UnicodeDecodeError, UnicodeError):
            continue
    with open(path, "r", encoding="utf-8", errors="replace") as fh:
        return fh.read()


# ==============================================================
# 2) แตกข้อความยาวเป็นหลายความรู้
# ==============================================================
def split_text(text: str) -> list[dict]:
    """
    แตกข้อความเป็นรายการ {"topic", "answer"}
    ลำดับการพยายาม:
      1) หัวข้อ Markdown (# / ##)
      2) คู่ ถาม:/ตอบ:
      3) หัวข้อ = คำอธิบาย
      4) ย่อหน้า (บรรทัดแรกเป็นหัวข้อ)
    ถ้าไม่เข้าโครงไหนเลย → ทั้งข้อความเป็น 1 รายการ
    """
    text = str(text or "").replace("\r\n", "\n").replace("\r", "\n").strip()
    if not text:
        return []

    # เลือกวิธีแตกตาม "โครงสร้างที่มีจริงในไฟล์" (ไม่ใช่ลองผิดลองถูก)
    # ถ้าเลือกผิด จะได้ความรู้ก้อนเดียวทั้งไฟล์ ซึ่งทำให้ค้นหายาก
    if _has_markdown_headings(text):
        chunks = _parse_markdown(text)
        if chunks:
            return _dedupe(chunks)

    if _count_qa_pairs(text) >= 1:
        chunks = _parse_qa(text)
        if chunks:
            return _dedupe(chunks)

    # ตาราง CSV/TSV (เช่น ไฟล์ราคา) — ต้องตรวจก่อน equals
    # เพราะ CSV คือ "รายการ,ราคา" ไม่ใช่ "รายการ = ราคา"
    if _looks_like_table(text):
        chunks = _parse_table(text)
        if chunks:
            return _dedupe(chunks)

    if _count_equals_lines(text) >= 2:
        chunks = _parse_equals(text)
        if chunks:
            return _dedupe(chunks)

    chunks = _parse_paragraphs(text)
    if chunks:
        return _dedupe(chunks)
    return _dedupe([{"topic": _auto_topic(text), "answer": text}])


def _has_markdown_headings(text: str) -> bool:
    """มีหัวข้อ # / ## อย่างน้อย 1 บรรทัดไหม"""
    return any(re.match(r"^\s{0,3}#{1,4}\s+\S", line) for line in text.split("\n"))


def _count_qa_pairs(text: str) -> int:
    """นับคู่ ถาม:/ตอบ: ที่สมบูรณ์ในข้อความ"""
    return len(
        re.findall(
            r"(?:^|\n)\s*(?:ถาม|คำถาม|Q|Question)\s*[:：]\s*.+?\n\s*(?:ตอบ|คำตอบ|A|Answer)\s*[:：]\s*.+",
            text,
            re.I | re.S,
        )
    )


def _count_equals_lines(text: str) -> int:
    """นับบรรทัดรูปแบบ 'หัวข้อ = คำอธิบาย'"""
    count = 0
    for line in text.split("\n"):
        if re.match(r"^\s*[^=:\n]{2,60}?\s*(?:=|=>)\s*.{4,}$", line):
            count += 1
    return count


def _auto_topic(text: str) -> str:
    """สร้างหัวข้ออัตโนมัติจากประโยคแรก (ไม่เกิน 60 ตัวอักษร)"""
    first = re.split(r"[.!?\n]", text.strip(), maxsplit=1)[0].strip()
    if not first:
        first = text.strip()[:60]
    return C.one_line(first, 60) or "ความรู้ไม่มีหัวข้อ"


def _parse_markdown(text: str) -> list[dict]:
    """แยกตามหัวข้อ # / ## / ###"""
    lines = text.split("\n")
    chunks: list[dict] = []
    current_topic = ""
    buffer: list[str] = []

    def flush():
        body = "\n".join(buffer).strip()
        if current_topic and body:
            chunks.append({"topic": current_topic, "answer": body})
        elif body and not current_topic:
            chunks.append({"topic": _auto_topic(body), "answer": body})

    for line in lines:
        heading = re.match(r"^\s{0,3}#{1,4}\s+(.*)$", line)
        if heading:
            flush()
            current_topic = heading.group(1).strip()
            buffer = []
        else:
            buffer.append(line)
    flush()
    return [c for c in chunks if len(c["answer"]) >= 12]


def _parse_qa(text: str) -> list[dict]:
    """แยกคู่ ถาม:/ตอบ: (หรือ Q:/A:)"""
    pattern = re.compile(
        r"(?:^|\n)\s*(?:ถาม|คำถาม|Q|Question)\s*[:：]\s*(.+?)\s*\n\s*(?:ตอบ|คำตอบ|A|Answer)\s*[:：]\s*(.+?)(?=\n\s*(?:ถาม|คำถาม|Q|Question)\s*[:：]|\Z)",
        re.S | re.I,
    )
    chunks = []
    for match in pattern.finditer(text):
        question = match.group(1).strip()
        answer = match.group(2).strip()
        if question and answer:
            chunks.append({"topic": C.one_line(question, 70), "answer": answer, "question": question})
    return chunks


def _looks_like_table(text: str) -> bool:
    """ตรวจว่าข้อความหน้าตาเป็นตาราง CSV/TSV ไหม (หัวคั่นด้วย , ; หรือ tab)"""
    lines = [ln for ln in text.split("\n") if ln.strip()]
    if len(lines) < 2:
        return False
    for delimiter in (",", "\t", ";"):
        counts = [ln.count(delimiter) for ln in lines[:5]]
        if counts and all(c >= 1 for c in counts) and len(set(counts)) == 1:
            return True
    return False


def _parse_table(text: str) -> list[dict]:
    """
    แปลงตารางเป็นความรู้ทีละแถว
    ตัวอย่าง  "รายการ,ราคา\nเปลี่ยนยาง,350"  →  หัวข้อ "เปลี่ยนยาง" คำตอบ "ราคา: 350"
    รองรับหัวตารางภาษาไทย/อังกฤษ, ค่าที่มีเครื่องหมายคำพูด, และไฟล์ที่ไม่มีหัวตาราง
    """
    import csv as _csv
    import io as _io

    lines = text.split("\n")
    sample = next((ln for ln in lines if ln.strip()), "")
    delimiter = max((",", "\t", ";"), key=sample.count)
    if sample.count(delimiter) < 1:
        return []

    try:
        rows = list(_csv.reader(_io.StringIO(text), delimiter=delimiter))
    except _csv.Error:
        return []

    rows = [[(cell or "").strip() for cell in row] for row in rows]
    rows = [row for row in rows if any(row)]
    if len(rows) < 2:
        return []

    # ตัดสินว่ามีหัวตารางหรือไม่ — ต้องเทียบ "แถวแรก" กับ "แถวข้อมูล"
    #
    #   รายการ,ราคา      ← แถวแรกเป็นข้อความ
    #   เปลี่ยนยาง,350    ← แถวข้อมูลเป็นตัวเลข  → มีหัวตาราง
    #
    #   ยางใน,150         ← แถวแรกก็เป็นตัวเลข
    #   โซ่,400           ← แถวข้อมูลเป็นตัวเลข  → ไม่มีหัวตาราง (เป็นข้อมูลหมด)
    #
    data_numeric = any(
        _is_number(row[1])
        for row in rows[1:]
        if len(row) > 1 and row[1]
    )
    first_row_numeric = bool(len(rows[0]) > 1 and _is_number(rows[0][1]))

    if data_numeric:
        has_header = not first_row_numeric
    else:
        # ตารางที่เป็นข้อความล้วน (เช่น รุ่น,สี) → ถือว่าแถวแรกเป็นหัวตาราง
        has_header = True
    if has_header:
        header = rows[0]
        body = rows[1:]
    else:
        header = [f"คอลัมน์{i + 1}" for i in range(len(rows[0]))]
        body = rows

    chunks: list[dict] = []
    for row in body:
        if not any(row):
            continue
        topic = row[0].strip()
        if not topic:
            continue
        pairs = []
        for index in range(1, len(row)):
            value = row[index].strip()
            if not value:
                continue
            if has_header:
                # header อาจสั้นกว่า row (แถวข้อมูลยาวกว่า) → ใช้ชื่อสำรอง
                label = header[index] if index < len(header) and header[index] else f"คอลัมน์{index + 1}"
                pairs.append(f"{label}: {value}")
            else:
                pairs.append(value)
        answer = " | ".join(pairs) if pairs else topic
        if answer.strip():
            chunks.append({"topic": C.one_line(topic, 70), "answer": answer})
    return chunks


def _is_number(value: str) -> bool:
    """ตรวจว่าข้อความหน้าตาเป็นตัวเลข/ราคาไหม"""
    cleaned = re.sub(r"[,\s฿$]", "", str(value or ""))
    try:
        float(cleaned)
        return True
    except (TypeError, ValueError):
        return False


def _parse_equals(text: str) -> list[dict]:
    """แยกบรรทัดรูปแบบ 'หัวข้อ = คำอธิบาย' (ต้องมีอย่างน้อย 1 บรรทัด)"""
    chunks = []
    for line in text.split("\n"):
        match = re.match(r"^\s*([^=:,\t\n]{2,60}?)\s*(?:=|=>)\s*(.{4,})$", line)
        if match:
            topic = match.group(1).strip(" -•*\t")
            answer = match.group(2).strip()
            if topic and answer:
                chunks.append({"topic": topic, "answer": answer})
    return chunks


def _parse_paragraphs(text: str) -> list[dict]:
    """แยกตามย่อหน้า (บรรทัดว่างคั่น) — ใช้บรรทัดแรกเป็นหัวข้อ"""
    raw_blocks = re.split(r"\n\s*\n", text)
    chunks = []
    for block in raw_blocks:
        block = block.strip()
        if len(block) < 15:
            continue
        lines = [ln.strip() for ln in block.split("\n") if ln.strip()]
        if not lines:
            continue
        if len(lines) == 1:
            chunks.append({"topic": _auto_topic(lines[0]), "answer": lines[0]})
        else:
            topic = lines[0].rstrip(":：")
            body = "\n".join(lines[1:])
            chunks.append({"topic": C.one_line(topic, 70), "answer": body})
    return chunks


def _dedupe(chunks: list[dict]) -> list[dict]:
    """กันข้อมูลซ้ำในไฟล์เดียว (หัวข้อเดียวกันติดกัน → เก็บรวม)"""
    seen: dict[str, dict] = {}
    ordered: list[dict] = []
    for chunk in chunks:
        topic = learner.clean_topic(chunk.get("topic", ""))
        answer = learner.clean_teach_text(chunk.get("answer", ""))
        if not topic or not answer:
            continue
        key = C.normalize(topic)
        if key in seen:
            if answer not in seen[key]["answer"]:
                seen[key]["answer"] += "\n" + answer
            continue
        entry = {"topic": topic, "answer": answer}
        if chunk.get("question"):
            entry["question"] = chunk["question"]
        seen[key] = entry
        ordered.append(entry)
    return ordered


# ==============================================================
# 3) เรียนรู้จากบทสนทนา
# ==============================================================
def learn_from_chat(
    db: dict,
    question: str,
    answer: str,
    source: str = "chat",
    topic: str = "",
    autosave: bool = True,
) -> dict:
    """
    เรียนรู้จากบทสนทนา — ใช้เมื่อพี่บอยพูดว่า "จำไว้ว่า..." หรือ "อันนี้ถูก"
    เก็บทั้งคำถามและคำตอบ (question ใช้ช่วยค้นหาครั้งหน้า)
    """
    question = learner.clean_teach_text(question)
    answer = learner.clean_teach_text(answer)
    if not answer:
        return {"ok": False, "status": "empty"}

    final_topic = learner.clean_topic(topic) or C.one_line(question, 70) or "บทสนทนา"
    result = learner.teach(
        db,
        topic=final_topic,
        answer=answer,
        source=source,
        question=question,
        confidence=C.CONFIDENCE_BY_SOURCE.get(source, 70),
        autosave=autosave,
    )
    if result.get("ok") and question:
        learner.resolve_unknown(db, question)
    return result


# ==============================================================
# 4) ช่องทางอนาคต (เตรียมไว้ — ยังไม่ต่อ API จริง)
# ==============================================================
def learn_from_facebook(db: dict, message: str, sender: str = "ลูกค้าเพจ", autosave: bool = True) -> dict:
    """
    [อนาคต] เรียนรู้จากข้อความเพจ Facebook
    ตอนนี้: เก็บเป็นความรู้ source=facebook_page ความมั่นใจ 60
    (ยังไม่เชื่อเต็มที่ — รอพี่บอยยืนยันด้วย /แก้ หรือ /สอน ทับ)
    """
    message = learner.clean_teach_text(message)
    if not message:
        return {"ok": False, "status": "empty"}
    topic = C.one_line(f"ข้อความเพจจาก {sender}", 70)
    return learner.teach(
        db,
        topic=topic,
        answer=message,
        source="facebook_page",
        confidence=C.CONFIDENCE_BY_SOURCE["facebook_page"],
        autosave=autosave,
    )


def learn_from_voice(db: dict, transcript: str, autosave: bool = True) -> dict:
    """
    [อนาคต] เรียนรู้จากข้อความเสียง (หลังถอดเสียงเป็นข้อความแล้ว)
    เก็บเป็น source=voice_note ความมั่นใจ 60 (เสียงอาจถอดผิด)
    """
    transcript = learner.clean_teach_text(transcript)
    if not transcript:
        return {"ok": False, "status": "empty"}
    return learner.teach(
        db,
        topic=C.one_line(transcript, 60),
        answer=transcript,
        source="voice_note",
        confidence=C.CONFIDENCE_BY_SOURCE["voice_note"],
        autosave=autosave,
    )


def ingest_directory(db: dict, directory: str, pattern: str = r"\.(txt|md)$") -> dict:
    """
    เรียนรู้จากทุกไฟล์ในโฟลเดอร์ (เช่น โฟลเดอร์โน้ตงานซ่อม)
    ไม่ลงโฟลเดอร์ย่อย (กันวนไม่จบ), ข้ามไฟล์ที่อ่านไม่ได้
    """
    directory = os.path.expanduser(str(directory or "").strip())
    if not os.path.isdir(directory):
        return {"ok": False, "status": "not_dir", "error": f"ไม่พบโฟลเดอร์: {directory}"}

    matcher = re.compile(pattern, re.I)
    total_saved = 0
    files_done: list[str] = []
    failures: list[str] = []
    for name in sorted(os.listdir(directory)):
        path = os.path.join(directory, name)
        if not os.path.isfile(path) or not matcher.search(name):
            continue
        result = learn_from_file(db, path, autosave=False)
        if result.get("ok"):
            total_saved += len(result.get("saved", []))
            files_done.append(name)
        else:
            failures.append(f"{name}: {result.get('error', 'ไม่ทราบสาเหตุ')}")

    if total_saved:
        import storage

        storage.save_knowledge(db["knowledge"])
    return {
        "ok": bool(files_done),
        "status": "learned",
        "saved_count": total_saved,
        "files": files_done,
        "failures": failures,
    }
