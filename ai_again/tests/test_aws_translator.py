from __future__ import annotations

import contextlib
import io
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tools import aws_translator as translator
import user_settings


class FakeClient:
    def __init__(self, response=None, error: Exception | None = None):
        self.response = response or {"TranslatedText": "Hello"}
        self.error = error
        self.calls: list[dict] = []

    def translate_text(self, **kwargs):
        self.calls.append(kwargs)
        if self.error:
            raise self.error
        return self.response


class AWSTranslatorTests(unittest.TestCase):
    def test_direction_helpers_use_fixed_language_codes(self):
        translated = {"text": "ok", "translated": True}
        with mock.patch.object(translator, "_translate_text", return_value=translated) as call:
            self.assertIs(translator.th_to_en("สวัสดี"), translated)
            call.assert_called_once_with("สวัสดี", "th", "en", None)
            call.reset_mock()
            self.assertIs(translator.en_to_th("hello"), translated)
            call.assert_called_once_with("hello", "en", "th", None)

    def test_translate_with_client_sends_source_and_target_and_returns_text(self):
        client = FakeClient({"TranslatedText": "Hello"})
        result = translator._translate_with_client(client, "สวัสดี", "th", "en")
        self.assertEqual(
            client.calls,
            [{"Text": "สวัสดี", "SourceLanguageCode": "th", "TargetLanguageCode": "en"}],
        )
        self.assertEqual(result["text"], "Hello")
        self.assertTrue(result["translated"])
        self.assertIsNone(result["warning"])

    def test_google_translate_uses_official_endpoint_and_key_header(self):
        test_key = "fixture-google-translate-key-not-real"
        with (
            mock.patch.object(translator, "_read_setting", return_value=test_key),
            mock.patch.object(
                translator,
                "_post_json",
                return_value={"data": {"translations": [{"translatedText": "Hello"}]}},
            ) as post,
        ):
            result = translator._translate_google("สวัสดี", "th", "en")
        args, kwargs = post.call_args
        self.assertEqual(args[0], translator.GOOGLE_TRANSLATE_ENDPOINT)
        self.assertEqual(
            args[1],
            {"q": "สวัสดี", "source": "th", "target": "en", "format": "text"},
        )
        self.assertEqual(kwargs["headers"], {"X-Goog-Api-Key": test_key})
        self.assertNotIn(test_key, args[0])
        self.assertEqual(result["text"], "Hello")
        self.assertTrue(result["translated"])

    def test_google_without_key_falls_back_without_request(self):
        with (
            mock.patch.object(translator, "_read_setting", return_value=""),
            mock.patch.object(translator, "_post_json") as post,
        ):
            result = translator._translate_google("สวัสดี", "th", "en")
        self.assertEqual(result["text"], "สวัสดี")
        self.assertFalse(result["translated"])
        self.assertTrue(result["warning"].startswith("ยังไม่มี Google Cloud Translation"))
        self.assertIn(translator.GOOGLE_TRANSLATE_ENABLE_URL, result["warning"])
        self.assertIn("google-translate-key", result["warning"])
        post.assert_not_called()

    def test_libretranslate_posts_to_configured_https_root(self):
        test_key = "fixture-libretranslate-key-not-real"
        with (
            mock.patch.object(
                translator,
                "_read_setting",
                side_effect=["https://public.example", test_key],
            ),
            mock.patch.object(
                translator,
                "_post_json",
                return_value={"translatedText": "Hello"},
            ) as post,
        ):
            result = translator._translate_libretranslate("สวัสดี", "th", "en")
        args, kwargs = post.call_args
        self.assertEqual(args[0], "https://public.example/translate")
        self.assertEqual(
            args[1],
            {
                "q": "สวัสดี",
                "source": "th",
                "target": "en",
                "format": "text",
                "api_key": test_key,
            },
        )
        self.assertEqual(kwargs, {})
        self.assertEqual(result["text"], "Hello")
        self.assertTrue(result["translated"])

    def test_libretranslate_rejects_insecure_or_missing_url_without_request(self):
        for value in ("", "http://public.example", "https://user:pass@public.example"):
            with self.subTest(url=value):
                with (
                    mock.patch.object(translator, "_read_setting", return_value=value),
                    mock.patch.object(translator, "_post_json") as post,
                ):
                    result = translator._translate_libretranslate("hello", "en", "th")
                self.assertEqual(result["text"], "hello")
                self.assertFalse(result["translated"])
                self.assertTrue(result["warning"].startswith("ยังไม่มี LibreTranslate"))
                self.assertIn(translator.LIBRETRANSLATE_DOCS_URL, result["warning"])
                self.assertIn("libretranslate-url", result["warning"])
                post.assert_not_called()

    def test_provider_selection_is_settings_driven_and_invalid_values_fail_closed(self):
        with (
            mock.patch.object(translator, "_load_user_settings"),
            mock.patch.object(translator, "_load_env_file"),
            mock.patch.dict(os.environ, {}, clear=True),
        ):
            self.assertEqual(translator.selected_translator(), "aws")
        with (
            mock.patch.object(translator, "_load_user_settings"),
            mock.patch.object(translator, "_load_env_file"),
            mock.patch.dict(os.environ, {translator.PROVIDER_ENV: "libretranslate"}, clear=True),
        ):
            self.assertEqual(translator.selected_translator(), "libretranslate")
        with (
            mock.patch.object(translator, "_load_user_settings"),
            mock.patch.object(translator, "_load_env_file"),
            mock.patch.dict(os.environ, {translator.PROVIDER_ENV: "unknown"}, clear=True),
        ):
            self.assertEqual(translator.selected_translator(), "offline")

    def test_selected_provider_failure_does_not_fail_over_to_another_online_service(self):
        fallback = {
            "text": "hello",
            "translated": False,
            "warning": "ยังไม่มี Google Cloud Translation",
        }
        with (
            mock.patch.object(translator, "_translation_from_cache", return_value=None),
            mock.patch.object(translator, "_translate_google", return_value=fallback) as google,
            mock.patch.object(translator, "_translate_libretranslate") as libre,
            mock.patch.object(translator, "_make_client") as aws,
        ):
            result = translator._translate_text("hello", "en", "th", "google")
        self.assertIsNot(result, fallback)
        self.assertEqual(result["text"], fallback["text"])
        self.assertIn("ออฟไลน์", result["warning"])
        google.assert_called_once_with("hello", "en", "th")
        libre.assert_not_called()
        aws.assert_not_called()

    def test_settings_validate_translation_provider_and_secure_libre_url(self):
        self.assertEqual(
            user_settings.validate_value("AI_AGAIN_TRANSLATOR_PROVIDER", "LibreTranslate"),
            "libretranslate",
        )
        for value in ("public", "unknown", "aws;google"):
            with self.subTest(provider=value):
                with self.assertRaises(user_settings.SettingsError):
                    user_settings.validate_value("AI_AGAIN_TRANSLATOR_PROVIDER", value)
        self.assertEqual(
            user_settings.validate_value(
                "AI_AGAIN_LIBRETRANSLATE_URL",
                "https://translate.example/",
            ),
            "https://translate.example",
        )
        with self.assertRaises(user_settings.SettingsError):
            user_settings.validate_value(
                "AI_AGAIN_LIBRETRANSLATE_URL",
                "http://translate.example",
            )

    def test_aws_error_returns_original_text_and_safe_warning(self):
        client = FakeClient(error=OSError("sensitive SDK detail must not be echoed"))
        result = translator._translate_with_client(client, "hello", "en", "th")
        self.assertEqual(result["text"], "hello")
        self.assertFalse(result["translated"])
        self.assertTrue(result["warning"].startswith("ยังไม่มี AWS Translate"))
        self.assertNotIn("sensitive SDK detail", str(result))

    def test_aws_settings_are_read_from_env_file_only(self):
        file_settings = {
            "AWS_REGION": "eu-west-1",
            "AWS_ACCESS_KEY_ID": "local-test-id",
            "AWS_SECRET_ACCESS_KEY": "local-test-secret",
        }
        with (
            mock.patch.object(translator, "_read_env_file_values", return_value=file_settings),
            mock.patch.dict(os.environ, {
                "AWS_REGION": "environment-region-must-not-win",
                "AWS_ACCESS_KEY_ID": "environment-id-must-not-win",
                "AWS_SECRET_ACCESS_KEY": "environment-secret-must-not-win",
            }, clear=True),
        ):
            self.assertEqual(
                translator._read_settings(),
                ("eu-west-1", "local-test-id", "local-test-secret"),
            )
        with (
            mock.patch.object(translator, "_read_env_file_values", return_value={}),
            mock.patch.dict(os.environ, {
                "AWS_REGION": "environment-region-must-not-win",
                "AWS_ACCESS_KEY_ID": "environment-id-must-not-win",
                "AWS_SECRET_ACCESS_KEY": "environment-secret-must-not-win",
            }, clear=True),
        ):
            self.assertEqual(
                translator._read_settings(),
                ("ap-southeast-1", "", ""),
            )

    def test_make_client_uses_boto3_translate_with_env_region_and_restores_environment(self):
        boto3_stub = mock.Mock()
        fake_client = object()
        boto3_stub.client.return_value = fake_client
        original_environment = {
            "AWS_REGION": "outer-region",
            "AWS_ACCESS_KEY_ID": "outer-id",
            "AWS_SECRET_ACCESS_KEY": "outer-secret",
        }
        with (
            mock.patch.dict(sys.modules, {"boto3": boto3_stub}),
            mock.patch.dict(os.environ, original_environment, clear=True),
        ):
            result = translator._make_client("eu-west-1", "fixture-id", "fixture-secret")
            self.assertEqual(
                {name: os.environ.get(name) for name in original_environment},
                original_environment,
            )
        self.assertIs(result, fake_client)
        boto3_stub.client.assert_called_once_with("translate", region_name="eu-west-1")

    def test_no_credentials_falls_back_without_building_client(self):
        environment = {
            "AWS_REGION": "",
            "AWS_ACCESS_KEY_ID": "",
            "AWS_SECRET_ACCESS_KEY": "",
        }
        with (
            mock.patch.dict(os.environ, environment),
            mock.patch.object(translator, "_load_env_file"),
            mock.patch.object(translator, "_translation_from_cache", return_value=None),
            mock.patch.object(translator, "_read_env_file_values", return_value={}),
            mock.patch.object(translator, "_make_client") as build_client,
        ):
            result = translator.th_to_en("สวัสดี", translator="aws")
        self.assertEqual(result["text"], "สวัสดี")
        self.assertFalse(result["translated"])
        self.assertTrue(result["warning"].startswith("ยังไม่มี AWS Translate"))
        self.assertIn(translator.AWS_ACCESS_KEYS_GUIDE_URL, result["warning"])
        self.assertIn("translate:TranslateText", result["warning"])
        self.assertEqual(result["reason"], "missing_credentials")
        build_client.assert_not_called()

    def test_boto3_missing_falls_back_without_crashing(self):
        # Make boto3 unavailable without installing/uninstalling packages or
        # reaching an SDK/network. Sentinels are not credential strings.
        with (
            mock.patch.object(translator, "_translation_from_cache", return_value=None),
            mock.patch.object(
                translator,
                "_read_settings",
                return_value=("ap-southeast-1", object(), object()),
            ),
            mock.patch.dict(sys.modules, {"boto3": None}),
        ):
            result = translator.en_to_th("hello", translator="aws")
        self.assertEqual(result["text"], "hello")
        self.assertFalse(result["translated"])
        self.assertTrue(result["warning"].startswith("ยังไม่มี AWS Translate"))
        self.assertEqual(result["reason"], "boto3_missing_or_unavailable")

    def test_offline_mode_is_passthrough_and_never_loads_env_or_client(self):
        with (
            mock.patch.object(translator, "_load_env_file") as load_env,
            mock.patch.object(translator, "_translation_from_cache", return_value=None),
            mock.patch.object(translator, "_make_client") as build_client,
        ):
            result = translator.th_to_en("สวัสดี", translator="offline")
        self.assertEqual(result["text"], "สวัสดี")
        self.assertFalse(result["translated"])
        self.assertIn("ออฟไลน์", result["warning"])
        load_env.assert_not_called()
        build_client.assert_not_called()

    def test_auto_translate_detects_thai_and_english_locally(self):
        expected = {"text": "translated", "translated": True}
        with mock.patch.object(translator, "_translate_text", return_value=expected) as call:
            self.assertIs(translator.auto_translate("สวัสดีครับ", "en", translator="aws"), expected)
            call.assert_called_once_with("สวัสดีครับ", "th", "en", "aws")
            call.reset_mock()
            self.assertIs(translator.auto_translate("Hello there", "th", translator="aws"), expected)
            call.assert_called_once_with("Hello there", "en", "th", "aws")

    def test_translate_auto_detects_direction_and_falls_back_offline_without_keys(self):
        with (
            mock.patch.object(translator, "_translation_from_cache", return_value=None),
            mock.patch.object(translator, "_read_settings", return_value=("ap-southeast-1", "", "")),
            mock.patch.object(translator, "_make_client") as make_client,
        ):
            result = translator.translate("สวัสดี", translator="aws")
        self.assertEqual(result["text"], "สวัสดี")
        self.assertFalse(result["translated"])
        self.assertEqual(result["source_language"], "th")
        self.assertEqual(result["target_language"], "en")
        self.assertEqual(result["reason"], "missing_credentials")
        self.assertIn("ออฟไลน์", result["warning"])
        make_client.assert_not_called()

    def test_auto_translate_passthrough_for_unknown_or_already_target_language(self):
        unknown = translator.auto_translate("12345", "en")
        self.assertEqual(unknown["text"], "12345")
        self.assertFalse(unknown["translated"])
        self.assertEqual(unknown["reason"], "language_detection_failed")

        already_thai = translator.auto_translate("สวัสดีครับ", "th")
        self.assertEqual(already_thai["text"], "สวัสดีครับ")
        self.assertFalse(already_thai["translated"])
        self.assertEqual(already_thai["reason"], "already_target_language")

    def test_dotenv_reads_only_allowlisted_names_and_environment_wins(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            env_path = Path(temp_dir) / ".env"
            env_path.write_text(
                "# local settings\n"
                "AWS_REGION=eu-west-1\n"
                "AWS_ACCESS_KEY_ID=\n"
                "AWS_SECRET_ACCESS_KEY=\n"
                "AI_AGAIN_TRANSLATOR_PROVIDER=libretranslate\n"
                "GOOGLE_TRANSLATE_API_KEY=\n"
                "AI_AGAIN_LIBRETRANSLATE_URL=https://translate.example\n"
                "IGNORED_SETTING=not-loaded\n",
                encoding="utf-8",
            )
            with mock.patch.dict(os.environ, {}, clear=True):
                translator._load_env_file(env_path)
                self.assertEqual(os.environ["AWS_REGION"], "eu-west-1")
                self.assertEqual(os.environ["AWS_ACCESS_KEY_ID"], "")
                self.assertEqual(os.environ["AWS_SECRET_ACCESS_KEY"], "")
                self.assertEqual(os.environ[translator.PROVIDER_ENV], "libretranslate")
                self.assertEqual(os.environ[translator.LIBRETRANSLATE_URL_ENV], "https://translate.example")
                self.assertNotIn("IGNORED_SETTING", os.environ)
            with mock.patch.dict(os.environ, {"AWS_REGION": "ap-southeast-1"}, clear=True):
                translator._load_env_file(env_path)
                self.assertEqual(os.environ["AWS_REGION"], "ap-southeast-1")

    def test_cli_neutralizes_provider_control_and_bidi_characters(self):
        stdout = io.StringIO()
        stderr = io.StringIO()
        provider_result = {
            "text": "ปลอดภัย\x1b[2J\u202eข้อความ",
            "translated": True,
            "warning": None,
        }
        with (
            mock.patch.object(translator, "th_to_en", return_value=provider_result),
            contextlib.redirect_stdout(stdout),
            contextlib.redirect_stderr(stderr),
        ):
            exit_code = translator.main(["--th", "สวัสดี", "--to", "en", "--translator", "offline"])
        rendered = stdout.getvalue()
        self.assertEqual(exit_code, 0)
        self.assertNotIn("\x1b", rendered)
        self.assertNotIn("\u202e", rendered)
        self.assertIn("ปลอดภัย", rendered)
        self.assertIn("ข้อความ", rendered)

    def test_post_json_rejects_http_and_query_urls_before_network(self):
        for url in ("http://translate.example/translate", "https://translate.example/translate?key=secret"):
            with self.subTest(url=url), mock.patch.object(translator.urllib.request, "build_opener") as build:
                self.assertIsNone(translator._post_json(url, {"q": "hello"}))
                build.assert_not_called()

    def test_no_redirect_handler_never_returns_a_followup_request(self):
        handler = translator._NoRedirectHandler()
        self.assertIsNone(handler.redirect_request(None, None, 302, "Found", {}, "https://other.example/"))

    def test_example_cli_without_credentials_does_not_crash_or_send_request(self):
        stdout = io.StringIO()
        stderr = io.StringIO()
        environment = {
            "AWS_REGION": "ap-southeast-1",
            "AWS_ACCESS_KEY_ID": "",
            "AWS_SECRET_ACCESS_KEY": "",
        }
        with (
            mock.patch.dict(os.environ, environment),
            mock.patch.object(translator, "_load_env_file"),
            mock.patch.object(translator, "_translation_from_cache", return_value=None),
            mock.patch.object(translator, "_read_env_file_values", return_value={}),
            mock.patch.object(translator, "_make_client") as build_client,
            contextlib.redirect_stdout(stdout),
            contextlib.redirect_stderr(stderr),
        ):
            exit_code = translator.main(["--th", "สวัสดี", "--to", "en", "--translator", "aws"])
        self.assertEqual(exit_code, 0)
        self.assertEqual(stdout.getvalue().splitlines(), ["สวัสดี", "translated=false"])
        self.assertIn("ยังไม่มี AWS Translate", stderr.getvalue())
        build_client.assert_not_called()

    def test_cli_has_no_flash_write_or_clear_options(self):
        for forbidden in ("--flash", "--write", "--clear"):
            with self.subTest(forbidden=forbidden), contextlib.redirect_stderr(io.StringIO()):
                with self.assertRaises(SystemExit):
                    translator.build_parser().parse_args(
                        ["--th", "สวัสดี", "--to", "en", forbidden]
                    )


if __name__ == "__main__":
    unittest.main()
