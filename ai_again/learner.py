# -*- coding: utf-8 -*-
"""
learner.py — เครื่องยนต์การเรียนรู้ (Learning Engine)
======================================================
หัวใจของ RCMB: "เรียนรู้ ไม่ใช่แค่ตอบ"
ทุกฟังก์ชันในไฟล์นี้จะไม่พิมพ์ข้อความเอง แต่ "คืนผลลัพธ์" (dict) เพื่อให้
main.py ตัดสินใจว่าจะพูดอย่างไร — ไม่เปิดช่องเรียนรู้ข้อความลูกค้า

ความสามารถหลัก:
1. teach()               สอนความรู้ใหม่ (และอัปเดตของเดิมถ้าหัวข้อซ้ำ)
2. teach_skill()         สอนสกิลแบบเป็นขั้นตอน
3. search_knowledge()    ค้นหาความรู้ (หลายคำ, ให้คะแนน, คืน top N)
4. propose_update()      เก็บ "คำตอบใหม่" รอเจ้าของยืนยัน (ไม่ทับของเก่าทันที)
5. confirm_pending()     ยืนยัน → เขียนทับจริง
6. forget()              ลบความรู้ (ต้องสั่ง /ลืม เท่านั้น)
7. summary_today()       สรุปสิ่งที่เรียนรู้วันนี้
8. stats()               สถิติสำหรับหน้าแรกและ /status
9. save_message()        เก็บแชทล่าสุด 20 ข้อความ
10. remember_preference() จำรสนิยมของพี่บอยลง user.json
"""

from __future__ import annotations

import re
from difflib import SequenceMatcher

import config as C
import schema
import storage

# คำที่ตัดทิ้งตอนค้นหา (คำเชื่อม/คำถามภาษาไทย-อังกฤษ ที่ไม่ช่วยบอกหัวข้อ)
STOPWORDS = {
    "ที่", "ใน", "และ", "กับ", "ของ", "คือ", "อะไร", "ยังไง", "อย่างไร", "ทำไม",
    "เมื่อ", "ไหร่", "ไหน", "การ", "ความ", "ให้", "ได้", "จะ", "ก็", "นะ", "ครับ",
    "ค่ะ", "ผม", "ฉัน", "หนู", "พี่", "น้อง", "มี", "เป็น", "อยู่", "ไป", "มา",
    "อยาก", "รู้", "ถาม", "วิธี", "แบบ", "แล้ว", "บ้าง", "หรือ", "ไม่", "ใช่",
    "the", "a", "an", "is", "are", "to", "of", "how", "what", "why", "do", "does",
}

# คำพ้อง/คำอีสาน-กลาง ที่ควรถือว่าเหมือนกันตอนค้นหา
SYNONYMS = {
    "มอไซค์": ["มอเตอร์ไซค์", "รถเครื่อง", "รถจักรยานยนต์", "motorcycle", "bike"],
    "มอเตอร์ไซค์": ["มอไซค์", "รถเครื่อง", "รถจักรยานยนต์"],
    "น้ำมันเครื่อง": ["oil", "น้ำมันหล่อลื่น", "engine oil"],
    "ซ่อม": ["แก้", "ซ่อมแซม", "repair", "fix"],
    "ราคา": ["เท่าไหร่", "เท่าไร", "กี่บาท", "price", "cost"],
    "โทร": ["เบอร์", "ติดต่อ", "phone", "tel"],
    "อีสาน": ["ลาว", "ภาษาอีสาน", "isan"],
    "เพลง": ["music", "song", "ลูกทุ่ง"],
}

# กลุ่มความคิด (concept) — ใช้จับคู่คำที่พูดต่างกันแต่หมายถึงเรื่องเดียวกัน
# จำเป็นมากกับภาษาไทย เพราะไม่มีช่องว่างระหว่างคำ (ตัดคำไม่ได้แม่น)
CONCEPTS: tuple[tuple[str, ...], ...] = (
    ("เปิด", "ทำการ", "เวลาเปิด", "กี่โมง", "ปิด", "hours", "open", "close"),
    ("ราคา", "บาท", "เท่าไหร่", "เท่าไร", "กี่บาท", "ค่าบริการ", "price", "cost"),
    ("เปลี่ยน", "ถ่าย", "เปลี่ยนถ่าย", "เปลี่ยนใหม่", "replace", "change"),
    ("ซ่อม", "แก้", "ซ่อมแซม", "repair", "fix"),
    ("โทร", "เบอร์", "ติดต่อ", "phone", "call", "tel"),
    ("ที่อยู่", "แผนที่", "อยู่ไหน", "location", "address", "map"),
    ("รับประกัน", "ประกัน", "warranty", "guarantee"),
    ("จอง", "นัด", "คิว", "booking", "queue", "appointment"),
    ("ส่ง", "จัดส่ง", "delivery", "shipping"),
)

