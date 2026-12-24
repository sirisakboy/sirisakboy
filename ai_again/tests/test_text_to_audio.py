from __future__ import annotations

import base64
import json
import os
import stat
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import text_to_audio


class TextToAudioTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.memory_dir = Path(self.temp_dir.name) / "custom-memory"
        self.audio = b"ID3" + b"mock-mp3-frame"

    def tearDown(self):
        self.temp_dir.cleanup()

    def _response(self, audio: bytes | None = None) -> dict:
        return {"audioContent": base64.b64encode(audio or self.audio).decode("ascii")}

    def test_explicit_thai_text_creates_private_mp3_using_thai_voice(self):
        captured = []

        def fetcher(payload, key):
            captured.append((payload, key))
            return self._response()

        result = text_to_audio.generate(
            "สวัสดีครับ\nยินดีต้อนรับ",
            enabled=True,
            api_key="test-tts-key",
            memory_dir=self.memory_dir,
            fetcher=fetcher,
        )
        self.assertEqual(result["status"], "generated")
        self.assertEqual(result["language_code"], "th-TH")
        self.assertEqual(result["audio_bytes"], len(self.audio))
        self.assertEqual(len(captured), 1)
        payload, key = captured[0]
        self.assertEqual(key, "test-tts-key")
        self.assertEqual(payload["input"]["text"], "สวัสดีครับ\nยินดีต้อนรับ")
        self.assertEqual(payload["voice"], {"languageCode": "th-TH"})
        self.assertEqual(payload["audioConfig"]["audioEncoding"], "MP3")
        self.assertNotIn("test-tts-key", json.dumps(payload, ensure_ascii=False))
        audio_path = Path(result["audio_path"])
        self.assertEqual(audio_path.parent, self.memory_dir / "generated_audio")
        self.assertEqual(audio_path.suffix, ".mp3")
        self.assertEqual(audio_path.read_bytes(), self.audio)
        if os.name == "posix":
            self.assertEqual(stat.S_IMODE(audio_path.stat().st_mode), 0o600)
            self.assertEqual(stat.S_IMODE(audio_path.parent.stat().st_mode), 0o700)

    def test_english_text_uses_english_voice_and_default_memory_root_is_dynamic(self):
        captured = []
        with mock.patch.object(text_to_audio.C, "MEMORY_DIR", str(self.memory_dir)):
            result = text_to_audio.generate(
                "Hello there.",
                enabled=True,
                api_key="test-key",
                fetcher=lambda payload, _key: captured.append(payload) or self._response(),
            )
        self.assertEqual(result["status"], "generated")
        self.assertEqual(result["language_code"], "en-US")
        self.assertEqual(captured[0]["voice"]["languageCode"], "en-US")
        self.assertTrue(Path(result["audio_path"]).is_relative_to(self.memory_dir))

    def test_opt_in_offline_missing_key_and_text_limits_fail_before_transport(self):
        fetcher = mock.Mock(side_effect=AssertionError("provider called"))
        self.assertEqual(text_to_audio.generate("hello", allow_network=False, enabled=True, fetcher=fetcher)["status"], "offline")
        self.assertEqual(text_to_audio.generate("hello", enabled=False, fetcher=fetcher)["status"], "disabled")
        with mock.patch.dict(os.environ, {"GOOGLE_TTS_API_KEY": ""}):
            self.assertEqual(text_to_audio.generate("hello", enabled=True, fetcher=fetcher)["status"], "missing_key")
        self.assertEqual(
            text_to_audio.generate(
                "ก" * (text_to_audio.MAX_TEXT_BYTES // 3 + 2),
                enabled=True,
                api_key="test-key",
                fetcher=fetcher,
            )["status"],
            "text_too_large",
        )
        self.assertEqual(text_to_audio.generate("  \n ", enabled=True, api_key="test-key", fetcher=fetcher)["status"], "invalid_request")
        fetcher.assert_not_called()

    def test_invalid_or_oversized_audio_is_never_written(self):
        invalid = text_to_audio.generate(
            "hello", enabled=True, api_key="test-key", memory_dir=self.memory_dir,
            fetcher=lambda *_args: {"audioContent": base64.b64encode(b"not an mp3").decode("ascii")},
        )
        self.assertEqual(invalid["status"], "invalid_audio")
        malformed = text_to_audio.generate(
            "hello", enabled=True, api_key="test-key", memory_dir=self.memory_dir,
            fetcher=lambda *_args: {"audioContent": "%%%"},
        )
        self.assertEqual(malformed["status"], "invalid_audio")
        too_large = text_to_audio.generate(
            "hello", enabled=True, api_key="test-key", memory_dir=self.memory_dir,
            fetcher=lambda *_args: self._response(b"ID3" + b"x" * (text_to_audio.MAX_AUDIO_BYTES + 1)),
        )
        self.assertEqual(too_large["status"], "audio_too_large")
        self.assertFalse((self.memory_dir / "generated_audio").exists())

    def test_storage_failure_is_reported_without_exposing_input(self):
        with mock.patch.object(text_to_audio.tempfile, "mkstemp", side_effect=OSError("disk error")):
            result = text_to_audio.generate(
                "private sentence", enabled=True, api_key="test-key", memory_dir=self.memory_dir,
                fetcher=lambda *_args: self._response(),
            )
        self.assertEqual(result["status"], "storage_failed")
        self.assertNotIn("private sentence", str(result))

    def test_rest_transport_uses_fixed_https_endpoint_header_key_and_no_redirect(self):
        raw = json.dumps(self._response()).encode("utf-8")

        class Response:
            def __enter__(self):
                return self

            def __exit__(self, *_args):
                return False

            def geturl(self):
                return "https://texttospeech.googleapis.com/v1/text:synthesize"

            def read(self, limit):
                self.limit = limit
                return raw

        class Opener:
            def open(self, request, timeout):
                self.request = request
                self.timeout = timeout
                return Response()

        opener = Opener()
        payload = text_to_audio._payload("Hello", "en-US")
        with mock.patch.object(text_to_audio, "build_opener", return_value=opener):
            response = text_to_audio._request_json(
                text_to_audio.SYNTHESIZE_PATH,
                api_key="never-in-url-or-body",
                payload=payload,
            )
        self.assertEqual(response["audioContent"], self._response()["audioContent"])
        self.assertEqual(opener.request.full_url, text_to_audio.API_BASE + text_to_audio.SYNTHESIZE_PATH)
        self.assertEqual(opener.request.get_method(), "POST")
        self.assertEqual(opener.request.get_header("X-goog-api-key"), "never-in-url-or-body")
        self.assertNotIn("never-in-url-or-body", opener.request.full_url)
        self.assertNotIn(b"never-in-url-or-body", opener.request.data)
        self.assertEqual(opener.timeout, text_to_audio.REQUEST_TIMEOUT_SECONDS)

    def test_rest_transport_rejects_unexpected_response_url(self):
        class Response:
            def __enter__(self):
                return self

            def __exit__(self, *_args):
                return False

            def geturl(self):
                return "https://attacker.example/v1/text:synthesize?key=leak"

            def read(self, _limit):
                return b"{}"

        class Opener:
            def open(self, *_args, **_kwargs):
                return Response()

        with mock.patch.object(text_to_audio, "build_opener", return_value=Opener()):
            with self.assertRaises(text_to_audio.TextToAudioError) as error:
                text_to_audio._request_json(
                    text_to_audio.SYNTHESIZE_PATH,
                    api_key="secret",
                    payload=text_to_audio._payload("hello", "en-US"),
                )
        self.assertEqual(error.exception.code, "service_restricted")
        self.assertNotIn("secret", str(error.exception))

    def test_config_status_never_displays_key_value(self):
        with mock.patch.dict(os.environ, {
            "AI_AGAIN_GOOGLE_TTS": "1",
            "GOOGLE_TTS_API_KEY": "private-key-value",
        }):
            status = text_to_audio.config_status()
        self.assertTrue(status["ready"])
        self.assertTrue(status["api_key_configured"])
        self.assertNotIn("private-key-value", str(status))


if __name__ == "__main__":
    unittest.main()
