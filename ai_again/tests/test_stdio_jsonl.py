from __future__ import annotations

import contextlib
import io
import json
import unittest
from unittest import mock

import main


class _StubApp:
    def __init__(self, handler=None):
        self.handler = handler or (lambda text: ("reply: " + text, False))
        self.handled = []
        self.saved = 0

    def handle(self, text):
        self.handled.append(text)
        print("internal progress must not corrupt JSONL")
        return self.handler(text)

    def cmd_exit(self):
        return "session saved", True

    def save_all(self):
        self.saved += 1


class StdioJsonlTests(unittest.TestCase):
    def _run_protocol(self, app, requests):
        stdin = io.StringIO("".join(json.dumps(item, ensure_ascii=False) + "\n" for item in requests))
        stdout = io.StringIO()
        stderr = io.StringIO()
        with (
            mock.patch.object(main, "_make_app", return_value=app),
            mock.patch.object(main.motozmo, "close"),
            mock.patch("sys.stdin", stdin),
            contextlib.redirect_stderr(stderr),
            contextlib.redirect_stdout(stdout),
        ):
            code = main.run_stdio_jsonl({}, offline_mode=True)
        frames = [json.loads(line) for line in stdout.getvalue().splitlines()]
        return code, frames, stderr.getvalue()

    def test_jsonl_protocol_keeps_stdout_clean_and_caps_responses(self):
        app = _StubApp(lambda _text: ("answer " * 300, False))
        code, frames, stderr = self._run_protocol(
            app,
            [
                {"type": "request", "id": 1, "text": "hello"},
                {"type": "shutdown", "id": 2},
            ],
        )
        self.assertEqual(code, 0)
        self.assertEqual([frame["type"] for frame in frames], ["ready", "busy", "response", "response"])
        self.assertEqual(frames[0]["max_chars"], main.MAX_TURN_CHARS)
        self.assertEqual(frames[2]["id"], 1)
        self.assertLessEqual(len(frames[2]["text"]), main.MAX_TURN_CHARS)
        self.assertIn("คำตอบถูกตัด", frames[2]["text"])
        self.assertTrue(frames[3]["should_exit"])
        self.assertIn("internal progress", stderr)
        self.assertEqual(app.handled, ["hello"])
        self.assertGreaterEqual(app.saved, 1)

    def test_q_interrupt_emits_cancelled_and_keeps_the_same_session_alive(self):
        def interrupt_first(text):
            if text == "cancel me":
                raise KeyboardInterrupt
            return "still here", False

        app = _StubApp(interrupt_first)
        code, frames, _stderr = self._run_protocol(
            app,
            [
                {"type": "request", "id": 1, "text": "cancel me"},
                {"type": "request", "id": 2, "text": "continue"},
                {"type": "shutdown", "id": 3},
            ],
        )
        self.assertEqual(code, 0)
        self.assertEqual(
            [(frame["type"], frame.get("id")) for frame in frames],
            [
                ("ready", None),
                ("busy", 1),
                ("cancelled", 1),
                ("busy", 2),
                ("response", 2),
                ("response", 3),
            ],
        )
        self.assertEqual(app.handled, ["cancel me", "continue"])
        self.assertGreaterEqual(app.saved, 2)

    def test_overlong_request_is_rejected_without_entering_busy_state(self):
        app = _StubApp()
        code, frames, _stderr = self._run_protocol(
            app,
            [
                {"type": "request", "id": 9, "text": "x" * (main.MAX_TURN_CHARS + 1)},
                {"type": "shutdown", "id": 10},
            ],
        )
        self.assertEqual(code, 0)
        self.assertEqual([frame["type"] for frame in frames], ["ready", "response", "response"])
        self.assertIn("1,100", frames[1]["text"])
        self.assertEqual(app.handled, [])


if __name__ == "__main__":
    unittest.main()