_TOPIC_PREFIXES = ("สกิล", "skill", "หัวข้อ", "เรื่อง", "เกี่ยวกับ")

MIN_SCORE = 3.0        # คะแนนขั้นต่ำที่จะถือว่า "เจอ" (ต้องมีหลักฐานเนื้อหาจริง)
HOWTO_MARKERS = ("ยังไง", "อย่างไร", "วิธี", "ขั้นตอน", "ทำไง", "ต้องทำ", "how to", "how do")
PRICE_MARKERS = ("ราคา", "เท่าไหร่", "เท่าไร", "กี่บาท", "ค่าบริการ", "price", "cost")
FUZZY_THRESHOLD = 0.82  # ความคล้ายระดับนี้ถือว่าหัวข้อเดียวกัน


# ==============================================================
# 0) ตัวช่วยพื้นฐาน
# ==============================================================
def _knowledge_list(db: dict) -> list[dict]:
    return db["knowledge"].setdefault("items", [])


def _skill_list(db: dict) -> list[dict]:
    return db["skills"].setdefault("items", [])


def next_id(db: dict, prefix: str) -> str:
    """สร้าง id ใหม่ เช่น K-0007 / S-003 (นับจากเลขมากสุดที่มีอยู่)"""
    items = _skill_list(db) if prefix == "S" else _knowledge_list(db)
    highest = 0
    pattern = re.compile(rf"^{prefix}-(\d+)$")
    for item in items:
        found = pattern.match(str(item.get("id", "")))
        if found:
            highest = max(highest, int(found.group(1)))
    return f"{prefix}-{highest + 1:04d}"


def clean_teach_text(raw: str) -> str:
    """
    ทำความสะอาดข้อความที่พี่บอยพิมพ์:
    - ตัดเครื่องหมายคำพูด/ช่องว่างเกิน
    - รองรับการพิมพ์หลายบรรทัด (เก็บขึ้นบรรทัดใหม่ไว้)
    """
    text = str(raw or "").replace("\r\n", "\n").replace("\r", "\n")
    lines = [re.sub(r"[ \t]+", " ", ln).strip() for ln in text.split("\n")]
    while lines and not lines[0]:
        lines.pop(0)
    while lines and not lines[-1]:
        lines.pop()
    return "\n".join(lines).strip()


def clean_topic(raw: str) -> str:
    """ทำความสะอาดชื่อหัวข้อ (ตัดคำว่า 'สกิล/หัวข้อ/เรื่อง' ที่นำหน้า)"""
    topic = clean_teach_text(raw).replace("\n", " ").strip(" :：-=")
    lowered = topic.lower()
    for prefix in _TOPIC_PREFIXES:
        if lowered.startswith(prefix + " ") or lowered.startswith(prefix):
            candidate = topic[len(prefix):].strip(" :：-=")
            if candidate:
                topic = candidate
            break
    return re.sub(r"\s+", " ", topic).strip()


def split_steps(raw: str) -> list[str]:
    """
    แยกขั้นตอนจากข้อความ เช่น
    "1.ถ่ายน้ำมัน 2.เปลี่ยนกรอง 3.เติมใหม่" → ["ถ่ายน้ำมัน", "เปลี่ยนกรอง", "เติมใหม่"]
    รองรับ: 1) / 1. / 1: / - / • / ขึ้นบรรทัดใหม่ / ขั้นที่ 1
    """
    text = str(raw or "").replace("\r", "")
    if not text.strip():
        return []
    # ถ้ามีการขึ้นบรรทัดใหม่ ให้ยึดบรรทัดเป็นหลัก
    if "\n" in text.strip():
        chunks = [c.strip() for c in text.split("\n")]
    else:
        marker = re.compile(r"(?:^|\s)(?:ขั้นที่|ข้อ)?\s*(\d{1,2})\s*[\.\)\-:：]\s*")
        parts = marker.split(text)
        if len(parts) > 2:
            chunks = []
            # parts = [ก่อนหน้า, เลข, เนื้อ, เลข, เนื้อ, ...]
            for i in range(1, len(parts), 2):
                number = parts[i]
                content = parts[i + 1] if i + 1 < len(parts) else ""
                chunks.append(f"{number}.{content}")
            prefix = parts[0].strip()
            if prefix:
                chunks.insert(0, prefix)
        else:
            chunks = re.split(r"\s*(?:[-•*]|\u2022)\s*|\s*(?:แล้วก็|แล้ว|จากนั้น|ต่อมา|ต่อไป)\s*", text)

    steps: list[str] = []
    for chunk in chunks:
        item = re.sub(r"^\s*(?:ขั้นที่|ข้อ)?\s*\d{1,2}\s*[\.\)\-:：]\s*", "", chunk).strip()
        item = re.sub(r"^[-•*\u2022]\s*", "", item).strip(" .;")
        if item:
            steps.append(item)
    return steps


