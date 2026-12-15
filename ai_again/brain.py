# -*- coding: utf-8 -*-
"""
brain.py — สมองกลางของ AI Again (Central Brain)
================================================
นี่คือ "ULTRATHINK" ของ AI Again — คิดเป็นขั้น ก่อนตอบทุกครั้ง

ขั้นตอนการคิด 4 ขั้น (ทุกครั้งที่พี่บอยพิมพ์อะไรมาที่ไม่ใช่คำสั่ง /):
  ขั้น 1 เข้าใจเจตนา (understand)   — ทักทาย? ถาม? สั่งงาน? เล่าเรื่อง?
  ขั้น 2 ค้นความจำ (recall)         — ค้น knowledge + skills (หลายคำ, ให้คะแนน)
  ขั้น 3 ถ้าไม่เจอ → ถามให้สอน (ask) — ห้ามเดา! จดคำถามไว้ใน unknown_log
  ขั้น 4 ตอบ + บันทึกการเรียนรู้     — ตอบพร้อมอ้างแหล่งที่มา, เก็บสถิติ/แชท

หลักการที่ต้องยึด:
- ไม่เดา ถ้าไม่รู้ → บอกตรง ๆ ว่ายังไม่รู้ แล้วขอให้สอน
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
import learner
import osiris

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


class Brain:
    """
    สมองกลาง — เก็บ reference ของ db (โหลดจาก storage) ไว้ทำงาน
    สร้างครั้งเดียวตอนเปิดโปรแกรม แล้วใช้ต่อทั้ง session
    """

    def __init__(self, db: dict, session_context: dict | None = None):
        self.db = db
        # Ephemeral OSIRIS context loaded when App starts; never written to db.
        self.session_context = session_context
        self.last_thought: dict = {}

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
        skill_hits = learner.search_skills(self.db, text, limit=limit)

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
    # ชั้นความจำเสริม: ถามเรื่องโปรไฟล์/อารมณ์/เวลา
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
                "   • ถ้าไม่รู้ ผมจะถามพี่แทนการเดาครับ\n"
                "พิมพ์ /help เพื่อดูคำสั่งทั้งหมดครับพี่"
            )
        # ถามเวลาปัจจุบัน (ไม่ใช่ถามเวลาเปิดร้าน)
        if any(w in low for w in ("กี่โมงแล้ว", "ตอนนี้กี่โมง", "เวลาเท่าไหร่", "ตอนนี้เวลา",
                                  "วันนี้วันที่", "วันนี้วันอะไร", "วันอะไรแล้ว")):
            return f"ตอนนี้ {C.thai_datetime(C.now())} ครับพี่"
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

        # --- ขั้น 2: ค้นความจำก่อนเสมอ (ความรู้ที่สอนไว้สำคัญกว่าคำตอบสำเร็จรูป) ---
        recall = self.recall(text, limit=3)
        steps.append(
            f"2) ค้นความจำ: knowledge {len(recall['knowledge'])} รายการ, "
            f"skills {len(recall['skills'])} รายการ"
        )

        # --- ถ้าไม่เจอในความจำ → ลองตอบจากโปรไฟล์ (ชื่อ/เวลา/ความสามารถ) ---
        if not recall["found"]:
            profile = self._profile_answer(text)
            if profile:
                steps.append("2ก) ไม่เจอในคลังความรู้ แต่ตรงกับข้อมูลโปรไฟล์ → ตอบได้เลย")
                result["reply"] = profile
                self.last_thought = result
                return result

        # --- ขั้น 3: ไม่เจอ → ขอให้สอน (ห้ามเดา) ---
        if not recall["found"]:
            steps.append("3) ไม่พบในความจำ → ห้ามเดา: บันทึกคำถามและขอให้พี่บอยสอน")
            learner.log_unknown(self.db, text, channel=channel)
            result["needs_teaching"] = True
            result["ask_teach_topic"] = C.one_line(text, 50)
            result["topic_hint"] = result["ask_teach_topic"]
            result["reply"] = (
                "อันนี้ผมยังไม่รู้ครับพี่ 🙏 สอนผมหน่อยได้ไหม?\n"
                f"   พิมพ์: /สอน {C.one_line(text, 40)} = [คำตอบ]\n"
                "   (ผมจดคำถามนี้ไว้ในรายการรอสอนแล้วครับ — ไม่เดาให้พี่ผิด)"
            )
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
        # ใช้ "วันที่สอน" ถ้าสอนวันนี้ใช้ "เมื่อสักครู่" เพื่อให้อ่านเป็นธรรมชาติ
        when = C.age_text(item.get("time"))
        cite_when = when if when in ("เมื่อสักครู่", "เมื่อวาน") else f"เมื่อ {C.thai_date(item.get('time'))}"
        cite = (
            f"\n\n   (จากที่พี่สอนผม{cite_when} | {source_label}"
            f" | ความมั่นใจ {item.get('confidence', 0)}%)"
        )
        result["reply"] = f"{C.prettify_answer(item['answer'])}{cite}"
        result["sources"] = [{"id": item["id"], "topic": item["topic"], "time": item.get("time")}]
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
