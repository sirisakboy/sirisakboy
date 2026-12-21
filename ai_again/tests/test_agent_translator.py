from __future__ import annotations

import unittest
from unittest import mock

from tools import agent_translator, aws_translator


class AgentTranslatorTests(unittest.TestCase):
    def test_user_and_model_bridges_return_translation_text(self):
        with mock.patch.object(
            aws_translator,
            "th_to_en",
            return_value={"text": "Hello there", "translated": True},
        ) as th_to_en:
            self.assertEqual(agent_translator.user_to_model("สวัสดี"), "Hello there")
        th_to_en.assert_called_once_with("สวัสดี", translator=None)

        with mock.patch.object(
            aws_translator,
            "en_to_th",
            return_value={"text": "สวัสดีครับ", "translated": True},
        ) as en_to_th:
            self.assertEqual(agent_translator.model_to_user("Hello there"), "สวัสดีครับ")
        en_to_th.assert_called_once_with("Hello there", translator=None)

    def test_agent_cli_delegates_to_the_shared_translation_cli(self):
        with mock.patch.object(aws_translator, "main", return_value=0) as cli:
            self.assertEqual(agent_translator.main(["translate", "สวัสดี"]), 0)
        cli.assert_called_once_with(["translate", "สวัสดี"])


if __name__ == "__main__":
    unittest.main()