def _tokens(text: str) -> list[str]:
    """ตัดข้อความเป็นคำ (ภาษาไทยไม่มีช่องว่าง → ใช้ bigram ช่วยจับคำ)"""
    normalized = C.normalize(text)
    if not normalized:
        return []
    words = [w for w in normalized.split(" ") if w]
    out: list[str] = []
    for word in words:
        if word in STOPWORDS or len(word) < 2:
            continue
        out.append(word)
    return out


def _expand(token: str) -> set[str]:
    """รวมคำพ้องของ token ไว้ด้วย เพื่อค้นหาให้เจอแม้พูดต่างกัน"""
    group = {token}
    for key, values in SYNONYMS.items():
        if token == key or token in values:
            group.add(key)
            group.update(values)
    return group


# ---------------------------------------------------------------
# ความคล้ายของข้อความไทย (ภาษาไทยไม่มีช่องว่างระหว่างคำ)
# ---------------------------------------------------------------
def _char_bigrams(text: str) -> set[str]:
    """ตัดข้อความเป็นคู่ตัวอักษร (bigram) — วิธีที่ทนทานสำหรับภาษาไทย"""
    compact = re.sub(r"\s+", "", text or "")
    if len(compact) < 2:
        return {compact} if compact else set()
    return {compact[i:i + 2] for i in range(len(compact) - 1)}


def _longest_common_substring_ratio(a: str, b: str) -> float:
    """
    หา "ส่วนที่ตรงกันยาวที่สุด" แล้วเทียบกับความยาวข้อความสั้น
    เช่น "เปลี่ยนน้ำมันเครื่องยังไง" กับ "วิธีเปลี่ยนน้ำมันเครื่อง" → ตรงกันยาวมาก
    """
    left = re.sub(r"\s+", "", a or "")
    right = re.sub(r"\s+", "", b or "")
    if not left or not right:
        return 0.0
    if left in right or right in left:
        return 1.0
    # ตาราง DP แบบ O(n*m) — ข้อความสั้น (หัวข้อ/คำถาม) จึงเร็วพอ
    previous = [0] * (len(right) + 1)
    best = 0
    for i in range(1, len(left) + 1):
        current = [0] * (len(right) + 1)
        for j in range(1, len(right) + 1):
            if left[i - 1] == right[j - 1]:
                current[j] = previous[j - 1] + 1
                if current[j] > best:
                    best = current[j]
        previous = current
    # หารด้วยความยาวที่ "ยาวกว่า" เพื่อไม่ให้คำนำหน้าแค่บางส่วนได้คะแนนเต็ม
    return best / max(len(left), len(right))


def text_similarity(a: str, b: str) -> float:
    """
    วัดความคล้าย 0..1 โดยใช้สองวิธีร่วมกัน (เหมาะกับภาษาไทย)
    - Dice coefficient ของ bigram → ทนคำสลับ/เติมคำ
    - longest common substring → ทนคำถามยาว ๆ ที่มีหัวข้อฝังอยู่
    """
    left = C.normalize(a)
    right = C.normalize(b)
    if not left or not right:
        return 0.0
    if left == right:
        return 1.0
    grams_a, grams_b = _char_bigrams(left), _char_bigrams(right)
    dice = 0.0
    if grams_a and grams_b:
        dice = 2 * len(grams_a & grams_b) / (len(grams_a) + len(grams_b))
    return max(dice, _longest_common_substring_ratio(left, right))


def _concept_overlap(a: str, b: str) -> int:
    """
    นับจำนวน "ความคิด" ที่ข้อความสองอันพูดถึงร่วมกัน
    เช่น "ร้านเปิดกี่โมง" กับ "เวลาทำการร้าน" อยู่ในกลุ่ม เปิด/ทำการ/เวลา → 1
    """
    left, right = C.normalize(a), C.normalize(b)
    shared = 0
    for group in CONCEPTS:
        in_left = any(term in left for term in group)
        in_right = any(term in right for term in group)
        if in_left and in_right:
            shared += 1
    return shared


