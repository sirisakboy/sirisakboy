from __future__ import annotations

import contextlib
import datetime as dt
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import main
from tools import log_filter, session_startup, time_utils, translation_store


class SessionStartupTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name)
        self.data_dir = self.root / "data" / "translation"
        self.log_dir = self.data_dir / "logs"
        self.archive_dir = self.log_dir / "archive"
        self.index_path = self.data_dir / "index.json"
        self.data_dir.mkdir(parents=True)
        self.log_dir.mkdir(parents=True)
        self.index_path.write_text("{}\n", encoding="utf-8")
        self.patches = [
            mock.patch.object(translation_store, "DATA_DIR", self.data_dir),
            mock.patch.object(translation_store, "INDEX_PATH", self.index_path),
            mock.patch.object(translation_store, "LOG_DIR", self.log_dir),
            mock.patch.object(log_filter, "LOG_DIR", self.log_dir),
            mock.patch.object(log_filter, "ARCHIVE_DIR", self.archive_dir),
        ]
        for patcher in self.patches:
            patcher.start()

    def tearDown(self):
        for patcher in reversed(self.patches):
            patcher.stop()
        self.temp_dir.cleanup()

    def _write_log(self, day: dt.date, rows: list[dict]) -> Path:
        path = self.log_dir / f"logs_{day.isoformat()}.jsonl"
        path.write_text(
            "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows),
            encoding="utf-8",
        )
        return path

    def test_startup_filters_ten_old_rows_and_keeps_raw_log(self):
        old_day = dt.date.fromisoformat(time_utils.get_log_date()) - dt.timedelta(days=1)
        rows = [
            {
                "th": f"PCX160 คำทดสอบ{i}",
                "en": f"translated sample {i}",
                "topic": "tech_pcx160",
                "src": "aws",
            }
            for i in range(10)
        ]
        raw_path = self._write_log(old_day, rows)
        original_raw = raw_path.read_bytes()

        output = io.StringIO()
        startup_results = []
        real_startup = session_startup.on_session_start

        def capture_startup(**kwargs):
            result = real_startup(**kwargs)
            startup_results.append(result)
            return result

        with (
            mock.patch.object(session_startup, "_SESSION_STARTED", False),
            mock.patch.object(session_startup, "on_session_start", side_effect=capture_startup) as startup,
            contextlib.redirect_stdout(output),
        ):
            exit_code = main.main(["translate-stats"])

        self.assertEqual(exit_code, 0)
        self.assertEqual(startup.call_args.args, ())
        self.assertEqual(startup.call_args.kwargs, {})
        self.assertIn("pass 10, fail 0", output.getvalue())
        self.assertIn("คง LOG วันเดิมไว้", output.getvalue())
        self.assertIn("ไฟล์ LOG ใน legacy archive: 0", output.getvalue())
        self.assertEqual(len(startup_results), 1)
        filtered = startup_results[0]["results"][0]
        self.assertEqual(filtered["log_dib"], 10)
        self.assertEqual(filtered["moved_pass"], 10)
        self.assertEqual(filtered["moved_fail"], 0)
        self.assertTrue(filtered["complete"])
        self.assertTrue(filtered["raw_retained"])
        self.assertEqual(raw_path.read_bytes(), original_raw)
        self.assertFalse((self.archive_dir / raw_path.name).exists())

        topic_file = self.data_dir / "tech_pcx160.v2.jsonl"
        topic_rows = [line for line in topic_file.read_text(encoding="utf-8").splitlines() if line]
        self.assertEqual(len(topic_rows), 10)

    def test_startup_uses_the_utc_log_day_for_old_file_cutoff(self):
        utc_today = dt.date(2030, 1, 2)
        old_day = utc_today - dt.timedelta(days=1)
        old_path = self._write_log(old_day, [
            {"th": "Honda Click เปลี่ยนชุด", "en": "replace the belt", "src": "aws"},
        ])
        current_path = self._write_log(utc_today, [
            {"th": "สวัสดี", "en": "hello", "src": "aws"},
        ])
        current_bytes = current_path.read_bytes()

        with (
            mock.patch.object(time_utils, "get_log_date", return_value=utc_today.isoformat()),
            mock.patch.object(session_startup, "_SESSION_STARTED", False),
        ):
            result = session_startup.on_session_start(force=True, emit=False)

        self.assertEqual(result["files_processed"], 1)
        self.assertEqual(result["results"][0]["date"], old_day.isoformat())
        self.assertTrue(old_path.is_file())
        self.assertEqual(current_path.read_bytes(), current_bytes)

    def test_raw_logs_create_arbitrary_topics_from_explicit_labels(self):
        day = dt.date.fromisoformat(time_utils.get_log_date()) - dt.timedelta(days=4)
        rows = [
            {
                "th": "PCX160 K1ZG ECU ตัดรอบกล่อง",
                "en": "rev limiter",
                "topic": "Bike maintenance / ecu",
            },
            {
                "th": "Honda Click เปลี่ยนชุด",
                "en": "replace the belt",
                "topic": "Honda aftermarket",
            },
            {
                "th": "ขำมาก 555",
                "en": "that is funny 555",
                "topic": "Thai jokes & memes",
            },
            {
                "th": "สวัสดีครับ",
                "en": "hello there",
                "topic": "Everyday greetings v2",
            },
        ]
        raw_path = self._write_log(day, rows)

        result = log_filter.filter_daily_log(day, emit=False)

        self.assertTrue(result["complete"])
        self.assertEqual((result["log_dib"], result["moved_pass"], result["moved_fail"]), (4, 4, 0))
        self.assertTrue(result["raw_retained"])
        self.assertTrue(raw_path.is_file())
        expected_topics = {
            "PCX160 K1ZG ECU ตัดรอบกล่อง": "bike maintenance / ecu",
            "Honda Click เปลี่ยนชุด": "honda aftermarket",
            "ขำมาก 555": "thai jokes & memes",
            "สวัสดีครับ": "everyday greetings v2",
        }
        self.assertEqual(result["topic_counts"], {
            topic: 1 for topic in expected_topics.values()
        })
        index = translation_store.load_index()
        for thai, topic in expected_topics.items():
            relative_path = index[thai][topic]
            self.assertTrue(relative_path.endswith(".v2.jsonl"))
            topic_file = self.data_dir / relative_path
            self.assertTrue(topic_file.is_file())
            self.assertEqual(len(topic_file.read_text(encoding="utf-8").splitlines()), 1)
            saved_row = json.loads(topic_file.read_text(encoding="utf-8").splitlines()[0])
            self.assertEqual(saved_row["topic"], topic)
            self.assertRegex(saved_row["pivot"], r"^[A-Z][A-Z0-9]*(?:_[A-Z0-9]+)*$")

    def test_append_log_rolls_full_day_to_next_date_without_editing_past_logs(self):
        today = dt.date.fromisoformat(time_utils.get_log_date())
        today_path = self.log_dir / f"logs_{today.isoformat()}.jsonl"
        yesterday_path = self.log_dir / f"logs_{(today - dt.timedelta(days=1)).isoformat()}.jsonl"
        full_day = "".join(
            json.dumps(
                {
                    "date": today.isoformat(),
                    "th": f"รายการ{i}",
                    "en_raw": "raw",
                    "en_final": "final",
                    "status": "pass",
                    "reason": "pass",
                },
                ensure_ascii=False,
            ) + "\n"
            for i in range(translation_store.MAX_DAILY_LOG_LINES)
        )
        today_path.write_text(full_day, encoding="utf-8")
        yesterday_path.write_text("old log stays unchanged\n", encoding="utf-8")
        yesterday_original = yesterday_path.read_bytes()
        today_original = today_path.read_bytes()

        destination = translation_store.append_log(
            "ทดสอบรอบถัดไป",
            "next-day raw",
            "next-day final",
            "pass",
            "pass",
        )

        next_day = today + dt.timedelta(days=1)
        self.assertEqual(destination.name, f"logs_{next_day.isoformat()}.jsonl")
        self.assertEqual(today_path.read_bytes(), today_original)
        self.assertEqual(yesterday_path.read_bytes(), yesterday_original)
        next_rows = [
            json.loads(line)
            for line in destination.read_text(encoding="utf-8").splitlines()
        ]
        self.assertEqual(len(next_rows), 1)
        self.assertEqual(next_rows[0]["log_date_utc"].split("T", 1)[0], next_day.isoformat())
        self.assertEqual(set(next_rows[0]), set(translation_store.LOG_V2_FIELDS))

    def test_filter_adds_explicit_topic_without_moving_existing_meaning(self):
        thai = "Honda PCX รอบเครื่อง"
        topic = "Motorbike / Honda idle"
        topic_key = "motorbike / honda idle"
        translation_store.save(thai, "engine idle", "general", "aws", 80, category="general")
        old_relative = translation_store.load_index()[thai]["general"]
        old_path = self.data_dir / old_relative
        self.assertTrue(old_relative.endswith(".v2.jsonl"))
        old_day = dt.date.fromisoformat(time_utils.get_log_date()) - dt.timedelta(days=2)
        raw_path = self._write_log(old_day, [{"th": thai, "en_raw": "engine idle", "topic": topic}])

        result = log_filter.filter_daily_log(old_day, emit=False)

        self.assertTrue(result["complete"])
        index = translation_store.load_index()[thai]
        self.assertEqual(index["general"], old_relative)
        self.assertTrue(index[topic_key].endswith(".v2.jsonl"))
        self.assertIn("engine idle", old_path.read_text(encoding="utf-8"))
        self.assertEqual(translation_store.get(thai, topic="general")["en"], "engine idle")
        self.assertEqual(translation_store.get(thai, topic=topic_key)["en"], "engine idle")
        self.assertTrue(translation_store.get(thai, topic="general")["pivot"])
        self.assertTrue(translation_store.get(thai, topic=topic_key)["pivot"])
        self.assertTrue(raw_path.is_file())

    def test_topic_file_rolls_over_at_one_thousand_lines(self):
        topic_file = self.data_dir / "tech_pcx160.v2.jsonl"
        rows = [
            translation_store._cache_v2_row(
                thai=f"old{i}",
                pivot=f"OLD_{i}",
                english=f"translation {i}",
                topic="tech_pcx160",
                direction="th2en",
                source="aws",
                score=80,
                use=1,
                ok=1,
                fail=0,
            )
            for i in range(translation_store.MAX_LINES_PER_FILE)
        ]
        topic_file.write_text(
            "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows),
            encoding="utf-8",
        )

        translation_store.save(
            "PCX160 fresh record",
            "new test output",
            "tech_pcx160",
            "aws",
            80,
            category="tech",
            topic_file="tech/tech_pcx160.jsonl",
        )

        continuation = self.data_dir / "tech_pcx160.v2_2.jsonl"
        self.assertEqual(len(topic_file.read_text(encoding="utf-8").splitlines()), 1000)
        self.assertEqual(len(continuation.read_text(encoding="utf-8").splitlines()), 1)
        self.assertEqual(
            translation_store.load_index()["PCX160 fresh record"]["tech_pcx160"],
            "tech_pcx160.v2_2.jsonl",
        )

    def test_filter_accepts_unregistered_topic_labels_from_raw_logs(self):
        day = dt.date.fromisoformat(time_utils.get_log_date()) - dt.timedelta(days=2)
        topic = "EV / vintage & custom"
        raw_path = self._write_log(day, [{
            "th": "อะไหล่รุ่นใหม่",
            "en": "new model replacement part",
            "topic": topic,
        }])

        result = log_filter.filter_daily_log(day, emit=False)

        topic_key = "ev / vintage & custom"
        self.assertTrue(result["complete"])
        self.assertEqual(result["topic_counts"], {topic_key: 1})
        self.assertTrue(translation_store.load_index()["อะไหล่รุ่นใหม่"][topic_key].endswith(".v2.jsonl"))
        saved = translation_store.get("อะไหล่รุ่นใหม่", topic_key)
        self.assertEqual(saved["topic"], topic_key)
        self.assertTrue(saved["approved"])
        self.assertRegex(saved["pivot"], r"^[A-Z][A-Z0-9]*(?:_[A-Z0-9]+)*$")
        self.assertTrue(raw_path.is_file())

    def test_filter_failures_are_counted_but_never_saved_as_approved_pairs(self):
        old_day = dt.date.fromisoformat(time_utils.get_log_date()) - dt.timedelta(days=2)
        rows = [
            {"th": "คำทดสอบผ่าน", "en": "a good translation", "category": "general"},
            {"th": "12345", "en": "unknown", "category": "general"},
        ]
        raw_path = self._write_log(old_day, rows)
        result = log_filter.filter_daily_log(old_day, emit=False)

        self.assertTrue(result["complete"])
        self.assertEqual((result["log_dib"], result["moved_pass"], result["moved_fail"]), (2, 1, 1))
        self.assertIsNotNone(translation_store.get("คำทดสอบผ่าน"))
        self.assertIsNone(translation_store.get("12345"))
        self.assertTrue(raw_path.is_file())
        self.assertFalse((self.archive_dir / raw_path.name).exists())

    def test_incomplete_move_keeps_raw_log_and_reports_do_not_delete(self):
        day = dt.date.fromisoformat(time_utils.get_log_date()) - dt.timedelta(days=3)
        raw_path = self._write_log(day, [{"th": "คำทดสอบ", "en": "good translation"}])
        output = io.StringIO()
        with (
            mock.patch.object(
                translation_store,
                "save",
                side_effect=translation_store.TranslationStoreError("store_unavailable"),
            ),
            contextlib.redirect_stdout(output),
        ):
            result = log_filter.filter_daily_log(day)
        self.assertFalse(result["complete"])
        self.assertTrue(raw_path.is_file())
        self.assertFalse((self.archive_dir / raw_path.name).exists())
        self.assertIn("คัดกรองไม่ครบ ห้ามลบ", output.getvalue())

    def test_startup_preserves_explicit_topics_instead_of_reclassifying_terms(self):
        topic = "Jokes / memes"
        translation_store.save("555", "lol", topic, "manual", 100)
        topic_key = "jokes / memes"
        relative_path = translation_store.load_index()["555"][topic_key]

        with mock.patch.object(session_startup, "_SESSION_STARTED", False):
            result = session_startup.on_session_start(force=True, emit=False)

        self.assertEqual(result["topic_reclassification"], {
            "checked": 0,
            "moved": 0,
            "aliases": 0,
            "errors": 0,
        })
        self.assertEqual(translation_store.load_index()["555"][topic_key], relative_path)
        self.assertEqual(translation_store.get("555", topic_key)["en"], "lol")
        self.assertRegex(translation_store.get("555", topic_key)["pivot"], r"^[A-Z][A-Z0-9]*(?:_[A-Z0-9]+)*$")
        rows = [
            json.loads(line)
            for line in (self.data_dir / relative_path).read_text(encoding="utf-8").splitlines()
        ]
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["topic"], topic_key)
        self.assertEqual(rows[0]["src"], "manual")
        self.assertNotIn("alias_to", rows[0])
        self.assertEqual(list(self.log_dir.glob("logs_*.jsonl")), [])

    def test_no_old_logs_message_and_never_deletes_legacy_archives(self):
        with mock.patch.object(session_startup, "_SESSION_STARTED", False):
            result = session_startup.on_session_start(force=True, emit=False)
        self.assertEqual(result["message"], "ไม่มี LOG เก่าค้าง เริ่มงานได้เลย")

        self.archive_dir.mkdir()
        old_archive = self.archive_dir / "logs_2026-01-01.jsonl"
        recent_archive = self.archive_dir / "logs_2026-01-02.jsonl"
        old_archive.write_text("old\n", encoding="utf-8")
        recent_archive.write_text("recent\n", encoding="utf-8")
        old_original = old_archive.read_bytes()
        recent_original = recent_archive.read_bytes()

        cleanup = session_startup.on_session_start(force=True, emit=False)
        self.assertEqual(cleanup["expired_archive_deleted_files"], 0)
        self.assertEqual(cleanup["expired_archive_deleted_bytes"], 0)
        self.assertEqual(old_archive.read_bytes(), old_original)
        self.assertEqual(recent_archive.read_bytes(), recent_original)

    def test_process_start_uploads_one_approved_cache_snapshot_after_local_maintenance(self):
        translation_store.save("คำทดสอบ", "test phrase", "general", "manual", 100)
        events = []

        def snapshot():
            events.append("dropbox")
            return {"status": "synced", "record_count": 1, "cache_file_count": 1}

        with (
            mock.patch.object(session_startup, "_SESSION_STARTED", False),
            mock.patch.object(
                translation_store,
                "migrate_topics",
                side_effect=lambda: (
                    events.append("migration"),
                    {"files_scanned": 0, "files_updated": 0, "records_updated": 0,
                     "index_pairs": 1, "index_updated": False},
                )[1],
            ),
            mock.patch.object(
                session_startup.dropbox_sync,
                "sync_cache_snapshot",
                side_effect=snapshot,
            ) as cloud_sync,
        ):
            result = session_startup.on_session_start(force=True, emit=False)

        self.assertEqual(events, ["migration", "dropbox"])
        cloud_sync.assert_called_once_with()
        self.assertEqual(result["dropbox_sync"]["status"], "synced")
        self.assertIn("สำรอง translation cache ที่อนุมัติไป Dropbox แล้ว", result["message"])

    def test_forced_manual_log_rescan_does_not_upload_twice_in_same_process(self):
        with (
            mock.patch.object(session_startup, "_SESSION_STARTED", True),
            mock.patch.object(session_startup.dropbox_sync, "sync_cache_snapshot") as cloud_sync,
        ):
            result = session_startup.on_session_start(force=True, emit=False)
        cloud_sync.assert_not_called()
        self.assertEqual(result["dropbox_sync"], {
            "status": "skipped",
            "reason": "already_started",
        })

    def test_main_calls_startup_before_cli_and_supports_manual_rescan(self):
        with (
            mock.patch.object(main.session_startup, "on_session_start", return_value={}) as startup,
            mock.patch.object(main.aws_translator, "main", return_value=0) as cli,
        ):
            self.assertEqual(main.main(["translate-stats"]), 0)
        startup.assert_called_once_with()
        cli.assert_called_once_with(["translate-stats"])

        filter_args = ["translate-filter", "--date", "2026-12-21"]
        with (
            mock.patch.object(main.session_startup, "on_session_start", return_value={}) as startup,
            mock.patch.object(main.aws_translator, "main", return_value=0) as cli,
        ):
            self.assertEqual(main.main(filter_args), 0)
        startup.assert_called_once_with()
        cli.assert_called_once_with(filter_args)

        startup_output = io.StringIO()
        with (
            mock.patch.object(main.session_startup, "on_session_start", return_value={}) as startup,
            contextlib.redirect_stdout(startup_output),
        ):
            self.assertEqual(main.main(["session-start"]), 0)
        startup.assert_called_once_with(force=True, emit=False)
        self.assertIn("(UTC)", startup_output.getvalue())
        self.assertIn("Bangkok", startup_output.getvalue())

        with (
            mock.patch.object(main.session_startup, "on_session_start") as startup,
            mock.patch.object(main.ai_tools_cli, "list_models", return_value={"status": "ok"}),
            mock.patch.object(main.ai_tools_cli, "format_result", return_value="models"),
            contextlib.redirect_stdout(io.StringIO()),
        ):
            self.assertEqual(main.main(["--ai-tools", "models"]), 0)
        startup.assert_not_called()


if __name__ == "__main__":
    unittest.main()
