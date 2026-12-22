from __future__ import annotations

import contextlib
import io
import os
import threading
import time
import unittest
from unittest import mock

import main
import osiris
import public_ai


class _TtyOutput(io.StringIO):
    def isatty(self):
        return True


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

    def test_public_ai_search_answer_warning_and_cited_results_are_separate(self):
        reply = (
            "🤖 วิเคราะห์ผลค้นโดย AI Horde (โมเดล fixture/model) — การอ้าง [เลข] ชี้ไปยังรายการด้านล่าง\n"
            "ข้อมูลจากแหล่งที่หนึ่ง [1].\n\n"
            "⚠️ คำเตือน: snippets อาจผิดหรือล้าสมัย; เปิดต้นทางตรวจก่อนใช้\n\n"
            "🔎 ผลค้น DuckDuckGo (ไม่ใช้ API key):\n"
            "[1] Example result\n    Short snippet.\n    https://example.com/source\n"
            "⚠️ Snippets อาจผิดหรือล้าสมัย; เปิดต้นทางตรวจก่อนใช้"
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
        self.assertIn("[1] Example result", sections[2][1])
        self.assertNotIn("https://example.com/source", sections[0][1])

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

    def test_osiris_traffic_light_report_is_rendered_in_three_distinct_colors(self):
        reply = (
            "📡 OSIRIS · 39 layer keys · 4 payloads · 2 รายการ · raw เก็บ local เท่านั้น\n"
            "🟢 ปกติ: ไม่พบเหตุเร่งด่วน\n"
            "🟡 เฝ้าระวัง: ฝนตกหนัก\n"
            "🔴 เร่งด่วน: ไม่มีข้อมูลยืนยัน"
        )
        sections = main.response_sections(reply)
        self.assertEqual(
            [(label, tone) for label, _body, tone in sections],
            [("สถานะ OSIRIS", "yellow"), ("ปกติ", "green"), ("เฝ้าระวัง", "yellow"), ("เร่งด่วน", "red")],
        )
        output = io.StringIO()
        with mock.patch.object(main.Paint, "enabled", True), contextlib.redirect_stdout(output):
            main.ai_say(reply)
        rendered = output.getvalue()
        self.assertIn("\x1b[32m", rendered)
        self.assertIn("\x1b[33;1m", rendered)
        self.assertIn("\x1b[31;1m", rendered)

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

    def test_each_turn_rejects_long_input_and_caps_displayed_answers(self):
        self.assertEqual(main.MAX_TURN_CHARS, 1_100)
        app = object.__new__(main.App)
        reply, should_exit = main.App.handle(app, "x" * (main.MAX_TURN_CHARS + 1))
        self.assertFalse(should_exit)
        self.assertIn("1,100", reply)

        limited = main._limit_response_chars("answer " * 300)
        self.assertEqual(len(limited), main.MAX_TURN_CHARS)
        self.assertIn("คำตอบถูกตัด", limited)

        app = object.__new__(main.App)
        app._handle_pending_flow = mock.Mock(return_value=None)
        app._maybe_learn_from_chat = mock.Mock(return_value=None)
        app.brain = mock.Mock()
        app.brain.think.return_value = {"reply": "long answer " * 200}
        app.remember_turn = mock.Mock()
        with mock.patch.object(main.brain_mod, "parse_choice", return_value=None):
            brain_reply, _ = main.App.handle(app, "short question")
        self.assertLessEqual(len(brain_reply), main.MAX_TURN_CHARS)
        app.remember_turn.assert_called_once_with("short question", brain_reply)

        public_answer = public_ai._clean_answer("คำตอบ" * 300)
        self.assertEqual(len(public_answer), main.MAX_TURN_CHARS)
        self.assertTrue(public_answer.endswith("…"))

        output = io.StringIO()
        with mock.patch.object(main, "response_sections", wraps=main.response_sections) as sections:
            with contextlib.redirect_stdout(output):
                main.ai_say("คำตอบยาว " * 300)
        rendered_text = sections.call_args.args[0]
        self.assertLessEqual(len(rendered_text), main.MAX_TURN_CHARS)
        self.assertIn("คำตอบถูกตัด", rendered_text)

    def test_run_once_rejects_oversized_input_before_creating_the_app(self):
        output = io.StringIO()
        with mock.patch.object(main, "_make_app") as make_app, contextlib.redirect_stdout(output):
            result = main.run_once({}, "x" * (main.MAX_TURN_CHARS + 1), offline_mode=True)
        self.assertEqual(result, 2)
        make_app.assert_not_called()
        self.assertIn("1,100", output.getvalue())

    @unittest.skipUnless(os.name == "posix", "raw terminal key handling requires a POSIX pseudo-terminal")
    def test_busy_terminal_rejects_sends_and_only_lowercase_q_requests_cancel(self):
        import pty
        import termios

        master_fd, slave_fd = pty.openpty()
        stdin_stream = os.fdopen(os.dup(slave_fd), "r", buffering=1)
        original_mode = termios.tcgetattr(slave_fd)
        output = _TtyOutput()
        monitor = main._BusyTurnMonitor("กำลังทำงาน", stdin=stdin_stream, stdout=output)
        try:
            with mock.patch.object(main._thread, "interrupt_main") as interrupt_main:
                with monitor:
                    monitor.start()
                    os.write(master_fd, b"hello\r")
                    self.assertTrue(monitor._rejected_send.wait(1.0))
                    self.assertFalse(monitor.cancelled)
                    time.sleep(0.15)
                    self.assertFalse(monitor.cancelled)

                    os.write(master_fd, b"Q")
                    time.sleep(0.15)
                    self.assertFalse(monitor.cancelled)

                    os.write(master_fd, b"q")
                    self.assertTrue(monitor._cancel_requested.wait(1.0))
                    interrupt_main.assert_called_once_with()
            self.assertEqual(termios.tcgetattr(slave_fd), original_mode)
            rendered = output.getvalue()
            self.assertIn("ข้อความไม่ได้ส่ง", rendered)
            self.assertNotIn("hello", rendered)
        finally:
            stdin_stream.close()
            os.close(master_fd)
            os.close(slave_fd)

    @unittest.skipUnless(os.name == "posix", "q cancellation test requires a POSIX pseudo-terminal")
    def test_cli_q_cancels_work_and_accepts_a_new_turn_afterward(self):
        import pty

        master_fd, slave_fd = pty.openpty()
        stdin_stream = os.fdopen(os.dup(slave_fd), "r", buffering=1)
        started = threading.Event()
        calls = []

        class SlowApp:
            osiris_context = {}

            def handle(self, text):
                calls.append(text)
                if text == "slow request":
                    started.set()
                    deadline = time.monotonic() + 2.0
                    while time.monotonic() < deadline:
                        time.sleep(0.01)
                    return "not canceled", False
                return "resumed after q", True

            def save_all(self):
                return None

        def send_q_when_busy():
            if started.wait(1.0):
                os.write(master_fd, b"q")

        app = SlowApp()
        output = _TtyOutput()
        sender = threading.Thread(target=send_q_when_busy, daemon=True)
        try:
            with mock.patch.object(main, "banner"), \
                    mock.patch.object(main, "_make_app", return_value=app), \
                    mock.patch.object(main.motozmo, "close"), \
                    mock.patch("builtins.input", side_effect=["slow request", "continue"]), \
                    mock.patch("sys.stdin", stdin_stream), \
                    contextlib.redirect_stdout(output):
                sender.start()
                result = main.run_cli({}, offline_mode=True)
            sender.join(1.0)
            self.assertEqual(result, 0)
            self.assertEqual(calls, ["slow request", "continue"])
            rendered = output.getvalue()
            self.assertIn("หยุดงานตาม q", rendered)
            self.assertIn("resumed after q", rendered)
            self.assertNotIn("not canceled", rendered)
        finally:
            stdin_stream.close()
            os.close(master_fd)
            os.close(slave_fd)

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
        self.assertIn("1,100", quick)
        self.assertIn("q ตัวเล็ก", quick)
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
        self.assertIn("/osiris refresh", status)
        self.assertIn("/osiris layers", status)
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