def score_item(item: dict, query: str, tokens: list[str]) -> float:
    """ให้คะแนนความเกี่ยวข้องของความรู้ 1 รายการกับคำค้น"""
    normalized_query = C.normalize(query)
    topic_raw = item.get("topic", "")
    answer_raw = item.get("answer", "")
    topic = C.normalize(topic_raw)
    question = C.normalize(item.get("question", ""))
    answer = C.normalize(answer_raw)
    tags = " ".join(C.normalize(t) for t in item.get("tags", []))

    score = 0.0

    # (ก) หัวข้อตรงเป๊ะ
    if normalized_query == topic and topic:
        score += 14

    # (ข) ความคล้ายเชิงตัวอักษร (หัวใจของการค้นภาษาไทย)
    topic_sim = text_similarity(normalized_query, topic)
    if topic_sim >= 0.75:
        score += 10
    elif topic_sim >= 0.55:
        score += 7
    elif topic_sim >= 0.38:
        score += 4
    elif topic_sim >= 0.25:
        score += 1.5

    # (ค) คำถามที่เคยบันทึกไว้ (เช่นจาก ถาม:/ตอบ:)
    if question:
        question_sim = text_similarity(normalized_query, question)
        if question_sim >= 0.6:
            score += 6
        elif question_sim >= 0.4:
            score += 3

    # (ง) คำสำคัญ (ได้ผลดีกับภาษาอังกฤษ/คำไทยที่เว้นวรรค)
    haystack = f"{topic} {question} {tags}"
    for token in tokens:
        variants = _expand(token)
        if any(v in haystack for v in variants):
            score += 3
        elif any(v in answer for v in variants):
            score += 1.5

    # (จ) ความคิดร่วมกัน (concept) — ช่วยจับคู่คำพูดต่างกันในภาษาไทย
    overlap = _concept_overlap(normalized_query, f"{topic_raw} {answer_raw}")
    if overlap:
        score += min(overlap, 2) * 1.8

    # (ฉ) ต้องมี "หลักฐานเนื้อหา" จริงอย่างน้อย 1 อย่าง ถึงจะถือว่าเจอ
    #     หลักฐาน = หัวข้อคล้ายพอ / คำคัญตรง / ความคิดร่วมกัน
    #     (กันกรณีแค่มีเสียง/คำบังเอิญพ้องกัน เช่น "เครื่อง" ใน "เครื่องบิน")
    token_hit = False
    for token in tokens:
        if any(v in haystack for v in _expand(token)):
            token_hit = True
            break
    anchor = topic_sim >= 0.38 or token_hit or overlap > 0
    if score <= 0 or not anchor:
        return 0.0

    # (ฉ) แยก "ถามวิธี" กับ "ถามราคา" ให้ตรงเจตนา
    wants_howto = any(marker in normalized_query for marker in HOWTO_MARKERS)
    wants_price = any(marker in normalized_query for marker in PRICE_MARKERS)
    looks_price = ("บาท" in answer or "ราคา" in topic_raw or "ค่าบริการ" in answer)
    looks_howto = ("ขั้น" in answer or "วิธี" in topic_raw)

    if wants_howto and not wants_price:
        score += 2 if looks_howto else 0
        score -= 3 if looks_price else 0
    elif wants_price and not wants_howto:
        score += 2 if looks_price else 0
        score -= 3 if looks_howto else 0

    # (ฉ) ความมั่นใจมีผลเล็กน้อย (ของที่มั่นใจกว่าได้เปรียบ)
    score += (item.get("confidence", 0) / 100.0) * 0.5
    return score


def search_knowledge(db: dict, query: str, limit: int = 3, min_score: float = MIN_SCORE) -> list[dict]:
    """
    ค้นหาความรู้ ตามหัวข้อ/คำถาม/คำตอบ/แท็ก
    คืนรายการที่เรียงจากคะแนนมากไปน้อย พร้อม key '_score'
    """
    query = str(query or "").strip()
    if not query:
        return []
    tokens = _tokens(query)
    normalized_query = C.normalize(query)

    scored: list[tuple[float, dict]] = []
    for item in _knowledge_list(db):
        points = score_item(item, query, tokens)
        if points > 0:
            scored.append((points, item))

    # ถ้าไม่มี token เลย (เช่นถามด้วยอีโมจิ) ให้ลองเทียบหัวข้อแบบหลวม ๆ
    if not scored and normalized_query:
        for item in _knowledge_list(db):
            if normalized_query in C.normalize(item.get("topic", "")):
                scored.append((MIN_SCORE, item))

    # A relevant record from the owner / files / prior conversation always
    # outranks automatically learned Google snippets. Snippets remain useful
    # as a fallback only when no non-Google record matches this query.
    non_google = [pair for pair in scored if pair[1].get("source") != "google_search"]
    if non_google:
        scored = non_google

    scored.sort(key=lambda pair: pair[0], reverse=True)
    results = []
    for points, item in scored:
        if points < min_score:
            continue
        copy = dict(item)
        copy["_score"] = round(points, 1)
        results.append(copy)
        if len(results) >= limit:
            break
    return results


