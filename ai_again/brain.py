# -*- coding: utf-8 -*-
"""
brain.py — สมองกลางของ RCMB (Central Brain)
================================================
นี่คือ "ULTRATHINK" ของ RCMB — คิดเป็นขั้น ก่อนตอบทุกครั้ง

ขั้นตอนหลัก (ทุกครั้งที่พี่บอยพิมพ์อะไรมาที่ไม่ใช่คำสั่ง /):
  ขั้น 1 เข้าใจเจตนา (understand)   — ทักทาย? ถาม? สั่งงาน? เล่าเรื่อง?
  ก่อนค้นความจำ                   — วัน/เวลาจากระบบ และ brief ปัจจุบันที่ตรง intent
  ขั้น 2 ค้นความจำ (recall)         — ค้น knowledge + skills (หลายคำ, ให้คะแนน)
  ขั้น 3 ฐานพื้นฐาน / Motozmo (ซ่อมมอเตอร์ไซค์) — ตอบจากแหล่งที่เหมาะสม
  ขั้น 4 Public AI (ถ้า opt-in)       — ใช้ประวัติในเครื่องช่วยเข้าใจ follow-up; search ได้เฉพาะข้อความรอบปัจจุบัน แล้วให้ AI วิเคราะห์ snippets/บริบทที่จำกัด
  ขั้น 5 หากไม่มีผล/AI ปิด            — Wikipedia / Google ตามเงื่อนไข; ไม่ส่ง transcript เต็มและไม่ auto-learn คำตอบ AI

หลักการที่ต้องยึด:
- ไม่เดา ถ้าไม่พบ → แจ้งตรง ๆ และจด unknown โดยไม่ถามให้สอนอัตโนมัติ
- /สอน ยังคงเป็นช่องทาง manual; ความรู้เจ้าของชนะผลค้นสาธารณะอัตโนมัติเสมอ
- ทุกคำตอบที่มาจากความรู้ที่สอนไว้ → อ้างอิง "จากที่พี่สอนผมเมื่อ..."
- ถ้าเจอหลายรายการ → ให้เลือกสูงสุด 3 อัน ไม่เดาเอาอันเดียว
- ถ้าคำตอบใหม่ขัดของเก่า → ไม่ทับทันที เก็บรอเจ้าของยืนยัน (กันข้อมูลเสีย)

ผลลัพธ์ทุกฟังก์ชันเป็น dict (ไม่พิมพ์เอง) เพื่อให้ main.py / ช่องทางอื่น
(เช่น เพจ Facebook, LINE ในอนาคต) เอาไปจัดรูปแบบเองได้
"""

from __future__ import annotations

import random
import re

import config as C
import fundamentals
import google_search
import learner
import model_inventory
import motozmo
import osiris
import public_ai
import public_search
import wikipedia_research

# ---------------------------------------------------------------
# ประเภทเจตนา (intent)
# ---------------------------------------------------------------
INTENT_GREETING = "greeting"
INTENT_FAREWELL = "farewell"
INTENT_THANKS = "thanks"
INTENT_SMALLTALK = "smalltalk"
INTENT_QUESTION = "question"
INTENT_COMMANDY = "command"
INTENT_BLANK = "blank"
INTENT_CONFIRM = "confirm"

# คำที่บอกว่าเป็นคำถาม
_QUESTION_MARKERS = (
    "อะไร", "ยังไง", "อย่างไร", "ทำไม", "ที่ไหน", "เมื่อไหร่", "กี่", "ไหม", "มั้ย",
    "หรือเปล่า", "หรือไม่", "เท่าไหร่", "เท่าไร", "ช่วยบอก", "บอกหน่อย", "คือ",
    "how", "what", "why", "where", "when", "which", "who",
)

# คำที่บอกว่าเป็นคำสั่ง/ขอให้ทำ
_COMMAND_MARKERS = (
    "ช่วย", "ทำให้", "เปิด", "ปิด", "รัน", "เช็ค", "ตรวจ", "ดูให้", "หาให้",
    "คำนวณ", "เขียน", "สร้าง", "แก้ให้", "สรุปให้", "บอกวิธี",
)

# คำตอบรับสั้น ๆ ของเจ้าของ
_ACK_WORDS = {"อืม", "เออ", "โอเค", "ok", "ได้", "จ้า", "จ้ะ", "ครับ", "ค่ะ", "嗯"}
_FOLLOWUP_PREFIXES = (
    "แล้ว", "และ", "มัน", "อันนี้", "อันนั้น", "เรื่องนี้", "แบบนี้", "ตัวนี้", "รุ่นนี้", "รุ่นนั้น",
    "ยี่ห้อนี้", "คนนี้", "ต่ออีก", "ขยายความ", "ขอเพิ่ม", "หมายถึงอะไร", "เพราะอะไร",
    "what about", "how about", "and then", "tell me more",
)
_FOLLOWUP_MARKERS = (
    "เท่าไหร่", "เท่าไร", "ต่อจาก", "มัน", "อันนี้", "อันนั้น", "เรื่องนี้", "ตัวนี้", "รุ่นนี้",
    "รุ่นนั้น", "ยี่ห้อนี้", "แบบนั้น", "แบบนี้", "นั่น", "อันดังกล่าว",
)


def resolve_followup_query(query: str, messages: object) -> tuple[str, bool]:
    """Resolve follow-ups for local classification only; never use the result as a search query."""
    current = wikipedia_research.sanitize_query(query)
    if not wikipedia_research.is_safe_query(current):
        return query, False
    normalized = C.normalize(current)
    if not normalized or len(normalized) > 100:
        return current, False
    english_followup = re.search(r"(?<![a-z0-9])(?:it|its|that|this|they|them|those)(?![a-z0-9])", normalized)
    is_followup = normalized.startswith(tuple(C.normalize(item) for item in _FOLLOWUP_PREFIXES))
    is_followup = is_followup or any(C.normalize(marker) in normalized for marker in _FOLLOWUP_MARKERS)
    is_followup = is_followup or bool(english_followup)
    if not is_followup or not isinstance(messages, list):
        return current, False

    for message in reversed(messages[-12:]):
        if not isinstance(message, dict) or message.get("role") not in {"owner", "user"}:
            continue
        previous = wikipedia_research.sanitize_query(message.get("text", ""))
        if not previous or not wikipedia_research.is_safe_query(previous):
            continue
        previous_normalized = C.normalize(previous)
        if len(previous_normalized) < 4 or previous_normalized in {C.normalize(word) for word in _ACK_WORDS}:
            continue
        budget = min(100, wikipedia_research.MAX_QUERY_CHARS - len(current) - 3)
        if budget < 12:
            return current, False
        context = C.one_line(previous, budget)
        combined = wikipedia_research.sanitize_query(f"{context} — {current}")
        if wikipedia_research.is_safe_query(combined):
            return combined, True
        return current, False
    return current, False


