from __future__ import annotations

import unittest
from unittest import mock

import main
import schema
import user_settings


class MainT2TCommandTests(unittest.TestCase):
    def _bare_app(self, *, offline: bool = False, horde_enabled: bool = True):
        app = object.__new__(main.App)
        app.db = {}
        app.offline_mode = offline
        app.online_public_ai = horde_enabled
        return app

    def test_t2t_is_an_explicit_route_and_only_formats_horde_answer(self):
        app = self._bare_app()
        with (
            mock.patch.object(main.t2t_workflow, "run_t2t", return_value={
                "status": "found", "answer": "Horde answer", "horde_model": "fixture",
                "store_status": "saved",
            }) as run,
            mock.patch.object(main.public_ai, "format_result", return_value="Formatted Horde answer") as format_result,
        ):
            reply, should_exit = app.handle("/t2t answer this explicitly")
        self.assertEqual(reply, "Formatted Horde answer")
        self.assertFalse(should_exit)
        run.assert_called_once()
        args, kwargs = run.call_args
        self.assertEqual(args[0], "answer this explicitly")
        self.assertTrue(kwargs["allow_network"])
        self.assertTrue(kwargs["allow_horde"])
        self.assertFalse(kwargs["simulate_only"])
        format_result.assert_called_once_with({
            "status": "found", "answer": "Horde answer", "model": "fixture",
        })

    def test_failed_history_write_does_not_hide_already_delivered_horde_answer(self):
        app = self._bare_app()
        with (
            mock.patch.object(main.t2t_workflow, "run_t2t", return_value={
                "status": "found", "answer": "Horde answer", "horde_model": "fixture",
                "store_status": "failed",
            }),
            mock.patch.object(main.public_ai, "format_result", return_value="Horde answer"),
        ):
            reply, _ = app.handle("/t2t request")
        self.assertIn("Horde answer", reply)
        self.assertIn("ประวัติ T2T ในเครื่องบันทึกไม่สำเร็จ", reply)

    def test_offline_t2t_simulate_is_local_and_replay_never_calls_providers(self):
        app = self._bare_app(offline=True, horde_enabled=False)
        with (
            mock.patch.object(main.t2t_workflow, "simulate_locally", return_value={
                "status": "local_simulated", "prompt_chars": 22, "context_records": 1,
                "gemini_called": False, "horde_called": False,
            }) as simulate,
            mock.patch.object(main.t2t_workflow, "run_t2t", side_effect=AssertionError("provider route called")),
        ):
            reply, _ = app.handle("/t2t simulate check this prompt")
        self.assertIn("ไม่เรียก Gemini/AI Horde", reply)
        simulate.assert_called_once_with("check this prompt", app.db)

        with (
            mock.patch.object(main.t2t_workflow, "replay_latest", return_value={
                "status": "replayed", "prompt_version": 7, "prompt_chars": 40,
                "answer_chars": 22, "feedback_recorded": True,
            }) as replay,
            mock.patch.object(main.t2t_workflow, "run_t2t", side_effect=AssertionError("provider route called")),
        ):
            replay_reply, _ = app.handle("/t2t replay")
        self.assertIn("ไม่ได้เรียก Gemini/AI Horde", replay_reply)
        replay.assert_called_once_with()

    def test_offline_normal_t2t_route_does_not_call_any_provider(self):
        app = self._bare_app(offline=True, horde_enabled=False)
        with mock.patch.object(main.t2t_workflow, "run_t2t", return_value={"status": "offline"}) as run:
            reply, _ = app.handle("/t2t request")
        run.assert_called_once()
        self.assertFalse(run.call_args.kwargs["allow_network"])
        self.assertIn("--offline", reply)

    def test_regular_chat_does_not_enter_t2t_route(self):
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
            )
        with (
            mock.patch.object(app.brain, "think", return_value={"reply": "Normal chat reply"}) as think,
            mock.patch.object(app, "remember_turn") as remember,
            mock.patch.object(main.t2t_workflow, "run_t2t", side_effect=AssertionError("T2T changed normal chat")),
        ):
            reply, _ = app.handle("ordinary chat message")
        self.assertEqual(reply, "Normal chat reply")
        think.assert_called_once_with("ordinary chat message")
        remember.assert_called_once()

    def test_gemini_key_is_entered_through_hidden_settings_prompt(self):
        app = self._bare_app()
        app.settings_load_error = ""

        class InteractiveInput:
            def isatty(self):
                return True

        with (
            mock.patch.object(main.sys, "stdin", new=InteractiveInput()),
            mock.patch.object(main.getpass, "getpass", return_value="hidden-api-key") as getpass_prompt,
            mock.patch.object(main.user_settings, "set_value") as save_value,
        ):
            reply, _ = app.cmd_settings("set gemini-key")
        save_value.assert_called_once_with("GEMINI_API_KEY", "hidden-api-key", main.C.MEMORY_DIR)
        getpass_prompt.assert_called_once()
        self.assertIn("Gemini API key", reply)
        self.assertNotIn("hidden-api-key", reply)

    def test_gemini_key_is_allowlisted_and_secret(self):
        self.assertEqual(main._SETTINGS_VALUES["gemini-key"], "GEMINI_API_KEY")
        self.assertIn("GEMINI_API_KEY", user_settings.ALLOWED_KEYS)
        self.assertTrue(user_settings.is_secret("GEMINI_API_KEY"))
        self.assertEqual(main._SETTINGS_LABELS["GEMINI_API_KEY"], "Gemini API key")
        with mock.patch.dict("os.environ", {"GEMINI_API_KEY": "fake-secret"}):
            self.assertTrue(user_settings.is_set("GEMINI_API_KEY"))


if __name__ == "__main__":
    unittest.main()