def search_skills(db: dict, query: str, limit: int = 3) -> list[dict]:
    """ค้นหาสกิลจากชื่อสกิลและขั้นตอน"""
    query = str(query or "").strip()
    if not query:
        return []
    tokens = _tokens(query)
    normalized_query = C.normalize(query)
    scored: list[tuple[float, dict]] = []
    for item in _skill_list(db):
        name = C.normalize(item.get("skill_name", ""))
        steps = C.normalize(" ".join(item.get("steps", [])))
        points = 0.0
        if normalized_query and normalized_query == name:
            points += 12
        elif normalized_query and name and (normalized_query in name or name in normalized_query):
            points += 7
        for token in tokens:
            variants = _expand(token)
            if any(v in name for v in variants):
                points += 3
            elif any(v in steps for v in variants):
                points += 1
        if points >= MIN_SCORE:
            copy = dict(item)
            copy["_score"] = round(points, 1)
            scored.append((points, copy))
    scored.sort(key=lambda pair: pair[0], reverse=True)
    return [item for _, item in scored[:limit]]


# ==============================================================
# 2) การสอนความรู้ (Teach)
# ==============================================================
def find_by_topic(db: dict, topic: str) -> dict | None:
    """หาความรู้ที่มีหัวข้อเดียวกัน (ตรงเป๊ะก่อน แล้วค่อยใช้ความคล้าย)"""
    target = C.normalize(topic)
    if not target:
        return None
    best: tuple[float, dict] | None = None
    for item in _knowledge_list(db):
        current = C.normalize(item.get("topic", ""))
        if current == target:
            return item
        ratio = SequenceMatcher(None, target, current).ratio()
        if ratio >= 0.9 and (best is None or ratio > best[0]):
            best = (ratio, item)
    return best[1] if best else None


def teach(
    db: dict,
    topic: str,
    answer: str,
    source: str = "manual",
    question: str = "",
    confidence: int | None = None,
    taught_by: str = C.OWNER_NAME,
    tags: list[str] | None = None,
    autosave: bool = True,
) -> dict:
    """
    สอนความรู้ใหม่
    - ถ้าหัวข้อซ้ำ → อัปเดตคำตอบเดิม (ไม่สร้างซ้ำกลายเป็นขยะ)
    - ถ้าใหม่ → เพิ่มรายการพร้อม id, เวลา, ความมั่นใจ
    คืน {"ok", "status": "created"|"updated", "item", "knowledge"}
    """
    if str(source or "").strip().lower() == "facebook_page":
        return {
            "ok": False,
            "status": "disabled",
            "error": "ปิดรับข้อความลูกค้าตามนโยบายความเป็นส่วนตัว",
        }

    topic = clean_topic(topic)
    answer = clean_teach_text(answer)
    if not topic or not answer:
        return {"ok": False, "error": "ต้องมีทั้งหัวข้อและความรู้ครับ", "status": "invalid"}

    if confidence is None:
        confidence = C.CONFIDENCE_BY_SOURCE.get(source, 70)

    existing = find_by_topic(db, topic)
    if existing:
        was_google_snippet = existing.get("source") == "google_search"
        existing["answer"] = answer
        if question:
            existing["question"] = clean_teach_text(question)
        elif was_google_snippet:
            existing["question"] = ""
        existing["confidence"] = max(existing.get("confidence", 0), int(confidence))
        existing["updated"] = C.stamp()
        existing["source"] = source or existing.get("source", "manual")
        if was_google_snippet and existing["source"] != "google_search":
            existing["time"] = C.stamp()
            existing["taught_by"] = taught_by
            existing["auto_learned"] = False
            existing["manual_override"] = True
            existing["tags"] = [
                tag for tag in existing.get("tags", [])
                if tag not in {"google-search", "auto-learned", "snippet-only"}
            ]
        if tags:
            existing["tags"] = sorted({*existing.get("tags", []), *tags})
        if autosave:
            storage.save_knowledge(db["knowledge"])
        return {"ok": True, "status": "updated", "item": existing, "knowledge": db["knowledge"]}

    item = schema.new_knowledge_item(
        topic=topic,
        answer=answer,
        source=source,
        taught_by=taught_by,
        confidence=int(confidence),
        question=question,
        tags=tags,
        item_id=next_id(db, "K"),
    )
    _knowledge_list(db).append(item)
    db["user"].setdefault("counters", {})
    db["user"]["counters"]["knowledge_taught"] = db["user"]["counters"].get("knowledge_taught", 0) + 1
    if autosave:
        storage.save_knowledge(db["knowledge"])
        storage.save_user(db["user"])
    return {"ok": True, "status": "created", "item": item, "knowledge": db["knowledge"]}


