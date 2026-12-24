from __future__ import annotations

import unittest
from unittest import mock

import future
import main
import schema
import user_settings


class MainTextToAudioTests(unittest.TestCase):
    def _bare_app(self, *, offline: bool = False, enabled: bool = True):
        app = object.__new__(main.App)
        app.db = {}
        app.offline_mode = offline
        app.online_google_tts = enabled
        return app

    def test_explicit_tts_route_returns_local_mp3_path(self):
        app = self._bare_app()
        with mock.patch.object(main.text_to_audio, "generate", return_value={
            "status": "generated",
            "audio_path": "/tmp/memory/generated_audio/tts-test.mp3",
            "language_code": "th-TH",
            "audio_bytes": 512,
        }) as generate:
            reply, should_exit = app.handle("/พูด สวัสดีครับ")
        self.assertFalse(should_exit)
        self.assertIn("สร้างเสียงพูด MP3", reply)
        self.assertIn("th-TH", reply)
        self.assertIn("tts-test.mp3", reply)
        generate.assert_called_once_with("สวัสดีครับ", allow_network=True, enabled=True)

    def test_short_tts_alias_works_and_empty_input_does_not_call_provider(self):
        app = self._bare_app()
        with mock.patch.object(main.text_to_audio, "generate") as generate:
            help_reply, _ = app.handle("/tts")
            self.assertIn("/tts [ข้อความ]", help_reply)
            generate.assert_not_called()

    def test_offline_tts_command_is_blocked_before_provider_call(self):
        app = self._bare_app(offline=True)
        with mock.patch.object(main.text_to_audio, "generate", side_effect=AssertionError("provider called")) as generate:
            reply, _ = app.handle("/tts do not send this")
        self.assertIn("--offline", reply)
        generate.assert_not_called()

    def test_regular_chat_and_music_route_do_not_call_text_to_audio(self):
        db = {
            "memory": schema.new_memory(),
            "knowledge": schema.new_knowledge(),
            "skills": schema.new_skills(),
            "user": schema.new_user(),
        }
        with mock.patch.object(main.user_settings, "load", return_value={}):
            app = main.App(
                db,
                osiris_context=main.osiris.empty_session_context("test"),
                online_research=False,
                online_google_search=False,
                online_public_ai=False,
                online_motozmo=False,
                online_google_tts=False,
            )
        with (
            mock.patch.object(app.brain, "think", return_value={"reply": "Normal answer"}),
            mock.patch.object(app, "remember_turn"),
            mock.patch.object(main.text_to_audio, "generate", side_effect=AssertionError("TTS route called")) as generate,
        ):
            reply, _ = app.handle("ordinary chat message")
            self.assertEqual(reply, "Normal answer")
            generate.assert_not_called()

        app = self._bare_app()
        with (
            mock.patch.object(future, "make_music", return_value={
                "ok": True, "status": "local_draft", "message": "lyrics only",
                "lyrics": "[Verse]", "genre": "test", "mood": "calm", "title_ideas": [],
            }),
            mock.patch.object(main.text_to_audio, "generate", side_effect=AssertionError("TTS route called")) as generate,
        ):
            reply, _ = app.handle("/music a song topic")
        self.assertIn("lyrics only", reply)
        generate.assert_not_called()

    def test_google_tts_key_is_hidden_and_separate_from_google_search_key(self):
        app = self._bare_app()
        app.settings_load_error = ""

        class InteractiveInput:
            def isatty(self):
                return True

        with (
            mock.patch.object(main.sys, "stdin", new=InteractiveInput()),
            mock.patch.object(main.getpass, "getpass", return_value="hidden-tts-key") as getpass_prompt,
            mock.patch.object(main.user_settings, "set_value") as save_value,
        ):
            reply, _ = app.cmd_settings("set google-tts-key")
        save_value.assert_called_once_with("GOOGLE_TTS_API_KEY", "hidden-tts-key", main.C.MEMORY_DIR)
        getpass_prompt.assert_called_once()
        self.assertIn("Text-to-Speech API key", reply)
        self.assertNotIn("hidden-tts-key", reply)
        self.assertEqual(main._SETTINGS_VALUES["google-tts-key"], "GOOGLE_TTS_API_KEY")
        self.assertEqual(main._SETTINGS_VALUES["google-key"], "GOOGLE_API_KEY")
        self.assertIn("GOOGLE_TTS_API_KEY", user_settings.ALLOWED_KEYS)
        self.assertTrue(user_settings.is_secret("GOOGLE_TTS_API_KEY"))

    def test_google_tts_toggle_defaults_off_and_runtime_setting_refreshes_it(self):
        self.assertFalse(user_settings.TOGGLE_DEFAULTS["AI_AGAIN_GOOGLE_TTS"])
        self.assertEqual(main._SETTINGS_TOGGLES["google-tts"], "AI_AGAIN_GOOGLE_TTS")
        app = self._bare_app(enabled=False)
        with mock.patch.object(user_settings, "effective_toggle", return_value=True):
            app._refresh_online_settings("AI_AGAIN_GOOGLE_TTS")
        self.assertTrue(app.online_google_tts)

    def test_help_mentions_tts_and_channel_status_reports_its_opt_in(self):
        app = self._bare_app()
        help_text, _ = app.cmd_help("all")
        self.assertIn("/พูด [ข้อความ]", help_text)
        with mock.patch.dict("os.environ", {"AI_AGAIN_GOOGLE_TTS": "0", "GOOGLE_TTS_API_KEY": ""}):
            channels = future.channel_status()
        tts = next(row for row in channels if row["channel"] == "สร้างเสียงพูด (Google Cloud TTS)")
        self.assertEqual(tts["status"], "opt_in_required")
        self.assertFalse(tts["ready"])


if __name__ == "__main__":
    unittest.main()
