from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import gemini_t2t
import t2t_workflow
from tools import t2t_store


class T2TWorkflowTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.store_path = Path(self.temp_dir.name) / "history.jsonl"
        self.db = {
            "knowledge": {"items": []},
            "skills": {"items": []},
            "memory": {"messages": [{"role": "owner", "text": "private chat"}]},
            "user": {"contact": {"email": "private@example.test"}},
        }
        self.context = {
            "knowledge": [{"id": "K-1", "topic": "brakes", "answer": "Check the pads."}],
            "skills": [],
        }

    def tearDown(self):
        self.temp_dir.cleanup()

    def _generated(self, prompt: str = "Keep the request and mention a safety check.") -> dict:
        return {
            "status": "found",
            "horde_prompt": prompt,
            "review_note": "Preserved the key constraint.",
            "model": gemini_t2t.DEFAULT_MODEL,
            "usage": {"total_tokens": 50},
        }

    def test_context_allowlist_excludes_profile_chat_auto_learn_and_low_confidence(self):
        owner = {
            "id": "K-1", "topic": "brakes", "question": "brake pads?", "answer": "Check pads.",
            "tags": ["brake"], "source": "manual", "confidence": 100,
            "private_extra": "must not pass",
        }
        file_item = {
            "id": "K-2", "topic": "brake-fluid", "question": "fluid?", "answer": "Use the specified fluid.",
            "tags": [], "source": "file", "confidence": 80,
        }
        excluded = [
            {**owner, "id": "K-chat", "source": "chat", "confidence": 100},
            {**owner, "id": "K-web", "source": "google_search", "confidence": 100},
            {**owner, "id": "K-low", "source": "manual", "confidence": 79},
        ]
        skill = {
            "id": "S-1", "skill_name": "Brake inspection", "steps": ["Inspect pads"],
            "source": "manual", "confidence": 100, "private_extra": "must not pass",
        }
        excluded_skill = {**skill, "id": "S-chat", "source": "chat"}
        with (
            mock.patch.object(t2t_workflow.learner, "search_knowledge", return_value=[owner, file_item, *excluded]),
            mock.patch.object(t2t_workflow.learner, "search_skills", return_value=[skill, excluded_skill]),
        ):
            context = t2t_workflow.build_shared_context(self.db, "brake inspection")
        self.assertEqual([row["id"] for row in context["knowledge"]], ["K-1", "K-2"])
        self.assertEqual([row["id"] for row in context["skills"]], ["S-1"])
        encoded = str(context)
        self.assertNotIn("must not pass", encoded)
        self.assertNotIn("private chat", encoded)
        self.assertNotIn("private@example.test", encoded)
        self.assertNotIn("K-web", encoded)
        self.assertNotIn("K-low", encoded)
        self.assertLessEqual(t2t_workflow._context_json_size(context), t2t_workflow.MAX_CONTEXT_CHARS)

    def test_run_sends_same_context_to_gemini_and_one_horde_completion(self):
        generated_calls = []
        horde_calls = []

        def prompt_builder(request, context, previous, *, allow_network):
            generated_calls.append((request, context, previous, allow_network))
            return self._generated()

        def horde(prompt, context, *, allow_network):
            horde_calls.append((prompt, context, allow_network))
            return {"status": "found", "answer": "Horde answer for this turn.", "model": "fixture-horde"}

        with mock.patch.dict(os.environ, {
            "GEMINI_API_KEY": "test-key",
            "AI_AGAIN_PUBLIC_AI": "1",
        }):
            result = t2t_workflow.run_t2t(
                "How can I inspect brakes?",
                self.db,
                allow_network=True,
                allow_horde=True,
                store_path=self.store_path,
                prompt_builder=prompt_builder,
                horde_asker=horde,
            )
        self.assertEqual(result["status"], "found")
        self.assertEqual(result["answer"], "Horde answer for this turn.")
        self.assertEqual(result["store_status"], "saved")
        self.assertEqual(len(generated_calls), 1)
        self.assertEqual(len(horde_calls), 1)
        self.assertEqual(generated_calls[0][1], horde_calls[0][1])
        self.assertIs(generated_calls[0][1], horde_calls[0][1])
        self.assertTrue(generated_calls[0][3])
        saved = t2t_store.latest(self.store_path)
        self.assertEqual(saved["horde_answer"], "Horde answer for this turn.")
        self.assertEqual(saved["horde_prompt"], "Keep the request and mention a safety check.")
        self.assertEqual(saved["prompt_version"], 1)

    def test_next_turn_receives_prior_horde_answer_and_feedback_only_for_review(self):
        with mock.patch.dict(os.environ, {"GEMINI_API_KEY": "test-key", "AI_AGAIN_PUBLIC_AI": "1"}):
            first = t2t_workflow.run_t2t(
                "first request", self.db, allow_network=True, allow_horde=True,
                store_path=self.store_path,
                prompt_builder=lambda *_args, **_kwargs: self._generated("first prompt"),
                horde_asker=lambda *_args, **_kwargs: {
                    "status": "found", "answer": "First Horde answer", "model": "fixture",
                },
            )
        self.assertEqual(first["status"], "found")
        self.assertEqual(
            t2t_workflow.record_outcome_feedback("The advice worked in the real repair.", store_path=self.store_path)["status"],
            "saved",
        )
        seen = []
        horde_contexts = []

        def builder(_request, context, previous, *, allow_network):
            seen.append((context, previous))
            return self._generated("second prompt")

        def horde(prompt, context, *, allow_network):
            horde_contexts.append(context)
            return {"status": "found", "answer": "Second Horde answer", "model": "fixture"}

        with mock.patch.dict(os.environ, {"GEMINI_API_KEY": "test-key", "AI_AGAIN_PUBLIC_AI": "1"}):
            second = t2t_workflow.run_t2t(
                "follow-up request", self.db, allow_network=True, allow_horde=True,
                store_path=self.store_path,
                prompt_builder=builder,
                horde_asker=horde,
            )
        self.assertEqual(second["answer"], "Second Horde answer")
        self.assertEqual(seen[0][1]["horde_answer"], "First Horde answer")
        self.assertEqual(seen[0][1]["outcome_feedback"], "The advice worked in the real repair.")
        self.assertNotIn("shared_context", seen[0][1])
        self.assertIs(seen[0][0], horde_contexts[0])
        # Historical answers are not rewritten or returned; the current prompt
        # and context are the only inputs attached to the new Horde completion.
        saved = t2t_store.latest(self.store_path)
        self.assertEqual(saved["horde_answer"], "Second Horde answer")
        self.assertEqual(saved["horde_prompt"], "second prompt")

    def test_simulation_calls_gemini_once_but_never_horde_or_writes_history(self):
        gemini_calls = []
        horde = mock.Mock()

        def builder(request, context, previous, *, allow_network):
            gemini_calls.append((request, context, previous))
            return self._generated("simulated prompt")

        with mock.patch.dict(os.environ, {"GEMINI_API_KEY": "test-key"}):
            result = t2t_workflow.run_t2t(
                "simulate this request", self.db,
                allow_network=True,
                allow_horde=False,
                simulate_only=True,
                store_path=self.store_path,
                prompt_builder=builder,
                horde_asker=horde,
            )
        self.assertEqual(result["status"], "simulated")
        self.assertFalse(result["horde_called"])
        self.assertEqual(len(gemini_calls), 1)
        horde.assert_not_called()
        self.assertIsNone(t2t_store.latest(self.store_path))

    def test_offline_local_simulation_and_replay_do_not_call_models(self):
        local = t2t_workflow.simulate_locally("offline prompt preflight", self.db)
        self.assertEqual(local["status"], "local_simulated")
        self.assertFalse(local["gemini_called"])
        self.assertFalse(local["horde_called"])

        with mock.patch.dict(os.environ, {"GEMINI_API_KEY": "test-key", "AI_AGAIN_PUBLIC_AI": "1"}):
            t2t_workflow.run_t2t(
                "saved turn", self.db, allow_network=True, allow_horde=True,
                store_path=self.store_path,
                prompt_builder=lambda *_args, **_kwargs: self._generated("saved prompt"),
                horde_asker=lambda *_args, **_kwargs: {
                    "status": "found", "answer": "stored Horde answer", "model": "fixture",
                },
            )
        with (
            mock.patch.object(gemini_t2t, "build_horde_prompt", side_effect=AssertionError("Gemini called")),
            mock.patch("public_ai.ask_t2t", side_effect=AssertionError("Horde called")),
        ):
            replay = t2t_workflow.replay_latest(store_path=self.store_path)
        self.assertEqual(replay["status"], "replayed")
        self.assertFalse(replay["gemini_called"])
        self.assertFalse(replay["horde_called"])
        self.assertEqual(replay["answer_chars"], len("stored Horde answer"))

    def test_offline_normal_route_and_missing_key_fail_before_any_provider(self):
        prompt = mock.Mock(side_effect=AssertionError("Gemini called"))
        horde = mock.Mock(side_effect=AssertionError("Horde called"))
        offline = t2t_workflow.run_t2t(
            "request", self.db, allow_network=False, allow_horde=True,
            prompt_builder=prompt, horde_asker=horde,
        )
        self.assertEqual(offline["status"], "offline")
        prompt.assert_not_called()
        horde.assert_not_called()

        with mock.patch.dict(os.environ, {"GEMINI_API_KEY": "", "AI_AGAIN_PUBLIC_AI": "1"}):
            missing = t2t_workflow.run_t2t(
                "request", self.db, allow_network=True, allow_horde=True,
                prompt_builder=prompt, horde_asker=horde,
            )
        self.assertEqual(missing["status"], "missing_key")
        prompt.assert_not_called()
        horde.assert_not_called()

    def test_horde_opt_in_is_required_before_gemini_for_answer_route(self):
        prompt = mock.Mock(side_effect=AssertionError("Gemini must not run without opt-in"))
        with mock.patch.dict(os.environ, {"GEMINI_API_KEY": "test-key", "AI_AGAIN_PUBLIC_AI": "0"}):
            result = t2t_workflow.run_t2t(
                "request", self.db, allow_network=True, allow_horde=False,
                prompt_builder=prompt,
            )
        self.assertEqual(result["status"], "horde_disabled")
        prompt.assert_not_called()

    def test_gemini_failure_never_falls_through_to_horde_or_normal_chat(self):
        horde = mock.Mock(side_effect=AssertionError("Horde must not run after Gemini failure"))

        def failing_builder(*_args, **_kwargs):
            raise gemini_t2t.GeminiT2TError("rate_limited")

        with mock.patch.dict(os.environ, {"GEMINI_API_KEY": "test-key", "AI_AGAIN_PUBLIC_AI": "1"}):
            result = t2t_workflow.run_t2t(
                "request", self.db, allow_network=True, allow_horde=True,
                prompt_builder=failing_builder, horde_asker=horde,
            )
        self.assertEqual(result["status"], "gemini_rate_limited")
        horde.assert_not_called()

    def test_horde_failure_does_not_append_a_turn(self):
        with mock.patch.dict(os.environ, {"GEMINI_API_KEY": "test-key", "AI_AGAIN_PUBLIC_AI": "1"}):
            result = t2t_workflow.run_t2t(
                "request", self.db, allow_network=True, allow_horde=True,
                store_path=self.store_path,
                prompt_builder=lambda *_args, **_kwargs: self._generated(),
                horde_asker=lambda *_args, **_kwargs: {"status": "busy"},
            )
        self.assertEqual(result["status"], "busy")
        self.assertTrue(result["horde_called"])
        self.assertIsNone(t2t_store.latest(self.store_path))

    def test_horde_answer_is_still_returned_if_local_append_fails(self):
        with (
            mock.patch.dict(os.environ, {"GEMINI_API_KEY": "test-key", "AI_AGAIN_PUBLIC_AI": "1"}),
            mock.patch.object(t2t_store, "append_turn", side_effect=t2t_store.T2TStoreError("write_failed")),
        ):
            result = t2t_workflow.run_t2t(
                "request", self.db, allow_network=True, allow_horde=True,
                store_path=self.store_path,
                prompt_builder=lambda *_args, **_kwargs: self._generated(),
                horde_asker=lambda *_args, **_kwargs: {
                    "status": "found", "answer": "Already delivered by Horde", "model": "fixture",
                },
            )
        self.assertEqual(result["status"], "found")
        self.assertEqual(result["answer"], "Already delivered by Horde")
        self.assertEqual(result["store_status"], "failed")


if __name__ == "__main__":
    unittest.main()