def teach_skill(
    db: dict,
    skill_name: str,
    steps: list[str] | str,
    examples: list[str] | None = None,
    source: str = "manual",
    confidence: int | None = None,
    skill_id: str = "",
    autosave: bool = True,
) -> dict:
    """สอนสกิล (ขั้นตอน) — ชื่อซ้ำจะอัปเดตขั้นตอนเดิม"""
    name = clean_topic(skill_name)
    parsed = split_steps(steps) if isinstance(steps, str) else [str(s).strip() for s in steps]
    parsed = [s for s in parsed if s]
    if not name or not parsed:
        return {"ok": False, "error": "ต้องมีชื่อสกิลและขั้นตอนครับ", "status": "invalid"}

    # ถ้าส่ง skill_id มา ให้แก้ตัวนั้นตรง ๆ (ใช้ตอนเทรนสดจาก /สอน สกิล)
    target = None
    if skill_id:
        target = next((s for s in _skill_list(db) if s.get("id") == skill_id), None)
    if target is None:
        target = next(
            (s for s in _skill_list(db) if C.normalize(s.get("skill_name", "")) == C.normalize(name)),
            None,
        )

    if target:
        target["steps"] = parsed
        if examples:
            target["examples"] = [str(e) for e in examples]
        target["updated"] = C.stamp()
        target["confidence"] = max(target.get("confidence", 0), int(confidence or 90))
        if autosave:
            storage.save_skills(db["skills"])
        return {"ok": True, "status": "updated", "item": target, "skills": db["skills"]}

    item = schema.new_skill_item(
        skill_name=name,
        steps=parsed,
        examples=examples,
        source=source,
        confidence=int(confidence if confidence is not None else C.CONFIDENCE_BY_SOURCE.get(source, 80)),
        item_id=next_id(db, "S"),
    )
    _skill_list(db).append(item)
    db["user"].setdefault("counters", {})
    db["user"]["counters"]["skills_taught"] = db["user"]["counters"].get("skills_taught", 0) + 1
    if autosave:
        storage.save_skills(db["skills"])
        storage.save_user(db["user"])
    return {"ok": True, "status": "created", "item": item, "skills": db["skills"]}


# ==============================================================
# 3) แก้ไขความรู้ (ต้องยืนยันก่อนทับของเดิม)
# ==============================================================
def propose_update(db: dict, topic: str, new_answer: str, source: str = "manual") -> dict:
    """
    เก็บ "คำตอบใหม่" ไว้รอเจ้าของยืนยันใน memory.pending
    เหตุผล: กัน AI เขียนทับความรู้ที่สอนไว้ด้วยข้อมูลที่ยังไม่ตรวจ
    """
    topic = clean_topic(topic)
    new_answer = clean_teach_text(new_answer)
    if not topic or not new_answer:
        return {"ok": False, "status": "invalid", "error": "ต้องมีหัวข้อและคำตอบใหม่ครับ"}

    existing = find_by_topic(db, topic)
    pending = {
        "kind": "update",
        "question": topic,
        "new_answer": new_answer,
        "source": source,
        "created": C.stamp(),
        "target_id": existing.get("id") if existing else None,
    }
    db["memory"]["pending"] = pending
    storage.save_memory(db["memory"])
    return {
        "ok": True,
        "status": "existing" if existing else "new",
        "pending": pending,
        "existing": existing,
    }


def confirm_pending(db: dict) -> dict:
    """ยืนยันงานที่ค้าง: เขียนคำตอบใหม่ทับของเดิม หรือสร้างใหม่ถ้าไม่มี"""
    pending = db["memory"].get("pending")
    if not pending:
        return {"ok": False, "status": "none"}

    kind = pending.get("kind")
    if kind == "update":
        result = teach(
            db,
            topic=pending.get("question", ""),
            answer=pending.get("new_answer", ""),
            source=pending.get("source", "manual"),
            confidence=95,
        )
    elif kind == "teach":
        result = teach(
            db,
            topic=pending.get("topic") or pending.get("question", ""),
            answer=pending.get("new_answer", ""),
            source=pending.get("source", "chat"),
            question=pending.get("question", ""),
            confidence=pending.get("confidence"),
        )
    else:
        result = {"ok": False, "status": "unknown"}

    if result.get("ok"):
        db["memory"]["pending"] = None
        storage.save_memory(db["memory"])
    result["pending"] = pending
    return result


def cancel_pending(db: dict) -> bool:
    """ยกเลิกงานที่ค้าง"""
    had = db["memory"].get("pending") is not None
    db["memory"]["pending"] = None
    if had:
        storage.save_memory(db["memory"])
    return had


