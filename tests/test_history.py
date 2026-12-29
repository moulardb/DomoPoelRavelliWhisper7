from __future__ import annotations

import unittest
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from app.history import period_bounds


class HistoryTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tz = ZoneInfo("Europe/Paris")
        self.now = datetime(2026, 12, 23, 12, 0, tzinfo=timezone.utc)

    def test_day_uses_local_calendar(self) -> None:
        start, end = period_bounds("day", self.tz, self.now)
        self.assertEqual(start, "2026-12-22T23:00:00+00:00")
        self.assertEqual(end, "2026-12-23T23:00:00+00:00")

    def test_week_starts_on_monday(self) -> None:
        start, end = period_bounds("week", self.tz, self.now)
        self.assertEqual(start, "2026-12-20T23:00:00+00:00")
        self.assertEqual(end, "2026-12-27T23:00:00+00:00")

    def test_month_and_year_use_calendar_boundaries(self) -> None:
        month_start, month_end = period_bounds("month", self.tz, self.now)
        self.assertEqual(month_start, "2026-11-30T23:00:00+00:00")
        self.assertEqual(month_end, "2026-12-31T23:00:00+00:00")
        year_start, year_end = period_bounds("year", self.tz, self.now)
        self.assertEqual(year_start, "2025-12-31T23:00:00+00:00")
        self.assertEqual(year_end, "2026-12-31T23:00:00+00:00")

    def test_dst_day_has_twenty_three_hours(self) -> None:
        now = datetime(2026, 3, 29, 12, 0, tzinfo=timezone.utc)
        start, end = period_bounds("day", self.tz, now)
        self.assertEqual(start, "2026-03-28T23:00:00+00:00")
        self.assertEqual(end, "2026-03-29T22:00:00+00:00")

    def test_invalid_period_is_refused(self) -> None:
        with self.assertRaisesRegex(ValueError, "period must be"):
            period_bounds("all", self.tz, self.now)


if __name__ == "__main__":
    unittest.main()
