from __future__ import annotations

import json
import unittest
from unittest import mock

import public_ai


class PublicAIT2TTests(unittest.TestCase):
    def _completion(self, answer: str = "Horde answer") -> dict:
        return {
            "choices": [{"message": {"content": answer}}],
            "model": "fixture-model",
        }

    def test_t2t_uses_one_explicit_horde_completion_with_shared_context(self):
        context = {
            "knowledge": [{"id": "K-1", "topic": "brakes", "answer": "Check pads."}],
            "skills": [],
        }
        model_calls = []
        completion_calls = []

        def models():
            model_calls.append(True)
            return {"data": [{"id": "fixture-model"}]}

        def completion(model_ids, message):
            completion_calls.append((model_ids, message))
            return self._completion("Horde answer")

        with mock.patch.dict("os.environ", {"AI_AGAIN_PUBLIC_AI": "1"}):
            result = public_ai.ask_t2t(
                "Explain the brake inspection and include a safety check.",
                context,
                allow_network=True,
                model_fetcher=models,
                completion_fetcher=completion,
            )
        self.assertEqual(result["status"], "found")
        self.assertEqual(result["answer"], "Horde answer")
        self.assertEqual(len(model_calls), 1)
        self.assertEqual(len(completion_calls), 1)
        self.assertEqual(result["context_record_count"], 1)
        message = json.loads(completion_calls[0][1])
        self.assertEqual(message["optimized_task"], "Explain the brake inspection and include a safety check.")
        self.assertEqual(message["shared_context"], context)
        self.assertEqual(completion_calls[0][0], ["fixture-model"])

    def test_t2t_payload_uses_dedicated_answer_system_prompt_and_does_not_call_normal_ask(self):
        payloads = []
        with (
            mock.patch.object(public_ai, "_request_json", side_effect=lambda path, **kwargs: payloads.append((path, kwargs)) or {"ok": True}),
        ):
            result = public_ai._fetch_t2t_completion(["fixture-model"], "current task")
        self.assertEqual(result, {"ok": True})
        self.assertEqual(payloads[0][0], public_ai.CHAT_PATH)
        payload = payloads[0][1]["payload"]
        self.assertEqual(payload["messages"][0]["content"], public_ai.T2T_SYSTEM_PROMPT)
        self.assertIn("only user-facing answer provider", public_ai.T2T_SYSTEM_PROMPT)
        self.assertEqual(payload["max_tokens"], 384)
        self.assertFalse(payload["stream"])

    def test_t2t_fails_closed_without_network_opt_in_or_for_oversized_context(self):
        fetch_models = mock.Mock(side_effect=AssertionError("models endpoint called"))
        fetch_completion = mock.Mock(side_effect=AssertionError("completion endpoint called"))
        disabled = public_ai.ask_t2t(
            "task", {"knowledge": [], "skills": []}, allow_network=False,
            model_fetcher=fetch_models, completion_fetcher=fetch_completion,
        )
        self.assertEqual(disabled["status"], "disabled")
        fetch_models.assert_not_called()
        fetch_completion.assert_not_called()

        with mock.patch.dict("os.environ", {"AI_AGAIN_PUBLIC_AI": "1"}):
            too_large = public_ai.ask_t2t(
                "task", {"knowledge": [{"answer": "x" * public_ai.MAX_T2T_INPUT_CHARS}], "skills": []}, allow_network=True,
                model_fetcher=fetch_models, completion_fetcher=fetch_completion,
            )
        self.assertEqual(too_large["status"], "context_too_large")
        fetch_models.assert_not_called()
        fetch_completion.assert_not_called()

    def test_t2t_requires_explicit_public_ai_opt_in(self):
        fetch_models = mock.Mock(side_effect=AssertionError("models endpoint called"))
        with mock.patch.dict("os.environ", {"AI_AGAIN_PUBLIC_AI": "0"}):
            result = public_ai.ask_t2t(
                "task", {"knowledge": [], "skills": []}, allow_network=True,
                model_fetcher=fetch_models,
                completion_fetcher=mock.Mock(),
            )
        self.assertEqual(result["status"], "disabled")
        fetch_models.assert_not_called()


if __name__ == "__main__":
    unittest.main()
