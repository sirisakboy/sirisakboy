from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tools import aws_translator, live_translator, time_utils, translation_store


class FakeClient:
    def __init__(self, *translations: str):
        self.translations = iter(translations)
        self.calls: list[dict[str, str]] = []

    def translate_text(self, **kwargs):
        self.calls.append(kwargs)
        return {"TranslatedText": next(self.translations)}


class LiveTranslatorTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.data_dir = Path(self.temp_dir.name) / "translation"
        self.data_dir.mkdir()
        self.patches = [
            mock.patch.object(translation_store, "DATA_DIR", self.data_dir),
            mock.patch.object(translation_store, "INDEX_PATH", self.data_dir / "index.json"),
        ]
        for patcher in self.patches:
            patcher.start()

    def tearDown(self):
        for patcher in reversed(self.patches):
            patcher.stop()
        self.temp_dir.cleanup()

    def _today_logs(self) -> list[dict]:
        log_path = self.data_dir / "logs" / f"logs_{time_utils.get_log_date()}.jsonl"
        return [json.loads(line) for line in log_path.read_text(encoding="utf-8").splitlines()]

    def test_new_topics_create_exact_v2_cache_files_and_human_readable_pivots(self):
        client = FakeClient("Tom yum soup", "Boss")
        with (
            mock.patch.object(aws_translator, "_read_settings", return_value=("ap-southeast-1", "test-key", "test-secret")),
            mock.patch.object(aws_translator, "_make_client", return_value=client),
        ):
            cooking_en, cooking_log_id = live_translator.translate_live(
                "ต้มยำ", topic="cooking", requester="recipe-ui"
            )
            game_en, game_log_id = live_translator.translate_live(
                "บอส", topic="game", requester="game-ui"
            )
            cached_en, cache_log_id = live_translator.translate_live(
                "ต้มยำ", topic="cooking", requester="recipe-ui"
            )

        self.assertEqual((cooking_en, game_en, cached_en), ("Tom yum soup", "Boss", "Tom yum soup"))
        self.assertEqual(len({cooking_log_id, game_log_id, cache_log_id}), 3)
        self.assertEqual(len(client.calls), 2)
        self.assertTrue((self.data_dir / "cooking.v2.jsonl").is_file())
        self.assertTrue((self.data_dir / "game.v2.jsonl").is_file())

        cooking_row = json.loads((self.data_dir / "cooking.v2.jsonl").read_text(encoding="utf-8").splitlines()[0])
        game_row = json.loads((self.data_dir / "game.v2.jsonl").read_text(encoding="utf-8").splitlines()[0])
        for row in (cooking_row, game_row):
            self.assertEqual(set(row), set(translation_store.CACHE_V2_FIELDS))
            self.assertTrue(row["teach_th"])
            self.assertTrue(row["teach_en"])
            self.assertTrue(row["read_easy"])
            self.assertRegex(row["pivot"], r"^[A-Z][A-Z0-9]*(?:_[A-Z0-9]+)*$")
        self.assertEqual(cooking_row["pivot"], "TOM_YUM_SOUP")
        self.assertEqual(game_row["pivot"], "BOSS")
        self.assertEqual(translation_store.get_all_topics(), ["cooking", "game"])

        logs = self._today_logs()
        self.assertEqual(len(logs), 3)
        for row in logs:
            self.assertEqual(set(row), set(translation_store.LOG_V2_FIELDS))
            self.assertTrue(row["log_id"])
            self.assertTrue(row["log_date_utc"].startswith(time_utils.get_log_date()))
        self.assertEqual(logs[0]["provider"], "aws")
        self.assertEqual(logs[0]["requester"], "recipe-ui")
        self.assertEqual(logs[2]["provider"], "cache")
        self.assertEqual(logs[2]["requester"], "recipe-ui")
        self.assertEqual(logs[2]["status"], "cache_hit")

    def test_new_incoming_translation_is_filtered_again_and_keeps_old_translation(self):
        first = translation_store.save("ตัดรอบ", "cut round", "engine", "manual", 100)
        second = translation_store.save("ตัดรอบ", "rev limiter", "engine", "manual", 100)
        other_topic = translation_store.save("ตัดรอบ", "rev limiter", "game", "manual", 100)

        rows = [json.loads(line) for line in (self.data_dir / "engine.v2.jsonl").read_text(encoding="utf-8").splitlines()]
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["en"], "rev limiter")
        self.assertIn("cut round", rows[0]["alias"])
        self.assertEqual(set(first), set(translation_store.CACHE_V2_FIELDS))
        self.assertEqual(first["pivot"], second["pivot"])
        self.assertNotEqual(second["pivot"], other_topic["pivot"])
        self.assertEqual(translation_store.get_exact("ตัดรอบ", "engine")["en"], "rev limiter")

        rejected = FakeClient("unknown")
        with (
            mock.patch.object(aws_translator, "_read_settings", return_value=("ap-southeast-1", "test-key", "test-secret")),
            mock.patch.object(aws_translator, "_make_client", return_value=rejected),
        ):
            result, _log_id = live_translator.translate_live("คำใหม่", topic="engine")
        self.assertEqual(result, "คำใหม่")
        self.assertIsNone(translation_store.get_exact("คำใหม่", "engine"))
        self.assertEqual(self._today_logs()[-1]["fail_stage"], "filter")

    def test_direction_topic_cache_lookup_is_exact(self):
        translation_store.save("กล่อง", "box", "general", "manual", 100)
        client = FakeClient("ECU")
        with (
            mock.patch.object(aws_translator, "_read_settings", return_value=("ap-southeast-1", "test-key", "test-secret")),
            mock.patch.object(aws_translator, "_make_client", return_value=client),
        ):
            result, _log_id = live_translator.translate_live("กล่อง", topic="vehicle")
        self.assertEqual(result, "ECU")
        self.assertEqual(len(client.calls), 1)
        self.assertEqual(translation_store.get_exact("กล่อง", "vehicle")["en"], "ECU")
        self.assertEqual(translation_store.get_exact("กล่อง", "general")["en"], "box")

    def test_reverse_live_translation_uses_canonical_thai_english_log_fields(self):
        client = FakeClient("สวัสดี")
        with (
            mock.patch.object(aws_translator, "_read_settings", return_value=("ap-southeast-1", "test-key", "test-secret")),
            mock.patch.object(aws_translator, "_make_client", return_value=client),
        ):
            thai, _log_id = live_translator.translate_live(
                "Hello", topic="greetings", dir="en2th", requester="reverse-client"
            )
        self.assertEqual(thai, "สวัสดี")
        self.assertEqual(client.calls[0]["SourceLanguageCode"], "en")
        self.assertEqual(client.calls[0]["TargetLanguageCode"], "th")
        cache_row = json.loads((self.data_dir / "greetings.v2.jsonl").read_text(encoding="utf-8").splitlines()[0])
        self.assertEqual((cache_row["th"], cache_row["en"], cache_row["dir"]), ("สวัสดี", "Hello", "en2th"))
        log = self._today_logs()[0]
        self.assertEqual((log["th"], log["en_raw_from_aws"], log["en_final"]), ("สวัสดี", "Hello", "Hello"))
        self.assertEqual(log["dir"], "en2th")
        self.assertEqual(log["requester"], "reverse-client")

    def test_missing_credentials_is_db_only_logs_offline_and_keeps_provider_requester_separate(self):
        with (
            mock.patch.object(aws_translator, "_read_settings", return_value=("ap-southeast-1", "", "")),
            mock.patch.object(aws_translator, "_make_client") as make_client,
            self.assertLogs("tools.live_translator", level="WARNING") as captured,
        ):
            result, log_id = live_translator.translate_live(
                "คำใหม่", topic="new-topic", requester="test-client"
            )
        self.assertEqual(result, "คำใหม่")
        self.assertIn("ออฟไลน์", " ".join(captured.output))
        make_client.assert_not_called()
        row = self._today_logs()[0]
        self.assertEqual(set(row), set(translation_store.LOG_V2_FIELDS))
        self.assertEqual(row["log_id"], log_id)
        self.assertEqual(row["provider"], "offline")
        self.assertEqual(row["requester"], "test-client")
        self.assertEqual(row["status"], "fail")
        self.assertEqual(row["fail_stage"], "credentials_or_network")
        self.assertFalse(list(self.data_dir.glob("new-topic.v2*.jsonl")))

    def test_v1_cache_is_read_only_while_global_topics_include_it(self):
        legacy_path = self.data_dir / "general" / "th_a.jsonl"
        legacy_path.parent.mkdir()
        legacy_row = {
            "th": "สวัสดี", "en": "hello", "topic": "greetings", "dir": "th2en",
            "src": "manual", "approved": True, "score": 100, "use": 1,
            "ok": 1, "fail": 0,
        }
        legacy_path.write_text(json.dumps(legacy_row, ensure_ascii=False) + "\n", encoding="utf-8")
        original = legacy_path.read_bytes()

        self.assertEqual(translation_store.get_exact("สวัสดี", "greetings")["en"], "hello")
        self.assertEqual(translation_store.get_all_topics(), ["greetings"])
        self.assertEqual(legacy_path.read_bytes(), original)
        new_row = translation_store.save("สวัสดี", "good day", "new-topic", "manual", 100)
        self.assertTrue((self.data_dir / "new-topic.v2.jsonl").is_file())
        self.assertEqual(new_row["topic"], "new-topic")
        self.assertEqual(legacy_path.read_bytes(), original)


if __name__ == "__main__":
    unittest.main()