class Brain:
    """
    สมองกลาง — เก็บ reference ของ db (โหลดจาก storage) ไว้ทำงาน
    สร้างครั้งเดียวตอนเปิดโปรแกรม แล้วใช้ต่อทั้ง session
    """

    def __init__(
        self,
        db: dict,
        session_context: dict | None = None,
        online_research: bool = False,
        online_google_search: bool = False,
        online_public_ai: bool = False,
        online_motozmo: bool = False,
    ):
        self.db = db
        # Ephemeral OSIRIS context loaded when App starts; never written to db.
        self.session_context = session_context
        # Direct Brain users/tests are offline by default. App opts into each research provider explicitly.
        self.online_research = bool(online_research)
        self.online_google_search = bool(online_google_search)
        self.online_public_ai = bool(online_public_ai)
        self.online_motozmo = bool(online_motozmo)
        self.last_thought: dict = {}

    def _search_then_analyze(
        self,
        current_query: str,
        *,
        require_sources: bool = False,
        context_messages: object = None,
    ) -> dict:
        """Search only the current turn; Public AI may also receive bounded, scrubbed context."""
        allow_network = self.online_public_ai and public_ai.is_enabled()
        if not allow_network:
            return {
                "keyless": {"status": "disabled"}, "google": None, "selected": None,
                "sources": [], "source_records": [], "analysis": None, "generic": None,
            }
        try:
            keyless = public_search.search(current_query, allow_network=allow_network)
        except Exception:  # noqa: BLE001 — optional public search must not stop the assistant
            keyless = {"status": "unavailable"}

        selected = keyless if keyless.get("status") == "found" else None
        google_result = None
        source_rows = selected.get("results", []) if isinstance(selected, dict) else []
        source_records = []
        if not selected and keyless.get("status") not in {"unsafe_query", "disabled"} and self.online_google_search:
            try:
                google_result = google_search.search(current_query, allow_network=True)
            except Exception:  # noqa: BLE001 — a configured Google fallback is optional
                google_result = {"status": "unavailable", "error": "network_unavailable"}
            if isinstance(google_result, dict) and google_result.get("status") == "found":
                source_rows = [
                    {
                        **item,
                        "snippet": item.get("content_excerpt") or item.get("snippet", ""),
                        "provider": "Google Search",
                    }
                    for item in google_search._result_sources(google_result)
                ]
                if source_rows:
                    selected = google_result

        if not isinstance(source_rows, list):
            source_rows = []
        source_rows = source_rows[:public_ai.MAX_SEARCH_RESULTS]

        if selected and source_rows:
            try:
                analysis = public_ai.analyze_search_results(
                    current_query, source_rows, allow_network=allow_network,
                    context_messages=context_messages,
                )
            except Exception:  # noqa: BLE001 — preserve citations if the model is unavailable
                analysis = {"status": "unavailable"}
        else:
            analysis = None

        if isinstance(selected, dict) and selected is keyless:
            fetched_at = selected.get("fetched_at")
            provider = selected.get("provider_label") or "Public Search"
            source_records = [
                {
                    "id": f"public-search:{item.get('provider', 'public')}:{index}",
                    "topic": item.get("title", ""),
                    "url": item.get("url", ""),
                    "snippet": item.get("snippet", ""),
                    "source": provider,
                    "time": fetched_at,
                    "evidence_type": "public_search_snippet",
                }
                for index, item in enumerate(source_rows, 1) if isinstance(item, dict)
            ]
        elif selected is not None and google_result:
            source_records = [
                {
                    "id": f"google-search:{index}",
                    "topic": item.get("title", ""),
                    "url": item.get("url", ""),
                    "search_url": item.get("search_url", ""),
                    "snippet": item.get("snippet", ""),
                    "content_excerpt": item.get("content_excerpt", ""),
                    "page_read_status": item.get("page_read_status", ""),
                    "page_fetched_at": item.get("page_fetched_at", ""),
                    "content_type": item.get("content_type", ""),
                    "source": "Google Search",
                    "time": google_result.get("fetched_at"),
                    "evidence_type": "google_search_snippet",
                }
                for index, item in enumerate(source_rows, 1) if isinstance(item, dict)
            ]

        generic = None
        if (
            not selected and not require_sources
            and keyless.get("status") not in {"unsafe_query", "disabled"}
        ):
            try:
                # Preserve the old no-source fallback, but only after the keyless
                # engines (and any explicitly enabled Google fallback) were tried.
                generic = public_ai.ask(
                    current_query, allow_network=allow_network, context_messages=context_messages,
                )
            except Exception:  # noqa: BLE001 — optional model must not stop the assistant
                generic = {"status": "unavailable", "query": C.one_line(current_query, 120)}
        return {
            "keyless": keyless,
            "google": google_result,
            "selected": selected,
            "sources": source_rows if selected else [],
            "source_records": source_records,
            "analysis": analysis,
            "generic": generic,
        }

    @staticmethod
    def _search_bundle_text(bundle: dict, current_query: str) -> str:
        keyless = bundle.get("keyless")
        google_result = bundle.get("google")
        selected = bundle.get("selected")
        if selected is not None and selected is keyless:
            return public_search.format_result(keyless)
        if selected is not None and selected is google_result:
            records = bundle.get("source_records", [])
            lines = ["🔎 ผลค้น Google Search — snippets/ข้อความคัดจากผลค้น; อ้างอิง [เลข] ด้านล่าง"]
            for index, item in enumerate(records, 1):
                if not isinstance(item, dict):
                    continue
                title = C.one_line(str(item.get("topic") or "ผลค้น Google"), 180)
                evidence = C.one_line(str(item.get("content_excerpt") or item.get("snippet") or ""), 700)
                url = str(item.get("url") or "")
                if not evidence or not url:
                    continue
                lines.append(f"[{index}] {title}\n    {evidence}\n    {url}")
            lines.append("ข้อความค้นอาจไม่ครบหรือล้าสมัย; เปิดต้นทางตรวจสอบก่อนใช้")
            return "\n".join(lines)
        parts = [public_search.format_result(keyless)]
        if isinstance(google_result, dict) and google_result.get("status") not in {"not_configured", "disabled"}:
            parts.append(google_search.format_result(google_result, current_query))
        return "\n\n".join(part for part in parts if part)

    def _answer_with_required_search(
        self,
        result: dict,
        steps: list[str],
        current_query: str,
        context_messages: object,
    ) -> dict:
        """Require live evidence, searching only this turn; context is sent to Public AI only."""
        steps.append("3) ค้น DuckDuckGo/Bing ด้วยข้อความรอบนี้เท่านั้น; ใช้ Google เฉพาะเมื่อเปิดและ no-key search ไม่มีผล")
        bundle = self._search_then_analyze(
            current_query, require_sources=True, context_messages=context_messages,
        )
        analysis = bundle.get("analysis")
        source_text = self._search_bundle_text(bundle, current_query)
        if isinstance(analysis, dict) and analysis.get("status") == "found":
            steps.append("4) Public AI วิเคราะห์ snippets พร้อมเลขอ้างอิงและบริบท follow-up ที่กรอง/จำกัด; ไม่ส่ง transcript เต็ม")
            result["reply"] = public_ai.format_search_analysis(analysis) + "\n\n" + source_text
            result["sources"] = [{
                "id": "public-ai:search-analysis",
                "topic": current_query,
                "source": "AI Horde public AI",
                "model": analysis.get("model", ""),
                "time": analysis.get("fetched_at"),
                "evidence_type": "search_grounded_generated",
            }] + bundle.get("source_records", [])
        elif bundle.get("selected") is not None:
            steps.append("4) พบผลค้นสดแต่ AI วิเคราะห์ไม่ได้ → แสดง snippets พร้อมแหล่งอ้างอิง โดยไม่เดาแทน")
            result["reply"] = public_ai.format_search_analysis(analysis or {"status": "unavailable"}) + "\n\n" + source_text
            result["sources"] = bundle.get("source_records", [])
        else:
            steps.append("4) ไม่พบผลค้นสดที่ใช้ยืนยัน → ไม่ใช้ AI แบบไม่มีแหล่งหรือข้อมูล cache ตอบแทน")
            result["reply"] = "⚠️ ยังหาผลค้นสดที่ใช้ยืนยันไม่ได้ จึงไม่เดาคำตอบปัจจุบันครับ\n\n" + source_text
        result["topic_hint"] = current_query
        self.last_thought = result
        return result

    # ==========================================================
    # ขั้น 1: เข้าใจเจตนา
    # ==========================================================
    def detect_intent(self, text: str) -> str:
        raw = str(text or "").strip()
        if not raw:
            return INTENT_BLANK

        low = raw.lower()
        normalized = C.normalize(raw)

        if any(low == w or low.startswith(w) for w in C.FAREWELL_WORDS):
            return INTENT_FAREWELL
        if any(w in low for w in ("ขอบคุณ", "ขอบใจ", "thanks", "thank you", "แต๊งกิ้ว")):
            return INTENT_THANKS
        if normalized in _ACK_WORDS or low in _ACK_WORDS:
            return INTENT_SMALLTALK
        if any(w in low for w in C.CONFIRM_WORDS) and len(normalized) <= 30:
            return INTENT_CONFIRM
        if any(low.startswith(w) or w in low for w in C.GREETING_WORDS) and len(normalized) <= 40:
            return INTENT_GREETING
        if any(marker in low for marker in _QUESTION_MARKERS) or "?" in raw:
            return INTENT_QUESTION
        if any(low.startswith(marker) for marker in _COMMAND_MARKERS):
            return INTENT_COMMANDY

        # ประโยคยาว ๆ ที่เล่าเรื่อง/ถามทางอ้อม → ถือเป็นคำถามเพื่อค้นความรู้ก่อน
        if len(normalized) > 0:
            return INTENT_QUESTION
        return INTENT_SMALLTALK

    # ==========================================================
    # ขั้น 2: ค้นความจำ
    # ==========================================================
    def recall(self, text: str, limit: int = 3) -> dict:
        """
        ค้นทั้ง knowledge และ skills
        คืน {"knowledge": [...], "skills": [...], "found": bool, "ambiguous": bool}
        """
        knowledge_hits = learner.search_knowledge(self.db, text, limit=limit)
        # Defensive ranking boundary: owner/file/chat knowledge beats automatic
        # Google snippets whenever both match, even in older memory files.
        trusted_hits = [item for item in knowledge_hits if item.get("source") != "google_search"]
        if trusted_hits:
            knowledge_hits = trusted_hits
        skill_hits = learner.search_skills(self.db, text, limit=limit)
        # A taught workflow is also owner knowledge; never let a public snippet
        # outrank it simply because its generic answer scored slightly higher.
        if skill_hits and knowledge_hits and all(
            item.get("source") == "google_search" for item in knowledge_hits
        ):
            knowledge_hits = []

        found = bool(knowledge_hits or skill_hits)
        ambiguous = False
        gap = None
        if len(knowledge_hits) >= 2:
            top = knowledge_hits[0]["_score"]
            second = knowledge_hits[1]["_score"]
            gap = round(top - second, 1)
            # กำกวมเมื่อ "คะแนนสูสีกันจริง" และ "สองอันเป็นคนละเรื่อง"
            # (ถ้าอันที่สองแค่หัวข้อคล้ายกัน จะไม่รบกวนพี่ด้วยการถามซ้ำ)
            # ต้อง "สูสีจริง" ทั้งส่วนต่างและสัดส่วน ไม่งั้นจะถามพี่บ่อยเกินจำเป็น
            close_scores = (top - second) < 3.5 and second >= top * 0.75
            related = learner.find_by_topic(self.db, knowledge_hits[1]["topic"])
            same_topic = bool(related and related["id"] == knowledge_hits[0].get("id"))
            ambiguous = close_scores and not same_topic
        return {
            "knowledge": knowledge_hits,
            "skills": skill_hits,
            "found": found,
            "ambiguous": ambiguous,
            "score_gap": gap,
        }

    # ==========================================================
    # ชั้นความจำเสริม: ถามเรื่องโปรไฟล์/รสนิยมของเจ้าของ
    # ==========================================================
    def _profile_answer(self, text: str) -> str | None:
        """ตอบคำถามเกี่ยวกับพี่บอย/ตัว AI จาก user.json (ไม่ต้องสอน)"""
        low = str(text or "").lower()
        user = self.db["user"]

        if any(w in low for w in ("ชื่ออะไร", "ชื่อไร", "ชื่อเธอ", "ชื่อแก", "เป็นใคร", "你是谁")):
            if "พี่บอย" in low or "ผม" in low or "ฉัน" in low:
                return f"พี่ชื่อ {user.get('name')} ({user.get('full_name')}) ครับ — {user.get('studio')} 🏍️"
            return (
                f"ผมชื่อ {C.AI_NAME} ครับพี่ เป็น AI คู่ใจของพี่บอย "
                f"({user.get('full_name')}) จาก {user.get('studio')} ครับ"
            )
        if any(w in low for w in ("ทำอะไรได้", "เก่งอะไร", "ช่วยอะไรได้", "ความสามารถ")):
            stats = learner.stats(self.db)
            return (
                "ผมทำได้หลายอย่างครับพี่:\n"
                f"   • จำความรู้ที่พี่สอน ({stats['knowledge']} เรื่อง)\n"
                f"   • จำสกิล/ขั้นตอนงาน ({stats['skills']} สกิล)\n"
                "   • ค้นความรู้แล้วตอบพร้อมบอกว่าพี่สอนเมื่อไหร่\n"
                "   • เรียนรู้จากไฟล์ .txt/.md (/เรียนรู้จากไฟล์)\n"
                "   • สรุปสิ่งที่เรียนรู้วันนี้, export ข้อมูลสำรอง\n"
                "   • ค้น Google พร้อมอ่านหน้าเว็บผลค้นได้ไม่เกิน 2 หน้าและแสดง citations\n"
                "   • เมื่อ opt-in ใช้ AI สาธารณะวิเคราะห์คำถามก่อนค้นเว็บ; Google แสดงหลักฐานแยก และไม่บันทึกคำตอบ AI\n"
                "   • ถ้ายังไม่พบจะไม่เดา; ถ้าต้องการสอนเองใช้ /สอน\n"
                "พิมพ์ /help เพื่อดูคำสั่งทั้งหมดครับพี่"
            )
        if any(w in low for w in ("ชอบอะไร", "รสนิยม", "สไตล์")):
            likes = user.get("likes") or []
            return f"พี่บอยชอบ {', '.join(likes)} ครับ (จำมาจากที่พี่บอกไว้)" if likes else None
        return None

    # ==========================================================
    # ขั้น 3 + 4: คิดและตอบ
    # ==========================================================
    def think(self, text: str, channel: str = "chat") -> dict:
        """
        คิดแบบ ULTRATHINK แล้วคืนคำตอบพร้อมข้อมูลประกอบ
        คืน dict:
          intent, steps (บันทึกการคิด), reply, needs_teaching, sources, topic_hint, session_context
        """
        intent = self.detect_intent(text)
        steps: list[str] = [f"1) เจตนา: {intent}"]
        result = {
            "intent": intent,
            "steps": steps,
            "reply": "",
            "needs_teaching": False,
            "sources": [],
            "topic_hint": "",
            "ask_teach_topic": "",
            "session_context": False,
        }

        # --- ทักทาย ---
        if intent == INTENT_GREETING:
            stats = learner.stats(self.db)
            steps.append("2) เป็นการทักทาย → ทักกลับ + รายงานสถิติสั้น ๆ")
            result["reply"] = random.choice(
                [
                    f"สวัสดีครับพี่บอย! {C.AI_NAME} พร้อมทำงานครับ 🏍️",
                    f"หวัดดีครับพี่! วันนี้ให้ผมช่วยอะไรดีครับ",
                    f"สวัสดีครับพี่ มาซ่อม มาสอน หรือมาเช็คงานดีครับ?",
                ]
            ) + f"\n   (ความรู้ในสมอง {stats['knowledge']} เรื่อง | สกิล {stats['skills']} อย่าง)"
            result["topic_hint"] = "greeting"
            self.last_thought = result
            return result

        # --- บอกลา ---
        if intent == INTENT_FAREWELL:
            steps.append("2) เป็นการบอกลา → อำลาสั้น ๆ + เตือนว่าบันทึกข้อมูลแล้ว")
            result["reply"] = f"ลาก่อนครับพี่ ผมบันทึกทุกอย่างไว้เรียบร้อยแล้ว เจอกันใหม่ครับ 🙏"
            self.last_thought = result
            return result

        # --- ขอบคุณ ---
        if intent == INTENT_THANKS:
            steps.append("2) เป็นคำขอบคุณ → ตอบรับแบบกันเอง")
            result["reply"] = random.choice(
                [
                    f"ด้วยความยินดีครับพี่ 🙏",
                    f"ยินดีครับพี่ มีอะไรให้ช่วยอีกบอกเลยครับ",
                    f"ขอบคุณครับพี่ ที่ไว้ใจผม 😄",
                ]
            )
            self.last_thought = result
            return result

        # --- ว่างเปล่า ---
        if intent == INTENT_BLANK:
            result["reply"] = "พี่พิมพ์อะไรมาหรือยังครับ? ลองพิมพ์ /help ดูคำสั่งทั้งหมดครับ"
            self.last_thought = result
            return result

        # --- ยืนยันว่าคำตอบก่อนหน้าถูก (เรียนรู้ทันที) ---
        if intent == INTENT_CONFIRM:
            steps.append("2) เป็นคำยืนยัน → เพิ่มความมั่นใจให้ความรู้อันล่าสุด")
            boosted = self._boost_last_answer()
            if boosted:
                result["reply"] = (
                    f"ขอบคุณครับพี่ ผมจำว่าอันนั้นถูกแล้ว "
                    f"และเพิ่มความมั่นใจให้หัวข้อ “{boosted['topic']}” เป็น {boosted['confidence']}% ครับ"
                )
            else:
                result["reply"] = "โอเคครับพี่ รับทราบครับ 🙏"
            self.last_thought = result
            return result

        if C.normalize(text) in {"เปิดหมด", "เปิดทั้งหมด", "เปิดทุกอย่าง", "เปิดทุกแหล่ง"}:
            steps.append("2) ตรวจพบคำขอเปิดทุกแหล่ง → ไม่ยิงค้นเว็บ; ให้เลือกเปิดทีละแหล่งอย่างชัดเจน")
            result["reply"] = (
                "ไม่มีคำสั่งเปิดหมดครับ เพื่อไม่เปิดบริการภายนอกโดยไม่ตั้งใจ "
                "เลือกทีละอย่าง เช่น /ตั้งค่า เปิด google หรือ /ตั้งค่า เปิด public-ai "
                "(AI Horde จะส่งคำถามปัจจุบันไปบริการ/worker ภายนอกเมื่อเปิดใช้)"
            )
            result["topic_hint"] = "settings"
            self.last_thought = result
            return result

        # --- ข้อเท็จจริงจากนาฬิกา/ปฏิทินของเครื่อง (ต้องมาก่อนการค้นความรู้ที่สอน) ---
        # คำตอบวันนี้/พรุ่งนี้/เมื่อวานคำนวณสด จึงไม่ถูกคำสั่งคงที่ใน knowledge.json บัง
        built_in_live = fundamentals.answer_dynamic(text)
        if built_in_live:
            steps.append("2) คำถามวัน/เวลาปัจจุบัน → คำนวณจากนาฬิกาเครื่องก่อนค้นความจำ")
            result["reply"] = built_in_live["reply"]
            result["sources"] = [{
                "id": f"builtin:{built_in_live['kind']}",
                "topic": built_in_live["topic"],
            }]
            result["topic_hint"] = built_in_live["topic"]
            self.last_thought = result
            return result

        # Resolve short follow-ups locally for classification only. This local-only
        # expansion must never be used as a search-provider query; Public AI receives
        # the current turn plus bounded, filtered history under its explicit opt-in.
        public_ai_enabled = self.online_public_ai and public_ai.is_enabled()
        current_query = text
        contextual_query = current_query
        history_context_used = False
        history_messages = []
        if public_ai_enabled:
            history_messages = learner.recent_messages(self.db, count=public_ai.MAX_CHAT_CONTEXT_LOOKBACK)
            contextual_query, history_context_used = resolve_followup_query(current_query, history_messages)
            if history_context_used:
                steps.append("2) ใช้ประวัติในเครื่องช่วยจำแนก follow-up; ส่ง excerpts ที่กรอง/จำกัดให้ Public AI เท่านั้น ไม่เติมลงคำค้นเว็บ")
        public_ai_context = history_messages if history_context_used else []

        # Current/volatile questions must use fresh search evidence; never answer
        # them from old knowledge, startup snapshots, or query-only model guesses.
        # Context may help local classification, but every external search gets current_query only.
        if wikipedia_research.requires_live_source(contextual_query):
            if not public_ai_enabled:
                steps.append("2) คำถามราคา/อากาศ/ข่าวปัจจุบันต้องใช้แหล่งสด; ยังไม่ได้เปิด Public AI search จึงไม่เดาจากข้อมูลเก่า")
                result["reply"] = wikipedia_research.format_result({"status": "volatile"}, text)
                result["topic_hint"] = "ข้อมูลเปลี่ยนเร็ว"
                self.last_thought = result
                return result
            return self._answer_with_required_search(result, steps, current_query, public_ai_context)

        # --- ข้อมูลสถานการณ์ปัจจุบันจาก OSIRIS ที่โหลดไว้ตอนเริ่ม session ---
        # ใช้เฉพาะคำถามเรื่องข่าว/เหตุการณ์ปัจจุบัน; ไม่ยิง API ตามคำถามและไม่เก็บคำตอบนี้ลง chat memory
        live_reply = osiris.answer_current_query(text, self.session_context)
        if live_reply is not None:
            steps.append("2) คำถามเรื่องสถานการณ์ปัจจุบัน → ใช้ OSIRIS snapshot ใน session (ไม่รีเฟรช/ไม่บันทึก)")
            result["reply"] = live_reply
            result["session_context"] = True
            layer_snapshot = self.session_context.get("layers") if isinstance(self.session_context, dict) else None
            result["sources"] = [{
                "id": "osiris_session_snapshot",
                "topic": "global + Thailand + selected public map layers",
                "time": self.session_context.get("fetched_at") if isinstance(self.session_context, dict) else None,
                "layers": list(layer_snapshot.get("selected", [])) if isinstance(layer_snapshot, dict) else [],
            }]
            self.last_thought = result
            return result

        # --- ข้อมูลเปลี่ยนเร็วห้ามตอบจากสำเนา evergreen หรือคำสอนเก่า ---
        if wikipedia_research.is_volatile_query(contextual_query):
            if public_ai_enabled:
                return self._answer_with_required_search(result, steps, current_query, public_ai_context)
            steps.append("2) ตรวจพบคำถามข้อมูลเปลี่ยนเร็ว → ไม่ใช้ความจำเก่าหรือ Wikipedia เป็นราคาปัจจุบัน")
            result["reply"] = wikipedia_research.format_result({"status": "volatile"}, text)
            result["topic_hint"] = "ข้อมูลเปลี่ยนเร็ว"
            self.last_thought = result
            return result

        # --- ขั้น 2: ค้นความรู้ที่พี่สอนก่อนข้อเท็จจริงพื้นฐานแบบคงที่ ---
        recall = self.recall(text, limit=3)
        steps.append(
            f"2) ค้นความจำ: knowledge {len(recall['knowledge'])} รายการ, "
            f"skills {len(recall['skills'])} รายการ"
        )

        # --- ถ้าไม่เจอในความจำ → ลองตอบจากโปรไฟล์ (ชื่อ/ความสามารถ/รสนิยม) ---
        if not recall["found"]:
            profile = self._profile_answer(text)
            if profile:
                steps.append("2ก) ไม่เจอในคลังความรู้ แต่ตรงกับข้อมูลโปรไฟล์ → ตอบได้เลย")
                result["reply"] = profile
                self.last_thought = result
                return result

        # --- ความรู้พื้นฐานที่คัดไว้: ใช้หลังความรู้ที่พี่สอน ก่อน public research ---
        if not recall["found"]:
            built_in_general = fundamentals.answer_general(text)
            if built_in_general:
                steps.append("2ข) ไม่พบความรู้ที่พี่สอน → ตอบจากฐานพื้นฐานในตัวโปรแกรม")
                result["reply"] = built_in_general["reply"]
                result["sources"] = [{
                    "id": f"builtin:{built_in_general['kind']}",
                    "topic": built_in_general["topic"],
                }]
                result["topic_hint"] = built_in_general["topic"]
                self.last_thought = result
                return result

        # --- บันทึกผลค้นโครงการ MotorBoy ที่ตรวจไว้ (local; scope/unknown ชัดเจน) ---
        if not recall["found"]:
            model_research = model_inventory.answer_research_question(text)
            if model_research:
                steps.append("2ข-1) คำถาม MotorBoy assets → ใช้บันทึกผลค้น local พร้อมบอก scope/ข้อที่ยังไม่ยืนยัน")
                result["reply"] = model_research["reply"]
                result["sources"] = [{
                    "id": f"research:{model_research['source']}",
                    "topic": model_research["topic"],
                    "source": "local research note",
                    "as_of": model_research["as_of"],
                }]
                result["topic_hint"] = model_research["topic"]
                self.last_thought = result
                return result

        # --- คู่มือซ่อมมอเตอร์ไซค์จาก Motozmo (opt-in; local MCP; ไม่บันทึกเป็นคำสอน) ---
        if (
            not recall["found"]
            and self.online_motozmo
            and motozmo.is_motorcycle_repair_query(text)
        ):
            try:
                motozmo_result = motozmo.research(text, allow_network=True)
            except Exception:  # noqa: BLE001 — optional source must not stop the assistant
                motozmo_result = {"status": "unavailable"}
            motozmo_status = motozmo_result.get("status") if isinstance(motozmo_result, dict) else None
            if motozmo_status == "found":
                steps.append("2ค) ไม่พบความรู้เจ้าของ/ฐานพื้นฐาน → ใช้ excerpt จากคู่มือ Motozmo พร้อมเครดิต (ไม่ auto-learn)")
                result["reply"] = motozmo.format_result(motozmo_result)
                result["sources"] = [{
                    "id": f"motozmo:{motozmo_result.get('url', '')}",
                    "topic": motozmo_result.get("title", ""),
                    "url": motozmo_result.get("url", ""),
                    "date": motozmo_result.get("date", ""),
                    "source": motozmo_result.get("source", motozmo.MOTOZMO_SOURCE),
                    "evidence_type": motozmo_result.get("evidence_type", "external_article_excerpt"),
                }]
                result["topic_hint"] = motozmo_result.get("title", "")
                self.last_thought = result
                return result
            if motozmo_status in {"not_found", "unavailable", "not_configured"}:
                steps.append("2ค) Motozmo ไม่มีคู่มือที่ใช้ได้/ยังไม่พร้อม → ไปค้น Wikipedia ต่อ")

        # --- Public AI opt-in: inspect local chat context, search first, then analyze snippets ---
        public_result = None
        public_search_bundle = None
        presearched_google_result = None
        if not recall["found"] and public_ai_enabled:
            if history_context_used:
                steps.append("3) Public AI อาจใช้ excerpts จากประวัติที่กรอง/จำกัด; search engines รับเฉพาะข้อความรอบนี้ ไม่ใช่คำค้นที่ขยายจากประวัติ")
            steps.append("4) ค้น DuckDuckGo แบบไม่ใช้ key → Bing RSS ด้วยข้อความรอบนี้เท่านั้น; ถ้าไม่พบและเปิด Google ไว้จึงใช้ Google fallback")
            try:
                public_search_bundle = self._search_then_analyze(
                    current_query, context_messages=public_ai_context,
                )
            except Exception:  # noqa: BLE001 — optional public search must not stop the assistant
                public_search_bundle = {
                    "keyless": {"status": "unavailable"}, "google": None, "selected": None,
                    "sources": [], "source_records": [], "analysis": None, "generic": None,
                }
            presearched_google_result = public_search_bundle.get("google")
            keyless_result = public_search_bundle.get("keyless") or {"status": "unavailable"}
            selected_search = public_search_bundle.get("selected")
            analysis = public_search_bundle.get("analysis")
            generic = public_search_bundle.get("generic")
            public_result = analysis if isinstance(analysis, dict) else generic

            if keyless_result.get("status") == "unsafe_query":
                steps.append("5) คำค้นหรือบริบทไม่ผ่าน privacy guard → ไม่ส่งไป search engine หรือ Public AI")
                result["reply"] = public_search.format_result(keyless_result)
                result["topic_hint"] = "unsafe search query"
                self.last_thought = result
                return result

            if selected_search is not None:
                source_text = self._search_bundle_text(public_search_bundle, current_query)
                if isinstance(analysis, dict) and analysis.get("status") == "found":
                    steps.append("5) ค้นเสร็จแล้วให้ Public AI วิเคราะห์ snippets พร้อมเลขอ้างอิงและบริบท follow-up ที่กรอง/จำกัด; ไม่ส่ง transcript เต็ม")
                    result["reply"] = public_ai.format_search_analysis(analysis) + "\n\n" + source_text
                    result["sources"] = [{
                        "id": "public-ai:search-analysis",
                        "topic": current_query,
                        "source": "AI Horde public AI",
                        "model": analysis.get("model", ""),
                        "time": analysis.get("fetched_at"),
                        "evidence_type": "search_grounded_generated",
                    }] + public_search_bundle.get("source_records", [])
                else:
                    steps.append("5) มี snippets แต่ Public AI วิเคราะห์ไม่ได้ → แสดงผลค้นพร้อม citation โดยไม่เดา")
                    result["reply"] = public_ai.format_search_analysis(analysis or {"status": "unavailable"}) + "\n\n" + source_text
                    result["sources"] = public_search_bundle.get("source_records", [])
                result["topic_hint"] = current_query
                self.last_thought = result
                return result

            if isinstance(generic, dict) and generic.get("status") == "found":
                steps.append("5) ไม่มี snippets ที่ใช้ได้ → ใช้ Public AI แบบไม่มีหลักฐานเฉพาะหลังจากลองค้นแล้ว")
                result["reply"] = public_ai.format_result(generic) + "\n\n" + self._search_bundle_text(public_search_bundle, current_query)
                result["sources"] = [{
                    "id": "public-ai:ai-horde",
                    "topic": current_query,
                    "source": "AI Horde public AI",
                    "model": generic.get("model", ""),
                    "time": generic.get("fetched_at"),
                    "evidence_type": "generated_unverified",
                    "citations": [],
                }]
                result["topic_hint"] = current_query
                self.last_thought = result
                return result

            if isinstance(public_result, dict) and public_result.get("status") not in {"disabled", "unsafe_query"}:
                steps.append("5) ค้น/วิเคราะห์ไม่สำเร็จ → ดำเนินต่อด้วย Wikipedia และ Google fallback ตามการตั้งค่า")

        # --- ค้น Wikipedia แบบไม่ใช้ API key เมื่อยังไม่พบคำตอบคงที่ ---
        wiki_result = None
        if not recall["found"]:
            wiki_result = wikipedia_research.research(
                current_query,
                allow_network=self.online_research,
            )
            wiki_status = wiki_result.get("status") if isinstance(wiki_result, dict) else None
            if wiki_status in {"saved", "updated", "cached", "stale", "not_saved"}:
                item = wiki_result.get("item") or wiki_result.get("page") or {}
                steps.append("2ง) ไม่พบในคลังเจ้าของ/ฐานพื้นฐาน → ตรวจและค้น Wikipedia; เก็บเฉพาะผล evergreen ที่ผ่านกฎ")
                result["reply"] = wikipedia_research.format_result(wiki_result, text, compact=True)
                if isinstance(item, dict):
                    result["sources"] = [{
                        "id": f"wikipedia:{item.get('language', '')}:{item.get('pageid', '')}",
                        "topic": item.get("topic") or item.get("title", ""),
                        "time": item.get("retrieved_at"),
                        "expires_at": item.get("expires_at"),
                        "url": item.get("url", ""),
                        "source": "Wikipedia",
                    }]
                    result["topic_hint"] = item.get("topic") or item.get("title", "")
                self.last_thought = result
                return result
            if wiki_status == "ambiguous":
                steps.append("2ง) Wikipedia พบหลายบทความใกล้เคียง → ยังไม่บันทึก เลือกแหล่งก่อน")
                result["reply"] = wikipedia_research.format_result(wiki_result, text)
                result["sources"] = [
                    {"id": f"wikipedia:{page.get('language', '')}:{page.get('pageid', '')}",
                     "topic": page.get("title", ""), "url": page.get("url", "")}
                    for page in wiki_result.get("candidates", [])[:3]
                ]
                self.last_thought = result
                return result
            if wiki_status == "unsafe_query":
                steps.append("2ง) คำค้นไม่ปลอดภัย → ไม่ส่งคำค้นออกไปยังผู้ให้บริการ")
                result["reply"] = wikipedia_research.format_result(wiki_result, text)
                result["topic_hint"] = C.one_line(text, 50)
                self.last_thought = result
                return result
            if wiki_status == "expired":
                steps.append("2ง) สำเนา Wikipedia หมดอายุ → ไม่ใช้ข้อมูลเก่า; ลอง Google Search ต่อ")
            if wiki_status == "offline_miss":
                steps.append("2ง) Wikipedia ไม่มีสำเนา offline ที่ใช้ได้")
            if wiki_status in {"unavailable", "not_found"}:
                steps.append("2ง) Wikipedia ไม่มีผลที่ผ่านเกณฑ์หรือค้นไม่ได้")

        # --- ขั้น 3: Google API แล้วอ่านข้อความจากหน้าเว็บผลค้นได้ไม่เกิน 2 หน้า ---
        if not recall["found"]:
            google_result = presearched_google_result
            if google_result is None:
                google_result = google_search.search(
                    current_query,
                    allow_network=self.online_google_search,
                )
            if google_result.get("status") == "found":
                learning = (
                    {"status": "not_saved_public_ai_search"}
                    if public_search_bundle is not None
                    else google_search.save_to_knowledge(self.db, google_result)
                )
                google_result["learning_status"] = learning.get("status")
                if learning.get("status") == "manual_preserved":
                    item = learning.get("item") or {}
                    steps.append("3) Google Search ตรงกับความรู้เดิม → ใช้ความรู้ที่บันทึกไว้ ไม่เขียนทับ")
                    result["reply"] = str(item.get("answer") or "") + (
                        f"\n\n   (จากความรู้ที่บันทึกไว้: {item.get('topic', '')}"
                        f" — {C.SOURCE_LABEL_TH.get(item.get('source', ''), item.get('source', ''))})"
                    )
                    result["sources"] = [{
                        "id": item.get("id", ""),
                        "topic": item.get("topic", ""),
                        "time": item.get("time"),
                        "source": item.get("source", ""),
                    }]
                    result["topic_hint"] = item.get("topic") or C.one_line(text, 50)
                    self.last_thought = result
                    return result
                steps.append("3) ไม่พบความรู้เดิม → ตอบจาก Google snippets/ข้อความหน้าเว็บที่อ่านได้ไม่เกิน 2 หน้า พร้อม citations")
                result["reply"] = google_search.format_result(google_result, text)
                result["sources"] = [
                    {
                        "id": f"google-search:{index}",
                        "topic": citation.get("title", ""),
                        "url": citation.get("url", ""),
                        "search_url": citation.get("search_url", ""),
                        "snippet": citation.get("snippet", ""),
                        "content_excerpt": citation.get("content_excerpt", ""),
                        "page_read_status": citation.get("page_read_status", ""),
                        "page_fetched_at": citation.get("page_fetched_at", ""),
                        "content_type": citation.get("content_type", ""),
                        "source": "Google Search",
                        "time": google_result.get("fetched_at"),
                    }
                    for index, citation in enumerate(google_search._result_sources(google_result), 1)
                ]
                result["topic_hint"] = google_result.get("query", C.one_line(text, 50))
                self.last_thought = result
                return result

            # All enabled public-AI attempts happen before Wikipedia/Google; do not send the same query twice.
            # No automatic teaching prompt or pending teach task; keep a small unknown log.
            steps.append("4) ยังไม่มีคำตอบที่ใช้ได้ → ไม่เดาและไม่ถามให้สอนอัตโนมัติ")
            learner.log_unknown(self.db, text, channel=channel)
            result["topic_hint"] = C.one_line(text, 50)
            google_reply = google_search.format_result(google_result, text)
            fallback_replies = []
            if public_result and public_result.get("status") not in {"disabled", "unsafe_query"}:
                fallback_replies.append(public_ai.format_result(public_result))
            if wiki_result and wiki_result.get("status") == "expired":
                fallback_replies.append(wikipedia_research.format_result(wiki_result, text))
            fallback_replies.append(google_reply)
            result["reply"] = "\n\n".join(part for part in fallback_replies if part)
            self.last_thought = result
            return result

        knowledge_hits = recall["knowledge"]
        skill_hits = recall["skills"]

        # --- เจอสกิล → ตอบเป็นขั้นตอน ---
        if skill_hits and (not knowledge_hits or skill_hits[0]["_score"] >= knowledge_hits[0]["_score"]):
            skill = skill_hits[0]
            steps.append(f"3) เจอสกิล “{skill['skill_name']}” → ตอบเป็นขั้นตอน")
            result["reply"] = self._format_skill(skill)
            result["sources"] = [{"id": skill["id"], "topic": skill["skill_name"], "time": skill.get("time")}]
            skill["uses"] = int(skill.get("uses", 0)) + 1
            skill["last_used"] = C.stamp()
            self.db["memory"]["last_answer_id"] = skill["id"]
            self._save_hit_skill(skill)
            self.last_thought = result
            return result

        # --- เจอหลายอันที่กำกวม → ถามให้เลือก ---
        if recall["ambiguous"]:
            steps.append("3) เจอหลายรายการที่คะแนนสูสี → ถามพี่ว่าเล็งอันไหน")
            lines = ["ผมเจอหลายเรื่องที่ใกล้เคียงกันครับพี่ เลือกอันที่ต้องการได้เลย:"]
            for index, item in enumerate(knowledge_hits[:3], 1):
                lines.append(f"   {index}. {item['topic']}  (สอนเมื่อ {C.thai_date(item.get('time'))})")
            lines.append("   พิมพ์ /ถาม [หัวข้อ] อีกทีเพื่อเจาะจง หรือพิมพ์เลข 1-3 ครับ")
            result["reply"] = "\n".join(lines)
            result["sources"] = [
                {"id": i["id"], "topic": i["topic"], "time": i.get("time")} for i in knowledge_hits[:3]
            ]
            result["needs_teaching"] = False
            self._pending_choices = knowledge_hits[:3]
            self.last_thought = result
            return result

        # --- เจอ 1 อัน → ตอบพร้อมอ้างอิงเวลา ---
        item = knowledge_hits[0]
        steps.append(f"4) เจอความรู้ “{item['topic']}” → ตอบพร้อมอ้างอิงเวลา")

        # ถ้าความรู้อันที่สองสูสีและเป็นคนละเรื่อง → ไม่เดา ถามพี่ก่อน
        if len(knowledge_hits) >= 2:
            runner_up = knowledge_hits[1]
            gap = item["_score"] - runner_up["_score"]
            if gap < 2.0 and C.normalize(item["topic"]) != C.normalize(runner_up["topic"]):
                steps.append("4ก) อันที่สองสูสีและคนละเรื่อง → ถามพี่ก่อน ไม่เดา")
                lines = ["ผมเจอสองเรื่องที่ใกล้กันมากครับพี่ จะให้ตอบอันไหนดี?"]
                for index, candidate in enumerate((item, runner_up), 1):
                    lines.append(f"   {index}. {candidate['topic']} (คะแนน {candidate['_score']})")
                lines.append("   พิมพ์ 1 หรือ 2 ครับ")
                result["reply"] = "\n".join(lines)
                result["sources"] = [
                    {"id": c["id"], "topic": c["topic"], "time": c.get("time")}
                    for c in (item, runner_up)
                ]
                self._pending_choices = [item, runner_up]
                self.last_thought = result
                return result

        source_label = C.SOURCE_LABEL_TH.get(item.get("source", ""), item.get("source", ""))
        if item.get("source") == "google_search":
            cite = (
                f"\n\n   (จากผลค้น Google ที่บันทึกไว้ | ความมั่นใจต่ำ "
                f"{item.get('confidence', 0)}%)"
            )
        else:
            # ใช้ "วันที่สอน" ถ้าสอนวันนี้ใช้ "เมื่อสักครู่" เพื่อให้อ่านเป็นธรรมชาติ
            when = C.age_text(item.get("time"))
            cite_when = when if when in ("เมื่อสักครู่", "เมื่อวาน") else f"เมื่อ {C.thai_date(item.get('time'))}"
            cite = (
                f"\n\n   (จากที่พี่สอนผม{cite_when} | {source_label}"
                f" | ความมั่นใจ {item.get('confidence', 0)}%)"
            )
        result["reply"] = f"{C.prettify_answer(item['answer'])}{cite}"
        result["sources"] = [{
            "id": item["id"],
            "topic": item["topic"],
            "time": item.get("time"),
            "source": item.get("source"),
            "citations": item.get("sources", []) if item.get("source") == "google_search" else [],
        }]
        result["topic_hint"] = item["topic"]

        # อัปเดตสถิติการใช้งาน (ยืนยันว่า ความรู้นี้มีประโยชน์จริง)
        item["hits"] = int(item.get("hits", 0)) + 1
        item["last_used"] = C.stamp()
        self.db["memory"]["last_answer_id"] = item["id"]
        self._save_hit(item)

        # เพิ่มหมายเหตุถ้ามีความรู้ใหม่ที่ขัดแย้งกัน (ให้เจ้าของตรวจ)
        conflicts = learner.search_knowledge(self.db, text, limit=3)
        if len(conflicts) >= 2 and conflicts[1]["_score"] >= conflicts[0]["_score"] * 0.9:
            result["reply"] += (
                f"\n\n   ⚠️ ผมเจออีกเรื่องที่ใกล้กัน: “{conflicts[1]['topic']}” "
                "ถ้าอันไหนไม่ถูก บอกผมได้ด้วย /แก้ นะครับ"
            )

        self.last_thought = result
        return result

    # ==========================================================
    # ตัวช่วยภายใน
    # ==========================================================
    def _save_hit(self, item: dict) -> None:
        """บันทึกสถิติการใช้งานความรู้ (ไม่บันทึกทั้งไฟล์ทุกครั้ง — ใช้ตอน autosave)"""
        import storage

        try:
            storage.save_knowledge(self.db["knowledge"])
        except storage.StorageError:
            pass

    def _save_hit_skill(self, skill: dict) -> None:
        import storage

        try:
            storage.save_skills(self.db["skills"])
        except storage.StorageError:
            pass

    def _boost_last_answer(self) -> dict | None:
        """เมื่อพี่บอกว่า 'อันนี้ถูก' → เพิ่มความมั่นใจให้ความรู้ที่เพิ่งตอบ"""
        last_id = self.db["memory"].get("last_answer_id")
        if not last_id:
            return None
        for item in self.db["knowledge"].get("items", []):
            if item.get("id") == last_id:
                item["confidence"] = min(100, int(item.get("confidence", 70)) + 10)
                item["updated"] = C.stamp()
                self._save_hit(item)
                return item
        return None

    def _format_skill(self, skill: dict) -> str:
        """จัดรูปแบบสกิลเป็นข้อความอ่านง่าย"""
        lines = [f"สกิล “{skill['skill_name']}” ครับพี่ 👇"]
        for index, step in enumerate(skill.get("steps", []), 1):
            lines.append(f"   {index}. {step}")
        if skill.get("examples"):
            lines.append(f"   ตัวอย่าง: {' / '.join(skill['examples'][:3])}")
        lines.append(
            f"   (สอนเมื่อ {C.thai_date(skill.get('time'))} | "
            f"ใช้ไปแล้ว {int(skill.get('uses', 0)) + 1} ครั้ง | ความมั่นใจ {skill.get('confidence', 0)}%)"
        )
        return "\n".join(lines)

    def pick_choice(self, index: int) -> dict | None:
        """
        ถ้า AI ถามให้เลือก 1-3 แล้วพี่พิมพ์ตัวเลข
        คืน knowledge item ที่เลือก (หรือ None)
        """
        choices = getattr(self, "_pending_choices", None)
        if not choices or not (1 <= index <= len(choices)):
            return None
        item = choices[index - 1]
        self._pending_choices = None
        item["hits"] = int(item.get("hits", 0)) + 1
        item["last_used"] = C.stamp()
        self._save_hit(item)
        self.db["memory"]["last_answer_id"] = item["id"]
        return item

    # ==========================================================
    # หน้าจอสรุปการคิด (โหมดละเอียด)
    # ==========================================================
    def explain(self, text: str) -> str:
        """แสดงบันทึกการคิด 4 ขั้น (ใช้คำสั่ง /คิด หรือ /why)"""
        thought = self.think(text)
        lines = ["🧠 ULTRATHINK — บันทึกการคิดของผม", "-" * 40]
        lines.extend(f"   {step}" for step in thought["steps"])
        lines.append("-" * 40)
        lines.append("คำตอบ:")
        lines.extend(f"   {line}" for line in thought["reply"].split("\n"))
        return "\n".join(lines)


# ---------------------------------------------------------------
# ตัวช่วยระดับโมดูล (ให้ main/commands เรียกใช้ง่าย)
# ---------------------------------------------------------------
_NUMBER_WORDS = {"หนึ่ง": 1, "สอง": 2, "สาม": 3, "1": 1, "2": 2, "3": 3}


def parse_choice(text: str) -> int | None:
    """แปลงข้อความสั้น ๆ เป็นเลขตัวเลือก 1-3 (เช่น '2', 'สอง', 'อันที่ 2')"""
    normalized = C.normalize(text)
    if not normalized:
        return None
    for token in normalized.split(" "):
        if token in _NUMBER_WORDS:
            return _NUMBER_WORDS[token]
    match = re.fullmatch(r"\s*(?:อันที่|ข้อ)?\s*([123])\s*", normalized)
    if match:
        return int(match.group(1))
    return None
