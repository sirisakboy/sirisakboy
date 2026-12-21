from __future__ import annotations

import datetime as dt
import io
import json
import os
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

from tools import dropbox_sync, translation_store


class DropboxSyncTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name)
        self.data_dir = self.root / "data" / "translation"
        self.index_path = self.data_dir / "index.json"
        self.data_dir.mkdir(parents=True)
        self.index_path.write_text("{}\n", encoding="utf-8")
        self.patches = [
            mock.patch.object(translation_store, "DATA_DIR", self.data_dir),
            mock.patch.object(translation_store, "INDEX_PATH", self.index_path),
        ]
        for patcher in self.patches:
            patcher.start()

    def tearDown(self):
        for patcher in reversed(self.patches):
            patcher.stop()
        self.temp_dir.cleanup()

    def _write_env(self, content: str = "") -> Path:
        path = self.root / ".env"
        path.write_text(content, encoding="utf-8")
        return path

    def test_snapshot_contains_approved_cache_and_index_but_not_aliases_or_raw_logs(self):
        translation_store.save("สวัสดีครับ", "hello", "general", "manual", 100)
        translation_store.save(
            "สวัสดีครับ", "hello again", "general", "manual", 100, dir="en2th"
        )
        relative_path = translation_store.load_index()["สวัสดีครับ"]["general"]
        shard = self.data_dir / relative_path
        with shard.open("a", encoding="utf-8") as stream:
            stream.write(json.dumps({
                "th": "สวัสดีครับ",
                "en": "old alias",
                "topic": "general",
                "dir": "th2en",
                "src": "alias",
                "approved": False,
                "score": 0,
                "use": 1,
                "ok": 0,
                "fail": 1,
                "alias_to": "general/general_chat.jsonl",
            }, ensure_ascii=False) + "\n")

        raw_log = self.data_dir / "logs" / "logs_2026-12-21.jsonl"
        raw_log.parent.mkdir(parents=True)
        raw_log.write_text('{"th":"private raw text"}\n', encoding="utf-8")
        local_index_before = self.index_path.read_bytes()
        shard_before = shard.read_bytes()
        log_before = raw_log.read_bytes()

        snapshot = dropbox_sync.build_cache_snapshot(
            now=dt.datetime(2026, 12, 22, 3, 4, 5, tzinfo=dt.timezone.utc)
        )

        self.assertEqual(snapshot.record_count, 2)
        self.assertEqual(snapshot.cache_file_count, 1)
        with zipfile.ZipFile(io.BytesIO(snapshot.archive)) as archive:
            names = set(archive.namelist())
            self.assertEqual(names, {"index.json", relative_path, "manifest.json"})
            index = json.loads(archive.read("index.json"))
            self.assertEqual(index["สวัสดีครับ"]["general"], relative_path)
            self.assertEqual(index["สวัสดีครับ"]["en2th::general"], relative_path)
            rows = [
                json.loads(line)
                for line in archive.read(relative_path).decode("utf-8").splitlines()
            ]
            self.assertEqual(len(rows), 2)
            self.assertTrue(all(set(row) == set(translation_store.CACHE_V2_FIELDS) for row in rows))
            self.assertTrue(all(row["teach_th"] and row["teach_en"] and row["read_easy"] for row in rows))
            self.assertNotIn("old alias", [row["en"] for row in rows])
            manifest = json.loads(archive.read("manifest.json"))
            self.assertTrue(manifest["approved_only"])
            self.assertFalse(manifest["includes_raw_logs"])

        self.assertEqual(self.index_path.read_bytes(), local_index_before)
        self.assertEqual(shard.read_bytes(), shard_before)
        self.assertEqual(raw_log.read_bytes(), log_before)

    def test_snapshot_skips_when_there_are_no_approved_indexed_records(self):
        result = dropbox_sync.build_cache_snapshot()
        self.assertEqual(result.archive, b"")
        self.assertEqual(result.record_count, 0)
        self.assertEqual(result.cache_file_count, 0)

    def test_dotenv_reader_uses_only_dropbox_allowlist(self):
        env_path = self._write_env(
            "AI_AGAIN_DROPBOX_APP_KEY=app-key\n"
            "AI_AGAIN_DROPBOX_APP_SECRET=app-secret\n"
            "AI_AGAIN_DROPBOX_REFRESH_TOKEN=refresh-token\n"
            "AWS_SECRET_ACCESS_KEY=must-not-load\n"
            "UNKNOWN_SETTING=ignore-me\n"
        )
        with mock.patch.dict(os.environ, {}, clear=True):
            status = dropbox_sync.config_status(env_path)
            self.assertTrue(status["configured"])
            self.assertEqual(status["auth_mode"], "refresh_token")
            self.assertEqual(status["destination"], dropbox_sync.DEFAULT_DROPBOX_PATH)
            self.assertNotIn("AI_AGAIN_DROPBOX_REFRESH_TOKEN", os.environ)
            self.assertNotIn("AWS_SECRET_ACCESS_KEY", os.environ)

    def test_invalid_or_partial_oauth_settings_are_reported_without_values(self):
        env_path = self._write_env(
            "AI_AGAIN_DROPBOX_REFRESH_TOKEN=refresh-secret\n"
        )
        with mock.patch.dict(os.environ, {}, clear=True):
            status = dropbox_sync.config_status(env_path)
        self.assertFalse(status["configured"])
        self.assertEqual(status["reason"], "credentials_incomplete")
        self.assertNotIn("refresh-secret", repr(status))

        with mock.patch.dict(os.environ, {
            dropbox_sync.DROPBOX_ACCESS_TOKEN_ENV: "access-token",
            dropbox_sync.DROPBOX_PATH_ENV: "/safe/../escape",
        }, clear=True):
            status = dropbox_sync.config_status(self._write_env())
        self.assertFalse(status["ready"])
        self.assertEqual(status["reason"], "invalid_destination")
        self.assertNotIn("access-token", repr(status))

    def test_sync_uses_refresh_token_and_adds_unique_immutable_snapshot(self):
        translation_store.save("คำทดสอบ", "test phrase", "general", "manual", 100)
        env_path = self._write_env(
            "AI_AGAIN_DROPBOX_APP_KEY=app-key\n"
            "AI_AGAIN_DROPBOX_APP_SECRET=app-secret\n"
            "AI_AGAIN_DROPBOX_REFRESH_TOKEN=refresh-token\n"
        )
        timestamp = dt.datetime(2026, 12, 22, 3, 4, 5, tzinfo=dt.timezone.utc)
        with (
            mock.patch.dict(os.environ, {}, clear=True),
            mock.patch.object(dropbox_sync, "_refresh_access_token", return_value="short-lived-token") as refresh,
            mock.patch.object(dropbox_sync, "_ensure_remote_folders") as ensure,
            mock.patch.object(dropbox_sync, "_upload_archive") as upload,
        ):
            result = dropbox_sync.sync_cache_snapshot(env_path=env_path, now=timestamp)

        self.assertEqual(result["status"], "synced")
        self.assertEqual(result["record_count"], 1)
        refresh.assert_called_once()
        ensure.assert_called_once_with("short-lived-token", dropbox_sync.DEFAULT_DROPBOX_PATH)
        upload.assert_called_once()
        remote_path = upload.call_args.args[1]
        self.assertTrue(remote_path.startswith(
            "/AI-Again/translation-backups/translation-cache-20261222T030405.000000Z-"
        ))
        self.assertTrue(remote_path.endswith(".zip"))
        self.assertEqual(upload.call_args.args[2][:2], b"PK")

    def test_sync_skips_without_credentials_and_does_not_attempt_network(self):
        env_path = self._write_env()
        with (
            mock.patch.dict(os.environ, {}, clear=True),
            mock.patch.object(dropbox_sync, "build_cache_snapshot") as build,
            mock.patch.object(dropbox_sync, "_upload_archive") as upload,
        ):
            result = dropbox_sync.sync_cache_snapshot(env_path=env_path)
        self.assertEqual(result, {"status": "skipped", "reason": "not_configured"})
        build.assert_not_called()
        upload.assert_not_called()

    def test_sync_reports_network_failure_without_touching_local_cache(self):
        translation_store.save("คำทดสอบ", "test phrase", "general", "manual", 100)
        env_path = self._write_env("AI_AGAIN_DROPBOX_ACCESS_TOKEN=access-token\n")
        with (
            mock.patch.dict(os.environ, {}, clear=True),
            mock.patch.object(dropbox_sync, "_ensure_remote_folders", side_effect=dropbox_sync.DropboxSyncError("network_unavailable")),
            mock.patch.object(dropbox_sync, "_upload_archive") as upload,
        ):
            before = {
                path.relative_to(self.data_dir).as_posix(): path.read_bytes()
                for path in self.data_dir.rglob("*")
                if path.is_file()
            }
            result = dropbox_sync.sync_cache_snapshot(env_path=env_path)
            after = {
                path.relative_to(self.data_dir).as_posix(): path.read_bytes()
                for path in self.data_dir.rglob("*")
                if path.is_file()
            }
        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["reason"], "network_unavailable")
        upload.assert_not_called()
        self.assertEqual(after, before)

    def test_remote_folder_creation_treats_existing_folders_as_success(self):
        folder_conflict = json.dumps({
            "error_summary": "path/conflict/folder/",
            "error": {
                ".tag": "path",
                "path": {".tag": "conflict", "conflict": {".tag": "folder"}},
            },
        }).encode("utf-8")
        with mock.patch.object(
            dropbox_sync,
            "_json_request",
            side_effect=dropbox_sync._DropboxHTTPError(409, folder_conflict),
        ) as request:
            dropbox_sync._ensure_remote_folders(
                "short-lived-token", "/AI-Again/translation-backups"
            )
        self.assertEqual(request.call_count, 2)


if __name__ == "__main__":
    unittest.main()
