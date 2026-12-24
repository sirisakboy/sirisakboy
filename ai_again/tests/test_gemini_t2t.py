from __future__ import annotations

import json
import unittest
from unittest import mock

import gemini_t2t


class GeminiT2TTests(unittest.TestCase):
    def _interaction(self, text: str, *, status: str = "completed") -> dict:
        return {
            "status": status,
            "steps": [{
                "type": "model_output",
                "content": [{"type": "text", "text": text}],
            }],
            "usage": {
                "total_input_tokens": 41,
                "total_output_tokens": 18,
                "total_tokens": 59,
                "total_thought_tokens": 0,
                "unexpected": 99,
            },
        }

    def test_interactions_payload_is_stateless_low_thinking_and_context_bounded(self):
        context = {"knowledge": [{"topic": "brakes", "answer": "Check pads."}], "skills": []}
        previous = {
            "prompt_version": 2,
            "user_request": "Earlier question",
            "horde_prompt": "Earlier prepared prompt",
            "horde_answer": "Earlier answer",
            "outcome_feedback": "It solved the issue",
            "gemini_review": "Keep the safety caveat",
            "shared_context": {"private_old_fact": "not copied"},
            "profile": {"email": "not copied"},
        }
        payload = gemini_t2t._generation_payload(
            "Current question", context, previous, model=gemini_t2t.DEFAULT_MODEL,
        )
        self.assertEqual(payload["model"], "gemini-3.1-flash-lite")
        self.assertFalse(payload["store"])
        self.assertFalse(payload["stream"])
        self.assertEqual(payload["generation_config"]["thinking_level"], "low")
        self.assertNotIn("temperature", payload["generation_config"])
        self.assertEqual(payload["response_format"]["mime_type"], "application/json")
        self.assertEqual(
            payload["response_format"]["schema"]["required"],
            ["horde_prompt", "review_note"],
        )
        decoded = json.loads(payload["input"])
        self.assertEqual(decoded["shared_context_for_gemini_and_horde"], context)
        self.assertEqual(decoded["current_user_request"], "Current question")
        review = decoded["previous_horde_turn_for_review"]
        self.assertEqual(review["horde_answer"], "Earlier answer")
        self.assertEqual(review["outcome_feedback"], "It solved the issue")
        self.assertNotIn("shared_context", review)
        self.assertNotIn("profile", review)

    def test_prompt_builder_uses_one_mock_interaction_and_returns_only_internal_fields(self):
        captured = []
        output = json.dumps({
            "horde_prompt": "Explain how to check brake pads; mention the relevant safety precaution.",
            "review_note": "Kept the safety requirement.",
        })

        def completion(model: str, payload: dict) -> dict:
            captured.append((model, payload))
            return self._interaction(output)

        result = gemini_t2t.build_horde_prompt(
            "How do I check the brake pads?",
            {"knowledge": [], "skills": []},
            {"prompt_version": 1, "horde_answer": "Check the pads."},
            allow_network=True,
            api_key="unit-test-key",
            completion_fetcher=completion,
        )
        self.assertEqual(result["status"], "found")
        self.assertEqual(result["horde_prompt"], "Explain how to check brake pads; mention the relevant safety precaution.")
        self.assertEqual(result["review_note"], "Kept the safety requirement.")
        self.assertEqual(result["model"], gemini_t2t.DEFAULT_MODEL)
        self.assertEqual(result["usage"], {
            "total_input_tokens": 41,
            "total_output_tokens": 18,
            "total_tokens": 59,
            "total_thought_tokens": 0,
        })
        self.assertEqual(len(captured), 1)
        self.assertFalse(captured[0][1]["store"])

    def test_prompt_builder_never_calls_injected_transport_when_offline_or_key_missing(self):
        transport = mock.Mock()
        with self.assertRaises(gemini_t2t.GeminiT2TError) as offline:
            gemini_t2t.build_horde_prompt(
                "task", {}, allow_network=False, api_key="secret", completion_fetcher=transport,
            )
        self.assertEqual(offline.exception.code, "unavailable")
        with self.assertRaises(gemini_t2t.GeminiT2TError) as missing:
            gemini_t2t.build_horde_prompt(
                "task", {}, allow_network=True, api_key="", completion_fetcher=transport,
            )
        self.assertEqual(missing.exception.code, "missing_key")
        transport.assert_not_called()

    def test_flash_lite_model_allowlist_rejects_high_reasoning_and_unknown_ids(self):
        self.assertEqual(gemini_t2t._choose_model(""), gemini_t2t.DEFAULT_MODEL)
        self.assertEqual(gemini_t2t._choose_model("gemini-3.5-flash-lite"), "gemini-3.5-flash-lite")
        for model in ("gemini-4-argon", "gemini-3.8-flash", "gemini-pro-latest", "models/gemini-3.1-flash-lite"):
            with self.subTest(model=model), self.assertRaises(gemini_t2t.GeminiT2TError) as error:
                gemini_t2t._choose_model(model)
            self.assertEqual(error.exception.code, "model_unavailable")

    def test_interaction_decode_requires_completed_text_model_output(self):
        body = self._interaction('{"horde_prompt":"do task","review_note":""}')
        text, usage = gemini_t2t._decode_interaction(body)
        self.assertIn("horde_prompt", text)
        self.assertEqual(usage["total_tokens"], 59)
        with self.assertRaises(gemini_t2t.GeminiT2TError) as incomplete:
            gemini_t2t._decode_interaction(self._interaction("{}", status="incomplete"))
        self.assertEqual(incomplete.exception.code, "incomplete_response")
        with self.assertRaises(gemini_t2t.GeminiT2TError) as no_output:
            gemini_t2t._decode_interaction({"status": "completed", "steps": []})
        self.assertEqual(no_output.exception.code, "empty_prompt")

    def test_prompt_json_rejects_malformed_or_oversized_prompt(self):
        with self.assertRaises(gemini_t2t.GeminiT2TError) as malformed:
            gemini_t2t._parse_prompt_json("not json")
        self.assertEqual(malformed.exception.code, "invalid_response")
        oversized = json.dumps({"horde_prompt": "x" * (gemini_t2t.MAX_PROMPT_CHARS + 1), "review_note": ""})
        with self.assertRaises(gemini_t2t.GeminiT2TError) as too_large:
            gemini_t2t._parse_prompt_json(oversized)
        self.assertEqual(too_large.exception.code, "prompt_too_large")

    def test_rest_transport_pins_endpoint_and_keeps_key_out_of_body(self):
        raw = json.dumps(self._interaction('{"horde_prompt":"task","review_note":""}')).encode()

        class Response:
            def __enter__(self):
                return self

            def __exit__(self, *_args):
                return False

            def geturl(self):
                return "https://generativelanguage.googleapis.com/v1/interactions"

            def read(self, limit):
                self.limit = limit
                return raw

        class Opener:
            def open(self, request, timeout):
                self.request = request
                self.timeout = timeout
                return Response()

        opener = Opener()
        with mock.patch.object(gemini_t2t, "build_opener", return_value=opener):
            result = gemini_t2t._request_json(
                gemini_t2t.INTERACTIONS_PATH,
                api_key="do-not-log-this",
                payload={"model": gemini_t2t.DEFAULT_MODEL, "store": False},
            )
        self.assertEqual(result["status"], "completed")
        self.assertEqual(opener.request.full_url, gemini_t2t.BASE_URL + gemini_t2t.INTERACTIONS_PATH)
        self.assertEqual(opener.request.get_method(), "POST")
        self.assertEqual(opener.request.get_header("X-goog-api-key"), "do-not-log-this")
        self.assertNotIn(b"do-not-log-this", opener.request.data)
        self.assertFalse(json.loads(opener.request.data)["store"])
        self.assertEqual(opener.timeout, gemini_t2t.REQUEST_TIMEOUT_SECONDS)

    def test_rest_transport_rejects_unexpected_response_url(self):
        class Response:
            def __enter__(self):
                return self

            def __exit__(self, *_args):
                return False

            def geturl(self):
                return "https://evil.example/v1/interactions?key=leak"

            def read(self, _limit):
                return b"{}"

        class Opener:
            def open(self, *_args, **_kwargs):
                return Response()

        with mock.patch.object(gemini_t2t, "build_opener", return_value=Opener()):
            with self.assertRaises(gemini_t2t.GeminiT2TError) as error:
                gemini_t2t._request_json(
                    gemini_t2t.INTERACTIONS_PATH,
                    api_key="secret",
                    payload={"model": gemini_t2t.DEFAULT_MODEL},
                )
        self.assertEqual(error.exception.code, "service_restricted")


if __name__ == "__main__":
    unittest.main()
