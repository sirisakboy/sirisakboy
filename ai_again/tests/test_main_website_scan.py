from __future__ import annotations

import json
import os
import tempfile
import unittest
from unittest import mock

import commands
import main
import user_settings


class MainWebsiteScanTests(unittest.TestCase):
    def _bare_app(self, *, offline: bool = False, enabled: bool = True):
        app = object.__new__(main.App)
        app.db = {}
        app.offline_mode = offline
        app.online_website_scan = enabled
        return app

    def test_webscan_command_routes_only_the_target_and_current_opt_in(self):
        app = self._bare_app()
        result = {
            "status": "scanned", "host": "example.com", "ip": "93.184.216.34",
            "scan_scope": "bounded", "checks": [],
        }
        with (
            mock.patch.object(user_settings, "effective_non_secret_value", return_value="example.com"),
            mock.patch.object(main.website_scan, "scan", return_value=result) as scan,
        ):
            reply, should_exit = app.handle("/webscan example.com")
        self.assertFalse(should_exit)
        self.assertIn("Website scan scanned", reply)
        scan.assert_called_once_with(
            "example.com", allow_network=True, enabled=True, allowlist="example.com",
        )

    def test_english_alias_works_and_no_target_shows_usage_without_scanning(self):
        app = self._bare_app()
        with (
            mock.patch.object(user_settings, "effective_non_secret_value", return_value="example.com"),
            mock.patch.object(
                main.website_scan, "scan",
                return_value={"status": "not_allowlisted", "host": "x.example"},
            ) as scan,
        ):
            reply, _ = app.handle("/scan-site x.example")
        self.assertIn("exact allowlist", reply)
        scan.assert_called_once_with(
            "x.example", allow_network=True, enabled=True, allowlist="example.com",
        )

        with (
            mock.patch.object(user_settings, "effective_non_secret_value", return_value=""),
            mock.patch.object(main.website_scan, "scan", side_effect=AssertionError("scanner called")) as scan,
        ):
            usage, _ = app.handle("/website-scan")
        self.assertIn("/webscan", usage)
        self.assertIn("ได้รับอนุญาต", usage)
        scan.assert_not_called()

    def test_offline_blocks_every_alias_before_scanner_call(self):
        app = self._bare_app(offline=True)
        with (
            mock.patch.object(user_settings, "effective_non_secret_value", return_value=""),
            mock.patch.object(main.website_scan, "scan", side_effect=AssertionError("scanner called")) as scan,
        ):
            for alias in ("webscan", "website-scan", "scan-site"):
                with self.subTest(alias=alias):
                    reply, _ = app.handle(f"/{alias} example.com")
                    self.assertIn("--offline", reply)
            scan.assert_not_called()

    def test_disabled_or_invalid_targets_never_fall_back_to_safe_shell(self):
        app = self._bare_app(enabled=False)
        with (
            mock.patch.object(user_settings, "effective_non_secret_value", return_value=""),
            mock.patch.object(main.website_scan, "scan", return_value={"status": "disabled"}) as scan,
            mock.patch.object(commands, "run", side_effect=AssertionError("Safe Shell fallback")) as safe_shell,
        ):
            reply, _ = app.handle("/webscan example.com")
        self.assertIn("ปิดอยู่", reply)
        scan.assert_called_once_with(
            "example.com", allow_network=True, enabled=False, allowlist="",
        )
        safe_shell.assert_not_called()

    def test_opt_in_is_separate_defaults_off_and_runtime_toggle_refreshes(self):
        self.assertFalse(user_settings.TOGGLE_DEFAULTS["AI_AGAIN_WEBSITE_SCAN"])
        self.assertIn("AI_AGAIN_WEBSITE_SCAN", user_settings.ALLOWED_KEYS)
        self.assertEqual(main._SETTINGS_TOGGLES["webscan"], "AI_AGAIN_WEBSITE_SCAN")
        self.assertEqual(main._SETTINGS_TOGGLES["scan-site"], "AI_AGAIN_WEBSITE_SCAN")
        app = self._bare_app(enabled=False)
        with mock.patch.object(user_settings, "effective_toggle", return_value=True):
            app._refresh_online_settings("AI_AGAIN_WEBSITE_SCAN")
        self.assertTrue(app.online_website_scan)

    def test_enabling_webscan_warns_about_authorization_and_allowlist(self):
        app = self._bare_app(enabled=False)
        app.settings_load_error = ""
        with (
            mock.patch.object(main.user_settings, "set_value"),
            mock.patch.object(main.user_settings, "effective_toggle", return_value=True),
            mock.patch.object(user_settings, "effective_non_secret_value", return_value=""),
            mock.patch.object(main.website_scan, "config_status", return_value={"allowlist_configured": False}),
        ):
            reply, _ = app.cmd_settings("enable webscan")
        self.assertTrue(app.online_website_scan)
        self.assertIn("ได้รับอนุญาต", reply)
        self.assertIn("allowlist", reply)

    def test_settings_local_allowlist_reaches_scanner_and_status_without_echo(self):
        with tempfile.TemporaryDirectory() as memory_dir:
            with open(os.path.join(memory_dir, user_settings.SETTINGS_FILENAME), "w", encoding="utf-8") as handle:
                json.dump({"AI_AGAIN_WEBSCAN_ALLOWLIST": "example.com"}, handle)
            result = {
                "status": "scanned", "host": "example.com", "ip": "93.184.216.34",
                "scan_scope": "bounded", "checks": [],
            }
            with (
                mock.patch.dict(os.environ, {}, clear=True),
                mock.patch.object(main.C, "MEMORY_DIR", memory_dir),
                mock.patch.object(main.website_scan, "scan", return_value=result) as scan,
            ):
                app = self._bare_app()
                reply, _ = app.cmd_website_scan("example.com")
                scan.assert_called_once_with(
                    "example.com", allow_network=True, enabled=True, allowlist="example.com",
                )
                status_reply, _ = app.cmd_website_scan()

        self.assertIn("Website scan scanned", reply)
        self.assertIn("1 exact host(s)", status_reply)
        self.assertNotIn("example.com", status_reply)

    def test_shell_environment_allowlist_takes_precedence_over_settings_local(self):
        with tempfile.TemporaryDirectory() as memory_dir:
            with open(os.path.join(memory_dir, user_settings.SETTINGS_FILENAME), "w", encoding="utf-8") as handle:
                json.dump({"AI_AGAIN_WEBSCAN_ALLOWLIST": "example.com"}, handle)
            with (
                mock.patch.dict(os.environ, {"AI_AGAIN_WEBSCAN_ALLOWLIST": "other.example"}, clear=True),
                mock.patch.object(main.C, "MEMORY_DIR", memory_dir),
                mock.patch.object(
                    main.website_scan, "scan",
                    return_value={"status": "not_allowlisted", "host": "example.com"},
                ) as scan,
            ):
                app = self._bare_app()
                reply, _ = app.cmd_website_scan("example.com")
        scan.assert_called_once_with(
            "example.com", allow_network=True, enabled=True, allowlist="other.example",
        )
        self.assertIn("exact allowlist", reply)

    def test_invalid_settings_local_fails_closed_before_scanner(self):
        with tempfile.TemporaryDirectory() as memory_dir:
            with open(os.path.join(memory_dir, user_settings.SETTINGS_FILENAME), "w", encoding="utf-8") as handle:
                handle.write("not valid json")
            with (
                mock.patch.dict(os.environ, {}, clear=True),
                mock.patch.object(main.C, "MEMORY_DIR", memory_dir),
                mock.patch.object(main.website_scan, "scan", side_effect=AssertionError("scanner called")) as scan,
            ):
                reply, _ = self._bare_app().cmd_website_scan("example.com")
        self.assertIn("settings.local", reply)
        scan.assert_not_called()

    def test_allowlist_has_hidden_settings_prompt_and_no_plaintext_echo(self):
        app = self._bare_app()
        app.settings_load_error = ""

        class InteractiveInput:
            def isatty(self):
                return True

        with (
            mock.patch.object(main.sys, "stdin", new=InteractiveInput()),
            mock.patch.object(main.getpass, "getpass", return_value="example.com,shop.example.com") as prompt,
            mock.patch.object(main.user_settings, "set_value") as save_value,
        ):
            reply, _ = app.cmd_settings("set webscan-allowlist")
        prompt.assert_called_once()
        save_value.assert_called_once_with(
            "AI_AGAIN_WEBSCAN_ALLOWLIST", "example.com,shop.example.com", main.C.MEMORY_DIR,
        )
        self.assertIn("Exact website-scan allowlist", reply)
        self.assertNotIn("example.com", reply)
        self.assertEqual(main._SETTINGS_VALUES["webscan-allowlist"], "AI_AGAIN_WEBSCAN_ALLOWLIST")
        self.assertEqual(main._SETTINGS_VALUES["website-scan-allowlist"], "AI_AGAIN_WEBSCAN_ALLOWLIST")

    def test_invalid_allowlist_prompt_reports_rules_without_echoing_value(self):
        app = self._bare_app()
        app.settings_load_error = ""

        class InteractiveInput:
            def isatty(self):
                return True

        with (
            mock.patch.object(main.sys, "stdin", new=InteractiveInput()),
            mock.patch.object(main.getpass, "getpass", return_value="*.example.com"),
            mock.patch.object(
                main.user_settings, "set_value",
                side_effect=user_settings.SettingsError("invalid_value"),
            ),
        ):
            reply, _ = app.cmd_settings("set webscan-allowlist")
        self.assertIn("DNS hostname แบบ exact", reply)
        self.assertNotIn("*.example.com", reply)

    def test_help_and_settings_menu_describe_authorized_fixed_scope(self):
        app = self._bare_app()
        quick, _ = app.cmd_help()
        full, _ = app.cmd_help("all")
        self.assertIn("/webscan [hostname]", quick)
        self.assertIn("/webscan [HTTPS hostname]", full)
        self.assertIn("ได้รับอนุญาต", full)
        self.assertIn("nmap TCP connect top 100", full)
        self.assertNotIn("-sU", full)


if __name__ == "__main__":
    unittest.main()
