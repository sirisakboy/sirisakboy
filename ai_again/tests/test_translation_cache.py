from __future__ import annotations

import contextlib
import datetime as dt
import io
import json
import os
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import main
from tools import (
    agent_translator,
    aws_translator,
    log_filter,
    session_startup,
    time_utils,
    translation_db,
    translation_store,
)
from tools.translation_filter import PASS_SCORE, filter_english_to_th, filter_translation


class FakeClient:
    def __init__(self, translated_text: str):
        self.translated_text = translated_text
        self.calls: list[dict] = []

    def translate_text(self, **kwargs):
        self.calls.append(kwargs)
        return {"TranslatedText": self.translated_text}


class TranslationFilterTests(unittest.TestCase):
    def test_accepts_arbitrary_term_forms_and_rejects_empty_or_placeholder_text(self):
        for thai, english, reason in (
            ("", "English", "empty_source"),
            ("สวัสดี", "", "empty_translation"),
            ("สวัสดี", "unknown", "untranslated"),
        ):
            with self.subTest(thai=thai, english=english):
                passed, actual_reason, _fixed = filter_translation(thai, english)
                self.assertFalse(passed)
                self.assertEqual(actual_reason, reason)

        for thai, english in (("12345", "one two three"), ("ก", "one"), ("hello", "HELLO")):
            with self.subTest(thai=thai, english=english):
                passed, _reason, _fixed = filter_translation(thai, english, topic="new topic")
                self.assertTrue(passed)

    def test_examples_are_contextual_and_never_trigger_global_repairs(self):
        self.assertEqual(
            filter_translation("ตัดรอบเครื่องยนต์", "cut round the engine"),
            (True, "pass", "cut round the engine"),
        )
        self.assertEqual(
            filter_translation("หัวเราะ 555", "laugh 555"),
            (True, "pass", "laugh 555"),
        )
        self.assertEqual(filter_translation("555", "555"), (True, "pass", "555"))
        self.assertEqual(filter_translation("สวัสดี", "Hello"), (True, "pass", "Hello"))

    def test_acceptance_filter_cases_validate_topic_and_direction(self):
        cases = (
            ("ตัดรอบ", "rev limiter", "tech_pcx160", "th2en", True),
            ("555", "lol", "slang", "th2en", True),
            ("สวัสดี", "สวัสดี", "general", "th2en", True),
            ("สวัสดี", "hello", "general", "th2en", True),
            ("123", "one two three", "general", "th2en", True),
        )
        for thai, english, topic, direction, expected in cases:
            with self.subTest(thai=thai, english=english, topic=topic):
                passed, _reason, _fixed = filter_translation(
                    thai,
                    english,
                    topic=topic,
                    dir=direction,
                )
                self.assertEqual(passed, expected)

        passed, reason, _fixed = filter_translation(
            "555", "lol", topic="custom/topic one", dir="th2en"
        )
        self.assertTrue(passed)
        self.assertEqual(reason, "pass")
        self.assertEqual(
            filter_translation("สวัสดี", "hello", topic="general", dir="unknown"),
            (False, "invalid_direction", ""),
        )

    def test_reverse_filter_requires_a_thai_target_without_global_term_repairs(self):
        self.assertEqual(
            filter_english_to_th("cut round engine", "ตัดรอบเครื่องยนต์"),
            (True, "pass", "cut round engine"),
        )
        passed, reason, _english = filter_english_to_th("Hello there", "Good morning")
        self.assertFalse(passed)
        self.assertEqual(reason, "invalid_target_language")

    def test_topic_classifier_accepts_explicit_user_defined_labels(self):
        self.assertEqual(log_filter.classify_topic("กล่อง", "box"), "general")
        self.assertEqual(
            log_filter.classify_topic(
                "555",
                "lol",
                metadata={"topic": "  Weekend jokes / Thai  "},
            ),
            "weekend jokes / thai",
        )
        self.assertEqual(
            log_filter.classify_topic("555", "lol", metadata={"topic": "general"}),
            "general",
        )
        self.assertEqual(
            log_filter.classify_topic("555", "lol", metadata={"topic": "\x00invalid"}),
            "general",
        )


class TranslationDBTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temp_dir.name) / "translation_cache.db"

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_schema_manual_precedence_and_bidirectional_cache_usage(self):
        saved = translation_db.save_to_db("สวัสดีครับ", "Hello", source="manual", db_path=self.db_path)
        self.assertEqual((saved["source"], saved["score"], saved["approved"]), ("manual", 100, 1))

        thai_hit = translation_db.get_from_db("สวัสดีครับ", db_path=self.db_path)
        english_hit = translation_db.get_from_db("hello", source_language="en", db_path=self.db_path)
        self.assertEqual(thai_hit["translation"], "Hello")
        self.assertEqual(english_hit["translation"], "สวัสดีครับ")
        self.assertEqual(translation_db.get_stats(db_path=self.db_path), {
            "translation_count": 1,
            "db_use_count": 2,
            "aws_saved_count": 2,
        })

        with sqlite3.connect(self.db_path) as connection:
            translation_columns = {row[1] for row in connection.execute("PRAGMA table_info(translations)")}
            log_columns = {row[1] for row in connection.execute("PRAGMA table_info(translation_logs)")}
        self.assertTrue({"th_text", "en_text", "source", "score", "use_count", "created_at", "approved"}
                        <= translation_columns)
        self.assertTrue({"th_text", "en_text_raw_from_aws", "en_text_final", "status", "created_at"}
                        <= log_columns)

    def test_automatic_entries_are_filtered_at_storage_boundary(self):
        saved = translation_db.save_to_db("ตัดรอบเครื่องยนต์", "cut round", source="aws", db_path=self.db_path)
        self.assertEqual(saved["en_text"], "cut round")
        self.assertEqual((saved["score"], saved["approved"]), (PASS_SCORE, 1))
        numeric_code = translation_db.save_to_db(
            "123456", "one two three", source="aws", db_path=self.db_path
        )
        self.assertEqual((numeric_code["approved"], numeric_code["score"]), (1, PASS_SCORE))
        with self.assertRaises(translation_db.TranslationRejected):
            translation_db.save_to_db("ordinary term", "unknown", source="aws", db_path=self.db_path)
        self.assertIsNone(translation_db.get_from_db("ordinary term", db_path=self.db_path))

    def test_logs_keep_pass_fail_reason_and_limit_to_latest(self):
        translation_db.log_translation("สวัสดี", "Hello", "Hello", "pass:pass", db_path=self.db_path)
        translation_db.log_translation("ตัวเลข 123", "ตัวเลข 123", "ตัวเลข 123", "fail:unchanged", db_path=self.db_path)
        rows = translation_db.get_recent_logs(1, db_path=self.db_path)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["status"], "fail:unchanged")


class TranslationFlowTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temp_dir.name) / "translation_cache.db"
        self.translation_data_dir = Path(self.temp_dir.name) / "data" / "translation"
        self.db_patch = mock.patch.object(translation_db, "default_db_path", return_value=str(self.db_path))
        self.data_patch = mock.patch.object(translation_store, "DATA_DIR", self.translation_data_dir)
        self.index_patch = mock.patch.object(
            translation_store, "INDEX_PATH", self.translation_data_dir / "index.json"
        )
        self.log_dir = Path(self.temp_dir.name) / "logs"
        self.archive_dir = self.log_dir / "archive"
        self.log_dir_patch = mock.patch.object(log_filter, "LOG_DIR", self.log_dir)
        self.store_log_dir_patch = mock.patch.object(translation_store, "LOG_DIR", self.log_dir)
        self.archive_dir_patch = mock.patch.object(log_filter, "ARCHIVE_DIR", self.archive_dir)
        self.db_patch.start()
        self.data_patch.start()
        self.index_patch.start()
        self.log_dir_patch.start()
        self.store_log_dir_patch.start()
        self.archive_dir_patch.start()

    def tearDown(self):
        self.archive_dir_patch.stop()
        self.store_log_dir_patch.stop()
        self.log_dir_patch.stop()
        self.index_patch.stop()
        self.data_patch.stop()
        self.db_patch.stop()
        self.temp_dir.cleanup()

    def test_daily_log_default_date_and_old_date_check_use_utc(self):
        with mock.patch.object(time_utils, "get_log_date", return_value="2026-12-21"):
            path = translation_store.append_log("สวัสดี", "hello", "hello", "pass")
            self.assertEqual(path.name, "logs_2026-12-21.jsonl")
            self.assertEqual(log_filter.read_daily_log()["date"], "2026-12-21")
            with self.assertRaisesRegex(translation_store.TranslationStoreError, "old_log_date_rejected"):
                translation_store.append_log(
                    "เก่า", "old", "old", "pass", date="2026-12-20"
                )

    def test_aware_created_at_is_assigned_to_its_utc_log_day(self):
        with mock.patch.object(time_utils, "get_log_date", return_value="2026-12-20"):
            path = log_filter.append_raw_log(
                "สวัสดี", "hello", "hello", "pass",
                created_at="2026-12-21T00:30:00+07:00",
            )
        self.assertEqual(path.name, "logs_2026-12-20.jsonl")
        row = json.loads(path.read_text(encoding="utf-8").splitlines()[0])
        self.assertEqual(row["log_date_utc"].split("T", 1)[0], "2026-12-20")
        self.assertEqual(set(row), set(translation_store.LOG_V2_FIELDS))

    def test_cache_hit_is_used_before_aws_and_marks_offline(self):
        translation_store.save("สวัสดีครับ", "Hello", "general", "manual", 100)
        with (
            mock.patch.object(aws_translator, "_read_settings") as read_settings,
            mock.patch.object(aws_translator, "_make_client") as make_client,
        ):
            result = aws_translator.th_to_en("สวัสดีครับ", translator="aws")
        self.assertEqual(result["text"], "Hello")
        self.assertTrue(result["cache_hit"])
        self.assertIn("ออฟไลน์", result["warning"])
        read_settings.assert_not_called()
        make_client.assert_not_called()

    def test_reverse_cache_hit_is_used_before_aws(self):
        translation_store.save("สวัสดีครับ", "Hello there", "general", "manual", 100, dir="en2th")
        with (
            mock.patch.object(aws_translator, "_read_settings") as read_settings,
            mock.patch.object(aws_translator, "_make_client") as make_client,
        ):
            result = aws_translator.en_to_th("  hello   THERE ", translator="aws")
        self.assertEqual(result["text"], "สวัสดีครับ")
        self.assertTrue(result["cache_hit"])
        self.assertEqual(result["source"], "manual")
        read_settings.assert_not_called()
        make_client.assert_not_called()

    def test_topic_pairs_are_isolated_and_exact_pairs_upsert_without_duplicate_lines(self):
        translation_store.save("กล่อง", "box", "general", "manual", 100)
        translation_store.save("กล่อง", "ECU", "tech_pcx160", "manual", 100)
        translation_store.save("ตัดรอบ", "cut round", "general", "manual", 100)
        translation_store.save("ตัดรอบ", "rev limiter", "tech", "manual", 100)

        index_before = translation_store.load_index()
        self.assertEqual(set(index_before["กล่อง"]), {"general", "tech_pcx160"})
        self.assertEqual(set(index_before["ตัดรอบ"]), {"general", "tech"})
        self.assertEqual(translation_store.get("กล่อง", topic="general")["en"], "box")
        self.assertEqual(translation_store.get("กล่อง", topic="tech_pcx160")["en"], "ECU")
        self.assertEqual(translation_store.get("ตัดรอบ", topic="general")["en"], "cut round")
        self.assertEqual(translation_store.get("ตัดรอบ", topic="tech")["en"], "rev limiter")
        self.assertIsNone(translation_store.get_by_english("rev limiter", topic="tech_pcx160"))
        self.assertIsNone(translation_store.get_by_english("cut round", topic="general"))

        tech_path = self.translation_data_dir / index_before["กล่อง"]["tech_pcx160"]
        original_line_count = len(tech_path.read_text(encoding="utf-8").splitlines())
        translation_store.save("กล่อง", "ECU", "tech_pcx160", "manual", 100)
        updated_lines = tech_path.read_text(encoding="utf-8").splitlines()
        self.assertEqual(len(updated_lines), original_line_count)
        self.assertEqual(sum(json.loads(line)["th"] == "กล่อง" for line in updated_lines), 1)
        self.assertEqual(translation_store.get("กล่อง", topic="tech_pcx160")["en"], "ECU")
        self.assertEqual(translation_store.get("กล่อง", topic="general")["en"], "box")

        fallback = translation_store.get("กล่อง", topic="slang_thai")
        self.assertEqual(fallback["warning"], "ใช้ความหมายจาก topic อื่นแทน")
        self.assertTrue(fallback["topic_fallback"])
        cached = aws_translator.th_to_en("กล่อง", translator="offline", topic="slang_thai")
        self.assertEqual(cached["text"], "box")
        self.assertIn("ใช้ความหมายจาก topic อื่นแทน", cached["warning"])
        self.assertEqual(translation_store.get_stats()["translation_count"], 4)

    def test_arbitrary_topics_terms_and_generated_pivots_are_supported(self):
        topic = "  HVAC / Race Parts & More  "
        topic_key = "hvac / race parts & more"
        first_term = "ชิ้นส่วนอากาศใหม่"
        second_term = "ระบบเบรกไฟฟ้า"
        passed, reason, fixed = filter_translation(
            first_term,
            "new air component",
            topic=topic,
        )
        self.assertTrue(passed)
        self.assertEqual(reason, "pass")
        self.assertEqual(fixed, "new air component")

        generated_before_save = translation_store.pivot_for_term(first_term, topic, fixed)
        first = translation_store.save(first_term, fixed, topic, "aws", 80)
        second = translation_store.save(second_term, "electronic braking system", topic, "manual", 100)
        reverse = translation_store.save(
            first_term,
            fixed,
            topic,
            "manual",
            100,
            dir="en2th",
        )
        duplicate = translation_store.save(first_term, fixed, topic, "manual", 100)

        self.assertEqual(first["topic"], topic_key)
        self.assertEqual(first["pivot"], generated_before_save)
        self.assertEqual(first["pivot"], reverse["pivot"])
        self.assertEqual(first["pivot"], duplicate["pivot"])
        self.assertNotEqual(first["pivot"], second["pivot"])
        self.assertEqual(translation_store.get(first_term, topic_key)["pivot"], first["pivot"])
        self.assertEqual(translation_store.pivot_for_term(second_term, topic_key), second["pivot"])
        self.assertIn(topic_key, translation_store.load_index()[first_term])
        self.assertTrue(translation_store.load_index()[first_term][topic_key].endswith(".v2.jsonl"))
        self.assertRegex(first["pivot"], r"^[A-Z][A-Z0-9]*(?:_[A-Z0-9]+)*$")

        # Reserved index prefixes are escaped, so these are still normal topic labels.
        reserved_topic = "en2th::topic64::my custom topic"
        reserved = translation_store.save("คำศัพท์ใหม่", "new vocabulary", reserved_topic, "manual", 100)
        self.assertEqual(reserved["topic"], reserved_topic)
        self.assertTrue(any(
            key.startswith("topic64::")
            for key in translation_store.load_index()["คำศัพท์ใหม่"]
        ))
        self.assertEqual(
            translation_store.get("คำศัพท์ใหม่", reserved_topic)["pivot"],
            reserved["pivot"],
        )

    def test_pivot_hash_collisions_are_resolved_without_duplicate_ids(self):
        topic = "collision test"
        with mock.patch.object(translation_store, "generate_pivot", return_value="MEANING"):
            first = translation_store.save("term alpha", "meaning alpha", topic, "manual", 100)
            second = translation_store.save("term beta", "meaning beta", topic, "manual", 100)
            duplicate = translation_store.save("term beta", "meaning beta", topic, "manual", 100)

        self.assertEqual(first["pivot"], "MEANING")
        self.assertTrue(second["pivot"].startswith("MEANING_"))
        self.assertEqual(duplicate["pivot"], second["pivot"])
        self.assertNotEqual(first["pivot"], second["pivot"])

    def test_bidirectional_cache_sets_are_separate_and_scores_are_derived(self):
        translation_store.save("สวัสดีครับ", "Hello", "general", "manual", 100)
        thai_to_english = translation_store.get("สวัสดีครับ", "general", "th2en")
        self.assertEqual(thai_to_english["dir"], "th2en")
        self.assertEqual(thai_to_english["score"], round(thai_to_english["ok"] / thai_to_english["use"] * 100))
        self.assertIsNone(translation_store.get("สวัสดีครับ", "general", "en2th"))
        self.assertIsNone(translation_store.get_by_english("Hello", "general"))

        translation_store.save("สวัสดีครับ", "Hello", "general", "manual", 100, dir="en2th")
        nested_index = translation_store.load_index()["สวัสดีครับ"]
        self.assertIn("general", nested_index)
        self.assertIn("en2th::general", nested_index)
        self.assertEqual(nested_index["general"], nested_index["en2th::general"])

        reverse = translation_store.get_by_english(" hello ", "general")
        self.assertEqual(reverse["th"], "สวัสดีครับ")
        self.assertEqual(reverse["dir"], "en2th")
        self.assertEqual(reverse["score"], round(reverse["ok"] / reverse["use"] * 100))
        self.assertEqual(
            translation_store.get("สวัสดีครับ", "general", "th2en")["dir"],
            "th2en",
        )

        raw_index = json.loads(translation_store.INDEX_PATH.read_text(encoding="utf-8"))
        self.assertTrue(all(isinstance(value, dict) for value in raw_index.values()))
        shard_rows = [
            json.loads(line)
            for line in (self.translation_data_dir / nested_index["general"]).read_text(encoding="utf-8").splitlines()
        ]
        self.assertTrue(all(set(row) == set(translation_store.CACHE_V2_FIELDS) for row in shard_rows))
        self.assertTrue(all(row["teach_th"] and row["teach_en"] and row["read_easy"] for row in shard_rows))
        self.assertEqual({row["dir"] for row in shard_rows}, {"th2en", "en2th"})
        for row in shard_rows:
            self.assertEqual(row["score"], round(row["ok"] / row["use"] * 100))

    def test_get_all_topics_includes_unapproved_alias_without_mutating_any_file(self):
        slang_path = self.translation_data_dir / "slang" / "slang_thai.jsonl"
        alias_path = self.translation_data_dir / "tech" / "tech_pcx160.jsonl"
        slang_path.parent.mkdir(parents=True, exist_ok=True)
        alias_path.parent.mkdir(parents=True, exist_ok=True)
        slang_row = {
            "th": "555", "en": "lol", "topic": "slang_thai", "dir": "th2en",
            "src": "manual", "approved": True, "use": 1, "ok": 1, "fail": 0, "score": 100,
        }
        alias_row = {
            "th": "555", "en": "ดูที่ slang", "topic": "tech_pcx160", "dir": "th2en",
            "src": "alias", "approved": False, "use": 1, "ok": 0, "fail": 1,
            "score": 0, "alias_to": "slang/slang_thai.jsonl",
        }
        slang_path.write_text(json.dumps(slang_row, ensure_ascii=False) + "\n", encoding="utf-8")
        alias_path.write_text(json.dumps(alias_row, ensure_ascii=False) + "\n", encoding="utf-8")
        translation_store.INDEX_PATH.parent.mkdir(parents=True, exist_ok=True)
        translation_store.INDEX_PATH.write_text(json.dumps({
            "555": {"slang_thai": "slang/slang_thai.jsonl"},
        }, ensure_ascii=False), encoding="utf-8")
        before = {
            slang_path: slang_path.read_bytes(),
            alias_path: alias_path.read_bytes(),
            translation_store.INDEX_PATH: translation_store.INDEX_PATH.read_bytes(),
        }

        topics = translation_store.get_all_topics("555")
        by_topic = {row["topic"]: row for row in topics}
        self.assertEqual(by_topic["slang_thai"]["en"], "lol")
        self.assertTrue(by_topic["slang_thai"]["approved"])
        self.assertEqual(by_topic["slang_thai"]["score"], 100)
        self.assertEqual(by_topic["tech_pcx160"]["en"], "ดูที่ slang")
        self.assertFalse(by_topic["tech_pcx160"]["approved"])
        self.assertEqual(by_topic["tech_pcx160"]["score"], 0)
        self.assertTrue({"use", "ok", "fail", "dir"} <= by_topic["tech_pcx160"].keys())
        self.assertEqual({path: path.read_bytes() for path in before}, before)

    def test_topic_migration_indexes_v1_without_modifying_read_only_cache_files(self):
        topic = "New / Topic & Terms"
        topic_key = "new / topic & terms"
        relative_path = "tech/tech_pcx160.jsonl"
        topic_path = self.translation_data_dir / relative_path
        topic_path.parent.mkdir(parents=True, exist_ok=True)
        original_rows = [
            {
                "th": "term one", "en": "meaning one", "topic": topic,
                "dir": "th2en", "src": "manual", "approved": True,
                "use": 1, "ok": 1, "fail": 0, "score": 100,
            },
            {
                "th": "term two", "en": "meaning two", "topic": topic,
                "dir": "th2en", "src": "manual", "approved": True,
                "use": 1, "ok": 1, "fail": 0, "score": 100,
            },
            {
                "th": "term one", "en": "meaning one reverse", "topic": topic,
                "dir": "en2th", "src": "manual", "approved": True,
                "use": 1, "ok": 1, "fail": 0, "score": 100,
            },
        ]
        topic_path.write_text(
            "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in original_rows),
            encoding="utf-8",
        )
        original_cache = topic_path.read_bytes()
        index_path = self.translation_data_dir / "index.json"
        index_path.write_text(json.dumps({"term one": relative_path}), encoding="utf-8")

        migration = translation_store.migrate_topics()
        self.assertEqual(migration["records_updated"], 0)
        self.assertEqual(migration["files_updated"], 0)
        self.assertEqual(migration["index_pairs"], 3)
        self.assertTrue(migration["index_updated"])
        self.assertEqual(
            translation_store.load_index()["term one"],
            {
                topic_key: relative_path,
                f"en2th::{topic_key}": relative_path,
            },
        )
        self.assertEqual(translation_store.load_index()["term two"][topic_key], relative_path)
        self.assertEqual(topic_path.read_bytes(), original_cache)
        self.assertEqual(translation_store.get("term one", topic_key)["pivot"],
                         translation_store.get("term one", topic_key, dir="en2th")["pivot"])
        self.assertEqual(translation_store.migrate_topics()["records_updated"], 0)
        self.assertEqual(topic_path.read_bytes(), original_cache)

    def test_aws_reverse_translation_is_filtered_logged_and_saved_as_canonical_pair(self):
        client = FakeClient("ตัดรอบเครื่องยนต์")
        with (
            mock.patch.object(aws_translator, "_read_settings", return_value=("ap-southeast-1", "fixture", "fixture")),
            mock.patch.object(aws_translator, "_make_client", return_value=client),
        ):
            result = aws_translator.en_to_th("cut round engine", translator="aws")

        self.assertEqual(result["text"], "ตัดรอบเครื่องยนต์")
        self.assertTrue(result["approved"])
        self.assertEqual(result["filter_reason"], "pass")
        self.assertEqual(client.calls[0]["SourceLanguageCode"], "en")
        self.assertEqual(client.calls[0]["TargetLanguageCode"], "th")
        self.assertEqual(translation_store.get_by_english("cut round engine")["th"], "ตัดรอบเครื่องยนต์")
        raw_path = self.log_dir / f"logs_{dt.date.fromisoformat(time_utils.get_log_date()).isoformat()}.jsonl"
        row = json.loads(raw_path.read_text(encoding="utf-8").splitlines()[0])
        self.assertEqual(set(row), set(translation_store.LOG_V2_FIELDS))
        self.assertEqual(row["dir"], "en2th")
        self.assertEqual(row["status"], "pass")
        self.assertEqual(row["en_raw_from_aws"], "cut round engine")
        self.assertEqual(row["en_final"], "cut round engine")
        original_raw = raw_path.read_bytes()
        filtered = log_filter.filter_daily_log(dt.date.fromisoformat(time_utils.get_log_date()), emit=False)
        self.assertEqual((filtered["moved_pass"], filtered["moved_fail"]), (1, 0))
        self.assertEqual(raw_path.read_bytes(), original_raw)
        self.assertEqual(
            translation_store.load_index()["ตัดรอบเครื่องยนต์"]["en2th::general"],
            "general.v2.jsonl",
        )

    def test_reverse_filter_failure_is_logged_but_never_approved_or_recovered(self):
        client = FakeClient("Hello again")
        with (
            mock.patch.object(aws_translator, "_read_settings", return_value=("ap-southeast-1", "fixture", "fixture")),
            mock.patch.object(aws_translator, "_make_client", return_value=client),
        ):
            result = aws_translator.en_to_th("Good morning", translator="aws")
        self.assertEqual(result["reason"], "filter_rejected")
        self.assertEqual(result["filter_reason"], "invalid_target_language")
        self.assertIsNone(translation_store.get_by_english("Good morning"))
        raw_path = self.log_dir / f"logs_{dt.date.fromisoformat(time_utils.get_log_date()).isoformat()}.jsonl"
        raw_original = raw_path.read_bytes()
        filtered = log_filter.filter_daily_log(dt.date.fromisoformat(time_utils.get_log_date()), emit=False)
        self.assertEqual((filtered["moved_pass"], filtered["moved_fail"]), (0, 1))
        self.assertEqual(raw_path.read_bytes(), raw_original)
        self.assertIsNone(translation_store.get_by_english("Good morning"))

    def test_aws_pass_is_filtered_logged_and_saved_with_score_80(self):
        client = FakeClient("cut round engine limiter")
        with (
            mock.patch.object(aws_translator, "_read_settings", return_value=("ap-southeast-1", "fixture", "fixture")),
            mock.patch.object(aws_translator, "_make_client", return_value=client),
        ):
            result = aws_translator.th_to_en("ตัดรอบเครื่องยนต์", translator="aws")
        self.assertEqual(result["text"], "cut round engine limiter")
        self.assertTrue(result["approved"])
        self.assertEqual(result["score"], 80)
        self.assertEqual(client.calls[0]["SourceLanguageCode"], "th")
        saved = translation_store.get("ตัดรอบเครื่องยนต์")
        self.assertEqual(result["pivot"], saved["pivot"])
        self.assertEqual(saved["src"], "aws")
        self.assertEqual(saved["score"], round(saved["ok"] / saved["use"] * 100))
        self.assertEqual(
            translation_store.load_index()["ตัดรอบเครื่องยนต์"]["general"],
            "general.v2.jsonl",
        )
        raw_path = self.log_dir / f"logs_{dt.date.fromisoformat(time_utils.get_log_date()).isoformat()}.jsonl"
        raw_row = json.loads(raw_path.read_text(encoding="utf-8").splitlines()[0])
        self.assertEqual(set(raw_row), set(translation_store.LOG_V2_FIELDS))
        self.assertEqual(raw_row["log_date_utc"].split("T", 1)[0], time_utils.get_log_date())
        self.assertEqual(raw_row["status"], "pass")
        self.assertEqual(raw_row["reason"], "pass")
        logs = translation_db.get_recent_logs()
        self.assertEqual(len(logs), 1)
        self.assertTrue(logs[0]["status"].startswith("pass:"))

    def test_aws_translation_saves_a_new_explicit_topic_without_registration(self):
        client = FakeClient("an all-new replacement part")
        topic = "Vintage / electrical custom"
        topic_key = "vintage / electrical custom"
        with (
            mock.patch.object(aws_translator, "_read_settings", return_value=("ap-southeast-1", "fixture", "fixture")),
            mock.patch.object(aws_translator, "_make_client", return_value=client),
        ):
            result = aws_translator.th_to_en(
                "อะไหล่ไฟฟ้ารุ่นใหม่",
                translator="aws",
                topic=topic,
            )

        saved = translation_store.get("อะไหล่ไฟฟ้ารุ่นใหม่", topic_key)
        self.assertTrue(result["approved"])
        self.assertEqual(result["topic"], topic_key)
        self.assertEqual(result["pivot"], saved["pivot"])
        self.assertRegex(saved["pivot"], r"^[A-Z][A-Z0-9]*(?:_[A-Z0-9]+)*$")
        self.assertTrue(translation_store.load_index()["อะไหล่ไฟฟ้ารุ่นใหม่"][topic_key].endswith(".v2.jsonl"))

    def test_three_aws_translation_attempts_write_today_only_pass_and_fail_rows(self):
        class SequenceClient:
            def __init__(self):
                self.outputs = iter(("Hello", "untranslated", "cut round engine limiter"))

            def translate_text(self, **kwargs):
                return {"TranslatedText": next(self.outputs)}

        client = SequenceClient()
        with (
            mock.patch.object(aws_translator, "_read_settings", return_value=("ap-southeast-1", "fixture", "fixture")),
            mock.patch.object(aws_translator, "_make_client", return_value=client),
        ):
            results = [
                aws_translator.th_to_en(text, translator="aws")
                for text in ("สวัสดีครับ", "คำที่แปลไม่ได้", "ตัดรอบเครื่องยนต์")
            ]

        self.assertTrue(results[0]["approved"])
        self.assertFalse(results[1]["approved"])
        self.assertTrue(results[2]["approved"])
        log_files = sorted(self.log_dir.glob("logs_*.jsonl"))
        self.assertEqual([path.name for path in log_files], [f"logs_{dt.date.fromisoformat(time_utils.get_log_date()).isoformat()}.jsonl"])
        rows = [json.loads(line) for line in log_files[0].read_text(encoding="utf-8").splitlines()]
        self.assertEqual(len(rows), 3)
        self.assertEqual([row["status"] for row in rows], ["pass", "fail", "pass"])
        self.assertEqual(rows[1]["reason"], "untranslated")
        self.assertEqual(rows[2]["en_raw_from_aws"], "cut round engine limiter")
        self.assertEqual(rows[2]["en_final"], "cut round engine limiter")
        for row in rows:
            self.assertEqual(set(row), set(translation_store.LOG_V2_FIELDS))
            self.assertEqual(row["log_date_utc"].split("T", 1)[0], time_utils.get_log_date())

    def test_aws_provider_failure_is_recorded_as_a_daily_fail_row(self):
        class BrokenClient:
            def translate_text(self, **kwargs):
                raise RuntimeError("fixture failure")

        with (
            mock.patch.object(aws_translator, "_read_settings", return_value=("ap-southeast-1", "fixture", "fixture")),
            mock.patch.object(aws_translator, "_make_client", return_value=BrokenClient()),
        ):
            result = aws_translator.th_to_en("สวัสดีครับ", translator="aws")

        self.assertFalse(result["translated"])
        raw_path = self.log_dir / f"logs_{dt.date.fromisoformat(time_utils.get_log_date()).isoformat()}.jsonl"
        row = json.loads(raw_path.read_text(encoding="utf-8").splitlines()[0])
        self.assertEqual(row["status"], "fail")
        self.assertEqual(row["reason"], "aws_unavailable")
        self.assertEqual(row["en_raw_from_aws"], "")
        self.assertEqual(row["en_final"], "สวัสดีครับ")

    def test_aws_filter_rejects_placeholder_and_does_not_save(self):
        client = FakeClient("unknown")
        with (
            mock.patch.object(aws_translator, "_read_settings", return_value=("ap-southeast-1", "fixture", "fixture")),
            mock.patch.object(aws_translator, "_make_client", return_value=client),
        ):
            result = aws_translator.th_to_en("สวัสดี", translator="aws")
        self.assertEqual(result["text"], "unknown")
        self.assertEqual(result["reason"], "filter_rejected")
        self.assertEqual(result["filter_reason"], "untranslated")
        self.assertFalse(result["approved"])
        self.assertIsNone(translation_store.get("สวัสดี"))
        logs = translation_db.get_recent_logs()
        self.assertEqual(len(logs), 1)
        self.assertTrue(logs[0]["status"].startswith("fail:untranslated"))

    def test_missing_credentials_does_not_use_environment_keys_and_says_offline(self):
        env_path = self.db_path.parent / ".env"
        env_path.write_text("AWS_REGION=ap-southeast-1\nAWS_ACCESS_KEY_ID=\nAWS_SECRET_ACCESS_KEY=\n", encoding="utf-8")
        with (
            mock.patch.object(aws_translator, "_DEFAULT_ENV_PATH", env_path),
            mock.patch.object(aws_translator, "_load_user_settings"),
            mock.patch.dict(os.environ, {
                "AWS_ACCESS_KEY_ID": "environment-only-fixture",
                "AWS_SECRET_ACCESS_KEY": "environment-only-fixture",
            }),
            mock.patch.object(aws_translator, "_make_client") as make_client,
        ):
            result = aws_translator.th_to_en("สวัสดีครับ", translator="aws")
        self.assertEqual(result["reason"], "missing_credentials")
        self.assertIn("ออฟไลน์", result["warning"])
        make_client.assert_not_called()

    def test_named_translate_cli_keeps_topic_specific_meanings_separate(self):
        output = io.StringIO()
        for topic, meaning in (("general", "box"), ("tech_pcx160", "ECU")):
            with contextlib.redirect_stdout(output):
                exit_code = aws_translator.main([
                    "translate-fix", "--topic", topic, "--th", "กล่อง", "--en", meaning,
                ])
            self.assertEqual(exit_code, 0)
        self.assertEqual(translation_store.get("กล่อง", topic="general")["en"], "box")
        self.assertEqual(translation_store.get("กล่อง", topic="tech_pcx160")["en"], "ECU")

        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            exit_code = aws_translator.main([
                "translate", "--th", "กล่อง", "--to", "en",
                "--topic", "tech_pcx160", "--translator", "offline",
            ])
        self.assertEqual(exit_code, 0)
        self.assertIn("ECU", output.getvalue())

        fallback_stderr = io.StringIO()
        output = io.StringIO()
        with (
            contextlib.redirect_stdout(output),
            contextlib.redirect_stderr(fallback_stderr),
        ):
            exit_code = aws_translator.main([
                "translate", "--th", "กล่อง", "--to", "en",
                "--topic", "slang_thai", "--translator", "offline",
            ])
        self.assertEqual(exit_code, 0)
        self.assertIn("box", output.getvalue())
        self.assertIn("ใช้ความหมายจาก topic อื่นแทน", fallback_stderr.getvalue())

    def test_named_translate_cli_runs_cache_filter_and_daily_log_pipeline(self):
        client = FakeClient("Hello there")
        stdout = io.StringIO()
        with (
            mock.patch.object(main.session_startup, "on_session_start"),
            mock.patch.object(aws_translator, "_read_settings", return_value=("ap-southeast-1", "fixture", "fixture")),
            mock.patch.object(aws_translator, "_make_client", return_value=client),
            contextlib.redirect_stdout(stdout),
        ):
            exit_code = main.main(["translate", "สวัสดีครับ"])
        self.assertEqual(exit_code, 0)
        self.assertIn("Hello there", stdout.getvalue())
        self.assertTrue(translation_store.get("สวัสดีครับ")["ok"])
        raw_path = self.log_dir / f"logs_{dt.date.fromisoformat(time_utils.get_log_date()).isoformat()}.jsonl"
        row = json.loads(raw_path.read_text(encoding="utf-8").splitlines()[0])
        self.assertEqual((row["status"], row["reason"]), ("pass", "pass"))

    def test_cli_reads_raw_log_for_selected_date_without_modifying_it(self):
        day = dt.date.fromisoformat(time_utils.get_log_date()) - dt.timedelta(days=1)
        raw_path = self.log_dir / f"logs_{day.isoformat()}.jsonl"
        raw_path.parent.mkdir(parents=True, exist_ok=True)
        raw_line = json.dumps({
            "date": day.isoformat(),
            "th": "สวัสดีครับ",
            "en_raw": "Hello",
            "en_final": "Hello",
            "status": "pass",
            "reason": "pass",
        }, ensure_ascii=False) + "\n"
        raw_path.write_text(raw_line, encoding="utf-8")
        original = raw_path.read_bytes()
        stdout = io.StringIO()
        with contextlib.redirect_stdout(stdout):
            exit_code = aws_translator.main(["translate-logs", "--date", day.isoformat()])
        self.assertEqual(exit_code, 0)
        self.assertIn("Raw LOG", stdout.getvalue())
        self.assertIn(f"LOG วันที่ {day.isoformat()} (UTC)", stdout.getvalue())
        self.assertIn("เวลาเครื่อง", stdout.getvalue())
        self.assertIn("Bangkok", stdout.getvalue())
        self.assertIn("สวัสดีครับ", stdout.getvalue())
        self.assertEqual(raw_path.read_bytes(), original)

    def test_cli_filters_date_into_topic_shard_and_keeps_raw_log(self):
        day = dt.date.fromisoformat(time_utils.get_log_date()) - dt.timedelta(days=1)
        raw_path = self.log_dir / f"logs_{day.isoformat()}.jsonl"
        raw_path.parent.mkdir(parents=True, exist_ok=True)
        raw_path.write_text(json.dumps({
            "date": day.isoformat(),
            "th": "Honda Click เปลี่ยนชุด",
            "en_raw": "replace the belt",
            "topic": "tech_honda",
            "en_final": "replace the belt",
            "status": "pass",
            "reason": "pass",
        }, ensure_ascii=False) + "\n", encoding="utf-8")
        original = raw_path.read_bytes()
        stdout = io.StringIO()
        with contextlib.redirect_stdout(stdout):
            exit_code = aws_translator.main(["translate-filter", "--date", day.isoformat()])
        self.assertEqual(exit_code, 0)
        self.assertIn("pass 1, fail 0", stdout.getvalue())
        self.assertEqual(
            translation_store.load_index()["Honda Click เปลี่ยนชุด"]["tech_honda"],
            "tech_honda.v2.jsonl",
        )
        self.assertEqual(raw_path.read_bytes(), original)

    def test_stats_reports_per_file_count_and_near_full_threshold(self):
        shard = self.translation_data_dir / "tech" / "tech_honda.jsonl"
        shard.parent.mkdir(parents=True, exist_ok=True)
        shard.write_text("{}\n" * 900, encoding="utf-8")
        stdout = aws_translator.format_translation_stats()
        self.assertIn("tech/tech_honda.jsonl: 900/1000", stdout)
        self.assertIn("LOG วันที่", stdout)
        self.assertIn("(UTC)", stdout)
        self.assertIn("Bangkok", stdout)
        self.assertIn("เวลาเครื่อง", stdout)
        self.assertIn("ใกล้เต็ม", stdout)

    def test_named_cli_manual_fix_logs_stats_and_main_routing(self):
        stdout = io.StringIO()
        with (
            contextlib.redirect_stdout(stdout),
            mock.patch.object(main.session_startup, "on_session_start", return_value={}),
        ):
            exit_code = main.main(["translate-fix", "สวัสดี", "Hello"])
        self.assertEqual(exit_code, 0)
        self.assertIn("source=manual", stdout.getvalue())
        self.assertEqual(translation_store.get("สวัสดี")["en"], "Hello")

        stdout = io.StringIO()
        with (
            contextlib.redirect_stdout(stdout),
            mock.patch.object(main.session_startup, "on_session_start", return_value={}),
        ):
            exit_code = main.main(["translate-stats"])
        self.assertEqual(exit_code, 0)
        self.assertIn("จำนวนครั้งที่ประหยัดการเรียก AWS", stdout.getvalue())

        stdout = io.StringIO()
        with (
            contextlib.redirect_stdout(stdout),
            mock.patch.object(main.session_startup, "on_session_start", return_value={}),
        ):
            exit_code = main.main(["translate-logs"])
        self.assertEqual(exit_code, 0)
        self.assertIn("ยังไม่มี translation logs", stdout.getvalue())
        self.assertIn("LOG วันที่", stdout.getvalue())
        self.assertIn("Bangkok", stdout.getvalue())

    def test_interactive_router_wires_translation_commands(self):
        app = main.App({}, osiris_context=None, online_research=False,
                       online_google_search=False, online_public_ai=False, online_motozmo=False)
        reply, should_exit = app.handle("/translate-fix สวัสดี = Hello")
        self.assertFalse(should_exit)
        self.assertIn("score=100", reply)
        reply, _ = app.handle("/translate-stats")
        self.assertIn("คำแปลที่อนุมัติใน DB: 1", reply)
        self.assertIn("Bangkok", reply)

        reply, _ = app.handle('/translate-fix --topic tech_pcx160 กล่อง = ECU')
        self.assertIn("topic=tech_pcx160", reply)
        reply, _ = app.handle('/translate-fix --topic general กล่อง = box')
        self.assertIn("topic=general", reply)
        tech_reply, _ = app.handle('/translate --topic tech_pcx160 กล่อง')
        general_reply, _ = app.handle('/translate --topic general กล่อง')
        self.assertIn("คำแปล: ECU", tech_reply)
        self.assertIn("คำแปล: box", general_reply)
        fallback_reply, _ = app.handle('/translate --topic slang_thai กล่อง')
        self.assertIn("ใช้ความหมายจาก topic อื่นแทน", fallback_reply)

        reply, _ = app.handle("/session-start")
        self.assertIn("LOG วันที่", reply)
        self.assertIn("Bangkok", reply)

        day = dt.date.fromisoformat(time_utils.get_log_date()) - dt.timedelta(days=1)
        raw_path = self.log_dir / f"logs_{day.isoformat()}.jsonl"
        raw_path.parent.mkdir(parents=True, exist_ok=True)
        raw_path.write_text(json.dumps({
            "date": day.isoformat(),
            "th": "สวัสดีครับ",
            "en_raw": "Hello there",
            "en_final": "Hello there",
            "status": "pass",
            "reason": "pass",
        }, ensure_ascii=False) + "\n", encoding="utf-8")
        reply, _ = app.handle(f"/translate-logs --date {day.isoformat()}")
        self.assertIn(f"LOG วันที่ {day.isoformat()} (UTC)", reply)
        self.assertIn("Bangkok", reply)
        reply, _ = app.handle(f"/translate-filter --date {day.isoformat()}")
        self.assertIn("pass 1, fail 0", reply)


if __name__ == "__main__":
    unittest.main()