# ==============================================================
# 4) ลบ / ลืมความรู้
# ==============================================================
def forget(db: dict, topic: str, autosave: bool = True) -> dict:
    """
    ลบความรู้ตามหัวข้อ — คืนผลว่าลบได้กี่รายการ
    (กฎ: ห้ามลบเงียบ ๆ ต้องมาจากคำสั่ง /ลืม ของเจ้าของเท่านั้น)
    """
    target = C.normalize(clean_topic(topic))
    if not target:
        return {"ok": False, "status": "invalid", "removed": []}

    removed: list[dict] = []
    kept: list[dict] = []
    for item in _knowledge_list(db):
        current = C.normalize(item.get("topic", ""))
        ratio = SequenceMatcher(None, target, current).ratio() if current else 0
        if current == target or ratio >= 0.88:
            removed.append(item)
        else:
            kept.append(item)

    if not removed:
        return {"ok": False, "status": "not_found", "removed": []}

    db["knowledge"]["items"] = kept

    # ลบสกิลที่ชื่อตรงกันด้วย (ถ้ามี)
    removed_skills = []
    kept_skills = []
    for skill in _skill_list(db):
        if C.normalize(skill.get("skill_name", "")) == target:
            removed_skills.append(skill)
        else:
            kept_skills.append(skill)
    if removed_skills:
        db["skills"]["items"] = kept_skills

    if autosave:
        storage.save_knowledge(db["knowledge"])
        if removed_skills:
            storage.save_skills(db["skills"])
    return {"ok": True, "status": "forgotten", "removed": removed, "removed_skills": removed_skills}


# ==============================================================
# 5) สรุปการเรียนรู้
# ==============================================================
def _item_day(item: dict) -> str:
    return str(item.get("time", ""))[:10]


def _item_update_day(item: dict) -> str:
    return str(item.get("updated") or item.get("time", ""))[:10]


def summary_today(db: dict, day: str | None = None) -> dict:
    """
    สรุปสิ่งที่เรียนรู้วันนี้:
    - ความรู้ที่เพิ่มวันนี้ / ที่ถูกแก้ไขวันนี้
    - สกิลที่เพิ่มวันนี้
    - คำถามที่ยังตอบไม่ได้ (unknown log) วันนี้
    """
    day = day or C.today_iso()
    added = [i for i in _knowledge_list(db) if _item_day(i) == day]
    updated = [
        i for i in _knowledge_list(db)
        if _item_update_day(i) == day and _item_day(i) != day
    ]
    skills = [s for s in _skill_list(db) if _item_day(s) == day]
    unknown = [
        u for u in db["memory"].get("unknown_log", [])
        if str(u.get("time", ""))[:10] == day
    ]
    return {
        "day": day,
        "added": added,
        "updated": updated,
        "skills": skills,
        "unknown": unknown,
        "total": len(added) + len(updated) + len(skills),
    }


def list_topics(db: dict) -> list[dict]:
    """รายการหัวข้อทั้งหมด (เรียงตามเวลาที่สอนล่าสุด)"""
    items = list(_knowledge_list(db))
    items.sort(key=lambda i: str(i.get("updated") or i.get("time") or ""), reverse=True)
    return items


# ==============================================================
# 6) สถิติ
# ==============================================================
def stats(db: dict) -> dict:
    """ตัวเลขสรุปสำหรับ banner หน้าแรก และคำสั่ง /status"""
    knowledge_items = _knowledge_list(db)
    skill_items = _skill_list(db)
    user = db.get("user", {})
    tonight = summary_today(db)
    by_source: dict[str, int] = {}
    total_confidence = 0
    for item in knowledge_items:
        by_source[item.get("source", "manual")] = by_source.get(item.get("source", "manual"), 0) + 1
        total_confidence += int(item.get("confidence", 0))
    return {
        "knowledge": len(knowledge_items),
        "skills": len(skill_items),
        "memory": len(db["memory"].get("messages", [])),
        "sessions": db["memory"].get("sessions", 0),
        "total_messages": db["memory"].get("total_messages", 0),
        "learned_today": tonight["total"],
        "unknown_today": len(tonight["unknown"]),
        "avg_confidence": round(total_confidence / len(knowledge_items), 1) if knowledge_items else 0,
        "by_source": by_source,
        "owner": user.get("name", C.OWNER_NAME),
        "studio": user.get("studio", C.STUDIO),
    }


# ==============================================================
# 7) ความจำแชท (ชั้นที่ 1)
# ==============================================================
def save_message(db: dict, role: str, text: str, autosave: bool = False) -> dict:
    """
    เก็บข้อความลง memory.json — เก็บแค่ 20 ข้อความล่าสุด
    (ตัดของเก่าทิ้งอัตโนมัติ ไม่ให้ไฟล์บวม)
    """
    memory = db["memory"]
    memory.setdefault("messages", []).append(
        {"role": role, "text": str(text), "time": C.stamp()}
    )
    limit = int(memory.get("max_messages") or C.MAX_CHAT_MEMORY)
    if len(memory["messages"]) > limit:
        memory["messages"] = memory["messages"][-limit:]
    memory["total_messages"] = int(memory.get("total_messages", 0)) + 1
    if autosave:
        storage.save_memory(memory)
    return memory


def recent_messages(db: dict, count: int = 6) -> list[dict]:
    """ดึงข้อความล่าสุด (ไว้ใช้สร้างบริบทให้ AI)"""
    messages = db["memory"].get("messages", [])
    return messages[-count:] if count else list(messages)


