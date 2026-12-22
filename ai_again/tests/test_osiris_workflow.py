from __future__ import annotations

import copy
import json
import os
import stat
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlsplit
from unittest import mock

import main
import osiris
import public_ai
import schema


class OsirisRawAndFilterTests(unittest.TestCase):
    def test_fetch_selected_layers_can_return_raw_route_payloads_without_changing_default(self):
        calls = []

        def transport(url: str, _timeout: float):
            calls.append(url)
            if urlsplit(url).path == "/api/earthquakes":
                return {"earthquakes": [{"id": "hidden-id", "place": "Bangkok", "lat": 13.7, "lng": 100.5}]}
            if urlsplit(url).path == "/api/earthquakes/mexico":
                return {"earthquakes": []}
            raise AssertionError(f"unexpected route: {url}")

        url = "https://osirisai.live/?layers=earthquakes"
        plain = osiris.fetch_selected_layers(map_url=url, transport=transport, sleep_fn=lambda _delay: None)
        self.assertNotIn("raw_routes", plain)
        calls.clear()
        with_raw = osiris.fetch_selected_layers(
            map_url=url,
            transport=transport,
            sleep_fn=lambda _delay: None,
            include_raw=True,
        )
        self.assertEqual(set(with_raw["raw_routes"]), {"/api/earthquakes", "/api/earthquakes/mexico"})
        self.assertEqual(with_raw["raw_routes"]["/api/earthquakes"]["earthquakes"][0]["id"], "hidden-id")
        self.assertEqual(len(calls), 2)

    def test_fetch_all_uses_all_39_keys_and_requests_raw_capture(self):
        with mock.patch.object(osiris, "fetch_selected_layers", return_value={"status": "loaded"}) as fetch:
            result = osiris.fetch_all_public_layers()
        self.assertEqual(result["status"], "loaded")
        kwargs = fetch.call_args.kwargs
        self.assertTrue(kwargs["include_raw"])
        self.assertEqual(osiris.selected_public_layers(kwargs["map_url"]), list(osiris.PUBLIC_LAYER_KEYS))
        self.assertEqual(len(osiris.PUBLIC_LAYER_KEYS), 39)

    def test_filter_keeps_thai_workshop_and_local_hazard_records_only(self):
        snapshot = {
            "status": "loaded",
            "fetched_at": "2026-12-12T02:00:00Z",
            "selected": list(osiris.PUBLIC_LAYER_KEYS),
            "results": [],
            "raw_routes": {
                "/api/earthquakes": {
                    "earthquakes": [
                        {"place": "Bangkok, Thailand", "lat": 13.7, "lng": 100.5, "magnitude": 3.1,
                         "url": "https://example.test/raw-quake"},
                        {"place": "California, United States", "lat": 36.5, "lng": -119.5, "magnitude": 4.0},
                    ]
                },
                "/api/news": {
                    "news": [
                        {"title": "Bangkok road closure 081 234 5678 host=192.0.2.18",
                         "date": "reported from [2001:db8::42]", "place": {"label": "Bangkok, Thailand"},
                         "coords": [13.72, 100.52], "link": "https://example.test/road"},
                        {"title": "Bangkok music festival", "place": {"label": "Bangkok, Thailand"},
                         "coords": [13.72, 100.52]},
                    ]
                },
                "/api/fires": {
                    "fires": [
                        {"title": "Bangkok workshop fire", "lat": 13.75, "lng": 100.50, "confidence": "high"},
                        {"title": "Sydney fire", "lat": -33.9, "lng": 151.2},
                    ]
                },
            },
        }
        filtered = osiris.filter_thailand_technician_data(snapshot)
        self.assertEqual(filtered["considered_count"], 6)
        self.assertEqual(filtered["thailand_count"], 4)
        self.assertEqual(filtered["filtered_count"], 3)
        titles = [item["title"] for item in filtered["items"]]
        self.assertTrue(any("Bangkok" in title and "road closure" in title for title in titles))
        self.assertTrue(any("earthquake" in title.lower() for title in titles))
        self.assertTrue(any("workshop fire" in title for title in titles))
        self.assertFalse(any("festival" in title or "California" in title or "Sydney" in title for title in titles))
        serialized = json.dumps(filtered, ensure_ascii=False)
        self.assertNotIn("raw_routes", serialized)
        self.assertNotIn("example.test", serialized)
        self.assertNotIn("081 234 5678", serialized)
        self.assertNotIn("192.0.2.18", serialized)
        self.assertNotIn("2001:db8::42", serialized)
        self.assertIn("[address omitted]", serialized)

    def test_raw_snapshot_is_owner_only_atomic_and_over_limit_preserves_previous(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / ".cache" / "osiris" / "raw_snapshot.json"
            snapshot = {
                "fetched_at": "2026-12-12T02:00:00Z",
                "selected": ["earthquakes"],
                "status": "loaded",
                "results": [{"key": "earthquakes", "state": "loaded", "error": None}],
                "raw_routes": {"/api/earthquakes": {"marker": "RAW_LOCAL_ONLY"}},
            }
            saved = osiris.save_raw_snapshot(snapshot, path)
            self.assertTrue(saved["ok"])
            payload = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual(payload["route_payloads"]["/api/earthquakes"]["marker"], "RAW_LOCAL_ONLY")
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
            before = path.read_bytes()
            with mock.patch.object(osiris, "OSIRIS_RAW_SNAPSHOT_MAX_BYTES", 96):
                failed = osiris.save_raw_snapshot(
                    {**snapshot, "raw_routes": {"/api/earthquakes": {"marker": "X" * 500}}}, path
                )
            self.assertFalse(failed["ok"])
            self.assertEqual(failed["error"], "too_large")
            self.assertEqual(path.read_bytes(), before)

    def test_analysis_memory_expires_after_24_hours_and_stores_only_three_color_digest(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / ".cache" / "osiris" / "latest_analysis.json"
            fetched = datetime(2026, 12, 12, 2, 0, tzinfo=timezone.utc)
            saved = osiris.save_osiris_analysis({
                "status": "found",
                "fetched_at": osiris._utc_stamp(fetched),
                "filtered_count": 2,
                "route_count": 3,
                "model": "test/model",
                "answer": "🟢 ปกติ: ไม่มีเหตุ\n🟡 เฝ้าระวัง: ฝน\n🔴 เร่งด่วน: ไม่มี",
                "raw_routes": {"private": "must not persist"},
            }, path)
            self.assertTrue(saved["ok"])
            loaded = osiris.load_osiris_analysis(path, now=fetched + timedelta(hours=23))
            self.assertEqual(loaded["status"], "found")
            self.assertIn("🟡 เฝ้าระวัง: ฝน", loaded["answer"])
            self.assertIsNone(osiris.load_osiris_analysis(path, now=fetched + timedelta(hours=25)))
            self.assertNotIn("raw_routes", json.loads(path.read_text(encoding="utf-8")))


class PublicOsirisAnalysisTests(unittest.TestCase):
    @staticmethod
    def completion():
        return {
            "model": "fixture/model",
            "choices": [{"message": {"content": (
                "🟢 ปกติ: ไม่พบเหตุเร่งด่วน\n"
                "🟡 เฝ้าระวัง: ตรวจประกาศฝน\n"
                "🔴 เร่งด่วน: ไม่มีข้อมูลยืนยัน"
            )}}],
        }

    def test_analysis_sends_only_normalized_filtered_data_after_opt_in(self):
        captured = []
        dataset = {
            "scope": "Thailand",
            "audience": "vehicle/workshop service technician",
            "fetched_at": "2026-12-12T02:00:00Z host=203.0.113.8",
            "fetch_status": "loaded",
            "available_route_count": 2,
            "considered_count": 1,
            "thailand_count": 1,
            "failed_layers": [],
            "items": [{
                "layer": "fires",
                "title": "Bangkok workshop fire 081 234 5678 host=192.0.2.18",
                "place": "Bangkok, Thailand",
                "published": "2026-12-12T02:00:00Z address=2001:db8::42",
                "source": "OSIRIS feed",
                "category": "fire",
                "details": {"confidence": "high", "url": "https://secret.test/raw"},
                "url": "https://secret.test/not-allowlisted",
            }],
            "raw_routes": {"sentinel": "RAW_PAYLOAD_MUST_NOT_LEAVE"},
        }

        def completion_fetcher(models, prompt):
            captured.append(prompt)
            return self.completion()

        with mock.patch.object(public_ai, "is_enabled", return_value=True):
            result = public_ai.analyze_osiris(
                dataset,
                model_fetcher=lambda: {"data": [{"id": "fixture/model"}]},
                completion_fetcher=completion_fetcher,
            )
        self.assertEqual(result["status"], "found")
        self.assertEqual(result["filtered_count"], 1)
        self.assertEqual(len(captured), 1)
        self.assertIn("Bangkok workshop fire", captured[0])
        self.assertNotIn("RAW_PAYLOAD_MUST_NOT_LEAVE", captured[0])
        self.assertNotIn("secret.test", captured[0])
        self.assertNotIn("081 234 5678", captured[0])
        self.assertNotIn("192.0.2.18", captured[0])
        self.assertNotIn("2001:db8::42", captured[0])
        self.assertNotIn("203.0.113.8", captured[0])

    def test_opt_out_never_fetches_models_or_sends_records(self):
        completion = mock.Mock(side_effect=AssertionError("must not send"))
        models = mock.Mock(side_effect=AssertionError("must not fetch"))
        with mock.patch.object(public_ai, "is_enabled", return_value=False):
            result = public_ai.analyze_osiris(
                {"items": [{"layer": "weather", "title": "Bangkok rain"}]},
                model_fetcher=models,
                completion_fetcher=completion,
            )
        self.assertEqual(result["status"], "disabled")
        models.assert_not_called()
        completion.assert_not_called()

    def test_batching_covers_every_filtered_record_and_consolidates(self):
        captured = []
        items = [
            {"layer": "weather", "title": f"Bangkok workshop storm case-{index:03d} " + "x" * 150,
             "place": "Bangkok", "published": "2026-12-12T02:00:00Z", "source": "OSIRIS",
             "category": "storm", "details": {}}
            for index in range(60)
        ]

        def completion_fetcher(_models, prompt):
            captured.append(prompt)
            return self.completion()

        with mock.patch.object(public_ai, "is_enabled", return_value=True):
            result = public_ai.analyze_osiris(
                {"scope": "Thailand", "audience": "technician", "fetch_status": "partial", "items": items},
                model_fetcher=lambda: {"data": [{"id": "fixture/model"}]},
                completion_fetcher=completion_fetcher,
            )
        self.assertEqual(result["status"], "found")
        self.assertGreater(result["chunks"], 1)
        self.assertEqual(len(captured), result["chunks"] + 1)
        all_prompts = "\n".join(captured)
        for index in range(60):
            self.assertIn(f"case-{index:03d}", all_prompts)


class OsirisCommandTests(unittest.TestCase):
    def make_app(self, *, online_public_ai: bool = True, offline_mode: bool = False):
        db = {
            "memory": schema.new_memory(),
            "knowledge": schema.new_knowledge(),
            "skills": schema.new_skills(),
            "user": schema.new_user(),
        }
        with mock.patch.object(main.user_settings, "load", return_value={}):
            app = main.App(
                db,
                osiris_context={},
                online_research=False,
                online_google_search=False,
                online_public_ai=online_public_ai,
                online_motozmo=False,
                offline_mode=offline_mode,
            )
        return app, db

    def test_bare_osiris_refreshes_saves_filters_and_shows_only_three_color_digest(self):
        app, db = self.make_app()
        db_before = copy.deepcopy(db)
        snapshot = {
            "status": "loaded",
            "fetched_at": "2026-12-12T02:00:00Z",
            "selected": list(osiris.PUBLIC_LAYER_KEYS),
            "results": [],
            "raw_routes": {
                "/api/fires": {
                    "fires": [{"title": "Bangkok workshop fire", "lat": 13.7, "lng": 100.5,
                               "raw_marker": "DO_NOT_SHOW_RAW"}]
                }
            },
        }
        analysis_answer = "🟢 ปกติ: ไม่มีเหตุ\n🟡 เฝ้าระวัง: เฝ้าติดตามฝน\n🔴 เร่งด่วน: ไม่มี"
        with (
            mock.patch.object(main.osiris, "fetch_all_public_layers", return_value=snapshot) as fetch,
            mock.patch.object(main.osiris, "save_raw_snapshot", return_value={"ok": True}) as save_raw,
            mock.patch.object(main.osiris, "save_osiris_analysis", return_value={"ok": True}) as save_memory,
            mock.patch.object(main.public_ai, "analyze_osiris", return_value={
                "status": "found", "answer": analysis_answer, "model": "fixture/model",
                "fetched_at": "2026-12-12T02:05:00Z",
            }) as analyze,
        ):
            reply, should_exit = app.handle("/osiris")
        self.assertFalse(should_exit)
        fetch.assert_called_once_with()
        save_raw.assert_called_once_with(snapshot)
        self.assertEqual(analyze.call_args.args[0]["filtered_count"], 1)
        self.assertTrue(save_memory.call_args.args[0]["answer"].startswith("🟢 ปกติ:"))
        self.assertEqual(save_memory.call_args.args[0]["fetched_at"], "2026-12-12T02:05:00Z")
        self.assertIn("39 layer keys", reply)
        self.assertIn("🟡 เฝ้าระวัง:", reply)
        self.assertIn("🔴 เร่งด่วน:", reply)
        self.assertNotIn("DO_NOT_SHOW_RAW", reply)
        self.assertNotIn("raw_routes", app.osiris_context["layers"])
        self.assertEqual(db, db_before)

    def test_raw_write_failure_stops_before_ai_and_memory_command_is_local(self):
        app, _db = self.make_app()
        snapshot = {"status": "loaded", "fetched_at": "2026-12-12T02:00:00Z", "selected": [], "results": [], "raw_routes": {}}
        with (
            mock.patch.object(main.osiris, "fetch_all_public_layers", return_value=snapshot),
            mock.patch.object(main.osiris, "save_raw_snapshot", return_value={"ok": False, "error": "write_failed"}),
            mock.patch.object(main.public_ai, "analyze_osiris") as analyze,
        ):
            reply, _ = app.handle("/osiris")
        self.assertIn("จึงยังไม่ส่งข้อมูลให้ AI", reply)
        analyze.assert_not_called()
        with mock.patch.object(main.osiris, "load_osiris_analysis", return_value={
            "status": "found", "fetched_at": "2026-12-12T02:00:00Z", "filtered_count": 1,
            "answer": "🟢 ปกติ: ไม่มี\n🟡 เฝ้าระวัง: ไม่มี\n🔴 เร่งด่วน: ไม่มี",
        }) as load:
            memory_reply, _ = app.handle("/osiris memory")
        load.assert_called_once_with()
        self.assertIn("OSIRIS memory", memory_reply)
        self.assertNotIn("fetch_all_public_layers", memory_reply)

    def test_offline_osiris_refresh_is_blocked_without_network_call(self):
        app, _db = self.make_app(offline_mode=True)
        with mock.patch.object(main.osiris, "fetch_all_public_layers") as fetch:
            reply, _ = app.handle("/osiris")
        self.assertIn("--offline", reply)
        fetch.assert_not_called()


if __name__ == "__main__":
    unittest.main()
