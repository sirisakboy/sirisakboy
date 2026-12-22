from __future__ import annotations

import contextlib
import io
import unittest
from unittest import mock

import main
import osiris
import public_ai


class CliPresentationTests(unittest.TestCase):
    def test_answer_warning_and_search_evidence_are_separate(self):
        reply = (
            "🤖 คำตอบจาก AI สาธารณะ AI Horde (โมเดล fixture/model) — ไม่มีแหล่งอ้างอิงอิสระ\n"
            "คำตอบสั้น ๆ ครับ\n\n"
            "คำตอบสร้างโดยโมเดลชุมชน อาจผิดหรือล้าสมัย; ตรวจแหล่งที่เชื่อถือได้ก่อนใช้\n\n"
            "🔎 Google Search — แหล่งข้อมูลประกอบแยกจากคำตอบ AI\n"
            "Google ปฏิเสธ API key; ตรวจการตั้งค่า"
        )
        sections = main.response_sections(reply)
        self.assertEqual(
            [(label, tone) for label, _body, tone in sections],
            [
                ("คำตอบ", "green"),
                ("คำเตือน · ตรวจสอบก่อนใช้", "red"),
                ("แหล่งข้อมูลประกอบ · ไม่ใช่การยืนยันคำตอบ", "yellow"),
                ("คำเตือน · ตรวจสอบก่อนใช้", "red"),
            ],
        )
        self.assertIn("คำตอบสั้น ๆ", sections[0][1])
        self.assertNotIn("คำตอบสร้างโดยโมเดลชุมชน", sections[0][1])
        self.assertNotIn("Google ปฏิเสธ API key", sections[2][1])
        self.assertIn("Google ปฏิเสธ API key", sections[3][1])

    def test_search_source_headings_and_runtime_warnings_are_separate(self):
        google_sections = main.response_sections(
            "🔎 สรุปสั้นจาก Google Search — คัดข้อความจากหน้าเว็บผลค้นเมื่ออ่านได้\n"
            "1. คู่มือ: Google snippet — เปิดเอกสารก่อนทำตาม\n"
            "แหล่งอ้างอิง: https://example.test/guide\n"
            "Google ปฏิเสธ API key ครับ ตรวจการตั้งค่า"
        )
        self.assertEqual(
            [(label, tone) for label, _body, tone in google_sections],
            [
                ("แหล่งข้อมูลประกอบ · ไม่ใช่การยืนยันคำตอบ", "yellow"),
                ("คำเตือน · ตรวจสอบก่อนใช้", "red"),
            ],
        )

        wikipedia_sections = main.response_sections(
            "🔎 พบข้อความนำจาก Wikipedia และบันทึกสำเนา offline\n"
            "หัวข้อ: Photosynthesis\n\n"
            "Photosynthesis converts light into chemical energy.\n\n"
            "แหล่งที่มา: Wikipedia contributors · https://en.wikipedia.org/wiki/Photosynthesis\n"
            "เป็นข้อความนำจากบทความ ไม่ใช่ LLM หรือการยืนยันข้อเท็จจริงอิสระ; เปิดต้นฉบับตรวจครับพี่"
        )
        self.assertEqual(
            [(label, tone) for label, _body, tone in wikipedia_sections],
            [
                ("แหล่งข้อมูลประกอบ · ไม่ใช่การยืนยันคำตอบ", "yellow"),
                ("คำเตือน · ตรวจสอบก่อนใช้", "red"),
            ],
        )
        self.assertIn("Photosynthesis converts", wikipedia_sections[0][1])
        self.assertIn("ไม่ใช่ LLM", wikipedia_sections[1][1])

    def test_missing_provider_warning_is_red_and_separate_from_success(self):
        sections = main.response_sections(
            "บันทึกตัวแปลภาษาเป็น Google Cloud Translation API แล้วครับ\n"
            "ยังไม่มี Google Cloud Translation — ตรวจ API key, การเปิด API และ billing"
        )
        self.assertEqual(
            [(label, tone) for label, _body, tone in sections],
            [("คำตอบ", "green"), ("คำเตือน · ตรวจสอบก่อนใช้", "red")],
        )
        self.assertEqual(main._response_line_tone("รายละเอียดเพิ่มเติม", "red"), "red")
        unavailable = main.response_sections("Google Search ติดต่อไม่ได้หรือผลตอบกลับใช้ไม่ได้ครับ")
        self.assertEqual(
            [(label, tone) for label, _body, tone in unavailable],
            [("คำเตือน · ตรวจสอบก่อนใช้", "red")],
        )

    def test_think_trace_is_separate_from_final_answer(self):
        sections = main.response_sections(
            "🧠 ULTRATHINK — บันทึกการคิดของผม\n"
            "────────────────\n"
            "   1) เจตนา: ถามข้อมูล\n"
            "────────────────\n"
            "คำตอบ:\n"
            "ผลลัพธ์สุดท้าย"
        )
        self.assertEqual([tone for _label, _body, tone in sections], ["yellow", "green"])
        self.assertIn("ยังไม่ใช่คำตอบ", sections[0][0])
        self.assertIn("ผลลัพธ์สุดท้าย", sections[1][1])

    def test_terminal_renderer_uses_traffic_light_colors_and_headings(self):
        reply = (
            "คำตอบที่ได้\n\n"
            "คำตอบสร้างโดยโมเดลชุมชน อาจผิดหรือล้าสมัย; ตรวจแหล่งที่เชื่อถือได้ก่อนใช้\n\n"
            "🔎 Google Search — แหล่งข้อมูลประกอบแยกจากคำตอบ AI\n"
            "Google ปฏิเสธ API key"
        )
        output = io.StringIO()
        with mock.patch.object(main.Paint, "enabled", True), contextlib.redirect_stdout(output):
            main.ai_say(reply)
        rendered = output.getvalue()
        self.assertIn("\x1b[32m", rendered)
        self.assertIn("\x1b[33;1m", rendered)
        self.assertIn("\x1b[31;1m", rendered)
        self.assertIn("✓ คำตอบ", rendered)
        self.assertIn("ℹ แหล่งข้อมูลประกอบ", rendered)
        self.assertIn("⚠ คำเตือน", rendered)
        self.assertNotIn("────────────────────", rendered)
        self.assertLess(rendered.index("✓ คำตอบ"), rendered.index("⚠ คำเตือน"))
        self.assertLess(rendered.index("⚠ คำเตือน"), rendered.index("ℹ แหล่งข้อมูลประกอบ"))

    def test_processing_hints_mark_queries_and_long_tasks_without_leaking_input(self):
        query = main._processing_hint("ทำไรย")
        shell = main._processing_hint("/shell auto ตรวจสถานะ repo")
        self.assertIn("ยังไม่ใช่คำตอบ", query)
        self.assertNotIn("ทำไรย", query)
        self.assertIn("ก่อนเริ่มงาน", shell)
        self.assertIsNone(main._processing_hint("/ตั้งค่า"))
        self.assertIsNone(main._processing_hint("/cloud"))

    def test_processing_status_is_one_quiet_line_without_box_borders(self):
        output = io.StringIO()
        with mock.patch.object(main.Paint, "enabled", True), contextlib.redirect_stdout(output):
            main._processing_say("กำลังตรวจแผน read-only")
        rendered = output.getvalue()
        self.assertIn("⏳ กำลังตรวจแผน read-only", rendered)
        self.assertIn("\x1b[90m", rendered)
        self.assertNotIn("กำลังประมวลผล", rendered)
        self.assertNotIn("────────────────────", rendered)
        self.assertEqual(len(rendered.splitlines()), 1)

    def test_renderer_neutralizes_terminal_controls_and_bidi(self):
        output = io.StringIO()
        with mock.patch.object(main.Paint, "enabled", False), contextlib.redirect_stdout(output):
            main.ai_say("ปลอดภัย\x1b[2J\u202eข้อความ\ud800ต่อ")
        rendered = output.getvalue()
        self.assertNotIn("\x1b[2J", rendered)
        self.assertNotIn("\u202e", rendered)
        self.assertNotIn("\ud800", rendered)
        self.assertIn("ปลอดภัย", rendered)
        self.assertIn("ข้อความ", rendered)
        self.assertIn("ต่อ", rendered)

    def test_plain_help_routes_to_local_quick_menu_without_processing(self):
        app = object.__new__(main.App)
        with mock.patch.object(main.App, "cmd_help", return_value=("quick menu", False)) as help_mock:
            reply, should_exit = main.App.handle(app, "help")
        self.assertEqual((reply, should_exit), ("quick menu", False))
        help_mock.assert_called_once_with()
        self.assertIsNone(main._processing_hint("help"))
        self.assertIsNone(main._processing_hint("help all"))

    def test_help_defaults_to_compact_menu_and_keeps_full_reference_available(self):
        quick, _ = main.App.cmd_help(None)
        full, _ = main.App.cmd_help(None, "all")
        self.assertIn("RCMB · เริ่มต้นเร็ว", quick)
        self.assertIn("/help all", quick)
        self.assertLess(len(quick), 500)
        self.assertIn("/model-assets [scan <path>|findings]", full)
        self.assertIn("/ข่าว [คำค้น]", full)

    def test_wrapped_text_respects_a_narrow_terminal_width(self):
        lines = main._wrap_terminal_line("Short phrases should wrap cleanly on a phone terminal.", 22)
        self.assertGreater(len(lines), 1)
        self.assertTrue(all(len(line) <= 22 for line in lines))

    def test_startup_summary_is_compact_and_points_to_detailed_status(self):
        context = {
            "global": {"ok": True, "items": [{}] * 20, "from_cache": True},
            "thailand": {"ok": True, "items": [{}]},
            "layers": {
                "selected": [{}] * 39,
                "data_count": 27,
                "error_count": 1,
            },
        }
        status = osiris.startup_status(context)
        self.assertIn("โลก 20 cache", status)
        self.assertIn("แผนที่ 27/39", status)
        self.assertIn("/osiris for details", status)
        self.assertNotIn("fetched_at", status)
        self.assertLess(len(status), 120)

    def test_banner_uses_compact_lines_instead_of_fixed_width_borders(self):
        stats = {
            "owner": "พี่บอย",
            "studio": "Motorboy Studio",
            "knowledge": 4,
            "skills": 2,
            "memory": 20,
            "learned_today": 1,
            "unknown_today": 0,
        }
        output = io.StringIO()
        with mock.patch.object(main.learner, "stats", return_value=stats), contextlib.redirect_stdout(output):
            main.banner({})
        rendered = output.getvalue()
        self.assertIn("RCMB v2.0.0 · ULTRATHINK", rendered)
        self.assertIn("help = เมนู", rendered)
        self.assertNotIn("────────────────────", rendered)

    def test_public_ai_prompt_asks_for_concise_clarification_and_no_repetition(self):
        prompt = public_ai.SYSTEM_PROMPT.casefold()
        self.assertIn("one to three short sentences", prompt)
        self.assertIn("ask one brief clarification", prompt)
        self.assertIn("do not repeat phrases or sentences", prompt)


if __name__ == "__main__":
    unittest.main()