def log_unknown(db: dict, question: str, channel: str = "chat", autosave: bool = False) -> dict:
    """
    บันทึกคำถามที่ AI ตอบไม่ได้ลง unknown_log — ไม่สร้าง pending task และไม่ถามให้สอนอัตโนมัติ
    ถ้าถามซ้ำจะนับจำนวนครั้งขึ้น (ช่วยดูว่าเรื่องไหนยังไม่มีคำตอบ)
    """
    log = db["memory"].setdefault("unknown_log", [])
    key = C.normalize(question)
    for entry in log:
        if C.normalize(entry.get("question", "")) == key and not entry.get("resolved"):
            entry["count"] = int(entry.get("count", 1)) + 1
            entry["last_time"] = C.stamp()
            if autosave:
                storage.save_memory(db["memory"])
            return entry
    entry = {
        "question": question.strip(),
        "channel": channel,
        "time": C.stamp(),
        "count": 1,
        "resolved": False,
    }
    log.append(entry)
    if len(log) > 100:
        db["memory"]["unknown_log"] = log[-100:]
    db["user"].setdefault("counters", {})
    db["user"]["counters"]["unknown_asked"] = db["user"]["counters"].get("unknown_asked", 0) + 1
    if autosave:
        storage.save_memory(db["memory"])
    return entry


def resolve_unknown(db: dict, question: str) -> bool:
    """ทำเครื่องหมายว่าคำถามที่เคยตอบไม่ได้ ได้รับการสอนแล้ว"""
    key = C.normalize(question)
    changed = False
    for entry in db["memory"].get("unknown_log", []):
        if C.normalize(entry.get("question", "")) == key and not entry.get("resolved"):
            entry["resolved"] = True
            entry["resolved_time"] = C.stamp()
            changed = True
    if changed:
        storage.save_memory(db["memory"])
    return changed


def pending_questions(db: dict, limit: int = 6) -> list[dict]:
    """คำถามที่ยังไม่พบคำตอบ (ไม่รวมที่แก้แล้ว) เรียงตามจำนวนครั้งที่ถูกถาม"""
    items = [u for u in db["memory"].get("unknown_log", []) if not u.get("resolved")]
    items.sort(key=lambda u: int(u.get("count", 1)), reverse=True)
    return items[:limit]


# ==============================================================
# 8) โปรไฟล์ผู้ใช้ (ชั้นที่ 4)
# ==============================================================
def remember_preference(db: dict, text: str, autosave: bool = True) -> dict:
    """จำรสนิยม/ข้อเท็จจริงของพี่บอยลง user.json (ไม่ซ้ำของเดิม)"""
    text = clean_teach_text(text)
    if not text:
        return {"ok": False, "status": "invalid"}

    user = db["user"]
    key = C.normalize(text)

    # ถ้าเป็นเรื่องรสนิยม (ชอบ/ไม่ชอบ) เก็บใน likes ด้วย
    is_preference = bool(re.search(r"(ชอบ|ไม่ชอบ|ถนัด|เกลียด|มักจะ|ปกติ)", text, re.I))
    bucket = "preferences" if is_preference else "facts"
    current = user.setdefault(bucket, [])
    if any(C.normalize(existing) == key for existing in current):
        return {"ok": True, "status": "duplicate", "bucket": bucket, "text": text}
    current.append(text)

    if is_preference:
        payload = re.sub(r"^(พี่บอย)?\s*(ชอบ|ไม่ชอบ|ถนัด|เกลียด)\s*", "", text).strip()
        if payload and not any(C.normalize(l) == C.normalize(payload) for l in user.get("likes", [])):
            user.setdefault("likes", []).append(payload)

    user["updated"] = C.stamp()
    if autosave:
        storage.save_user(user)
    return {"ok": True, "status": "remembered", "bucket": bucket, "text": text}


def profile_lines(db: dict) -> list[str]:
    """สรุปโปรไฟล์พี่บอยแบบอ่านง่าย"""
    user = db["user"]
    lines = [
        f"👤 ชื่อ: {user.get('name')} ({user.get('full_name')})",
        f"🏍️ สตูดิโอ: {user.get('studio')} — {user.get('location')}",
        f"🗣️ ภาษา: {', '.join(user.get('languages', []))}",
        f"🎯 สไตล์การตอบ: {user.get('style', {}).get('tone', '-')}",
    ]
    likes = user.get("likes") or []
    if likes:
        lines.append(f"❤️ ชอบ: {', '.join(likes)}")
    prefs = user.get("preferences") or []
    if prefs:
        lines.append("📌 สิ่งที่จำเกี่ยวกับพี่บอย:")
        lines.extend(f"   • {p}" for p in prefs[-6:])
    return lines
