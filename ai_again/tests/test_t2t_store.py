from __future__ import annotations

import json
import os
import stat
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import config as C
from tools import t2t_store


class T2TStoreTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.path = Path(self.temp_dir.name) / "data" / "t2t" / "history.jsonl"

    def tearDown(self):
        self.temp_dir.cleanup()

    def _record(self, answer: str = "Horde answer", version: int = 1) -> dict:
        return {
            "prompt_version": version,
            "user_request": "Please explain the repair step.",
            "shared_context": {"knowledge": [], "skills": []},
            "horde_prompt": "Explain the repair step and mention one safety check.",
            "gemini_review": "Retained safety context.",
            "gemini_model": "gemini-3.1-flash-lite",
            "gemini_usage": {"total_tokens": 48},
            "horde_answer": answer,
            "horde_model": "community-model",
        }

    def test_append_latest_and_feedback_are_local_jsonl_records(self):
        written = t2t_store.append_turn(self._record(), self.path)
        self.assertTrue(written["id"])
        self.assertEqual(t2t_store.latest(self.path)["horde_answer"], "Horde answer")
        feedback = t2t_store.add_outcome_feedback("The safety check helped.", self.path)
        self.assertEqual(feedback["outcome_feedback"], "The safety check helped.")
        self.assertTrue(feedback["feedback_at"])
        self.assertEqual(t2t_store.latest(self.path)["outcome_feedback"], "The safety check helped.")
        lines = self.path.read_text(encoding="utf-8").splitlines()
        self.assertEqual(len(lines), 1)
        self.assertEqual(json.loads(lines[0])["review_state"], "pending")
        self.assertTrue(t2t_store._path(self.path).startswith(self.temp_dir.name))

    def test_default_history_follows_the_active_memory_directory(self):
        with mock.patch.object(C, "MEMORY_DIR", self.temp_dir.name):
            self.assertEqual(
                t2t_store._path(),
                str(Path(self.temp_dir.name) / "t2t" / "history.jsonl"),
            )

    def test_feedback_requires_an_existing_turn_and_nonempty_text(self):
        self.assertIsNone(t2t_store.add_outcome_feedback("reported result", self.path))
        with self.assertRaises(t2t_store.T2TStoreError) as error:
            t2t_store.add_outcome_feedback("  ", self.path)
        self.assertEqual(error.exception.args[0], "invalid_feedback")

    def test_records_are_bounded_and_oldest_turns_are_pruned(self):
        for version in range(1, t2t_store.MAX_HISTORY_RECORDS + 4):
            t2t_store.append_turn(self._record(answer=f"answer {version}", version=version), self.path)
        rows = [json.loads(line) for line in self.path.read_text(encoding="utf-8").splitlines()]
        self.assertEqual(len(rows), t2t_store.MAX_HISTORY_RECORDS)
        self.assertEqual(rows[0]["prompt_version"], 4)
        self.assertEqual(rows[-1]["prompt_version"], t2t_store.MAX_HISTORY_RECORDS + 3)
        self.assertEqual(t2t_store.next_prompt_version(self.path), t2t_store.MAX_HISTORY_RECORDS + 4)

    def test_sensitive_at_rest_permissions_are_restricted_where_supported(self):
        t2t_store.append_turn(self._record(), self.path)
        if os.name == "posix":
            self.assertEqual(stat.S_IMODE(self.path.stat().st_mode), 0o600)
            self.assertEqual(stat.S_IMODE(self.path.parent.stat().st_mode), 0o700)

    def test_invalid_or_oversized_records_are_rejected_without_content_in_error(self):
        with self.assertRaises(t2t_store.T2TStoreError) as invalid:
            t2t_store.append_turn({"user_request": "contains secret"}, self.path)
        self.assertEqual(invalid.exception.args[0], "invalid_record")
        oversized = self._record()
        oversized["horde_prompt"] = "x" * (t2t_store.MAX_PROMPT_CHARS + 5)
        # The fixed schema clips at its field limit and never writes unbounded data.
        saved = t2t_store.append_turn(oversized, self.path)
        self.assertLessEqual(len(saved["horde_prompt"]), t2t_store.MAX_PROMPT_CHARS)
        self.assertNotIn("contains secret", str(invalid.exception))

    def test_corrupt_rows_are_skipped_and_file_size_is_bounded(self):
        self.path.parent.mkdir(parents=True)
        self.path.write_text("{bad json}\n" + json.dumps(self._record()) + "\n", encoding="utf-8")
        self.assertEqual(t2t_store.latest(self.path)["horde_answer"], "Horde answer")
        self.path.write_bytes(b"x" * (t2t_store.MAX_FILE_BYTES + 1))
        with self.assertRaises(t2t_store.T2TStoreError) as error:
            t2t_store.latest(self.path)
        self.assertEqual(error.exception.args[0], "history_too_large")


if __name__ == "__main__":
    unittest.main()
