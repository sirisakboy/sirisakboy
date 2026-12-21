from __future__ import annotations

import unittest
from datetime import datetime, timezone
from unittest import mock

from tools import time_utils


class TimeUtilsTests(unittest.TestCase):
    def test_log_date_uses_utc_and_filename_uses_the_utc_date(self):
        fixed_utc = datetime(2026, 12, 21, 16, 59, tzinfo=timezone.utc)
        with mock.patch.object(time_utils, "datetime") as datetime_class:
            datetime_class.now.return_value = fixed_utc
            self.assertEqual(time_utils.get_log_date(), "2026-12-21")
            datetime_class.now.assert_called_once_with(timezone.utc)

        with mock.patch.object(time_utils, "get_log_date", return_value="2026-12-21"):
            self.assertEqual(time_utils.get_log_filename(), "logs_2026-12-21.jsonl")

    def test_machine_display_clock_stays_naive_and_unconverted(self):
        machine_local = datetime(2026, 12, 21, 16, 59)
        with mock.patch.object(time_utils, "datetime") as datetime_class:
            datetime_class.now.return_value = machine_local
            self.assertEqual(time_utils.get_display_now(), machine_local)
            datetime_class.now.assert_called_once_with()

    def test_bangkok_display_clock_is_converted_from_utc(self):
        fixed_utc = datetime(2026, 12, 21, 16, 0, tzinfo=timezone.utc)
        with mock.patch.object(time_utils, "datetime") as datetime_class:
            datetime_class.now.return_value = fixed_utc
            display = time_utils.get_display_now_bangkok()

        self.assertEqual(display.strftime("%Y-%m-%d %H:%M"), "2026-12-21 23:00")
        self.assertEqual(display.utcoffset().total_seconds(), 7 * 60 * 60)


if __name__ == "__main__":
    unittest.main()
